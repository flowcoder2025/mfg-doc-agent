"""Where extractors are called and where the provider SDK is imported (WI-008).

The cost ceiling and the cost ledger are kept by the read job layer around each
extractor call (``mda/jobs.py``, docs/cost.md). A call made anywhere else would
reach the provider without the check or the ledger line, and an import of the
provider SDK outside the provider layer could make a call that no extractor makes.
Two rules over the application's Python files: ``mda/``, ``scripts/`` and
``manage.py``. Tests (``tests/``) and the structure tools (``tools/``) are not the
application and are not read; neither is ``vendor/``.

C1  An attribute named ``extract`` is read (called, passed on, stored) only in
    ``CALL_SITE`` (``mda/jobs.py``), and so is ``getattr(x, "extract")`` with that
    constant name. A ``def extract`` is a definition, not a read, and the package
    path ``mda.extract`` (``import mda.extract.fake`` and its use) is not an
    attribute of an extractor.
C2  ``anthropic``, ``httpx2`` and ``httpx`` (and their submodules) are imported
    only in ``SDK_SITE`` (``mda/extract/provider_anthropic.py``): ``import``,
    ``from ... import``, and ``importlib.import_module`` or ``__import__`` with a
    constant name. A dynamic import whose target is not a constant cannot be
    checked and is a violation too.

What it does not see (code written to hide a call gets past it; the reviews look
for that, this check does not): an ``extract`` reached by a name built at run time
(``getattr(x, name)``), through ``getattr`` or ``import_module`` under another name
(``g = getattr; g(x, "extract")``, ``from importlib import import_module as im``),
``operator.attrgetter`` or ``operator.methodcaller("extract", ...)``,
``x.__getattribute__("extract")`` or ``vars()``; the provider layer called
directly (``AnthropicLayer(...).call``, an extractor's ``_layer`` or ``_one_call``),
which needs no ``extract``; the SDK's names re-exported by an allowed module and
imported from there; the SDK reached through an object another module hands over;
and a library method of the same name on another object (``zipfile.ZipFile.extract``
would be refused here: none is used).
"""

import ast
from collections.abc import Iterable
from pathlib import Path

from tools.repo_rules.common import (
    Violation,
    import_aliases,
    matches,
    module_name_for,
    references,
    repo_files,
    resolve,
)

CALL_SITE = "mda/jobs.py"
SDK_SITE = "mda/extract/provider_anthropic.py"
SDK_MODULES = ("anthropic", "httpx2", "httpx")
EXTRACT = "extract"
EXTRACT_PACKAGE = "mda.extract"
APP_PREFIXES = ("mda/", "scripts/")
APP_FILES = frozenset({"manage.py"})


def is_application(rel: str) -> bool:
    return rel.endswith(".py") and (rel in APP_FILES or rel.startswith(APP_PREFIXES))


def _getattr_extract(node: ast.Call) -> bool:
    func = node.func
    if not (isinstance(func, ast.Name) and func.id == "getattr") or len(node.args) < 2:
        return False
    name = node.args[1]
    return isinstance(name, ast.Constant) and name.value == EXTRACT


def extract_reads(tree: ast.AST, aliases: dict[str, str]) -> list[int]:
    """Lines that read an attribute ``extract`` (C1), the package path aside."""
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == EXTRACT:
            if resolve(node, aliases) == EXTRACT_PACKAGE:
                continue
            lines.append(node.lineno)
        elif isinstance(node, ast.Call) and _getattr_extract(node):
            lines.append(node.lineno)
    return sorted(set(lines))


def check_source(
    source: str, rel: str, current: str = "", is_package: bool = False
) -> list[Violation]:
    """C1 and C2 on one application file named ``rel`` (repository-relative)."""
    tree = ast.parse(source, filename=rel)
    aliases = import_aliases(tree, current=current, is_package=is_package)
    found: list[Violation] = []
    if rel != CALL_SITE:
        for line in extract_reads(tree, aliases):
            msg = (
                f"an extractor's extract is read here; only {CALL_SITE} calls extractors"
                " (it checks the cost ceiling and writes the ledger around the call)"
            )
            found.append(Violation(rel, line, msg))
    if rel != SDK_SITE:
        for ref in references(tree, current=current, is_package=is_package):
            if ref.kind == "dynamic-unknown":
                msg = (
                    "a dynamic import whose target is not a constant;"
                    f" only {SDK_SITE} may import the provider SDK"
                )
                found.append(Violation(rel, ref.line, msg))
            elif ref.kind in ("import", "dynamic-import") and any(
                matches(ref.name, module) for module in SDK_MODULES
            ):
                msg = f"{ref.name} is imported here; only {SDK_SITE} imports the provider SDK"
                found.append(Violation(rel, ref.line, msg))
    return found


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in sorted(set(rel_paths)):
        if not is_application(rel):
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
    return check_files(root, repo_files(root))
