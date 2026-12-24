"""Outbound rules S1 to S10 and the outbound summary (RULES.md 5.6, 5.7): the outbound parts of
T-REC 1 to 6, 8, 9 and 12 to 14, and K55.

Every expected result is worked out by hand from the 5.6 and 5.7 tables (the first row that
fits) and the "못 박음" bullets, never taken from ``reconcile``'s output. The world is
``tests.reconcile_builders.outbound_world``; the default document is a purchase order KO-1 from
customer K to us, issued 2026-11-13, one line EX-100 60 EA x 1,000 = 60,000, which is K's price
list price then. No tolerance row unless a test gives one (pct 0, no abs; K37).
"""

from collections.abc import Mapping, Sequence
from datetime import date
from fractions import Fraction

import pytest
from mdcontract.enums import (
    Basis,
    CheckId,
    CheckResult,
    ChoiceKind,
    Route,
    RuleId,
    RuleResult,
    ToleranceKind,
)
from mdcontract.extraction import ExtractionResult, Field
from mdcontract.reconcile_result import Rational, ReconcileResult, RuleDetail

from mda.reconcile import _index, prior_doc
from mda.reconcile_inputs import MasterSnapshot, PriorDoc, price_row
from tests.extraction_builders import absent, read, read_ev, unreadable
from tests.reconcile_builders import (
    K2,
    OUR,
    OUTBOUND,
    SHA_1,
    SHA_2,
    UNREGISTERED,
    A,
    K,
    customer_order,
    delivery,
    doc_of,
    line_rule,
    outbound_world,
    priced_line,
    reasons,
    results,
    run,
)

MATCH, WITHIN, MISMATCH, NA, HUMAN = (
    RuleResult.MATCH,
    RuleResult.WITHIN,
    RuleResult.MISMATCH,
    RuleResult.NA,
    RuleResult.HUMAN,
)
PO, ITEM, PO_LINE, UNIT, DOC_TYPE = (
    ChoiceKind.PO,
    ChoiceKind.ITEM,
    ChoiceKind.PO_LINE,
    ChoiceKind.UNIT,
    ChoiceKind.DOC_TYPE,
)
CLEAN, REVIEW, BLOCKED = "clean", "needs_review", "blocked"


def order(
    result: ExtractionResult | None = None,
    *,
    tolerances: Sequence[Mapping[str, object]] = (),
    choices: Sequence[tuple[ChoiceKind, str, str]] = (),
    confirmed: Sequence[tuple[str, int]] = (),
    edits: Sequence[tuple[str, str]] = (),
    prior: Sequence[PriorDoc] = (),
) -> ReconcileResult:
    return run(
        customer_order() if result is None else result,
        master=MasterSnapshot(outbound_world(tolerances)) if tolerances else OUTBOUND,
        choices=choices,
        confirmed=confirmed,
        edits=edits,
        prior=prior,
    )


def one(qty: str = "60", unit_price: str = "1000", /, **fields: Field) -> ExtractionResult:
    """The default order with one line of ``qty`` at ``unit_price``; ``fields`` replace its
    fields."""
    return customer_order([priced_line(qty, unit_price).model_copy(update=fields)])


def price(
    partner: str | None, item: str | None, pct: str | None, abs_: str | None
) -> dict[str, object]:
    return {"kind": "price", "partner": partner, "item": item, "pct": pct, "abs": abs_}


def state(res: ReconcileResult) -> str:
    return res.summary.state.value


def line_results(res: ReconcileResult, line_id: str = "p1-1") -> list[RuleResult]:
    """S5, S7 and S9 of a line."""
    return [line_rule(res, rule, line_id).result for rule in (RuleId.S5, RuleId.S7, RuleId.S9)]


def s9(res: ReconcileResult) -> RuleResult:
    return line_rule(res, RuleId.S9).result


# --- the shape of the result --------------------------------------------------


def test_a_clean_order() -> None:
    res = order()
    assert res.route is Route.OUTBOUND
    assert [rule.rule.value for rule in res.header_rules] == ["S1", "S2", "S10"]
    assert [rule.rule.value for rule in res.line_rules] == ["S5", "S7", "S9"]
    assert set(results(res).values()) == {MATCH}
    assert {r.basis for r in res.header_rules} | {r.basis for r in res.line_rules} == {Basis.AUTO}
    assert [check.check.value for check in res.checks] == ["C1", "C2", "C3", "C4"]
    assert (res.links, res.invalid_choices) == ([], [])
    assert (state(res), reasons(res)) == (CLEAN, [])


