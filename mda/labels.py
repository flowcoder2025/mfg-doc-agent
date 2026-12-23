"""Korean names of the codes the screens show (WI-012): the one table of them.

``named(value)`` gives an enum value's code and Korean name; a screen shows both, or only
the name where the code tells a person nothing (a verdict). Every enum listed here is
covered in full: ``tests/test_web_review.py::test_every_code_has_a_korean_name`` compares
each table with its enum, so a new member fails there and not on a screen.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mdcontract.enums import (
    Basis,
    BlockingCode,
    CheckId,
    CheckResult,
    ChoiceKind,
    DocStatus,
    DocType,
    FailureKind,
    FieldStatus,
    ReviewCode,
    Route,
    RuleId,
    RuleResult,
    SummaryState,
)

from mda.normalize import Verdict
from mda.pages import RejectReason

__all__ = ["FIELD_LABELS", "LABELS", "Named", "named"]


@dataclass(frozen=True, slots=True)
class Named:
    """A code and its Korean name."""

    code: str
    label: str


LABELS: Final[Mapping[type[StrEnum], Mapping[str, str]]] = {
    DocStatus: {
        DocStatus.QUEUED: "읽기 대기",
        DocStatus.READING: "읽는 중",
        DocStatus.READ_FAILED: "읽기 실패",
        DocStatus.REVIEW: "검토 대기",
        DocStatus.NOT_TARGET: "대상 아님",
        DocStatus.APPROVED: "승인",
        DocStatus.HELD: "보류",
    },
    Route: {
        Route.INBOUND: "입고",
        Route.OUTBOUND: "수주",
        Route.NOT_TARGET: "대상 아님",
    },
    DocType: {
        DocType.DELIVERY_NOTE: "거래명세서",
        DocType.PURCHASE_ORDER: "발주서",
        DocType.OTHER: "그 밖의 문서",
    },
    FieldStatus: {
        FieldStatus.READ: "읽음",
        FieldStatus.ABSENT: "문서에 없음",
        FieldStatus.UNREADABLE: "가려져 읽을 수 없음",
    },
    Verdict: {
        Verdict.READ: "읽은 값",
        Verdict.ABSENT: "문서에 없음",
        Verdict.UNREADABLE: "가려져 읽을 수 없음",
        Verdict.MALFORMED: "꼴이 맞지 않음",
        Verdict.EVIDENCE_MISMATCH: "근거와 값이 다름",
    },
    RuleId: {
        RuleId.R1: "받는 쪽",
        RuleId.R2: "거래처",
        RuleId.R3: "발주 찾기",
        RuleId.R4: "발주 상태",
        RuleId.R5: "품목",
        RuleId.R6: "줄 잇기",
        RuleId.R7: "단위",
        RuleId.R8: "수량",
        RuleId.R9: "단가",
        RuleId.R10: "중복",
        RuleId.S1: "받는 쪽",
        RuleId.S2: "거래처",
        RuleId.S5: "품목",
        RuleId.S7: "단위",
        RuleId.S9: "단가",
        RuleId.S10: "중복",
    },
    RuleResult: {
        RuleResult.MATCH: "일치",
        RuleResult.WITHIN: "허용 안의 차이",
        RuleResult.MISMATCH: "불일치",
        RuleResult.NA: "비교할 수 없음",
        RuleResult.HUMAN: "사람이 판단",
    },
    Basis: {
        Basis.AUTO: "자동",
        Basis.HUMAN: "사람이 고름",
    },
    CheckId: {
        CheckId.C1: "수량 x 단가 = 금액",
        CheckId.C2: "줄 금액의 합",
        CheckId.C3: "세액 = 공급가액의 10%(원 미만 버림)",
        CheckId.C4: "공급가액 + 세액 = 합계",
    },
    CheckResult: {
        CheckResult.PASS: "통과",
        CheckResult.FAIL: "실패",
        CheckResult.NA: "계산할 수 없음",
    },
    SummaryState: {
        SummaryState.CLEAN: "어긋난 곳 없음",
        SummaryState.NEEDS_REVIEW: "사유를 적어야 승인됨",
        SummaryState.BLOCKED: "승인할 수 없음",
    },
    BlockingCode: {
        BlockingCode.NOT_TARGET: "대상 문서가 아님",
        BlockingCode.NO_LINES: "줄이 하나도 없음",
        BlockingCode.HUMAN_UNRESOLVED: "사람이 판단할 것이 남음",
        BlockingCode.PO_NOT_MATCHED: "발주가 정해지지 않음",
        BlockingCode.LINE_NOT_LINKED: "발주 줄에 이어지지 않음",
        BlockingCode.CONFIRMED_QTY_EMPTY: "확정 수량이 비어 있음",
        BlockingCode.CUSTOMER_NOT_MATCHED: "고객이 정해지지 않음",
        BlockingCode.QTY_UNREADABLE_OR_ZERO: "수량을 읽지 못했거나 0임",
    },
    ReviewCode: {
        ReviewCode.MISMATCH: "불일치",
        ReviewCode.HUMAN: "사람이 판단",
        ReviewCode.CHECK_FAILED: "검산 실패",
        ReviewCode.NEEDS_CHECK: "확인 필요 항목이 있음",
        ReviewCode.CONFIRMED_QTY_DIFFERS: "확정 수량이 문서 수량과 다름",
    },
    ChoiceKind: {
        ChoiceKind.PO: "발주",
        ChoiceKind.ITEM: "품목",
        ChoiceKind.PO_LINE: "발주 줄",
        ChoiceKind.UNIT: "단위",
        ChoiceKind.DOC_TYPE: "문서 종류",
    },
    FailureKind: {
        FailureKind.TIMEOUT: "시간 초과",
        FailureKind.MALFORMED: "응답의 꼴이 깨짐",
        FailureKind.REFUSAL: "모델이 거절함",
        FailureKind.TRUNCATED: "응답이 잘림",
        FailureKind.PROVIDER_ERROR: "제공사 오류",
        FailureKind.INTERRUPTED: "읽는 중에 멈춤",
    },
    RejectReason: {
        RejectReason.NO_FILES: "파일을 고르지 않았습니다",
        RejectReason.TOO_LARGE: "파일의 합이 20MB를 넘습니다",
        RejectReason.TOO_MANY_PAGES: "8쪽을 넘습니다",
        RejectReason.MIXED_FILES: "PDF는 하나만 따로 올려야 합니다",
        RejectReason.DUPLICATE_NAMES: "이름이 같은 파일이 있습니다",
        RejectReason.ENCRYPTED_PDF: "암호가 걸린 PDF입니다",
        RejectReason.UNREADABLE: "열리지 않는 파일입니다",
        RejectReason.NOT_AN_IMAGE: "PDF, PNG, JPEG 파일이 아닙니다",
    },
}

FIELD_LABELS: Final[Mapping[str, str]] = {
    "doc_number": "문서 번호",
    "issue_date": "발행일",
    "supplier_name": "공급자 상호",
    "supplier_biz_no": "공급자 사업자번호",
    "buyer_name": "받는 쪽 상호",
    "buyer_biz_no": "받는 쪽 사업자번호",
    "po_number": "발주번호",
    "due_date": "납기",
    "delivery_place": "납품 장소",
    "supply_amount": "공급가액",
    "tax_amount": "세액",
    "total_amount": "합계금액",
    "item_code": "품번",
    "item_name": "품명",
    "spec": "규격",
    "unit": "단위",
    "qty": "수량",
    "unit_price": "단가",
    "amount": "금액",
    "note": "비고",
}
"""The extraction's header and line fields (FIELDS.md)."""


def named(value: StrEnum) -> Named:
    """The code and Korean name of a value of one of ``LABELS``' enums."""
    return Named(value.value, LABELS[type(value)][value.value])
