"""Property-based tests of the reconciliation (T-REC 15, Hypothesis).

No expected value comes from ``reconcile``: each property compares two runs whose inputs
RULES.md says must give the same (or a stated) result, or checks a bound worked out by hand
from 5.6 "허용 폭". Hypothesis runs derandomized and without an example database, so the runs
are the same everywhere and nothing is written to the work tree.
"""

import math
from collections.abc import Sequence
from datetime import date
from fractions import Fraction

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from mdcontract.enums import ChoiceKind, Route, RuleId, RuleResult
from mdcontract.extraction import ExtractionResult
from mdcontract.reconcile_result import ReconcileResult
from mdcontract.world import WorldFile

from mda.reconcile import prior_doc
from mda.reconcile_inputs import MasterSnapshot, PriorDoc
from tests.extraction_builders import absent, read
from tests.reconcile_builders import (
    ORDERS,
    SHA_2,
    SHA_3,
    A,
    delivery,
    doc_of,
    full_ledger,
    line_rule,
    order_row,
    po_line_row,
    priced_line,
    run,
    world,
)

PROPERTY = settings(deadline=None, derandomize=True, database=None, max_examples=60)

PO, ITEM, PO_LINE, UNIT, DOC_TYPE = (
    ChoiceKind.PO,
    ChoiceKind.ITEM,
    ChoiceKind.PO_LINE,
    ChoiceKind.UNIT,
    ChoiceKind.DOC_TYPE,
)
type ChoiceRow = tuple[ChoiceKind, str, str]

# A document whose rules depend on every kind of choice: no PO number, an unknown code.
DOC = delivery(
    [priced_line("30", "1000", index=1), priced_line("10", "2000", index=2, code="X9")],
    po_number=absent(),
)

POOL: list[ChoiceRow] = (
    [(PO, "doc", v) for v in ("PO-1", "PO-3", "PO-4", "NOPE")]
    + [(ITEM, t, v) for t in ("p1-1", "p1-2") for v in ("EX-100", "EX-200", "NOPE")]
    + [(PO_LINE, t, v) for t in ("p1-1", "p1-2") for v in ("PO-1#1", "PO-1#2", "PO-3#2", "PO-9#1")]
    + [(UNIT, t, v) for t in ("p1-1", "p1-2") for v in ("EA", "BOX", "KG")]
    + [(DOC_TYPE, "doc", v) for v in ("delivery_note", "purchase_order", "other")]
)
# Invalid whatever else is chosen: no such order, item, order line, unit or document kind.
ALWAYS_INVALID: list[ChoiceRow] = [
    (PO, "doc", "NOPE"),
    (ITEM, "p1-2", "NOPE"),
    (PO_LINE, "p1-1", "NOPE#1"),
    (UNIT, "p1-2", "KG"),
    (DOC_TYPE, "doc", "other"),
]


def _last_per_key(choices: Sequence[ChoiceRow]) -> list[ChoiceRow]:
    last: dict[tuple[ChoiceKind, str], ChoiceRow] = {}
    for choice in choices:
        last[(choice[0], choice[1])] = choice
    return list(last.values())


def _decisions(res: ReconcileResult) -> tuple[object, ...]:
    return (res.route, res.header_rules, res.line_rules, res.checks, res.links, res.summary)


@PROPERTY
@given(st.lists(st.sampled_from(POOL), max_size=12), st.data())
def test_only_the_last_choice_of_each_kind_and_target_counts(
    choices: list[ChoiceRow], data: st.DataObject
) -> None:
    in_effect = data.draw(st.permutations(_last_per_key(choices)))
    assert run(DOC, choices=choices) == run(DOC, choices=in_effect)


@PROPERTY
@given(st.lists(st.sampled_from(POOL), max_size=10), st.sampled_from(ALWAYS_INVALID))
def test_an_invalid_choice_is_the_same_as_no_choice(
    choices: list[ChoiceRow], bad: ChoiceRow
) -> None:
    key = (bad[0], bad[1])
    without = [c for c in choices if (c[0], c[1]) != key]
    with_bad = run(DOC, choices=[*choices, bad])
    assert _decisions(with_bad) == _decisions(run(DOC, choices=without))
    listed = {(c.kind, c.target, c.value) for c in with_bad.invalid_choices}
    # Outbound and not_target results judge the doc_type choice only (mda/reconcile.py).
    judged = with_bad.route is Route.INBOUND or bad[0] is DOC_TYPE
    assert (bad in listed) is judged


