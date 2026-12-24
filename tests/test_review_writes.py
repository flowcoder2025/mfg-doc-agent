"""The functions that write a corrected value, a choice and a confirmed quantity (plan 4,
5.8; RULES.md 4, K22, K28). The screen (WI-012) and ``run-case`` call these same functions.

Expected rule results are read from RULES.md 5.6 by hand for the default delivery note of
``tests.extraction_builders`` (A to us, PO-1001, one line of 60 EA EX-100 at 1,000).
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest
from mdcontract.enums import Basis, ChoiceKind, DocStatus, DocType, RuleId, RuleResult

from mda.digest import page_list_sha256
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.jobs import current_inputs, latest_version, reread, run_pending, upload, worker_lock
from mda.master import load_master
from mda.models import Choice, ConfirmedQty, Document, FieldEdit
from mda.pages import UploadFile
from mda.review_inputs import reconcile_document
from mda.review_writes import (
    WriteConflict,
    WriteRefused,
    qty_from_text,
    write_choice,
    write_confirmed_qty,
    write_field_edit,
)
from mda.run_case import GivenResult
from tests.case_builders import FAKE, INITIAL, other_doc, page, read_given
from tests.extraction_builders import extraction, line, read
from tests.reconcile_builders import line_rule, results, world

ACTOR = "tester"


@pytest.fixture
def doc(app_db: Path) -> Document:
    load_master(world(), INITIAL)
    return read_given(extraction(lines=[line(1, 1), line(1, 2, item_code=read("EX-999"))]))


def fresh(document: Document) -> Document:
    return Document.objects.get(pk=document.pk)


def counts() -> tuple[int, int, int]:
    return FieldEdit.objects.count(), Choice.objects.count(), ConfirmedQty.objects.count()


def test_each_write_appends_to_the_newest_version_and_raises_row_version(doc: Document) -> None:
    start = fresh(doc).row_version
    assert (
        write_field_edit(doc.pk, "line:p1-1.qty", "50", extraction_version=1, actor=ACTOR)
        == start + 1
    )
    assert (
        write_choice(doc.pk, ChoiceKind.ITEM, "p1-2", "EX-100", extraction_version=1, actor=ACTOR)
        == start + 2
    )
    assert write_confirmed_qty(doc.pk, "p1-1", 45, extraction_version=1, actor=ACTOR) == start + 3
    assert (
        write_field_edit(doc.pk, "line:p1-1.qty", "55", extraction_version=1, actor=ACTOR)
        == start + 4
    )
    assert fresh(doc).row_version == start + 4
    inputs = current_inputs(fresh(doc))
    assert inputs.version == 1
    assert [(e.path, e.value, e.extraction_version, e.actor) for e in inputs.field_edits] == [
        ("line:p1-1.qty", "50", 1, ACTOR),
        ("line:p1-1.qty", "55", 1, ACTOR),
    ]
    assert [(c.kind, c.target, c.value) for c in inputs.choices] == [("item", "p1-2", "EX-100")]
    assert [(c.line_id, c.qty) for c in inputs.confirmed] == [("p1-1", "45")]


def test_the_writes_reach_reconcile(doc: Document) -> None:
    before = reconcile_document(doc.pk)
    assert before is not None
    # p1-2's code EX-999 is no item and has no alias: R5 HUMAN (5.6), so the document is
    # blocked (5.7: R5 HUMAN left).
    assert results(before)["R5:p1-2"] is RuleResult.HUMAN
    # EX-200 is an item (a valid item choice: R5 MATCH(human)); PO-1001 has no EX-200 line,
    # so p1-2's R6 is MISMATCH and p1-1 keeps its own link.
    write_choice(doc.pk, ChoiceKind.ITEM, "p1-2", "EX-200", extraction_version=1, actor=ACTOR)
    write_confirmed_qty(doc.pk, "p1-1", 50, extraction_version=1, actor=ACTOR)
    after = reconcile_document(doc.pk)
    assert after is not None
    assert line_rule(after, RuleId.R5, "p1-2").basis is Basis.HUMAN
    assert line_rule(after, RuleId.R5, "p1-2").result is RuleResult.MATCH
    assert line_rule(after, RuleId.R6, "p1-2").result is RuleResult.MISMATCH
    link = next(link for link in after.links if link.line_id == "p1-1")
    assert link.confirmed_qty == "50"
    assert after.input_hashes.choices != before.input_hashes.choices
    assert after.input_hashes.confirmed != before.input_hashes.confirmed
    assert after.input_hashes.doc == before.input_hashes.doc


def test_rows_of_an_older_version_do_not_apply_after_a_reread(doc: Document) -> None:
    write_field_edit(doc.pk, "header.po_number", "PO-1", extraction_version=1, actor=ACTOR)
    write_choice(doc.pk, ChoiceKind.PO, "doc", "PO-1", extraction_version=1, actor=ACTOR)
    write_confirmed_qty(doc.pk, "p1-1", 1, extraction_version=1, actor=ACTOR)
    reread(doc.pk, actor=ACTOR, doc_type=DocType.DELIVERY_NOTE)
    with worker_lock() as lock:
        run_pending(lock, GivenResult(extraction(), b"{}", page_list_sha256([page()])), FAKE)
    now = fresh(doc)
    assert DocStatus(now.status) is DocStatus.REVIEW
    inputs = current_inputs(now)
    assert inputs.version == 2
    assert inputs.field_edits == []
    assert inputs.confirmed == []
    assert [(c.kind, c.extraction_version) for c in inputs.choices] == [("doc_type", 1)]
    write_confirmed_qty(doc.pk, "p1-1", 7, extraction_version=2, actor=ACTOR)
    assert [(c.qty, c.extraction_version) for c in current_inputs(fresh(doc)).confirmed] == [
        ("7", 2)
    ]


def test_a_value_for_an_older_version_is_refused_after_a_reread(doc: Document) -> None:
    # A screen showed version 1; the document is read again (version 2, the same line ids)
    # before the person's value arrives. Plan 4: the value belongs to version 1, which no
    # longer applies, so it is refused, not attached to version 2.
    reread(doc.pk, actor=ACTOR)
    second = extraction(lines=[line(1, 1), line(1, 2, item_code=read("EX-999"))])
    with worker_lock() as lock:
        run_pending(lock, GivenResult(second, b"{}", page_list_sha256([page()])), FAKE)
    assert latest_version(fresh(doc)) == 2
    before = (counts(), fresh(doc).row_version)
    late: list[Write] = [
        lambda pk: write_field_edit(pk, "line:p1-1.qty", "50", extraction_version=1, actor=ACTOR),
        lambda pk: write_choice(
            pk, ChoiceKind.ITEM, "p1-2", "EX-100", extraction_version=1, actor=ACTOR
        ),
        lambda pk: write_confirmed_qty(pk, "p1-1", 45, extraction_version=1, actor=ACTOR),
    ]
    for write in late:
        with pytest.raises(WriteRefused, match="read again"):
            write(doc.pk)
    assert (counts(), fresh(doc).row_version) == before
    # The same values for the version shown now are written.
    for write in [
        lambda pk: write_field_edit(pk, "line:p1-1.qty", "50", extraction_version=2, actor=ACTOR),
        lambda pk: write_choice(
            pk, ChoiceKind.ITEM, "p1-2", "EX-100", extraction_version=2, actor=ACTOR
        ),
        lambda pk: write_confirmed_qty(pk, "p1-1", 45, extraction_version=2, actor=ACTOR),
    ]:
        write(doc.pk)
    assert counts() == (before[0][0] + 1, before[0][1] + 1, before[0][2] + 1)


def test_an_outbound_document_takes_no_confirmed_quantity(app_db: Path) -> None:
    # 5.6: "수주에는 수량 규칙, 확정 수량, 배분 기록이 없다".
    load_master(world(), INITIAL)
    order = read_given(extraction(doc_type=DocType.PURCHASE_ORDER), shade=1)
    before = (counts(), fresh(order).row_version)
    with pytest.raises(WriteRefused, match="outbound"):
        write_confirmed_qty(order.pk, "p1-1", 5, extraction_version=1, actor=ACTOR)
    assert (counts(), fresh(order).row_version) == before


def test_a_doc_type_choice_decides_the_route_for_a_confirmed_quantity(doc: Document) -> None:
    # Inbound by its extraction: the quantity is written.
    write_confirmed_qty(doc.pk, "p1-1", 50, extraction_version=1, actor=ACTOR)
    # A valid doc_type choice makes the route outbound (K20): refused now.
    write_choice(
        doc.pk, ChoiceKind.DOC_TYPE, "doc", "purchase_order", extraction_version=1, actor=ACTOR
    )
    before = (counts(), fresh(doc).row_version)
    with pytest.raises(WriteRefused, match="outbound"):
        write_confirmed_qty(doc.pk, "p1-1", 40, extraction_version=1, actor=ACTOR)
    assert (counts(), fresh(doc).row_version) == before
    # The quantity written while inbound stays as a row; the outbound reconciliation does not
    # use it (tests/test_ledger.py::test_k55_a_note_made_an_order_after_choices_and_a_quantity).
    assert [(c.line_id, c.qty) for c in current_inputs(fresh(doc)).confirmed] == [("p1-1", "50")]
    # An invalid doc_type choice (other) leaves the extraction's kind: inbound again.
    write_choice(doc.pk, ChoiceKind.DOC_TYPE, "doc", "other", extraction_version=1, actor=ACTOR)
    write_confirmed_qty(doc.pk, "p1-1", 40, extraction_version=1, actor=ACTOR)


Write = Callable[[int], int]

REFUSED: dict[str, Write] = {
    "choice of a line the extraction lacks": lambda pk: write_choice(
        pk, ChoiceKind.ITEM, "p1-3", "EX-100", extraction_version=1, actor=ACTOR
    ),
    "choice of a line on another page": lambda pk: write_choice(
        pk, ChoiceKind.UNIT, "p2-1", "EA", extraction_version=1, actor=ACTOR
    ),
    "po choice not targeting doc": lambda pk: write_choice(
        pk, ChoiceKind.PO, "p1-1", "PO-1001", extraction_version=1, actor=ACTOR
    ),
    "doc_type choice not targeting doc": lambda pk: write_choice(
        pk, ChoiceKind.DOC_TYPE, "p1-1", "delivery_note", extraction_version=1, actor=ACTOR
    ),
    "item choice targeting doc": lambda pk: write_choice(
        pk, ChoiceKind.ITEM, "doc", "EX-100", extraction_version=1, actor=ACTOR
    ),
    "po_line value without a line number": lambda pk: write_choice(
        pk, ChoiceKind.PO_LINE, "p1-1", "not a reference", extraction_version=1, actor=ACTOR
    ),
    "po_line value with line number 0": lambda pk: write_choice(
        pk, ChoiceKind.PO_LINE, "p1-1", "PO-1001#0", extraction_version=1, actor=ACTOR
    ),
    "po_line value with a space in the order number": lambda pk: write_choice(
        pk, ChoiceKind.PO_LINE, "p1-1", "PO 1001#1", extraction_version=1, actor=ACTOR
    ),
    "po_line value with a final newline": lambda pk: write_choice(
        pk, ChoiceKind.PO_LINE, "p1-1", "PO-1001#1\n", extraction_version=1, actor=ACTOR
    ),
    "version 0": lambda pk: write_field_edit(
        pk, "header.po_number", "PO-1", extraction_version=0, actor=ACTOR
    ),
    "a version that does not exist yet": lambda pk: write_choice(
        pk, ChoiceKind.PO, "doc", "PO-1", extraction_version=2, actor=ACTOR
    ),
    "po_line choice with a malformed target": lambda pk: write_choice(
        pk, ChoiceKind.PO_LINE, "line:p1-1", "PO-1001#1", extraction_version=1, actor=ACTOR
    ),
    "confirmed quantity of a line the extraction lacks": lambda pk: write_confirmed_qty(
        pk, "p1-9", 3, extraction_version=1, actor=ACTOR
    ),
    "negative confirmed quantity": lambda pk: write_confirmed_qty(
        pk, "p1-1", -1, extraction_version=1, actor=ACTOR
    ),
    "edit of a field that does not exist": lambda pk: write_field_edit(
        pk, "header.qty", "1", extraction_version=1, actor=ACTOR
    ),
    "edit of a line the extraction lacks": lambda pk: write_field_edit(
        pk, "line:p1-3.qty", "1", extraction_version=1, actor=ACTOR
    ),
    "edit path with a final newline": lambda pk: write_field_edit(
        pk, "header.po_number\n", "PO-1", extraction_version=1, actor=ACTOR
    ),
    "edit path of another form": lambda pk: write_field_edit(
        pk, "lines.p1-1.qty", "1", extraction_version=1, actor=ACTOR
    ),
    "edit with a lone surrogate": lambda pk: write_field_edit(
        pk, "header.po_number", "PO-\ud800", extraction_version=1, actor=ACTOR
    ),
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_refused_writes_change_nothing(doc: Document, name: str) -> None:
    before = (counts(), fresh(doc).row_version)
    with pytest.raises(WriteRefused):
        REFUSED[name](doc.pk)
    assert (counts(), fresh(doc).row_version) == before


@pytest.mark.parametrize("qty", [True, False, 1.0, "3"])
def test_confirmed_quantity_must_be_an_int(doc: Document, qty: object) -> None:
    before = counts()
    untyped: Callable[..., int] = write_confirmed_qty  # a caller outside the type checker
    with pytest.raises(WriteRefused):
        untyped(doc.pk, "p1-1", qty, extraction_version=1, actor=ACTOR)
    assert counts() == before


@pytest.mark.parametrize(
    "status",
    [
        DocStatus.QUEUED,
        DocStatus.READING,
        DocStatus.READ_FAILED,
        DocStatus.APPROVED,
        DocStatus.HELD,
    ],
)
def test_only_review_and_not_target_documents_take_writes(doc: Document, status: DocStatus) -> None:
    Document.objects.filter(pk=doc.pk).update(status=status.value)
    before = (counts(), fresh(doc).row_version)
    writes: list[Write] = [
        lambda pk: write_field_edit(
            pk, "header.po_number", "PO-1", extraction_version=1, actor=ACTOR
        ),
        lambda pk: write_choice(
            pk,
            ChoiceKind.PO,
            "doc",
            "PO-1",
            extraction_version=1,
            actor=ACTOR,
        ),
        lambda pk: write_confirmed_qty(pk, "p1-1", 3, extraction_version=1, actor=ACTOR),
    ]
    for write in writes:
        with pytest.raises(WriteRefused, match=status.value):
            write(doc.pk)
    assert (counts(), fresh(doc).row_version) == before


SCREEN_WRITES: Final[list[Callable[[int, int], int]]] = [
    lambda pk, seen: write_field_edit(
        pk, "line:p1-1.unit", "BOX", extraction_version=1, actor=ACTOR, row_version=seen
    ),
    lambda pk, seen: write_choice(
        pk, ChoiceKind.UNIT, "p1-1", "BOX", extraction_version=1, actor=ACTOR, row_version=seen
    ),
    lambda pk, seen: write_confirmed_qty(
        pk, "p1-1", 9, extraction_version=1, actor=ACTOR, row_version=seen
    ),
]


@pytest.mark.parametrize("write", SCREEN_WRITES, ids=["edit", "choice", "quantity"])
def test_a_value_written_on_an_older_row_version_is_a_conflict(
    doc: Document, write: Callable[[int, int], int]
) -> None:
    seen = fresh(doc).row_version
    write_field_edit(doc.pk, "line:p1-1.note", "x", extraction_version=1, actor=ACTOR)
    before = (counts(), fresh(doc).row_version)
    assert before[1] == seen + 1
    for other in (seen, seen + 2, 10**5000):
        with pytest.raises(WriteConflict, match="was changed"):
            write(doc.pk, other)
    with pytest.raises(WriteRefused, match="an integer"):
        write(doc.pk, True)
    assert (counts(), fresh(doc).row_version) == before
    assert write(doc.pk, seen + 1) == seen + 2
    assert sum(counts()) == sum(before[0]) + 1


def test_a_not_target_document_takes_a_doc_type_choice(app_db: Path) -> None:
    load_master(world(), INITIAL)
    other = read_given(other_doc())
    assert DocStatus(other.status) is DocStatus.NOT_TARGET
    write_choice(
        other.pk,
        ChoiceKind.DOC_TYPE,
        "doc",
        "delivery_note",
        extraction_version=1,
        actor=ACTOR,
    )
    # K28: the route follows the choice; the status stays not_target.
    assert DocStatus(fresh(other).status) is DocStatus.NOT_TARGET
    result = reconcile_document(other.pk)
    assert result is not None
    assert result.route.value == "inbound"


def test_a_document_without_a_read_is_refused_for_its_status(app_db: Path) -> None:
    # The status is checked before the version: a document whose read failed (no
    # extraction, latest version 0) is refused because it is read_failed.
    load_master(world(), INITIAL)
    failed = upload([UploadFile("p1.png", page(7))], actor=ACTOR)
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(FakeOutcome.TIMEOUT), FAKE)
    assert latest_version(fresh(failed)) == 0
    for seen in (0, 1):
        with pytest.raises(WriteRefused, match="read_failed"):
            write_choice(
                failed.pk, ChoiceKind.PO, "doc", "PO-1", extraction_version=seen, actor=ACTOR
            )
    assert counts() == (0, 0, 0)


@pytest.mark.parametrize(
    "seen", [10**5000, -(10**5000), 2**64], ids=["10 to the 5000", "minus that", "2 to the 64"]
)
def test_a_version_of_any_size_is_refused_without_writing_it_out(doc: Document, seen: int) -> None:
    # Python refuses to turn an integer of more than 4,300 digits into text; the refusal
    # must not try.
    before = (counts(), fresh(doc).row_version)
    with pytest.raises(WriteRefused) as refused:
        write_field_edit(doc.pk, "header.po_number", "PO-1", extraction_version=seen, actor=ACTOR)
    assert len(str(refused.value)) < 200
    assert (counts(), fresh(doc).row_version) == before


def test_a_missing_document_is_refused(app_db: Path) -> None:
    with pytest.raises(WriteRefused, match="no document"):
        write_choice(12345, ChoiceKind.PO, "doc", "PO-1", extraction_version=1, actor=ACTOR)


def test_rule_outcomes_are_written(doc: Document) -> None:
    # 5.6: invalid choices are listed, not refused; 5.4 and K43: a blank or malformed
    # edit is "꼴이 맞지 않음".
    write_choice(doc.pk, ChoiceKind.PO, "doc", "PO-404", extraction_version=1, actor=ACTOR)
    write_choice(doc.pk, ChoiceKind.UNIT, "p1-1", "GALLON", extraction_version=1, actor=ACTOR)
    # The form <po number>#<line_no>, a line of no order: written, and invalid (5.6).
    write_choice(doc.pk, ChoiceKind.PO_LINE, "p1-1", "PO-404#1", extraction_version=1, actor=ACTOR)
    write_choice(doc.pk, ChoiceKind.DOC_TYPE, "doc", "other", extraction_version=1, actor=ACTOR)
    write_field_edit(doc.pk, "line:p1-1.unit_price", " ", extraction_version=1, actor=ACTOR)
    write_field_edit(doc.pk, "header.issue_date", "2026-13-01", extraction_version=1, actor=ACTOR)
    assert counts() == (2, 4, 0)
    result = reconcile_document(doc.pk)
    assert result is not None
    invalid = [(c.kind.value, c.target, c.value) for c in result.invalid_choices]
    assert invalid == [
        ("po", "doc", "PO-404"),
        ("po_line", "p1-1", "PO-404#1"),
        ("unit", "p1-1", "GALLON"),
        ("doc_type", "doc", "other"),
    ]


@pytest.mark.parametrize(
    ("text", "value"),
    [("0", 0), ("40", 40), ("007", 7), ("9" * 5000, 10**5000 - 1)],
    ids=["zero", "forty", "leading zeros", "5000 digits"],
)
def test_qty_from_text(text: str, value: int) -> None:
    assert qty_from_text(text) == value


@pytest.mark.parametrize(
    "text", ["", " 4", "4 ", "-1", "+1", "1.5", "1,200", "１２", "٣", "1e3", "4\n"]
)
def test_qty_from_text_refuses(text: str) -> None:
    with pytest.raises(WriteRefused):
        qty_from_text(text)
