"""Reconciliation rules as a pure function (RULES.md 5.6 and 5.7).

``reconcile(ctx, doc, choices, confirmed, master, rules, ledger, prior)`` decides the route,
runs that route's rules in the order of the 5.6 tables (the first row that fits is the
result): R1 to R10 for a delivery note (inbound), S1, S2, S5, S7, S9 and S10 for a customer's
purchase order (outbound). It decides which choices are valid, links inbound lines to purchase
order lines, works out the confirmed quantities (inbound) and the summary, and returns the
contract's ``ReconcileResult`` with ``input_hashes`` and ``digest``. What 5.6 says is the same
on both routes is one function here (R5 and S5, R7's and S7's unit, the price comparison of R9
and S9, R10 and S10, the checks). The input values and their canonical content are in
``mda/reconcile_inputs.py``; ``docs/RECONCILE.md`` says what the caller fills in.

This module must not import the database, the clock, randomness, the network or the
environment, directly or through any repository module it imports. The structure check in
``tools/repo_rules/reconcile_purity.py`` enforces this. Arithmetic is ``int`` and ``Fraction``
only. The same input content gives the same bytes: lists come out in K33 order, sets never
reach the output, and the digest is the SHA-256 of the canonical serialization
(``mda/canonical.py``: keys sorted, numbers as text).

What is not here:

* Choosing the ledger and ``prior`` from the database, and reading a ``DecisionSnapshot``
  instead of reconciling an approved or held document: ``mda/review_inputs.py``.

How the rules are read where RULES.md leaves a detail open (the narrower reading each time):

* Validity of a choice when the rule it relies on has no answer: a ``po_line`` choice is
  valid only while R3 and R5 of its line are MATCH ("지금 R3의 발주에 있는 줄이고 그 줄의
  품목이 R5의 품목"); a ``unit`` choice only while R5 of its line is MATCH ("그 품목의
  기본 단위이거나 환산이 있는 단위"). Otherwise it is invalid and listed. K3: it becomes
  valid again when the condition holds again.
* K55, a purchase order choice left on an outbound document: a ``po`` choice is valid when the
  order exists and no rule uses it; a ``po_line`` choice is always invalid (no R3). ``item`` and
  ``unit`` choices are judged as on an inbound document (a ``unit`` choice only while S5 of
  its line is MATCH).
* A choice or confirmed quantity for a line the document does not have, and a ledger that
  does not cover a purchase order the rules look at, are input errors
  (``ReconcileInputError``), not rule outcomes.
* R5 candidates by name and spec need both read on the document: a value that was not read
  is equal to nothing.
* R10's total from the line amounts when the document has no line: the sum of no amounts, 0.
* R8 with q = 0 (HUMAN) still fills its detail with the 5.6 formulas (K11 empties it only for
  NA): ``excess`` = max(0 - R, 0), which is above 0 only when earlier approvals went over.
* ``detail`` keys: R3 MATCH ``po``, R3 HUMAN ``candidates``; R5 MATCH ``item``, R5 HUMAN
  ``candidates``; R6 MATCH ``po_line`` (a HUMAN R6 links nothing); R7 MATCH ``unit`` and
  ``converted``; R8 other than NA the three quantities and, for MATCH, ``partial``; R9 past
  its first row the two unit prices per base unit (each left out when its numerator or
  denominator has more than ``RATIONAL_MAX_DIGITS`` digits; see ``_rational``). S5 as R5; S7
  MATCH ``unit`` only; S9 as R9, except that S9 HUMAN (no price list row) has the document's
  unit price per base unit only.
* Lines in the result (``line_rules``, ``links``, the C1 checks) come in line key order (page,
  then the line's place on its page; K33), also for an extraction whose lines are not in page
  order (a valid ``ExtractionResult``; K26: such a document still gets its result).
* Summary items (K33, "(조건, 규칙, 줄)마다 하나"): a failed C1 is an item for its line, failed
  document checks one item without a line; "확인 필요" is one item for the header and one per
  line.
* ``invalid_choices`` of a not_target result hold only an invalid ``doc_type`` choice: the
  other kinds belong to rules that do not run there.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Final, assert_never

from mdcontract.enums import (
    Basis,
    BlockingCode,
    CheckResult,
    ChoiceKind,
    DocType,
    ReviewCode,
    Route,
    RuleId,
    RuleResult,
    SummaryState,
    ToleranceKind,
)
from mdcontract.reconcile_result import (
    BlockingReason,
    CheckEntry,
    HeaderRule,
    InputHashes,
    InvalidChoice,
    LineRule,
    Link,
    Rational,
    ReconcileResult,
    ReviewReason,
    RuleDetail,
    Summary,
    line_key,
    reason_key,
)
from mdcontract.world import Item, PriceList, PurchaseOrder, PurchaseOrderLine, Tolerance
from pydantic import BaseModel

from mda.canonical import Json, decimal_fraction, decimal_text, int_text, sha256_json
from mda.checks import checks
from mda.normalize import NormalizedDoc, NormalizedHeader, NormalizedLine, Verdict, code_key
from mda.reconcile_inputs import (
    Choice,
    ConfirmedQty,
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    RuleConfig,
    choices_canonical,
    confirmed_canonical,
    doc_canonical,
    effective_choices,
    effective_confirmed,
    parse_po_line,
    price_row,
    prior_canonical,
)

__all__ = [
    "RATIONAL_MAX_DIGITS",
    "confirmed_quantity",
    "partner_biz_no",
    "prior_doc",
    "r10_can_match",
    "r10_total",
    "reconcile",
    "route_of",
]

MATCH, WITHIN, MISMATCH, NA, HUMAN = (
    RuleResult.MATCH,
    RuleResult.WITHIN,
    RuleResult.MISMATCH,
    RuleResult.NA,
    RuleResult.HUMAN,
)

_DOC_TYPE_ROUTES: Final = {
    DocType.DELIVERY_NOTE: Route.INBOUND,
    DocType.PURCHASE_ORDER: Route.OUTBOUND,
    DocType.OTHER: Route.NOT_TARGET,
}
_CHOOSABLE_DOC_TYPES: Final = frozenset({DocType.DELIVERY_NOTE.value, DocType.PURCHASE_ORDER.value})
"""5.6: a doc_type choice is valid when it is delivery_note or purchase_order."""

_KIND_ORDER: Final = {kind: index for index, kind in enumerate(ChoiceKind)}


type _Chosen = dict[tuple[ChoiceKind, str], Choice]
"""The choices in effect by (kind, target)."""


# --- helpers for 010b: route, R10's values of a document ------------------------------------


def _route(doc: NormalizedDoc, chosen: _Chosen) -> Route:
    """K20: a valid doc_type choice, else the extraction's doc_type."""
    choice = chosen.get((ChoiceKind.DOC_TYPE, "doc"))
    if choice is not None and choice.value in _CHOOSABLE_DOC_TYPES:
        return _DOC_TYPE_ROUTES[DocType(choice.value)]
    return _DOC_TYPE_ROUTES[doc.doc_type]


