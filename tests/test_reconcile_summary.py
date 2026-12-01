"""Links, confirmed quantities and the summary (RULES.md 5.7, K1, K8, K11, K12, K19, K26, K31,
K33, K34): T-REC 14 (inbound), the end of T-NORM 6, not_target and the outbound placeholder.

Expected items are worked out by hand from the 5.7 table (top row first; K12: a blocked
summary lists every blocking condition and no review reason) and K33's order.
"""

from mdcontract.enums import ChoiceKind, DocType, Route, RuleId, RuleResult
from mdcontract.reconcile_result import ReconcileResult

from mda.reconcile import prior_doc
from tests.extraction_builders import absent, read, read_ev, unreadable
from tests.reconcile_builders import (
    SHA_2,
    delivery,
    doc_of,
    line_rule,
    priced_line,
    reasons,
    results,
    run,
)

CLEAN, REVIEW, BLOCKED = "clean", "needs_review", "blocked"
DOC_TYPE = ChoiceKind.DOC_TYPE


def state(res: ReconcileResult) -> str:
    return res.summary.state.value


# --- clean and blocked --------------------------------------------------------


def test_clean_document() -> None:
    res = run()
    assert (state(res), reasons(res)) == (CLEAN, [])


def test_no_lines_is_blocked_and_k12_drops_review_reasons() -> None:
    # R3 MATCH (PO-1, A). C2 fails (0 against 60,000), but blocked lists no review reason.
    res = run(delivery([]))
    assert (state(res), reasons(res)) == (BLOCKED, [("no_lines", None, None)])
    assert res.summary.review_reasons == []


def test_blocking_conditions_all_listed_in_k33_order() -> None:
    # po_number absent (R3 HUMAN), unknown code (R5 HUMAN), qty masked (confirmed empty).
    doc = delivery([priced_line("60", "1000", code="ZZ-1", qty=unreadable())], po_number=absent())
    res = run(doc)
    assert state(res) == BLOCKED
    assert reasons(res) == [
        ("human_unresolved", "R3", None),
        ("human_unresolved", "R5", "p1-1"),
        ("po_not_matched", "R3", None),
        ("line_not_linked", "R6", "p1-1"),
        ("confirmed_qty_empty", None, "p1-1"),
    ]


def test_r3_mismatch_blocks() -> None:
    res = run(delivery(supplier_biz_no=read("609-87-01234")))  # B, but PO-1 is A's
    assert reasons(res) == [("po_not_matched", "R3", None), ("line_not_linked", "R6", "p1-1")]


def test_split_lines_block() -> None:
    lines = [priced_line("30", "1000", index=1), priced_line("30", "1000", index=2)]
    res = run(delivery(lines))
    assert reasons(res) == [
        ("human_unresolved", "R6", "p1-1"),
        ("human_unresolved", "R6", "p1-2"),
        ("line_not_linked", "R6", "p1-1"),
        ("line_not_linked", "R6", "p1-2"),
    ]


def test_r7_human_blocks() -> None:
    res = run(delivery([priced_line("60", "1000", unit="SET")]))
    assert reasons(res) == [("human_unresolved", "R7", "p1-1")]


def test_r6_mismatch_blocks_and_is_not_a_review_reason() -> None:
    res = run(delivery([priced_line("10", "500", code="EX-300", item_name=read("와셔"))]))
    assert results(res)["R6:p1-1"] is RuleResult.MISMATCH
    assert reasons(res) == [("line_not_linked", "R6", "p1-1")]


# --- needs_review -------------------------------------------------------------


def test_mismatch_is_a_review_reason() -> None:
    res = run(delivery(buyer_biz_no=read("312-81-45678")))
    assert (state(res), reasons(res)) == (REVIEW, [("mismatch", "R1", None)])


def test_r8_human_and_failed_checks() -> None:
    # q = 0: R8 HUMAN. C2: 0 against supply 60,000 fails.
    res = run(delivery([priced_line("0", "1000")]))
    assert reasons(res) == [("human", "R8", "p1-1"), ("check_failed", None, None)]


