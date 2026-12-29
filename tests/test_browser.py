"""The screens in a real browser (T-E2E 1 to 6, ``docs/WEB.md``): Chromium against
``manage.py runserver`` and ``manage.py worker``, with the replay extractor and its stored
answers.

The six demonstration scenes (``data/demo/scene-1..6``, the last one a customer's order) are
done by the screens alone, from the login to the approval or the hold: their steps are read from
the scene's file and their pages uploaded as images. Asserted is what plan 7's sentence for each
scene says, in the texts a person sees. ``tests/test_demo_scenes.py`` runs the same scenes
through ``mda run-case``.

Every visit also checks that there was no error on the console (a violation of the content
security policy is one), no request to anywhere but the server, and no screen wider than
1,280 pixels. The last screen of each scene is kept as a picture in the test's temporary
folder.
"""

import csv
import io
import re
import threading
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Final

import pytest
from mdcontract.case import CaseInput, ChooseStep, EditStep, HoldStep, InitialState
from playwright.sync_api import Error, expect

from mda.case_files import WORLD_FILE, read_world_file, read_yaml
from mda.master import load_master
from mda.models import ConfirmedQty, FieldEdit
from tests.browser_support import Step, Visitor, browsing, visit, words, worker
from tests.case_builders import page, read_given
from tests.extraction_builders import extraction, header, line, read
from tests.ledger_builders import approve_now, initial, note, read_note
from tests.reconcile_builders import customer_order, outbound_world, priced_line, world
from tests.test_web_process import REPO_ROOT

pytestmark = pytest.mark.browser

LEVELS: Final = pytest.mark.parametrize("level", ["clean", "scan"])


def _case(name: str) -> CaseInput:
    path = REPO_ROOT / "data" / "demo" / name / "case_input.yaml"
    return CaseInput.model_validate(read_yaml(path))


def _scene(name: str) -> list[Step]:
    """Load the master data with the scene's initial state; its steps."""
    case = _case(name)
    load_master(read_world_file(WORLD_FILE), case.initial_state)
    return list(case.steps)


def _picture(visitor: Visitor, folder: Path, name: str) -> None:
    visitor.page.screenshot(path=folder / f"{name}-{visitor.level}.png", full_page=True)


@LEVELS
def test_te2e1_the_rest_of_an_order(app_db: Path, tmp_path: Path, level: str) -> None:
    # Of 100 ordered, the note of 60 is approved; then the note of 40 matches the 40 left.
    first, approve_first, second, approve_second = _scene("scene-1")
    with worker(app_db), visit(app_db, level) as visitor:
        visitor.do(first)
        (line_id,) = visitor.line_ids()
        here = f"#line-{line_id}"
        assert visitor.value(f"line:{line_id}.qty") == "60"
        assert visitor.cell("ordered", here) == "100 EA"
        visitor.do(approve_first)
        assert visitor.cell("status") == "승인"
        visitor.do(second)
        (line_id,) = visitor.line_ids()
        here = f"#line-{line_id}"
        assert visitor.value(f"line:{line_id}.qty") == "40"
        assert visitor.cell("allocated", here) == "60 EA"
        assert visitor.cell("remaining", here) == "40 EA"
        assert visitor.result("R8", line_id) == "일치 (MATCH)"
        visitor.do(approve_second)
        assert visitor.cell("status") == "승인"
        _picture(visitor, tmp_path, "scene-1")


def _details(visitor: Visitor, code: str, line_id: str) -> list[str]:
    """What a rule's last column says, piece by piece."""
    return words(visitor.rule(code, line_id).locator("td").last).split(" / ")


def _in_base_units(visitor: Visitor, line_id: str, initial_state: InitialState) -> None:
    """The line's quantity and price in base units, worked out here: from the quantity, the
    price and the unit on the document, and the conversions of the world file."""
    here = f"#line-{line_id}"
    number, line_no = visitor.cell("po-line", here).split("#")
    (ordered,) = [
        line
        for order in initial_state.purchase_orders
        if order.number == number
        for line in order.lines
        if str(line.line_no) == line_no
    ]
    world_file = read_world_file(WORLD_FILE)
    (base,) = [item.base_unit for item in world_file.items if item.code == ordered.item]
    per_base = {
        c.unit: Fraction(c.per_base) for c in world_file.pack_conversions if c.item == ordered.item
    }
    unit = visitor.value(f"line:{line_id}.unit")
    quantity = Fraction(visitor.value(f"line:{line_id}.qty")) * per_base[unit]
    price = Fraction(visitor.value(f"line:{line_id}.unit_price")) / per_base[unit]
    left = (Fraction(ordered.qty) - Fraction(ordered.initial_received_qty)) * per_base[ordered.unit]
    assert visitor.cell("confirmed-base", here) == f"기본 단위로 {quantity} {base}"
    r8 = _details(visitor, "R8", line_id)
    assert f"명세서 수량 기준 남은 수량 {left} {base}" in r8
    assert f"명세서 수량 기준 남는 수량 {max(left - quantity, Fraction(0))} {base}" in r8
    assert f"명세서 수량 기준 초과분 {max(quantity - left, Fraction(0))} {base}" in r8
    r9 = _details(visitor, "R9", line_id)
    assert f"문서의 기본 단위당 단가 {price}" in r9
    order_price = Fraction(ordered.unit_price) / per_base[ordered.unit]
    assert f"기준의 기본 단위당 단가 {order_price}" in r9


