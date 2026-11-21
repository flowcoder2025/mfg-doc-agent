"""Template autoescape rules (plan 5.12): no ``|safe``, ``|safeseq``,
``{% autoescape off %}`` (Jinja: ``false``) or ``{% filter safe %}``.

A template file is any file under a directory named ``templates`` or any file
with a template suffix (``TEMPLATE_SUFFIXES``). The same patterns are applied to
string constants in Python files by ``tools/repo_rules/escaping.py``.
"""

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from tools.repo_rules.common import Violation, read_text, repo_files

TEMPLATE_SUFFIXES = frozenset({".html", ".htm", ".jinja", ".jinja2", ".j2", ".djhtml"})

PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # A single pipe (a filter), not the JavaScript "||" operator.
    (re.compile(r"(?<!\|)\|\s*safe(?:seq)?\b"), "the safe/safeseq filter disables escaping"),
    (
        re.compile(r"\{%-?\s*autoescape\s+(?:off|false)\s*-?%\}", re.IGNORECASE),
        "autoescape off disables escaping",
    ),
    (
        re.compile(r"\{%-?\s*filter\s+[^%]*\bsafe(?:seq)?\b"),
        "filter safe disables escaping",
    ),
)


def is_template(rel: str) -> bool:
    p = PurePosixPath(rel)
    return p.suffix.lower() in TEMPLATE_SUFFIXES or "templates" in p.parts[:-1]


def check_text(text: str, path: str = "<string>", first_line: int = 1) -> list[Violation]:
    found: list[Violation] = []
    for offset, line in enumerate(text.splitlines()):
        for pattern, reason in PATTERNS:
            if pattern.search(line):
                found.append(Violation(path, first_line + offset, reason))
    return found


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if not is_template(rel):
            continue
        text = read_text(root / rel)
        if text is not None:
            found.extend(check_text(text, rel))
    return found


def template_files(root: Path) -> list[str]:
    return [rel for rel in repo_files(root) if is_template(rel)]


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, repo_files(root))
