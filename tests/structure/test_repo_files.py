"""File listing used by the structure checks: git's view when the folder is a
git work tree, a pruned walk otherwise (the CI container has no .git)."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tools.repo_rules import common


def _write(root: Path, rel: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x\n", encoding="utf-8")


def test_walk_prunes_caches_and_top_level_envs(tmp_path: Path) -> None:
    for rel in [
        "mda/a.py",
        "mda/__pycache__/a.cpython-312.pyc",
        ".venv/lib/x.py",
        ".mypy_cache/x",
        ".ruff_cache/x",
        ".pytest_cache/x",
        ".git/config",
        "var/mda.sqlite3",
        # only the top-level .venv and .git are pruned; these are walked (review 18)
        "mda/node_modules/x.py",
        "mda/.venv/z.py",
        "mda/x.egg-info/y.py",
    ]:
        _write(tmp_path, rel)
    assert common.walk_files(tmp_path) == [
        "mda/.venv/z.py",
        "mda/a.py",
        "mda/node_modules/x.py",
        "mda/x.egg-info/y.py",
        "var/mda.sqlite3",
    ]
    assert common.git_files(tmp_path) is None
    assert common.repo_files(tmp_path) == common.walk_files(tmp_path)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_git_view_excludes_ignored_files(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _write(tmp_path, ".gitignore")
    (tmp_path / ".gitignore").write_text("var/\n", encoding="utf-8")
    _write(tmp_path, "mda/a.py")
    _write(tmp_path, "var/expected.yaml")
    assert common.git_files(tmp_path) == [".gitignore", "mda/a.py"]
    assert "var/expected.yaml" in common.all_files(tmp_path)


def test_references_resolve_aliases_and_relative_imports() -> None:
    import ast

    tree = ast.parse(
        "from . import sibling\n"
        "from ..pkg import thing as t\n"
        "import os.path as osp\n"
        "x = osp.join('a')\n"
    )
    names = {r.name for r in common.references(tree, current="mda.sub.mod")}
    assert "mda.sub.sibling" in names
    assert "mda.pkg.thing" in names
    assert "os.path.join" in names


@pytest.mark.skipif(
    not (common.REPO_ROOT / ".git").exists() or shutil.which("git") is None,
    reason="not a git checkout (the CI container has no .git)",
)
def test_repository_uses_git_listing_when_available() -> None:
    listed = common.git_files(common.REPO_ROOT)
    assert listed is not None
    assert "pyproject.toml" in listed
