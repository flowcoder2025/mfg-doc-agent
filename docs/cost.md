# External extractor cost

Plan section 5.10 keeps a cost record: an estimate per read of the development
pack, and the spend of each work item that calls the external provider. The
ceiling is 150 USD; at 80 % the main session says so, and the code stops calls
at the ceiling.

## Spend so far

| Work item | What ran | Input tokens | Output tokens | Estimated cost |
|---|---|---|---|---|
| WI-002 | 6 Messages requests on two test documents (`docs/spike.md`) | 36,168 | 12,495 | 0.39 USD |
| Total | | 36,168 | 12,495 | 0.39 USD |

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
| Tuning sample (8 documents, 10 pages, 56 lines), one level | 71,600 | 21,280 | 0.71 USD |

The outbound development pack (WI-014) is not counted yet. WI-008 records the
tokens of each tuning run here and replaces these estimates with measured
totals.
