"""The review screen of a customer's order (route outbound; ``docs/WEB.md``): the price list row,
the customer's registered name, the choices, what the words say, and T-APR 5 and 7 on the
screen. The world is ``tests.reconcile_builders.outbound_world`` (K's EX-100: 10,800 a BOX of 12
until 2026-06-30, 1,000 an EA from July; K2's: 10,000 a BOX in 2026; EX-300 has no row).
"""

import csv
import io
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest
from django.test import Client
from mdcontract.enums import (
    OUTBOUND_RULES,
    BlockingCode,
    ChoiceKind,
    DocStatus,
    ReviewCode,
    Route,
    RuleId,
    SummaryState,
)
from mdcontract.extraction import ExtractionResult, Field, Line
from mdcontract.reconcile_result import BlockingReason, ReviewReason, Summary
from mdcontract.world import WorldFile

from mda.exports import outbound_csv
from mda.labels import OUTBOUND_REASON_NOTES, OUTBOUND_REASON_TODOS, OUTBOUND_RULE_NOTES
from mda.master import load_master
from mda.models import (
    Allocation,
    Choice,
    DecisionSnapshot,
    Document,
    Event,
    EventType,
)
from mda.review_inputs import result_digest, review_view
from mda.review_writes import write_choice, write_confirmed_qty, write_field_edit
from mda.screens import review_screen
from tests.case_builders import page as image
from tests.case_builders import read_given
from tests.extraction_builders import absent, extraction, header, read, unreadable
from tests.ledger_builders import (
    REASON,
    approve_now,
    hold_now,
    initial,
    note,
    read_note,
    state,
)
from tests.reconcile_builders import (
    K2,
    PRICE_LISTS,
    UNREGISTERED,
    B,
    K,
    customer_order,
    outbound_world,
    price_list_row,
    priced_line,
)
from tests.web_support import Page, open_review, page_of, reviewer

LINE: Final = "line-p1-1"
OF_NO_CUSTOMER: Final = [
    price_list_row(number, "EX-100", "EA", "777", "2026-01-01", "2026-12-31")
    for number in (UNREGISTERED, B)
]
"""Price list rows of a number that is not registered and of a supplier that is no customer."""
INBOUND_WORDS: Final = ("명세서", "확정 수량", "남은 수량", "남는 수량", "이미 승인된 수량")
ORDER_WORDS: Final = ("발주 고르기", "발주 줄", "발주 단가", "발주 수량")


def an_order(*lines: Line, **head: Field) -> Document:
    """A customer's order read into review; no amounts at the bottom."""
    none = {name: absent() for name in ("supply_amount", "tax_amount", "total_amount")}
    return read_note(customer_order(list(lines), **(none | head)))


def send(
    client: Client, document: Document, action: str, fields: Mapping[str, str]
) -> tuple[int, Page | None]:
    response = client.post(f"/documents/{document.pk}/{action}/", fields)
    return response.status_code, page_of(response.content) if response.content else None


def words_of(page: Page) -> str:
    """All the text of the page, the forms' options included."""
    (main,) = page.find("main")
    return " ".join(main.text.split())


# --- the price list row ----------------------------------------------------------------------


