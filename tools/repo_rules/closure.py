"""Import closure over repository modules, shared by the reconcile purity check
and the extractor surface check.

Starting from entry files, imports are followed through modules found in the
repository: ``mda.*`` from the repository root and ``mdcontract.*`` from
``vendor/contract/`` (the vendored contract keeps the package at
``vendor/contract/mdcontract/``). The ``__init__.py`` of every parent package is
included, because importing a module runs it. Relative imports are resolved.
Every import counts, including ones inside functions and ``TYPE_CHECKING``
blocks. Modules outside the repository are not followed; callers judge them by
name.

An import of an internal package (``INTERNAL_ROOTS``) that does not resolve to a
file is reported, so a different layout cannot hide a module from the walk. A
folder without ``__init__.py`` (a namespace package) is not followed; the message
says to check for one.
"""

import ast
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from tools.repo_rules.common import Reference, Violation, module_name_for, references

INTERNAL_ROOTS = frozenset({"mda", "mdcontract"})


def default_search_roots(root: Path) -> list[Path]:
    return [root, root / "vendor" / "contract"]


def module_file(name: str, search_roots: list[Path]) -> Path | None:
    if not name:
        return None
    parts = name.split(".")
    for base in search_roots:
        as_module = base.joinpath(*parts).with_suffix(".py")
        if as_module.is_file():
            return as_module
        as_package = base.joinpath(*parts, "__init__.py")
        if as_package.is_file():
            return as_package
    return None


def parent_inits(name: str, search_roots: list[Path]) -> list[Path]:
    parts = name.split(".")
    found: list[Path] = []
    for i in range(1, len(parts)):
        init = module_file(".".join(parts[:i]), search_roots)
        if init is not None and init.name == "__init__.py":
            found.append(init)
    return found


def owning_root(path: Path, search_roots: list[Path]) -> Path:
    # The most specific root wins (vendor/contract is inside the repository root).
    candidates = [r for r in search_roots if path.is_relative_to(r)]
    return max(candidates, key=lambda r: len(r.parts))


def display(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


@dataclass(frozen=True)
class Visited:
    path: Path
    module: str
    chain: str
    tree: ast.Module
    refs: list[Reference]


@dataclass(frozen=True)
class Walk:
    modules: list[Visited]
    unresolved: list[Violation]


def _is_internal(name: str) -> bool:
    return name.split(".")[0] in INTERNAL_ROOTS


def walk(root: Path, entries: list[str], search_roots: list[Path] | None = None) -> Walk:
    """Breadth-first walk over the repository modules reachable from ``entries``
    (paths relative to ``root``)."""
    roots = search_roots if search_roots is not None else default_search_roots(root)
    chains: dict[Path, str] = {}
    queue: deque[Path] = deque()
    for entry in entries:
        entry_path = root / entry
        if entry_path not in chains:
            chains[entry_path] = display(entry_path, root)
            queue.append(entry_path)
        entry_name = module_name_for(entry_path, owning_root(entry_path, roots))
        for init in parent_inits(entry_name, roots):
            if init not in chains:
                chains[init] = f"{chains[entry_path]} -> {display(init, root)}"
                queue.append(init)

    modules: list[Visited] = []
    unresolved: list[Violation] = []
    while queue:
        path = queue.popleft()
        current = module_name_for(path, owning_root(path, roots))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        refs = references(tree, current=current, is_package=path.name == "__init__.py")
        modules.append(Visited(path, current, chains[path], tree, refs))
        for ref in refs:
            if ref.kind not in {"import", "import-name", "dynamic-import"}:
                continue
            target = module_file(ref.name, roots)
            if target is None and ref.kind != "import-name" and _is_internal(ref.name):
                unresolved.append(
                    Violation(
                        display(path, root),
                        ref.line,
                        f"cannot find repository module {ref.name} (import chain: {chains[path]});"
                        " check whether it is a folder without __init__.py (add one)",
                    )
                )
            targets = [target] if target is not None else []
            targets.extend(parent_inits(ref.name, roots))
            for t in targets:
                if t not in chains:
                    chains[t] = f"{chains[path]} -> {display(t, root)}"
                    queue.append(t)
    return Walk(modules, unresolved)
