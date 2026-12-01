# data

Synchronized from the bench repository in later work items. Synthetic data only.

| Folder | Content |
|---|---|
| `world/` | master data (`world.yaml`) |
| `dev/` | development page images, one folder per document ID |
| `demo/` | case inputs for the six demo scenes, one folder per scene (at most six) |

## Synchronized copies

| File | Bench commit | sha256 |
|---|---|---|
| `world/world.yaml` | `b3fb35d` (`world/world.yaml`) | `da0644808cdeed0d31650e5e5739cefd18a8d779b47a17c25106ccc5b4054a76` |
| `dev/<doc_id>/{clean,scan}/p<n>.png` (35 documents, 37 pages, 74 page images over two levels) | `f17b54d` (`packs/dev`, WI-005 inbound development pack) | each page's sha256 is listed in that commit's `packs/dev/manifest.json` (file sha256 `d2729863f2b3727df7cf8885d7496704034a573325fb75cbf4de6e66915ebe4c`) |

Only the page images of the development pack are copied. Its cases, steps,
layer 2 and answers stay in the bench repository; the measurement command hands
the application a case input and these pages at run time.

The main session copies these files byte for byte from a merged bench commit;
nobody edits them here.

Answer files, case files and form definitions are not allowed here outside the
demo scene folders (`docs/CHECKS.md`).
