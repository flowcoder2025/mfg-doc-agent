# Replay store and the shared post-processing

The replay extractor (`mda/extract/replay.py`) answers with responses recorded
from a real model call. It is for tests and demonstrations (T-E2E), never a
measured configuration (plan 5.1). WI-008 writes the store from external calls;
this page is the format it writes.

## Key

One function defines the key: `mda.digest.page_list_sha256`, re-exported as
`mda.extract.replay.replay_key`.

```
key = sha256( sha256(page_1) || sha256(page_2) || ... || sha256(page_n) ).hexdigest()
```

`sha256(page_i)` is the raw 32-byte digest of the i-th page image exactly as the
extractor receives it (`pages[i-1]`), and `||` is byte concatenation in page
order. The key is lowercase hex (64 characters).

The key is computed from the bytes the extractor receives, not from the uploaded
file. For a PDF upload these are the rendered PNG pages, so the key differs from
`Document.sha256` (the PDF file's hash). For an upload of images that fit the
page box, the pages are the uploaded bytes and `Document.sha256` (the same
function applied to the uploaded files) equals the key. An image larger than the
box is scaled down, and then the two differ.

## Files

One file per response: `<store>/<key>.json`, UTF-8. The store folder is
`tests/replay/` unless the configuration names another (`replay_dir`,
docs/JOBS.md).

```json
{
  "format_version": 2,
  "key": "<64 hex>",
  "page_sha256": ["<64 hex of page 1>", "<64 hex of page 2>"],
  "outcome": "success",
  "detail": null,
  "model_output_text": "<the JSON text the model returned, verbatim>",
  "raw_response": {"...": "the provider's original response, any JSON value"},
  "usage": {"input_tokens": 12556, "output_tokens": 7466},
  "provider_meta": {
    "provider_host": "<provider address>",
    "model_id": "<model id>",
    "request_id": "<request id or null>"
  }
}
```

| Key | Meaning |
|---|---|
| `format_version` | `2` (format 1 had no `outcome` and `detail`). A file with another value is refused |
| `key` | the key above; must equal the file name and the key of the received pages |
| `page_sha256` | each page's SHA-256 (hex) in page order; must equal the received pages' |
| `outcome` | required. How the provider layer (WI-008) classified the response: `success`, or the failure kind it saw: `refusal`, `truncated`, `timeout`, `malformed`, `provider_error` (for example from the provider's stop reason). Never `interrupted`, which is the worker's own kind |
| `detail` | text for a failure record (free text), or `null` |
| `model_output_text` | the text block the model returned, before any parsing. Not re-serialized. May be empty or partial in a failure record |
| `raw_response` | the provider's response as JSON, opaque. Kept for the record; the extractor passes it on as `json.dumps(raw_response, ensure_ascii=False)` in UTF-8, and the worker writes those bytes to the job's raw response file. `null` gives no raw response: a success record with `null` is not saved (the job fails as `interrupted`) |
| `usage` | token counts as integers, or `null` |
| `provider_meta` | address, model id and request id, or `null` |

No other key is allowed. `mda.extract.replay.make_record(pages, outcome,
model_output_text, raw_response, usage, provider_meta, detail=None)` and
`write_record` build and write a file (WI-008 uses them; the classification is an
argument, made by the provider layer).

## Building records from an external run

`mda/replay_build.py` writes the store from an `extract-batch` run of the
external extractor (the demonstration scenes' documents, plan 5.2):

```sh
source <work folder>/env.sh   # outside a Claude Code session
uv run python -m mda.replay_build <batch folder> <run folder> [--store tests/replay] [--replace]
```

`<batch folder>` is the input given to `mda extract-batch` and `<run folder>` its
`--out`. For each document whose `raw-<doc_id>.json` records a provider call,
the last call (the one whose answer the extractor kept) becomes one record:

* `key` and `page_sha256` from the batch's page bytes, which must have the
  SHA-256 that `run.json` lists for that document (the bytes the extractor
  received; an image scaled for the request does not change them);
* `outcome` the provider layer's classification of that call: for a call it took
  (the raw file says `success`, or `malformed` when the run's shared checks then
  refused the text) with a complete message (its `stop_reason` is set),
  `mda.extract.provider_anthropic.classify` on that message, so a refused text is
  recorded as `success` and replaying runs the checks again; a document whose cost
  could not be recorded is `success` in the raw file and recorded as `success`.
  Every other call keeps the raw file's outcome: a timeout, an HTTP or transport
  error, and a stream that ended without `message_stop` (`provider_error`, even
  after a complete `message_delta`), so none of them is replayed as a success;
* `model_output_text` the text of the message's text blocks, `raw_response` the
  message (or the error body), `usage` its whole token counts;
* `provider_meta`: the host of the run's `base_url`, the model the message names,
  and `request_id` null (the request ID is a response header, not in the body);
* `detail` the run's failure detail when the document failed with the same kind,
  otherwise null.

A document without a recorded call (a cost cap, for example) is listed as skipped.

The key does not see the document kind a person chose before a re-read: the
external extractor sends it as a sentence in `system` (docs/EXTERNAL.md), but the
key is made from the page bytes alone, so the store cannot hold a hinted and an
unhinted answer for the same pages, and a replay answers both alike. The records
are built from `extract-batch` runs, which carry no hint.
An existing record is kept, and the command stops with exit code 1, unless
`--replace` is given. Records are written with `make_record` and `write_record`.
`tests/test_external_process.py` builds records from a fake provider's answers
and checks that replaying them gives the same results.

## What the replay extractor returns

* no file for the key: `Failure(provider_error, "no stored response for key ...")`;
* a file that does not parse, or whose `key` or `page_sha256` does not match the
  received pages: `Failure(provider_error, ...)`;
* a record whose `outcome` is a failure kind: `Failure(<that kind>, detail)`
  with the raw response, usage and provider metadata, before `model_output_text`
  is read (so a truncated answer whose text happens to be valid JSON stays a
  truncated failure);
* otherwise `model_output_text` goes through the shared post-processing below,
  with `page_count = len(pages)`: a `Success` with the checked result, or
  `Failure(malformed, ...)`. Both keep `raw_response`, `usage` and
  `provider_meta`.

## Shared post-processing

`mda/extract/finish.py` turns the model's text into a stored result. The replay, external
and fake extractors (`mda/extract/replay.py`, `external.py`, `fake.py`) all call its
`outcome_from_model_output`:

1. `json.loads` (not JSON: malformed; so are the decoder's limits, a
   `ValueError` such as Python's 4,300-digit integer limit and a
   `RecursionError` from deep nesting);
2. `ModelExtraction.model_validate` (the shape the model returns);
3. `to_stored` (line ids from page and order; a line page below 1: malformed);
4. `semantic_errors(result, page_count)`: any finding is malformed (K23).

`parse_model_output(text, page_count)` returns the `ExtractionResult` or raises
`MalformedOutput(detail)`; `outcome_from_model_output(...)` returns `Success` or
`Failure(malformed, detail, raw_response, usage, provider_meta)`, also when the
checks raise any other exception. The detail lists
at most five problems and counts the rest.

The worker checks a `Success` once more before saving it: the result must be an
`ExtractionResult`, serialise without warnings (`model_dump_json(warnings="error")`),
validate again and pass `semantic_errors` with the document's page count.
Otherwise the job fails as malformed.

## Stored records

`tests/replay/` holds 14 records: the seven distinct page sets of the six demo
scenes (`data/demo/`), clean and scan. The scenes name eight documents: the
second document of the scene that uploads the same file again has the same bytes
as the first, so it has the same key and uses the same record.

| Scenes | Records | Read on | Config ID of `docs/external_v2.json` | Contract | App commit |
|---|---|---|---|---|---|
| 1 to 6 | 14 | 2026-12-25 (KST) | `66cea389…` | 0.3.0 | `47ad7ec` |

This is the frozen configuration (WI-016, `docs/extract_tuning.md`). The 14 were
read once by `mda extract-batch` and built with `python -m mda.replay_build
--replace`; the rule set before the read was to keep whatever that one read gave.
They are not part of the measurement. Replaying the records gives the same
extraction results as those reads.

A record is one answer, not the typical one. All 14 read their pages right, but
the scan of scene 4 was read three more times in the development measurement, and
two of those three answers have one syllable of the supplier's name wrong (read as the
scene's second document, whose bytes, and so whose record, are the first one's). The
rules do not compare trade names, so the scene's judgements would be the same; the
inbound CSV takes the name from the document and would carry the wrong one.
`tests/test_demo_scenes.py` runs all six scenes through `mda run-case`, and
`tests/test_browser.py` through the screens (T-E2E 1 to 6). Until WI-016 the store
held answers of prompt v1 (`docs/external_tuned.json`): scenes 1 to 5 read on
2026-12-03, scene 6 on 2026-12-24.
