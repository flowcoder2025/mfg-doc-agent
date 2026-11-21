"""What can be decided statically about extractor inputs (T-CON 3, plan 3.1
and 5.1, read as recorded in the coordinating session's adjudication).

"An extractor receives page images and options, nothing else" is a property of
how information flows. Names and types cannot decide it, so this check guarantees
only these five things, with the placement rule R that lets the import walk
reach every file. E1 and E2 are judged on the imported objects (runtime); the
source (AST) is read for what the runtime cannot see.

R   Placement, judged on the repository's file list: under ``mda/`` every
    folder that holds Python files (at any depth) has ``__init__.py``; nowhere in
    the repository is there a file ``x.py`` next to a folder ``x/`` that holds
    Python files; under ``mda/extract/`` every folder and module file name is an
    identifier. The messages say what to add, rename or remove. A folder without
    ``__init__.py`` (a namespace package) is a violation, and the import closure
    (E4) does not follow one.
E1  Everything reachable under the name ``extract`` from the modules of
    ``mda.extract``, if callable, has exactly the parameters ``(pages, opts)``
    (after ``self`` for methods): positional, no defaults, nothing else. The
    modules are the package and every module ``pkgutil.walk_packages`` finds in
    it; with R that is every ``.py`` file under its folder. A ``.py`` file under
    the folder in the repository root given to the check (not a folder read from
    the imported package) that the walk does not load is a violation, and a
    module that fails to import ends the check with its exception. Checked in
    each module: a callable attribute named ``extract`` (a re-export from another
    module included); the ``extract`` member of every class attribute, wherever
    the class is defined (the package, the application, a library; inherited
    ones, nested classes, functions, static and class methods,
    ``functools.partial``, ``functools.partialmethod`` and objects with
    ``__call__``); and the ``extract`` member of the class of every other
    attribute that is not a module (an instance). A class under the name
    ``extract`` (a module attribute or a class attribute) is a violation:
    ``extract`` is a function or method. The parameters are read with
    ``inspect.signature``; a parameter with the right name and the wrong kind is
    reported as keyword-only or as having a default, and a ``(*args, **kwargs)``
    wrapper is reported with a hint to use ``functools.wraps``. Only the
    ``pages`` and ``opts`` annotations are resolved (``typing.get_type_hints``
    with the function's globals; the return type is not evaluated): ``pages``
    must be ``list[bytes]`` and ``opts`` a class named ``ExtractOptions``, and an
    ``opts`` annotation that does not resolve is a violation. A non-callable
    attribute named ``extract`` is not checked. A library class that happens to
    have an ``extract`` (``zipfile.ZipFile``), or a library function named
    ``extract``, is caught when it is imported by name; import its module and
    use ``module.Name``.
    In the source, every ``def extract`` and ``async def extract`` of the
    package, at any depth and under any branch, has the parameter names
    ``(pages, opts)``: for a method (its nearest enclosing scope is a class
    body) not decorated with the bare name ``staticmethod``, the first parameter
    is dropped as the receiver and must be named ``self`` or ``cls`` (for a
    static method write ``@staticmethod``); no defaults, no keyword-only and no
    starred parameters. No ``class extract`` statement. Types are not read there.
E2  The class every ``extract`` takes as ``opts`` (and any class named
    ``ExtractOptions`` in the package): one such class, defined in the package,
    with no base classes (its MRO is itself and ``object``), a
    ``dataclass(frozen=True, slots=True)``, with exactly the data attributes
    ``doc_type_hint`` and ``max_long_edge`` (dataclass fields plus non-callable
    values in the class ``__dict__``), whose ``__slots__`` names exactly those two
    fields and whose instances have no ``__dict__``. An instance cannot take a
    new attribute. In the source, no class anywhere in the repository inherits
    from ``ExtractOptions`` (directly, through an import alias, a re-export, a
    module-level assignment alias, or another subclass), no class named
    ``ExtractOptions`` is defined outside the package, and in the package
    ``class ExtractOptions`` appears at most once, at the top level of a module
    (not under a condition, ``try``, ``with``, loop, function or class), and its
    body holds only a docstring and annotated fields (``name: T`` or
    ``name: T = value``), each field optionally followed by a string (an
    attribute docstring): a branch, a method, an assignment without an
    annotation or another expression is a violation.
E3  No identity word (``IDENTITY_WORDS``) in the names of the parameters of
    public module-level functions and public methods, class-body fields and
    ``self.<name>`` targets in methods (an assignment, a tuple unpacking, a
    ``for`` target, ``with ... as``), in every class of the package, whatever
    the type. At runtime a class-body field is a dataclass field or a value in
    the class ``__dict__`` that is not callable (so also a ``def`` under a
    decorator that leaves such a value, ``functools.cached_property``). In the
    source it is every name the body binds: an assignment (annotated or not,
    augmented), a ``for`` target, tuple unpacking, ``with ... as``, ``:=``,
    ``type X = ...``, ``import x as y``, ``from m import x``, ``except E as y``
    and a ``match`` capture, also where it runs in the class scope inside a
    nested ``def``, ``class`` or ``lambda`` (decorators, default values,
    annotations, bases); and the name of a ``def``, ``async def`` or ``class``
    statement decorated with one of ``FIELD_DECORATORS`` (``cached_property``,
    ``singledispatchmethod``, ``classproperty``, ``DynamicClassAttribute``,
    wherever the name appears in the decorator expression, as a name or an
    attribute's last identifier: ``@cached_property[str]``, a call, a
    conditional expression), but not of other ``def`` and ``class``
    statements. Definitions and fields under ``if``, ``try``, ``with``,
    ``for``, ``while`` and ``match`` in a module or class body are read like
    those directly in it (grammar only: no condition is evaluated, and a name
    counts whatever value it is bound to, even one later deleted; a name the
    class body declares ``global`` is read too, though it binds a module
    global). Allowed
    despite the words: ``doc_type``, ``document_type``, and the contract's header
    and line field names (read from ``mdcontract.extraction``, for example
    ``doc_number``). Enum members are not checked. A word ban only.
E4  The package's import closure (``tools/repo_rules/closure.py``) reaches none
    of ``CLOSURE_BANNED``. An ``importlib.import_module`` or ``__import__`` call
    whose target is a constant is followed like an import; one whose target
    cannot be determined statically is refused.
E5  Code outside the package uses no private name of it (``mda.extract.x._y``,
    sibling-relative imports included). Ruff SLF001 flags ``obj._private``, and
    ``noqa`` comments are counted by ``tools/repo_rules/type_escapes.py``.

What it does not see. The runtime layer sees what is a module attribute after
the package is imported in the environment that runs the check (functions,
classes and their members, the class of other objects). The source layer sees
the parameter names and count of ``def extract`` statements, the count, place
and body of ``class ExtractOptions`` statements, R, and E3 to E5. Neither sees,
for example: a decorator that uses ``functools.wraps`` but accepts more than the
function it wraps (the wrapped signature is what is read); a class made with
``type()`` or ``exec``, or an ``extract`` made by assignment (``extract =
lambda ...``), where the runtime layer does not reach it (inside a function,
under a branch that is false in this environment); an ``extract`` set on an
instance; the types of a ``def extract`` the runtime layer does not reach (only
its parameter names are read), and what an aliased decorator does there (a
static method under ``sm = staticmethod`` whose first parameter is named
``self`` passes as a method); a property named ``extract`` (it is not
callable); an ``extract`` defined on a metaclass; an extractor from outside the
application kept as a value in a module-level container (a dict, a list) or as
a class attribute of a package class (the class or an instance of it); the
limits of the name resolution of the repository-wide subclass rule (an alias
assigned inside a function, ``Base = ExtractOptions`` in a function body, and a
class of the same name in another scope, which hides an earlier subclass); an
identifier under a name without an identity word (or carried in the value of
``doc_type_hint``); values that reach an extractor through a helper object or an
injected ``Protocol``; and dynamic access (``getattr``, ``setattr``,
``sys.modules``). Those are covered by the job tests (T-JOB 6: a fake extractor
records what it actually received) and by the adversarial review of WI-007 (plan
8: "ways for anything but the images to reach an extractor").
The source layer reads the class body. Attributes put on the class object after
its body ran (``Cls.name = ...`` at module level, ``setattr``, ``locals()[...]``
in the body, ``cls.name = ...`` in a class method, a class decorator,
``__init_subclass__``, a metaclass), and the value returned by a decorator not in
``FIELD_DECORATORS`` (``enum.member``, a descriptor decorator written in the
repository) or put under another name, are seen by the runtime layer only, in
the environment where that code runs.
"""

