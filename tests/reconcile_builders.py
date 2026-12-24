"""A small hand-made world and helpers for the reconciliation tests.

The world is the one of the contract's ``examples/review_cases.md`` (section 1) with the
contract examples' fictional names and business numbers: our company 예시정밀 (105-81-23456),
suppliers A 예시금속 (214-86-12345) and B 예시소재 (609-87-01234), customer K 예시기계
(312-81-45678). ``UNREGISTERED`` is in no partner row. Every number is made up.

Purchase orders (all open, nothing received at first, due 2026-11-30):

======  =======  ==========  ====  ======  ====  ===  ======
number  partner  order date  line  item    unit  qty  price
======  =======  ==========  ====  ======  ====  ===  ======
PO-1    A        2026-10-01  1     EX-100  EA    100  1000
PO-1    A        2026-10-01  2     EX-200  EA    50   2000
PO-2    A        2026-10-05  1     EX-100  BOX   10   12000
PO-3    A        2026-10-10  1     EX-100  EA    50   1000
PO-3    A        2026-10-10  2     EX-100  EA    50   1000
PO-4    B        2026-10-12  1     EX-100  EA    100  1000
======  =======  ==========  ====  ======  ====  ===  ======

EX-100 브래킷 SUS304 2T (EA; BOX holds 12), EX-200 볼트 M6x20 (EA), EX-300 와셔 M6 (EA).
Aliases: A's ``SM-77`` and K's ``KM-100`` are EX-100. Tolerances: over (A, EX-100) pct 10;
price (A, any item) pct 2 and abs 1,000 won.
"""

from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Final

from mdcontract.enums import ChoiceKind, DocType, RuleId, RuleResult
from mdcontract.extraction import ExtractionResult, Field, Line
from mdcontract.reconcile_result import LineRule, ReconcileResult
from mdcontract.world import WorldFile

from mda.normalize import FieldEdit, NormalizedDoc, normalize
from mda.reconcile import reconcile
from mda.reconcile_inputs import (
    Choice,
    ConfirmedQty,
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    RuleConfig,
)
from tests.extraction_builders import extraction, header, line, read, read_ev

OUR = "1058123456"
A = "2148612345"
B = "6098701234"
K = "3128145678"
K2 = "5038691727"
UNREGISTERED = "2128140633"

SHA_1: Final = "1" * 64
SHA_2: Final = "2" * 64
SHA_3: Final = "3" * 64


def po_line_row(
    no: int, item: str, unit: str, qty: str, price: str, received: str = "0"
) -> dict[str, object]:
    return {
        "line_no": no,
        "item": item,
        "unit": unit,
        "qty": qty,
        "unit_price": price,
        "due_date": "2026-11-30",
        "initial_received_qty": received,
    }


def order_row(
    number: str, partner: str, date: str, lines: list[dict[str, object]], closed: bool = False
) -> dict[str, object]:
    return {
        "number": number,
        "partner": partner,
        "order_date": date,
        "closed": closed,
        "lines": lines,
    }


ORDERS: Final = [
    order_row(
        "PO-1",
        A,
        "2026-10-01",
        [
            po_line_row(1, "EX-100", "EA", "100", "1000"),
            po_line_row(2, "EX-200", "EA", "50", "2000"),
        ],
    ),
    order_row("PO-2", A, "2026-10-05", [po_line_row(1, "EX-100", "BOX", "10", "12000")]),
    order_row(
        "PO-3",
        A,
        "2026-10-10",
        [
            po_line_row(1, "EX-100", "EA", "50", "1000"),
            po_line_row(2, "EX-100", "EA", "50", "1000"),
        ],
    ),
    order_row("PO-4", B, "2026-10-12", [po_line_row(1, "EX-100", "EA", "100", "1000")]),
]

TOLERANCES: Final = [
    {"kind": "over", "partner": A, "item": "EX-100", "pct": "10", "abs": None},
    {"kind": "price", "partner": A, "item": None, "pct": "2", "abs": "1000"},
]


