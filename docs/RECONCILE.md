# Reconciliation (`reconcile`)

Plan 5.6 and 5.7 (RULES.md 5.6, 5.7). Code: `mda/reconcile.py` (the rules, the summary,
the result), `mda/reconcile_inputs.py` (the input values and their canonical content),
`mda/canonical.py` (numbers as text, the canonical serialization). All three are pure:
`tools/repo_rules/reconcile_purity.py` walks them (`docs/CHECKS.md`). Tests:
`tests/test_reconcile_*.py`, `tests/test_canonical.py`.

WI-010a built the function and its inputs. WI-010b fills the inputs from the database
(master data tables, `load-master`, `run-case`, the functions that write edits, choices and
confirmed quantities). WI-011 reads `DecisionSnapshot` instead of reconciling approved and
held documents, and approval writes the allocations (`docs/LEDGER.md`). WI-015 added the
outbound rules (`tests/test_reconcile_outbound.py`).

## The function

```python
from mda.reconcile import reconcile
from mda.reconcile_inputs import (
    Choice as ChoiceValue,            # mda.models.Choice is the Django model
    ConfirmedQty as ConfirmedQtyValue,  # mda.models.ConfirmedQty is the Django model
    DocContext, LedgerView, MasterSnapshot, PriorDoc, RuleConfig,
)

reconcile(
    ctx: DocContext,
    doc: NormalizedDoc,
    choices: Sequence[ChoiceValue],
    confirmed: Sequence[ConfirmedQtyValue],
    master: MasterSnapshot,
    rules: RuleConfig,
    ledger: LedgerView,
    prior: Sequence[PriorDoc],
) -> mdcontract.reconcile_result.ReconcileResult
```

It returns the contract's `ReconcileResult` (route, header and line rules with `detail`,
checks, links, invalid choices, summary, `input_hashes`, `digest`), already validated by the
contract (K13 bases, K26, K33 order). The same input content gives the same result bytes and
digest, in any process. It raises `mda.reconcile_inputs.ReconcileInputError` (a
`ValueError`) for inputs of the wrong shape, never for a rule outcome.

## The inputs and where they come from

| Argument | Value type | Filled from |
|---|---|---|
| `ctx` | `DocContext(seq, sha256)` | the `Document` row: upload number and file hash |
| `doc` | `mda.normalize.NormalizedDoc` | `normalize(extraction, edits, master.unit_aliases())`: the current `Extraction` and its version's `FieldEdit` rows in the order written (as `mda.normalize.FieldEdit`) |
| `choices` | `Choice(kind, target, value)` | the document's `Choice` rows of the current extraction version, in the order written. `doc_type` choices carry over to a new version (RULES.md 4) |
| `confirmed` | `ConfirmedQty(line_id, qty)` | the document's `ConfirmedQty` rows of the current extraction version, in the order written; `qty` is an `int` >= 0 (K22: refuse anything else before writing) |
| `master` | `MasterSnapshot(world: WorldFile)` | the master data tables as one contract `WorldFile` (world plus the case's initial state). `MasterSnapshot.from_world(world, initial_state)` merges an `InitialState`; a purchase order number already in the world fails (K30, pydantic `ValidationError`) |
| `rules` | `RuleConfig(version=RULES_VERSION)` | `RuleConfig()`: the contract version whose RULES.md the code follows |
| `ledger` | `LedgerView(po_numbers, allocated)` | the `Allocation` rows, summed in Python per purchase order line (`<po number>#<line_no>` to a `Fraction` in base units), for the orders 5.6 names: every order of the partner whose number is the normalized `supplier_biz_no`, the order whose number is the normalized `po_number`, and the order the `po` choice names. `po_numbers` is that set of orders |
| `prior` | `PriorDoc(...)` | the documents with a smaller `seq` whose status is review, approved or held, and the approved documents with a larger `seq` that are the same file or the same partner's (K54, below). For each: `mda.reconcile.prior_doc(sha256, route, normalized_doc)`, where the route is `route_of(doc, choices)` (an approved or held document: its snapshot's route). A document held after a failed read or as not_target: `PriorDoc(sha256=...)` only (K17) |

What the value types check on construction: `Choice` targets (`doc` for `po` and
`doc_type`, a line id otherwise), `ConfirmedQty` (a line id, an integer >= 0), `DocContext`
and `PriorDoc` hashes (64 lowercase hex digits), `LedgerView` keys (a line of a covered
order) and sums (`Fraction` >= 0 with a finite decimal form), `MasterSnapshot` numbers
(conversion factors > 0, the base unit's factor 1, every alias names an item, every
purchase order line has an item and a convertible unit, every price list row has an item and a
convertible unit, and no two rows of one partner and item share a day: both ends of a period
belong to it). `reconcile` also refuses a choice or
confirmed quantity for a line the document does not have, and a remaining quantity for an
order the ledger does not cover.

