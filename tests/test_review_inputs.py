"""The inputs of ``reconcile`` taken from the database (RULES.md 5.6 first bullet; K15, K17,
K26): which purchase orders the ledger covers, which documents are ``prior``, and the
database side of T-REC 8 and T-REC 12.

Expected results are read from RULES.md by hand. The default delivery note
(``tests.extraction_builders``) is from A (214-86-12345) to us, names PO-1001, is dated
2026-11-13 and totals 66,000; one line, 60 EA of EX-100 at 1,000.
"""

import sqlite3
import threading
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import pytest
from django.db import OperationalError, connection, connections, transaction
from mdcontract.case import InitialState, PoLineState
from mdcontract.enums import ChoiceKind, DocStatus, FailureKind, Route, RuleResult

from mda import review_inputs
from mda.canonical import sha256_json
from mda.digest import page_list_sha256
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.jobs import latest_version, reread, run_pending, upload, worker_lock
from mda.master import load_master, master_snapshot, master_version
from mda.models import Document, ItemAlias
from mda.pages import UploadFile
from mda.reconcile_inputs import LedgerView, MasterSnapshot
from mda.review_inputs import (
    DecisionMissing,
    doc_inputs,
    ledger_for,
    po_line_states,
    prior_for,
    read_snapshot,
    reconcile_document,
)
from mda.review_writes import write_choice
from mda.run_case import GivenResult
from tests.case_builders import FAKE, INITIAL, PO_1001, other_doc, page, read_given
from tests.extraction_builders import absent, extraction, header, line, read, read_ev, unreadable
from tests.reconcile_builders import A, B, order_row, po_line_row, results, world

ACTOR = "tester"


def fresh(document: Document) -> Document:
    return Document.objects.get(pk=document.pk)


def ledger_numbers(document: Document) -> frozenset[str]:
    master = master_snapshot()
    inputs = doc_inputs(document, master)
    return ledger_for(inputs.doc, inputs.choices, master).po_numbers


# --- the ledger: exactly the orders 5.6 names ---------------------------------------------

LEDGER_STATE = InitialState.model_validate(
    {
        "purchase_orders": [
            PO_1001,
            order_row("PO-5", B, "2026-10-21", [po_line_row(1, "EX-200", "EA", "10", "1")]),
            order_row("PO-6", B, "2026-10-22", [po_line_row(1, "EX-300", "EA", "10", "1")]),
        ],
        "price_lists": [],
    }
)
A_ORDERS = frozenset({"PO-1", "PO-2", "PO-3", "PO-1001"})
"""Every order whose partner is A (the world's PO-1 to PO-3 and the initial PO-1001)."""


def test_ledger_covers_the_supplier_the_po_number_and_the_po_choice(app_db: Path) -> None:
    load_master(world(), LEDGER_STATE)
    # Supplier A, but the written number is B's PO-4.
    document = read_given(extraction(header(po_number=read("PO-4"))))
    assert ledger_numbers(document) == A_ORDERS | {"PO-4"}
    # A po choice adds the order it names, whether the choice is valid or not (PO-5 is B's,
    # so with R2 MATCH for A the choice is invalid, K6), and only the last one counts.
    write_choice(document.pk, ChoiceKind.PO, "doc", "PO-6", extraction_version=1, actor=ACTOR)
    write_choice(document.pk, ChoiceKind.PO, "doc", "PO-5", extraction_version=1, actor=ACTOR)
    assert ledger_numbers(document) == A_ORDERS | {"PO-4", "PO-5"}
    result = reconcile_document(document.pk)
    assert result is not None
    assert [(c.kind, c.value) for c in result.invalid_choices] == [(ChoiceKind.PO, "PO-5")]
    covered = LedgerView(po_numbers=A_ORDERS | {"PO-4", "PO-5"}, allocated={})
    assert result.input_hashes.ledger == sha256_json(covered.canonical())


