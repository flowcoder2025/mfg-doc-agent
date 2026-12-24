"""What the screens show, read from the database (WI-012, plan 5.12; ``docs/WEB.md``).

``review_screen(document_id)`` and ``inbox_screen(page)`` each read everything they return
inside one ``mda.review_inputs.read_snapshot``: the values a person sees, and the
``row_version``, digest and extraction version the forms send back, are of one point in time
even while a worker or another person writes. The views (``mda/web/views.py``) and the
templates make no query of their own; they get the frozen values below.

Nothing here decides a rule. Results, candidates, links, the remaining quantity and a linked
line's confirmed quantity come from the document's ``ReconcileResult`` (``review_view``); a
line without a link gets its confirmed quantity from the function the reconciliation uses
(``mda.reconcile.confirmed_quantity``). What the reconciliation does not carry is looked up in
the master data (the ordered quantity, the initial receipt, the order's price) and in the
allocations (``allocated_sums``, ``po_line_states``; K15).

A customer's order (route outbound) has no purchase order of ours, confirmed quantity or
remaining quantity. Its lines show the price list row that applies (``PriceView``, picked by
``mda.reconcile_inputs.price_row`` as S9 does) and what the line gives to the CSV
(``DraftView``, worked out by the CSV's own ``mda.exports_draft.draft_line``); its header shows
the registered name of the customer S2 found (``CustomerView``). They are shown only and change
no result.

An approved or held document is shown from its ``DecisionSnapshot`` and is never reconciled
again (5.6). The order lines' quantities of today are a separate value (``LedgerNow``). Its
document values are normalized by the code as it is now; ``ReviewScreen.values_changed`` says
that they are no longer the ones it was decided on.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from fractions import Fraction
from typing import Final

from mdcontract.case import PoLineState
from mdcontract.enums import (
    BlockingCode,
    CheckId,
    ChoiceKind,
    DocStatus,
    DocType,
    FailureKind,
    ReviewCode,
    Route,
    RuleId,
    SummaryState,
)
from mdcontract.reconcile_result import (
    HeaderRule,
    LineRule,
    Link,
    Rational,
    ReconcileResult,
    RuleDetail,
)
from mdcontract.world import Item, PriceList, PurchaseOrder, PurchaseOrderLine

from mda.canonical import decimal_text, int_text
from mda.exports import values_as_decided
from mda.exports_draft import (
    DraftLine,
    Units,
    customer_of,
    draft_line,
    four_places,
    lines_in_order,
    units_of,
)
from mda.jobs import DOC_TARGET, PAGES_DIR, REREAD_FROM, data_dir
from mda.labels import (
    FIELD_LABELS,
    OUTBOUND_FIELD_LABELS,
    OUTBOUND_REASON_NOTES,
    OUTBOUND_REASON_TODOS,
    OUTBOUND_RULE_NOTES,
    Named,
    named,
)
from mda.ledger import HOLDABLE_STATUSES
from mda.master import master_snapshot, master_version
from mda.models import Document, Event, EventText, EventType, Job, JobStatus, Page
from mda.normalize import (
    NormalizedDoc,
    NormalizedField,
    NormalizedLine,
    NormalValue,
    Source,
    UnitValue,
)
from mda.pages import IMAGE_SIGNATURES
from mda.reconcile import confirmed_quantity
from mda.reconcile_inputs import (
    MasterSnapshot,
    effective_choices,
    effective_confirmed,
)
from mda.review_inputs import (
    DocInputs,
    allocated_sums,
    doc_inputs,
    po_line_states,
    read_snapshot,
    reconcile_document,
    review_view,
)

__all__ = [
    "INBOX_PAGE_SIZE",
    "InboxScreen",
    "PageFile",
    "ReviewScreen",
    "document_exists",
    "has_master",
    "inbox_screen",
    "page_file",
    "review_screen",
]

INBOX_PAGE_SIZE: Final = 50
_PNG_SIGNATURE, _JPEG_SIGNATURE = IMAGE_SIGNATURES


# --- the values ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldView:
    """One extracted field: what the model gave, what a person wrote, what came of it."""

    path: str
    label: str
    status: Named
    model_value: str | None
    evidence: str | None
    page: int | None
    edit: str | None
    verdict: Named
    value: str | None
    needs_check: bool

    @property
    def several_lines(self) -> bool:
        """An ``<input>`` drops line breaks: such a text is corrected in a ``<textarea>``."""
        return "\n" in self.current or "\r" in self.current

    @property
    def current(self) -> str:
        """The text in use, to start an edit from."""
        text = self.model_value if self.edit is None else self.edit
        return "" if text is None else text


@dataclass(frozen=True, slots=True)
class DetailView:
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class RuleView:
    rule: Named
    result: Named
    basis: Named
    details: tuple[DetailView, ...]
    note: str | None
    """What the rule looks at (outbound rules)."""


@dataclass(frozen=True, slots=True)
class CheckView:
    check: Named
    result: Named


@dataclass(frozen=True, slots=True)
class ReasonView:
    """One item of the summary's ``blocking`` or ``review_reasons``."""

    code: Named
    rule: Named | None
    line_id: str | None
    note: str | None
    """Why (outbound documents)."""
    todo: str | None
    """What a person can do about it while the document is under review (outbound documents)."""


