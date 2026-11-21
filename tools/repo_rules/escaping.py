"""Escaping rules in Python code (plan 5.12), beyond banned names.

* ``format_html`` and ``format_html_join`` (``django.utils.html``): the format
  string, given by position or as ``format_string=``, must be a string
  constant. ``format_html(f"<td>{value}</td>")`` interpolates before escaping
  and returns a SafeString.
* ``autoescape`` stays the constant ``True`` wherever it is set: as a keyword
  argument, a dictionary key (template ``OPTIONS``), an attribute
  (``context.autoescape = False``, annotated or augmented too), a subscript key
  (``options["autoescape"] = False``), or the name given to ``setattr``.
* No ``__html__`` method or attribute: Django treats such objects as already
  safe. (``SafeData`` and friends are banned names in ``banned_imports``.)
* String constants that look like templates (they contain ``{{`` or ``{%``) are
  checked with the template patterns of ``tools/repo_rules/templates.py``
  (``Template("{{ v|safe }}")``). Other strings (a regular expression, a help
  text) are not templates.

Scope: every Python file in the repository except ``SELF_FILES`` (the template
pattern module and the tests that plant these patterns as strings).
"""

import ast
from collections.abc import Iterable
from pathlib import Path

from tools.repo_rules import templates
from tools.repo_rules.common import Violation, dotted, import_aliases, repo_files, resolve

FORMAT_FUNCTIONS = {
    "django.utils.html.format_html": 0,
    "django.utils.html.format_html_join": 1,
}
SELF_FILES = frozenset(
    {
        "tools/repo_rules/templates.py",
        "tools/repo_rules/escaping.py",
        "tests/structure/test_templates.py",
        "tests/structure/test_escaping.py",
    }
)


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _is_str_constant(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _format_string(call: ast.Call, position: int) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == "format_string":
            return kw.value
    return call.args[position] if len(call.args) > position else None


def _names_autoescape(target: ast.expr) -> bool:
    if isinstance(target, ast.Attribute):
        return target.attr == "autoescape"
    if isinstance(target, ast.Subscript):
        return isinstance(target.slice, ast.Constant) and target.slice.value == "autoescape"
    return False


def check_source(source: str, path: str = "<string>") -> list[Violation]:
    tree = ast.parse(source, filename=path)
    aliases = import_aliases(tree)
    found: list[Violation] = []

    def autoescape_off(line: int) -> None:
        found.append(Violation(path, line, "autoescape must stay True"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = resolve(node.func, aliases)
            if name in FORMAT_FUNCTIONS and not _is_str_constant(
                _format_string(node, FORMAT_FUNCTIONS[name])
            ):
                found.append(
                    Violation(path, node.lineno, f"{name}: format string must be a constant")
                )
            for kw in node.keywords:
                if kw.arg == "autoescape" and not _is_true(kw.value):
                    autoescape_off(node.lineno)
            func_chain = dotted(node.func) or [""]
            if (
                func_chain[-1] in {"setattr", "__setattr__"}
                and len(node.args) > 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == "autoescape"
                and not _is_true(node.args[2])
            ):
                autoescape_off(node.lineno)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "autoescape"
                    and not _is_true(value)
                ):
                    autoescape_off(node.lineno)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "__html__":
            found.append(Violation(path, node.lineno, "__html__ marks objects safe"))
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            assigned: ast.expr | None = node.value
            for t in targets:
                if (isinstance(t, ast.Name) and t.id == "__html__") or (
                    isinstance(t, ast.Attribute) and t.attr == "__html__"
                ):
                    found.append(Violation(path, node.lineno, "__html__ marks objects safe"))
                direct = _names_autoescape(t)
                nested = not direct and any(
                    isinstance(sub, ast.expr) and _names_autoescape(sub) for sub in ast.walk(t)
                )
                if (
                    direct and (isinstance(node, ast.AugAssign) or not _is_true(assigned))
                ) or nested:
                    autoescape_off(node.lineno)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and ("{{" in node.value or "{%" in node.value)
        ):
            found.extend(templates.check_text(node.value, path, first_line=node.lineno))
    return found


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if rel.endswith(".py") and rel not in SELF_FILES:
            found.extend(check_source((root / rel).read_text(encoding="utf-8"), rel))
    return found


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, repo_files(root))
