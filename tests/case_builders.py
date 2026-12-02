"""Helpers for the tests of master data, the review writes, the inputs from the database and
``mda run-case``: documents read through the job layer with a given extraction result, and
case input folders written under ``tmp_path`` (no stored fixtures; the files are written
with ``yaml.safe_dump`` the way a measurement command would).

The world is ``tests.reconcile_builders.world()`` (made-up names and numbers). The initial
state adds ``PO-1001`` (A, EX-100, 100 EA at 1,000), the purchase order the default delivery
note of ``tests.extraction_builders`` names.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

import yaml
from mdcontract.case import InitialState
from mdcontract.enums import DocType
from mdcontract.extraction import HEADER_FIELDS, ExtractionResult
from pydantic import JsonValue

from mda.config import parse_config
from mda.digest import page_list_sha256
from mda.jobs import run_pending, upload, worker_lock
from mda.models import Document
from mda.pages import UploadFile
from mda.run_case import GivenResult
from tests.extraction_builders import absent, extraction, header
from tests.reconcile_builders import A, order_row, po_line_row
from tests.samples import png

FAKE: Final = parse_config({"extractor": "fake"})

PO_1001: Final = order_row(
    "PO-1001", A, "2026-10-20", [po_line_row(1, "EX-100", "EA", "100", "1000")]
)
INITIAL: Final = InitialState.model_validate({"purchase_orders": [PO_1001], "price_lists": []})


def other_doc() -> ExtractionResult:
    """A document that is not a target: kind other, nothing read, no line (the semantic
    check refuses an ``other`` with a read field or a line)."""
    return extraction(
        header(**{name: absent() for name in HEADER_FIELDS}), [], doc_type=DocType.OTHER
    )


def page(shade: int = 0) -> bytes:
    """A small page image (it fits the page box, so it is stored as uploaded)."""
    return png((400, 560), shade)


def read_given(
    result: ExtractionResult, pages: Sequence[bytes] | None = None, shade: int = 0
) -> Document:
    """Upload ``pages`` (one page of ``shade`` by default) and read them with ``result``
    through the job layer, as ``run-case --oracle`` does."""
    data = list(pages) if pages is not None else [page(shade)]
    document = upload(
        [UploadFile(f"p{n}.png", item) for n, item in enumerate(data, 1)], actor="tester"
    )
    given = GivenResult(result, result.model_dump_json().encode(), page_list_sha256(data))
    with worker_lock() as lock:
        run_pending(lock, given, FAKE)
    return Document.objects.get(pk=document.pk)


def write_case(
    root: Path,
    *,
    steps: Sequence[Mapping[str, JsonValue]],
    pages: Mapping[str, Sequence[bytes]],
    initial: Mapping[str, JsonValue] | None = None,
    oracle: Mapping[str, ExtractionResult] | None = None,
    case_id: str = "k7x2m9",
) -> tuple[Path, Path | None]:
    """A case input folder (``case_input.yaml``, ``docs/<doc_id>/p<n>.png``) and, when
    ``oracle`` is given, an oracle folder (``<doc_id>.json``). Returns both paths."""
    folder = root / "case"
    for doc, doc_pages in pages.items():
        target = folder / "docs" / doc
        target.mkdir(parents=True)
        for number, data in enumerate(doc_pages, 1):
            (target / f"p{number}.png").write_bytes(data)
    state: Mapping[str, JsonValue] = INITIAL.model_dump(mode="json") if initial is None else initial
    content = {"case_id": case_id, "initial_state": dict(state), "steps": [dict(s) for s in steps]}
    (folder / "case_input.yaml").write_text(
        yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    if oracle is None:
        return folder, None
    oracle_dir = root / "oracle"
    oracle_dir.mkdir()
    for doc, result in oracle.items():
        (oracle_dir / f"{doc}.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return folder, oracle_dir
