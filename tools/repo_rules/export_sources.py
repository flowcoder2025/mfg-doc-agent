"""The exports work nothing out again (WI-015, plan 5.13, T-APR 13; docs/WEB.md).

A row of a CSV is what was approved: the decision's snapshot, the document's allocations and
the master data. Code that reconciled again, or added up the ledger as it is now, would give
rows nobody approved. So no export module (``mda/exports.py``, any ``mda/exports_*.py`` and
everything under ``mda/exports/``):

* imports ``mda.reconcile`` or anything below it, in any form: aliased, relative, from the
  package (``from mda import reconcile``), as an attribute chain (``mda.reconcile.x`` after
  ``import mda``), or by ``importlib.import_module`` or ``__import__`` with a constant name.
  ``mda.reconcile_inputs`` (values and ``price_row``) is another module and is allowed;
* imports a name of ``BANNED_NAMES`` from any module, under any alias, or has an attribute of
  that name on anything (``review_inputs.allocated_sums``, also when the module was first
  bound to another name), or gives such a name to ``getattr`` as a constant;
* has a ``*`` import from ``mda`` or below, or a dynamic import whose target is not a constant
  or is relative: what they bring cannot be read here.

What it does not see: a function of another module that does one of these inside (it looks at
the export modules only; ``mda.review_inputs`` itself imports ``mda.reconcile``), a function
handed over as a value, names built at run time, and ``import_module`` under another name.
"""

import ast
from collections.abc import Iterable
from pathlib import Path

from tools.repo_rules.common import (
    Violation,
    matches,
    module_name_for,
    references,
    repo_files,
)

BANNED_MODULE = "mda.reconcile"
BANNED_NAMES = frozenset(
    {
        "allocated_sums",
        "ledger_for",
        "po_line_states",
        "prior_for",
        "reconcile",
        "reconcile_document",
        "review_view",
    }
)


def is_export(rel: str) -> bool:
    return rel.endswith(".py") and (
        rel == "mda/exports.py" or rel.startswith(("mda/exports_", "mda/exports/"))
    )


def export_files(root: Path) -> list[str]:
    return sorted(rel for rel in repo_files(root) if is_export(rel))


def check_source(
    source: str, rel: str, current: str = "", is_package: bool = False
) -> list[Violation]:
    """The rule on one file named ``rel`` whose module name is ``current``."""
    tree = ast.parse(source, filename=rel)
    found: dict[int, str] = {}
    for ref in references(tree, current=current, is_package=is_package):
        if ref.kind == "dynamic-unknown" or (
            ref.kind == "dynamic-import" and ref.name.startswith(".")
        ):
            found.setdefault(ref.line, "a dynamic import whose target cannot be read here")
        elif matches(ref.name, BANNED_MODULE):
            found.setdefault(ref.line, f"{ref.name}: an export reconciles nothing")
        elif ref.kind == "import-name" and ref.name.endswith(".*") and matches(ref.name, "mda"):
            found.setdefault(ref.line, f"{ref.name}: what it brings cannot be read here")
        elif ref.kind == "import-name" and ref.name.split(".")[-1] in BANNED_NAMES:
            found.setdefault(ref.line, f"{ref.name}: an export works nothing out again")
    for node in ast.walk(tree):
        name: object = None
        if isinstance(node, ast.Attribute):
            name = node.attr
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) > 1
            and isinstance(node.args[1], ast.Constant)
        ):
            name = node.args[1].value
        if isinstance(node, ast.expr) and name in BANNED_NAMES:
            found.setdefault(node.lineno, f".{name}: an export works nothing out again")
    return [Violation(rel, line, found[line]) for line in sorted(found)]


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in sorted(set(rel_paths)):
        if not is_export(rel):
            continue
        path = root / rel
        found.extend(
            check_source(
                path.read_text(encoding="utf-8"),
                rel,
                current=module_name_for(path, root),
                is_package=path.name == "__init__.py",
            )
        )
    return found


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, export_files(root))
