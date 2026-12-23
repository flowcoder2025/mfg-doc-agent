"""The path shape of ``data/dev/`` (``tools/repo_rules/dev_page_paths.py``)."""

import errno
import os
from pathlib import Path

import pytest

from tools.repo_rules import dev_page_paths
from tools.repo_rules.common import REPO_ROOT


def _touch(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")


def test_repository_dev_pages_have_the_shape() -> None:
    assert dev_page_paths.dev_files(REPO_ROOT) != []  # there is something to check
    assert dev_page_paths.check_repo(REPO_ROOT) == []


@pytest.mark.parametrize(
    "rel",
    [
        "data/dev/a1b2c/clean/p1.png",
        "data/dev/00000/scan/p8.png",
        "data/demo/scene/anything.txt",  # another folder
        "data/development/notes.txt",
    ],
)
def test_right_paths_pass(tmp_path: Path, rel: str) -> None:
    _touch(tmp_path, rel)
    assert dev_page_paths.check_repo(tmp_path) == []


@pytest.mark.parametrize(
    "rel",
    [
        ".gitkeep",
        "a1b2c/.gitkeep",
        "a1b2c/p1.png",
        "a1b2c/clean/p0.png",
        "a1b2c/clean/p9.png",
        "a1b2c/clean/p10.png",
        "a1b2c/clean/p1.jpg",
        "a1b2c/clean/p1.PNG",
        "a1b2c/clean/p1.png.txt",
        "a1b2c/clean/p1.png\n",
        "a1b2c/clean/more/p1.png",
        "a1b2c/photo/p1.png",
        "a1b2/clean/p1.png",
        "a1b2cd/clean/p1.png",
        "A1b2c/clean/p1.png",
        "a1-2c/clean/p1.png",
        "a1b2c/clean/__pycache__/x.pyc",  # a folder the other walks skip
    ],
)
def test_wrong_paths_are_caught(tmp_path: Path, rel: str) -> None:
    _touch(tmp_path, "data/dev/zzzzz/clean/p1.png")
    _touch(tmp_path, f"data/dev/{rel}")
    assert [v.path for v in dev_page_paths.check_repo(tmp_path)] == [f"data/dev/{rel}"]


def test_a_git_ignored_file_is_caught(tmp_path: Path) -> None:
    # The check never asks git, so no repository is needed to show it.
    (tmp_path / ".gitignore").write_text(".DS_Store\n", encoding="utf-8")
    _touch(tmp_path, "data/dev/a1b2c/.DS_Store")
    assert [v.path for v in dev_page_paths.check_repo(tmp_path)] == ["data/dev/a1b2c/.DS_Store"]


def test_symbolic_links_are_caught(tmp_path: Path) -> None:
    _touch(tmp_path, "data/dev/a1b2c/clean/p1.png")
    (tmp_path / "data/dev/a1b2c/clean/p2.png").symlink_to("p1.png")
    (tmp_path / "data/dev/a1b2c/scan").symlink_to("clean")
    (tmp_path / "data/dev/b1b2c").symlink_to("nowhere")
    assert [(v.path, v.message) for v in dev_page_paths.check_repo(tmp_path)] == [
        ("data/dev/a1b2c/clean/p2.png", "symbolic link"),
        ("data/dev/a1b2c/scan", "symbolic link"),
        ("data/dev/b1b2c", "symbolic link"),
    ]


def test_the_folder_itself_is_not_a_link(tmp_path: Path) -> None:
    _touch(tmp_path, "elsewhere/a1b2c/clean/p1.png")
    (tmp_path / "data").mkdir()
    (tmp_path / "data/dev").symlink_to("../elsewhere")
    assert [v.path for v in dev_page_paths.check_repo(tmp_path)] == ["data/dev"]


def test_a_folder_that_cannot_be_read_is_a_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The refusal is put in by hand: root (the CI container) reads any folder.
    _touch(tmp_path, "data/dev/a1b2c/clean/p1.png")
    _touch(tmp_path, "data/dev/b1b2c/scan/p1.png")
    closed = tmp_path / "data/dev/a1b2c/clean"
    scandir = os.scandir

    def refuse(path: str) -> object:
        if Path(path) == closed:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", refuse)
    (found,) = dev_page_paths.check_repo(tmp_path)
    assert found.path == "data/dev/a1b2c/clean"
    assert "cannot be read" in found.message


def test_a_file_in_place_of_the_folder_is_a_violation(tmp_path: Path) -> None:
    _touch(tmp_path, "data/dev")
    assert [v.path for v in dev_page_paths.check_repo(tmp_path)] == ["data/dev"]
