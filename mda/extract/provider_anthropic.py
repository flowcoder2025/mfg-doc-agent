"""The Anthropic provider layer of the external extractor (plan 5.10).

What is particular to this provider lives here: the request's shape, the image
mark, how a refusal and a truncated answer look, where the JSON text is, how the
SDK reports errors, and how its usage is counted. ``mda.extract.external`` holds
what does not depend on the provider (image size, retries, the overall time
limit, the document kind hint, the shared post-processing).

Request (``AnthropicLayer.call``), sent with ``messages.stream``:

* ``model``, ``max_tokens``, ``output_config.effort`` from the configuration;
  ``thinking: {"type": "adaptive"}``; ``output_config.format`` is
  ``{"type": "json_schema", "schema": <the contract's model output schema file,
  unchanged>}``;
* ``system`` is the text the extractor gives (the prompt file, and a fixed hint
  sentence when a person chose the document kind); the one user message holds the
  page images only, in page order, each ``{"type": "image", "source": {"type":
  "base64", ...}, "transformations": {"oversized_image": "error"}}``;
* no tools, no tool choice, no fallbacks, no beta header, nothing else.

The client gets the key and the address explicitly, ``max_retries=0`` (the
extractor decides retries), OpenTelemetry spans and trace headers off, and an
HTTP client that ignores proxy and certificate variables (``trust_env=False``),
follows no redirect and keeps no cookie (a cookie a response sets never goes
back). With an explicit key and address the SDK reads no credential or address
variable. Two variables would still act: ``ANTHROPIC_CUSTOM_HEADERS`` (added to
every request) and ``ANTHROPIC_LOG`` (the SDK and HTTP debug log, which prints
requests and response headers to standard error), so the layer refuses to start
while either is set (``REFUSED_ENV``).

Response (``classify``, a pure function of the message JSON, also used on stored
bodies): ``stop_reason`` ``refusal`` is a refusal and ``max_tokens`` (or
``model_context_window_exceeded``) a truncated answer, both before any text is
read; only ``end_turn`` with a text block is a success, and the JSON text is the
text blocks found by type (a thinking block may come first). Any other stop
reason is malformed. A stream that ends without ``message_stop`` is not a
response: ``provider_error``, retryable like a broken connection, with the tokens
seen. Errors: an HTTP error status or an error event in the stream is
``provider_error``; a connection that fails or breaks is ``provider_error``
marked retryable.

Time: the call's limit is wall-clock time. A watchdog thread closes the
response's connection at the deadline whatever arrives (pings, a few bytes at a
time, nothing), unless the response has already arrived in full (``finish``);
the HTTP timeouts are the limit, which bounds each step before a response exists
(connecting, sending, waiting for the headers). Every call has its own
connection (no keep-alive), so a late watchdog cannot reach another call's. A
call ended by the deadline is ``timeout`` (retryable). Once the request had gone
out, its output is counted as ``max_tokens`` tokens (the provider may have
produced up to that many; the input tokens are those reported), with
``cut_calls`` 1; a timeout while connecting, waiting for a connection or writing
the request counts nothing more (``unsent``).

The layer reports the tokens of the call in progress through ``report`` as they
arrive, so an interrupted call's tokens are known. Every text and body the layer
returns has the key replaced by ``[redacted]``.
"""

import base64
import http.cookiejar
import os
import socket
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal
from urllib.parse import urlsplit

import anthropic
import httpx2
from anthropic.lib.streaming import MessageStream
from anthropic.types import ImageBlockParam
from pydantic import JsonValue

from mda.extract.attempts import without_secret, without_surrogates
from mda.extract.images import JPEG_TYPE, PNG_TYPE, SentImage

