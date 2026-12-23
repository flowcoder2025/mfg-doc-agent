"""Approval, hold and edit races between two processes on one file database (T-APR 10, the
"two processes at once" of G3 and G4).

Each test starts two ``tests/ledger_probe.py`` processes once and runs ``ROUNDS`` rounds
with them. In a round this process (the test) makes fresh documents and opens their review
screens (``review_view``), sends one request to each probe, waits until both are armed and
then releases both with one write of two bytes to a pipe they share: they start together,
and no sleep decides who goes first. Whichever wins, the test checks what must hold for
both orders: exactly one request succeeds, the loser wrote nothing (no event, snapshot,
allocation or edit, status and ``row_version`` as the winner left them), and nothing is
half written.

``ROUNDS`` is 8 per race: four races of two probes each stay within a few seconds of CI
time on the development machine, and the rounds of one test see both winners in practice
(not asserted: the order is the scheduler's).
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Final

import pytest
from mdcontract.case import InitialState
from mdcontract.enums import DocStatus

from mda.master import load_master
from mda.models import Allocation, DecisionSnapshot, Document, Event, EventType, FieldEdit
from mda.review_inputs import review_view
from tests.ledger_builders import REASON, allocated, fresh, note, read_note
from tests.reconcile_builders import A, order_row, po_line_row, world

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
ROUNDS: Final = 8
TIMEOUT: Final = 60


def _env(data: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MDA_")}
    env["MDA_DATA_DIR"] = str(data)
    env["MDA_SECRET_KEY"] = "ledger-probe-key-not-a-secret"
    env["DJANGO_SETTINGS_MODULE"] = "mda.settings"
    return env


@dataclass
class Probe:
    """A started probe. Its stdout and stderr are each read by a thread of its own from the
    start, so a read that waits longer than ``timeout`` seconds fails the test instead of
    hanging CI, and a probe that writes much to stderr does not block on a full pipe.
    ``close`` ends it, on every path."""

    process: subprocess.Popen[str]
    timeout: float = TIMEOUT
    lines: "queue.Queue[str | None]" = field(default_factory=queue.Queue)
    errors: list[str] = field(default_factory=list)
    readers: list[threading.Thread] = field(default_factory=list)

    def __post_init__(self) -> None:
        stdout, stderr = self.process.stdout, self.process.stderr
        assert stdout is not None
        assert stderr is not None

        def pump_lines() -> None:
            try:
                for text in stdout:
                    self.lines.put(text)
            finally:
                self.lines.put(None)

        def pump_errors() -> None:
            self.errors.extend(stderr)

        try:
            for pump in (pump_lines, pump_errors):
                reader = threading.Thread(target=pump, daemon=True)
                reader.start()
                self.readers.append(reader)
        except BaseException:  # nobody gets this probe, so nobody else would end it
            self.process.kill()
            self.close()
            raise

    def _end(self, timeout: float) -> None:
        """Wait for the process (killed when it is not over in ``timeout`` seconds), then
        for the threads: they read to the end of its output, which has come by then."""
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        for reader in self.readers:
            reader.join(timeout=TIMEOUT)
            assert not reader.is_alive(), "a reader of an ended probe's output did not end"

    def _said(self) -> str:
        """The end of what an ended probe wrote to stderr."""
        return "".join(self.errors)[-4000:]

    def close(self) -> None:
        """Close stdin (a probe ends there), wait for the process and the reading threads,
        and only then close the streams they read."""
        assert self.process.stdin is not None
        with suppress(BrokenPipeError):  # a request a dead probe never took
            self.process.stdin.close()
        self._end(TIMEOUT)
        for stream in (self.process.stdout, self.process.stderr):
            assert stream is not None
            stream.close()

    def line(self) -> str:
        try:
            text = self.lines.get(timeout=self.timeout)
        except queue.Empty:
            self._end(0)
            raise AssertionError(
                f"probe gave no line within {self.timeout} s (killed): {self._said()}"
            ) from None
        if text is None:
            self._end(TIMEOUT)
            raise AssertionError(f"probe ended ({self.process.returncode}): {self._said()}")
        return text.strip()

    def send(self, request: dict[str, object]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()


def close_all(probes: Sequence[Probe]) -> None:
    """Close every probe, also when closing one of them fails (that error goes on)."""
    if probes:
        try:
            probes[0].close()
        finally:
            close_all(probes[1:])


class Race:
    def __init__(self, probes: tuple[Probe, Probe], gate: int) -> None:
        self.probes = probes
        self.gate = gate

    def run(
        self, first: dict[str, object], second: dict[str, object]
    ) -> tuple[dict[str, str | None], dict[str, str | None]]:
        """Both requests at once; their answers in the order given."""
        for probe, request in zip(self.probes, (first, second), strict=True):
            probe.send(request)
        for probe in self.probes:
            assert probe.line() == "armed"
        os.write(self.gate, b"gg")
        one, two = (_answer(probe.line()) for probe in self.probes)
        assert one["outcome"] != "error", one
        assert two["outcome"] != "error", two
        return one, two


def _answer(text: str) -> dict[str, str | None]:
    loaded: object = json.loads(text)
    assert isinstance(loaded, dict)
    answer: dict[str, str | None] = {}
    for key, value in loaded.items():
        assert isinstance(key, str)
        assert value is None or isinstance(value, str)
        answer[key] = value
    return answer


@contextmanager
def race(data: Path) -> Iterator[Race]:
    read_end, write_end = os.pipe()
    started: list[Probe] = []
    try:
        for _ in range(2):
            process = subprocess.Popen(
                [sys.executable, "-m", "tests.ledger_probe", str(read_end)],
                cwd=REPO_ROOT,
                env=_env(data),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                pass_fds=(read_end,),
            )
            started.append(Probe(process))
        for probe in started:
            assert probe.line() == "ready"
        yield Race((started[0], started[1]), write_end)
    finally:
        os.close(write_end)
        os.close(read_end)
        close_all(started)


def _orders(count: int, received: str = "0") -> InitialState:
    """``count`` open orders of A (PO-R01...), each one line of 100 EA of EX-100 at 1,000."""
    return InitialState.model_validate(
        {
            "purchase_orders": [
                order_row(
                    f"PO-R{n:02d}",
                    A,
                    "2026-10-20",
                    [po_line_row(1, "EX-100", "EA", "100", "1000", received=received)],
                )
                for n in range(1, count + 1)
            ],
            "price_lists": [],
        }
    )


def _approve_request(document: Document, reason: str | None = None) -> dict[str, object]:
    view = review_view(document.pk)
    assert view.digest is not None
    return {
        "action": "approve",
        "document": document.pk,
        "row_version": view.row_version,
        "digest": view.digest,
        "reason": reason,
    }


def _rows(document: Document) -> tuple[int, int, int, int]:
    """Approval and hold events, snapshots, allocations and field edits of a document."""
    decisions = Event.objects.filter(
        document=document, type__in=[EventType.APPROVED.value, EventType.HELD.value]
    ).count()
    return (
        decisions,
        DecisionSnapshot.objects.filter(document=document).count(),
        Allocation.objects.filter(document=document).count(),
        FieldEdit.objects.filter(document=document).count(),
    )


# --- G3: the same approval twice at once -------------------------------------------------------


def test_g3_the_same_approval_from_two_processes(app_db: Path) -> None:
    load_master(world(), _orders(ROUNDS))
    with race(app_db) as both:
        for n in range(1, ROUNDS + 1):
            document = read_note(note(60, f"TS-G3-{n}", po_number=f"PO-R{n:02d}"))
            request = _approve_request(document)
            one, two = both.run(request, request)
            assert sorted([str(one["outcome"]), str(two["outcome"])]) == [
                "already_approved",
                "approved",
            ]
            now = fresh(document)
            assert (now.status, now.row_version) == (
                DocStatus.APPROVED.value,
                int(str(request["row_version"])) + 1,
            )
            assert _rows(document) == (1, 1, 1, 0)
            assert allocated(f"PO-R{n:02d}#1") == 60


# --- G4: two old digests at once ----------------------------------------------------------------


def test_g4_two_approvals_on_one_line_from_two_processes(app_db: Path) -> None:
    # Each round: two notes of 40 against an order line with 60 remaining (100 ordered, 40
    # received). Both screens are opened before either approval, and both carry a reason,
    # so only the digest can refuse the second (T-FAULT 1).
    load_master(world(), _orders(ROUNDS, received="40"))
    with race(app_db) as both:
        for n in range(1, ROUNDS + 1):
            po = f"PO-R{n:02d}"
            first = read_note(note(40, f"TS-G4-{n}a", po_number=po))
            second = read_note(note(40, f"TS-G4-{n}b", po_number=po))
            requests = (_approve_request(first, REASON), _approve_request(second, REASON))
            answers = both.run(*requests)
            assert sorted(str(a["outcome"]) for a in answers) == ["approved", "conflict"]
            for document, request, answer in zip((first, second), requests, answers, strict=True):
                now = fresh(document)
                seen = int(str(request["row_version"]))
                if answer["outcome"] == "approved":
                    assert (now.status, now.row_version) == (DocStatus.APPROVED.value, seen + 1)
                    assert _rows(document) == (1, 1, 1, 0)
                else:
                    assert answer["why"] == "digest"
                    assert (now.status, now.row_version) == (DocStatus.REVIEW.value, seen)
                    assert _rows(document) == (0, 0, 0, 0)
            assert allocated(f"{po}#1") == 40


# --- T-APR 10: approval against an edit, approval against a hold ------------------------------


def test_tapr10_approval_and_edit_from_two_processes(app_db: Path) -> None:
    load_master(world(), _orders(ROUNDS))
    with race(app_db) as both:
        for n in range(1, ROUNDS + 1):
            document = read_note(note(60, f"TS-AE-{n}", po_number=f"PO-R{n:02d}"))
            approval = _approve_request(document)
            seen = int(str(approval["row_version"]))
            edit: dict[str, object] = {
                "action": "edit",
                "document": document.pk,
                "extraction_version": review_view(document.pk).extraction_version,
                "path": "line:p1-1.note",
                "value": "메모",
            }
            approved, edited = both.run(approval, edit)
            now = fresh(document)
            assert now.row_version == seen + 1
            if approved["outcome"] == "approved":
                assert edited["outcome"] == "refused"
                assert now.status == DocStatus.APPROVED.value
                assert _rows(document) == (1, 1, 1, 0)
                assert allocated(f"PO-R{n:02d}#1") == 60
            else:
                assert (approved["outcome"], approved["why"]) == ("conflict", "row_version")
                assert edited["outcome"] == "written"
                assert now.status == DocStatus.REVIEW.value
                assert _rows(document) == (0, 0, 0, 1)
                assert allocated(f"PO-R{n:02d}#1") == Fraction(0)


def test_tapr10_approval_and_hold_from_two_processes(app_db: Path) -> None:
    load_master(world(), _orders(ROUNDS))
    with race(app_db) as both:
        for n in range(1, ROUNDS + 1):
            document = read_note(note(60, f"TS-AH-{n}", po_number=f"PO-R{n:02d}"))
            approval = _approve_request(document)
            seen = int(str(approval["row_version"]))
            holding: dict[str, object] = {
                "action": "hold",
                "document": document.pk,
                "row_version": seen,
                "reason": REASON,
            }
            approved, held = both.run(approval, holding)
            now = fresh(document)
            assert now.row_version == seen + 1
            assert _rows(document)[0:2] == (1, 1)
            if approved["outcome"] == "approved":
                assert (held["outcome"], held["why"]) == ("conflict", "status")
                assert now.status == DocStatus.APPROVED.value
                assert allocated(f"PO-R{n:02d}#1") == 60
            else:
                assert (approved["outcome"], approved["why"]) == ("not_approvable", "status")
                assert held["outcome"] == "held"
                assert now.status == DocStatus.HELD.value
                assert allocated(f"PO-R{n:02d}#1") == Fraction(0)


@pytest.mark.parametrize("action", ["approve", "hold"])
def test_the_probe_answers_like_the_function(app_db: Path, action: str) -> None:
    # The probe's answer for a refused request carries the result kind and why.
    load_master(world(), _orders(1))
    document = read_note(note(60, f"TS-PR-{action}", po_number="PO-R01"))
    request = _approve_request(document)
    request["row_version"] = int(str(request["row_version"])) + 5
    if action == "hold":
        request = {k: v for k, v in request.items() if k != "digest"} | {
            "action": "hold",
            "reason": REASON,
        }
    with race(app_db) as both:
        one, two = both.run(request, request)
    assert one == two == {"outcome": "conflict", "why": "row_version"}
    assert _rows(document) == (0, 0, 0, 0)


def _started(code: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _child(code: str) -> Probe:
    return Probe(_started(code))


def test_a_probe_that_gives_no_line_fails_the_test_in_time() -> None:
    # A probe that hangs (here: one that sleeps) must fail the read within its timeout, not
    # stop CI, and the failure says what the probe wrote to stderr: here more than a pipe
    # holds, all of it before the line "up", so the timed read starts when it is written.
    # The sleep is longer than the bound below and ends by itself if the timeout is broken.
    probe = _child(
        "import sys, time\n"
        "sys.stderr.write('x' * 300_000 + ' stuck on the lock')\n"
        "sys.stderr.flush()\n"
        "print('up', flush=True)\n"
        "time.sleep(30)\n"
    )
    try:
        assert probe.line() == "up"
        probe.timeout = 0.5
        started = time.monotonic()
        with pytest.raises(AssertionError, match=r"no line within 0\.5 s .*stuck on the lock"):
            probe.line()
        assert 0.5 <= time.monotonic() - started < 10
        assert probe.process.poll() is not None
    finally:
        probe.close()
    assert not any(reader.is_alive() for reader in probe.readers)


def test_a_probe_that_fails_to_close_leaves_no_other_open() -> None:
    class Stuck(Probe):
        def close(self) -> None:
            super().close()
            raise AssertionError("stuck")

    wait = "import sys; sys.stdin.read()"
    probes = [Stuck(_started(wait)), _child(wait)]
    with pytest.raises(AssertionError, match="stuck"):
        close_all(probes)
    assert [probe.process.returncode for probe in probes] == [0, 0]


@pytest.mark.parametrize("failing", [0, 1])
def test_a_probe_that_cannot_be_made_leaves_no_process(
    monkeypatch: pytest.MonkeyPatch, failing: int
) -> None:
    process = _started("import time; time.sleep(30)")
    start = threading.Thread.start
    calls: list[threading.Thread] = []

    def refuse(thread: threading.Thread) -> None:
        calls.append(thread)
        if len(calls) == failing + 1:
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", refuse)
    with pytest.raises(RuntimeError, match="new thread"):
        Probe(process)
    assert process.poll() is not None
    for stream in (process.stdin, process.stdout, process.stderr):
        assert stream is not None
        assert stream.closed


def test_a_probe_that_ends_early_fails_the_test_with_its_stderr() -> None:
    probe = _child("import sys; sys.exit('no database')")
    try:
        with pytest.raises(AssertionError, match=r"probe ended \(1\): no database"):
            probe.line()
    finally:
        probe.close()
