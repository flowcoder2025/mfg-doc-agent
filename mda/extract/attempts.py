"""The raw response of an extractor that calls a provider: every call, in order.

``RawResponses.attempts`` in the contract lists every call made to read a
document, retries included. An outcome carries one raw response (bytes) and a
job keeps one raw response file, so the external extractor puts the list of its
calls into those bytes, as UTF-8 JSON::

    {"format": "mda-raw-attempts-1",
     "attempts": [{"outcome": "timeout", "body": null},
                  {"outcome": "success", "body": {...the provider's response...}}]}

``outcome`` is how the provider layer classified that call (``success`` for a
response whose text was taken, or the failure kind it saw); the shape and
semantic checks of ``mda.extract.finish`` come after it and are not recorded
here (the run folder writer gives a taken last call the job's failure kind when
the job failed after it). ``body`` is the provider's response as JSON, or null when there was none.
No request, header or key is in it. ``decode_attempts`` reads these bytes back;
the run folder writer (``mda.rawfiles``) turns them into ``raw-<doc_id>.json``.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import JsonValue

RAW_FORMAT = "mda-raw-attempts-1"
ATTEMPT_OUTCOMES = frozenset(
    {"success", "timeout", "malformed", "refusal", "truncated", "provider_error"}
)
_SURROGATES = (0xD800, 0xDFFF)


@dataclass(frozen=True, slots=True)
class Attempt:
    """One provider call: its classification and the body the provider returned."""

    outcome: str
    body: JsonValue


def _clean_text(text: str) -> str:
    if not any(_SURROGATES[0] <= ord(c) <= _SURROGATES[1] for c in text):
        return text
    return "".join("�" if _SURROGATES[0] <= ord(c) <= _SURROGATES[1] else c for c in text)


def without_surrogates(value: JsonValue) -> JsonValue:
    """``value`` with every lone surrogate in its strings (keys included) replaced by
    U+FFFD, so it can be written as UTF-8. Decoding escaped JSON can produce them."""
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, list):
        return [without_surrogates(item) for item in value]
    if isinstance(value, dict):
        return {_clean_text(key): without_surrogates(item) for key, item in value.items()}
    return value


def without_secret(value: JsonValue, secret: str) -> JsonValue:
    """``value`` with every occurrence of ``secret`` in its strings (keys included)
    replaced by ``[redacted]``. An empty secret changes nothing."""
    if not secret:
        return value
    if isinstance(value, str):
        return value.replace(secret, "[redacted]")
    if isinstance(value, list):
        return [without_secret(item, secret) for item in value]
    if isinstance(value, dict):
        return {
            key.replace(secret, "[redacted]"): without_secret(item, secret)
            for key, item in value.items()
        }
    return value


def encode_attempts(attempts: Sequence[Attempt]) -> bytes:
    """The raw response bytes for ``attempts``."""
    for attempt in attempts:
        if attempt.outcome not in ATTEMPT_OUTCOMES:
            raise ValueError(f"unknown attempt outcome {attempt.outcome!r}")
    envelope: JsonValue = {
        "format": RAW_FORMAT,
        "attempts": [
            {"outcome": attempt.outcome, "body": without_surrogates(attempt.body)}
            for attempt in attempts
        ],
    }
    return json.dumps(envelope, ensure_ascii=False, allow_nan=False).encode("utf-8")


def decode_attempts(raw: bytes) -> list[Attempt] | None:
    """The attempts in ``raw`` when it is exactly the format above, else ``None`` (a
    raw response of another extractor, such as the fake or replay extractor)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or set(data) != {"format", "attempts"}:
        return None
    if data["format"] != RAW_FORMAT or not isinstance(data["attempts"], list):
        return None
    found: list[Attempt] = []
    for item in data["attempts"]:
        if not isinstance(item, dict) or set(item) != {"outcome", "body"}:
            return None
        outcome = item["outcome"]
        if not isinstance(outcome, str) or outcome not in ATTEMPT_OUTCOMES:
            return None
        found.append(Attempt(outcome, without_surrogates(item["body"])))
    return found