def world(
    orders: Sequence[Mapping[str, object]] = ORDERS,
    tolerances: Sequence[Mapping[str, object]] = TOLERANCES,
    price_lists: Sequence[Mapping[str, object]] = (),
) -> WorldFile:
    return WorldFile.model_validate(
        {
            "company": {"biz_no": OUR, "name": "예시정밀 주식회사"},
            "partners": [
                {"biz_no": A, "name": "예시금속", "is_customer": False, "is_supplier": True},
                {"biz_no": B, "name": "예시소재", "is_customer": False, "is_supplier": True},
                {"biz_no": K, "name": "예시기계", "is_customer": True, "is_supplier": False},
            ],
            "items": [
                {"code": "EX-100", "name": "브래킷", "spec": "SUS304 2T", "base_unit": "EA"},
                {"code": "EX-200", "name": "볼트", "spec": "M6x20", "base_unit": "EA"},
                {"code": "EX-300", "name": "와셔", "spec": "M6", "base_unit": "EA"},
            ],
            "pack_conversions": [
                {"item": "EX-100", "unit": "EA", "per_base": "1"},
                {"item": "EX-100", "unit": "BOX", "per_base": "12"},
                {"item": "EX-200", "unit": "EA", "per_base": "1"},
                {"item": "EX-300", "unit": "EA", "per_base": "1"},
            ],
            "unit_aliases": [
                {"raw": "EA", "unit": "EA"},
                {"raw": "ea", "unit": "EA"},
                {"raw": "개", "unit": "EA"},
                {"raw": "PCS", "unit": "EA"},
                {"raw": "BOX", "unit": "BOX"},
                {"raw": "박스", "unit": "BOX"},
            ],
            "item_aliases": [
                {"partner": A, "partner_code": "SM-77", "item": "EX-100"},
                {"partner": K, "partner_code": "KM-100", "item": "EX-100"},
            ],
            "price_lists": list(price_lists),
            "purchase_orders": list(orders),
            "tolerances": list(tolerances),
        }
    )


MASTER: Final = MasterSnapshot(world())


# --- the outbound world: price lists and a second customer ----------------------------------


def price_list_row(
    partner: str, item: str, unit: str, unit_price: str, start: str, end: str
) -> dict[str, object]:
    return {
        "partner": partner,
        "item": item,
        "unit": unit,
        "unit_price": unit_price,
        "valid_from": start,
        "valid_to": end,
    }


PRICE_LISTS: Final = [
    price_list_row(K, "EX-100", "BOX", "10800", "2026-01-01", "2026-06-30"),  # 900 per EA
    price_list_row(K, "EX-100", "EA", "1000", "2026-07-01", "2026-12-31"),
    price_list_row(K, "EX-200", "EA", "2000", "2026-01-01", "2026-12-31"),
    price_list_row(K2, "EX-100", "BOX", "10000", "2026-01-01", "2026-12-31"),  # 2500/3 per EA
]
"""K's EX-100 has a row per half year; EX-300 has none. K2's EX-100 does not divide by 12."""


def outbound_world(
    tolerances: Sequence[Mapping[str, object]] = (),
    price_lists: Sequence[Mapping[str, object]] = PRICE_LISTS,
) -> WorldFile:
    """``world`` with a second customer K2 (예시설비), whose code ``KM-100`` is EX-200 (K's
    ``KM-100`` is EX-100) and whose ``KM-200`` K does not have, and customer price lists."""
    data = world(tolerances=tolerances, price_lists=price_lists).model_dump()
    data["partners"].append(
        {"biz_no": K2, "name": "예시설비", "is_customer": True, "is_supplier": False}
    )
    data["item_aliases"] += [
        {"partner": K2, "partner_code": "KM-100", "item": "EX-200"},
        {"partner": K2, "partner_code": "KM-200", "item": "EX-200"},
    ]
    return WorldFile.model_validate(data)


OUTBOUND: Final = MasterSnapshot(outbound_world())


def full_ledger(
    master: MasterSnapshot = MASTER, allocated: Mapping[str, Fraction] | None = None
) -> LedgerView:
    """A ledger covering every purchase order of the master (a superset of what 5.6 names,
    which the rules accept), with the given allocation sums."""
    numbers = frozenset(order.number for order in master.world.purchase_orders)
    return LedgerView(po_numbers=numbers, allocated=dict(allocated or {}))


