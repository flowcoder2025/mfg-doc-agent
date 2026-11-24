# Coding conventions

These rules come from the plan's fixed decisions. Where a rule has an automatic
check, the check is named; see `docs/CHECKS.md` for the exact criteria.

## Closed sets are enums, and every branch is exhaustive

The five rule results, the three summary states, the failure kinds and the
choice kinds are enums. They live in the contract package
(`mdcontract.enums`: `RuleResult`, `SummaryState`, `FailureKind`,
`ChoiceKind`, vendored under `vendor/contract/`); the app imports them and does
not define its own copies. `tests/contract_probe.py` shows the pattern, and
`tests/test_contract.py` shows that mypy fails when a branch is missing.

Every `match` or `if`/`elif` chain over one of these enums ends with
`typing.assert_never` on the remaining value, so adding a member makes mypy
fail at every place that does not handle it:

```python
match result:
    case RuleResult.MATCH:
        ...
    case RuleResult.MISMATCH:
        ...
    case _:
        assert_never(result)
```

## Numbers: integers and `Fraction`, never floats

Quantities, unit prices and amounts are stored as decimal text and computed
only with `int` and `fractions.Fraction`. Do not use `float`, `float()`,
float literals or `Decimal` arithmetic for money or quantities. Rounding happens
once, where a rule says so (for example tax: 10 percent of the supply amount,
fractions of a won dropped).

## Sums are computed in code, not in SQL

Do not use `Sum`, `aggregate` or SQL arithmetic on quantity, price or amount
columns. Read the rows and add them in Python with `int`/`Fraction`. SQLite
would add the text columns as floating point.

## Type checker escapes are counted

mypy runs in strict mode over `mda/`, `tools/`, `scripts/`, `tests/` and
`manage.py`. `Any`, `typing.cast`, `no_type_check`, `# type: ignore` and inline
`# mypy:` configuration are review targets:

* `tests/structure/test_type_escapes.py` counts them, through import aliases
  (today one `type: ignore[import-untyped]` for the pypdfium2 import in
  `mda/pages.py`, which has no type information; the rest zero). Raising a
  number means editing that test in the same change
  and writing the reason next to the number.
* The same test pins the whole `[tool.mypy]` and `[tool.ruff]` tables and
  refuses other configuration files (`mypy.ini`, `setup.cfg`, `ruff.toml`, ...).
  A per-module override or a `per-file-ignores` entry is a visible edit to that
  test, not a quiet setting.
* mypy's `warn_unused_ignores` is on, and ignores must name an error code.
* ruff bans blanket `# type: ignore` (PGH003) and `Any` in function signatures
  (ANN401).

## The reconcile module is a pure function

`mda/reconcile.py` and every repository module it imports take everything as
arguments. They may import only repository modules, a short list of standard
library modules (dates as values, `Fraction`, `Decimal`, enums, dataclasses,
typing, collections, itertools, functools, `re`, `math`, `json` and `hashlib`
for the digest) and pydantic; nothing from Django. No `.today()`, `.now()`,
`open()`, `hash()` or `id()` (`tools/repo_rules/reconcile_purity.py`). Pass the
reference date in as an argument (`as_of`).

## Extractors see page bytes and options only

`Extractor.extract(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome`.
What `tools/repo_rules/extract_surface.py` enforces (R and E1 to E5 in
`docs/CHECKS.md`):

* Every folder under `mda/` that holds Python files has `__init__.py`; no file
  `x.py` sits next to a folder `x/` that holds Python files anywhere in the
  repository; every folder and module file name under `mda/extract/` is an
  identifier. So every `.py`
  file under `mda/extract/` is a module the import walk loads.
* Whatever is reachable as `extract` from the package's modules once they are
  imported (functions, re-exports, methods of any class kept as a module
  attribute, a library's class included, inherited methods, `partial`, objects
  with `__call__`, the class of an object kept as a module attribute) takes
  exactly `(pages, opts)`, and every `def extract` in the package's source has
  those parameter names, also where the import does not reach it. `extract` is
  a function or method, never a class; a method's first parameter is `self`
  or `cls`, and a static method is written with the bare `@staticmethod`. A
  library class with an unrelated `extract` (`zipfile.ZipFile`), or a library
  function named `extract`, is caught when it is imported by name: import the
  module and use `module.Name`.
* `ExtractOptions` is defined in `mda/extract/`, no more than once and at the
  top level of a module, has no base class, is a `dataclass(frozen=True,
  slots=True)` with exactly `doc_type_hint` and `max_long_edge`, and nothing
  inherits from it. Its body holds only a docstring and annotated fields
  (`name: T` or `name: T = value`): no branch, method or `__slots__` written
  by hand. Import it outside `TYPE_CHECKING` where `extract` uses it.
* Names of the parameters of public module-level functions and public
  methods, class fields and `self.<name>` attributes under `mda/extract/`
  (also under `if`, `try` and other compound statements) contain no identity
  words (document, job, case, upload, sequence, primary key, file name,
  database). `doc_type`, `document_type` and the contract's field names such
  as `doc_number` are fine.
* The package does not import the database, Django settings or models, or
  `mda.jobs`, `mda.ledger`, `mda.web`, `mda.cli`.
* Private names of the package are not used outside it.

The check cannot see an identifier under a neutral name or one passed through a
helper object, nor the other shapes listed under "What this check does not see"
in `docs/CHECKS.md`; keep the extractor's inputs to `extract(pages, opts)` and
configuration given once to the constructor, and use `functools.wraps` in a
decorator on `extract`. T-JOB 6 and the WI-007 review check
what actually reaches an extractor.

## Escaping in templates

Text read from documents and file names is shown only through Django's
autoescaping. No `|safe`, `|safeseq`, `{% autoescape off %}`, `mark_safe` or
`SafeString`, no `html_safe` or `__html__`, no `format_html` with a format
string built at run time, no `autoescape=False` (ruff TID251,
`tools/repo_rules/banned_imports.py`, `tools/repo_rules/escaping.py`,
`tools/repo_rules/templates.py`). A `forms/` folder may hold templates, static
files or a Python package, but not YAML or JSON files: those would be form
definitions (`tools/repo_rules/forbidden_files.py`).

## No machine-specific values in the repository

The repository is kept ready for publication. No absolute local paths, host
names, people's names, private network addresses or keys in code, tests,
configuration or documents (`tools/repo_rules/public_safety.py` checks paths,
addresses, key shapes and the em dash). Paths come from arguments or
environment variables (`MDA_DATA_DIR`, an absolute path, see
`mda/settings.py`).

## Text files

UTF-8 without BOM and LF line endings (`.gitattributes`, `.editorconfig`).
Open files with an explicit `encoding="utf-8"`.

## Migrations

Django's `makemigrations` writes `dependencies = []` and `operations = [...]`,
which ruff's RUF012 refuses (mutable class attributes). Write them as tuples,
`dependencies = ()` and `operations = (...)`; Django accepts both and the ruff
table stays pinned.
