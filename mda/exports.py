"""The inbound CSV export (WI-012, plan 5.13 with K35; ``docs/WEB.md``).

``inbound_csv(document_ids)`` gives the whole file: one row per line of every approved
inbound document. Everything is read in one ``read_snapshot`` and nothing is written.

* Which documents: the status approved is a condition of the query itself, with the asked
  document ids as a further one. The route is the decision's (its ``DecisionSnapshot``).
* What a row holds is what was approved: the decision (``decision_result``, which refuses a
  snapshot whose digests disagree), the document's ``Allocation`` rows, the approval's event,
  and the document's values, which the triggers keep as they were at the decision. Nothing
  is reconciled again and the ledger as it is now is not read: a later approval of the same
  order line changes no row (K35). The base unit and the order line's price are master data,
  which does not change after loading.
* An approval that ``mda.ledger`` could not have made (lines, links and allocations that do not
  match one to one, a blocked summary, no lines, a missing reason, an event of another
  snapshot) raises ``ExportRefused``: no file at all rather than one with a line missing.

Every cell goes through ``cell_text``. A number (an ``int`` or a ``Fraction``) is printed as
digits; any other value is text, from wherever it comes, and gets a ``'`` in front when a
spreadsheet could take it for a formula, also after characters it may drop. A value the
document has but that did not normalize is text too, whatever it looks like.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import astuple, dataclass, fields
from datetime import date
from fractions import Fraction
from typing import Final, assert_never

from django.db.models import BigAutoField
from django.utils import timezone
from mdcontract._types import is_blank_reason
from mdcontract.enums import DocStatus, Route, RuleId, SummaryState
from mdcontract.reconcile_result import Link, ReconcileResult, ReviewReason, line_key
from mdcontract.world import PurchaseOrderLine

from mda.canonical import decimal_fraction, decimal_text, int_text
from mda.master import master_snapshot
from mda.models import Allocation, Document, Event, EventText, EventType
from mda.normalize import (
    CodeValue,
    NormalizedField,
    NormalizedLine,
    Source,
    UnitValue,
    Verdict,
)
from mda.reconcile_inputs import MasterSnapshot, parse_po_line
from mda.review_inputs import decision_result, doc_inputs, read_snapshot

__all__ = [
    "INBOUND_COLUMNS",
    "MAX_DOCUMENT_ID",
    "ExportRefused",
    "InboundRow",
    "cell_text",
    "inbound_csv",
]

MAX_DOCUMENT_ID: Final = BigAutoField.MAX_BIGINT
"""The largest id a document can have."""


class ExportRefused(RuntimeError):
    """An approved document's stored rows do not fit together, so no file is made. The
    message names the document and holds no text of it."""


type Cell = str | int | Fraction


@dataclass(frozen=True, slots=True)
class InboundRow:
    """One line of an approved inbound document. The fields are 5.13's columns, in order."""

    doc_id: Cell
    doc_number: Cell
    issue_date: Cell
    supplier_biz_no: Cell
    supplier_name: Cell
    po_number: Cell
    po_line_no: Cell
    item_code: Cell
    doc_item_code: Cell
    item_name: Cell
    doc_unit: Cell
    doc_qty: Cell
    confirmed_qty: Cell
    base_unit: Cell
    confirmed_qty_base: Cell
    remaining_before_base: Cell
    over_qty_base: Cell
    doc_unit_price: Cell
    po_unit_price: Cell
    line_amount: Cell
    summary_state: Cell
    review_reasons: Cell
    approve_reason: Cell
    approved_by: Cell
    approved_at: Cell


INBOUND_COLUMNS: Final = tuple(column.name for column in fields(InboundRow))

# --- cells -----------------------------------------------------------------------------------

_NUMBER: Final = re.compile(r"-?[0-9]+(\.[0-9]+)?")
_FORMULA_START: Final = frozenset("=+-@")
_DROPPED: Final = frozenset({"Cc", "Cf"})
"""Control and format characters: no spreadsheet shows them and some drop them (LibreOffice a
NUL), after which the next character comes first."""


