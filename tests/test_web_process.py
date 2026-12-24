"""G3 and G4, and two writes from one screen, over HTTP (``docs/WEB.md``): two separately
started ``manage.py runserver`` processes on one file database, the same moment, the forms a
browser would send.

The tests know nothing of the application's insides beyond its URLs and the form fields of
``docs/LEDGER.md``: the row version, digest and token come from the review page itself, the
login is a real one, and the answer is the HTTP status (302 done, 200 already approved, 409
conflict). The rows are then read from the database.

Each server listens on a free port of 127.0.0.1 (port 0; it prints the one it got) with a
temporary data folder. Two threads each send a whole request but its last byte, wait for each
other at a barrier and send that byte, so both servers start the view together and no sleep
decides the order. The checks hold whoever wins. Every wait has a limit, and the servers are
ended also when a test fails.
"""

import http.client
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final
from urllib.parse import urlencode

import pytest
from django.contrib.auth.models import User
from mdcontract.enums import DocStatus

from mda.master import load_master
from mda.models import Choice, ConfirmedQty, Document, Event
from tests.ledger_builders import REASON, allocated, fresh, note, read_note, state
from tests.reconcile_builders import world
from tests.test_ledger_process import _env, _orders, _rows
from tests.web_support import REVIEWER, page_of

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
ROUNDS: Final = 6
TIMEOUT: Final = 60
PASSWORD: Final = "a-test-password"
_LISTENING: Final = re.compile(r"server at http://127\.0\.0\.1:([1-9][0-9]*)/")


class Browser:
    """One session's cookies, used against either server."""

    def __init__(self) -> None:
        self.cookies: dict[str, str] = {}

    def _headers(self, port: int) -> dict[str, str]:
        return {
            "Host": f"127.0.0.1:{port}",
            "Cookie": "; ".join(f"{name}={value}" for name, value in self.cookies.items()),
        }

    def _answer(self, connection: http.client.HTTPConnection) -> tuple[int, bytes]:
        response = connection.getresponse()
        for text in response.headers.get_all("Set-Cookie") or []:
            name, value = text.split(";")[0].split("=", 1)
            self.cookies[name] = value
        return response.status, response.read()

    def get(self, port: int, path: str) -> bytes:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
        try:
            connection.request("GET", path, headers=self._headers(port))
            status, body = self._answer(connection)
        finally:
            connection.close()
        assert status == 200, (path, status)
        return body

    def post(
        self,
        port: int,
        path: str,
        fields: dict[str, str],
        gate: threading.Barrier | None = None,
    ) -> int:
        body = urlencode(fields).encode()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
        try:
            connection.putrequest("POST", path, skip_host=True)
            for name, value in self._headers(port).items():
                connection.putheader(name, value)
            connection.putheader("Content-Type", "application/x-www-form-urlencoded")
            connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body[:-1])
            if gate is not None:
                gate.wait(TIMEOUT)
            connection.send(body[-1:])
            return self._answer(connection)[0]
        finally:
            connection.close()

    def form(self, port: int, document: Document, reason: str) -> dict[str, str]:
        page = page_of(self.get(port, f"/documents/{document.pk}/"))
        return page.form("/approve/") | {"reason": reason}


@contextmanager
def servers(data: Path, count: int = 2) -> Iterator[list[int]]:
    """``count`` servers on the database in ``data``; their ports, once they listen."""
    started: list[subprocess.Popen[bytes]] = []
    logs = [data.parent / f"server-{n}.log" for n in range(count)]
    try:
        for log in logs:
            with log.open("wb") as out:
                started.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-X",
                            "faulthandler",
                            "manage.py",
                            "runserver",
                            "--noreload",
                            "127.0.0.1:0",
                        ],
                        cwd=REPO_ROOT,
                        env=_env(data) | {"PYTHONUNBUFFERED": "1"},
                        stdin=subprocess.DEVNULL,
                        stdout=out,
                        stderr=subprocess.STDOUT,
                    )
                )
        yield [_port(process, log) for process, log in zip(started, logs, strict=True)]
    finally:
        for process in started:
            process.terminate()
        for process in started:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover - a hung server
                process.kill()
                process.wait()


def _port(process: subprocess.Popen[bytes], log: Path) -> int:
    """The port the server says it got, once a connection to it is accepted."""
    end = time.monotonic() + TIMEOUT
    while time.monotonic() < end:
        assert process.poll() is None, log.read_text(encoding="utf-8")
        found = _LISTENING.search(log.read_text(encoding="utf-8"))
        if found is not None:
            port = int(found.group(1))
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
            connection.connect()
            connection.close()
            return port
        time.sleep(0.05)  # only between looks at the log; it decides nothing
    process.send_signal(signal.SIGABRT)  # faulthandler writes where it is stuck to the log
    process.wait(timeout=TIMEOUT)
    raise AssertionError(f"no server within {TIMEOUT} s: {log.read_text(encoding='utf-8')}")


def log_in(port: int) -> Browser:
    User.objects.create_user(REVIEWER, password=PASSWORD)
    browser = Browser()
    form = page_of(browser.get(port, "/login/")).form("/login/")
    sent = form | {"username": REVIEWER, "password": PASSWORD, "next": ""}
    assert browser.post(port, "/login/", sent) == 302
    assert "sessionid" in browser.cookies
    return browser


