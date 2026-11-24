"""The replay extractor: stored real responses, found by the hash of the pages.

Store format (docs/REPLAY.md): one file per response, ``<store>/<key>.json``,
where ``key`` is ``replay_key(pages)`` for the page images the extractor
receives. The file holds the format version, the key, each page's SHA-256, the
provider layer's classification of the response (``outcome``: success, or the
failure kind such as refusal or truncated, with ``detail``), the JSON text the
model returned (``model_output_text``, verbatim), the provider's original
response (opaque JSON), ``usage`` and ``provider_meta``.

A record classified as a failure is returned as that failure before its text is
read, with the raw response, usage and metadata. A success record's
``model_output_text`` goes through the shared post-processing
(``mda.extract.finish``). A missing response is a ``provider_error`` failure ("no
stored response"). The replay extractor is for tests and demonstrations, never a
measured configuration (plan 5.1).
"""

import json
from enum import StrEnum
from pathlib import Path
from typing import Literal

from mdcontract.enums import FailureKind
from pydantic import BaseModel, ConfigDict, JsonValue, StrictInt, ValidationError

from mda.digest import page_list_sha256, sha256_hex
from mda.extract import ExtractOptions, ExtractOutcome, Failure, ProviderMeta
from mda.extract.finish import outcome_from_model_output

REPLAY_FORMAT: Literal[2] = 2
NO_STORED_RESPONSE = "no stored response"


class RecordedOutcome(StrEnum):
    """How the provider layer classified a stored response (WI-008 decides it from
    the provider's answer, for example its stop reason). ``interrupted`` is the
    worker's own kind and is not recorded."""

    SUCCESS = "success"
    TIMEOUT = "timeout"
    MALFORMED = "malformed"
    REFUSAL = "refusal"
    TRUNCATED = "truncated"
    PROVIDER_ERROR = "provider_error"


def replay_key(pages: list[bytes]) -> str:
    """The store key of a list of page images: ``mda.digest.page_list_sha256``."""
    return page_list_sha256(pages)


class ReplayProviderMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_host: str
    model_id: str
    request_id: str | None


class ReplayRecord(BaseModel):
    """One stored response (``<store>/<key>.json``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    format_version: Literal[2]
    key: str
    page_sha256: list[str]
    outcome: RecordedOutcome
    detail: str | None
    model_output_text: str
    raw_response: JsonValue
    usage: dict[str, StrictInt] | None
    provider_meta: ReplayProviderMeta | None


def record_path(store_dir: Path, key: str) -> Path:
    return store_dir / f"{key}.json"


def make_record(
    pages: list[bytes],
    outcome: RecordedOutcome,
    model_output_text: str,
    raw_response: JsonValue,
    usage: dict[str, int] | None,
    provider_meta: ProviderMeta | None,
    detail: str | None = None,
) -> ReplayRecord:
    """A record for ``pages`` (WI-008 writes the store with this and ``write_record``).

    ``outcome`` is the provider layer's classification of the response: success,
    or the failure kind it saw (refusal, truncated and so on)."""
    meta = (
        None
        if provider_meta is None
        else ReplayProviderMeta(
            provider_host=provider_meta.provider_host,
            model_id=provider_meta.model_id,
            request_id=provider_meta.request_id,
        )
    )
    return ReplayRecord(
        format_version=REPLAY_FORMAT,
        key=replay_key(pages),
        page_sha256=[sha256_hex(page) for page in pages],
        outcome=outcome,
        detail=detail,
        model_output_text=model_output_text,
        raw_response=raw_response,
        usage=usage,
        provider_meta=meta,
    )


def write_record(store_dir: Path, record: ReplayRecord) -> Path:
    path = record_path(store_dir, record.key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


class ReplayExtractor:
    """Answers from the store folder given to the constructor."""

    def __init__(self, store_dir: Path) -> None:
        self._store_dir = store_dir

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        key = replay_key(pages)
        path = record_path(self._store_dir, key)
        if not path.is_file():
            return Failure(FailureKind.PROVIDER_ERROR, f"{NO_STORED_RESPONSE} for key {key}", None)
        try:
            record = ReplayRecord.model_validate_json(path.read_bytes())
        except (OSError, ValidationError) as error:
            return Failure(
                FailureKind.PROVIDER_ERROR,
                f"stored response for key {key} unreadable: {error}",
                None,
            )
        hashes = [sha256_hex(page) for page in pages]
        if record.key != key or record.page_sha256 != hashes:
            return Failure(
                FailureKind.PROVIDER_ERROR,
                f"stored response for key {key} names other pages",
                None,
            )
        # A record without a raw response gives empty bytes: the worker does not
        # store a success without one.
        raw = (
            b""
            if record.raw_response is None
            else json.dumps(record.raw_response, ensure_ascii=False).encode("utf-8")
        )
        usage = None if record.usage is None else dict(record.usage)
        stored = record.provider_meta
        meta = (
            None
            if stored is None
            else ProviderMeta(stored.provider_host, stored.model_id, stored.request_id)
        )
        if record.outcome is not RecordedOutcome.SUCCESS:
            kind = FailureKind(record.outcome.value)
            detail = record.detail or f"recorded {kind.value} response"
            return Failure(kind, detail, raw or None, usage, meta)
        return outcome_from_model_output(record.model_output_text, len(pages), raw, usage, meta)
