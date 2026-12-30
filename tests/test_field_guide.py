"""The field guide (``docs/guide/``, built by ``tools/field_guide/``) against the application.

Without a browser: the committed files are what the sources build, the places in the code the
text names are there, and the limits it states are the application's constants.

In a real Chromium, on the committed ``docs/guide/index.html`` opened from disk: the page's own
judgement (``Rules.judge``) gives what ``normalize`` and ``reconcile`` give for 6,000 random
cases (the number the page states) and for spellings picked by hand, the page does what its text
says, it is not wider than the screen, and the footer's links are made only on GitHub Pages.
Every visit also checks that there was no error and no request but for the page itself.
"""

import ast
import json
import random
import re
from base64 import b64encode
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from html.parser import HTMLParser
from pathlib import Path
from typing import Final

import pytest
from mdcontract._types import is_blank_reason
from mdcontract.enums import CheckId, Route, RuleId, SummaryState
from mdcontract.extraction import Field
from mdcontract.world import WorldFile
from playwright.sync_api import Page
from playwright.sync_api import Route as BrowserRoute
from pydantic import TypeAdapter, ValidationError

from mda.case_files import read_yaml
from mda.cost import COST_CAP_USD
from mda.exports import INBOUND_COLUMNS, OUTBOUND_COLUMNS
from mda.normalize import WHITE_SPACE, NormalizedDoc, is_blank, normalize
from mda.pages import MAX_PAGES, MAX_UPLOAD_BYTES
from mda.reconcile import prior_doc, reconcile
from mda.reconcile_inputs import DocContext, LedgerView, MasterSnapshot, RuleConfig
from tests.browser_support import browsing
from tests.extraction_builders import absent, extraction, header, line, read
from tests.reconcile_builders import OUR, SHA_1, SHA_2, A, order_row, po_line_row, world
from tools.field_guide.build import (
    CONTENT,
    GUIDE_MD,
    HERE,
    INDEX_HTML,
    Model,
    Stage,
    _fill,
    _script,
    guide_md,
    index_html,
    load,
)
from tools.repo_rules.common import REPO_ROOT, repo_files

AGAIN: Final = "build it again: uv run python -m tools.field_guide"


# --- the committed files --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "build"), [(INDEX_HTML, index_html), (GUIDE_MD, guide_md)], ids=["html", "md"]
)
def test_the_committed_files_are_a_fresh_build(path: Path, build: Callable[[], str]) -> None:
    same = path.read_bytes() == build().encode()
    assert same, f"{path.name} is not what its sources give; {AGAIN}"


# --- the places in the code -----------------------------------------------------------------

PLACE: Final = re.compile(r"`((?:mda|docs|data|vendor)/[^`\n]*)`")
NAMED: Final = re.compile(r"`((?:mda|docs|data|vendor)/[^`\n]*)`의 ((?:`[^`\n]+`(?:, )?)+)")


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def _words() -> list[str]:
    """Every text of the guide: the content's strings and the two files of prose."""
    prose = [(HERE / name).read_text(encoding="utf-8") for name in ("guide.md", "rest.html")]
    return [*_strings(read_yaml(CONTENT)), *prose]


def _missing(places: set[str], files: list[str]) -> list[str]:
    """Compared with the list of files, so a wrong capital is missing on every disk."""
    folders = {f"{parent.as_posix()}/" for name in files for parent in Path(name).parents}
    return sorted(places - set(files) - folders)


def _names_in(path: Path) -> set[str]:
    """What a module defines at its top level, or the keys of a YAML file."""
    if path.suffix == ".py":
        body = ast.parse(path.read_text(encoding="utf-8")).body
        return {n.name for n in body if isinstance(n, ast.ClassDef | ast.FunctionDef)}
    data = read_yaml(path)
    assert isinstance(data, Mapping), path
    return {str(key) for key in data}


def test_the_places_in_the_code_are_there() -> None:
    quoted = {place for text in _words() for place in PLACE.findall(text)}
    stages = set(re.findall(r"^코드: `([^`]+)`$", GUIDE_MD.read_text(encoding="utf-8"), re.M))
    assert len(stages) == 7
    assert len(quoted) > 15
    assert _missing(quoted | stages, repo_files(REPO_ROOT)) == []


def test_a_place_that_is_not_there_is_found() -> None:
    files = ["mda/pages.py", "mda/web/views.py"]
    assert _missing({"mda/pages.py", "mda/web/", "mda/"}, files) == []
    assert _missing({"mda/Pages.py", "mda/we/", "mda/web"}, files) == [
        "mda/Pages.py",
        "mda/we/",
        "mda/web",
    ]


def test_the_names_are_in_their_files() -> None:
    named = {
        (place, name)
        for text in _words()
        for place, names in NAMED.findall(text)
        for name in re.findall(r"`([^`]+)`", names)
    }
    assert {name for place, name in named if place.endswith(".py")} >= {
        "ModelRunner",
        "ProviderLayer",
        "upload",
    }
    assert {name for place, name in named if place.endswith(".yaml")} >= {
        "partners",
        "item_aliases",
        "unit_aliases",
        "pack_conversions",
        "tolerances",
    }
    wrong = [(place, name) for place, name in named if name not in _names_in(REPO_ROOT / place)]
    assert wrong == []


# --- the limits -----------------------------------------------------------------------------


