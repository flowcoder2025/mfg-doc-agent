"""Exhaustive branches over the contract's closed sets (plan 1: enums with
``assert_never`` at the end). mypy checks this module in strict mode; the test
in ``tests/test_contract.py`` removes one branch per function and shows that
mypy then fails."""

from typing import assert_never

from mdcontract.enums import ChoiceKind, FailureKind, RuleResult, SummaryState


def rule_result_label(result: RuleResult) -> str:
    match result:
        case RuleResult.MATCH:
            return "match"
        case RuleResult.WITHIN:
            return "within"
        case RuleResult.MISMATCH:
            return "mismatch"
        case RuleResult.NA:
            return "na"
        case RuleResult.HUMAN:
            return "human"
        case _:
            assert_never(result)


def summary_state_label(state: SummaryState) -> str:
    match state:
        case SummaryState.CLEAN:
            return "clean"
        case SummaryState.NEEDS_REVIEW:
            return "needs_review"
        case SummaryState.BLOCKED:
            return "blocked"
        case _:
            assert_never(state)


def failure_kind_label(kind: FailureKind) -> str:
    match kind:
        case FailureKind.TIMEOUT:
            return "timeout"
        case FailureKind.MALFORMED:
            return "malformed"
        case FailureKind.REFUSAL:
            return "refusal"
        case FailureKind.TRUNCATED:
            return "truncated"
        case FailureKind.PROVIDER_ERROR:
            return "provider_error"
        case FailureKind.INTERRUPTED:
            return "interrupted"
        case _:
            assert_never(kind)


def choice_kind_label(kind: ChoiceKind) -> str:
    match kind:
        case ChoiceKind.PO:
            return "po"
        case ChoiceKind.ITEM:
            return "item"
        case ChoiceKind.PO_LINE:
            return "po_line"
        case ChoiceKind.UNIT:
            return "unit"
        case ChoiceKind.DOC_TYPE:
            return "doc_type"
        case _:
            assert_never(kind)
