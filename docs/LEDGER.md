# Approval, hold and the allocation ledger (`mda/ledger.py`, WI-011)

Plan 5.8 and 4 (tables, triggers, transitions), RULES.md 5.7 and 5.8 with K9, K15, K17,
K25, K26, K27, K36, K39. The screen (`docs/WEB.md`) and `mda run-case` call the same two functions.

## The functions

```
approve(doc_id, row_version, digest, reason, actor) -> Approved | AlreadyApproved | Conflict | NotApprovable
hold(doc_id, row_version, reason, actor) -> Held | Conflict
```

Results are frozen dataclasses (`Approved(row_version, snapshot_id)`, `AlreadyApproved()`,
`Conflict(why)`, `NotApprovable(why)`, `Held(row_version, snapshot_id)`), matched with
`assert_never` at the end. `why` says which check refused: `ConflictWhy` `status` (hold
only), `row_version`, `digest` (approve only); `NotApprovableWhy` `status`, `blocked`,
`no_reason`. `outcome_of(result)` gives the contract's `ActionOutcome`.

A malformed call (a value of the wrong type, no such document, an actor that is empty or
not storable text, a reason that is not storable text, a blank hold reason, a call inside
an open transaction or with autocommit off) raises `LedgerInputError` before anything is read or written. It is
not one of 5.8's results.

### `approve`, in this order, in one `BEGIN IMMEDIATE` transaction

1. Read the document. approved: `AlreadyApproved`, before `row_version`, digest and reason
   are looked at (K9). Any status but review: `NotApprovable(status)`.
2. `row_version` differs from the document's: `Conflict(row_version)`.
3. Reconcile again inside this transaction (`mda.review_inputs.reconcile_document`: the
   extraction version, edits, choices, confirmed quantities, the ledger of 5.6's orders and
   `prior` are all read again; its `read_snapshot` sees the open transaction and uses it).
   A digest other than the one sent: `Conflict(digest)`, before the reason and blocked are
   looked at (K36; `tests/test_ledger.py::test_k36_an_old_digest_is_refused_before_*`).
4. blocked: `NotApprovable(blocked)`. needs_review with no reason or a blank one (only
   Unicode White_Space, K36, K50): `NotApprovable(no_reason)`. The reason is looked at only
   here (K36).
