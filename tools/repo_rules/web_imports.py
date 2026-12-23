"""The screens do not reach the database themselves (WI-012, docs/WEB.md).

``mda/web/`` reads through ``mda.screens`` and writes through ``mda.review_writes``,
``mda.ledger`` and ``mda.jobs``, which keep the checks, the locks and the events. A view that
had a model or a cursor in its hands could write around them. So no Python file under
``mda/web/`` names ``mda.models`` or ``django.db`` (or anything below them):

* ``import`` and ``from ... import``, with an alias or not, relative (``from .. import
  models``) or absolute (``from mda import models``), anywhere in the file;
* an attribute chain through an imported name (``import mda`` and ``mda.models.Document``);
* ``importlib.import_module`` or ``__import__`` with a constant name. One whose target is not
  a constant, or is relative (``".models"``), cannot be checked and is a violation too.

What it does not see: a model re-exported by an allowed module (``mda.jobs.Document``; mypy's
strict mode refuses that import), a model or connection handed over as a value or reached from
an object (``type(row).objects``), ``django.apps.apps.get_model``, names built at run time,
``import_module`` under another name (``from importlib import import_module as load``), and an
attribute chain through an alias that is bound again elsewhere in the file (aliases are read
per file, not per function: the last binding counts; the import itself is still seen).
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

WEB_PREFIX = "mda/web/"
BANNED = ("mda.models", "django.db")


def is_web(rel: str) -> bool:
    return rel.startswith(WEB_PREFIX) and rel.endswith(".py")


def web_files(root: Path) -> list[str]:
    return sorted(rel for rel in repo_files(root) if is_web(rel))


def check_source(
    source: str, rel: str, current: str = "", is_package: bool = False
) -> list[Violation]:
    """The rule on one file named ``rel`` whose module name is ``current``."""
    tree = ast.parse(source, filename=rel)
    found: dict[int, Violation] = {}
    for ref in references(tree, current=current, is_package=is_package):
        if ref.kind == "dynamic-unknown" or (
            ref.kind == "dynamic-import" and ref.name.startswith(".")
        ):
            msg = "a dynamic import whose target cannot be read here"
        elif any(matches(ref.name, module) for module in BANNED):
            msg = f"{ref.name} is used here; the screens read through mda.screens and write"
            msg += " through mda.review_writes, mda.ledger and mda.jobs"
        else:
            continue
        found.setdefault(ref.line, Violation(rel, ref.line, msg))
    return [found[line] for line in sorted(found)]


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in sorted(set(rel_paths)):
        if not is_web(rel):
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
    return check_files(root, web_files(root))
