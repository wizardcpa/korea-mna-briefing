from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from newsclipper.item_quality import representative_sort_key
from newsclipper.models import ClassifiedItem


TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9&]+")
GENERIC_TOKENS = {
    "관련",
    "추가",
    "변수",
    "거래",
    "속도",
    "실사",
    "본실사",
    "착수",
    "돌입",
    "매각",
    "인수",
    "지분",
    "법인",
    "가능성",
    "검토",
    "추진",
    "최대",
    "최대주주",
    "주주",
    "상장",
    "ipo",
    "기업공개",
    "뉴스브리핑",
    "뉴스",
    "브리핑",
    "단독",
    "전량",
    "재무적",
    "투자자",
    "fi",
    "사모펀드",
    "보유",
    "경영",
    "효율화",
    "이커머스",
    "강화",
    "기업가치",
    "평가",
    "업체",
    "확대",
    "베팅",
    "공정위",
    "규제",
    "기업결합",
    "승인",
    "조건부",
    "심사",
    "착수",
    "제동",
    "불허",
    "승계",
    "지배구조",
    "오너",
    "후계자",
    "상속",
    "경영권",
    "주가",
    "주가조작",
    "일가",
    "수혜",
    "주목",
    "사퇴",
    "물러난",
    "물러났다",
    "한마디",
    "대통령",
    "파트너사",
    "규모",
    "대규모",
    "순이익",
    "건조",
    "동사",
    "업계",
    "이번",
    "전환점",
    "착수한다",
    "만드",
    "만들겠다",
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
    "오너",
    "회장",
    "회장의",
    "장남",
    "차남",
    "3세",
    "4세",
    "확대",
    "리스크",
    "우려",
    "거래재개냐",
}
GENERIC_COMPANY_TOKENS = {
    "시장",
    "정부",
    "업계",
    "관계자들",
    "소식통들",
    "법인",
    "추가",
    "사실",
    "속도",
    "거래",
    "변수",
    "전량",
    "투자자",
    "fi",
    "사모펀드",
    "요청",
    "의견",
    "증권사",
    "증권사들",
    "증권업계",
    "경쟁",
    "사업자",
    "사업자의",
    "쟁점",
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
    "건조",
    "동사",
    "인수",
    "매각",
    "업계",
    "이번",
    "전환점",
    "착수한다",
    "만드",
    "만들겠다",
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
}
FUZZY_CLUSTER_STAGES = {"공정위/규제", "지배구조/승계"}
DEAL_FUZZY_CLUSTER_STAGES = {"진행 중 딜/매각설", "확정 딜/공시", "딜 무산/후속"}
REGULATORY_STAGE = "공정위/규제"
FUNDING_NON_SUBJECTS = {
    "prea",
    "seed",
    "seriesa",
    "seriesb",
    "seriesc",
    "seriesd",
    "seriese",
    "기업가치",
    "스타트업",
    "시드",
    "시리즈a",
    "시리즈b",
    "시리즈c",
    "시리즈d",
    "시리즈e",
    "투자",
    "투자유치",
    "프리a",
}
CANONICAL_ENTITY_ALIASES = {
    "ns홈쇼핑": ("ns홈쇼핑", "엔에스홈쇼핑"),
    "홈플러스익스프레스": ("홈플러스익스프레스", "홈플익스프레스", "홈플러스익스", "홈플익스"),
    "ssg닷컴": ("ssg닷컴", "ssgcom", "쓱닷컴"),
    "네이버": ("네이버", "네이버파이낸셜", "네이버페"),
    "두나무": ("두나무",),
    "대한항공": ("대한항공", "korean air"),
    "아시아나항공": ("아시아나항공", "아시아나", "asiana"),
    "ta어소시에이츠": ("ta어소시에이츠", "ta어소", "ta associates"),
    "시지바이오": ("시지바이오", "cgbio", "cg bio"),
    "원스토어": ("원스토어",),
    "넥써쓰": ("넥써쓰", "nexus", "nexxus"),
    "삼성전자": ("삼성전자",),
    "엘리먼트": ("엘리먼트", "엘리먼트바이오사이언스", "element", "elementbio"),
    "큐라클": ("큐라클",),
    "맵틱스": ("맵틱스",),
    "메멘토메디신": ("메멘토메디신", "메멘토", "memento", "mmt205"),
    "바임": ("바임", "쥬베룩"),
    "태광산업": ("태광산업", "태광"),
    "케이조선": ("케이조선", "k조선"),
    "fcp": ("fcp", "플래쉬라이트캐피탈", "플래쉬라이트캐피탈파트너스", "flashlight"),
    "에스원": ("에스원", "s1"),
    "군산조선소": ("군산조선소",),
    "제이오션중공업": ("제이오션중공업", "제이오션중", "제이오션重"),
    "hd현대중공업": ("hd현대중공업", "hd현대중", "hd현대重"),
    "롯데손보": ("롯데손보", "롯데손해보험"),
    "신한금융": ("신한금융", "신한금융지주", "신한금융그룹", "신한"),
    "한국투자금융지주": ("한국투자금융지주", "한국투자금융", "한투금융", "한투지주"),
    "jkl파트너스": ("jkl파트너스", "jkl"),
    "예별손보": ("예별손보", "예별손해보험"),
    "골프존홀딩스": ("골프존홀딩스", "골프존 홀딩스"),
    "원앤파트너스": ("원앤파트너스",),
    "에스제이투자홀딩스": ("에스제이투자홀딩스", "sj투자홀딩스"),
    "위메이드": ("위메이드",),
    "네오펄스": ("네오펄스",),
    "한화생명": ("한화생명",),
    "애큐온캐피탈": ("애큐온캐피탈", "애큐온"),
    "싸이터": ("싸이터", "cyter"),
    "씨아이에스케미칼": ("씨아이에스케미칼",),
    "엘앤에프": ("엘앤에프", "l&f"),
    "트웰브랩스": ("트웰브랩스", "twelvelabs", "twelve labs"),
    "롯데렌탈": ("롯데렌탈",),
    "tpg": ("tpg", "텍사스퍼시픽그룹", "텍사스 퍼시픽 그룹"),
    "이지스자산운용": ("이지스자산운용", "이지스운용", "이지스"),
    "케이트윈타워": ("케이트윈타워", "더케이트윈타워", "k트윈타워", "thektwintowers"),
    "한미사이언스": ("한미사이언스", "한미", "한미그룹"),
    "임종훈": ("임종훈",),
    "트러스톤": ("트러스톤", "트러스톤자산운용"),
    "광진실업": ("광진실업",),
    "씨씨홀딩스": ("씨씨홀딩스", "cc홀딩스"),
    "베노티앤알": ("베노티앤알", "benotnr"),
    "애드바이오텍": ("애드바이오텍",),
    "대동로보틱스": ("대동로보틱스",),
    "워트인텔리전스": ("워트인텔리전스", "워트"),
    "카이버스": ("카이버스",),
    "sb파트너스": ("sb파트너스",),
    "비엔엠컴퍼니": ("비엔엠컴퍼니", "bnm컴퍼니"),
    "데일리북스": ("데일리북스",),
    "한미약품": ("한미약품", "한미약품그룹"),
    "신동국": ("신동국",),
    "nhn": ("nhn",),
    "nhn인베스트먼트": ("nhn인베스트먼트",),
    "미래에셋": ("미래에셋", "미래에셋그룹", "미래에셋컨설팅"),
    "코빗": ("코빗", "korbit"),
    "nh투자증권": ("nh투자증권", "nh투증"),
    "초이스증권": ("초이스증권", "초이스 증권", "choice증권", "choice"),
    "스펙트라인텔": ("스펙트라인텔",),
    "리프트": ("리프트",),
    "코오롱인더": ("코오롱인더", "코오롱인더스트리"),
    "immpe": ("imm pe", "immpe"),
    "스카이인텔리전스": ("스카이인텔리전스",),
    "아크젠바이오": ("아크젠바이오", "아크젠바이오사이온스"),
    "프라운": ("프라운", "모크레스"),
    "kai": ("kai", "한국항공우주산업"),
    "케이피티유": ("케이피티유", "kptu"),
    "알루텍": ("알루텍",),
    "아모레퍼시픽": ("아모레퍼시픽", "아모레"),
    "안성공장": ("안성공장", "안성 공장", "아모레 안성공장"),
    "삼성바이오로직스": ("삼성바이오로직스", "삼성바이오"),
    "폴리펩타이드": ("폴리펩타이드", "polypeptide"),
    "보스턴다이나믹스": ("보스턴다이나믹스", "boston dynamics"),
}
CANONICAL_DEAL_ACTIONS = {
    "acquisition",
    "control-transfer",
    "failed-deal",
    "merger",
    "sale-process",
    "regulatory",
    "strategic-stake",
    "shareholder-activism",
    "take-private",
}
ALIAS_ACTION_OVERRIDES = {
    "태광산업케이조선": "failed-deal",
    "fcp에스원": "shareholder-activism",
    "롯데손보매각": "acquisition",
    "골프존홀딩스공개매수": "take-private",
    "위메이드네오펄스매각": "acquisition",
    "한화생명애큐온": "acquisition",
    "싸이터시리즈a": "startup-funding",
    "씨아이에스케미칼엘앤에프투자": "strategic-stake",
    "예별손보매각": "acquisition",
    "트웰브랩스투자": "startup-funding",
    "롯데렌탈tpg": "acquisition",
    "이지스케이트윈타워": "acquisition",
    "한미임종훈지분매각": "control-transfer",
    "태광산업트러스톤": "shareholder-activism",
    "광진실업최대주주변경": "control-transfer",
    "베노티앤알최대주주변경": "control-transfer",
    "애드바이오텍자산양수도": "control-transfer",
    "ta어소시에이츠시지바이오": "acquisition",
    "대한항공아시아나합병": "regulatory",
    "네이버두나무": "regulatory",
    "대동로보틱스투자": "startup-funding",
    "워트인텔리전스시리즈b": "startup-funding",
    "카이버스sb파트너스투자": "startup-funding",
    "비엔엠컴퍼니데일리북스투자": "strategic-stake",
    "한미신동국지분확대": "shareholder-activism",
    "nhn인베스트먼트흡수합병": "merger",
    "미래에셋코빗": "acquisition",
    "nh투자증권초이스증권": "strategic-stake",
    "스펙트라인텔시드투자": "startup-funding",
    "리프트시드투자": "startup-funding",
    "kai인수전": "acquisition",
    "케이피티유공개매수": "take-private",
    "아모레안성공장매각": "acquisition",
    "삼성바이오폴리펩타이드": "acquisition",
    "현대차보스턴다이나믹스": "strategic-stake",
}


