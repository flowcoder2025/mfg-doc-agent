# External extractor cost

Plan section 5.10 keeps a cost record: an estimate per read of the development
pack, and the spend of each work item that calls the external provider. The
ceiling is 150 USD; at 80 % the main session says so, and the code stops calls
at the ceiling.

## Prices

`mda/cost.py`, `PRICES_PER_MILLION`, in USD per million tokens:

| Model | Input | Output | Cache write | Cache read |
|---|---|---|---|---|
| `claude-opus-5-5` | 4 | 20 | 5 | 0.20 |

Source: the `claude-api` skill's model table (cached 2026-11-03, read
2026-12-01): input 4 and output 20 USD per million tokens, cache reads 0.20. The
cache write price is the skill's "about 1.25 times input" for the 5-minute
cache; the extractor sets no cache breakpoint, so these counts stay 0. Input and
output are the same as the plan's estimate (5.10) and the WI-002 figures below.
Thinking tokens are counted as output: the provider's `output_tokens` already
includes them (`output_tokens_details.thinking_tokens` is a part of it, not an
addition), so they are not added a second time. A configuration naming a model
without prices is refused.

## The ledger and the ceiling

The ledger is one JSONL file outside the database (each `extract-batch` run
makes a new database), at the absolute path in `MDA_COST_LEDGER` (plan 12 K51).
It stands in for the `CostLedger` table of plan 4. There is no database table
and no migration for it. The file must exist: the app never creates it (a
mistyped path would otherwise start a new total from 0). Its first line is put
there by a person (below).

One line per JSON object, UTF-8. The only required key is `usd`, the cost as
decimal text (`"0.39"`, never a JSON number). The total is the sum of every
line's `usd`; blank lines are skipped. A line the job layer writes:

```json
{"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "config_id": "<64 hex>", "input_tokens": 7797, "model_id": "claude-opus-5-5", "output_tokens": 2360, "provider_host": "api.anthropic.com", "request_id": "req_...", "source": "mda", "ts": "2026-12-01T05:00:00Z", "usd": "0.078388"}
```

A line a person adds for spend outside the app (the main session puts WI-002's
in as the first line after the merge):

```json
{"ts": "2026-11-22T16:45:00Z", "source": "WI-002 spike (docs/spike.md)", "usd": "0.39"}
```

A line that is not a JSON object with a valid `usd` makes the whole ledger
unreadable, and then nothing is called. Fix or remove that line.

Where it is kept: the read job layer, `mda.jobs._call`, which every reader goes
through: `extract-batch`, `run-case` and the web worker (`manage.py worker`). The
structure check `tools/repo_rules/extract_call_sites.py` keeps every extractor
call in `mda/jobs.py` and every import of the provider SDK in the provider layer
(docs/CHECKS.md).

* `mda.jobs.cost_gate`, just before a billable extractor is called: reads the
  total under a shared `flock`. No ledger variable, a relative path, a file that
  does not exist or does not open, or a line that does not read: the job fails
  as `provider_error` with a detail starting `cost ledger`, and nothing is
  called. The same when an earlier ledger line of this process could not be
  written (below). A total at or over `mda.cost.COST_CAP_USD` (150 USD, a code
  value that only tests change): the job fails as `provider_error` with a detail
  starting `cost cap`, and nothing is called.
* `mda.jobs.charge`, just after the call, whatever its outcome: when the
  extractor reports billed tokens (all its calls, a retried one included), one
  line is appended under an exclusive `flock` as one write and synced, before the
  lines already there are read (so a bad earlier line does not keep this cost off
  the record; the total is then unknown and the next check refuses). Processes
  that share the file neither mix nor lose lines.
