from __future__ import annotations

from newsclipper import regex as re
from datetime import datetime, timezone
from urllib.parse import urlsplit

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
    "상장 예비심사",
    "상장예심",
    "상장 예심",
    "기업공개",
    "ipo",
    "스팩합병",
}

DEAL_EVENT_TERMS = {
    "인수 완료",
    "인수 계약",
    "인수계약",
    "인수 우선협상",
    "우선협상대상자",
    "매각 주관사",
    "매각 추진",
    "매각 검토",
    "매각 저울질",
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
    "신청 접수",
    "주간투자동향",
    "주간 투자동향",
    "행사",
    "개최",
    "52주",
    "최고가",
    "최저가",
    "프리마켓",
    "애프터마켓",
    "주가 상승",
    "주가 하락",
    "주가 급등",
    "주가 급락",
    "상한가",
    "하한가",
    "고공행진",
    "슈퍼사이클",
    "ipo 시장",
    "공모주 시장",
    "한 곳에 그친",
    "후계자 양성",
    "상속 다툼",
    "상속세",
    "입법 오리무중",
    "업무협약",
    "협력체계",
    "m&a 매칭",
    "원스톱 지원",
    "항소심",
    "시세조종",
    "회고",
    "되짚",
    "ipo 주관사",
    "ipo 주간사",
    "ipo 순위",
    "공모주 펀드",
    "공모주펀드",
    "공모시장 냉기",
    "ipo 불황",
    "ipo 본격화",
    "상장 재시동",
    "속도 조절론",
    "지배구조 리스크",
    "흔들리는 오너십",
}
CONCRETE_IPO_MILESTONE_TERMS = {
    "상장예비심사 청구",
    "상장 예비심사 청구",
    "상장예심 청구",
    "상장예비심사 신청",
    "상장 예비심사 신청",
    "상장예심 신청",
    "상장예비심사 통과",
    "상장 예비심사 통과",
    "상장예심 통과",
    "상장예비심사를 통과",
    "상장 예비심사를 통과",
    "상장예심을 통과",
    "상장예비심사 승인",
    "상장 예비심사 승인",
    "상장예심 승인",
    "상장예비심사를 승인",
    "상장 예비심사를 승인",
    "증권신고서 제출",
    "공모가 확정",
    "수요예측 착수",
    "일반청약",
    "신규상장",
    "상장 승인",
    "상장일 확정",
}
GENERIC_IPO_REPRESENTATIVE_TERMS = {
    "상반기 ipo",
    "하반기 ipo",
    "ipo도 반토막",
    "ipo 급감",
    "ipo 불황",
    "ipo 시장",
    "ipo 순위",
    "ipo 주관사",
    "ipo 주간사",
    "공모시장",
    "공모주 펀드",
    "공모주펀드",
    "연간 공모",
    "ipo 본격화",
    "ipo 시동",
    "ipo 채비",
    "상장 재시동",
    "상장 채비",
    "속도 조절론",
}
NON_EVENT_REPRESENTATIVE_TERMS = {
    "인수위원회",
    "인수위원장",
    "인수위",
    "m&a·인수금융",
    "m&a 매칭",
    "인수금융 연계",
    "원스톱 지원",
    "업무협약",
    "협력체계",
    "시세조종",
    "항소심",
    "지배구조 리스크",
    "흔들리는 오너십",
}
DEAL_DENIAL_HEADLINE_TERMS = {
    "금시초문",
    "사실무근",
    "인수설 부인",
    "매각설 부인",
    "합병설 부인",
    "추진 없다",
    "계획 없다",
    "확정된 바 없다",
    "확정된 바 없어",
    "확정된 사항 없다",
    "확정된 사항 없어",
    "결정된 바 없다",
    "결정된 바 없어",
    "결정된 사항 없다",
    "결정된 사항 없어",
    "정해진 바 없다",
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
TITLE_AMOUNT_RE = re.compile(
    r"(?<!\d)\d[\d,]*(?:\.\d+)?\s*(?:조\s*\d*\s*억\s*원|조원|조|억원|억\s*원|억달러|억\s*달러|만달러|만\s*달러)",
    flags=re.IGNORECASE,
)
TITLE_TRANSACTION_ACTION_RE = re.compile(
    r"(?:경영권\s*)?(?:인수|매각|양수도)|합병|공개매수",
    flags=re.IGNORECASE,
)


def representative_sort_key(item: ClassifiedItem) -> tuple[bool, int, int, datetime]:
    published = item.item.published_at or datetime.min.replace(tzinfo=timezone.utc)
    return item.item.origin != "dart", representative_quality(item), item.score, published


def is_photo_caption(item: ClassifiedItem) -> bool:
    """Use explicit media provenance, never a generic mention of a photograph.

    Yonhap's PYH namespace is a photo wire even when its caption repeats the
    news headline. A normal article containing an image credit is still news.
    This affects presentation preference only; a sole informative caption is
    retained as evidence rather than discarded from the event.
    """
    if item.item.origin == "dart":
        return False
    parsed = urlsplit(item.item.url)
    host = (parsed.hostname or "").lower()
    if (host == "yna.co.kr" or host.endswith(".yna.co.kr")) and re.search(
        r"/view/PYH\d+", parsed.path, re.IGNORECASE,
    ):
        return True
    if str(item.item.metadata.get("content_type") or "").lower() in {
        "photo", "photo_caption", "photo-caption", "photograph",
    }:
        return True
    return bool(re.match(r"\s*[\[(](?:포토|사진|포토뉴스|사진뉴스)[\])]", item.item.title))


def representative_quality(item: ClassifiedItem) -> int:
    title = item.item.title.lower()
    text = f"{item.item.title} {item.item.raw_snippet}".lower()
    score = 0
    if is_photo_caption(item):
        score -= 160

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
    if item.stage == "확정 딜/공시" and any(
        term.lower() in title
        for term in ["완료", "계약 체결", "인수 계약", "인수계약", "거래 종결", "공개매수"]
    ):
        score += 12
    if any(term in title for term in DEAL_DENIAL_HEADLINE_TERMS):
        # A current denial is more informative than the speculative report it
        # corrects, and should become the representative within that cluster.
        # Denials now remain in the active-rumor section, so representative
        # priority must not depend on the legacy failed-stage label.
        score += 44

    # Prefer a headline that lets a reader identify the parties, action and
    # materiality without opening the link.  This is deliberately a modest
    # representative-only bonus; it does not infer that an amount is the
    # purchase price or alter the underlying classification.
    if TITLE_AMOUNT_RE.search(title):
        score += 16
    if "기업가치" in title:
        score += 4
    if "," in title and TITLE_TRANSACTION_ACTION_RE.search(title):
        score += 10
    if "," in title and TITLE_AMOUNT_RE.search(title) and TITLE_TRANSACTION_ACTION_RE.search(title):
        score += 8
    if item.item.origin != "dart" and "최대주주 변경" in title and "수반" in title:
        score -= 10

    if any(term.lower() in title for term in WEAK_REPRESENTATIVE_TERMS):
        score -= 30
    has_concrete_ipo_milestone = any(term in title for term in CONCRETE_IPO_MILESTONE_TERMS)
    if not has_concrete_ipo_milestone and any(term in title for term in GENERIC_IPO_REPRESENTATIVE_TERMS):
        score -= 48
    if any(term in title for term in NON_EVENT_REPRESENTATIVE_TERMS):
        score -= 44
    if re.search(r"\d+개사", title) and any(term in title for term in ["한국거래소", "코스닥"]):
        score -= 36
    if item.item.origin == "dart":
        if any(term.lower() in title for term in DART_PRIMARY_FILING_TERMS):
            score += 24
        if any(term.lower() in title for term in DART_SECONDARY_FILING_TERMS):
            score -= 18
    source = item.item.source.lower()
    score += max((bonus for domain, bonus in SOURCE_QUALITY_BONUS.items() if source == domain or source.endswith("." + domain)), default=0)
    if "?" in item.item.title or any(term in title for term in ["관련?", "왜?", "왜 "]):
        score -= 10
    if item.item.title.rstrip().endswith(("...", "…")):
        score -= 6
    if item.item.origin == "dart":
        score -= 4
    return score