@dataclass(frozen=True, slots=True)
class ChoiceView:
    kind: Named
    target: str
    value: str
    invalid: bool
    unused: bool
    """A valid ``po`` choice on an outbound document: no rule uses it (K55)."""


@dataclass(frozen=True, slots=True)
class OptionView:
    value: str
    label: str
    selected: bool


@dataclass(frozen=True, slots=True)
class OptionGroup:
    label: str
    options: tuple[OptionView, ...]


@dataclass(frozen=True, slots=True)
class LedgerNow:
    """A purchase order line in the ledger as it is now, in the base unit (K15, K39)."""

    allocated: str
    remaining: str
    over: str


@dataclass(frozen=True, slots=True)
class PoReference:
    """The purchase order line a document line is linked to. ``ordered``, ``received`` and
    ``unit_price`` are in the order line's ``unit``. ``remaining`` is the reconciliation's
    (as of the decision for a decided document), in the base unit; None where the
    reconciliation has none."""

    ref: str
    ordered: str
    received: str
    unit_price: str
    unit: str
    conversion: str | None
    base_unit: str
    remaining: str | None
    now: LedgerNow


@dataclass(frozen=True, slots=True)
class PriceView:
    """The price list row that applies to an outbound line, or why there is none."""

    unit_price: str | None = None
    unit: str = ""
    valid_from: date | None = None
    valid_to: date | None = None
    conversion: str | None = None
    base_price: str | None = None
    """Per base unit, when ``unit`` is another one."""
    base_rounded: bool = False
    base_unit: str = ""
    missing: tuple[str, ...] = ()
    """What is not settled, so that no row was looked for. Empty without a price: there is
    no row for the issue date."""


@dataclass(frozen=True, slots=True)
class DraftView:
    """What an outbound line gives to the CSV (``mda.exports_draft.draft_line``)."""

    quantity: str | None
    """``24 BOX = 288 EA (1 BOX = 12 EA)``; None while something in ``missing``."""
    missing: str
    unit: str | None
    list_price: str | None
    """Per ``unit``."""
    list_price_rounded: bool
    no_price: str
    """Why the price list price is empty, when it is."""
    unit_differs: bool
    """``unit`` was chosen by a person and is not the document's."""
    written_unit: str | None
    """The document's unit, corrections included; None when it was not read."""
    unit_corrected: bool
    """``written_unit`` is a person's correction."""


@dataclass(frozen=True, slots=True)
class CustomerView:
    """The customer of an outbound document: the name on the document beside the registered
    one of the customer S2 found by the business number (None: none found)."""

    written: str | None
    registered: str | None

    @property
    def differs(self) -> bool:
        """The two names are not the same text, white space aside."""
        return (
            self.written is not None
            and self.registered is not None
            and self.written.split() != self.registered.split()
        )