def test_t_rec_14_suspected_duplicate() -> None:
    res = run(prior=[prior_doc(SHA_2, Route.INBOUND, doc_of(delivery()))])
    assert (state(res), reasons(res)) == (REVIEW, [("human", "R10", None)])


def test_failed_c1_is_an_item_for_its_line() -> None:
    res = run(delivery([priced_line("60", "1000", amount=read_ev("59000", "59,000"))]))
    # C1 60 x 1000 != 59000; C2 59000 != 60000: one document item, one line item.
    assert reasons(res) == [("check_failed", None, None), ("check_failed", None, "p1-1")]


def test_k34_needs_check_on_a_field_no_rule_uses() -> None:
    res = run(delivery(supplier_name=unreadable()))
    assert reasons(res) == [("needs_check", None, None)]
    res = run(delivery([priced_line("60", "1000", note=unreadable())]))
    assert reasons(res) == [("needs_check", None, "p1-1")]


def test_due_date_is_left_out() -> None:
    res = run(delivery(due_date=read("11/30")))  # malformed: shown, not counted
    assert state(res) == CLEAN


def test_t_rec_14_masked_unit_price_only() -> None:
    res = run(delivery([priced_line("60", "1000", unit_price=unreadable())]))
    assert (state(res), reasons(res)) == (REVIEW, [("needs_check", None, "p1-1")])


def test_t_rec_14_confirmed_quantity_other_than_q() -> None:
    res = run(confirmed=[("p1-1", 50)])
    assert (state(res), reasons(res)) == (REVIEW, [("confirmed_qty_differs", None, "p1-1")])
    assert (res.links[0].confirmed_qty, res.links[0].qty_base) == ("50", "50")
    # R8 is judged on q (60), not on the confirmed quantity.
    assert line_rule(res, RuleId.R8).detail.remaining_after == "40"


def test_confirmed_quantity_equal_to_q_is_clean() -> None:
    assert state(run(confirmed=[("p1-1", 60)])) == CLEAN


def test_k1_within_only_is_clean() -> None:
    # 105 against 100, over pct 10: WITHIN. Totals consistent so no check fails.
    doc = delivery(
        [priced_line("105", "1000")],
        supply_amount=read_ev("105000", "105,000"),
        tax_amount=read_ev("10500", "10,500"),
        total_amount=read_ev("115500", "115,500"),
    )
    res = run(doc)
    assert results(res)["R8:p1-1"] is RuleResult.WITHIN
    assert (state(res), reasons(res)) == (CLEAN, [])


def test_k33_review_reason_order() -> None:
    doc = delivery(
        [priced_line("111", "1000", note=unreadable())],
        buyer_biz_no=read("312-81-45678"),
        supplier_name=unreadable(),
    )
    earlier = prior_doc(SHA_2, Route.INBOUND, doc_of(doc))
    res = run(doc, confirmed=[("p1-1", 100)], prior=[earlier])
    assert reasons(res) == [
        ("mismatch", "R1", None),  # MISMATCH: document first
        ("mismatch", "R8", "p1-1"),  # 111 against 100: excess 11 > 10
        ("human", "R10", None),
        ("check_failed", None, None),  # C2: 111,000 against 60,000
        ("needs_check", None, None),  # supplier_name
        ("needs_check", None, "p1-1"),  # note
        ("confirmed_qty_differs", None, "p1-1"),
    ]


# --- confirmed quantities and links -------------------------------------------


def test_k11_k8_masked_qty_with_a_confirmed_quantity() -> None:
    doc = delivery(
        [priced_line("40", "1000", qty=unreadable())],  # amount 40,000 read
        supply_amount=read_ev("40000", "40,000"),
        tax_amount=read_ev("4000", "4,000"),
        total_amount=read_ev("44000", "44,000"),
    )
    res = run(doc, confirmed=[("p1-1", 40)])
    r8 = line_rule(res, RuleId.R8)
    assert (r8.result, r8.detail.remaining_before) == (RuleResult.NA, None)
    link = res.links[0]
    assert (link.confirmed_qty, link.qty_base, link.remaining_before) == ("40", "40", "100")
    assert reasons(res) == [
        ("needs_check", None, "p1-1"),
        ("confirmed_qty_differs", None, "p1-1"),  # entered while q was not read
    ]


