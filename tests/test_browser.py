"""The screens in a real browser (T-E2E 1 to 5, ``docs/WEB.md``): Chromium against
``manage.py runserver`` and ``manage.py worker``, with the replay extractor and its stored
answers.

The five inbound demonstration scenes (``data/demo/scene-1..5``) are done by the screens
alone, from the login to the approval or the hold: their steps are read from the scene's file
and their pages uploaded as images. Asserted is what plan 7's sentence for each scene says, in
the texts a person sees. ``tests/test_demo_scenes.py`` runs the same scenes through ``mda
run-case``.

Every visit also checks that there was no error on the console (a violation of the content
security policy is one), no request to anywhere but the server, and no screen wider than
1,280 pixels. The last screen of each scene is kept as a picture in the test's temporary
folder.
"""

import csv
import io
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
from tests.reconcile_builders import world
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
            with visitor.page.expect_download() as download:
                visitor.page.get_by_role("link", name="내려받기 (CSV)").click()
            assert download.value.suggested_filename == "inbound.csv"
            text = Path(download.value.path()).read_bytes().decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(text, newline="")))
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
