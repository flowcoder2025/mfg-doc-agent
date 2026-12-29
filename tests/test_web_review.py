"""The inbox and the review screen (``docs/WEB.md``): what they show, what their forms write,
and what a refused request answers. T-WEB 3 and 4, the screen side of T-APR 2, 4 and 13 and
of G6, on the world of ``tests.reconcile_builders`` (a note of EX-100 against PO-1001: 100 EA
at 1,000 won, over tolerance 10 %).
"""

import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import UploadedFile
from django.db import connections
from django.http import QueryDict
from django.test import Client, RequestFactory
from mdcontract.enums import CheckId, ChoiceKind, DocStatus, RuleId
from mdcontract.extraction import ExtractionResult
from mdcontract.reconcile_result import ReconcileResult

from mda import jobs, labels, reconcile, review_inputs, screens
from mda.digest import page_list_sha256
from mda.jobs import run_pending, upload, worker_lock
from mda.master import load_master
from mda.models import (
    Choice,
    ConfirmedQty,
    DecisionSnapshot,
    Document,
    Event,
    EventText,
    FieldEdit,
    Item,
    Job,
)
from mda.models import Page as Page_
from mda.normalize import FIELD_KINDS
from mda.pages import MAX_UPLOAD_BYTES, UploadFile
from mda.reconcile_inputs import MasterSnapshot
from mda.review_inputs import read_snapshot, review_view, sqlite_in_transaction
from mda.review_writes import write_choice, write_field_edit
from mda.run_case import GivenResult
from mda.screens import inbox_screen, review_screen
from mda.web import views
from tests.case_builders import FAKE, other_doc, read_given
from tests.case_builders import page as page_image
from tests.extraction_builders import absent, extraction, header, line, read, unreadable
from tests.ledger_builders import (
    REASON,
    allocated,
    approve_now,
    counts,
    fresh,
    hold_now,
    initial,
    note,
    read_note,
    state,
)
from tests.reconcile_builders import customer_order, outbound_world, priced_line, world
from tests.samples import A4, make_pdf, png
from tests.test_ledger import purchase_order
from tests.web_support import (
    REVIEWER,
    Page,
    failed_read,
    open_review,
    page_of,
    reviewer,
)

LINE: Final = "line-p1-1"


def post(
    client: Client, document: Document, action: str, fields: Mapping[str, str]
) -> tuple[int, Page | None]:
    """POST a review form; the status, and the page unless it was a redirect to the review."""
    response = client.post(f"/documents/{document.pk}/{action}/", dict(fields))
    if response.status_code == 302:
        assert response["Location"] == f"/documents/{document.pk}/"
        return 302, None
    return response.status_code, page_of(response.content)


def notice(page: Page | None) -> str:
    assert page is not None
    (found,) = page.find(role="alert")
    return " ".join(found.text.split())


def test_the_tax_check_says_the_won_fraction_is_dropped() -> None:
    assert labels.named(CheckId.C3).label == "세액 = 공급가액의 10%(원 미만 버림)"


def test_every_code_has_a_korean_name() -> None:
    for kind, names in labels.LABELS.items():
        assert set(names) == {member.value for member in kind}, kind
        assert all(names.values())
        for member in kind:
            assert labels.named(member).code == member.value
    assert set(labels.FIELD_LABELS) == set(FIELD_KINDS)


# --- the review screen ------------------------------------------------------------------------


def test_a_line_shows_the_values_the_order_and_the_rules(app_db: Path) -> None:
    load_master(world(), initial(received="10"))
    approve_now(read_note(note(30, "TS-R0")))
    document = read_note(note(60, "TS-R1"))
    client = reviewer()
    page = open_review(client, document.pk)
    qty = {"data_path": "line:p1-1.qty"}
    assert page.cell("model", **qty) == "60"
    assert page.cell("evidence", **qty) == "60 1쪽"
    assert page.cell("edit", **qty) == ""
    # Against PO-1001#1: 100 ordered, 10 received at first, 30 approved: 60 remain.
    shown = {
        name: page.cell(name, id=LINE)
        for name in ("po-line", "ordered", "received", "unit-price", "allocated", "remaining")
    }
    assert shown == {
        "po-line": "PO-1001#1",
        "ordered": "100 EA",
        "received": "10 EA",
        "unit-price": "1000원 / EA",
        "allocated": "30 EA",
        "remaining": "60 EA",
    }
    assert page.cell("over", id=LINE) == "0 EA"
    assert page.cell("confirmed", id=LINE) == "60 EA"
    assert page.cell("result", data_rule="R8") == "일치 (MATCH)"
    assert page.cell("result", data_rule="C1") == "통과 (pass)"
    assert page.cell("summary") == "어긋난 곳 없음 (clean)"
    text = " ".join(page.html.split())
    assert "명세서는 보낸 쪽의 주장이고, 확정 수량은 사람이 문서를 보고 확정한 수량입니다" in text
    assert "실제 입고" not in text
    assert "모델이 적은 근거" in text
    assert "처리를 여기서 멈춘다는 뜻" in text
    assert "보류를 푸는 길은 없습니다" in text

    # A correction: the model's value and the person's are both there, and the checks ran again.
    form = page.form("/edit/", path="line:p1-1.qty")
    assert form["value"] == "60"
    assert post(client, document, "edit", form | {"value": "50"})[0] == 302
    page = open_review(client, document.pk)
    assert (page.cell("model", **qty), page.cell("edit", **qty)) == ("60", "50 사람이 고침")
    assert page.cell("value", **qty) == "50"
    assert page.cell("result", data_rule="C1") == "실패 (fail)"
    assert page.cell("confirmed", id=LINE) == "50 EA"
    (edit,) = FieldEdit.objects.all()
    assert (edit.path, edit.value, edit.actor) == ("line:p1-1.qty", "50", REVIEWER)

    # A confirmed quantity of its own.
    form = page.form("/confirmed-qty/")
    assert post(client, document, "confirmed-qty", form | {"qty": "40"})[0] == 302
    page = open_review(client, document.pk)
    assert page.cell("confirmed", id=LINE) == "40 EA"
    (row,) = ConfirmedQty.objects.all()
    assert (row.line_id, row.qty, row.actor) == ("p1-1", "40", REVIEWER)


def test_r8_says_its_quantities_are_the_documents(app_db: Path) -> None:
    # 100 remain; the note says 60, but 0 is confirmed: approving takes nothing off, so
    # "40 left" must not read as what the approval leaves (K18).
    load_master(world(), initial())
    document = read_note(note(60, "TS-Q1"))
    client = reviewer()
    form = open_review(client, document.pk).form("/confirmed-qty/") | {"qty": "0"}
    assert post(client, document, "confirmed-qty", form)[0] == 302
    page = open_review(client, document.pk)
    (r8,) = page.find(data_rule="R8")
    text = " ".join(r8.text.split())
    assert "승인 뒤" not in text
    assert "명세서 수량 기준 남은 수량 100 EA" in text
    assert "명세서 수량 기준 남는 수량 40 EA" in text
    assert "명세서 수량 기준 초과분 0 EA" in text
    form = page.form("/approve/") | {"reason": REASON}
    assert post(client, document, "approve", form)[0] == 302
    assert open_review(client, document.pk).cell("now-remaining", id=LINE) == "100 EA"


def _qty_label(page: Page) -> str:
    (found,) = page.find("input", name="qty")
    assert found.parent is not None
    return " ".join(found.parent.text.split())


