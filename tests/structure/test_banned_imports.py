"""Banned imports: the real repository is clean, planted violations are caught
by the AST check and by ruff's banned-api rule."""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from tools.repo_rules import banned_imports
from tools.repo_rules.common import REPO_ROOT


def test_repository_has_no_banned_imports() -> None:
    assert banned_imports.check_repo(REPO_ROOT) == []


PLANTED_AST = [
    "import fitz",
    "import fitz.utils",
    "import pymupdf",
    "from pymupdf import Document",
    "import pymupdf4llm",
    "import pdf2image",
    "from pdf2image import convert_from_path",
    "import poppler",
    "import popplerqt5",
    "from django.utils.safestring import mark_safe",
    "from django.utils.safestring import SafeString",
    "from django.utils.safestring import SafeText as S",
    "from django.utils.html import mark_safe",
    "from django.utils import safestring\nx = safestring.mark_safe('a')",
    "import django.utils.safestring\nx = django.utils.safestring.mark_safe('a')",
    "import django.utils.safestring as ss\nx = ss.SafeString('a')",
    "import importlib\nm = importlib.import_module('fitz')",
    "m = __import__('pdf2image')",
    "def f() -> None:\n    import fitz  # inside a function\n",
    "import fitz_old",
    "import mupdf",
    "from django.template.defaultfilters import safe",
    "from django.template.defaultfilters import safeseq",
    "from django.template import defaultfilters\nx = defaultfilters.safe('a')",
    "from django.utils.html import html_safe",
    "from django.utils.safestring import SafeData\nclass S(str, SafeData):\n    pass",
    # Poppler and MuPDF command-line tools, built here so this file stays clean
    "import subprocess\nsubprocess.run(['" + "pdf" + "toppm', 'a.pdf'])",
    "CMD = '" + "pdf" + "tocairo -png a.pdf out'",
    "CMD = '" + "mu" + "tool draw a.pdf'",
]


@pytest.mark.parametrize("source", PLANTED_AST)
def test_ast_check_catches_planted(source: str) -> None:
    assert banned_imports.check_source(source), source


ALLOWED = [
    "import pypdfium2",
    "from django.utils.html import escape, format_html",
    "import fitzroy_unrelated",  # top-level name is not fitz
    "x = 'import fitz'",  # a string is not an import
    "from django.template.defaultfilters import escape",
    "x = 'pdf to ppm'",
    'def f() -> None:\n    """We do not shell out to ' + "pdf" + 'toppm."""',
]


@pytest.mark.parametrize("source", ALLOWED)
def test_ast_check_allows(source: str) -> None:
    assert banned_imports.check_source(source) == []


def test_ruff_banned_api_mirrors_ast_rule() -> None:
    with (REPO_ROOT / "pyproject.toml").open("rb") as f:
        ruff_lint = tomllib.load(f)["tool"]["ruff"]["lint"]
    banned_api = set(ruff_lint["flake8-tidy-imports"]["banned-api"])
    assert banned_api >= banned_imports.RUFF_BANNED_API
    assert "TID" in ruff_lint["select"]


PLANTED_RUFF = [
    "import fitz\n",
    "import pymupdf\n",
    "import pdf2image\n",
    "import poppler\n",
    "from django.utils.safestring import mark_safe\n",
    "from django.utils.safestring import SafeString\n",
    "from django.utils.html import mark_safe\n",
    "from django.utils.html import html_safe\n",
    "from django.template.defaultfilters import safe\n",
    "from django.template.defaultfilters import safeseq\n",
    "import fitz_old\n",
    "import mupdf\n",
]


@pytest.mark.parametrize("source", PLANTED_RUFF)
def test_ruff_catches_planted(tmp_path: Path, source: str) -> None:
    planted = tmp_path / "planted.py"
    planted.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            str(REPO_ROOT / "pyproject.toml"),
            "--select",
            "TID251",
            str(planted),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "TID251" in result.stdout


def test_ruff_passes_clean_file(tmp_path: Path) -> None:
    planted = tmp_path / "clean.py"
    planted.write_text("import json\n\nprint(json.dumps(1))\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            str(REPO_ROOT / "pyproject.toml"),
            "--select",
            "TID251",
            str(planted),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_shell_scripts_are_scanned_for_commands(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "render.sh").write_text(
        "#!/bin/sh\n" + "pdf" + "toppm -r 150 in.pdf out\n", encoding="utf-8"
    )
    found = banned_imports.check_repo(tmp_path)
    assert [(v.path, v.line) for v in found] == [("scripts/render.sh", 2)]
