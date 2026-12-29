# Uploads, read jobs, the worker and `mda extract-batch`

Plan 5.9 and the transitions of plan 4 that reading makes. Code:
`mda/pages.py` (upload checks, page images), `mda/jobs.py` (uploads, jobs,
re-read, the worker), `mda/management/commands/worker.py`, `mda/batch.py` and
`mda/cli.py` (`extract-batch`), `mda/rawfiles.py`, `mda/config.py`, `mda/cost.py`,
`mda/extract/`. The replay store and the shared post-processing are in
`docs/REPLAY.md`; the external extractor in `docs/EXTERNAL.md`; the local
one in `docs/local.md`; the cost ledger
in `docs/cost.md`.

## Upload

`mda.jobs.upload(files, actor=..., flow=None)` takes `UploadFile(name, data)`
objects.

| Rule | Value |
|---|---|
| What | one PDF, or one or more PNG or JPEG images. A PDF is recognised by `%PDF-` in its first 1,024 bytes; an image by its content (Pillow, PNG and JPEG decoders only), never by its name |
| Page order of images | the names in code point order (`sorted`). Two files with the same name are refused |
| Size | at most 20 MiB (20 x 1,024 x 1,024 bytes) for all files together |
| Pages | 1 to 8 (PDF pages or images) |
| Refused | a PDF with a security handler, whether it needs a password to open (user password) or opens without one (owner password only); a file that does not open or decode completely; an image of more than 64 million pixels; a PDF together with other files |

A refused upload raises `UploadRejected(reason, message)` before anything is
written: no `Document`, `Page`, `Job` or `Event`, and no file.

`Document.sha256`: for a PDF, the SHA-256 of the file. For images, the same
page-list hash as the replay key (`mda.digest.page_list_sha256`) applied to the
uploaded files in page order, also for a single image.

`Document.original_name`: the PDF's name, or the image names in page order joined
with `", "`. `Document.flow` is empty unless the caller gives one (the contract
derives the route from the document kind later). `Document.seq` counts uploads
from 1.

## Page images

The box is 1,624 x 2,296 px, or 2,296 x 1,624 px for a page wider than tall.

* PDF: each page is rendered with pypdfium2 at the largest size with the page's
  aspect ratio that fits the box (one side equals the box), on white, with
  annotations, and stored as PNG with no metadata chunk. The pixel size is
  computed first and passed to PDFium exactly, so no page comes out one pixel
  larger than the box. Every pypdfium2 call in the process runs under one lock.
* Image that fits the box: stored with exactly the uploaded bytes (not decoded
  and saved again). Its EXIF data, if any, stays as uploaded.
* Image larger than the box: scaled down (Lanczos) to fit, and saved in its own
  format (PNG, or JPEG at quality 95). A JPEG is first turned as its EXIF
  orientation says, so the box is chosen for the picture as shown (whether an
  image fits is the same either way, so a fitting JPEG keeps its bytes and its
  EXIF). Only the orientation value is read (`mda.pages.turned`); the EXIF block
  is not written back, so a block Pillow could not write again does not stop the
  upload, and an orientation that cannot be read counts as upright. 16-bit greys become 8-bit by dividing by 256; a bilevel image becomes
  grey and a palette image colour; any other mode is refused.
* MPO (several JPEG pictures in one file, from cameras and phones) is a JPEG:
  kept as uploaded with the extension `.jpg` when it fits, otherwise its first
  picture is scaled and saved as JPEG.

The extractor receives these stored bytes and nothing else. Files are kept under
the data folder at `pages/<random>/p<n>.png|jpg`; `Page.image_path` is relative to
the data folder and `Page.sha256` is the stored file's hash. The worker checks
the hash again before calling the extractor.

## Jobs and statuses

| From | To | By | Event type |
|---|---|---|---|
| (upload) | queued | the uploader | `uploaded` |
| queued | reading | the worker (job queued to running) | `read_started` |
| reading | review or not_target | the worker (job succeeded, new `Extraction` version) | `read_succeeded` |
| reading | read_failed | the worker (job failed with its kind) | `read_failed` |
| read_failed, not_target, review | queued | a person, `mda.jobs.reread` | `reread` |
| review | approved | a person, `mda.ledger.approve` (`docs/LEDGER.md`) | `approved` |
| review, not_target, read_failed | held | a person, `mda.ledger.hold`, reason required | `held` |

