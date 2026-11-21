"""T-CON 5: the vendored contract in this repository matches its lock file.

There is no skip: a missing ``vendor/contract/`` or lock file fails. The copy
is made with ``tools/sync_contract.py`` after the contract is reviewed.
"""

import subprocess
import sys

from tools import sync_contract
from tools.repo_rules.common import REPO_ROOT


def test_vendored_contract_matches_lock() -> None:
    result = sync_contract.check(REPO_ROOT)
    assert result.ok, "\n".join(result.lines())


def _collected(*args: str) -> list[str]:
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in done.stdout.splitlines() if "::" in line]


def test_contract_tests_are_not_collected_here() -> None:
    """The copy's own tests (vendor/contract/tests/) run in the bench
    repository's CI, not in this one: neither the default run (testpaths) nor a
    run over the whole tree (--ignore=vendor) collects them."""
    assert (REPO_ROOT / "vendor" / "contract" / "tests").is_dir()
    for args in ((), (".",)):
        collected = _collected(*args)
        assert collected, args
        assert not any(node.startswith("vendor/") for node in collected), args