def test_k33_lines_come_in_page_order() -> None:
    # A valid extraction may list page 2 before page 1. Both quantities are 0 (blocked).
    lines = [
        priced_line("0", "2000", page=2, code="EX-200"),
        priced_line("0", "1000", page=1),
    ]
    res = order(customer_order(lines))
    assert [(rule.line_id, rule.rule.value) for rule in res.line_rules] == [
        ("p1-1", "S5"),
        ("p1-1", "S7"),
        ("p1-1", "S9"),
        ("p2-1", "S5"),
        ("p2-1", "S7"),
        ("p2-1", "S9"),
    ]
    assert [check.line_id for check in res.checks] == ["p1-1", "p2-1", None, None, None]
    assert reasons(res) == [
        ("qty_unreadable_or_zero", None, "p1-1"),
        ("qty_unreadable_or_zero", None, "p2-1"),
    ]


# --- T-REC 1: S1 받는 쪽, S2 거래처 -------------------------------------------------


@pytest.mark.parametrize(
    ("supplier", "expected"),
    [
        (unreadable(), NA),
        (absent(), NA),
        (read("12345"), NA),  # 꼴이 맞지 않음 is 읽지 못함
        (read("105-81-23456"), MATCH),  # our number
        (read(A), MISMATCH),
    ],
)
def test_t_rec_1_s1(supplier: Field, expected: RuleResult) -> None:
    assert results(order(customer_order(supplier_biz_no=supplier)))["S1"] is expected


@pytest.mark.parametrize(
    ("buyer", "expected"),
    [
        (unreadable(), NA),
        (absent(), NA),
        (read("312-81-45678"), MATCH),  # K, a registered customer
        (read(UNREGISTERED), MISMATCH),  # not registered
        (read(A), MISMATCH),  # registered, but a supplier only
    ],
)
def test_t_rec_1_s2(buyer: Field, expected: RuleResult) -> None:
    assert results(order(customer_order(buyer_biz_no=buyer)))["S2"] is expected


# --- T-REC 1, 8: S5 품목 --------------------------------------------------------


def test_t_rec_1_s5_row1_valid_item_choice() -> None:
    res = order(one(item_code=read("ZZ-1")), choices=[(ITEM, "p1-1", "EX-100")])
    s5 = line_rule(res, RuleId.S5)
    assert (s5.result, s5.basis, s5.detail) == (MATCH, Basis.HUMAN, RuleDetail(item="EX-100"))
    # K13: the rules after it rest on the choice and stay auto.
    assert line_rule(res, RuleId.S7).basis is line_rule(res, RuleId.S9).basis is Basis.AUTO
    assert state(res) == CLEAN


def test_t_rec_1_s5_row2_code_not_read() -> None:
    # Candidates by name and spec: 브래킷 SUS304 2T is EX-100.
    s5 = line_rule(order(one(item_code=absent())), RuleId.S5)
    assert (s5.result, s5.detail) == (HUMAN, RuleDetail(candidates=["EX-100"]))


def test_t_rec_1_s5_row3_our_code() -> None:
    s5 = line_rule(order(), RuleId.S5)
    assert (s5.result, s5.detail) == (MATCH, RuleDetail(item="EX-100"))


@pytest.mark.parametrize(("buyer", "item"), [(K, "EX-100"), (K2, "EX-200")])
def test_t_rec_1_s5_row4_the_customers_own_alias(buyer: str, item: str) -> None:
    # KM-100 is EX-100 in K's table and EX-200 in K2's.
    doc = customer_order([priced_line("60", "1000", code="KM-100")], buyer_biz_no=read(buyer))
    s5 = line_rule(order(doc), RuleId.S5)
    assert (s5.result, s5.basis, s5.detail) == (MATCH, Basis.AUTO, RuleDetail(item=item))


@pytest.mark.parametrize("code", ["KM-200", "SM-77"])  # K2's code, supplier A's code
def test_s5_another_partners_code_is_not_used(code: str) -> None:
    other_text = {"item_name": read("모름"), "spec": read("모름")}
    s5 = line_rule(order(one(item_code=read(code), **other_text)), RuleId.S5)
    # Not a candidate either: K has no such code, and nothing has that name.
    assert (s5.result, s5.detail) == (HUMAN, RuleDetail(candidates=[]))


@pytest.mark.parametrize("buyer", [unreadable(), read(UNREGISTERED)])
def test_k7_no_alias_while_s2_is_not_match(buyer: Field) -> None:
    line = priced_line("60", "1000", code="KM-100", item_name=read("모름"))
    s5 = line_rule(order(customer_order([line], buyer_biz_no=buyer)), RuleId.S5)
    assert (s5.result, s5.detail) == (HUMAN, RuleDetail(candidates=[]))


def test_k7_a_partner_that_is_no_customer_does_not_lend_its_alias() -> None:
    # A is registered, as a supplier only: S2 MISMATCH, though A's table has SM-77.
    line = priced_line("60", "1000", code="SM-77", item_name=read("모름"))
    res = order(customer_order([line], buyer_biz_no=read(A)))
    s5 = line_rule(res, RuleId.S5)
    assert results(res)["S2"] is MISMATCH
    assert (s5.result, s5.detail) == (HUMAN, RuleDetail(candidates=[]))
    assert reasons(res) == [
        ("human_unresolved", "S5", "p1-1"),
        ("customer_not_matched", "S2", None),
    ]