Every transition writes an `Event` (no text) and raises `row_version`. A reason
given to `reread`, `approve` or `hold` goes to `EventText`. approved and held are end
states: no transition leaves them (a database trigger refuses it too).

After a successful read the status is not_target when the document kind is
`other`, and review otherwise. The kind is the last `doc_type` choice of the
document when there is one, otherwise the extraction's `doc_type` (K20).

`Job.attempt` counts the document's jobs from 1. `Job.config_id` is set when a
worker starts the job; the extraction gets the same ID. At most one job of a
document is queued or running (a database constraint).

### Re-read

`reread(document_id, actor=..., doc_type=None, reason=None)` is allowed from
read_failed, not_target and review. With `doc_type` (`delivery_note` or
`purchase_order`) it first records a `Choice` of kind `doc_type` on the current
extraction version (0 when the document has none). A not_target document needs
such a choice, given now or earlier. Anything else raises `RereadRefused` and
writes nothing.

Only `doc_type` choices carry over to a new extraction version.
`mda.jobs.current_inputs(document)` returns what applies to the newest version:
its extraction, the `FieldEdit`, `Choice` and `ConfirmedQty` rows of that
version, and `doc_type` choices of any version. The worker passes the last
`doc_type` choice to the extractor as `ExtractOptions.doc_type_hint`.

## The worker

`python manage.py worker --config <file> [--once] [--poll SECONDS]`. As a
management command it runs the system checks, so `MDA_SECRET_KEY` (or
`MDA_DEBUG=1`) must be set. A configuration that does not load, or the external
extractor without its key or cost ledger, or the local one without its packages or weights, ends it before any call with one line
(`CommandError: not started: ...`) and exit code 1.

1. It takes an exclusive `flock` on `<data folder>/worker.lock` without waiting.
   The folder is always the database's data folder (`settings.DATA_DIR`); the
   lock functions take no folder argument.
   If another worker holds it, it ends at once with exit code 1. The operating
   system releases the lock when the process ends, also when it is killed.
2. Holding the lock, it turns every job left running into a failed job of kind
   `interrupted` and its reading document into read_failed (with an event). If a
   raw response file was written for that job, its path is kept on the job.
3. It claims the oldest queued job in one short transaction (job running,
   document reading, event) and commits.
4. It reads the page files and calls `extractor.extract(pages, opts)` outside
   any transaction (it refuses to run inside one). For a billable configuration
   (the external extractor) the cost ledger is checked just before the call and
   charged just after it (`mda.jobs.cost_gate` and `charge`, docs/cost.md): at or
   over the cap, or with a ledger that cannot be read, the extractor is not
   called and the job fails as `provider_error` ("cost cap", "cost ledger"). An exception from the
   extractor becomes a `provider_error` failure, as does a return value that is
   not an outcome or an outcome with a field of the wrong type (a `kind` that is
   not a `FailureKind`, a raw response that is not bytes, usage that is not
   whole numbers by name, metadata that is not `ProviderMeta`;
   `mda.jobs.checked_outcome`). A `Success` with an empty raw response is not
   saved: the job fails as `interrupted`.
5. Success: the result is validated again (shape and semantic checks with the
   document's page count; a problem, or any exception while checking, makes it a
   `malformed` failure). The result must be an `ExtractionResult`, and it is
   serialised with `warnings="error"`, so a value of the wrong type in a result
   built without validation is an error rather than a quiet `null`. The raw response is written to
   `responses/job-<job id>.raw` (temporary file, fsync, atomic replace, then
   fsync of the folder),
   then one transaction writes the `Extraction` (next version), the job's success
   with provider host, model id, request id and usage, the document's status and
   the event.