def route_of(doc: NormalizedDoc, choices: Sequence[Choice]) -> Route:
    """The route of a document with its choices (5.6 갈래, K20)."""
    return _route(doc, effective_choices(choices, [line.line_id for line in doc.lines]))


def partner_biz_no(doc: NormalizedDoc, route: Route) -> str | None:
    """R10's partner number: supplier_biz_no inbound, buyer_biz_no outbound, when read (K10).
    None for not_target."""
    match route:
        case Route.INBOUND:
            return doc.header.supplier_biz_no.as_text()
        case Route.OUTBOUND:
            return doc.header.buyer_biz_no.as_text()
        case Route.NOT_TARGET:
            return None
        case _:
            assert_never(route)


def r10_total(doc: NormalizedDoc) -> Fraction | None:
    """R10's total (5.6): total_amount when read; if absent, supply_amount; if that is absent
    too, the sum of the line amounts when all are read. A "읽지 못함" other than absent on the
    way, or a line amount not read, leaves it undetermined (None)."""
    head = doc.header
    for amount in (head.total_amount, head.supply_amount):
        if amount.verdict is Verdict.READ:
            return amount.as_number()
        if amount.verdict is not Verdict.ABSENT:
            return None
    total = Fraction(0)
    for line in doc.lines:
        value = line.amount.as_number()
        if value is None:
            return None
        total += value
    return total


def prior_doc(sha256: str, route: Route, doc: NormalizedDoc) -> PriorDoc:
    """Another document as R10 compares it (5.6 ``prior``): its route and the normalized
    partner number, document number, issue date and total. A not_target document has its
    file hash only (K17)."""
    if route is Route.NOT_TARGET:
        return PriorDoc(sha256=sha256)
    return PriorDoc(
        sha256=sha256,
        route=route,
        partner_biz_no=partner_biz_no(doc, route),
        doc_number=doc.header.doc_number.as_text(),
        issue_date=doc.header.issue_date.as_date(),
        total=r10_total(doc),
    )


def r10_can_match(one: PriorDoc, other: PriorDoc) -> bool:
    """Whether R10 can find ``other`` when it judges ``one``: the same file (its first row), or
    the same partner number, read on both (its third row needs that and more). Any other
    document in ``prior`` leaves R10 as it is (K54)."""
    return one.sha256 == other.sha256 or (
        one.partner_biz_no is not None and one.partner_biz_no == other.partner_biz_no
    )


# --- master data, indexed for one reconciliation --------------------------------------------


@dataclass(frozen=True, slots=True)
class _PoLine:
    """A purchase order line with its quantities in base units (K39) and its unit price per
    base unit."""

    order: PurchaseOrder
    line: PurchaseOrderLine
    ref: str
    unit_factor: Fraction
    qty_base: Fraction
    initial_base: Fraction
    price_base: Fraction


@dataclass(frozen=True, slots=True)
class _Limit:
    """The tolerance that applies: either bound may be missing (5.6 허용 폭)."""

    pct: Fraction | None
    abs: Fraction | None


_FALLBACK: Final = _Limit(pct=Fraction(0), abs=None)
"""5.6 and K37: where no tolerance row applies, pct 0 and no abs."""


def _per_base(price: Fraction, factor: Fraction) -> Fraction:
    """A unit price per base unit: the price of one unit divided by the base units it holds."""
    return price / factor


@dataclass(frozen=True, slots=True)
class _Master:
    company_biz_no: str
    suppliers: frozenset[str]
    customers: frozenset[str]
    items: dict[str, Item]
    factors: dict[tuple[str, str], Fraction]
    aliases: dict[tuple[str, str], str]
    orders: dict[str, PurchaseOrder]
    po_lines: dict[str, _PoLine]
    price_lists: Sequence[PriceList]
    tolerances: dict[tuple[ToleranceKind, str | None, str | None], _Limit]

    def factor(self, item: str, unit: str) -> Fraction | None:
        """Base units in one ``unit`` of ``item``: 1 for the base unit, the conversion's
        ``per_base`` otherwise, None when there is no conversion."""
        found = self.items.get(item)
        if found is not None and unit == found.base_unit:
            return Fraction(1)
        return self.factors.get((item, unit))

    def tolerance(self, kind: ToleranceKind, partner: str | None, item: str) -> _Limit:
        """(partner and item), partner, item, default (both null), else pct 0 and no abs
        (5.6, K37). Rows naming a partner are skipped when R2 (outbound: S2) is not MATCH
        (``partner`` None)."""
        keys: list[tuple[str | None, str | None]] = []
        if partner is not None:
            keys += [(partner, item), (partner, None)]
        keys += [(None, item), (None, None)]
        for row_partner, row_item in keys:
            limit = self.tolerances.get((kind, row_partner, row_item))
            if limit is not None:
                return limit
        return _FALLBACK


def _limit(row: Tolerance) -> _Limit:
    return _Limit(
        pct=None if row.pct is None else decimal_fraction(row.pct),
        abs=None if row.abs is None else decimal_fraction(row.abs),
    )


