"""normalize.py and checks.py stay inside the reconcile purity allowlist.

``mda/reconcile.py`` will import both (WI-010), so they are walked as if they were the
entry: the same allowlist, clock, file and builtin rules (``tools/repo_rules/
reconcile_purity.py``), starting from each module.
"""

import pytest

from tools.repo_rules import reconcile_purity
from tools.repo_rules.common import REPO_ROOT

ENTRIES = ["mda/normalize.py", "mda/checks.py"]


@pytest.mark.parametrize("entry", ENTRIES)
def test_entry_is_pure(entry: str) -> None:
    assert reconcile_purity.check(REPO_ROOT, entry=entry) == []


@pytest.mark.parametrize("entry", ENTRIES)
def test_entry_closure_reaches_the_contract(entry: str) -> None:
    walked = reconcile_purity.closure(REPO_ROOT, entry=entry)
    assert entry in walked
    assert "mda/__init__.py" in walked
    assert "vendor/contract/mdcontract/extraction.py" in walked


def test_checks_walk_includes_normalize() -> None:
    assert "mda/normalize.py" in reconcile_purity.closure(REPO_ROOT, entry="mda/checks.py")
