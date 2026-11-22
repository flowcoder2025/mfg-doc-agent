# Connection and local-model spike (WI-002)

A small trial before any extractor code exists (plan work item WI-002). It
answers two questions the plan could not settle from documentation alone:

1. Does the external provider accept the contract's full model-output shape as
   a structured-output schema, and does an oversized page image fail loudly
   instead of being silently downsized?
2. Does the first local candidate model load and run on the hardware at hand,
   and how much memory and time does it take?

No model, prompt or setting was chosen here, and accuracy was not measured.
Each case ran once on two invented, clean test documents, so every number below
is an observation and not a statistic.

## Summary

| Question | Answer |
|---|---|
| Full contract shape as a structured-output schema | Accepted unchanged. The wire shape is the contract shape; no mapping is needed |
| Oversized image with `transformations.oversized_image: "error"` | Rejected with HTTP 400 before inference. Without the mark, token counting returns 200 with the downsized count (the unmarked image was not sent to Messages) |
| Multi-page document in one request | Works: two pages, 23 lines, line pages 1 and 2 |
| Truncation | HTTP 200 with `stop_reason: max_tokens` and a partial JSON text block |
| External cost of this trial | 6 Messages requests, estimated 0.39 USD |
| Local first candidate | Loads and runs on a 24 GB machine. One of two documents passed the shape check (after one re-ask); the two-page document failed three times |
| Local runtime image handling | Every 1624 x 2296 page is downsized to 672 x 912 at the shipped default |
| Converted local weights | Public, pinned by revision; the converted model card carries no license notice |

## How the trial was run

- The test pages, the probe scripts and the raw records (request bodies without
  image data, full response bodies, a spend ledger, local run records) are
  throwaway material. They are kept outside this repository and nothing from
  them is a dependency of the app.
- The two test documents were drawn for this trial with invented names and
  values: a one-page Korean delivery note and a two-page Korean purchase order.
  The same PNG bytes (checked by SHA-256) went to the external provider and to
  the local model.
- The external and local parts were run separately. Each section below is the
  report of one part, checked afterwards against the saved records: the
  contract checks were re-run offline on the saved responses and gave the same
  pass and fail results.
- The API key was read from a file outside the repository and passed to the
  client directly. No key, header or machine name is recorded here.

## What follows from this for later work

- The external extractor can send `schemas/model_output.schema.json` as is.
  How the provider counts union-typed parameters reached through `$ref` is
  unknown, so a change that adds nullable properties or fields needs a fresh
  real call.
- In the two documents here, output was about 560 tokens plus about 300 per
  line (two points, one call each). A fixed output limit and a per-call timeout
  have to be set from the longest document in the development pack, not from
  the one-page case.
- A truncated response is a successful HTTP response. `stop_reason` has to be
  read before the JSON is parsed.
- For the local model, the visual token budget, the re-ask design and the
  license notice of the converted weights are open points for the work item
  that builds the local extractor.

## External provider: structured outputs with the full contract shape

Probe date: 2026-11-22 (UTC). One call per case; these are observations, not statistics. Accuracy was not measured.

| Item | Value |
|---|---|
| Model requested | `claude-opus-5-5` |
| Model in every successful response (`model` field) | `claude-opus-5-5` |
| Model info (`models.retrieve`) | `image_input`, `structured_outputs` supported; thinking type `adaptive` supported, `enabled` / `disabled` / `between_tools` not supported; effort `low` to `max`; `max_input_tokens` 1,000,000; `max_tokens` 128,000 |
| SDK | `anthropic` (Python) 2.12.0 on `httpx2` 2.16.2, Python 3.12 |
| Endpoint | `https://api.anthropic.com`, key passed explicitly, `max_retries=0`, client timeout 180 s |
| Test pages | two invented documents drawn for the probe: a one-page delivery note (6 lines, one quantity box blacked out, no due date or delivery place) and a two-page purchase order (17 + 6 lines, header row repeated on page 2, totals on page 2 only); every page 1624 x 2296 px PNG |

### Request shape

Sent with `messages.stream(...)` and `get_final_message()`. The request body of every Messages call was captured on the wire. Headers were not recorded, and the probe set no beta header. In all six Messages calls the body's top-level keys were exactly `max_tokens, messages, model, output_config, stream, system, thinking`: no `tools` and no `fallbacks`. Every image block carried `transformations.oversized_image: "error"`. `messages.parse(output_format=...)` was not used.

