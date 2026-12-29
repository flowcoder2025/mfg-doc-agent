# The local extractor

Plan 5.10 and 5.11 (WI-017A). Code: `mda/extract/local.py` (attempts, the time limit,
the problem list), `mda/extract/runner_mlx.py` (the only module that imports the model's
packages), `mda/extract/prompts/local_<version>_*.md` (its own texts), `mda/config.py`
(the keys), `mda/batch.py` (`read_stats`). It reads page images with a model on this
machine and calls nothing outside it. It costs nothing: no key, no cost ledger.

## Installing

Apple silicon only. The packages are the `local` extra; on any other platform the extra
installs nothing.

```sh
uv sync --locked --extra local
uv run --locked hf download mlx-community/gemma-4-12B-it-4bit \
    --revision 73bcf09092aa277861d5a191b989b666f7f32e8f
```

A plain `uv sync --locked` (also the first step of `scripts/ci.sh`) removes the extra
again; `uv run --locked` leaves it (docs/CI.md).

The weights are looked for in the Hugging Face cache: `HF_HUB_CACHE`, else `HF_HOME/hub`,
else the library's default (`~/.cache/huggingface/hub`), there in
`models--<organisation>--<name>/snapshots/<revision>`. They are loaded from that folder,
never by name. A snapshot folder that holds a Python file, at any depth, is refused:
mlx-vlm loads with `trust_remote_code` on and could run it. So is one that lacks a weight
file named in its `model.safetensors.index.json` (or, without that file, any
`*.safetensors` but one whose name ends in `consolidated.safetensors`, which mlx-vlm does
not load, or starts with a dot); a broken link counts as missing.

## Configuration

Every key is required and no other key is allowed (`ConfigError`). The configuration ID is
the hash of this content (docs/JOBS.md). `docs/local_start.json` is the starting one.

| Key | Value |
|---|---|
| `extractor` | `local` |
| `runner` | `mlx-vlm` |
| `runner_versions` | the versions of exactly `mlx-vlm`, `mlx`, `transformers` and `llguidance` |
| `model_id` | `<organisation>/<name>` |
| `weights_revision` | the weights' commit, 40 lowercase hex digits |
| `quantization` | `{"bits": 4, "group_size": 64, "mode": "affine"}`: the `quantization` of the weights' `config.json` |
| `prompt_version` | `v1`, `v2` ...: the prompt files the external extractor uses too |
| `local_prompt_version` | `v1` ...: `local_<version>_shape.md`, `_second.md` and `_third.md` |
| `max_long_edge` | 1 to 2296: the image size knob (docs/EXTERNAL.md, "Image size") |
| `image_tokens` | the most image tokens for a page: 70, 140, 280, 560 or 1120 |
| `output_format` | `json_schema` (the shape is forced, below) |
| `thinking` | `off` |
| `max_tokens` | the output limit of one attempt, 1 to 128000 |
| `contract_version` | the installed contract's version |

The form of the values is checked when the file is read, on every platform. When the
extractor is made (`mda.config.build_local`) the installed package versions must equal
`runner_versions`, the snapshot folder must exist, and its `quantization` must equal the
key. Otherwise nothing is loaded or written: `extract-batch` and `run-case` exit with 2,
the worker with 1, and the message says what is missing and how to get it. A `run-case`
with every document given (`--oracle`) makes no extractor and needs none of it.

## A read

1. The clock starts. Each page goes through `mda.extract.images.fit_page` with
   `max_long_edge`, as for the external extractor.
2. The first document of a process loads the model.
3. Up to three attempts, all with the page images in the first user turn:

| Attempt | Input |
|---|---|
| 1 | one user turn: the prompt, the fixed sentence of a kind a person chose (when there is one), and the shape text with the JSON Schema |
| 2 | the first turn, the refused answer, and a turn that lists every problem and asks for the whole corrected JSON |
| 3 | the first turn followed by the problems of both earlier answers; the answers themselves are left out |

Generation is greedy (`temperature=0.0`, explicit, because the weights'
`generation_config.json` asks for sampling), so the same input gives the same answer:
the three inputs must differ.

Whether an answer passes is decided by `mda.extract.finish` alone. The problem list for the
model (`answer_problems`) names every problem, where `finish` shows five: one entry per
kind, with places in the model's own JSON (`lines[3].qty`). It holds at most 6,000
characters and then says how many are left out.

Only an answer that fails those checks is asked for again. How a read fails:

| What happened | Outcome |
|---|---|
| three answers refused | `malformed` |
| the answer reached `max_tokens` | `truncated` |
| the time limit passed | `timeout` |
| the runner raised, the model did not load, a page did not open | `provider_error` |

An exception is named by its type in the outcome; its text, which can hold a folder of this
machine, goes to standard error.

