"""``mda/reconcile.py`` stays pure (T-CON 3, plan 3.1): no database, clock,
randomness, network or environment, directly or through any repository module
it imports.

This is an allowlist. Every module reached from ``mda/reconcile.py`` (see
``tools/repo_rules/closure.py`` for how the walk follows imports) may import
only:

* repository modules (``mda.*``, ``mdcontract.*``), which are then walked too,
  and must resolve to a file,
* the standard-library modules in ``ALLOWED_STDLIB``,
* from ``pydantic``, only the names in ``PYDANTIC_NAMES`` (model and validation
  building blocks; not ``pydantic.v1``, ``pydantic.deprecated``, file and import
  types such as ``FilePath`` or ``ImportString``, or clock-dependent types such
  as ``PastDate``).

Anything else is a violation, Django included. Further rules in every walked
module:

* no attribute named ``now``, ``utcnow`` or ``today``, on any receiver
  (``date.today()``, ``due.today()``, ``D = datetime.date; D.today``), and no
  ``getattr(x, "today")``; pass the reference date in (``as_of``),
* no attribute named ``parse_file_as``, ``parse_file`` or ``load_file`` (the
  pydantic APIs that read files), on any receiver,
* no call to the builtins in ``BANNED_BUILTINS`` (files, input, dynamic code,
  per-process values such as ``hash`` and ``id``),
* no dynamic import with a name that is not a constant.
"""

import ast
from pathlib import Path

from tools.repo_rules.closure import Walk, display, walk
from tools.repo_rules.common import Violation

ENTRY = "mda/reconcile.py"

ALLOWED_STDLIB = frozenset(
    {
        "__future__",
        "abc",
        "collections",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "fractions",
        "functools",
        "hashlib",  # the decision digest (G2)
        "itertools",
        "json",  # canonical serialization for the digest (G2)
        "math",
        "operator",
        "re",
        "typing",
        "typing_extensions",
        "unicodedata",
    }
)
ALLOWED_THIRD_PARTY = frozenset({"pydantic"})
INTERNAL = frozenset({"mda", "mdcontract"})
# What may be taken from pydantic: model, validation and serialization building
# blocks (the contract's imports and their close kin). Pure: no files, clock or imports.
PYDANTIC_NAMES = frozenset(
    {
        "AfterValidator",
        "BaseModel",
        "BeforeValidator",
        "ConfigDict",
        "Field",
        "JsonValue",
        "NonNegativeInt",
        "PositiveInt",
        "PrivateAttr",
        "RootModel",
        "SerializationInfo",
        "StrictBool",
        "StrictInt",
        "StrictStr",
        "StringConstraints",
        "TypeAdapter",
        "ValidationError",
        "ValidationInfo",
        "ValidatorFunctionWrapHandler",
        "computed_field",
        "field_serializer",
        "field_validator",
        "model_serializer",
        "model_validator",
    }
)

CLOCK_ATTRIBUTES = frozenset({"now", "utcnow", "today"})
FILE_ATTRIBUTES = frozenset({"parse_file_as", "parse_file", "load_file"})
BANNED_BUILTINS = frozenset(
    {"open", "input", "exec", "eval", "compile", "__import__", "hash", "id", "breakpoint"}
)


def allowed_module(name: str) -> bool:
    top = name.split(".")[0]
    return top in ALLOWED_STDLIB or top in ALLOWED_THIRD_PARTY or top in INTERNAL


def allowed_pydantic(name: str) -> bool:
    """``pydantic`` itself, or a name in ``PYDANTIC_NAMES`` under it."""
    parts = name.split(".")
    return parts[0] != "pydantic" or len(parts) == 1 or parts[1] in PYDANTIC_NAMES


def _walk(root: Path, entry: str, search_roots: list[Path] | None) -> Walk:
    return walk(root, [entry], search_roots)


def check(
    root: Path, entry: str = ENTRY, search_roots: list[Path] | None = None
) -> list[Violation]:
    if not (root / entry).is_file():
        return [Violation(entry, 0, "entry module is missing")]
    result = _walk(root, entry, search_roots)
    found: set[Violation] = set(result.unresolved)
    for module in result.modules:
        where = display(module.path, root)
        chain = f"(import chain: {module.chain})"
        for ref in module.refs:
            if ref.kind in {"import", "dynamic-import"} and not allowed_module(ref.name):
                found.add(Violation(where, ref.line, f"not on the allowlist: {ref.name} {chain}"))
            elif not allowed_pydantic(ref.name):
                msg = f"pydantic name not on PYDANTIC_NAMES: {ref.name} {chain}"
                found.add(Violation(where, ref.line, msg))
            elif ref.kind == "dynamic-unknown":
                found.add(Violation(where, ref.line, f"dynamic import {chain}"))
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Attribute) and node.attr in CLOCK_ATTRIBUTES:
                found.add(Violation(where, node.lineno, f"clock: .{node.attr} {chain}"))
            elif isinstance(node, ast.Attribute) and node.attr in FILE_ATTRIBUTES:
                found.add(Violation(where, node.lineno, f"file reading: .{node.attr} {chain}"))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) > 1
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in CLOCK_ATTRIBUTES | FILE_ATTRIBUTES
            ):
                found.add(Violation(where, node.lineno, f"getattr({node.args[1].value!r}) {chain}"))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in BANNED_BUILTINS
            ):
                found.add(Violation(where, node.lineno, f"builtin {node.func.id}() {chain}"))
    return sorted(found)


def closure(root: Path, entry: str = ENTRY) -> list[str]:
    """The repository modules the check walks, for reporting."""
    return sorted(display(m.path, root) for m in _walk(root, entry, None).modules)
