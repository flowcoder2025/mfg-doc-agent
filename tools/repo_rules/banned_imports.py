"""Banned imports across the repository (T-CON 3 and 4, plan 1 and 5.12).

* PDF rendering through PyMuPDF or Poppler: any module whose top-level name is
  ``fitz``, ``fitz_old`` or ``mupdf`` or starts with ``pymupdf``, ``poppler`` or
  ``pdf2image``. The Poppler and MuPDF command-line tools (``POPPLER_COMMANDS``)
  are banned as words in Python string constants and in shell scripts, so they
  cannot be run through ``subprocess``.
* Marking strings safe in Django: ``mark_safe``, ``SafeString``, ``SafeText``
  and ``html_safe`` (from ``django.utils.safestring`` or ``django.utils.html``)
  and the ``safe``/``safeseq`` template filters as functions
  (``django.template.defaultfilters``).

Imports, attribute chains through import aliases, and ``importlib.import_module``
or ``__import__`` with a constant name all count. Ruff's banned-api rule
(TID251, ``pyproject.toml``) mirrors the exact names in ``RUFF_BANNED_API``.
"""

import ast
import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from tools.repo_rules.common import Violation, matches, read_text, references, repo_files

BANNED_TOP_LEVEL_EXACT = frozenset({"fitz", "fitz_old", "mupdf"})
BANNED_TOP_LEVEL_PREFIXES = ("pymupdf", "poppler", "pdf2image")
BANNED_NAMES = frozenset(
    {
        "django.utils.safestring.mark_safe",
        "django.utils.safestring.SafeString",
        "django.utils.safestring.SafeText",
        "django.utils.safestring.SafeData",
        "django.utils.html.mark_safe",
        "django.utils.html.SafeString",
        "django.utils.html.html_safe",
        "django.template.defaultfilters.safe",
        "django.template.defaultfilters.safeseq",
    }
)

# Exact names that must also appear under [tool.ruff.lint.flake8-tidy-imports.banned-api].
RUFF_BANNED_API = (
    frozenset({"fitz", "fitz_old", "mupdf", "pymupdf", "pdf2image", "poppler"}) | BANNED_NAMES
)

# Written as concatenations so this module's own string constants stay clean.
_PDF_TOOL_TAILS = ("toppm", "tocairo", "images", "totext", "tohtml", "info", "separate", "unite")
POPPLER_COMMANDS = (*("pdf" + tail for tail in _PDF_TOOL_TAILS), "mu" + "tool")
_COMMAND_WORD = re.compile(r"\b(" + "|".join(POPPLER_COMMANDS) + r")\b")
SHELL_SUFFIXES = frozenset({".sh", ".bash", ".zsh"})


def banned_reason(name: str) -> str | None:
    top = name.split(".")[0]
    if top in BANNED_TOP_LEVEL_EXACT or top.startswith(BANNED_TOP_LEVEL_PREFIXES):
        return f"PDF rendering through PyMuPDF/Poppler is banned ({name})"
    for banned in BANNED_NAMES:
        if matches(name, banned):
            return f"marking strings safe is banned ({banned})"
    return None


def check_source(source: str, path: str = "<string>") -> list[Violation]:
    tree = ast.parse(source, filename=path)
    found: set[Violation] = set()
    for ref in references(tree):
        reason = banned_reason(ref.name)
        if reason:
            found.add(Violation(path, ref.line, reason))
    docstrings = {
        id(body[0].value)
        for owner in ast.walk(tree)
        if isinstance(owner, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and (body := owner.body)
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
    }
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            m = _COMMAND_WORD.search(node.value)
            if m:
                found.add(Violation(path, node.lineno, f"Poppler/MuPDF command {m.group(1)!r}"))
    return sorted(found)


def check_shell(text: str, path: str = "<string>") -> list[Violation]:
    found: list[Violation] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        m = _COMMAND_WORD.search(line)
        if m:
            found.append(Violation(path, lineno, f"Poppler/MuPDF command {m.group(1)!r}"))
    return found


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if rel.endswith(".py"):
            found.extend(check_source((root / rel).read_text(encoding="utf-8"), rel))
        elif PurePosixPath(rel).suffix in SHELL_SUFFIXES:
            text = read_text(root / rel)
            if text is not None:
                found.extend(check_shell(text, rel))
    return found


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, repo_files(root))