## Image tokens

The runner calls the model's processor itself and hands `stream_generate` finished arrays.
Passing `max_soft_tokens` to `stream_generate` does nothing: mlx-vlm 0.8.0 forwards only
the names in the processor's signature (`mlx_vlm/utils.py`, `process_inputs`), drops the
rest without an error, and the processor reads every page at its default of 280.

So the runner checks every input before it generates (`checked_images`). For each image
these must agree, or it raises `ImageTokenMismatch` (a `provider_error`) and generates
nothing: the patches prepared, the run of image tokens in the input, and the grid worked
out here from the image's size and `image_tokens`. A page of 1,624 x 2,296:

| `image_tokens` | Size in the model | Tokens |
|---|---|---|
| 280 | 672 x 912 | 266 |
| 560 | 912 x 1,344 | 532 |
| 1120 | 1,344 x 1,872 | 1,092 |

## The forced shape

A grammar made from the contract's model output schema (llguidance) masks every token that
would leave the shape. **An answer that passes the shape check passes because the grammar
forced it, and says nothing about the model.** What can still fail is the semantic check, an
answer cut off at `max_tokens`, and the time limit.

The grammar makes the model write the keys in the order of `properties`. The contract's
file lists them alphabetically (`evidence_text` first, `status` third), so the extractor
gives the grammar and the prompt the same schema with `properties` in the order of
`required`, which is the contract's own order (`ordered_schema`): `status` comes first.

Special tokens spelled out in the text of any turn (`<turn|>`) are written with the JSON
escape `\u003c`. An answer that is put back into attempt 2 can quote anything printed on the
page; so written, a document cannot end the model's turn.

## The time limit

900 seconds of wall time for a document (`LIMIT_SECONDS`), loading the model and all
attempts included. The clock is read between tokens, and neither loading nor the
processing of the input can be interrupted: a read can run over by the length of one of
these. A complete answer that ends after the limit is a `timeout` too. When loading alone
uses up the limit no attempt is made; the model stays loaded for the next document.

## Raw response and statistics

`raw-<doc_id>.json` lists every attempt (`mda.extract.attempts`) with its outcome and what
the runner gave: `text`, `finish_reason` (`stop`, `length`, `deadline`), `input_tokens`,
`output_tokens`, `seconds`, `peak_memory_bytes`, `images` (the size received, the size in
the model, the tokens), and `load_seconds` on the first attempt of the document that loaded
the model. After an exception it holds `error`, the exception's type. No prompt text, name
or path is in it.

`extract_stats` (contract `ExtractStats`) is filled for this extractor only:
`first_response_ok` (the first answer passed the checks), `calls` (the number of attempts; one
refused before it generated anything, because the image tokens do not match, counts too; 0 when
loading used up the limit) and `elapsed_ms` (the job's wall time, from its start to its
recorded end). It is in `doc-<id>.json` of `extract-batch`, and in `run-case` in the process
step of a document the model read; everywhere else it is null. It is null as well when the
number of calls is not known: a fault of this machine cut the read off (`interrupted`: a page
file that cannot be read, a response or a result that cannot be stored), or the raw response of
a failed read could not be stored, or the extractor could not make one from the attempts (the
read is then a `provider_error`, "could not be kept").

## Offline

Before the first import the runner sets `HF_HUB_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY` and
`HF_HUB_DISABLE_IMPLICIT_TOKEN` to 1 in its process, and refuses to load when the library
did not take the first one. A failed local read never falls back to the external extractor
(T-EXT 3, `tests/test_local_runs.py`).

`scripts/check_local_offline.sh <config> <output folder>` (T-LOCAL 2; macOS, not in CI)
reads one document of `data/dev` in a sandbox that refuses every connection but loopback,
child processes included. Four controls first show that the cut is real. It refuses any
other configuration than a local one, and ends with 0 only when the run folder has the
configuration's ID, an extraction and at least one call in its statistics.

## Licenses

`scripts/check_licenses.py` passes without the extra and with it (run on macOS with
`uv sync --locked --extra local`, WI-017A). With it, the script cannot classify one package, whose license text was read instead:

```
Unknown but allowlisted:
  scipy 1.18.1
license check: ok
```

Its wheel ships the GCC runtime libraries (GPL-3.0 with the GCC runtime exception); the
`opencv-python` wheel ships FFmpeg (LGPL-2.1). Both come with `mlx-vlm`; this repository
does not redistribute them. The reasons are in `scripts/license_allowlist.toml`.

## Measurement

2026-12-25, `docs/local_start.json` (configuration ID `b3f7fb056499...`), this repository at
`1523a38`, on an Apple M4 with 24 GB of memory (macOS 27.0.1) that also runs other services.
The bench's measurement command read the tuning sample of the development pack (12
documents: 8 inbound, 4 purchase orders), one process per level. Every document was read
once. The rules of the decision below were written down before the first scored read.