```json
{
  "model": "claude-opus-5-5",
  "max_tokens": 16000,
  "stream": true,
  "system": "<test prompt text>",
  "thinking": {"type": "adaptive"},
  "output_config": {
    "effort": "medium",
    "format": {"type": "json_schema", "schema": "<schemas/model_output.schema.json, unchanged>"}
  },
  "messages": [
    {"role": "user", "content": [
      {"type": "image",
       "source": {"type": "base64", "media_type": "image/png", "data": "<page 1>"},
       "transformations": {"oversized_image": "error"}}
    ]}
  ]
}
```

- The user message held page images only (all pages of a document, in order, in one request). It was accepted; no text line was added.
- In every call that used it, the schema in the captured body was JSON-equal to the contract file, key order included.

### Wire-shape ladder

| Rung | Schema sent | Result | Request ID |
|---|---|---|---|
| R0 | `model_output.schema.json` as is (`title` and `description` included) | **accepted**: HTTP 200, `stop_reason: end_turn` | `req_011ChJJSP1dmb3eUPMZ4sQUv` |
| R1 | no nulls (`value` / `evidence_text` as `string` with `""` for null, field `page` as `integer` with `0` for null) | not called: R0 was accepted. Code kept; its mapping back was checked offline only | - |

No rung was rejected, so there is no 400 text to report.

- **Accepted wire shape: R0, the contract shape itself.** Mapping back is the identity: response JSON, then `ModelExtraction.model_validate`, then `to_stored`, then `semantic_errors(result, page_count)`.
- Union-type count. The documented limit is 16 parameters with union types across all strict schemas. The docs do not say how `$ref` is counted. The schema defines 3 union-typed properties (`value`, `evidence_text`, `page`, each `anyOf [T, null]`) once, in `ModelField`. `ModelField` is referenced 20 times (12 header fields, 8 line fields). Counted per use, that is 60 union-typed parameters, and a per-use reading of the limit would predict a 400. The API accepted the schema. How the provider counts was not determined. One accepted call does not show the mechanism.

### Schema text sent to the provider

The schema goes to the provider unchanged, so every `title` and `description` below reaches the provider (and the model) as written. They come from the pydantic class docstrings and field names in `mdcontract/extraction.py` and `mdcontract/enums.py`.

| JSON pointer | Text |
|---|---|
| `/title` | ModelExtraction |
| `/description` | Extraction result as the model returns it. Lines come in document order. |
| `/properties/lines/title` | Lines |
| `/properties/schema_version/title` | Schema Version |
| `/$defs/DocType/title` | DocType |
| `/$defs/DocType/description` | Document kind as read from the page images. |
| `/$defs/FieldStatus/title` | FieldStatus |
| `/$defs/FieldStatus/description` | State of one extracted value (FIELDS.md). |
| `/$defs/ModelField/title` | ModelField |
| `/$defs/ModelField/description` | One extracted value as the model returns it (no ``bbox``). |
| `/$defs/ModelField/properties/evidence_text/title` | Evidence Text |
| `/$defs/ModelField/properties/page/title` | Page |
| `/$defs/ModelField/properties/value/title` | Value |
| `/$defs/ModelHeader/title` | ModelHeader |
| `/$defs/ModelHeader/description` | Header fields as the model returns them. |
| `/$defs/ModelLine/title` | ModelLine |
| `/$defs/ModelLine/description` | One item line as the model returns it (no ``line_id``). |
| `/$defs/ModelLine/properties/page/title` | Page |

A docstring edit in the contract therefore changes what the provider receives.

### Contract check of the successful responses

`validate.py` runs offline on the saved records. It finds the JSON by block type (not by position), maps it back, and runs the contract's structure and semantic checks.

| Record | Document | Pages | `stop_reason` | Blocks | Structure + semantic checks |
|---|---|---|---|---|---|
| 02 ladder R0 | delivery note | 1 | `end_turn` | `["text"]` | pass |
| 03 repeat | delivery note | 1 | `end_turn` | `["text"]` | pass |
| 04 | purchase order | 2 | `end_turn` | `["text"]` | pass |

Reference only (not a measurement: one clean synthetic document each):

- Every record had 0 items that differ from the drawn values.
- On the delivery note, `due_date` and `delivery_place` came back `absent`, the blacked-out quantity came back `unreadable`, and `po_number` came back `read`.
- On the purchase order, `po_number` came back `absent`.
- Record 03 returned text byte-identical to record 02.

