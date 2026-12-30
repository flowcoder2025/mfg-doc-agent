# CI

## One script

`scripts/ci.sh` is the only definition of what CI runs:

1. `uv sync --locked` (the lock file must match `pyproject.toml`)
2. `uv run --locked ruff check .`
3. `uv run --locked ruff format --check .`
4. `uv run --locked mypy` (strict, files listed in `pyproject.toml`)
5. `uv run --locked pytest` (unit tests, SQLite settings tests, structure checks, browser
   tests)
6. `uv run --locked python scripts/check_licenses.py`

Every step runs even if an earlier one fails, and the script prints
`CI FAILED: <steps>` and exits 1 at the end, or prints `CI OK`. Any runner calls
this script and nothing else, so the steps cannot drift apart.

### The local extra

CI does not install the `local` extra (docs/local.md): on Linux it has nothing to install,
and on macOS step 1 removes it. `uv sync --locked` makes the environment exactly the
default one, so a machine that runs the local model needs
`uv sync --locked --extra local` again after `scripts/ci.sh`. `uv run --locked` only adds
what is missing and leaves an installed extra in place (both checked with uv 0.10.8).

mypy, the tests and the license check pass with and without the extra. The tests of
`tests/test_runner_mlx.py` that use the real processor are skipped, with the reason, where
the extra or the downloaded snapshot is missing; run them with

```sh
uv sync --locked --extra local
uv run --locked pytest tests/test_runner_mlx.py
```

### The browser tests

The tests marked `browser` (`tests/test_browser.py`, `docs/WEB.md`; the page of the field guide,
`tests/test_field_guide.py`) drive the Chromium of the locked `playwright` version, looked for
in `PLAYWRIGHT_BROWSERS_PATH` (or Playwright's own cache folder). They run by default, and
without that Chromium they fail; they are never skipped. Install it once with
`uv run playwright install chromium`.

`CI_SKIP_BROWSER=1` leaves them out (`-m "not browser"`), and the end of the log then says
`CI_SKIP_BROWSER=1: <n> BROWSER TESTS WERE NOT RUN`. If the count itself fails or finds none
(the marker would have come off) the run fails (`browser-count`). `tests/test_ci_script.py` runs
the script with a pretended `uv` for these cases. The two Linux runners below set it, so
their `CI OK` does not cover the browser tests; run `sh scripts/ci.sh` without it on a
machine with the browser before a merge.

## Runners

* GitHub Actions: `.github/workflows/ci.yml` (ubuntu-24.04, uv 0.10.8) runs
  `sh scripts/ci.sh` with `CI_SKIP_BROWSER=1` on every pull request (its merge
  commit with `main`). It does not run again after the merge; start it by hand
  (`gh workflow run ci.yml`) to test `main`.
* Local Linux container: `scripts/ci_docker.sh` runs the same script, also with
  `CI_SKIP_BROWSER=1`, in a fresh `ubuntu:24.04` container. It installs
  `python3.12`, `git` and uv 0.10.8 with
  apt and the uv installer, then runs `sh scripts/ci.sh`. The source goes in as
  a tar stream on standard input; no host folder is mounted, so the container
  sees exactly the files git would.
  * `scripts/ci_docker.sh` sends the committed tree (`git archive HEAD`).
  * `scripts/ci_docker.sh --worktree` sends the working tree, including
    uncommitted and untracked files git does not ignore
    (`git ls-files -co --exclude-standard`).
  * The first output line names the source: mode, `HEAD` commit and the number
    of uncommitted changes (`git status --porcelain`), so a pasted log shows
    what was tested.
  * `CI_DOCKER_IMAGE` overrides the base image.
  * The container has no `.git`. Checks that list repository files fall back
    to walking the folder (see `docs/CHECKS.md`).
* A developer shell: `sh scripts/ci.sh` from the repository root.

## Running pieces locally

The three `pytest` lines run, in this order, the structure checks only, everything
that needs no Chromium, and the browser tests only.

```sh
uv sync
uv run pytest tests/structure
uv run pytest -m "not browser"
uv run pytest -m browser
uv run mypy
uv run ruff check . && uv run ruff format --check .
uv run python scripts/check_licenses.py
uv run python tools/sync_contract.py --check
```

## The vendored contract

`vendor/contract/` holds the contract copy and `vendor/contract.lock.json` its
hashes; `mdcontract` is installed from there as an editable path dependency.
`tests/structure/test_contract_vendor.py` checks the copy against the lock in
every CI run, without skipping. The copy changes only through
`tools/sync_contract.py`, run by the maintainer from a merged bench
commit, and the PR carries the output of
`tools/sync_contract.py --check --src <bench repository>/contract`. The full
procedure is in `docs/CONTRACT_SYNC.md`.

In the CI container the editable install of `vendor/contract` happens in the
`uv sync --locked` step like any other dependency. The copy's own tests
(`vendor/contract/tests/`) are not collected here (`testpaths`,
`--ignore=vendor`); the bench repository's CI runs them.