| | clean | scan |
|---|---|---|
| Run | `20261225T114541Z-uf8l2i` | `20261225T122925Z-ywfllf` |
| Documents read into an extraction | 12 of 12 | 12 of 12 |
| First answer passed the checks | 12 of 12 | 12 of 12 |
| Loading the model | 12.0 s | 12.0 s |
| Time of a document with 2 lines (8 documents) | 110 to 123 s | 109 to 125 s |
| 11, 13, 15 and 18 lines (one document each) | 337, 387, 431, 515 s | 337, 407, 436, 518 s |
| Longest document, loading added | 527 s | 530 s |
| Most output tokens of an answer (limit 12,000) | 5,700 | 5,701 |
| Largest MLX peak memory | 9.98 GB | 9.98 GB |

The time is `elapsed_ms`; in each run it holds the loading for the first document only (the one
with 15 lines). Every page was 1,624 x 2,296 and went into the model as 1,344 x 1,872, 1,092
image tokens: **the runner scales the pages down**, also at the largest `image_tokens`. The
runs started with 713 and 734 MB of swap in use, memory pressure normal and a load average of
2.2 and 2.6. Swap grew by at most 22 MB, pressure reached "warn" and never "critical", and the
load rose to 8.

No answer reached the output limit or the time limit, and re-asking was never needed. So
whether attempts 2 and 3 repair an answer of this model, and what they cost in time and memory,
was not measured here; in the trial of docs/spike.md, without a forced shape and with another
way of re-asking, a re-ask took MLX to 13.0 GB. **A re-ask of the longest document does not fit
into the 900 s**: one answer of 18 lines takes 515 s, two take more than 1,030 s. For it the
first answer is in effect the only one. With 15 lines two answers would come close to the
limit.

**The machine needs free memory.** A first trial on the same day was stopped by its memory
guard before the first token: a system process held 27 GB, 14.0 GB of swap were in use at the
start, and swap grew by 7.2 GB. This is recorded as a lack of resources, not as a failure of the
model. The process was restarted, and everything reported here ran after that.

**Accuracy** (not a condition of the decision; the counts of the bench's scorecard, both levels
together, synthetic documents):

| | Fields | Count |
|---|---|---|
| Printed values read right | 1,232 | 1,144 |
| Wrong value | 1,232 | 80 |
| Missed | 1,232 | 8 |
| Invented in an empty place | 224 | 16 |

No line was missed or invented. Dates, document numbers, item codes, units, quantities, unit
prices, line amounts, remarks, tax and grand totals were right wherever they are printed. Wrong
values: buyer name 24 of 24, supplier name 15 of 24, item name 22 of 146, purchase order number
8 of 16, the two registration numbers 6 of 40 (below), supply amount 2 of 10, delivery place 2
of 16, spec 1 of 146. Missed: spec 8 of 146. Invented: item code 10 of 12 empty places, unit
price 4 of 8, supply amount 2 of 14. The frozen external configuration had a sum of 2 on the
same 24 reads (docs/extract_tuning.md, prompt v2); this one has 104.

Two mistakes are not misread characters but values in the wrong place:

* **Supplier and buyer swapped**, name and registration number, in 3 of the 8 reads of purchase
  orders (`h8wk3` at both levels, `vtq92` at the scan level). All 6 wrong registration numbers come
  from this: the numbers themselves were read right.
* The spec put into the empty item code, on all lines of `h8wk3` and `vtq92` at both levels. These
  are the 8 missed specs and 8 of the 10 invented item codes.

A trial before this one, not scored and made with a throwaway script, read three clean
documents while the image tokens were silently at 280 ("Image tokens" above); two of them were
read again with 1,120. The differences to the printed values went from 8 to 3 of 28 fields and
from 43 to 9 of 156. `image_tokens` had been set to the largest value before that, because the
default scales a page to 672 pixels in width; it was not chosen by these numbers.

**Offline (T-LOCAL 2).** `sh scripts/check_local_offline.sh docs/local_start.json <folder> 2sm8g`
at `1523a38`: the four controls came out as written, and the document (15 lines) was read into
an extraction in 433 s with one call. The answer was the same text as in the clean run above and
in an earlier offline run.

A machine with 48 GB of memory was not measured: it could not be reached on 2026-12-25 nor on
2026-12-26 (tried between 01:53 and 10:20), and plan 5.11 asks for no more tries.

## The comparison on the development pack

