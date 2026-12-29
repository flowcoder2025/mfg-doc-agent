# Structure checks

Each check is a function under `tools/repo_rules/` (or a script) that returns a
list of violations. Each has a test that runs it on this repository (expects
none) and tests that run it on planted violations in a temporary folder
(expect them caught), plus examples of normal code that must pass. All run in
`pytest`, so they run in CI.

"Not yet exercised on real code" below means the repository test passes only
because the code it guards does not exist yet. The planted tests show the check
works; the first real run comes with the work item that adds the code.

## Which files are "the repository"

`tools/repo_rules/common.py`: when the folder is the top of a git work tree,
git's tracked plus untracked-but-not-ignored files. Otherwise (the CI
container has no `.git`) a walk of the folder. The walk prunes `.git` and
`.venv` only at the top of the tree, and the tool caches `__pycache__`,
`.mypy_cache`, `.ruff_cache`, `.pytest_cache` anywhere. A folder named
`node_modules`, `.venv` or `*.egg-info` deeper down is walked. The
forbidden-files check uses the union of both views, so ignored files such as a
local `var/` data folder are seen too.

## Banned imports (T-CON 3 and 4)

`tools/repo_rules/banned_imports.py` and ruff TID251 (`pyproject.toml`).

* Violation: a module whose top-level name is `fitz`, `fitz_old` or `mupdf`, or
  starts with `pymupdf`, `poppler` or `pdf2image`; `mark_safe`, `SafeString`,
  `SafeText`, `SafeData`, `html_safe` (from `django.utils.safestring` or
  `django.utils.html`); the `safe` and `safeseq` filters imported as functions
  from `django.template.defaultfilters`.
* Also a violation: the Poppler and MuPDF command-line tool names (the
  `pdftoppm` family and `mutool`, see `POPPLER_COMMANDS`) in Python string
  constants and in shell scripts, so they cannot be run through `subprocess`.
* Counted forms: `import`, `from ... import`, attribute chains through an import
  alias (`safestring.mark_safe`), and `importlib.import_module` or `__import__`
  with a constant string. Strings and comments do not count as imports.
* Scope: every Python file and shell script in the repository, `vendor/`
  included.
* Ruff bans the exact names (submodules included). The prefix forms (for
  example `popplerqt5`, `pymupdf4llm`) are caught by the AST check only. A test
  keeps the ruff list a superset of the AST check's exact names, and another
  runs ruff on planted files.
* Status: runs on real code.

## Escaping (plan 5.12)

`tools/repo_rules/templates.py`, `tools/repo_rules/escaping.py`, pytest
configuration.

* Template files (under a folder named `templates`, or with suffix `.html`,
  `.htm`, `.jinja`, `.jinja2`, `.j2`, `.djhtml`): no `|safe`, `|safeseq` (a
  single pipe; JavaScript `||` is not a filter), `{% autoescape off %}` or the
  Jinja `{% autoescape false %}`, `{% filter ... safe %}`.
* Python files:
  * `format_html` and `format_html_join`: the format string, by position or as
    `format_string=`, must be a string constant;
  * `autoescape` stays the constant `True` wherever it is set: keyword
    argument, dictionary key, attribute assignment (plain, annotated or
    augmented), subscript key, or the name given to `setattr`;
  * no `__html__` method or attribute (`SafeData`, `SafeString`, `mark_safe`
    and the rest are banned names, see above);
  * string constants that contain `{{` or `{%` are checked with the template
    patterns; other strings (regular expressions, help text) are not
    templates.
  Excluded: the check modules and the tests that plant these patterns.
* pytest turns `RemovedInDjango60Warning` into an error, so the deprecated
  `format_html()` without arguments fails the tests.
* `test_template_engines_keep_autoescape` looks at the engines Django built
  (`django.template.engines.all()`): each must be a Django-template engine
  whose `engine.autoescape` is `True`. It type-checks with a `TEMPLATES`
  setting present, and fails when an engine has autoescape off however the
  setting was written.
* Status: runs on real code since WI-012: the templates in
  `mda/web/templates/` and the one engine of `TEMPLATES`.
  `tests/test_web_review.py::test_tweb3_document_text_is_shown_as_text` looks at
  the answers themselves: document text with tags and quotes adds no element and
  no attribute.

## reconcile purity (T-CON 3)

`tools/repo_rules/reconcile_purity.py`, walking imports with
`tools/repo_rules/closure.py`.

* The walk starts at `mda/reconcile.py` and follows imports through repository
  modules: `mda.*` from the repository root and `mdcontract.*` from
  `vendor/contract/` (the package sits at `vendor/contract/mdcontract/`). The
  `__init__.py` of every parent package is included. Every import counts,
  including inside functions and `if TYPE_CHECKING:` blocks. An `mda.*` or
  `mdcontract.*` import that does not resolve to a file is a violation.
