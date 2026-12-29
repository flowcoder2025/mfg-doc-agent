# Syncing the contract

The contract (`mdcontract`, its JSON Schemas, `FIELDS.md`, `RULES.md` and the
examples) is owned by the bench repository. This repository holds a byte copy in
`vendor/contract/`, pinned by `vendor/contract.lock.json`, and installs it as an
editable path dependency (`[tool.uv.sources]` in `pyproject.toml`), so the copy
is the code the app imports.

## Who and from where

Only the maintainer syncs, and only from a commit that is merged in the
bench repository. Nobody edits files under `vendor/contract/` by hand; a fix to
the contract is made in the bench repository and synced again.

## Steps

1. In the bench repository, check out the merged commit in a clean checkout (no
   edited or untracked files under `contract/`). Note its full commit id.
2. In this repository, on a branch:

   ```sh
   uv run python tools/sync_contract.py --src <bench repository>/contract --source-commit <commit id>
   ```

   The command refuses a source whose `HEAD` is not that commit, or whose files
   differ from the committed ones in any way. It empties `vendor/contract/`,
   copies the files byte for byte and rewrites `vendor/contract.lock.json`.
3. If the contract's version or dependencies changed, run `uv lock` and commit
   `uv.lock` too (the lock records the contract's version and requirements, and
   `uv sync --locked` in CI fails until it matches).
4. Run CI: `sh scripts/ci.sh` and `sh scripts/ci_docker.sh --worktree`. All
   steps must pass. Pay attention to these tests, which look into the contract:
   * `tests/test_contract.py`: the version matches the lock, the enums are the
     planned closed sets, and mypy still sees them.
   * `tests/structure/test_reconcile_purity.py`: the import walk follows into
     `mdcontract`, and a reconcile that imports the contract's enums and shapes
     must stay inside the purity allowlist. If the contract starts using a pure
     pydantic name that is not in `PYDANTIC_NAMES`
     (`tools/repo_rules/reconcile_purity.py`), add it there in the sync PR.
   * the structure checks that scan `vendor/` (banned imports, holdout pack,
     forbidden file names, publishable contents).
5. Run the three-way check and paste its output, with the bench commit id, into
   the PR description:

   ```sh
   uv run python tools/sync_contract.py --check --src <bench repository>/contract
   ```

   It must end with `contract check (copy, lock and source): ok`. App CI cannot
   see the bench repository, so this output is the evidence that copy, lock and
   source agree.

## What a sync changes

The holdout measurement (WI-018) ended on 2026-12-27, so a sync is allowed again.
`tests/test_config_external.py` still pins the copy it was made with (`FROZEN_CONTRACT`,
`FROZEN_CONTRACT_TREE`) and fails at the first sync that changes the contract's files; that
sync removes the test.

| Case | Files that change |
|---|---|
| Same contract content, a different bench commit | `vendor/contract.lock.json` (`source_commit` only) |
| Contract files changed, same version | the changed files under `vendor/contract/`, and in the lock `files` and `tree_sha256` (plus `source_commit`) |
| Version bumped | additionally `contract_version` in the lock, `uv.lock` (after `uv lock`), `contract_version` in `docs/external_start.json`, `docs/external_tuned.json`, `docs/external_v2.json` and `docs/local_start.json`, and with it their configuration IDs: `START_ID`, `TUNED_ID` and `V2_ID` in `tests/test_config_external.py` (the measured IDs stay), `START_ID` in `tests/test_config_local.py`, and in the text of `docs/extract_tuning.md` (the IDs in its measurement tables and in `docs/local.md` stay: they are what the runs recorded) |
| Dependencies of the contract changed | additionally `uv.lock`, and possibly `scripts/license_allowlist.toml` if a new dependency is not installed on every platform |

Importing the package writes `__pycache__/` folders under `vendor/contract/`.
They are git-ignored and skipped by the lock check; they are not part of the copy.

The copy includes the contract's own tests (`vendor/contract/tests/`). They run
in the bench repository's CI; this repository's pytest does not collect them.
