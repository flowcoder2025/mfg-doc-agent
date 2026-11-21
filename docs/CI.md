# CI

## One script

`scripts/ci.sh` is the only definition of what CI runs:

1. `uv sync --locked` (the lock file must match `pyproject.toml`)
2. `uv run --locked ruff check .`
3. `uv run --locked ruff format --check .`
4. `uv run --locked mypy` (strict, files listed in `pyproject.toml`)
5. `uv run --locked pytest` (unit tests, SQLite settings tests, structure checks)
6. `uv run --locked python scripts/check_licenses.py`

Every step runs even if an earlier one fails, and the script prints
`CI FAILED: <steps>` and exits 1 at the end, or prints `CI OK`. Any runner calls
this script and nothing else, so the steps cannot drift apart.

## Runners

* GitHub Actions: `.github/workflows/ci.yml` (ubuntu-24.04, uv 0.10.8) runs
  `sh scripts/ci.sh`.
* Local Linux container: `scripts/ci_docker.sh` runs the same script in a fresh
  `ubuntu:24.04` container. It installs `python3.12`, `git` and uv 0.10.8 with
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

```sh
uv sync
uv run pytest tests/structure        # structure checks only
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
`tools/sync_contract.py`, run by the coordinating session from a merged bench
commit, and the PR carries the output of
`tools/sync_contract.py --check --src <bench repository>/contract`. The full
procedure is in `docs/CONTRACT_SYNC.md`.

In the CI container the editable install of `vendor/contract` happens in the
`uv sync --locked` step like any other dependency. The copy's own tests
(`vendor/contract/tests/`) are not collected here (`testpaths`,
`--ignore=vendor`); the bench repository's CI runs them.