* Allowlist: walked modules may import only repository modules, the standard
  library modules `__future__`, `abc`, `collections`, `dataclasses`,
  `datetime`, `decimal`, `enum`, `fractions`, `functools`, `hashlib`,
  `itertools`, `json`, `math`, `operator`, `re`, `typing`,
  `typing_extensions`, `unicodedata` (`hashlib` and `json` for the decision
  digest), and from `pydantic` only the names in `PYDANTIC_NAMES` (model,
  validation and serialization building blocks such as `BaseModel`,
  `field_validator` and `ValidationInfo`). `pydantic.v1`, `pydantic.deprecated`, file and
  import types (`FilePath`, `ImportString`) and clock types (`PastDate`) are
  outside it. Everything else is a violation, all of Django included.
* Also violations in walked modules: any attribute named `now`, `utcnow` or
  `today` whatever the receiver, and `getattr(x, "today")` (pass the reference
  date in, as `as_of`); any attribute named `parse_file_as`, `parse_file` or
  `load_file`; calls to the builtins `open`, `input`, `exec`, `eval`,
  `compile`, `__import__`, `hash`, `id`, `breakpoint`; dynamic imports.
* The message carries the import chain from `mda/reconcile.py`.
* `tests/structure/test_normalize_checks_purity.py` runs the same check with
  `mda/normalize.py` and `mda/checks.py` as the entry (reconcile imports both).
* Status: runs on real code since WI-010a. The walk from `mda/reconcile.py`
  covers `mda/reconcile_inputs.py`, `mda/canonical.py`, `mda/normalize.py`,
  `mda/checks.py`, `mda/digest.py`, `mda/__init__.py` and the contract modules
  they import (`docs/RECONCILE.md`).

## Extractor surface (T-CON 3, the part that can be decided)

`tools/repo_rules/extract_surface.py`. "An extractor receives page images and
options, nothing else" is a property of how information flows; names and types
cannot decide it. Following the maintainer's adjudication, this check
guarantees only these five things for `mda/extract/`, with the placement rule R
that lets the import walk reach every file. E1 and E2 are judged on the imported
objects; the source is read as well, for what the import cannot show: the
parameter names of every `def extract` (also where the import does not reach
it) and the count, place and body of `class ExtractOptions`.

* R (placement), judged on the repository's file list: under `mda/` every
  folder that holds Python files (at any depth) has `__init__.py`; nowhere in
  the repository is there a file `x.py` next to a folder `x/` that holds Python
  files; under `mda/extract/` every folder and module file name is an
  identifier. The messages say what to add, rename or remove. A folder without
  `__init__.py` (a namespace package) is a violation, and the import closure
  (E4) does not follow one; its "cannot find repository module" message says to
  check for such a folder.
* E1: whatever is reachable under the name `extract` from the modules of
  `mda.extract`, if callable, takes exactly `(pages, opts)` (after `self` for
  methods), positional, without defaults. The modules are the package and every
  module `pkgutil.walk_packages` finds in it; with R that is every `.py` file
  under its folder. A `.py` file under the folder in the repository root given
  to the check (not a folder read from the imported package) that the walk does
  not load is a violation, and a module that fails to import ends the check
  with its exception. Checked in each module: a callable attribute named
  `extract` (including a function re-exported from another module); the
  `extract` member of every class attribute, wherever the class is defined (the
  package, the application or a library): inherited, nested, static and class
  methods, `functools.partial`, `functools.partialmethod` and objects with
  `__call__`; and the `extract` member of the class of every other attribute
  that is not a module (an instance). A class under the name `extract` (a
  module attribute or a class attribute) is a violation: `extract` is a
  function or method. Parameters come from `inspect.signature`; a parameter
  with the right name and the wrong kind is reported as keyword-only or as
  having a default, and a `(*args, **kwargs)` wrapper is reported with a hint
  to use `functools.wraps`. Only the `pages` and `opts` annotations are
  resolved (`typing.get_type_hints` with the function's globals, so string
  annotations and import aliases resolve; the return type is not evaluated):
  `pages` is `list[bytes]` and `opts` is a class named `ExtractOptions`. An
  `opts` annotation that does not resolve is a violation (import
  `ExtractOptions` outside `TYPE_CHECKING`). A non-callable attribute named
  `extract` is not checked. A library class that happens to have an `extract`
  (`zipfile.ZipFile`, `tarfile.TarFile`), or a library function named
  `extract`, is caught when it is imported by name; import its module and use
  `module.Name`.
  In the source, every `def extract` and `async def extract` in the package, at
  any depth and under any branch (`if`, `try`, `TYPE_CHECKING`, inside a
  function or a class), has the parameter names `(pages, opts)`: for a method
  (its nearest enclosing scope is a class body) not decorated with the bare
  name `staticmethod`, the first parameter is dropped as the receiver and must
  be named `self` or `cls` (for a static method write `@staticmethod`); no
  defaults, no keyword-only and no starred parameters. No `class extract`
  statement. Types are not read there.
* E2: the class every `extract` takes as `opts` (and any class named
  `ExtractOptions` in the package) is one class, defined in the package, with
  no base classes, a `dataclass(frozen=True, slots=True)`, whose data
  attributes (dataclass fields plus non-callable values in the class
  `__dict__`) are exactly `doc_type_hint` and `max_long_edge`, whose
  `__slots__` names exactly those two fields and whose instances have no
  `__dict__`. A test shows an instance refuses a new attribute. In the source,
  no class anywhere in the repository inherits from `ExtractOptions`
  (directly, through an import alias, a re-export, a module-level assignment
  alias, or another subclass), no class named `ExtractOptions` is defined
  outside the package, and in the package `class ExtractOptions` appears at
  most once, at the top level of a module (not under a condition, `try`,
  `with`, loop, function or class), and its body holds only a docstring and
  annotated fields (`name: T` or `name: T = value`), each field optionally
  followed by a string (an attribute docstring): a branch, a method, an
  assignment without an annotation or another expression is a violation.