@pytest.mark.parametrize("code", ["EX-100", "KM-100"])  # our code, K's code: both EX-100
def test_s5_a_choice_comes_before_the_code_as_written(code: str) -> None:
    res = order(one("60", "2000", item_code=read(code)), choices=[(ITEM, "p1-1", "EX-200")])
    s5 = line_rule(res, RuleId.S5)
    assert (s5.result, s5.basis, s5.detail) == (MATCH, Basis.HUMAN, RuleDetail(item="EX-200"))
    assert s9(res) is MATCH  # against EX-200's 2,000


def test_t_rec_1_s5_row5_candidates_are_not_taken() -> None:
    # "km100" has the code_key of K's KM-100 (EX-100); name and spec are EX-200's.
    line = one(item_code=read("km100"), item_name=read("볼트"), spec=read("M6x20"))
    s5 = line_rule(order(line), RuleId.S5)
    assert (s5.result, s5.detail) == (HUMAN, RuleDetail(candidates=["EX-100", "EX-200"]))


# --- T-REC 1, 8: S7 단위 --------------------------------------------------------


def test_t_rec_1_s7_row1_s5_not_match() -> None:
    res = order(one(item_code=read("ZZ-1")))
    assert line_results(res) == [HUMAN, NA, NA]


def test_t_rec_1_s7_row2_valid_unit_choice() -> None:
    # The document says EA; a person picks BOX. 60 BOX at 12,000 a BOX is 1,000 an EA (K19).
    res = order(one("60", "12000"), choices=[(UNIT, "p1-1", "BOX")])
    s7 = line_rule(res, RuleId.S7)
    assert (s7.result, s7.basis, s7.detail) == (MATCH, Basis.HUMAN, RuleDetail(unit="BOX"))
    assert s9(res) is MATCH
    # Without the choice it is 12,000 an EA.
    assert s9(order(one("60", "12000"))) is MISMATCH


@pytest.mark.parametrize("unit", [unreadable(), absent(), read("통")])
def test_t_rec_1_s7_row3_unit_not_read_or_unknown(unit: Field) -> None:
    res = order(one(unit=unit))
    assert line_results(res) == [MATCH, HUMAN, NA]
    assert line_rule(res, RuleId.S7).detail == RuleDetail()


@pytest.mark.parametrize(("written", "unit"), [("개", "EA"), ("박스", "BOX")])
def test_t_rec_1_s7_row4_a_unit_with_a_conversion(written: str, unit: str) -> None:
    s7 = line_rule(order(one(unit=read(written))), RuleId.S7)
    # ``converted`` belongs to R7: there is no purchase order line to differ from.
    assert (s7.result, s7.basis, s7.detail) == (MATCH, Basis.AUTO, RuleDetail(unit=unit))


def test_t_rec_1_s7_row5_no_conversion() -> None:
    res = order(one("5", "2000", item_code=read("EX-200"), unit=read("BOX")))
    assert line_results(res) == [MATCH, HUMAN, NA]


# --- T-REC 1, 2: S9 단가 --------------------------------------------------------


@pytest.mark.parametrize("buyer", [unreadable(), read(UNREGISTERED)])  # S2 NA, S2 MISMATCH
def test_t_rec_2_s2_not_match_makes_s9_na_only(buyer: Field) -> None:
    res = order(customer_order(buyer_biz_no=buyer))
    assert line_results(res) == [MATCH, MATCH, NA]
    assert line_rule(res, RuleId.S9).detail == RuleDetail()


def test_t_rec_2_a_line_does_not_touch_another() -> None:
    lines = [
        priced_line("30", "1000", index=1, code="ZZ-1"),
        priced_line("30", "1000", index=2, unit="통"),
        priced_line("10", "2000", index=3, code="EX-200"),
    ]
    res = order(customer_order(lines))
    assert line_results(res, "p1-1") == [HUMAN, NA, NA]
    assert line_results(res, "p1-2") == [MATCH, HUMAN, NA]
    assert line_results(res, "p1-3") == [MATCH, MATCH, MATCH]


@pytest.mark.parametrize("unit_price", [unreadable(), absent(), read("1.000.0")])
def test_t_rec_1_s9_row1_price_not_read(unit_price: Field) -> None:
    rule = line_rule(order(one(unit_price=unit_price)), RuleId.S9)
    assert (rule.result, rule.detail) == (NA, RuleDetail())


@pytest.mark.parametrize("issued", [unreadable(), absent(), read("11/13")])
def test_t_rec_1_s9_row1_issue_date_not_read(issued: Field) -> None:
    rule = line_rule(order(customer_order(issue_date=issued)), RuleId.S9)
    assert (rule.result, rule.detail) == (NA, RuleDetail())


def test_t_rec_1_s9_row1_comes_before_no_price_list_row() -> None:
    # EX-300 is in no price list: HUMAN with a price, NA without one.
    assert s9(order(one(item_code=read("EX-300"), unit_price=unreadable()))) is NA


