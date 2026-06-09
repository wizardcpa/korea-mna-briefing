from __future__ import annotations

import re

from newsclipper.company_extractor import attach_companies
from newsclipper.models import ClassifiedItem, NewsItem


DEFAULT_STAGE = "확인 필요"
DEFAULT_SECTOR = "기타"
FAILED_DEAL_STAGE = "딜 무산/후속"
GOVERNANCE_STAGE = "지배구조/승계"
FAILED_DEAL_TERMS = ["불발", "무산", "철회", "취소", "결렬", "중단"]
TRANSACTION_TERMS = [
    "인수",
    "합병",
    "매각",
    "지분",
    "영업양수",
    "영업양도",
    "주식양수도",
    "기업결합",
    "공개매수",
    "우선협상",
    "본입찰",
    "예비입찰",
    "실사",
    "스팩",
    "인수금융",
    "타법인 주식",
]
CAPITAL_MARKET_TERMS = [
    "IPO",
    "기업공개",
    "상장 신청",
    "상장신청",
    "상장예비심사",
    "상장 예비심사",
    "합병상장",
    "공모주",
    "스팩",
    "SPAC",
    "프리IPO",
    "프리 IPO",
    "상장 절차",
    "투자유치",
    "시리즈",
    "벤처캐피탈",
    "VC",
    "엑시트",
]
REGULATORY_DEAL_TERMS = [
    "기업결합",
    "조건부 승인",
    "기업결합 승인",
    "기업결합 불허",
    "인수",
    "합병",
    "매각",
    "지분",
    "공개매수",
    "영업양수",
    "영업양도",
    "주식양수도",
]
GOVERNANCE_TERMS = [
    "승계",
    "후계자",
    "지배구조",
    "경영권",
    "주주행동",
    "행동주의",
    "오너",
    "상속",
    "상속세",
    "계열분리",
    "2세",
    "3세",
    "4세",
    "장남",
    "차남",
    "3남",
]
EDITORIAL_TERMS = ["사설", "칼럼", "기고", "오피니언"]
STRONG_TRANSACTION_PHRASES = [
    "경영권 인수",
    "경영권 매각",
    "회사 매각",
    "매각 추진",
    "매각 검토",
    "매각 불발",
    "매각 본입찰",
    "매각 예비입찰",
    "인수 완료",
    "인수 계약",
    "인수계약",
    "관계사 인수",
    "지분 인수",
    "지분 전량 인수",
    "지분 매각",
    "지분 전량 매각",
    "주식양수도",
    "영업양수",
    "영업양도",
    "합병 결정",
    "스팩 합병",
    "스팩합병",
    "기업결합",
    "공개매수",
    "매각 우선협상",
    "인수 우선협상",
    "인수전",
    "매각 주관사",
    "인수금융",
    "타법인 주식",
    "인수희망자",
    "실사 시작",
    "실사 돌입",
    "실사 착수",
    "부동산 매각",
    "품는",
    "품었다",
    "품어",
    "품게",
    "새 주인",
    "새주인",
    "매물로",
]
WEAK_CONFIRMATION_TERMS = {"공시", "계약 체결", "승인", "심사"}


def classify_item(item: NewsItem, queries_config: dict) -> ClassifiedItem:
    attach_companies(item)
    text = f"{item.title} {item.raw_snippet}"
    exclude_tags = _matched_keywords(text, queries_config.get("exclude_keywords", []))
    stage, stage_tags = _classify_stage(item.title, item.raw_snippet, queries_config.get("stage_keywords", {}), item.origin, bool(exclude_tags))
    sector, sector_tags = _classify_sector(text, queries_config.get("sector_keywords", {}))
    risk_tags = _matched_keywords(text, queries_config.get("risk_keywords", []))
    score = _score_item(item, stage, risk_tags)
    confidence = _confidence(item, stage, risk_tags)
    needs_review = confidence != "높음" or bool(risk_tags)
    summary = make_summary(item, stage)
    tags = sorted(set(stage_tags + sector_tags + risk_tags + exclude_tags + [item.origin]))
    return ClassifiedItem(
        item=item,
        stage=stage,
        sector=sector,
        confidence=confidence,
        score=score,
        summary=summary,
        tags=tags,
        needs_review=needs_review,
    )


