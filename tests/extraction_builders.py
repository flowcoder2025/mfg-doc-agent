"""Build extraction results by hand for the normalization and check tests.

The default document is a one-line delivery note whose values are all read and consistent:
60 EA x 1,000 = 60,000; supply 60,000, tax 6,000, total 66,000. Names and numbers are
made up (the business numbers are the contract examples' fictional ones).
"""

from collections.abc import Mapping

from mdcontract.enums import DocType, FieldStatus
from mdcontract.extraction import ExtractionResult, Field, Header, Line

UNIT_ALIASES: dict[str, str] = {
    "EA": "EA",
    "ea": "EA",
    "개": "EA",
    "PCS": "EA",
    "BOX": "BOX",
    "박스": "BOX",
}


def read(value: str) -> Field:
    """A read field whose evidence text is the value itself."""
    return Field(status=FieldStatus.READ, value=value, evidence_text=value, page=1, bbox=None)


def read_ev(value: str | None, evidence: str | None) -> Field:
    """A read field with its own evidence text (either may be null, as the shape allows)."""
    return Field(status=FieldStatus.READ, value=value, evidence_text=evidence, page=1, bbox=None)


def absent() -> Field:
    return Field(status=FieldStatus.ABSENT, value=None, evidence_text=None, page=None, bbox=None)


def unreadable() -> Field:
    return Field(status=FieldStatus.UNREADABLE, value=None, evidence_text=None, page=1, bbox=None)


def header(**fields: Field) -> Header:
    base: dict[str, Field] = {
        "doc_number": read("TS-2611-06"),
        "issue_date": read("2026-11-13"),
        "supplier_name": read("예시금속"),
        "supplier_biz_no": read("214-86-12345"),
        "buyer_name": read("예시정밀 주식회사"),
        "buyer_biz_no": read("105-81-23456"),
        "po_number": read("PO-1001"),
        "due_date": absent(),
        "delivery_place": absent(),
        "supply_amount": read_ev("60000", "60,000"),
        "tax_amount": read_ev("6000", "6,000"),
        "total_amount": read_ev("66000", "66,000"),
    }
    return Header.model_validate(base | fields)


def line(page: int = 1, index: int = 1, **fields: Field) -> Line:
    return line_from(fields, page, index)


def line_from(fields: Mapping[str, Field], page: int = 1, index: int = 1) -> Line:
    """A line with ``fields`` replacing the defaults."""
    base: dict[str, Field] = {
        "item_code": read("EX-100"),
        "item_name": read("브래킷"),
        "spec": read("SUS304 2T"),
        "unit": read("EA"),
        "qty": read("60"),
        "unit_price": read_ev("1000", "1,000"),
        "amount": read_ev("60000", "60,000"),
        "note": absent(),
    }
    return Line.model_validate({"line_id": f"p{page}-{index}", "page": page} | base | dict(fields))


def extraction(
    head: Header | None = None,
    lines: list[Line] | None = None,
    doc_type: DocType = DocType.DELIVERY_NOTE,
) -> ExtractionResult:
    return ExtractionResult(
        schema_version="1",
        doc_type=doc_type,
        header=header() if head is None else head,
        lines=[line()] if lines is None else lines,
    )