Helpers for the caller, using the same code as the rules:

* `route_of(doc, choices) -> Route`: K20.
* `partner_biz_no(doc, route)`, `r10_total(doc)`, `prior_doc(sha256, route, doc)`: R10's
  values of a document.
* `MasterSnapshot.unit_aliases()`: the mapping `normalize` takes.
* `mda.reconcile_inputs.price_row(rows, partner, item, on)`: the price list row S9 uses, or
  None. `partner` is the customer S2 found, `on` the purchase order's `issue_date`. It is in
  the inputs module so that a screen or an export can show the same row without
  `mda.reconcile`.

## Input hashes and the digest

`input_hashes` has one SHA-256 per argument, of its canonical content
(`mda/reconcile_inputs.py`), so an input's version is its content, not a count:

* `doc`: every field's model output (status, value, evidence text, page, box), the person's
  text as written (the last edit), the source, the verdict and the normalized value. Editing
  a field changes it; editing it twice to the same text does not (T-NORM 7).
* `choices` and `confirmed`: what is in effect (the last per (kind, target), the last per
  line), so their order otherwise means nothing.
* `master`, `prior`: rows sorted; the order of tables and documents means nothing.
* `ledger`: covered orders sorted, non-zero sums keyed by order line (a zero sum and no sum
  are the same).

The digest is the SHA-256 of the canonical serialization of the result without `digest`
(`route` to `input_hashes`). The serialization (`mda.canonical.canonical_bytes`) sorts the
keys of every object, writes numbers as decimal text and rational numbers as numerator and
denominator, and escapes everything outside ASCII. Integers are written in chunks of 500
digits, so numbers with more digits than Python's integer string limit (640 at the lowest)
do not raise.