def _index(master: MasterSnapshot) -> _Master:
    world = master.world
    items = {item.code: item for item in world.items}
    factors = {(c.item, c.unit): decimal_fraction(c.per_base) for c in world.pack_conversions}
    index = _Master(
        company_biz_no=world.company.biz_no,
        suppliers=frozenset(p.biz_no for p in world.partners if p.is_supplier),
        customers=frozenset(p.biz_no for p in world.partners if p.is_customer),
        items=items,
        factors=factors,
        aliases={(a.partner, a.partner_code): a.item for a in world.item_aliases},
        orders={order.number: order for order in world.purchase_orders},
        po_lines={},
        price_lists=world.price_lists,
        tolerances={(t.kind, t.partner, t.item): _limit(t) for t in world.tolerances},
    )
    for order in world.purchase_orders:
        for line in order.lines:
            factor = index.factor(line.item, line.unit)
            if factor is None:  # pragma: no cover - MasterSnapshot refuses such a line
                raise AssertionError("purchase order line without conversion")
            ref = f"{order.number}#{int_text(line.line_no)}"
            index.po_lines[ref] = _PoLine(
                order=order,
                line=line,
                ref=ref,
                unit_factor=factor,
                qty_base=decimal_fraction(line.qty) * factor,
                initial_base=decimal_fraction(line.initial_received_qty) * factor,
                price_base=_per_base(decimal_fraction(line.unit_price), factor),
            )
    return index


def _remaining(po_line: _PoLine, ledger: LedgerView) -> Fraction:
    """R = ordered - initially received - allocated, all in base units, not cut at 0 (5.6)."""
    allocated = ledger.allocated_to(po_line.order.number, po_line.line.line_no)
    return po_line.qty_base - po_line.initial_base - allocated


def _within(limit: _Limit, *, share: Fraction, of: Fraction, against_abs: Fraction) -> bool:
    """``share <= of x pct / 100`` when pct is set and ``against_abs <= abs`` when abs is set.
    Both ends are inside (5.6: "경계는 포함한다")."""
    if limit.pct is not None and not share <= of * limit.pct / 100:
        return False
    return limit.abs is None or against_abs <= limit.abs


RATIONAL_MAX_DIGITS: Final = 500
"""The most digits of a numerator or denominator written into R9's ``detail``.

Python refuses to turn longer text into an integer beyond the interpreter's integer string
limit (4,300 digits by default, 640 at the lowest a process can set,
``PYTHONINTMAXSTRDIGITS``); the contract's ``Rational`` validator did so before 0.3.0.
Whether a detail key is written must not depend on that setting (5.6: the same input content
gives the same bytes), so the bound is fixed here, well below 640. A longer unit price per
base unit (a very long decimal part or whole number) is left out of the detail; the rule
result does not change."""
_RATIONAL_LIMIT: Final = 10**RATIONAL_MAX_DIGITS


def _rational(value: Fraction) -> Rational | None:
    """The contract's ``Rational``, or None when the numerator or the denominator has more than
    ``RATIONAL_MAX_DIGITS`` digits."""
    if value.numerator >= _RATIONAL_LIMIT or value.denominator >= _RATIONAL_LIMIT:
        return None
    return Rational(num=int_text(value.numerator), den=int_text(value.denominator))


def _factor(item: str, unit: str, m: _Master) -> Fraction:
    """``_Master.factor`` where a conversion is known to exist: a unit R7 or S7 matched, or a
    price list row's (``MasterSnapshot`` refuses one without)."""
    factor = m.factor(item, unit)
    if factor is None:  # pragma: no cover - see above
        raise AssertionError(f"unit {unit} of {item} has no conversion")
    return factor


# --- one rule's outcome ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Outcome:
    result: RuleResult
    basis: Basis = Basis.AUTO
    detail: RuleDetail = field(default_factory=RuleDetail)


def _human_match(detail: RuleDetail) -> _Outcome:
    """A ``MATCH(human)`` row (K13)."""
    return _Outcome(MATCH, Basis.HUMAN, detail)


@dataclass(slots=True)
class _Line:
    """What the line rules found for one line."""

    line: NormalizedLine
    r5: _Outcome = field(default_factory=lambda: _Outcome(NA))
    item: str | None = None
    r6: _Outcome = field(default_factory=lambda: _Outcome(NA))
    po_line: _PoLine | None = None
    r7: _Outcome = field(default_factory=lambda: _Outcome(NA))
    unit: str | None = None
    r8: _Outcome = field(default_factory=lambda: _Outcome(NA))
    r9: _Outcome = field(default_factory=lambda: _Outcome(NA))
    remaining: Fraction | None = None


# --- rules both routes share ---------------------------------------------------------------------


def _our_side(number: str | None, m: _Master) -> _Outcome:
    """R1 (the buyer's number) and S1 (the supplier's)."""
    if number is None:
        return _Outcome(NA)
    return _Outcome(MATCH if number == m.company_biz_no else MISMATCH)


def _partner(number: str | None, registered: frozenset[str]) -> tuple[_Outcome, str | None]:
    """R2 (the supplier's number among the suppliers) and S2 (the buyer's among the customers),
    and the partner found (MATCH only): the partner of tolerances and aliases (K7)."""
    if number is None:
        return _Outcome(NA), None
    if number in registered:
        return _Outcome(MATCH), number
    return _Outcome(MISMATCH), None


def _item_candidates(line: NormalizedLine, partner: str | None, m: _Master) -> list[str]:
    """R5 and S5 candidates (5.6, K33): items whose ``code_key`` is the document code's (our
    code, or the R2 or S2 partner's alias code), in code order; then items whose name and spec
    are the document's exactly, in code order; an item already listed is not repeated."""
    by_key: list[str] = []
    code = line.item_code.as_code()
    if code is not None:
        found = {item for item in m.items if code_key(item) == code.key}
        if partner is not None:
            found |= {
                item
                for (alias_partner, alias_code), item in m.aliases.items()
                if alias_partner == partner and code_key(alias_code) == code.key
            }
        by_key = sorted(found)
    name, spec = line.item_name.as_text(), line.spec.as_text()
    by_text = sorted(
        item.code
        for item in m.items.values()
        if name is not None and spec is not None and item.name == name and item.spec == spec
    )
    return by_key + [code_ for code_ in by_text if code_ not in by_key]