@dataclass(frozen=True, slots=True)
class LineView:
    line_id: str
    page: int
    fields: tuple[FieldView, ...]
    rules: tuple[RuleView, ...]
    checks: tuple[CheckView, ...]
    reference: PoReference | None
    price: PriceView | None
    """Outbound documents only."""
    draft: DraftView | None
    """Outbound documents only."""
    linked: bool
    """R6 and R7 are a match: the reconciliation has a link for the line."""
    confirmed: str | None
    """In ``unit``. Allocated by an approval only when the line is ``linked``."""
    unit: str | None
    """The unit in effect (K19), None when it is not settled."""
    confirmed_by_person: bool
    confirmed_base: str | None
    item_options: tuple[OptionGroup, ...]
    po_line_options: tuple[OptionGroup, ...]
    unit_options: tuple[OptionGroup, ...]


@dataclass(frozen=True, slots=True)
class OrderView:
    """The purchase order R3 found or a person chose."""

    number: str
    partner: str
    order_date: date
    closed: bool


@dataclass(frozen=True, slots=True)
class SummaryView:
    state: Named
    reasons: tuple[ReasonView, ...]


@dataclass(frozen=True, slots=True)
class ContentView:
    """The document's values and what the reconciliation said about them."""

    header: tuple[FieldView, ...]
    rules: tuple[RuleView, ...]
    checks: tuple[CheckView, ...]
    order: OrderView | None
    customer: CustomerView | None
    """Outbound documents only."""
    po_options: tuple[OptionGroup, ...]
    choices: tuple[ChoiceView, ...]
    lines: tuple[LineView, ...]


@dataclass(frozen=True, slots=True)
class FailureView:
    kind: Named
    detail: str


@dataclass(frozen=True, slots=True)
class DecisionView:
    """Who approved or held the document, when and why."""

    approved: bool
    actor: str
    at: datetime
    reason: str | None

    @property
    def moment(self) -> str:
        """The name of the values the snapshot holds."""
        return "승인 때" if self.approved else "보류 때"


@dataclass(frozen=True, slots=True)
class ReviewScreen:
    document_id: int
    seq: int
    name: str
    created_at: datetime
    status: Named
    pages: tuple[int, ...]
    row_version: int
    extraction_version: int
    digest: str | None
    route: Named | None
    summary: SummaryView | None
    content: ContentView | None
    failure: FailureView | None
    decision: DecisionView | None
    editable: bool
    """Under review: values can be corrected."""
    inbound: bool
    """Route inbound: orders, items and units can be chosen and quantities confirmed."""
    outbound: bool
    """Route outbound: items and units can be chosen."""
    values_changed: bool
    """Decided, and the document's values shown here are not the ones it was decided on: the
    code that normalizes them changed since."""
    approvable: bool
    needs_reason: bool
    holdable: bool
    rereadable: bool
    doc_type_required: bool
    """A not_target document is read again only with a document kind chosen."""


@dataclass(frozen=True, slots=True)
class InboxRow:
    document_id: int
    seq: int
    name: str
    status: Named
    flow: Named | None
    issues: int | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class InboxScreen:
    rows: tuple[InboxRow, ...]
    page: int
    page_count: int
    total: int
    has_master: bool

    @property
    def previous_page(self) -> int | None:
        return self.page - 1 if self.page > 1 else None

    @property
    def next_page(self) -> int | None:
        return self.page + 1 if self.page < self.page_count else None


@dataclass(frozen=True, slots=True)
class PageFile:
    data: bytes
    content_type: str


# --- numbers and values as text --------------------------------------------------------------


def _value_text(value: NormalValue | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, Fraction):
        return decimal_text(value)  # 5.4 reads no negative number
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value
    if isinstance(value, UnitValue):
        return "모르는 단위" if value.unit is None else value.unit
    return value.code


def _rational_text(value: Rational) -> str:
    return value.num if value.den == "1" else f"{value.num}/{value.den}"


# --- one document's parts --------------------------------------------------------------------