def test_t_rec_1_s9_row2_no_price_list_row() -> None:
    rule = line_rule(order(one("60", "50", item_code=read("EX-300"))), RuleId.S9)
    assert (rule.result, rule.basis) == (HUMAN, Basis.AUTO)
    assert rule.detail == RuleDetail(unit_price_base=Rational(num="50", den="1"))


def test_s9_row2_another_customers_row_is_not_used() -> None:
    # K has a row of EX-200 at 2,000; K2 has none of it.
    doc = customer_order([priced_line("10", "2000", code="EX-200")], buyer_biz_no=read(K2))
    assert s9(order(doc)) is HUMAN


def test_s9_row2_comes_before_the_abs_row() -> None:
    # No row, an abs that would apply and no qty: HUMAN (row 2), not NA (row 4).
    doc = one("60", "50", item_code=read("EX-300"), qty=unreadable())
    assert s9(order(doc, tolerances=[price(K, None, None, "1000")])) is HUMAN


def test_t_rec_1_s9_row3_same_price() -> None:
    rule = line_rule(order(), RuleId.S9)
    thousand = Rational(num="1000", den="1")
    assert rule.result is MATCH
    assert rule.detail == RuleDetail(unit_price_base=thousand, ref_unit_price_base=thousand)


def test_t_rec_1_s9_row4_abs_and_qty_not_read() -> None:
    limit = [price(K, None, "5", "1000")]
    rule = line_rule(order(one("60", "1010", qty=unreadable()), tolerances=limit), RuleId.S9)
    assert rule.result is NA
    assert rule.detail == RuleDetail(
        unit_price_base=Rational(num="1010", den="1"),
        ref_unit_price_base=Rational(num="1000", den="1"),
    )
    # The same price is row 3, before it.
    assert s9(order(one(qty=unreadable()), tolerances=limit)) is MATCH
    # A row without abs needs no qty (K53): 10 <= 1000 x 1 / 100.
    pct_only = [price(K, None, "1", None)]
    assert s9(order(one("60", "1010", qty=unreadable()), tolerances=pct_only)) is WITHIN


# --- T-REC 4, 5: the tolerance and its boundary -------------------------------


@pytest.mark.parametrize(
    ("pct", "abs_", "unit_price", "expected"),
    [
        # 60 EA, price list 1,000. pct 2: difference <= 20.
        ("2", None, "1019", WITHIN),
        ("2", None, "1020", WITHIN),
        ("2", None, "1021", MISMATCH),
        ("2", None, "980", WITHIN),
        ("2", None, "979", MISMATCH),
        # abs 1,200: difference x 60 <= 1200, so difference <= 20.
        (None, "1200", "1019", WITHIN),
        (None, "1200", "1020", WITHIN),
        (None, "1200", "1021", MISMATCH),
        # Both: neither may be passed. abs stops at 10 (600), pct at 20.
        ("2", "600", "1010", WITHIN),
        ("2", "600", "1011", MISMATCH),
        # Both: pct stops at 10, abs far above.
        ("1", "5000", "1010", WITHIN),
        ("1", "5000", "1011", MISMATCH),
        # 0 is a limit, not a missing one; the same price is MATCH, never WITHIN.
        ("2", "0", "1001", MISMATCH),
        ("2", "1200", "1000", MATCH),
    ],
)
def test_t_rec_5_s9_boundary(
    pct: str | None, abs_: str | None, unit_price: str, expected: RuleResult
) -> None:
    assert s9(order(one("60", unit_price), tolerances=[price(K, "EX-100", pct, abs_)])) is expected


def test_t_rec_4_abs_uses_the_quantity_in_base_units() -> None:
    # 5 BOX of 12 at 12,240 a BOX: 1,020 an EA, 20 over; 20 x 60 = 1,200 won.
    doc = one("5", "12240", unit=read("BOX"))
    assert s9(order(doc, tolerances=[price(K, None, None, "1200")])) is WITHIN
    assert s9(order(doc, tolerances=[price(K, None, None, "1199")])) is MISMATCH


@pytest.mark.parametrize(("abs_", "expected"), [("1200", WITHIN), ("1199", MISMATCH)])
def test_k19_abs_uses_the_quantity_in_the_chosen_unit(abs_: str, expected: RuleResult) -> None:
    # The document says 5 EA at 12,240; a person picks BOX: 60 EA at 1,020, 20 x 60 = 1,200.
    doc = one("5", "12240")
    limit = [price(K, None, None, abs_)]
    assert s9(order(doc, tolerances=limit, choices=[(UNIT, "p1-1", "BOX")])) is expected


STEPS: list[tuple[dict[str, object], int]] = [
    (price(K, "EX-100", "1", None), 10),
    (price(K, None, "2", None), 20),
    (price(None, "EX-100", "3", None), 30),
    (price(None, None, "4", None), 40),
]