def _needs_guard(text: str) -> bool:
    """5.13: a sign first, or a tab or CR, looking past white space and dropped characters."""
    for character in text:
        if character in "\t\r" or character in _FORMULA_START:
            return True
        if not character.isspace() and unicodedata.category(character) not in _DROPPED:
            return False
    return False


def cell_text(value: Cell) -> str:
    """The text of one cell: the only way into the file. Only a number of the code's own is
    written as a number; every text gets the guard, whatever it looks like."""
    if not isinstance(value, str):
        number = int_text(value) if isinstance(value, int) else decimal_text(value)
        if _NUMBER.fullmatch(number) is not None:
            return number
        value = number
    return "'" + value if _needs_guard(value) else value


def _field(found: NormalizedField) -> Cell:
    """The value in use: normalized where it was read, as written (text) where it did not
    normalize, and empty where the document has none, it is covered, or its evidence is another
    value (5.4: not read; what the model wrote would pass for a number read)."""
    match found.verdict:
        case Verdict.ABSENT | Verdict.UNREADABLE | Verdict.EVIDENCE_MISMATCH:
            return ""
        case Verdict.MALFORMED:
            written = found.edit if found.source is Source.HUMAN else found.model_field.value
            return "" if written is None else written
        case Verdict.READ:
            pass
        case _:
            assert_never(found.verdict)
    value = found.value
    if value is None:  # pragma: no cover - a read field has a value
        raise ExportRefused(f"{found.path} was read without a value")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UnitValue):
        return value.raw if value.unit is None else value.unit
    if isinstance(value, CodeValue):
        return value.code
    return value


def _reason(reason: ReviewReason) -> str:
    rule = "" if reason.rule is None else reason.rule.value
    return f"{reason.code.value}:{rule}:{reason.line_id or ''}"


# --- rows ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Master:
    base_units: Mapping[str, str]
    po_lines: Mapping[str, PurchaseOrderLine]


def _master(master: MasterSnapshot) -> _Master:
    world = master.world
    return _Master(
        base_units={item.code: item.base_unit for item in world.items},
        po_lines={
            f"{order.number}#{int_text(line.line_no)}": line
            for order in world.purchase_orders
            for line in order.lines
        },
    )


@dataclass(frozen=True, slots=True)
class _Decided:
    """What is the same on every row of a document."""

    actor: str
    at: str
    reason: str


def _approval(document: Document, state: SummaryState) -> _Decided:
    events = list(
        Event.objects.select_related("snapshot").filter(
            document=document, type=EventType.APPROVED.value
        )[:2]
    )
    if len(events) != 1:
        raise ExportRefused(f"document {document.pk} is approved without its one approval event")
    (event,) = events
    if event.snapshot is None or event.snapshot.document_id != document.pk:
        raise ExportRefused(f"document {document.pk}: its approval event has another snapshot")
    reason = EventText.objects.filter(event=event).values_list("text", flat=True).first()
    if state is SummaryState.NEEDS_REVIEW and (reason is None or is_blank_reason(reason)):
        raise ExportRefused(f"document {document.pk} is approved without the reason it needs")
    return _Decided(
        actor=event.actor,
        at=timezone.localtime(event.ts).isoformat(timespec="seconds"),
        reason="" if reason is None else reason,
    )


def _paired(
    document: Document, lines: Mapping[str, NormalizedLine], result: ReconcileResult
) -> list[tuple[Link, Fraction]]:
    """Each link with the quantity allocated for it, in line order. An approved document has
    one link and one allocation for each of its lines (a line without a link blocks)."""
    allocated = {
        row.line_id: (row.po_line, row.qty_base)
        for row in Allocation.objects.filter(document=document)
    }
    linked = {link.line_id: (link.po_line, link.qty_base) for link in result.links}
    if allocated != linked or set(linked) != set(lines) or len(linked) != len(result.links):
        raise ExportRefused(
            f"document {document.pk}: its lines, links and allocations do not match"
        )
    return [
        (link, decimal_fraction(allocated[link.line_id][1]))
        for link in sorted(result.links, key=lambda link: line_key(link.line_id))
    ]