PROVIDER = "anthropic"
CUSTOM_HEADERS_ENV = "ANTHROPIC_CUSTOM_HEADERS"
LOG_ENV = "ANTHROPIC_LOG"
REFUSED_ENV = (CUSTOM_HEADERS_ENV, LOG_ENV)
CUT_CALLS = "cut_calls"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
END_TURN = "end_turn"
REFUSAL = "refusal"
TRUNCATED_STOPS = frozenset({"max_tokens", "model_context_window_exceeded"})
USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
THINKING_TOKENS = "thinking_tokens"
REDACTED = "[redacted]"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

Effort = Literal["low", "medium", "high", "xhigh", "max"]
MediaType = Literal["image/jpeg", "image/png"]
Report = Callable[[dict[str, int]], None]


def effort_value(text: str) -> Effort:
    match text:
        case "low" | "medium" | "high" | "xhigh" | "max":
            return text
        case _:
            raise ValueError(f"effort must be one of {', '.join(EFFORTS)}")


def _media_type(text: str) -> MediaType:
    if text == PNG_TYPE:
        return "image/png"
    if text == JPEG_TYPE:
        return "image/jpeg"
    raise ValueError(f"media type {text!r} is not sent")


def base_url_host(base_url: str) -> str:
    """The provider host (``host`` or ``host:port``) of an accepted base URL. Accepted:
    ``https://<host>[:port]`` with no path, query, fragment or user part, or the same
    with ``http`` on a loopback host (tests). Raises ``ValueError``."""
    parts = urlsplit(base_url)
    host = parts.hostname
    if not host or parts.username is not None or parts.password is not None:
        raise ValueError("base_url must name a host and no user")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("base_url must have no path, query or fragment")
    if parts.scheme == "http" and host in LOOPBACK_HOSTS:
        pass
    elif parts.scheme != "https":
        raise ValueError("base_url must be https (http only on a loopback host)")
    return parts.netloc


@dataclass(frozen=True, slots=True)
class RequestSettings:
    """What the configuration fixes in every request."""

    model_id: str
    max_tokens: int
    effort: Effort


@dataclass(frozen=True, slots=True)
class Classified:
    """How the layer reads one message: the attempt outcome, the JSON text, and a
    failure detail (``None`` for success)."""

    outcome: str
    text: str
    detail: str | None


@dataclass(frozen=True, slots=True)
class CallResult:
    """One call: its outcome (``success`` or a failure kind), the detail of a
    failure, the JSON text, the provider's body (or ``None``), the tokens it used,
    the request id and model the provider reported, and whether the extractor may
    try once more (a timeout or a transport error)."""

    outcome: str
    detail: str | None
    text: str
    body: JsonValue
    usage: dict[str, int]
    request_id: str | None
    model: str | None
    retryable: bool
    unsent: bool = False
    """A timeout before the request had gone out in full (connect, pool, write):
    the provider cannot have produced anything, so no output is counted."""


def response_text(body: JsonValue) -> str:
    """The text of every ``text`` block of a message, in order (blocks of other
    kinds, such as thinking, are skipped)."""
    if not isinstance(body, dict):
        return ""
    content = body.get("content")
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def _block_types(body: Mapping[str, JsonValue]) -> list[str]:
    content = body.get("content")
    if not isinstance(content, list):
        return []
    return [
        str(block.get("type")) if isinstance(block, dict) else type(block).__name__
        for block in content
    ]


def flat_usage(usage: JsonValue) -> dict[str, int]:
    """The provider's usage as whole token counts by name: the four billed counts
    present, and ``thinking_tokens`` (already part of ``output_tokens``) when
    reported. Anything else (geography, tier, nested cache detail) is left out."""
    found: dict[str, int] = {}
    if not isinstance(usage, dict):
        return found
    for key in USAGE_KEYS:
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            found[key] = value
    details = usage.get("output_tokens_details")
    if isinstance(details, dict):
        thinking = details.get(THINKING_TOKENS)
        if isinstance(thinking, int) and not isinstance(thinking, bool) and thinking >= 0:
            found[THINKING_TOKENS] = thinking
    return found


