from __future__ import annotations

from datetime import datetime, timezone

from newsclipper.models import ClassifiedItem


FUNDING_EVENT_TERMS = {
    "투자유치",
    "투자 유치",
    "투자를 유치",
    "시리즈a",
    "시리즈b",
    "시리즈c",
    "시리즈d",
    "series a",
    "series b",
    "series c",
    "series d",
    "프리ipo",
    "pre-ipo",
    "상장예비심사",
    "기업공개",
    "스팩합병",
}

DEAL_EVENT_TERMS = {
    "인수 완료",
    "인수 우선협상",
    "우선협상대상자",
    "매각 주관사",
    "매각 추진",
    "실사 착수",
    "본입찰",
    "예비입찰",
    "지분 전량 인수",
    "주식양수도",
    "경영권 양수도",
    "공개매수",
    "자진상폐",
    "합병 결정",
}

WEAK_REPRESENTATIVE_TERMS = {
    "인터뷰",
    "포커스",
    "톺아보기",
    "해설",
    "칼럼",
    "사설",
    "표준계약서",
    "적용 방법",
    "시장 확장",
    "시장 공략",
    "기술 개발",
    "대표 합류",
    "임원 영입",
    "지원 강화",
    "행사",
    "개최",
}
SOURCE_QUALITY_BONUS = {
    "yna.co.kr": 18,
    "newsis.com": 14,
    "dart.fss.or.kr": 20,
}
DART_PRIMARY_FILING_TERMS = {
    "주요사항보고서",
    "증권신고서",
    "공개매수신고서",
    "합병등종료보고서",
}
DART_SECONDARY_FILING_TERMS = {
    "의견표명서",
    "설명서",
    "의결권대리행사권유",
    "참고서류",
}


def representative_sort_key(item: ClassifiedItem) -> tuple[bool, int, int, datetime]:
    published = item.item.published_at or datetime.min.replace(tzinfo=timezone.utc)
    return item.item.origin != "dart", representative_quality(item), item.score, published


def representative_quality(item: ClassifiedItem) -> int:
    title = item.item.title.lower()
    text = f"{item.item.title} {item.item.raw_snippet}".lower()
    score = 0

    if any(term.lower() in title for term in DEAL_EVENT_TERMS):
        score += 40
    elif any(term.lower() in text for term in DEAL_EVENT_TERMS):
        score += 18

    if any(term.lower() in title for term in FUNDING_EVENT_TERMS):
        score += 36
    elif any(term.lower() in text for term in FUNDING_EVENT_TERMS):
        score += 14

    if item.stage == "VC/스타트업 투자" and any(term.lower() in title for term in FUNDING_EVENT_TERMS):
        score += 16
    if item.stage == "전략적 투자" and any(term in title for term in ["전략적 투자", "지분 투자", "추가 투자", "1대 주주"]):
        score += 12
    if item.stage == "확정 딜/공시" and any(term.lower() in title for term in ["완료", "계약 체결", "거래 종결", "공개매수"]):
        score += 12

    if any(term.lower() in title for term in WEAK_REPRESENTATIVE_TERMS):
        score -= 30
    if item.item.origin == "dart":
        if any(term.lower() in title for term in DART_PRIMARY_FILING_TERMS):
            score += 24
        if any(term.lower() in title for term in DART_SECONDARY_FILING_TERMS):
            score -= 18
    source = item.item.source.lower()
    score += max((bonus for domain, bonus in SOURCE_QUALITY_BONUS.items() if source == domain or source.endswith("." + domain)), default=0)
    if "?" in item.item.title or any(term in title for term in ["관련?", "왜?", "왜 "]):
        score -= 10
    if item.item.origin == "dart":
        score -= 4
    return score