import ast
import dataclasses
import enum
import functools
import importlib
import inspect
import os
import pkgutil
import re
import sys
import types
import typing
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from types import ModuleType

from mdcontract.extraction import HEADER_FIELDS, LINE_FIELDS

from tools.repo_rules.closure import display, walk
from tools.repo_rules.common import (
    Violation,
    dotted,
    import_aliases,
    matches,
    module_name_for,
    references,
    repo_files,
    resolve,
)

EXTRACT_DIR = "mda/extract"
EXTRACT_PACKAGE = "mda.extract"
OPTIONS_CLASS = "ExtractOptions"
OPTIONS_FIELDS = frozenset({"doc_type_hint", "max_long_edge"})
EXTRACT_PARAMS = ("pages", "opts")

# Words that name a document, job, case, upload, sequence, primary key, file
# name or database; refused in names whatever the type.
IDENTITY_WORDS = frozenset(
    {
        "doc",
        "docs",
        "document",
        "documents",
        "docid",
        "job",
        "jobs",
        "case",
        "cases",
        "upload",
        "uploads",
        "uploaded",
        "seq",
        "pk",
        "filename",
        "filenames",
        "fname",
        "basename",
        "db",
        "database",
        "cursor",
        "sqlite",
        "queryset",
    }
)
# "doc_type", "document_type": followed by "type", the word names a type.
TYPE_FOLLOWS = frozenset({"doc", "docs", "document", "documents"})
# The contract's field names (plan 5.1): values read from the page, not identifiers.
CONTRACT_FIELD_NAMES = frozenset(HEADER_FIELDS) | frozenset(LINE_FIELDS)

CLOSURE_BANNED = (
    "django.db",
    "django.apps",
    "django.contrib",
    "django.core.cache",
    "django.core.files",
    "django.conf",
    "sqlite3",
    "mda.jobs",
    "mda.ledger",
    "mda.web",
    "mda.cli",
    "mda.models",
    "mda.settings",
)
CONSTRUCTORS = frozenset({"__init__", "__new__"})


def _is_public(name: str) -> bool:
    return not name.startswith("_") or name in CONSTRUCTORS or name == "__call__"