def classify(body: JsonValue) -> Classified:
    """The outcome of one complete message (the provider's JSON). Refusal and
    truncation are decided from ``stop_reason`` before the text is looked at."""
    if not isinstance(body, dict) or body.get("type") != "message":
        return Classified("malformed", "", "the response is not a message")
    stop = body.get("stop_reason")
    text = response_text(body)
    if stop == REFUSAL:
        details = body.get("stop_details")
        category = details.get("category") if isinstance(details, dict) else None
        return Classified("refusal", text, f"refusal: stop_reason refusal (category {category})")
    if isinstance(stop, str) and stop in TRUNCATED_STOPS:
        usage = flat_usage(body.get("usage"))
        tokens = usage.get("output_tokens")
        return Classified(
            "truncated", text, f"truncated: stop_reason {stop} after {tokens} output tokens"
        )
    if stop != END_TURN:
        return Classified("malformed", text, f"malformed: stop_reason {stop!r} is not end_turn")
    if "text" not in _block_types(body):
        return Classified(
            "malformed", "", f"malformed: no text block in the response {_block_types(body)}"
        )
    return Classified("success", text, None)


def _json_body(value: object) -> JsonValue:
    """An error body as JSON: dicts, lists, text, numbers, booleans and null are
    kept; anything else becomes its text."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list):
        return [_json_body(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_body(item) for key, item in value.items()}
    return str(value)


def refused_variables(environ: Mapping[str, str] | None = None) -> list[str]:
    """The variables of ``REFUSED_ENV`` that are set (the layer will not start)."""
    env = os.environ if environ is None else environ
    return [name for name in REFUSED_ENV if name in env]


# Every call opens its own connection and closes it after the response: no
# connection is kept alive, so a late watchdog never reaches another call's.
ONE_USE = httpx2.Limits(max_connections=10, max_keepalive_connections=0)
SENDING_TIMEOUTS = (httpx2.ConnectTimeout, httpx2.PoolTimeout, httpx2.WriteTimeout)


def _before_sending(error: BaseException) -> bool:
    """A timeout while connecting, waiting for a connection or writing the request:
    the request had not gone out in full. The SDK raises its own timeout error
    with the HTTP client's as its cause."""
    return any(
        isinstance(found, SENDING_TIMEOUTS) for found in (error, error.__cause__, error.__context__)
    )


def _no_cookies() -> http.cookiejar.CookieJar:
    """A cookie jar that accepts and returns no cookie for any domain."""
    return http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))