def test_ledger_without_a_readable_supplier(app_db: Path) -> None:
    load_master(world(), LEDGER_STATE)
    covered = read_given(extraction(header(supplier_biz_no=unreadable(), po_number=read("PO-5"))))
    assert ledger_numbers(covered) == {"PO-5"}
    # A number of no order and a choice of no order cover nothing.
    nothing = read_given(
        extraction(header(supplier_biz_no=absent(), po_number=read("PO-404"))), shade=1
    )
    write_choice(nothing.pk, ChoiceKind.PO, "doc", "PO-405", extraction_version=1, actor=ACTOR)
    assert ledger_numbers(nothing) == frozenset()


def test_ledger_uses_the_normalized_values(app_db: Path) -> None:
    load_master(world(), LEDGER_STATE)
    # 5.4: the business number without hyphens and spaces, the order number without the
    # surrounding spaces (K42).
    document = read_given(
        extraction(header(supplier_biz_no=read(" 609-87-01234 "), po_number=read("　PO-1 ")))
    )
    assert ledger_numbers(document) == {"PO-4", "PO-5", "PO-6", "PO-1"}


def test_ledger_ignores_another_partners_orders(app_db: Path) -> None:
    # The same document over master data with and without B's extra orders PO-5 and PO-6:
    # the same ledger (5.8: another partner's orders do not reach the digest).
    load_master(world(), LEDGER_STATE)
    document = read_given(extraction())
    with_extra = master_snapshot()
    without = MasterSnapshot.from_world(world(), INITIAL)
    inputs = doc_inputs(document, with_extra)
    ledgers = [ledger_for(inputs.doc, inputs.choices, m).canonical() for m in (with_extra, without)]
    expected = LedgerView(po_numbers=A_ORDERS, allocated={}).canonical()
    assert ledgers == [expected, expected]
    result = reconcile_document(document.pk)
    assert result is not None
    assert result.input_hashes.ledger == sha256_json(expected)


# --- prior: earlier documents by seq and status ------------------------------------------


def test_prior_holds_earlier_documents_under_review_only(app_db: Path) -> None:
    load_master(world(), INITIAL)
    first = read_given(extraction(), shade=1)
    failed = upload([UploadFile("p1.png", page(2))], actor=ACTOR)
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(FakeOutcome.TIMEOUT), FAKE)
    other = read_given(other_doc(), shade=3)
    # Documents waiting for a read or being read (set directly: a read in this process
    # runs every queued job).
    queued = read_given(extraction(), shade=4)
    reading = read_given(extraction(), shade=7)
    Document.objects.filter(pk=queued.pk).update(status=DocStatus.QUEUED.value)
    Document.objects.filter(pk=reading.pk).update(status=DocStatus.READING.value)
    target = read_given(extraction(header(doc_number=read("TS-9"))), shade=5)
    later = read_given(extraction(), shade=6)
    assert [DocStatus(fresh(d).status) for d in (failed, other, queued, reading)] == [
        DocStatus.READ_FAILED,
        DocStatus.NOT_TARGET,
        DocStatus.QUEUED,
        DocStatus.READING,
    ]
    master = master_snapshot()
    prior = prior_for(fresh(target), master)
    assert [p.sha256 for p in prior] == [first.sha256]
    (only,) = prior
    assert only.route is Route.INBOUND
    assert (only.partner_biz_no, only.doc_number, only.total) == (A, "TS-2611-06", Fraction(66000))
    assert str(only.issue_date) == "2026-11-13"
    assert [p.sha256 for p in prior_for(fresh(later), master)] == [first.sha256, target.sha256]


# --- T-REC 12 (the database side) --------------------------------------------------------