@LEVELS
def test_te2e2_boxes_against_pieces(app_db: Path, tmp_path: Path, level: str) -> None:
    # A line whose unit is not its order line's is converted and matches.
    process, approve = _scene("scene-2")
    with worker(app_db), visit(app_db, level) as visitor:
        visitor.do(process)
        converted = [
            line_id
            for line_id in visitor.line_ids()
            if visitor.value(f"line:{line_id}.unit")
            != visitor.cell("ordered", f"#line-{line_id}").split()[-1]
        ]
        assert converted
        for line_id in converted:
            assert visitor.result("R7", line_id) == "일치 (MATCH)"
            assert "환산 환산함" in _details(visitor, "R7", line_id)
        for line_id in visitor.line_ids():
            _in_base_units(visitor, line_id, _case("scene-2").initial_state)
        visitor.do(approve)
        assert visitor.cell("status") == "승인"
        _picture(visitor, tmp_path, "scene-2")


@LEVELS
def test_te2e3_an_amount_fixed_then_approved(app_db: Path, tmp_path: Path, level: str) -> None:
    # The amount does not add up, so the line is pointed out; it is fixed and approved.
    process, edit, approve = _scene("scene-3")
    assert isinstance(edit, EditStep)
    line_id = edit.path.split(".")[0].removeprefix("line:")
    with worker(app_db), visit(app_db, level) as visitor:
        visitor.do(process)
        assert visitor.result("C1", line_id) == "실패 (fail)"
        assert f"줄 {line_id}: 검산 실패" in visitor.reasons()
        visitor.do(edit)
        assert visitor.cell("edit", f'[data-path="{edit.path}"]') == f"{edit.value} 사람이 고침"
        assert visitor.result("C1", line_id) == "통과 (pass)"
        assert f"줄 {line_id}: 검산 실패" not in visitor.reasons()
        visitor.do(approve)
        assert visitor.cell("status") == "승인"
        _picture(visitor, tmp_path, "scene-3")


@LEVELS
def test_te2e4_the_same_note_again_is_caught(app_db: Path, tmp_path: Path, level: str) -> None:
    process, approve, again, hold = _scene("scene-4")
    assert isinstance(hold, HoldStep)
    with worker(app_db), visit(app_db, level) as visitor:
        visitor.do(process)
        assert visitor.result("R10") == "일치 (MATCH)"  # nothing before it
        visitor.do(approve)
        assert visitor.cell("status") == "승인"
        visitor.do(again)
        assert visitor.result("R10") == "불일치 (MISMATCH)"  # the same file
        assert [text for text in visitor.reasons() if text.endswith("(R10 중복)")]
        visitor.do(hold)
        assert visitor.cell("status") == "보류"
        assert visitor.cell("reason") == hold.reason
        _picture(visitor, tmp_path, "scene-4")


@LEVELS
def test_te2e5_the_order_chosen_from_the_candidates(
    app_db: Path, tmp_path: Path, level: str
) -> None:
    process, choose, approve = _scene("scene-5")
    assert isinstance(choose, ChooseStep)
    with worker(app_db), visit(app_db, level) as visitor:
        visitor.do(process)
        assert visitor.result("R3") == "사람이 판단 (HUMAN)"
        offered = visitor.page.locator('#header optgroup[label="후보"] option').all_text_contents()
        # ``do`` picks the order by this text, not by the value behind it.
        assert [text for text in offered if text.split()[0] == choose.value]
        visitor.do(choose)
        assert visitor.result("R3") == "일치 (MATCH)"
        assert "사람이 고름" in words(visitor.rule("R3"))
        assert visitor.cell("order").startswith(f"발주 {choose.value}: ")
        for line_id in visitor.line_ids():
            assert visitor.cell("po-line", f"#line-{line_id}").startswith(f"{choose.value}#")
        visitor.do(approve)
        assert visitor.cell("status") == "승인"
        _picture(visitor, tmp_path, "scene-5")