@dataclass(slots=True)
class IssueCluster:
    key: str
    representative: ClassifiedItem
    items: list[ClassifiedItem]


def cluster_items(items: list[ClassifiedItem]) -> list[IssueCluster]:
    clusters: dict[str, IssueCluster] = {}
    for item in items:
        key = issue_key(item)
        cluster = clusters.get(key)
        if cluster is None:
            cluster = _find_mergeable_cluster(item, clusters.values())
        if cluster is None:
            clusters[key] = IssueCluster(key=key, representative=item, items=[item])
            continue
        cluster.items.append(item)
        if _representative_sort_key(item) > _representative_sort_key(cluster.representative):
            cluster.representative = item

    result = list(clusters.values())
    for cluster in result:
        cluster.items.sort(key=_representative_sort_key, reverse=True)
        if cluster.items[0] is not cluster.representative:
            cluster.items = [cluster.representative] + [item for item in cluster.items if item is not cluster.representative]
    result.sort(key=lambda cluster: _representative_sort_key(cluster.representative), reverse=True)
    return result


def _find_mergeable_cluster(item: ClassifiedItem, clusters: object) -> IssueCluster | None:
    if item.stage not in FUZZY_CLUSTER_STAGES and item.stage not in DEAL_FUZZY_CLUSTER_STAGES:
        return None
    for cluster in clusters:
        if _should_merge(item, cluster.representative):
            return cluster
    return None


