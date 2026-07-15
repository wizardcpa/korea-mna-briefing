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


def normalize_dart_report_name(value: str) -> str:
    return re.sub(r"[\sㆍ·()\[\]{}_-]+", "", value).lower()


def is_supporting_financial_report(value: str) -> bool:
    normalized = normalize_dart_report_name(value)
    return any(term in normalized for term in SUPPORTING_FINANCIAL_REPORT_TERMS)
