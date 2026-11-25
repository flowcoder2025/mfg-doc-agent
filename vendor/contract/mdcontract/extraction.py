"""Extraction result shapes (FIELDS.md 5.1).

Two families:

* ``ExtractionResult`` / ``Line`` / ``Field``: the stored shape. ``visible.yaml``
  (layer 2) uses it too.
* ``ModelExtraction`` / ``ModelLine`` / ``ModelField``: the shape the model
  returns. It is the stored shape without ``line_id`` and ``bbox``. Its JSON
  Schema is the one sent to the provider, so these classes carry no defaults,
  no patterns, no length limits and no numeric bounds (T-CON 2).

Every key is required; a value that does not apply is ``null``.
``to_stored`` assigns line ids. Semantic checks live in ``semantic.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictInt, model_validator

from ._types import LINE_ID_PATTERN, LineId
from .enums import DocType, FieldStatus

SCHEMA_VERSION: Literal["1"] = "1"

HEADER_FIELDS: tuple[str, ...] = (
    "doc_number",
    "issue_date",
    "supplier_name",
    "supplier_biz_no",
    "buyer_name",
    "buyer_biz_no",
    "po_number",
    "due_date",
    "delivery_place",
    "supply_amount",
    "tax_amount",
    "total_amount",
)
"""Header field names, in the order of FIELDS.md."""

LINE_FIELDS: tuple[str, ...] = (
    "item_code",
    "item_name",
    "spec",
    "unit",
    "qty",
    "unit_price",
    "amount",
    "note",
)
"""Line field names, in the order of FIELDS.md."""

NUMBER_FIELDS: frozenset[str] = frozenset(
    {"qty", "unit_price", "amount", "supply_amount", "tax_amount", "total_amount"}
)
DATE_FIELDS: frozenset[str] = frozenset({"issue_date", "due_date"})
BIZ_NO_FIELDS: frozenset[str] = frozenset({"supplier_biz_no", "buyer_biz_no"})

_STRICT = ConfigDict(extra="forbid", frozen=True)


class BBox(BaseModel):
    """Evidence box in page pixels. Not requested from the model in v1."""

    model_config = _STRICT

    x0: int
    y0: int
    x1: int
    y1: int


class Field(BaseModel):
    """One extracted value (stored shape)."""

    model_config = _STRICT

    status: FieldStatus
    value: str | None
    evidence_text: str | None
    page: StrictInt | None
    bbox: BBox | None


class Header(BaseModel):
    """Header fields of a document (stored shape)."""

    model_config = _STRICT

    doc_number: Field
    issue_date: Field
    supplier_name: Field
    supplier_biz_no: Field
    buyer_name: Field
    buyer_biz_no: Field
    po_number: Field
    due_date: Field
    delivery_place: Field
    supply_amount: Field
    tax_amount: Field
    total_amount: Field


class Line(BaseModel):
    """One item line (stored shape). One item is one Line even if it spans two table rows."""

    model_config = _STRICT

    line_id: LineId
    page: StrictInt
    item_code: Field
    item_name: Field
    spec: Field
    unit: Field
    qty: Field
    unit_price: Field
    amount: Field
    note: Field


class ExtractionResult(BaseModel):
    """Stored extraction result. ``visible.yaml`` (layer 2) has this shape."""

    model_config = _STRICT

    schema_version: Literal["1"]
    doc_type: DocType
    header: Header
    lines: list[Line]

    @model_validator(mode="after")
    def _line_ids(self) -> ExtractionResult:
        problems = line_id_errors(self.lines)
        if problems:
            raise ValueError("; ".join(problems))
        return self


class ModelField(BaseModel):
    """One extracted value as the model returns it (no ``bbox``)."""

    model_config = _STRICT

    status: FieldStatus
    value: str | None
    evidence_text: str | None
    page: StrictInt | None


class ModelHeader(BaseModel):
    """Header fields as the model returns them."""

    model_config = _STRICT

    doc_number: ModelField
    issue_date: ModelField
    supplier_name: ModelField
    supplier_biz_no: ModelField
    buyer_name: ModelField
    buyer_biz_no: ModelField
    po_number: ModelField
    due_date: ModelField
    delivery_place: ModelField
    supply_amount: ModelField
    tax_amount: ModelField
    total_amount: ModelField


class ModelLine(BaseModel):
    """One item line as the model returns it (no ``line_id``)."""

    model_config = _STRICT

    page: StrictInt
    item_code: ModelField
    item_name: ModelField
    spec: ModelField
    unit: ModelField
    qty: ModelField
    unit_price: ModelField
    amount: ModelField
    note: ModelField


class ModelExtraction(BaseModel):
    """Extraction result as the model returns it. Lines come in document order."""

    model_config = _STRICT

    schema_version: Literal["1"]
    doc_type: DocType
    header: ModelHeader
    lines: list[ModelLine]


def make_line_id(page: int, index_in_page: int) -> str:
    """``p{page}-{n}`` where ``n`` counts Lines on that page from 1."""
    return f"p{page}-{index_in_page}"


def line_id_errors(lines: list[Line]) -> list[str]:
    """Line ids that differ from the ones ``to_stored`` would assign.

    Each line's id must be ``p{page}-{n}`` with its own ``page`` and its position among
    the lines of that page in list order. This also rules out duplicate ids. The stored
    shape (and therefore layer 2) enforces it; T-ANS 1 and the app's oracle reader rely
    on it.
    """
    problems: list[str] = []
    per_page: dict[int, int] = {}
    seen: set[str] = set()
    for position, line in enumerate(lines, start=1):
        index = per_page.get(line.page, 0) + 1
        per_page[line.page] = index
        expected = make_line_id(line.page, index)
        if line.line_id in seen:
            problems.append(f"line {position}: duplicate line_id {line.line_id}")
        seen.add(line.line_id)
        if line.line_id != expected:
            problems.append(
                f"line {position}: line_id {line.line_id} but page {line.page} "
                f"and order give {expected}"
            )
    return problems


def _stored_field(field: ModelField) -> Field:
    return Field(
        status=field.status,
        value=field.value,
        evidence_text=field.evidence_text,
        page=field.page,
        bbox=None,
    )


def to_stored(model: ModelExtraction) -> ExtractionResult:
    """Convert the model's output to the stored shape.

    Lines keep the model's order. Each line gets ``line_id`` from its page and
    its position among the lines of that page (both from 1). Every ``bbox``
    is ``null``.

    Run ``semantic.semantic_errors`` on the result before storing it; a line page
    beyond the document's page count is caught there. A line page below 1 cannot form
    a line id: ``to_stored`` raises ``ValueError`` for it, and the app treats that like
    any malformed response.
    """
    bad_pages = [line.page for line in model.lines if line.page < 1]
    if bad_pages:
        raise ValueError(f"line page below 1: {bad_pages}")
    per_page: dict[int, int] = {}
    lines: list[Line] = []
    for model_line in model.lines:
        index = per_page.get(model_line.page, 0) + 1
        per_page[model_line.page] = index
        fields = {name: _stored_field(getattr(model_line, name)) for name in LINE_FIELDS}
        lines.append(
            Line.model_validate(
                {"line_id": make_line_id(model_line.page, index), "page": model_line.page} | fields
            )
        )
    header = Header.model_validate(
        {name: _stored_field(getattr(model.header, name)) for name in HEADER_FIELDS}
    )
    return ExtractionResult(
        schema_version=model.schema_version,
        doc_type=model.doc_type,
        header=header,
        lines=lines,
    )


@dataclass(frozen=True)
class FieldPath:
    """A parsed ``FieldEdit.path``: ``header.<field>`` or ``line:<line_id>.<field>``."""

    field: str
    line_id: str | None

    def __str__(self) -> str:
        if self.line_id is None:
            return f"header.{self.field}"
        return f"line:{self.line_id}.{self.field}"


_HEADER_PATH = re.compile(r"^header\.([a-z_]+)$")
_LINE_PATH = re.compile(r"^line:(" + LINE_ID_PATTERN[1:-1] + r")\.([a-z_]+)$")


def parse_field_path(path: str) -> FieldPath:
    """Parse a ``FieldEdit.path``. Raises ``ValueError`` on any other form.

    The whole text must match (``fullmatch``): a trailing newline is another form.
    """
    header_match = _HEADER_PATH.fullmatch(path)
    if header_match is not None:
        name = header_match.group(1)
        if name not in HEADER_FIELDS:
            raise ValueError(f"unknown header field in path {path!r}")
        return FieldPath(field=name, line_id=None)
    line_match = _LINE_PATH.fullmatch(path)
    if line_match is not None:
        line_id, name = line_match.group(1), line_match.group(2)
        if name not in LINE_FIELDS:
            raise ValueError(f"unknown line field in path {path!r}")
        return FieldPath(field=name, line_id=line_id)
    raise ValueError(f"field path must be header.<field> or line:<line_id>.<field>: {path!r}")
