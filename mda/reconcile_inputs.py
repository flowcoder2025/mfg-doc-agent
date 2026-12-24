"""The input values of ``reconcile`` (RULES.md 5.6 signature) and their canonical content.

``reconcile(ctx, doc, choices, confirmed, master, rules, ledger, prior)`` takes plain values,
never database rows. The caller (WI-010b) fills them:

* ``DocContext``: the document's ``seq`` and ``sha256``.
* ``doc``: ``mda.normalize.normalize(extraction, edits, master.unit_aliases())``.
* ``Choice``: the document's choices for the current extraction version, in the order written
  (the ``Choice`` rows as values).
* ``ConfirmedQty``: the document's confirmed quantities for the current extraction version, in
  the order written.
* ``MasterSnapshot``: the master data (world plus the case's initial state).
* ``RuleConfig``: the version of the rules the result was computed under.
* ``LedgerView``: the allocation sums of the purchase orders 5.6 names.
* ``PriorDoc``: one per other document 5.6's ``prior`` names (``mda.reconcile.prior_doc``).

Each value has a ``canonical`` form (``mda.canonical.Json``). ``input_hashes`` are the
SHA-256 of these forms, so an input's version is its content, not a count (5.6). Lists whose
order means nothing (master rows, earlier documents, the purchase orders a ledger covers) are
sorted; the order of choices and confirmed quantities means "the last one wins", and their
canonical form keeps only what is in effect.

The names ``Choice`` and ``ConfirmedQty`` are also Django models in ``mda.models``; import
these with an alias where both are used, as with ``mda.normalize.FieldEdit``.

The module is pure (``tools/repo_rules/reconcile_purity.py``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Final

from mdcontract import __version__ as contract_version
from mdcontract._types import LINE_ID_PATTERN, PO_LINE_PATTERN
from mdcontract.case import InitialState
from mdcontract.enums import DOC_TARGET_CHOICES, ChoiceKind, Route
from mdcontract.extraction import Field
from mdcontract.reconcile_result import line_key
from mdcontract.world import PriceList, PurchaseOrder, PurchaseOrderLine, WorldFile

from mda.canonical import (
    Json,
    canonical_bytes,
    decimal_fraction,
    decimal_text,
    digits_to_int,
    int_text,
    rational_json,
)
from mda.digest import is_sha256_hex
from mda.normalize import NormalizedDoc, NormalizedField, NormalValue, UnitValue

__all__ = [
    "RULES_VERSION",
    "Choice",
    "ConfirmedQty",
    "DocContext",
    "LedgerView",
    "MasterSnapshot",
    "PriorDoc",
    "ReconcileInputError",
    "RuleConfig",
    "choices_canonical",
    "confirmed_canonical",
    "doc_canonical",
    "effective_choices",
    "effective_confirmed",
    "parse_po_line",
    "price_row",
    "prior_canonical",
]


class ReconcileInputError(ValueError):
    """An input that breaks the shape ``reconcile`` relies on (not a rule outcome): a choice
    or confirmed quantity for a line the document does not have, a master snapshot whose
    numbers cannot be computed with, a ledger that does not cover a purchase order the rules
    need. The caller's bug; nothing is computed."""


_LINE_ID: Final = re.compile(LINE_ID_PATTERN[1:-1])
_PO_LINE: Final = re.compile("([^#]+)#([1-9][0-9]*)")
"""``<po number>#<line_no>`` (the contract's ``PO_LINE_PATTERN``, whose purchase order part
also refuses white space; a value with white space names no purchase order anyway)."""
_PO_LINE_CONTRACT: Final = re.compile(PO_LINE_PATTERN[1:-1])


def parse_po_line(value: str) -> tuple[str, int] | None:
    """``(po number, line_no)`` of a ``po_line`` value, or None when it is not of that form."""
    if _PO_LINE_CONTRACT.fullmatch(value) is None:
        return None
    match = _PO_LINE.fullmatch(value)
    if match is None:  # pragma: no cover - the contract pattern is narrower
        return None
    return match.group(1), digits_to_int(match.group(2))  # any length: no int() limit


