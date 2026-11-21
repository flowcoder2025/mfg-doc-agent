"""Nothing machine-specific or secret in the repository. Planted values are
built at run time so that this file itself stays clean."""

from pathlib import Path

import pytest

from tools.repo_rules import public_safety
from tools.repo_rules.common import REPO_ROOT

SLASH = "/"
HOME_MAC = SLASH + "Us" + "ers" + SLASH
VOLUMES = SLASH + "Vol" + "umes" + SLASH
HOME_LINUX = SLASH + "ho" + "me" + SLASH


def test_repository_is_publishable() -> None:
    assert public_safety.check_repo(REPO_ROOT) == []


PLANTED = [
    HOME_MAC + "someone/project/file.py",
    "cd " + VOLUMES + "disk/dev",
    HOME_LINUX + "someone/.cache",
    "host = '" + ".".join(["10", "1", "2", "3"]) + "'",
    "addr " + ".".join(["172", "20", "0", "5"]),
    "addr " + ".".join(["192", "168", "1", "10"]),
    "addr " + ".".join(["100", "100", "7", "8"]),
    "key = '" + "sk" + "-ant-" + "api03" + "x" * 20 + "'",
    "key = " + "sk" + "-" + "A" * 32,
    "token " + "gh" + "p_" + "a" * 36,
    "token " + "github" + "_pat_" + "a" * 30,
    "id " + "AK" + "IA" + "B" * 16,
    "-----" + "BEGIN " + "OPENSSH PRIVATE KEY" + "-----",
    "a " + chr(0x2014) + " b",
    # Codex 6: a home folder without a trailing slash, and a non-ASCII name
    "DATA_DIR=" + HOME_LINUX + "reviewer",
    'root = "' + HOME_LINUX + "\ub9ac\ubdf0\uc5b4" + '"',
    "cd " + HOME_MAC + "someone",
    "C:" + "\\" + "Us" + "ers" + "\\" + "someone" + "\\x",
    "p = 'C:" + "\\\\" + "Us" + "ers" + "\\\\" + "someone'",
    "token " + "h" + "f_" + "a" * 34,
    "file://" + HOME_MAC + "someone/x",
    "file://" + VOLUMES + "disk/x",
    "PATH=/usr/bin:" + HOME_MAC + "someone/bin",
    "key " + "AI" + "za" + "B" * 35,
]


@pytest.mark.parametrize("line", PLANTED)
def test_planted_line_is_caught(line: str) -> None:
    assert public_safety.check_text(line), line


@pytest.mark.parametrize(
    "line",
    [
        "ALLOWED_HOSTS = ['localhost', '127.0.0.1']",
        "version = '6.0.12.20261113'",
        "range 10.2.3",
        "addr " + ".".join(["172", "15", "0", "1"]),
        "addr " + ".".join(["100", "63", "0", "1"]),
        'export PATH="$HOME/.local/bin:$PATH"',
        "a - b, a -- b",
        "the key lives in a secrets folder outside the repository",
        "see https://docs.example.org" + HOME_LINUX + "guide/",
        "mask" + "-ant-" + "colony12345",
        "path=" + HOME_LINUX,
    ],
)
def test_clean_line_passes(line: str) -> None:
    assert public_safety.check_text(line) == [], line


def test_planted_tree(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "notes.md").write_text("see " + HOME_MAC + "x/y\n", encoding="utf-8")
    (tmp_path / "data.png").write_bytes(b"\x89PNG\0" + HOME_MAC.encode())
    (tmp_path / "ok.py").write_text("X = 1\n", encoding="utf-8")
    found = public_safety.check_repo(tmp_path)
    assert [(v.path, v.line) for v in found] == [("docs/notes.md", 1)]