def test_trec12_a_copy_of_the_same_file_is_mismatch(app_db: Path) -> None:
    load_master(world(), INITIAL)
    first = read_given(extraction())
    copy = read_given(extraction())
    assert first.sha256 == copy.sha256
    first_result = reconcile_document(first.pk)
    copy_result = reconcile_document(copy.pk)
    assert first_result is not None
    assert copy_result is not None
    # 5.6 R10 first row: an earlier document in prior with the same sha256.
    assert results(first_result)["R10"] is RuleResult.MATCH
    assert results(copy_result)["R10"] is RuleResult.MISMATCH


def test_trec12_a_failed_read_of_the_same_file_is_not_compared(app_db: Path) -> None:
    load_master(world(), INITIAL)
    failed = upload([UploadFile("p1.png", page())], actor=ACTOR)
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(FakeOutcome.TIMEOUT), FAKE)
    assert DocStatus(fresh(failed).status) is DocStatus.READ_FAILED
    assert reconcile_document(failed.pk) is None  # K26
    copy = read_given(extraction())
    assert copy.sha256 == failed.sha256
    result = reconcile_document(copy.pk)
    assert result is not None
    # K17: a read_failed document is not in prior; with no other earlier document R10 is
    # MATCH (partner, date and total are all determined).
    assert results(result)["R10"] is RuleResult.MATCH


def test_trec12_a_later_copy_does_not_change_the_earlier_result(app_db: Path) -> None:
    load_master(world(), INITIAL)
    first = read_given(extraction())
    before = reconcile_document(first.pk)
    read_given(extraction())  # the same bytes again
    rescan = read_given(extraction(), shade=9)  # the same content, other bytes
    after = reconcile_document(first.pk)
    assert before is not None
    assert after is not None
    assert after.model_dump_json() == before.model_dump_json()
    rescanned = reconcile_document(rescan.pk)
    assert rescanned is not None
    # Same partner, kind, date, total and number as an earlier document: R10 HUMAN.
    assert results(rescanned)["R10"] is RuleResult.HUMAN


# --- T-REC 8 (the database side) ---------------------------------------------------------


def test_trec8_a_choice_applies_to_its_document_only(app_db: Path) -> None:
    load_master(world(), INITIAL)
    unknown = line(item_code=read("ZZ-1"))
    chooser = read_given(extraction(lines=[unknown]), shade=1)
    bystander = read_given(extraction(lines=[unknown]), shade=2)
    version = master_version()
    aliases = list(ItemAlias.objects.order_by("id").values_list("partner", "partner_code", "item"))
    untouched = reconcile_document(bystander.pk)
    write_choice(chooser.pk, ChoiceKind.ITEM, "p1-1", "EX-100", extraction_version=1, actor=ACTOR)
    write_choice(chooser.pk, ChoiceKind.PO, "doc", "PO-1001", extraction_version=1, actor=ACTOR)
    chosen = reconcile_document(chooser.pk)
    assert chosen is not None
    assert results(chosen)["R5:p1-1"] is RuleResult.MATCH
    other = reconcile_document(bystander.pk)
    assert other is not None
    assert untouched is not None
    # ZZ-1 is no item and no alias of A: R5 HUMAN for the other document, as before.
    assert results(other)["R5:p1-1"] is RuleResult.HUMAN
    assert other.model_dump_json() == untouched.model_dump_json()
    # The alias table and the master data did not change.
    assert (
        list(ItemAlias.objects.order_by("id").values_list("partner", "partner_code", "item"))
        == aliases
    )
    assert master_version() == version
    assert sha256_json(master_snapshot().canonical()) == version


# --- results of the document as a whole ---------------------------------------------------


def test_the_same_database_gives_the_same_bytes(app_db: Path) -> None:
    load_master(world(), INITIAL)
    read_given(extraction(), shade=1)
    document = read_given(extraction(lines=[line(1, 1), line(1, 2, qty=read("30"))]), shade=2)
    first = reconcile_document(document.pk)
    assert first is not None
    for _ in range(20):
        again = reconcile_document(document.pk)
        assert again is not None
        assert again.model_dump_json() == first.model_dump_json()
    assert first.input_hashes.master == master_version()