# --- the document context ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DocContext:
    """This document's upload number and file hash (5.6 ``ctx``)."""

    seq: int
    sha256: str

    def __post_init__(self) -> None:
        if type(self.seq) is not int or self.seq < 1:  # bool is not a number
            raise ReconcileInputError("seq is a positive integer")
        if not is_sha256_hex(self.sha256):
            raise ReconcileInputError("sha256 is 64 lowercase hexadecimal digits")

    def canonical(self) -> Json:
        return {"seq": int_text(self.seq), "sha256": self.sha256}


# --- choices and confirmed quantities -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Choice:
    """A choice a person made (RULES.md 4 ``Choice``): ``target`` is ``doc`` for ``po`` and
    ``doc_type``, a line id for the other kinds. The value is not checked here; whether a
    choice is valid is a rule (5.6) and is decided at every reconciliation (K3)."""

    kind: ChoiceKind
    target: str
    value: str

    def __post_init__(self) -> None:
        if self.kind in DOC_TARGET_CHOICES:
            if self.target != "doc":
                raise ReconcileInputError(f"a {self.kind.value} choice targets 'doc'")
        elif _LINE_ID.fullmatch(self.target) is None:
            raise ReconcileInputError(f"a {self.kind.value} choice targets a line id")

    def canonical(self) -> Json:
        return {"kind": self.kind.value, "target": self.target, "value": self.value}


@dataclass(frozen=True, slots=True)
class ConfirmedQty:
    """A confirmed quantity a person entered: a non-negative integer in the line's unit (K22;
    the caller refuses anything else before writing it)."""

    line_id: str
    qty: int

    def __post_init__(self) -> None:
        if _LINE_ID.fullmatch(self.line_id) is None:
            raise ReconcileInputError("a confirmed quantity names a line id")
        if type(self.qty) is not int or self.qty < 0:  # bool is not a quantity
            raise ReconcileInputError("a confirmed quantity is a non-negative integer (K22)")

    def canonical(self) -> Json:
        return {"line_id": self.line_id, "qty": int_text(self.qty)}


def _target_order(target: str) -> tuple[int, int]:
    return line_key(None if target == "doc" else target)


_KIND_ORDER: Final = {kind: index for index, kind in enumerate(ChoiceKind)}


def effective_choices(
    choices: Sequence[Choice], line_ids: Sequence[str]
) -> dict[tuple[ChoiceKind, str], Choice]:
    """The last choice for each (kind, target), in kind then target line order (K33).

    Raises ``ReconcileInputError`` for a choice that targets a line the document does not
    have (choices belong to one extraction version, RULES.md 4).
    """
    known = set(line_ids)
    last: dict[tuple[ChoiceKind, str], Choice] = {}
    for choice in choices:
        if choice.target != "doc" and choice.target not in known:
            raise ReconcileInputError(f"a choice targets a line the document lacks: {choice}")
        last[(choice.kind, choice.target)] = choice
    ordered = sorted(last, key=lambda key: (_KIND_ORDER[key[0]], *_target_order(key[1])))
    return {key: last[key] for key in ordered}


def effective_confirmed(
    confirmed: Sequence[ConfirmedQty], line_ids: Sequence[str]
) -> dict[str, int]:
    """The last confirmed quantity for each line, in line order (5.7, K8).

    Raises ``ReconcileInputError`` for a line the document does not have.
    """
    known = set(line_ids)
    last: dict[str, int] = {}
    for entry in confirmed:
        if entry.line_id not in known:
            raise ReconcileInputError(
                f"a confirmed quantity names a line the document lacks: {entry.line_id}"
            )
        last[entry.line_id] = entry.qty
    return {line_id: last[line_id] for line_id in sorted(last, key=line_key)}


def choices_canonical(choices: Sequence[Choice], line_ids: Sequence[str]) -> Json:
    """The choices in effect (the last per (kind, target)), in K33 order."""
    return [choice.canonical() for choice in effective_choices(choices, line_ids).values()]


def confirmed_canonical(confirmed: Sequence[ConfirmedQty], line_ids: Sequence[str]) -> Json:
    """The confirmed quantities in effect (the last per line), in line order."""
    return [
        {"line_id": line_id, "qty": int_text(qty)}
        for line_id, qty in effective_confirmed(confirmed, line_ids).items()
    ]


# --- the normalized document ------------------------------------------------------------------


