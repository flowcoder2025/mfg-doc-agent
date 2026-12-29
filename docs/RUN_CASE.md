# Master data, review writes, reconciliation from the database and `mda run-case`

Plan 4 ("기준 데이터"), 5.2 (the steps, the two commands, the run output, `--oracle`), 5.6
(the first bullet: `ledger` and `prior`), 5.8 (`row_version`). WI-010b. Code:

| Module | What |
|---|---|
| `mda/models.py`, `mda/migrations/0002_master_data.py` | the master data tables and `MasterVersion` |
| `mda/case_files.py` | reading `world.yaml`, a case input folder and an oracle folder, before any database |
| `mda/master.py` | `load_master`, `master_snapshot`, `master_version` |
| `mda/review_writes.py` | `write_field_edit`, `write_choice`, `write_confirmed_qty`, `qty_from_text` |
| `mda/review_inputs.py` | the inputs of `reconcile` from the database: `reconcile_document`, `ledger_for`, `prior_for`, `po_line_states` |
| `mda/run_case.py` | `run_case` and `GivenResult` (the oracle path) |
| `mda/cli.py` | `mda load-master`, `mda run-case` |

Tests: `tests/test_master.py`, `tests/test_review_writes.py`, `tests/test_review_inputs.py`,
`tests/test_run_case.py` (helpers in `tests/case_builders.py`).

YAML (`world.yaml`, `case_input.yaml`) is read with a subclass of PyYAML's `SafeLoader`
(plain data only; `docs/STACK.md`).
Values the contract's shapes want as text must be quoted in the file, as the contract's
examples are; an unquoted `60` is a number and an unquoted `2026-11-03` a date, and the shape
refuses them. The loader (`mda.case_files.read_yaml`, a subclass of PyYAML's safe loader)
also refuses a key repeated in one mapping, at any depth: plain PyYAML keeps the last one,
so a second `partners:` or `steps:` would silently replace the first. It also refuses
merge keys (`<<`), anchors (`&`) and aliases (`*`): the world and case input files never use
them, and a merge would bring keys in that the repeated-key check does not see.

## Master data

Plan 4: loaded into an empty database only, never changed afterwards, its content hash kept
as `master_version`.

* Tables: `Company`, `Partner`, `Item`, `PackConversion`, `UnitAlias`, `ItemAlias`,
  `PriceList`, `PurchaseOrder`, `PurchaseOrderLine`, `Tolerance`, one per
  `mdcontract.world` shape, with the contract's natural keys as text (a partner by
  `biz_no`, an item by `code`; only order lines point to their order). Numbers are decimal
  text and dates are dates. Unique constraints hold the K29 keys that hold no null
  (`Tolerance` keys may be null; `WorldFile` checks those when the file is read).