@pytest.mark.parametrize("path", [INDEX_HTML, GUIDE_MD], ids=["html", "md"])
def test_the_limits_are_the_constants(path: Path) -> None:
    text = re.sub(r"base64,[^\"]+", "", path.read_text(encoding="utf-8"))  # without the pictures
    assert MAX_UPLOAD_BYTES % (1024 * 1024) == 0
    assert set(re.findall(r"한 번에 (\d+)쪽", text)) == {str(MAX_PAGES)}
    assert set(re.findall(r"(\d+)MB", text)) == {str(MAX_UPLOAD_BYTES // (1024 * 1024))}
    assert set(re.findall(r"누적 (?:비용이 )?(\d+)달러", text)) == {str(COST_CAP_USD)}
    columns = (str(len(INBOUND_COLUMNS)), str(len(OUTBOUND_COLUMNS)))
    assert re.findall(r"입고는 (\d+)개 열, 수주는 (\d+)개 열", text) == [columns]


def test_the_calculator_warns_at_the_cost_cap() -> None:
    script = (HERE / "more.js").read_text(encoding="utf-8")
    assert re.findall(r"n \* USD >= (\d+)", script) == [str(COST_CAP_USD)]


def _seconds(text: str) -> int:
    """``2분 15초`` as seconds."""
    found = re.fullmatch(r"(?:(\d+)분 )?(\d+)초", text)
    assert found is not None, text
    return int(found[1] or 0) * 60 + int(found[2])


def test_the_numbers_written_by_hand_are_those_of_the_content() -> None:
    model = load().model
    # 2,878 documents, to the nearest hundred.
    documents = int(round(COST_CAP_USD / model.usd(), -2))
    for text in (model.calc, (HERE / "guide.md").read_text(encoding="utf-8")):
        assert re.findall(r"(0\.\d+)달러", text) == [f"{float(round(model.usd(), 3)):.3f}"]
        assert re.findall(r"약 ([\d,]+)건", text) == [f"{documents:,}"]
    script = (HERE / "more.js").read_text(encoding="utf-8")
    ((claude, gemma),) = re.findall(r'읽는 시간", \[([\d.]+), ([\d.]+)\]', script)
    # The bars have the half second the texts leave out.
    assert [int(float(claude)), int(float(gemma))] == [_seconds(text) for text in model.median]
    page = (HERE / "template.html").read_text(encoding="utf-8")
    assert re.findall(r"무작위 사례 ([\d,]+)건", page) == [f"{RANDOM_CASES:,}"]


def test_a_stage_shows_a_picture_or_a_whole_table() -> None:
    base: dict[str, object] = {"name": "a", "who": "b", "file": "c", "do": "d", "site": "e"}
    table: dict[str, object] = {"head": ["1", "2"], "rows": [["3", "4"]]}
    for good in ({"img": "page"}, table):
        Stage.model_validate(base | good)
    for bad in (
        {},
        table | {"img": "page"},
        {"head": ["1"]},
        {"rows": [["3"]]},
        {"img": "page", "head": ["1"]},
        table | {"rows": []},
        table | {"rows": [["3"]]},
    ):
        with pytest.raises(ValidationError):
            Stage.model_validate(base | bad)


def test_the_model_has_two_of_each_and_some_runs() -> None:
    good = load().model.model_dump()
    Model.model_validate(good)
    pairs = [name for name, value in good.items() if isinstance(value, list)]
    assert len(pairs) == 9
    for name in pairs:
        with pytest.raises(ValidationError):
            Model.model_validate(good | {name: good[name][:1]})
        with pytest.raises(ValidationError):
            Model.model_validate(good | {name: [*good[name], good[name][0]]})
    with pytest.raises(ValidationError):
        Model.model_validate(good | {"runs": 0})


class _Leads(HTMLParser):
    """Where a page leads: its live ``meta`` refreshes and links. A comment has neither."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.refreshes: list[str] = []
        self.links: list[str] = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = {name: value or "" for name, value in attrs}
        if tag == "meta" and given.get("http-equiv", "").lower() == "refresh":
            self.refreshes.append(given.get("content", ""))
        if tag == "a":
            self.links.append(given.get("href", ""))


FRONT: Final = REPO_ROOT / "docs" / "index.html"


def _leads_to_the_guide(text: str) -> bool:
    found = _Leads(text)
    if len(found.links) != 1 or found.refreshes != [f"0; url={found.links[0]}"]:
        return False
    target = FRONT.parent / found.links[0]
    return target.is_file() and target.samefile(INDEX_HTML)


def test_the_front_page_leads_to_the_guide() -> None:
    assert _leads_to_the_guide(FRONT.read_text(encoding="utf-8"))


@pytest.mark.parametrize("tag", [r"<meta http-equiv[^>]*>", r"<a .*</a>"])
def test_a_front_page_with_a_tag_in_a_comment_leads_nowhere(tag: str) -> None:
    text, count = re.subn(tag, r"<!--\g<0>-->", FRONT.read_text(encoding="utf-8"))
    assert count == 1
    assert not _leads_to_the_guide(text)


def test_marks_are_filled_once() -> None:
    assert _fill("<A> and <B>", [("<A>", "a <B>"), ("<B>", "b <A>")]) == "a <B> and b <A>"
    assert _fill("<A>", [("<A>", r"\1 \g<0>")]) == r"\1 \g<0>"
    assert _fill("<A> as it is", []) == "<A> as it is"


@pytest.mark.parametrize(
    ("text", "marks"),
    [
        ("<A>", ["<A>", "<B>"]),  # one is missing
        ("<A> <A>", ["<A>"]),  # there twice
        ("AB C", ["A", "AB"]),  # one is part of the other
        ("AB C", ["AB", "B"]),
    ],
)
def test_marks_that_cannot_be_filled_are_refused(text: str, marks: list[str]) -> None:
    with pytest.raises(ValueError, match=r"is there|is part of"):
        _fill(text, [(mark, "x") for mark in marks])


def test_nothing_in_the_data_can_end_the_script() -> None:
    value = {"</script>": ["<!-- <script>", "a < b"]}
    written = _script(value)
    assert "<" not in written
    assert json.loads(written) == value


# --- the application's judgement of the page's cases ----------------------------------------


@dataclass(frozen=True)
class Order:
    number: str
    qty: str
    price: str
    perBox: str
    done: str


@dataclass(frozen=True)
class Tolerance:
    over: str
    price: str


@dataclass(frozen=True)
class Case:
    """What ``Rules.judge`` takes, as typed into the page."""

    po: str
    qty: str
    unit: str
    price: str
    amount: str
    dup: bool
    order: Order
    tol: Tolerance


@dataclass(frozen=True)
class Judged:
    """``left`` and ``over``: what is still to come and what is too much, when R8 compared."""

    R3: str
    R7: str
    R8: str
    R9: str
    R10: str
    C1: str
    state: str
    left: Fraction | None
    over: Fraction | None


RANDOM_CASES: Final = 6000
COMPARED: Final = frozenset({"MATCH", "WITHIN", "MISMATCH"})
UNITS: Final = {
    "EA": ["EA", "ea", "Ea", "개", "PCS", "pcs", "낱개"],
    "BOX": ["BOX", "Box", "box", "BX", "박스", "상자"],
}


def _master(case: Case) -> WorldFile:
    """The small world with the page's order, tolerances, box size and unit names."""
    order = order_row(
        case.order.number,
        A,
        "2026-10-01",
        [po_line_row(1, "EX-100", "EA", case.order.qty, case.order.price)],
    )
    tolerances = [
        {"kind": kind, "partner": None, "item": None, "pct": pct, "abs": None}
        for kind, pct in (("over", case.tol.over), ("price", case.tol.price))
    ]
    data = world([order], tolerances).model_dump(mode="json")
    for row in data["pack_conversions"]:
        if row["unit"] == "BOX":
            row["per_base"] = case.order.perBox
    data["unit_aliases"] = [{"raw": raw, "unit": unit} for unit in UNITS for raw in UNITS[unit]]
    return WorldFile.model_validate(data)


def _field(text: str) -> Field:
    return absent() if is_blank(text) else read(text)


def _document(case: Case, master: MasterSnapshot, number: str = "D-1") -> NormalizedDoc:
    """The case as a document of one line."""
    result = extraction(
        header(
            supplier_biz_no=read(A),
            buyer_biz_no=read(OUR),
            po_number=_field(case.po),
            issue_date=read("2026-11-11"),
            doc_number=read(number),
            supply_amount=absent(),
            tax_amount=absent(),
            total_amount=absent(),
        ),
        [
            line(
                item_code=read("EX-100"),
                qty=_field(case.qty),
                unit=_field(case.unit),
                unit_price=_field(case.price),
                amount=_field(case.amount),
            )
        ],
    )
    return normalize(result, [], master.unit_aliases())


def _app(case: Case, approved: Case | None = None) -> Judged:
    """The case judged by ``normalize`` and ``reconcile``. ``approved``: the delivery note
    before it, another file with another number whose quantity ``case.order.done`` holds."""
    master = MasterSnapshot(_master(case))
    doc = _document(case, master)
    prior = [prior_doc(SHA_1, Route.INBOUND, doc)] if case.dup else []
    if approved is not None:
        prior.append(prior_doc(SHA_2, Route.INBOUND, _document(approved, master, "D-0")))
    number = case.order.number
    found = reconcile(
        DocContext(seq=2, sha256=SHA_1),
        doc,
        [],
        [],
        master,
        RuleConfig(),
        LedgerView(
            frozenset({number, "PO-1"}), {f"{number}#1": Fraction(case.order.done.replace(",", ""))}
        ),
        prior,
    )
    rules = {rule.rule: rule.result.value for rule in found.header_rules}
    rules |= {rule.rule: rule.result.value for rule in found.line_rules}
    (check,) = (entry for entry in found.checks if entry.check is CheckId.C1)
    (over,) = (rule for rule in found.line_rules if rule.rule is RuleId.R8)
    after, excess = over.detail.remaining_after, over.detail.excess
    compared = rules[RuleId.R8] in COMPARED
    return Judged(
        R3=rules[RuleId.R3],
        R7=rules[RuleId.R7],
        R8=rules[RuleId.R8],
        R9=rules[RuleId.R9],
        R10=rules[RuleId.R10],
        C1=check.result.value.upper(),
        state=found.summary.state.value,
        left=Fraction(after) if compared and after is not None else None,
        over=Fraction(excess) if compared and excess is not None else None,
    )


def _cases(count: int, seed: int) -> list[Case]:
    r = random.Random(seed)
    quantities = ["0", "1", "6", "40", "60", "100", "110", "111", "1,000", "12.5"]
    quantities += ["", "1 200", "60 EA", "-3", "₩60"]
    prices = ["850", "4600", "4,600원", "4692", "4693", "42500", "0", "", "7,60", "4600.0"]
    units = ["EA", "BOX", "개", "상자", "", "kg", "PCS", "EA ", " 박스", "ＥＡ"]
    found: list[Case] = []
    for _ in range(count):
        qty, price = r.choice(quantities), r.choice(prices)
        order = Order(
            number="PO-1",
            qty=r.choice(["100", "300", "60", "1000"]),
            price=r.choice(["850", "4600", "3"]),
            perBox=r.choice(["50", "12", "24", "7"]),
            done=r.choice(["0", "60", "100", "130"]),
        )
        if r.random() < 0.5:  # more that agree with the order
            price = order.price
        amount = r.choice(["", "465000", "x"])
        if r.random() < 0.6:
            try:
                plain = price.strip("원").replace(",", "")
                amount = str(int(Fraction(qty.replace(",", "")) * Fraction(plain)))
            except ValueError:
                pass
        found.append(
            Case(
                po=r.choice(["PO-1"] * 6 + ["", "PO-9", " PO-1 "]),
                qty=qty,
                unit=r.choice(units),
                price=price,
                amount=amount,
                dup=r.random() < 0.15,
                order=order,
                tol=Tolerance(
                    over=r.choice(["0", "2", "10", "11"]), price=r.choice(["0", "2", "1.5"])
                ),
            )
        )
    return found


# --- in the browser -------------------------------------------------------------------------


def _asked(page: Page) -> list[str]:
    """The addresses the page asks for from now on, files and its own host included."""
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    return asked


@contextmanager
def _guide() -> Iterator[Page]:
    """The committed page, opened from disk."""
    with browsing("file://") as visitor:
        asked = _asked(visitor.page)
        visitor.page.goto(INDEX_HTML.as_uri())
        yield visitor.page
        assert set(asked) == {visitor.page.url}
        assert visitor.errors == []
        assert visitor.outside == []


JUDGE: Final = """cases => {
  const text = v => v ? `${v.n}/${v.d}` : null;
  return cases.map(c => {
    const {R3, R7, R8, R9, R10, C1, state, left, over} = Rules.judge(c);
    return {R3, R7, R8, R9, R10, C1, state, left: text(left), over: text(over)};
  });
}"""


@dataclass(frozen=True)
class _Told:
    """A judgement as the page gives it, its fractions as text."""

    R3: str
    R7: str
    R8: str
    R9: str
    R10: str
    C1: str
    state: str
    left: str | None
    over: str | None

    def judged(self) -> Judged:
        compared = self.R8 in COMPARED
        return Judged(
            R3=self.R3,
            R7=self.R7,
            R8=self.R8,
            R9=self.R9,
            R10=self.R10,
            C1=self.C1,
            state=self.state,
            left=Fraction(self.left) if compared and self.left is not None else None,
            over=Fraction(self.over) if compared and self.over is not None else None,
        )


def _shown(page: Page, cases: list[Case]) -> list[Judged]:
    told = page.evaluate(JUDGE, [asdict(case) for case in cases])
    return [row.judged() for row in TypeAdapter(list[_Told]).validate_python(told)]


@pytest.mark.browser
def test_the_page_judges_as_the_application_does() -> None:
    cases = _cases(RANDOM_CASES, 20261230)
    with _guide() as page:
        shown = _shown(page, cases)
    wanted = [_app(case) for case in cases]
    different = [
        (case, app, there)
        for case, app, there in zip(cases, wanted, shown, strict=True)
        if app != there
    ]
    assert different[:3] == [], f"{len(different)} of {len(cases)} differ"

    # The cases reach every result, so agreeing means something.
    assert {row.R3 for row in wanted} == {"MATCH", "HUMAN"}
    assert {row.R7 for row in wanted} == {"MATCH", "HUMAN", "NA"}
    assert {row.R8 for row in wanted} == {"MATCH", "WITHIN", "MISMATCH", "HUMAN", "NA"}
    assert {row.R9 for row in wanted} == {"MATCH", "WITHIN", "MISMATCH", "NA"}
    assert {row.R10 for row in wanted} == {"MATCH", "MISMATCH", "NA"}
    assert {row.C1 for row in wanted} == {"PASS", "FAIL", "NA"}
    assert {row.state for row in wanted} == {state.value for state in SummaryState}
    quantities = [row for row in wanted if row.left is not None and row.over is not None]
    assert len(quantities) > 1500
    assert any(row.left for row in quantities)
    assert any(row.over for row in quantities)


PLAIN: Final = Case(
    po="PO-1",
    qty="60",
    unit="EA",
    price="4600",
    amount="276000",
    dup=False,
    order=Order(number="PO-1", qty="100", price="4600", perBox="24", done="0"),
    tol=Tolerance(over="0", price="0"),
)
ODD_SPACES: Final = ("\ufeff", "\x85", "\xa0", "\u3000", "\u200b", "\x1c")
"""U+FEFF is a space for JavaScript's ``trim`` only and U+0085 for the application only; the
last two are none for either or for Python's ``strip`` only."""


def _spelled() -> dict[str, Case]:
    """Spellings at the edges of what the application reads, by what is special in them."""
    numbers = ["６０", "①", "①②", "６０．５", "1" * 15, "1" * 16, "0" * 14 + "60", "0" * 13 + "060"]
    numbers += ["1" * 15 + ".5", "\\60", "＼60", "₩60", "￦60", "₩ 60", "₩  60", "\\ 60", "60원"]
    numbers += ["60 원", "60  원", "₩ 60 원", "₩", "원", "₩₩60", "60원원", "원60"]
    numbers += ["1,00", "1,000", "1,0000", "1000,000", ",60", "1,000,", ".5", "5.", "60.0", "60.50"]
    numbers += ["0", "0.0", "00", "-60", "+60", "6 0", "6e1", "٦٠", "60개", " 60 ", "\t60\t"]
    for space in ODD_SPACES:
        numbers += [space, f"{space}60", f"60{space}", f"₩{space}60", f"60{space}원"]
    found = {f"qty {text!r}": replace(PLAIN, qty=text) for text in numbers}
    found |= {f"price {text!r}": replace(PLAIN, price=text) for text in numbers}
    found |= {f"amount {text!r}": replace(PLAIN, amount=text) for text in numbers}

    units = [
        "bx",
        "Bx",
        "BX",
        "Pcs",
        "PCS",
        "ｂｏｘ",
        "ＢＯＸ",
        "Box",
        "box",
        "ea",
        "eA",
        "BOX ",
        "낱개",
    ]
    found |= {f"unit {text!r}": replace(PLAIN, unit=text) for text in [*units, *ODD_SPACES]}
    orders = [" PO-1", "PO-1 ", "\tPO-1\t", "po-1", "ＰＯ-1", "PO -1", "PO-1\u200b", " "]
    orders += [text for space in ODD_SPACES for text in (space, f"{space}PO-1", f"PO-1{space}")]
    found |= {f"po {text!r}": replace(PLAIN, po=text) for text in orders}

    # The limits: 110 of 100 at 10%, 4,692 against 4,600 at 2%, then a very little more.
    limit = replace(PLAIN, tol=Tolerance(over="10", price="2"))
    found |= {f"over {qty}": replace(limit, qty=qty) for qty in ("110", "110.0", "110.000001")}
    for price in ("4692", "4692.000001", "4508", "4507.999999"):
        found[f"price at the limit {price}"] = replace(limit, price=price)
    half = replace(PLAIN, unit="BOX", order=replace(PLAIN.order, perBox="0.5"))
    for qty, price in (("10", "2300"), ("200", "2300"), ("201", "2300"), ("0.5", "4600")):
        found[f"half a piece in a box, {qty} at {price}"] = replace(half, qty=qty, price=price)
    return found


@pytest.mark.browser
def test_the_page_reads_spellings_as_the_application_does() -> None:
    cases = _spelled()
    with _guide() as page:
        shown = _shown(page, list(cases.values()))
    wanted = [_app(case) for case in cases.values()]
    different = {
        name: (app, there)
        for name, app, there in zip(cases, wanted, shown, strict=True)
        if app != there
    }
    assert different == {}
    judged = dict(zip(cases, wanted, strict=True))
    assert [judged[f"over {qty}"].R8 for qty in ("110", "110.000001")] == ["WITHIN", "MISMATCH"]
    at_limit = [judged[f"price at the limit {price}"].R9 for price in ("4692", "4692.000001")]
    assert at_limit == ["WITHIN", "MISMATCH"]


@pytest.mark.browser
def test_a_space_is_what_the_application_calls_one() -> None:
    with _guide() as page:
        found = page.evaluate(
            """() => Array.from({length: 0x110000}, (_, n) => n)
                 .filter(n => n < 0xd800 || n > 0xdfff)
                 .filter(n => Rules.blank(String.fromCodePoint(n)))"""
        )
    assert found == sorted(map(ord, WHITE_SPACE))
    assert all(is_blank_reason(chr(code)) for code in found)
    assert not is_blank_reason("\ufeff")


SEAL: Final = {"clean": "승인 가능", "needs_review": "사유 필요", "blocked": "승인 불가"}
SITUATIONS: Final = [
    ("나눠서 옴", "PO-2611-1639", "clean"),
    ("상자로 적힘", "PO-2609-8002", "clean"),
    ("금액이 틀림", "PO-2610-4077", "needs_review"),
    ("더 많이 옴", "PO-2611-1639", "needs_review"),
    ("단가가 다름", "PO-2611-1639", "needs_review"),
    ("단위가 빔", "PO-2609-8002", "blocked"),
    ("발주번호 없음", "PO-2611-1639", "blocked"),
    ("같은 파일 또 올림", "PO-2611-1639", "needs_review"),
]


def _text(page: Page, selector: str) -> str:
    return " ".join(page.inner_text(selector).split())


def _choose(page: Page, situation: str) -> None:
    page.locator("#presets").get_by_role("button", name=situation, exact=True).click()


def _typed(page: Page, number: str) -> Case:
    value = page.input_value
    return Case(
        po=value("#f-po"),
        qty=value("#f-qty"),
        unit=value("#f-unit"),
        price=value("#f-price"),
        amount=value("#f-amount"),
        dup=page.is_checked("#o-dup"),
        order=Order(
            number=number,
            qty=value("#o-qty"),
            price=value("#o-price"),
            perBox=value("#o-box"),
            done=value("#o-done"),
        ),
        tol=Tolerance(over=value("#o-over"), price=value("#o-ptol")),
    )


@pytest.mark.browser
def test_the_situations_are_stamped_as_the_application_judges() -> None:
    with _guide() as page:
        names = page.locator("#presets button").all_inner_texts()
        assert names == [name for name, _, _ in SITUATIONS]
        for name, number, state in SITUATIONS:
            _choose(page, name)
            assert _app(_typed(page, number)).state == state, name
            assert _text(page, "#stamp") == SEAL[state], name


def _approve(page: Page, number: str) -> Case:
    """Press the button; what the page then shows is judged as the application judges the next
    delivery note. Returns the case now typed."""
    before = _typed(page, number)
    page.click("#ok")
    after = _typed(page, number)
    assert not after.dup
    wanted = _app(after, approved=before)
    assert _shown(page, [after]) == [wanted]
    assert _text(page, "#stamp") == SEAL[wanted.state]
    return after


@pytest.mark.browser
def test_approving_moves_the_remaining_quantity() -> None:
    with _guide() as page:
        _choose(page, "나눠서 옴")
        after = _approve(page, "PO-2611-1639")
        assert (after.qty, after.amount, after.order.done) == ("40", "184,000", "60")
        _approve(page, "PO-2611-1639")
        assert "남은 수량 0개" in _text(page, "#log")
        assert "문서번호만 다른 같은 내용의 명세서" in _text(page, "#log")
        assert _text(page, "#stamp") == SEAL["needs_review"]


@pytest.mark.browser
@pytest.mark.parametrize(
    ("price", "qty", "amount", "following"),
    [
        ("4600", "60.001", "276004.6", ("60.001", "39.999", "183,995.4")),
        ("4600.1", "55", "253005.5", ("55", "45", "207,004.5")),
        ("4600", "12.345", "56787", ("12.345", "87.655", "403,213")),
        ("4600", "0.0000001", "0.00046", ("0.0000001", "99.9999999", "459,999.99954")),
    ],
)
def test_approving_keeps_every_decimal(
    price: str, qty: str, amount: str, following: tuple[str, str, str]
) -> None:
    with _guide() as page:
        _choose(page, "나눠서 옴")
        for name, text in (
            ("#o-price", price),
            ("#f-price", price),
            ("#f-qty", qty),
            ("#f-amount", amount),
        ):
            page.fill(name, text)
        assert _text(page, "#stamp") == SEAL["clean"]
        after = _approve(page, "PO-2611-1639")
        assert (after.order.done, after.qty, after.amount) == following
        assert Fraction(after.order.done) + Fraction(after.qty) == 100
        assert Fraction(after.amount.replace(",", "")) == Fraction(after.qty) * Fraction(price)
        assert _text(page, "#stamp") == SEAL["clean"]


@pytest.mark.browser
def test_numbers_are_written_out() -> None:
    wanted = {
        ("0", "1"): "0",
        ("5", "2"): "2.5",
        ("-5", "2"): "-2.5",
        ("1234567", "1"): "1,234,567",
        ("123456789012345678901", "1000"): "123,456,789,012,345,678.901",
        ("1", "1024"): "0.0009765625",
        ("1000", "3"): "333.33",
        ("200", "3"): "66.67",
        ("-200", "3"): "-66.67",
        ("2999", "3000"): "1",
        ("1", "3000"): "0",
        ("-1", "3000"): "0",
        ("7", "6"): "1.17",
        ("11", "10"): "1.1",
        ("61", "60"): "1.02",
        ("66", "60"): "1.1",
    }
    script = "pairs => pairs.map(([n, d]) => Rules.show({n: BigInt(n), d: BigInt(d)}))"
    with _guide() as page:
        assert page.evaluate(script, [list(pair) for pair in wanted]) == list(wanted.values())


@pytest.mark.browser
def test_half_a_piece_in_a_box_is_not_a_piece() -> None:
    with _guide() as page:
        _choose(page, "상자로 적힘")
        for name, text in (("#o-box", "0.5"), ("#f-qty", "10"), ("#f-price", "425")):
            page.fill(name, text)
        page.fill("#f-amount", "4250")
        after = _approve(page, "PO-2609-8002")
        # Boxes are not pieces: the note stays as it is instead of getting what is left.
        assert (after.order.done, after.qty, after.amount) == ("5", "10", "4250")
        assert "다음 명세서로 바꿔 두었습니다" not in _text(page, "#log")


@pytest.mark.browser
def test_the_next_delivery_note_is_another_file() -> None:
    with _guide() as page:
        _choose(page, "같은 파일 또 올림")
        assert page.is_checked("#o-dup")
        page.fill("#why", "다시 받은 것")
        after = _approve(page, "PO-2611-1639")
        assert not after.dup
        assert "같은 파일이 이미 있습니다" not in _text(page, "#verdict")


@pytest.mark.browser
def test_the_reason_does_not_go_along_to_another_situation() -> None:
    with _guide() as page:
        _choose(page, "더 많이 옴")
        page.fill("#why", "추가 주문 확인")
        _choose(page, "금액이 틀림")
        assert page.input_value("#why") == ""
        assert page.is_disabled("#ok")


@pytest.mark.browser
@pytest.mark.parametrize(("reason", "enough"), [("\x85\u3000", False), ("\ufeff", True)])
def test_a_blank_reason_is_the_applications(reason: str, enough: bool) -> None:
    assert is_blank_reason(reason) is not enough
    with _guide() as page:
        _choose(page, "더 많이 옴")
        page.fill("#why", reason)
        assert page.is_enabled("#ok") is enough
        page.fill("#f-price", "4,600")  # drawn again with the reason kept
        assert page.is_enabled("#ok") is enough


def _focused(page: Page) -> str:
    return str(page.evaluate("() => document.activeElement.id"))


@pytest.mark.browser
def test_the_focus_stays_near_a_button_that_was_pressed() -> None:
    with _guide() as page:
        _choose(page, "나눠서 옴")
        page.focus("#ok")
        page.keyboard.press("Enter")
        assert _focused(page) == "ok"
        page.keyboard.press("Enter")
        assert page.is_disabled("#ok")  # the next one needs a reason
        assert _focused(page) == "log"
        page.focus("#clear")
        page.keyboard.press("Enter")
        assert page.locator("#plan details").count() == 0
        assert _focused(page) == "clear"
        assert page.locator("#plan[aria-live], #plan [aria-live]").count() == 0
        assert page.get_attribute("#plan-said", "role") == "status"


@pytest.mark.browser
def test_a_difference_needs_a_reason_or_a_tolerance() -> None:
    with _guide() as page:
        _choose(page, "더 많이 옴")
        assert page.is_disabled("#ok")
        page.fill("#why", "추가 주문 확인")
        page.click("#ok")
        assert "초과 10개" in _text(page, "#log")
        assert "추가 주문 확인" in _text(page, "#log")

        _choose(page, "더 많이 옴")
        page.fill("#o-over", "10")
        assert "허용 안의 차이" in _text(page, "#verdict")
        assert _text(page, "#stamp") == SEAL["clean"]
        page.fill("#o-qty", "없음")
        assert "발주 수량" in _text(page, "#say")
        assert not page.is_visible("#stamp")


def _is_shown(page: Page, number: int, stage: Stage) -> None:
    """The step is the selected one and its own words, place and picture or table are there."""
    assert page.locator('#belt [aria-selected="true"]').count() == 1
    assert page.get_attribute(f"#s-{number}", "aria-selected") == "true"
    assert page.locator("#stage dt").first.inner_text().startswith(f"{stage.name}: ")
    assert page.locator("#stage dd").count() == 3
    assert page.inner_text("#stage dd code") == stage.file
    pictures, cells = page.locator("#stage img"), page.locator("#stage td")
    if stage.rows is None:
        assert (pictures.count(), cells.count()) == (1, 0)
        page.wait_for_function("() => document.querySelector('#stage img').complete")
        assert pictures.evaluate("img => img.naturalWidth") > 0
        original = (HERE / "img" / f"{stage.img}.png").read_bytes()
        same = (
            pictures.get_attribute("src") == f"data:image/png;base64,{b64encode(original).decode()}"
        )
        assert same, f"not the picture {stage.img}"
    else:
        assert pictures.count() == 0
        assert cells.first.inner_text() == stage.rows[0][0]


@pytest.mark.browser
def test_the_steps_by_mouse_and_keyboard() -> None:
    stages = load().stages
    assert [n for n, stage in enumerate(stages) if stage.img] == [0, 5]
    with _guide() as page:
        steps = page.locator("#belt button")
        assert steps.count() == len(stages) == 7
        for number, stage in enumerate(stages):
            steps.nth(number).click()
            _is_shown(page, number, stage)
        for key, selected in (
            ("ArrowRight", 0),
            ("ArrowRight", 1),
            ("Home", 0),
            ("ArrowLeft", 6),
            ("ArrowLeft", 5),
            ("End", 6),
        ):
            page.keyboard.press(key)
            _is_shown(page, selected, stages[selected])
            assert _focused(page) == f"s-{selected}", key


@pytest.mark.browser
def test_what_was_ticked_is_kept() -> None:
    with _guide() as page:
        plan = page.locator("#plan details")
        before = plan.count()
        page.check("#p-gpu")
        assert plan.count() == before + 1
        page.check("#b-0")
        assert "11개 가운데 1개" in _text(page, "#done-n")
        page.reload()
        assert page.is_checked("#p-gpu")
        assert plan.count() == before + 1
        assert page.is_checked("#b-0")
        page.click("#clear")
        assert plan.count() == 0
        assert page.is_disabled("#copy-plan")


@pytest.mark.browser
@pytest.mark.parametrize("kept", ["{}", "5", '"0"', "null", "not JSON"])
def test_something_else_in_the_storage_is_nothing_kept(kept: str) -> None:
    with _guide() as page:
        ticked = page.locator("#pick input:checked").count()
        for key in ("mfg-guide-before", "mfg-guide-fit"):
            page.evaluate("([key, kept]) => localStorage.setItem(key, kept)", [key, kept])
        page.reload()
        assert "11개 가운데 0개" in _text(page, "#done-n")
        assert page.locator("#pick input:checked").count() == ticked > 0


@pytest.mark.browser
def test_the_calculator() -> None:
    with _guide() as page:
        page.fill("#docs", "11")
        assert _text(page, "#docs-n") == "10,000건"
        assert "약 521달러" in _text(page, "#calc-out")
        assert "상한을 고쳐야 합니다" in _text(page, "#calc-out")
        page.fill("#docs", "0")
        assert _text(page, "#docs-n") == "10건"
        assert "약 0.5달러" in _text(page, "#calc-out")
        assert "상한" not in _text(page, "#calc-out")
        for step, count, warned in (("8", "2,000건", False), ("9", "3,000건", True)):
            page.fill("#docs", step)
            assert _text(page, "#docs-n") == count
            assert ("상한을 고쳐야 합니다" in _text(page, "#calc-out")) is warned


@pytest.mark.browser
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_browser_without_light_dark_shows_the_light_colours(scheme: str) -> None:
    """The page with a condition no browser meets in place of the one for ``light-dark()``."""
    condition = "@supports (color: light-dark(#000, #fff))"
    text = INDEX_HTML.read_text(encoding="utf-8")
    assert text.count(condition) == 1
    before, _, after = text.partition(condition)
    block, _, rest = after.partition("}}")
    assert "light-dark(#" in block
    assert "light-dark(#" not in before + rest
    colours = """() => {
      const root = getComputedStyle(document.documentElement);
      const body = getComputedStyle(document.body);
      return [root.colorScheme, body.backgroundColor, body.color];
    }"""
    light = ["rgb(255, 255, 255)", "rgb(20, 27, 46)"]
    dark = ["rgb(15, 22, 40)", "rgb(232, 236, 248)"]
    with _guide() as page:
        page.emulate_media(color_scheme="dark" if scheme == "dark" else "light")
        assert page.evaluate(colours) == ["light dark", *(dark if scheme == "dark" else light)]
        page.evaluate(
            """condition => {
              const style = document.querySelector("style");
              const never = "@supports (color: no-such(#000, #fff))";
              style.textContent = style.textContent.replace(condition, never);
            }""",
            condition,
        )
        assert page.evaluate(colours) == ["light", *light]


@pytest.mark.browser
@pytest.mark.parametrize("width", [390, 1280])
def test_nothing_runs_off_the_side(width: int) -> None:
    with _guide() as page:
        page.set_viewport_size({"width": width, "height": 844})
        page.reload()
        # The stamp comes in from half as large again, which is wider for a moment.
        page.wait_for_function("() => document.getAnimations().length === 0")
        wide = page.evaluate("() => [document.documentElement.scrollWidth, innerWidth]")
        assert wide == [width, width]


# --- the addresses of the repositories --------------------------------------------------------

ACCOUNT: Final = "someone"
PAGES_HOST: Final = ".".join([ACCOUNT, "github", "io"])
CODE: Final = f"https://github.com/{ACCOUNT}"


@pytest.mark.browser
@pytest.mark.parametrize(
    ("host", "path", "repository"),
    [
        (PAGES_HOST, "/mfg-doc-agent/guide/", "mfg-doc-agent"),
        (PAGES_HOST, "/mfg-doc-agent/guide/index.html", "mfg-doc-agent"),
        (PAGES_HOST, "/renamed_2.0/", "renamed_2.0"),
        (PAGES_HOST, "/", None),
        (PAGES_HOST, "//guide/", None),
        (PAGES_HOST, "", None),
        (PAGES_HOST, "/index.html", None),  # a file, not a repository's folder
        ("", "/mfg-doc-agent/docs/guide/index.html", None),  # file://
        ("127.0.0.1", "/mfg-doc-agent/", None),
        ("guide.example", "/mfg-doc-agent/", None),
        (f"{PAGES_HOST}.example", "/mfg-doc-agent/", None),
        (f"www.{PAGES_HOST}", "/mfg-doc-agent/", None),
    ],
)
def test_the_addresses(host: str, path: str, repository: str | None) -> None:
    with _guide() as page:
        found = page.evaluate("([host, path]) => repoLinks(host, path)", [host, path])
    if repository is None:
        assert found is None
        return
    assert {name: link["href"] for name, link in found.items()} == {
        "repo-app": f"{CODE}/{repository}",
        "repo-bench": f"{CODE}/mfg-doc-bench",
        "repo-video": f"{CODE}/{repository}/releases/tag/v0.1.0",
    }


def _footer(page: Page) -> tuple[list[str], list[str]]:
    """The first three lines as read, and where the links lead."""
    links = page.locator("footer a").evaluate_all("found => found.map(a => a.href)")
    return page.locator("footer p").all_inner_texts()[:3], links


@pytest.mark.browser
@pytest.mark.parametrize("host", [PAGES_HOST, "guide.example"])
def test_the_footer_links_on_github_pages_only(host: str) -> None:
    def committed(route: BrowserRoute) -> None:
        route.fulfill(path=INDEX_HTML, content_type="text/html; charset=utf-8")

    with browsing(f"https://{host}") as visitor:
        asked = _asked(visitor.page)
        visitor.page.route(f"https://{host}/**", committed)
        visitor.page.goto(f"https://{host}/mfg-doc-agent/guide/")
        lines, links = _footer(visitor.page)
        for step in range(7):
            visitor.page.click(f"#s-{step}")
        assert asked == [visitor.page.url]
        assert visitor.errors == []
        assert visitor.outside == []
    video = "시연 영상: 릴리스 v0.1.0 (5분 13초)"
    if host == PAGES_HOST:
        code = CODE.removeprefix("https://")
        app = f"앱: {code}/mfg-doc-agent"
        assert lines == [app, f"시험 문서와 채점 도구: {code}/mfg-doc-bench", video]
        assert links == [
            f"{CODE}/mfg-doc-agent",
            f"{CODE}/mfg-doc-bench",
            f"{CODE}/mfg-doc-agent/releases/tag/v0.1.0",
        ]
    else:
        assert lines == ["앱: mfg-doc-agent", "시험 문서와 채점 도구: mfg-doc-bench", video]
        assert links == []


@pytest.mark.browser
def test_the_footer_has_no_links_from_disk() -> None:
    with _guide() as page:
        lines, links = _footer(page)
    assert lines[0] == "앱: mfg-doc-agent"
    assert links == []
