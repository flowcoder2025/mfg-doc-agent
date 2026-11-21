"""Master data shapes (RULES.md 4, 기준 데이터).

``world/world.yaml`` holds one ``WorldFile``. A case's ``initial_state``
adds purchase orders and price list rows on top of it.

References between tables use natural keys: a partner by ``biz_no``, an item
by ``code``, a purchase order line by ``<po number>#<line_no>``.
Quantities, prices, amounts, conversion factors and tolerances are decimal
text. There is no float anywhere.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict, model_validator

from ._types import BizNo, DecimalText, NonEmptyText, PoNumber
from .enums import ToleranceKind

_STRICT = ConfigDict(extra="forbid", frozen=True)


class Company(BaseModel):
    """Our company."""

    model_config = _STRICT

    biz_no: BizNo
    name: NonEmptyText


class Partner(BaseModel):
    model_config = _STRICT

    biz_no: BizNo
    name: NonEmptyText
    is_customer: bool
    is_supplier: bool


class Item(BaseModel):
    model_config = _STRICT

    code: NonEmptyText
    name: NonEmptyText
    spec: str
    base_unit: NonEmptyText


class PackConversion(BaseModel):
    """``per_base``: how many base units one ``unit`` holds. The base unit has factor 1."""

    model_config = _STRICT

    item: NonEmptyText
    unit: NonEmptyText
    per_base: DecimalText


class UnitAlias(BaseModel):
    """Written unit (``raw``) to unit, e.g. ``개`` to ``EA``."""

    model_config = _STRICT

    raw: NonEmptyText
    unit: NonEmptyText


class ItemAlias(BaseModel):
    """A partner's item code and our item code."""

    model_config = _STRICT

    partner: BizNo
    partner_code: NonEmptyText
    item: NonEmptyText


class PriceList(BaseModel):
    """A customer price list row. Both ends of the period are included."""

    model_config = _STRICT

    partner: BizNo
    item: NonEmptyText
    unit: NonEmptyText
    unit_price: DecimalText
    valid_from: dt.date
    valid_to: dt.date

    @model_validator(mode="after")
    def _period(self) -> PriceList:
        if self.valid_from > self.valid_to:
            raise ValueError("valid_from must not be after valid_to")
        return self


class PurchaseOrderLine(BaseModel):
    model_config = _STRICT

    line_no: int
    item: NonEmptyText
    unit: NonEmptyText
    qty: DecimalText
    unit_price: DecimalText
    due_date: dt.date | None
    initial_received_qty: DecimalText


class PurchaseOrder(BaseModel):
    """A purchase order we issued to a supplier, with its lines."""

    model_config = _STRICT

    number: PoNumber
    partner: BizNo
    order_date: dt.date
    closed: bool
    lines: list[PurchaseOrderLine]

    @model_validator(mode="after")
    def _line_numbers(self) -> PurchaseOrder:
        numbers = [line.line_no for line in self.lines]
        if len(set(numbers)) != len(numbers):
            raise ValueError(f"duplicate line_no in purchase order {self.number}")
        if any(n < 1 for n in numbers):
            raise ValueError(f"line_no must start from 1 in purchase order {self.number}")
        return self


class Tolerance(BaseModel):
    """One tolerance row. ``partner`` and ``item`` may be null; one of ``pct``/``abs`` may be.

    ``over``: ``abs`` is a quantity in the item's base unit.
    ``price``: ``abs`` is an amount in KRW.
    """

    model_config = _STRICT

    kind: ToleranceKind
    partner: BizNo | None
    item: str | None
    pct: DecimalText | None
    abs: DecimalText | None

    @model_validator(mode="after")
    def _limit_present(self) -> Tolerance:
        if self.pct is None and self.abs is None:
            raise ValueError("a tolerance row needs pct or abs")
        return self


class WorldFile(BaseModel):
    """``world/world.yaml``: the master data tables.

    Uniqueness (RULES.md K29) is checked on load; a violation makes loading fail.
    """

    model_config = _STRICT

    company: Company
    partners: list[Partner]
    items: list[Item]
    pack_conversions: list[PackConversion]
    unit_aliases: list[UnitAlias]
    item_aliases: list[ItemAlias]
    price_lists: list[PriceList]
    purchase_orders: list[PurchaseOrder]
    tolerances: list[Tolerance]

    @model_validator(mode="after")
    def _unique(self) -> WorldFile:
        problems = uniqueness_errors(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self


def _duplicates(table: str, keys: list[tuple[object, ...]]) -> list[str]:
    seen: set[tuple[object, ...]] = set()
    repeated: list[tuple[object, ...]] = []
    for key in keys:
        if key in seen and key not in repeated:
            repeated.append(key)
        seen.add(key)
    return [f"{table}: duplicate key {key} (K29)" for key in repeated]


def uniqueness_errors(world: WorldFile) -> list[str]:
    """K29: the keys that must be unique in the world.

    ``Tolerance`` per (kind, partner, item); ``UnitAlias.raw``; ``PackConversion`` per
    (item, unit); ``ItemAlias`` per (partner, partner_code); ``Partner.biz_no``;
    ``Item.code``; purchase order number. Line numbers inside one purchase order are
    checked by ``PurchaseOrder``.
    """
    return [
        *_duplicates("tolerances", [(t.kind.value, t.partner, t.item) for t in world.tolerances]),
        *_duplicates("unit_aliases", [(a.raw,) for a in world.unit_aliases]),
        *_duplicates("pack_conversions", [(c.item, c.unit) for c in world.pack_conversions]),
        *_duplicates("item_aliases", [(a.partner, a.partner_code) for a in world.item_aliases]),
        *_duplicates("partners", [(p.biz_no,) for p in world.partners]),
        *_duplicates("items", [(i.code,) for i in world.items]),
        *_duplicates("purchase_orders", [(po.number,) for po in world.purchase_orders]),
    ]
