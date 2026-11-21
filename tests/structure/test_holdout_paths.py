"""No holdout pack or path to it (T-GEN 9, this repository's part)."""

from pathlib import Path

import pytest

from tools.repo_rules import holdout_paths
from tools.repo_rules.common import REPO_ROOT


def test_repository_has_no_holdout_reference() -> None:
    assert holdout_paths.check_repo(REPO_ROOT) == []


def _write(root: Path, rel: str, data: str | bytes) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        p.write_bytes(data)
    else:
        p.write_text(data, encoding="utf-8")


@pytest.mark.parametrize(
    ("rel", "data"),
    [
        # contents of any text file, whatever its suffix (R7)
        ("mda/jobs.py", 'PACK = "/data/holdout/packs"\n'),
        ("mda/jobs.py", "# read the Holdout pack later\n"),
        (".env", "MDA_PACK=/data/holdout\n"),
        (".envrc", "export PACK=/data/holdout\n"),
        ("scripts/run_eval", "#!/bin/sh\nunzip /data/holdout.zip\n"),
        ("justfile", "eval:\n  mda run-case /data/holdout\n"),
        ("makefile", "eval:\n\tmda run-case /data/holdout\n"),
        ("Dockerfile.ci", "COPY holdout /pack\n"),
        ("tests/replay/r1.jsonl", '{"pack": "/data/holdout/p1"}\n'),
        ("notebook.ipynb", '{"cells": ["/data/holdout"]}\n'),
        ("data/x.csv", "a,/data/holdout\n"),
        ("conf.xml", "<p>/data/holdout</p>\n"),
        ("mda/web/templates/a.jinja", "{{ '/data/holdout' }}\n"),
        ("scripts/a.zsh", "ls /data/hold_out\n"),
        ("config.toml", 'pack = "packs/hold-out"\n'),
        # names of files and folders, any type
        ("data/holdout/p1.png", b"\x89PNG\r\n\x1a\n\0"),
        ("mda/holdout_eval.py", "X = 1\n"),
        ("docs/holdout.md", "notes\n"),
        # unreadable text that is not a known binary type
        ("mda/conf.json", '{"pack": "/data/holdout"}'.encode("utf-16")),
        ("pack.zip", b"PK\x03\x04\0\0"),
        # vendored files: path-shaped occurrences
        ("vendor/contract/mdcontract/paths.py", 'P = "packs/holdout/manifest.json"\n'),
        ("vendor/contract/schemas/x.json", '{"dir": "C:\\\\holdout\\\\p"}\n'),
    ],
)
def test_planted_reference_is_caught(tmp_path: Path, rel: str, data: str | bytes) -> None:
    _write(tmp_path, rel, data)
    assert holdout_paths.check_repo(tmp_path), rel


@pytest.mark.parametrize(
    ("rel", "data"),
    [
        ("docs/notes.md", "the holdout pack lives outside the repository\n"),
        ("README.rst", "holdout\n"),
        ("vendor/contract/mdcontract/split.py", 'SPLITS = ("dev", "holdout")\n'),
        ("data/dev/p1.png", b"\x89PNG holdout \0"),
        ("mda/control.py", "THRESHOLD = 1\n"),
    ],
)
def test_allowed_occurrence_passes(tmp_path: Path, rel: str, data: str | bytes) -> None:
    _write(tmp_path, rel, data)
    assert holdout_paths.check_repo(tmp_path) == [], rel


def test_self_files_are_excluded(tmp_path: Path) -> None:
    for rel in holdout_paths.SELF_FILES:
        _write(tmp_path, rel, 'WORD = "holdout"\n')
    assert holdout_paths.check_repo(tmp_path) == []
