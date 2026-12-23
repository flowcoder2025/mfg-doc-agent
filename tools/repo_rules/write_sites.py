"""Where a document's status and the decision rows are written (plan 4, 5.8; WI-012).

A document becomes approved or held only together with its event, its
``DecisionSnapshot`` and its ``Allocation`` rows, in one transaction of
``mda/ledger.py``; every other status change is a move of ``mda/jobs.py``, which writes
its event. No database trigger refuses a write that goes around those functions, so two
rules hold the places. They read the application's Python files (``mda/``, ``scripts/``,
``manage.py``) without the migrations (``mda/migrations/``).

W1  A document's status is written only in ``STATUS_SITES`` (``mda/ledger.py`` and
    ``mda/jobs.py``).
W2  ``Allocation`` and ``DecisionSnapshot`` rows are written only in ``ROW_SITE``
    (``mda/ledger.py``).

Both judge names and grammar and infer no types. W1 refuses:

* ``x.status`` as the target of any assignment (plain, augmented, annotated, unpacked,
  ``for``, ``with``) and ``setattr(x, "status", ...)``. ``self.status`` is the class's
  own attribute and passes, except in ``mda/models.py``, where ``self`` is a row;
* ``x.update(status=...)`` whatever ``x`` is, unless it starts at the manager of another
  model (``Job.objects``). A dict looks the same there: write ``d["status"] = ...``;
* ``Document(status=...)`` and ``create``, ``get_or_create`` and ``update_or_create`` on
  ``Document.objects`` with ``status=``, also inside ``defaults`` and ``create_defaults``
  (by name or by position);
* ``"status"`` in a list, tuple or set given as ``update_fields=`` or to ``bulk_update``,
  unless the call starts at the manager of another model;
* SQL in a string: ``INSERT`` or ``REPLACE INTO mda_document``, and ``UPDATE
  mda_document`` that sets ``status``.

Every keyword is also seen in ``**{"status": ...}`` and ``**dict(status=...)``, and every
method under its async name (``acreate``). Any other call with ``status=`` passes:
``HttpResponse(status=403)``, ``render(..., status=409)``, a dataclass, ``filter``.

W2 refuses:

* ``Allocation(...)`` and ``DecisionSnapshot(...)``;
* a write method (``ROW_WRITES``) reached from their manager, through any chain of calls
  (``Allocation.objects.filter(...).delete()``), called or passed on;
* a create method on the relation, ``x.allocations.create(...)``, and any write method
  after a call on it (``x.allocations.filter(...).delete()``);
* SQL in a string that inserts into, replaces into, updates or deletes from their tables.

A model is recognized by its import from ``mda.models`` under any alias, by a module
alias (``models.Allocation``), and in ``mda/models.py`` by the bare name of a class at the
top of that file. A class of the same name from elsewhere is not the model.

What it may refuse although it is honest, and what to write then:

* ``x.status = ...`` on an object that is not a document: give the value to its
  constructor;
* ``.update()`` on a dict right after a call that starts at ``x.allocations`` or at one of
  the two managers (``x.allocations.copy().update(...)``): keep the dict in a name first;
* a string that is prose but reads like one of the SQL statements with a table's name, and
  several SQL statements joined with ``;`` in one string (words of one are read with the
  table of another): split or reword the string.

What it does not see (it is not meant to; the reviews look for that):

* an object under another name: a queryset, a manager, a row or the class kept in a
  variable, a parameter or an attribute (``rows = Allocation.objects.all();
  rows.delete()``, ``snapshot.save()``, ``x.decision.delete()``, ``map(Allocation, ...)``,
  ``manager.create(status=...)``). An assignment to ``.status`` and ``update(status=...)``
  are seen under any name;
* a model taken from elsewhere than ``mda.models``: a re-export (mypy refuses an implicit
  one), ``import *`` (ruff F403 refuses it), ``apps.get_model``;
* ``self.status`` where ``self`` is a document after all: a proxy or subclass of
  ``Document`` outside ``mda/models.py``;
* a ``Document`` created without naming ``status`` (left out, or given by position);
* a name imported again in another function of the same file as something else: one name has
  one meaning per file here, that of the import read last;
* names and values built at run time: ``setattr(x, name, ...)``, ``**values``, a field
  list or ``defaults`` in a variable, a positional ``update_fields``, a table name put
  into SQL, SQL joined with ``+``;
* SQL with a comment between its words, or with a column in parentheses of its own inside a
  ``SET (a, (status)) = ...`` list;
* ways around the attribute: ``x.__dict__``, ``object.__setattr__``, ``vars(x)``; a
  ``ModelForm``, a fixture or a deserializer that saves rows;
* ``x.allocations.update(...)``, ``add`` and ``set`` directly on the relation (a dict and
  a set have the first two; the triggers refuse a change to an existing row).
"""

import ast
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TypeGuard

from tools.repo_rules.common import (
    Violation,
    import_aliases,
    module_name_for,
    repo_files,
    resolve,
)
from tools.repo_rules.extract_call_sites import is_application