def _field_view(
    found: NormalizedField, page_count: int, labels: Mapping[str, str] = FIELD_LABELS
) -> FieldView:
    model = found.model_field
    page = model.page if model.page is not None and 1 <= model.page <= page_count else None
    return FieldView(
        path=found.path,
        label=labels[found.name],
        status=named(model.status),
        model_value=model.value,
        evidence=model.evidence_text,
        page=page,
        edit=found.edit if found.source is Source.HUMAN else None,
        verdict=named(found.verdict),
        value=_value_text(found.value),
        needs_check=found.needs_check_on_screen(),
    )


def _details(detail: RuleDetail, base_unit: str | None) -> tuple[DetailView, ...]:
    """The keys a rule filled, as written in the result. R8's three quantities are worked out
    with the quantity on the document, not the confirmed one (K18), and say so."""

    def quantity(text: str | None) -> str | None:
        return text if text is None or base_unit is None else f"{text} {base_unit}"

    texts: list[tuple[str, str | None]] = [
        ("발주", detail.po),
        ("품목", detail.item),
        ("발주 줄", detail.po_line),
        ("단위", detail.unit),
        ("환산", "환산함" if detail.converted else None),
        ("납품", "부분 납품" if detail.partial else None),
        ("명세서 수량 기준 남은 수량", quantity(detail.remaining_before)),
        ("명세서 수량 기준 남는 수량", quantity(detail.remaining_after)),
        ("명세서 수량 기준 초과분", quantity(detail.excess)),
    ]
    for label, price in (
        ("문서의 기본 단위당 단가", detail.unit_price_base),
        ("기준의 기본 단위당 단가", detail.ref_unit_price_base),
    ):
        texts.append((label, None if price is None else _rational_text(price)))
    if detail.candidates is not None:
        texts.append(("후보", ", ".join(detail.candidates) or "없음"))
    return tuple(DetailView(label, text) for label, text in texts if text is not None)


def _rule_view(rule: HeaderRule | LineRule, base_unit: str | None = None) -> RuleView:
    return RuleView(
        rule=named(rule.rule),
        result=named(rule.result),
        basis=named(rule.basis),
        details=_details(rule.detail, base_unit),
        note=OUTBOUND_RULE_NOTES.get(rule.rule),
    )


def _reason(
    route: Route, code: BlockingCode | ReviewCode, rule: RuleId | None, line_id: str | None
) -> ReasonView:
    note, todo = None, None
    if route is Route.OUTBOUND:
        note = OUTBOUND_REASON_NOTES.get((code, rule))
        todo = OUTBOUND_REASON_TODOS.get((code, rule))
    return ReasonView(named(code), None if rule is None else named(rule), line_id, note, todo)


def _summary_view(result: ReconcileResult) -> SummaryView:
    summary = result.summary
    return SummaryView(
        state=named(summary.state),
        reasons=(
            *(_reason(result.route, x.code, x.rule, x.line_id) for x in summary.blocking),
            *(_reason(result.route, x.code, x.rule, x.line_id) for x in summary.review_reasons),
        ),
    )


@dataclass(frozen=True, slots=True)
class _World:
    """The master data by key, and the ledger now of the orders a screen names."""

    items: Mapping[str, Item]
    orders: Mapping[str, PurchaseOrder]
    po_lines: Mapping[str, PurchaseOrderLine]
    partners: Mapping[str, str]
    per_base: Mapping[tuple[str, str], str]
    units: Units
    price_lists: Sequence[PriceList]
    allocated: Mapping[str, Fraction]
    states: Mapping[str, PoLineState]

    def units_of(self, item: str) -> list[str]:
        """The base unit, then the units with a conversion."""
        base = self.items[item].base_unit
        return [base, *sorted(u for i, u in self.per_base if i == item and u != base)]


def _world(master: MasterSnapshot, order_numbers: Iterable[str]) -> _World:
    world = master.world
    allocated = allocated_sums(set(order_numbers))
    return _World(
        items={item.code: item for item in world.items},
        orders={order.number: order for order in world.purchase_orders},
        po_lines={
            f"{order.number}#{int_text(line.line_no)}": line
            for order in world.purchase_orders
            for line in order.lines
        },
        partners={partner.biz_no: partner.name for partner in world.partners},
        per_base={(c.item, c.unit): c.per_base for c in world.pack_conversions},
        units=units_of(world),
        price_lists=world.price_lists,
        allocated=allocated,
        states={state.po_line: state for state in po_line_states(master, allocated)},
    )