### Multi-page

The two-page purchase order was sent as two images in one request. It returned 23 lines in printed order: 17 with `page: 1` and 6 with `page: 2`. Header fields on page 1 came back with `page: 1` and the totals with `page: 2`. Input was 12,556 tokens, output 7,466 tokens, and the call took 50.7 s. It passed the contract checks.

### Oversized images (`transformations.oversized_image: "error"`)

Token counting (`messages.count_tokens`, not inference):

| Case | Result | Request ID |
|---|---|---|
| text only (`"x"`), baseline | 200, 9 tokens | `req_011ChJJZzNpkkviQi1sf8ubL` |
| marked 1624x2296 | 200, 4,766 tokens | `req_011ChJJa21JNskXCDsUWerRm` |
| unmarked 1624x2296 | 200, 4,766 tokens | `req_011ChJJa3fm7z2UPsaTKKhzT` |
| marked 1625x2296 (59 x 82 = 4,838 visual tokens > 4,784) | 400 `invalid_request_error` (text below) | `req_011ChJJa5KEwy7FzVfQieBCw` |
| unmarked 1625x2296 | 200, 4,766 tokens: the same count as 1624x2296, so the image was silently downsized (documented rule: to 1624x2295, 58 x 82 = 4,756 visual tokens) | `req_011ChJJa9QYzSreH2VaGdv6o` |
| marked 1000x2604 (long edge 2,604 > 2,576) | 400 `invalid_request_error` (text below) | `req_011ChJJaBWnz9Q4PWYqj8bsD` |
| unmarked 1000x2604 | 200, 3,322 tokens (as sent: 36 x 93 = 3,348; after the documented resize to 989x2576: 36 x 92 = 3,312) | `req_011ChJJaDUciotrhB5nubzQa` |
| two marked images, only the second is 1625x2296 | 400; the message points at `messages.0.content.1` | `req_011ChJJaFWepUe3Cirsd2hpe` |
| full request shape, delivery note (system, `thinking`, `output_config` with the R0 schema, marked image) | 200, 7,797 tokens; equal to the Messages `usage.input_tokens` | `req_011ChJJaHTERnjZVcsF1WJvg` |
| full request shape, purchase order (two marked images) | 200, 12,556 tokens; equal to the Messages `usage.input_tokens` | `req_011ChJJaKtawdbmsR6wHKp5B` |

Token counting accepted `transformations`, `output_config` (schema and effort) and `thinking`. Image-only counts are the visual tokens plus about 10.

Messages (counted as an inference call): a marked 1625x2296 image with the control schema returned HTTP 400 `invalid_request_error` after 0.52 s. No stream started and no `usage` came back. Request ID `req_011ChJJansYWr9QY8fbGEELE`.

Error texts, verbatim (`error.message`; the error body is `{"type":"error","error":{"type":"invalid_request_error","message":...},"request_id":...}`):

```text
messages.0.content.0: image dimensions 1625x2296 exceed the maximum image size of a model named on this request and would be downsized to 1624x2295; scale the image to at most 1624x2295 or set the image's oversized_image setting to "downsize"
```

```text
messages.0.content.0: image dimensions 1000x2604 exceed the maximum image size of a model named on this request and would be downsized to 989x2576; scale the image to at most 989x2576 or set the image's oversized_image setting to "downsize"
```

```text
messages.0.content.1: image dimensions 1625x2296 exceed the maximum image size of a model named on this request and would be downsized to 1624x2295; scale the image to at most 1624x2295 or set the image's oversized_image setting to "downsize"
```

The Messages call returned the same text as the first one.

### Truncation

Delivery note with the R0 schema and `max_tokens: 300`:

- `stop_reason: max_tokens`, `output_tokens: 300`, HTTP 200.
- `content` was one `text` block of 630 characters, cut between a key and its value: `...,"po_number":{"evidence_text":"PO-2611-0082","page":1,"status":`.
- There was no thinking block. `json.loads` fails at character 630.

A truncated response therefore arrives as a successful HTTP response with a partial JSON text. It has to be caught by `stop_reason` (or by the parse failing), not by the HTTP status. Request ID `req_011ChJJaphw7FnBRGqSmTYtn`.

### Thinking

