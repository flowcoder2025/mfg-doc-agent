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
`*.safetensors`); a broken link counts as missing.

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

Only an answer that fails those checks is asked for again. The other ends:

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

An answer that is put back into attempt 2 can quote anything printed on the page. Special
tokens spelled out in it (`<turn|>`) are written with the JSON escape `\u003c`, so a
document cannot end the model's turn.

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
`first_response_ok` (the first answer passed the checks), `calls` (the number of attempts;
one refused before it generated anything, because the image tokens do not match, counts too;
0 when loading used up the limit) and `elapsed_ms` (the job's wall time, from its start to its recorded
end). It is in `doc-<id>.json` of `extract-batch`, and in `run-case` in the process step of
a document the model read; everywhere else it is null. It is null as well when the number
of calls is not known: a fault of this machine cut the read off (`interrupted`: a page file
that cannot be read, a response or a result that cannot be stored), or the raw response of
a failed read could not be stored.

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
`uv sync --locked --extra local`, WI-017A). With it, one package needs a person's reading:

```
Unknown but allowlisted:
  scipy 1.18.1
license check: ok
```

Its wheel ships the GCC runtime libraries (GPL-3.0 with the GCC runtime exception); the
`opencv-python` wheel ships FFmpeg (LGPL-2.1). Both come with `mlx-vlm`; this repository
does not redistribute them. The reasons are in `scripts/license_allowlist.toml`.

## Measurement

The coordinating session fills this in.

## Decision

The coordinating session fills this in.