def test_the_price_list_row_in_the_base_unit(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    page = open_review(reviewer(), an_order(priced_line("24", "1000")).pk)
    assert page.cell("list-price", id=LINE) == "1000원 / EA"
    assert page.cell("list-period", id=LINE) == "2026-07-01 ~ 2026-12-31"
    for name in ("list-conversion", "list-base-price", "no-list-price"):
        assert not page.has_cell(name)


@pytest.mark.parametrize(
    ("head", "price", "base"),
    [
        ({"issue_date": read("2026-06-30")}, "10800원 / BOX", "900원 / EA"),
        (
            {"buyer_biz_no": read(K2)},
            "10000원 / BOX",
            "833.3333원 / EA (소수 넷째 자리로 반올림)",
        ),
    ],
)
def test_the_price_list_row_in_another_unit(
    app_db: Path, head: dict[str, Field], price: str, base: str
) -> None:
    load_master(outbound_world(), initial())
    page = open_review(reviewer(), an_order(priced_line("24", "1000"), **head).pk)
    assert page.cell("list-price", id=LINE) == price
    assert page.cell("list-conversion", id=LINE) == "1 BOX = 12 EA"
    assert page.cell("list-base-price", id=LINE) == base


NOT_FOUND: Final = "적용할 단가표 줄을 찾지 못합니다."


@pytest.mark.parametrize(
    ("line", "head", "said"),
    [
        (priced_line("5", "9", code="EX-300"), {}, ["발행일에 적용되는 단가표 줄이 없습니다"]),
        (
            priced_line("5", "9"),
            {"issue_date": read("2027-01-01")},
            ["발행일에 적용되는 단가표 줄이 없습니다"],
        ),
        (
            priced_line("5", "9"),
            {"issue_date": unreadable()},
            [f"발행일을 읽지 못해 {NOT_FOUND}"],
        ),
        (priced_line("5", "9", code="X"), {}, [f"품목이 정해지지 않아 {NOT_FOUND}"]),
        (
            priced_line("5", "9", code="X"),
            {"buyer_biz_no": unreadable(), "issue_date": absent()},
            [
                f"고객이 정해지지 않아 {NOT_FOUND}",
                f"품목이 정해지지 않아 {NOT_FOUND}",
                f"발행일을 읽지 못해 {NOT_FOUND}",
            ],
        ),
    ],
)
def test_without_a_price_list_row_the_line_says_why(
    app_db: Path, line: Line, head: dict[str, Field], said: list[str]
) -> None:
    load_master(outbound_world(), initial())
    page = open_review(reviewer(), an_order(line, **head).pk)
    assert not page.has_cell("list-price")
    shown = [" ".join(e.text.split()) for e in page.find(data_cell="no-list-price")]
    assert len(shown) == len(said)
    assert all(wanted in text for wanted, text in zip(said, shown, strict=True)), shown


# --- what goes into the draft ----------------------------------------------------------------


DRAFT_COLUMNS: Final = ("unit", "qty", "qty_base", "base_unit", "list_unit_price")
NOT_YET: Final = "아직 정해지지 않았습니다"
NO_CUSTOMER: Final = "빈칸 (고객이 정해지지 않음)"


@pytest.mark.parametrize(
    ("line", "head", "quantity", "price", "exported"),
    [
        (
            priced_line("24", "1000"),
            {},
            "24 EA",
            "단가표 1000원 / EA",
            ("EA", "24", "24", "EA", "1000"),
        ),
        (
            priced_line("24", "12000", unit="박스"),
            {},
            "24 BOX = 288 EA (1 BOX = 12 EA)",
            "단가표 12000원 / BOX",
            ("BOX", "24", "288", "EA", "12000"),
        ),
        (
            priced_line("2.5", "900", unit="BOX"),
            {"issue_date": read("2026-06-30")},
            "2.5 BOX = 30 EA (1 BOX = 12 EA)",
            "단가표 10800원 / BOX",
            ("BOX", "2.5", "30", "EA", "10800"),
        ),
        (
            priced_line("24", "833"),
            {"buyer_biz_no": read(K2)},
            "24 EA",
            "단가표 833.3333원 / EA (소수 넷째 자리로 반올림)",
            ("EA", "24", "24", "EA", "833.3333"),
        ),
        (
            priced_line("5", "9", code="EX-300"),
            {},
            "5 EA",
            "빈칸 (적용할 단가표 줄이 없음)",
            ("EA", "5", "5", "EA", ""),
        ),
        (
            priced_line("5", "9"),
            {"issue_date": unreadable()},
            "5 EA",
            "빈칸 (발행일을 읽지 못함)",
            ("EA", "5", "5", "EA", ""),
        ),
        # Not settled: blocked, and held instead.
        (
            priced_line("5", "9", code="X", qty=unreadable()),
            {},
            f"{NOT_YET}: 품목, 단위, 수량(읽지 못함)",
            NOT_YET,
            None,
        ),
        (priced_line("5", "9", unit="통"), {}, f"{NOT_YET}: 단위", NOT_YET, None),
        (priced_line("0", "1000"), {}, f"{NOT_YET}: 수량(0임)", "단가표 1000원 / EA", None),
        # No customer: the number is not read, not registered, or a supplier's only (the price
        # lists of the test have rows for all three).
        (priced_line("5", "9"), {"buyer_biz_no": unreadable()}, "5 EA", NO_CUSTOMER, None),
        (priced_line("5", "9"), {"buyer_biz_no": read(UNREGISTERED)}, "5 EA", NO_CUSTOMER, None),
        (priced_line("5", "9"), {"buyer_biz_no": read(B)}, "5 EA", NO_CUSTOMER, None),
    ],
)
def test_the_values_that_go_into_the_draft(
    app_db: Path,
    line: Line,
    head: dict[str, Field],
    quantity: str,
    price: str,
    exported: tuple[str, ...] | None,
) -> None:
    """On the screen, and in the file of an approved one: each written out by hand."""
    load_master(outbound_world(price_lists=[*PRICE_LISTS, *OF_NO_CUSTOMER]), initial())
    client = reviewer()
    document = an_order(line, **head)
    page = open_review(client, document.pk)
    assert page.cell("draft-title", id=LINE) == "초안에 나갈 값"
    assert page.cell("draft-qty", id=LINE) == quantity
    assert page.cell("draft-list-price", id=LINE) == price
    assert not page.has_cell("draft-unit-differs")
    assert (page.cell("summary") == "승인할 수 없음 (blocked)") is (exported is None)
    if exported is None:
        hold_now(document)
    else:
        approve_now(document, REASON)
        (row,) = csv.DictReader(io.StringIO(outbound_csv().decode("utf-8-sig")))
        assert tuple(row[name] for name in DRAFT_COLUMNS) == exported
    # The same on the decided document, without "not yet".
    page = open_review(client, document.pk)
    assert page.cell("draft-qty", id=LINE) == quantity.removeprefix("아직 ")
    assert page.cell("draft-list-price", id=LINE) == price.removeprefix("아직 ")
    held = " (보류한 문서라 나가지 않습니다)" if exported is None else ""
    assert page.cell("draft-title", id=LINE) == f"초안에 나갈 값{held}"


@pytest.mark.parametrize(
    ("unit", "corrected", "said"),
    [
        (read("EA"), None, "문서에는 EA, 사람이 고른 단위는 BOX입니다."),
        (read("통"), None, "문서에는 통, 사람이 고른 단위는 BOX입니다."),
        (unreadable(), None, "문서의 단위는 읽지 못했고, 사람이 고른 단위는 BOX입니다."),
        (read("박스"), None, None),
        # A correction is not what the document says.
        (read("BOX"), "EA", "고친 단위는 EA, 사람이 고른 단위는 BOX입니다."),
        (read("BOX"), "통", "고친 단위는 통, 사람이 고른 단위는 BOX입니다."),
        (read("BOX"), " ", "고친 단위는 읽지 못했고, 사람이 고른 단위는 BOX입니다."),
        (read("통"), "박스", None),
    ],
)
def test_a_chosen_unit_that_is_not_the_documents_stands_out(
    app_db: Path, unit: Field, corrected: str | None, said: str | None
) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    document = an_order(priced_line("24", "12000", unit=unit))
    if corrected is not None:
        path = "line:p1-1.unit"
        write_field_edit(document.pk, path, corrected, extraction_version=1, actor="t")
    write_choice(document.pk, ChoiceKind.UNIT, "p1-1", "BOX", extraction_version=1, actor="t")

    def look() -> None:
        page = open_review(client, document.pk)
        shown = page.cell("draft-qty", id=LINE)
        assert shown.startswith("24 BOX = 288 EA (1 BOX = 12 EA)")
        assert page.cell("draft-list-price", id=LINE) == "단가표 12000원 / BOX"
        if said is None:
            assert not page.has_cell("draft-unit-differs")
        else:
            assert page.cell("draft-unit-differs", id=LINE) == f"단위가 다름 {said}"

    look()
    approve_now(document, REASON)
    look()


@pytest.mark.parametrize("corrected", [False, True])
def test_a_chosen_unit_the_document_writes_the_same_is_no_other(
    app_db: Path, corrected: bool
) -> None:
    """A unit of the master data that has no alias is not known on the document (S7 HUMAN), but
    the text is the same as the unit a person then chooses."""
    data = outbound_world().model_dump(mode="json")
    data["pack_conversions"].append({"item": "EX-100", "unit": "CT", "per_base": "100"})
    load_master(WorldFile.model_validate(data), initial())
    client = reviewer()
    document = an_order(priced_line("2", "100000", unit="통" if corrected else "CT"))
    if corrected:
        write_field_edit(document.pk, "line:p1-1.unit", "CT", extraction_version=1, actor="t")
    page = open_review(client, document.pk)
    assert page.cell("draft-qty", id=LINE) == f"{NOT_YET}: 단위"
    write_choice(document.pk, ChoiceKind.UNIT, "p1-1", "CT", extraction_version=1, actor="t")
    page = open_review(client, document.pk)
    assert page.cell("draft-qty", id=LINE) == "2 CT = 200 EA (1 CT = 100 EA)"
    assert not page.has_cell("draft-unit-differs")


# --- the lines' order ------------------------------------------------------------------------


@pytest.mark.parametrize("inbound", [False, True])
def test_the_lines_come_in_page_order(app_db: Path, inbound: bool) -> None:
    """The extraction lists page 2 first; the screen has the order of the rules and the CSV."""
    load_master(outbound_world(), initial())
    lines = [
        priced_line("3", "2000", page=2, code="EX-200"),
        priced_line("1", "1000"),
        priced_line("2", "1000", index=2, code="EX-300"),
    ]
    result = extraction(header(po_number=read("PO-1")), lines) if inbound else customer_order(lines)
    document = read_given(result, pages=[image(9301), image(9302)])
    page = open_review(reviewer(), document.pk)
    assert page.cell("flow") == ("입고" if inbound else "수주")
    shown = [e.attrs["data-line"] for e in page.elements if "data-line" in e.attrs]
    assert shown == ["p1-1", "p1-2", "p2-1"]
    quantities = [page.cell("value", data_path=f"line:{line_id}.qty") for line_id in shown]
    assert quantities == ["1", "2", "3"]


# --- texts are texts -------------------------------------------------------------------------


def test_tags_in_the_new_cells_are_text(app_db: Path) -> None:
    """Names from the document and the master data, units from both."""
    tag, base, other = "<b>이름</b>", "<i>EA</i>", "<u>BOX</u>"
    data = outbound_world().model_dump(mode="json")
    for partner in data["partners"]:
        if partner["biz_no"] == K:
            partner["name"] = tag
    data["items"].append({"code": "T-1", "name": "가", "spec": "", "base_unit": base})
    data["pack_conversions"].append({"item": "T-1", "unit": other, "per_base": "3"})
    data["unit_aliases"].append({"raw": base, "unit": base})
    data["price_lists"].append(price_list_row(K, "T-1", other, "100", "2026-01-01", "2026-12-31"))
    load_master(WorldFile.model_validate(data), initial())
    written = "<script>alert(1)</script>"
    document = an_order(priced_line("6", "30", code="T-1", unit=base), buyer_name=read(written))
    client = reviewer()
    page = open_review(client, document.pk)
    assert page.cell("customer-written") == written
    assert page.cell("customer-registered") == tag
    assert page.cell("list-price") == f"100원 / {other}"
    assert page.cell("list-conversion") == f"1 {other} = 3 {base}"
    assert page.cell("list-base-price") == f"33.3333원 / {base} (소수 넷째 자리로 반올림)"
    assert page.cell("draft-qty") == f"6 {base}"
    assert page.cell("draft-list-price").startswith(f"단가표 33.3333원 / {base}")
    assert not page.find("b") + page.find("i") + page.find("u")
    write_choice(document.pk, ChoiceKind.UNIT, "p1-1", other, extraction_version=1, actor="t")
    page = open_review(client, document.pk)
    assert page.cell("draft-qty").startswith(f"6 {other} = 18 {base} (1 {other} = 3 {base})")
    differs = page.cell("draft-unit-differs")
    assert f"문서에는 {base}, 사람이 고른 단위는 {other}입니다." in differs
    assert page.cell("draft-list-price") == f"단가표 100원 / {other}"
    assert not page.find("b") + page.find("i") + page.find("u")
    assert [e for e in page.find("script") if e.text] == []


# --- the customer's name ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("head", "written", "registered", "differs"),
    [
        ({}, "예시기계", "예시기계", False),
        ({"buyer_name": read(" 예시기계  ")}, "예시기계", "예시기계", False),
        ({"buyer_name": read("예시기게")}, "예시기게", "예시기계", True),
        ({"buyer_name": unreadable()}, "읽은 값 없음", "예시기계", False),
        ({"buyer_biz_no": unreadable()}, "예시기계", "찾은 고객 없음", False),
        ({"buyer_biz_no": read(UNREGISTERED)}, "예시기계", "찾은 고객 없음", False),
        # Registered, but as a supplier only: S2 finds no customer.
        ({"buyer_biz_no": read(B)}, "예시기계", "찾은 고객 없음", False),
    ],
)
def test_the_registered_name_beside_the_one_on_the_document(
    app_db: Path, head: dict[str, Field], written: str, registered: str, differs: bool
) -> None:
    load_master(outbound_world(), initial())
    document = an_order(priced_line("24", "1000"), **head)
    page = open_review(reviewer(), document.pk)
    assert page.cell("customer-written") == written
    assert page.cell("customer-registered") == registered
    assert page.has_cell("customer-differs") is differs


