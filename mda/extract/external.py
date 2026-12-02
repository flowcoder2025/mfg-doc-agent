"""The external extractor (plan 5.10): page images to a provider, model text back.

What does not depend on the provider lives here; the provider layer
(``mda.extract.provider_anthropic``) builds the request, makes one call and
classifies the answer.

* Image size: each page goes through ``mda.extract.images.fit_page`` with
  ``opts.max_long_edge`` (the configuration's ``max_long_edge``). The bytes the
  extractor received are never changed or stored back.
* Time limits (plan 5.9 starting values), wall-clock time: one call may take
  ``CALL_LIMIT_SECONDS`` (180 s), all calls for a document ``TOTAL_LIMIT_SECONDS``
  (400 s); only a timeout or a transport error is tried once more, so there are
  at most ``MAX_CALLS`` (2) calls. A limit reached is a ``timeout`` failure.
* The raw response is every call in order (``mda.extract.attempts``); usage is
  the sum over the calls, so a retried call's tokens are not lost.
* A call the layer classifies as success goes through the shared post-processing
  (``mda.extract.finish``); any other classification is that failure, with the
  raw response, usage and provider metadata.
* ``opts.doc_type_hint`` (the kind a person chose before a re-read) adds one
  fixed sentence from ``HINT_SENTENCES`` after the prompt in the system text.
  Without a hint the request is the same, byte for byte, as without this feature.
  The user message holds the page images alone.
* ``spent`` holds the tokens of the current ``extract`` as the provider reports
  them, the call in progress included; the job layer charges them when
  ``extract`` is interrupted. It is emptied when ``extract`` returns (the outcome
  then carries the tokens).
* A response that cannot be kept as JSON (a number like ``1e400``) is a
  ``provider_error`` failure that still reports the tokens.

The prompt is ``mda/extract/prompts/<version>.md``, sent as the system text
exactly as the file holds it (followed by the hint sentence, when there is one).
"""

import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol, assert_never

from mdcontract.enums import DocType, FailureKind

from mda.extract import ExtractOptions, ExtractOutcome, Failure, ProviderMeta
from mda.extract.attempts import Attempt, encode_attempts
from mda.extract.finish import outcome_from_model_output
from mda.extract.images import PageImageError, SentImage, fit_page
from mda.extract.provider_anthropic import CallResult, Report, RequestSettings

CALL_LIMIT_SECONDS = 180.0
TOTAL_LIMIT_SECONDS = 400.0
MAX_CALLS = 2
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PROMPT_VERSION_RE = re.compile(r"v[1-9][0-9]*")
HINT_SEPARATOR = "\n\n"
# Exactly one sentence per document kind a person chose before a re-read (plan 4,
# 5.9). Fixed text: nothing from the document, its file or its record.
HINT_SENTENCES: dict[DocType, str] = {
    DocType.DELIVERY_NOTE: (
        "A person who saw this document chose its kind, delivery_note (거래명세서),"
        " so set doc_type to delivery_note and read the document as one."
    ),
    DocType.PURCHASE_ORDER: (
        "A person who saw this document chose its kind, purchase_order (발주서),"
        " so set doc_type to purchase_order and read the document as one."
    ),
    DocType.OTHER: (
        "A person who saw this document chose its kind, other,"
        " so set doc_type to other and read the document as one."
    ),
}


def hint_sentence(hint: DocType) -> str:
    match hint:
        case DocType.DELIVERY_NOTE | DocType.PURCHASE_ORDER | DocType.OTHER:
            return HINT_SENTENCES[hint]
        case _:
            assert_never(hint)


def prompt_path(version: str) -> Path:
    """The prompt file of ``version`` (``v1``, ``v2`` ...). Raises ``ValueError``
    for another name."""
    if PROMPT_VERSION_RE.fullmatch(version) is None:
        raise ValueError(f"prompt version {version!r} is not v1, v2, ...")
    return PROMPTS_DIR / f"{version}.md"


def load_prompt(version: str) -> str:
    """The text of the prompt file of ``version``. Raises ``ValueError`` when the
    file does not exist or does not read as UTF-8 text."""
    path = prompt_path(version)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"prompt {version} cannot be read: {type(error).__name__}") from error
    if not text.strip():
        raise ValueError(f"prompt {version} is empty")
    return text