@PROPERTY
@given(
    ordered=st.integers(min_value=1, max_value=500),
    pct=st.one_of(st.none(), st.integers(min_value=0, max_value=30)),
    abs_=st.one_of(st.none(), st.integers(min_value=0, max_value=60)),
    allocated_share=st.fractions(min_value=0, max_value=1),
)
def test_over_tolerance_boundary_plus_one_turns_within_into_mismatch(
    ordered: int, pct: int | None, abs_: int | None, allocated_share: Fraction
) -> None:
    if pct is None and abs_ is None:
        pct = 10
    allocated = math.floor(ordered * allocated_share)
    remaining = ordered - allocated
    # The largest whole excess inside: excess <= ordered x pct / 100 and excess <= abs.
    bounds = [b for b in (None if pct is None else ordered * pct // 100, abs_) if b is not None]
    largest = min(bounds)
    assume(largest >= 1)
    tolerance = {
        "kind": "over",
        "partner": A,
        "item": "EX-100",
        "pct": None if pct is None else str(pct),
        "abs": None if abs_ is None else str(abs_),
    }
    orders = [
        order_row("PO-1", A, "2026-10-01", [po_line_row(1, "EX-100", "EA", str(ordered), "1000")])
    ]
    master = MasterSnapshot(world(orders, [tolerance]))
    ledger = full_ledger(master, {"PO-1#1": Fraction(allocated)} if allocated else {})

    def r8(qty: int) -> RuleResult:
        res = run(delivery([priced_line(str(qty), "1000")]), master=master, ledger=ledger)
        return line_rule(res, RuleId.R8).result

    edge = remaining + largest
    assert (r8(edge), r8(edge + 1)) == (RuleResult.WITHIN, RuleResult.MISMATCH)


@PROPERTY
@given(
    qty=st.integers(min_value=1, max_value=200),
    abs_=st.integers(min_value=1, max_value=5000),
    pct=st.integers(min_value=1, max_value=20),
)
def test_price_tolerance_boundary_plus_one_turns_within_into_mismatch(
    qty: int, abs_: int, pct: int
) -> None:
    # Reference 1,000 per EA (PO-1#1). pct alone: difference <= 1000 x pct / 100 = 10 x pct.
    # abs alone: difference x qty <= abs, so the largest whole difference is abs // qty.
    for row, largest in (
        ({"pct": str(pct), "abs": None}, 10 * pct),
        ({"pct": None, "abs": str(abs_)}, abs_ // qty),
    ):
        if largest < 1:
            continue
        tolerance = {"kind": "price", "partner": A, "item": None} | row
        master = MasterSnapshot(world(ORDERS, [tolerance]))

        def r9(unit_price: int, master: MasterSnapshot = master) -> RuleResult:
            res = run(delivery([priced_line(str(qty), str(unit_price))]), master=master)
            return line_rule(res, RuleId.R9).result

        assert (r9(1000 + largest), r9(1001 + largest)) == (RuleResult.WITHIN, RuleResult.MISMATCH)


TABLES = (
    "partners",
    "items",
    "pack_conversions",
    "unit_aliases",
    "item_aliases",
    "price_lists",
    "purchase_orders",
    "tolerances",
)
PRIOR = [
    PriorDoc(sha256=SHA_2),  # held after a failed read: its hash only (K17)
    prior_doc(SHA_3, Route.INBOUND, doc_of(delivery())),  # every value: a suspected duplicate
    prior_doc("4" * 64, Route.INBOUND, doc_of(delivery(doc_number=read("TS-9")))),
    prior_doc("5" * 64, Route.OUTBOUND, doc_of(delivery())),
    PriorDoc(
        sha256="6" * 64,
        route=Route.INBOUND,
        partner_biz_no=A,
        doc_number=None,
        issue_date=date(2026, 11, 13),
        total=Fraction(66000),
    ),
]
ALLOCATED = {"PO-1#1": Fraction(10), "PO-3#1": Fraction(5), "PO-2#1": Fraction(12)}


@PROPERTY
@given(st.data())
def test_meaningless_input_orders_do_not_change_the_digest(data: st.DataObject) -> None:
    expected = run(
        DOC, choices=[(PO, "doc", "PO-1")], prior=PRIOR, ledger=full_ledger(allocated=ALLOCATED)
    )
    tables = world().model_dump()
    for table in TABLES:
        tables[table] = data.draw(st.permutations(tables[table]))
    master = MasterSnapshot(WorldFile.model_validate(tables))
    allocated = dict(data.draw(st.permutations(list(ALLOCATED.items()))))
    got = run(
        DOC,
        choices=[(PO, "doc", "PO-1")],
        master=master,
        prior=data.draw(st.permutations(PRIOR)),
        ledger=full_ledger(master, allocated),
    )
    assert got.digest == expected.digest
    assert got == expected


def test_digest_property_has_earlier_documents_with_every_value() -> None:
    full = [
        doc for doc in PRIOR[1:4] if None not in (doc.route, doc.partner_biz_no, doc.doc_number)
    ]
    assert len(full) == 3
    assert all(doc.issue_date is not None and doc.total is not None for doc in full)
    res = run(
        DOC, choices=[(PO, "doc", "PO-1")], prior=PRIOR, ledger=full_ledger(allocated=ALLOCATED)
    )
    assert res.header_rules[-1].result is RuleResult.HUMAN  # R10 compares them


# Choices whose validity depends on the other inputs: PO-4 is B's (invalid while R2 finds A,
# valid when R2 is not MATCH, K6); a po_line of another order than the one chosen now; a unit
# for a line whose item is not resolved, or BOX for EX-200 (no conversion).
CONTEXT_POOL: list[ChoiceRow] = (
    [(PO, "doc", v) for v in ("PO-1", "PO-2", "PO-3", "PO-4")]
    + [(PO_LINE, "p1-1", v) for v in ("PO-1#1", "PO-1#2", "PO-2#1", "PO-3#1", "PO-3#2")]
    + [(PO_LINE, "p1-2", v) for v in ("PO-1#1", "PO-1#2", "PO-3#2")]
    + [(ITEM, "p1-2", v) for v in ("EX-100", "EX-200")]
    + [(UNIT, t, v) for t in ("p1-1", "p1-2") for v in ("EA", "BOX")]
)
DOC_UNREGISTERED = delivery(
    [priced_line("30", "1000", index=1), priced_line("10", "2000", index=2, code="X9")],
    po_number=absent(),
    supplier_biz_no=read("212-81-40633"),
)


@PROPERTY
@given(
    st.sampled_from([DOC, DOC_UNREGISTERED]), st.lists(st.sampled_from(CONTEXT_POOL), max_size=12)
)
def test_dropping_the_listed_invalid_choices_changes_no_judgment(
    doc: ExtractionResult, choices: list[ChoiceRow]
) -> None:
    res = run(doc, choices=choices)
    listed = {(c.kind, c.target) for c in res.invalid_choices}
    kept = [c for c in choices if (c[0], c[1]) not in listed]
    again = run(doc, choices=kept)
    assert _decisions(again) == _decisions(res)
    assert again.invalid_choices == []


@pytest.mark.parametrize(
    ("doc", "choices", "invalid"),
    [
        (DOC, [(PO, "doc", "PO-4")], [(PO, "doc")]),
        (DOC_UNREGISTERED, [(PO, "doc", "PO-4")], []),
        (
            DOC,
            [(PO, "doc", "PO-3"), (PO_LINE, "p1-1", "PO-3#2"), (PO, "doc", "PO-1")],
            [(PO_LINE, "p1-1")],
        ),
        (DOC, [(PO, "doc", "PO-1"), (UNIT, "p1-2", "EA")], [(UNIT, "p1-2")]),
        (
            DOC,
            [(PO, "doc", "PO-1"), (ITEM, "p1-2", "EX-200"), (UNIT, "p1-2", "BOX")],
            [(UNIT, "p1-2")],
        ),
        (DOC, [(PO, "doc", "PO-1"), (ITEM, "p1-2", "EX-200"), (UNIT, "p1-2", "EA")], []),
    ],
)
def test_context_pool_makes_choices_invalid_by_context(
    doc: ExtractionResult, choices: list[ChoiceRow], invalid: list[tuple[ChoiceKind, str]]
) -> None:
    assert all(choice in CONTEXT_POOL for choice in choices)
    res = run(doc, choices=choices)
    assert [(c.kind, c.target) for c in res.invalid_choices] == invalid