def _groups(
    first_label: str,
    first: Sequence[tuple[str, str]],
    rest_label: str,
    rest: Sequence[tuple[str, str]],
    chosen: str | None,
) -> tuple[OptionGroup, ...]:
    """Up to two groups of (value, label): ``first``, then what ``rest`` adds to it."""
    listed = {value for value, _ in first}
    groups = (
        (first_label, first),
        (rest_label, [pair for pair in rest if pair[0] not in listed]),
    )
    return tuple(
        OptionGroup(
            label, tuple(OptionView(value, text, value == chosen) for value, text in options)
        )
        for label, options in groups
        if options
    )


def _item_label(item: Item) -> str:
    return " ".join(part for part in (item.code, item.name, item.spec) if part)


def _order_label(order: PurchaseOrder, world: _World) -> str:
    partner = world.partners.get(order.partner, order.partner)
    closed = ", 마감" if order.closed else ""
    return f"{order.number} ({partner}, {order.order_date.isoformat()}{closed})"


def _conversion(item: str, unit: str, world: _World) -> str | None:
    """``1 BOX = 12 EA``, or None for the base unit."""
    base_unit = world.items[item].base_unit
    if unit == base_unit:
        return None
    return f"1 {unit} = {world.per_base[(item, unit)]} {base_unit}"


def _price_view(
    draft: DraftLine, customer: str | None, issued: date | None, world: _World
) -> PriceView:
    """The price list row of the customer S2 found and the item S5 found on the issue date."""
    if customer is None or draft.item is None or issued is None:
        found = (
            ("고객이 정해지지 않아", customer),
            ("품목이 정해지지 않아", draft.item),
            ("발행일을 읽지 못해", issued),
        )
        return PriceView(missing=tuple(why for why, value in found if value is None))
    row, exact = draft.row, draft.row_price_base
    if row is None or exact is None:
        return PriceView()
    conversion = _conversion(draft.item, row.unit, world)
    shown = four_places(exact)
    return PriceView(
        unit_price=row.unit_price,
        unit=row.unit,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        conversion=conversion,
        base_price=None if conversion is None else decimal_text(shown),
        base_rounded=shown != exact,
        base_unit=world.items[draft.item].base_unit,
    )


def _draft_view(
    draft: DraftLine,
    line: NormalizedLine,
    customer: str | None,
    issued: date | None,
    world: _World,
) -> DraftView:
    """``draft`` in words."""
    qty, unit = draft.qty, draft.unit
    missing = [
        *(["품목"] if draft.item is None else []),
        *(["단위"] if unit is None else []),
        *(["수량(읽지 못함)"] if qty is None else ["수량(0임)"] if qty == 0 else []),
    ]
    quantity: str | None = None
    if not missing and qty is not None and draft.qty_base is not None and draft.factor is not None:
        quantity = f"{decimal_text(qty)} {unit}"
        if unit != draft.base_unit:
            base = f"{decimal_text(draft.qty_base)} {draft.base_unit}"
            one = f"1 {unit} = {decimal_text(draft.factor)} {draft.base_unit}"
            quantity = f"{quantity} = {base} ({one})"
    no_price = "적용할 단가표 줄이 없음"
    if customer is None:
        no_price = "고객이 정해지지 않음"
    elif issued is None:
        no_price = "발행일을 읽지 못함"
    written = line.unit.as_unit()
    # A unit without an alias is known by its text only.
    written_unit = None if written is None else written.unit or written.raw.strip()
    return DraftView(
        quantity=quantity,
        missing=", ".join(missing),
        unit=unit,
        list_price=None if draft.list_price is None else decimal_text(draft.list_price),
        list_price_rounded=draft.list_price_rounded,
        no_price=no_price,
        unit_differs=unit is not None and written_unit != unit,
        written_unit=written_unit,
        unit_corrected=line.unit.source is Source.HUMAN,
    )


