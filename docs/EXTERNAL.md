# The external extractor

Plan 5.10 and 12 K51. Code: `mda/extract/external.py` (what does not depend on
the provider), `mda/extract/provider_anthropic.py` (the Anthropic layer),
`mda/extract/images.py` (the image size knob), `mda/extract/attempts.py` (the raw
response), `mda/extract/prompts/` (the prompts), `mda/cost.py` and `mda/jobs.py`
(the cost ledger and ceiling, docs/cost.md), `mda/config.py` (the keys).

## Configuration

Every key is required and no other key is allowed (`ConfigError`, exit code 2
for `extract-batch`). Together they are the plan 5.1 items that apply to the
external extractor ("구성 ID에 드는 것"); the configuration ID is the hash of this
content (docs/JOBS.md).

| Key | Value | Plan 5.1 item |
|---|---|---|
| `extractor` | `external` | extractor kind |
| `provider` | `anthropic` (the only provider layer) | provider |
| `base_url` | `https://<host>[:port]`, no path, query, fragment or user; `http` only on a loopback host (127.0.0.1, localhost, ::1), for tests | address |
| `model_id` | a model with prices in `mda.cost.PRICES_PER_MILLION` (today `claude-opus-5-5`) | model ID |
| `sdk_version` | the version of the installed `anthropic` package; any other value is refused at start | runner and its version |
| `prompt_version` | `v1`, `v2` ...: the file `mda/extract/prompts/<version>.md` must exist | prompt version |
| `max_long_edge` | whole number 1 to 2296: the image size knob (below) | image size |
| `effort` | `low`, `medium`, `high`, `xhigh` or `max`, sent as `output_config.effort` | thinking depth |
| `max_tokens` | whole number 1 to 128000, sent as `max_tokens` | output token limit |
| `contract_version` | the installed contract's version (`mdcontract.__version__`); any other value is refused at start | shape version |

There is no key for a secret or for a path of this machine: the content is
recorded in `run.json` and is part of what is published. The weights and
reduction items of plan 5.1 are the local extractor's (docs/local.md).

The starting configuration of the tuning (prompt v1, the pack box, medium,
16,000 output tokens) is `docs/external_start.json`; the frozen one, used for the
measurement, is `docs/external_v2.json` (docs/extract_tuning.md: no contract sync and no new
SDK until the holdout measurement ended on 2026-12-27). Their `sdk_version` and
`contract_version` must follow the lock and the contract copy; a test fails and
names the value when they move apart.

## Environment

* `ANTHROPIC_API_KEY`: the key, read only from here (`mda.config.build_external`)
  and given to the client explicitly, together with `base_url`. With both given
  explicitly the SDK reads no credential, profile or address variable.
* `MDA_COST_LEDGER`: the cost ledger, an absolute path to a file that exists
  (docs/cost.md). The app never creates it.
* `ANTHROPIC_CUSTOM_HEADERS` and `ANTHROPIC_LOG` must not be set, whatever their
  value: the first has the SDK add its headers to every request, the second has
  the SDK and the HTTP client print requests and response headers (which a
  provider could fill with anything) to standard error. The extractor refuses to
  start while either is set (`mda.extract.provider_anthropic.REFUSED_ENV`); the
  application sets no logger itself.
* The HTTP client is made with `trust_env=False` (proxy, certificate and netrc
  variables are not read), follows no redirect and keeps no cookie: its cookie
  jar's policy refuses every domain, so a cookie a response sets never goes back
  in a retry or the next document's request. OpenTelemetry spans and trace
  headers are off whatever the `ANTHROPIC_OPEN_TELEMETRY*` variables say. The SDK
  retries nothing (`max_retries=0`).

`mda extract-batch` with an external configuration checks the key, the two
refused variables and the ledger (it must exist, open and read) before anything
else and, if one fails, exits with 2, calls nothing and writes no output folder.
The message is `mda extract-batch: <what is wrong>; nothing called or written`.
`manage.py worker` stops the same way with one line (`not started: ...`) and exit
code 1. The replay and fake extractors need neither variable.

## Request

One `messages.stream` call per attempt, all pages of the document in one request:

```json
{
  "model": "<model_id>",
  "max_tokens": <max_tokens>,
  "system": "<the prompt file's text, exactly>",
  "thinking": {"type": "adaptive"},
  "output_config": {
    "effort": "<effort>",
    "format": {"type": "json_schema", "schema": <vendor/contract/schemas/model_output.schema.json, unchanged>}
  },
  "messages": [{"role": "user", "content": [
    {"type": "image",
     "source": {"type": "base64", "media_type": "image/png", "data": "<page 1>"},
     "transformations": {"oversized_image": "error"}}
  ]}],
  "stream": true
}
```

No tools, no tool choice, no `fallbacks`, no beta header, no text block in the
user message: no file name, document ID or path reaches the provider.

When a person chose the document kind before a re-read (`doc_type_hint`, plan 4
and 5.9), `system` is the prompt, a blank line (`HINT_SEPARATOR`) and the fixed
sentence of that kind from `mda.extract.external.HINT_SENTENCES` (exactly one
sentence per kind), for example "A person who saw this document chose its kind,
purchase_order (발주서), so set doc_type to purchase_order and read the document
as one." The sentence is code,
not taken from the document or its record. Without a hint (every
`extract-batch` read, so the tuning) the request is the same, byte for byte. The
replay key does not see the hint (docs/REPLAY.md).

## Image size

The knob is `max_long_edge` (it reaches the extractor as
`ExtractOptions.max_long_edge`). The box keeps the pack box's shape: long edge
`max_long_edge`, short edge `max_long_edge * 1624 // 2296`, turned for a page
wider than tall. 2296 is the pack box 1,624 x 2,296 (the starting value); 1624
is the half-area box 1,148 x 1,624.