* E3: the names of the parameters of public module-level functions and public
  methods, class-body fields and `self.<name>` targets in methods (an
  assignment, a tuple unpacking, a `for` target, `with ... as`) in the
  package's classes contain none of the identity words in
  `IDENTITY_WORDS` (`doc`, `docs`, `document`, `documents`, `docid`, `job`,
  `jobs`, `case`, `cases`, `upload`, `uploads`, `uploaded`, `seq`, `pk`,
  `filename`, `filenames`, `fname`, `basename`, `db`, `database`, `cursor`,
  `sqlite`, `queryset`, and `file` followed by `name`), whatever the type.
  At runtime a class-body field is a dataclass field or a value in the class
  `__dict__` that is not callable (so also a `def` under a decorator that
  leaves such a value, `functools.cached_property`). In the source it is
  every name the class body binds: an assignment (annotated or not,
  augmented), a `for` target, tuple unpacking, `with ... as`, `:=`,
  `type X = ...`, `import x as y`, `from m import x`, `except E as y` and a
  `match` capture, also where it runs in the class scope inside a nested
  `def`, `class` or `lambda` (decorators, default values, annotations,
  bases); and the name of a `def`, `async def` or `class` statement decorated
  with one of `FIELD_DECORATORS` (`cached_property`, `singledispatchmethod`,
  `classproperty`, `DynamicClassAttribute`), wherever the name appears in the
  decorator expression, as a name or an attribute's last identifier
  (`cached_property`, `functools.cached_property`, `@cached_property[str]`, a
  call, a conditional expression), but not of other `def` and `class`
  statements. These four are method decorators documented by the standard
  library and Django whose result the runtime layer reads as a field
  (measured), and whose last identifier is no other common name. Definitions
  and fields under `if`, `try`, `with`, `for`, `while` and `match` in a module
  or class body are read like those directly in it (grammar only: no
  condition is evaluated, so the source reading does not depend on the
  platform; a name counts whatever value it is bound to, even one deleted
  afterwards, and a name the class body declares `global` is read too, though
  it binds a module global).
  Allowed despite the words: `doc_type`, `document_type`, and the contract's
  header and line field names read from `mdcontract.extraction` (for example
  `doc_number`). Enum members are not checked. A word ban only.
* E4: the package's import closure reaches none of `django.db`, `django.apps`,
  `django.contrib`, `django.core.cache`, `django.core.files`, `django.conf`,
  `sqlite3`, `mda.jobs`, `mda.ledger`, `mda.web`, `mda.cli`, `mda.models`,
  `mda.settings`. An `importlib.import_module` or `__import__` call with a
  constant target is followed like an import; one whose target cannot be
  determined statically is refused.
* E5: code outside the package uses no private name of it (sibling-relative
  imports included). Ruff SLF001 flags `obj._private`, B010 a `setattr` with
  a constant name, and `noqa` comments are counted (expected 0).