def _po_reference(ref: str, remaining: str | None, world: _World) -> PoReference:
    line = world.po_lines[ref]
    base_unit = world.items[line.item].base_unit
    state = world.states[ref]
    return PoReference(
        ref=ref,
        ordered=line.qty,
        received=line.initial_received_qty,
        unit_price=line.unit_price,
        unit=line.unit,
        conversion=_conversion(line.item, line.unit, world),
        base_unit=base_unit,
        remaining=remaining,
        now=LedgerNow(
            allocated=decimal_text(world.allocated.get(ref, Fraction(0))),
            remaining=state.remaining,
            over=state.over_qty,
        ),
    )


def _line_view(
    doc: NormalizedDoc,
    line: NormalizedLine,
    result: ReconcileResult,
    world: _World,
    order: PurchaseOrder | None,
    chosen: Mapping[tuple[ChoiceKind, str], str],
    invalid: Collection[tuple[ChoiceKind, str]],
    entered: Mapping[str, int],
    page_count: int,
) -> LineView:
    rules = {rule.rule: rule for rule in result.line_rules if rule.line_id == line.line_id}
    link: Link | None = next((x for x in result.links if x.line_id == line.line_id), None)

    def detail(rule: RuleId) -> RuleDetail:
        found = rules.get(rule)
        return RuleDetail() if found is None else found.detail

    def unit_in_effect() -> str | None:
        """K19: the valid unit choice, else the normalized unit when it is a known one."""
        key = (ChoiceKind.UNIT, line.line_id)
        if key in chosen and key not in invalid:
            return chosen[key]
        written = line.unit.as_unit()
        return None if written is None else written.unit

    outbound = result.route is Route.OUTBOUND
    ref = detail(RuleId.R6).po_line
    found_item = detail(RuleId.S5 if outbound else RuleId.R5)
    item = found_item.item
    remaining = None if link is None else link.remaining_before
    if link is not None:
        confirmed = link.confirmed_qty
    else:
        quantity = confirmed_quantity(line, entered)
        confirmed = None if quantity is None else decimal_text(quantity)
    candidates = [(code, _item_label(world.items[code])) for code in found_item.candidates or []]
    order_lines = (
        []
        if order is None
        else [
            (
                ref_,
                f"{ref_} {_item_label(world.items[po_line.item])}, {po_line.qty} {po_line.unit}",
            )
            for po_line in order.lines
            for ref_ in [f"{order.number}#{int_text(po_line.line_no)}"]
        ]
    )
    draft = draft_line(doc, line, result, world.units, world.price_lists) if outbound else None
    customer, issued = customer_of(doc, result), doc.header.issue_date.as_date()
    units = sorted({i.base_unit for i in world.items.values()} | {u for _, u in world.per_base})
    return LineView(
        line_id=line.line_id,
        page=line.page,
        fields=tuple(_field_view(found, page_count) for found in line.fields()),
        rules=tuple(
            _rule_view(rule, None if item is None else world.items[item].base_unit)
            for rule in rules.values()
        ),
        checks=tuple(
            CheckView(named(entry.check), named(entry.result))
            for entry in result.checks
            if entry.line_id == line.line_id
        ),
        reference=None if ref is None else _po_reference(ref, remaining, world),
        price=None if draft is None else _price_view(draft, customer, issued, world),
        draft=None if draft is None else _draft_view(draft, line, customer, issued, world),
        linked=link is not None,
        confirmed=confirmed,
        unit=unit_in_effect(),
        confirmed_by_person=line.line_id in entered,
        confirmed_base=None if link is None else link.qty_base,
        item_options=_groups(
            "후보",
            candidates,
            "그 밖의 품목",
            [(code, _item_label(world.items[code])) for code in sorted(world.items)],
            chosen.get((ChoiceKind.ITEM, line.line_id)),
        ),
        po_line_options=_groups(
            "이 발주의 줄", order_lines, "", [], chosen.get((ChoiceKind.PO_LINE, line.line_id))
        ),
        unit_options=_groups(
            "이 품목의 단위",
            [] if item is None else [(unit, unit) for unit in world.units_of(item)],
            "그 밖의 단위",
            [(unit, unit) for unit in units],
            chosen.get((ChoiceKind.UNIT, line.line_id)),
        ),
    )


