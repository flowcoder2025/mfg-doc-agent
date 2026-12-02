"""The license text PyYAML's wheels need (libyaml compiled into ``yaml/_yaml``):
``tools/repo_rules/bundled_licenses.py``'s ``pyyaml`` rule, on a planted lock file."""

import shutil
from pathlib import Path

from tools.repo_rules import bundled_licenses
from tools.repo_rules.common import REPO_ROOT

LOCK_WITH_PYYAML = """
version = 1
requires-python = ">=3.12"

[[package]]
name = "PyYAML"
version = "6.0.3"
source = { registry = "https://pypi.org/simple" }
"""
TEXT = REPO_ROOT / "THIRD_PARTY_LICENSES" / "pyyaml" / "LICENSE"


def test_pyyaml_needs_its_license_text(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PYYAML, encoding="utf-8")
    found = bundled_licenses.check(tmp_path)
    assert [v.path for v in found] == ["THIRD_PARTY_LICENSES/pyyaml/LICENSE"]
    target = tmp_path / "THIRD_PARTY_LICENSES" / "pyyaml" / "LICENSE"
    target.parent.mkdir(parents=True)
    # PyYAML's text alone (named, but without libyaml's) is not enough.
    mit = TEXT.read_text(encoding="utf-8").split("\n\nlibyaml 0.2.5 (")[0].split("-\n\n", 1)[1]
    target.write_text("PyYAML\n" + mit, encoding="utf-8")
    (problem,) = bundled_licenses.check(tmp_path)
    assert "libyaml" in problem.message
    shutil.copy(TEXT, target)
    assert bundled_licenses.check(tmp_path) == []


def test_repository_keeps_the_pyyaml_text() -> None:
    assert "pyyaml" in bundled_licenses.RULES
    text = TEXT.read_text(encoding="utf-8")
    assert "Kirill Simonov" in text
    assert text.count("Permission is hereby granted") == 2