ROW_SITE = "mda/ledger.py"
STATUS_SITES = frozenset({ROW_SITE, "mda/jobs.py"})
MODELS_FILE = "mda/models.py"
MODELS_MODULE = "mda.models"
MIGRATIONS = "mda/migrations/"

STATUS = "status"
DOCUMENT = "Document"
ROW_MODELS = frozenset({"Allocation", "DecisionSnapshot"})
ROW_RELATION = "allocations"
MANAGERS = frozenset({"objects", "_default_manager", "_base_manager"})


def _with_async(names: set[str]) -> frozenset[str]:
    return frozenset(names | {f"a{name}" for name in names})


UPDATE = _with_async({"update"})
BULK_UPDATE = _with_async({"bulk_update"})
KEYED_CREATES = _with_async({"create", "get_or_create", "update_or_create"})
ROW_CREATES = KEYED_CREATES | _with_async({"bulk_create"})
ROW_WRITES = ROW_CREATES | UPDATE | BULK_UPDATE | _with_async({"delete", "save"})

STATUS_ADVICE = (
    "a document's status is written here; only mda/ledger.py and mda/jobs.py write it:"
    " call mda.ledger.approve or hold for a decision, mda.jobs.upload or reread for a read"
)
UPDATE_ADVICE = f'{STATUS_ADVICE} (for a dict, write d["status"] = ...)'
ROW_ADVICE = (
    "an Allocation or DecisionSnapshot row is written here; only mda/ledger.py writes them:"
    " call mda.ledger.approve or hold"
)


# --- SQL in strings --------------------------------------------------------------------


def _table(names: str) -> str:
    """A table name as SQL writes it: optional schema, optional quotes."""
    return rf"(?:[\"`\[]?\w+[\"`\]]?\s*\.\s*)?[\"`\[]?(?:{names})\b[\"`\]]?"


_INSERT = r"\b(?:INSERT(?:\s+OR\s+\w+)?|REPLACE)\s+INTO\s+"
_UPDATE = r"\bUPDATE(?:\s+OR\s+\w+)?\s+"
_ROWS = _table("mda_allocation|mda_decisionsnapshot")
_DOCUMENT = _table("mda_document")
_STATUS_COLUMN = r"[\"`\[]?\bstatus\b[\"`\]]?"
_FLAGS = re.IGNORECASE | re.DOTALL
ROW_SQL = re.compile(
    rf"{_INSERT}{_ROWS}|\bDELETE\s+FROM\s+{_ROWS}|{_UPDATE}{_ROWS}.*?\bSET\b", _FLAGS
)
STATUS_SQL = re.compile(
    rf"{_INSERT}{_DOCUMENT}"
    # A SET target: right after SET or a comma, or in a SET (a, b) = (...) list.
    rf"|{_UPDATE}{_DOCUMENT}.*?(?:\bSET\s*|,\s*){_STATUS_COLUMN}\s*="
    rf"|{_UPDATE}{_DOCUMENT}.*?\bSET\s*\([^)]*{_STATUS_COLUMN}[^)]*\)\s*=",
    _FLAGS,
)