@pytest.mark.parametrize("step", range(4))
def test_t_rec_4_the_four_steps_with_the_customer(step: int) -> None:
    # The first row that is there applies alone. Another kind's, another customer's and
    # another item's rows never do.
    never: list[dict[str, object]] = [
        {"kind": "over", "partner": K, "item": "EX-100", "pct": "50", "abs": None},
        price(K2, "EX-100", "50", None),
        price(K, "EX-200", "50", None),
    ]
    rows = [row for row, _ in STEPS[step:]] + never
    largest = STEPS[step][1]
    assert s9(order(one("60", str(1000 + largest)), tolerances=rows)) is WITHIN
    assert s9(order(one("60", str(1001 + largest)), tolerances=rows)) is MISMATCH


def test_t_rec_4_no_row_is_pct_0() -> None:
    assert s9(order(one("60", "1001"))) is MISMATCH


def test_t_rec_4_rows_of_a_partner_are_skipped_without_one() -> None:
    # 5.6: "MATCH가 아니면 거래처가 든 줄을 건너뛴다". On an outbound document S9 is NA then
    # (its first row), so no result shows it; the lookup both routes use does.
    index = _index(MasterSnapshot(outbound_world([row for row, _ in STEPS])))
    assert index.tolerance(ToleranceKind.PRICE, None, "EX-100").pct == 3
    assert index.tolerance(ToleranceKind.PRICE, None, "EX-200").pct == 4


# --- T-REC 6: conversions -----------------------------------------------------


def test_t_rec_6_document_in_boxes_price_list_in_pieces() -> None:
    rule = line_rule(order(one("5", "12000", unit=read("BOX"))), RuleId.S9)
    assert rule.result is MATCH
    assert rule.detail.unit_price_base == Rational(num="1000", den="1")


def test_t_rec_6_document_in_pieces_price_list_in_boxes() -> None:
    # K's first half: 10,800 a BOX of 12 is 900 an EA.
    lines = [priced_line("60", "900")]
    rule = line_rule(order(customer_order(lines, issue_date=read("2026-03-02"))), RuleId.S9)
    assert rule.result is MATCH
    assert rule.detail.ref_unit_price_base == Rational(num="900", den="1")


@pytest.mark.parametrize(
    ("unit", "unit_price", "pct", "expected"),
    [
        # K2's price list: 10,000 a BOX of 12 is 2500/3 an EA.
        ("BOX", "10000", None, MATCH),
        ("EA", "833", None, MISMATCH),  # 833.33... is not 833
        # The difference is 1/3; 2500/3 x 0.04 / 100 is 1/3 exactly.
        ("EA", "833", "0.04", WITHIN),
        ("EA", "833", "0.0399", MISMATCH),
    ],
)
def test_t_rec_6_a_price_that_does_not_divide(
    unit: str, unit_price: str, pct: str | None, expected: RuleResult
) -> None:
    doc = customer_order([priced_line("12", unit_price, unit=unit)], buyer_biz_no=read(K2))
    limits = [] if pct is None else [price(K2, None, pct, None)]
    rule = line_rule(order(doc, tolerances=limits), RuleId.S9)
    assert rule.result is expected
    assert rule.detail.ref_unit_price_base == Rational(num="2500", den="3")


# --- T-REC 13: price list periods ---------------------------------------------


@pytest.mark.parametrize(
    ("issued", "unit_price", "expected", "reference"),
    [
        ("2025-12-31", "900", HUMAN, None),  # a day before the first period
        ("2026-01-01", "900", MATCH, "900"),  # its first day
        ("2026-06-30", "900", MATCH, "900"),  # its last day
        ("2026-06-30", "1000", MISMATCH, "900"),  # not yet the second period's price
        ("2026-07-01", "1000", MATCH, "1000"),  # the second period's first day
        ("2026-07-01", "900", MISMATCH, "1000"),
        ("2026-12-31", "1000", MATCH, "1000"),  # its last day
        ("2027-01-01", "1000", HUMAN, None),  # a day after
    ],
)
def test_t_rec_13_periods_include_both_ends(
    issued: str, unit_price: str, expected: RuleResult, reference: str | None
) -> None:
    doc = customer_order([priced_line("60", unit_price)], issue_date=read(issued))
    rule = line_rule(order(doc), RuleId.S9)
    assert rule.result is expected
    ref = None if reference is None else Rational(num=reference, den="1")
    assert rule.detail.ref_unit_price_base == ref


@pytest.mark.parametrize(
    ("issued", "due", "unit_price", "reference"),
    [("2026-06-30", "2026-07-15", "900", "900"), ("2026-07-01", "2026-06-30", "1000", "1000")],
)
def test_the_issue_date_picks_the_period_not_the_due_date(
    issued: str, due: str, unit_price: str, reference: str
) -> None:
    lines = [priced_line("60", unit_price)]
    doc = customer_order(lines, issue_date=read(issued), due_date=read(due))
    rule = line_rule(order(doc), RuleId.S9)
    assert rule.result is MATCH
    assert rule.detail.ref_unit_price_base == Rational(num=reference, den="1")


