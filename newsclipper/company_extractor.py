from __future__ import annotations

import re

from newsclipper.models import NewsItem
from newsclipper.text import clean_html_text


COMPANY_SPLIT_RE = re.compile(r"\s*(?:,|·|/|\s+및\s+|\s+와\s+|\s+과\s+|\s+의\s+)\s*")
LEADING_BRACKET_RE = re.compile(r"^\[[^\]]+\]\s*")
CORP_REPORT_RE = re.compile(r"^(.+?)\s*-\s*")

STOPWORDS = {
    "공정위",
    "국내외",
    "대기업",
    "전략적 투자자",
    "사모펀드",
    "투자은행",
    "회사",
    "기업",
    "자회사",
    "계열사",
    "플랫폼",
    "운영사",
    "제작사",
    "업체",
    "요청",
    "의견",
    "증권사",
    "증권사들",
    "증권업계",
    "경쟁",
    "사업자",
    "사업자의",
    "쟁점",
    "수반하",
    "높아지",
    "주가",
    "주가조작",
    "이어",
    "순이익",
    "일가",
    "수혜",
    "주목",
    "파트너사",
    "개발하",
    "억제하",
    "규모",
    "운영",
    "운영하",
    "대한",
    "대표",
    "저평",
    "임원들",
    "원에",
    "인수했다",
    "2조650억원에",
    "협력사들",
    "신설법인",
    "사업부문",
    "계약",
    "매장",
    "주체",
    "회생절차",
    "이행하",
    "향후에",
    "높인다",
    "경영",
    "보험사",
    "금융사",
    "금융권",
    "원매자",
    "원매자들",
    "단계",
    "정식",
    "고수하다",
    "시가총액",
    "관심",
    "구도",
    "진행하",
    "벌이",
    "있다",
    "전달하",
    "부담",
    "들여다보",
    "강화하",
    "몸값",
    "낮추니",
    "불붙",
    "키우",
    "공개매수자",
    "공개매수",
    "기간",
    "잔여",
    "보통주",
    "참여여부",
    "대상",
    "주관사",
    "후에",
    "원하",
    "희망하",
    "허용하",
    "법령",
    "마무리하",
    "가격",
    "수량",
    "완료한다",
    "이후",
    "다음",
    "이들",
    "답하",
    "해시",
    "머니투데",
    "기업가치",
    "투자금",
}

PARTICLE_SUFFIXES = ("에게", "에서", "으로", "은", "는", "이", "가", "을", "를", "와", "과", "간", "에", "로")

ACTION_MARKERS = [
    " 인수",
    " 합병",
    " 매각",
    " 지분",
    " 경영권",
    " 기업결합",
    " 우선협상대상자",
    " 투자 유치",
    " 투자유치",
    " 인수금융",
    " 예비심사",
    " 계약 체결",
]


def extract_companies(item: NewsItem) -> list[str]:
    existing = item.metadata.get("companies")
    if isinstance(existing, list) and existing:
        return [str(value) for value in existing if str(value).strip()]
    if isinstance(existing, str) and existing.strip():
        return [existing.strip()]

    candidates: list[str] = []
    title = LEADING_BRACKET_RE.sub("", clean_html_text(item.title))
    snippet = clean_html_text(item.raw_snippet)

    if item.origin == "dart":
        match = CORP_REPORT_RE.search(title)
        if match:
            candidates.append(match.group(1))

    candidates.extend(_from_title(title))
    candidates.extend(_from_known_phrases(title))
    candidates.extend(_from_known_phrases(snippet))

    return _clean_candidates(candidates)


def attach_companies(item: NewsItem) -> None:
    companies = extract_companies(item)
    if companies:
        item.metadata["companies"] = companies


def _from_title(title: str) -> list[str]:
    cut_at = len(title)
    for marker in ACTION_MARKERS:
        idx = title.find(marker)
        if idx >= 1:
            cut_at = min(cut_at, idx)
    lead = title[:cut_at].strip()
    if not lead:
        return []
    return COMPANY_SPLIT_RE.split(lead)


def _from_known_phrases(text: str) -> list[str]:
    patterns = [
        r"([가-힣A-Za-z0-9&]+),?\s*(?:추가|후속|시드|프리\s?A|Pre-?A|시리즈\s?[A-E]|Series\s?[A-E])?\s*투자\s*유치",
        r"([가-힣A-Za-z0-9]+)[은는이가]\s+",
        r"\b([A-Za-z&]{2,})\b\s*,",
        r"([가-힣A-Za-z0-9]+)(?:에|에게)\s+(?:주주가치|주주행동|캠페인|저평가)",
        r"([가-힣A-Za-z0-9]+)\s+대상\s+(?:주주가치|주주행동|캠페인|저평가)",
        r"([가-힣A-Za-z0-9]+(?:PE|PEF|스팩\d+호)?)가\s+[가-힣A-Za-z0-9]+",
        r"([가-힣A-Za-z0-9]+)\s+지분",
        r"([가-힣A-Za-z0-9]+)\s+경영권",
        r"([가-힣A-Za-z0-9]+)\s+인수",
        r"([가-힣A-Za-z0-9]+)\s+매각",
        r"([가-힣A-Za-z0-9]+)\s+합병",
        r"^([가-힣A-Za-z0-9]+)\s+(?:승계|지배구조|오너|후계|경영권)",
        r"([가-힣A-Za-z0-9]+)\s+오너",
    ]
    found: list[str] = []
    for pattern in patterns:
        found.extend(re.findall(pattern, text))
    return found


def _clean_candidates(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = raw.strip(" .,:;()[]'\"‘’“”")
        if "…" in value:
            value = value.rsplit("…", 1)[-1]
        if "⋯" in value:
            value = value.rsplit("⋯", 1)[-1]
        value = value.replace("주식회사 ", "").replace("(주)", "").strip()
        value = _strip_particle(value)
        if not value or value in STOPWORDS:
            continue
        if _looks_like_amount(value):
            continue
        if re.search(r"[^가-힣A-Za-z0-9& ]", value):
            continue
        if " " in value and not value.endswith(("PE", "PEF", "스팩")):
            continue
        if any(word in value for word in ["논란", "수준", "가능성", "검토", "추진", "파트너사"]):
            continue
        if len(value) < 2 or len(value) > 24:
            continue
        if value not in seen:
            result.append(value)
            seen.add(value)
    return result[:5]


def _strip_particle(value: str) -> str:
    for suffix in PARTICLE_SUFFIXES:
        if value.endswith(suffix) and len(value) > 2:
            return value[: -len(suffix)]
    return value


def _looks_like_amount(value: str) -> bool:
    normalized = value.replace(",", "").strip()
    return bool(re.fullmatch(r"\d+(?:조\d+억|조|억|만)?(?:원|억원|조원|만원)?", normalized))