def delivery(
    lines: list[Line] | None = None,
    doc_type: DocType = DocType.DELIVERY_NOTE,
    /,
    **fields: Field,
) -> ExtractionResult:
    """A delivery note for PO-1 from A to us; ``fields`` replace header fields. The default
    line is EX-100 브래킷 SUS304 2T, 60 EA x 1,000 = 60,000 (supply 60,000, tax 6,000, total
    66,000)."""
    return extraction(header(**({"po_number": read("PO-1")} | fields)), lines, doc_type)


def customer_order(lines: list[Line] | None = None, /, **fields: Field) -> ExtractionResult:
    """A purchase order KO-1 from customer K to us, issued 2026-11-13; ``fields`` replace header
    fields. The default line is ``delivery``'s: EX-100, 60 EA x 1,000 (K's price list then)."""
    head: dict[str, Field] = {
        "doc_number": read("KO-1"),
        "po_number": read("KO-1"),
        "supplier_name": read("예시정밀 주식회사"),
        "supplier_biz_no": read(OUR),
        "buyer_name": read("예시기계"),
        "buyer_biz_no": read(K),
    }
    return extraction(header(**(head | fields)), lines, DocType.PURCHASE_ORDER)


def priced_line(
    qty: str,
    unit_price: str,
    /,
    *,
    page: int = 1,
    index: int = 1,
    unit: str | Field = "EA",
    code: str | Field = "EX-100",
    **fields: Field,
) -> Line:
    """A line of ``qty`` ``unit`` at ``unit_price``; the amount is the product when both are
    integers. ``fields`` replace any field (``qty=unreadable()`` and so on)."""
    amount = str(int(qty) * int(unit_price)) if qty.isdigit() and unit_price.isdigit() else "0"
    base: dict[str, Field] = {
        "item_code": read(code) if isinstance(code, str) else code,
        "unit": read(unit) if isinstance(unit, str) else unit,
        "qty": read(qty),
        "unit_price": read(unit_price),
        "amount": read_ev(amount, amount),
    }
    return line(page, index, **(base | fields))


def doc_of(result: ExtractionResult, edits: Sequence[tuple[str, str]] = ()) -> NormalizedDoc:
    return normalize(
        result, [FieldEdit(path, value) for path, value in edits], MASTER.unit_aliases()
    )


def run(
    result: ExtractionResult | None = None,
    *,
    edits: Sequence[tuple[str, str]] = (),
    choices: Iterable[tuple[ChoiceKind, str, str]] = (),
    confirmed: Iterable[tuple[str, int]] = (),
    master: MasterSnapshot = MASTER,
    ledger: LedgerView | None = None,
    prior: Sequence[PriorDoc] = (),
    sha256: str = SHA_1,
    seq: int = 1,
) -> ReconcileResult:
    """Normalize and reconcile one document."""
    doc = normalize(
        delivery() if result is None else result,
        [FieldEdit(path, value) for path, value in edits],
        master.unit_aliases(),
    )
    return reconcile(
        DocContext(seq=seq, sha256=sha256),
        doc,
        [Choice(kind, target, value) for kind, target, value in choices],
        [ConfirmedQty(line_id, qty) for line_id, qty in confirmed],
        master,
        RuleConfig(),
        full_ledger(master) if ledger is None else ledger,
        list(prior),
    )


def results(res: ReconcileResult) -> dict[str, RuleResult]:
    """``R1`` for document rules, ``R5:p1-1`` for line rules."""
    out: dict[str, RuleResult] = {rule.rule.value: rule.result for rule in res.header_rules}
    for rule in res.line_rules:
        out[f"{rule.rule.value}:{rule.line_id}"] = rule.result
    return out


def line_rule(res: ReconcileResult, rule: RuleId, line_id: str = "p1-1") -> LineRule:
    for found in res.line_rules:
        if found.rule is rule and found.line_id == line_id:
            return found
    raise KeyError((rule, line_id))


def reasons(res: ReconcileResult) -> list[tuple[str, str | None, str | None]]:
    """The summary's items as (code, rule, line), blocking or review."""
    items = [(b.code.value, b.rule, b.line_id) for b in res.summary.blocking] + [
        (r.code.value, r.rule, r.line_id) for r in res.summary.review_reasons
    ]
    return [(code, None if rule is None else rule.value, line_id) for code, rule, line_id in items]