def test_a_name_that_differs_changes_no_result(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    document = an_order(priced_line("24", "1000"), buyer_name=read("예시기게"))
    page = open_review(client, document.pk)
    assert "상호가 다름" in page.cell("customer-differs")
    assert page.cell("summary") == "어긋난 곳 없음 (clean)"
    assert page.cell("result", data_rule="S2") == "일치 (MATCH)"
    # An inbound document has no such table.
    assert page.find("table", id="customer")
    assert not open_review(client, read_note(note(10, "TS-C1")).pk).find("table", id="customer")


# --- choices ---------------------------------------------------------------------------------


def test_the_item_and_the_unit_are_chosen_on_the_screen(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    # Neither code nor unit is known; name and spec are EX-100's, so it is the candidate.
    document = an_order(priced_line("2", "12000", code="X-1", unit="통"))
    page = open_review(client, document.pk)
    assert page.cell("summary") == "승인할 수 없음 (blocked)"
    offered = page.options(kind="item", target="p1-1")
    assert offered == [("후보", ["EX-100"]), ("그 밖의 품목", ["EX-200", "EX-300"])]
    # Before the item is settled no unit is offered as the item's.
    assert [label for label, _ in page.options(kind="unit", target="p1-1")] == ["그 밖의 단위"]
    form = page.form("/choice/", kind="item") | {"value": "EX-100"}
    assert send(client, document, "choice", form)[0] == 302
    page = open_review(client, document.pk)
    assert page.cell("result", data_rule="S5") == "일치 (MATCH)"
    assert page.cell("result", data_rule="S7") == "사람이 판단 (HUMAN)"
    assert page.form("/choice/", kind="item")["value"] == "EX-100"
    assert page.options(kind="unit", target="p1-1")[0] == ("이 품목의 단위", ["EA", "BOX"])
    form = page.form("/choice/", kind="unit") | {"value": "BOX"}
    assert send(client, document, "choice", form)[0] == 302
    page = open_review(client, document.pk)
    assert page.cell("result", data_rule="S7") == "일치 (MATCH)"
    assert page.cell("result", data_rule="S9") == "일치 (MATCH)"  # 12,000 / 12 = 1,000
    assert page.cell("summary") == "어긋난 곳 없음 (clean)"
    kinds = {f.fields["kind"] for f in page.forms() if f.action.endswith("/choice/")}
    assert kinds == {"item", "unit"}
    assert send(client, document, "approve", page.form("/approve/"))[0] == 302
    page = open_review(client, document.pk)
    assert page.cell("status") == "승인"
    assert {f.action for f in page.forms()} == {"/logout/"}


# --- the words -------------------------------------------------------------------------------

EVERY_STATE: Final[dict[str, ExtractionResult]] = {
    "clean": customer_order([priced_line("60", "1000")]),
    "needs_review": customer_order(
        [priced_line("60", "1100"), priced_line("5", "9", index=2, code="EX-300")]
    ),
    "blocked": customer_order(
        [priced_line("0", "1000", code="km100"), priced_line("5", "9", index=2, unit="통")],
        buyer_biz_no=unreadable(),
    ),
    "no lines": customer_order([]),
}


@pytest.mark.parametrize("name", EVERY_STATE)
def test_an_order_is_not_spoken_of_as_a_delivery(app_db: Path, name: str) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    document = read_note(EVERY_STATE[name])

    def look() -> Page:
        page = open_review(client, document.pk)
        assert page.cell("flow") == "수주"
        text = words_of(page)
        assert not [word for word in (*INBOUND_WORDS, *ORDER_WORDS) if word in text]
        assert not [f for f in page.forms() if f.action.endswith("/confirmed-qty/")]
        # The sender of the order is the buyer on it, and the customer.
        assert "발주한 쪽 상호" in text
        assert "문서 번호(발주번호)" in text  # an order's own number is its document number
        assert "받는 쪽" not in text
        return page

    page = look()
    if name in {"clean", "needs_review"}:
        means = page.cell("approve-means")
        assert "수주 등록 초안(CSV)으로 내보낼 수 있습니다" in means
        assert "재고나 발주의 수량도 바뀌지 않습니다" in means
        approve_now(document, REASON)
        assert "이 문서 내려받기 (CSV)" in look().cell("export")
    else:
        assert not page.has_cell("approve-means")
        assert "고객의 주문을 거절한다는 뜻이 아닙니다" in words_of(page)
        hold_now(document)
        assert not look().has_cell("export")


def test_an_inbound_screen_keeps_its_words(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    page = open_review(reviewer(), read_note(note(10, "TS-W1")).pk)
    text = words_of(page)
    assert all(word in text for word in (*INBOUND_WORDS[:3], *ORDER_WORDS))
    assert "받는 쪽 상호" in text
    for name in ("rule-note", "reason-note", "approve-means", "list-price", "no-list-price"):
        assert not page.has_cell(name)


def test_every_outbound_rule_and_reason_is_explained() -> None:
    assert set(OUTBOUND_RULE_NOTES) == set(OUTBOUND_RULES)
    # Something can be done about every blocking one.
    blocking = {key for key in OUTBOUND_REASON_NOTES if isinstance(key[0], BlockingCode)}
    assert set(OUTBOUND_REASON_TODOS) == blocking
    # Why it is there asks for nothing: it stays on a decided document.
    assert not [text for text in OUTBOUND_REASON_NOTES.values() if "주세요" in text]
    # 5.7, the outbound conditions. S5 and S7 are never MISMATCH, S2 other than MATCH blocks.
    assert set(OUTBOUND_REASON_NOTES) == {
        (BlockingCode.NO_LINES, None),
        (BlockingCode.HUMAN_UNRESOLVED, RuleId.S5),
        (BlockingCode.HUMAN_UNRESOLVED, RuleId.S7),
        (BlockingCode.CUSTOMER_NOT_MATCHED, RuleId.S2),
        (BlockingCode.QTY_UNREADABLE_OR_ZERO, None),
        (ReviewCode.MISMATCH, RuleId.S1),
        (ReviewCode.MISMATCH, RuleId.S9),
        (ReviewCode.MISMATCH, RuleId.S10),
        (ReviewCode.HUMAN, RuleId.S9),
        (ReviewCode.HUMAN, RuleId.S10),
        (ReviewCode.CHECK_FAILED, None),
        (ReviewCode.NEEDS_CHECK, None),
    }


@pytest.mark.parametrize(
    "result",
    [
        *EVERY_STATE.values(),
        customer_order(  # not to us; the sum does not add up; a covered place
            [priced_line("60", "1000", amount=read("1"))],
            supplier_biz_no=read(UNREGISTERED),
            delivery_place=unreadable(),
        ),
    ],
)
def test_each_reason_on_the_screen_has_its_explanation(
    app_db: Path, result: ExtractionResult
) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    first, again = read_note(result), read_note(result)  # the second: S10 where it can be
    for document in (first, again):
        page = open_review(client, document.pk)
        found = review_view(document.pk).reconcile
        assert found is not None
        reasons = [*found.summary.blocking, *found.summary.review_reasons]
        assert len(page.find(data_cell="reason-note")) == len(reasons)
        rules = [*found.header_rules, *found.line_rules]
        assert len(page.find(data_cell="rule-note")) == len(rules)


def _summaries_of_every_reason(route: Route) -> list[Summary]:
    """Summaries that name every reason code there is: the blocking ones and the others."""
    rules = {
        BlockingCode.HUMAN_UNRESOLVED: [RuleId.S5, RuleId.S7]
        if route is Route.OUTBOUND
        else [RuleId.R3, RuleId.R5, RuleId.R6, RuleId.R7],
        BlockingCode.PO_NOT_MATCHED: [RuleId.R3],
        BlockingCode.LINE_NOT_LINKED: [RuleId.R6],
        BlockingCode.CUSTOMER_NOT_MATCHED: [RuleId.S2],
        ReviewCode.MISMATCH: [RuleId.S1, RuleId.S9, RuleId.S10]
        if route is Route.OUTBOUND
        else [RuleId.R1, RuleId.R8, RuleId.R9, RuleId.R10],
        ReviewCode.HUMAN: [RuleId.S9, RuleId.S10]
        if route is Route.OUTBOUND
        else [RuleId.R8, RuleId.R10],
    }
    of_line = {
        *(RuleId.R5, RuleId.R6, RuleId.R7, RuleId.R8, RuleId.R9, RuleId.S5, RuleId.S7, RuleId.S9)
    }
    line_codes = {
        BlockingCode.CONFIRMED_QTY_EMPTY,
        BlockingCode.QTY_UNREADABLE_OR_ZERO,
        ReviewCode.CONFIRMED_QTY_DIFFERS,
    }

    def items(code: BlockingCode | ReviewCode) -> list[tuple[RuleId | None, str | None]]:
        found: list[RuleId | None] = [*rules.get(code, [])] or [None]
        pairs = [(r, "p1-1" if r in of_line or code in line_codes else None) for r in found]
        return sorted(pairs, key=lambda pair: pair[1] is not None)

    # not_target belongs to a document of no route (K26), which shows its own screen.
    blocking = [
        BlockingReason(code=code, rule=rule, line_id=line_id)
        for code in BlockingCode
        if code is not BlockingCode.NOT_TARGET
        for rule, line_id in items(code)
    ]
    review = [
        ReviewReason(code=code, rule=rule, line_id=line_id)
        for code in ReviewCode
        for rule, line_id in items(code)
    ]
    return [
        Summary(state=SummaryState.BLOCKED, blocking=blocking, review_reasons=[]),
        Summary(state=SummaryState.NEEDS_REVIEW, blocking=[], review_reasons=review),
    ]


ACTIONS: Final = ("주세요", "고르세요", "고를 수 있습니다")
"""How the screens ask for something, or say it can be done."""


@pytest.mark.parametrize("route", [Route.INBOUND, Route.OUTBOUND])
@pytest.mark.parametrize("status", [DocStatus.HELD, DocStatus.APPROVED])
def test_a_decided_document_asks_for_nothing(app_db: Path, route: Route, status: DocStatus) -> None:
    """Every reason code of 5.7 on a decided document: the reason is there, and nothing a
    person cannot do any more. (Such a decision is made by hand; ``approve`` refuses some.)"""
    load_master(outbound_world(), initial())
    client = reviewer()
    seen: set[str] = set()
    for which in (0, 1):
        if route is Route.INBOUND:
            document = read_note(note(10, f"TS-A{which}"))
        else:
            document = an_order(priced_line("24", "1000"), buyer_name=read("예시기게"))
        summary = _summaries_of_every_reason(route)[which]
        result = review_view(document.pk).reconcile
        assert result is not None
        result = type(result).model_validate(
            result.model_dump(mode="json") | {"summary": summary.model_dump(mode="json")}
        )
        result = result.model_copy(update={"digest": result_digest(result)})
        snapshot = DecisionSnapshot.objects.create(
            document=document, result_json=result.model_dump_json(), digest=result.digest
        )
        kind = EventType.HELD if status is DocStatus.HELD else EventType.APPROVED
        Event.objects.create(
            actor="tester",
            document=document,
            type=kind.value,
            from_status=DocStatus.REVIEW.value,
            to_status=status.value,
            snapshot=snapshot,
        )
        Document.objects.filter(pk=document.pk).update(status=status.value)
        page = open_review(client, document.pk)
        reasons: list[tuple[BlockingCode | ReviewCode, RuleId | None]] = [
            *((reason.code, reason.rule) for reason in summary.blocking),
            *((reason.code, reason.rule) for reason in summary.review_reasons),
        ]
        shown = [e.attrs["data-reason"] for e in page.find("li") if "data-reason" in e.attrs]
        assert shown == [code.value for code, _ in reasons]
        seen |= set(shown)
        text = words_of(page)
        assert not [word for word in ACTIONS if word in text]
        assert not page.has_cell("reason-todo")
        if route is Route.OUTBOUND:
            for key in reasons:
                assert OUTBOUND_REASON_NOTES.get(key, "") in text
    codes = {code.value for code in (*BlockingCode, *ReviewCode)}
    assert seen == codes - {BlockingCode.NOT_TARGET.value}


@pytest.mark.parametrize(
    ("line", "head", "todo"),
    [
        (None, {}, OUTBOUND_REASON_TODOS[(BlockingCode.NO_LINES, None)]),
        (
            priced_line("5", "9", code="X"),
            {},
            OUTBOUND_REASON_TODOS[(BlockingCode.HUMAN_UNRESOLVED, RuleId.S5)],
        ),
        (
            priced_line("5", "9", unit="통"),
            {},
            OUTBOUND_REASON_TODOS[(BlockingCode.HUMAN_UNRESOLVED, RuleId.S7)],
        ),
        (
            priced_line("5", "9"),
            {"buyer_biz_no": unreadable()},
            OUTBOUND_REASON_TODOS[(BlockingCode.CUSTOMER_NOT_MATCHED, RuleId.S2)],
        ),
        (
            priced_line("0", "9"),
            {},
            OUTBOUND_REASON_TODOS[(BlockingCode.QTY_UNREADABLE_OR_ZERO, None)],
        ),
    ],
)
def test_under_review_the_reason_says_what_to_do(
    app_db: Path, line: Line | None, head: dict[str, Field], todo: str
) -> None:
    load_master(outbound_world(), initial())
    document = an_order(*([] if line is None else [line]), **head)
    page = open_review(reviewer(), document.pk)
    assert page.cell("reason-todo") == todo


# --- leftovers of a time the document was inbound --------------------------------------------


@pytest.mark.parametrize("po", ["PO-1", "PO-NONE"])
def test_an_order_that_was_inbound_opens_with_what_is_left(app_db: Path, po: str) -> None:
    """A note with an order, a line of it and a quantity chosen, then called an order (the
    screens do this by a re-read, which leaves them behind; ``run-case`` can choose it)."""
    load_master(outbound_world(), initial())
    client = reviewer()
    fields = {"supplier_biz_no": read("1058123456"), "buyer_biz_no": read(K2)}
    result = customer_order([priced_line("24", "1000")], **fields)
    document = read_note(result.model_copy(update={"doc_type": note(1, "x").doc_type}))
    assert open_review(client, document.pk).cell("flow") == "입고"
    write_choice(document.pk, ChoiceKind.PO, "doc", po, extraction_version=1, actor="t")
    write_choice(document.pk, ChoiceKind.PO_LINE, "p1-1", "PO-1#1", extraction_version=1, actor="t")
    write_confirmed_qty(document.pk, "p1-1", 7, extraction_version=1, actor="t")
    write_choice(
        document.pk, ChoiceKind.DOC_TYPE, "doc", "purchase_order", extraction_version=1, actor="t"
    )

    def look() -> Page:
        page = open_review(client, document.pk)
        assert page.cell("flow") == "수주"
        (listed,) = page.find("ul", id="choices")
        items = [" ".join(e.text.split()) for e in page.find("li") if e.parent is listed]
        wanted = (
            f"발주: {po} (수주의 판정에는 쓰이지 않습니다)"
            if po == "PO-1"
            else f"발주: {po} 무효가 된 선택"
        )
        assert items == [
            wanted,
            "발주 줄 (줄 p1-1): PO-1#1 무효가 된 선택",
            "문서 종류: 발주서",
        ]
        invalid = [e.attrs["data-invalid"] for e in page.find("li") if "data-invalid" in e.attrs]
        assert invalid == (["po_line"] if po == "PO-1" else ["po", "po_line"])
        text = words_of(page)
        assert not [word for word in INBOUND_WORDS if word in text]
        assert not page.has_cell("confirmed")
        assert client.get("/").status_code == 200
        return page

    look()
    approve_now(document, REASON)
    look()
    assert Allocation.objects.count() == 0
    content = review_screen(document.pk).content
    assert content is not None
    assert content.order is None
    assert Choice.objects.count() == 3


# --- T-APR 5 on the screen, and what a refusal says ------------------------------------------


def test_tapr5_a_blocked_order_has_no_approve_form(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    document = an_order(priced_line("0", "1000"))
    page = open_review(client, document.pk)
    assert page.cell("summary") == "승인할 수 없음 (blocked)"
    assert not [f for f in page.forms() if f.action.endswith("/approve/")]
    assert [f for f in page.forms() if f.action.endswith("/hold/")]
    before = state(document)
    screen = review_screen(document.pk)
    fields = {
        "row_version": str(screen.row_version),
        "digest": str(screen.digest),
        "reason": REASON,
    }
    assert send(client, document, "approve", fields)[0] == 400
    assert state(document) == before


def test_tapr5_an_order_that_needs_review_needs_a_reason(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    document = an_order(priced_line("24", "1100"))
    page = open_review(client, document.pk)
    assert page.cell("summary") == "사유를 적어야 승인됨 (needs_review)"
    reason = page.find("textarea", name="reason")[0]  # the approval's comes first
    assert "required" in reason.attrs
    before = state(document)
    status, refused = send(client, document, "approve", page.form("/approve/") | {"reason": " "})
    assert status == 400
    assert refused is not None
    assert "사유를 적어야 승인됩니다" in words_of(refused)
    assert state(document) == before
    assert send(client, document, "approve", page.form("/approve/") | {"reason": REASON})[0] == 302
    assert open_review(client, document.pk).cell("reason") == REASON
    # Asked again: nothing new, and nothing is said about a ledger.
    status, again = send(client, document, "approve", page.form("/approve/") | {"reason": REASON})
    assert status == 200
    assert again is not None
    assert "이미 승인된 문서입니다. 아무것도 바뀌지 않았습니다." in words_of(again)


def test_an_order_approved_from_a_screen_older_than_its_copy(app_db: Path) -> None:
    """The digest changed because the same order was approved meanwhile. The answer names what
    an order is compared with."""
    load_master(outbound_world(), initial())
    client = reviewer()
    lines = [priced_line("60", "1000")]
    document = read_note(customer_order(lines))
    old = open_review(client, document.pk).form("/approve/")
    approve_now(read_note(customer_order(lines)), REASON)
    status, page = send(client, document, "approve", old | {"reason": REASON})
    assert status == 409
    assert page is not None
    text = words_of(page)
    assert "대조에 쓰이는 값이 바뀌었습니다" in text
    assert "같은 고객의 문서" in text
    assert not [word for word in INBOUND_WORDS if word in text]
    assert page.cell("result", data_rule="S10") == "사람이 판단 (HUMAN)"
