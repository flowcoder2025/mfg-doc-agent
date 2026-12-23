"""``scripts/ci.sh`` with a ``uv`` that only pretends (``docs/CI.md``): what the script makes of
a failing step, and of the browser tests it leaves out and counts.
"""

import os
import subprocess
from pathlib import Path
from typing import Final

import pytest

from tools.repo_rules.common import REPO_ROOT

FAKE_UV: Final = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *--collect-only*) printf '%s' "$FAKE_LISTED"; exit "$FAKE_COUNT_EXIT" ;;
  "run --locked pytest"*) exit "$FAKE_PYTEST_EXIT" ;;
esac
"""
TWO: Final = "tests/test_b.py::test_one\ntests/test_b.py::test_two[a::b]\n\n2/9 tests collected\n"
NONE: Final = "\nno tests collected (9 deselected)\n"
WITHOUT: Final = "run --locked pytest -m not browser"


def _ci(
    folder: Path,
    skip: str | None,
    *,
    listed: str = TWO,
    count_exit: int = 0,
    pytest_exit: int = 0,
) -> tuple[int, str, list[str]]:
    """The script's exit code, its output and the ``uv`` commands it ran."""
    tools = folder / "bin"
    tools.mkdir()
    (tools / "uv").write_text(FAKE_UV, encoding="utf-8")
    (tools / "uv").chmod(0o755)
    log = folder / "log"
    env = {name: value for name, value in os.environ.items() if name != "CI_SKIP_BROWSER"}
    env |= {
        "PATH": f"{tools}{os.pathsep}{env['PATH']}",
        "FAKE_LOG": str(log),
        "FAKE_LISTED": listed,
        "FAKE_COUNT_EXIT": str(count_exit),
        "FAKE_PYTEST_EXIT": str(pytest_exit),
    }
    if skip is not None:
        env["CI_SKIP_BROWSER"] = skip
    done = subprocess.run(
        ["sh", str(REPO_ROOT / "scripts" / "ci.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    ran = log.read_text(encoding="utf-8").splitlines()
    assert ran[0] == "sync --locked"
    assert ran[-1] == "run --locked python scripts/check_licenses.py"  # every step runs
    return done.returncode, done.stdout, ran


@pytest.mark.parametrize("skip", [None, "", "0", "true"])
def test_the_browser_tests_run_unless_left_out(tmp_path: Path, skip: str | None) -> None:
    code, out, ran = _ci(tmp_path, skip)
    assert (code, out.splitlines()[-1]) == (0, "CI OK")
    assert "run --locked pytest" in ran
    assert "NOT RUN" not in out


def test_left_out_tests_are_counted(tmp_path: Path) -> None:
    code, out, ran = _ci(tmp_path, "1")
    assert (code, out.splitlines()[-1]) == (0, "CI OK")
    assert WITHOUT in ran
    assert "run --locked pytest" not in ran
    assert "CI_SKIP_BROWSER=1: 2 BROWSER TESTS WERE NOT RUN" in out


@pytest.mark.parametrize(
    ("listed", "count_exit"), [(TWO, 2), (TWO, 1), ("", 2), (NONE, 5), (NONE, 0), ("", 0)]
)
def test_a_count_that_fails_or_finds_none_fails(
    tmp_path: Path, listed: str, count_exit: int
) -> None:
    code, out, _ = _ci(tmp_path, "1", listed=listed, count_exit=count_exit)
    assert (code, out.splitlines()[-1]) == (1, "CI FAILED: browser-count")
    assert "BROWSER TESTS WERE NOT RUN" in out
    assert "CI OK" not in out


@pytest.mark.parametrize("skip", [None, "1"])
def test_failing_tests_fail(tmp_path: Path, skip: str | None) -> None:
    code, out, _ = _ci(tmp_path, skip, pytest_exit=1)
    assert (code, out.splitlines()[-1]) == (1, "CI FAILED: pytest")