All five successful Messages calls returned only a `text` block, with `usage.output_tokens_details.thinking_tokens = 0`. These were `thinking: adaptive` at `effort: medium` on clean pages. So on these calls the output tokens were all JSON.

### Calls, time, tokens, estimated cost

The cost estimate uses input at 4 USD per million tokens and output at 20 USD per million tokens. Times are wall-clock from the client: "headers" is time to response headers, "total" is time until the final message was assembled (within 1 ms of the last stream event); for the rejected call 6 it is time until the error was returned.

| # | Test | Request ID | HTTP | Headers (s) | Total (s) | Input tokens | Output tokens | Est. USD |
|---|---|---|---|---|---|---|---|---|
| 1 | control (one boolean, one text line) | `req_011ChJJRQbMAGwPgAxcbMgDs` | 200 | 1.67 | 2.22 | 221 | 9 | 0.0011 |
| 2 | R0, delivery note, first Messages use of the schema by this probe | `req_011ChJJSP1dmb3eUPMZ4sQUv` | 200 | 5.74 | 20.69 | 7,797 | 2,360 | 0.0784 |
| 3 | R0, delivery note, repeat | `req_011ChJJUeLgCMVmpVCvNxFHq` | 200 | 2.29 | 17.24 | 7,797 | 2,360 | 0.0784 |
| 4 | R0, purchase order, two pages | `req_011ChJJVugwChkKz8nHGZgPj` | 200 | 3.87 | 50.71 | 12,556 | 7,466 | 0.1995 |
| 6 | oversized image, Messages | `req_011ChJJansYWr9QY8fbGEELE` | 400 | - | 0.52 | - | - | 0 |
| 7 | truncation, `max_tokens` 300 | `req_011ChJJaphw7FnBRGqSmTYtn` | 200 | 1.91 | 3.91 | 7,797 | 300 | 0.0372 |
| | **Total: 6 Messages requests** (5 inferences, 1 rejected before inference) | | | | | **36,168** | **12,495** | **0.39** |

Calls not shown in the table, none of them inference:

- `models.retrieve` twice. The first call (`req_011ChJJQSnHY3Dyidxj1qxQy`) has a ledger row but no record file, because a local serialization bug lost the record, so the call was repeated (`req_011ChJJRP64ojDjcZ8isRvHF`, recorded).
- 11 `count_tokens` calls: 1 preflight and 10 in test 5.

Grammar compilation: on this probe's first Messages call with the schema, the response headers arrived after 5.74 s. On the repeat with the same schema they arrived after 2.29 s, and after 3.87 s on the two-page call with the same schema. That fits the documented grammar cache. Three things limit this reading:

- It is one sample each, so it cannot be separated from network and queue variance.
- The provider's cache state before the probe is unknown.
- A `count_tokens` preflight with the same request shape and schema ran just before call 2. Per the docs, counting does not compile.

### Plan assumptions against what was observed

| Plan assumption | Observed |
|---|---|
| About 8k input tokens per document | 1 page: 7,797. 2 pages: 12,556. That is about 4.76k per page (a 1624 x 2296 page is 4,756 visual tokens) plus about 3.0k fixed for the system prompt, schema and request. |
| 3k to 6k output tokens per document | 6 lines: 2,360. 23 lines: 7,466, above the range. Roughly 560 plus about 300 per line, with no thinking tokens. |
| Cost | 0.078 USD for the 1-page document, 0.20 USD for the 2-page document |

### Differences from the documentation

Nothing observed contradicted a stated rule. Error texts, positions (`messages.0.content.N`), resize targets, the effect of `transformations` on token counting, and `max_tokens` truncation all matched the documentation. The one point where the docs leave a question open is how union-type parameters reached through `$ref` count toward the limit of 16. Read per use, the limit would predict a 400 for this schema (60). The schema was accepted.

### Not verified

| Item | Why |
|---|---|
| Refusal (`stop_reason: refusal`) and its content shape | Not provoked, by design |
| R1 and later rungs against the API | R0 was accepted, so they were not called. R1's mapping back was checked only offline, as a round trip on the drawn values |
| Responses with a thinking block before the JSON | None occurred. `validate.py` handles one, but that path ran only in its offline self-test |
| Whether more than 16 union-typed properties per definition would be rejected | Not tested |
| Compilation time as such, and the 180 s compilation timeout | Not measured directly; only time to headers was recorded, one sample each |
| Billing of the rejected 400 request | The response carried no `usage`; not checked against the provider's billing |
| Reading quality on silently downsized images | Only counted with `count_tokens`, not read |
| Limits for many-image requests (more than 20 images) and the 8,000 px hard limit | Not tested |
| Run-to-run variance of time, tokens and output | One call per case. Records 02 and 03 matched, a single observation |
| Accuracy | Out of scope: one clean synthetic document of each kind |