6. Failure: the raw response, when the provider sent one, is written the same
   way; one transaction writes the job's failure (kind, detail, raw response
   path, provider fields), the document's read_failed and the event. No
   `Extraction` is created. Text from the provider that goes to the database
   (the failure detail, provider host, model id, request id and usage names)
   has every lone surrogate replaced by U+FFFD (`mda.jobs.storable`), so UTF-8
   can hold it; the failure kind and the raw response bytes are kept as they
   are.
7. A transaction that records the end of a job (step 5 or 6) is tried again when
   the database reports a temporary error (`OperationalError`, such as "database
   is locked"): `RECORD_ATTEMPTS` = 5 tries in all, `RECORD_WAIT_SECONDS` = 0.5 s
   apart (`mda/jobs.py`). A failure keeps its kind and raw response path through
   the retries. If the failure still cannot be recorded, the error ends the
   worker and the job stays running until the next worker records it as
   `interrupted`.
8. What cannot be stored, by the outcome of the read; in each case the job fails
   and the document becomes read_failed:
   * A success whose raw response file cannot be written: kind `interrupted`,
     without a raw response path. The result is not saved.
   * A success whose transaction still fails after its retries (or fails for
     another reason): kind `interrupted`; the raw response path is kept.
   * A failure whose raw response file cannot be written: the failure keeps its
     own kind, has no raw response path, and its detail ends with
     `(raw response not stored: ...)`.

`--once` stops when no job is queued; otherwise it polls every `--poll` seconds.
Time limits belong to the extractors, which report a `timeout` failure; the
worker stores the kind it receives.

## Configuration file and ID

One JSON object (`mdcontract.layout.read_config`).

| Key | Value |
|---|---|
| `extractor` | required: `replay`, `fake`, `external` or `local` (the keys of the last two, all required: docs/EXTERNAL.md, docs/local.md) |
| `max_long_edge` | optional positive integer, default 2296; passed on as `ExtractOptions.max_long_edge` |
| `prompt` | optional text, recorded only (`replay` and `fake`) |
| `replay_dir` | `replay` only: the store folder, absolute or relative to the repository root; default `tests/replay` |
| `fake_default` | `fake` only: outcome name, default `success` |
| `fake_outcomes` | `fake` only: object from page-list hash (`replay_key`, exactly 64 lowercase hex digits) to outcome name. Any other key (a file name, a path, a short text) is refused before an extractor is made; `FakeExtractor` refuses it too |

Fake outcome names: `success`, `other`, `malformed`, `semantic`, `timeout`,
`refusal`, `truncated`, `provider_error` (`mda/extract/fake.py`). Any other key,
a key of the other extractor, or a value that is not plain JSON (NaN, Infinity)
is an error: `ConfigError`, exit code 2 for `extract-batch`.

**Configuration ID**: the SHA-256 (lowercase hex) of the object written as
canonical JSON: `json.dumps(content, sort_keys=True, separators=(",", ":"),
ensure_ascii=False, allow_nan=False)` encoded as UTF-8. The same content in
another key order or layout gives the same ID; any changed value gives another.
For the external extractor every item of plan 5.1 ("구성 ID에 드는 것") is a
required key, and the runner and contract versions must equal the installed ones
(docs/EXTERNAL.md), so the ID describes what runs. The same holds for the local
extractor's packages, weights and quantization (docs/local.md).

For a document read by the worker (`manage.py worker`) only the ID is stored, on
the job and the extraction, not the configuration's content; the `run.json` of
`extract-batch` and `run-case` holds the content too.

## `mda extract-batch`

```
mda extract-batch <batch folder> --config <file> --out <folder>
```

* `--out` must be a path that does not exist. Anything already there (a
  folder, empty or not, a file, a symbolic link, a broken link, the current
  folder under any spelling, for example another letter case on a volume that
  does not tell case apart) is refused: the command writes nothing and exits
  with 2. The measurement command always passes a new path.
* How `--out` is read (`mda.cli.output_target`): its last name must be a real
  name (not `.`, `..` or empty, so `--out .` is refused). Slashes at the end are
  dropped first: `new/` names the new folder `new`. Its parent must exist
  and be a folder as the kernel walks the path (`<link to a file>/../x` is
  refused) and is resolved strictly, symbolic links followed before `..` (so
  `<link to a folder>/../x` is `x` next to the link's target). The output path
  is that parent joined with the last name. A configuration that does not parse
  also exits with 2 before anything is written.
* With the replay or fake extractor it needs no secret and no application
  variable. With the external extractor it needs `ANTHROPIC_API_KEY` and
  `MDA_COST_LEDGER` from its environment (plan 12 K51): without the key, with
  `ANTHROPIC_CUSTOM_HEADERS` or `ANTHROPIC_LOG` set, or with a ledger that is not
  set, not absolute, not an existing file, or does not open and read, it calls
  nothing, writes nothing and exits with 2
  (`mda extract-batch: <what is wrong>; nothing called or written`). The local
  extractor needs neither variable; without its packages or weights the command ends
  the same way. It sets up Django itself on a
  new temporary folder (from `TMPDIR`) for the database and the data folder,
  ignoring `MDA_DATA_DIR`, `MDA_DEBUG` and `DJANGO_SETTINGS_MODULE` from its
  environment, with a random secret key for the process; the system checks run
  with the migration. The temporary folder is removed at the end.
* Each document of the batch folder (`<doc_id>/p<n>.png`, read with
  `mdcontract.layout`) is uploaded as images through `mda.jobs.upload`, then the
  worker functions run the queued jobs under the worker lock of the temporary
  folder. A document the upload refuses (not a PNG, more than 8 pages) ends the
  command with exit code 1 before anything is written: the batch folder is the
  bench's input, and there is no failure kind for it.
* `raw-<id>.json` (contract `RawResponses`, `mda/rawfiles.py`) holds, for every
  document, the provider's responses of its newest job: every call in order for
  the external and local extractors (docs/EXTERNAL.md, docs/local.md), one attempt with the job's outcome
  for the fake and replay extractors, none when no raw response was stored. No
  request, header or key. `mdcontract.layout.load_raw_responses` reads them.
* `doc-<id>.json` comes from the stored state: review or not_target gives the
  newest extraction; read_failed gives the newest job's failure kind and detail.
  `extract_stats` is filled for the local extractor only (docs/local.md).
  A bad answer for one document is that document's failure; it does not stop the
  batch. `run.json` holds command `extract_batch`, `config` (the file's
  content) and its `config_id`, `app_commit`, the contract version, no level and
  no case, oracle `none`, and every stored page's SHA-256 in document id and page
  order.
* Publishing: all files are written to a new private (0700) hidden folder in
  the parent of `--out` (`.<name>.mda-<random>`, same file system), which is
  then renamed to `--out`. Just before the rename `--out` is checked again; if
  something appeared there during the run (a file, a folder, another run's
  result), or the rename fails, nothing is published: the command exits with 1
  and leaves what is there as it is. Of two runs with the same `--out`, at most
  one publishes. (A folder that another process creates in the instant between
  that check and the rename could be replaced, when it is empty; the
  measurement command does not share output paths.)
* The published folder keeps the hidden folder's mode, 0700. No mode is
  changed, before or after the rename.
* The hidden folder is removed on every exit that does not publish, an
  interrupt included; it is made writable again first if needed. SIGTERM
  counts as an interrupt: the command turns it into `SystemExit` (exit code
  143), so the hidden folder and the temporary folder are removed and nothing
  is published (`mda.sigterm.exit_on_sigterm`, `tests/test_sigterm.py`). Once a
  removal begins, SIGTERM is ignored (`mda.sigterm.hold_off_sigterm`), so it cannot
  cut the removal short. If it still
  cannot be removed, the error names its path and the reason. Only a process
  killed outright (SIGKILL, power loss) can
  leave a `.<name>.mda-*` folder in the parent of `--out`; it is not part of any
  run and can be removed.
* `app_commit` is `git rev-parse HEAD` of the application's folder, followed by
  `-dirty` when the work tree has uncommitted changes (changed or untracked
  files git does not ignore; `git status --porcelain --untracked-files=normal`,
  so the `status.showUntrackedFiles` setting does not hide them), or `unknown`
  outside git (as in the CI container).
* Exit code 0 means the folder is complete and `mdcontract.layout.load_run_dir`
  reads it; any other code means it is not to be trusted.