def is_relevant(item: NewsItem, classified: ClassifiedItem) -> bool:
    text = f"{item.title} {item.raw_snippet}"
    title = item.title
    if classified.item.origin == "dart":
        return True
    if _has_noise_tag(classified):
        return False
    if classified.stage == DEFAULT_STAGE:
        return False
    if classified.stage in {"확정 딜/공시", "진행 중 딜/매각설", FAILED_DEAL_STAGE}:
        return _has_strong_transaction_signal(title)
    if _has_strong_transaction_signal(title):
        return True
    if classified.stage == "공정위/규제":
        return _has_regulatory_deal_signal(text, title=title)
    if classified.stage == "스타트업/VC":
        return _has_capital_market_signal(title)
    if classified.stage == GOVERNANCE_STAGE:
        return _has_governance_signal(classified, text)
    return False


def make_summary(item: NewsItem, stage: str) -> str:
    base = item.title.strip()
    base = re.sub(r"^\[[^\]]+\]\s*", "", base)
    if stage == "확정 딜/공시":
        return f"공시 또는 확정 발표 기반으로 확인된 M&A 관련 건입니다: {base}"
    if stage == "진행 중 딜/매각설":
        return f"보도 기준 진행 중인 딜 또는 매각 가능성으로 분류됩니다: {base}"
    if stage == FAILED_DEAL_STAGE:
        return f"인수, 합병, 매각이 무산됐거나 후속 모니터링이 필요한 항목입니다: {base}"
    if stage == "스타트업/VC":
        return f"스타트업, VC, 투자유치 또는 엑시트 관점에서 확인할 항목입니다: {base}"
    if stage == "공정위/규제":
        return f"기업결합 심사 또는 규제 변화와 연결된 항목입니다: {base}"
    if stage == GOVERNANCE_STAGE:
        return f"경영권, 승계, 지배구조 변화 관점에서 모니터링할 항목입니다: {base}"
    return f"M&A 관련성 확인이 필요한 후보입니다: {base}"


def _classify_stage(title: str, snippet: str, stage_keywords: dict[str, list[str]], origin: str, has_exclude_signal: bool = False) -> tuple[str, list[str]]:
    text = f"{title} {snippet}"
    if origin == "dart":
        return "확정 딜/공시", ["공시"]
    if has_exclude_signal and not _has_strong_transaction_signal(text):
        return DEFAULT_STAGE, []

    governance_matches = _matched_keywords(text, stage_keywords.get(GOVERNANCE_STAGE, []))
    if governance_matches and not _has_strong_transaction_signal(title):
        return GOVERNANCE_STAGE, governance_matches

    if "공정위" in title or "기업결합" in title:
        matches = _matched_keywords(text, stage_keywords.get("공정위/규제", []))
        if matches:
            return "공정위/규제", matches

    capital_matches = _matched_keywords(text, stage_keywords.get("스타트업/VC", []))
    if capital_matches and _has_capital_market_signal(title):
        return "스타트업/VC", capital_matches

    if "스팩" in text and "합병" in text:
        return "스타트업/VC", ["스팩", "합병"]

    if _has_failed_deal_signal(text) and _has_strong_transaction_signal(text):
        return FAILED_DEAL_STAGE, _matched_keywords(text, FAILED_DEAL_TERMS)

    for stage, keywords in stage_keywords.items():
        if stage == "공정위/규제":
            continue
        matches = _matched_keywords(text, keywords)
        if stage == "확정 딜/공시" and not _has_strong_transaction_signal(text):
            matches = [match for match in matches if match not in WEAK_CONFIRMATION_TERMS]
        if matches:
            if stage in {"확정 딜/공시", "진행 중 딜/매각설", FAILED_DEAL_STAGE} and not _has_strong_transaction_signal(title):
                continue
            return stage, matches
    return DEFAULT_STAGE, []


def _classify_sector(text: str, sector_keywords: dict[str, list[str]]) -> tuple[str, list[str]]:
    best_sector = DEFAULT_SECTOR
    best_matches: list[str] = []
    for sector, keywords in sector_keywords.items():
        matches = _matched_keywords(text, keywords)
        if len(matches) > len(best_matches):
            best_sector = sector
            best_matches = matches
    return best_sector, best_matches


def _matched_keywords(text: str, keywords: list[str]) -> list[str]:
    lowered = text.lower()
    return [keyword for keyword in keywords if keyword.lower() in lowered]


