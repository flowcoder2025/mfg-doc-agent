"""The vendored contract is installed and typed: ``import mdcontract`` works,
its version is the locked one, and mypy strict mode sees its enums."""

import json
import subprocess
import sys
from collections.abc import Callable
from enum import StrEnum
from importlib import metadata
from pathlib import Path

import mdcontract
import pytest
from mdcontract.enums import ChoiceKind, FailureKind, RuleResult, SummaryState

from tests import contract_probe

REPO = Path(__file__).resolve().parent.parent
PROBE = REPO / "tests" / "contract_probe.py"


def test_version_matches_lock() -> None:
    lock = json.loads((REPO / "vendor" / "contract.lock.json").read_text(encoding="utf-8"))
    assert mdcontract.__version__ == lock["contract_version"]
    assert metadata.version("mdcontract") == lock["contract_version"]


def test_contract_is_imported_from_the_vendored_copy() -> None:
    assert Path(mdcontract.__file__).resolve().is_relative_to(REPO / "vendor" / "contract")
    assert (Path(mdcontract.__file__).parent / "py.typed").is_file()


def test_closed_sets_have_the_planned_members() -> None:
    assert [m.value for m in RuleResult] == ["MATCH", "WITHIN", "MISMATCH", "NA", "HUMAN"]
    assert [m.value for m in SummaryState] == ["clean", "needs_review", "blocked"]
    assert len(FailureKind) == 6
    assert len(ChoiceKind) == 5


@pytest.mark.parametrize(
    ("enum", "label"),
    [
        (RuleResult, contract_probe.rule_result_label),
        (SummaryState, contract_probe.summary_state_label),
        (FailureKind, contract_probe.failure_kind_label),
        (ChoiceKind, contract_probe.choice_kind_label),
    ],
)
def test_probe_covers_every_member(enum: type[StrEnum], label: Callable[..., str]) -> None:
    assert [label(m) for m in enum] == [m.value.lower() for m in enum]


def _mypy(target: Path, cache: Path) -> subprocess.CompletedProcess[str]:
    config = target.parent / "mypy.ini"
    config.write_text("[mypy]\nstrict = True\nwarn_unreachable = True\n", encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(config),
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def _drop_case(source: str, case: str) -> str:
    lines = source.splitlines(keepends=True)
    i = next(n for n, line in enumerate(lines) if line.strip() == f"case {case}:")
    return "".join(lines[:i] + lines[i + 2 :])


def test_mypy_fails_when_a_branch_is_missing(tmp_path: Path) -> None:
    source = PROBE.read_text(encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    complete = work / "probe_complete.py"
    complete.write_text(source, encoding="utf-8")
    ok = _mypy(complete, tmp_path / "cache")
    assert ok.returncode == 0, ok.stdout + ok.stderr

    dropped = source
    for case in [
        "RuleResult.HUMAN",
        "SummaryState.BLOCKED",
        "FailureKind.INTERRUPTED",
        "ChoiceKind.DOC_TYPE",
    ]:
        dropped = _drop_case(dropped, case)
    broken_dir = tmp_path / "broken"
    broken_dir.mkdir()
    broken = broken_dir / "probe_broken.py"
    broken.write_text(dropped, encoding="utf-8")
    failed = _mypy(broken, tmp_path / "cache")
    assert failed.returncode == 1, failed.stdout
    errors = [line for line in failed.stdout.splitlines() if "assert_never" in line]
    assert len(errors) == 4, failed.stdout
    for name in ["RuleResult", "SummaryState", "FailureKind", "ChoiceKind"]:
        assert any(name in line for line in errors), failed.stdout
