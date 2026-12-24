"""Inbound rules R1 to R10 (RULES.md 5.6): T-REC 1 to 7, 11 and 12 (the inbound parts).

Every expected result is worked out by hand from the 5.6 tables (the first row that fits)
and the "못 박음" bullets, never taken from ``reconcile``'s output. The world is described in
``tests/reconcile_builders.py``; the default document is a delivery note from A to us for
PO-1, one line EX-100 60 EA x 1,000 = 60,000.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import timedelta
from fractions import Fraction
from itertools import product

import pytest
from mdcontract.enums import Basis, ChoiceKind, Route, RuleId, RuleResult
from mdcontract.extraction import Field, Line
from mdcontract.reconcile_result import Rational, ReconcileResult

from mda.reconcile import _duplicate, prior_doc, r10_can_match, r10_total
from mda.reconcile_inputs import (
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    ReconcileInputError,
)
from tests.extraction_builders import absent, read, read_ev, unreadable
from tests.reconcile_builders import (
    ORDERS,
    OUR,
    SHA_1,
    SHA_2,
    UNREGISTERED,
    A,
    B,
    K,
    delivery,
    doc_of,
    full_ledger,
    line_rule,
    order_row,
    po_line_row,
    priced_line,
    reasons,
    results,
    run,
    world,
)

MATCH, WITHIN, MISMATCH, NA, HUMAN = (
    RuleResult.MATCH,
    RuleResult.WITHIN,
    RuleResult.MISMATCH,
    RuleResult.NA,
    RuleResult.HUMAN,
)
PO, ITEM, PO_LINE, UNIT = ChoiceKind.PO, ChoiceKind.ITEM, ChoiceKind.PO_LINE, ChoiceKind.UNIT
AFTER_R5 = ("R6:p1-1", "R7:p1-1", "R8:p1-1", "R9:p1-1")


def biz(no: str) -> str:
    """A business number written with hyphens, as on a document."""
    return f"{no[:3]}-{no[3:5]}-{no[5:]}"


def pick(res: ReconcileResult, *keys: str) -> list[RuleResult]:
    found = results(res)
    return [found[key] for key in keys]


def master_with(
    orders: Sequence[Mapping[str, object]] = ORDERS,
    tolerances: Sequence[Mapping[str, object]] = (),
) -> MasterSnapshot:
    return MasterSnapshot(world(orders, tolerances))


def over(
    partner: str | None, item: str | None, pct: str | None, abs_: str | None
) -> dict[str, object]:
    return {"kind": "over", "partner": partner, "item": item, "pct": pct, "abs": abs_}


def price(
    partner: str | None, item: str | None, pct: str | None, abs_: str | None
) -> dict[str, object]:
    return {"kind": "price", "partner": partner, "item": item, "pct": pct, "abs": abs_}


# --- T-REC 1: R1 받는 쪽 ---------------------------------------------------------


@pytest.mark.parametrize(
    ("buyer", "expected"),
    [
        (unreadable(), NA),  # row 1: 읽지 못함 (unreadable)
        (absent(), NA),  # row 1: 읽지 못함 (absent)
        (read("12345"), NA),  # row 1: 꼴이 맞지 않음 is 읽지 못함
        (read("105-81-23456"), MATCH),  # row 2: our number
        (read(biz(K)), MISMATCH),  # row 3: another number
    ],
)
def test_t_rec_1_r1(buyer: Field, expected: RuleResult) -> None:
    assert results(run(delivery(buyer_biz_no=buyer)))["R1"] is expected


# --- T-REC 1: R2 거래처 ----------------------------------------------------------


@pytest.mark.parametrize(
    ("supplier", "expected"),
    [
        (unreadable(), NA),  # row 1
        (absent(), NA),  # row 1
        (read(biz(A)), MATCH),  # row 2: a registered supplier
        (read(biz(B)), MATCH),  # row 2
        (read(biz(UNREGISTERED)), MISMATCH),  # row 3: not registered
        (read(biz(K)), MISMATCH),  # row 3: registered, but a customer only
    ],
)
def test_t_rec_1_r2(supplier: Field, expected: RuleResult) -> None:
    assert results(run(delivery(supplier_biz_no=supplier)))["R2"] is expected


# --- T-REC 1, 11: R3 발주 찾기 and R4 발주 상태 ---------------------------------------


def test_t_rec_1_r3_row1_valid_po_choice() -> None:
    # Row 1 comes first: a valid choice wins even when the document names another order.
    res = run(delivery(po_number=read("PO-1")), choices=[(PO, "doc", "PO-3")])
    r3 = res.header_rules[2]
    assert (r3.rule, r3.result, r3.basis, r3.detail.po) == (RuleId.R3, MATCH, Basis.HUMAN, "PO-3")


@pytest.mark.parametrize("po_number", [absent(), unreadable(), read("PO-9")])
def test_t_rec_1_r3_rows2_3_candidate_rule_ga(po_number: Field) -> None:
    # Rows 2 (not read) and 3 (no such order): HUMAN with candidate rule 가. A is a registered
    # supplier; its open orders with an EX-100 line (R5 MATCH) whose R is above 0: PO-1
    # (2026-10-01), PO-2 (10-05), PO-3 (10-10). PO-4 is B's.
    res = run(delivery(po_number=po_number))
    r3 = res.header_rules[2]
    assert (r3.result, r3.basis) == (HUMAN, Basis.AUTO)
    assert r3.detail.candidates == ["PO-1", "PO-2", "PO-3"]


def test_t_rec_11_r3_row4_no_supplier_number_one_candidate() -> None:
    res = run(delivery(supplier_biz_no=absent()))
    r3 = res.header_rules[2]
    assert (r3.result, r3.detail.candidates) == (HUMAN, ["PO-1"])


def test_t_rec_11_r3_row5_unregistered_number_names_a_right_order() -> None:
    # The order exists and its partner (A) differs from the document's number: MISMATCH.
    res = run(delivery(supplier_biz_no=read(biz(UNREGISTERED))))
    assert pick(res, "R2", "R3", "R4") == [MISMATCH, MISMATCH, NA]


def test_t_rec_1_r3_row5_another_suppliers_order() -> None:
    res = run(delivery(supplier_biz_no=read(biz(B))))  # B, but PO-1 is A's
    assert pick(res, "R2", "R3") == [MATCH, MISMATCH]


def test_t_rec_1_r3_row6_and_r4_open() -> None:
    res = run()
    r3 = res.header_rules[2]
    assert (r3.result, r3.basis, r3.detail.po) == (MATCH, Basis.AUTO, "PO-1")
    assert results(res)["R4"] is MATCH


def test_t_rec_1_r4_closed_order() -> None:
    orders = [
        order_row(
            "PO-1", A, "2026-10-01", [po_line_row(1, "EX-100", "EA", "100", "1000")], closed=True
        )
    ]
    res = run(master=master_with(orders))
    assert pick(res, "R3", "R4") == [MATCH, MISMATCH]


def test_t_rec_11_candidates_leave_out_an_order_whose_item_line_is_received() -> None:
    # PO-1's EX-100 line is fully allocated (R = 100 - 0 - 100 = 0); its EX-200 line still has
    # 50, but EX-200 is not an item of the document. PO-2 is closed here.
    orders = [dict(row) for row in ORDERS]
    orders[1] = order_row(
        "PO-2", A, "2026-10-05", [po_line_row(1, "EX-100", "BOX", "10", "12000")], closed=True
    )
    master = master_with(orders)
    res = run(
        delivery(po_number=absent()),
        master=master,
        ledger=full_ledger(master, {"PO-1#1": Fraction(100)}),
    )
    assert res.header_rules[2].detail.candidates == ["PO-3"]


def test_r3_candidates_order_by_date_then_number_code_point() -> None:
    # Same order date: "PO-10" comes before "PO-9" (code point order).
    orders = [
        order_row("PO-9", A, "2026-10-01", [po_line_row(1, "EX-100", "EA", "10", "1000")]),
        order_row("PO-10", A, "2026-10-01", [po_line_row(1, "EX-100", "EA", "10", "1000")]),
        order_row("PO-0", A, "2026-10-02", [po_line_row(1, "EX-100", "EA", "10", "1000")]),
    ]
    res = run(delivery(po_number=absent()), master=master_with(orders))
    assert res.header_rules[2].detail.candidates == ["PO-10", "PO-9", "PO-0"]


def test_r3_candidates_empty_when_supplier_is_not_registered() -> None:
    res = run(delivery(po_number=absent(), supplier_biz_no=read(biz(UNREGISTERED))))
    assert (res.header_rules[2].result, res.header_rules[2].detail.candidates) == (HUMAN, [])


def test_r3_candidates_need_an_item_whose_r5_is_match() -> None:
    res = run(delivery([priced_line("60", "1000", code="ZZ-1")], po_number=absent()))
    assert results(res)["R5:p1-1"] is HUMAN
    assert res.header_rules[2].detail.candidates == []


# --- T-REC 1: R5 품목 -----------------------------------------------------------


def test_t_rec_1_r5_row1_valid_item_choice() -> None:
    res = run(delivery([priced_line("60", "1000", code="X9")]), choices=[(ITEM, "p1-1", "EX-100")])
    r5 = line_rule(res, RuleId.R5)
    assert (r5.result, r5.basis, r5.detail.item) == (MATCH, Basis.HUMAN, "EX-100")
    assert results(res)["R6:p1-1"] is MATCH  # the later rules run with the chosen item


def test_t_rec_1_r5_row2_code_not_read_candidates_by_name_and_spec() -> None:
    res = run(delivery([priced_line("60", "1000", item_code=unreadable())]))
    r5 = line_rule(res, RuleId.R5)
    assert (r5.result, r5.detail.candidates) == (HUMAN, ["EX-100"])  # 브래킷 / SUS304 2T


def test_t_rec_1_r5_row3_our_code() -> None:
    r5 = line_rule(run(), RuleId.R5)
    assert (r5.result, r5.basis, r5.detail.item) == (MATCH, Basis.AUTO, "EX-100")


def test_t_rec_1_r5_row4_partner_alias() -> None:
    r5 = line_rule(run(delivery([priced_line("60", "1000", code="SM-77")])), RuleId.R5)
    assert (r5.result, r5.detail.item) == (MATCH, "EX-100")


def test_t_rec_1_r5_row5_another_partners_alias() -> None:
    # KM-100 is K's alias, not A's: row 5, HUMAN. Candidates: no code_key match
    # ("KM100"), then name and spec 브래킷 / SUS304 2T: EX-100.
    r5 = line_rule(run(delivery([priced_line("60", "1000", code="KM-100")])), RuleId.R5)
    assert (r5.result, r5.detail.candidates) == (HUMAN, ["EX-100"])


def test_k7_alias_needs_r2_match() -> None:
    res = run(delivery([priced_line("60", "1000", code="SM-77")], supplier_biz_no=absent()))
    assert pick(res, "R2", "R5:p1-1") == [NA, HUMAN]


def test_k7_a_partner_that_is_no_supplier_does_not_lend_its_alias() -> None:
    # K is registered, as a customer only: R2 MISMATCH, though K's table has KM-100. PO-1 is
    # A's, so R3 is MISMATCH.
    line_ = priced_line("60", "1000", code="KM-100", item_name=read("모름"))
    res = run(delivery([line_], supplier_biz_no=read(biz(K))))
    r5 = line_rule(res, RuleId.R5)
    assert results(res)["R2"] is MISMATCH
    assert (r5.result, r5.detail.candidates) == (HUMAN, [])
    assert reasons(res) == [
        ("human_unresolved", "R5", "p1-1"),
        ("po_not_matched", "R3", None),
        ("line_not_linked", "R6", "p1-1"),
    ]


@pytest.mark.parametrize("code", ["EX-100", "SM-77"])  # our code, A's code: both EX-100
def test_r5_a_choice_comes_before_the_code_as_written(code: str) -> None:
    doc = delivery([priced_line("10", "2000", code=code)])
    res = run(doc, choices=[(ITEM, "p1-1", "EX-200")])
    r5 = line_rule(res, RuleId.R5)
    assert (r5.result, r5.basis, r5.detail.item) == (MATCH, Basis.HUMAN, "EX-200")
    assert line_rule(res, RuleId.R6).detail.po_line == "PO-1#2"  # the EX-200 line


def test_t_norm_5_same_code_key_is_a_candidate_not_a_match() -> None:
    # "ex-200": code_key EX200 is EX-200's; name and spec are EX-100's. K33: the code_key
    # group first, then the name and spec group.
    r5 = line_rule(run(delivery([priced_line("60", "1000", code="ex-200")])), RuleId.R5)
    assert (r5.result, r5.detail.candidates) == (HUMAN, ["EX-200", "EX-100"])


def test_r5_alias_code_key_is_a_candidate() -> None:
    # "sm 77": not A's alias as written; its code_key SM77 is the key of A's SM-77 (EX-100).
    line_ = priced_line("60", "1000", code="sm 77", item_name=read("부품"), spec=absent())
    r5 = line_rule(run(delivery([line_])), RuleId.R5)
    assert (r5.result, r5.detail.candidates) == (HUMAN, ["EX-100"])


def test_r5_name_candidates_need_name_and_spec_read() -> None:
    line_ = priced_line("60", "1000", code="ZZ-1", spec=absent())
    r5 = line_rule(run(delivery([line_])), RuleId.R5)
    assert (r5.result, r5.detail.candidates) == (HUMAN, [])


# --- T-REC 1, 10: R6 줄 잇기 -----------------------------------------------------


def test_t_rec_1_r6_row1_na_when_r3_or_r5_is_not_match() -> None:
    assert results(run(delivery(po_number=absent())))["R6:p1-1"] is NA
    assert results(run(delivery([priced_line("60", "1000", code="ZZ-1")])))["R6:p1-1"] is NA


def _two_ex100_lines() -> list[Line]:
    return [priced_line("30", "1000", index=1), priced_line("30", "1000", index=2)]


def test_t_rec_10_two_lines_on_one_po_line_automatically() -> None:
    # PO-1 has one EX-100 line: both lines would link to PO-1#1. Row 2: both HUMAN.
    res = run(delivery(_two_ex100_lines()))
    assert pick(res, "R6:p1-1", "R6:p1-2") == [HUMAN, HUMAN]
    assert line_rule(res, RuleId.R6).detail.po_line is None
    assert res.summary.state.value == "blocked"


def test_t_rec_10_two_lines_chosen_on_one_po_line() -> None:
    res = run(
        delivery(_two_ex100_lines(), po_number=read("PO-3")),
        choices=[(PO_LINE, "p1-1", "PO-3#1"), (PO_LINE, "p1-2", "PO-3#1")],
    )
    assert pick(res, "R6:p1-1", "R6:p1-2") == [HUMAN, HUMAN]
    assert res.invalid_choices == []  # both choices are valid; the rows make them HUMAN
    assert res.summary.state.value == "blocked"


def test_r6_one_chosen_and_one_automatic_on_the_same_line() -> None:
    res = run(delivery(_two_ex100_lines()), choices=[(PO_LINE, "p1-1", "PO-1#1")])
    assert pick(res, "R6:p1-1", "R6:p1-2") == [HUMAN, HUMAN]


def test_t_rec_1_r6_row3_valid_po_line_choice() -> None:
    res = run(delivery(po_number=read("PO-3")), choices=[(PO_LINE, "p1-1", "PO-3#2")])
    r6 = line_rule(res, RuleId.R6)
    assert (r6.result, r6.basis, r6.detail.po_line) == (MATCH, Basis.HUMAN, "PO-3#2")


def test_t_rec_1_r6_row4_no_line_of_the_item() -> None:
    res = run(delivery([priced_line("10", "500", code="EX-300", item_name=read("와셔"))]))
    assert pick(res, "R5:p1-1", "R6:p1-1", "R7:p1-1") == [MATCH, MISMATCH, NA]


def test_t_rec_1_r6_row5_two_lines_of_the_item() -> None:
    res = run(delivery(po_number=read("PO-3")))
    r6 = line_rule(res, RuleId.R6)
    assert (r6.result, r6.detail.po_line) == (HUMAN, None)


def test_t_rec_1_r6_row6_one_line() -> None:
    r6 = line_rule(run(), RuleId.R6)
    assert (r6.result, r6.basis, r6.detail.po_line) == (MATCH, Basis.AUTO, "PO-1#1")


def test_r6_lines_on_other_po_lines_are_not_split() -> None:
    lines = [priced_line("30", "1000", index=1), priced_line("10", "2000", index=2, code="EX-200")]
    res = run(delivery(lines))
    assert [line_rule(res, RuleId.R6, i).detail.po_line for i in ("p1-1", "p1-2")] == [
        "PO-1#1",
        "PO-1#2",
    ]


# --- T-REC 1: R7 단위 -----------------------------------------------------------


def test_t_rec_1_r7_row2_valid_unit_choice() -> None:
    res = run(delivery([priced_line("60", "1000", unit="SET")]), choices=[(UNIT, "p1-1", "EA")])
    r7 = line_rule(res, RuleId.R7)
    assert (r7.result, r7.basis, r7.detail.unit, r7.detail.converted) == (
        MATCH,
        Basis.HUMAN,
        "EA",
        False,
    )


@pytest.mark.parametrize("unit", [unreadable(), absent(), read("SET"), read("Ea")])
def test_t_rec_1_r7_row3_unit_not_read_or_unknown(unit: Field) -> None:
    # "Ea" is not a written form in UnitAlias (looked up as written): unknown.
    res = run(delivery([priced_line("60", "1000", unit=unit)]))
    assert pick(res, "R7:p1-1", "R8:p1-1", "R9:p1-1") == [HUMAN, NA, NA]


def test_t_rec_1_r7_row4_same_unit_and_converted() -> None:
    assert line_rule(run(), RuleId.R7).detail.converted is False
    res = run(delivery([priced_line("5", "12000", unit="박스")]))  # 박스 is BOX; PO-1#1 is EA
    r7 = line_rule(res, RuleId.R7)
    assert (r7.result, r7.detail.unit, r7.detail.converted) == (MATCH, "BOX", True)


def test_t_rec_1_r7_row5_no_conversion() -> None:
    # EX-200 (PO-1#2) has no BOX conversion; BOX is a known unit.
    res = run(delivery([priced_line("5", "2000", code="EX-200", unit="BOX")]))
    assert pick(res, "R6:p1-1", "R7:p1-1") == [MATCH, HUMAN]


# --- T-REC 1: R8 수량 -----------------------------------------------------------


@pytest.mark.parametrize("qty", [unreadable(), absent(), read("6O")])
def test_t_rec_1_r8_row1_qty_not_read(qty: Field) -> None:
    r8 = line_rule(run(delivery([priced_line("60", "1000", qty=qty)])), RuleId.R8)
    assert r8.result is NA
    # K11: the three quantities are null when R8 is NA.
    assert (r8.detail.remaining_before, r8.detail.remaining_after, r8.detail.excess) == (
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    ("qty", "result", "before", "after", "excess", "partial"),
    [
        # R = 100 - 0 - 0 = 100 (PO-1#1)
        ("0", HUMAN, "100", "100", "0", None),  # row 2: q = 0
        ("60", MATCH, "100", "40", "0", True),  # row 3: q < R, partial delivery
        ("100", MATCH, "100", "0", "0", False),  # row 3: q = R
        ("105", WITHIN, "100", "0", "5", None),  # row 4: 5 <= 100 x 10 / 100 = 10
        ("111", MISMATCH, "100", "0", "11", None),  # row 5: 11 > 10
    ],
)
def test_t_rec_1_r8_rows(
    qty: str, result: RuleResult, before: str, after: str, excess: str, partial: bool | None
) -> None:
    r8 = line_rule(run(delivery([priced_line(qty, "1000")])), RuleId.R8)
    assert r8.result is result
    assert (r8.detail.remaining_before, r8.detail.remaining_after, r8.detail.excess) == (
        before,
        after,
        excess,
    )
    assert r8.detail.partial is partial


# --- T-REC 1: R9 단가 -----------------------------------------------------------


@pytest.mark.parametrize("unit_price", [unreadable(), absent()])
def test_t_rec_1_r9_row1_price_not_read(unit_price: Field) -> None:
    r9 = line_rule(run(delivery([priced_line("60", "1000", unit_price=unit_price)])), RuleId.R9)
    assert (r9.result, r9.detail.unit_price_base) == (NA, None)


def test_t_rec_1_r9_row2_same_price_per_base_unit() -> None:
    r9 = line_rule(run(), RuleId.R9)
    assert r9.result is MATCH
    assert r9.detail.unit_price_base == Rational(num="1000", den="1")
    assert r9.detail.ref_unit_price_base == Rational(num="1000", den="1")


def test_t_rec_1_r9_row3_abs_and_qty_not_read() -> None:
    # Price tolerance (A, any item): pct 2, abs 1,000. 1,010 differs, qty unreadable: NA.
    res = run(delivery([priced_line("60", "1010", qty=unreadable())]))
    assert results(res)["R9:p1-1"] is NA


@pytest.mark.parametrize(
    ("unit_price", "result"),
    [
        # diff 16 <= 1000 x 2 / 100 = 20, and 16 x 60 = 960 <= 1000: WITHIN (row 4)
        ("1016", WITHIN),
        # diff 20 <= 20, but 20 x 60 = 1200 > 1000: MISMATCH (row 5)
        ("1020", MISMATCH),
        # diff 30 > 20: MISMATCH
        ("970", MISMATCH),
    ],
)
def test_t_rec_1_r9_rows4_5(unit_price: str, result: RuleResult) -> None:
    res = run(delivery([priced_line("60", unit_price)]))
    assert results(res)["R9:p1-1"] is result


# --- T-REC 1, 12: R10 중복 ------------------------------------------------------

_SAME_DOC = doc_of(delivery())
_SAME_AS_DEFAULT = prior_doc(SHA_2, Route.INBOUND, _SAME_DOC)


def test_t_rec_12_same_file() -> None:
    # Row 1 first, also when the earlier document has its hash only (K17).
    assert results(run(prior=[PriorDoc(sha256=SHA_1)]))["R10"] is MISMATCH
    assert (
        results(run(prior=[prior_doc(SHA_1, Route.INBOUND, doc_of(delivery()))]))["R10"] is MISMATCH
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"supplier_biz_no": absent()},
        {"issue_date": unreadable()},
        {"issue_date": read("11/13")},
        # total masked, supply read: the total is not determined (absent only falls through)
        {"total_amount": unreadable()},
    ],
)
def test_t_rec_12_undetermined_values(fields: dict[str, Field]) -> None:
    assert results(run(delivery(**fields), prior=[_SAME_AS_DEFAULT]))["R10"] is NA


def test_t_rec_12_rescan_with_the_same_number() -> None:
    assert results(run(prior=[_SAME_AS_DEFAULT]))["R10"] is HUMAN


def test_t_rec_12_no_number_same_deal() -> None:
    no_number = delivery(doc_number=absent())
    earlier = prior_doc(SHA_2, Route.INBOUND, doc_of(no_number))
    assert results(run(no_number, prior=[earlier]))["R10"] is HUMAN
    # one side without a number: the numbers are not compared
    assert results(run(prior=[earlier]))["R10"] is HUMAN


def test_t_rec_12_same_number_other_total_is_match() -> None:
    other_total = delivery(total_amount=read_ev("67000", "67,000"))
    assert results(run(other_total, prior=[_SAME_AS_DEFAULT]))["R10"] is MATCH


def test_r10_other_number_or_route_is_match() -> None:
    other_number = delivery(doc_number=read("TS-9999"))
    assert results(run(other_number, prior=[_SAME_AS_DEFAULT]))["R10"] is MATCH
    outbound = prior_doc(SHA_2, Route.OUTBOUND, doc_of(delivery()))
    assert results(run(prior=[outbound]))["R10"] is MATCH  # 문서 종류 is the route


def test_t_rec_12_selection_of_prior_is_010b() -> None:
    # Which earlier documents are in ``prior`` (seq, status; "읽기 실패한 같은 파일",
    # "뒤에 올라온 사본") is chosen by the caller (WI-010b). Here: without them, MATCH.
    assert results(run(prior=[]))["R10"] is MATCH


def test_k54_the_narrower_prior_gives_the_same_r10() -> None:
    """K54 takes from the later approved documents only the same file and the same partner's.
    R10 (S10 is the same) says the same with all of them, for every combination of what it
    looks at: file, partner, route, date, total, number, each also when not read."""
    unread = unreadable()
    targets = [
        (
            route,
            doc_of(
                delivery(
                    **{} if partner else {"supplier_biz_no": unread, "buyer_biz_no": unread},
                    **{} if issued else {"issue_date": unread},
                    **{} if total else {"total_amount": unread},
                    **{} if number else {"doc_number": unread},
                )
            ),
        )
        for route in (Route.INBOUND, Route.OUTBOUND)
        for partner, issued, total, number in product((True, False), repeat=4)
    ]
    full = prior_doc(SHA_2, Route.INBOUND, _SAME_DOC)
    assert full.issue_date is not None
    assert full.total is not None
    others = [
        PriorDoc(sha, route, partner, number, issued, total)
        for sha, route, partner, number, issued, total in product(
            (SHA_1, SHA_2),
            (Route.INBOUND, Route.OUTBOUND),
            (A, OUR, B, None),  # the default document's supplier and buyer, another, not read
            (full.doc_number, "TS-9999", None),
            (full.issue_date, full.issue_date + timedelta(days=1), None),
            (full.total, full.total + 1, None),
        )
    ] + [PriorDoc(SHA_1), PriorDoc(SHA_2)]
    ctx = DocContext(seq=1, sha256=SHA_1)
    seen: Counter[tuple[RuleResult, bool]] = Counter()
    for route, doc in targets:
        own = prior_doc(SHA_1, route, doc)
        for other in others:
            kept = r10_can_match(own, other)
            wide = _duplicate(ctx, doc, route, [other]).result
            assert _duplicate(ctx, doc, route, [other] if kept else []).result is wide
            seen[wide, kept] += 1
        # All that is kept against all there is, without the same file (row 1 hides the rest).
        rest = [other for other in others if other.sha256 != SHA_1]
        narrow = [other for other in rest if r10_can_match(own, other)]
        assert len(narrow) < len(rest)
        found = _duplicate(ctx, doc, route, narrow).result
        assert found is _duplicate(ctx, doc, route, rest).result
    # Every result came up, and only MATCH and NA with a document that is left out.
    assert {result for result, _ in seen} == {MATCH, NA, HUMAN, MISMATCH}
    assert {result for result, kept in seen if not kept} == {MATCH, NA}


def test_r10_total_falls_through_absent_only() -> None:
    def total(**fields: Field) -> Fraction | None:
        return r10_total(doc_of(delivery(**fields)))

    assert total() == 66000
    assert total(total_amount=absent()) == 60000  # supply
    assert total(total_amount=absent(), supply_amount=absent()) == 60000  # line amounts
    assert total(total_amount=unreadable()) is None
    assert total(total_amount=absent(), supply_amount=unreadable()) is None
    no_amounts = delivery(
        [priced_line("60", "1000", amount=unreadable())],
        total_amount=absent(),
        supply_amount=absent(),
    )
    assert r10_total(doc_of(no_amounts)) is None
    # K52: one absent line amount leaves the sum undetermined, whatever the others say.
    one_absent = delivery(
        [priced_line("60", "1000"), priced_line("60", "1000", index=2, amount=absent())],
        total_amount=absent(),
        supply_amount=absent(),
    )
    assert r10_total(doc_of(one_absent)) is None
    assert r10_total(doc_of(delivery([], total_amount=absent(), supply_amount=absent()))) == 0


def test_prior_doc_values() -> None:
    earlier = prior_doc(SHA_2, Route.INBOUND, doc_of(delivery()))
    assert earlier == PriorDoc(
        sha256=SHA_2,
        route=Route.INBOUND,
        partner_biz_no=A,
        doc_number="TS-2611-06",
        issue_date=earlier.issue_date,
        total=Fraction(66000),
    )
    assert str(earlier.issue_date) == "2026-11-13"
    assert prior_doc(SHA_2, Route.NOT_TARGET, doc_of(delivery())) == PriorDoc(sha256=SHA_2)
    assert prior_doc(SHA_2, Route.OUTBOUND, doc_of(delivery())).partner_biz_no == "1058123456"


# --- T-REC 2: NA propagation --------------------------------------------------


def test_t_rec_2_r3_human_or_mismatch_makes_r4_and_r6_to_r9_na() -> None:
    for res in (
        run(delivery(po_number=absent())),  # R3 HUMAN
        run(delivery(supplier_biz_no=read(biz(B)))),  # R3 MISMATCH
    ):
        assert pick(res, "R4", *AFTER_R5) == [NA, NA, NA, NA, NA]
        assert results(res)["R5:p1-1"] is MATCH


def test_t_rec_2_r5_human_makes_r6_to_r9_na_for_that_line_only() -> None:
    lines = [
        priced_line("30", "1000", index=1, code="ZZ-1"),
        priced_line("10", "2000", index=2, code="EX-200"),
    ]
    res = run(delivery(lines))
    assert pick(res, "R5:p1-1", *AFTER_R5) == [HUMAN, NA, NA, NA, NA]
    assert pick(res, "R5:p1-2", "R6:p1-2", "R7:p1-2", "R8:p1-2", "R9:p1-2") == [MATCH] * 5


# --- T-REC 3: masked values ---------------------------------------------------


def test_t_rec_3_masked_values() -> None:
    assert results(run(delivery(po_number=unreadable())))["R3"] is HUMAN
    assert (
        results(run(delivery([priced_line("60", "1000", item_code=unreadable())])))["R5:p1-1"]
        is HUMAN
    )
    assert (
        results(run(delivery([priced_line("60", "1000", unit=unreadable())])))["R7:p1-1"] is HUMAN
    )


def test_t_rec_3_masked_qty_is_r8_na_and_blocked() -> None:
    res = run(delivery([priced_line("60", "1000", qty=unreadable())]))
    assert pick(res, "R8:p1-1", "R9:p1-1") == [NA, MATCH]
    assert res.summary.state.value == "blocked"
    assert [(b.code.value, b.line_id) for b in res.summary.blocking] == [
        ("confirmed_qty_empty", "p1-1")
    ]
    assert res.checks[0].result.value == "na"  # C1


def test_t_rec_3_masked_unit_price_only_is_r9_na_and_needs_review() -> None:
    res = run(delivery([priced_line("60", "1000", unit_price=unreadable())]))
    assert pick(res, "R8:p1-1", "R9:p1-1") == [MATCH, NA]
    assert res.summary.state.value == "needs_review"
    assert [(r.code.value, r.line_id) for r in res.summary.review_reasons] == [
        ("needs_check", "p1-1")
    ]


def test_t_rec_3_masked_item_code_keeps_c1() -> None:
    res = run(delivery([priced_line("60", "1000", item_code=unreadable())]))
    assert res.checks[0].result.value == "pass"  # 60 x 1000 = 60000


# --- T-REC 4: tolerances ------------------------------------------------------

LEVEL_ROWS = [
    over(A, "EX-100", "10", None),  # (partner and item)
    over(A, None, "20", None),  # partner
    over(None, "EX-100", "30", None),  # item
    over(None, None, "40", None),  # default (K37)
]


@pytest.mark.parametrize(
    ("first", "pct"),
    [(0, 10), (1, 20), (2, 30), (3, 40)],
)
def test_t_rec_4_first_applicable_row_only(first: int, pct: int) -> None:
    # PO-1#1: 100 EA, R = 100. With rows ``first`` onwards, the first applies alone: excess
    # pct is inside (equal), pct + 1 outside, although the later rows would allow it.
    master = master_with(tolerances=LEVEL_ROWS[first:])
    inside = run(delivery([priced_line(str(100 + pct), "1000")]), master=master)
    outside = run(delivery([priced_line(str(101 + pct), "1000")]), master=master)
    assert (results(inside)["R8:p1-1"], results(outside)["R8:p1-1"]) == (WITHIN, MISMATCH)


def test_t_rec_4_no_row_is_pct_0_without_abs() -> None:
    master = master_with(tolerances=[])
    res = run(delivery([priced_line("101", "1000")]), master=master)  # excess 1 > 100 x 0
    assert results(res)["R8:p1-1"] is MISMATCH


def test_t_rec_4_partner_rows_skipped_when_r2_is_not_match() -> None:
    # Supplier not registered: R2 MISMATCH. The po choice is valid (K6), R3 MATCH(human).
    # (A, EX-100) pct 10 is skipped; (none, EX-100) pct 30 applies: excess 25 <= 30.
    master = master_with(tolerances=[LEVEL_ROWS[0], LEVEL_ROWS[2]])
    res = run(
        delivery([priced_line("125", "1000")], supplier_biz_no=read(biz(UNREGISTERED))),
        choices=[(PO, "doc", "PO-1")],
        master=master,
    )
    assert pick(res, "R2", "R3", "R8:p1-1") == [MISMATCH, MATCH, WITHIN]


@pytest.mark.parametrize(
    ("row", "qty", "result"),
    [
        # abs only, 5 EA: excess 5 inside, 6 outside
        (over(A, "EX-100", None, "5"), "105", WITHIN),
        (over(A, "EX-100", None, "5"), "106", MISMATCH),
        # both: pct 10 (10 EA) and abs 5: both must hold
        (over(A, "EX-100", "10", "5"), "105", WITHIN),
        (over(A, "EX-100", "10", "5"), "106", MISMATCH),  # 6 <= 10 but 6 > 5
        (over(A, "EX-100", "3", "5"), "104", MISMATCH),  # 4 <= 5 but 4 > 3
        (over(A, "EX-100", "3", "5"), "103", WITHIN),
    ],
)
def test_t_rec_4_pct_abs_and_both(row: dict[str, object], qty: str, result: RuleResult) -> None:
    res = run(delivery([priced_line(qty, "1000")]), master=master_with(tolerances=[row]))
    assert results(res)["R8:p1-1"] is result


@pytest.mark.parametrize(("abs_", "result"), [("1200", WITHIN), ("1199", MISMATCH)])
def test_t_rec_4_price_abs_uses_base_quantity(abs_: str, result: RuleResult) -> None:
    # PO-2#1: BOX at 12,000, 12 EA a box: 1,000 per EA. The document: 5 BOX at 12,240, 1,020
    # per EA. Difference 20 per EA; 5 BOX = 60 EA; 20 x 60 = 1,200 won against abs.
    # pct 2: 20 <= 1000 x 2 / 100 = 20 holds.
    master = master_with(tolerances=[price(A, None, "2", abs_)])
    doc = delivery([priced_line("5", "12240", unit="BOX")], po_number=read("PO-2"))
    res = run(doc, master=master)
    assert pick(res, "R7:p1-1", "R8:p1-1", "R9:p1-1") == [MATCH, MATCH, result]


@pytest.mark.parametrize(("abs_", "result"), [("1200", WITHIN), ("1199", MISMATCH)])
def test_k19_price_abs_uses_the_quantity_in_the_chosen_unit(abs_: str, result: RuleResult) -> None:
    # As above, but the document says 5 EA and a person picks BOX.
    master = master_with(tolerances=[price(A, None, "2", abs_)])
    doc = delivery([priced_line("5", "12240")], po_number=read("PO-2"))
    res = run(doc, master=master, choices=[(UNIT, "p1-1", "BOX")])
    assert pick(res, "R7:p1-1", "R8:p1-1", "R9:p1-1") == [MATCH, MATCH, result]


def test_t_rec_4_default_price_row_has_no_abs() -> None:
    # Only a default price row with pct 2: qty not read does not make R9 NA.
    master = master_with(tolerances=[price(None, None, "2", None)])
    res = run(delivery([priced_line("60", "1010", qty=unreadable())]), master=master)
    assert results(res)["R9:p1-1"] is WITHIN  # 10 <= 20
    fallback = run(delivery([priced_line("60", "1010", qty=unreadable())]), master=master_with())
    assert results(fallback)["R9:p1-1"] is MISMATCH  # no row: pct 0, no abs


def test_t_rec_4_abs_with_qty_not_read_is_r9_na() -> None:
    master = master_with(tolerances=[price(None, "EX-100", None, "500")])
    res = run(delivery([priced_line("60", "1001", qty=unreadable())]), master=master)
    assert results(res)["R9:p1-1"] is NA


# --- T-REC 5: boundaries ------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "qty", "result"),
    [
        # over, pct 10 of the ordered 100 EA = 10 EA; R = 100, excess = q - 100
        (over(A, "EX-100", "10", None), "109", WITHIN),  # 9 < 10 (just below)
        (over(A, "EX-100", "10", None), "110", WITHIN),  # 10 = 10 (equal: inside)
        (over(A, "EX-100", "10", None), "111", MISMATCH),  # 11 > 10 (just above)
        # over, abs 7 EA
        (over(A, "EX-100", None, "7"), "106", WITHIN),  # 6 < 7
        (over(A, "EX-100", None, "7"), "107", WITHIN),  # 7 = 7
        (over(A, "EX-100", None, "7"), "108", MISMATCH),  # 8 > 7
    ],
)
def test_t_rec_5_over_boundary(row: dict[str, object], qty: str, result: RuleResult) -> None:
    res = run(delivery([priced_line(qty, "1000")]), master=master_with(tolerances=[row]))
    assert results(res)["R8:p1-1"] is result


@pytest.mark.parametrize(
    ("row", "unit_price", "result"),
    [
        # price, pct 2 of 1,000 = 20 won per EA; difference = |price - 1000|
        (price(A, None, "2", None), "1019", WITHIN),  # 19 < 20
        (price(A, None, "2", None), "1020", WITHIN),  # 20 = 20
        (price(A, None, "2", None), "1021", MISMATCH),  # 21 > 20
        (price(A, None, "2", None), "980", WITHIN),  # |980 - 1000| = 20 = 20
        (price(A, None, "2", None), "1000", MATCH),  # difference 0 is MATCH, not WITHIN
        # price, abs 1,200 won with q = 60 EA: difference x 60
        (price(A, None, None, "1200"), "1019", WITHIN),  # 19 x 60 = 1140 < 1200
        (price(A, None, None, "1200"), "1020", WITHIN),  # 20 x 60 = 1200 = 1200
        (price(A, None, None, "1200"), "1021", MISMATCH),  # 21 x 60 = 1260 > 1200
    ],
)
def test_t_rec_5_price_boundary(
    row: dict[str, object], unit_price: str, result: RuleResult
) -> None:
    res = run(delivery([priced_line("60", unit_price)]), master=master_with(tolerances=[row]))
    assert results(res)["R9:p1-1"] is result


# --- T-REC 6: conversions -----------------------------------------------------

ORDERS_6 = [
    *ORDERS,
    # 2 BOX at 12,000 (12 EA a box): 24 EA at 1,000 per EA
    order_row("PO-5", A, "2026-10-15", [po_line_row(1, "EX-100", "BOX", "2", "12000")]),
    # 10 BOX at 10,000: 10000 / 12 = 2500 / 3 per EA, not a terminating decimal
    order_row("PO-6", A, "2026-10-16", [po_line_row(1, "EX-100", "BOX", "10", "10000")]),
]


def test_t_rec_6_box_order_each_document() -> None:
    res = run(
        delivery([priced_line("24", "1000")], po_number=read("PO-5")), master=master_with(ORDERS_6)
    )
    assert pick(res, "R7:p1-1", "R8:p1-1", "R9:p1-1") == [MATCH, MATCH, MATCH]
    assert line_rule(res, RuleId.R7).detail.converted is True
    r8 = line_rule(res, RuleId.R8)
    # R = 2 x 12 = 24, q = 24: MATCH, not partial
    assert (r8.detail.remaining_before, r8.detail.remaining_after, r8.detail.partial) == (
        "24",
        "0",
        False,
    )


def test_t_rec_6_each_order_box_document() -> None:
    # PO-1#1 is 100 EA at 1,000. The document: 5 BOX at 12,000 = 60 EA at 1,000 per EA.
    res = run(delivery([priced_line("5", "12000", unit="BOX")]))
    assert pick(res, "R7:p1-1", "R8:p1-1", "R9:p1-1") == [MATCH, MATCH, MATCH]
    r8 = line_rule(res, RuleId.R8)
    assert (r8.detail.remaining_after, r8.detail.partial) == ("40", True)
    link = res.links[0]
    assert (link.confirmed_qty, link.qty_base) == ("5", "60")


@pytest.mark.parametrize(
    ("abs_", "result"),
    [
        # 12 EA at 833: 833 per EA against 2500/3; difference 1/3 per EA; x 12 EA = 4 exactly
        ("4", WITHIN),
        ("3.99", MISMATCH),
    ],
)
def test_t_rec_6_price_that_does_not_divide(abs_: str, result: RuleResult) -> None:
    master = master_with(ORDERS_6, tolerances=[price(A, None, None, abs_)])
    res = run(delivery([priced_line("12", "833")], po_number=read("PO-6")), master=master)
    r9 = line_rule(res, RuleId.R9)
    assert r9.result is result
    assert r9.detail.unit_price_base == Rational(num="833", den="1")
    assert r9.detail.ref_unit_price_base == Rational(num="2500", den="3")


def test_t_rec_6_one_box_at_the_box_price_is_match() -> None:
    master = master_with(ORDERS_6)
    res = run(
        delivery([priced_line("1", "10000", unit="BOX")], po_number=read("PO-6")), master=master
    )
    assert results(res)["R9:p1-1"] is MATCH  # 10000 / 12 = 2500 / 3 on both sides


# --- T-REC 7: remaining quantities --------------------------------------------


def test_t_rec_7_initial_received_is_subtracted() -> None:
    orders = [
        order_row("PO-1", A, "2026-10-01", [po_line_row(1, "EX-100", "EA", "100", "1000", "30")])
    ]
    r8 = line_rule(run(master=master_with(orders)), RuleId.R8)
    # R = 100 - 30 - 0 = 70, q = 60
    assert (r8.result, r8.detail.remaining_before, r8.detail.remaining_after) == (MATCH, "70", "10")


def test_k39_initial_received_in_the_lines_unit() -> None:
    orders = [
        order_row("PO-2", A, "2026-10-05", [po_line_row(1, "EX-100", "BOX", "10", "12000", "2")])
    ]
    res = run(
        delivery([priced_line("8", "12000", unit="BOX")], po_number=read("PO-2")),
        master=master_with(orders),
    )
    r8 = line_rule(res, RuleId.R8)
    # R = (10 - 2) x 12 = 96; q = 8 BOX = 96 EA
    assert (
        r8.result,
        r8.detail.remaining_before,
        r8.detail.remaining_after,
        r8.detail.partial,
    ) == (
        MATCH,
        "96",
        "0",
        False,
    )


@pytest.mark.parametrize(
    ("qty", "result", "after", "excess"), [("40", MATCH, "0", "0"), ("41", MISMATCH, "0", "1")]
)
def test_t_rec_7_after_60_approved_with_tolerance_0(
    qty: str, result: RuleResult, after: str, excess: str
) -> None:
    # B has no tolerance row and there is no default row: pct 0. PO-4#1 100, 60 allocated:
    # R = 40.
    doc = delivery([priced_line(qty, "1000")], supplier_biz_no=read(biz(B)), po_number=read("PO-4"))
    r8 = line_rule(run(doc, ledger=full_ledger(allocated={"PO-4#1": Fraction(60)})), RuleId.R8)
    assert (r8.result, r8.detail.remaining_before, r8.detail.remaining_after, r8.detail.excess) == (
        result,
        "40",
        after,
        excess,
    )


def test_t_rec_7_after_105_approved_with_tolerance_10_pct() -> None:
    # PO-1#1 100, 105 allocated: R = -5 (not cut). q = 6: excess = 6 - (-5) = 11 > 10.
    res = run(
        delivery([priced_line("6", "1000")]),
        ledger=full_ledger(allocated={"PO-1#1": Fraction(105)}),
    )
    r8 = line_rule(res, RuleId.R8)
    assert (r8.result, r8.detail.remaining_before, r8.detail.remaining_after, r8.detail.excess) == (
        MISMATCH,
        "0",
        "0",
        "11",
    )
    assert res.links[0].remaining_before == "0"  # max(R, 0)


def test_ledger_must_cover_the_order_the_rules_use() -> None:
    ledger = LedgerView(po_numbers=frozenset({"PO-2", "PO-3"}), allocated={})
    with pytest.raises(ReconcileInputError, match="PO-1"):
        run(ledger=ledger)


def test_ledger_line_of_an_uncovered_order_is_refused() -> None:
    with pytest.raises(ReconcileInputError, match="covered"):
        LedgerView(po_numbers=frozenset({"PO-2"}), allocated={"PO-1#1": Fraction(1)})