What this check does not see. The runtime layer sees what is a module
attribute after the package is imported in the environment that runs the check
(functions, classes and their members, the class of other objects). The source
layer sees the parameter names and count of `def extract` statements, the
count, place and body of `class ExtractOptions` statements, R, and E3 to E5.
Neither sees, for example: a decorator that uses `functools.wraps` but accepts
more than the function it wraps (the wrapped signature is what is read); a
class made with `type()` or `exec`, or an `extract` made by assignment
(`extract = lambda ...`), where the runtime layer does not reach it (inside a
function, under a branch that is false in this environment); an `extract` set
on an instance; the types of a `def extract` the runtime layer does not reach
(only its parameter names are read), and what an aliased decorator does there
(a static method under `sm = staticmethod` whose first parameter is named
`self` passes as a method); a property named `extract` (it is not callable); an
`extract` defined on a metaclass; an extractor from outside the application
kept as a value in a module-level container (a dict, a list) or as a class
attribute of a package class (the class or an instance of it); the limits of
the name resolution of the repository-wide subclass rule (an alias assigned
inside a function, `Base = ExtractOptions` in a function body, and a class of
the same name in another scope, which hides an earlier subclass); an
identifier under a name without an identity word, or carried in the value of
`doc_type_hint`; values that reach an extractor through a helper object or an
injected `Protocol` (a constructor argument, a method other than `extract`);
and dynamic access (`getattr`, `setattr`, `sys.modules`). Those are covered by
T-JOB 6 (a fake extractor records what it actually received, in a running job)
and by the adversarial review of WI-007 (plan 8: "ways for anything but the
images to reach an extractor").
The source layer reads the class body. Attributes put on the class object
after its body ran (`Cls.name = ...` at module level, `setattr`,
`locals()[...]` in the body, `cls.name = ...` in a class method, a class
decorator, `__init_subclass__`, a metaclass), and the value returned by a
decorator not in `FIELD_DECORATORS` (`enum.member`, a descriptor decorator
written in the repository) or put under another name, are seen by the runtime
layer only, in the environment where that code runs.

The test file holds the corpus side by side. Must pass: plan-shaped code the
reviews wrote (injected runner, JSON and bytes transports, status codes,
`Fraction` costs, a replay lookup by page hash, a fake extractor that records
the pages it received, a local extractor that counts re-asks, `__all__`,
constant tables, `threading.Lock()`), a string annotation for `opts`, import
aliases for `dataclass` and the options class, and a wire shape with
`doc_number`. Must fail: the signature, options, identity-word and import
violations the reviews found, including `extract` re-exported from another
module, `partial`, `partialmethod` and `__call__` objects, options defined
outside the package, and options with a base class. The next round adds, each
failing case with a passing twin: a sub-folder with `__init__.py` (an `extract`
function, an `extract` method, options, correct code) against the same without
it (a placement violation since the last round) and files the walk cannot load; a class from outside the application with an `extract`,
re-exported by name and kept as an instance (and `zipfile.ZipFile` imported by
name against `import zipfile`), and a lazy proxy that the walk does not
evaluate; `extract` under a branch that is false on macOS and Linux, in a
function, as `async def`, with `staticmethod` and `classmethod`;
`ExtractOptions` under a branch and defined twice; a return type imported only
under `TYPE_CHECKING` (passes) against a wrong `pages` type and against
`ExtractOptions` imported only under `TYPE_CHECKING`; and a decorator with and
without `functools.wraps`. The last round (R and the restriction rules) adds,
likewise in pairs: a module file that shadows the package folder (and its two
halves: a file next to the package, a package folder without `__init__.py`), a
file and a package of the same name, a from-import of a folder without
`__init__.py` (also in the import closure's message), a module file name and
a folder name that are not identifiers; identity words under a branch false on macOS and Linux (a
function, a field, a method parameter, a `self.<name>` in a method under a
branch), under `try`/`else`, and as `for self.<name> in` and `with ... as
self.<name>`; a branch and a method in the body of `ExtractOptions` against a
body with only fields (and with a docstring); an aliased `staticmethod` in a
false branch against the bare decorator; a class under the name `extract` as a
module attribute, as a class attribute and as a `class extract` statement in a
false branch against a function (and a class of another name); hand-written
`__slots__` with `__dict__` against exact slots; `opts` keyword-only or with a
default; and a function `extract` from outside the application imported by
name against importing its module. The round after that adds, likewise in
pairs, an identity word bound in a class body under a branch false on macOS
and Linux as a `for` target (also in a tuple), `with ... as`, `import ... as`,
`from ... import`, `except ... as`, an augmented assignment, `:=` (also in a
method's default value), `type X = ...` and `match` captures (a mapping value,
`as`, a star, a mapping rest), the `for` target with the branch false and
true (the same source diagnostic), names that are not the class body's own (a
method's local, a comprehension target, a lambda parameter) passing, and
attribute docstrings in `ExtractOptions` against a call or an f-string after a
field. It also adds a `def` (and an `async def` and a `class`) under a false
branch decorated with `functools.cached_property`, a bare `cached_property`,
`functools.singledispatchmethod` and `types.DynamicClassAttribute` against
neutral names, the `cached_property` case with the branch false and true, and,
both at the top of the class body and under a false branch, passing `def`s
whose names hold identity words under `property`, `abc.abstractmethod`,
`functools.lru_cache` (bare and called), `staticmethod`, `classmethod`, a local
decorator named `member` and no decorator (the runtime layer finds nothing
there either), and under `contextlib.suppress`, outside the set, which the
source layer does not read. The round after that adds, likewise in pairs,
`@cached_property[str]` and `@functools.cached_property[str]` (with the
branch false and true) and `types.DynamicClassAttribute` in a conditional
expression; `:=` in a nested `def`'s decorator, parameter annotation and
return annotation and in a nested `class`'s base, and a capture in a `match`
class pattern; `:=` in a lambda's body (not the class's) passing; and
`functools.lru_cache(maxsize=None)` on a `def load_document` passing.

Status: runs on real code since WI-007 (`ExtractOptions`, the replay and fake
extractors, the shared post-processing in `mda/extract/`).

## Extractor call sites, the provider SDK and the local model's packages (WI-008, WI-017A)

`tools/repo_rules/extract_call_sites.py`, `tests/structure/test_extract_call_sites.py`.
The cost ceiling and ledger are kept by the read job layer around each extractor
call (docs/cost.md); this check keeps calls and the SDK where that holds. It reads
the application's Python files only: `mda/`, `scripts/` and `manage.py` (tests,
`tools/` and `vendor/` are not the application).

