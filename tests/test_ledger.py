"""Approval and hold (``mda/ledger.py``; plan 5.8, RULES.md 5.8 with K9, K25, K26, K36, K50):
T-APR 1, 3 to 8, 12 and 13, the database side of T-REC 7, and G3 and G4 in one process
(both orders of the two approvals). Two processes on one file database are in
``tests/test_ledger_process.py``; the triggers and T-APR 2 in
``tests/test_ledger_triggers.py``; T-APR 14 in ``tests/test_ledger_properties.py``.

Expected results are read from RULES.md by hand (``tests/ledger_builders.py`` has the
documents). A refused request is checked to write nothing: every row count, the status and
``row_version`` stay as they were.
"""

from collections.abc import Callable, Sequence
from fractions import Fraction
from itertools import count
from pathlib import Path
from typing import Final

import pytest
from django.db import IntegrityError, connection, transaction
from mdcontract.case import PoLineState
from mdcontract.enums import (
    ChoiceKind,
    DocStatus,
    DocType,
    ReviewCode,
    Route,
    RuleId,
    RuleResult,
    SummaryState,
)
from mdcontract.extraction import ExtractionResult
from mdcontract.reconcile_result import ReconcileResult

from mda import ledger, review_inputs
from mda.digest import page_list_sha256
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.jobs import reread, run_pending, upload, worker_lock
from mda.ledger import (
    AlreadyApproved,
    Approved,
    Conflict,
    ConflictWhy,
    Held,
    LedgerInputError,
    NotApprovable,
    NotApprovableWhy,
    approve,
    hold,
)
from mda.master import load_master, master_snapshot
from mda.models import Allocation, DecisionSnapshot, Document, Event, EventText
from mda.normalize import NormalizedDoc
from mda.pages import UploadFile
from mda.reconcile import reconcile
from mda.reconcile_inputs import Choice as ChoiceValue
from mda.reconcile_inputs import ConfirmedQty as ConfirmedQtyValue
from mda.reconcile_inputs import DocContext, LedgerView, MasterSnapshot, PriorDoc, RuleConfig
from mda.review_inputs import (
    DecisionMissing,
    decision_result,
    po_line_states,
    prior_for,
    reconcile_document,
    result_digest,
    review_view,
)
from mda.review_writes import write_choice, write_confirmed_qty, write_field_edit
from mda.run_case import GivenResult
from tests.case_builders import FAKE, other_doc, page, read_given
from tests.extraction_builders import extraction, header, line, read, unreadable
from tests.ledger_builders import (
    ACTOR,
    REASON,
    allocated,
    approve_now,
    fresh,
    hold_now,
    initial,
    note,
    read_note,
    state,
)
from tests.reconcile_builders import (
    OUR,
    B,
    K,
    customer_order,
    line_rule,
    outbound_world,
    reasons,
    results,
    world,
)

OTHER_SHADES = count(5000)


def result_of(document_id: int) -> ReconcileResult:
    result = reconcile_document(document_id)
    assert result is not None
    return result


def po_line(ref: str = "PO-1001#1") -> PoLineState:
    (found,) = [s for s in po_line_states(master_snapshot(), _all_sums()) if s.po_line == ref]
    return found


def _all_sums() -> dict[str, Fraction]:
    return review_inputs.allocated_sums([o.number for o in master_snapshot().world.purchase_orders])


# --- T-APR 1: one transaction ------------------------------------------------------------

TWO_LINES = {
    "purchase_orders": [
        {
            "number": "PO-1001",
            "partner": "2148612345",
            "order_date": "2026-10-20",
            "closed": False,
            "lines": [
                {
                    "line_no": 1,
                    "item": "EX-100",
                    "unit": "EA",
                    "qty": "100",
                    "unit_price": "1000",
                    "due_date": "2026-11-30",
                    "initial_received_qty": "0",
                },
                {
                    "line_no": 2,
                    "item": "EX-200",
                    "unit": "EA",
                    "qty": "50",
                    "unit_price": "1000",
                    "due_date": "2026-11-30",
                    "initial_received_qty": "0",
                },
            ],
        }
    ],
    "price_lists": [],
}


def two_lines() -> ExtractionResult:
    """60 EA of EX-100 and 20 EA of EX-200 against PO-1001's two lines: clean."""
    return extraction(
        header(
            doc_number=read("TS-2L"),
            supply_amount=read("80000"),
            tax_amount=read("8000"),
            total_amount=read("88000"),
        ),
        [
            line(1, 1),
            line(
                1,
                2,
                item_code=read("EX-200"),
                item_name=read("볼트"),
                spec=read("M6x20"),
                qty=read("20"),
                amount=read("20000"),
            ),
        ],
    )


def _load_two_lines() -> None:
    from mdcontract.case import InitialState

    load_master(world(), InitialState.model_validate(TWO_LINES))


def test_tapr1_approval_writes_everything_together(app_db: Path) -> None:
    _load_two_lines()
    document = read_note(two_lines())
    view = review_view(document.pk)
    assert view.reconcile is not None
    assert view.reconcile.summary.state is SummaryState.CLEAN
    done = approve(document.pk, view.row_version, view.reconcile.digest, REASON, ACTOR)
    assert isinstance(done, Approved)
    now = fresh(document)
    assert (now.status, now.row_version) == (DocStatus.APPROVED.value, view.row_version + 1)
    assert done.row_version == now.row_version
    snapshot = DecisionSnapshot.objects.get(document=document)
    assert done.snapshot_id == snapshot.pk
    assert snapshot.result_json == view.reconcile.model_dump_json()
    assert snapshot.digest == view.reconcile.digest
    assert sorted(Allocation.objects.values_list("line_id", "po_line", "qty_base")) == [
        ("p1-1", "PO-1001#1", "60"),
        ("p1-2", "PO-1001#2", "20"),
    ]
    event = Event.objects.filter(document=document).order_by("-id")[0]
    assert (event.type, event.from_status, event.to_status, event.actor) == (
        "approved",
        "review",
        "approved",
        ACTOR,
    )
    assert event.snapshot_id == snapshot.pk
    assert EventText.objects.get(event=event).text == REASON