* If the line cannot be written, the job fails as `provider_error` ("cost
  ledger: the cost of this call ... could not be recorded") and keeps its raw
  response; the line is printed to standard error as `mda: cost ledger: this line
  could not be written (<why>); add it by hand: <the line>` (it holds no key); and
  every later billable call of this process is refused at the check. When the
  whole line was written and only syncing it to the disk failed, the line may be
  in the ledger already, so the notice says instead `this line may already be in
  the ledger (<why>); look for its ts <ts> and request_id <id> there and add it by
  hand only if it is missing: <the line>`.
* A call interrupted by Ctrl-C (`KeyboardInterrupt` or another
  `BaseException`) still gets its line, with the tokens the provider had reported
  so far (`ExternalExtractor.spent`), before the interruption goes on.
* A call the extractor's deadline cut (`timeout`) after the request had gone out
  (a read timeout, or the watchdog) is charged with its output counted as
  `max_tokens` (16,000 in the starting configuration) and its input as reported,
  because the provider may have produced up to that many tokens before the
  connection closed. Its usage holds `cut_calls`. A timeout while waiting for a
  connection, connecting or writing the request counts no output: the request had
  not gone out in full.
* Over 80 % of the cap (strictly more than 120 USD), the first check or append
  that sees it prints one line to standard error, once per process:
  `mda: cost notice: the external cost ledger total is <total> USD, over 80 % of
  the 150 USD cap`.

Accepted gaps. The check and the call are not one step, so the cap can be passed
by at most one call already in flight in another process, and the retry of the
same job (the extractor makes at most two calls per document; the check is per
job). An interruption (Ctrl-C) that comes after the extractor has returned its
outcome and before the ledger line is appended leaves that call off the ledger: a
window of the time it takes to build and append one line. Before the response
exists (connecting, sending the request, waiting for the headers) and while an
HTTP error body is read, the watchdog does not act; each of those steps is bound
by its HTTP timeout (the call's limit, 180 s), so a server that drips bytes can
make one call and the document's 400 s run over by the length of those steps. A ledger line that another process fails to write is that process's to
print and stop on; this process does not see it. An extractor that raises an
exception reports what it has spent through `spent` (the external extractor)
or nothing (another extractor). A cut call may in fact cost less than its
estimate; whether the provider bills it at all was not verified. A call that
breaks off before the provider's first usage report leaves no line, because its
tokens are not known (a deadline that cuts a request already sent is the case
above: its output is estimated). A process ended by SIGKILL, the measurement
command's timeout included, leaves no line for the call it was making.

## Spend so far

| Work item | What ran | Input tokens | Output tokens | Estimated cost |
|---|---|---|---|---|
| WI-002 | 6 Messages requests on two test documents (`docs/spike.md`) | 36,168 | 12,495 | 0.39 USD |
| WI-008 | Tuning run (a): the 8 tuning documents at both levels (16 reads), prompt v1, `max_long_edge` 2296, medium; plus one test call (0.167 USD) | (ledger) | (ledger) | 1.614 USD |
| WI-008 | Tuning run (b): the same 16 reads with `max_long_edge` 1624 | (ledger) | (ledger) | 1.250 USD |
| WI-008 | Demo reads: the six distinct page sets of the inbound demo scenes, both levels, with the tuned configuration (12 calls; `docs/REPLAY.md`) | (ledger) | (ledger) | 0.54 USD |
| WI-014 | Demo reads: the page set of the outbound demo scene, both levels (2 calls; `docs/REPLAY.md`) | 11,962 | 2,304 | 0.09 USD |
| WI-013 | Inbound interim measurement (64 calls) | (ledger) | (ledger) | 3.45 USD |
| WI-015 | Tuning, prompt v1 on the 4 outbound tuning documents, both levels (8 calls; `docs/extract_tuning.md`) | (ledger) | (ledger) | 0.50 USD |
| WI-015 | Tuning, prompt v2 on the 12 tuning documents, both levels (24 calls) | (ledger) | (ledger) | 1.76 USD |
| WI-016 | Demo reads with the frozen configuration: the seven distinct page sets of the six scenes, both levels (14 calls; `docs/REPLAY.md`) | (ledger) | (ledger) | 0.64 USD |
| WI-016 | Development measurement with the frozen configuration: 48 cases, both levels, three times (288 calls; 5.12 USD each time) | (ledger) | (ledger) | 15.36 USD |
| WI-018 | Measurement of the reserve pack with the frozen configuration: 20 cases, both levels, once (40 calls) | (ledger) | (ledger) | 2.08 USD |
| Total | ledger total on 2026-12-27 (KST), after the WI-018 measurement (486 lines) | | | 27.68 USD |

## Estimate for one read of the inbound development pack (WI-005)

Formula from the WI-002 measurement (`docs/spike.md`, two documents, one run
each): input is 4.76 thousand tokens per page plus 3.0 thousand for the
instructions and the schema; output is 560 plus about 300 tokens per line,
with no thinking tokens at medium effort. Prices: input 4 USD and output 20 USD
per million tokens. This is an estimate, not a measurement.

The inbound development pack at bench commit `f17b54d` has 35 documents, 37
pages (74 page images over the two degradation levels) and 106 lines. The longest document has 18 lines, so its output (about
6 thousand tokens) is well under the 16,000-token output cap.

| Read | Input tokens | Output tokens | Estimated cost |
|---|---|---|---|
| All 35 documents, one degradation level | 281,120 | 51,400 | 2.15 USD |
| All 35 documents, both levels (clean and scan) | 562,240 | 102,800 | 4.30 USD |
| Tuning sample of WI-008 (8 documents, 10 pages, 56 lines), one level | 71,600 | 21,280 | 0.71 USD |

The outbound development pack (WI-014) is not in this table. Measured with the frozen
configuration (WI-016), one repetition of the development measurement cost 5.12 USD:
48 cases of the two flows, 96 calls, one document read per case and level (the earlier
documents of four cases go in as answers and are not read). Measured against
these estimates: a tuning run at the starting image size cost 1.447 USD for 16
reads (estimate 0.71 USD per level, 1.42 USD for both), and 1.250 USD at the
half-area size. The tokens per call are in the ledger lines (`docs/extract_tuning.md`).