* A page that fits the box is sent with exactly the bytes the extractor received.
* A larger page is scaled down once with Pillow 13's Lanczos filter
  (`Image.Resampling.LANCZOS`) to the largest size with its aspect ratio that fits
  (one side equal to the box), and saved in its own format: PNG with Pillow's
  defaults, or JPEG at quality 95 after turning it as its EXIF orientation says.
  A 1,624 x 2,296 page becomes 1,148 x 1,623 in the half-area box.
* The media type is read from the bytes (PNG or JPEG signature). Anything else is
  not sent (`provider_error`, no call).

The scaled bytes exist only in the request. The stored page, its hash, `run.json`
and the replay key are made from the bytes the extractor received.

## Answer

The JSON is found by block type: the text of every `text` block in order (a
thinking block may come first). Before any text is read:

| What came back | Outcome |
|---|---|
| `stop_reason` `refusal` | `refusal` |
| `stop_reason` `max_tokens` or `model_context_window_exceeded` | `truncated` |
| any other `stop_reason` than `end_turn`, or no text block | `malformed` |
| `end_turn` with text | the text goes through the shared post-processing (`mda.extract.finish`): a result, or `malformed` |
| an HTTP error status, or an error event in the stream | `provider_error` |
| a connection that cannot be made or breaks | `provider_error` (may be tried again) |
| a stream that ends without `message_stop` (even after a complete `message_delta`) | `provider_error` (may be tried again), with the tokens seen |
| no complete answer within the call's limit | `timeout` (may be tried again) |

A body that cannot be kept as JSON (an error body with a number like `1e400`)
makes the document a `provider_error` without a raw response, still with its
tokens, which go on the ledger.

## Time limits and retries

Plan 5.9's starting values, in `mda/extract/external.py`: one call may take
`CALL_LIMIT_SECONDS` = 180 s and all calls for a document `TOTAL_LIMIT_SECONDS` =
400 s. Only a timeout or a connection that fails or breaks is tried once more
(`MAX_CALLS` = 2); the second call gets what is left of the 400 s, at most 180 s.
An HTTP error status (429, 500 and 529 included) is not tried again.

The limits are wall-clock time. Each call starts a watchdog thread
(`provider_anthropic.Watchdog`) that, at the call's deadline, shuts down the
response's socket whatever is arriving: ping events (which the SDK does not
pass on as events), a few bytes at a time, or nothing. Once the response has
arrived in full (its stream ended, or an error status came with its body), the
watchdog is told so (`finish`) and does nothing more: a refusal, a truncated
answer or an HTTP error that came before the deadline keeps its kind however
long the work on it takes. Every call has its own connection (no keep-alive), so
a watchdog that fires late cannot reach the next call's.

A call ended by the deadline after its request went out (a read timeout or the
watchdog) is a `timeout` failure; its output is counted as `max_tokens` tokens
for the cost ledger (its input as reported) and its usage holds `cut_calls`
(docs/cost.md). A timeout while waiting for a connection, connecting or writing
the request is a `timeout` too, but counts no output. The tests check every case
against the limits made 1 s and 1.5 s, with 0.5 s to spare.

Accepted gap: before the response exists (connecting, sending the request,
waiting for the headers) and while an HTTP error body is read, the watchdog does
not act. Each of those steps is bound by its HTTP timeout, which is the call's
limit (180 s), so a server that drips bytes in those steps can make a call, and
the document's 400 s, run over by their length.

These values are code, not configuration keys. WI-008 checks them against the
measurement side's real calls on the development document with the most lines.

## Raw response, usage and provider fields

The raw response is every call in order, as UTF-8 JSON (`mda.extract.attempts`):

```json
{"format": "mda-raw-attempts-1",
 "attempts": [{"outcome": "timeout", "body": null},
              {"outcome": "success", "body": {"type": "message", "...": "..."}}]}
```

`outcome` is how the provider layer classified that call (`success` when its
text was taken, also when the shared checks then refused the text). `body` is the
message as the SDK assembles it from the stream (`Message.to_dict(mode="json")`),
the error body of an HTTP error, the part of the message that arrived before a
timeout or an error event, or null. No request, header or key is in it; every
occurrence of the key in a body or a failure text is replaced by `[redacted]`
before anything is returned.

`extract-batch` turns this into `raw-<doc_id>.json` (contract `RawResponses`,
`mda/rawfiles.py`). There a last call the provider layer took (`success`)
becomes `malformed` when the shared checks refused its text, as the contract's
`RawAttempt` asks. When the job failed after that for its own reasons (the cost
or the result could not be recorded), the call keeps `success`, since its answer
was complete, and `doc-<doc_id>.json` gives the job's failure. A stream that
ended before `message_stop` is `provider_error` in both files. The fake and
replay extractors' raw responses become one attempt with the job's outcome; a job
without a raw response (a cost cap, a page that could not be read, a failure
reported without a response) has no attempts.

Usage is the sum over the calls of the token counts the provider reported, as
whole numbers: `input_tokens`, `output_tokens`, `cache_creation_input_tokens`,
`cache_read_input_tokens` and `thinking_tokens` (the provider's
`output_tokens_details.thinking_tokens`, already part of `output_tokens`), and
`cut_calls` for calls the deadline ended (their `output_tokens` is `max_tokens`).
The job keeps it with the provider host (from `base_url`), the model the answer
names and the last call's request ID. While `extract` runs,
`ExternalExtractor.spent` holds the same sum with the call in progress, as the
provider reports it (`message_start`, `message_delta`); the job layer charges it
when the call is interrupted.
