# data

Synthetic data from the bench repository. The master data and the page images are copies;
the case inputs of the demo scenes are made from its cases (below).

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
| `dev/<doc_id>/{clean,scan}/p<n>.png` (17 more documents, 18 pages, 36 page images over two levels) | `df3fdba` (`packs/dev`, WI-014 outbound development pack; the inbound images above are unchanged in it) | each page's sha256 is listed in that commit's `packs/dev/manifest.json` (file sha256 `2b7dab512073a90c0102d5843fbff85e5d6fb65d2173d0d9adcabfd51c6bae6d`) |
| `demo/scene-<n>/case_input.yaml` (five inbound demo scenes, T-E2E 1 to 5) | `f17b54d` (`packs/dev`): five cases turned into case inputs with `mdcontract.case.case_input_from_case`, the scene name as `case_id` | `scene-1` `e95096ccc281c2c98808cb1a7f5b4b019605d21be59c732a3cdff2d8c0b80600`; `scene-2` `236dca5cf70136452fa88395117842843f1756d87c643c6125f8e894018bc4ec`; `scene-3` `9b5571130137128c3ca2a32a267539f7d6030d0c08d0c395420f07a39af22628`; `scene-4` `c8196aed691c8d79b3bf4802c242d40c428168ef05e1d016e0776432456aa3b1`; `scene-5` `3ea4ed4962bfc539a41c83165e75c3d383fa03f2deca2338ae09ca6e4631194b` |
| `demo/scene-6/case_input.yaml` (the outbound demo scene, T-E2E 6) | `df3fdba` (`packs/dev`): made the same way | `310bd4c281a8d50d6de7e58b972ba7f983a52b64ee073b700f1e544a37e0d79c` |

From the development pack come only the page images and the case inputs of
the demo scenes (plan 5.2: the implementation side sees these steps; the
scorecard marks them as demo cases). Every other case, step, layer 2 (the values
visible on a page image) and answer stays in the bench repository; the measurement command hands
the application a case input and these pages at run time.

The maintainer copies the world file and the page images byte for byte from a
merged bench commit. The demo case inputs are made, not copied: each is
`case_input_from_case(case, "<scene>")` of the bench case, written with
`yaml.safe_dump(..., allow_unicode=True, sort_keys=False)` as the bench
measurement command writes case inputs, so the hashes above can be made again.
Nobody edits these files here.

Answer files, case files and form definitions are not allowed here outside the
demo scene folders (`docs/CHECKS.md`).
