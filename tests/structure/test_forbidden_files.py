"""No answer, case or form-definition files outside data/demo scenes (T-CON 5)."""

import os
from pathlib import Path

import pytest

from tools.repo_rules import forbidden_files
from tools.repo_rules.common import REPO_ROOT


def test_repository_has_no_forbidden_files() -> None:
    assert forbidden_files.check_repo(REPO_ROOT) == []


def _touch(root: Path, rel: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x: 1\n", encoding="utf-8")


@pytest.mark.parametrize(
    "rel",
    [
        "visible.yaml",
        "tests/fixtures/expected.yaml",
        "data/dev/d1/source.yaml",
        "case.yml",
        "Expected.YAML",
        "expected.json",
        "expected_v2.yaml",
        "d1.expected.yaml",
        "data/dev/visible-p1.yml",
        "data/dev/expected/d1.yaml",
        "source.json",
        "vendor/contract/examples/case.yaml",
        "mda/extract/l1.form.yaml",
        "l1.form.json",
        "forms/l1.yaml",
        "data/forms/l1.json",
        "data/demo/case.yaml",  # directly under data/demo, not in a scene
        "data/demo/s1/pack/c1/expected.yaml",  # deeper than the scene folder
        "data/demo/s1/forms/l1.form.yaml",
    ],
)
def test_planted_file_is_caught(tmp_path: Path, rel: str) -> None:
    _touch(tmp_path, rel)
    assert forbidden_files.check_repo(tmp_path), rel


@pytest.mark.parametrize(
    "rel",
    [
        "data/demo/scene1/case_input.yaml",
        "data/demo/scene1/case.yaml",
        "data/demo/scene2/expected.yaml",
        "vendor/contract/examples/example_case.yaml",
        "vendor/contract/examples/example_expected.yaml",
        "vendor/contract/schemas/expected.schema.json",
        "data/world/world.yaml",
        # a forms folder that is not a form definition (review 11)
        "mda/web/forms.py",
        "mda/web/forms/__init__.py",
        "mda/web/templates/mda/forms/approve.html",
        "templates/forms/approve.html",
        "mda/web/static/forms/a.css",
        "tests/forms/test_x.py",
    ],
)
def test_allowed_file_passes(tmp_path: Path, rel: str) -> None:
    _touch(tmp_path, rel)
    assert forbidden_files.check_repo(tmp_path) == [], rel


def test_ignored_and_cache_dirs(tmp_path: Path) -> None:
    _touch(tmp_path, ".venv/lib/site-packages/pkg/case.yaml")  # top-level venv is pruned
    _touch(tmp_path, "mda/__pycache__/case.yaml")  # caches are pruned
    _touch(tmp_path, "var/expected.yaml")  # a data folder is not pruned
    _touch(tmp_path, "mda/.venv/expected.yaml")  # a nested .venv is not pruned
    found = forbidden_files.check_repo(tmp_path)
    assert sorted(v.path for v in found) == ["mda/.venv/expected.yaml", "var/expected.yaml"]


def test_symbolic_links_are_caught(tmp_path: Path) -> None:
    _touch(tmp_path, "real/file.txt")
    os.symlink(tmp_path / "real" / "file.txt", tmp_path / "link.txt")
    os.symlink(tmp_path / "nowhere", tmp_path / "dangling")
    found = forbidden_files.check_repo(tmp_path)
    assert sorted(v.path for v in found) == ["dangling", "link.txt"]


def test_demo_scene_limit(tmp_path: Path) -> None:
    for i in range(forbidden_files.MAX_DEMO_SCENES):
        _touch(tmp_path, f"data/demo/scene{i}/case_input.yaml")
    assert forbidden_files.check_repo(tmp_path) == []
    _touch(tmp_path, "data/demo/scene_extra/case_input.yaml")
    found = forbidden_files.check_repo(tmp_path)
    assert len(found) == 1
    assert "scene folders" in found[0].message