def _strings(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """String constants with their lines. An f-string is one string with ``?`` for each
    value. A string standing alone as a statement (a docstring) is never executed."""
    alone = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if id(node) in alone:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            parts = [
                part.value
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
                else "?"
                for part in node.values
            ]
            yield node.lineno, "".join(parts)


# --- names and calls -------------------------------------------------------------------


def _is_status(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value == STATUS


def _maps_status(node: ast.expr) -> bool:
    """``{"status": ...}`` or ``dict(status=...)``, written out."""
    if isinstance(node, ast.Dict):
        return any(_is_status(key) for key in node.keys)
    return _is_dict_call(node) and _status_keyword(node)


def _status_keyword(call: ast.Call) -> bool:
    return bool(_given(call, STATUS))


def _given(call: ast.Call, name: str) -> list[ast.expr]:
    """The values ``call`` gives for the keyword ``name``: ``name=value``, or in a mapping
    written out, ``**{"name": value}`` and ``**dict(name=value)``."""
    found: list[ast.expr] = []
    for kw in call.keywords:
        if kw.arg == name:
            found.append(kw.value)
        elif kw.arg is None and isinstance(kw.value, ast.Dict):
            for key, value in zip(kw.value.keys, kw.value.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == name:
                    found.append(value)
        elif kw.arg is None and _is_dict_call(kw.value):
            found += _given(kw.value, name)
    return found


def _is_dict_call(node: ast.expr) -> TypeGuard[ast.Call]:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict"


def _lists_status(node: ast.expr) -> bool:
    """``"status"`` is an element of a list, tuple or set written out in ``node``."""
    return any(
        isinstance(part, ast.List | ast.Tuple | ast.Set) and any(map(_is_status, part.elts))
        for part in ast.walk(node)
    )


class _Names:
    """The models a module's names refer to."""

    def __init__(self, tree: ast.AST, rel: str, current: str, is_package: bool) -> None:
        self._aliases = import_aliases(tree, current=current, is_package=is_package)
        # The classes at the top of mda/models.py: there a model is a bare name. Any other
        # bare name (``cls``, ``model``) could be any model, so it is none by name.
        body = tree.body if rel == MODELS_FILE and isinstance(tree, ast.Module) else []
        self._local = {node.name for node in body if isinstance(node, ast.ClassDef)}

    def model(self, node: ast.expr) -> str | None:
        """The name of the ``mda.models`` class ``node`` is, else None."""
        if isinstance(node, ast.Name) and node.id in self._local:
            return node.id
        module, _, name = (resolve(node, self._aliases) or "").rpartition(".")
        return name if module == MODELS_MODULE else None

    def managed(self, node: ast.expr) -> str | None:
        """The model whose manager ``node`` starts at, through calls only: ``X`` for
        ``X.objects`` and ``X.objects.filter(...)``, None for ``X.objects.get(...).y``
        (another object by then)."""
        origin = _uncalled(node)
        if isinstance(origin, ast.Attribute) and origin.attr in MANAGERS:
            return self.model(origin.value)
        return None


def _uncalled(node: ast.expr) -> ast.expr:
    """What a chain of method calls (and indexes) starts from: ``a.b`` for
    ``a.b.filter(...)[0].first()``."""
    while True:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            node = node.func.value
        elif isinstance(node, ast.Subscript | ast.Await):
            node = node.value
        else:
            return node


# --- the rules -------------------------------------------------------------------------


def _own(node: ast.expr, rel: str) -> bool:
    return isinstance(node, ast.Name) and node.id == "self" and rel != MODELS_FILE


def _call_writes_status(call: ast.Call, names: _Names, rel: str) -> str | None:
    func = call.func
    if names.model(func) == DOCUMENT and _status_keyword(call):
        return STATUS_ADVICE
    if isinstance(func, ast.Name) and func.id == "setattr" and len(call.args) >= 2:
        if _is_status(call.args[1]) and not _own(call.args[0], rel):
            return STATUS_ADVICE
        return None
    method = func.attr if isinstance(func, ast.Attribute) else ""
    model = names.managed(func.value) if isinstance(func, ast.Attribute) else None
    if model not in (DOCUMENT, None):
        return None  # another model, by name
    if any(map(_lists_status, _given(call, "update_fields"))):
        return STATUS_ADVICE
    if method in UPDATE and _status_keyword(call):
        return UPDATE_ADVICE
    if method in BULK_UPDATE:
        fields = [*call.args[1:2], *_given(call, "fields")]
        if any(map(_lists_status, fields)):
            return STATUS_ADVICE
    if method in KEYED_CREATES and model == DOCUMENT:
        # ``defaults`` and ``create_defaults`` are also the first two by position.
        defaults = [*call.args[:2], *_given(call, "defaults"), *_given(call, "create_defaults")]
        if _status_keyword(call) or any(map(_maps_status, defaults)):
            return STATUS_ADVICE
    return None


def status_writes(tree: ast.AST, names: _Names, rel: str) -> Iterator[tuple[int, str]]:
    """W1: the lines that write a document's status, with the message."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            stored = node.attr == STATUS and isinstance(node.ctx, ast.Store)
            if stored and not _own(node.value, rel):
                yield node.lineno, STATUS_ADVICE
        elif isinstance(node, ast.Call):
            message = _call_writes_status(node, names, rel)
            if message is not None:
                yield node.lineno, message
    for line, text in _strings(tree):
        if STATUS_SQL.search(text):
            yield line, STATUS_ADVICE


def row_writes(tree: ast.AST, names: _Names) -> Iterator[tuple[int, str]]:
    """W2: the lines that write an ``Allocation`` or ``DecisionSnapshot`` row."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and names.model(node.func) in ROW_MODELS:
            yield node.lineno, ROW_ADVICE
        elif isinstance(node, ast.Attribute) and node.attr in ROW_WRITES:
            origin = _uncalled(node.value)
            related = isinstance(origin, ast.Attribute) and origin.attr == ROW_RELATION
            direct = origin is node.value
            if names.managed(node.value) in ROW_MODELS or (
                related and (not direct or node.attr in ROW_CREATES)
            ):
                yield node.lineno, ROW_ADVICE
    for line, text in _strings(tree):
        if ROW_SQL.search(text):
            yield line, ROW_ADVICE


def check_source(
    source: str, rel: str, current: str = "", is_package: bool = False
) -> list[Violation]:
    """W1 and W2 on one application file named ``rel`` (repository-relative)."""
    tree = ast.parse(source, filename=rel)
    names = _Names(tree, rel, current, is_package)
    found: set[tuple[int, str]] = set()
    if rel not in STATUS_SITES:
        found.update(status_writes(tree, names, rel))
    if rel != ROW_SITE:
        found.update(row_writes(tree, names))
    return [Violation(rel, line, message) for line, message in sorted(found)]


def _is_read(rel: str) -> bool:
    return is_application(rel) and not rel.startswith(MIGRATIONS)


def files_read(root: Path) -> list[str]:
    """The files of the repository the rules read."""
    return [rel for rel in repo_files(root) if _is_read(rel)]


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in sorted(set(rel_paths)):
        if not _is_read(rel):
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
    return check_files(root, files_read(root))
