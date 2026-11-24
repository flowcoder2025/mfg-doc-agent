# Third-party license texts

License texts for components that this repository ships or that a dependency
bundles as native code. Python dependencies installed from the lock file are
checked separately by `scripts/check_licenses.py` (no AGPL, GPL or SSPL).

| Component | Arrives with | Folder |
|---|---|---|
| PDFium and the libraries built into it (inside `pypdfium2` 5.15.2) | WI-007 (PDF rendering) | `pdfium/` |
| Pillow 13.0.0 and the image libraries its wheels bundle | WI-007 (page images) | `pillow/` |

`tools/repo_rules/bundled_licenses.py` fails while a listed package is in
`uv.lock` and its license file is missing or empty (rules for `pypdfium2` and
`pillow`). Add a row here and a rule
there when a new bundled component arrives.

## Where the texts come from

* `pdfium/`: the `licenses/` folder of the `pypdfium2-5.15.2` wheel's
  `.dist-info`, copied as shipped: `LICENSES/` (pypdfium2's own: Apache-2.0,
  BSD-3-Clause, CC-BY-4.0) and `BUILD_LICENSES/` (PDFium and the libraries built
  into the binary; the subfolders name the builds they apply to). `LICENSE` is a
  copy of `BUILD_LICENSES/pdfium.txt`, the PDFium license, at the path the
  structure check requires. One change: `BUILD_LICENSES/freetype.txt` was Latin-1
  and is stored as UTF-8 (the same characters; the repository's text checks read
  UTF-8).
* `pillow/LICENSE`: the `LICENSE` file of the `pillow-13.0.0` wheel's
  `.dist-info`, unchanged. It holds Pillow's MIT-CMU license followed by the
  licenses of the libraries the wheels bundle.
