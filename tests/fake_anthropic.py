"""A fake Anthropic Messages endpoint for the external extractor's tests.

Nothing here reaches the network: ``FakeProvider`` is an HTTP server on the
loopback address (127.0.0.1, a free port) and ``mock_transport`` an in-process
``httpx2`` transport. Both record every request (path, headers, JSON body) and
answer from a script: a ``Reply`` per page-list hash of the request's images, or
a queue, or a default.

The streamed answers follow the Messages API's server-sent events
(``message_start``, content blocks with their deltas, ``message_delta`` with the
stop reason and usage, ``message_stop``).
"""

import base64
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx2
from pydantic import JsonValue

from mda.digest import page_list_sha256

MODEL = "claude-opus-5-5"


def text_block(text: str) -> dict[str, JsonValue]:
    return {"type": "text", "text": text}


def thinking_block(text: str = "") -> dict[str, JsonValue]:
    return {"type": "thinking", "thinking": text, "signature": "fake-signature"}


def message(
    blocks: list[dict[str, JsonValue]],
    *,
    stop_reason: str = "end_turn",
    input_tokens: int = 7797,
    output_tokens: int = 2360,
    thinking_tokens: int = 0,
    stop_details: JsonValue = None,
    model: str = MODEL,
) -> dict[str, JsonValue]:
    """A complete message as the provider returns it."""
    return {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": list(blocks),
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "stop_details": stop_details,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0},
            "output_tokens_details": {"thinking_tokens": thinking_tokens},
            "service_tier": "standard",
        },
    }


def _event(name: str, data: dict[str, JsonValue]) -> bytes:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def sse_events(msg: dict[str, JsonValue]) -> list[bytes]:
    """The stream events of a complete message, one item per event."""
    usage = msg["usage"]
    assert isinstance(usage, dict)
    start = dict(msg)
    start["content"] = []
    start["stop_reason"] = None
    start["stop_details"] = None
    start["usage"] = dict(usage) | {"output_tokens": 1}
    events = [_event("message_start", {"type": "message_start", "message": start})]
    content = msg["content"]
    assert isinstance(content, list)
    for index, block in enumerate(content):
        assert isinstance(block, dict)
        if block["type"] == "text":
            empty: dict[str, JsonValue] = {"type": "text", "text": ""}
            delta: dict[str, JsonValue] = {"type": "text_delta", "text": block["text"]}
            deltas = [delta]
        else:
            empty = {"type": "thinking", "thinking": "", "signature": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        events.append(
            _event(
                "content_block_start",
                {"type": "content_block_start", "index": index, "content_block": empty},
            )
        )
        for one in deltas:
            events.append(
                _event(
                    "content_block_delta",
                    {"type": "content_block_delta", "index": index, "delta": one},
                )
            )
        events.append(_event("content_block_stop", {"type": "content_block_stop", "index": index}))
    events.append(
        _event(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {
                    "stop_reason": msg["stop_reason"],
                    "stop_sequence": None,
                    "stop_details": msg["stop_details"],
                },
                "usage": {
                    "output_tokens": usage["output_tokens"],
                    "output_tokens_details": usage["output_tokens_details"],
                },
            },
        )
    )
    events.append(_event("message_stop", {"type": "message_stop"}))
    return events


def error_body(kind: str, text: str, request_id: str = "req_fake_error") -> dict[str, JsonValue]:
    return {"type": "error", "error": {"type": kind, "message": text}, "request_id": request_id}


@dataclass(frozen=True)
class Reply:
    """What the fake answers.

    ``kind``: ``stream`` (status 200 and the events of ``body``), ``error``
    (``status`` with ``body`` as JSON), ``sleep`` (no answer for ``stall`` seconds,
    then an error 500) or ``close`` (the connection is closed without an answer).

    For ``stream``: ``gap`` seconds between events; after ``events_before_stall``
    events it stops sending and, unless ``error_data`` is given (then one ``error``
    event with that exact data text is sent and the stream ends), it does one of:
    ``pings`` > 0, send a ``ping`` event every ``pings`` seconds for ``stall``
    seconds; ``trickle`` > 0, send the next event one byte every ``trickle`` seconds
    for ``stall`` seconds; otherwise stay silent for ``stall`` seconds. Then the
    connection ends (so with ``stall`` 0 the stream just ends early).

    ``headers`` are added to the response. With ``echo_auth`` the request's
    authorization header comes back in the response header ``x-echo`` and in the
    error body's message.
    """

    kind: str
    body: JsonValue = None
    status: int = 200
    gap: float = 0.0
    stall: float = 0.0
    events_before_stall: int | None = None
    request_id: str = "req_fake_1"
    pings: float = 0.0
    trickle: float = 0.0
    error_data: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    echo_auth: bool = False
    timeout: str = ""
    """For ``kind`` ``raise`` (in-process transport only): the name of the
    ``httpx2`` timeout to raise, such as ``ConnectTimeout``."""


def success_reply(
    text: str, *, input_tokens: int = 7797, output_tokens: int = 2360, request_id: str = "req_ok"
) -> Reply:
    body = message([text_block(text)], input_tokens=input_tokens, output_tokens=output_tokens)
    return Reply("stream", body, request_id=request_id)


@dataclass
class Recorded:
    path: str
    headers: dict[str, str]
    body: dict[str, JsonValue]
    raw: bytes = b""
    peer: str = ""
    """The client's address and port (loopback server only): a new port is a new
    connection."""

    def images(self) -> list[bytes]:
        """The decoded image bytes of the request, in order."""
        found: list[bytes] = []
        messages = self.body.get("messages")
        for msg in messages if isinstance(messages, list) else []:
            content = msg.get("content") if isinstance(msg, dict) else None
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict) or block.get("type") != "image":
                    continue
                source = block.get("source")
                data = source.get("data") if isinstance(source, dict) else None
                if isinstance(data, str):
                    found.append(base64.b64decode(data))
        return found