2026-12-26, WI-017: the 48 cases of the development pack at both levels, once, with
`docs/local_start.json` as decided above and this repository at `7209495`, on the same machine.
One process per case, so every read loads the model. The counts, the wrong fields and the
commands that score them again are in the bench repository, `docs/dev_local_2026-12-26/`, side by
side with the three runs of the frozen external configuration (`docs/external_v2.json`).
Synthetic documents; one run and three runs are records of what was observed, not statistics.

| | External, three runs | Local, one run |
|---|---|---|
| Printed values read wrong, of 2,854 | 3, 2, 2 | 275 |
| Missed, of 2,854 | 0, 0, 0 | 12 |
| Invented in an empty place, of 570 | 0, 0, 0 | 34 |
| Rule results right, of 1,662 | 1,662 each | 1,263 |
| Document summaries right, of 96 | 96 each | 74 |
| Failed reads | 0, 0, 0 | 0 |

* **Every one of the 27 reads (14 documents) that came out `clean` has a wrong field.** In 19 of
  them it is a field of the exported file (a company name, an item name, the delivery place):
  approved without a correction, the wrong text goes out. All 10 reads of purchase orders (5
  documents) among them have a wrong customer name and a right registration number; the rules do
  not compare names. No read that should not be `clean` came out `clean`.
* The purchase order number lost its `PO-` in all 30 reads of one of the two delivery note layouts
  that print one, and in none of the 30 of the other. The order is then not found: all 30 came out
  `blocked`, 12 of them should have been `clean`, and 366 of the 399 wrong rule results are theirs.
* Supplier and buyer were swapped in 9 of the 32 reads of purchase orders.
* Both configurations read a scaled-down page: 1,344 x 1,872 here, a long edge of 1,624 in the
  external one. The columns do not compare the models alone.
* The answers to the 24 reads of the tuning sample were the same texts as on the day before.

**Re-asking happened for the first time with this extractor**: 98 calls for 96 reads. Both were
`4b8mh`, a document that is not a target. The first answer named the kind `other` and still filled
fields, which the checks refuse; the second passed, after 194 and 221 s, and took MLX to 10.05 GB,
the most of the run. A re-ask of a long document did not occur, so what is said above about 18
lines still holds.

| | Measured |
|---|---|
| Time of a read, loading included | 104 to 575 s; the 76 reads of documents with 2 lines 125 to 214 s, median 135 s |
| Longest | 575 s (18 lines, scan) |
| Loading the model | usually about 12 s; 28 to 85 s in 6 of the 96 reads |
| All 96 reads | 4 h 25 min; with starting the app 4 h 36 min of calls, one at a time (the external configuration: 22 to 24 min of calls, three at a time) |
| Swap | from 0.7 to at most 3.6 GB; pressure reached "warn", never "critical" |

## Decision

**The first candidate works** (plan 5.11), so the second one was not downloaded. The local
configuration of the comparison (WI-017) is `docs/local_start.json`, on the machine above.

| Condition of the plan | Measured as | Result |
|---|---|---|
| Code and weights may be used commercially | the packages: `scripts/check_licenses.py`; the weights: see below | met |
| Runs to the end on one of the machines at hand | the M4 with 24 GB, with memory free (above) | met |
| Runs without a network once downloaded | T-LOCAL 2 with its controls | met |
| At least 6 of the 8 documents of the tuning sample give an answer of the right shape, two re-asks allowed | the 8 inbound documents, at the clean and at the scan level separately; the 4 purchase orders are reported and not counted | 8 of 8 and 8 of 8 (purchase orders 4 of 4 and 4 of 4) |
| A document ends within 15 minutes, loading and re-asks included | `elapsed_ms`, with the loading time added where it is not in it | longest 530 s; no re-ask occurred |

The shape condition is weak evidence for the model, because a grammar forces the shape. What
the numbers show is that every answer was complete, passed the semantic checks and came in time.

**License of the weights.** The original model `google/gemma-4-12B-it` is published under
Apache-2.0. The card of the converted weights (`mlx-community/gemma-4-12B-it-4bit`, revision
`73bcf090...`) names neither a license nor the original. They were traced by content: of the
344 tensors the conversion left unquantized (about 19 MB of 6.77 GB), 80 small ones (about 0.4
MB) were compared, 24 by the maintainer and 60 drawn at random by a reviewer, 4 of
them in both, and all are byte for byte those of the original (revision `43c9d014...`). What
does not match or cannot be compared: the quantized tensors cannot be compared by bytes;
`tokenizer.json`, `tokenizer_config.json`, `chat_template.jinja` and `processor_config.json`
differ from that revision, which is of 2026-10-30, while the conversion is of 2026-06-08; and
which revision was converted is not stated anywhere. The weights are taken as a conversion of
the Apache-2.0 model. This is a reading of the maintainer and not legal advice. The
weights are not in this repository and are not passed on with it.