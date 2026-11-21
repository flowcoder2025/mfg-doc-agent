"""Count the ways around the type checker (plan 1: ``Any``, ``cast`` and
checker-suppression comments are review targets).

Names are resolved through the module's imports, so ``from typing import Any as
Loose`` counts every use of ``Loose``.

* ``type_ignore``: comments containing ``type: ignore`` (found with
  ``tokenize``, so the words inside a string do not count),
* ``mypy_comment``: every comment starting with ``mypy:`` (inline
  configuration such as ``ignore-errors``, ``ignore_errors``,
  ``disable-error-code``, in any spelling),
* ``cast``: references to ``typing.cast`` (``typing_extensions`` too),
* ``any``: references to ``typing.Any``, including inside string annotations,
* ``no_type_check``: references to ``typing.no_type_check`` and
  ``typing.no_type_check_decorator``,
* ``noqa``: every ``noqa`` comment (silencing a lint rule, for example SLF001
  on a private attribute, is a way around the checks too).

The import line that brings ``Any``, ``cast`` or ``no_type_check`` in from
``typing`` or ``typing_extensions`` counts once more, so a module that only
re-exports them under another name is seen.

Counted over the repository's Python files except ``vendor/`` (the vendored
contract is reviewed in the bench repository and pinned by the lock file).
"""

import ast
import io
import re
import tokenize
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from tools.repo_rules.common import import_aliases, repo_files, resolve

_TYPE_IGNORE = re.compile(r"type:\s*ignore", re.IGNORECASE)
_MYPY_COMMENT = re.compile(r"^#\s*mypy\s*:", re.IGNORECASE)
_NOQA = re.compile(r"\bnoqa\b", re.IGNORECASE)

_TYPING = ("typing", "typing_extensions")
CAST = frozenset(f"{m}.cast" for m in _TYPING)
ANY = frozenset(f"{m}.Any" for m in _TYPING)
NO_TYPE_CHECK = frozenset(
    f"{m}.{n}" for m in _TYPING for n in ("no_type_check", "no_type_check_decorator")
)

CATEGORIES = ("type_ignore", "mypy_comment", "cast", "any", "no_type_check", "noqa")


@dataclass
class EscapeCounts:
    found: dict[str, list[str]] = field(default_factory=lambda: {c: [] for c in CATEGORIES})

    def add(self, category: str, where: str) -> None:
        self.found[category].append(where)

    def totals(self) -> dict[str, int]:
        return {c: len(self.found[c]) for c in CATEGORIES}

    def extend(self, other: "EscapeCounts") -> None:
        for c in CATEGORIES:
            self.found[c].extend(other.found[c])


def _annotation_nodes(tree: ast.AST) -> list[ast.expr]:
    nodes: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            args = node.args
            for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
                if a is not None and a.annotation is not None:
                    nodes.append(a.annotation)
            if node.returns is not None:
                nodes.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            nodes.append(node.annotation)
    return nodes


def _string_annotation_names(tree: ast.AST) -> list[tuple[ast.expr, int]]:
    """Name and attribute nodes parsed out of string annotations, with the line
    of the string."""
    out: list[tuple[ast.expr, int]] = []
    for ann in _annotation_nodes(tree):
        for sub in ast.walk(ann):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                try:
                    parsed = ast.parse(sub.value, mode="eval")
                except SyntaxError:
                    continue
                for inner in ast.walk(parsed):
                    if isinstance(inner, ast.Name | ast.Attribute):
                        out.append((inner, sub.lineno))
    return out


def count_source(source: str, rel: str = "<string>") -> EscapeCounts:
    counts = EscapeCounts()
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type != tokenize.COMMENT:
            continue
        where = f"{rel}:{tok.start[0]}"
        if _TYPE_IGNORE.search(tok.string):
            counts.add("type_ignore", where)
        if _MYPY_COMMENT.match(tok.string):
            counts.add("mypy_comment", where)
        if _NOQA.search(tok.string):
            counts.add("noqa", where)

    tree = ast.parse(source, filename=rel)
    aliases = import_aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in _TYPING:
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                where = f"{rel}:{node.lineno}"
                if full in CAST:
                    counts.add("cast", where)
                elif full in ANY:
                    counts.add("any", where)
                elif full in NO_TYPE_CHECK:
                    counts.add("no_type_check", where)
    seen: set[int] = set()
    candidates: list[tuple[ast.expr, int]] = [
        (n, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Name | ast.Attribute)
    ]
    candidates += _string_annotation_names(tree)
    for node, line in candidates:
        if id(node) in seen:
            continue
        seen.add(id(node))
        name = resolve(node, aliases)
        if name is None:
            continue
        where = f"{rel}:{line}"
        if name in CAST:
            counts.add("cast", where)
        elif name in ANY:
            counts.add("any", where)
        elif name in NO_TYPE_CHECK:
            counts.add("no_type_check", where)
    return counts


def counted_files(root: Path) -> list[str]:
    return [
        rel
        for rel in repo_files(root)
        if rel.endswith(".py") and PurePosixPath(rel).parts[:1] != ("vendor",)
    ]


def count_repo(root: Path) -> EscapeCounts:
    total = EscapeCounts()
    for rel in counted_files(root):
        total.extend(count_source((root / rel).read_text(encoding="utf-8"), rel))
    return total