class Watchdog:
    """Closes a response's connection at a deadline, from a timer thread, whatever
    the response is sending. ``expired`` tells afterwards whether it fired. Once
    ``finish`` says the whole response has arrived, the deadline no longer acts:
    what came in before it stays as it came, however long reading it takes."""

    def __init__(self, seconds: float) -> None:
        self.expired = threading.Event()
        self._lock = threading.Lock()
        self._done = False
        self._response: httpx2.Response | None = None
        self._timer = threading.Timer(max(seconds, 0.0), self._fire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.cancel()

    def watch(self, response: httpx2.Response) -> None:
        with self._lock:
            self._response = response
            if self.expired.is_set():
                _cut(response)

    def finish(self) -> None:
        """The response has arrived in full (its stream ended, or an error status
        with its body): the deadline does nothing from now on."""
        with self._lock:
            self._done = True

    def _fire(self) -> None:
        with self._lock:
            if self._done:
                return
            self.expired.set()
            if self._response is not None:
                _cut(self._response)


def _cut(response: httpx2.Response) -> None:
    """Shut the response's socket down in both directions; the reading thread then
    sees the connection end. Without a socket (a test transport) nothing happens."""
    stream = response.extensions.get("network_stream")
    if stream is None:
        return
    sock = stream.get_extra_info("socket")
    if isinstance(sock, socket.socket):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            return


class AnthropicLayer:
    """Calls the Messages API for one configuration. The key and the address are
    given to the constructor; ``transport`` replaces the HTTP transport (tests)."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        settings: RequestSettings,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        refused = refused_variables()
        if refused:
            raise ValueError(
                f"{', '.join(refused)} set: the SDK would add headers to every request or"
                " log requests and responses; unset it to use the external extractor"
            )
        if not api_key or any(c.isspace() for c in api_key):
            raise ValueError("the API key is empty or holds white space")
        self.host = base_url_host(base_url)
        self.settings = settings
        self._secret = api_key
        self._clock = clock
        http_client = (
            anthropic.DefaultHttpxClient(
                trust_env=False, follow_redirects=False, cookies=_no_cookies(), limits=ONE_USE
            )
            if transport is None
            else anthropic.DefaultHttpxClient(
                trust_env=False,
                follow_redirects=False,
                cookies=_no_cookies(),
                limits=ONE_USE,
                transport=transport,
            )
        )
        self._client = anthropic.Anthropic(
            api_key=api_key,
            base_url=base_url,
            max_retries=0,
            open_telemetry={"traces": {"enabled": False}, "propagation": False},
            http_client=http_client,
        )

    def _clean(self, text: str) -> str:
        return text.replace(self._secret, REDACTED)

    def _body(self, value: object) -> JsonValue:
        return without_secret(without_surrogates(_json_body(value)), self._secret)

    def _content(self, images: Sequence[SentImage]) -> list[ImageBlockParam]:
        return [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": _media_type(image.media_type),
                    "data": base64.standard_b64encode(image.data).decode("ascii"),
                },
                "transformations": {"oversized_image": "error"},
            }
            for image in images
        ]

    def _result(
        self,
        outcome: str,
        detail: str | None,
        *,
        body: object = None,
        partial: object = None,
        text: str = "",
        request_id: str | None = None,
        retryable: bool = False,
    ) -> CallResult:
        clean = self._body(body)
        usage: dict[str, int] = {}
        model: str | None = None
        # Usage and model from the message, or from the part of it that arrived
        # before an error event.
        for source in (clean, self._body(partial)):
            if isinstance(source, dict) and not usage:
                usage = flat_usage(source.get("usage"))
                found = source.get("model")
                model = found if isinstance(found, str) else model
        return CallResult(
            outcome=outcome,
            detail=None if detail is None else self._clean(detail),
            text=text,
            body=clean,
            usage=usage,
            request_id=None if request_id is None else self._clean(request_id),
            model=model,
            retryable=retryable,
        )

    @staticmethod
    def _partial(stream: MessageStream[None] | None, started: bool) -> object:
        """The message as far as it came, once ``message_start`` has arrived."""
        if stream is None or not started:
            return None
        try:
            return stream.current_message_snapshot.to_dict(mode="json")
        except Exception:
            # The SDK withholds a snapshot it could not build; then nothing is known.
            return None

    def _cut_short(self, result: CallResult, limit_seconds: float) -> CallResult:
        """``result`` as a call the deadline ended: ``timeout``, retryable. Once the
        request had gone out, its output is counted as ``max_tokens`` (the input as
        reported) with ``cut_calls`` 1; a timeout before that counts nothing more."""
        usage = dict(result.usage)
        if not result.unsent:
            usage["output_tokens"] = max(usage.get("output_tokens", 0), self.settings.max_tokens)
            usage[CUT_CALLS] = 1
        return CallResult(
            outcome="timeout",
            detail=f"timeout: no complete response within {limit_seconds:.1f} s",
            text="",
            body=result.body,
            usage=usage,
            request_id=result.request_id,
            model=result.model,
            retryable=True,
            unsent=result.unsent,
        )

    def call(
        self,
        images: Sequence[SentImage],
        system_text: str,
        schema: dict[str, object],
        limit_seconds: float,
        report: Report | None = None,
    ) -> CallResult:
        """One request, ended by ``limit_seconds`` of wall clock at the latest.
        ``report`` gets the call's tokens so far whenever the provider reports them."""
        watchdog = Watchdog(limit_seconds)
        watchdog.start()
        try:
            result = self._stream(images, system_text, schema, limit_seconds, report, watchdog)
        finally:
            watchdog.stop()
        if result.outcome == "timeout" or (
            watchdog.expired.is_set() and result.outcome != "success"
        ):
            return self._cut_short(result, limit_seconds)
        return result

    def _stream(
        self,
        images: Sequence[SentImage],
        system_text: str,
        schema: dict[str, object],
        limit_seconds: float,
        report: Report | None,
        watchdog: Watchdog,
    ) -> CallResult:
        settings = self.settings
        deadline = self._clock() + limit_seconds
        stream_ref: MessageStream[None] | None = None
        started = False
        stopped = False
        request_id: str | None = None
        try:
            manager = self._client.messages.stream(
                model=settings.model_id,
                max_tokens=settings.max_tokens,
                system=system_text,
                thinking={"type": "adaptive"},
                output_config={
                    "effort": settings.effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                messages=[{"role": "user", "content": self._content(images)}],
                timeout=httpx2.Timeout(limit_seconds),
            )
            with manager as stream:
                stream_ref = stream
                watchdog.watch(stream.response)
                request_id = stream.request_id
                for event in stream:
                    if event.type == "message_start":
                        started = True
                    if event.type == "message_stop":
                        stopped = True
                    if report is not None and event.type in ("message_start", "message_delta"):
                        report(self._partial_usage(stream, started))
                    if self._clock() > deadline:
                        return self._result(
                            "timeout",
                            "timeout",
                            body=self._partial(stream, started),
                            request_id=request_id,
                            retryable=True,
                        )
                # The stream has ended: from here the deadline changes nothing.
                watchdog.finish()
                if not stopped:
                    return self._result(
                        "provider_error",
                        "provider_error: the stream ended before message_stop",
                        body=self._partial(stream, started),
                        request_id=request_id,
                        retryable=True,
                    )
                message = stream.get_final_message()
        except (anthropic.APITimeoutError, httpx2.TimeoutException) as error:
            result = self._result(
                "timeout",
                f"timeout: {type(error).__name__}",
                body=self._partial(stream_ref, started),
                request_id=request_id,
                retryable=True,
            )
            return replace(result, unsent=_before_sending(error))
        except anthropic.APIStatusError as error:
            # An error status with its body, or an error event: the response is in.
            watchdog.finish()
            status = error.status_code
            kind = error.type
            message_text = error.api_message or ""
            return self._result(
                "provider_error",
                f"provider_error: HTTP {status} {kind}: {message_text}".rstrip(": "),
                body=error.body,
                partial=self._partial(stream_ref, started),
                request_id=error.request_id or request_id,
            )
        except (anthropic.APIConnectionError, httpx2.TransportError) as error:
            return self._result(
                "provider_error",
                f"provider_error: transport error {type(error).__name__}: {error}",
                body=self._partial(stream_ref, started),
                request_id=request_id,
                retryable=True,
            )
        except Exception as error:
            return self._result(
                "provider_error",
                f"provider_error: the call raised {type(error).__name__}: {error}",
                body=self._partial(stream_ref, started),
                request_id=request_id,
            )
        body = message.to_dict(mode="json")
        verdict = classify(self._body(body))
        return self._result(
            verdict.outcome,
            verdict.detail,
            body=body,
            text=verdict.text,
            request_id=request_id,
        )

    @classmethod
    def _partial_usage(cls, stream: MessageStream[None], started: bool) -> dict[str, int]:
        partial = cls._partial(stream, started)
        return flat_usage(partial.get("usage")) if isinstance(partial, dict) else {}