def _score_item(item: NewsItem, stage: str, risk_tags: list[str]) -> int:
    score = 40
    text = f"{item.title} {item.raw_snippet}"
    if item.origin == "dart":
        score += 35
    if stage == "확정 딜/공시":
        score += 25
    elif stage == "공정위/규제":
        score += 20
    elif stage == "진행 중 딜/매각설":
        score += 12
    elif stage == FAILED_DEAL_STAGE:
        score += 4
    elif stage == "스타트업/VC":
        score += 8
    elif stage == GOVERNANCE_STAGE:
        score += 2
    if "단독" in risk_tags:
        score += 5
    if any(tag in risk_tags for tag in ["검토", "가능성", "루머"]):
        score -= 12
    if _has_failed_deal_signal(text):
        score -= 18
    relevant_signal = (
        _has_strong_transaction_signal(item.title)
        or _has_capital_market_signal(text)
        or _has_regulatory_deal_signal(text, title=item.title)
        or (stage == GOVERNANCE_STAGE and any(term in text for term in GOVERNANCE_TERMS))
    )
    if item.origin != "dart" and not relevant_signal:
        score -= 25
    return max(0, min(score, 100))


def _confidence(item: NewsItem, stage: str, risk_tags: list[str]) -> str:
    if item.origin == "dart":
        return "높음"
    if stage == FAILED_DEAL_STAGE:
        return "보통"
    if stage == GOVERNANCE_STAGE:
        return "보통"
    if not _has_strong_transaction_signal(f"{item.title} {item.raw_snippet}"):
        return "보통" if stage != DEFAULT_STAGE else "낮음"
    if stage in {"공정위/규제", "확정 딜/공시"} and not risk_tags:
        return "높음"
    if any(tag in risk_tags for tag in ["가능성", "알려졌다", "전해졌다", "루머"]):
        return "낮음"
    return "보통"


def _has_transaction_signal(text: str) -> bool:
    return any(term in text for term in TRANSACTION_TERMS)


def _has_strong_transaction_signal(text: str) -> bool:
    return any(term.lower() in text.lower() for term in STRONG_TRANSACTION_PHRASES)


def _has_capital_market_signal(text: str) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in CAPITAL_MARKET_TERMS)


def _has_regulatory_deal_signal(text: str, title: str | None = None) -> bool:
    lowered = text.lower()
    headline = title or text
    headline_lowered = headline.lower()
    if "기업결합" in headline_lowered:
        return True
    headline_regulatory_terms = REGULATORY_DEAL_TERMS + ["제동", "불허", "승인", "조건부"]
    if "공정위" in headline and any(term.lower() in headline_lowered for term in headline_regulatory_terms):
        return True
    if _has_strong_transaction_signal(headline) and ("공정위" in text or "기업결합" in text):
        return True
    if "공정위" not in headline:
        return False
    return any(term.lower() in headline_lowered for term in REGULATORY_DEAL_TERMS)


def _has_governance_signal(item: ClassifiedItem, text: str) -> bool:
    if any(term in text for term in EDITORIAL_TERMS):
        return False
    headline = item.item.title
    companies = item.item.metadata.get("companies") or []
    if isinstance(companies, str):
        companies = [companies]
    meaningful_companies = [
        str(company)
        for company in companies
        if str(company) not in {"기업", "중소기업", "일본", "시장", "정부"}
    ]
    return bool(meaningful_companies) and any(term in headline for term in GOVERNANCE_TERMS)


def _has_failed_deal_signal(text: str) -> bool:
    return any(term in text for term in FAILED_DEAL_TERMS)


def _has_noise_tag(item: ClassifiedItem) -> bool:
    noise_terms = {
        "인수위원장",
        "인수위원회",
        "대통령직인수위원회",
        "도지사 인수위",
        "시장직 인수위",
        "당선인 인수위",
        "수주 계약",
        "공급계약",
        "할인",
        "세일",
        "원더컬리",
        "유증",
        "유상증자",
        "허가권",
        "재생에너지 허가",
        "재개발",
        "재건축",
        "수의계약",
        "공동 개발",
        "에너지 안보",
        "공동대표 선임",
        "대표 선임",
        "체제 정비",
        "대왕고래",
        "동해 심해",
        "심해가스전",
        "가스전 공동개발",
        "가스전 공동 개발",
        "특징주",
        "약세",
        "강세",
        "백화점은 날고",
        "보증 리스크",
        "소송",
        "파업",
        "수수료 수익",
        "주요공시",
        "주요 공시",
        "오늘의 공시",
        "장 마감 후 주요공시",
        "장마감 후 주요공시",
        "공시 라운드업",
        "사설",
        "칼럼",
        "기고",
        "오피니언",
        "AI 윤리",
        "준신위",
        "신뢰 회복",
        "매대 텅",
        "맥주 칸",
        "보리차",
        "가보니",
        "인선 지연",
        "재팬 디스카운트",
        "영업 현장",
        "가업승계 세제",
        "사후관리 부담",
        "일본 주총",
    }
    return any(tag in noise_terms for tag in item.tags)
