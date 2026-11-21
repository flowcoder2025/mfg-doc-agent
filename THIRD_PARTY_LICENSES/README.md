# Third-party license texts

License texts for components that this repository ships or that a dependency
bundles as native code. Python dependencies installed from the lock file are
checked separately by `scripts/check_licenses.py` (no AGPL, GPL or SSPL).

| Component | Arrives with | Folder |
|---|---|---|
| PDFium (inside `pypdfium2`) | the work item that adds PDF rendering | `pdfium/` (must contain `LICENSE`) |

`tools/repo_rules/bundled_licenses.py` fails while a listed package is in
`uv.lock` and its license file is missing or empty. Add a row here and a rule
there when a new bundled component arrives.