def _value_canonical(value: NormalValue | None) -> Json:
    if value is None:
        return None
    if isinstance(value, Fraction):
        return {"fraction": rational_json(value)}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if isinstance(value, str):
        return {"text": value}
    if isinstance(value, UnitValue):
        return {"unit": {"raw": value.raw, "unit": value.unit}}
    return {"code": {"code": value.code, "key": value.key}}


def _model_field_canonical(field: Field) -> Json:
    box = field.bbox
    return {
        "status": field.status.value,
        "value": field.value,
        "evidence_text": field.evidence_text,
        "page": None if field.page is None else int_text(field.page),
        "bbox": None
        if box is None
        else {
            "x0": int_text(box.x0),
            "y0": int_text(box.y0),
            "x1": int_text(box.x1),
            "y1": int_text(box.y1),
        },
    }


def _field_canonical(field: NormalizedField) -> Json:
    """Everything normalization kept: the model's output, the person's text as written (the
    last edit, T-NORM 7), where the value came from, the verdict and the value."""
    return {
        "kind": field.kind.value,
        "source": field.source.value,
        "model": _model_field_canonical(field.model_field),
        "edit": field.edit,
        "verdict": field.verdict.value,
        "value": _value_canonical(field.value),
    }


def doc_canonical(doc: NormalizedDoc) -> Json:
    """The normalized document, header fields by name and lines in document order."""
    return {
        "doc_type": doc.doc_type.value,
        "header": {field.name: _field_canonical(field) for field in doc.header.fields()},
        "lines": [
            {
                "line_id": line.line_id,
                "page": int_text(line.page),
                "fields": {field.name: _field_canonical(field) for field in line.fields()},
            }
            for line in doc.lines
        ],
    }


# --- master data --------------------------------------------------------------------------------


def _master_problems(world: WorldFile) -> list[str]:
    """What the rules need to compute exactly (beyond K29, which ``WorldFile`` checks):
    every conversion factor is positive and the base unit's is 1 (5.6: "기본 단위는 계수 1의
    환산이 있는 단위다"); every alias names an item; every purchase order line names an item
    and a unit with a conversion (4장 invariant), so its quantities convert to base units; the
    price lists keep the same invariant and have at most one row for a partner, an item and a
    day (``_price_list_problems``), so ``price_row`` has one answer."""
    problems: list[str] = []
    base_units = {item.code: item.base_unit for item in world.items}
    factors: dict[tuple[str, str], Fraction] = {}
    for conversion in world.pack_conversions:
        factor = decimal_fraction(conversion.per_base)
        if factor <= 0:
            problems.append(f"conversion {conversion.item}/{conversion.unit} is not positive")
        if base_units.get(conversion.item) == conversion.unit and factor != 1:
            problems.append(f"conversion of the base unit of {conversion.item} is not 1")
        factors[(conversion.item, conversion.unit)] = factor
    for alias in world.item_aliases:
        if alias.item not in base_units:
            problems.append(f"item alias {alias.partner}/{alias.partner_code}: no item")
    for order in world.purchase_orders:
        for line in order.lines:
            base = base_units.get(line.item)
            if base is None:
                problems.append(f"purchase order line {order.number}#{line.line_no}: no item")
            elif line.unit != base and (line.item, line.unit) not in factors:
                problems.append(
                    f"purchase order line {order.number}#{line.line_no}: unit without conversion"
                )
    return problems + _price_list_problems(world.price_lists, base_units, set(factors))


def _price_list_problems(
    rows: Sequence[PriceList], base_units: Mapping[str, str], converted: Set[tuple[str, str]]
) -> list[str]:
    """The 4장 invariants of the price lists: a row names an item, its unit is that item's base
    unit or has a conversion, and the periods of one partner and item do not overlap. Both
    ends of a period belong to it, so rows that share one day overlap and rows on two days in
    a row do not."""
    problems: list[str] = []
    for number, row in enumerate(rows, start=1):
        where = f"price list row {number} ({row.partner} {row.item})"
        base = base_units.get(row.item)
        if base is None:
            problems.append(f"{where}: no item")
        elif row.unit != base and (row.item, row.unit) not in converted:
            problems.append(f"{where}: unit {row.unit} is neither the base unit nor converted")
        problems += [
            f"{where}: period {row.valid_from}..{row.valid_to} overlaps "
            f"{other.valid_from}..{other.valid_to}"
            for other in rows[: number - 1]
            if (other.partner, other.item) == (row.partner, row.item)
            and row.valid_from <= other.valid_to
            and other.valid_from <= row.valid_to
        ]
    return problems


