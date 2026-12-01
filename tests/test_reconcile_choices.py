"""Choices (RULES.md 5.6 "사람이 고른 것이 유효한 때", K3, K6, K13, K20): T-REC 8 and 9, the
route, and inputs of the wrong shape.

Expected results are worked out by hand from 5.6 (see ``tests/reconcile_builders.py`` for
the world). A choice that is not valid counts as not chosen and is listed in
``invalid_choices``; the earlier choice of the same (kind, target) does not come back.
"""

from fractions import Fraction

import pytest
from mdcontract.case import InitialState
from mdcontract.enums import Basis, ChoiceKind, DocType, Route, RuleId, RuleResult
from mdcontract.reconcile_result import InvalidChoice, ReconcileResult
from mdcontract.world import PurchaseOrder, WorldFile
from pydantic import ValidationError

from mda.reconcile import route_of
from mda.reconcile_inputs import (
    Choice,
    ConfirmedQty,
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    ReconcileInputError,
)
from tests.extraction_builders import absent, read
from tests.reconcile_builders import (
    MASTER,
    UNREGISTERED,
    A,
    delivery,
    doc_of,
    line_rule,
    order_row,
    po_line_row,
    priced_line,
    results,
    run,
    world,
)

MATCH, MISMATCH, NA, HUMAN = (
    RuleResult.MATCH,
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


def invalid(res: ReconcileResult) -> list[tuple[str, str, str]]:
    return [(c.kind.value, c.target, c.value) for c in res.invalid_choices]


def same_but_choices(left: ReconcileResult, right: ReconcileResult) -> bool:
    """The results agree on everything a choice can change (not the inputs' hashes)."""
    keys = ("route", "header_rules", "line_rules", "checks", "links", "summary")
    return all(getattr(left, key) == getattr(right, key) for key in keys)


# --- T-REC 8: valid choices --------------------------------------------------------------------


def test_t_rec_8_po_choice_resolves_r3_and_reruns_the_rest() -> None:
    doc = delivery(po_number=absent())
    before = run(doc)
    assert results(before)["R3"] is HUMAN
    res = run(doc, choices=[(PO, "doc", "PO-1")])
    r3 = res.header_rules[2]
    assert (r3.result, r3.basis, r3.detail.po) == (MATCH, Basis.HUMAN, "PO-1")
    assert [results(res)[k] for k in ("R4", "R6:p1-1", "R7:p1-1", "R8:p1-1", "R9:p1-1")] == [
        MATCH
    ] * 5
    # K13: results after a choice are auto unless they come from a MATCH(human) row.
    assert line_rule(res, RuleId.R6).basis is Basis.AUTO
    assert res.summary.state.value == "clean"
    assert res.invalid_choices == []


def test_t_rec_8_item_choice() -> None:
    res = run(delivery([priced_line("60", "1000", code="X9")]), choices=[(ITEM, "p1-1", "EX-100")])
    assert [results(res)[k] for k in ("R5:p1-1", "R6:p1-1", "R8:p1-1")] == [MATCH] * 3
    assert line_rule(res, RuleId.R6).detail.po_line == "PO-1#1"


def test_t_rec_8_po_line_choice() -> None:
    # PO-3#1 is 50 EA: 40 EA leaves 10.
    doc = delivery([priced_line("40", "1000")], po_number=read("PO-3"))
    res = run(doc, choices=[(PO_LINE, "p1-1", "PO-3#1")])
    assert [results(res)[k] for k in ("R6:p1-1", "R7:p1-1", "R8:p1-1", "R9:p1-1")] == [MATCH] * 4
    assert line_rule(res, RuleId.R8).detail.remaining_after == "10"
    assert res.links[0].po_line == "PO-3#1"


def test_t_rec_8_unit_choice() -> None:
    # SET is unknown; BOX is chosen: 5 BOX = 60 EA against PO-1#1 (EA). K19: R8, R9 and the
    # link use the chosen unit.
    res = run(delivery([priced_line("5", "12000", unit="SET")]), choices=[(UNIT, "p1-1", "BOX")])
    r7 = line_rule(res, RuleId.R7)
    assert (r7.result, r7.basis, r7.detail.unit, r7.detail.converted) == (
        MATCH,
        Basis.HUMAN,
        "BOX",
        True,
    )
    assert line_rule(res, RuleId.R8).detail.remaining_after == "40"  # 100 - 60
    assert results(res)["R9:p1-1"] is MATCH  # 12000 / 12 = 1000
    assert (res.links[0].confirmed_qty, res.links[0].qty_base) == ("5", "60")


def test_t_rec_8_a_choice_applies_to_its_document_only() -> None:
    # The choice is an input of one call; another document with the same unknown code is
    # still HUMAN, and the master data (aliases) is unchanged.
    master_hash = run().input_hashes.master
    chosen = run(
        delivery([priced_line("60", "1000", code="Z-1")]), choices=[(ITEM, "p1-1", "EX-100")]
    )
    other = run(delivery([priced_line("60", "1000", code="Z-1")]))
    assert results(chosen)["R5:p1-1"] is MATCH
    assert results(other)["R5:p1-1"] is HUMAN
    assert chosen.input_hashes.master == other.input_hashes.master == master_hash
    assert (A, "Z-1") not in {(a.partner, a.partner_code) for a in MASTER.world.item_aliases}


# --- T-REC 9: invalid choices ------------------------------------------------------------------


def test_t_rec_9_po_line_left_from_an_earlier_po_choice() -> None:
    # 사례 S11: PO-3, its line PO-3#2, then PO-1. PO-3#2 is not a line of PO-1 now.
    doc = delivery(po_number=absent())
    res = run(
        doc,
        choices=[(PO, "doc", "PO-3"), (PO_LINE, "p1-1", "PO-3#2"), (PO, "doc", "PO-1")],
    )
    r6 = line_rule(res, RuleId.R6)
    assert (r6.result, r6.basis, r6.detail.po_line) == (MATCH, Basis.AUTO, "PO-1#1")
    assert invalid(res) == [("po_line", "p1-1", "PO-3#2")]
    assert same_but_choices(res, run(doc, choices=[(PO, "doc", "PO-1")]))


def test_k3_the_last_choice_is_valid_again_when_its_condition_holds() -> None:
    # 사례 S11-1: back to PO-3, the last po_line choice PO-3#2 is valid again.
    res = run(
        delivery(po_number=absent()),
        choices=[
            (PO, "doc", "PO-3"),
            (PO_LINE, "p1-1", "PO-3#2"),
            (PO, "doc", "PO-1"),
            (PO, "doc", "PO-3"),
        ],
    )
    r6 = line_rule(res, RuleId.R6)
    assert (r6.result, r6.basis, r6.detail.po_line) == (MATCH, Basis.HUMAN, "PO-3#2")
    assert res.invalid_choices == []


def test_t_rec_9_first_po_line_choice_does_not_come_back() -> None:
    # PO-3, PO-3#2, PO-1, PO-1#1, PO-3: the last po_line choice is PO-1#1, not a line of PO-3.
    # The earlier PO-3#2 is not used; PO-3 has two EX-100 lines, so R6 is HUMAN.
    res = run(
        delivery(po_number=absent()),
        choices=[
            (PO, "doc", "PO-3"),
            (PO_LINE, "p1-1", "PO-3#2"),
            (PO, "doc", "PO-1"),
            (PO_LINE, "p1-1", "PO-1#1"),
            (PO, "doc", "PO-3"),
        ],
    )
    assert results(res)["R6:p1-1"] is HUMAN
    assert invalid(res) == [("po_line", "p1-1", "PO-1#1")]


def test_t_rec_9_po_line_of_another_item() -> None:
    doc = delivery()
    res = run(doc, choices=[(PO_LINE, "p1-1", "PO-1#2")])  # PO-1#2 is EX-200
    assert line_rule(res, RuleId.R6).detail.po_line == "PO-1#1"
    assert invalid(res) == [("po_line", "p1-1", "PO-1#2")]
    assert same_but_choices(res, run(doc))


@pytest.mark.parametrize(
    "value", ["PO-1#9", "PO-1", "PO-1#0", "PO 1#1", "#1", "PO-1#" + "9" * 5000]
)
def test_po_line_values_that_name_no_line(value: str) -> None:
    res = run(choices=[(PO_LINE, "p1-1", value)])
    assert invalid(res) == [("po_line", "p1-1", value)]
    assert same_but_choices(res, run())


def test_t_rec_9_unit_without_conversion() -> None:
    # EX-200 has EA only; BOX for it is not valid, the written unit SET is unknown: HUMAN.
    doc = delivery([priced_line("5", "2000", code="EX-200", unit="SET")])
    res = run(doc, choices=[(UNIT, "p1-1", "BOX")])
    assert results(res)["R7:p1-1"] is HUMAN
    assert invalid(res) == [("unit", "p1-1", "BOX")]
    assert same_but_choices(res, run(doc))


def test_t_rec_9_po_of_another_partner_than_r2s() -> None:
    doc = delivery(po_number=absent())
    res = run(doc, choices=[(PO, "doc", "PO-4")])  # PO-4 is B's; R2 found A
    assert results(res)["R3"] is HUMAN
    assert invalid(res) == [("po", "doc", "PO-4")]
    assert same_but_choices(res, run(doc))


def test_k6_po_choice_when_r2_is_not_match() -> None:
    doc = delivery(po_number=absent(), supplier_biz_no=read("212-81-40633"))
    assert UNREGISTERED == "2128140633"
    res = run(doc, choices=[(PO, "doc", "PO-4")])
    assert [results(res)[k] for k in ("R2", "R3")] == [MISMATCH, MATCH]
    assert res.invalid_choices == []


def test_item_choice_of_an_unknown_code() -> None:
    doc = delivery([priced_line("60", "1000", code="X9")])
    res = run(doc, choices=[(ITEM, "p1-1", "X1")])
    assert invalid(res) == [("item", "p1-1", "X1")]
    assert same_but_choices(res, run(doc))


def test_unit_and_po_line_choices_wait_for_their_rules() -> None:
    # R5 is HUMAN (unknown code): a unit or po_line choice has no item to be valid for. Once
    # the item is chosen, both are valid (K3).
    doc = delivery([priced_line("5", "12000", code="X9", unit="SET")])
    waiting = run(doc, choices=[(UNIT, "p1-1", "BOX"), (PO_LINE, "p1-1", "PO-1#1")])
    assert invalid(waiting) == [("po_line", "p1-1", "PO-1#1"), ("unit", "p1-1", "BOX")]
    resolved = run(
        doc,
        choices=[(UNIT, "p1-1", "BOX"), (PO_LINE, "p1-1", "PO-1#1"), (ITEM, "p1-1", "EX-100")],
    )
    assert resolved.invalid_choices == []
    assert [results(resolved)[k] for k in ("R5:p1-1", "R6:p1-1", "R7:p1-1")] == [MATCH] * 3


def test_k33_invalid_choices_order() -> None:
    # kind order po, item, po_line, unit, doc_type; then the target's line order.
    lines = [
        priced_line("1", "1000", index=1),
        priced_line("1", "1000", index=2, code="X9"),
        priced_line("1", "1000", page=2, index=1),
    ]
    res = run(
        delivery(lines),
        choices=[
            (DOC_TYPE, "doc", "other"),
            (UNIT, "p2-1", "KG"),
            (UNIT, "p1-1", "KG"),
            (PO_LINE, "p1-1", "PO-9#1"),
            (ITEM, "p1-2", "NOPE"),
            (PO, "doc", "PO-4"),
        ],
    )
    assert invalid(res) == [
        ("po", "doc", "PO-4"),
        ("item", "p1-2", "NOPE"),
        ("po_line", "p1-1", "PO-9#1"),
        ("unit", "p1-1", "KG"),
        ("unit", "p2-1", "KG"),
        ("doc_type", "doc", "other"),
    ]


def test_invalid_choice_result_validates_as_the_contract() -> None:
    res = run(choices=[(PO, "doc", "PO-4")])
    assert res.invalid_choices == [InvalidChoice(kind=PO, target="doc", value="PO-4")]
    assert ReconcileResult.model_validate(res.model_dump()) == res


# --- the route (K20) ---------------------------------------------------------------------------


def test_k20_route_from_the_doc_type_and_its_choice() -> None:
    doc = doc_of(delivery())
    assert route_of(doc, []) is Route.INBOUND
    assert route_of(doc, [Choice(DOC_TYPE, "doc", "purchase_order")]) is Route.OUTBOUND
    assert route_of(doc, [Choice(DOC_TYPE, "doc", "other")]) is Route.INBOUND  # invalid
    other = doc_of(delivery([], DocType.OTHER))
    assert route_of(other, []) is Route.NOT_TARGET
    assert route_of(other, [Choice(DOC_TYPE, "doc", "delivery_note")]) is Route.INBOUND
    order = doc_of(delivery([], DocType.PURCHASE_ORDER))
    assert route_of(order, []) is Route.OUTBOUND


# --- inputs of the wrong shape -----------------------------------------------------------------


def test_choice_targets_are_checked() -> None:
    with pytest.raises(ReconcileInputError, match="targets 'doc'"):
        Choice(PO, "p1-1", "PO-1")
    with pytest.raises(ReconcileInputError, match="targets a line id"):
        Choice(ITEM, "doc", "EX-100")
    with pytest.raises(ReconcileInputError, match="line the document lacks"):
        run(choices=[(ITEM, "p1-9", "EX-100")])


def test_confirmed_quantities_are_checked() -> None:
    for qty in (-1, True):
        with pytest.raises(ReconcileInputError, match="non-negative integer"):
            ConfirmedQty("p1-1", qty)
    with pytest.raises(ReconcileInputError, match="line the document lacks"):
        run(confirmed=[("p2-1", 5)])


def test_context_and_prior_are_checked() -> None:
    with pytest.raises(ReconcileInputError, match="seq"):
        DocContext(seq=0, sha256="1" * 64)
    with pytest.raises(ReconcileInputError, match="sha256"):
        DocContext(seq=1, sha256="ABC")
    with pytest.raises(ReconcileInputError, match="sha256"):
        PriorDoc(sha256="1" * 63)


def test_ledger_values_are_checked() -> None:
    with pytest.raises(ReconcileInputError, match="Fraction"):
        LedgerView(po_numbers=frozenset({"PO-1"}), allocated={"PO-1#1": Fraction(-1)})
    with pytest.raises(ReconcileInputError, match="not a decimal"):
        LedgerView(po_numbers=frozenset({"PO-1"}), allocated={"PO-1#1": Fraction(1, 3)})
    with pytest.raises(ReconcileInputError, match="covered"):
        LedgerView(po_numbers=frozenset({"PO-1"}), allocated={"PO-1#01": Fraction(1)})


def test_master_numbers_are_checked() -> None:
    base = world().model_dump()
    conversions = list(base["pack_conversions"])
    conversions[1] = {"item": "EX-100", "unit": "BOX", "per_base": "0"}
    zero = base | {"pack_conversions": conversions}
    with pytest.raises(ReconcileInputError, match="not positive"):
        MasterSnapshot(WorldFile.model_validate(zero))
    base_not_one = base | {
        "pack_conversions": [
            {"item": "EX-100", "unit": "EA", "per_base": "2"},
            *base["pack_conversions"][1:],
        ]
    }
    with pytest.raises(ReconcileInputError, match="base unit"):
        MasterSnapshot(WorldFile.model_validate(base_not_one))
    stray_line = base | {
        "purchase_orders": [
            {
                "number": "PO-X",
                "partner": "2148612345",
                "order_date": "2026-10-01",
                "closed": False,
                "lines": [
                    {
                        "line_no": 1,
                        "item": "EX-200",
                        "unit": "BOX",
                        "qty": "1",
                        "unit_price": "1",
                        "due_date": None,
                        "initial_received_qty": "0",
                    }
                ],
            }
        ]
    }
    with pytest.raises(ReconcileInputError, match="unit without conversion"):
        MasterSnapshot(WorldFile.model_validate(stray_line))


def test_master_from_world_adds_the_initial_state() -> None:
    added = PurchaseOrder.model_validate(
        order_row("PO-7", A, "2026-10-20", [po_line_row(1, "EX-100", "EA", "10", "1000")])
    )
    master = MasterSnapshot.from_world(
        world(), InitialState(purchase_orders=[added], price_lists=[])
    )
    numbers = [order.number for order in master.world.purchase_orders]
    assert numbers == ["PO-1", "PO-2", "PO-3", "PO-4", "PO-7"]
    res = run(delivery([priced_line("10", "1000")], po_number=read("PO-7")), master=master)
    assert results(res)["R8:p1-1"] is MATCH
    again = PurchaseOrder.model_validate(
        order_row("PO-1", A, "2026-10-20", [po_line_row(1, "EX-100", "EA", "10", "1000")])
    )
    with pytest.raises(ValidationError, match="duplicate key"):  # K30
        MasterSnapshot.from_world(world(), InitialState(purchase_orders=[again], price_lists=[]))