* C1: an attribute named `extract` is read (called, passed on, stored) only in
  `mda/jobs.py`; so is `getattr(x, "extract")` with that constant name. A `def
  extract` is not a read, and the package path `mda.extract` (an import and its
  use through the import's name) is not an attribute of an extractor.
* C2: `anthropic`, `httpx2` and `httpx` (and their submodules) are imported only
  in `mda/extract/provider_anthropic.py`, by `import`, `from ... import`, or
  `importlib.import_module` / `__import__` with a constant name. A dynamic import
  whose target is not a constant is refused, since it cannot be checked.
* C3: `mlx`, `mlx_vlm`, `transformers`, `llguidance` and `huggingface_hub` (and
  their submodules) are imported only in `mda/extract/runner_mlx.py`, in the same
  import forms as C2. They are missing where CI runs, and that module sets them
  offline before their first import.
* Honest code that must pass (tested first): the job layer's call, the provider
  layer's and the runner's imports, `def extract` methods, `import mda.extract.fake` and its use,
  `from mda import extract`, `importlib.metadata.version("anthropic")` (a string,
  not an import), the words in docstrings, comments and other names, and tests
  and tools that call `extract` or import `httpx2`. Planted failures: calls,
  bound-method values, `getattr`, `functools.partial` of `extract` in other
  modules (also in the extractor package, `scripts/` and `manage.py`), and each
  import form of the packages of C2 and C3 elsewhere, inside a function too.
* Not seen (code written to hide a call gets past it; the reviews look for that):
  an `extract` reached by a name built at run time, through `getattr` or
  `import_module` under another name, `operator.attrgetter`,
  `operator.methodcaller`, `__getattribute__` or `vars()`; the provider layer
  called directly (`AnthropicLayer(...).call`, an extractor's `_layer` or
  `_one_call`); the SDK's names re-exported by an allowed module; the SDK reached
  through an object handed over; a library method of the same name
  (`zipfile.ZipFile.extract` would be refused; none is used).
* Status: runs on real code (one call site, one SDK module, one runner module).

## The screens and the database (WI-012)

`tools/repo_rules/web_imports.py`, `tests/structure/test_web_imports.py`. The Python files
under `mda/web/` do not name `mda.models` or `django.db` (nor anything below them): the
screens read through `mda.screens` and write through `mda.review_writes`, `mda.ledger` and
`mda.jobs`, which keep the checks, the write lock and the events (docs/WEB.md).

* Counted: `import` and `from ... import`, aliased, relative or inside a function; an
  attribute chain through an imported name (`mda.models.Document` after `import mda`);
  `importlib.import_module` and `__import__` with a constant name. A dynamic import whose
  target is not a constant, or is relative, is a violation too.
* Not seen: a model re-exported by an allowed module (mypy's strict mode refuses that
  import), a model or a connection handed over as a value or reached from an object,
  `django.apps.apps.get_model`, names built at run time, `import_module` under another name
  (`from importlib import import_module as load`), and an attribute chain through an alias
  that is bound again elsewhere in the file (aliases are read per file, not per function).
* Status: runs on real code.

## The exports work nothing out again (WI-015)

`tools/repo_rules/export_sources.py`, `tests/structure/test_export_sources.py`. A row of a CSV
is what was approved (plan 5.13, T-APR 13). So the export modules (`mda/exports.py`, any
`mda/exports_*.py`, everything under `mda/exports/`) do not import `mda.reconcile`, and do not
name what reads the ledger or reconciles in `mda.review_inputs`: `allocated_sums`, `ledger_for`,
`po_line_states`, `prior_for`, `reconcile`, `reconcile_document`, `review_view`.

* Counted: `import` and `from ... import` of `mda.reconcile`, aliased, relative or inside a
  function, and attribute chains to it; these names imported from any module under any
  alias, as an attribute of anything, or given to `getattr` as a constant; `import_module` and
  `__import__` with a constant name. A `*` import from `mda` and a dynamic import whose target
  is not a constant, or is relative, are violations too.
* Allowed: `mda.reconcile_inputs`, which has the values and `price_row`, the one function that
  picks a price list row.
* Not seen: a function of another module that does one of these inside (`mda.review_inputs`
  itself imports `mda.reconcile`; only the export modules are read), a function handed over as
  a value, names built at run time, `import_module` under another name.
  `tests/test_exports.py::test_tapr13_*` and `tests/test_exports_outbound.py::test_tapr13_*`
  look at the calls themselves.
* Status: runs on real code.

## Where the status and the decision rows are written (WI-012)

`tools/repo_rules/write_sites.py`, `tests/structure/test_write_sites.py`. No
trigger refuses a write that makes a document approved or held without its
event, snapshot and allocations (docs/LEDGER.md); this check holds the places
that write them. It reads the application's Python files (`mda/`, `scripts/`,
`manage.py`) without `mda/migrations/`, judges names and grammar, and infers no
types. The message says which function to call instead.

* W1: a document's status is written only in `mda/ledger.py` and `mda/jobs.py`.
  Refused elsewhere: `x.status` as any assignment target, and
  `setattr(x, "status", ...)`; `update(status=...)`; `Document(status=...)`;
  `create`, `get_or_create` and `update_or_create` on `Document.objects` with
  `status=`, also in `defaults` and `create_defaults` (by name or by
  position); `"status"` in a list, tuple or set given as `update_fields=` or to
  `bulk_update`; SQL strings that
  insert into or replace into `mda_document` or set its `status`. Also
  `**{"status": ...}`, `**dict(status=...)` and the async method names.