def test_k8_confirmed_quantity_stays_after_qty_is_edited() -> None:
    # 사례 N1-1: confirm 60, then fix qty to 40 (read before, so not 확인 필요, K5).
    res = run(confirmed=[("p1-1", 60)], edits=[("line:p1-1.qty", "40")])
    assert res.links[0].confirmed_qty == "60"
    assert line_rule(res, RuleId.R8).detail.remaining_after == "60"  # q = 40
    assert reasons(res) == [
        ("check_failed", None, "p1-1"),  # C1: 40 x 1000 != 60000
        ("confirmed_qty_differs", None, "p1-1"),
    ]


def test_k8_last_confirmed_quantity_wins() -> None:
    res = run(confirmed=[("p1-1", 50), ("p1-1", 60)])
    assert res.links[0].confirmed_qty == "60"
    assert state(res) == CLEAN


def test_k19_confirmed_quantity_in_the_lines_unit() -> None:
    res = run(delivery([priced_line("5", "12000", unit="BOX")]), confirmed=[("p1-1", 6)])
    assert (res.links[0].confirmed_qty, res.links[0].qty_base) == ("6", "72")
    res = run(delivery([priced_line("5", "12000", unit="BOX")]), confirmed=[("p1-1", 0)])
    assert (res.links[0].confirmed_qty, res.links[0].qty_base) == ("0", "0")


def test_links_only_for_lines_whose_r6_and_r7_match() -> None:
    lines = [
        priced_line("30", "1000", index=1, unit="SET"),  # R7 HUMAN
        priced_line("10", "2000", index=2, code="EX-200"),
    ]
    res = run(delivery(lines))
    assert [link.line_id for link in res.links] == ["p1-2"]
    assert (res.links[0].po_line, res.links[0].remaining_before) == ("PO-1#2", "50")


# --- T-NORM 6: edits after the model ------------------------------------------


def test_t_norm_6_masked_qty_fixed_by_a_person_is_needs_review() -> None:
    doc = delivery([priced_line("60", "1000", qty=unreadable())])
    assert state(run(doc)) == BLOCKED
    res = run(doc, edits=[("line:p1-1.qty", "60")])
    assert results(res)["R8:p1-1"] is RuleResult.MATCH
    assert (state(res), reasons(res)) == (REVIEW, [("needs_check", None, "p1-1")])
    assert res.links[0].confirmed_qty == "60"


def test_t_norm_6_absent_value_filled_in_is_clean() -> None:
    res = run(delivery(po_number=absent()), edits=[("header.po_number", "PO-1")])
    assert results(res)["R3"] is RuleResult.MATCH
    assert state(res) == CLEAN


def test_t_norm_6_evidence_mismatch_fixed_is_clean() -> None:
    # 사례 S13-1: value 60, evidence 80: 근거와 값이 다름 (R8 NA, blocked); fixed: read.
    doc = delivery([priced_line("60", "1000", qty=read_ev("60", "80"))])
    assert reasons(run(doc)) == [("confirmed_qty_empty", None, "p1-1")]
    assert state(run(doc, edits=[("line:p1-1.qty", "60")])) == CLEAN


# --- K26: not_target; the outbound placeholder --------------------------------


def test_k26_not_target_minimal_result() -> None:
    res = run(delivery([], DocType.OTHER))
    assert res.route is Route.NOT_TARGET
    assert (res.header_rules, res.line_rules, res.checks, res.links) == ([], [], [], [])
    assert reasons(res) == [("not_target", None, None)]


def test_k26_not_target_lists_an_invalid_doc_type_choice_only() -> None:
    res = run(delivery([], DocType.OTHER), choices=[(DOC_TYPE, "doc", "other")])
    assert [(c.kind.value, c.value) for c in res.invalid_choices] == [("doc_type", "other")]
    assert res.route is Route.NOT_TARGET


def test_k20_doc_type_choice_routes_inbound() -> None:
    res = run(delivery([], DocType.OTHER), choices=[(DOC_TYPE, "doc", "delivery_note")])
    assert res.route is Route.INBOUND
    assert [rule.rule.value for rule in res.header_rules] == ["R1", "R2", "R3", "R4", "R10"]


