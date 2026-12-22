# Reconciliation (`reconcile`)

Plan 5.6 and 5.7 (RULES.md 5.6, 5.7). Code: `mda/reconcile.py` (the rules, the summary,
the result), `mda/reconcile_inputs.py` (the input values and their canonical content),
`mda/canonical.py` (numbers as text, the canonical serialization). All three are pure:
`tools/repo_rules/reconcile_purity.py` walks them (`docs/CHECKS.md`). Tests:
`tests/test_reconcile_*.py`, `tests/test_canonical.py`.

WI-010a built the function and its inputs. WI-010b fills the inputs from the database
(master data tables, `load-master`, `run-case`, the functions that write edits, choices and
confirmed quantities). WI-011 reads `DecisionSnapshot` instead of reconciling approved and
held documents, and approval writes the allocations (`docs/LEDGER.md`). WI-015 adds the
outbound rules.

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
| `prior` | `PriorDoc(...)` | the documents with a smaller `seq` whose status is review, approved or held. For each: `mda.reconcile.prior_doc(sha256, route, normalized_doc)`, where the route is `route_of(doc, choices)` (an approved or held document: its snapshot's route). A document held after a failed read or as not_target: `PriorDoc(sha256=...)` only (K17) |

What the value types check on construction: `Choice` targets (`doc` for `po` and
`doc_type`, a line id otherwise), `ConfirmedQty` (a line id, an integer >= 0), `DocContext`
and `PriorDoc` hashes (64 lowercase hex digits), `LedgerView` keys (a line of a covered
order) and sums (`Fraction` >= 0 with a finite decimal form), `MasterSnapshot` numbers
(conversion factors > 0, the base unit's factor 1, every alias names an item, every
purchase order line has an item and a convertible unit). `reconcile` also refuses a choice or
confirmed quantity for a line the document does not have, and a remaining quantity for an
order the ledger does not cover.

Helpers for the caller, using the same code as the rules:

* `route_of(doc, choices) -> Route`: K20.
* `partner_biz_no(doc, route)`, `r10_total(doc)`, `prior_doc(sha256, route, doc)`: R10's
  values of a document.
* `MasterSnapshot.unit_aliases()`: the mapping `normalize` takes.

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

R9's `unit_price_base` and `ref_unit_price_base` are each left out when the numerator or the
denominator of that unit price per base unit has more than `RATIONAL_MAX_DIGITS` = 500
digits (`mda.reconcile`). Why a fixed bound: whoever turns the text back into a number with
`int()` fails beyond the interpreter's integer string limit (4,300 by default, 640 at the
lowest, set by `PYTHONINTMAXSTRDIGITS` or `sys.set_int_max_str_digits`), as the contract's own
`Rational` validator did before contract 0.3.0. Deciding by whether such a conversion raises
would make the result and the digest depend on that setting; 500 is below every limit a process can set, so the
same input gives the same bytes under any setting
(`tests/test_reconcile_digest.py::test_same_result_under_any_integer_digit_limit`). Only the
detail is left out; the rule result is the same. Such numbers come only from very long
decimal parts.

## Routes

* inbound: R1 to R10, checks, links, the summary of 5.7.
* not_target (K26): no rules, checks or links; blocked with `not_target` only.
* outbound: the outbound rules S1 to S10 are WI-015. Until then the result has the checks,
  no rule results and no links, and is always blocked, never clean or needs_review. The
  closest shape the contract allows: `customer_not_matched` naming S2 (S2 has no result, so it
  is not MATCH), plus the outbound conditions that need no rule: `no_lines`, and
  `qty_unreadable_or_zero` for each line whose qty is not read or 0.

In not_target and outbound results `invalid_choices` judges the `doc_type` choice only; the
other kinds belong to rules that do not run there. That is the scope of this work item:
WI-015 lists invalid `item` and `unit` choices of outbound documents together with S5 and S7,
which use them. A not_target document has no lines, so no line choice can target it, and a
`po` choice's partner condition (R2) cannot be decided there.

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
  only while R5 of its line is MATCH ("그 품목"). Otherwise it is invalid and listed, and
  valid again once the condition holds (K3).
* R5 candidates by name and spec need both read on the document.
* R10's total from line amounts when the document has no line: 0.
* R8 with q = 0 (HUMAN) fills its detail with the 5.6 formulas; `excess` = max(0 - R, 0).
* `detail` keys: R3 MATCH `po`, R3 HUMAN `candidates`; R5 MATCH `item`, R5 HUMAN
  `candidates`; R6 MATCH `po_line` (a HUMAN R6 links nothing); R7 MATCH `unit` and
  `converted`; R8 other than NA the three quantities and, for MATCH, `partial`; R9 past its
  first row the two unit prices per base unit.
* Summary items: a failed C1 is an item for its line; failed document checks are one item
  without a line; "확인 필요" is one item for the header and one per line.

## Filled from the database (WI-010b)

`mda.review_inputs.reconcile_document` fills every argument from the database: the ledger's
orders (exactly the three 5.6 names, chosen from data) and the earlier documents (by seq and
status, so "a read that failed" and "a copy uploaded later" do not reach `prior`).
It reads all of them in one read transaction (`read_snapshot`, one point in time); WI-011's
approve calls it inside its own `BEGIN IMMEDIATE` write transaction, which is then the
snapshot. `docs/RUN_CASE.md` has the details, the functions that write edits, choices and
confirmed quantities, and `mda run-case`. An approved or held document's result is read from
its `DecisionSnapshot`, and approval writes what it allocates (`links[].qty_base`) as
`Allocation` rows (`docs/LEDGER.md`).