def test_price_row_picks_by_customer_item_and_day() -> None:
    rows = OUTBOUND.world.price_lists

    def found(partner: str, item: str, on: date) -> str | None:
        row = price_row(rows, partner, item, on)
        return None if row is None else row.unit_price

    assert found(K, "EX-100", date(2026, 6, 30)) == "10800"
    assert found(K, "EX-100", date(2026, 7, 1)) == "1000"
    assert found(K2, "EX-100", date(2026, 7, 1)) == "10000"
    assert found(K, "EX-200", date(2026, 7, 1)) == "2000"
    assert found(K, "EX-100", date(2027, 1, 1)) is None
    assert found(K, "EX-300", date(2026, 7, 1)) is None
    assert found(A, "EX-100", date(2026, 7, 1)) is None


# --- T-REC 12: S10 중복 ---------------------------------------------------------


def earlier(
    *,
    sha256: str = SHA_2,
    route: Route = Route.OUTBOUND,
    partner: str | None = K,
    number: str | None = "KO-1",
    issued: date = date(2026, 11, 13),
    total: int = 66000,
) -> PriorDoc:
    """Another document, by default the values of the default order (written by hand: the
    partner of an outbound document is its buyer)."""
    return PriorDoc(sha256, route, partner, number, issued, Fraction(total))


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        (PriorDoc(sha256=SHA_1), MISMATCH),  # the same file, its hash only (K17)
        (earlier(sha256=SHA_1, route=Route.INBOUND), MISMATCH),  # row 1 looks at the file only
        (earlier(), HUMAN),  # the number too
        (earlier(number=None), HUMAN),  # numbers are compared only when both are read
        (earlier(number="KO-2"), MATCH),
        (earlier(total=66001), MATCH),
        (earlier(issued=date(2026, 11, 14)), MATCH),
        (earlier(partner=K2), MATCH),
        (earlier(partner=OUR), MATCH),  # our number is the supplier's here, not the partner
        (earlier(route=Route.INBOUND), MATCH),  # 문서 종류 is the route
        (PriorDoc(sha256=SHA_2), MATCH),
    ],
)
def test_t_rec_12_s10(other: PriorDoc, expected: RuleResult) -> None:
    assert results(order(prior=[other]))["S10"] is expected


def test_t_rec_12_s10_no_number_same_deal() -> None:
    no_number = customer_order(doc_number=absent())
    assert results(order(no_number, prior=[earlier(number=None)]))["S10"] is HUMAN


def test_s10_prior_doc_of_an_order_names_the_buyer() -> None:
    assert prior_doc(SHA_2, Route.OUTBOUND, doc_of(customer_order())) == earlier()


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"buyer_biz_no": unreadable()}, NA),
        ({"issue_date": unreadable()}, NA),
        ({"total_amount": unreadable()}, NA),
        ({"supplier_biz_no": unreadable()}, HUMAN),  # not one of the three values
    ],
)
def test_t_rec_12_s10_undetermined_values(fields: dict[str, Field], expected: RuleResult) -> None:
    assert results(order(customer_order(**fields), prior=[earlier()]))["S10"] is expected
    assert results(order(customer_order(**fields), prior=[PriorDoc(SHA_1)]))["S10"] is MISMATCH


# --- T-REC 3: masked values ---------------------------------------------------


def test_t_rec_3_buyer_masked() -> None:
    res = order(customer_order(buyer_biz_no=unreadable()))
    assert results(res) == {
        "S1": MATCH,
        "S2": NA,
        "S10": NA,
        "S5:p1-1": MATCH,
        "S7:p1-1": MATCH,
        "S9:p1-1": NA,
    }
    assert (state(res), reasons(res)) == (BLOCKED, [("customer_not_matched", "S2", None)])


def test_t_rec_3_item_code_masked() -> None:
    res = order(one(item_code=unreadable()))
    assert line_results(res) == [HUMAN, NA, NA]
    assert (state(res), reasons(res)) == (BLOCKED, [("human_unresolved", "S5", "p1-1")])
    # C1 does not need the code.
    assert [c.result for c in res.checks if c.check is CheckId.C1] == [CheckResult.PASS]


def test_t_rec_3_unit_masked() -> None:
    res = order(one(unit=unreadable()))
    assert line_results(res) == [MATCH, HUMAN, NA]
    assert (state(res), reasons(res)) == (BLOCKED, [("human_unresolved", "S7", "p1-1")])


def test_t_rec_3_unit_price_masked() -> None:
    res = order(one(unit_price=unreadable()))
    assert line_results(res) == [MATCH, MATCH, NA]
    assert (state(res), reasons(res)) == (REVIEW, [("needs_check", None, "p1-1")])


def test_unit_price_absent_is_clean() -> None:
    # A form without a unit price: S9 NA and C1 na are no condition of 5.7, absent is not
    # "확인 필요".
    res = order(one(unit_price=absent()))
    assert (s9(res), state(res)) == (NA, CLEAN)