* `load_master(world, initial=None)`: one transaction. Refused (`MasterLoadError`, nothing
  written) when the database has any master data row or any document, when
  `mdcontract.case.initial_state_errors` finds fault with the initial state (K30, units,
  price list periods, partners and items that exist, the partners' roles), and when
  `MasterSnapshot` cannot compute with the result (a conversion factor that is not above
  0, a base unit whose factor is not 1, an alias or order line of no item) or the price
  lists of the merged tables break the invariants of RULES.md chapter 4 ("세계가 지키는 불변식": a row's
  unit is its item's base unit or has a conversion; the periods of one partner and item do
  not overlap, both ends included), the world's own rows among themselves included, which
  `initial_state_errors` does not compare. `MasterSnapshot` checks both, so S9 finds at most
  one row; `mda.case_files.master_data_problems` runs it after `initial_state_errors`. It
  writes the world with the initial state's orders and price list rows added
  (`MasterSnapshot.from_world`) and returns the version.
* `master_version` is the SHA-256 of `MasterSnapshot.canonical()`
  (`mda/reconcile_inputs.py`): the same value as `input_hashes.master` of every
  reconciliation over this data. The order of rows means nothing to it.
* `master_snapshot()` reads the tables back into the same `WorldFile` and checks that its
  hash is still `master_version`; a row changed after loading raises `MasterDataError`
  rather than being reconciled with.

### `mda load-master <world.yaml>`

Loads into the configured database (`mda.settings`: `MDA_DATA_DIR`, and `MDA_SECRET_KEY`
or `MDA_DEBUG=1` for the system checks). It creates the data folder if needed, runs
`migrate`, then `load_master(world)`.

| Exit | When |
|---|---|
| 0 | loaded; prints `mda load-master: master_version <sha256>` |
| 1 | the database has master data or documents; `migrate` or its system checks failed |
| 2 | the file is missing, not YAML (a repeated key included), not a `WorldFile`, or master data the rules cannot compute with or whose price lists break the invariants of RULES.md chapter 4 (nothing touched) |

## Writing what a person does (`mda/review_writes.py`)

The screen (WI-012) and `run-case` call the same three functions (plan 5.2). Each is one
transaction (`BEGIN IMMEDIATE`):

1. The document is read inside it and must be in review or not_target. Approved and held
   are final; queued, reading and read_failed have no current read to bind to. A
   not_target document may take a `doc_type` choice (K28: its route follows, its status
   stays).
2. The row is bound to the extraction version the caller saw, given as the required
   keyword `extraction_version` (the version the screen showed; `run-case` passes the
   current one, K27's "a screen opened right before the step"). It must still be the
   document's newest version: after a re-read the document has a new version, and a value
   meant for the old one is refused (`WriteRefused`, nothing written, `row_version` as it
   was) rather than attached to the new one, even where both versions have the same line
   ids (plan 4: rows belong to one extraction version).
3. The value is checked against that version the way `reconcile` will read it, and refused
   before anything is written (`WriteRefused`):
   * `write_field_edit(document_id, path, value, extraction_version=, actor=)`: a path that is not exactly
     `header.<field>` or `line:<line_id>.<field>` (a final newline included) or names a
     field or line the extraction lacks (`normalize`'s own check); a value that cannot be
     stored (a lone surrogate). The value is stored as given; the screen alone passes
     `from_browser=True`, for the line breaks a browser changes (`docs/WEB.md`).
   * `write_choice(document_id, kind, target, value, extraction_version=, actor=)`: a
     target that is not `doc` for `po` and `doc_type`, or not a line id for the other kinds
     (the `Choice` value type), or a line the extraction lacks; a `po_line` value that is
     not of the form `<po number>#<line_no>` (RULES.md 4), checked with the contract's
     pattern compiled as `mdcontract.case.ChooseStep` compiles it (`PO_LINE_PATTERN` with
     `refuse_surrogates`, `fullmatch`).
   * `write_confirmed_qty(document_id, line_id, qty, extraction_version=, actor=)`: a line
     the extraction lacks, a `qty` that is not an `int` of 0 or more (a `bool` is refused;
     K22), and any document whose route is not inbound now: the extraction's kind or a
     valid `doc_type` choice (K20), computed with `route_of` as `reconcile` does. 5.6:
     "수주에는 수량 규칙, 확정 수량, 배분 기록이 없다". A quantity written while the route
     was inbound stays as a row when a later `doc_type` choice makes the route outbound;
     no outbound rule, summary or link uses it, though it still enters
     `input_hashes.confirmed`.
     `qty_from_text(text)` turns the text of a form field or a step's `qty` into that
     integer: ASCII digits only, any length.
   All three also take `row_version=`, the one the caller's screen showed. When it is given
   and the document has another one now, the call raises `WriteConflict` (a `WriteRefused`)
   and writes nothing. The document's status and `extraction_version` are checked first, so
   a screen from before a re-read gets a plain `WriteRefused`. Only the screen passes it (`docs/WEB.md`); `run-case` acts on the
   document as it is (K27) and does not.
4. The row is appended and `Document.row_version` goes up by one (5.8). The function
   returns the new `row_version`.

Not refused, because they are rule outcomes (5.6 lists invalid choices; 5.4 and K43 make a
blank or malformed value "꼴이 맞지 않음"): a choice whose value names no order, item, line or
unit (a `po_line` value of the right form for a line that does not exist included), a
`doc_type` other than delivery_note and purchase_order, an edited value that is blank or does
not normalize. Rows are append only, so the checks in step 3 are exactly the
ones whose failure would leave the document unreconcilable for good.

No `Event` is written for these rows: they carry their actor and time themselves, and the
event types are status transitions (`docs/JOBS.md`).

## Reconciliation from the database (`mda/review_inputs.py`)

`reconcile_document(document_id)` returns `None` for a queued, reading or read_failed
document (K26), and otherwise calls `reconcile` with the inputs below, all read in one read
transaction (`read_snapshot`): in SQLite's WAL mode every read in it sees the database as
of its first read, so the document, its inputs, the ledger's orders and the earlier
documents come from one point in time even while another connection writes. Django opens
its transactions with `BEGIN IMMEDIATE` (the write lock); this one is `BEGIN DEFERRED`,
so a reading screen does not hold up the worker. Whether a transaction is already open is
read from the SQLite connection itself (`in_transaction`), not from Django's bookkeeping:
inside one (an outer `read_snapshot`, an `atomic` block, a connection whose autocommit was
turned off and that has begun), that transaction is the snapshot and is left open; only a
transaction `read_snapshot` started is committed or rolled back by it. WI-011's approve
calls `reconcile_document` inside its own `BEGIN IMMEDIATE` write transaction (5.8 step 3),
so what it recomputes and what it writes come from the same state.

| Argument | From |
|---|---|
| `ctx` | the document's `seq` and `sha256` |
| `doc` | `normalize` of the newest extraction with that version's `FieldEdit` rows in the order written, with the master data's unit aliases |
| `choices`, `confirmed` | `mda.jobs.current_inputs`: that version's `Choice` rows plus `doc_type` choices of any version, and that version's `ConfirmedQty` rows, in the order written |
| `master` | `master_snapshot()` |
| `rules` | `RuleConfig()` |
| `ledger` | `ledger_for` (below) |
| `prior` | `prior_for` (below) |

`ledger_for` covers exactly the purchase orders 5.6 names, chosen from data, never from a
rule's result: every order whose partner's number is the normalized `supplier_biz_no`
(when it is read), the order whose number is the normalized `po_number` (when one exists),
and the order the `po` choice in effect names (the last one, valid or not, when one
exists). Narrowing to these is what keeps a digest unchanged when another partner's
document is approved (5.8). The sums come from `allocated_sums`: `Allocation.qty_base` per
order line, added in Python with `Fraction` (`docs/LEDGER.md`).

`prior_for` takes the documents with a smaller `seq` whose status is review, approved or
held, by seq and status only (K17: read_failed, not_target, queued and reading documents are
not there, whatever their file hash), and the approved documents with a larger `seq` that are
the same file or have the same normalized partner number as this document now (K54,
`docs/RECONCILE.md`). A document under review is
`prior_doc(sha256, route_of(doc, choices), doc)` with its own inputs.

Approved and held documents are never reconciled again (5.6): `reconcile_document` returns
their `DecisionSnapshot` result, and an approved or held document's route in `prior`
comes from that snapshot (K17: one held after a failed read or as not_target has its file
hash only). A decided document without a readable snapshot raises `DecisionMissing`
(`docs/LEDGER.md`).

`po_line_states(master, allocated)`: every purchase order line of the master data, by order
number (code point order) and line number, with `remaining` = max(ordered - initially
received - allocated, 0) and `over_qty` = max(initially received + allocated - ordered, 0),
in base units (K15, K39).

## `mda run-case`

```
mda run-case <case input folder> --level clean|scan --config <file> --out <folder>
             [--oracle <folder>] [--oracle-before-last]
```

The command conventions of the contract (`vendor/contract/README.md`, the head of
`mdcontract/layout.py`) hold: exit 0 means the `--out` folder is complete and
`load_run_dir` reads it; `--out` must not exist; no application environment variable is
needed for the replay and fake extractors or when every document is given with `--oracle`
(the external extractor takes `ANTHROPIC_API_KEY` and `MDA_COST_LEDGER` from the parent's
environment, K51); `app_commit` is `unknown` outside git (`mda.batch.app_commit`, as for
`extract-batch`, with `-dirty` for uncommitted changes).

### Checks before anything runs, and the exit codes

In this order; each refusal writes nothing and makes no database.

| Exit | When |
|---|---|
| 2 | `--oracle-before-last` without `--oracle`; a missing or unknown argument, or a `--level` other than clean and scan (argparse) |
| 2 | `--out` exists, whatever it is, or its parent is not a folder (`mda.cli.output_problem`, as for `extract-batch`) |
| 2 | the case input folder or the `--oracle` folder is not a folder |
| 2 | the configuration does not parse (`mda.config.load_config`) |
| 4 | `case_input.yaml` is missing, not YAML (a key repeated in one mapping included) or not a `CaseInput` |
| 4 | the folder does not hold exactly the steps' documents with pages `p1.png`..`pN.png` (`case_input_layout_errors`); a document is processed twice, or named by a step before its process step |
| 4 | the oracle folder has an entry that is not `<doc_id>.json`, lacks a document the mode reads from it, or holds a file that is not an `ExtractionResult` (only the files the mode reads are opened) |
| 4 | a given result (a document read from the oracle folder) fails the semantic checks for the document's page count (`mdcontract.semantic.semantic_errors`, as the worker applies them), or lacks a line a step for that document names (a choice's line target, an edit path's line, a confirmed quantity's line). A document the configured extractor reads (the last one with `--oracle-before-last`, every one without `--oracle`) is not checked: its lines are the model's, and a write to a line it did not give is refused at run time |
| 1 | the application's own `data/world/world.yaml` does not read (a repeated key included) |
| 4 | the initial state does not fit that world (`master_data_problems`: `initial_state_errors`, then the `MasterSnapshot` checks over the merged tables, the price list invariants among them) |
| 2 | only when a document is to be read by the configured extractor (no `--oracle`, or the last document with `--oracle-before-last`): its environment is missing (`mda.config.require_environment`, the external extractor: no `ANTHROPIC_API_KEY`, `ANTHROPIC_CUSTOM_HEADERS` or `ANTHROPIC_LOG` set, `MDA_COST_LEDGER` not set, not absolute, not an existing file or not readable), or the extractor cannot be made. The message ends `nothing called or written`, as for `extract-batch`; no request is sent and no temporary database is made. With every document given (`--oracle` alone) neither variable is needed: a given read does not go through the cost gate (below) |

After that, the run makes a new temporary folder (from `TMPDIR`) for the database and data
folder, ignoring `MDA_DATA_DIR`, `MDA_DEBUG` and `DJANGO_SETTINGS_MODULE`, exactly as
`extract-batch` does (`docs/JOBS.md`), and removes it at the end. One database per run:
(case, level, configuration, repetition) is one call of the command.

| Exit | When |
|---|---|
| 0 | every step ran and the folder was published; prints `mda run-case: <n> steps` |
| 1 | the run stopped: an upload refused (more than 8 pages, a page that is not an image), the master data not loaded, a step's output that does not fit the contract, or the folder not published (`--out` appeared meanwhile, the folder does not read back). Nothing is published. An unexpected exception also ends with 1, with nothing published |
| 143 | SIGTERM (128 + 15) while the run works. The handler turns it into `SystemExit`, so the temporary folder and a hidden staging folder next to `--out` are removed on the way out and nothing is published. From the moment either removal begins, SIGTERM is ignored (`mda.sigterm.hold_off_sigterm`, one module whether the command runs as `mda` or `python -m mda.cli`), so a removal is not cut short: a second SIGTERM, or a first one that comes while a finished run removes its temporary folder, changes nothing, and that run keeps its exit code 0. `extract-batch` does the same. Left behind only by SIGKILL, a power loss, or a removal that fails (its error names the path) |

### The run

1. `load_master(world, initial_state)` on the empty database.
2. The steps, in order, under the worker lock of the temporary folder:
   * **process**: the document's pages go through `mda.jobs.upload` as `p1.png`... (the
     names carry no document id), then `mda.jobs.run_pending` reads the one queued job.
     The extractor is the configured one, or a `GivenResult` for a document the oracle
     folder gives (below).
   * **choose**, **edit**, **confirm_qty**: `write_choice`, `write_field_edit`,
     `write_confirmed_qty(qty_from_text(qty))`, each with the document's current
     extraction version as the version seen. A write those functions refuse leaves the
     document as it was: the step's output shows that state, one line on standard error
     names the step and the reason, and the run goes on. This happens when the document
     was read by a model and did not give the line a step names, or its read failed, or a
     confirmed quantity is written to a document whose route is not inbound; with
     `--oracle` the given results are checked against the steps before the run. Stopping the run instead would leave the
     whole case without a result for a deterministic consequence of the reading.
   * **approve**, **hold**: `mda.ledger.approve` and `hold` (`docs/LEDGER.md`) with the
     `row_version` and digest of the document's review screen opened right before the
     step (`mda.review_inputs.review_view`, K27), the step's reason, and the actor
     `run-case`. A step therefore meets no stale-screen conflict; a hold on a document
     whose status allows none is still a conflict (K25), and an approve of a document that
     is not under review is not_approvable (or already_approved). The result is the step's
     `outcome`; a refusal writes nothing and the run goes on.
3. After each step, `step-<n>.json` (`StepOutput`): the step, the document's status, its
   newest extraction or its read failure (kind and detail of its newest job), its
   reconciliation (`reconcile_document`: the decision snapshot of an approved or held
   document; none for a failed read, K26, also after a hold; the minimal blocked result
   for a not_target document), `outcome` (the approve or hold result, null for the other
   steps), and `po_lines` for every purchase order line of the world and the initial state
   from the ledger after the step (`po_line_states`, K15). An approved or held document
   shows its newest extraction, or the failure of its newest job when it was held after a
   failed read.
   `extract_stats` is filled in the process step of a document
   the local extractor read (docs/local.md) and is null everywhere else.
4. `run.json` (`RunInfo`): command `run_case`, the configuration's content and its
   `config_id`, `app_commit`, the contract version, `--level`, the case's `case_id`, the
   oracle mode (`none`, `all`, `before_last`) and every stored page's SHA-256 in document
   id and page order.
5. `raw-<doc_id>.json` (`RawResponses`) for every document the configured extractor read
   (every one without `--oracle`, the last one with `--oracle-before-last`), built by
   `mda.rawfiles.raw_responses` from the document's read job, the same function and shape
   as `extract-batch` (`docs/JOBS.md`): the provider's responses, every call in order, no
   request, header or key; one attempt for the replay and fake extractors; no attempt when
   no call was made. A document processed with a given result (`--oracle`) gets no such
   file: its "response" is the bench's layer 2 (the values visible on the page image),
   which is not copied back into the run folder.
6. Every file is built through the contract's shapes in memory, written to a hidden folder
   next to `--out`, read back with `load_run_dir`, and only then renamed to `--out`
   (`mda.batch.publish` with `verify`). A run that stops on the way publishes nothing.

### `--oracle` and `--oracle-before-last`: how a given result is read

`--oracle <folder>`: every document is processed with `<folder>/<doc_id>.json`.
`--oracle-before-last`: only the document of the last process step is read by the
configured extractor; the earlier ones come from the folder (a file for the last document
may be there and is not opened).

How: a given result goes through the same job layer as a model's answer. For that one
document's read, `run-case` makes a `GivenResult`: an object with
`extract(pages, opts)` that holds the `ExtractionResult`, the bytes of its file and the
page-list hash of the document's stored page images. It answers the first call whose pages
have that hash with a `Success` (the file's bytes as the raw response) and every other call
with a `provider_error` failure. `run-case` passes it to `mda.jobs.run_pending` right after
the upload, when that document's job is the only one queued.

Why this way:

* The document's transitions are those of a real read: a `Job` (attempt 1, the
  configuration's `config_id`), `queued -> reading -> review | not_target | read_failed`
  with their events and `row_version`, the raw response file, and an `Extraction` version 1
  written by the worker after the same checks (the shape again with `warnings="error"`, the
  semantic checks against the document's page count). A given result that fails them makes
  a read_failed document, as a model's answer would. `tests/test_given_result.py` reads the
  same pages with the same result through `GivenResult` and through the fake extractor,
  each on a new database, and finds the same document, page, job, extraction (raw
  response file included) and event records, apart from generated ids, times and the
  provider's fields.
* No document id or file name reaches it: it receives the page images and the options like
  every extractor, and is keyed by nothing but the hash of those images. It is made per
  document, not looked up by hash, because two documents of a case may have the same bytes
  ("같은 파일 다시 올림") and their own oracle files.
* It calls no `.extract(` itself and changes nothing in `mda/jobs.py`, `mda/config.py` or
  `mda/extract/`.
* A given read calls no model, so it does not go through the cost gate WI-008 put in the
  job layer (the cap check and the ledger line, `mda.jobs.cost_gate` and `charge`), which
  is decided by the configuration the job layer receives (`AppConfig.billable`).
  `run-case` hands the job layer, for a given read only, a view of the run's configuration
  that is not billable (`mda.run_case.given_read_config`: the same content, `config_id` and
  `max_long_edge`; the replay kind, which is never billed, and no external part). So with
  an external configuration and `--oracle` alone neither `ANTHROPIC_API_KEY` nor
  `MDA_COST_LEDGER` is needed and the ledger is not touched, and with
  `--oracle-before-last` a ledger at the cap stops only the last document's read (a
  `provider_error` "cost cap" failure), not the given ones. A document the configured
  extractor reads gets the configuration itself and goes through the gate as before.

The `Extraction` and `Job` rows of a given read carry the run's `config_id` (the
configuration in `run.json`), although no model was called.

### What the run does not read

The case input folder (`case_input.yaml`: a random `case_id`, `initial_state`, `steps`), its
page images, the oracle files the mode reads, the configuration and the application's own
world file. Nothing else; in particular no name or folder of the bench repository.
