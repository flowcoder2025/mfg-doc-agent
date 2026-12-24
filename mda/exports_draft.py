"""What a line of a customer's order gives to the outbound CSV (plan 5.13, K56).

``draft_line`` works out the quantity in the base unit and the price list price per unit in
effect. The file (``mda.exports``) and the review screen (``mda.screens``) both call it, so the
person who approves sees the numbers the file will hold. It decides no rule: the item and the
unit are the ones S5 and S7 found (the decision's result for a decided document), the customer
the one S2 found. The price list row is ``price_row``'s, as in S9.

Pure: values in, values out. As an export module it names nothing that reconciles
(``tools/repo_rules/export_sources.py``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import floor

from mdcontract.enums import RuleId, RuleResult
from mdcontract.reconcile_result import ReconcileResult, RuleDetail, line_key
from mdcontract.world import PriceList, WorldFile

from mda.canonical import decimal_fraction, decimal_text
from mda.normalize import NormalizedDoc, NormalizedLine
from mda.reconcile_inputs import price_row

__all__ = [
    "DraftLine",
    "Units",
    "customer_of",
    "draft_line",
    "four_places",
    "lines_in_order",
    "units_of",
]


def four_places(value: Fraction) -> Fraction:
    """K56: a value with a finite decimal form as it is, any other rounded half up at the
    fourth decimal place. For values of 0 or more."""
    try:
        decimal_text(value)
    except ValueError:
        return Fraction(floor(value * 10_000 + Fraction(1, 2)), 10_000)
    return value


def lines_in_order(doc: NormalizedDoc) -> list[NormalizedLine]:
    """The lines by page, then place on the page: the order of the rules' results. An
    extraction may list them otherwise."""
    return sorted(doc.lines, key=lambda line: line_key(line.line_id))


@dataclass(frozen=True, slots=True)
class Units:
    """The items' base units and conversions (master data)."""

    base_units: Mapping[str, str]
    factors: Mapping[tuple[str, str], Fraction]

    def factor(self, item: str, unit: str) -> Fraction | None:
        """Base units in one ``unit`` of ``item``, None when there is no conversion."""
        if self.base_units.get(item) == unit:
            return Fraction(1)
        return self.factors.get((item, unit))


def units_of(world: WorldFile) -> Units:
    return Units(
        base_units={item.code: item.base_unit for item in world.items},
        factors={(c.item, c.unit): decimal_fraction(c.per_base) for c in world.pack_conversions},
    )


def customer_of(doc: NormalizedDoc, result: ReconcileResult) -> str | None:
    """The business number of the customer S2 found (the document's buyer's), None when S2 is
    not a match."""
    matched = any(
        rule.rule is RuleId.S2 and rule.result is RuleResult.MATCH for rule in result.header_rules
    )
    return doc.header.buyer_biz_no.as_text() if matched else None


@dataclass(frozen=True, slots=True)
class DraftLine:
    """A line's values, each None while what it needs is not settled."""

    item: str | None
    """S5's."""
    unit: str | None
    """S7's: the unit in effect."""
    qty: Fraction | None
    """The document's, in ``unit``. None when not read."""
    base_unit: str | None
    """The item's."""
    factor: Fraction | None
    """Base units in one ``unit``."""
    qty_base: Fraction | None
    row: PriceList | None
    """The price list row that applies on the issue date."""
    row_price_base: Fraction | None
    """Its price per base unit, exact."""
    list_price: Fraction | None
    """Its price per ``unit``, as the file prints it."""
    list_price_rounded: bool


def draft_line(
    doc: NormalizedDoc,
    line: NormalizedLine,
    result: ReconcileResult,
    units: Units,
    price_lists: Sequence[PriceList],
) -> DraftLine:
    def found(rule: RuleId) -> RuleDetail:
        for entry in result.line_rules:
            if entry.rule is rule and entry.line_id == line.line_id:
                return entry.detail if entry.result is RuleResult.MATCH else RuleDetail()
        return RuleDetail()

    item, unit, qty = found(RuleId.S5).item, found(RuleId.S7).unit, line.qty.as_number()
    factor = None if item is None or unit is None else units.factor(item, unit)
    customer, issued = customer_of(doc, result), doc.header.issue_date.as_date()
    row: PriceList | None = None
    row_price_base: Fraction | None = None
    if customer is not None and item is not None and issued is not None:
        row = price_row(price_lists, customer, item, issued)
        # ``MasterSnapshot`` refuses a row whose unit has no conversion.
        row_factor = None if row is None else units.factor(item, row.unit)
        if row is not None and row_factor is not None:
            row_price_base = decimal_fraction(row.unit_price) / row_factor
    exact = None if row_price_base is None or factor is None else row_price_base * factor
    list_price = None if exact is None else four_places(exact)
    return DraftLine(
        item=item,
        unit=unit,
        qty=qty,
        base_unit=None if item is None else units.base_units.get(item),
        factor=factor,
        qty_base=None if qty is None or factor is None else qty * factor,
        row=row,
        row_price_base=row_price_base,
        list_price=list_price,
        list_price_rounded=list_price != exact,
    )