def test_t_rec_3_qty_masked() -> None:
    res = order(one(qty=unreadable()))
    assert line_results(res) == [MATCH, MATCH, MATCH]
    assert (state(res), reasons(res)) == (BLOCKED, [("qty_unreadable_or_zero", None, "p1-1")])
    # A person fills it in: read, but "확인 필요" stays (K4).
    fixed = order(one(qty=unreadable()), edits=[("line:p1-1.qty", "60")])
    assert (state(fixed), reasons(fixed)) == (REVIEW, [("needs_check", None, "p1-1")])


def test_t_rec_3_issue_date_masked() -> None:
    res = order(customer_order(issue_date=unreadable()))
    assert (s9(res), results(res)["S10"]) == (NA, NA)
    assert (state(res), reasons(res)) == (REVIEW, [("needs_check", None, None)])


# --- T-REC 14: the summary ----------------------------------------------------


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        (customer_order([]), [("no_lines", None, None)]),
        (one(item_code=read("ZZ-1")), [("human_unresolved", "S5", "p1-1")]),
        (one(unit=read("통")), [("human_unresolved", "S7", "p1-1")]),
        (customer_order(buyer_biz_no=read(UNREGISTERED)), [("customer_not_matched", "S2", None)]),
        (customer_order(buyer_biz_no=absent()), [("customer_not_matched", "S2", None)]),
        (one("0", "1000"), [("qty_unreadable_or_zero", None, "p1-1")]),
        (one(qty=absent()), [("qty_unreadable_or_zero", None, "p1-1")]),
        (one(qty=read("60 EA")), [("qty_unreadable_or_zero", None, "p1-1")]),
    ],
)
def test_t_rec_14_each_blocking_condition(
    doc: ExtractionResult, expected: list[tuple[str, str | None, str | None]]
) -> None:
    res = order(doc)
    assert (state(res), reasons(res)) == (BLOCKED, expected)
    assert res.summary.review_reasons == []  # K12


def test_t_rec_14_every_blocking_condition_in_k33_order() -> None:
    lines = [
        priced_line("30", "1000", index=1, code="ZZ-1"),
        priced_line("0", "1000", index=2, unit="통"),
        priced_line("30", "1000", index=3, qty=unreadable()),
    ]
    # S1 is MISMATCH and C2 fails too: no review reason beside a blocking one (K12).
    doc = customer_order(lines, buyer_biz_no=read(UNREGISTERED), supplier_biz_no=read(A))
    res = order(doc)
    assert state(res) == BLOCKED
    assert reasons(res) == [
        ("human_unresolved", "S5", "p1-1"),
        ("human_unresolved", "S7", "p1-2"),
        ("customer_not_matched", "S2", None),
        ("qty_unreadable_or_zero", None, "p1-2"),
        ("qty_unreadable_or_zero", None, "p1-3"),
    ]
    empty = order(customer_order([], buyer_biz_no=unreadable()))
    assert reasons(empty) == [("no_lines", None, None), ("customer_not_matched", "S2", None)]


@pytest.mark.parametrize(
    ("doc", "prior", "expected"),
    [
        (customer_order(supplier_biz_no=read(A)), [], [("mismatch", "S1", None)]),
        (one("60", "1000", unit_price=read("1001"), amount=read("60060")), [], None),
        (customer_order(), [PriorDoc(SHA_1)], [("mismatch", "S10", None)]),
        (customer_order(), [earlier()], [("human", "S10", None)]),
        (one(item_code=read("EX-300")), [], [("human", "S9", "p1-1")]),
        (
            customer_order(tax_amount=read("6001"), total_amount=read("66001")),
            [],
            [("check_failed", None, None)],
        ),
        (customer_order(delivery_place=unreadable()), [], [("needs_check", None, None)]),
        (one(note=unreadable()), [], [("needs_check", None, "p1-1")]),
    ],
)
def test_t_rec_14_each_review_condition(
    doc: ExtractionResult,
    prior: list[PriorDoc],
    expected: list[tuple[str, str | None, str | None]] | None,
) -> None:
    res = order(doc, prior=prior)
    # 60 x 1,001 = 60,060 is not the supply amount: C2 fails beside S9.
    s9_mismatch = [("mismatch", "S9", "p1-1"), ("check_failed", None, None)]
    assert (state(res), reasons(res)) == (REVIEW, s9_mismatch if expected is None else expected)


def test_t_rec_14_every_review_condition_in_k33_order() -> None:
    lines = [
        priced_line("60", "1100", index=1, amount=read("60000")),  # S9 MISMATCH, C1 fails
        priced_line("10", "50", index=2, code="EX-300", note=unreadable()),  # S9 HUMAN
    ]
    doc = customer_order(lines, supplier_biz_no=read(A), delivery_place=unreadable())
    res = order(doc, prior=[earlier()])
    assert reasons(res) == [
        ("mismatch", "S1", None),
        ("mismatch", "S9", "p1-1"),
        ("human", "S10", None),
        ("human", "S9", "p1-2"),
        ("check_failed", None, None),  # C2: 60,500 against 60,000
        ("check_failed", None, "p1-1"),
        ("needs_check", None, None),
        ("needs_check", None, "p1-2"),
    ]