def _r5(
    line: NormalizedLine, chosen_item: str | None, partner: str | None, m: _Master
) -> tuple[_Outcome, str | None]:
    """R5 (S5 is the same) and the item it found (MATCH only). ``chosen_item`` is a valid item
    choice; ``partner`` is the partner R2 (S2) found."""
    if chosen_item is not None:
        return _human_match(RuleDetail(item=chosen_item)), chosen_item
    code = line.item_code.as_code()
    if code is None:
        return _Outcome(HUMAN, detail=RuleDetail(candidates=_item_candidates(line, None, m))), None
    if code.code in m.items:
        return _Outcome(MATCH, detail=RuleDetail(item=code.code)), code.code
    if partner is not None:
        aliased = m.aliases.get((partner, code.code))
        if aliased is not None:
            return _Outcome(MATCH, detail=RuleDetail(item=aliased)), aliased
    return _Outcome(HUMAN, detail=RuleDetail(candidates=_item_candidates(line, partner, m))), None


def _unit(
    line: NormalizedLine, item: str, chosen_unit: str | None, m: _Master
) -> tuple[RuleResult, Basis, str | None]:
    """The rows of R7 and S7 after their first: the result, its basis and the unit the line's
    quantities and prices are converted with (MATCH only; K19). ``chosen_unit`` is a valid unit
    choice."""
    if chosen_unit is not None:
        return MATCH, Basis.HUMAN, chosen_unit
    written = line.unit.as_unit()
    # Two rows give HUMAN: the unit not read or unknown, then a unit without conversion.
    if written is None or written.unit is None or m.factor(item, written.unit) is None:
        return HUMAN, Basis.AUTO, None
    return MATCH, Basis.AUTO, written.unit


def _price(
    line: NormalizedLine,
    document: Fraction,
    reference: Fraction,
    factor: Fraction,
    limit: _Limit,
) -> _Outcome:
    """The last rows of R9 and S9: the document's unit price per base unit against the
    reference's (a purchase order line or a price list row). ``factor`` is the base units in
    one unit of the line, ``limit`` the price tolerance that applies."""
    detail = RuleDetail(
        unit_price_base=_rational(document), ref_unit_price_base=_rational(reference)
    )
    if document == reference:
        return _Outcome(MATCH, detail=detail)
    qty = line.qty.as_number()  # K18: the document's quantity, not the confirmed one
    if limit.abs is not None and qty is None:
        return _Outcome(NA, detail=detail)
    difference = abs(document - reference)
    amount = difference * (Fraction(0) if qty is None else qty * factor)
    within = _within(limit, share=difference, of=reference, against_abs=amount)
    return _Outcome(WITHIN if within else MISMATCH, detail=detail)


# --- the inbound rules ---------------------------------------------------------------------------


def _order_candidates(
    partner: str | None, items: set[str], m: _Master, ledger: LedgerView
) -> list[str]:
    """R3 candidate rule 가: when supplier_biz_no is a registered supplier, its open orders with
    a line of an item whose R5 is MATCH and whose remaining quantity is above 0; by order date,
    then number (code point order)."""
    if partner is None:
        return []
    found = [
        order
        for order in m.orders.values()
        if order.partner == partner
        and not order.closed
        and any(
            line.item in items
            and _remaining(m.po_lines[f"{order.number}#{int_text(line.line_no)}"], ledger) > 0
            for line in order.lines
        )
    ]
    return [order.number for order in sorted(found, key=lambda o: (o.order_date, o.number))]


def _r3(
    head: NormalizedHeader,
    chosen_order: PurchaseOrder | None,
    partner: str | None,
    items: set[str],
    m: _Master,
    ledger: LedgerView,
) -> tuple[_Outcome, PurchaseOrder | None]:
    """R3 and the purchase order it found or took from a valid po choice (MATCH only)."""
    if chosen_order is not None:
        return _human_match(RuleDetail(po=chosen_order.number)), chosen_order
    number = head.po_number.as_text()
    order = None if number is None else m.orders.get(number)
    if order is None:
        candidates = _order_candidates(partner, items, m, ledger)
        return _Outcome(HUMAN, detail=RuleDetail(candidates=candidates)), None
    supplier = head.supplier_biz_no.as_text()
    if supplier is None:
        return _Outcome(HUMAN, detail=RuleDetail(candidates=[order.number])), None
    if order.partner != supplier:
        return _Outcome(MISMATCH), None
    return _Outcome(MATCH, detail=RuleDetail(po=order.number)), order


def _r4(r3: _Outcome, order: PurchaseOrder | None) -> _Outcome:
    if r3.result is not MATCH or order is None:
        return _Outcome(NA)
    return _Outcome(MISMATCH if order.closed else MATCH)


def _ref(number: str, line_no: int) -> str:
    """``<po number>#<line_no>`` (RULES.md 4, ``Choice`` po_line)."""
    return f"{number}#{int_text(line_no)}"


def _valid_po_line(
    value: str, order: PurchaseOrder | None, item: str | None, m: _Master
) -> _PoLine | None:
    """The purchase order line of a po_line choice when it is valid (5.6): a line of the order
    R3 found now, whose item is the item R5 found for this line now."""
    parsed = parse_po_line(value)
    if parsed is None or order is None or item is None or parsed[0] != order.number:
        return None
    found = m.po_lines.get(_ref(*parsed))
    return found if found is not None and found.line.item == item else None


