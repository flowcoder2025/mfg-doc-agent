"""The CSV exports (plan 5.13 with K35, K56; ``docs/WEB.md``).

``inbound_csv(document_ids)`` and ``outbound_csv(document_ids)`` each give a whole file: one row
per line of every approved document of that route. Everything is read in one ``read_snapshot``
and nothing is written.

* Which documents: the status approved is a condition of the query itself, with the asked
  document ids as a further one. The route is the decision's (its ``DecisionSnapshot``); a
  document of the other route is left out, an approved one that is not a target is refused.
* What a row holds is what was approved: the decision (``decision_result``, which refuses a
  snapshot whose digests disagree), the document's ``Allocation`` rows, the approval's event,
  and the document's values, which the triggers keep as they were at the decision. Nothing
  is reconciled again and the ledger as it is now is not read: a later approval of the same
  order line changes no row (K35). The base units, conversions, order prices and price lists
  are master data, which does not change after loading.
* The document's values are normalized again by the code as it is now. ``values_as_decided``
  compares them with the hash the decision kept: when they differ, a person approved other
  values than the file would hold, and there is no file.
* An approval that ``mda.ledger`` could not have made (inbound: lines, links and allocations
  that do not match one to one; outbound: any link or allocation, a line whose item or unit is
  not settled, no customer, a quantity not read or 0; both: a blocked summary, no lines, a
  missing reason, an event of another snapshot) raises ``ExportRefused``: no file at all rather
  than one with a line missing.

Every cell goes through ``cell_text``. A number (an ``int`` or a ``Fraction``) is printed as
digits; any other value is text, from wherever it comes, and gets a ``'`` in front when a
spreadsheet could take it for a formula, also after characters it may drop. A value the
document has but that did not normalize is text too, whatever it looks like.

The numbers of an outbound row come from ``mda.exports_draft.draft_line``, which the review
screen calls too.

This module names nothing that reconciles or adds up the ledger
(``tools/repo_rules/export_sources.py``).
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import astuple, dataclass, fields
from datetime import date
from fractions import Fraction
from typing import Final, assert_never

from django.db.models import BigAutoField
from django.utils import timezone
from mdcontract._types import is_blank_reason
from mdcontract.enums import DocStatus, Route, RuleId, RuleResult, SummaryState
from mdcontract.reconcile_result import (
    LineRule,
    Link,
    Rational,
    ReconcileResult,
    ReviewReason,
    line_key,
)
from mdcontract.world import PriceList, PurchaseOrderLine

from mda.canonical import decimal_fraction, decimal_text, int_text, sha256_json
from mda.exports_draft import DraftLine, Units, customer_of, draft_line, lines_in_order, units_of
from mda.master import master_snapshot
from mda.models import Allocation, Document, Event, EventText, EventType
from mda.normalize import (
    CodeValue,
    NormalizedDoc,
    NormalizedField,
    NormalizedLine,
    Source,
    UnitValue,
    Verdict,
)
from mda.reconcile_inputs import MasterSnapshot, doc_canonical, parse_po_line
from mda.review_inputs import decision_result, doc_inputs, read_snapshot

__all__ = [
    "INBOUND_COLUMNS",
    "MAX_DOCUMENT_ID",
    "OUTBOUND_COLUMNS",
    "ExportRefused",
    "InboundRow",
    "OutboundRow",
    "cell_text",
    "inbound_csv",
    "outbound_csv",
    "values_as_decided",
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


@dataclass(frozen=True, slots=True)
class OutboundRow:
    """One line of an approved customer's order. The fields are 5.13's columns, in order (K56).
    The customer's columns are the document's buyer."""

    doc_id: Cell
    doc_number: Cell
    issue_date: Cell
    customer_biz_no: Cell
    customer_name: Cell
    line_no: Cell
    item_code: Cell
    customer_item_code: Cell
    item_name: Cell
    spec: Cell
    unit: Cell
    qty: Cell
    base_unit: Cell
    qty_base: Cell
    doc_unit_price: Cell
    list_unit_price: Cell
    amount: Cell
    due_date: Cell
    delivery_place: Cell
    summary_state: Cell
    review_reasons: Cell
    approve_reason: Cell
    approved_by: Cell
    approved_at: Cell


OUTBOUND_COLUMNS: Final = tuple(column.name for column in fields(OutboundRow))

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


# --- a decided document ----------------------------------------------------------------------


def values_as_decided(doc: NormalizedDoc, result: ReconcileResult) -> bool:
    """Whether a decided document's values, normalized by the code as it is now, are the ones
    the decision was made on (``input_hashes.doc``). ``doc_canonical`` holds every value the
    exports and the screen print."""
    return sha256_json(doc_canonical(doc)) == result.input_hashes.doc


@dataclass(frozen=True, slots=True)
class _Master:
    units: Units
    po_lines: Mapping[str, PurchaseOrderLine]
    price_lists: Sequence[PriceList]


def _master(master: MasterSnapshot) -> _Master:
    world = master.world
    return _Master(
        units=units_of(world),
        po_lines={
            f"{order.number}#{int_text(line.line_no)}": line
            for order in world.purchase_orders
            for line in order.lines
        },
        price_lists=world.price_lists,
    )


@dataclass(frozen=True, slots=True)
class _Approval:
    actor: str
    at: str
    reason: str


def _approval(document: Document, state: SummaryState) -> _Approval:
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
    return _Approval(
        actor=event.actor,
        at=timezone.localtime(event.ts).isoformat(timespec="seconds"),
        reason="" if reason is None else reason,
    )


@dataclass(frozen=True, slots=True)
class _Decided:
    """An approved document: its decision and its values, checked against each other."""

    document: Document
    result: ReconcileResult
    doc: NormalizedDoc
    reasons: str
    approval: _Approval


def _decided(document: Document, route: Route, snapshot: MasterSnapshot) -> _Decided | None:
    """An approved document of ``route``, or None when it was decided on the other route."""
    result = decision_result(document)
    if result is None:
        raise ExportRefused(f"document {document.pk} is approved without a result")
    if result.route is Route.NOT_TARGET:
        raise ExportRefused(f"document {document.pk} is approved though it is not_target")
    if result.route is not route:
        return None
    doc = doc_inputs(document, snapshot).doc
    if not values_as_decided(doc, result):
        raise ExportRefused(
            f"document {document.pk}: its values are read otherwise now than when it was approved"
        )
    state = result.summary.state
    if state is SummaryState.BLOCKED:
        raise ExportRefused(f"document {document.pk} is approved though it is blocked")
    if not doc.lines:
        raise ExportRefused(f"document {document.pk} is approved though it has no lines")
    return _Decided(
        document=document,
        result=result,
        doc=doc,
        reasons="; ".join(_reason(reason) for reason in result.summary.review_reasons),
        approval=_approval(document, state),
    )


# --- inbound rows ----------------------------------------------------------------------------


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


def _inbound_rows(decided: _Decided, master: _Master) -> list[InboundRow]:
    document, doc, result = decided.document, decided.doc, decided.result
    lines = {line.line_id: line for line in doc.lines}
    items = {r.line_id: r.detail.item for r in result.line_rules if r.rule is RuleId.R5}
    rows: list[InboundRow] = []
    for link, qty_base in _paired(document, lines, result):
        line = lines[link.line_id]
        item = items.get(link.line_id)
        order_line = parse_po_line(link.po_line)
        if (
            item is None
            or item not in master.units.base_units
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
                base_unit=master.units.base_units[item],
                confirmed_qty_base=qty_base,
                remaining_before_base=remaining,
                over_qty_base=max(qty_base - remaining, Fraction(0)),
                doc_unit_price=_field(line.unit_price),
                po_unit_price=decimal_fraction(master.po_lines[link.po_line].unit_price),
                line_amount=_field(line.amount),
                summary_state=result.summary.state.value,
                review_reasons=decided.reasons,
                approve_reason=decided.approval.reason,
                approved_by=decided.approval.actor,
                approved_at=decided.approval.at,
            )
        )
    return rows


# --- outbound rows ---------------------------------------------------------------------------

_RATIONAL_LIMIT: Final = 10**500
"""``mda.reconcile`` leaves a price per base unit out of a rule's detail when its numerator or
denominator has more than 500 digits (``RATIONAL_MAX_DIGITS``)."""


def _as_in_detail(value: Fraction) -> Rational | None:
    if value.numerator >= _RATIONAL_LIMIT or value.denominator >= _RATIONAL_LIMIT:
        return None
    return Rational(num=int_text(value.numerator), den=int_text(value.denominator))


def _check_list_price(
    where: str, s9: LineRule, line: NormalizedLine, issued: date | None, draft: DraftLine
) -> None:
    """What S9 found at the decision must agree with the price list row picked now."""
    base = draft.row_price_base
    reference = s9.detail.ref_unit_price_base
    match s9.result:
        case RuleResult.HUMAN:
            agrees = draft.row is None and reference is None
        case RuleResult.NA if reference is None:
            # Without an issue date no row is looked for. Without the document's price S9 did
            # not look, and the row may be there or not.
            agrees = issued is None or line.unit_price.as_number() is None
        case RuleResult.MATCH | RuleResult.WITHIN | RuleResult.MISMATCH | RuleResult.NA:
            agrees = base is not None and _as_in_detail(base) == reference
        case _:
            assert_never(s9.result)
    if not agrees:
        raise ExportRefused(f"{where}: the price list does not give what S9 was decided on")


def _outbound_rows(decided: _Decided, master: _Master) -> list[OutboundRow]:
    document, doc, result = decided.document, decided.doc, decided.result
    head = doc.header
    if result.links or Allocation.objects.filter(document=document).exists():
        raise ExportRefused(f"document {document.pk}: a customer's order has links or allocations")
    if customer_of(doc, result) is None:
        raise ExportRefused(f"document {document.pk}: its customer is not settled")
    issued = head.issue_date.as_date()
    s9_of = {rule.line_id: rule for rule in result.line_rules if rule.rule is RuleId.S9}
    rows: list[OutboundRow] = []
    for number, line in enumerate(lines_in_order(doc), 1):
        where = f"document {document.pk}, line {line.line_id}"
        draft = draft_line(doc, line, result, master.units, master.price_lists)
        if draft.item is None or draft.unit is None:
            raise ExportRefused(f"{where}: its item or its unit is not settled")
        if draft.qty is None or draft.qty == 0:
            raise ExportRefused(f"{where}: its quantity is not read or 0")
        if draft.qty_base is None or draft.base_unit is None:
            raise ExportRefused(f"{where}: its unit has no conversion")
        s9 = s9_of.get(line.line_id)
        if s9 is None:
            raise ExportRefused(f"{where}: S9 has no result")
        _check_list_price(where, s9, line, issued, draft)
        rows.append(
            OutboundRow(
                doc_id=document.pk,
                doc_number=_field(head.doc_number),
                issue_date=_field(head.issue_date),
                customer_biz_no=_field(head.buyer_biz_no),
                customer_name=_field(head.buyer_name),
                line_no=number,
                item_code=draft.item,
                customer_item_code=_field(line.item_code),
                item_name=_field(line.item_name),
                spec=_field(line.spec),
                unit=draft.unit,
                qty=draft.qty,
                base_unit=draft.base_unit,
                qty_base=draft.qty_base,
                doc_unit_price=_field(line.unit_price),
                list_unit_price="" if draft.list_price is None else draft.list_price,
                amount=_field(line.amount),
                due_date=_field(head.due_date),
                delivery_place=_field(head.delivery_place),
                summary_state=result.summary.state.value,
                review_reasons=decided.reasons,
                approve_reason=decided.approval.reason,
                approved_by=decided.approval.actor,
                approved_at=decided.approval.at,
            )
        )
    return rows


# --- the files -------------------------------------------------------------------------------


def _csv[Row: (InboundRow, OutboundRow)](
    route: Route,
    columns: Sequence[str],
    rows_of: Callable[[_Decided, _Master], list[Row]],
    document_ids: Collection[int] | None,
) -> bytes:
    """The export of the approved documents of ``route``, in upload order (all of them, or those
    among ``document_ids``): UTF-8 with a BOM, CRLF, every cell quoted, the header row always
    there. An id of a document that is not approved, of the other route, or of none, adds
    nothing and is not reported."""
    with read_snapshot():
        approved = Document.objects.filter(status=DocStatus.APPROVED.value)
        if document_ids is not None:
            approved = approved.filter(pk__in=document_ids)
        snapshot = master_snapshot()
        master = _master(snapshot)
        rows: list[Row] = []
        for document in approved.order_by("seq"):
            decided = _decided(document, route, snapshot)
            if decided is not None:
                rows += rows_of(decided, master)
    out = io.StringIO(newline="")
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([cell_text(value) for value in astuple(row)])
    return out.getvalue().encode("utf-8-sig")


def inbound_csv(document_ids: Collection[int] | None = None) -> bytes:
    """The approved inbound documents (``_csv``). Raises ``ExportRefused``,
    ``mda.review_inputs.DecisionMissing`` or ``mda.master.MasterDataError``, and gives no file
    then."""
    return _csv(Route.INBOUND, INBOUND_COLUMNS, _inbound_rows, document_ids)


def outbound_csv(document_ids: Collection[int] | None = None) -> bytes:
    """The approved customers' orders (``_csv``), as drafts to register. Raises what
    ``inbound_csv`` raises."""
    return _csv(Route.OUTBOUND, OUTBOUND_COLUMNS, _outbound_rows, document_ids)