5. Write the `DecisionSnapshot` (the result's JSON and its digest). For an inbound document,
   one `Allocation` per `links` entry: `line_id`, `po_line`, `qty_base` (base units, K39).
   An outbound or not_target result allocates nothing (5.6, T-APR 7).
6. Write the `Event` (`approved`, from review to approved, `snapshot` = the snapshot just
   written), the reason as `EventText` when it is not blank, set the status to approved and
   add one to `row_version`.

The write lock is taken by `BEGIN IMMEDIATE` (Django's `atomic` under the configured
`transaction_mode`, `docs/STACK.md`) before step 1 reads anything, so nothing another
connection writes can come between the checks of steps 1 to 4 and the writes of 5 and 6.
`approve` and `hold` refuse to run inside an open transaction, and with autocommit off
even before any SQL opened one (`LedgerInputError`): there `atomic` would only make a
savepoint and the lock could come too late.

### `hold`

A blank reason (or none) is refused before the call does anything (`LedgerInputError`,
K25: the input check of the caller). Then in one `BEGIN IMMEDIATE` transaction:

1. A status other than review, not_target or read_failed: `Conflict(status)` (K25).
2. `row_version` differs: `Conflict(row_version)`. The digest is not looked at.
3. The snapshot is the reconciliation of that moment: the full result under review, the
   minimal blocked result for route not_target, and no result (both columns null) for a
   failed read (K26). No allocation.
4. The `held` event with its snapshot, the reason, status held, `row_version` + 1.

### What a refusal writes

Nothing. `AlreadyApproved`, `Conflict` and `NotApprovable` return before step 5; no
event, snapshot, allocation, status or `row_version` changes. An exception anywhere rolls
the whole transaction back (`tests/test_ledger.py::test_tapr1_*` puts one after every
write, step 5 to 6 included).

## Events and their content

`Event` holds no text (5.14). The reason is an `EventText` row. 5.7's "the event keeps the
`review_reasons` of the approval" is met by `Event.snapshot`: the approval's or hold's
event points to the `DecisionSnapshot` written in the same transaction, whose result holds
`summary.review_reasons`.

## Approved and held documents are read, never reconciled

`reconcile_document` returns `decision_result(document)` for an approved or held document:
the stored result, refused (`DecisionMissing`) when there is no snapshot, or the stored
digest, the result's digest and the digest of the result's content disagree. `run-case`'s
step output, another document's `prior`, the screen and the export (`mda/exports.py`) all read
it (T-APR 13).

`prior_for` takes an approved or held document's route from its snapshot and its
values (partner number, document number, issue date, total) from its inputs, which the
triggers keep as they were at the decision. A document held after a failed read or as
not_target (the `held` event's `from_status`) is in `prior` with its file hash only (K17).
A later document is there only when it is approved and is the same file or the same partner's
(K54, `docs/RECONCILE.md`), so another partner's approval leaves the digest as it is (5.8).

`allocated_sums(po_numbers)` adds `Allocation.qty_base` per order line in Python with
`Fraction` (no SQL sum). `po_line_states` (remaining and over quantity of every order line)
always uses the ledger as it is now (K15).

## The review screen: `review_view(document_id)`

One read transaction: status, `row_version`, newest extraction version and the
reconciliation (the snapshot for a decided document, none for a failed read). `run-case`
opens one right before every approve and hold step and passes its `row_version` and digest
(K27), so a step never meets a stale-screen conflict; a hold on a document whose status
allows none still conflicts (K25). The screen (`mda.screens.review_screen`,
`docs/WEB.md`) gets its `row_version` and digest from the same function.

## Database triggers (`mda/migrations/0003_approve_ledger.py`, `0004_replace_keys.py`)

Plan 4's three groups, plus the replacements and renumberings that would go around them:

| Trigger | Refuses |
|---|---|
| `mda_event_no_update`, `_no_delete`; the same for `mda_allocation`, `mda_decisionsnapshot` | any UPDATE or DELETE of these rows, whoever's |
| `mda_event_no_replace`, `mda_allocation_no_replace`, `mda_decisionsnapshot_no_replace` (0003); `<table>_no_replace_by_key` for the same three (0004) | an INSERT that meets an existing row on any UNIQUE key (`id`; the allocation's `(document, line_id)`; the snapshot's document): `INSERT OR REPLACE` would remove that row without firing a DELETE trigger |
| `mda_document_decided_status_stays` | a status change of an approved or held document |
| `mda_document_decided_not_replaced`, `_not_replaced_by_update` | an INSERT or UPDATE that would replace an approved or held document's row (same id or `seq`) |
| `mda_document_decided_keys_stay` (0004) | an UPDATE that changes an approved or held document's `id` or `seq`; it names no columns (`UPDATE`, not `UPDATE OF id, seq`): SQLite matches `UPDATE OF` against the names in SET, and `SET rowid` (or `_rowid_`, `oid`) changes `id` without naming it |
| `mda_document_decided_not_deleted` | the DELETE of an approved or held document |
| `<table>_frozen_insert`, `_update`, `_delete` for `mda_extraction`, `mda_fieldedit`, `mda_choice`, `mda_confirmedqty`, `mda_allocation` | any row of an approved or held document added, changed (also moved in from another document) or removed, and a REPLACE through the primary key that would remove one |
| `<table>_frozen_no_replace_insert`, `_update` for `mda_extraction`, `mda_fieldedit`, `mda_choice`, `mda_confirmedqty` (0004) | an INSERT or UPDATE that meets a row of an approved or held document on any UNIQUE key (for the extraction also its `job` and `(document, version)`) |

The approval writes its allocations before it changes the status, so the frozen trigger on
`mda_allocation` does not stop it. The functions refuse the same writes first
(`review_writes` and `jobs.reread` for the status, `ledger` for the results), so the
triggers are a second line. The triggers come last: a later migration that rebuilds one of
these tables (SQLite's ALTER TABLE emulation) drops its triggers, and
`tests/test_ledger_triggers.py::test_every_trigger_is_in_the_database` fails then. A new
UNIQUE key on one of these tables needs its trigger in a migration too;
`test_tapr2_no_replace_through_any_unique_key` reads the keys from the schema and fails
until it is there.

A plain INSERT of a second allocation of a line now meets `mda_allocation_no_replace_by_key`
before the unique index; `tests/test_ledger.py::test_tapr8_*` sees both refuse.

## What the database guards, what the code guards, what nothing guards

**The triggers guard** that a decided (approved or held) document's rows and the rows of
the append-only tables are not changed or removed by an ordinary write, from the ORM or
from SQL:

| Write | Test (`tests/test_ledger_triggers.py`) |
|---|---|
| INSERT, UPDATE, DELETE of a decided document's rows; its status changed; rows moved in from another document; UPDATE and DELETE of events, allocations, snapshots | `test_tapr2_the_triggers_refuse`, `test_append_only_rows_change_for_no_document` |
| `INSERT OR REPLACE` and `UPDATE OR REPLACE` through every UNIQUE key of the document, the five frozen and the three append-only tables (read from the schema with `PRAGMA index_list` and `index_info`; `mda_eventtext` is left out by name, it is neither frozen nor append-only) | `test_tapr2_no_replace_through_any_unique_key`, `test_tapr2_a_replace_goes_around_no_trigger` |
| a decided document's `id` or `seq` changed (moved to a free id and back inside one transaction, its rows would meet no decided status in between), through `id` or the rowid's names `rowid`, `_rowid_`, `oid`; no trigger on a guarded table lists the rowid's column in an `UPDATE OF` (the trigger's table is `sqlite_master.tbl_name`; only the column list is read from its SQL, without identifier quotes; no guarded table has a column named like the rowid) | `test_tapr2_a_decided_document_keeps_its_id_and_seq`, `test_no_guarded_trigger_lists_the_rowid_in_update_of` |
| the normal paths stay open: reads, re-reads, writes before a decision, approvals and holds | `test_the_triggers_leave_the_normal_paths_open` |

**The code guards, not the database**, how a document becomes decided: only
`ledger.approve` and `ledger.hold` put a document into approved or held, and they write the
event and the snapshot first. Status is written only in `mda/ledger.py` (`_set_status`) and
`mda/jobs.py` (`_move`, and `upload` for a new document), allocations and snapshots only
in `mda/ledger.py` (`_write_allocation`, `_write_snapshot`). A structure check holds these
places (`tools/repo_rules/write_sites.py`, W1 and W2 in `docs/CHECKS.md`). It judges names
and grammar, so it does not see a row, queryset or model class under another name
(`snapshot.save()`), a name or value built at run time, or a write hidden on purpose. In
the database a queryset update that sets a document under review to approved or held
(`Document.objects.filter(...).update(status="approved")`) goes through: no trigger looks
at a status change into a decided state, and such a document then has no event or snapshot
(`reconcile_document` refuses it, `DecisionMissing`). The functions also refuse a call
that could not take their own write lock: inside an open transaction or with autocommit off
(`LedgerInputError`; `tests/test_ledger.py::test_approve_refuses_to_run_inside_an_open_transaction`,
`test_hold_refuses_to_run_inside_an_open_transaction`,
`test_approve_and_hold_refuse_to_run_inside_a_raw_begin` (a transaction opened with plain
SQL `BEGIN`), `test_approve_and_hold_refuse_to_run_without_autocommit`).

**Nothing guards** (plan 4) against someone who opens the database file and drops a
trigger or turns triggers off with a `PRAGMA`, or who means to hide a change.

## Concurrency tests and the request shape

`tests/test_ledger_process.py` runs T-APR 10 (approval against an edit, approval against a
hold), G3 (the same approval from two processes) and G4 (two old digests on one order line)
on one file database with two separately started processes, `tests/ledger_probe.py`, which
set Django up on that file and call `ledger.approve`, `ledger.hold` and
`review_writes.write_field_edit`. No new `mda` command (the contract has three).

Both probes are released together: each gets its request, prints `armed`, and blocks on a
read of one byte from a pipe both inherited; the test writes two bytes in one call. No sleep
decides the order. A probe's answer is read with a timeout of 60 seconds (a thread reads
its output, another its stderr, which the failure message shows): a probe that hangs fails
the test instead of stopping CI (`test_a_probe_that_gives_no_line_fails_the_test_in_time`,
which measures the time itself). A probe's streams are closed after it has ended and both
threads are joined. Each race runs 8 rounds with
fresh documents, and every round checks only what holds for either winner: one success,
the loser wrote nothing, nothing half written.

A probe request has the fields the review screen's forms post (`docs/WEB.md`; there the
document is in the URL), but for the edit form's `row_version`, which the probe does not send
(it calls the function without the check), and the answer the result kind. `tests/test_web_process.py` runs G3
and G4 with the same fields over HTTP, against two server processes:

| Request | Fields |
|---|---|
| approve | `document`, `row_version`, `digest`, `reason` (text or null) |
| hold | `document`, `row_version`, `reason` |
| edit | `document`, `extraction_version`, `path`, `value` |

Answer: `{"outcome": <ActionOutcome value>, "why": <ConflictWhy or NotApprovableWhy or
null>}`; for an edit `written` or `refused` with the message.

## Not here

The screen and the export (`docs/WEB.md`), the outbound rules (WI-015: an outbound result is
blocked until then, and its approval allocates nothing), releasing a hold, approving part
of a document's lines.
