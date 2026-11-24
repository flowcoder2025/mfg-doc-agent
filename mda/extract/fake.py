"""The fake extractor: outcomes chosen in advance, and a record of its inputs.

For tests (T-JOB 2, 6, G5) and for running ``mda extract-batch`` or the worker
without a model (``"extractor": "fake"`` in the config file, docs/JOBS.md). It
never makes a network call.

The outcome of a call is, in this order: the next item of ``queue`` (each used
once), the entry of ``by_pages`` for ``replay_key(pages)``, or ``default``. The
keys of ``by_pages`` must be page-list hashes (64 lowercase hex digits): a file
name, a path or any other text is refused when the extractor is made.
``success`` and ``other`` produce model text and run it through the shared
post-processing, as do ``malformed`` (text that is not JSON) and ``semantic`` (a
valid shape with a semantic error). ``timeout``, ``refusal``, ``truncated`` and
``provider_error`` are returned as failures of that kind directly.

Every call appends a ``FakeCall`` with exactly the arguments received to
``received``. The class has ``__slots__``, so nothing can be attached to an
instance on the side.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from mdcontract.enums import DocType, FailureKind, FieldStatus
from mdcontract.extraction import HEADER_FIELDS, LINE_FIELDS, SCHEMA_VERSION
from pydantic import JsonValue

from mda.digest import is_sha256_hex
from mda.extract import ExtractOptions, ExtractOutcome, Failure, ProviderMeta
from mda.extract.finish import outcome_from_model_output
from mda.extract.replay import replay_key

FAKE_HOST = "fake.invalid"
FAKE_MODEL = "fake"


class FakeOutcome(StrEnum):
    SUCCESS = "success"
    OTHER = "other"
    MALFORMED = "malformed"
    SEMANTIC = "semantic"
    TIMEOUT = "timeout"
    REFUSAL = "refusal"
    TRUNCATED = "truncated"
    PROVIDER_ERROR = "provider_error"


@dataclass(frozen=True, slots=True)
class FakeCall:
    pages: list[bytes]
    opts: ExtractOptions


def _absent() -> dict[str, JsonValue]:
    return {"status": FieldStatus.ABSENT.value, "value": None, "evidence_text": None, "page": None}


def _read(value: str, page: int) -> dict[str, JsonValue]:
    return {"status": FieldStatus.READ.value, "value": value, "evidence_text": value, "page": page}


def model_text(doc_type: DocType, page_count: int, label: str) -> str:
    """Model output text: for a delivery note or purchase order, a document number
    and one line per page with an item name; for ``other``, nothing read."""
    header: dict[str, JsonValue] = {name: _absent() for name in HEADER_FIELDS}
    lines: list[JsonValue] = []
    if doc_type is not DocType.OTHER:
        header["doc_number"] = _read(f"FAKE-{label}", 1)
        for page in range(1, page_count + 1):
            line: dict[str, JsonValue] = {"page": page}
            line.update({name: _absent() for name in LINE_FIELDS})
            line["item_name"] = _read(f"fake item {page}", page)
            lines.append(line)
    data: dict[str, JsonValue] = {
        "schema_version": SCHEMA_VERSION,
        "doc_type": doc_type.value,
        "header": header,
        "lines": lines,
    }
    return json.dumps(data, ensure_ascii=False)


def _semantic_text(label: str) -> str:
    data = json.loads(model_text(DocType.DELIVERY_NOTE, 1, label))
    data["header"]["doc_number"]["value"] = None
    return json.dumps(data, ensure_ascii=False)


class FakeExtractor:
    __slots__ = ("_by_pages", "_default", "_queue", "received")

    def __init__(
        self,
        default: FakeOutcome = FakeOutcome.SUCCESS,
        by_pages: Mapping[str, FakeOutcome] | None = None,
        queue: Sequence[FakeOutcome] = (),
    ) -> None:
        table = dict(by_pages or {})
        for key in table:
            if not is_sha256_hex(key):
                raise ValueError(
                    f"fake outcome key {key!r} is not a page-list hash (64 lowercase hex digits)"
                )
        self._default = default
        self._by_pages = table
        self._queue = list(queue)
        self.received: list[FakeCall] = []

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        self.received.append(FakeCall(pages, opts))
        key = replay_key(pages)
        queued = self._queue.pop(0) if self._queue else None
        outcome = self._by_pages.get(key, self._default) if queued is None else queued
        label = key[:8]
        meta = ProviderMeta(FAKE_HOST, FAKE_MODEL, f"fake-{len(self.received)}")
        usage = {"input_tokens": 0, "output_tokens": 0}
        match outcome:
            case FakeOutcome.SUCCESS:
                hint = opts.doc_type_hint
                kind = DocType.DELIVERY_NOTE if hint is None else hint
                text = model_text(kind, len(pages), label)
            case FakeOutcome.OTHER:
                text = model_text(DocType.OTHER, len(pages), label)
            case FakeOutcome.MALFORMED:
                text = '{"schema_version": "1", "doc_type": '
            case FakeOutcome.SEMANTIC:
                text = _semantic_text(label)
            case FakeOutcome.TIMEOUT:
                return Failure(FailureKind.TIMEOUT, "fake timeout", None, None, meta)
            case FakeOutcome.REFUSAL:
                raw = b'{"fake": "refusal"}'
                return Failure(FailureKind.REFUSAL, "fake refusal", raw, usage, meta)
            case FakeOutcome.TRUNCATED:
                raw = b'{"fake": "truncated"}'
                return Failure(FailureKind.TRUNCATED, "fake truncated response", raw, usage, meta)
            case FakeOutcome.PROVIDER_ERROR:
                return Failure(FailureKind.PROVIDER_ERROR, "fake provider error", None, None, meta)
            case _:
                assert_never(outcome)
        return outcome_from_model_output(text, len(pages), text.encode("utf-8"), usage, meta)