def _r6(
    lines: list[_Line], order: PurchaseOrder | None, chosen: dict[str, _PoLine], m: _Master
) -> None:
    """R6 for every line, in two passes. First the purchase order line each line would be
    linked to (a valid po_line choice, else the order's only line of the item); a line whose
    first row is NA (R3 or R5 not MATCH) has none, nor has a line without one such line. Then
    the rows in table order, the shared link (나뉜 줄) first."""
    same_item: dict[str, list[_PoLine]] = {}
    targets: dict[str, _PoLine] = {}
    for entry in lines:
        if order is None or entry.item is None:
            continue
        line_id = entry.line.line_id
        same_item[line_id] = [
            m.po_lines[_ref(order.number, line.line_no)]
            for line in order.lines
            if line.item == entry.item
        ]
        target = chosen.get(line_id)
        if target is None and len(same_item[line_id]) == 1:
            target = same_item[line_id][0]
        if target is not None:
            targets[line_id] = target
    shared = Counter(target.ref for target in targets.values())
    for entry in lines:
        line_id = entry.line.line_id
        if line_id not in same_item:
            entry.r6 = _Outcome(NA)
            continue
        target = targets.get(line_id)
        if target is not None and shared[target.ref] > 1:
            entry.r6 = _Outcome(HUMAN)
        elif line_id in chosen:
            entry.r6 = _human_match(RuleDetail(po_line=chosen[line_id].ref))
            entry.po_line = chosen[line_id]
        elif not same_item[line_id]:
            entry.r6 = _Outcome(MISMATCH)
        elif target is None:
            entry.r6 = _Outcome(HUMAN)  # two or more lines of the item: a person picks one
        else:
            entry.r6 = _Outcome(MATCH, detail=RuleDetail(po_line=target.ref))
            entry.po_line = target


def _r7(entry: _Line, chosen_unit: str | None, m: _Master) -> None:
    """R7. ``chosen_unit`` is a valid unit choice. Sets the unit the line's quantities are
    converted with (K19)."""
    if entry.r6.result is not MATCH or entry.po_line is None or entry.item is None:
        entry.r7 = _Outcome(NA)
        return
    result, basis, unit = _unit(entry.line, entry.item, chosen_unit, m)
    converted = None if unit is None else unit != entry.po_line.line.unit
    entry.r7 = _Outcome(result, basis, RuleDetail(unit=unit, converted=converted))
    entry.unit = unit


def _line_factor(entry: _Line, m: _Master) -> Fraction:
    """Base units in one unit of the line's unit (R7 MATCH only)."""
    if entry.item is None or entry.unit is None:  # pragma: no cover - callers check R7
        raise AssertionError("the line has no unit to convert")
    return _factor(entry.item, entry.unit, m)


def _r8(entry: _Line, partner: str | None, m: _Master, ledger: LedgerView) -> None:
    """R8, and the line's remaining quantity R whenever R6 and R7 are MATCH (``links``)."""
    if entry.r6.result is not MATCH or entry.r7.result is not MATCH or entry.po_line is None:
        entry.r8 = _Outcome(NA)
        return
    remaining = _remaining(entry.po_line, ledger)
    entry.remaining = remaining
    qty = entry.line.qty.as_number()
    if qty is None:
        entry.r8 = _Outcome(NA)
        return
    q = qty * _line_factor(entry, m)
    excess = max(q - remaining, Fraction(0))
    before = decimal_text(max(remaining, Fraction(0)))
    after = decimal_text(max(remaining - q, Fraction(0)))
    detail = RuleDetail(remaining_before=before, remaining_after=after, excess=decimal_text(excess))
    if qty == 0:
        entry.r8 = _Outcome(HUMAN, detail=detail)
    elif q <= remaining:
        partial = RuleDetail(
            remaining_before=before,
            remaining_after=after,
            excess=decimal_text(excess),
            partial=q < remaining,
        )
        entry.r8 = _Outcome(MATCH, detail=partial)
    else:
        item = entry.po_line.line.item
        limit = m.tolerance(ToleranceKind.OVER, partner, item)
        ordered = entry.po_line.qty_base  # K2: the ordered quantity in base units
        within = _within(limit, share=excess, of=ordered, against_abs=excess)
        entry.r8 = _Outcome(WITHIN if within else MISMATCH, detail=detail)


def _r9(entry: _Line, partner: str | None, m: _Master) -> None:
    """R9: the unit price per base unit against the purchase order line's."""
    if entry.r6.result is not MATCH or entry.r7.result is not MATCH or entry.po_line is None:
        entry.r9 = _Outcome(NA)
        return
    price = entry.line.unit_price.as_number()
    if price is None:
        entry.r9 = _Outcome(NA)
        return
    factor = _line_factor(entry, m)
    limit = m.tolerance(ToleranceKind.PRICE, partner, entry.po_line.line.item)
    entry.r9 = _price(entry.line, _per_base(price, factor), entry.po_line.price_base, factor, limit)


# --- the outbound rules --------------------------------------------------------------------------


def _s7(
    line: NormalizedLine, item: str | None, chosen_unit: str | None, m: _Master
) -> tuple[_Outcome, str | None]:
    """S7 and the unit it found (MATCH only). ``item`` is the item of an S5 MATCH."""
    if item is None:
        return _Outcome(NA), None
    result, basis, unit = _unit(line, item, chosen_unit, m)
    return _Outcome(result, basis, RuleDetail(unit=unit)), unit


def _s9(
    line: NormalizedLine,
    issued: date | None,
    partner: str | None,
    item: str | None,
    unit: str | None,
    m: _Master,
) -> _Outcome:
    """S9: the unit price per base unit against the customer's price list on the purchase
    order's issue date. ``partner``, ``item`` and ``unit`` are what S2, S5 and S7 found, each
    None when that rule is not MATCH."""
    price = line.unit_price.as_number()
    if partner is None or item is None or unit is None or issued is None or price is None:
        return _Outcome(NA)
    factor = _factor(item, unit, m)
    document = _per_base(price, factor)
    row = price_row(m.price_lists, partner, item, issued)
    if row is None:
        return _Outcome(HUMAN, detail=RuleDetail(unit_price_base=_rational(document)))
    reference = _per_base(decimal_fraction(row.unit_price), _factor(item, row.unit, m))
    limit = m.tolerance(ToleranceKind.PRICE, partner, item)
    return _price(line, document, reference, factor, limit)


# --- R10 and S10 ---------------------------------------------------------------------------------


