# Tuning the external extractor's knobs

Plan 5.10 ("개발용 묶음으로 정하는 것"), WI-008. The tuning sample is fixed by the
pack's `manifest.json` (8 inbound documents: the scan level, the document with
the most lines and the multi-page documents among them); the app side does not
choose it. Only the development pack is used; the holdout pack never is.

## Procedure

1. The main session runs the bench's measurement command (`extract-batch
   --tuning`) with this repository's `mda` and a configuration file, once at the
   clean level and once at the scan level, and scores the runs.
2. The scoring gives two things. The measurement report is what comes back to
   the application side: per field how many were scored, correct, wrong and
   without a result, and the paths of the wrong fields (the app's line IDs). No
   answer value is in it (plan 3.2). The split into W, O, F and E is only in the
   bench's scorecard, which the application side does not get (K46).
3. The number compared, from the scorecard, is wrong + missed + invented in an empty place + wrong
   status + failed job (W + O + F + E + failed), summed over both levels.
4. The main session copies the scorecard's counts into the rows below. The configuration ID is that of
   the file used; the starting file is `docs/external_start.json`.

Order (plan 5.10, the brief's chapter 4):

| Step | Prompt | Image size (`max_long_edge`) | Effort | Choice made after it |
|---|---|---|---|---|
| (a) | v1 | 2296 (1,624 x 2,296 box) | medium | |
| (b) | v1 | 1624 (1,148 x 1,624 box) | medium | image size: the half size when its sum is not larger than (a)'s, otherwise 2296 |
| (c) | v1 | the chosen size | high | effort: high when its sum is smaller, otherwise medium |
| (d) and on | v2, v3 ... | the chosen size | the chosen effort | prompt: the version with the smallest sum, the earlier one on a tie; after five versions, the best so far |

A new prompt version is a new file `mda/extract/prompts/vN.md`; an earlier
version is never edited (`tests/test_config_external.py` pins each file's hash).
A version is changed from the report's wrong fields and the development page
images in `data/dev/`, never by writing a document's value into the prompt.

The output token limit (16,000) and the call limit (180 s) are checked against
the main session's real calls on the development document with the most lines
(tokens used and time taken), and raised if they fall short.

## Results

The main session ran the tuning sample with this repository's `mda` at commit
`b97fba1` (2026-12-01) and scored both runs. Each run read the 8 documents at
the clean and the scan level (16 reads). W, O, F and E are copied from the
bench's scorecards, not from the measurement reports; the sum is wrong + missed + invented in an empty place + wrong status +
failed job over both levels.

| Run | Measurement | Config ID (first 12) | Prompt | Image size | Effort | Documents (both levels) | W | O | F | E | Failed | Sum | Ledger cost |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) | `20261201T063700Z-4eklz2` | `54bc306ea9d7` | v1 | 2296 (1,624 x 2,296 box, the start) | medium | 16 | 0 | 0 | 0 | 0 | 0 | 0 | 1.447 USD (1.614 with one separate test call of 0.167) |
| (b) | `20261201T064231Z-7q9oyv` | `fbc754f848d8` | v1 | 1624 (1,148 x 1,624 box, half area) | medium | 16 | 0 | 0 | 0 | 0 | 0 | 0 | 1.250 USD |

Both scorecards: every one of the 1,088 scored fields correct, no failed job, no
missed or invented line.

Choices (plan 5.10 rules):

| Knob | Chosen | Why |
|---|---|---|
| Image size | 1624, the half-area box | the half size's sum (0) is not larger than the start's (0) |
| Effort | medium | medium's sum is 0, so high cannot be smaller; run (c) was not made |
| Prompt | v1 | no later version can have a smaller sum; on a tie the earlier version stays |

The chosen configuration is `docs/external_tuned.json`: `docs/external_start.json`
with `max_long_edge` 1624 (configuration ID `fbc754f848d8...`, the one run (b)
recorded). The IDs of this page are those of contract 0.2.0. The contract version
is part of the content, so the sync of contract 0.3.0 (2026-12-23) gave both
files new IDs: start `f7b188a409d0...`, tuned `db92851941fb...`. Nothing else in
them changed; `tests/test_config_external.py` pins the measured and the present IDs.

Output limit and time limit, from the main session's real calls (33 calls in
all): at most 6,086 output tokens (the limit is 16,000), and the longest
development document (18 lines, two pages) took about 44 s (the call limit is
180 s). Both starting values stay.

## Known prompt wording (left for a later version)

Two sentences of v1 say more than `FIELDS.md`. Neither showed in the scores, and
the knob rules chose v1, so v1 is not changed (a prompt version is never
edited). The prompt version plan 5.10 allows in WI-015 brings them to the
`FIELDS.md` wording:

* `unreadable` is described as "covered (for example blacked out) or cannot be
  read"; `FIELDS.md` says the box is there but covered ("가려져 읽을 수 없다").
* `evidence_text` is told to follow the same white space rule as `value`
  (runs collapsed); `FIELDS.md` says "문서에 적힌 글자 그대로". The dash rule
  (U+002D) stays: it is how a drawn glyph becomes a character (K40).