* W2: `Allocation` and `DecisionSnapshot` rows are written only in
  `mda/ledger.py`. Refused elsewhere: the constructors; `create`,
  `bulk_create`, `get_or_create`, `update_or_create`, `update`, `bulk_update`,
  `delete` and `save` reached from their managers through any chain of calls,
  called or passed on; the create methods on `x.allocations`, and any write
  method after a call on it; SQL strings that insert into, replace into, update
  or delete from their tables. Import and module aliases are followed; in
  `mda/models.py` a bare name is a model only when it is a class at the top of
  the file (`cls` and `model` are not).
* Honest code that must pass (tested first): reading (`filter(status=...)`,
  `document.status`, `values_list("status")`, `Allocation.objects.order_by`,
  annotations); another model named in the call (`Job.objects.update(status=...)`,
  `Job.objects.get(...).save(update_fields=["status"])`: a job's status is
  written in `mda/jobs.py`); HTTP answers
  (`HttpResponse(status=403)`, `render(..., status=409)`,
  `JsonResponse(..., status=400)`, `response.status_code`); a dataclass field, a
  dict key, a local name; a class's own `self.status` (refused only in
  `mda/models.py`, where `self` is a row); a class named `Document` or
  `Allocation` that does not come from `mda.models`; docstrings.
* Refused although it may be honest, and what to write then:
  `d.update(status=...)` on a dict, which looks like a queryset's (write
  `d["status"] = ...`); an assignment to `.status` of an object that is not a
  document (give the value to its constructor); `.update()` on a dict right
  after a call that starts at `x.allocations` or at one of the two managers
  (`x.allocations.copy().update(...)`: keep the dict in a name first); a string
  of prose that reads like one of the SQL statements with a table's name, and
  several SQL statements joined with `;` in one string (split or reword the
  string).
* Not seen (the reviews look for that): an object under another name, that is a
  queryset, manager, row or class kept in a variable or a parameter (`rows =
  Allocation.objects.all(); rows.delete()`, `snapshot.save()`, `map(Allocation,
  ...)`); a model taken from a re-export, `import *` or `apps.get_model`;
  `self.status` in a proxy or subclass of `Document` outside `mda/models.py`; a
  `Document` created without naming `status`; a name imported again as
  something else in another function of the same file (one name has one meaning
  per file, that of the import read last); SQL with a comment between its
  words, or a column in parentheses of its own (`SET (a, (status)) = ...`);
  names and values built at run time (`setattr(x, name, ...)`, `**values`, a
  field list or `defaults` in a variable, a table name put into SQL);
  `x.__dict__`, `object.__setattr__`; a `ModelForm`, fixture or deserializer
  that saves rows; `update`, `add` and `set` directly on `x.allocations`. A
  test holds examples of these as they are.
* Status: runs on real code (the ledger and the job layer are what it finds when
  their names are not exempt).

## Development page paths (WI-012)

`tools/repo_rules/dev_page_paths.py`, `tests/structure/test_dev_page_paths.py`.

* Every file under `data/dev/` is
  `data/dev/<5 lowercase letters or digits>/<clean|scan>/p<1-8>.png`. Anything
  else is a violation: `.gitkeep`, another suffix, a shallower or deeper file,
  a symbolic link to a file or a folder (`data/dev` itself included).
* The folder is walked on disk and nothing is skipped, so files git ignores
  (`.DS_Store`) and cache folders are seen too. A folder that cannot be read is
  a violation. Not seen: an empty folder, and
  what an image holds.
* Status: runs on the real tree.

## Answer, case and form files (T-CON 5)

`tools/repo_rules/forbidden_files.py`. Data suffixes are `.yaml`, `.yml` and
`.json`; names are compared case-insensitively.

* Violation: a data file named `visible`, `expected`, `source` or `case`; a data
  file with `visible` or `expected` as a word of its name (`expected_v2.yaml`,
  `d1.expected.json`); a data file inside a folder named `visible`, `expected`
  or `forms`; a file ending `.form.yaml`, `.form.yml` or `.form.json`; any
  symbolic link.
* A `forms` folder holding templates, static files, tests or a Python package
  passes.
* Exception: a file directly inside a scene folder of `data/demo/`
  (`data/demo/<scene>/<file>`), at most six scene folders. `vendor/` is not an
  exception, but there only the exact names and the `.form.*` suffixes count
  (the vendored contract may name `example_expected.yaml` or
  `expected.schema.json`, and this repository cannot rename them).
* Test fixtures must not use `expected` or `visible` in data file names; use
  another word (for example `golden_`).
* Status: runs on the real tree (nothing to find yet).

## Vendored contract lock (T-CON 5)

`tools/sync_contract.py --check`, and `tests/structure/test_contract_vendor.py`
on this repository. A missing `vendor/contract/` or lock file fails; there is
no skip. The copy may not be a symbolic link, may not hide Python source inside
the cache names it skips, and the lock must parse. `sync` refuses a source that
is not exactly the committed tree at `--source-commit` (see `docs/CI.md` for
the check against the source before merging a sync, and
`docs/CONTRACT_SYNC.md`). Status: runs on the real copy (93 files).