def _should_merge(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    both_deal_stages = left.stage in DEAL_FUZZY_CLUSTER_STAGES and right.stage in DEAL_FUZZY_CLUSTER_STAGES
    regulatory_deal_pair = (
        left.stage == REGULATORY_STAGE and right.stage in DEAL_FUZZY_CLUSTER_STAGES
    ) or (
        right.stage == REGULATORY_STAGE and left.stage in DEAL_FUZZY_CLUSTER_STAGES
    )
    if left.stage != right.stage and not both_deal_stages and not regulatory_deal_pair:
        return False

    left_companies = _company_set(left)
    right_companies = _company_set(right)
    left_tokens = set(_topic_tokens(left.item.title))
    right_tokens = set(_topic_tokens(right.item.title))
    overlap = left_tokens.intersection(right_tokens)

    if both_deal_stages:
        return _should_merge_deal_stage(left, right, left_tokens, right_tokens, overlap)

    if regulatory_deal_pair:
        return _should_merge_regulatory_deal(left, right, left_tokens, right_tokens, overlap)

    if left.stage not in FUZZY_CLUSTER_STAGES:
        return False

    if left.stage == REGULATORY_STAGE:
        left_aliases = _known_aliases(_normalize(f"{left.item.title} {left.item.raw_snippet}"))
        right_aliases = _known_aliases(_normalize(f"{right.item.title} {right.item.raw_snippet}"))
        if "네이버두나무" in left_aliases or "네이버두나무" in right_aliases:
            return "네이버두나무" in left_aliases and "네이버두나무" in right_aliases
        left_primary = _primary_company(left)
        right_primary = _primary_company(right)
        return bool(left_primary and right_primary and left_primary == right_primary)

    if left.stage == "지배구조/승계":
        left_aliases = _known_aliases(_normalize(f"{left.item.title} {left.item.raw_snippet}"))
        right_aliases = _known_aliases(_normalize(f"{right.item.title} {right.item.raw_snippet}"))
        if left_aliases or right_aliases:
            return bool(left_aliases and right_aliases and left_aliases.intersection(right_aliases))
        left_primary = _primary_company(left)
        right_primary = _primary_company(right)
        return bool(left_primary and right_primary and left_primary == right_primary)

    return bool(left_companies and right_companies and left_companies.intersection(right_companies))


def _should_merge_regulatory_deal(
    left: ClassifiedItem,
    right: ClassifiedItem,
    left_tokens: set[str],
    right_tokens: set[str],
    overlap: set[str],
) -> bool:
    left_text = _normalize(f"{left.item.title} {left.item.raw_snippet}")
    right_text = _normalize(f"{right.item.title} {right.item.raw_snippet}")
    left_aliases = _known_aliases(left_text)
    right_aliases = _known_aliases(right_text)
    if left_aliases and right_aliases and left_aliases.intersection(right_aliases):
        return True

    shared_entities = _canonical_entity_set(left).intersection(_canonical_entity_set(right))
    if len(shared_entities) >= 2:
        return True

    left_primary = _primary_company(left)
    right_primary = _primary_company(right)
    return bool(
        left_primary
        and left_primary == right_primary
        and len(overlap) >= 2
        and _token_similarity(left_tokens, right_tokens) >= 0.25
    )


def _should_merge_deal_stage(
    left: ClassifiedItem,
    right: ClassifiedItem,
    left_tokens: set[str],
    right_tokens: set[str],
    overlap: set[str],
) -> bool:
    left_entities = _canonical_entity_set(left)
    right_entities = _canonical_entity_set(right)
    shared_entities = left_entities.intersection(right_entities)
    if not shared_entities:
        return False

    if _action_family(_deal_action(_normalize(f"{left.item.title} {left.item.raw_snippet}"))) != _action_family(
        _deal_action(_normalize(f"{right.item.title} {right.item.raw_snippet}"))
    ):
        return False

    if len(shared_entities) >= 2:
        return True
    return len(overlap) >= 1 and _token_similarity(left_tokens, right_tokens) >= 0.20


def issue_key(item: ClassifiedItem) -> str:
    text = f"{item.item.title} {item.item.raw_snippet}"
    normalized = _normalize(text)
    action = _deal_action(normalized)
    aliases = _known_aliases(normalized)
    if aliases:
        return "alias:" + "|".join(sorted(aliases)) + "|" + _alias_action(aliases, action)

    funding_key = _funding_event_key(item, normalized, action)
    if funding_key:
        return funding_key

    canonical_key = _canonical_deal_key(item, normalized, action)
    if canonical_key:
        return canonical_key

    companies = [
        _normalize(str(company))
        for company in (item.item.metadata.get("companies") or [])
        if _is_meaningful_company(str(company))
    ]
    if companies:
        return "company:" + "|".join(sorted(companies[:2])) + "|" + action

    tokens = [token for token in _topic_tokens(item.item.title) if token not in GENERIC_TOKENS]
    if len(tokens) >= 2:
        return "topic:" + "|".join(sorted(tokens[:3])) + "|" + action
    return "url:" + (item.item.url.strip().lower() or _normalize(item.item.title))


def issue_debug(item: ClassifiedItem) -> dict[str, object]:
    text = f"{item.item.title} {item.item.raw_snippet}"
    normalized = _normalize(text)
    action = _deal_action(normalized)
    aliases = sorted(_known_aliases(normalized))
    return {
        "key": issue_key(item),
        "action": _alias_action(set(aliases), action) if aliases else action,
        "aliases": aliases,
        "canonical_entities": _canonical_entities(item, normalized),
    }


def _company_set(item: ClassifiedItem) -> set[str]:
    return {
        _normalize(str(company))
        for company in (item.item.metadata.get("companies") or [])
        if _is_meaningful_company(str(company))
    }


def _primary_company(item: ClassifiedItem) -> str:
    companies = item.item.metadata.get("companies") or []
    if isinstance(companies, str):
        companies = [companies]
    for company in companies:
        value = _canonical_company_name(str(company))
        if value:
            return value
    return ""


def _canonical_entity_set(item: ClassifiedItem) -> set[str]:
    normalized = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    return set(_canonical_entities(item, normalized))


def _token_similarity(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left.intersection(right)) / max(len(left.union(right)), 1)


def _known_aliases(normalized: str) -> set[str]:
    aliases: set[str] = set()
    if "kdb생명" in normalized:
        aliases.add("kdb생명")
    if "파이브가이즈" in normalized or "fiveguys" in normalized:
        aliases.add("파이브가이즈")
    if "h&q" in normalized or "hnq" in normalized:
        aliases.add("h&q")
    if "ssg닷컴" in normalized or "ssgcom" in normalized or "쓱닷컴" in normalized:
        aliases.add("ssg닷컴")
    if _is_naver_dunamu_issue(normalized):
        aliases.add("네이버두나무")
    if "원스토어" in normalized and ("넥써쓰" in normalized or "nexus" in normalized or "nexxus" in normalized):
        aliases.add("넥써쓰원스토어")
    if "바임" in normalized or "쥬베룩" in normalized:
        aliases.add("바임")
    if _is_curacle_memento_issue(normalized):
        aliases.add("큐라클맵틱스메멘토")
    if "인탑스" in normalized:
        aliases.add("인탑스")
    if "현대차그룹" in normalized or ("현대차" in normalized and "보스턴다이나믹스" in normalized):
        aliases.add("현대차그룹")
    if ("현대차" in normalized or "정의선" in normalized) and "보스턴다이나믹스" in normalized:
        aliases.add("현대차보스턴다이나믹스")
        aliases.discard("현대차그룹")
    if "db손해보험" in normalized or "db손보" in normalized:
        aliases.add("db손해보험")
    if "넥사다이내믹스" in normalized:
        aliases.add("넥사다이내믹스")
    if "스타벅스" in normalized or "starbucks" in normalized:
        aliases.add("스타벅스")
        if "일본" in normalized or "日" in normalized or "일법인" in normalized:
            aliases.add("일본법인")
    if "삼성전자" in normalized or "삼성" in normalized:
        if (
            "엘리먼트" in normalized
            or "element" in normalized
            or "유전자분석기업" in normalized
            or "dna분석" in normalized
            or "유전체분석" in normalized
            or "유전체분석장비" in normalized
            or "멀티오믹스" in normalized
            or "정밀의료" in normalized
        ):
            aliases.add("삼성전자")
            aliases.add("엘리먼트")
    if "엘리먼트바이오사이언스" in normalized or "엘리먼트" in normalized or "elementbio" in normalized:
        aliases.add("엘리먼트")
    if "태광산업" in normalized and "케이조선" in normalized:
        aliases.add("태광산업케이조선")
    if ("fcp" in normalized or "플래쉬라이트" in normalized or "flashlight" in normalized) and "에스원" in normalized:
        aliases.add("fcp에스원")
    if "군산조선소" in normalized and any(
        term in normalized for term in ["제이오션", "hd현대중공업", "hd현대", "새주인", "본계약", "7800억", "매각", "인수"]
    ):
        aliases.add("군산조선소제이오션")
    if _is_lotte_nonlife_sale_issue(normalized):
        aliases.add("롯데손보매각")
        aliases.discard("kdb생명")
    if _is_golfzon_holdings_tender_issue(normalized):
        aliases.add("골프존홀딩스공개매수")
    if _is_wemade_neopulse_sale_issue(normalized):
        aliases.add("위메이드네오펄스매각")
    if _is_hanwha_acuon_issue(normalized):
        aliases.add("한화생명애큐온")
    if _is_cyter_series_a_issue(normalized):
        aliases.add("싸이터시리즈a")
    if _is_cis_lnf_investment_issue(normalized):
        aliases.add("씨아이에스케미칼엘앤에프투자")
    if _is_yebyeol_nonlife_sale_issue(normalized):
        aliases.add("예별손보매각")
        aliases.discard("kdb생명")
        aliases.discard("롯데손보매각")
    if _is_twelvelabs_funding_issue(normalized):
        aliases.add("트웰브랩스투자")
    if _is_lotte_rental_tpg_issue(normalized):
        aliases.add("롯데렌탈tpg")
    if _is_iges_ktwin_tower_issue(normalized):
        aliases.add("이지스케이트윈타워")
    if _is_hanmi_lim_share_sale_issue(normalized):
        aliases.add("한미임종훈지분매각")
    if _is_hanmi_shin_governance_issue(normalized):
        aliases.add("한미신동국지분확대")
        aliases.discard("한미임종훈지분매각")
    if _is_taekwang_truston_issue(normalized):
        aliases.add("태광산업트러스톤")
        aliases.discard("태광산업케이조선")
    if _is_gwangjin_control_transfer_issue(normalized):
        aliases.add("광진실업최대주주변경")
    if _is_benotnr_control_transfer_issue(normalized):
        aliases.add("베노티앤알최대주주변경")
    if _is_addbiotech_asset_transfer_issue(normalized):
        aliases.add("애드바이오텍자산양수도")
    if _is_ta_cgbio_issue(normalized):
        aliases.add("ta어소시에이츠시지바이오")
    if _is_koreanair_asiana_merger_issue(normalized):
        aliases.add("대한항공아시아나합병")
    if _is_daedong_robotics_funding_issue(normalized):
        aliases.add("대동로보틱스투자")
    if _is_wert_intelligence_series_b_issue(normalized):
        aliases.add("워트인텔리전스시리즈b")
    if _is_kyvers_sb_partners_investment_issue(normalized):
        aliases.add("카이버스sb파트너스투자")
    if _is_bnm_dailybooks_investment_issue(normalized):
        aliases.add("비엔엠컴퍼니데일리북스투자")
    if _is_nhn_investment_merger_issue(normalized):
        aliases.add("nhn인베스트먼트흡수합병")
    if _is_mirae_korbit_issue(normalized):
        aliases.add("미래에셋코빗")
    if _is_nh_choice_investment_issue(normalized):
        aliases.add("nh투자증권초이스증권")
    if _is_spectra_intel_seed_issue(normalized):
        aliases.add("스펙트라인텔시드투자")
    if _is_lift_seed_issue(normalized):
        aliases.add("리프트시드투자")
    if _is_kai_sale_issue(normalized):
        aliases.add("kai인수전")
    if _is_kptu_tender_offer_issue(normalized):
        aliases.add("케이피티유공개매수")
    if _is_amore_anseong_plant_sale_issue(normalized):
        aliases.add("아모레안성공장매각")
    if _is_samsung_biologics_polypeptide_issue(normalized):
        aliases.add("삼성바이오폴리펩타이드")
    return aliases


def _canonical_deal_key(item: ClassifiedItem, normalized: str, action: str) -> str | None:
    if action not in CANONICAL_DEAL_ACTIONS:
        return None

    entities = _canonical_entities(item, normalized)
    if len(entities) < 2:
        return None

    return "deal:" + "|".join(sorted(entities[:2])) + "|" + _canonical_event_action(action, normalized)


def _funding_event_key(item: ClassifiedItem, normalized: str, action: str) -> str | None:
    if item.stage != "VC/스타트업 투자" and action != "startup-funding":
        return None

    primary_subject = _funding_primary_subject(item)
    if primary_subject:
        return "funding:" + primary_subject

    entities = _canonical_entities(item, normalized)
    if entities:
        return "funding:" + entities[0]

    primary = _primary_company(item)
    if primary:
        return "funding:" + primary
    return None


def _funding_primary_subject(item: ClassifiedItem) -> str:
    title_normalized = _normalize(item.item.title)
    companies = item.item.metadata.get("companies") or []
    if isinstance(companies, str):
        companies = [companies]
    for company in companies:
        value = _canonical_company_name(str(company))
        if value and value not in FUNDING_NON_SUBJECTS and value in title_normalized and _is_meaningful_company(value):
            return value

    title = re.sub(r"^\[[^\]]+\]\s*", "", item.item.title).strip()
    lead = re.split(r"[,·]|\s+(?:시리즈\s?[A-E]|Series\s?[A-E]|투자\s*유치|투자유치|프리\s?A|Pre-?A)", title, maxsplit=1, flags=re.IGNORECASE)[0]
    lead = lead.strip(" .,:;()[]'\"‘’“”")
    if 2 <= len(lead) <= 30 and " " not in lead:
        value = _canonical_company_name(lead)
        if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
            return value
    return ""


def _canonical_entities(item: ClassifiedItem, normalized: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    for canonical, variants in CANONICAL_ENTITY_ALIASES.items():
        if any(_normalize(variant) in normalized for variant in variants):
            found.append(canonical)
            seen.add(canonical)

    companies = item.item.metadata.get("companies") or []
    if isinstance(companies, str):
        companies = [companies]
    for company in companies:
        value = _canonical_company_name(str(company))
        if value and value not in seen:
            found.append(value)
            seen.add(value)

    return found


def _canonical_company_name(value: str) -> str:
    normalized = _normalize(value)
    if not _is_meaningful_company(value):
        return ""
    for canonical, variants in CANONICAL_ENTITY_ALIASES.items():
        if normalized in {_normalize(variant) for variant in variants}:
            return canonical
    return normalized


def _canonical_action(action: str) -> str:
    if action in {"acquisition", "control-transfer", "sale-process"}:
        return "acquisition"
    return action


def _canonical_event_action(action: str, normalized: str) -> str:
    if action == "regulatory":
        return "merger" if "합병" in normalized else "acquisition"
    return _canonical_action(action)


def _action_family(action: str) -> str:
    if action in {"acquisition", "control-transfer", "sale-process", "failed-deal"}:
        return "ownership-transfer"
    return action


def _alias_action(aliases: set[str], action: str) -> str:
    for alias, override in ALIAS_ACTION_OVERRIDES.items():
        if alias in aliases:
            return override
    return _canonical_action(action)


def _deal_action(normalized: str) -> str:
    if _is_nhn_investment_merger_issue(normalized):
        return "merger"
    if _is_naver_dunamu_issue(normalized):
        return "regulatory"
    if _is_koreanair_asiana_merger_issue(normalized):
        return "regulatory"
    if _is_curacle_memento_issue(normalized):
        return "curacle-memento"
    if _is_non_deal_stock_split_action(normalized):
        return "corporate-action"
    if _is_take_private_action(normalized):
        return "take-private"
    if any(term in normalized for term in ["무산", "불발", "철회", "결렬", "중단"]) and any(
        term in normalized for term in ["인수", "매각", "합병", "m&a"]
    ):
        return "failed-deal"
    if any(term in normalized for term in ["기업결합", "공정위", "조건부승인", "심사"]):
        return "regulatory"
    if any(term in normalized for term in ["최대주주변경", "주식양수도", "경영권양수도", "본계약", "fi지분", "재무적투자자", "사모펀드보유", "지분전량인수", "전량인수", "지분인수계약", "영업양수도", "거래종결", "잔금완납", "대금완납", "종료보고서자산양수도", "자산양수도", "타법인주식및출자증권양수", "타법인주식및출자증권취득", "타법인주식및출자증권양도", "타법인주식및출자증권처분", "출자증권양수", "출자증권취득", "출자증권양도", "출자증권처분"]):
        return "control-transfer"
    if any(term in normalized for term in ["1대주주", "최대주주", "전략적투자", "지분투자", "투자확대", "추가투자"]):
        return "strategic-stake"
    if any(term in normalized for term in ["행동주의", "주주가치", "주주행동", "캠페인", "저평가"]):
        return "shareholder-activism"
    if any(term in normalized for term in ["매각", "실사", "본입찰", "예비입찰", "인수전", "우선협상"]):
        return "sale-process"
    if any(term in normalized for term in ["투자유치", "시리즈", "프리ipo", "preipo"]):
        return "startup-funding"
    if any(term in normalized for term in ["ipo", "기업공개", "상장", "공모주", "스팩"]):
        return "capital-market"
    if "합병" in normalized:
        return "merger"
    if any(term in normalized for term in ["인수", "품었다", "품었", "새식구", "새주인"]):
        return "acquisition"
    return "deal"


def _is_wemade_neopulse_sale_issue(normalized: str) -> bool:
    if "위메이드" not in normalized:
        return False
    has_counterparty_or_control = any(
        term in normalized
        for term in [
            "네오펄스",
            "박관호",
            "최대주주변경",
            "최대주주",
            "주식양수도",
            "경영권이전",
            "보유지분",
            "지분전량",
            "39",
        ]
    )
    has_transaction = any(term in normalized for term in ["매각", "인수", "양수도", "경영권", "지분"])
    return has_counterparty_or_control and has_transaction


def _is_hanwha_acuon_issue(normalized: str) -> bool:
    if "한화생명" not in normalized or "애큐온" not in normalized:
        return False
    return any(term in normalized for term in ["인수", "우선협상", "우협", "품", "m&a", "종합금융"])


def _is_cyter_series_a_issue(normalized: str) -> bool:
    if "싸이터" not in normalized:
        return False
    return any(term in normalized for term in ["시리즈a", "52억", "투자유치", "투자"])


def _is_cis_lnf_investment_issue(normalized: str) -> bool:
    has_cis = "씨아이에스케미칼" in normalized
    has_lnf = "엘앤에프" in normalized or "l&f" in normalized
    if not has_cis or not has_lnf:
        return False
    return any(term in normalized for term in ["전략적투자", "투자유치", "투자자", "투자", "배터리"])


def _is_yebyeol_nonlife_sale_issue(normalized: str) -> bool:
    if not ("예별손보" in normalized or "예별손해보험" in normalized or "mg예별" in normalized):
        return False
    if "롯데손보" in normalized or "롯데손해보험" in normalized:
        return False
    return any(
        term in normalized
        for term in [
            "인수전",
            "매각",
            "본입찰",
            "예비입찰",
            "4파전",
            "주인찾기",
            "새주인",
            "흥국",
            "한투",
            "교보",
            "비보험",
        ]
    )


def _is_twelvelabs_funding_issue(normalized: str) -> bool:
    if "트웰브랩스" not in normalized:
        return False
    return any(term in normalized for term in ["투자유치", "추가투자", "시리즈", "1억달러", "1500억원", "aws"])


def _is_lotte_rental_tpg_issue(normalized: str) -> bool:
    if "롯데렌탈" not in normalized or "tpg" not in normalized:
        return False
    return any(term in normalized for term in ["인수", "매각", "지분", "기업결합", "공개매수", "렌터카", "렌탈"])


def _is_iges_ktwin_tower_issue(normalized: str) -> bool:
    has_iges = any(term in normalized for term in ["이지스운용", "이지스자산운용"])
    has_asset = any(term in normalized for term in ["케이트윈타워", "더케이트윈타워", "k트윈타워"])
    if not has_iges or not has_asset:
        return False
    return any(term in normalized for term in ["인수", "품", "새주인", "본입찰", "매각", "우선협상"])


def _is_hanmi_lim_share_sale_issue(normalized: str) -> bool:
    if "한미" not in normalized or "임종훈" not in normalized:
        return False
    return any(term in normalized for term in ["지분", "매각", "한미사이언스", "경영권", "어머님", "누님", "신동국"])


def _is_hanmi_shin_governance_issue(normalized: str) -> bool:
    has_hanmi = any(term in normalized for term in ["한미약품", "한미사이언스", "한미약품그룹", "한미"])
    if not has_hanmi:
        return False
    has_people_or_family = any(term in normalized for term in ["신동국", "임종훈", "오너일가", "장남", "차남", "형제", "어머니", "누이"])
    has_governance_signal = any(term in normalized for term in ["지분", "매수", "매입", "경영권", "분쟁", "확보", "선택", "안갯속", "새국면"])
    return has_people_or_family and has_governance_signal


def _is_taekwang_truston_issue(normalized: str) -> bool:
    if "태광산업" not in normalized:
        return False
    return any(term in normalized for term in ["트러스톤", "밸류업", "자사주", "행동주의", "2대주주"])


def _is_gwangjin_control_transfer_issue(normalized: str) -> bool:
    if "광진실업" not in normalized:
        return False
    return any(term in normalized for term in ["씨씨홀딩스", "최대주주변경", "주식양수도", "지분2016", "100억원"])


def _is_benotnr_control_transfer_issue(normalized: str) -> bool:
    if "베노티앤알" not in normalized:
        return False
    return any(term in normalized for term in ["최대주주변경", "주식양수도", "경영권양수도", "계약체결"])


def _is_addbiotech_asset_transfer_issue(normalized: str) -> bool:
    if "애드바이오텍" not in normalized:
        return False
    return any(term in normalized for term in ["자산양수도", "종료보고서", "타법인주식및출자증권양수", "출자증권양수"])


def _is_ta_cgbio_issue(normalized: str) -> bool:
    has_ta = any(term in normalized for term in ["ta어소시에이츠", "ta어소", "taassociates"])
    has_cgbio = any(term in normalized for term in ["시지바이오", "cgbio"])
    if not has_ta or not has_cgbio:
        return False
    return any(term in normalized for term in ["인수", "새주인", "우선협상", "매각", "본실사", "m&a"])


def _is_koreanair_asiana_merger_issue(normalized: str) -> bool:
    has_airline = any(term in normalized for term in ["대한항공", "koreanair", "아시아나", "asiana"])
    if not has_airline:
        return False
    return any(term in normalized for term in ["합병", "정정신고서", "정정명령", "증권신고서", "회사합병"])


def _is_naver_dunamu_issue(normalized: str) -> bool:
    has_naver = any(term in normalized for term in ["네이버", "네이버파이낸셜", "네이버페", "naver"])
    has_dunamu = "두나무" in normalized
    return has_naver and has_dunamu


def _is_daedong_robotics_funding_issue(normalized: str) -> bool:
    if "대동로보틱스" not in normalized:
        return False
    return any(term in normalized for term in ["투자유치", "투자를유치", "50억", "시리즈", "프리ipo"])


def _is_wert_intelligence_series_b_issue(normalized: str) -> bool:
    if not any(term in normalized for term in ["워트인텔리전스", "워트"]):
        return False
    return any(term in normalized for term in ["165억", "시리즈b", "투자유치", "알토스", "특허ai", "특허특화"])


def _is_kyvers_sb_partners_investment_issue(normalized: str) -> bool:
    if "카이버스" not in normalized or "sb파트너스" not in normalized:
        return False
    return any(term in normalized for term in ["투자유치", "프리a", "prea", "투자"])


def _is_bnm_dailybooks_investment_issue(normalized: str) -> bool:
    if "비엔엠컴퍼니" not in normalized or "데일리북스" not in normalized:
        return False
    return any(term in normalized for term in ["전략적투자", "지분투자", "투자", "콘텐츠", "웹툰", "웹소설"])


def _is_nhn_investment_merger_issue(normalized: str) -> bool:
    if "nhn" not in normalized:
        return False
    has_investment = "nhn인베스트먼트" in normalized or "인베스트먼트" in normalized
    return has_investment and any(term in normalized for term in ["흡수합병", "회사합병", "합병결정", "합병"])


def _is_non_deal_stock_split_action(normalized: str) -> bool:
    if "주식분할" in normalized or "액면분할" in normalized:
        return True
    return "주식병합" in normalized or "액면병합" in normalized


def _is_lotte_nonlife_sale_issue(normalized: str) -> bool:
    if not ("롯데손보" in normalized or "롯데손해보험" in normalized):
        return False
    return any(
        term in normalized
        for term in [
            "인수전",
            "매각",
            "공개매각",
            "인수검토",
            "인수저울질",
            "참전",
            "가세",
            "후보군",
            "원매자",
            "재점화",
            "신한금융",
            "한투",
            "한국투자",
            "jkl파트너스",
        ]
    )


def _is_golfzon_holdings_tender_issue(normalized: str) -> bool:
    has_golfzon = "골프존홀딩스" in normalized or (
        "골프존" in normalized and any(term in normalized for term in ["공개매수", "자진상폐", "상장폐지", "상폐"])
    )
    if not has_golfzon:
        return False
    if "골프존홀딩스" in normalized and "공개매수" in normalized:
        return True
    return _is_take_private_action(normalized) or any(
        term in normalized
        for term in [
            "원앤파트너스",
            "에스제이투자홀딩스",
            "6700원",
            "1037억",
            "1000억",
        ]
    )


def _is_take_private_action(normalized: str) -> bool:
    if "공개매수" not in normalized:
        return False
    return any(
        term in normalized
        for term in [
            "자진상폐",
            "자진상장폐지",
            "상장폐지",
            "상폐",
            "잔여지분",
            "소수주주",
            "최대주주",
        ]
    )


def _is_curacle_memento_issue(normalized: str) -> bool:
    has_curacle_or_maptics = "큐라클" in normalized or "맵틱스" in normalized
    has_joint_companies = "큐라클" in normalized and "맵틱스" in normalized
    has_memento_marker = any(term in normalized for term in ["메멘토", "memento", "mmt205"])
    has_issue_signal = any(term in normalized for term in ["망막질환", "기술이전", "권리이전", "투자유치", "시리즈"])
    return (has_curacle_or_maptics and has_memento_marker) or (has_joint_companies and has_issue_signal)


def _is_mirae_korbit_issue(normalized: str) -> bool:
    has_mirae = "미래에셋" in normalized
    has_korbit = "코빗" in normalized or "korbit" in normalized
    return has_mirae and has_korbit


def _is_nh_choice_investment_issue(normalized: str) -> bool:
    has_nh = "nh투자증권" in normalized or "nh투증" in normalized
    has_choice = "초이스증권" in normalized or "초이스" in normalized or "choice" in normalized
    has_investment = any(term in normalized for term in ["전략적투자", "지분투자", "지분", "투자"])
    return has_nh and has_choice and has_investment


def _is_spectra_intel_seed_issue(normalized: str) -> bool:
    if "스펙트라인텔" not in normalized:
        return False
    return any(term in normalized for term in ["시드", "seed", "투자유치", "카카오벤처스"])


def _is_lift_seed_issue(normalized: str) -> bool:
    if "리프트" not in normalized:
        return False
    return any(term in normalized for term in ["시드", "seed", "투자유치", "존스앤로켓", "베트남", "급여선지급"])


def _is_kai_sale_issue(normalized: str) -> bool:
    has_kai = "kai" in normalized or "한국항공우주산업" in normalized
    if not has_kai:
        return False
    return any(term in normalized for term in ["인수전", "인수", "매각", "분할매각", "러브콜"])


def _is_kptu_tender_offer_issue(normalized: str) -> bool:
    has_kptu = "케이피티유" in normalized or "kptu" in normalized
    return has_kptu and "공개매수" in normalized


def _is_amore_anseong_plant_sale_issue(normalized: str) -> bool:
    has_owner = "아모레퍼시픽" in normalized or "아모레" in normalized
    has_asset = "안성공장" in normalized or ("안성" in normalized and "공장" in normalized)
    return has_owner and has_asset and any(term in normalized for term in ["매각", "인수", "매매"])


def _is_samsung_biologics_polypeptide_issue(normalized: str) -> bool:
    has_buyer = "삼성바이오로직스" in normalized or "삼성바이오" in normalized
    has_target = "폴리펩타이드" in normalized or "polypeptide" in normalized
    return has_buyer and has_target and any(term in normalized for term in ["인수", "매각", "주식양수도", "지분"])


def _topic_tokens(text: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in TOKEN_RE.findall(text):
        token = _normalize(raw)
        if len(token) < 2 or token in GENERIC_TOKENS or token in seen:
            continue
        result.append(token)
        seen.add(token)
    return result


def _is_meaningful_company(value: str) -> bool:
    normalized = _normalize(value)
    return bool(normalized) and normalized not in GENERIC_COMPANY_TOKENS and len(normalized) >= 2 and not _is_amount_like(normalized)


def _normalize(value: str) -> str:
    value = value.lower()
    value = value.replace("日", "일본").replace("美", "미국").replace("中", "중국")
    value = value.replace("重", "중공업")
    value = value.replace("社", "")
    return re.sub(r"[^가-힣a-z0-9&]+", "", value)


def _is_amount_like(normalized: str) -> bool:
    return bool(re.fullmatch(r"\d+(?:조\d+억|조|억|만)?(?:원|억원|조원|만원)?", normalized))


def _representative_sort_key(item: ClassifiedItem) -> tuple[bool, int, int, datetime]:
    return representative_sort_key(item)