## Local model: first candidate, small trial

Date: 2026-11-22 (UTC).

**Result: one of two documents passed the shape check.**

- **doc1** (one page) passed after one re-ask, in 408 s.
- **doc2** (two pages, both in one request) failed the shape check on all three attempts. The run ended at 893 s, under the 900 s limit (model load excluded; with the 9.7 s load it is 902 s).
- Generation ran at about 13 tokens/s.
- MLX peak memory was 11.0 GB for doc1 and 13.0 GB for doc2, both reached on re-asks.
- The runtime shrinks every 1624 x 2296 page to 672 x 912 before the model sees it.
- A first run had been stopped by a memory guard. It was repeated under a guard set by the project (see "Run history").

### Model

| Item | Value |
|---|---|
| Repository | `mlx-community/gemma-4-12B-it-4bit` (first candidate in plan 5.11) |
| Pinned revision | `73bcf09092aa277861d5a191b989b666f7f32e8f` (last modified 2026-06-08) |
| Access | public, not gated. Checked through the Hub's public API without a token |
| Files | 11 files, 6,773,372,848 bytes in total. The two weight shards are 5,351,756,584 and 1,389,282,927 bytes |
| Quantization | `config.json`: `{"bits": 4, "group_size": 64, "mode": "affine"}`. Hub tag `4-bit`. The card text does not describe it. `config.json` gives `dtype: bfloat16` |
| Architecture | `Gemma4UnifiedForConditionalGeneration` (`model_type` `gemma4_unified`) |

### License notices

- **Converted model card:** no license. Its README is front matter only (`language`, `pipeline_tag`, `tags: [mlx]`, `library_name`). There is no `license` field, no `license:` tag and no `base_model`. Source: https://huggingface.co/mlx-community/gemma-4-12B-it-4bit
- **Original model card:** `google/gemma-4-12B-it`, checked at revision `43c9d014b231474fa7212dbb48a762566c2b255d`.
  - It declares `license: apache-2.0`, with `license_link: https://ai.google.dev/gemma/docs/gemma_4_license`.
  - It carries the tag `license:apache-2.0` and says "License: Apache 2.0" in its text.
  - Source: https://huggingface.co/google/gemma-4-12B-it
- The converted card does not name its original model. The link above is inferred from the name and the matching architecture only. Which original revision was converted is unknown.

### Runtime and machine

- MLX-VLM 0.8.0 (MIT, per its package metadata), MLX 0.32.4 (mlx-metal 0.32.4), transformers 5.24.0, huggingface-hub 2.4.0, Python 3.12.13.
- These were installed in a separate throwaway environment. They were not added to the app's dependencies.
- Machine: Apple M4, 24 GB unified memory, macOS 27.0.1. Other services were running on it throughout.

### Download

- `snapshot_download` with the pinned revision, no token, implicit token and telemetry disabled.
- It took 144.0 s and fetched 6,773,372,848 bytes. File sizes matched the API listing.
- Weights and Hub cache went to the external data disk only.

### Run history

1. **Run 1, stopped for lack of resources.** One process per document.
   - The guard had been written into the run before it started: stop at critical memory pressure, or when swap used grows more than 2,048 MB over the pre-load value.
   - The model loaded in 9.92 s.
   - During load, swap used rose from 2,805 MB to 5,607 MB. The OS grew swap from 4,096 to 6,144 MB. Pressure reached warn (2) but never critical.
   - The guard stopped doc1 after prefill and one generated token. doc2 was not started.
   - This was a resource stop, not a model failure.
2. **Run 2, the results below.** The project reviewed run 1 and judged the swap growth to be other processes' pages being pushed out, at warn pressure, and acceptable. It replaced the guard with:
   - stop if pressure is critical (4) on two consecutive samples 2 s apart
   - stop if swap used exceeds its value at the start of the run plus 6,144 MB
   - stop if the internal data volume has less than 15 GB free
   - otherwise continue

   Run 2 loaded the model once and ran doc1, then doc2, in one process. The guard did not fire.

   What stayed the same between the runs: the prompt text, decoding settings, JSON extraction and validation. What changed: the process layout (one process for both documents) and the guard.

