# vendor

`vendor/contract/` is a byte copy of the bench repository's `contract/` folder
(the `mdcontract` package, JSON Schemas, `FIELDS.md`, `RULES.md`, examples).
`vendor/contract.lock.json` records the source commit, the contract version and
the sha256 of every file.

Do not edit the copy by hand. Change it only with:

```sh
uv run python tools/sync_contract.py --src <bench repository>/contract --source-commit <commit sha>
```

The source folder must be a clean checkout of that commit (the command checks
`HEAD` and compares every file with the committed bytes). Check the copy with
`uv run python tools/sync_contract.py --check` (also run by
`tests/structure/test_contract_vendor.py`), and copy, lock and source together
with `--check --src <bench repository>/contract` before merging a sync.

The app installs the copy as an editable path dependency (`[tool.uv.sources]`
in `pyproject.toml`). The full procedure is in `docs/CONTRACT_SYNC.md`.