def _downloaded(visitor: Visitor, name: str) -> list[dict[str, str]]:
    """The rows of the CSV behind the link to ``name`` on the screen that is open."""
    with visitor.page.expect_download() as download:
        visitor.page.locator(f'a[href^="/export/{name}"]').click()
    assert download.value.suggested_filename == name
    text = Path(download.value.path()).read_bytes().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def _shown(visitor: Visitor, path: str) -> str:
    """The normalized value of a field, empty where the document has none."""
    cell = visitor.page.locator(f'[data-path="{path}"] [data-cell="value"]')
    return "" if cell.locator(".none").count() else words(cell)


DRAFT_QTY: Final = re.compile(
    r"(?P<qty>[0-9.]+) (?P<unit>[^ ]+)"
    r"(?: = (?P<qty_base>[0-9.]+) (?P<base_unit>[^ ]+) \(1 [^ ]+ = [0-9.]+ [^ ]+\))?"
)
DRAFT_PRICE: Final = re.compile(r"단가표 (?P<price>[0-9.]+)원 / (?P<unit>[^ ]+)(?: \(.*\))?")


def _order_rows(visitor: Visitor) -> list[dict[str, str]]:
    """What the CSV has to say of the order on the screen, read from its texts alone: the
    fields, and "초안에 나갈 값" of each line."""
    header = {
        "doc_number": "doc_number",
        "issue_date": "issue_date",
        "customer_biz_no": "buyer_biz_no",
        "customer_name": "buyer_name",
        "due_date": "due_date",
        "delivery_place": "delivery_place",
    }
    of_line = {
        "customer_item_code": "item_code",
        "item_name": "item_name",
        "spec": "spec",
        "doc_unit_price": "unit_price",
        "amount": "amount",
    }
    rows = []
    for number, line_id in enumerate(visitor.line_ids(), 1):
        here = f"#line-{line_id}"
        (item,) = _details(visitor, "S5", line_id)
        quantity = DRAFT_QTY.match(visitor.cell("draft-qty", here))
        assert quantity is not None
        price = visitor.cell("draft-list-price", here)
        priced = DRAFT_PRICE.fullmatch(price)
        assert (priced is None) is price.startswith("빈칸")
        assert priced is None or priced["unit"] == quantity["unit"]
        row = {name: _shown(visitor, f"header.{path}") for name, path in header.items()}
        row |= {name: _shown(visitor, f"line:{line_id}.{path}") for name, path in of_line.items()}
        row |= {
            "line_no": str(number),
            "item_code": item.removeprefix("품목 "),
            "qty": quantity["qty"],
            "unit": quantity["unit"],
            "qty_base": quantity["qty_base"] or quantity["qty"],
            "base_unit": quantity["base_unit"] or quantity["unit"],
            "list_unit_price": "" if priced is None else priced["price"],
        }
        rows.append(row)
    return rows


SCENE_6: Final = [
    {
        "customer_item_code": "DJ-JIG-A",
        "qty": "4",
        "unit": "SET",
        "doc_unit_price": "55643",
        "amount": "222572",
    },
    {
        "customer_item_code": "AS-5501",
        "qty": "10",
        "unit": "SET",
        "doc_unit_price": "26800",
        "amount": "268000",
    },
]
"""The two lines printed on scene 6's page image (``data/dev/h8jzv``), read by eye: 55,643 and
26,800 won a SET."""


def _written_out(rows: list[dict[str, str]]) -> None:
    """The rows against what is not of the application: the page read by eye, and the price
    lists in the scene's own file (whose unit is the lines' own)."""
    assert [{name: row[name] for name in SCENE_6[0]} for row in rows] == SCENE_6
    lists = {
        (entry.partner, entry.item, entry.unit): entry.unit_price
        for entry in _case("scene-6").initial_state.price_lists
    }
    assert len(lists) == len(rows)
    prices = [lists[(row["customer_biz_no"], row["item_code"], row["unit"])] for row in rows]
    assert [row["list_unit_price"] for row in rows] == prices == ["55643", "26800"]
    assert [row["line_no"] for row in rows] == ["1", "2"]