class ProviderLayer(Protocol):
    """One provider's way of making a call (``mda.extract.provider_anthropic``)."""

    host: str
    settings: RequestSettings

    def call(
        self,
        images: Sequence[SentImage],
        system_text: str,
        schema: dict[str, object],
        limit_seconds: float,
        report: Report | None = None,
    ) -> CallResult: ...


def _summed(total: dict[str, int], more: dict[str, int]) -> dict[str, int]:
    out = dict(total)
    for key, value in more.items():
        out[key] = out.get(key, 0) + value
    return out


class ExternalExtractor:
    """Reads one document with a provider. The layer, the prompt text, the output
    schema and the limits are given to the constructor."""

    def __init__(
        self,
        layer: ProviderLayer,
        system_text: str,
        schema: dict[str, object],
        call_limit_seconds: float = CALL_LIMIT_SECONDS,
        total_limit_seconds: float = TOTAL_LIMIT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if call_limit_seconds <= 0 or total_limit_seconds <= 0:
            raise ValueError("time limits must be positive")
        self._layer = layer
        self._system_text = system_text
        self._schema = schema
        self._call_limit = call_limit_seconds
        self._total_limit = total_limit_seconds
        self._clock = clock
        self.spent: dict[str, int] = {}
        """The tokens of the current or last ``extract``, the call in progress
        included, as far as the provider has reported them. The job layer charges
        them when ``extract`` is interrupted (Ctrl-C) before it returns."""

    def system_for(self, hint: DocType | None) -> str:
        """The system text: the prompt, and the fixed sentence of a chosen kind."""
        if hint is None:
            return self._system_text
        return self._system_text + HINT_SEPARATOR + hint_sentence(hint)

    def _one_call(
        self, images: list[SentImage], system_text: str, limit: float, done: dict[str, int]
    ) -> CallResult:
        latest: dict[str, int] = {}

        def report(current: dict[str, int]) -> None:
            latest.clear()
            latest.update(current)
            self.spent = _summed(done, current)

        try:
            return self._layer.call(images, system_text, self._schema, limit, report)
        except Exception as error:
            # The layer returns every failure as a result; this is a last guard so
            # that extract never raises after a call may have gone out. Its usage is
            # this call's only: the caller adds it to the earlier calls'.
            return CallResult(
                outcome="provider_error",
                detail=f"provider_error: the provider layer raised {type(error).__name__}",
                text="",
                body=None,
                usage=dict(latest),
                request_id=None,
                model=None,
                retryable=False,
            )

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        outcome = self._read(pages, opts)
        # The outcome carries the tokens now; ``spent`` is only for an interruption
        # before an outcome exists, and must not hold this document's tokens when
        # the next one is interrupted.
        self.spent = {}
        return outcome

    def _read(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        self.spent = {}
        layer = self._layer
        model_id = layer.settings.model_id
        meta = ProviderMeta(layer.host, model_id, None)
        try:
            images = [fit_page(page, opts.max_long_edge) for page in pages]
        except PageImageError as error:
            detail = f"page image not sent: {error}"
            return Failure(FailureKind.PROVIDER_ERROR, detail, None, None, meta)
        system_text = self.system_for(opts.doc_type_hint)
        attempts: list[Attempt] = []
        usage: dict[str, int] = {}
        last: CallResult | None = None
        start = self._clock()
        while len(attempts) < MAX_CALLS:
            remaining = self._total_limit - (self._clock() - start)
            if remaining <= 0:
                break
            result = self._one_call(images, system_text, min(self._call_limit, remaining), usage)
            attempts.append(Attempt(result.outcome, result.body))
            usage = _summed(usage, result.usage)
            self.spent = dict(usage)
            last = result
            if not result.retryable:
                break
        if last is None:
            detail = "timeout: no time left for a call"
            return Failure(FailureKind.TIMEOUT, detail, None, None, meta)
        meta = ProviderMeta(layer.host, last.model or model_id, last.request_id)
        counted = usage or None
        try:
            raw = encode_attempts(attempts)
        except ValueError as error:
            # A body that is not plain JSON (a number like 1e400): the tokens are
            # still reported, without the raw response.
            detail = f"provider_error: the provider's response could not be kept: {error}"
            return Failure(FailureKind.PROVIDER_ERROR, detail, None, counted, meta)
        if last.outcome == "success":
            return outcome_from_model_output(last.text, len(pages), raw, counted, meta)
        kind = FailureKind(last.outcome)
        detail = last.detail or kind.value
        if len(attempts) > 1:
            detail = f"{detail} ({len(attempts)} calls)"
        return Failure(kind, detail, raw, counted, meta)
