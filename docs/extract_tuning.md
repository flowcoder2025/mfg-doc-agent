# Tuning the external extractor's knobs

Plan 5.10 ("개발용 묶음으로 정하는 것"), WI-008. The tuning sample is fixed by the
pack's `manifest.json` (in WI-008 8 inbound documents: the scan level, the document with
the most lines and the multi-page documents among them; since WI-014 also 4 purchase
orders); the app side does not choose it. The configuration is frozen (WI-016, the last
section): `docs/external_v2.json`. Only the development pack is used; the holdout pack never is.

## Procedure

1. The measurement side runs the bench's measurement command (`extract-batch
   --tuning`) with this repository's `mda` and a configuration file, once at the
   clean level and once at the scan level, and scores the runs.
2. The scoring gives two things. The measurement report is what comes back to
   the application side: per field how many were scored, correct, wrong and
   without a result, and the paths of the wrong fields (the app's line IDs). No
   answer value is in it (plan 3.2). The split into W, O, F and E is only in the
   bench's scorecard, which the application side does not get (K46).
3. The number compared, from the scorecard, is wrong + missed + invented in an empty place + wrong
   status + failed job (W + O + F + E + failed), summed over both levels.
4. The measurement side copies the scorecard's counts into the rows below. The configuration ID is that of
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
the measurement side's real calls on the development document with the most lines
(tokens used and time taken), and raised if they fall short.

## Results

The measurement side ran the tuning sample with this repository's `mda` at commit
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

Choices in WI-008, on the 8 inbound documents (plan 5.10 rules):

| Knob | Chosen | Why |
|---|---|---|
| Image size | 1624, the half-area box | the half size's sum (0) is not larger than the start's (0) |
| Effort | medium | medium's sum is 0, so high cannot be smaller; run (c) was not made |
| Prompt | v1 | no later version can have a smaller sum; on a tie the earlier version stays |

The configuration chosen in WI-008 is `docs/external_tuned.json`: `docs/external_start.json`
with `max_long_edge` 1624 (configuration ID `fbc754f848d8...`, the one run (b)
recorded). The IDs of this page are those of contract 0.2.0. The contract version
is part of the content, so the sync of contract 0.3.0 (2026-12-23) gave both
files new IDs: start `f7b188a409d0...`, tuned `db92851941fb...`. Nothing else in
them changed; `tests/test_config_external.py` pins the measured and the present IDs.

Output limit and time limit, from the measurement side's real calls (33 calls in
all): at most 6,086 output tokens (the limit is 16,000), and the longest
development document (18 lines, two pages) took about 44 s (the call limit is
180 s). Both starting values stay.

## Prompt v2 (WI-015)

`mda/extract/prompts/v2.md` is v1 with one item added and two sentences changed;
v1 stays as it was measured. `docs/external_v2.json` is `docs/external_tuned.json` with
`prompt_version` `v2` and nothing else changed (configuration ID
`66cea389d172...`, contract 0.3.0). It was chosen after the measurement below.

Why: v1 read four purchase orders of the outbound tuning sample at both levels.
3 of 368 fields were wrong, all of them `header.buyer_name`. The images show the
name printed clearly, also at the clean level; the value had one uncommon
syllable replaced by a more common one.

| Place in the prompt | v1 | v2 |
|---|---|---|
| Form of `value` | no rule for names beyond "the printed text" | a new item: names and trade names are copied syllable by syllable as printed, and a rare or unfamiliar syllable is not replaced by a more common word (`value` and `evidence_text`) |
| `unreadable` | "covered (for example blacked out) or cannot be read" | the box is there but covered, so that it cannot be read; `FIELDS.md`: "자리는 있는데 가려져 읽을 수 없다" |
| `evidence_text` | the white space rule and the dash rule of `value` | the dash rule only; `FIELDS.md`: "문서에 적힌 글자 그대로" |

The last two are the sentences of v1 that said more than `FIELDS.md`. Neither
showed in the scores of the runs (a) and (b). The dash rule (U+002D) stays: it
is how a drawn glyph becomes a character (K40). The name rule is general: the
prompt holds no value of a document, no example of one and no pair of syllables.

### Measured (2026-12-24)

The pack's tuning sample has 12 documents since WI-014: the 8 inbound ones above and 4
purchase orders. The measurement side ran the bench's measurement command once per row, both
levels. "Sum" is the number of the procedure above.

| Prompt | Measurement | Config ID (first 12) | Documents (both levels) | W | O | F | E | Failed | Sum | Ledger cost |
|---|---|---|---|---|---|---|---|---|---|---|
| v1, the 4 purchase orders | `20261224T035648Z-jvzcyw` | `db92851941fb` | 8 | 3 | 0 | 0 | 0 | 0 | 3 | 0.498 USD |
| v2, all 12 | `20261224T041006Z-c651hf` | `66cea389d172` | 24 | 2 | 0 | 0 | 0 | 0 | 2 | 1.764 USD |

v1 on the 8 inbound documents is run (b) above (sum 0), so v1's sum over the 12 is 3. Those 8
were not read again with v1: run (b) is of 2026-12-01 with contract 0.2.0, and the prompt, the
output schema and the image sizing have not changed since. Every
wrong field is `header.buyer_name`, one syllable of the same trade name: v1 on `h8wk3` at both
levels and `w8rkv` at the clean level, v2 on `h8wk3` at both levels. Nothing that v1 read
right is wrong with v2.

Chosen: **v2** (`docs/external_v2.json`), the smaller sum (plan 5.10). One read each and a
difference of one field: this does not show that v2 reads names better, and `h8wk3` is still
wrong. No v3 is written for one syllable. `docs/external_tuned.json` (v1) is the
configuration of the WI-013 interim measurement.

Known limit of v2: like `FIELDS.md`, it gives no status for a box that is not covered and
still cannot be read (a blurred print).

## Frozen (WI-016, 2026-12-25)

The external configuration is `docs/external_v2.json`, configuration ID `66cea389d172...`,
from before the first call of the development measurement on. It does not change any more
(plan 5.10): no knob, no prompt version, no output limit. A different model, SDK or prompt
later is another configuration with another ID, and the development pack is measured again
with it (plan 6).

* The ID names the prompt version, not the prompt's bytes. Those are pinned by
  `tests/test_config_external.py`, and `mda/extract/prompts/`, `vendor/contract/` and
  `uv.lock` are the same at `d3f27d7` (the branch commit the tuning of v2 ran on; main has
  it squashed as `b0a9871`) and at `47ad7ec`, the commit the development measurement ran on.
* A contract sync between the development and the holdout measurement would part the two: with
  a new contract version the file gets a new ID, and with the same version the contract changes
  while the ID stays and does not show it (docs/CONTRACT_SYNC.md). The maintainer therefore
  held every contract change, also one of the rule text alone, until the holdout measurement
  (WI-018) ended on 2026-12-27. `tests/test_config_external.py` pins the contract copy's hash
  until the next sync.
  The rulings K54 to K56 stay in the bench's `RULINGS.md`.