@pytest.mark.parametrize(
    "point",
    [
        "_write_snapshot",
        "_write_allocation",  # after the first of the two lines
        "_write_allocations",  # between step 5 and step 6
        "_write_event",
        "_write_reason",
        "_set_status",  # everything written, before the commit
    ],
)
def test_tapr1_a_failure_at_any_write_leaves_nothing(
    app_db: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    _load_two_lines()
    document = read_note(two_lines())
    before = state(document)
    view = review_view(document.pk)
    assert view.digest is not None
    real = getattr(ledger, point)

    def fail_after(*args: object) -> object:
        real(*args)
        raise RuntimeError(f"injected after {point}")

    monkeypatch.setattr(ledger, point, fail_after)
    with pytest.raises(RuntimeError, match="injected"):
        approve(document.pk, view.row_version, view.digest, REASON, ACTOR)
    monkeypatch.undo()
    assert state(document) == before
    assert not connection.in_atomic_block
    # The same screen still approves: nothing of the failed attempt is left in the way.
    assert isinstance(approve(document.pk, view.row_version, view.digest, REASON, ACTOR), Approved)
    assert allocated("PO-1001#1") == 60
    assert allocated("PO-1001#2") == 20


@pytest.mark.parametrize(
    "point", ["_write_snapshot", "_write_event", "_write_reason", "_set_status"]
)
def test_tapr1_a_failure_in_a_hold_leaves_nothing(
    app_db: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-H1"))
    before = state(document)
    real = getattr(ledger, point)

    def fail_after(*args: object) -> object:
        real(*args)
        raise RuntimeError("injected")

    monkeypatch.setattr(ledger, point, fail_after)
    with pytest.raises(RuntimeError):
        hold_now(document)
    monkeypatch.undo()
    assert state(document) == before


def test_approve_refuses_to_run_inside_an_open_transaction(app_db: Path) -> None:
    # 5.8: one BEGIN IMMEDIATE of its own; inside atomic it would only be a savepoint.
    load_master(world(), initial())
    document = read_note(note(60, "TS-T1"))
    view = review_view(document.pk)
    assert view.digest is not None
    with transaction.atomic(), pytest.raises(LedgerInputError, match="own transaction"):
        approve(document.pk, view.row_version, view.digest, None, ACTOR)
    assert fresh(document).status == DocStatus.REVIEW.value


def test_hold_refuses_to_run_inside_an_open_transaction(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-T3"))
    view = review_view(document.pk)
    before = state(document)
    with transaction.atomic(), pytest.raises(LedgerInputError, match="own transaction"):
        hold(document.pk, view.row_version, REASON, ACTOR)
    assert state(document) == before


@pytest.mark.parametrize("action", ["approve", "hold"])
def test_approve_and_hold_refuse_to_run_inside_a_raw_begin(app_db: Path, action: str) -> None:
    # A transaction opened with plain SQL, outside Django's atomic: the function would see
    # no atomic block, yet its BEGIN IMMEDIATE would not be its own.
    load_master(world(), initial())
    document = read_note(note(60, "TS-T4"))
    view = review_view(document.pk)
    assert view.digest is not None
    digest = view.digest
    calls: dict[str, Callable[[], object]] = {
        "approve": lambda: approve(document.pk, view.row_version, digest, REASON, ACTOR),
        "hold": lambda: hold(document.pk, view.row_version, REASON, ACTOR),
    }
    before = state(document)
    with connection.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            with pytest.raises(LedgerInputError, match="own transaction"):
                calls[action]()
        finally:
            cursor.execute("ROLLBACK")
    assert state(document) == before


def test_approve_and_hold_refuse_to_run_without_autocommit(app_db: Path) -> None:
    # With autocommit off and no SQL run yet, no transaction is open, but atomic would still
    # only make a savepoint: no BEGIN IMMEDIATE, and nothing committed.
    load_master(world(), initial())
    document = read_note(note(60, "TS-T2"))
    view = review_view(document.pk)
    assert view.digest is not None
    before = state(document)
    connection.set_autocommit(False)
    try:
        with pytest.raises(LedgerInputError, match="autocommit"):
            approve(document.pk, view.row_version, view.digest, REASON, ACTOR)
        with pytest.raises(LedgerInputError, match="autocommit"):
            hold(document.pk, view.row_version, REASON, ACTOR)
    finally:
        connection.rollback()
        connection.set_autocommit(True)
    assert state(document) == before


def test_malformed_calls_write_nothing(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-M1"))
    before = state(document)
    view = review_view(document.pk)
    assert view.digest is not None
    untyped: Callable[..., object] = approve
    calls: list[Callable[[], object]] = [
        lambda: untyped(document.pk, "1", view.digest or "", None, ACTOR),
        lambda: untyped(document.pk, view.row_version, None, None, ACTOR),
        lambda: approve(document.pk, True, view.digest or "", None, ACTOR),
        lambda: approve(document.pk, view.row_version, view.digest or "", "\ud800", ACTOR),
        lambda: approve(document.pk, view.row_version, view.digest or "", None, ""),
        lambda: approve(10**6, view.row_version, view.digest or "", None, ACTOR),
        lambda: hold(document.pk, view.row_version, "\ud800", ACTOR),
    ]
    for call in calls:
        with pytest.raises(LedgerInputError):
            call()
    assert state(document) == before


# --- T-APR 3: what is allocated ----------------------------------------------------------


def test_tapr3_the_current_qty_is_allocated(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-3A"))
    assert isinstance(approve_now(document), Approved)
    assert list(Allocation.objects.values_list("qty_base", flat=True)) == ["60"]


def test_tapr3_an_edited_qty_is_allocated(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-3B"))
    write_field_edit(document.pk, "line:p1-1.qty", "40", extraction_version=1, actor=ACTOR)
    result = result_of(document.pk)
    # q is now 40 (the edited value): R8 MATCH on 40; C1 fails (40 x 1,000 is not 60,000).
    assert line_rule(result, RuleId.R8).detail.remaining_after == "60"
    assert result.links[0].qty_base == "40"
    assert result.summary.state is SummaryState.NEEDS_REVIEW
    assert isinstance(approve_now(document, REASON), Approved)
    assert list(Allocation.objects.values_list("qty_base", flat=True)) == ["40"]


def test_tapr3_a_confirmed_qty_is_allocated_and_needs_a_reason(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-3C"))
    write_confirmed_qty(document.pk, "p1-1", 50, extraction_version=1, actor=ACTOR)
    result = result_of(document.pk)
    # R8 stays on the stated 60 (5.6: q is the document's quantity, not the confirmed one).
    r8 = line_rule(result, RuleId.R8)
    assert (r8.result, r8.detail.remaining_after) == (RuleResult.MATCH, "40")
    assert reasons(result) == [(ReviewCode.CONFIRMED_QTY_DIFFERS.value, None, "p1-1")]
    before = state(document)
    assert approve_now(document) == NotApprovable(NotApprovableWhy.NO_REASON)
    assert state(document) == before
    assert isinstance(approve_now(document, REASON), Approved)
    assert list(Allocation.objects.values_list("qty_base", flat=True)) == ["50"]
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="50", over_qty="0")


# --- T-APR 4: an excess approved with a reason ---------------------------------------------


def test_tapr4_excess_shows_as_over_never_negative(app_db: Path) -> None:
    load_master(world(), initial())
    big = read_note(note(120, "TS-4A"))
    first = result_of(big.pk)
    # 120 against 100 with 10 % over tolerance (10): excess 20, MISMATCH, needs a reason.
    assert line_rule(first, RuleId.R8).result is RuleResult.MISMATCH
    assert approve_now(big) == NotApprovable(NotApprovableWhy.NO_REASON)
    assert isinstance(approve_now(big, REASON), Approved)
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="0", over_qty="20")
    # A later 10 against R = 100 - 120 = -20: excess 10 - (-20) = 30; shown remaining 0.
    small = read_note(note(10, "TS-4B"))
    later = result_of(small.pk)
    r8 = line_rule(later, RuleId.R8)
    assert (r8.result, r8.detail.remaining_before, r8.detail.remaining_after, r8.detail.excess) == (
        RuleResult.MISMATCH,
        "0",
        "0",
        "30",
    )
    assert later.links[0].remaining_before == "0"
    assert isinstance(approve_now(small, REASON), Approved)
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="0", over_qty="30")
    texts = [s.remaining for s in po_line_states(master_snapshot(), _all_sums())]
    texts += [s.over_qty for s in po_line_states(master_snapshot(), _all_sums())]
    for document in (big, small):
        decided = result_of(document.pk)
        texts += [link.remaining_before for link in decided.links]
        for rule in decided.line_rules:
            detail = rule.detail
            texts += [
                t
                for t in (detail.remaining_before, detail.remaining_after, detail.excess)
                if t is not None
            ]
    assert texts
    assert not [t for t in texts if t.startswith("-")]


# --- T-APR 5: reasons and blocked documents ----------------------------------------------


@pytest.mark.parametrize("blank", [None, "", " ", "　", "\t\n", " \u0085"])
def test_tapr5_needs_review_without_a_reason_is_refused(app_db: Path, blank: str | None) -> None:
    load_master(world(), initial())
    document = read_note(note(120, "TS-5A"))
    assert result_of(document.pk).summary.state is SummaryState.NEEDS_REVIEW
    before = state(document)
    assert approve_now(document, blank) == NotApprovable(NotApprovableWhy.NO_REASON)
    assert state(document) == before


def test_tapr5_a_reason_of_information_separators_is_not_blank(app_db: Path) -> None:
    # K50: U+001C..U+001F are not White_Space, so such a reason is not blank.
    load_master(world(), initial())
    document = read_note(note(120, "TS-5B"))
    assert isinstance(approve_now(document, "\x1c"), Approved)


def test_tapr5_blocked_is_refused_even_with_a_reason(app_db: Path) -> None:
    load_master(world(), initial())
    unknown = extraction(header(doc_number=read("TS-5C")), [line(item_code=read("ZZ-1"))])
    document = read_note(unknown)
    result = result_of(document.pk)
    assert results(result)["R5:p1-1"] is RuleResult.HUMAN
    assert result.summary.state is SummaryState.BLOCKED
    before = state(document)
    assert approve_now(document, REASON) == NotApprovable(NotApprovableWhy.BLOCKED)
    assert state(document) == before


def test_approve_checks_status_before_everything(app_db: Path) -> None:
    # 5.8 step 1: a document that is not under review is not approvable, whatever
    # row_version and digest come with it.
    load_master(world(), initial())
    other = read_given_other()
    before = state(other)
    assert approve(other.pk, 999, "x", REASON, ACTOR) == NotApprovable(NotApprovableWhy.STATUS)
    assert state(other) == before


def read_given_other() -> Document:
    return read_given(other_doc(), shade=next(OTHER_SHADES))


# --- T-APR 6: hold --------------------------------------------------------------------------


@pytest.mark.parametrize("blank", ["", " ", "　"])
def test_tapr6_a_hold_needs_a_reason(app_db: Path, blank: str) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-6A"))
    before = state(document)
    view = review_view(document.pk)
    with pytest.raises(LedgerInputError, match="reason"):
        hold(document.pk, view.row_version, blank, ACTOR)
    untyped: Callable[..., object] = hold
    with pytest.raises(LedgerInputError):
        untyped(document.pk, view.row_version, None, ACTOR)
    assert state(document) == before


def test_tapr6_a_hold_snapshots_and_allocates_nothing(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-6B"))
    view = review_view(document.pk)
    assert view.reconcile is not None
    done = hold(document.pk, view.row_version, REASON, ACTOR)
    assert isinstance(done, Held)
    now = fresh(document)
    assert (now.status, now.row_version) == (DocStatus.HELD.value, view.row_version + 1)
    assert Allocation.objects.count() == 0
    snapshot = DecisionSnapshot.objects.get(document=document)
    assert snapshot.result_json == view.reconcile.model_dump_json()
    event = Event.objects.filter(document=document).order_by("-id")[0]
    assert (event.type, event.from_status, event.to_status, event.snapshot_id) == (
        "held",
        "review",
        "held",
        snapshot.pk,
    )
    assert EventText.objects.get(event=event).text == REASON
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="100", over_qty="0")


def test_tapr6_hold_of_not_target_and_of_a_failed_read(app_db: Path) -> None:
    load_master(world(), initial())
    other = read_given_other()
    failed = upload([UploadFile("p1.png", page(77))], actor=ACTOR)
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(FakeOutcome.TIMEOUT), FAKE)
    assert fresh(failed).status == DocStatus.READ_FAILED.value
    assert isinstance(hold_now(other), Held)
    assert isinstance(hold_now(failed), Held)
    # K26: not_target keeps the minimal blocked result; a failed read has none.
    minimal = result_of(other.pk)
    assert minimal.route is Route.NOT_TARGET
    assert minimal.summary.state is SummaryState.BLOCKED
    empty = DecisionSnapshot.objects.get(document=failed)
    assert (empty.result_json, empty.digest) == (None, None)
    assert reconcile_document(failed.pk) is None
    assert Allocation.objects.count() == 0


def test_hold_conflicts_on_status_and_row_version(app_db: Path) -> None:
    load_master(world(), initial())
    approved = read_note(note(60, "TS-6C"))
    held = read_note(note(10, "TS-6D"))
    stale = read_note(note(5, "TS-6E"))
    # Uploaded last: a read in this process runs every queued job.
    queued = upload([UploadFile("p1.png", page(78))], actor=ACTOR)
    assert fresh(queued).status == DocStatus.QUEUED.value
    assert isinstance(approve_now(approved), Approved)
    assert isinstance(hold_now(held), Held)
    for document in (approved, held, queued):
        before = state(document)
        # K25: status first; row_version does not matter then.
        assert hold(document.pk, fresh(document).row_version, REASON, ACTOR) == Conflict(
            ConflictWhy.STATUS
        )
        assert state(document) == before
    view = review_view(stale.pk)
    write_field_edit(stale.pk, "line:p1-1.note", "메모", extraction_version=1, actor=ACTOR)
    before = state(stale)
    assert hold(stale.pk, view.row_version, REASON, ACTOR) == Conflict(ConflictWhy.ROW_VERSION)
    assert state(stale) == before


# --- T-APR 7: outbound ----------------------------------------------------------------------


def purchase_order() -> ExtractionResult:
    """A customer's purchase order (K to us): route outbound."""
    return extraction(
        header(
            doc_number=read("PO-K-1"),
            supplier_biz_no=read(OUR),
            buyer_biz_no=read(K),
            po_number=read("PO-K-1"),
        ),
        [line()],
        doc_type=DocType.PURCHASE_ORDER,
    )


def read_order(result: ExtractionResult) -> Document:
    return read_given(result, shade=next(OTHER_SHADES))


def test_tapr7_a_clean_order_is_approved_without_a_reason(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    document = read_order(customer_order())
    result = result_of(document.pk)
    assert (result.route, result.summary.state) == (Route.OUTBOUND, SummaryState.CLEAN)
    assert isinstance(approve_now(document), Approved)
    assert fresh(document).status == DocStatus.APPROVED.value
    # 5.6: "수주에는 수량 규칙, 확정 수량, 배분 기록이 없다".
    assert (Allocation.objects.count(), DecisionSnapshot.objects.count()) == (0, 1)
    # The snapshot reads back as the result it was decided on, also after a later order of the
    # same customer, date and total (whose own S10 finds this one).
    copy = read_order(customer_order())
    assert results(result_of(copy.pk))["S10"] is RuleResult.HUMAN
    assert decision_result(fresh(document)) == result
    assert result_of(document.pk) == result


def test_tapr7_an_order_that_needs_review_needs_a_reason(app_db: Path) -> None:
    # The world without price lists: S9 has no row (HUMAN).
    load_master(world(), initial())
    document = read_order(customer_order())
    assert reasons(result_of(document.pk)) == [("human", "S9", "p1-1")]
    before = state(document)
    assert approve_now(document) == NotApprovable(NotApprovableWhy.NO_REASON)
    assert state(document) == before
    assert isinstance(approve_now(document, REASON), Approved)
    assert EventText.objects.get().text == REASON
    assert Allocation.objects.count() == 0


def test_tapr7_a_blocked_order_is_only_held(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    document = read_order(customer_order(buyer_biz_no=unreadable()))
    result = result_of(document.pk)
    assert reasons(result) == [("customer_not_matched", "S2", None)]
    before = state(document)
    assert approve_now(document, REASON) == NotApprovable(NotApprovableWhy.BLOCKED)
    assert state(document) == before
    assert isinstance(hold_now(document), Held)
    assert result_of(document.pk) == result
    assert Allocation.objects.count() == 0


def test_k55_a_note_made_an_order_after_choices_and_a_quantity(app_db: Path) -> None:
    """Read as a delivery note, a purchase order gets a po, a po_line and a confirmed quantity;
    then its kind is corrected. The application's own write functions write all of it."""
    load_master(outbound_world(), initial())
    order = customer_order()
    document = read_order(order.model_copy(update={"doc_type": DocType.DELIVERY_NOTE}))
    twin = read_order(customer_order(doc_number=read("KO-2")))  # nothing left on it

    def choose(kind: ChoiceKind, target: str, value: str) -> None:
        write_choice(document.pk, kind, target, value, extraction_version=1, actor=ACTOR)

    choose(ChoiceKind.PO, "doc", "PO-1")
    choose(ChoiceKind.PO_LINE, "p1-1", "PO-1#1")
    write_confirmed_qty(document.pk, "p1-1", 55, extraction_version=1, actor=ACTOR)
    assert result_of(document.pk).route is Route.INBOUND
    choose(ChoiceKind.DOC_TYPE, "doc", "purchase_order")
    result = result_of(document.pk)
    # The order PO-1 exists, so the po choice is valid (and unused); a po_line never is.
    assert [(c.kind, c.value) for c in result.invalid_choices] == [(ChoiceKind.PO_LINE, "PO-1#1")]
    clean = result_of(twin.pk)
    assert (result.header_rules, result.line_rules) == (clean.header_rules, clean.line_rules)
    assert result.links == []
    assert result.summary.state is SummaryState.CLEAN  # 55 against 60 is no condition here
    choose(ChoiceKind.PO, "doc", "PO-NONE")
    assert [c.kind for c in result_of(document.pk).invalid_choices] == [
        ChoiceKind.PO,
        ChoiceKind.PO_LINE,
    ]
    assert isinstance(approve_now(document), Approved)
    assert Allocation.objects.count() == 0


def test_tapr7_approval_looks_at_the_route_not_at_the_links(
    app_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An outbound result has no links, so the tests above would also pass if approval wrote
    # one allocation per link whatever the route. Stand-in: a clean inbound result with links,
    # relabelled outbound, is what approve recomputes; no allocation is written.
    load_master(world(), initial())
    inbound = read_note(note(60, "TS-7A"))
    relabelled = result_of(inbound.pk).model_copy(update={"route": Route.OUTBOUND})
    assert relabelled.links
    assert relabelled.summary.state is SummaryState.CLEAN

    def recomputed(document_id: int, master: MasterSnapshot | None = None) -> ReconcileResult:
        del master
        assert document_id == inbound.pk
        return relabelled

    monkeypatch.setattr(ledger, "reconcile_document", recomputed)
    view = review_view(inbound.pk)
    done = approve(inbound.pk, view.row_version, relabelled.digest, None, ACTOR)
    assert isinstance(done, Approved)
    assert Allocation.objects.count() == 0


# --- T-APR 8: UNIQUE(document, line_id) -----------------------------------------------------


def test_tapr8_the_database_refuses_a_second_allocation_of_a_line(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-8A"))  # under review: the frozen triggers let it in
    Allocation.objects.create(document=document, line_id="p1-1", po_line="PO-1001#1", qty_base="1")
    # The append-only trigger on the unique keys (0004, against an INSERT OR REPLACE)
    # refuses a second row of the line before the unique index is reached ...
    with pytest.raises(IntegrityError, match="never changed: REPLACE"), transaction.atomic():
        Allocation.objects.create(
            document=document, line_id="p1-1", po_line="PO-1001#1", qty_base="1"
        )
    # Another line of the same document is another row.
    Allocation.objects.create(document=document, line_id="p1-2", po_line="PO-1001#1", qty_base="1")
    assert Allocation.objects.count() == 2
    # ... and the index refuses it as well, without the trigger (a throwaway database).
    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER mda_allocation_no_replace_by_key")
    with (
        pytest.raises(IntegrityError, match="UNIQUE constraint failed"),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "INSERT INTO mda_allocation (document_id, line_id, po_line, qty_base) "
            "VALUES (%s, 'p1-1', 'PO-1001#1', '2')",
            [document.pk],
        )
    assert Allocation.objects.count() == 2


# --- T-APR 12, G3 (one process): a second approval -------------------------------------------


def test_tapr12_a_second_approval_is_already_approved(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-12"))
    view = review_view(document.pk)
    assert view.digest is not None
    assert isinstance(approve(document.pk, view.row_version, view.digest, None, ACTOR), Approved)
    before = state(document)
    # The same request again, and requests whose row_version, digest and reason are all
    # wrong: K9, already_approved before any of them is looked at.
    again = [
        approve(document.pk, view.row_version, view.digest, None, ACTOR),
        approve(document.pk, 999, "not a digest", None, ACTOR),
        approve(document.pk, 0, "", " ", ACTOR),
        approve_now(document),
    ]
    assert again == [AlreadyApproved()] * 4
    assert state(document) == before
    # G3: the allocation is counted once.
    assert allocated() == 60
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="40", over_qty="0")


def test_a_held_document_is_not_approvable(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-12H"))
    assert isinstance(hold_now(document), Held)
    before = state(document)
    assert approve_now(document, REASON) == NotApprovable(NotApprovableWhy.STATUS)
    assert state(document) == before


# --- T-APR 13: decided documents are read from their snapshot -----------------------------


def test_tapr13_decided_documents_are_not_reconciled_again(
    app_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_master(world(), initial())
    first = read_note(note(60, "TS-13A"))
    second = read_note(note(40, "TS-13B"))
    view = review_view(first.pk)
    assert view.reconcile is not None
    assert isinstance(approve_now(first), Approved)
    snapshot = DecisionSnapshot.objects.get(document=first)
    assert snapshot.digest == view.reconcile.digest == result_digest(view.reconcile)

    calls: list[int] = []
    real = reconcile

    def counting(
        ctx: DocContext,
        doc: NormalizedDoc,
        choices: Sequence[ChoiceValue],
        confirmed: Sequence[ConfirmedQtyValue],
        master: MasterSnapshot,
        rules: RuleConfig,
        ledger: LedgerView,
        prior: Sequence[PriorDoc],
    ) -> ReconcileResult:
        calls.append(ctx.seq)
        return real(ctx, doc, choices, confirmed, master, rules, ledger, prior)

    monkeypatch.setattr(review_inputs, "reconcile", counting)
    decided = result_of(first.pk)
    assert review_view(first.pk).reconcile == decided
    assert decided.model_dump_json() == view.reconcile.model_dump_json()
    assert calls == []
    # The later document reconciles itself only; its earlier, approved document comes
    # from the snapshot (its route) and its frozen inputs (its values).
    prior = prior_for(fresh(second), master_snapshot())
    assert [p.sha256 for p in prior] == [first.sha256]
    assert prior[0].route is Route.INBOUND
    assert prior[0].doc_number == "TS-13A"
    result_of(second.pk)
    assert calls == [fresh(second).seq]
    monkeypatch.undo()
    # A later approval of the same purchase order line does not change the first decision.
    assert isinstance(approve_now(second), Approved)
    again = result_of(first.pk)
    assert again.model_dump_json() == view.reconcile.model_dump_json()
    assert line_rule(again, RuleId.R8).detail.remaining_before == "100"
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="0", over_qty="0")


def test_a_snapshot_whose_content_does_not_match_its_digest_is_refused(app_db: Path) -> None:
    # A snapshot row written around mda.ledger, whose result was changed after its digest
    # was computed: the reader refuses it rather than show it (or reconcile again).
    load_master(world(), initial())
    document = read_note(note(60, "TS-13C"))
    result = result_of(document.pk)
    changed = result.model_dump_json().replace('"60"', '"61"', 1)
    assert changed != result.model_dump_json()
    DecisionSnapshot.objects.create(document=document, result_json=changed, digest=result.digest)
    Document.objects.filter(pk=document.pk).update(status=DocStatus.APPROVED.value)
    with pytest.raises(DecisionMissing, match="digest"):
        reconcile_document(document.pk)


# --- T-REC 7 (the database side) -------------------------------------------------------------


def test_trec7_remaining_comes_from_the_allocations(app_db: Path) -> None:
    # EX-200 has no over tolerance for A: the default, pct 0.
    load_master(world(), initial(item="EX-200"))
    first = read_note(note(60, "TS-R7A", item="EX-200"))
    exact = read_note(note(40, "TS-R7B", item="EX-200"))
    over = read_note(note(41, "TS-R7C", item="EX-200"))
    assert isinstance(approve_now(first), Approved)
    r8 = line_rule(result_of(exact.pk), RuleId.R8)
    assert (r8.result, r8.detail.remaining_before, r8.detail.remaining_after) == (
        RuleResult.MATCH,
        "40",
        "0",
    )
    r8 = line_rule(result_of(over.pk), RuleId.R8)
    assert (r8.result, r8.detail.excess) == (RuleResult.MISMATCH, "1")


def test_trec7_an_earlier_excess_is_not_cut_at_zero(app_db: Path) -> None:
    # EX-100: 10 % over tolerance of 100 = 10. 105 is WITHIN (clean, K1); then 6 against
    # R = -5 is an excess of 11: MISMATCH.
    load_master(world(), initial())
    first = read_note(note(105, "TS-R7D"))
    assert line_rule(result_of(first.pk), RuleId.R8).result is RuleResult.WITHIN
    assert isinstance(approve_now(first), Approved)
    later = read_note(note(6, "TS-R7E"))
    r8 = line_rule(result_of(later.pk), RuleId.R8)
    assert (r8.result, r8.detail.excess) == (RuleResult.MISMATCH, "11")


# --- G4 (one process): a remaining quantity that changed --------------------------------------


def _g4_documents(masked: bool = False) -> tuple[Document, Document]:
    """Two notes of 40 against PO-1001 with 60 remaining (100 ordered, 40 received)."""
    load_master(world(), initial(received="40"))
    first = read_note(note(40, "TS-G4A"))
    if masked:
        second = read_note(note(40, "TS-G4B", qty_field=unreadable()))
        write_confirmed_qty(second.pk, "p1-1", 40, extraction_version=1, actor=ACTOR)
    else:
        second = read_note(note(40, "TS-G4B"))
    return first, second


@pytest.mark.parametrize("order", ["first-then-second", "second-then-first"])
def test_g4_an_old_digest_is_refused_in_either_order(app_db: Path, order: str) -> None:
    first, second = _g4_documents()
    screens = {d.pk: review_view(d.pk) for d in (first, second)}
    winner, loser = (first, second) if order == "first-then-second" else (second, first)
    win, lose = screens[winner.pk], screens[loser.pk]
    assert win.digest is not None
    assert lose.digest is not None
    assert isinstance(
        approve(win.document_id, win.row_version, win.digest, REASON, ACTOR), Approved
    )
    before = state(loser)
    # A reason is given, so only the digest can stop it (T-FAULT 1).
    refused = approve(lose.document_id, lose.row_version, lose.digest, REASON, ACTOR)
    assert refused == Conflict(ConflictWhy.DIGEST)
    assert state(loser) == before
    assert allocated() == 40


def test_k36_an_old_digest_is_refused_before_the_reason_is_looked_at(app_db: Path) -> None:
    # 5.8 step 3 before step 4: the old screen was clean, the new one needs a reason. Sent
    # with the old digest and no reason, the answer is the digest, not the missing reason.
    first, second = _g4_documents()
    old = review_view(second.pk)
    assert old.reconcile is not None
    assert old.reconcile.summary.state is SummaryState.CLEAN
    assert isinstance(approve_now(first), Approved)
    new = review_view(second.pk)
    assert new.reconcile is not None
    assert new.reconcile.summary.state is SummaryState.NEEDS_REVIEW
    assert new.digest != old.digest
    before = state(second)
    assert approve(old.document_id, old.row_version, old.digest or "", None, ACTOR) == Conflict(
        ConflictWhy.DIGEST
    )
    assert state(second) == before


def test_k36_an_old_digest_is_refused_before_blocked_is_looked_at(app_db: Path) -> None:
    # 5.8 step 3 before step 4: a blocked document whose digest changed (its known line's
    # order line got an approval) answers digest, not blocked.
    load_master(world(), initial(received="40"))
    blocked = read_note(
        extraction(
            header(
                doc_number=read("TS-K36B"),
                supply_amount=read("60000"),
                tax_amount=read("6000"),
                total_amount=read("66000"),
            ),
            [
                line(1, 1, qty=read("40"), amount=read("40000")),
                line(1, 2, item_code=read("ZZ-1"), qty=read("20"), amount=read("20000")),
            ],
        )
    )
    other = read_note(note(40, "TS-K36C"))
    old = review_view(blocked.pk)
    assert old.reconcile is not None
    assert old.reconcile.summary.state is SummaryState.BLOCKED
    assert isinstance(approve_now(other), Approved)
    new = review_view(blocked.pk)
    assert new.reconcile is not None
    assert new.reconcile.summary.state is SummaryState.BLOCKED
    assert new.digest != old.digest
    before = state(blocked)
    assert approve(old.document_id, old.row_version, old.digest or "", REASON, ACTOR) == (
        Conflict(ConflictWhy.DIGEST)
    )
    assert state(blocked) == before
    # On the new screen the same call is refused as blocked.
    assert approve(new.document_id, new.row_version, new.digest or "", REASON, ACTOR) == (
        NotApprovable(NotApprovableWhy.BLOCKED)
    )
    assert state(blocked) == before


def test_g4_reconciled_again_it_needs_a_reason_and_is_approved(app_db: Path) -> None:
    first, second = _g4_documents()
    old = review_view(second.pk)
    assert old.reconcile is not None
    assert line_rule(old.reconcile, RuleId.R8).result is RuleResult.MATCH
    assert isinstance(approve_now(first), Approved)
    assert approve(old.document_id, old.row_version, old.digest or "", REASON, ACTOR) == Conflict(
        ConflictWhy.DIGEST
    )
    # The new screen: 40 against 20 remaining, excess 20 over the tolerance of 10.
    new = review_view(second.pk)
    assert new.reconcile is not None
    assert line_rule(new.reconcile, RuleId.R8).result is RuleResult.MISMATCH
    assert new.reconcile.summary.state is SummaryState.NEEDS_REVIEW
    assert approve(new.document_id, new.row_version, new.digest or "", None, ACTOR) == (
        NotApprovable(NotApprovableWhy.NO_REASON)
    )
    assert isinstance(
        approve(new.document_id, new.row_version, new.digest or "", REASON, ACTOR), Approved
    )
    assert po_line() == PoLineState(po_line="PO-1001#1", remaining="0", over_qty="20")


def test_g4_a_judgment_that_stays_na_still_conflicts(app_db: Path) -> None:
    first, second = _g4_documents(masked=True)
    old = review_view(second.pk)
    assert old.reconcile is not None
    assert line_rule(old.reconcile, RuleId.R8).result is RuleResult.NA
    assert old.reconcile.links[0].qty_base == "40"
    assert isinstance(approve_now(first), Approved)
    new = review_view(second.pk)
    assert new.reconcile is not None
    assert line_rule(new.reconcile, RuleId.R8).result is RuleResult.NA
    before = state(second)
    assert approve(old.document_id, old.row_version, old.digest or "", REASON, ACTOR) == Conflict(
        ConflictWhy.DIGEST
    )
    assert state(second) == before


@pytest.mark.parametrize(
    ("theirs_first", "decide"),
    [(False, "approve"), (False, "hold"), (True, "approve"), (True, "hold")],
    ids=["ledger-approve", "ledger-hold", "prior-approve", "prior-hold"],
)
def test_another_partners_approval_leaves_the_digest(
    app_db: Path, theirs_first: bool, decide: str
) -> None:
    # 5.8: B's approval or hold does not reach A's digest. The ledger is narrowed to the
    # orders 5.6 names for A's document, so B's allocation is not in it. prior is not narrowed
    # by partner: ``prior_for`` selects by seq and status only, so B's document, when it comes
    # first (seq earlier), is in A's prior before its decision (review) and after it (approved
    # or held) alike, with the same content: the route now comes from its snapshot, which is
    # the route it had under review, and the values from its inputs, which the decision does
    # not change. A document that comes later is in prior only when it is approved and the same
    # file or the same partner's (K54), so B's is not.
    from mdcontract.case import InitialState

    from tests.reconcile_builders import order_row, po_line_row

    load_master(
        world(),
        InitialState.model_validate(
            {
                "purchase_orders": [
                    initial().purchase_orders[0].model_dump(mode="json"),
                    order_row(
                        "PO-B9", B, "2026-10-21", [po_line_row(1, "EX-100", "EA", "100", "1000")]
                    ),
                ],
                "price_lists": [],
            }
        ),
    )
    theirs_result = extraction(
        header(
            doc_number=read("TS-P2"),
            supplier_biz_no=read("609-87-01234"),
            po_number=read("PO-B9"),
        ),
        [line()],
    )
    if theirs_first:
        theirs = read_note(theirs_result)
        mine = read_note(note(60, "TS-P1"))
        assert theirs.seq < mine.seq
    else:
        mine = read_note(note(60, "TS-P1"))
        theirs = read_note(theirs_result)
        assert mine.seq < theirs.seq
    old = review_view(mine.pk)
    if decide == "approve":
        assert isinstance(approve_now(theirs), Approved)
        assert allocated("PO-B9#1") == 60
    else:
        assert isinstance(hold_now(theirs), Held)
    assert fresh(theirs).status != DocStatus.REVIEW.value
    assert review_view(mine.pk).digest == old.digest
    assert isinstance(approve(mine.pk, old.row_version, old.digest or "", None, ACTOR), Approved)


# --- K17: held documents in a later document's prior ------------------------------------------


def test_k17_held_documents_stay_in_prior(app_db: Path) -> None:
    # Held after a failed read or as not_target: in prior with the file hash only. Held
    # from review: its route from the snapshot, its values from its frozen inputs.
    load_master(world(), initial())
    other = read_given_other()
    failed = upload([UploadFile("p1.png", page(79))], actor=ACTOR)
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(FakeOutcome.TIMEOUT), FAKE)
    reviewed = read_note(note(60, "TS-K17"))
    later = read_note(note(10, "TS-K17B"))
    assert [p.sha256 for p in prior_for(fresh(later), master_snapshot())] == [reviewed.sha256]
    for document in (other, failed, reviewed):
        assert isinstance(hold_now(document), Held)
    prior = prior_for(fresh(later), master_snapshot())
    assert prior[:2] == [PriorDoc(sha256=other.sha256), PriorDoc(sha256=failed.sha256)]
    assert (prior[2].sha256, prior[2].route, prior[2].doc_number) == (
        reviewed.sha256,
        Route.INBOUND,
        "TS-K17",
    )
    assert len(prior) == 3


# --- K54: a later document that is approved is in prior too ------------------------------------


def _read_queued(result: ExtractionResult, data: bytes) -> None:
    given = GivenResult(result, b"{}", page_list_sha256([data]))
    with worker_lock() as lock:
        assert len(run_pending(lock, given, FAKE)) == 1


def _r10(document: Document) -> RuleResult:
    return results(result_of(document.pk))["R10"]


# R10's rows (5.6): the same file is MISMATCH; another file with the same partner, kind, issue
# date, total and document number is HUMAN. Either makes the summary needs_review (5.7).
BOTH_FILES: Final = pytest.mark.parametrize(
    ("same_file", "expected"),
    [(True, RuleResult.MISMATCH), (False, RuleResult.HUMAN)],
    ids=["same-file", "same-content"],
)


def _is_caught(late: Document, expected: RuleResult) -> None:
    """The document that got its result last: not approved without a reason."""
    assert fresh(late).status == DocStatus.REVIEW.value
    assert _r10(late) is expected
    assert result_of(late.pk).summary.state is SummaryState.NEEDS_REVIEW
    before = state(late)
    assert approve_now(late) == NotApprovable(NotApprovableWhy.NO_REASON)
    assert state(late) == before
    assert allocated() == 40


@BOTH_FILES
def test_k54_a_failed_read_done_again_after_the_copy_was_approved(
    app_db: Path, same_file: bool, expected: RuleResult
) -> None:
    load_master(world(), initial())
    data, result = page(7001), note(40, "TS-K54A")
    late = upload([UploadFile("p1.png", data)], actor=ACTOR)
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(FakeOutcome.TIMEOUT), FAKE)
    assert fresh(late).status == DocStatus.READ_FAILED.value
    copy = read_given(result, [data if same_file else page(7002)])
    assert late.seq < copy.seq
    assert result_of(copy.pk).summary.state is SummaryState.CLEAN  # K17: a failed read
    assert isinstance(approve_now(copy), Approved)
    decided = result_of(copy.pk).model_dump_json()
    reread(late.pk, actor=ACTOR)
    _read_queued(result, data)
    _is_caught(late, expected)
    # With a reason it goes through (5.8), and the first decision stays what it was.
    assert isinstance(approve_now(late, REASON), Approved)
    assert allocated() == 80
    assert result_of(copy.pk).model_dump_json() == decided


@BOTH_FILES
def test_k54_a_document_read_again_while_the_later_one_is_approved(
    app_db: Path, same_file: bool, expected: RuleResult
) -> None:
    load_master(world(), initial())
    data, result = page(7003), note(40, "TS-K54B")
    first = read_given(result, [data])
    second = read_given(result, [data if same_file else page(7004)])
    assert (_r10(first), _r10(second)) == (RuleResult.MATCH, expected)
    reread(first.pk, actor=ACTOR)
    assert _r10(second) is RuleResult.MATCH  # K17: a queued document is not in prior
    assert isinstance(approve_now(second), Approved)
    _read_queued(result, data)
    _is_caught(first, expected)


def test_k54_an_old_screen_is_refused_when_the_later_copy_is_approved(app_db: Path) -> None:
    # The copy (the same file) was read as another partner's note, so its allocation is in no
    # order of the first document's ledger: only ``prior`` can change the digest.
    load_master(world(), initial())
    data = page(7005)
    first = read_given(note(40, "TS-K54C"), [data])
    copy = read_given(_theirs("TS-K54D"), [data])
    old = review_view(first.pk)
    assert old.reconcile is not None
    assert old.reconcile.summary.state is SummaryState.CLEAN
    assert isinstance(approve_now(copy, REASON), Approved)
    assert allocated("PO-4#1") == 60
    before = state(first)
    # With a reason, so that only the digest can stop it.
    assert approve(first.pk, old.row_version, old.digest or "", REASON, ACTOR) == Conflict(
        ConflictWhy.DIGEST
    )
    assert state(first) == before
    new = result_of(first.pk)
    assert new.input_hashes.ledger == old.reconcile.input_hashes.ledger
    assert new.input_hashes.prior != old.reconcile.input_hashes.prior
    assert _r10(first) is RuleResult.MISMATCH
    assert new.summary.state is SummaryState.NEEDS_REVIEW
    assert approve_now(first) == NotApprovable(NotApprovableWhy.NO_REASON)
    assert isinstance(approve_now(first, REASON), Approved)


def test_k54_which_later_documents_are_in_prior(app_db: Path) -> None:
    load_master(world(), initial())
    documents = [read_note(note(5, f"TS-K54-{n}")) for n in range(6)]
    earlier_approved, earlier, target, held, approved, reviewed = documents
    for document in (earlier_approved, approved):
        assert isinstance(approve_now(document), Approved)
    assert isinstance(hold_now(held), Held)
    master = master_snapshot()
    # Each document once, by seq; a later one (all are the same partner's) only when approved.
    assert [p.sha256 for p in prior_for(fresh(target), master)] == [
        earlier_approved.sha256,
        earlier.sha256,
        approved.sha256,
    ]
    # A document is never in its own prior.
    assert [p.sha256 for p in prior_for(fresh(approved), master)] == [
        d.sha256 for d in (earlier_approved, earlier, target, held)
    ]
    assert reviewed.sha256 not in {p.sha256 for p in prior_for(fresh(approved), master)}


def _theirs(number: str) -> ExtractionResult:
    """A note of partner B."""
    return extraction(
        header(
            doc_number=read(number), supplier_biz_no=read("609-87-01234"), po_number=read("PO-4")
        ),
        [line()],
    )


def _prior_hashes(document: Document) -> list[str]:
    return [p.sha256 for p in prior_for(fresh(document), master_snapshot())]


def test_k54_another_partners_later_approval_is_not_in_prior(app_db: Path) -> None:
    load_master(world(), initial())
    first = read_note(note(40, "TS-K54E"))
    theirs, ours = read_note(_theirs("TS-K54F")), read_note(note(5, "TS-K54G"))
    for document in (theirs, ours):
        assert isinstance(approve_now(document), Approved)
    assert _prior_hashes(first) == [ours.sha256]


def test_k54_without_a_partner_number_only_the_same_file_is_in_prior(app_db: Path) -> None:
    load_master(world(), initial())
    data = page(7006)
    unread = extraction(
        header(
            doc_number=read("TS-K54H"),
            supplier_biz_no=unreadable(),
            po_number=read("PO-1001"),
        ),
        [line()],
    )
    first = read_given(unread, [data])
    # The second is another file without a partner number: two that were not read are not equal.
    copy, unread_too, ours = (
        read_given(note(5, "TS-K54I"), [data]),
        read_note(unread),
        read_note(note(5, "TS-K54J")),
    )
    assert _prior_hashes(first) == []
    # A document without a partner number is blocked, so the approved status is set directly
    # with the snapshot approval would have written.
    for document in (copy, ours):
        assert isinstance(approve_now(document, REASON), Approved)
    result = result_of(unread_too.pk)
    DecisionSnapshot.objects.create(
        document=unread_too, result_json=result.model_dump_json(), digest=result.digest
    )
    Document.objects.filter(pk=unread_too.pk).update(status=DocStatus.APPROVED.value)
    assert _prior_hashes(first) == [copy.sha256]
    assert _r10(first) is RuleResult.MISMATCH


def test_k54_a_corrected_partner_number_brings_the_later_approval_in(app_db: Path) -> None:
    # Read with B's number, the first note is not compared with A's approved one. Corrected to
    # A's number it is its duplicate: same partner, date, total and document number.
    load_master(world(), initial())
    result = note(40, "TS-K54K")
    wrong = result.model_copy(
        update={
            "header": result.header.model_copy(update={"supplier_biz_no": read("609-87-01234")})
        }
    )
    first, second = read_note(wrong), read_note(result)
    assert isinstance(approve_now(second), Approved)
    assert _prior_hashes(first) == []
    assert _r10(first) is RuleResult.MATCH
    path = "header.supplier_biz_no"
    write_field_edit(first.pk, path, "214-86-12345", extraction_version=1, actor=ACTOR)
    assert _prior_hashes(first) == [second.sha256]
    _is_caught(first, RuleResult.HUMAN)
    write_field_edit(first.pk, path, "609-87-01234", extraction_version=1, actor=ACTOR)
    assert _prior_hashes(first) == []
    assert _r10(first) is RuleResult.MATCH


def test_k54_the_chosen_kind_decides_whose_number_is_compared(app_db: Path) -> None:
    # The first note was taken for a purchase order: the partner is its buyer (us). Chosen to
    # be a delivery note, the partner is the supplier, as on the later approved one.
    load_master(world(), initial())
    result = note(40, "TS-K54L")
    first = read_note(result.model_copy(update={"doc_type": DocType.PURCHASE_ORDER}))
    second = read_note(result)
    assert isinstance(approve_now(second), Approved)
    assert _prior_hashes(first) == []
    write_choice(
        first.pk, ChoiceKind.DOC_TYPE, "doc", "delivery_note", extraction_version=1, actor=ACTOR
    )
    assert _prior_hashes(first) == [second.sha256]
    _is_caught(first, RuleResult.HUMAN)