def test_k19_the_confirmed_quantity_is_in_the_unit_in_effect(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(5, "TS-U1"))
    client = reviewer()
    page = open_review(client, document.pk)
    assert _qty_label(page) == "EA 단위로"
    form = page.form("/choice/", kind="unit") | {"value": "BOX"}
    assert post(client, document, "choice", form)[0] == 302
    page = open_review(client, document.pk)
    assert _qty_label(page) == "BOX 단위로"
    assert page.cell("confirmed", id=LINE) == "5 BOX"  # the same number, read as boxes
    assert page.cell("confirmed-base", id=LINE) == "기본 단위로 60 EA"
    # A choice the item has no conversion for is not in effect: the document's unit is.
    write_choice(document.pk, ChoiceKind.UNIT, "p1-1", "KG", extraction_version=1, actor="tester")
    page = open_review(client, document.pk)
    assert page.find(data_invalid="unit")
    assert (_qty_label(page), page.cell("confirmed", id=LINE)) == ("EA 단위로", "5 EA")


def test_a_unit_that_is_not_settled_is_said_so(app_db: Path) -> None:
    load_master(world(), initial())
    result = extraction(
        header(doc_number=read("TS-U2"), po_number=read("PO-1001")), [line(unit=read("꾸러미"))]
    )
    client = reviewer()
    page = open_review(client, read_note(result).pk)
    assert _qty_label(page) == "단위가 정해지지 않음"
    assert page.cell("confirmed", id=LINE) == "60 (단위가 정해지지 않음)"
    assert "단위가 정해지지 않아" in page.cell("not-linked", id=LINE)