def test_inputs_come_from_one_point_in_time(app_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Two notes with the same partner, date, number and total: R10 HUMAN for the second.
    load_master(world(), INITIAL)
    earlier = read_given(extraction(), shade=1)
    target = read_given(extraction(), shade=2)
    before = reconcile_document(target.pk)
    bigger = extraction(
        header(
            supply_amount=read_ev("70000", "70,000"),
            tax_amount=read_ev("7000", "7,000"),
            total_amount=read_ev("77000", "77,000"),
        ),
        [line(qty=read("70"), amount=read_ev("70000", "70,000"))],
    )

    def read_both_again() -> None:
        """Another connection (a thread has its own) reads both documents again: both
        totals become 77,000, so R10 is HUMAN again, over other values."""
        try:
            for document, shade in ((earlier, 1), (target, 2)):
                reread(document.pk, actor=ACTOR)
                given = GivenResult(bigger, b"{}", page_list_sha256([page(shade)]))
                with worker_lock() as lock:
                    run_pending(lock, given, FAKE)
        finally:
            connections.close_all()

    real = review_inputs.doc_inputs
    fired: list[bool] = []

    def between(document: Document, master: MasterSnapshot) -> review_inputs.DocInputs:
        # After prior was chosen and before the earlier document's values are read.
        if document.pk == earlier.pk and not fired:
            fired.append(True)
            worker = threading.Thread(target=read_both_again)
            worker.start()
            worker.join()
        return real(document, master)

    monkeypatch.setattr(review_inputs, "doc_inputs", between)
    during = reconcile_document(target.pk)
    monkeypatch.undo()
    after = reconcile_document(target.pk)
    assert fired
    assert before is not None
    assert during is not None
    assert after is not None
    assert latest_version(fresh(earlier)) == latest_version(fresh(target)) == 2
    assert results(before)["R10"] is results(after)["R10"] is RuleResult.HUMAN
    assert after.input_hashes.doc != before.input_hashes.doc
    # The target's values from before and the earlier note's from after would give R10
    # MATCH (66,000 against 77,000): a result of neither point in time.
    assert during.model_dump_json() in {before.model_dump_json(), after.model_dump_json()}


def test_read_snapshot_nests(app_db: Path) -> None:
    load_master(world(), INITIAL)
    document = read_given(extraction())
    plain = reconcile_document(document.pk)
    assert plain is not None
    # Inside an open read transaction, and inside Django's write transaction (as WI-011's
    # approve will call it): the outer transaction is used and left open.
    with read_snapshot():
        nested = reconcile_document(document.pk)
        assert _in_transaction()
    assert not _in_transaction()
    with transaction.atomic():
        inside = reconcile_document(document.pk)
        assert _in_transaction()
    assert not _in_transaction()
    assert nested is not None
    assert inside is not None
    assert nested.model_dump_json() == inside.model_dump_json() == plain.model_dump_json()


def test_read_snapshot_with_autocommit_turned_off(app_db: Path) -> None:
    load_master(world(), INITIAL)
    document = read_given(extraction())

    def bump() -> None:
        try:
            Document.objects.filter(pk=document.pk).update(row_version=77)
        finally:
            connections.close_all()

    connection.set_autocommit(False)
    try:
        with read_snapshot():
            first = Document.objects.get(pk=document.pk).row_version
            writer = threading.Thread(target=bump)  # another connection commits meanwhile
            writer.start()
            writer.join()
            second = Document.objects.get(pk=document.pk).row_version
    finally:
        connection.set_autocommit(True)
    assert first == second != 77
    assert Document.objects.get(pk=document.pk).row_version == 77


def _in_transaction() -> bool:
    raw: object = connection.connection
    assert isinstance(raw, sqlite3.Connection)
    return raw.in_transaction


def test_no_result_while_unread(app_db: Path) -> None:
    load_master(world(), INITIAL)
    queued = upload([UploadFile("p1.png", page())], actor=ACTOR)
    assert reconcile_document(queued.pk) is None


@pytest.mark.parametrize("status", [DocStatus.APPROVED, DocStatus.HELD])
def test_a_decided_document_without_its_snapshot_is_not_reconciled(
    app_db: Path, status: DocStatus
) -> None:
    # Only mda.ledger makes a document approved or held, with its snapshot in the same
    # transaction. A status set around it is refused rather than reconciled again (5.6).
    load_master(world(), INITIAL)
    decided = read_given(extraction(), shade=1)
    later = read_given(extraction(), shade=2)
    Document.objects.filter(pk=decided.pk).update(status=status.value)
    with pytest.raises(DecisionMissing):
        reconcile_document(decided.pk)
    with pytest.raises(DecisionMissing):
        reconcile_document(later.pk)


def test_read_snapshot_leaves_no_transaction_open_when_commit_fails(app_db: Path) -> None:
    # 3.5 (가): the COMMIT of a read transaction fails (here injected; an interrupt or a
    # database error in life). The transaction read_snapshot began is rolled back, not
    # left open on the connection.
    load_master(world(), INITIAL)
    document = read_given(extraction())

    def failing_commit(
        execute: Callable[..., object], sql: str, params: object, many: bool, context: object
    ) -> object:
        if sql == "COMMIT":
            raise OperationalError("injected: COMMIT failed")
        return execute(sql, params, many, context)

    with connection.execute_wrapper(failing_commit), pytest.raises(OperationalError):
        reconcile_document(document.pk)
    assert not _in_transaction()
    # The connection works on: a later read and a write go through.
    assert reconcile_document(document.pk) is not None
    write_choice(document.pk, ChoiceKind.PO, "doc", "PO-1001", extraction_version=1, actor=ACTOR)


def test_a_failed_read_keeps_its_kind(app_db: Path) -> None:
    load_master(world(), INITIAL)
    failed = upload([UploadFile("p1.png", page())], actor=ACTOR)
    with worker_lock() as lock:
        (done,) = run_pending(lock, FakeExtractor(FakeOutcome.REFUSAL), FAKE)
    assert done.failure_kind is FailureKind.REFUSAL
    assert reconcile_document(failed.pk) is None


# --- purchase order lines after a step (K15, K39) ----------------------------------------


def test_po_line_states_in_base_units(app_db: Path) -> None:
    state = InitialState.model_validate(
        {
            "purchase_orders": [
                order_row(
                    "PO-10",
                    A,
                    "2026-10-20",
                    [
                        # K39: received in the line's unit, 3 BOX of 12 = 36 of 120.
                        po_line_row(2, "EX-100", "BOX", "10", "12000", received="3"),
                        po_line_row(1, "EX-200", "EA", "50", "200", received="55"),
                    ],
                )
            ],
            "price_lists": [],
        }
    )
    load_master(world(), state)
    states = po_line_states(master_snapshot(), {"PO-10#2": Fraction(100)})
    assert states == [
        PoLineState(po_line="PO-1#1", remaining="100", over_qty="0"),
        PoLineState(po_line="PO-1#2", remaining="50", over_qty="0"),
        # PO-10 after PO-1 and before PO-2: code point order of the number.
        PoLineState(po_line="PO-10#1", remaining="0", over_qty="5"),
        # 120 - 36 - 100 < 0: remaining 0, over 36 + 100 - 120 = 16.
        PoLineState(po_line="PO-10#2", remaining="0", over_qty="16"),
        PoLineState(po_line="PO-2#1", remaining="120", over_qty="0"),
        PoLineState(po_line="PO-3#1", remaining="50", over_qty="0"),
        PoLineState(po_line="PO-3#2", remaining="50", over_qty="0"),
        PoLineState(po_line="PO-4#1", remaining="100", over_qty="0"),
    ]