@LEVELS
def test_te2e6_an_order_becomes_a_draft(app_db: Path, tmp_path: Path, level: str) -> None:
    # A customer's order is read, approved and exported as a draft of an order to register.
    process, approve = _scene("scene-6")
    with worker(app_db), visit(app_db, level) as visitor:
        visitor.do(process)
        assert visitor.cell("flow") == "수주"
        assert visitor.cell("summary") == "어긋난 곳 없음 (clean)"
        registered = visitor.cell("customer-registered")
        assert visitor.cell("customer-written") == registered
        line_ids = visitor.line_ids()
        assert line_ids
        for line_id in line_ids:
            assert visitor.result("S9", line_id) == "일치 (MATCH)"
        before = _order_rows(visitor)
        _written_out(before)
        assert not visitor.page.locator('a[href^="/export/outbound.csv"]').count()
        visitor.do(approve)
        assert visitor.cell("status") == "승인"
        assert _order_rows(visitor) == before
        rows = _downloaded(visitor, "outbound.csv")
        shared = [{name: row[name] for name in before[0]} for row in rows]
        assert shared == before
        _written_out(rows)
        number = visitor.page.url.removeprefix(f"{visitor.base}/documents/").removesuffix("/")
        assert [row["doc_id"] for row in rows] == [number] * len(rows)
        assert set(rows[0]) - set(before[0]) == {
            "doc_id",
            "summary_state",
            "review_reasons",
            "approve_reason",
            "approved_by",
            "approved_at",
        }
        for row in rows:
            assert row["customer_name"] == registered
            assert (row["summary_state"], row["review_reasons"], row["approve_reason"]) == (
                "clean",
                "",
                "",
            )
            assert row["approved_by"] == visitor.cell("actor")
            assert row["approved_at"].replace("T", " ") == visitor.cell("decided-at") + "+09:00"
        _picture(visitor, tmp_path, "scene-6")
        visitor.open("/")
        assert _downloaded(visitor, "outbound.csv") == rows


def test_an_order_that_needs_a_reason(app_db: Path, tmp_path: Path) -> None:
    """The screen of an order with something to look at: a name read wrong, a price that is not
    the price list's (which is per BOX), and an item without a price list row."""
    load_master(outbound_world(), initial())
    order = customer_order(
        [
            priced_line("24", "950", code="KM-100"),
            priced_line("5", "50", index=2, code="EX-300"),
        ],
        issue_date=read("2026-06-30"),
        buyer_name=read("예시기게"),
        supply_amount=read("23050"),
        tax_amount=read("2305"),
        total_amount=read("25355"),
    )
    document = read_note(order)
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        assert visitor.cell("summary") == "사유를 적어야 승인됨 (needs_review)"
        assert "상호가 다름" in visitor.cell("customer-differs")
        assert visitor.cell("list-base-price", "#line-p1-1") == "900원 / EA"
        assert "단가표 줄이 없습니다" in visitor.cell("no-list-price", "#line-p1-2")
        _picture(visitor, tmp_path, "order-needs-review")
        reason = visitor.page.locator('#approve [name="reason"]')
        reason.fill("단가를 고객과 확인했다")
        visitor.press(visitor.page.locator("#approve").get_by_role("button", name="승인"))
        assert visitor.cell("status") == "승인"
        rows = _downloaded(visitor, "outbound.csv")
        assert [row["list_unit_price"] for row in rows] == ["900", ""]
        assert {row["approve_reason"] for row in rows} == {"단가를 고객과 확인했다"}


def test_an_order_whose_unit_was_chosen(app_db: Path, tmp_path: Path) -> None:
    """24 of an unknown unit, called BOX by a person: what goes into the draft is on the screen
    before the approval, after it, and in the file."""
    load_master(outbound_world(), initial())
    line = priced_line("24", "12000", code="KM-100", unit="통")
    amounts = {"supply_amount": "288000", "tax_amount": "28800", "total_amount": "316800"}
    order = customer_order([line], **{name: read(text) for name, text in amounts.items()})
    document = read_note(order)
    here = "#line-p1-1"
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        assert visitor.cell("draft-qty", here) == "아직 정해지지 않았습니다: 단위"
        unit = visitor.page.locator('form:has(input[name="kind"][value="unit"])')
        unit.locator("select").select_option("BOX")
        visitor.press(unit.get_by_role("button", name="고르기"))
        assert visitor.cell("draft-qty", here) == (
            "24 BOX = 288 EA (1 BOX = 12 EA) 단위가 다름 문서에는 통, 사람이 고른 단위는 BOX입니다."
        )
        assert visitor.cell("draft-list-price", here) == "단가표 12000원 / BOX"
        _picture(visitor, tmp_path, "order-unit-chosen")
        before = _order_rows(visitor)
        visitor.press(visitor.page.locator("#approve").get_by_role("button", name="승인"))
        assert _order_rows(visitor) == before
        rows = _downloaded(visitor, "outbound.csv")
        assert [{name: row[name] for name in before[0]} for row in rows] == before
        (row,) = rows
        wanted = {"qty": "24", "unit": "BOX", "qty_base": "288", "list_unit_price": "12000"}
        assert {name: row[name] for name in wanted} == wanted


# --- what only a browser does -----------------------------------------------------------------