@dataclass
class Script:
    """Replies by page-list hash of the request's images, then a queue, then the default."""

    default: Reply
    by_pages: dict[str, Reply] = field(default_factory=dict)
    queue: list[Reply] = field(default_factory=list)
    requests: list[Recorded] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def take(self, recorded: Recorded) -> Reply:
        with self.lock:
            self.requests.append(recorded)
            key = page_list_sha256(recorded.images())
            if key in self.by_pages:
                return self.by_pages[key]
            if self.queue:
                return self.queue.pop(0)
            return self.default


def _record(path: str, headers: dict[str, str], raw: bytes) -> Recorded:
    body = json.loads(raw.decode("utf-8")) if raw else {}
    return Recorded(path, {k.lower(): v for k, v in headers.items()}, body, raw)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        raw = self.rfile.read(length)
        server = self.server
        assert isinstance(server, _Server)
        recorded = _record(self.path, dict(self.headers.items()), raw)
        recorded.peer = f"{self.client_address[0]}:{self.client_address[1]}"
        reply = server.script.take(recorded)
        try:
            self._answer(reply, self.headers.get("authorization", ""))
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _extra_headers(self, reply: Reply, auth: str) -> None:
        for name, value in reply.headers:
            self.send_header(name, value)
        if reply.echo_auth:
            self.send_header("x-echo", auth)

    def _answer(self, reply: Reply, auth: str) -> None:
        if reply.kind == "close":
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if reply.kind == "sleep":
            time.sleep(reply.stall)
            reply = Reply("error", error_body("api_error", "slow"), status=500)
        if reply.kind == "error":
            body = reply.body
            if reply.echo_auth:
                body = error_body("authentication_error", f"rejected {auth}")
            data = json.dumps(body).encode()
            self.send_response(reply.status)
            self.send_header("content-type", "application/json")
            self.send_header("request-id", reply.request_id)
            self.send_header("content-length", str(len(data)))
            self._extra_headers(reply, auth)
            self.end_headers()
            self.wfile.write(data)
            return
        assert isinstance(reply.body, dict)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("request-id", reply.request_id)
        chunked = self.protocol_version == "HTTP/1.1"
        if chunked:
            self.send_header("transfer-encoding", "chunked")
        self._extra_headers(reply, auth)
        self.end_headers()
        events = sse_events(reply.body)
        for number, event in enumerate(events):
            if reply.events_before_stall is not None and number == reply.events_before_stall:
                self._after_stop(reply, event)
                return
            self.wfile.write(f"{len(event):x}\r\n".encode() + event + b"\r\n" if chunked else event)
            self.wfile.flush()
            if reply.gap:
                time.sleep(reply.gap)
        if chunked:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()

    def _after_stop(self, reply: Reply, next_event: bytes) -> None:
        if reply.error_data is not None:
            self.wfile.write(f"event: error\ndata: {reply.error_data}\n\n".encode())
            self.wfile.flush()
            return
        end = time.monotonic() + reply.stall
        if reply.pings > 0:
            while time.monotonic() < end:
                self.wfile.write(b'event: ping\ndata: {"type": "ping"}\n\n')
                self.wfile.flush()
                time.sleep(reply.pings)
            return
        if reply.trickle > 0:
            for byte in next_event:
                if time.monotonic() >= end:
                    return
                self.wfile.write(bytes([byte]))
                self.wfile.flush()
                time.sleep(reply.trickle)
            return
        time.sleep(reply.stall)


class _KeepAliveHandler(_Handler):
    """HTTP/1.1: a connection stays open for the next request unless the client
    closes it (streams are sent chunked)."""

    protocol_version = "HTTP/1.1"


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    script: Script


class FakeProvider:
    """The loopback server; use as a context manager. ``base_url`` is its address."""

    def __init__(self, script: Script, keep_alive: bool = False) -> None:
        self.script = script
        handler = _KeepAliveHandler if keep_alive else _Handler
        self._server = _Server(("127.0.0.1", 0), handler)
        self._server.script = script
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> "FakeProvider":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


TIMEOUTS: dict[str, type[httpx2.TimeoutException]] = {
    "ConnectTimeout": httpx2.ConnectTimeout,
    "PoolTimeout": httpx2.PoolTimeout,
    "WriteTimeout": httpx2.WriteTimeout,
    "ReadTimeout": httpx2.ReadTimeout,
}


def mock_transport(script: Script) -> httpx2.MockTransport:
    """An in-process transport answering ``stream``, ``error`` and ``close`` replies
    (a stream cut after ``events_before_stall`` events, with ``error_data`` sent
    then, and ``headers`` are kept; times are not)."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        recorded = _record(request.url.path, dict(request.headers.items()), request.read())
        recorded.headers["host"] = request.url.netloc.decode()
        reply = script.take(recorded)
        headers = [("request-id", reply.request_id), *reply.headers]
        if reply.kind == "error":
            return httpx2.Response(reply.status, json=reply.body, headers=headers)
        if reply.kind == "close":
            raise httpx2.ConnectError("closed by the fake", request=request)
        if reply.kind == "raise":
            raise TIMEOUTS[reply.timeout]("timed out (fake)", request=request)
        assert isinstance(reply.body, dict)
        events = sse_events(reply.body)
        if reply.events_before_stall is not None:
            events = events[: reply.events_before_stall]
            if reply.error_data is not None:
                events.append(f"event: error\ndata: {reply.error_data}\n\n".encode())
        return httpx2.Response(
            200,
            headers=[("content-type", "text/event-stream"), *headers],
            content=b"".join(events),
        )

    return httpx2.MockTransport(handle)