R9's and S9's `unit_price_base` and `ref_unit_price_base` are each left out when the numerator or the
denominator of that unit price per base unit has more than `RATIONAL_MAX_DIGITS` = 500
digits (`mda.reconcile`). Why a fixed bound: whoever turns the text back into a number with
`int()` fails beyond the interpreter's integer string limit (4,300 by default, 640 at the
lowest, set by `PYTHONINTMAXSTRDIGITS` or `sys.set_int_max_str_digits`), as the contract's own
`Rational` validator did before contract 0.3.0. Deciding by whether such a conversion raises
would make the result and the digest depend on that setting; 500 is below every limit a process can set, so the
same input gives the same bytes under any setting
(`tests/test_reconcile_digest.py::test_same_result_under_any_integer_digit_limit`). Only the
detail is left out; the rule result is the same. Such numbers come from very long
decimal parts, and from very long whole numbers in the master data (a unit price or a conversion
factor; a document's number has at most 15 digits before the point, 5.4).

## Routes

* inbound: R1 to R10, checks, links, the summary of 5.7.
* not_target (K26): no rules, checks or links; blocked with `not_target` only.
* outbound: S1, S2, S5, S7, S9 and S10, checks, the outbound conditions of 5.7. `links` is
  always empty: there is no quantity rule, confirmed quantity or allocation (5.6). A
  `ConfirmedQty` row written while the document was inbound changes `input_hashes.confirmed`
  (and so the digest) and nothing else.

What 5.6 says is the same on both routes is one function in `mda/reconcile.py`: finding the item
(R5, S5), the unit rows (R7, S7), the price tolerance (R9, S9), the duplicate (R10, S10), the
checks. S9 looks in this order:

1. NA: S2, S5 or S7 is not MATCH, or `issue_date` or `unit_price` is not read
2. HUMAN: the customer has no price list row for the item on the issue date
3. MATCH: the same unit price per base unit
4. NA: the tolerance that applies has an `abs` and qty is not read
5. WITHIN or MISMATCH

5.6 skips a tolerance row that names a partner while S2 is not MATCH. On an outbound document
no result shows it, because S9 is NA then (1).

In a not_target result `invalid_choices` judges the `doc_type` choice only; the other kinds
belong to rules that do not run there. A not_target document has no lines, so no line choice
can target it, and a `po` choice's partner condition (R2) cannot be decided there.

In an outbound result every kind is judged (K55, decided by the main session, 2026-12-24; not
yet in `vendor/contract/RULES.md`). `item`, `unit` and `doc_type` are judged as on an inbound
document. A `po` choice, left from a time the document was inbound, is valid when its order
exists: there is no R2, so the partner is not looked at, and no rule uses the choice. A
`po_line` choice is always invalid, because there is no order of R3. Neither changes a rule
result or the summary.

## Line order

`line_rules`, `links` and the C1 checks come in line key order: page, then the line's place
on its page (K33, `mdcontract.reconcile_result.line_key`). A valid `ExtractionResult` may
list a page 2 line before a page 1 line (ids `p2-1`, then `p1-1`); such a document still
gets its result (K26), with the same judgments as when its lines are listed in page order.
`mda.checks.checks` gives C1 in the extraction's order; `reconcile` sorts them.

## Readings where RULES.md leaves a detail open

These are the narrower reading each time; they are also in the module docstring of
`mda/reconcile.py`.

* A `po_line` choice is valid only while R3 and R5 of its line are MATCH; a `unit` choice
  only while R5 (outbound: S5) of its line is MATCH ("그 품목"). Otherwise it is invalid and listed, and
  valid again once the condition holds (K3).
* R5 candidates by name and spec need both read on the document.
* R10's total from line amounts when the document has no line: 0.
* R8 with q = 0 (HUMAN) fills its detail with the 5.6 formulas; `excess` = max(0 - R, 0).
* `detail` keys: R3 MATCH `po`, R3 HUMAN `candidates`; R5 MATCH `item`, R5 HUMAN
  `candidates`; R6 MATCH `po_line` (a HUMAN R6 links nothing); R7 MATCH `unit` and
  `converted`; R8 other than NA the three quantities and, for MATCH, `partial`; R9 past its
  first row the two unit prices per base unit. S5 as R5; S7 MATCH `unit` only (`converted` is about
  the purchase order line, so R7's); S9 as R9, but S9 HUMAN `unit_price_base` only.
* Summary items: a failed C1 is an item for its line; failed document checks are one item
  without a line; "확인 필요" is one item for the header and one per line.

## `prior` and a late result (K54)

K54, decided by the main session (not by the client), word for word:

> `prior`는 seq가 이 문서보다 작고 상태가 review, approved, held인 문서와, seq가 이 문서보다 크고 상태가 approved이며 sha256이 이 문서와 같거나 R10이 견주는 다듬은 거래처 번호가 이 문서와 같은(둘 다 정해졌을 때) 문서다. 그 밖은 K17 그대로다.

Why: a re-read can give an earlier document its result after a later one. With the smaller
`seq` only, a note whose first read failed and whose copy was approved meanwhile came back
with R10 MATCH and clean, was approved without a reason, and one delivery was allocated twice.
Now whichever gets its result last meets the approved one: the same file is MISMATCH, another
file with the same partner number, kind, issue date, total and document number is HUMAN
("중복 의심"), and both need a reason.

Why only those later documents: R10's first row looks at the file hash alone, and its third row
needs the same partner number. So any other later document would leave R10 as it is
(`mda.reconcile.r10_can_match`; `tests/test_reconcile_rules.py::test_k54_the_narrower_prior_gives_the_same_r10`
compares the two), but would change `input_hashes.prior` and with it the digest. With it left
out, another partner's approval does not reach the digest through `prior`, as RULES.md 5.8
says, except the approval of the same file read as another partner's; R10 is then MISMATCH.
The approval of a later document of the same partner changes the digest, as 5.8 allows. The
ledger is a separate input: when both documents name the same purchase order (this one by its
`po_number`, say), the other's approval changes `input_hashes.ledger` (5.6), whoever the
partner is.

A later document that is held is not in `prior` (K54 names approved ones only), while an
earlier held one is (K17).

The partner number is the one R10 compares: the supplier's on an inbound document, the buyer's
on an outbound one, normalized, with this document's corrections and chosen kind as they are
now. When it is not read, only the same file is looked for. A correction of it can bring a
later approved document into `prior`, or take it out.

The contract's text (`vendor/contract/RULES.md` 5.6 and K17, contract 0.3.0) still says "seq가
이 문서보다 작고" and stops at K17 for `prior`; K54 comes with the next contract change. Until
then this page is where the application says what it does.

A decided document is not reconciled again, so a later approval does not touch its result.

## Filled from the database (WI-010b)

`mda.review_inputs.reconcile_document` fills every argument from the database: the ledger's
orders (exactly the three 5.6 names, chosen from data) and `prior` (the earlier documents by
seq and status, the later ones by K54, so "a read that failed" and "a copy uploaded later" that
is not approved do not reach it).
It reads all of them in one read transaction (`read_snapshot`, one point in time); WI-011's
approve calls it inside its own `BEGIN IMMEDIATE` write transaction, which is then the
snapshot. `docs/RUN_CASE.md` has the details, the functions that write edits, choices and
confirmed quantities, and `mda run-case`. An approved or held document's result is read from
its `DecisionSnapshot`, and approval writes what it allocates (`links[].qty_base`) as
`Allocation` rows (`docs/LEDGER.md`).