def _rows(document: Document, snapshot: MasterSnapshot, master: _Master) -> list[InboundRow]:
    result = decision_result(document)
    if result is None:
        raise ExportRefused(f"document {document.pk} is approved without a result")
    if result.route is not Route.INBOUND:
        return []
    state = result.summary.state
    doc = doc_inputs(document, snapshot).doc
    if state is SummaryState.BLOCKED or not doc.lines:
        raise ExportRefused(f"document {document.pk} is approved though it is blocked")
    lines = {line.line_id: line for line in doc.lines}
    items = {r.line_id: r.detail.item for r in result.line_rules if r.rule is RuleId.R5}
    approval = _approval(document, state)
    reasons = "; ".join(_reason(reason) for reason in result.summary.review_reasons)
    rows: list[InboundRow] = []
    for link, qty_base in _paired(document, lines, result):
        line = lines[link.line_id]
        item = items.get(link.line_id)
        order_line = parse_po_line(link.po_line)
        if (
            item is None
            or item not in master.base_units
            or order_line is None
            or link.po_line not in master.po_lines
            or link.confirmed_qty is None
        ):
            raise ExportRefused(f"document {document.pk}, line {link.line_id}: not a full link")
        remaining = decimal_fraction(link.remaining_before)
        rows.append(
            InboundRow(
                doc_id=document.pk,
                doc_number=_field(doc.header.doc_number),
                issue_date=_field(doc.header.issue_date),
                supplier_biz_no=_field(doc.header.supplier_biz_no),
                supplier_name=_field(doc.header.supplier_name),
                po_number=order_line[0],
                po_line_no=order_line[1],
                item_code=item,
                doc_item_code=_field(line.item_code),
                item_name=_field(line.item_name),
                doc_unit=_field(line.unit),
                doc_qty=_field(line.qty),
                confirmed_qty=decimal_fraction(link.confirmed_qty),
                base_unit=master.base_units[item],
                confirmed_qty_base=qty_base,
                remaining_before_base=remaining,
                over_qty_base=max(qty_base - remaining, Fraction(0)),
                doc_unit_price=_field(line.unit_price),
                po_unit_price=decimal_fraction(master.po_lines[link.po_line].unit_price),
                line_amount=_field(line.amount),
                summary_state=state.value,
                review_reasons=reasons,
                approve_reason=approval.reason,
                approved_by=approval.actor,
                approved_at=approval.at,
            )
        )
    return rows


def inbound_csv(document_ids: Collection[int] | None = None) -> bytes:
    """The export of the approved inbound documents, in upload order (all of them, or those
    among ``document_ids``): UTF-8 with a BOM, CRLF, every cell quoted, the header row always
    there. An id of a document that is not approved, or of none, adds nothing and is not
    reported. Raises ``ExportRefused``, ``mda.review_inputs.DecisionMissing`` or
    ``mda.master.MasterDataError``, and gives no file then."""
    with read_snapshot():
        approved = Document.objects.filter(status=DocStatus.APPROVED.value)
        if document_ids is not None:
            approved = approved.filter(pk__in=document_ids)
        snapshot = master_snapshot()
        master = _master(snapshot)
        rows = [
            row
            for document in approved.order_by("seq")
            for row in _rows(document, snapshot, master)
        ]
    out = io.StringIO(newline="")
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(INBOUND_COLUMNS)
    for row in rows:
        writer.writerow([cell_text(value) for value in astuple(row)])
    return out.getvalue().encode("utf-8-sig")