def _duplicate(
    ctx: DocContext, doc: NormalizedDoc, route: Route, prior: Sequence[PriorDoc]
) -> _Outcome:
    """R10 (S10 is the same): the same file, then undetermined values, then a suspected
    duplicate (the route is the "문서 종류"; document numbers only when both are read)."""
    if any(earlier.sha256 == ctx.sha256 for earlier in prior):
        return _Outcome(MISMATCH)
    partner = partner_biz_no(doc, route)
    issued: date | None = doc.header.issue_date.as_date()
    total = r10_total(doc)
    if partner is None or issued is None or total is None:
        return _Outcome(NA)
    number = doc.header.doc_number.as_text()
    for earlier in prior:
        if (
            earlier.route is route
            and earlier.partner_biz_no == partner
            and earlier.issue_date == issued
            and earlier.total == total
            and (number is None or earlier.doc_number is None or earlier.doc_number == number)
        ):
            return _Outcome(HUMAN)
    return _Outcome(MATCH)


# --- confirmed quantities, links, summary ------------------------------------------------------


def confirmed_quantity(line: NormalizedLine, confirmed: Mapping[str, int]) -> Fraction | None:
    """5.7, K8: the last ``ConfirmedQty`` of the line, else the normalized qty (a person's
    edit included), else empty. The screen shows it for a line without a link too."""
    if line.line_id in confirmed:
        return Fraction(confirmed[line.line_id])
    return line.qty.as_number()


type _Item = tuple[RuleId | None, str | None]
"""(rule, line) of a summary item."""

_BLOCKING_ORDER: Final = {code: index for index, code in enumerate(BlockingCode)}
_REVIEW_ORDER: Final = {code: index for index, code in enumerate(ReviewCode)}


def _blocked(items: list[tuple[BlockingCode, RuleId | None, str | None]]) -> Summary:
    unique = sorted(
        set(items), key=lambda item: reason_key(_BLOCKING_ORDER[item[0]], item[1], item[2])
    )
    return Summary(
        state=SummaryState.BLOCKED,
        blocking=[
            BlockingReason(code=code, rule=rule, line_id=line) for code, rule, line in unique
        ],
        review_reasons=[],
    )


def _reviewed(items: list[tuple[ReviewCode, RuleId | None, str | None]]) -> Summary:
    unique = sorted(
        set(items), key=lambda item: reason_key(_REVIEW_ORDER[item[0]], item[1], item[2])
    )
    return Summary(
        state=SummaryState.NEEDS_REVIEW if unique else SummaryState.CLEAN,
        blocking=[],
        review_reasons=[
            ReviewReason(code=code, rule=rule, line_id=line) for code, rule, line in unique
        ],
    )


type _Results = list[tuple[RuleId, str | None, _Outcome]]
"""Every rule result with its line (None: a document rule), header rules first."""

_HUMAN_BLOCKS: Final = frozenset({RuleId.R3, RuleId.R5, RuleId.R6, RuleId.R7, RuleId.S5, RuleId.S7})
_HUMAN_REVIEWS: Final = frozenset({RuleId.R8, RuleId.R10, RuleId.S9, RuleId.S10})


def _shared_blocking(
    doc: NormalizedDoc, results: _Results
) -> list[tuple[BlockingCode, RuleId | None, str | None]]:
    """The blocking conditions of 5.7 that do not depend on the route."""
    blocking: list[tuple[BlockingCode, RuleId | None, str | None]] = []
    if not doc.lines:
        blocking.append((BlockingCode.NO_LINES, None, None))
    for rule, line_id, outcome in results:
        if rule in _HUMAN_BLOCKS and outcome.result is HUMAN:
            blocking.append((BlockingCode.HUMAN_UNRESOLVED, rule, line_id))
    return blocking


def _shared_review(
    doc: NormalizedDoc, results: _Results, check_entries: list[CheckEntry]
) -> list[tuple[ReviewCode, RuleId | None, str | None]]:
    """The needs_review conditions of 5.7 that do not depend on the route."""
    review: list[tuple[ReviewCode, RuleId | None, str | None]] = []
    for rule, line_id, outcome in results:
        if outcome.result is MISMATCH:
            review.append((ReviewCode.MISMATCH, rule, line_id))
        if rule in _HUMAN_REVIEWS and outcome.result is HUMAN:
            review.append((ReviewCode.HUMAN, rule, line_id))
    for check in check_entries:
        if check.result is CheckResult.FAIL:
            review.append((ReviewCode.CHECK_FAILED, None, check.line_id))
    if doc.header.needs_check_in_summary():
        review.append((ReviewCode.NEEDS_CHECK, None, None))
    for line in doc.lines:
        if line.needs_check_in_summary():
            review.append((ReviewCode.NEEDS_CHECK, None, line.line_id))
    return review


def _inbound_summary(
    doc: NormalizedDoc,
    results: _Results,
    entries: list[_Line],
    check_entries: list[CheckEntry],
    confirmed: dict[str, int],
) -> Summary:
    """5.7, top row first. K12: every blocking condition that holds; K31: every line."""
    blocking = _shared_blocking(doc, results)
    for rule, line_id, outcome in results:
        if rule is RuleId.R3 and outcome.result is not MATCH:
            blocking.append((BlockingCode.PO_NOT_MATCHED, rule, None))
        if rule is RuleId.R6 and outcome.result is not MATCH:
            blocking.append((BlockingCode.LINE_NOT_LINKED, rule, line_id))
    for entry in entries:
        if confirmed_quantity(entry.line, confirmed) is None:
            blocking.append((BlockingCode.CONFIRMED_QTY_EMPTY, None, entry.line.line_id))
    if blocking:
        return _blocked(blocking)
    review = _shared_review(doc, results, check_entries)
    for line in doc.lines:
        qty = line.qty.as_number()
        if line.line_id in confirmed and (qty is None or Fraction(confirmed[line.line_id]) != qty):
            review.append((ReviewCode.CONFIRMED_QTY_DIFFERS, None, line.line_id))
    return _reviewed(review)


