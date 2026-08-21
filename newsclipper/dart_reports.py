from __future__ import annotations

import re


SUPPORTING_FINANCIAL_REPORT_TERMS = {
    "감사보고서",
    "감사보고서제출",
    "검토보고서",
    "반기보고서",
    "분기보고서",
    "사업보고서",
    "연결감사보고서",
    "연결검토보고서",
    "연결재무제표",
    "재무제표",
}
TRANSACTION_CANCELLATION_REPORT_TERMS = {
    "기업인수목적회사관련합병취소부인사실발생",
    "합병취소결정",
    "합병계약해제",
}
ACQUISITION_DECISION_REPORT_TERMS = {
    "타법인주식취득결정",
    "타법인주식및출자증권취득결정",
    "타법인주식및출자증권양수결정",
    "출자증권취득결정",
}
TRANSACTION_WITHDRAWAL_TERMS = {
    "철회",
    "취소",
}


def normalize_dart_report_name(value: str) -> str:
    return re.sub(r"[\sㆍ·()\[\]{}_-]+", "", value).lower()


def is_supporting_financial_report(value: str) -> bool:
    normalized = normalize_dart_report_name(value)
    return any(term in normalized for term in SUPPORTING_FINANCIAL_REPORT_TERMS)


def is_transaction_cancellation_report(value: str) -> bool:
    normalized = normalize_dart_report_name(value)
    return is_acquisition_withdrawal_report(normalized) or any(
        term in normalized
        for term in TRANSACTION_CANCELLATION_REPORT_TERMS
    )


def is_acquisition_withdrawal_report(value: str) -> bool:
    """Identify a withdrawn share-acquisition decision across DART forms.

    DART can disclose one withdrawal both as a corrected acquisition-decision
    report and as ``기타주요경영사항``.  The form name is therefore weaker
    than the paired underlying action and terminal outcome.
    """

    normalized = normalize_dart_report_name(value)
    return (
        any(term in normalized for term in ACQUISITION_DECISION_REPORT_TERMS)
        and any(term in normalized for term in TRANSACTION_WITHDRAWAL_TERMS)
    )