def _content(
    inputs: DocInputs, result: ReconcileResult, master: MasterSnapshot, page_count: int
) -> ContentView:
    line_ids = [line.line_id for line in inputs.doc.lines]
    chosen = effective_choices(inputs.choices, line_ids)
    values = {key: choice.value for key, choice in chosen.items()}
    entered = effective_confirmed(inputs.confirmed, line_ids)
    r3 = next((rule.detail for rule in result.header_rules if rule.rule is RuleId.R3), RuleDetail())
    refs = [rule.detail.po_line for rule in result.line_rules if rule.detail.po_line is not None]
    numbers = {ref.split("#")[0] for ref in refs} | ({r3.po} if r3.po is not None else set())
    world = _world(master, numbers)
    order = None if r3.po is None else world.orders[r3.po]
    orders = {number: _order_label(found, world) for number, found in world.orders.items()}
    invalid = {(choice.kind, choice.target) for choice in result.invalid_choices}
    outbound = result.route is Route.OUTBOUND
    labels = OUTBOUND_FIELD_LABELS if outbound else FIELD_LABELS
    customer = customer_of(inputs.doc, result)
    return ContentView(
        header=tuple(
            _field_view(found, page_count, labels) for found in inputs.doc.header.fields()
        ),
        rules=tuple(_rule_view(rule) for rule in result.header_rules),
        checks=tuple(
            CheckView(named(entry.check), named(entry.result))
            for entry in result.checks
            if entry.check is not CheckId.C1
        ),
        order=None
        if order is None
        else OrderView(
            number=order.number,
            partner=world.partners.get(order.partner, order.partner),
            order_date=order.order_date,
            closed=order.closed,
        ),
        customer=CustomerView(
            written=inputs.doc.header.buyer_name.as_text(),
            registered=None if customer is None else world.partners.get(customer),
        )
        if outbound
        else None,
        po_options=_groups(
            "후보",
            [(number, orders[number]) for number in r3.candidates or []],
            "그 밖의 발주",
            [(number, orders[number]) for number in sorted(orders)],
            values.get((ChoiceKind.PO, DOC_TARGET)),
        ),
        choices=tuple(
            ChoiceView(
                named(kind),
                target,
                _choice_text(choice.kind, choice.value),
                (kind, target) in invalid,
                outbound and kind is ChoiceKind.PO and (kind, target) not in invalid,
            )
            for (kind, target), choice in chosen.items()
        ),
        lines=tuple(
            _line_view(inputs.doc, line, result, world, order, values, invalid, entered, page_count)
            for line in lines_in_order(inputs.doc)
        ),
    )


def _choice_text(kind: ChoiceKind, value: str) -> str:
    """The chosen value; a document kind with its Korean name."""
    if kind is ChoiceKind.DOC_TYPE and value in {member.value for member in DocType}:
        return named(DocType(value)).label
    return value


def _failure(document: Document) -> FailureView | None:
    """Why the newest read failed."""
    job = Job.objects.filter(document=document).order_by("-attempt").first()
    if job is None or job.status != JobStatus.FAILED.value or job.failure_kind is None:
        return None
    return FailureView(named(FailureKind(job.failure_kind)), job.failure_detail)


def _decision(document: Document) -> DecisionView | None:
    event = (
        Event.objects.filter(
            document=document, type__in=[EventType.APPROVED.value, EventType.HELD.value]
        )
        .order_by("id")
        .first()
    )
    if event is None:
        return None
    text = EventText.objects.filter(event=event).values_list("text", flat=True).first()
    return DecisionView(
        approved=event.type == EventType.APPROVED.value,
        actor=event.actor,
        at=event.ts,
        reason=text,
    )


# --- the screens -----------------------------------------------------------------------------


def has_master() -> bool:
    """Whether master data has been loaded."""
    return master_version() is not None


def document_exists(document_id: int) -> bool:
    """Whether there is such a document (none is ever deleted)."""
    return Document.objects.filter(pk=document_id).exists()