def test_the_pages_turn_and_zoom(app_db: Path) -> None:
    load_master(world(), initial())
    two = extraction(header(), [line(1, 1), line(2, 1)])
    # A line of page 2 whose evidence is on page 2.
    document = read_given(two, pages=[page(1), page(2)])
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        view = visitor.page
        first, second = view.locator("#page-1"), view.locator("#page-2")
        position = view.locator("[data-position]")

        def shows(number: int) -> None:
            expect(position).to_have_text(f"{number} / 2쪽")
            expect(first).to_be_visible(visible=number == 1)
            expect(second).to_be_visible(visible=number == 2)

        shows(1)
        view.get_by_role("button", name="뒤쪽").click()
        shows(2)
        view.get_by_role("button", name="뒤쪽").click()  # the last one
        shows(2)
        view.get_by_role("button", name="앞쪽").click()
        shows(1)
        view.locator('#line-p2-1 h3 a[href="#page-2"]').click()
        shows(2)

        image = second.locator("img")

        def width() -> float:
            box = image.bounding_box()
            assert box is not None
            return box["width"]

        before = width()
        view.get_by_role("button", name="크게").click()
        assert width() == pytest.approx(before * 1.5, rel=0.02)
        visitor.look()  # it scrolls in its own box
        view.get_by_role("button", name="작게").click()
        assert width() == pytest.approx(before, rel=0.02)


NOTES: Final = (
    "첫 줄\n둘째 줄",
    "첫 줄\r\n둘째 줄",
    "하나\r둘\r\n\r\n셋\n",
    "\n앞이 빈 줄",
    "\r\n앞이 빈 줄",
    "끝이 빈 줄\n\n",
)


def test_a_note_of_several_lines_sent_back_unchanged(app_db: Path) -> None:
    """What ``tests/web_support.py`` does by the rules of HTML, done by a browser: "고치기"
    without a change stores the text to the letter."""
    load_master(world(), initial())
    documents = [
        read_note(
            extraction(
                header(doc_number=read(f"TS-B{n}"), po_number=read("PO-1001")),
                [line(note=read(text))],
            )
        )
        for n, text in enumerate(NOTES)
    ]
    with visit(app_db) as visitor:
        for document in documents:
            visitor.open(f"/documents/{document.pk}/")
            form = visitor.page.locator('[data-path="line:p1-1.note"] form')
            assert form.locator("textarea").count() == 1
            visitor.press(form.get_by_role("button", name="고치기"))
            shown = visitor.cell("edit", '[data-path="line:p1-1.note"]')
            assert shown.endswith("사람이 고침")
    stored = [FieldEdit.objects.get(document=document).value for document in documents]
    assert stored == list(NOTES)


def test_a_quantity_typed_on_an_old_screen(app_db: Path) -> None:
    """Two windows, both showing EA: BOX chosen in the one, then 9 typed in the other."""
    load_master(world(), initial())
    address = f"/documents/{read_note(note(5, 'TS-B9')).pk}/"
    with visit(app_db) as visitor:
        visitor.open(address)
        old = visitor.page
        visitor.page = old.context.new_page()
        visitor.open(address)
        unit = visitor.page.locator('form:has(input[name="kind"][value="unit"])')
        unit.locator("select").select_option("BOX")
        visitor.press(unit.get_by_role("button", name="고르기"))
        assert visitor.cell("confirmed") == "5 BOX"
        visitor.page.close()
        visitor.page = old
        qty = old.locator('form[action$="/confirmed-qty/"]')
        assert "EA 단위로" in words(qty)
        qty.locator('[name="qty"]').fill("9")
        with old.expect_navigation() as following:
            qty.get_by_role("button", name="확정 수량 넣기").click()
        assert following.value.status == 409
        visitor.look()
        assert "이 문서가 바뀌었습니다" in words(old.get_by_role("alert"))
        assert visitor.cell("confirmed") == "5 BOX"
        # The console names the refused answer, and nothing else.
        assert all("409" in error for error in visitor.errors)
        visitor.errors.clear()
        assert "BOX 단위로" in words(qty)
        qty.locator('[name="qty"]').fill("9")
        visitor.press(qty.get_by_role("button", name="확정 수량 넣기"))
        assert visitor.cell("confirmed") == "9 BOX"
    assert ConfirmedQty.objects.get().qty == "9"  # one row: the refused one is not there


# --- values typed or chosen, and not sent, when "승인" is pressed --------------------------------


def _approve_is_stopped(visitor: Visitor, *names: str) -> None:
    """Press "승인": nothing is sent, the message names the fields, the first has the focus."""
    before = visitor.requests
    visitor.page.locator("#approve").get_by_role("button", name="승인").click()
    told = visitor.page.locator("[data-unsent]")
    expect(told).to_be_visible()
    expect(told).to_be_in_viewport()
    assert words(told.locator("[data-unsent-names]")) == ", ".join(names)
    focused = visitor.page.locator(":focus")
    expect(focused).to_be_in_viewport()
    assert names[0].endswith(str(focused.get_attribute("aria-label")))
    assert visitor.cell("status") == "검토 대기"
    assert visitor.requests == before
    visitor.look()


