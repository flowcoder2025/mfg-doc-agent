# Stack and pinned versions

Exact versions come from `uv.lock`; `pyproject.toml` only bounds them. Change a
version by editing the bound or running `uv lock --upgrade-package <name>`, and
commit the lock file in the same change.

| Component | Bound in `pyproject.toml` | Locked | Notes |
|---|---|---|---|
| Python | `>=3.12,<3.13`, `.python-version` = 3.12 | 3.12 | |
| Django | `>=5.2,<5.3` | 5.2.19 | 5.2 is an LTS series (see below) |
| mypy | via `django-stubs[compatible-mypy]` | 1.19.1 | the type checker, strict mode |
| django-stubs | `>=5.2,<5.3` | 5.2.9 | stubs that match Django 5.2 |
| django-stubs-ext | `>=5.2,<5.3` | 5.2.9 | kept on the same series as the stubs |
| mdcontract | path `vendor/contract`, editable | 0.3.0 | the vendored contract (`docs/CONTRACT_SYNC.md`) |
| pydantic | via mdcontract | 2.14.3 | the contract's models |
| pypdfium2 | `>=5.15,<6` | 5.15.2 | PDF pages to images (bundles PDFium; license texts in `THIRD_PARTY_LICENSES/pdfium/`). No type information: one `type: ignore[import-untyped]` in `mda/pages.py` |
| Pillow | `>=13,<14` | 13.0.0 | reading, checking and scaling page images (bundles image libraries; license text in `THIRD_PARTY_LICENSES/pillow/`) |
| anthropic | `>=2.12,<3` | 2.15.0 | the external extractor's SDK (Apache-2.0). Brings httpx2 and httpcore2 2.17.0, anyio, h11, idna, jiter, sniffio, `opentelemetry-api` (its spans are switched off), `truststore` and `docstring-parser`, all MIT, BSD or Apache-2.0 (`scripts/check_licenses.py`); `httpx2-jsfetch` is locked for Emscripten only and listed under `[[not_installed]]`. The configuration's `sdk_version` must equal the locked version (docs/EXTERNAL.md) |
| mlx-vlm, mlx, transformers, llguidance | `==0.8.0`, `==0.32.4`, `==5.24.0`, `==1.9.1`, extra `local`, macOS on arm64 only | the same | the local extractor's runner (docs/local.md): the model's code, the array library, the tokenizer and the grammar that forces the shape. Pinned exactly: `runner_versions` in the configuration must equal the installed ones. mlx-vlm brings 46 more packages (numpy, scipy, opencv-python, datasets, pyarrow, fastapi and others), all under permissive licenses, MPL-2.0 or LGPL, except the GCC runtime libraries in the scipy wheel (GPL-3.0 with the runtime exception); each is listed in `scripts/license_allowlist.toml` |
| PyYAML | `>=6,<7` | 6.0.3 | reading `world.yaml` and `case_input.yaml` with a subclass of `yaml.SafeLoader` that also refuses repeated keys (`mda.case_files.read_yaml`; plain data only, MIT). The wheels compile libyaml 0.2.5 into `yaml/_yaml` (license texts in `THIRD_PARTY_LICENSES/pyyaml/`). Added by WI-010b: the contract defines these files as YAML and ships no reader. Locked at 6.0.3 (2025-09) rather than the newest release. Type information comes from `types-PyYAML`, which django-stubs already pulls in |
| ruff | unbounded | 0.17.5 | lint and format |
| pytest | unbounded | 9.2.0 | |
| Hypothesis | unbounded | 6.170.27 | property-based tests (T-REC 15), MPL-2.0; pulls in sortedcontainers 2.4.0 (Apache-2.0). Settings live in the tests (derandomized, no example database); its cache is kept in the temporary folder (`tests/conftest.py`) |
| Playwright | `==1.65.2` | 1.65.2 | drives Chromium in the browser tests (`docs/CI.md`), development only, Apache-2.0; brings greenlet 3.5.6 (MIT and PSF-2.0). Pinned exactly: each version works with one Chromium build |
| uv | not a dependency | 0.10.8 | pinned in CI (`scripts/ci_docker.sh`, `.github/workflows/ci.yml`) |
| build backend | `uv_build>=0.10.8,<0.11` | | builds the `mda` package |

## Django LTS

Checked on 2026-11-18 at https://www.djangoproject.com/download/ : the
supported-versions table lists "5.2 LTS", latest release 5.2.19, end of
extended support April 2028. The locked 5.2.19 is that release. The 5.2 bound
keeps upgrades on the LTS series.

## SQLite settings and how they are verified

`mda/settings.py` configures one SQLite file in the data folder with
`OPTIONS = {"init_command": "PRAGMA journal_mode=WAL;", "transaction_mode":
"IMMEDIATE", "timeout": 20}` and `ATOMIC_REQUESTS = False`.
`tests/test_sqlite_settings.py` checks all three on a real file database under
pytest's `tmp_path`. It registers a connection whose settings are a copy of the
configured `default` with only the file name changed. (1) `PRAGMA journal_mode`
returns `wal`, both through Django and through a plain `sqlite3` connection
that sets nothing. With `init_command` removed, the same probe returns
`delete`. (2) The SQL sent when `transaction.atomic()` opens, captured with
`connection.execute_wrapper`, is exactly `BEGIN IMMEDIATE`. Inside an atomic
block where no statement has run yet, a second independent connection with a
zero timeout fails to write with "database is locked". With `transaction_mode`
removed, Django sends a plain `BEGIN` and the same second write succeeds. So
the lock comes from the setting, not from SQLite defaults. (3) A test-only view
served through Django's request handler reports `in_atomic_block` as false for
the configured settings. With `ATOMIC_REQUESTS` switched on for the probe
connection, the same view reports true. All of these pass on Django 5.2.19,
both on macOS and in the Linux CI container.

Note for later work: Django's test runner gives SQLite an in-memory test
database unless `DATABASES["default"]["TEST"]["NAME"]` is set. WAL and
`BEGIN IMMEDIATE` behave differently in memory, so tests about locking or
concurrency must use a file database, as these tests do.