### Setup (run 2)

- `HF_HUB_OFFLINE=1`. The model was loaded from the local snapshot directory of the pinned revision.
- Decoding was greedy (temperature 0; in MLX-VLM a temperature of 0 selects argmax). The maximum was 16,384 new tokens.
- No system prompt. Thinking was not enabled: the rendered prompt ends with the template's empty thought block.
- No constrained decoding.
- Prompt: the spike instruction text, the contract's `model_output.schema.json`, and "Return exactly one JSON object and nothing else". All page images come first in the user turn, then the text.
- **Shape check:** strip a code fence (and, if present, a thought wrapper or end-of-turn marker), then `json.loads` with no other repair. Then `ModelExtraction.model_validate`, then `to_stored`. Then `semantic_errors(result, page_count)` must return an empty list.
- **Re-ask:** up to two re-asks, each a fresh single-turn request.
  - A re-ask carries the images, the original text, the previous output and the validation error text.
  - The error text was capped at 6,000 characters. For both documents the full text was longer (10,283 and 39,358 characters), so the model saw only its first part.
- The limit is 900 s per document, re-asks included. The clock starts at the document's first request, and model load is excluded.

### Measurements (run 2)

**Load**

| Measure | Value |
|---|---|
| Load time | 9.67 s (run 1: 9.92 s). The OS file cache state was not controlled |
| MLX active memory after load | 6.74 GB (6,743,352,680 bytes) |

**Per document**

| | doc1 (delivery note, 1 page) | doc2 (purchase order, 2 pages, one request) |
|---|---|---|
| Shape pass | **yes**, on attempt 2 | **no**, all 3 attempts failed |
| Re-asks | 1 | 2 |
| Time, all attempts (model load excluded) | 408.3 s | 892.8 s (within 900 s; 902.5 s with the load) |
| Input tokens, first attempt | 2,616 (266 image) | 2,884 (532 image, 266 per page) |
| Attempt 1 | 120.6 s. Time to first token 20.5 s. 1,354 tokens generated at 13.5 tokens/s. Shape failure | 256.7 s. Time to first token 22.4 s. 3,163 tokens at 13.5 tokens/s. Shape failure |
| Attempt 2 | 287.1 s. 5,908 input tokens, time to first token 51.1 s. 3,130 tokens at 13.3 tokens/s. Passed | 317.7 s. 7,989 input tokens, time to first token 77.7 s. 3,163 tokens at 13.2 tokens/s. Shape failure |
| Attempt 3 | not needed | 318.3 s. Same input and same result as attempt 2 (a guaranteed repeat, see below) |
| All attempts ended by | a stop token (`finish_reason` `stop`), not the token limit. Which stop token was not checked | same |
| MLX peak memory, reset before the document | 10.96 GB (8.60 GB on attempt 1) | 13.00 GB (8.84 GB on attempt 1) |

- The peaks grow with the input length of the re-asks, because a re-ask includes the previous output.
- Process max RSS (`getrusage`) was 1.92 GB for the whole process. That is far below MLX's own figures, so it is not the footprint. The reason for the gap was not checked.

**What broke**

- doc1's first attempt and all of doc2's attempts made the same shape error.
  - The header fields were correct objects (`status`, `value`, `evidence_text`, `page`).
  - Every field of every line was a bare string or a bare null instead of such an object (doc1: 44 strings and 4 nulls; doc2: 160 and 24). That is 48 errors for doc1 (6 lines x 8 fields) and 184 for doc2 (23 lines x 8 fields), all of pydantic type `model_type`.
- doc1's re-ask fixed this.
- doc2's three outputs were byte-identical, so the re-asks changed nothing.
  - This is partly a limit of the harness. Decoding is greedy and each re-ask is a fresh single-turn request built from the previous output.
  - Once attempt 2 reproduced attempt 1, attempt 3 had exactly the same input as attempt 2, so its result was fixed in advance.
  - In effect doc2 had one distinct re-ask, not two.
- No output failed at JSON parsing, `to_stored` or the semantic checks.

**Memory and swap during run 2**