def price_row(rows: Sequence[PriceList], partner: str, item: str, on: date) -> PriceList | None:
    """The price list row of a customer and an item that applies on a day (S9: the purchase
    order's ``issue_date``), or None. Both ends of a period are included (5.6).
    ``MasterSnapshot`` refuses overlapping periods, so at most one row applies."""
    for row in rows:
        if row.partner == partner and row.item == item and row.valid_from <= on <= row.valid_to:
            return row
    return None


def _rows(rows: Sequence[Json]) -> list[Json]:
    """Rows whose order means nothing, sorted by their canonical bytes."""
    return sorted(rows, key=canonical_bytes)


def _line_canonical(line: PurchaseOrderLine) -> Json:
    return {
        "line_no": int_text(line.line_no),
        "item": line.item,
        "unit": line.unit,
        "qty": line.qty,
        "unit_price": line.unit_price,
        "due_date": None if line.due_date is None else line.due_date.isoformat(),
        "initial_received_qty": line.initial_received_qty,
    }


def _order_canonical(order: PurchaseOrder) -> Json:
    return {
        "number": order.number,
        "partner": order.partner,
        "order_date": order.order_date.isoformat(),
        "closed": order.closed,
        "lines": _rows([_line_canonical(line) for line in order.lines]),
    }


@dataclass(frozen=True, slots=True)
class MasterSnapshot:
    """The master data (RULES.md 4, 기준 데이터): the world's tables with the case's initial
    state added. ``world`` is a ``WorldFile``, so K29 uniqueness is already checked; the
    numbers the rules compute with are checked here (``_master_problems``)."""

    world: WorldFile

    def __post_init__(self) -> None:
        problems = _master_problems(self.world)
        if problems:
            raise ReconcileInputError("; ".join(problems))

    @classmethod
    def from_world(cls, world: WorldFile, initial: InitialState | None = None) -> MasterSnapshot:
        """The world with an initial state's purchase orders and price list rows added. A
        purchase order number the world already has fails (K30, via ``WorldFile``)."""
        if initial is None:
            return cls(world)
        merged = world.model_copy(
            update={
                "purchase_orders": [*world.purchase_orders, *initial.purchase_orders],
                "price_lists": [*world.price_lists, *initial.price_lists],
            }
        )
        return cls(WorldFile.model_validate(merged.model_dump()))

    def unit_aliases(self) -> dict[str, str]:
        """``UnitAlias`` as the mapping ``normalize`` takes (raw text to unit)."""
        return {alias.raw: alias.unit for alias in self.world.unit_aliases}

    def canonical(self) -> Json:
        world = self.world
        aliases: dict[str, Json] = {alias.raw: alias.unit for alias in world.unit_aliases}
        return {
            "company": {"biz_no": world.company.biz_no, "name": world.company.name},
            "partners": _rows(
                [
                    {
                        "biz_no": p.biz_no,
                        "name": p.name,
                        "is_customer": p.is_customer,
                        "is_supplier": p.is_supplier,
                    }
                    for p in world.partners
                ]
            ),
            "items": _rows(
                [
                    {"code": i.code, "name": i.name, "spec": i.spec, "base_unit": i.base_unit}
                    for i in world.items
                ]
            ),
            "pack_conversions": _rows(
                [
                    {"item": c.item, "unit": c.unit, "per_base": c.per_base}
                    for c in world.pack_conversions
                ]
            ),
            "unit_aliases": aliases,
            "item_aliases": _rows(
                [
                    {"partner": a.partner, "partner_code": a.partner_code, "item": a.item}
                    for a in world.item_aliases
                ]
            ),
            "price_lists": _rows(
                [
                    {
                        "partner": r.partner,
                        "item": r.item,
                        "unit": r.unit,
                        "unit_price": r.unit_price,
                        "valid_from": r.valid_from.isoformat(),
                        "valid_to": r.valid_to.isoformat(),
                    }
                    for r in world.price_lists
                ]
            ),
            "purchase_orders": _rows([_order_canonical(o) for o in world.purchase_orders]),
            "tolerances": _rows(
                [
                    {
                        "kind": t.kind.value,
                        "partner": t.partner,
                        "item": t.item,
                        "pct": t.pct,
                        "abs": t.abs,
                    }
                    for t in world.tolerances
                ]
            ),
        }