def review_screen(document_id: int) -> ReviewScreen:
    """One document's review screen, read in one read transaction. Raises
    ``Document.DoesNotExist``, and ``mda.master.MasterDataError`` when a document that was
    read has no master data to compare with."""
    with read_snapshot():
        view = review_view(document_id)
        document = Document.objects.get(pk=document_id)
        result = view.reconcile
        status = view.status
        content: ContentView | None = None
        values_changed = False
        if result is not None and result.route is not Route.NOT_TARGET:
            master = master_snapshot()
            inputs = doc_inputs(document, master)
            content = _content(inputs, result, master, document.page_count)
            decided = status in {DocStatus.APPROVED, DocStatus.HELD}
            values_changed = decided and not values_as_decided(inputs.doc, result)
        pages = tuple(
            Page.objects.filter(document=document).order_by("no").values_list("no", flat=True)
        )
        failure = _failure(document) if result is None else None
        decision = _decision(document)
    state = None if result is None else result.summary.state
    return ReviewScreen(
        document_id=document.pk,
        seq=document.seq,
        name=document.original_name,
        created_at=document.created_at,
        status=named(status),
        pages=pages,
        row_version=view.row_version,
        extraction_version=view.extraction_version,
        digest=view.digest,
        route=None if result is None else named(result.route),
        summary=None if result is None else _summary_view(result),
        content=content,
        failure=failure,
        decision=decision,
        editable=status is DocStatus.REVIEW,
        inbound=result is not None and result.route is Route.INBOUND,
        outbound=result is not None and result.route is Route.OUTBOUND,
        values_changed=values_changed,
        approvable=status is DocStatus.REVIEW and state is not SummaryState.BLOCKED,
        needs_reason=state is SummaryState.NEEDS_REVIEW,
        holdable=status in HOLDABLE_STATUSES,
        rereadable=status in REREAD_FROM,
        doc_type_required=status is DocStatus.NOT_TARGET,
    )


def _inbox_row(document: Document, result: ReconcileResult | None) -> InboxRow:
    flow: Named | None
    if result is not None:
        flow = named(result.route)
        issues = len(result.summary.blocking) + len(result.summary.review_reasons)
    else:
        flow = None if document.flow is None else named(Route(document.flow))
        issues = None
    return InboxRow(
        document_id=document.pk,
        seq=document.seq,
        name=document.original_name,
        status=named(DocStatus(document.status)),
        flow=flow,
        issues=issues,
        created_at=document.created_at,
    )


def inbox_screen(page: int = 1) -> InboxScreen:
    """The documents, newest first, ``INBOX_PAGE_SIZE`` a page (a page out of range gives the
    nearest one). ``issues`` is the number of the summary's ``blocking`` and
    ``review_reasons`` items: the current reconciliation's, or the decision snapshot's for
    an approved or held document; None where there is no result. Before the master data is
    loaded nothing can be compared, so every count is None."""
    with read_snapshot():
        total = Document.objects.count()
        page_count = max(1, -(-total // INBOX_PAGE_SIZE))
        shown = min(max(page, 1), page_count)
        start = (shown - 1) * INBOX_PAGE_SIZE
        documents = list(Document.objects.order_by("-seq")[start : start + INBOX_PAGE_SIZE])
        master = master_snapshot() if has_master() else None
        rows = tuple(
            _inbox_row(
                document, None if master is None else reconcile_document(document.pk, master)
            )
            for document in documents
        )
    return InboxScreen(
        rows=rows, page=shown, page_count=page_count, total=total, has_master=master is not None
    )


def page_file(document_id: int, number: int) -> PageFile | None:
    """The stored image of one page, or None when there is no such page, its path leaves the
    data folder's page folder, or its bytes are neither PNG nor JPEG. The content type is
    read from the stored bytes, never from a name."""
    rel = (
        Page.objects.filter(document_id=document_id, no=number)
        .values_list("image_path", flat=True)
        .first()
    )
    if rel is None:
        return None
    root = (data_dir() / PAGES_DIR).resolve()
    path = (data_dir() / rel).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    data = path.read_bytes()
    if data.startswith(_PNG_SIGNATURE):
        return PageFile(data, "image/png")
    if data.startswith(_JPEG_SIGNATURE):
        return PageFile(data, "image/jpeg")
    return None