| Phase | Max pressure | Lowest free (`kern.memorystatus_level`) | Max swap used | Lowest internal free |
|---|---|---|---|---|
| Before load | normal (1) | 70% | 5,607 MB (start) | 29.0 GB |
| Load | warn (2) | 36% | 5,607 MB | 29.0 GB |
| doc1 | warn (2), 33 of 191 samples | 14% | 6,922 MB | 26.9 GB |
| doc2 | warn (2), 52 of 417 samples | 10% | 8,517 MB (+2,910 over start) | 25.8 GB |
| After the process exited | normal (1) | 72 to 79% | 8,329 MB | 25.8 GB |

- Pressure was never critical.
- The OS grew swap from 6,144 to 9,216 MB during run 2. The swap files are on the internal disk and are managed by the OS.
- System wired memory (`vm_stat`) was about 4.0 GB after load and about 11.3 GB after doc1. After the process exited it was 4.9 GB. The cause of the rise was not checked.

**Reference only (not a measurement, not a pass condition).** Against the values the test pages were drawn from, doc1's passed output differs in 13 of 60 header and line fields (exact match of status and value).

- The two fields that should be `absent` (due date, delivery place) came out `absent`.
- The quantity hidden under a black box came out `read` with a number, where `unreadable` was expected.
- The purchase order number came out `absent`, where the reference has a value.
- Several names and specs were misread or shortened.
- doc2 has no shape-passed output to compare.

### Image handling inside the runtime

These facts come from the installed source and the live processor objects. They are not estimates.

- Processor: `Gemma4UnifiedImageProcessor`. Settings from the snapshot's `processor_config.json`: `max_soft_tokens` 280, `patch_size` 16, `pooling_kernel_size` 3 (48 px model patches).
- **The runtime shrinks each page.** It does an aspect-ratio-preserving resize (bicubic) so that the page fits within 280 x 9 = 2,520 patches of 16 px, with sides that are multiples of 48 px.
  - A 1624 x 2296 px page goes in as 672 x 912 px. That is about 41% of the original width and 40% of the height.
  - Each page becomes 266 image tokens. Both numbers were recorded from the resize call and from the token ids that reached the model, for every page that reached the model: doc1's page in run 1 and all three pages in run 2. doc2's pages were also prepared once without the model.
- There is no pan-and-scan or tiling. The processor has no such setting and no such code path.
- The original model card lists visual token budgets of 70, 140, 280, 560 and 1120, and recommends higher budgets for OCR and small text. Only the shipped default of 280 was used.

### Two images in one request

Yes. doc2's two pages went in one request: 532 image tokens (266 + 266), two begin-of-image markers, pixel tensor [2, 280, 6912]. The model answered with one JSON object covering both pages. It reported 23 lines: 17 on page 1 and 6 on page 2. That answer failed the shape check for the reason above.

### Offline

- All of run 2, load and every generation, ran with `HF_HUB_OFFLINE=1` from the local snapshot.
- Only the Hub's offline switch was set. The network itself was not blocked. This shows that the Hub client needed no download, not that the process used no network at all.

### Plan 5.11 "works" criteria

| Criterion | doc1 | doc2 |
|---|---|---|
| One document within 15 minutes (the plan counts model load; this trial's clock did not) | yes (6.8 min; 7.0 min with the 9.7 s load) | no passing answer (the three attempts took 14.9 min; 15.04 min with the load, over the limit) |
| Shape pass | yes, after one re-ask | no |

### Confirmed

- The repository exists, is public and not gated. The pinned revision was downloaded in full.
- MLX-VLM 0.8.0 loads it from the local snapshot with `HF_HUB_OFFLINE=1` in under 10 s.
- Generation speed is about 13 tokens/s on this machine, while other services run.
- A one-page delivery note reached a shape-valid answer in 408 s with one re-ask.
- A two-page purchase order goes in one request. It produced the same shape-invalid answer three times in 893 s.
- The runtime downsizes each 1624 x 2296 page to 672 x 912 (266 tokens).

### Not confirmed

- Whether doc2 would pass with a longer re-ask error text, or with more time. The 6,000-character cap and the 900 s limit were fixed before the run and were not changed.
- Whether the swap growth repeats on a quieter machine.
- Which original revision was converted.
- Run-to-run variation (each document ran once in run 2).

### Not tried

- A higher visual token budget (560 or 1120).
- Thinking mode.
- Constrained (grammar or JSON-schema) decoding.
- Multi-turn re-asks.
- A second runtime version.
- The second candidate model.
- Accuracy measurement.