def test_t_rec_14_within_and_a_masked_due_date_are_clean() -> None:
    within = order(
        one("60", "1010", amount=read("60000"), unit_price=read("1000.5")),
        tolerances=[price(K, None, "1", None)],
    )
    assert s9(within) is WITHIN
    # C1: 60 x 1000.5 = 60,030 is not 60,000; WITHIN itself is no reason (K1).
    assert reasons(within) == [("check_failed", None, "p1-1")]
    due = order(customer_order(due_date=unreadable()))
    assert (state(due), reasons(due)) == (CLEAN, [])


# --- K55, T-REC 9: choices ----------------------------------------------------


def invalid(res: ReconcileResult) -> list[tuple[str, str, str]]:
    return [(c.kind.value, c.target, c.value) for c in res.invalid_choices]


def test_k55_choices_left_on_an_order() -> None:
    plain = order()
    # PO-1 is supplier A's order: it exists, the partner is not looked at, no rule uses it.
    kept = order(choices=[(PO_LINE, "p1-1", "PO-1#1"), (PO, "doc", "PO-1")])
    assert invalid(kept) == [("po_line", "p1-1", "PO-1#1")]
    gone = order(
        choices=[
            (DOC_TYPE, "doc", "other"),
            (UNIT, "p1-1", "KG"),
            (PO_LINE, "p1-1", "PO-9#1"),
            (ITEM, "p1-1", "NOPE"),
            (PO, "doc", "NOPE"),
        ]
    )
    assert invalid(gone) == [
        ("po", "doc", "NOPE"),
        ("item", "p1-1", "NOPE"),
        ("po_line", "p1-1", "PO-9#1"),
        ("unit", "p1-1", "KG"),
        ("doc_type", "doc", "other"),
    ]
    for res in (kept, gone):
        assert (res.header_rules, res.line_rules) == (plain.header_rules, plain.line_rules)
        assert (res.links, res.summary) == (plain.links, plain.summary)


def test_a_unit_choice_needs_the_item() -> None:
    choice = (UNIT, "p1-1", "BOX")
    doc = one(item_code=read("ZZ-1"))
    assert invalid(order(doc, choices=[choice])) == [("unit", "p1-1", "BOX")]
    # Valid again once a person has picked the item (K3); EX-200 has no BOX.
    assert invalid(order(doc, choices=[choice, (ITEM, "p1-1", "EX-100")])) == []
    assert invalid(order(doc, choices=[choice, (ITEM, "p1-1", "EX-200")])) == [
        ("unit", "p1-1", "BOX")
    ]


def test_the_last_choice_is_the_one_in_effect() -> None:
    res = order(
        one(item_code=read("ZZ-1")), choices=[(ITEM, "p1-1", "EX-100"), (ITEM, "p1-1", "NOPE")]
    )
    assert line_results(res) == [HUMAN, NA, NA]
    assert invalid(res) == [("item", "p1-1", "NOPE")]


def test_a_delivery_note_made_an_order_by_a_choice() -> None:
    # K20: the default delivery note from A to us, read as an order: S1 and S2 see A as "us"
    # and us as the customer.
    res = order(delivery(), choices=[(DOC_TYPE, "doc", "purchase_order")])
    assert res.route is Route.OUTBOUND
    found = results(res)
    assert (found["S1"], found["S2"]) == (MISMATCH, MISMATCH)
    assert reasons(res) == [("customer_not_matched", "S2", None)]


# --- confirmed quantities -----------------------------------------------------


@pytest.mark.parametrize("doc", [customer_order(), one("60", "1010", qty=unreadable()), one("0")])
def test_confirmed_quantities_change_their_input_hash_only(doc: ExtractionResult) -> None:
    limit = [price(K, None, "2", "1000")]
    without = order(doc, tolerances=limit)
    with_old = order(doc, tolerances=limit, confirmed=[("p1-1", 7)])
    skipped = {"input_hashes", "digest"}
    assert with_old.model_dump(exclude=skipped) == without.model_dump(exclude=skipped)
    before, after = without.input_hashes.model_dump(), with_old.input_hashes.model_dump()
    assert {key for key in before if before[key] != after[key]} == {"confirmed"}


def test_long_decimal_price_leaves_the_detail_out_only() -> None:
    long = "1000." + "0" * 699 + "1"  # a denominator of 701 digits (RATIONAL_MAX_DIGITS)
    res = order(one(unit_price=read_ev(long, long)), tolerances=[price(K, None, "1", None)])
    rule = line_rule(res, RuleId.S9)
    assert (rule.result, rule.detail.unit_price_base) == (WITHIN, None)
    assert rule.detail.ref_unit_price_base == Rational(num="1000", den="1")