def _outbound_summary(
    doc: NormalizedDoc, results: _Results, check_entries: list[CheckEntry]
) -> Summary:
    """5.7 for a customer's purchase order: no confirmed quantity (5.6), so a qty not read or 0
    blocks, on every line of the document."""
    blocking = _shared_blocking(doc, results)
    for rule, _, outcome in results:
        if rule is RuleId.S2 and outcome.result is not MATCH:
            blocking.append((BlockingCode.CUSTOMER_NOT_MATCHED, rule, None))
    for line in doc.lines:
        qty = line.qty.as_number()
        if qty is None or qty == 0:
            blocking.append((BlockingCode.QTY_UNREADABLE_OR_ZERO, None, line.line_id))
    if blocking:
        return _blocked(blocking)
    return _reviewed(_shared_review(doc, results, check_entries))


# --- assembling the result ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Parts:
    header_rules: list[HeaderRule]
    line_rules: list[LineRule]
    checks: list[CheckEntry]
    links: list[Link]
    invalid: list[Choice]
    summary: Summary


def _in_line_order(lines: Sequence[NormalizedLine]) -> list[NormalizedLine]:
    """Lines in line key order (page, then place on the page; K33). An extraction may list
    them in another order (lines of page 2 before page 1) and still be valid."""
    return sorted(lines, key=lambda line: line_key(line.line_id))


def _checks_in_order(doc: NormalizedDoc) -> list[CheckEntry]:
    """``checks(doc)`` with C1 in line key order, then C2 to C4 (K33). ``mda.checks`` gives C1
    in the extraction's line order."""
    entries = checks(doc)
    by_line = sorted(
        (entry for entry in entries if entry.line_id is not None),
        key=lambda entry: line_key(entry.line_id),
    )
    return by_line + [entry for entry in entries if entry.line_id is None]


def _header_rules(results: _Results) -> list[HeaderRule]:
    return [
        HeaderRule(rule=rule, result=o.result, basis=o.basis, detail=o.detail)
        for rule, line_id, o in results
        if line_id is None
    ]


def _line_rules(results: _Results) -> list[LineRule]:
    return [
        LineRule(line_id=line_id, rule=rule, result=o.result, basis=o.basis, detail=o.detail)
        for rule, line_id, o in results
        if line_id is not None
    ]


def _valid_item(chosen: _Chosen, line_id: str, m: _Master, invalid: list[Choice]) -> str | None:
    """The line's item choice when it names an item; one that does not is added to
    ``invalid``."""
    choice = chosen.get((ChoiceKind.ITEM, line_id))
    if choice is None:
        return None
    if choice.value in m.items:
        return choice.value
    invalid.append(choice)
    return None


def _valid_unit(
    chosen: _Chosen, line_id: str, item: str | None, m: _Master, invalid: list[Choice]
) -> str | None:
    """The line's unit choice when it is a unit of ``item`` (R5's or S5's, None when that is not
    MATCH); one that is not is added to ``invalid``."""
    choice = chosen.get((ChoiceKind.UNIT, line_id))
    if choice is None:
        return None
    if item is not None and m.factor(item, choice.value) is not None:
        return choice.value
    invalid.append(choice)
    return None


def _doc_type_invalid(chosen: _Chosen) -> list[Choice]:
    choice = chosen.get((ChoiceKind.DOC_TYPE, "doc"))
    return [] if choice is None or choice.value in _CHOOSABLE_DOC_TYPES else [choice]


def _not_target(chosen: _Chosen) -> _Parts:
    """K26: no rules, checks or links; blocked with the one reason not_target."""
    return _Parts(
        header_rules=[],
        line_rules=[],
        checks=[],
        links=[],
        invalid=_doc_type_invalid(chosen),
        summary=_blocked([(BlockingCode.NOT_TARGET, None, None)]),
    )


def _outbound(
    ctx: DocContext,
    doc: NormalizedDoc,
    chosen: _Chosen,
    m: _Master,
    prior: Sequence[PriorDoc],
) -> _Parts:
    """S1 to S10. No quantity rule, confirmed quantity, link or allocation (5.6), so neither the
    confirmed quantities nor the ledger are given."""
    head = doc.header
    invalid = _doc_type_invalid(chosen)
    s1 = _our_side(head.supplier_biz_no.as_text(), m)
    s2, partner = _partner(head.buyer_biz_no.as_text(), m.customers)
    s10 = _duplicate(ctx, doc, Route.OUTBOUND, prior)
    results: _Results = [(RuleId.S1, None, s1), (RuleId.S2, None, s2), (RuleId.S10, None, s10)]

    # K55: a po choice needs its order only, and nothing uses it; a po_line choice needs the
    # order of R3, which does not run.
    po_choice = chosen.get((ChoiceKind.PO, "doc"))
    if po_choice is not None and po_choice.value not in m.orders:
        invalid.append(po_choice)
    invalid += [choice for (kind, _), choice in chosen.items() if kind is ChoiceKind.PO_LINE]

    issued = head.issue_date.as_date()
    for line in _in_line_order(doc.lines):
        line_id = line.line_id
        s5, item = _r5(line, _valid_item(chosen, line_id, m, invalid), partner, m)
        s7, unit = _s7(line, item, _valid_unit(chosen, line_id, item, m, invalid), m)
        s9 = _s9(line, issued, partner, item, unit, m)
        results += [(RuleId.S5, line_id, s5), (RuleId.S7, line_id, s7), (RuleId.S9, line_id, s9)]

    check_entries = _checks_in_order(doc)
    return _Parts(
        header_rules=_header_rules(results),
        line_rules=_line_rules(results),
        checks=check_entries,
        links=[],
        invalid=invalid,
        summary=_outbound_summary(doc, results, check_entries),
    )