The copy's own tests (`vendor/contract/tests/`) belong to the bench repository
and run in its CI. Here they are not collected: pytest's `testpaths` is
`tests`, `--ignore=vendor` keeps a whole-tree run out of `vendor/`, and
`tests/structure/test_contract_vendor.py` checks both. mypy, ruff and the
type-escape count exclude `vendor/` as for the rest of the copy; the content
checks (banned imports, escaping, holdout pack, publishable contents,
forbidden names) scan it like every other vendored file.

## Holdout pack (T-GEN 9, this repository's part)

`tools/repo_rules/holdout_paths.py`. The word is `holdout`, `hold_out` or
`hold-out`, case-insensitive.

* Names: no file or folder path in the repository contains the word, whatever
  the file type.
* Contents: every file that reads as UTF-8 text, except `.md` and `.rst`. Files
  this repository owns: any occurrence. Files under `vendor/`: only
  path-shaped occurrences (the word in a run with a `/` or `\`).
* A file that does not read as UTF-8 and is not a known binary type (images,
  PDF, fonts) is a violation.
* Excluded: the check's own module and its test.
* Status: runs on real code.

## Publishable contents

`tools/repo_rules/public_safety.py`. Every file that reads as UTF-8 text, and
every path name:

* no absolute local paths: macOS home folders and mounted volumes, Linux home
  folders, Windows user folders, with or without anything after the user name,
  names in any script (a path inside a URL is not one);
* no private network addresses (10/8, 172.16/12, 192.168/16, 100.64/10);
* no key-like values (Anthropic, OpenAI, GitHub, AWS, Slack, Hugging Face,
  Google API, PEM private keys);
* no em dash;
* no account addresses: `<name>` after the host on GitHub (gists and raw files too),
  GitLab, Hugging Face (`datasets/` and `spaces/` too), `blog.naver.com`, and after an
  `@` on Medium, Velog and Brunch; `<name>` as the subdomain of `github.io`, WordPress,
  Tistory, Blogspot and Medium. Passing: a name in the host's list of organisations
  (`ORGANISATIONS`: Hugging Face `google` and `mlx-community`; the other hosts have
  none). The first part of the path is taken for a name whatever it is, so a page of
  the host itself is a violation too. `api.` hosts are not read, and a port alone
  (`:443`) is no name;
* no mail addresses. Passing: the reserved domains (`example`, `invalid`, `test`,
  `localhost` and what is under them, `example.com`, `.net` and `.org`) and the user
  part of a URL, between `://` and `@` (also as JSON may write it, `:\/\/`), and the
  name of an image for a dense screen (`@2x.png`). A known false alarm: a matrix product
  written without blanks whose right side is an attribute or a call (`x@weights`, then
  `.transpose()`); `ruff format` puts the blanks in.

The last two do not read `THIRD_PARTY_LICENSES/` at the top of the repository, but for
its `README.md`: license texts are kept to the letter and name their authors. The
first four read every file. The module's patterns are written so they do not match
themselves and the tests build their planted values at run time, so nothing else is
excluded. Status: runs on real code.

## Shell blocks in the documents

`tools/repo_rules/shell_blocks.py`. In every `.md` file, `vendor/` included, no word
starts with `#` inside a fenced block whose language is `sh`, `bash`, `zsh`, `shell`,
`console`, `shell-session` or `shellsession`: an interactive zsh does not take `#`
for a comment, so a pasted block would run it as arguments. What a comment would say goes
into the text before the block.

* Counted: a comment after a command and a whole line of comment; fences of backticks
  and tildes, indented or in a list item. A word starts at the start of the line, after a
  blank or after an operator (`;`, `&`, `|`, `(`, `)`, `>`).
* Also a violation, though harmless: such a word inside a quoted string or in a
  here-document. A `#` right after the quotation mark is not counted, and is no comment
  in the shell either.
* Refused, whatever the language, since Markdown's rules of nesting are not followed:
  a fence in a quotation (after `>`); inside a block, a fence of the same kind and at
  least as long that has something before or after it or does not stand in the column of
  the opening one (tabs count to the next multiple of 4, and only spaces and tabs are
  blanks); the first line of a block, blank lines aside, that stands left of the opening
  fence, since it ends a list item and the block with it; a block that is not closed.
* Refused though Markdown may take it: a block opened on the line of its list marker and
  closed in another column than its fence. The same column makes it pass.
* The way out: indent a block's lines at least to the column of its opening fence, close
  it in that column, and show an example of a
  fence inside a longer fence or one of the other kind (backticks, tildes).
* Read like any other block, so possibly a false alarm: a fence indented by 4 or more
  outside a list, and a fence in an HTML comment.
* Not seen: a block without a language, and code made by indentation alone.
* Status: runs on real code.

## Versions in the stack document

`tests/structure/test_stack_versions.py`. Every row of the table in `docs/STACK.md`
gives in "Locked" the version `uv.lock` has. A row that names several packages with
"the same" is read from its bounds (`==`), in order. The rows of what `uv.lock` does
not hold are named in the test (`NOT_IN_THE_LOCK`); any other row that cannot be
compared fails. Versions in the notes are not read. Status: runs on real code.

## Type checker escapes and tool configuration

`tools/repo_rules/type_escapes.py`, `tests/structure/test_type_escapes.py`.

* Counts, with names resolved through imports (`from typing import Any as
  Loose` counts every `Loose`, string annotations included): comments with
  `type: ignore`; every comment starting `mypy:`; every `noqa` comment;
  references to `typing.cast`; references to `typing.Any`; references to
  `typing.no_type_check` and `no_type_check_decorator`. The import line that
  brings `Any`, `cast` or `no_type_check` in counts too, so a module that only
  re-exports them is seen. Python files outside `vendor/` (the vendored
  contract has none of them either, but it is reviewed in the bench
  repository). Expected today: one `type: ignore[import-untyped]`
  (the pypdfium2 import in `mda/pages.py`, which has no type information), all
  others zero.
* The whole `[tool.mypy]` table, `[tool.django-stubs]`, and the whole
  `[tool.ruff]` table (except the banned-api messages) must equal the
  dictionaries in the test. Overrides, extra exclusions, disabled error codes,
  `per-file-ignores` and `extend-ignore` are therefore visible changes to the
  test.
* The `[tool.pytest.ini_options]` table is pinned the same way.
* No `mypy.ini`, `.mypy.ini`, `setup.cfg`, `ruff.toml`, `.ruff.toml`,
  `pytest.ini`, `.pytest.ini`, `pytest.toml`, `.pytest.toml`, `tox.ini` or
  `.ignore`, and no `pyproject.toml` other than the root one, anywhere outside
  `vendor/` (the tools exclude `vendor/`).
* Every line of `scripts/ci.sh` that is not a comment is pinned, so no exported
  variable or extra command slips in beside the six steps (`CI_SKIP_BROWSER` and
  what it prints are pinned the same way).

## Dependency licenses (T-CON 4)

`scripts/check_licenses.py` (its own CI step) and
`tests/structure/test_licenses.py`.

* Every installed distribution gets a verdict: `forbidden` (AGPL, GPL or SSPL
  with no other choice; LGPL is not GPL), `ok`, or `unknown`.
* `License-Expression` (PEP 639) wins when present and is parsed as SPDX: `OR`
  is forbidden only if every choice is, `AND` if any part is; a forbidden
  license `WITH` an exception is `unknown`.
* Otherwise the `License` field and `License ::` classifiers give signals and
  all of them count. Free text gives every signal it contains: a forbidden word
  outside an LGPL mention, an LGPL mention, restrictive wording, and (one-line
  text only) a permissive word. Forbidden without permissive is `forbidden`;
  permissive alone is `ok`; anything else is `unknown`. The full GPL 2, GPL 3
  and LGPL 3 texts (`tests/fixtures/licenses/`) never come out `ok`.
* Every package version in `uv.lock` must be judged (the key is the normalized
  name and the version, so a name locked at two versions needs both): installed
  here at that version and judged from its metadata, or listed under
  `[[not_installed]]` in
  `scripts/license_allowlist.toml` with its exact version, the SPDX license read
  from its metadata (judged, must be `ok`) and a reason. Today that list holds
  the packages of other platforms and those of the `local` extra. Where such a package is installed, its own
  metadata decides and the entry is not used.
* `forbidden` always fails. `unknown` fails unless `[[allow]]` names the
  distribution, its exact version and a reason. An entry of either list whose
  name and version are not in `uv.lock` fails, so the result is the same on
  every platform.
* First-party code is skipped and listed on the first output line: the project
  and every package `uv.lock` installs from a local path (editable, directory or
  virtual source), today `mda` and `mdcontract`. The contract's own license is
  decided with the bench repository; its dependency (pydantic and what it pulls
  in) is judged like any other.
* The `license` of a `[[not_installed]]` entry is transcribed by a person and
  is not compared with real metadata on the platform where it is missing. The
  `local` extra was checked on macOS with it installed (`docs/local.md`); do that
  again when its versions change.
* Status: runs on the real environment and lock.

## Bundled license texts (T-CON 4)

`tools/repo_rules/bundled_licenses.py`. While `uv.lock` contains `pypdfium2` or
`pypdfium2-raw`, `THIRD_PARTY_LICENSES/pdfium/LICENSE` must be a regular file at
exactly that path (letter case included), at least 200 bytes, mentioning
PDFium. While it contains `pillow`, `THIRD_PARTY_LICENSES/pillow/LICENSE` must
be such a file mentioning Pillow, libjpeg, libpng and zlib (the libraries the
wheels bundle). While it contains `pyyaml`, `THIRD_PARTY_LICENSES/pyyaml/LICENSE`
must be such a file mentioning PyYAML and libyaml (the wheels compile libyaml
into `yaml/_yaml`; added by WI-010b, planted test `tests/test_bundled_pyyaml.py`).
Status: runs on real code since WI-007 (pypdfium2 and Pillow) and WI-010b
(PyYAML); the texts come from the wheels, and libyaml's from its 0.2.5 release
(`THIRD_PARTY_LICENSES/README.md`).

## Settings

`tests/test_settings.py`, `tests/test_sqlite_settings.py`: `MDA_DATA_DIR` must
be absolute; the system check `mda.E001` refuses the published development
secret key unless `MDA_DEBUG=1` (it runs with every management command that
runs checks, `migrate` included; the tests set their own key in
`tests/conftest.py`); the SQLite options (WAL, `BEGIN IMMEDIATE`, a positive
busy timeout, no request-wide transactions).