# --- rules, ledger, earlier documents ------------------------------------------------------------


RULES_VERSION: Final = f"mdcontract {contract_version}"
"""The rules this module implements: the contract version whose ``RULES.md`` they follow."""


@dataclass(frozen=True, slots=True)
class RuleConfig:
    """The version of the rules (5.6 ``rules``). Tolerances are master data (``Tolerance``,
    RULES.md 4), and the fallback when no tolerance row applies (pct 0, no abs; K37) is a rule,
    not a setting. A result computed under other rules has another ``rules`` hash."""

    version: str = RULES_VERSION

    def canonical(self) -> Json:
        return {"version": self.version}


@dataclass(frozen=True, slots=True)
class LedgerView:
    """The allocation sums of the purchase orders 5.6 names (``ledger``): every order of the
    partner whose number is the normalized ``supplier_biz_no``, the order whose number is the
    normalized ``po_number``, and the order a ``po`` choice names.

    ``po_numbers`` are the orders covered. ``allocated`` maps a purchase order line
    (``<po number>#<line_no>``) of a covered order to the sum of ``Allocation.qty_base`` for
    it (base units, K39); a line that is not there has nothing allocated. ``reconcile``
    refuses (``ReconcileInputError``) to compute the remaining quantity of a line whose order
    is not covered, instead of reading it as nothing allocated.
    """

    po_numbers: frozenset[str]
    allocated: Mapping[str, Fraction]

    def __post_init__(self) -> None:
        for po_line, total in self.allocated.items():
            parsed = parse_po_line(po_line)
            if parsed is None or parsed[0] not in self.po_numbers:
                raise ReconcileInputError(f"ledger line {po_line!r} is not of a covered order")
            if type(total) is not Fraction or total < 0:
                raise ReconcileInputError(f"ledger sum of {po_line!r} is a Fraction >= 0")
            try:
                decimal_text(total)  # sums of decimal quantities are terminating decimals
            except ValueError as error:
                raise ReconcileInputError(f"ledger sum of {po_line!r} is not a decimal") from error

    def allocated_to(self, po_number: str, line_no: int) -> Fraction:
        """The allocated sum of one line of a covered order."""
        if po_number not in self.po_numbers:
            raise ReconcileInputError(f"the ledger does not cover purchase order {po_number}")
        return self.allocated.get(f"{po_number}#{int_text(line_no)}", Fraction(0))

    def canonical(self) -> Json:
        # A zero sum and a missing line mean the same; only non-zero sums are written. The
        # object's keys are sorted by the serialization, not here.
        sums: dict[str, Json] = {
            po_line: rational_json(total) for po_line, total in self.allocated.items() if total
        }
        numbers: list[Json] = [*sorted(self.po_numbers)]
        return {"po_numbers": numbers, "allocated": sums}


@dataclass(frozen=True, slots=True)
class PriorDoc:
    """Another document for R10 (5.6 ``prior``, K17, K54): its file hash, route, and the
    normalized partner number, document number, issue date and total (``None`` where not
    determined). A document held after a failed read or as not_target has only ``sha256``.
    ``mda.reconcile.prior_doc`` derives the other values from a normalized document."""

    sha256: str
    route: Route | None = None
    partner_biz_no: str | None = None
    doc_number: str | None = None
    issue_date: date | None = None
    total: Fraction | None = None

    def __post_init__(self) -> None:
        if not is_sha256_hex(self.sha256):
            raise ReconcileInputError("sha256 is 64 lowercase hexadecimal digits")

    def canonical(self) -> Json:
        return {
            "sha256": self.sha256,
            "route": None if self.route is None else self.route.value,
            "partner_biz_no": self.partner_biz_no,
            "doc_number": self.doc_number,
            "issue_date": None if self.issue_date is None else self.issue_date.isoformat(),
            "total": None if self.total is None else rational_json(self.total),
        }


def prior_canonical(prior: Sequence[PriorDoc]) -> Json:
    """The documents of ``prior``, sorted (their order means nothing)."""
    return _rows([doc.canonical() for doc in prior])