def _inbound(
    ctx: DocContext,
    doc: NormalizedDoc,
    chosen: _Chosen,
    confirmed: dict[str, int],
    m: _Master,
    ledger: LedgerView,
    prior: Sequence[PriorDoc],
) -> _Parts:
    head = doc.header
    invalid = _doc_type_invalid(chosen)
    r1 = _our_side(head.buyer_biz_no.as_text(), m)
    r2, partner = _partner(head.supplier_biz_no.as_text(), m.suppliers)

    entries = [_Line(line) for line in _in_line_order(doc.lines)]
    for entry in entries:
        chosen_item = _valid_item(chosen, entry.line.line_id, m, invalid)
        entry.r5, entry.item = _r5(entry.line, chosen_item, partner, m)

    po_choice = chosen.get((ChoiceKind.PO, "doc"))
    chosen_order = None
    if po_choice is not None:
        order = m.orders.get(po_choice.value)
        # K6: the partner condition only while R2 is MATCH.
        if order is not None and (partner is None or order.partner == partner):
            chosen_order = order
        else:
            invalid.append(po_choice)
    matched_items = {entry.item for entry in entries if entry.item is not None}
    r3, found_order = _r3(head, chosen_order, partner, matched_items, m, ledger)
    r4 = _r4(r3, found_order)

    chosen_lines: dict[str, _PoLine] = {}
    for entry in entries:
        choice = chosen.get((ChoiceKind.PO_LINE, entry.line.line_id))
        if choice is None:
            continue
        target = _valid_po_line(choice.value, found_order, entry.item, m)
        if target is None:
            invalid.append(choice)
        else:
            chosen_lines[entry.line.line_id] = target
    _r6(entries, found_order, chosen_lines, m)

    for entry in entries:
        chosen_unit = _valid_unit(chosen, entry.line.line_id, entry.item, m, invalid)
        _r7(entry, chosen_unit, m)
        _r8(entry, partner, m, ledger)
        _r9(entry, partner, m)

    r10 = _duplicate(ctx, doc, Route.INBOUND, prior)

    header = [(RuleId.R1, r1), (RuleId.R2, r2), (RuleId.R3, r3), (RuleId.R4, r4), (RuleId.R10, r10)]
    results: _Results = [(rule, None, outcome) for rule, outcome in header]
    for entry in entries:
        for rule, outcome in (
            (RuleId.R5, entry.r5),
            (RuleId.R6, entry.r6),
            (RuleId.R7, entry.r7),
            (RuleId.R8, entry.r8),
            (RuleId.R9, entry.r9),
        ):
            results.append((rule, entry.line.line_id, outcome))

    links: list[Link] = []
    for entry in entries:
        if entry.r7.result is not MATCH or entry.po_line is None or entry.remaining is None:
            continue
        quantity = confirmed_quantity(entry.line, confirmed)
        factor = _line_factor(entry, m)
        links.append(
            Link(
                line_id=entry.line.line_id,
                po_line=entry.po_line.ref,
                confirmed_qty=None if quantity is None else decimal_text(quantity),
                qty_base=None if quantity is None else decimal_text(quantity * factor),
                remaining_before=decimal_text(max(entry.remaining, Fraction(0))),
            )
        )

    check_entries = _checks_in_order(doc)
    return _Parts(
        header_rules=_header_rules(results),
        line_rules=_line_rules(results),
        checks=check_entries,
        links=links,
        invalid=invalid,
        summary=_inbound_summary(doc, results, entries, check_entries, confirmed),
    )


def _dump(models: Sequence[BaseModel]) -> list[Json]:
    return [model.model_dump(mode="json") for model in models]


def _choice_order(choice: Choice) -> tuple[int, int, int]:
    return (_KIND_ORDER[choice.kind], *line_key(None if choice.target == "doc" else choice.target))


def reconcile(
    ctx: DocContext,
    doc: NormalizedDoc,
    choices: Sequence[Choice],
    confirmed: Sequence[ConfirmedQty],
    master: MasterSnapshot,
    rules: RuleConfig,
    ledger: LedgerView,
    prior: Sequence[PriorDoc],
) -> ReconcileResult:
    """Reconcile one document (RULES.md 5.6, 5.7). Pure: the same input content gives the same
    result bytes and digest.

    ``choices`` and ``confirmed`` are in the order written (the last per (kind, target) and
    per line is in effect). The order of ``prior``, of the master tables and of the ledger's
    mapping means nothing. Raises ``ReconcileInputError`` for inputs of the wrong shape (see
    ``mda/reconcile_inputs.py``).
    """
    line_ids = [line.line_id for line in doc.lines]
    chosen = effective_choices(choices, line_ids)
    confirmed_now = effective_confirmed(confirmed, line_ids)
    hashes = InputHashes(
        ctx=sha256_json(ctx.canonical()),
        doc=sha256_json(doc_canonical(doc)),
        choices=sha256_json(choices_canonical(choices, line_ids)),
        confirmed=sha256_json(confirmed_canonical(confirmed, line_ids)),
        master=sha256_json(master.canonical()),
        rules=sha256_json(rules.canonical()),
        ledger=sha256_json(ledger.canonical()),
        prior=sha256_json(prior_canonical(prior)),
    )
    route = _route(doc, chosen)
    match route:
        case Route.NOT_TARGET:
            parts = _not_target(chosen)
        case Route.OUTBOUND:
            parts = _outbound(ctx, doc, chosen, _index(master), prior)
        case Route.INBOUND:
            parts = _inbound(ctx, doc, chosen, confirmed_now, _index(master), ledger, prior)
        case _:
            assert_never(route)
    invalid = [
        InvalidChoice(kind=c.kind, target=c.target, value=c.value)
        for c in sorted(parts.invalid, key=_choice_order)
    ]
    payload: dict[str, Json] = {
        "route": route.value,
        "header_rules": _dump(parts.header_rules),
        "line_rules": _dump(parts.line_rules),
        "checks": _dump(parts.checks),
        "links": _dump(parts.links),
        "invalid_choices": _dump(invalid),
        "summary": parts.summary.model_dump(mode="json"),
        "input_hashes": hashes.model_dump(mode="json"),
    }
    return ReconcileResult(
        route=route,
        header_rules=parts.header_rules,
        line_rules=parts.line_rules,
        checks=parts.checks,
        links=parts.links,
        invalid_choices=invalid,
        summary=parts.summary,
        input_hashes=hashes,
        digest=sha256_json(payload),
    )