def name_words(name: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return [w for w in spaced.lower().split("_") if w]


def identity_words(name: str) -> list[str]:
    if name in CONTRACT_FIELD_NAMES:
        return []
    words = name_words(name)
    bad: list[str] = []
    for i, word in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if word in TYPE_FOLLOWS and nxt == "type":
            continue
        if word in IDENTITY_WORDS or (word == "file" and nxt == "name"):
            bad.append(word)
    return bad


def _word_violation(rel: str, line: int, where: str, name: str) -> Violation | None:
    bad = identity_words(name)
    if bad:
        return Violation(rel, line, f"{where}: {name!r} contains identity words {bad}")
    return None


# --- AST layer: E3 words, and E2's source-only parts --------------------------------

AnyFunctionDef = ast.FunctionDef | ast.AsyncFunctionDef


def _flat_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of a module or class body, and the statements nested in its
    compound statements (``if``, ``for``, ``while``, ``with``, ``try`` with its
    handlers, ``else`` and ``finally``, ``match`` cases), without entering a
    function or class body. Grammar only: no condition is evaluated."""
    for stmt in body:
        yield stmt
        if isinstance(stmt, ast.If | ast.For | ast.AsyncFor | ast.While):
            yield from _flat_statements(stmt.body)
            yield from _flat_statements(stmt.orelse)
        elif isinstance(stmt, ast.With | ast.AsyncWith):
            yield from _flat_statements(stmt.body)
        elif isinstance(stmt, ast.Try | ast.TryStar):
            yield from _flat_statements(stmt.body)
            for handler in stmt.handlers:
                yield from _flat_statements(handler.body)
            yield from _flat_statements(stmt.orelse)
            yield from _flat_statements(stmt.finalbody)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                yield from _flat_statements(case.body)


def _function_param_names(fn: ast.FunctionDef | ast.AsyncFunctionDef, *, method: bool) -> list[str]:
    args = fn.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    decorators = {d.id for d in fn.decorator_list if isinstance(d, ast.Name)}
    if method and "staticmethod" not in decorators and params:
        params = params[1:]
    names = [a.arg for a in params]
    names += [a.arg for a in (args.vararg, args.kwarg) if a is not None]
    return names


def _check_function_ast(
    rel: str, fn: ast.FunctionDef | ast.AsyncFunctionDef, where: str, *, method: bool
) -> list[Violation]:
    found: list[Violation] = []
    for name in _function_param_names(fn, method=method):
        v = _word_violation(rel, fn.lineno, where, name)
        if v:
            found.append(v)
    return found


Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
Binder = ast.expr | ast.alias | ast.excepthandler | ast.pattern | ast.stmt

# Decorators after which the runtime layer reads a ``def`` (or ``class``) in a
# class body as a field: method decorators documented by the standard library
# and Django whose result is not callable (measured), and whose last identifier
# is no other common name. Matched anywhere in a decorator expression, as a
# name or the last identifier of an attribute (``cached_property``,
# ``functools.cached_property[str]``, ``(cached_property if x else property)``),
# with no alias or value resolved.
FIELD_DECORATORS = frozenset(
    {"cached_property", "singledispatchmethod", "classproperty", "DynamicClassAttribute"}
)


def _decorated_as_field(node: AnyFunctionDef | ast.ClassDef) -> bool:
    """A name of ``FIELD_DECORATORS`` appears anywhere in a decorator expression
    of ``node`` (a subscript, a call, parentheses, a conditional expression), as
    an ``ast.Name`` or as the ``attr`` of an ``ast.Attribute``. Grammar only."""
    for deco in node.decorator_list:
        for sub in ast.walk(deco):
            if isinstance(sub, ast.Name) and sub.id in FIELD_DECORATORS:
                return True
            if isinstance(sub, ast.Attribute) and sub.attr in FIELD_DECORATORS:
                return True
    return False


def _class_scope_nodes(cls: ast.ClassDef) -> Iterator[ast.AST]:
    """Every node of a class body that runs in the class's own scope, in source
    order: the body's statements, those nested in its compound statements, and
    the expressions in them. The body of a nested function, class or lambda is
    not entered, but what runs in the class scope when it is defined is (its
    decorators, default values, annotations, bases and class keywords). A
    comprehension is not entered: its names are its own, and an assignment
    expression in it is a syntax error in a class body. Grammar only."""
    stack: list[ast.AST] = list(reversed(cls.body))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, Comprehension):
            continue
        children = list(ast.iter_child_nodes(node))
        if isinstance(node, AnyFunctionDef | ast.ClassDef | ast.Lambda):
            inner = {id(node.body)} if isinstance(node, ast.Lambda) else set(map(id, node.body))
            children = [c for c in children if id(c) not in inner]
        stack.extend(reversed(children))


def _bound_names(node: ast.AST) -> list[tuple[str, Binder]]:
    """The names one node binds in the scope it runs in: a name in a store
    context (an assignment, augmented or annotated, a ``for`` target, tuple
    unpacking, ``with ... as``, ``:=``, ``type X = ...``), ``import x as y`` and
    ``from m import x``, ``except E as y``, and the captures of a ``match``
    pattern. Grammar only: no alias or scope is resolved."""
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        return [(node.id, node)]
    if isinstance(node, ast.Import):
        return [(a.asname or a.name.split(".")[0], a) for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [(a.asname or a.name, a) for a in node.names if a.name != "*"]
    if isinstance(node, ast.ExceptHandler) and node.name:
        return [(node.name, node)]
    if isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
        return [(node.name, node)]
    if isinstance(node, ast.MatchMapping) and node.rest:
        return [(node.rest, node)]
    return []


def _class_field_names(cls: ast.ClassDef) -> list[tuple[str, int]]:
    """Every name the class body binds (``_bound_names``), also under the body's
    compound statements and in what runs in the class scope when a nested
    function or class is defined (``_class_scope_nodes``), and every name in the
    target of an assignment (as before: also an index or an attribute's object).
    The name of a ``def``, ``async def`` or ``class`` statement is read only when
    it is decorated with one of ``FIELD_DECORATORS`` (``_decorated_as_field``)."""
    out: list[tuple[str, int]] = []
    seen: set[tuple[str, int, int]] = set()

    def add(name: str, line: int, where: Binder) -> None:
        key = (name, where.lineno, where.col_offset)
        if key not in seen:
            seen.add(key)
            out.append((name, line))

    for node in _class_scope_nodes(cls):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                for sub in ast.walk(t):
                    if isinstance(sub, ast.Name):
                        add(sub.id, node.lineno, sub)
        if isinstance(node, AnyFunctionDef | ast.ClassDef) and _decorated_as_field(node):
            add(node.name, node.lineno, node)
        for name, where in _bound_names(node):
            add(name, where.lineno, where)
    return [(n, line) for n, line in out if not (n.startswith("__") and n.endswith("__"))]


def _is_self_attribute(node: ast.AST) -> typing.TypeGuard[ast.Attribute]:
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    )


def _self_attribute_targets(cls: ast.ClassDef) -> list[tuple[str, int]]:
    """Names written as ``self.<name>`` in the class's own methods (also those
    under the body's compound statements): anywhere inside the target of an
    assignment (plain, annotated, augmented), and every ``self.<name>`` in a store
    context (tuple unpacking, a ``for`` target, ``with ... as``)."""
    out: list[tuple[str, int]] = []
    seen: set[tuple[str, int, int]] = set()

    def add(part: ast.Attribute) -> None:
        key = (part.attr, part.lineno, part.col_offset)
        if key not in seen:
            seen.add(key)
            out.append((part.attr, part.lineno))

    for item in _flat_statements(cls.body):
        if not isinstance(item, AnyFunctionDef):
            continue
        for sub in ast.walk(item):
            if _is_self_attribute(sub) and isinstance(sub.ctx, ast.Store):
                add(sub)
            targets: list[ast.expr] = []
            if isinstance(sub, ast.Assign):
                targets = list(sub.targets)
            elif isinstance(sub, ast.AnnAssign | ast.AugAssign):
                targets = [sub.target]
            for t in targets:
                for part in ast.walk(t):
                    if _is_self_attribute(part):
                        add(part)
    return out


def _is_enum_ast(node: ast.ClassDef) -> bool:
    return any((dotted(b) or [""])[-1].endswith("Enum") for b in node.bases)


def _check_class_ast(rel: str, node: ast.ClassDef) -> list[Violation]:
    found: list[Violation] = []
    private = node.name.startswith("_")
    for item in _flat_statements(node.body):
        if isinstance(item, AnyFunctionDef) and not private and _is_public(item.name):
            found.extend(_check_function_ast(rel, item, f"{node.name}.{item.name}", method=True))
    for name, line in [] if _is_enum_ast(node) else _class_field_names(node):
        v = _word_violation(rel, line, f"{node.name} field", name)
        if v:
            found.append(v)
    for name, line in _self_attribute_targets(node):
        v = _word_violation(rel, line, f"{node.name}: self.{name}", name)
        if v:
            found.append(v)
    return found


def check_source(source: str, rel: str = "<string>") -> list[Violation]:
    """E3 on one module of the package: public functions at module level (also
    under its compound statements), and every class at any depth."""
    tree = ast.parse(source, filename=rel)
    found: list[Violation] = []
    for stmt in _flat_statements(tree.body):
        if isinstance(stmt, AnyFunctionDef) and _is_public(stmt.name):
            found.extend(_check_function_ast(rel, stmt, stmt.name, method=False))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            found.extend(_check_class_ast(rel, node))
    return found


def extract_files(root: Path, package_dir: str = EXTRACT_DIR) -> list[str]:
    base = root / package_dir
    return sorted(p.relative_to(root).as_posix() for p in base.rglob("*.py"))


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if rel.endswith(".py"):
            found.extend(check_source((root / rel).read_text(encoding="utf-8"), rel))
    return found


def _extract_defs(tree: ast.AST) -> list[tuple[AnyFunctionDef, str, bool]]:
    """Every ``def extract`` and ``async def extract`` at any depth and under any
    branch, with a qualified name and whether it is a method (its nearest
    enclosing scope is a class body, ``if``/``try``/``with`` in between or not)."""
    found: list[tuple[AnyFunctionDef, str, bool]] = []

    def visit(node: ast.AST, prefix: str, in_class: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                if child.name == "extract":
                    found.append((child, prefix + child.name, in_class))
                visit(child, f"{prefix}{child.name}.<locals>.", False)
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.", True)
            elif isinstance(child, ast.Lambda):
                visit(child, f"{prefix}<lambda>.<locals>.", False)
            else:
                visit(child, prefix, in_class)

    visit(tree, "", False)
    return found


RECEIVERS = frozenset({"self", "cls"})
RECEIVER_MESSAGE = (
    "a method's first parameter is self or cls; for a static method write @staticmethod"
)
NOT_A_CLASS = "extract must be a function or method, not a class"


@dataclasses.dataclass(frozen=True)
class _SourceParams:
    """What ``_source_extract_params`` reads from one ``def extract``."""

    names: tuple[str, ...]
    kinds: tuple[str, ...]  # "opts is keyword-only", "pages has a default"
    receiver_ok: bool


def _source_extract_params(fn: AnyFunctionDef, *, method: bool) -> _SourceParams:
    """The parameter names a caller of ``fn`` passes, and what is wrong with their
    kinds (keyword-only, a default). For a method not decorated with the bare
    name ``staticmethod`` the first parameter is the receiver: it is dropped, and
    ``receiver_ok`` says whether it is named ``self`` or ``cls``."""
    args = fn.args
    positional = [*args.posonlyargs, *args.args]
    defaulted = {a.arg for a in positional[len(positional) - len(args.defaults) :]}
    defaulted |= {a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d}
    decorators = {d.id for d in fn.decorator_list if isinstance(d, ast.Name)}
    receiver_ok = True
    if method and "staticmethod" not in decorators:
        receiver_ok = bool(positional) and positional[0].arg in RECEIVERS
        positional = positional[1:]
    names = [a.arg for a in positional] + [a.arg for a in args.kwonlyargs]
    if args.vararg is not None:
        names.append("*" + args.vararg.arg)
    if args.kwarg is not None:
        names.append("**" + args.kwarg.arg)
    kinds = [f"{a.arg} is keyword-only" for a in args.kwonlyargs]
    passed = [*positional, *args.kwonlyargs]
    kinds += [f"{a.arg} has a default" for a in passed if a.arg in defaulted]
    return _SourceParams(tuple(names), tuple(kinds), receiver_ok)


def check_extract_defs(source: str, rel: str = "<string>") -> list[Violation]:
    """E1 (source): every ``def extract`` in one module of the package takes the
    parameter names ``(pages, opts)``, whatever the depth or branch, and a
    method's receiver is named ``self`` or ``cls``; no ``class extract``. Types
    are not read here."""
    tree = ast.parse(source, filename=rel)
    found: list[Violation] = []
    for fn, qual, method in _extract_defs(tree):
        params = _source_extract_params(fn, method=method)
        if not params.receiver_ok:
            found.append(Violation(rel, fn.lineno, f"{qual} (source): {RECEIVER_MESSAGE}"))
        if params.names != EXTRACT_PARAMS or params.kinds:
            msg = f"{qual} (source): must take exactly (pages, opts), got {params.names}"
            if params.kinds:
                msg += "; " + ", ".join(params.kinds)
            found.append(Violation(rel, fn.lineno, msg))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "extract":
            found.append(Violation(rel, node.lineno, f"extract (source): {NOT_A_CLASS}"))
    return found


def _is_docstring(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _is_options_field(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and bool(stmt.simple)
    )


def _options_body(rel: str, node: ast.ClassDef) -> list[Violation]:
    """E2 (source): the body of ``class ExtractOptions`` holds only a docstring
    and fields with an annotation (``name: T`` or ``name: T = value``), each
    field optionally followed by a string (an attribute docstring)."""
    found: list[Violation] = []
    for i, stmt in enumerate(node.body):
        if i == 0 and _is_docstring(stmt):
            continue
        if _is_options_field(stmt):
            continue
        if i > 0 and _is_docstring(stmt) and _is_options_field(node.body[i - 1]):
            continue
        msg = (
            f"{OPTIONS_CLASS} body may hold only a docstring and annotated fields"
            f" (name: T or name: T = value), found {type(stmt).__name__}: move it out of"
            " the class"
        )
        found.append(Violation(rel, stmt.lineno, msg))
    return found


def options_placement(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    """E2 (source): in the package's source, ``class ExtractOptions`` appears at
    most once, and at the top level of a module (not under a condition, ``try``,
    ``with``, loop, function or class), and its body holds only a docstring and
    annotated fields (each optionally followed by an attribute docstring)."""
    defs: list[tuple[str, int, bool]] = []
    found: list[Violation] = []
    for rel in rel_paths:
        if not rel.endswith(".py"):
            continue
        tree = ast.parse((root / rel).read_text(encoding="utf-8"), filename=rel)
        top = {id(stmt) for stmt in tree.body}
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == OPTIONS_CLASS:
                defs.append((rel, node.lineno, id(node) in top))
                found.extend(_options_body(rel, node))
    for rel, line, at_top in defs:
        if not at_top:
            msg = (
                f"{OPTIONS_CLASS} must be defined at the top level of a module, not under"
                " a condition, try, with, loop, function or class"
            )
            found.append(Violation(rel, line, msg))
    if len(defs) > 1:
        places = [f"{rel}:{line}" for rel, line, _ in defs]
        msg = f"{OPTIONS_CLASS} is defined {len(defs)} times in the package source {places}"
        found.append(Violation(defs[1][0], defs[1][1], msg))
    return found


def check_extract_def_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if rel.endswith(".py"):
            found.extend(check_extract_defs((root / rel).read_text(encoding="utf-8"), rel))
    return found


def options_outside_package(
    root: Path, rel_paths: Iterable[str], package_dir: str = EXTRACT_DIR
) -> list[Violation]:
    """E2 (source): no class named ExtractOptions defined outside the package."""
    found: list[Violation] = []
    prefix = package_dir.rstrip("/") + "/"
    for rel in rel_paths:
        if not rel.endswith(".py") or rel.startswith(prefix) or rel.startswith("vendor/"):
            continue
        tree = ast.parse((root / rel).read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == OPTIONS_CLASS:
                msg = f"{OPTIONS_CLASS} is defined outside {PurePosixPath(package_dir)}"
                found.append(Violation(rel, node.lineno, msg))
    return found


# --- E2 across the repository: no subclasses of ExtractOptions -------------------------


def _module_aliases(tree: ast.Module, current: str, is_package: bool) -> dict[str, str]:
    """Import aliases plus module-level ``Name = dotted.name`` assignments."""
    aliases = import_aliases(tree, current=current, is_package=is_package)
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
            if isinstance(target, ast.Name) and isinstance(stmt.value, ast.Name | ast.Attribute):
                resolved = resolve(stmt.value, aliases)
                chain = dotted(stmt.value)
                if resolved:
                    aliases[target.id] = resolved
                elif chain:
                    aliases[target.id] = ".".join([current, *chain])
    return aliases


def options_subclasses(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    """Every class whose base is ExtractOptions (through any alias or re-export)
    or another such class."""
    modules: dict[str, tuple[str, ast.Module, dict[str, str]]] = {}
    for rel in rel_paths:
        if not rel.endswith(".py") or rel.startswith("vendor/"):
            continue
        path = root / rel
        current = module_name_for(path, root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        modules[current] = (rel, tree, _module_aliases(tree, current, path.name == "__init__.py"))

    def canonical(name: str) -> str:
        for _ in range(20):
            parts = name.split(".")
            for i in range(len(parts) - 1, 0, -1):
                module = ".".join(parts[:i])
                if module in modules and parts[i] in modules[module][2]:
                    name = ".".join([modules[module][2][parts[i]], *parts[i + 1 :]])
                    break
            else:
                return name
        return name

    classes: dict[str, tuple[str, ast.ClassDef, list[str]]] = {}
    for current, (rel, tree, aliases) in modules.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases: list[str] = []
                for base_expr in node.bases:
                    resolved = resolve(base_expr, aliases)
                    chain = dotted(base_expr)
                    if resolved:
                        bases.append(canonical(resolved))
                    elif chain:
                        bases.append(canonical(".".join([current, *chain])))
                classes[f"{current}.{node.name}"] = (rel, node, bases)

    flagged: dict[str, str] = {}
    changed = True
    while changed:
        changed = False
        for key, (_rel, _node, bases) in classes.items():
            if key in flagged:
                continue
            for base in bases:
                if base.split(".")[-1] == OPTIONS_CLASS or base in flagged:
                    flagged[key] = base
                    changed = True
                    break
    return [
        Violation(
            classes[key][0], classes[key][1].lineno, f"{key} inherits {OPTIONS_CLASS} via {base}"
        )
        for key, base in sorted(flagged.items())
    ]


# --- placement (R): every file under the package is a module the import walk loads -----


def check_placement(rel_paths: Iterable[str], package_dir: str = EXTRACT_DIR) -> list[Violation]:
    """R, judged on the repository's file list: under the application folder (the
    first part of ``package_dir``, ``mda/``) every folder that holds Python files
    at any depth has ``__init__.py``; nowhere in the repository is there a file
    ``x.py`` next to a folder ``x/`` that holds Python files; under
    ``package_dir`` every folder name and module file name is an identifier.
    With these, ``pkgutil.walk_packages`` reaches every file of the package."""
    present = set(rel_paths)
    py_files = sorted(p for p in present if p.endswith(".py"))
    app = PurePosixPath(package_dir).parts[0]
    package_prefix = package_dir.rstrip("/") + "/"
    py_dirs: set[str] = set()
    for rel in py_files:
        parts = PurePosixPath(rel).parent.parts
        py_dirs.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    found: list[Violation] = []
    for folder in sorted(py_dirs):
        in_app = folder == app or folder.startswith(app + "/")
        if in_app and f"{folder}/__init__.py" not in present:
            msg = (
                f"a folder under {app}/ that holds Python files has no __init__.py:"
                f" add {folder}/__init__.py (the import walk does not enter a folder"
                " without it)"
            )
            found.append(Violation(folder, 0, msg))
        if f"{folder}.py" in present:
            msg = (
                f"{folder}.py and the folder {folder}/ have the same module name:"
                f" rename or remove {folder}.py"
            )
            found.append(Violation(f"{folder}.py", 0, msg))
    for rel in py_files:
        if not rel.startswith(package_prefix):
            continue
        inner = PurePosixPath(rel[len(package_prefix) :])
        for part in [*inner.parent.parts, inner.name.removesuffix(".py")]:
            if not part.isidentifier():
                msg = (
                    f"{part!r} is not an identifier: rename it (every folder and module"
                    f" file name under {package_dir}/ is letters, digits and underscores,"
                    " not starting with a digit)"
                )
                found.append(Violation(rel, 0, msg))
                break
    return found


def check_repo_ast(root: Path, package_dir: str = EXTRACT_DIR) -> list[Violation]:
    """R, E3 and the source sides of E1 and E2 on the package's source, and E2's
    source rules across the repository."""
    files = repo_files(root)
    package_files = extract_files(root, package_dir)
    return [
        *check_placement(files, package_dir),
        *check_files(root, package_files),
        *check_extract_def_files(root, package_files),
        *options_placement(root, package_files),
        *options_subclasses(root, files),
        *options_outside_package(root, files, package_dir),
    ]


# --- E4 and E5 -------------------------------------------------------------------------


def check_closure(
    root: Path, package_dir: str = EXTRACT_DIR, search_roots: list[Path] | None = None
) -> list[Violation]:
    files = extract_files(root, package_dir)
    if not files:
        return []
    result = walk(root, files, search_roots)
    found: set[Violation] = set(result.unresolved)
    for module in result.modules:
        where = display(module.path, root)
        for ref in module.refs:
            if ref.kind == "dynamic-unknown":
                found.add(Violation(where, ref.line, f"dynamic import (chain: {module.chain})"))
                continue
            for banned in CLOSURE_BANNED:
                if matches(ref.name, banned):
                    msg = f"extractor code reaches {ref.name} (chain: {module.chain})"
                    found.add(Violation(where, ref.line, msg))
    return sorted(found)


def check_private_use(root: Path, package: str = EXTRACT_PACKAGE) -> list[Violation]:
    """E5: code outside the package uses no private name of it."""
    prefix = package + "."
    package_dir = package.replace(".", "/") + "/"
    found: set[Violation] = set()
    for rel in repo_files(root):
        if not rel.endswith(".py") or rel.startswith(package_dir) or rel.startswith("vendor/"):
            continue
        path = root / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        current = module_name_for(path, root)
        for ref in references(tree, current=current, is_package=path.name == "__init__.py"):
            if ref.name.startswith(prefix):
                tail = ref.name[len(prefix) :].split(".")
                if any(part.startswith("_") and not part.endswith("__") for part in tail):
                    found.add(Violation(rel, ref.line, f"private name of {package}: {ref.name}"))
    return sorted(found)


# --- runtime layer: E1, E2 and E3 on the imported objects ----------------------------


def _in(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def _hint_source(obj: object) -> object:
    """The function whose annotations describe a callable's parameters."""
    for _ in range(10):
        if isinstance(obj, staticmethod | classmethod):
            obj = obj.__func__
        elif isinstance(obj, functools.partial | functools.partialmethod):
            obj = obj.func
        elif inspect.ismethod(obj):
            obj = obj.__func__
        elif inspect.isfunction(obj) or inspect.isclass(obj):
            return obj
        elif callable(obj):
            return type(obj).__call__
        else:
            return obj
    return obj


POSITIONAL = frozenset({inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD})
STARRED = frozenset({inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD})
ANNOTATION_ERRORS = (NameError, TypeError, AttributeError, SyntaxError)


def _extract_parameters(
    static: object, accessed: object, *, in_class: bool
) -> list[inspect.Parameter] | None:
    """What a caller of ``extract`` passes, or None when it cannot be read. The
    first parameter is dropped as ``self``/``cls`` only when it is positional, so
    a ``(*args, **kwargs)`` wrapper keeps both."""
    drop_self = in_class and (
        inspect.isfunction(static) or isinstance(static, classmethod | functools.partialmethod)
    )
    target: object = static.__func__ if isinstance(static, classmethod) else accessed
    if not callable(target):
        return None
    try:
        params = list(inspect.signature(target).parameters.values())
    except (TypeError, ValueError):
        return None
    if drop_self and params and params[0].kind in POSITIONAL:
        return params[1:]
    return params


def _shown(p: inspect.Parameter) -> str:
    if p.kind is inspect.Parameter.VAR_POSITIONAL:
        return "*" + p.name
    if p.kind is inspect.Parameter.VAR_KEYWORD:
        return "**" + p.name
    return p.name


def _evaluate(
    value: object,
    name: str,
    globalns: dict[str, object],
    localns: dict[str, object] | None,
    type_params: tuple[object, ...],
) -> object:
    holder = types.SimpleNamespace(__annotations__={name: value}, __type_params__=type_params)
    return typing.get_type_hints(holder, globalns, localns)[name]


def _input_annotation(source: object, name: str) -> object:
    """The annotation of the parameter ``name`` of ``source`` resolved, or None
    when there is none. Only that one annotation is evaluated: the return type
    and the other annotations are not, so a name they import under
    ``TYPE_CHECKING`` does not matter. Raises what the evaluation raises."""
    if inspect.isclass(source):
        for klass in source.__mro__:  # the nearest definition wins
            raw = vars(klass).get("__annotations__", {})
            if name in raw:
                module = sys.modules.get(klass.__module__)
                globalns = dict(vars(module)) if module is not None else {}
                return _evaluate(raw[name], name, globalns, dict(vars(klass)), ())
        return None
    raw = getattr(source, "__annotations__", None) or {}
    if name not in raw:
        return None
    unwrapped = source  # like typing.get_type_hints: globals of the unwrapped function
    for _ in range(100):
        if not hasattr(unwrapped, "__wrapped__"):
            break
        unwrapped = unwrapped.__wrapped__
    globalns = getattr(unwrapped, "__globals__", {})
    type_params = tuple(getattr(source, "__type_params__", ()))
    return _evaluate(raw[name], name, globalns, None, type_params)


def _check_extract(
    module: str, where: str, static: object, accessed: object, *, in_class: bool
) -> tuple[list[Violation], type | None]:
    params = _extract_parameters(static, accessed, in_class=in_class)
    if params is None:
        return [Violation(module, 0, f"{where}: the signature cannot be read")], None
    names = tuple(_shown(p) for p in params)
    kinds = [f"{p.name} is keyword-only" for p in params if p.kind is p.KEYWORD_ONLY]
    kinds += [f"{p.name} has a default" for p in params if p.default is not p.empty]
    plain = all(p.kind in POSITIONAL and p.default is p.empty for p in params)
    if names != EXTRACT_PARAMS or not plain:
        msg = f"{where}: must take exactly (pages, opts), got {names}"
        if kinds:
            msg += "; " + ", ".join(kinds)
        if any(p.kind in STARRED for p in params):
            msg += (
                "; it takes *args or **kwargs: if a decorator wraps extract,"
                " use functools.wraps on the wrapper"
            )
        return [Violation(module, 0, msg)], None
    source = _hint_source(static)
    found: list[Violation] = []
    try:
        pages = _input_annotation(source, "pages")
    except ANNOTATION_ERRORS as exc:
        found.append(Violation(module, 0, f"{where}: the pages annotation does not resolve: {exc}"))
    else:
        if pages != list[bytes]:
            found.append(Violation(module, 0, f"{where}: pages must be list[bytes]"))
    try:
        opts = _input_annotation(source, "opts")
    except ANNOTATION_ERRORS as exc:
        msg = (
            f"{where}: the opts annotation does not resolve: {exc}; import {OPTIONS_CLASS}"
            " outside TYPE_CHECKING"
        )
        found.append(Violation(module, 0, msg))
        return found, None
    if not (isinstance(opts, type) and opts.__name__ == OPTIONS_CLASS):
        found.append(Violation(module, 0, f"{where}: opts must be the {OPTIONS_CLASS} class"))
        return found, None
    return found, opts


def _data_attributes(cls: type) -> set[str]:
    """Dataclass fields plus non-callable values in the class ``__dict__``
    (slots and dunders aside)."""
    names = {f.name for f in dataclasses.fields(cls)} if dataclasses.is_dataclass(cls) else set()
    for n, value in vars(cls).items():
        if n.startswith("__") and n.endswith("__"):
            continue
        if callable(value) or isinstance(value, staticmethod | classmethod | property):
            continue
        if type(value).__name__ == "member_descriptor":  # a slot
            continue
        names.add(n)
    return names


def _check_options_class(cls: type, package: str) -> list[Violation]:
    where = f"{cls.__module__}.{cls.__qualname__}"
    found: list[Violation] = []
    if not _in(cls.__module__, package):
        found.append(Violation(where, 0, f"{OPTIONS_CLASS} must be defined in {package}"))
    if cls.__mro__ != (cls, object):
        bases = [b.__qualname__ for b in cls.__mro__[1:-1]]
        found.append(Violation(where, 0, f"{OPTIONS_CLASS} may have no base classes, has {bases}"))
    params = getattr(cls, "__dataclass_params__", None)
    slotted = "__slots__" in vars(cls)
    if not (dataclasses.is_dataclass(cls) and getattr(params, "frozen", False) and slotted):
        msg = f"{OPTIONS_CLASS} must be a dataclass(frozen=True, slots=True)"
        found.append(Violation(where, 0, msg))
    fields = _data_attributes(cls)
    for base in cls.__mro__[1:-1]:
        fields |= _data_attributes(base)
    if fields != OPTIONS_FIELDS:
        msg = f"{OPTIONS_CLASS} data attributes must be exactly {sorted(OPTIONS_FIELDS)}"
        found.append(Violation(where, 0, f"{msg}, got {sorted(fields)}"))
    if slotted:
        found.extend(_check_options_slots(cls, where))
    return found


def _check_options_slots(cls: type, where: str) -> list[Violation]:
    """``__slots__`` names exactly the two fields, and an instance has no
    ``__dict__`` (``__dictoffset__`` is 0)."""
    declared = vars(cls)["__slots__"]
    names: list[object]
    if isinstance(declared, str) or not isinstance(declared, Iterable):
        names = [declared]
    else:
        names = list(declared)
    if sorted(map(str, names)) != sorted(OPTIONS_FIELDS) or len(names) != len(OPTIONS_FIELDS):
        msg = (
            f"{OPTIONS_CLASS}.__slots__ must be exactly {sorted(OPTIONS_FIELDS)}, got {names}:"
            " use dataclass(frozen=True, slots=True) and do not write __slots__ by hand"
        )
        return [Violation(where, 0, msg)]
    if cls.__dictoffset__ != 0:
        msg = f"{OPTIONS_CLASS} instances have a __dict__: it may have no base classes"
        return [Violation(where, 0, msg)]
    return []


@dataclasses.dataclass
class _Run:
    package: str
    root_package: str
    found: list[Violation] = dataclasses.field(default_factory=list)
    options: dict[int, type] = dataclasses.field(default_factory=dict)
    seen: set[int] = dataclasses.field(default_factory=set)
    extract_seen: set[int] = dataclasses.field(default_factory=set)

    def extract(
        self,
        module: str,
        where: str,
        static: object,
        accessed: object,
        *,
        in_class: bool,
        hint: str = "",
    ) -> None:
        if _is_class(static) or _is_class(accessed):
            self.found.append(Violation(module, 0, f"{where}: {NOT_A_CLASS}{hint}"))
            return
        if not callable(accessed) and not isinstance(static, staticmethod | classmethod):
            return
        violations, opts = _check_extract(module, where, static, accessed, in_class=in_class)
        self.found.extend(Violation(v.path, v.line, v.message + hint) for v in violations)
        if opts is not None:
            self.options[id(opts)] = opts


def _module_of(obj: object) -> str:
    name = getattr(obj, "__module__", None)
    return name if isinstance(name, str) else ""


OUTSIDE_NAME_HINT = (
    "is defined outside the application: if it is not an extractor, import the module"
    " and use module.Name"
)


def _class_extract(run: _Run, module: str, where: str, cls: type, *, instance: bool) -> None:
    """E1 on ``cls.extract`` (inherited ones included), whatever module ``cls``
    is defined in. A class from outside the application gets a hint, because an
    unrelated library class that happens to have ``extract`` (``zipfile.ZipFile``)
    is caught too."""
    if id(cls) in run.extract_seen:
        return
    run.extract_seen.add(id(cls))
    try:
        static = inspect.getattr_static(cls, "extract")
    except AttributeError:
        return
    try:
        accessed: object = type.__getattribute__(cls, "extract")  # binds like cls.extract
    except Exception as exc:  # any failure to read it is reported
        run.found.append(Violation(module, 0, f"{where}: extract cannot be read: {exc!r}"))
        return
    hint = ""
    if not _in(_module_of(cls), run.root_package):
        defined = f"{_module_of(cls)}.{cls.__qualname__}"
        if instance:
            hint = (
                f"; {defined} is defined outside the application: if it is not an"
                " extractor, do not keep an instance of it as a module attribute"
            )
        else:
            hint = f"; {defined} {OUTSIDE_NAME_HINT}"
    run.extract(module, where, static, accessed, in_class=True, hint=hint)


def _outside_function_hint(obj: object, root_package: str) -> str:
    """For a module attribute ``extract`` that is a function (a ``partial`` of one
    unwrapped) defined outside the application: the same hint as for a class."""
    for _ in range(10):
        # by type first, so a lazy proxy is not evaluated (see _is_class)
        if not (issubclass(type(obj), functools.partial) and isinstance(obj, functools.partial)):
            break
        obj = obj.func
    if not issubclass(type(obj), types.FunctionType | types.BuiltinFunctionType):
        return ""
    defined = _module_of(obj)
    if not defined or _in(defined, root_package):
        return ""
    return f"; {defined}.{getattr(obj, '__qualname__', 'extract')} {OUTSIDE_NAME_HINT}"


def _words_on_callable(run: _Run, module: str, where: str, fn: object, *, method: bool) -> None:
    if not callable(fn):
        return
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return
    if method and params:
        params = params[1:]
    for p in params:
        v = _word_violation(module, 0, where, p.name)
        if v:
            run.found.append(v)


def _check_class(run: _Run, module: str, n: str, cls: type) -> None:
    if id(cls) in run.seen:
        return
    run.seen.add(id(cls))
    _class_extract(run, module, f"{n}.extract", cls, instance=False)
    in_package = _in(_module_of(cls), run.package)
    if in_package and not n.split(".")[-1].startswith("_"):
        for attr, member in vars(cls).items():
            if attr == "extract" or not _is_public(attr):
                continue
            raw = member.__func__ if isinstance(member, staticmethod | classmethod) else member
            if inspect.isfunction(raw) and _in(raw.__module__, run.package):
                method = not isinstance(member, staticmethod)
                _words_on_callable(run, module, f"{n}.{attr}", raw, method=method)
    if in_package and not issubclass(cls, enum.Enum):
        for name in sorted(_data_attributes(cls)):
            v = _word_violation(module, 0, f"{n} field", name)
            if v:
                run.found.append(v)
    if in_package and cls.__name__ == OPTIONS_CLASS:
        run.options[id(cls)] = cls
    if in_package and any(c.__name__ == OPTIONS_CLASS for c in cls.__mro__[1:]):
        run.found.append(
            Violation(module, 0, f"{n} inherits {OPTIONS_CLASS}; it may have no subclasses")
        )
    for attr, member in vars(cls).items():
        if _is_class(member) and member.__qualname__.startswith(cls.__qualname__ + "."):
            _check_class(run, module, f"{n}.{attr}", member)


def _is_class(obj: object) -> typing.TypeGuard[type]:
    """By ``type(obj)``, not ``isinstance``: ``isinstance`` reads ``__class__``,
    which a lazy proxy (``django.utils.functional.LazyObject``) evaluates. The
    module-attribute loop below tests kinds the same way."""
    return issubclass(type(obj), type)


def check_module_runtime(mod: ModuleType, run: _Run) -> None:
    """E1 on every module attribute: a function or object named ``extract``, every
    class (wherever it is defined), and the class of every other object. E2 and
    E3 only on what is defined in the package."""
    for n, obj in list(vars(mod).items()):
        if n == "extract":
            hint = _outside_function_hint(obj, run.root_package)
            run.extract(mod.__name__, n, obj, obj, in_class=False, hint=hint)
        if _is_class(obj):
            _check_class(run, mod.__name__, n, obj)
        elif not issubclass(type(obj), ModuleType):
            _class_extract(run, mod.__name__, f"{n}.extract", type(obj), instance=True)
        if (
            issubclass(type(obj), types.FunctionType)
            and n != "extract"
            and _is_public(n)
            and _in(_module_of(obj), run.package)
        ):
            _words_on_callable(run, mod.__name__, n, obj, method=False)


def _same_file(a: str, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def walk_package(package: str) -> list[ModuleType]:
    """Import the package and every module ``pkgutil.walk_packages`` finds in it.
    The placement rule (R) makes that every ``.py`` file under the package's
    folder; ``unreached_files`` checks it against the files on disk."""
    pkg = importlib.import_module(package)
    modules: dict[str, ModuleType] = {package: pkg}
    paths = getattr(pkg, "__path__", None)
    if paths is not None:
        for info in pkgutil.walk_packages(paths, prefix=f"{package}."):
            modules[info.name] = importlib.import_module(info.name)
    return list(modules.values())


def unreached_files(root: Path, package: str, modules: Iterable[ModuleType]) -> list[Violation]:
    """A: every ``.py`` file under the package's folder in the given repository
    root (not a folder read from the imported package) is a module the walk
    loaded. Files and modules are matched by module name and then by
    ``os.path.samefile`` on the module's ``__file__``, never by comparing path
    strings."""
    package_dir = package.replace(".", "/")
    loaded = {m.__name__: m for m in modules}
    found: list[Violation] = []
    for rel in extract_files(root, package_dir):
        inner = PurePosixPath(rel).relative_to(package_dir)
        parts = [*inner.parent.parts, inner.name.removesuffix(".py")]
        if parts[-1] == "__init__":
            parts.pop()
        named = all(part and "." not in part for part in parts)
        name = ".".join([package, *parts]) if named else None
        module = loaded.get(name) if name is not None else None
        file = getattr(module, "__file__", None)
        if isinstance(file, str) and _same_file(file, root / rel):
            continue
        why = (
            "its path forms no module name"
            if name is None
            else f"module {name} is not loaded from this file"
        )
        msg = f"{inner.as_posix()}: not reached by the import walk ({why})"
        found.append(Violation(package, 0, msg))
    return found


def check_package_runtime(root: Path, package: str = EXTRACT_PACKAGE) -> list[Violation]:
    run = _Run(package=package, root_package=package.split(".")[0])
    modules = walk_package(package)
    run.found.extend(unreached_files(root, package, modules))
    for mod in modules:
        check_module_runtime(mod, run)
    if len(run.options) > 1:
        names = sorted(f"{c.__module__}.{c.__qualname__}" for c in run.options.values())
        run.found.append(Violation(package, 0, f"more than one {OPTIONS_CLASS}: {names}"))
    for cls in run.options.values():
        run.found.extend(_check_options_class(cls, package))
    return run.found


def all_checks(root: Path) -> list[Violation]:
    """Every rule on this repository (used by the repository test)."""
    return [
        *check_repo_ast(root),
        *check_closure(root),
        *check_private_use(root),
        *check_package_runtime(root),
    ]