def at_once(browser: Browser, posts: list[tuple[int, str, dict[str, str]]]) -> list[int]:
    """The statuses of these posts, sent together."""
    gate = threading.Barrier(len(posts))
    answers: dict[int, int] = {}

    def send(index: int) -> None:
        port, path, fields = posts[index]
        answers[index] = browser.post(port, path, fields, gate)

    threads = [threading.Thread(target=send, args=(n,), daemon=True) for n in range(len(posts))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT)
    assert sorted(answers) == list(range(len(posts))), "a request did not come back"
    return [answers[n] for n in range(len(posts))]


def test_g3_and_g4_over_http(app_db: Path) -> None:
    load_master(world(), _orders(2 * ROUNDS + 1, received="40"))
    with servers(app_db) as ports:
        browser = log_in(ports[0])  # the session and the token hold for both servers
        for n in range(1, ROUNDS + 1):
            _g3(browser, ports, n)
        for n in range(ROUNDS + 1, 2 * ROUNDS + 1):
            _g4_at_once(browser, ports, n)
        _g4_one_after_the_other(browser, ports, 2 * ROUNDS + 1)


def _g3(browser: Browser, ports: list[int], n: int) -> None:
    """The same approval twice: allocated once."""
    document = read_note(note(60, f"TS-HA-{n}", po_number=f"PO-R{n:02d}"))
    seen = fresh(document).row_version
    path = f"/documents/{document.pk}/approve/"
    form = browser.form(ports[0], document, "")
    answers = at_once(browser, [(port, path, form) for port in ports])
    assert sorted(answers) == [200, 302]  # already approved, approved
    now = fresh(document)
    assert (now.status, now.row_version) == (DocStatus.APPROVED.value, seen + 1)
    assert _rows(document) == (1, 1, 1, 0)
    assert allocated(f"PO-R{n:02d}#1") == 60
    assert Event.objects.filter(document=document, actor=REVIEWER).count() == 1


def _two_of_forty(n: int) -> tuple[str, Document, Document]:
    """Two notes of 40 on an order line with 60 remaining."""
    po = f"PO-R{n:02d}"
    return (
        po,
        read_note(note(40, f"TS-HB-{n}a", po_number=po)),
        read_note(note(40, f"TS-HB-{n}b", po_number=po)),
    )


def _g4_at_once(browser: Browser, ports: list[int], n: int) -> None:
    """Both screens opened first, both approved at once, each with a reason: only one goes
    through, and the other wrote nothing."""
    po, first, second = _two_of_forty(n)
    pair = (first, second)
    forms = [
        browser.form(port, document, REASON) for port, document in zip(ports, pair, strict=True)
    ]
    before = [fresh(document).row_version for document in pair]
    posts = [
        (port, f"/documents/{document.pk}/approve/", form)
        for port, document, form in zip(ports, pair, forms, strict=True)
    ]
    answers = at_once(browser, posts)
    assert sorted(answers) == [302, 409]
    for document, seen, answer in zip(pair, before, answers, strict=True):
        now = fresh(document)
        if answer == 302:
            assert (now.status, now.row_version) == (DocStatus.APPROVED.value, seen + 1)
            assert _rows(document) == (1, 1, 1, 0)
        else:
            assert (now.status, now.row_version) == (DocStatus.REVIEW.value, seen)
            assert _rows(document) == (0, 0, 0, 0)
    assert allocated(f"{po}#1") == 40


def _g4_one_after_the_other(browser: Browser, ports: list[int], n: int) -> None:
    """The second approval comes, on the other server, after the first is done."""
    po, first, second = _two_of_forty(n)
    old = browser.form(ports[1], second, REASON)
    form = browser.form(ports[0], first, "")
    assert browser.post(ports[0], f"/documents/{first.pk}/approve/", form) == 302
    before = state(second)
    path = f"/documents/{second.pk}/approve/"
    assert browser.post(ports[1], path, old) == 409
    assert state(second) == before
    assert allocated(f"{po}#1") == 40
    # From the screen as it is now, with the reason, it goes through.
    assert browser.post(ports[1], path, browser.form(ports[1], second, REASON)) == 302
    assert allocated(f"{po}#1") == 80


def test_a_unit_and_a_quantity_from_one_screen_at_once(app_db: Path) -> None:
    """A unit choice and a quantity typed for the unit shown before it: one is written."""
    load_master(world(), _orders(ROUNDS))
    with servers(app_db) as ports:
        browser = log_in(ports[0])
        for n in range(1, ROUNDS + 1):
            document = read_note(note(5, f"TS-HC-{n}", po_number=f"PO-R{n:02d}"))
            seen = fresh(document).row_version
            path = f"/documents/{document.pk}/"
            page = page_of(browser.get(ports[0], path))
            unit = page.form("/choice/", kind="unit") | {"value": "BOX"}
            qty = page.form("/confirmed-qty/") | {"qty": "9"}
            answers = at_once(
                browser,
                [(ports[0], f"{path}choice/", unit), (ports[1], f"{path}confirmed-qty/", qty)],
            )
            assert sorted(answers) == [302, 409]
            assert fresh(document).row_version == seen + 1
            chosen = Choice.objects.filter(document=document).count()
            entered = ConfirmedQty.objects.filter(document=document).count()
            assert (chosen, entered) == ((1, 0) if answers[0] == 302 else (0, 1))


def test_the_servers_are_ended_when_a_test_fails(app_db: Path) -> None:
    with pytest.raises(RuntimeError, match="planted"), servers(app_db, 1) as ports:
        raise RuntimeError("planted")
    with pytest.raises(ConnectionRefusedError):
        Browser().get(ports[0], "/login/")
    assert os.path.exists(app_db.parent / "server-0.log")