def test_outbound_runs_no_rule_and_is_blocked() -> None:
    res = run(delivery([priced_line("60", "1000")], DocType.PURCHASE_ORDER))
    assert res.route is Route.OUTBOUND
    assert (res.header_rules, res.line_rules, res.links) == ([], [], [])
    assert [c.check.value for c in res.checks] == ["C1", "C2", "C3", "C4"]
    assert (state(res), reasons(res)) == (BLOCKED, [("customer_not_matched", "S2", None)])
    assert ReconcileResult.model_validate(res.model_dump()) == res


def test_outbound_lists_the_conditions_that_need_no_rule() -> None:
    res = run(delivery([priced_line("0", "1000")], DocType.PURCHASE_ORDER))
    assert reasons(res) == [
        ("customer_not_matched", "S2", None),
        ("qty_unreadable_or_zero", None, "p1-1"),
    ]
    res = run(delivery([], DocType.PURCHASE_ORDER))
    assert reasons(res) == [("no_lines", None, None), ("customer_not_matched", "S2", None)]


def test_outbound_by_choice_ignores_inbound_choices() -> None:
    res = run(
        delivery([priced_line("60", "1000")]),
        choices=[(DOC_TYPE, "doc", "purchase_order"), (ChoiceKind.ITEM, "p1-1", "NOPE")],
    )
    assert res.route is Route.OUTBOUND
    assert res.invalid_choices == []
    assert state(res) == BLOCKED


# --- K26, K33: lines not in page order ------------------------------------------------------

# A valid ExtractionResult may list a page 2 line before a page 1 line (ids p2-1, then p1-1).
OUT_OF_ORDER = [
    priced_line("10", "2000", page=2, index=1, code="EX-200"),
    priced_line("30", "1000", page=1, index=1),
]
IN_ORDER = [OUT_OF_ORDER[1], OUT_OF_ORDER[0]]
TOTALS = {
    "supply_amount": read_ev("50000", "50,000"),
    "tax_amount": read_ev("5000", "5,000"),
    "total_amount": read_ev("55000", "55,000"),
}


def _line_ids(res: ReconcileResult) -> tuple[list[str], list[str], list[str | None]]:
    return (
        [rule.line_id for rule in res.line_rules],
        [link.line_id for link in res.links],
        [check.line_id for check in res.checks],
    )


def test_k26_lines_not_in_page_order_inbound() -> None:
    res = run(delivery(OUT_OF_ORDER, **TOTALS), confirmed=[("p2-1", 9)])
    assert _line_ids(res) == (
        ["p1-1"] * 5 + ["p2-1"] * 5,
        ["p1-1", "p2-1"],
        ["p1-1", "p2-1", None, None, None],
    )
    # The same judgments as with the lines listed in page order.
    same = run(delivery(IN_ORDER, **TOTALS), confirmed=[("p2-1", 9)])
    keys = ("route", "header_rules", "line_rules", "checks", "links", "summary")
    assert all(getattr(res, key) == getattr(same, key) for key in keys)
    assert line_rule(res, RuleId.R6, "p2-1").detail.po_line == "PO-1#2"
    assert reasons(res) == [("confirmed_qty_differs", None, "p2-1")]


def test_k26_lines_not_in_page_order_outbound() -> None:
    res = run(delivery(OUT_OF_ORDER, DocType.PURCHASE_ORDER, **TOTALS))
    assert res.route is Route.OUTBOUND
    assert [check.line_id for check in res.checks] == ["p1-1", "p2-1", None, None, None]
    assert state(res) == BLOCKED


def test_k26_lines_not_in_page_order_not_target() -> None:
    res = run(delivery(OUT_OF_ORDER, DocType.OTHER, **TOTALS))
    assert res.route is Route.NOT_TARGET
    assert reasons(res) == [("not_target", None, None)]
    chosen = run(
        delivery(OUT_OF_ORDER, DocType.OTHER, **TOTALS),
        choices=[(DOC_TYPE, "doc", "delivery_note")],
    )
    assert chosen.route is Route.INBOUND
    assert _line_ids(chosen)[1] == ["p1-1", "p2-1"]
