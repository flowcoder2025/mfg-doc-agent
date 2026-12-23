"""Helpers for the browser tests (``tests/test_browser.py``, ``docs/WEB.md``): a server and a
worker as their own processes on a temporary data folder, and a Chromium logged in to it.

Playwright's synchronous interface runs an event loop in the test's thread, and Django refuses
the database there while it runs. So a test prepares its rows before ``visit`` and looks at the
database after it; inside, it sees only what the screens show.
"""

import re
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, assert_never
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from mdcontract.case import (
    ApproveStep,
    ChooseStep,
    ConfirmQtyStep,
    EditStep,
    HoldStep,
    ProcessStep,
)
from playwright.sync_api import (
    ConsoleMessage,
    Locator,
    Page,
    Request,
    Route,
    sync_playwright,
)

from tests.test_ledger_process import _env
from tests.test_web_process import PASSWORD, REPO_ROOT, TIMEOUT, servers
from tests.web_support import REVIEWER

PAGES: Final = REPO_ROOT / "data" / "dev"
WIDTH: Final = 1280
_READING: Final = frozenset({"읽기 대기", "읽는 중"})

type Step = ProcessStep | ChooseStep | EditStep | ConfirmQtyStep | ApproveStep | HoldStep


@contextmanager
def worker(data: Path) -> Iterator[None]:
    """``manage.py worker`` with the replay extractor and the stored answers."""
    config = data.parent / "replay.json"
    config.write_text('{"extractor": "replay", "replay_dir": "tests/replay"}', encoding="utf-8")
    log = data.parent / "worker.log"
    with log.open("wb") as out:
        process = subprocess.Popen(
            [sys.executable, "manage.py", "worker", "--config", str(config), "--poll", "0.1"],
            cwd=REPO_ROOT,
            env=_env(data),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            yield
            assert process.poll() is None, log.read_text(encoding="utf-8")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover - a hung worker
                process.kill()
                process.wait()


def words(found: Locator) -> str:
    """The text a person sees in the one element, on one line."""
    assert found.is_visible(), found
    return " ".join(found.inner_text().split())


@dataclass
class Visitor:
    """A person at the screens. ``errors``: what the console called an error (a violation of
    the content security policy and a failed request included) and uncaught exceptions, in
    any window. ``outside``: requests of any window to anywhere but the server, those a
    redirect leads to included. They do not leave: the first of a chain is stopped here, and
    the browser finds no host but this machine (``browsing``)."""

    page: Page
    base: str
    level: str = "clean"
    errors: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    requests: int = 0
    addresses: dict[str, str] = field(default_factory=dict)
    """Case document to the address of its review screen."""

    def watch(self) -> None:
        """Everything is watched on the context: its windows opened later are in it."""

        def console(message: ConsoleMessage) -> None:
            if message.type == "error":
                self.errors.append(message.text)

        def request(sent: Request) -> None:
            self.requests += 1
            if not self._inside(sent):
                self.outside.append(sent.url)

        def stop(route: Route) -> None:
            if self._inside(route.request):
                route.continue_()
            else:
                route.abort()

        context = self.page.context
        context.on("console", console)
        context.on("weberror", lambda error: self.errors.append(str(error.error)))
        context.on("request", request)  # each step of a redirect; a route sees the first only
        context.route("**/*", stop)

    def _inside(self, request: Request) -> bool:
        return request.url.startswith(self.base + "/")

    def look(self) -> None:
        """Nothing runs off the side of the screen, and every page image is there."""
        wide = self.page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert wide == [WIDTH, WIDTH], self.page.url
        broken = self.page.evaluate(
            "() => Array.from(document.images).filter(i => !i.naturalWidth).map(i => i.src)"
        )
        assert broken == []

    def open(self, address: str) -> None:
        answer = self.page.goto(self.base + address)
        assert answer is not None
        assert answer.status == 200, address
        self.look()

    def press(self, button: Locator) -> None:
        """Submit a form and wait for the screen that follows."""
        with self.page.expect_navigation() as following:
            button.click()
        assert following.value.status == 200, self.page.url
        self.look()

    def log_in(self) -> None:
        self.open("/")
        assert urlsplit(self.page.url).path == "/login/"
        self.page.get_by_label("이름").fill(REVIEWER)
        self.page.get_by_label("비밀번호").fill(PASSWORD)
        self.press(self.page.get_by_role("button", name="로그인"))
        assert self.page.url == self.base + "/"

    # --- what a screen shows ---------------------------------------------------------------

    def cell(self, name: str, inside: str = "main") -> str:
        return words(self.page.locator(f'{inside} [data-cell="{name}"]'))

    def value(self, path: str) -> str:
        """The normalized value of a field."""
        return self.cell("value", f'[data-path="{path}"]')

    def rule(self, code: str, line_id: str | None = None) -> Locator:
        inside = "#header" if line_id is None else f"#line-{line_id}"
        return self.page.locator(f'{inside} tr[data-rule="{code}"]')

    def result(self, code: str, line_id: str | None = None) -> str:
        return words(self.rule(code, line_id).locator('[data-cell="result"]'))

    def line_ids(self) -> list[str]:
        found = self.page.locator("[data-line]")
        return [str(found.nth(n).get_attribute("data-line")) for n in range(found.count())]

    def reasons(self) -> list[str]:
        """The items of "어긋난 곳"."""
        found = self.page.locator("#summary [data-reason]")
        return [words(found.nth(n)) for n in range(found.count())]

    # --- the steps of a case, by the screens only --------------------------------------------

    def do(self, step: Step) -> None:
        """Carry out one step on a screen opened for it, and end on that review screen."""
        if isinstance(step, ProcessStep):
            self._upload(step.doc)
            return
        self.open(self.addresses[step.doc])
        page = self.page
        match step:
            case EditStep():
                form = page.locator(f'[data-path="{step.path}"] form')
                form.locator('[name="value"]').fill(step.value)
                self.press(form.get_by_role("button", name="고치기"))
            case ChooseStep():
                form = (
                    page.locator('form[action$="/choice/"]')
                    .filter(has=page.locator(f'input[name="kind"][value="{step.kind.value}"]'))
                    .filter(has=page.locator(f'input[name="target"][value="{step.target}"]'))
                )
                select = form.locator('select[name="value"]')
                select.select_option(label=self._label(select, step.value))
                self.press(form.get_by_role("button", name="고르기"))
            case ConfirmQtyStep():
                form = page.locator(f'#line-{step.line_id} form[action$="/confirmed-qty/"]')
                form.locator('[name="qty"]').fill(step.qty)
                self.press(form.get_by_role("button", name="확정 수량 넣기"))
            case ApproveStep():
                page.locator('#approve [name="reason"]').fill(step.reason or "")
                self.press(page.locator("#approve").get_by_role("button", name="승인"))
            case HoldStep():
                page.locator('#hold [name="reason"]').fill(step.reason)
                self.press(page.locator("#hold").get_by_role("button", name="보류"))
            case _:
                assert_never(step)

    @staticmethod
    def _label(select: Locator, value: str) -> str:
        """The one option that names the value first in the text a person reads."""
        texts = select.locator("option").all_text_contents()
        (label,) = {text for text in texts if text.split()[0] == value}
        return label

    def _upload(self, doc: str) -> None:
        """Upload the page images, open the document and wait until it has been read."""
        files = sorted((PAGES / doc / self.level).glob("p*.png"))
        assert files
        self.open("/")
        before = self.page.locator("[data-document]").count()
        self.page.get_by_label("올릴 파일").set_input_files(files)
        self.press(self.page.get_by_role("button", name="올리기"))
        rows = self.page.locator("[data-document]")
        assert rows.count() == before + 1
        with self.page.expect_navigation():
            rows.first.get_by_role("link").click()  # the newest one
        self.addresses[doc] = urlsplit(self.page.url).path
        assert re.fullmatch("/documents/[0-9]+/", self.addresses[doc])
        end = time.monotonic() + TIMEOUT
        while self.cell("status") in _READING:
            assert time.monotonic() < end, "not read in time"
            self.page.reload()
        self.look()


@contextmanager
def browsing(base: str, level: str = "clean") -> Iterator[Visitor]:
    """A watched Chromium for the server at ``base``. It resolves no host name and reaches no
    address but 127.0.0.1."""
    with sync_playwright() as playwright:
        # No Chromium is a failure, not a skip.
        browser = playwright.chromium.launch(
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]
        )
        try:
            context = browser.new_context(viewport={"width": WIDTH, "height": 900}, locale="ko-KR")
            context.set_default_timeout(30_000)
            visitor = Visitor(context.new_page(), base, level)
            visitor.watch()
            yield visitor
        finally:
            browser.close()


@contextmanager
def visit(data: Path, level: str = "clean") -> Iterator[Visitor]:
    """A logged-in visitor of a server on ``data``. At the end there must have been no error
    on the console and no request to anywhere else."""
    User.objects.create_user(REVIEWER, password=PASSWORD)
    with (
        servers(data, 1) as (port,),
        browsing(f"http://127.0.0.1:{port}", level) as visitor,
    ):
        visitor.log_in()
        yield visitor
        assert visitor.errors == []
        assert visitor.outside == []
        assert visitor.requests > 3