def _approve(visitor: Visitor) -> None:
    expect(visitor.page.locator("[data-unsent]")).to_be_hidden()
    visitor.press(visitor.page.locator("#approve").get_by_role("button", name="승인"))
    assert visitor.cell("status") == "승인"


def test_a_value_typed_but_not_sent_stops_the_approval(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(10, "TS-U1"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        name = visitor.page.locator('[data-path="line:p1-1.item_name"] form')
        typed = name.locator('[name="value"]')
        old = typed.input_value()
        typed.fill("")  # an emptied field is a correction too
        _approve_is_stopped(visitor, "줄 p1-1 품명 고친 값")
        typed.fill("고친 품명")
        _approve_is_stopped(visitor, "줄 p1-1 품명 고친 값")
        # Put back by hand, it holds nothing up; typed again, it does.
        typed.fill(old)
        expect(visitor.page.locator("[data-unsent]")).to_be_hidden()
        typed.fill("고친 품명")
        _approve_is_stopped(visitor, "줄 p1-1 품명 고친 값")
        visitor.press(name.get_by_role("button", name="고치기"))
        _approve(visitor)
        (row,) = _downloaded(visitor, "inbound.csv")
        assert row["item_name"] == "고친 품명"


def test_a_quantity_and_choices_not_sent_stop_the_approval(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(10, "TS-U2"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        view = visitor.page
        qty = view.locator('form[action$="/confirmed-qty/"]')
        unit = view.locator('form:has(input[name="kind"][value="unit"]) select')
        kind = view.locator('#reread [name="doc_type"]')
        qty.locator('[name="qty"]').fill("9")
        unit.select_option("BOX")
        kind.select_option("purchase_order")
        _approve_is_stopped(
            visitor, "줄 p1-1 확정 수량 (EA 단위로)", "줄 p1-1 단위 고르기", "문서 종류"
        )
        unit.select_option("")
        kind.select_option("")
        told = view.locator("[data-unsent-names]")
        expect(told).to_have_text("줄 p1-1 확정 수량 (EA 단위로)")
        visitor.press(qty.get_by_role("button", name="확정 수량 넣기"))
        assert visitor.cell("summary") == "사유를 적어야 승인됨 (needs_review)"
        view.locator('#approve [name="reason"]').fill("한 개가 모자란다")
        _approve(visitor)
        (row,) = _downloaded(visitor, "inbound.csv")
        assert row["confirmed_qty"] == "9"


def test_an_order_with_a_value_not_sent_is_not_approved(app_db: Path) -> None:
    """A field of the header, one of several lines, and a choice that was made before."""
    load_master(outbound_world(), initial())
    line = priced_line("24", "12000", code="KM-100", unit="통", note=read("첫 줄\r\n둘째 줄"))
    amounts = {"supply_amount": "288000", "tax_amount": "28800", "total_amount": "316800"}
    order = customer_order([line], **{name: read(text) for name, text in amounts.items()})
    document = read_note(order)
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        unit = visitor.page.locator('form:has(input[name="kind"][value="unit"])')
        unit.locator("select").select_option("BOX")
        visitor.press(unit.get_by_role("button", name="고르기"))
        place = visitor.page.locator('[data-path="header.delivery_place"] form')
        place.locator('[name="value"]').fill("제2공장")
        remark = visitor.page.locator('[data-path="line:p1-1.note"] textarea')
        old = remark.input_value()
        remark.fill("한 줄")
        unit.locator("select").select_option("")
        _approve_is_stopped(
            visitor, "납품 장소 고친 값", "줄 p1-1 비고 고친 값", "줄 p1-1 단위 고르기"
        )
        remark.fill(old)
        unit.locator("select").select_option("BOX")
        expect(visitor.page.locator("[data-unsent-names]")).to_have_text("납품 장소 고친 값")
        visitor.press(place.get_by_role("button", name="고치기"))
        _approve(visitor)
        (row,) = _downloaded(visitor, "outbound.csv")
        assert (row["delivery_place"], row["unit"]) == ("제2공장", "BOX")


def test_unchanged_texts_of_several_lines_do_not_stop_the_approval(app_db: Path) -> None:
    load_master(world(), initial())
    documents = [
        read_note(
            extraction(
                header(doc_number=read(f"TS-V{n}"), po_number=read("PO-1001")),
                [line(note=read(text))],
            )
        )
        for n, text in enumerate(NOTES)
    ]
    with visit(app_db) as visitor:
        for document in documents:
            visitor.open(f"/documents/{document.pk}/")
            reason = visitor.page.locator('#approve [name="reason"]')
            reason.fill("확인했다")
            _approve(visitor)


def test_a_value_not_sent_stops_no_other_button(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(10, "TS-U3"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        view = visitor.page
        view.locator('[data-path="line:p1-1.item_name"] [name="value"]').fill("고친 품명")
        number = view.locator('[data-path="header.doc_number"] form')
        number.locator('[name="value"]').fill("TS-U4")
        visitor.press(number.get_by_role("button", name="고치기"))
        assert visitor.value("header.doc_number") == "TS-U4"
        view.locator('[data-path="line:p1-1.item_name"] [name="value"]').fill("고친 품명")
        view.locator('#hold [name="reason"]').fill("보류한다")
        visitor.press(view.locator("#hold").get_by_role("button", name="보류"))
        assert visitor.cell("status") == "보류"


def test_a_reason_to_hold_that_was_not_sent_stops_the_approval(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(10, "TS-U5"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        reason = visitor.page.locator('#hold [name="reason"]')
        reason.fill("수량을 다시 물어본다")
        _approve_is_stopped(visitor, "보류 사유")
        reason.fill("")
        _approve(visitor)


SEND: Final = "그 칸의 버튼을 눌러 반영하거나 원래 값으로 되돌린 뒤 다시 승인해 주세요."
UNDO: Final = (
    "보류 사유는 지우거나 원래대로 되돌려야 승인할 수 있습니다. "
    "보류 버튼을 누르면 승인되지 않고 문서가 보류됩니다."
)


def test_the_notice_never_says_to_press_the_hold_button(app_db: Path) -> None:
    """A hold cannot be undone: its reason is taken back, not sent, to approve."""
    load_master(world(), initial())
    document = read_note(note(10, "TS-U10"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        view = visitor.page
        name = view.locator('[data-path="line:p1-1.item_name"] [name="value"]')
        old = name.input_value()
        reason = view.locator('#hold [name="reason"]')
        said = view.locator("[data-unsent] p:visible")

        def says(*sentences: str) -> None:
            expect(said).to_have_count(1 + len(sentences))
            assert [words(said.nth(n + 1)) for n in range(len(sentences))] == list(sentences)

        reason.fill("수량을 다시 물어본다")
        _approve_is_stopped(visitor, "보류 사유")
        says(UNDO)
        name.fill("고친 품명")
        says(SEND, UNDO)
        _approve_is_stopped(visitor, "줄 p1-1 품명 고친 값", "보류 사유")
        says(SEND, UNDO)
        reason.fill("")
        says(SEND)
        _approve_is_stopped(visitor, "줄 p1-1 품명 고친 값")
        says(SEND)
        name.fill(old)
        _approve(visitor)


@pytest.mark.parametrize("left", [None, "", " \n "], ids=["as given", "emptied", "blank"])
def test_a_reason_the_server_gave_back_does_not_stop_the_approval(
    app_db: Path, left: str | None
) -> None:
    """A hold from an old screen (409): the reason is in its form again, as the first value.
    More text stops the approval; without any there is nothing to lose."""
    load_master(world(), initial())
    document = read_note(note(10, "TS-U6"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        old = visitor.page
        visitor.page = old.context.new_page()
        visitor.open(f"/documents/{document.pk}/")
        name = visitor.page.locator('[data-path="line:p1-1.item_name"] form')
        name.locator('[name="value"]').fill("고친 품명")
        visitor.press(name.get_by_role("button", name="고치기"))
        visitor.page.close()
        visitor.page = old
        reason = old.locator('#hold [name="reason"]')
        reason.fill("첫 줄\n둘째 줄")
        with old.expect_navigation() as following:
            old.locator("#hold").get_by_role("button", name="보류").click()
        assert following.value.status == 409
        visitor.errors.clear()  # the console names the refused answer
        assert reason.input_value() == "첫 줄\n둘째 줄"
        if left is not None:
            reason.fill("첫 줄\n둘째 줄 더")
            _approve_is_stopped(visitor, "보류 사유")
            said = old.locator("[data-unsent] p:visible")
            expect(said).to_have_count(2)
            assert words(said.last) == UNDO
            reason.fill(left)
        _approve(visitor)


def test_the_notice_of_values_not_sent_comes_with_the_button_only(app_db: Path) -> None:
    """Not while typing; then one space more is enough, and typing on in the same field does
    not write the same text again (it would be read out at every letter)."""
    load_master(world(), initial())
    document = read_note(note(10, "TS-U7"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        view = visitor.page
        typed = view.locator('[data-path="line:p1-1.item_name"] [name="value"]')
        old = typed.input_value()
        typed.focus()
        typed.evaluate("field => field.setSelectionRange(field.value.length, field.value.length)")
        typed.press_sequentially(" ")
        assert typed.input_value() == old + " "
        expect(view.locator("[data-unsent]")).to_be_hidden()
        _approve_is_stopped(visitor, "줄 p1-1 품명 고친 값")
        view.evaluate(
            """() => {
                window.writes = 0;
                const seen = new MutationObserver((records) => {
                    window.writes += records.length;
                });
                seen.observe(document.querySelector("[data-unsent]"), {
                    attributes: true, characterData: true, childList: true, subtree: true,
                });
            }"""
        )
        changes = "() => window.writes"
        typed.press_sequentially("abc")
        assert typed.input_value() == old + " abc"
        assert view.evaluate(changes) == 0
        view.locator('#hold [name="reason"]').fill("보류한다")  # one field more does
        expect(view.locator("[data-unsent-names]")).to_have_text("줄 p1-1 품명 고친 값, 보류 사유")
        assert view.evaluate(changes) > 0


def test_the_notice_of_values_not_sent_covers_no_focused_field(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(10, "TS-U8"))
    with visit(app_db) as visitor:
        visitor.open(f"/documents/{document.pk}/")
        view = visitor.page
        view.locator('[data-path="header.doc_number"] [name="value"]').fill("TS-U9")
        _approve_is_stopped(visitor, "문서 번호 고친 값")
        covered, places = [], set()
        for _ in range(70):
            view.keyboard.press("Tab")
            place, hidden = view.evaluate(
                """() => {
                    const all = Array.from(document.querySelectorAll("*"));
                    const notice = document.querySelector("[data-unsent]").getBoundingClientRect();
                    const at = document.activeElement;
                    const box = at.getBoundingClientRect();
                    return [all.indexOf(at), at !== document.body
                        && box.top >= notice.top && box.bottom <= notice.bottom
                        && box.left >= notice.left && box.right <= notice.right];
                }"""
            )
            places.add(place)
            if hidden:
                covered.append(place)
        assert len(places) > 40
        assert covered == []


def test_the_export_is_downloaded(app_db: Path) -> None:
    load_master(world(), initial())
    documents = [read_note(note(10, f"TS-X{n}")) for n in range(3)]
    for document in documents[:2]:
        approve_now(document)
    with visit(app_db) as visitor:
        for address, numbers in (
            ("/", ["TS-X0", "TS-X1"]),
            (f"/documents/{documents[1].pk}/", ["TS-X1"]),
        ):
            visitor.open(address)
            rows = _downloaded(visitor, "inbound.csv")
            assert [row["doc_number"] for row in rows] == numbers


def test_the_watch_sees_errors_and_requests_elsewhere(app_db: Path) -> None:
    """The lists a visit checks at its end do fill."""
    load_master(world(), initial())
    with visit(app_db) as visitor:
        view = visitor.page
        assert (visitor.errors, visitor.outside) == ([], [])
        view.evaluate("() => { document.body.style.width = '1400px'; }")
        with pytest.raises(AssertionError, match=visitor.base):
            visitor.look()
        with view.expect_console_message(lambda m: "Content Security Policy" in m.text):
            view.evaluate(
                """() => {
                    const image = document.createElement("img");
                    image.src = "http://outside.invalid/x.png";
                    document.body.append(image);
                }"""
            )
        assert len(visitor.errors) == 1
        with view.expect_event("pageerror"):
            view.evaluate("() => { setTimeout(() => { throw new Error('planted'); }, 0); }")
        assert "planted" in visitor.errors[-1]
        # Another window, opened by the page.
        with view.context.expect_page() as opened:
            view.evaluate("() => { window.open('/'); }")
        other = opened.value
        other.wait_for_load_state()
        with view.context.expect_event("weberror"):
            other.evaluate(
                """() => {
                    console.error("said there");
                    setTimeout(() => { throw new Error("thrown there"); }, 0);
                }"""
            )
        assert "said there" in visitor.errors
        assert [text for text in visitor.errors if "thrown there" in text]
        with pytest.raises(Error, match="ERR_FAILED"):
            view.goto("http://outside.invalid/")
        assert visitor.outside[-1] == "http://outside.invalid/"
        visitor.errors.clear()
        visitor.outside.clear()


class _Elsewhere(BaseHTTPRequestHandler):
    """Sends every request on to the address its path names."""

    def do_GET(self) -> None:
        self.send_response(302)
        self.send_header("Location", f"http:/{self.path}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def test_the_watch_sees_where_a_redirect_leads() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Elsewhere)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with browsing(f"http://127.0.0.1:{server.server_address[1]}") as visitor:
            for host in ("outside.invalid", "192.0.2.1"):  # by name, and by address
                with pytest.raises(Error, match="ERR_NAME_NOT_RESOLVED"):
                    visitor.page.goto(f"{visitor.base}/{host}/there")
                assert visitor.outside[-1] == f"http://{host}/there"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(10)