def test_k8_an_unlinked_line_shows_its_confirmed_quantity(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-K1", po_number="PO-NONE"))
    client = reviewer()
    page = open_review(client, document.pk)
    assert page.cell("confirmed", id=LINE) == "60 EA"  # the document's, corrected or not
    assert "이어지지 않아" in page.cell("not-linked", id=LINE)
    assert "쌓이지 않습니다" in page.cell("not-linked", id=LINE)
    form = page.form("/confirmed-qty/") | {"qty": "7"}
    assert post(client, document, "confirmed-qty", form)[0] == 302
    assert open_review(client, document.pk).cell("confirmed", id=LINE) == "7 EA"
    hold_now(document)
    page = open_review(client, document.pk)
    assert page.cell("confirmed", id=LINE) == "7 EA"
    assert page.has_cell("not-linked")
    masked = read_note(note(60, "TS-K2", po_number="PO-NONE", qty_field=unreadable()))
    page = open_review(client, masked.pk)
    assert page.cell("confirmed", id=LINE) == "비어 있음"


def test_a_box_order_line_shows_what_remains_in_the_base_unit(app_db: Path) -> None:
    # PO-2 is 10 BOX of EX-100, 12 EA each.
    load_master(world(), initial())
    document = read_note(note(24, "TS-X1", po_number="PO-2"))
    page = open_review(reviewer(), document.pk)
    names = ("ordered", "received", "unit-price", "allocated", "remaining", "over")
    assert [page.cell(name, id=LINE) for name in names] == [
        "10 BOX",
        "0 BOX",
        "12000원 / BOX",
        "0 EA",
        "120 EA",
        "0 EA",
    ]


def test_a_held_line_without_a_unit_has_no_recorded_remaining(app_db: Path) -> None:
    load_master(world(), initial())
    result = extraction(
        header(doc_number=read("TS-X2"), po_number=read("PO-1001")), [line(unit=read("꾸러미"))]
    )
    document = read_note(result)
    hold_now(document)
    assert open_review(reviewer(), document.pk).cell("remaining", id=LINE) == "기록 없음"


LINE_BREAKS: Final = ("첫 줄\n둘째 줄", "\n앞이 빈 줄", "끝이 빈 줄\n\n")


@pytest.mark.parametrize("text", LINE_BREAKS)
def test_a_value_of_several_lines_is_sent_back_as_it_was(app_db: Path, text: str) -> None:
    load_master(world(), initial())
    result = extraction(
        header(doc_number=read("TS-L1"), po_number=read("PO-1001")), [line(note=read(text))]
    )
    document = read_note(result)
    client = reviewer()
    page = open_review(client, document.pk)
    before = review_view(document.pk).reconcile
    form = page.form("/edit/", path="line:p1-1.note")
    assert post(client, document, "edit", form)[0] == 302
    assert FieldEdit.objects.get().value == text
    after = review_view(document.pk).reconcile
    assert before is not None
    assert after is not None
    assert after.summary == before.summary
    # Once more, from the corrected value.
    form = open_review(client, document.pk).form("/edit/", path="line:p1-1.note")
    assert post(client, document, "edit", form)[0] == 302
    assert set(FieldEdit.objects.values_list("value", flat=True)) == {text}


def _unit_line(unit: str, item: str, number: str) -> ExtractionResult:
    return extraction(
        header(doc_number=read(number), po_number=read("PO-1001")),
        [line(item_code=read(item), unit=read(unit))],
    )


def test_a_unit_without_a_conversion_is_not_called_unsettled(app_db: Path) -> None:
    # EX-200 has no BOX: the unit is known, only its conversion is missing.
    load_master(world(), initial(item="EX-200"))
    client = reviewer()
    no_conversion = read_note(_unit_line("BOX", "EX-200", "TS-N1"))
    unknown = read_note(_unit_line("꾸러미", "EX-200", "TS-N2"))
    page = open_review(client, no_conversion.pk)
    assert page.cell("confirmed", id=LINE) == "60 BOX"
    text = "이 품목에 BOX의 환산이 없어 이 수량은 {}."
    assert page.cell("not-linked", id=LINE) == text.format("아직 쌓이지 않습니다")
    page = open_review(client, unknown.pk)
    assert page.cell("not-linked", id=LINE).startswith("단위가 정해지지 않아")
    hold_now(no_conversion)
    hold_now(unknown)
    page = open_review(client, no_conversion.pk)
    assert page.cell("not-linked", id=LINE) == text.format("쌓이지 않았습니다")
    page = open_review(client, unknown.pk)
    assert page.cell("not-linked", id=LINE).startswith("단위가 정해지지 않아")


def _two_with_number(number: str) -> tuple[Document, Document]:
    """Two notes alike in partner, date, total and this document number: R10 suspects the
    second to be a duplicate."""
    first, second = (
        read_given(
            extraction(header(doc_number=read(number), po_number=read("PO-1001"))), shade=shade
        )
        for shade in (9600, 9601)
    )
    return first, second


def _r10_and_state(document: Document) -> tuple[str, str]:
    result = review_view(document.pk).reconcile
    assert result is not None
    (r10,) = [rule for rule in result.header_rules if rule.rule is RuleId.R10]
    return r10.result.value, result.summary.state.value


@pytest.mark.parametrize("number", ["A\r\nB", "A\rB", "A\r\n\rB\nC"])
def test_an_unchanged_value_stays_the_same_to_the_letter(app_db: Path, number: str) -> None:
    """A browser sends the line breaks back as its own. Stored like that, the number would no
    longer be the earlier document's, and the suspected duplicate would be gone."""
    load_master(world(), initial())
    _, second = _two_with_number(number)
    client = reviewer()
    path = "header.doc_number"
    assert _r10_and_state(second) == ("HUMAN", "needs_review")
    form = open_review(client, second.pk).form("/edit/", path=path)
    assert post(client, second, "edit", form)[0] == 302
    assert FieldEdit.objects.get().value == number
    assert _r10_and_state(second) == ("HUMAN", "needs_review")
    # A real correction is stored as sent, its line breaks as line feeds.
    form = open_review(client, second.pk).form("/edit/", path=path)
    assert post(client, second, "edit", form | {"value": "A\r\nX"})[0] == 302
    assert FieldEdit.objects.latest("id").value == "A\nX"
    assert _r10_and_state(second)[0] == "MATCH"


def test_an_unchanged_correction_stays_the_same_to_the_letter(app_db: Path) -> None:
    # The text in use is the last correction, not the model's value.
    load_master(world(), initial())
    first, second = _two_with_number("A\nB")
    path = "header.doc_number"
    for document in (first, second):
        write_field_edit(document.pk, path, "C\r\nD", extraction_version=1, actor="tester")
    assert _r10_and_state(second)[0] == "HUMAN"
    client = reviewer()
    form = open_review(client, second.pk).form("/edit/", path=path)
    assert post(client, second, "edit", form)[0] == 302
    assert FieldEdit.objects.latest("id").value == "C\r\nD"
    assert _r10_and_state(second)[0] == "HUMAN"
    # The model's value, typed in again, is a change.
    form = open_review(client, second.pk).form("/edit/", path=path)
    assert post(client, second, "edit", form | {"value": "A\r\nB"})[0] == 302
    assert FieldEdit.objects.latest("id").value == "A\nB"


def test_an_edit_outside_the_screen_is_stored_as_given(app_db: Path) -> None:
    # The default, which ``run-case``'s edit step uses: no comparison with the text in use.
    load_master(world(), initial())
    _, second = _two_with_number("A\r\nB")
    path = "header.doc_number"
    write_field_edit(second.pk, path, "A\nB", extraction_version=1, actor="tester")
    assert FieldEdit.objects.get().value == "A\nB"
    assert _r10_and_state(second)[0] == "MATCH"
    write_field_edit(second.pk, path, "A\r\nB", extraction_version=1, actor="tester")
    assert FieldEdit.objects.latest("id").value == "A\r\nB"


@pytest.mark.parametrize("text", LINE_BREAKS)
def test_a_reason_of_several_lines_comes_back_as_it_was(app_db: Path, text: str) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-L2"))
    client = reviewer()
    stale = {"row_version": "99", "reason": text}
    _, page = post(client, document, "hold", stale)
    assert page is not None
    assert post(client, document, "hold", page.form("/hold/"))[0] == 302
    assert EventText.objects.get().text == text


def test_the_forms_send_what_the_screen_showed(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-F1"))
    page = open_review(reviewer(), document.pk)
    view = review_view(document.pk)
    assert view.digest is not None
    approving, holding = page.form("/approve/"), page.form("/hold/")
    assert (approving["row_version"], approving["digest"]) == (str(view.row_version), view.digest)
    assert holding["row_version"] == str(view.row_version)
    assert "digest" not in holding
    writing = [f for f in page.forms() if f.action.endswith(("/edit/", "/choice/", "-qty/"))]
    assert len(writing) == 12 + 8 + 1 + 3 + 1  # fields, po, item and po_line and unit, qty
    assert {f.fields["extraction_version"] for f in writing} == {"1"}
    assert {f.fields["row_version"] for f in writing} == {str(view.row_version)}
    # The actor is in no form, and one that is sent is not used.
    assert not [f for f in page.forms() if "actor" in f.fields]
    client = reviewer()
    assert post(client, document, "approve", approving | {"actor": "someone"})[0] == 302
    assert Event.objects.order_by("-id").values_list("actor", flat=True)[0] == REVIEWER


@pytest.mark.parametrize("at", ["review_view", "doc_inputs", "allocated_sums"])
def test_a_screen_is_of_one_point_in_time(
    app_db: Path, monkeypatch: pytest.MonkeyPatch, at: str
) -> None:
    """Another connection corrects this document and approves another one of the same order
    line while the screen is being read: the values, the remaining quantity, the
    ``row_version`` and the digest are all of before."""
    load_master(world(), initial())
    other = read_note(note(40, "TS-T0"))
    document = read_note(note(60, "TS-T1"))
    before = review_screen(document.pk)

    def write() -> None:
        try:
            write_field_edit(
                document.pk, "line:p1-1.note", "나중", extraction_version=1, actor="other"
            )
            approve_now(other)
        finally:
            connections.close_all()

    fired: list[bool] = []

    def around[**P, T](real: Callable[P, T]) -> Callable[P, T]:
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
            found = real(*args, **kwargs)
            if not fired:
                fired.append(True)
                worker = threading.Thread(target=write)
                worker.start()
                worker.join()
            return found

        return wrapped

    monkeypatch.setattr(screens, at, around(getattr(screens, at)))
    during = review_screen(document.pk)
    monkeypatch.undo()
    assert fired
    assert during == before
    after = review_screen(document.pk)
    assert after.row_version == before.row_version + 1
    assert after.digest != before.digest
    assert not sqlite_in_transaction()


def _in_another_connection(write: Callable[[], object]) -> None:
    def run() -> None:
        try:
            write()
        finally:
            connections.close_all()

    worker = threading.Thread(target=run)
    worker.start()
    worker.join()


@pytest.mark.parametrize("case", ["pages", "failure", "decision"])
def test_pages_failure_and_decision_are_of_the_same_point(
    app_db: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """The write comes right after the first read (``review_view``)."""
    load_master(world(), initial())
    document = failed_read(9400) if case == "failure" else read_note(note(60, "TS-P1"))

    def write() -> None:
        if case == "pages":
            Page_.objects.create(document=document, no=2, image_path="pages/x", sha256="0" * 64)
        elif case == "failure":
            Job.objects.filter(document=document).update(failure_detail="나중")
        else:
            hold_now(document)

    before = review_screen(document.pk)
    real = review_view
    fired: list[bool] = []

    def after_view(document_id: int) -> review_inputs.ReviewView:
        found = real(document_id)
        _in_another_connection(write)
        fired.append(True)
        return found

    monkeypatch.setattr(screens, "review_view", after_view)
    during = review_screen(document.pk)
    monkeypatch.undo()
    assert fired
    assert during == before
    assert review_screen(document.pk) != before


def test_the_inbox_is_of_one_point_in_time(app_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    load_master(world(), initial())
    first = read_note(note(60, "TS-P2"))
    read_note(note(60, "TS-P3"))
    before = inbox_screen()
    fired: list[bool] = []

    def write() -> None:
        write_field_edit(first.pk, "line:p1-1.qty", "50", extraction_version=1, actor="other")
        upload([UploadFile("a.png", png(shade=9401))], actor="tester")

    real = review_inputs.reconcile_document

    def after_one(document_id: int, master: MasterSnapshot | None = None) -> ReconcileResult | None:
        found = real(document_id, master)
        if not fired:  # the newest document; ``first`` is still to come
            fired.append(True)
            _in_another_connection(write)
        return found

    monkeypatch.setattr(screens, "reconcile_document", after_one)
    during = inbox_screen()
    monkeypatch.undo()
    assert fired
    assert during == before
    after = inbox_screen()
    assert after.total == before.total + 1
    issues = {row.document_id: row.issues for row in after.rows}
    assert before.rows[-1].issues == 0
    assert issues[first.pk] != 0  # 50 x 1,000 is not 60,000: read after the write


# --- choices ----------------------------------------------------------------------------------


def test_choices_offer_the_candidates_first(app_db: Path) -> None:
    # An unknown order number and an unknown item code whose name and spec are EX-100's.
    load_master(world(), initial())
    result = note(60, "TS-C1", po_number="PO-NONE", item="XX-1")
    document = read_note(result)
    client = reviewer()
    page = open_review(client, document.pk)
    assert page.cell("result", data_rule="R3") == "사람이 판단 (HUMAN)"
    screen = review_view(document.pk).reconcile
    assert screen is not None
    items = page.options(kind="item", target="p1-1")
    assert items == [("후보", ["EX-100"]), ("그 밖의 품목", ["EX-200", "EX-300"])]
    # R5 is open, so R3 has no candidate; every order of the master data can be chosen.
    assert page.options(kind="po", target="doc") == [
        ("그 밖의 발주", ["PO-1", "PO-1001", "PO-2", "PO-3", "PO-4"])
    ]
    assert not [f for f in page.forms() if f.fields.get("kind") == "po_line"]
    assert page.cell("confirmed", id=LINE) == "60 EA"
    assert page.has_cell("not-linked")
    assert page.has_cell("summary")
    assert not [f for f in page.forms() if f.action.endswith("/approve/")]  # blocked

    form = page.form("/choice/", kind="item")
    assert post(client, document, "choice", form | {"value": "EX-100"})[0] == 302
    page = open_review(client, document.pk)
    # Now R3's candidates come first, in the rule's order (by order date).
    orders = page.options(kind="po", target="doc")
    assert orders[0] == ("후보", ["PO-1", "PO-2", "PO-3", "PO-1001"])
    assert orders[1] == ("그 밖의 발주", ["PO-4"])

    form = page.form("/choice/", kind="po")
    assert post(client, document, "choice", form | {"value": "PO-3"})[0] == 302
    page = open_review(client, document.pk)
    assert page.options(kind="po_line") == [("이 발주의 줄", ["PO-3#1", "PO-3#2"])]
    assert page.options(kind="unit") == [("이 품목의 단위", ["EA", "BOX"])]
    form = page.form("/choice/", kind="po_line")
    assert post(client, document, "choice", form | {"value": "PO-3#2"})[0] == 302
    page = open_review(client, document.pk)
    assert page.cell("po-line", id=LINE) == "PO-3#2"
    assert page.find(data_invalid="po_line") == []

    # Another order: the line choice is no longer valid, and is listed as such.
    form = page.form("/choice/", kind="po")
    assert form["value"] == "PO-3"
    assert post(client, document, "choice", form | {"value": "PO-1"})[0] == 302
    page = open_review(client, document.pk)
    (invalid,) = page.find(data_invalid="po_line")
    assert "무효가 된 선택" in invalid.text
    assert "PO-3#2" in invalid.text
    kinds = list(Choice.objects.order_by("id").values_list("kind", "target", "value", "actor"))
    assert kinds == [
        ("item", "p1-1", "EX-100", REVIEWER),
        ("po", "doc", "PO-3", REVIEWER),
        ("po_line", "p1-1", "PO-3#2", REVIEWER),
        ("po", "doc", "PO-1", REVIEWER),
    ]


# --- T-WEB 3 and G6: text from the document is text -------------------------------------------

HOSTILE: Final = (
    "<script>alert(1)</script>",
    '"><img src=x onerror=alert(1)>',
    "' onmouseover='alert(1)",
    "</td></tr></table><b>굵게</b>",
    "</textarea></option></select><i>x</i>",
    "{{ user }}{% csrf_token %}",
    "&lt;b&gt;&amp;",
    '=HYPERLINK("http://example.test","x")',
    "+1",
    "-1+2",
    "@SUM(A1)",
)


@pytest.mark.parametrize("text", HOSTILE)
def test_tweb3_document_text_is_shown_as_text(app_db: Path, text: str) -> None:
    load_master(world(), initial())
    client = reviewer()
    plain = read_note(_with_text("평범한 글", "TS-E0"))
    document = read_note(_with_text(text, "TS-E1"))
    for found in (plain, document):
        value = "평범한 글" if found is plain else text
        Document.objects.filter(pk=found.pk).update(original_name=value)
        edit = open_review(client, found.pk).form("/edit/", path="header.delivery_place")
        edit |= {"value": value}
        assert post(client, found, "edit", edit)[0] == 302

    def shapes(page: Page) -> list[tuple[str, tuple[str, ...]]]:
        return [(e.tag, tuple(e.attrs)) for e in page.elements]

    def check(page: Page, like: Page) -> None:
        # The same elements with the same attribute names as with harmless text.
        assert shapes(page) == shapes(like)
        for name in ("item_name", "spec", "note"):
            row = {"data_path": f"line:p1-1.{name}"}
            assert page.cell("model", **row) == " ".join(text.split())
            assert page.cell("evidence", **row).startswith(" ".join(text.split()))
        assert page.cell("edit", data_path="header.delivery_place").startswith(text)
        assert text in page.find("h1")[0].text

    page = open_review(client, document.pk)
    check(page, open_review(client, plain.pk))
    assert page.form("/edit/", path="line:p1-1.item_name")["value"] == text
    # The reason a person was writing, back in its form after a conflict.
    stale = {"row_version": "99", "digest": "0" * 64}
    _, page_409 = post(client, document, "approve", stale | {"reason": text})
    _, like_409 = post(client, plain, "approve", stale | {"reason": "평범한 글"})
    assert page_409 is not None
    assert like_409 is not None
    check(page_409, like_409)
    assert page_409.form("/approve/")["reason"] == text
    # Held with that reason, then the inbox.
    for found, reason in ((document, text), (plain, "평범한 글")):
        form = open_review(client, found.pk).form("/hold/") | {"reason": reason}
        assert post(client, found, "hold", form)[0] == 302
    page = open_review(client, document.pk)
    check(page, open_review(client, plain.pk))
    assert page.cell("reason") == " ".join(text.split())
    inbox = page_of(client.get("/").content)
    names = [e.text for e in inbox.find("a") if e.attrs["href"].startswith("/documents/")]
    assert names == [text, "평범한 글"]
    rows = [e for e in inbox.elements if "data-document" in e.attrs]
    assert len(rows) == 2


def _with_text(text: str, number: str) -> ExtractionResult:
    return extraction(
        header(doc_number=read(number), po_number=read("PO-1001")),
        [line(item_name=read(text), spec=read(text), note=read(text))],
    )


def test_an_uploaded_name_and_a_refusal_are_text(app_db: Path) -> None:
    load_master(world(), initial())
    client = reviewer()
    name = '"><b onclick=x>.png'
    file = _file(name, b"not an image")
    response = client.post("/upload/", {"files": file})
    page = page_of(response.content)
    assert response.status_code == 400
    assert name in notice(page)
    assert page.find("b") == []


# --- T-WEB 4 and G4 one after the other -------------------------------------------------------


def test_tweb4_an_approval_from_an_old_screen(app_db: Path) -> None:
    # Two notes of 40 on a line with 60 remaining, both opened; one approved; then the
    # other from its old screen (G4, T-FAULT 1), even with a reason.
    load_master(world(), initial(received="40"))
    first, second = read_note(note(40, "TS-O1")), read_note(note(40, "TS-O2"))
    client = reviewer()
    old = open_review(client, second.pk)
    form = open_review(client, first.pk).form("/approve/")
    assert post(client, first, "approve", form)[0] == 302
    assert old.cell("remaining", id=LINE) == "60 EA"
    before = state(second)
    sent = old.form("/approve/") | {"reason": "적던 사유"}
    status, page = post(client, second, "approve", sent)
    assert status == 409
    assert page is not None
    assert "아무것도 저장하지 않았습니다" in notice(page)
    assert state(second) == before
    assert allocated() == 40
    # The screen is the new reconciliation: 20 remain, over by 20, and a reason is needed.
    assert page.cell("remaining", id=LINE) == "20 EA"
    assert page.cell("result", data_rule="R8") == "불일치 (MISMATCH)"
    again = page.form("/approve/")
    assert again["digest"] != sent["digest"]
    assert again["digest"] == review_view(second.pk).digest
    assert again["reason"] == "적던 사유"
    assert post(client, second, "approve", again)[0] == 302
    assert allocated() == 80


def test_an_old_row_version_conflicts(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-O3"))
    client = reviewer()
    old = open_review(client, document.pk)
    form = old.form("/edit/", path="line:p1-1.note") | {"value": "메모"}
    assert post(client, document, "edit", form)[0] == 302
    before = state(document)
    for action in ("approve", "hold"):
        status, page = post(client, document, action, old.form(f"/{action}/") | {"reason": "사유"})
        assert status == 409
        assert page is not None
        assert "이 문서가 바뀌었습니다" in notice(page)
        assert page.form(f"/{action}/")["reason"] == "사유"
        assert page.form(f"/{action}/")["row_version"] == str(before[2])
    assert state(document) == before


def _box(page: Page) -> tuple[str, dict[str, str]]:
    return "choice", page.form("/choice/", kind="unit") | {"value": "BOX"}


def _unit_edit(page: Page) -> tuple[str, dict[str, str]]:
    return "edit", page.form("/edit/", path="line:p1-1.unit") | {"value": "BOX"}


def _nine(page: Page) -> tuple[str, dict[str, str]]:
    return "confirmed-qty", page.form("/confirmed-qty/") | {"qty": "9"}


@pytest.mark.parametrize(
    ("first", "second"),
    [(_box, _nine), (_unit_edit, _nine), (_nine, _box), (_nine, _unit_edit)],
    ids=["unit-then-qty", "unit-edit-then-qty", "qty-then-unit", "qty-then-unit-edit"],
)
def test_a_value_from_an_old_screen_is_not_written(
    app_db: Path,
    first: Callable[[Page], tuple[str, dict[str, str]]],
    second: Callable[[Page], tuple[str, dict[str, str]]],
) -> None:
    """Two screens of one document, both showing EA. After a write from the one, a write from
    the other would make "9" typed as EA mean 9 BOX."""
    load_master(world(), initial())
    document = read_note(note(5, "TS-O4"))
    client = reviewer()
    one, other = open_review(client, document.pk), open_review(client, document.pk)
    assert _qty_label(one) == _qty_label(other) == "EA 단위로"
    assert post(client, document, *first(one))[0] == 302
    before = state(document)
    status, page = post(client, document, *second(other))
    assert status == 409
    assert page is not None
    assert "이 문서가 바뀌었습니다" in notice(page)
    assert "아무것도 저장하지 않았습니다" in notice(page)
    assert state(document) == before
    # The answer is the screen as it is now: written on it, the same value goes through.
    now = open_review(client, document.pk)
    assert _qty_label(page) == _qty_label(now)
    assert page.cell("confirmed", id=LINE) == now.cell("confirmed", id=LINE)
    assert _qty_label(page) == ("EA 단위로" if first is _nine else "BOX 단위로")
    assert post(client, document, *second(page))[0] == 302
    assert open_review(client, document.pk).cell("confirmed", id=LINE) == "9 BOX"


def test_k54_an_approval_from_a_screen_older_than_the_copys(app_db: Path) -> None:
    # The same file twice, both screens opened; the later one approved with a reason.
    load_master(world(), initial())
    data, result = page_image(9700), note(40, "TS-O5")
    first, copy = read_given(result, [data]), read_given(result, [data])
    client = reviewer()
    old = open_review(client, first.pk)
    assert old.cell("result", data_rule="R10") == "일치 (MATCH)"
    form = open_review(client, copy.pk).form("/approve/") | {"reason": REASON}
    assert post(client, copy, "approve", form)[0] == 302
    decided = open_review(client, copy.pk)
    before = state(first)
    status, page = post(client, first, "approve", old.form("/approve/"))
    assert status == 409
    assert page is not None
    assert "그 사이 승인된 같은 파일" in notice(page)
    assert state(first) == before
    assert page.cell("result", data_rule="R10") == "불일치 (MISMATCH)"
    assert page.cell("summary") == "사유를 적어야 승인됨 (needs_review)"
    form = page.form("/approve/")
    status, refused = post(client, first, "approve", form)
    assert status == 400
    assert "사유를 적어야" in notice(refused)
    assert state(first) == before
    # The approved copy's own screen: its decision is what it was, nothing to write.
    after = open_review(client, copy.pk)
    assert [(e.tag, e.text) for e in after.elements] == [(e.tag, e.text) for e in decided.elements]
    assert post(client, first, "approve", form | {"reason": REASON})[0] == 302
    after = open_review(client, copy.pk)
    for name in ("status", "summary", "reason", "decided-at"):
        assert after.cell(name) == decided.cell(name)
    for rule in ("R8", "R10"):
        assert after.cell("result", data_rule=rule) == decided.cell("result", data_rule=rule)


# --- decided documents (T-APR 2, 4 and 13) ----------------------------------------------------


def _writes(row_version: int, digest: str) -> dict[str, dict[str, str]]:
    seen = {"extraction_version": "1", "row_version": str(row_version)}
    return {
        "edit": seen | {"path": "line:p1-1.qty", "value": "1"},
        "choice": seen | {"kind": "po", "target": "doc", "value": "PO-1"},
        "confirmed-qty": seen | {"line_id": "p1-1", "qty": "1"},
        "reread": {"doc_type": "delivery_note"},
        "approve": {"row_version": str(row_version), "digest": digest, "reason": "다시"},
        "hold": {"row_version": str(row_version), "reason": "다시"},
    }


@pytest.mark.parametrize("decided", ["approved", "held"])
def test_tapr2_a_decided_document_takes_no_write(app_db: Path, decided: str) -> None:
    load_master(world(), initial())
    document = read_note(note(120, "TS-D1"))
    client = reviewer()
    action = {"approved": "approve", "held": "hold"}[decided]
    form = open_review(client, document.pk).form(f"/{action}/") | {"reason": "첫째 줄\n둘째 줄"}
    assert post(client, document, action, form)[0] == 302
    before = state(document)
    page = open_review(client, document.pk)
    assert [f.action for f in page.forms()] == ["/logout/"]
    assert page.cell("status") == {"approved": "승인", "held": "보류"}[decided]
    assert page.cell("actor") == REVIEWER
    assert page.cell("reason") == "첫째 줄 둘째 줄"
    assert page.cell("decided-at").startswith("20")
    digest = review_view(document.pk).digest
    assert digest is not None
    expected = dict.fromkeys(("edit", "choice", "confirmed-qty", "reread"), 400)
    expected |= {"hold": 409, "approve": 200 if decided == "approved" else 400}
    for name, fields in _writes(before[2], digest).items():
        status, page_after = post(client, document, name, fields)
        assert status == expected[name], name
        assert page_after is not None
        assert notice(page_after)
        assert state(document) == before, name
    assert EventText.objects.count() == 1


def test_tapr4_an_excess_shows_over_and_no_negative(app_db: Path) -> None:
    load_master(world(), initial())
    big = read_note(note(120, "TS-4A"))
    client = reviewer()
    page = open_review(client, big.pk)
    status, refused = post(client, big, "approve", page.form("/approve/"))
    assert status == 400
    assert "사유를 적어야" in notice(refused)
    assert post(client, big, "approve", page.form("/approve/") | {"reason": REASON})[0] == 302
    small = read_note(note(10, "TS-4B"))
    page = open_review(client, small.pk)
    quantities = [page.cell(n, id=LINE) for n in ("allocated", "remaining", "over")]
    assert quantities == ["120 EA", "0 EA", "20 EA"]
    assert post(client, small, "approve", page.form("/approve/") | {"reason": REASON})[0] == 302
    # The decision's own value, and the ledger as it is now under another name.
    for document, at_decision in ((big, "100 EA"), (small, "0 EA")):
        page = open_review(client, document.pk)
        assert page.cell("remaining", id=LINE) == at_decision
        now = [page.cell(n, id=LINE) for n in ("now-allocated", "now-remaining", "now-over")]
        assert now == ["130 EA", "0 EA", "30 EA"]
        assert "승인 때 남은 수량" in page.html
        assert "지금 장부" in page.html
        numbers = [
            e.text
            for name in ("remaining", "now-remaining", "now-over", "now-allocated", "confirmed")
            for e in page.find(data_cell=name)
        ]
        assert not [text for text in numbers if "-" in text]
        (r8,) = page.find(data_rule="R8")
        assert "수량 -" not in r8.text
        assert "초과분 -" not in r8.text


def test_tapr13_a_decided_document_is_not_reconciled(
    app_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_master(world(), initial())
    approved, held = read_note(note(60, "TS-13A")), read_note(note(30, "TS-13B"))
    client = reviewer()
    approve_now(approved)
    hold_now(held)
    later = read_note(note(40, "TS-13C"))
    approve_now(later)

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("reconciled again")

    monkeypatch.setattr(review_inputs, "reconcile", refuse)
    monkeypatch.setattr(reconcile, "reconcile", refuse)
    for document, remaining, result in ((approved, "100 EA", "일치"), (held, "40 EA", "일치")):
        page = open_review(client, document.pk)
        assert page.cell("remaining", id=LINE) == remaining
        assert page.cell("result", data_rule="R8") == f"{result} (MATCH)"
        assert page.cell("now-remaining", id=LINE) == "0 EA"
    assert client.get("/").status_code == 200  # every document in the inbox is decided
    # Nor by the answer to an approval of it.
    assert post(client, approved, "approve", _writes(0, "x")["approve"])[0] == 200


# --- documents without a full result ----------------------------------------------------------


def test_an_outbound_document_opens_and_can_be_held(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_given(purchase_order(), shade=9100)
    client = reviewer()
    page = open_review(client, document.pk)
    assert page.cell("flow") == "수주"
    assert page.cell("model", data_path="line:p1-1.qty") == "60"
    assert page.cell("result", data_rule="C1") == "통과 (pass)"
    # This world has no price list: S9 finds no row, and a person decides.
    assert page.cell("result", data_rule="S2") == "일치 (MATCH)"
    assert page.cell("result", data_rule="S9") == "사람이 판단 (HUMAN)"
    assert page.cell("summary") == "사유를 적어야 승인됨 (needs_review)"
    actions = {f.action.rsplit("/", 2)[1] for f in page.forms()}
    assert actions == {"logout", "edit", "choice", "reread", "approve", "hold"}
    before = state(document)
    fields = _writes(before[2], "")["confirmed-qty"]
    status, refused = post(client, document, "confirmed-qty", fields)
    assert status == 400
    assert "쓸 수 없는 값" in notice(refused)
    assert state(document) == before
    assert post(client, document, "hold", page.form("/hold/") | {"reason": REASON})[0] == 302
    assert open_review(client, document.pk).cell("status") == "보류"


@pytest.mark.parametrize(
    "order",
    [
        customer_order(),  # clean
        customer_order([]),  # no line
        customer_order(  # no customer; an item and a unit for a person to decide; qty 0
            [priced_line("0", "1000", code="km100"), priced_line("5", "9", index=2, unit="통")],
            buyer_biz_no=unreadable(),
        ),
        customer_order(  # S1 NA; a price that differs and an item without a price list row
            [priced_line("60", "1100"), priced_line("5", "9", index=2, code="EX-300")],
            supplier_biz_no=absent(),
        ),
    ],
)
def test_an_outbound_document_with_choices_opens_before_and_after_a_decision(
    app_db: Path, order: ExtractionResult
) -> None:
    load_master(outbound_world(), initial())
    document = read_given(order, shade=9110)
    client = reviewer()
    for kind, target, value in [
        (ChoiceKind.PO, "doc", "PO-1"),
        (ChoiceKind.DOC_TYPE, "doc", "purchase_order"),
        *((ChoiceKind.PO_LINE, found.line_id, "PO-1#1") for found in order.lines),
    ]:
        write_choice(document.pk, kind, target, value, extraction_version=1, actor="tester")
    page = open_review(client, document.pk)
    assert page.cell("flow") == "수주"
    assert client.get("/").status_code == 200
    decision = "approve" if any(f.action.endswith("/approve/") for f in page.forms()) else "hold"
    fields = page.form(f"/{decision}/") | {"reason": REASON}
    assert post(client, document, decision, fields)[0] == 302
    decided = "승인" if decision == "approve" else "보류"
    assert open_review(client, document.pk).cell("status") == decided
    assert client.get("/").status_code == 200


def test_a_not_target_document_is_read_again_with_a_kind(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_given(other_doc(), shade=9101)
    client = reviewer()
    page = open_review(client, document.pk)
    assert page.cell("status") == "대상 아님"
    assert {f.action.rsplit("/", 2)[1] for f in page.forms()} == {"logout", "reread", "hold"}
    before = state(document)
    status, refused = post(client, document, "reread", page.form("/reread/"))
    assert status == 400
    assert "문서 종류를 골라야" in notice(refused)
    assert post(client, document, "reread", {"doc_type": "other"})[0] == 400
    assert state(document) == before
    assert post(client, document, "reread", {"doc_type": "delivery_note"})[0] == 302
    assert fresh(document).status == DocStatus.QUEUED.value
    assert Job.objects.filter(document=document).count() == 2
    page = open_review(client, document.pk)
    assert page.cell("status") == "읽기 대기"
    assert [f.action for f in page.forms()] == ["/logout/"]
    assert post(client, document, "reread", {})[0] == 400  # one is queued already


def test_a_failed_read_shows_why(app_db: Path) -> None:
    load_master(world(), initial())
    document = failed_read(9102)
    client = reviewer()
    page = open_review(client, document.pk)
    assert page.cell("failure") == "제공사 오류 (provider_error)"
    assert {f.action.rsplit("/", 2)[1] for f in page.forms()} == {"logout", "reread", "hold"}
    assert post(client, document, "hold", page.form("/hold/") | {"reason": REASON})[0] == 302
    page = open_review(client, document.pk)
    assert (page.cell("status"), page.cell("reason")) == ("보류", REASON)
    assert page.has_cell("failure")
    assert not page.has_cell("summary")
    assert DecisionSnapshot.objects.get(document=document).result_json is None


def test_values_that_were_not_read_say_so(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(40, "TS-N1", qty_field=unreadable()))
    client = reviewer()
    page = open_review(client, document.pk)
    row = {"data_path": "line:p1-1.qty"}
    assert page.cell("model", **row) == "가려져 읽을 수 없음"
    assert page.cell("value", **row) == "가려져 읽을 수 없음 확인 필요"
    assert page.cell("confirmed", id=LINE) == "비어 있음"
    assert page.cell("model", data_path="header.due_date") == "문서에 없음"
    assert page.find("section", id="approve") == []
    empty = read_given(extraction(header(po_number=absent()), []), shade=9103)
    assert open_review(client, empty.pk).cell("summary") == "승인할 수 없음 (blocked)"


def test_without_master_data(app_db: Path) -> None:
    client = reviewer()
    # Nothing can be uploaded, so the master data can still be loaded (into an empty database).
    page = page_of(client.get("/").content)
    assert "기준 데이터가 아직 없습니다" in page.cell("no-master")
    assert [f.action for f in page.forms()] == ["/logout/"]
    response = client.post("/upload/", {"files": _file("a.png", png(shade=1))})
    assert response.status_code == 503
    assert "올리지 않았습니다" in notice(page_of(response.content))
    assert Document.objects.count() == 0
    assert not (app_db / "pages").exists()
    # A document made another way (the job layer itself does not look).
    document = read_note(note(60, "TS-M1"))
    response = client.get("/")
    assert response.status_code == 200
    page = page_of(response.content)
    assert page.cell("issues") == ""
    assert client.get(f"/documents/{document.pk}/").status_code == 503
    before = state(document)
    for action, fields in _writes(before[2], "0" * 64).items():
        if action in {"approve", "hold"}:  # these reconcile before they write
            assert client.post(f"/documents/{document.pk}/{action}/", fields).status_code == 503
    assert state(document) == before


def test_with_master_data_changed_after_loading(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-M2"))
    Item.objects.filter(code="EX-300").update(name="바뀜")
    client = reviewer()
    for url in ("/", f"/documents/{document.pk}/"):
        assert client.get(url).status_code == 503


# --- form input that cannot be used -----------------------------------------------------------

LONG: Final = "9" * 6000
BAD_VERSIONS: Final = (None, "", " 2", "2 ", "+2", "-1", "2.0", "1_0", "２", "x", LONG, "2\0")


def test_bad_numbers_and_missing_fields_are_400(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-B1"))
    client = reviewer()
    digest = review_view(document.pk).digest
    assert digest is not None
    before = state(document)
    good = _writes(before[2], digest)
    for action, name in (
        ("edit", "extraction_version"),
        ("choice", "extraction_version"),
        ("confirmed-qty", "extraction_version"),
        ("edit", "row_version"),
        ("choice", "row_version"),
        ("confirmed-qty", "row_version"),
        ("approve", "row_version"),
        ("hold", "row_version"),
    ):
        for value in BAD_VERSIONS:
            fields = {k: v for k, v in good[action].items() if k != name}
            fields |= {} if value is None else {name: value}
            assert post(client, document, action, fields)[0] == 400, (action, value)
    for action, fields in good.items():
        required = set(fields) - {"doc_type"} - ({"reason"} if action == "approve" else set())
        for name in required:
            sent = {k: v for k, v in fields.items() if k != name}
            assert post(client, document, action, sent)[0] == 400, (action, name)
    assert state(document) == before


@pytest.mark.parametrize(
    ("action", "fields"),
    [
        ("edit", {"path": "line:p1-1.none"}),
        ("edit", {"path": "line:p9-9.qty"}),
        ("edit", {"path": "header.qty\n"}),
        ("edit", {"value": "a\0b"}),
        ("choice", {"kind": "none"}),
        ("choice", {"kind": "doc_type", "value": "delivery_note"}),
        ("choice", {"target": "p1-1"}),
        ("choice", {"kind": "item"}),
        ("choice", {"kind": "item", "target": "p9-9"}),
        ("choice", {"kind": "po_line", "target": "p1-1", "value": "PO-1"}),
        ("choice", {"value": ""}),
        ("choice", {"value": "P" * 256}),
        ("choice", {"value": "PO\0"}),
        ("confirmed-qty", {"line_id": "p9-9"}),
        ("confirmed-qty", {"line_id": "x"}),
        ("confirmed-qty", {"qty": ""}),
        ("confirmed-qty", {"qty": "-1"}),
        ("confirmed-qty", {"qty": "1.5"}),
        ("confirmed-qty", {"qty": "１"}),
        ("confirmed-qty", {"qty": "9" * 33}),
        ("confirmed-qty", {"qty": LONG}),
        ("edit", {"extraction_version": "2"}),
        ("approve", {"reason": "a\0b"}),
        ("hold", {"reason": "\0"}),
        ("hold", {"reason": ""}),
        ("hold", {"reason": " \u3000\n"}),
        ("reread", {"doc_type": "none"}),
        ("reread", {"doc_type": "delivery_note\0"}),
    ],
)
def test_bad_values_write_nothing(app_db: Path, action: str, fields: dict[str, str]) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-B2"))
    digest = review_view(document.pk).digest
    assert digest is not None
    before = state(document)
    status, page = post(reviewer(), document, action, _writes(before[2], digest)[action] | fields)
    assert status == 400
    assert "아무것도 저장하지 않았습니다" in notice(page)
    assert state(document) == before


def test_a_lone_surrogate_does_not_get_in(app_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A form reaches the views as UTF-8 only (utf8_forms_only): this charset would make a
    # lone surrogate of the escape. As UTF-8 bytes a surrogate decodes to U+FFFD.
    load_master(world(), initial())
    document = read_note(note(60, "TS-B3"))
    before = state(document)
    parts = {"row_version": str(before[2]), "reason": "\\ud800"}
    body = "".join(
        f'--b\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in parts.items()
    )
    client = reviewer()
    url = f"/documents/{document.pk}/hold/"
    for charset in ("unicode_escape", "utf-7", "utf-16", "hex", "none-such"):
        content_type = f"multipart/form-data; boundary=b; charset={charset}"
        answer = client.generic("POST", url, (body + "--b--\r\n").encode(), content_type)
        assert answer.status_code == 400, charset
    assert state(document) == before
    # The views do not rely on that: a lone surrogate in a field is refused there too.
    request = RequestFactory().post(url)
    request.user = User.objects.get(username=REVIEWER)
    fields = QueryDict(mutable=True)
    fields.update({"row_version": str(before[2]), "reason": "\ud800"})
    monkeypatch.setattr(request, "_post", fields, raising=False)
    assert views.hold(request, document.pk).status_code == 400
    assert state(document) == before
    raw = f"row_version={before[2]}&reason=%ED%A0%80".encode()
    form = "application/x-www-form-urlencoded"
    assert client.generic("POST", url, raw, form).status_code == 302
    assert set(EventText.objects.get().text) == {"\ufffd"}


def test_no_such_document_is_404(app_db: Path) -> None:
    load_master(world(), initial())
    client = reviewer()
    before = counts()
    for number in ("7", str(2**63), str(2**70)):
        assert client.get(f"/documents/{number}/").status_code == 404
        for action, fields in _writes(1, "x").items():
            assert client.post(f"/documents/{number}/{action}/", fields).status_code == 404
    assert counts() == before


def test_a_value_for_an_older_reading_is_refused(app_db: Path) -> None:
    load_master(world(), initial())
    result = note(60, "TS-V1")
    data = page_image(shade=9500)
    document = read_given(result, [data])
    client = reviewer()
    form = open_review(client, document.pk).form("/edit/", path="line:p1-1.qty") | {"value": "1"}
    jobs.reread(document.pk, actor="other")
    status, page = post(client, document, "edit", form)
    assert status == 400
    assert "읽기 대기 상태" in notice(page)
    # The second read is done: the document can be corrected again, but not from the screen
    # of the first one, though both have the same lines.
    with worker_lock() as lock:
        run_pending(lock, GivenResult(result, b"{}", page_list_sha256([data])), FAKE)
    now = open_review(client, document.pk)
    assert now.form("/edit/", path="line:p1-1.qty")["extraction_version"] == "2"
    status, page = post(client, document, "edit", form)
    assert status == 400
    assert "문서를 다시 읽어" in notice(page)
    assert FieldEdit.objects.count() == 0


def test_a_blocked_document_is_not_approved_with_a_reason(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-V2", po_number="PO-NONE"))
    view = review_view(document.pk)
    assert view.digest is not None
    before = state(document)
    fields = {"row_version": str(view.row_version), "digest": view.digest, "reason": "꼭 필요"}
    status, page = post(reviewer(), document, "approve", fields)
    assert status == 400
    assert page is not None
    assert "승인할 수 없습니다" in notice(page)
    assert "꼭 필요" in page.html
    assert state(document) == before


# --- the inbox and uploads --------------------------------------------------------------------


def _file(name: str, data: bytes) -> UploadFile:
    """A file for the test client: anything with ``name`` and ``read``."""
    return _Sent(name, data)


class _Sent(UploadFile):
    def read(self) -> bytes:
        return self.data


def test_the_inbox_counts_the_summary_items(app_db: Path) -> None:
    load_master(world(), initial())
    clean = read_note(note(60, "TS-I1"))
    over = read_note(note(120, "TS-I2"))
    held = read_note(note(130, "TS-I3"))
    other = read_given(other_doc(), shade=9200)
    failed = failed_read(9201)
    queued = upload([UploadFile("새 문서.png", png(shade=9202))], actor="tester")
    hold_now(held)
    page = page_of(reviewer().get("/").content)
    rows = {
        document.pk: tuple(
            page.cell(name, data_document=str(document.pk)) for name in ("status", "flow", "issues")
        )
        for document in (clean, over, held, other, failed, queued)
    }
    assert rows == {
        clean.pk: ("검토 대기", "입고", "0"),
        over.pk: ("검토 대기", "입고", "1"),
        held.pk: ("보류", "입고", "1"),
        other.pk: ("대상 아님", "대상 아님", "1"),
        failed.pk: ("읽기 실패", "", ""),
        queued.pk: ("읽기 대기", "", ""),
    }
    order = [int(e.attrs["data-document"]) for e in page.elements if "data-document" in e.attrs]
    assert order == sorted(rows, reverse=True)
    # The held document's count is its snapshot's, whatever was approved since.
    approve_now(clean)
    result = review_view(over.pk).reconcile
    assert result is not None
    again = {row.document_id: row.issues for row in inbox_screen().rows}
    assert again[held.pk] == 1
    summary = result.summary
    assert again[over.pk] == len(summary.blocking) + len(summary.review_reasons)


def test_the_inbox_shows_fifty_a_page(app_db: Path) -> None:
    Document.objects.bulk_create(
        Document(
            seq=n, sha256="0" * 64, original_name=f"{n}.png", page_count=1, status=DocStatus.QUEUED
        )
        for n in range(1, 121)
    )
    client = reviewer()

    def seqs(query: str) -> list[int]:
        page = page_of(client.get(f"/{query}").content)
        links = [e.text for e in page.find("a") if e.attrs["href"].startswith("/documents/")]
        return [int(text.removesuffix(".png")) for text in links]

    assert seqs("") == list(range(120, 70, -1))
    assert seqs("?page=2") == list(range(70, 20, -1))
    assert seqs("?page=3") == list(range(20, 0, -1))
    assert seqs("?page=4") == seqs("?page=999999999") == seqs("?page=3")
    for odd in (
        "?page=0",
        "?page=-1",
        "?page=x",
        "?page=",
        f"?page={LONG}",
        "?page=%00",
        "?page=２",
    ):
        assert seqs(odd) == seqs(""), odd


def test_uploads(app_db: Path) -> None:
    load_master(world(), initial())
    client = reviewer()
    pdf = client.post("/upload/", {"files": _file("a.pdf", make_pdf([A4, A4]))})
    assert (pdf.status_code, pdf["Location"]) == (302, "/")
    images = [_file("2.png", png(shade=1)), _file("1.png", png(shade=2))]
    assert client.post("/upload/", {"files": images}).status_code == 302
    first, second = Document.objects.order_by("seq")
    assert (first.original_name, first.page_count, first.status) == ("a.pdf", 2, "queued")
    assert (second.original_name, second.page_count) == ("1.png, 2.png", 2)
    assert set(Event.objects.values_list("type", "actor")) == {("uploaded", REVIEWER)}


def test_a_refused_upload_says_why_and_makes_nothing(
    app_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_master(world(), initial())
    client = reviewer()
    small = _file("a.png", png(shade=1))
    refused: dict[str, object] = {
        "파일을 고르지 않았습니다": {},
        "이름이 같은 파일": {"files": [small, _file("a.png", png(shade=2))]},
        "PDF는 하나만": {"files": [small, _file("a.pdf", make_pdf([A4]))]},
        "암호가 걸린": {"files": _file("a.pdf", make_pdf([A4], user_password="x"))},
        "열리지 않는": {"files": _file("a.pdf", b"%PDF-1.4 broken")},
        "PDF, PNG, JPEG 파일이 아닙니다": {"files": _file("a.txt", b"text")},
        "8쪽을 넘습니다": {"files": _file("a.pdf", make_pdf([A4] * 9))},
    }
    for why, data in refused.items():
        assert isinstance(data, dict)
        response = client.post("/upload/", data)
        assert response.status_code == 400, why
        assert why in notice(page_of(response.content))
    # Too large together: refused by the sizes, before any file is read into memory.
    monkeypatch.setattr(
        UploadedFile, "read", property(lambda self: pytest.fail("read")), raising=False
    )
    half = b"\0" * (MAX_UPLOAD_BYTES // 2)
    response = client.post("/upload/", {"files": [_file("a", half), _file("b", half + b"\0")]})
    assert response.status_code == 400
    assert "20MB" in notice(page_of(response.content))
    assert Document.objects.count() == 0
    assert not (app_db / "pages").exists()


def test_an_upload_with_no_file_chosen(app_db: Path) -> None:
    # What a browser sends then: a part with an empty file name and no content.
    load_master(world(), initial())
    body = (
        b'--b\r\nContent-Disposition: form-data; name="files"; filename=""\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n\r\n--b--\r\n"
    )
    response = reviewer().generic("POST", "/upload/", body, "multipart/form-data; boundary=b")
    assert response.status_code == 400
    assert "파일을 고르지 않았습니다" in notice(page_of(response.content))
    assert Document.objects.count() == 0


def test_text_among_the_files_is_refused(app_db: Path) -> None:
    load_master(world(), initial())
    files = [_file("a.png", png(shade=1)), "글"]
    response = reviewer().post("/upload/", {"files": files})
    assert response.status_code == 400
    assert "파일이 아닌 글" in notice(page_of(response.content))
    assert Document.objects.count() == 0


@pytest.mark.parametrize("extension", ["x" * 250, "가" * 250, "가" * 100])
@pytest.mark.parametrize("size", [1000, 3_000_000])
def test_a_long_extension_is_no_error(app_db: Path, extension: str, size: int) -> None:
    # A file over 2.5 MB goes to a temporary file; its name must not hold the extension (a
    # name is at most 255 bytes on Linux).
    load_master(world(), initial())
    data = png(shade=1)
    file = _file(f"a.{extension}", data + b"\0" * (size - len(data)))
    response = reviewer().post("/upload/", {"files": file})
    assert response.status_code == 302
    name = Document.objects.get().original_name
    assert name.startswith("a.")
    assert name.endswith(extension)


def test_a_choice_of_a_kind_written_elsewhere_is_shown(app_db: Path) -> None:
    # ``run-case`` or a re-read may have chosen the document kind (K20).
    load_master(world(), initial())
    document = read_given(purchase_order(), shade=9300)
    write_choice(
        document.pk,
        ChoiceKind.DOC_TYPE,
        "doc",
        "delivery_note",
        extraction_version=1,
        actor="tester",
    )
    page = open_review(reviewer(), document.pk)
    assert page.cell("flow") == "입고"
    (chosen,) = page.find("ul", id="choices")
    assert "문서 종류: 거래명세서" in " ".join(chosen.text.split())


def test_a_read_snapshot_is_closed_when_a_document_is_missing(app_db: Path) -> None:
    with pytest.raises(Document.DoesNotExist):
        review_screen(1)
    assert not sqlite_in_transaction()
    with read_snapshot():
        assert sqlite_in_transaction()


# --- the notice of values not sent --------------------------------------------------------------


def _unsent_notice(page: Page) -> list[dict[str, str]]:
    return [e.attrs for e in page.elements if "data-unsent" in e.attrs]


def test_the_notice_of_values_not_sent_is_hidden_and_only_beside_an_approval(
    app_db: Path,
) -> None:
    load_master(world(), initial())
    open_ = read_note(note(10, "TS-N1"))
    blocked = read_note(note(10, "TS-N2", po_number="PO-NONE"))
    approved = read_note(note(10, "TS-N3"))
    approve_now(approved)
    client = reviewer()
    (found,) = _unsent_notice(open_review(client, open_.pk))
    assert "hidden" in found
    assert found["aria-live"] == "assertive"
    for document in (blocked, approved, failed_read(9301)):
        page = open_review(client, document.pk)
        assert not [f for f in page.forms() if f.action.endswith("/approve/")]
        assert _unsent_notice(page) == []
