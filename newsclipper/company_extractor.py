from __future__ import annotations

from newsclipper import regex as re
from functools import lru_cache

from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.funding_valuation import funding_value_issuer
from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from newsclipper.models import NewsItem
from newsclipper.market_subjects import MERGER_DATE
from newsclipper.dart_details import is_dart_schema_label_value
from newsclipper.entity_identity import acronym_to_hangul, compact_entity_text
from newsclipper.text import clean_html_text
from newsclipper.reported_milestones import reviewed_acquisition_pair
from newsclipper.transaction_evidence import is_bidder_withdrawal, new_bid_after_failed_talks


LEADING_BRACKET_RE = re.compile(r"^(?:\[[^\]]+\]\s*)+")
CORP_REPORT_RE = re.compile(r"^(.+?)\s*-\s*")
COMPANY_CORE = r"[가-힣A-Za-z0-9&.+㈜-]{2,40}"
COMPANY_SUFFIX = (
    r"PEF?|Capital|Partners|Holdings|Investment|Investments|Asset Management|"
    r"인베스트먼트|벤처스|캐피탈|캐피털|파트너스|자산운용|홀딩스|벤처투자|투자증권|저축은행"
)
ACRONYM_COMPANY = r"[A-Z][A-Z0-9&.]{1,9}(?:\s+[A-Z][A-Z0-9&.]{1,9}){1,2}"
COMPANY_NAME = (
    rf"(?:{ACRONYM_COMPANY}|{COMPANY_CORE}(?:\s+{COMPANY_CORE}){{0,2}}\s+(?:{COMPANY_SUFFIX})|{COMPANY_CORE})"
)
FUNDING_SECTOR_SUFFIX = r"(?:바이오|테크|테크놀로지|헬스케어|랩스|로보틱스|인슈어)"
MULTIWORD_ENTITY_SUFFIX = r"(?:네트웍스|네트워크|시큐리티|인슈어|F1팀)"
FUNDING_COMPANY_NAME = (
    rf"(?:{COMPANY_CORE}(?:\s+{COMPANY_CORE}){{0,1}}\s+"
    rf"{FUNDING_SECTOR_SUFFIX}|{COMPANY_CORE})"
)
TRANSACTION_LEAD_RE = re.compile(
    r"\s+(?:기업결합|합병|인수|매입|매각|양도|취득|처분|공개매수|주식교환|주식양수도)",
    re.IGNORECASE,
)
NUMERIC_BRAND_NAMES = {"8퍼센트", "11번가", "3M"}
NUMERIC_BRAND_NAMES_UPPER = {name.upper() for name in NUMERIC_BRAND_NAMES}
OVERSEAS_SUBSIDIARY_COUNTRIES = (
    "인도네시아", "베트남", "말레이시아", "싱가포르", "필리핀", "태국",
    "인도", "중국", "일본", "미국", "영국", "독일", "프랑스", "호주", "캐나다",
)
OVERSEAS_SUBSIDIARY_NAME_RE = re.compile(
    rf"(?P<owner>{COMPANY_CORE})\s+(?P<country>{'|'.join(OVERSEAS_SUBSIDIARY_COUNTRIES)})(?:법인)?"
)
LEADING_COMPANY_DESCRIPTORS = {
    "글로벌",
    "국내",
    "해외",
    "대형",
    "세계",
    "최대",
    "사모펀드",
    "투자자",
    "자산운용사",
    "운용사",
    "PE",
    "PEF",
}
LEADING_ROLE_PARTICLE_PREFIX_RE = re.compile(
    r"^(?:(?:글로벌|국내|해외|대형|세계|최대)\s+)*"
    r"(?:그룹|기업|회사|금융사|투자사|운용사|자산운용사|"
    r"사모펀드|펀드|PEF?)(?:은|는|이|가|인|의)?\s+",
    flags=re.IGNORECASE,
)

STOPWORDS = {
    "지분구조", "정정보도", "노조", "노동조합", "사측",
    "완전",
    "위기",
    "보험업계",
    "단계적",
    "단계적인",
    "대상인",
    "들이",
    "방식입니다",
    "운영과",
    "유치해",
    "인수해",
    "투자합니다",
    "확고한",
    "헐값",
    "저가",
    "불법",
    "강제",
    "특혜",
    "부당",
    "감사원",
    "산업부",
    "산업통상자원부",
    "방통위",
    "방송통신위원회",
    "방미통위",
    "방송미디어통신위원회",
    "공수처",
    "고위공직자범죄수사처",
    "희망",
    "민간은행",
    "어머니",
    "어머님",
    "누나",
    "누님",
    "제3자",
    "제3자에",
    "제3자에게",
    "창립자",
    "소액주주에",
    "주주에",
    "소규모",
    "전체",
    "지금",
    "당장",
    "물색",
    "가족회사",
    "구체적인",
    "있어",
    "따르면",
    "대규모",
    "잠재",
    "앞두고",
    "주도",
    "주도로",
    "공정위",
    "거래소",
    "한국거래소",
    "금융위",
    "금융위원회",
    "금감원",
    "금융감독원",
    "국내외",
    "대기업",
    "전략적 투자자",
    "사모펀드",
    "투자은행",
    "회사",
    "기업",
    "언론",
    "언론사",
    "매체",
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
    "취득했다",
    "접촉",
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
    "PRS",
    "주가수익스왑",
    "상표권",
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
    # Offer and appraisal-right prices are terms, not companies.
    "공개매수가",
    "공개매수가격",
    "매수청구가",
    "매수청구가격",
    "주식매수청구가",
    # Creditors approve a sale; they are neither its buyer nor its target.
    "채권단",
    "채권자",
    "채권은행",
    "주채권은행",
    "기간",
    "잔여",
    "전량",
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
    "전격",
    "기재정정",
    "내역",
    "양도주식수",
    "양수주식수",
    "양수도주식수",
    "취득주식수",
    "처분주식수",
    "달러에",
    "가치로",
    "빌려",
    "부상",
    "코리아",
    "합병법인",
    "소멸회사",
    "최근 캐피털",
    "인프라 자산운용",
    "세븐일레븐의 모회사인 세븐앤아이 홀딩스",
    "체결했다",
    "5곳이",
    "수차례",
    "예상",
    "금융사가",
    "이미",
    "일정",
    "비영업자산",
    "선임일",
    # 거래 기사에서 자주 등장하지만 회사가 아닌 역할·상태·지표
    "최대주주",
    "지배주주",
    "대주주",
    "특수관계인",
    "특수관계인들",
    "주주",
    "주주들",
    "주주사",
    "이사회",
    "경영진",
    "대표이사",
    "의장",
    "부사장",
    "교수",
    "매수인",
    "매도인",
    "양수인",
    "양도인",
    "매각주관사",
    "코스닥시장본부",
    "거래",
    "지분",
    "대금",
    "매매대금",
    "가액",
    "금액",
    "가치",
    "조건",
    "우려",
    "실적",
    "매출",
    "라운드",
    "시드",
    "시리즈A",
    "시리즈B",
    "시리즈C",
    "시리즈D",
    "시리즈E",
    "전략적",
    "투자",
    "투자자",
    "투자자들",
    "공장",
    "안성공장",
    "탄약사업부",
    "파트너스",
    "캐피탈",
    "캐피털",
    "그룹",
    "벤처",
    "리서치",
    "ETF",
    "IPO",
    "VC",
    "CDMO",
    "NPU",
    "USA",
    "B사",
    "이수만",
    # 2026-07-21 실제 후보에서 확인된 일반명사·서술어 잔여값
    "위한",
    "현지",
    "의무",
    "제고",
    "지난해",
    "현재",
    "협력",
    "발표",
    "전환",
    "불확실성",
    "선택지",
    "배경",
    "일부",
    "실제",
    "사례",
    "흐름",
    "창업자",
    "창업기업",
    "등록기업",
    "상장주식",
    "상장사",
    "외식업",
    "제조업",
    "설명서",
    "백서",
    "학생들",
    "3명",
    "4인",
    "넘즈에이아",
    "달러",
    "영업하기",
    "달하",
    "종결까지",
    "대형",
    "내다보",
    "청사진이라",
    "비롯해",
    "얼어붙",
    "발굴해",
    "지원하",
    "출신들",
    "규모의",
    "공장의",
    "강해지",
    "문턱",
    "시대",
    "이번",
    "컨소시엄에",
    "국부펀드에",
    "잠재적",
    "사이",
    "한국법인",
    "우호",
    # Calendar expressions can sit immediately before a transaction verb and
    # therefore look like a company to the permissive headline patterns.  They
    # are never valid transaction parties.
    "이번주",
    "지난주",
    "다음주",
    "금주",
    "내주",
    "이번달",
    "지난달",
    "다음달",
    "이번분기",
    "지난분기",
    "다음분기",
    "올해",
    "내년",
    "작년",
    "오늘",
    "내일",
    "어제",
    "금일",
    "당일",
    "전일",
    "연내",
    "연중",
    "상반기",
    "하반기",
    "안팎",
    "받은",
    "지원",
    "모두",
    "편입해",
    "포함한",
    "가격과",
    "기업인",
    "소수주주",
    "기술로",
    "스팩",
    "설립되",
    "들어오",
    "결국",
    "감액기업",
    "전에",
    "난도",
    "합병하",
    "완주하",
    "집중하겠다",
    "디스플레",
    "명예회장",
    "보증관계",
    "베팅하",
    "이어졌",
    "수립",
    "자원이라",
    "향후",
    "넘는",
    "포장하고",
    "확보",
    "매수하",
    "유지하",
    "자료",
    "물량",
    "나서",
    "대전환기획위",
    "선정",
    "방식",
    "선정하",
    "따른",
    "아우르",
    "성장",
    "의원",
    "프로그램",
    "신고",
    "신저",
    "유동성",
    "셈법",
    "마련했다",
    "총자산",
    "아니냐",
    "배당",
    "배당도",
    "한국",
    "한다",
    "가운데",
    "상장주선인",
    "생산능력",
    "생산하",
    "최근",
    "경영권",
    "다른",
    "확정되",
    "건기식공장",
    "통해",
    "이상",
    "추가",
    "후속",
    "대표진",
    "공동대표진",
    "인수",
    "인수합병",
    "매입",
    "매각",
    "합병",
    "양도",
    "취득",
    "처분",
    "운용사",
    "제약사",
    "자산운용",
    "타사",
    "스타트업",
    "규모로",
    "추가로",
    "최종",
    "신규",
    "대상회사",
    "피투자기업",
    "벤처투자",
    "멕시코",
    "브라질",
    "캐나다",
    "캐나다서",
    "미국",
    "중국",
    "일본",
    "유럽",
    "관계자",
    "매수",
    "행동주",
    "일반적",
    "보유",
    "제외한",
    "공동",
    "주식",
    "필요한",
    "등은",
    "판단",
    "모집",
    "E경진대회",
    "대체",
    "절차",
    "금리",
    "경향",
    "생산공장",
    "매물로",
    "생산",
    "공모",
    "회장",
    "기술자산",
    "자금",
    "데이터",
    "방산",
    "함께",
    "포트래",
    # 2026-07-22 실제 메시지에서 회사명으로 오인된 문장 조각
    "병행해",
    "나머지",
    "기존",
    "법령상",
    "16일",
    "선정하고",
    "4월",
    "시행사가",
    "본격적인",
    "선정했다",
    "밝혔다",
    "단순한",
    "투자해",
    "참여했다",
    "투자와",
    "대표로",
    "남은",
    "자산",
    "내에",
    "구주",
    "잇달아",
    "부회장",
    "지주사",
    "사업",
    "사업부",
    "부문",
    "소재",
    "계열",
    "투자사",
    "시행사",
    "펀드",
    "법인",
    "신주",
    "기존주주",
    # DART table headers and narrative fragments observed in live extraction.
    "직위명",
    "취득일자",
    "처분일자",
    "계약일자",
    "흡수",
    "합병기일",
    "효력발생일",
    "껍데기만",
    "보유한",
    "거론되는",
    "제시했다",
    "집행했다",
    "참여해",
    "뒤에도",
    "취득한",
    "처분한",
    "사실상",
    "여부",
    "체제",
    "개인",
    "본업",
    "안냐",
    "아냐",
    "아닌",
    "애초",
    "적대적",
    # Predicate and schema fragments observed as live transaction parties.
    # These values can appear immediately before an M&A verb or inside DART
    # tables, but they are never company identities.
    "돌리",
    "손잡고",
    "체결이나",
    "거래대상회사",
    "공개매수가격대상회사",
    "생년월또는사업자등록번호등",
    "생년월또는법인등록번호등",
    "비고",
    "소수지분",
    "M&A",
    "전부",
    "일반주주",
    "잔여주식",
    "참전",
    "참전에",
    "바이오",
    "직업",
    "대상기간",
}

STRONG_COMPANY_ENDING_RE = re.compile(
    rf"(?:{COMPANY_SUFFIX}|그룹|금융|은행|증권|보험|제약|바이오|전자|산업|건설|테크|코리아|"
    r"AG|B\.V\.|Inc\.?|Ltd\.?)$",
    flags=re.IGNORECASE,
)
BUSINESS_UNIT_LABEL_RE = re.compile(
    r"[가-힣A-Za-z0-9&+._\-]{1,30}(?:사업부문|사업부|사업|영업부문)",
    flags=re.IGNORECASE,
)
IPO_ROUNDUP_RESULT_RE = re.compile(
    rf"^\s*(?P<issuers>{COMPANY_CORE}"
    rf"(?:\s*[·ㆍ・]\s*{COMPANY_CORE}){{1,7}})\s*[,，]\s*"
    r"(?:(?:코스닥|코스피)\s*)?(?:상장\s*)?"
    r"(?:예비심사|예심)\s*(?:승인|통과|결과)(?=\s|[.!?…]|$)",
    flags=re.IGNORECASE,
)


def explicit_ipo_roundup_title_issuers(title: str) -> list[str]:
    """Return issuers explicitly enumerated in an IPO-result headline.

    This deliberately accepts only a title-leading middle-dot list followed
    immediately by an IPO approval/result milestone.  It therefore does not
    turn a single-issuer article, an application milestone, or incidental
    company names later in the headline into roundup parties.
    """

    cleaned_title = LEADING_BRACKET_RE.sub("", clean_html_text(title))
    match = IPO_ROUNDUP_RESULT_RE.match(cleaned_title)
    if not match:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"\s*[·ㆍ・]\s*", match.group("issuers")):
        issuer = clean_company_candidate(raw)
        key = re.sub(r"[^가-힣a-z0-9&]", "", issuer.lower())
        if not issuer or not key or key in seen:
            continue
        seen.add(key)
        result.append(issuer)
    return result if len(result) >= 2 else []

def extract_companies(item: NewsItem) -> list[str]:
    return _extract_company_evidence(item)["companies"]


def ownership_statistics_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Identify an ownership survey, not an individual purchase or succession.

    A ranking can mention historic gifts and planned tenders in its methodology.
    Those passages are evidence about the survey, not a new transaction of the
    headline person. Return only explicitly observed report dimensions; callers
    must not turn a missing company, period or research organisation into one.
    """
    if not re.search(r"오너\s*일가|대기업\s*오너|총수\s*일가", title):
        return {}
    if not re.search(r"주식|지분", title) or not re.search(
        r"순\s*(?:취득|처분)|지분\s*변동", title,
    ):
        return {}
    text = f"{title} {snippet}"
    if not re.search(r"\d+\s*위|순위|조사|집계|통계|\d+\s*명", text):
        return {}
    evidence = {"topic": "owner-shareholdings"}
    leader = re.search(
        r"^(?:\[[^\]]+\]\s*)*(?P<name>[가-힣]{2,4})\s*[,，]", title,
    ) or re.search(
        r"(?:…|\.{3})\s*(?P<name>[가-힣]{2,4})\s*(?:회장|부회장|대표|사장)", title,
    ) or re.search(
        r"(?<![가-힣])(?P<name>[가-힣]{2,4})(?:\s*(?:회장|부회장|대표|사장))?"
        r"\s*['\"‘’“”]?1\s*위", title,
    )
    if leader:
        evidence["leader"] = leader["name"]
    population = re.search(r"(?:오너\s*일가|총수\s*일가)\s*(\d+)\s*명", title)
    if population:
        evidence["population"] = population[1]
    period = re.search(r"20\d{2}\s*년|올해|지난해|작년", title)
    if period:
        evidence["period"] = re.sub(r"\s+", "", period[0])
    as_of = re.search(r"(?:지난\s*)?(\d{1,2}월\s*\d{1,2}일|\d{1,2}일)까지", snippet)
    if as_of:
        evidence["as_of"] = re.sub(r"\s+", "", as_of[1])
    organisation = re.search(
        r"(?:기업데이터연구소|기업분석연구소|기업분석전문(?:기관|업체))\s*"
        r"[‘'\"]?([가-힣A-Za-z0-9&.]{2,30})", text,
    )
    if organisation:
        name = clean_company_candidate(organisation[1])
        if name:
            evidence["organisation"] = name
    return evidence


def portfolio_finance_rebuttal_evidence(title: str, snippet: str = "") -> dict[str, object]:
    """Identify a source-backed response about already acquired businesses.

    This is commentary identity evidence, never a new loan, acquisition price,
    or assurance that the speaker's claims are true. An explicit new milestone
    or funding execution in the headline stays outside this narrow category.
    """
    if re.search(r"계약\s*체결|인수\s*(?:완료|종결|추진)|실사\s*완료|투자\s*유치|"
                 r"(?:신규|새로|추가)\s*(?:자금|대출|지원|투자)|지원.{0,12}(?:집행|실행|확정)|"
                 r"공개매수.{0,12}(?:신고서|공고).{0,8}(?:제출|접수|공시)|"
                 r"(?:조사|수사)\s*착수|고발|제재|판결|기업결합\s*승인", title):
        return {}
    text = f"{title} {snippet}"
    if not re.search(r"반박|해명|설명|주장|밝혔", text) or not re.search(
        r"(?:공개매수(?:가)?|절차)\s*완료(?:된)?\s*(?:후|이후|뒤)|인수\s*(?:후|직전|과정)", text,
    ):
        return {}
    lead = re.match(rf"^(?:\[[^\]]+\]\s*)*(?P<speaker>{COMPANY_CORE})\s*[,，\"'‘’“”]+\s*(?P<body>.+)", title)
    if not lead:
        return {}
    body = lead["body"]
    speaker = clean_company_candidate(lead["speaker"])
    targets = []
    for subject_clause in re.finditer(
        r"(?:^|…|⋯|\.{2,}|[\"“])\s*(?P<subjects>[가-힣A-Za-z0-9&.+㈜·ㆍ-]+)\s+"
        r"(?:인수\s*차입금|(?:실제\s*)?차입금|차입\s*비율|논란|부실화|"
        r"고용[·ㆍ]차입\s*논란|(?:관련\s*)?노조\s*주장|인위적\s*구조조정|고배당)", body,
    ):
        targets.extend(clean_company_candidate(name) for name in re.split(r"[·ㆍ]", subject_clause["subjects"]))
    # A clipped coordinated headline can still name the second subject; no
    # action, nationality, or transaction role is inferred from that fragment.
    for support in re.finditer(r"%[·ㆍ](?P<target>[가-힣A-Za-z0-9&㈜-]{2,40})(?=\.{2,}|…|$)", body):
        targets.append(clean_company_candidate(support["target"]))
    for support in re.finditer(rf"(?:…|\,|\.{3})\s*(?P<target>{COMPANY_CORE}?)(?:에|에는)\s*\d[^…]{{0,30}}지원", body):
        targets.append(clean_company_candidate(support["target"]))
    targets = list(dict.fromkeys(name for name in targets if name and name != speaker))
    if not speaker or not targets:
        return {}
    claims = []
    for amount in iter_korean_won_amounts(snippet):
        before = snippet[max(0, amount.start - 45):amount.start]
        if re.search(r"(?:실제\s*(?:실행된\s*)?|(?:공개매수(?:가)?|절차)\s*완료(?:된)?\s*(?:후|이후|뒤)\s*실행된\s*)차입금(?:은|이)?\s*$", before):
            claims.append((format(amount.eok, "f"), snippet[max(0, amount.start - 45):amount.end]))
    if len({value for value, _ in claims}) != 1:
        return {}
    result = {"speaker": speaker, "targets": targets,
            "claim_signature": "past-acquisition-actual-borrowing:" + claims[0][0] + "억원",
            "evidence_text": claims[0][1], "source": "named_headline_and_past_finance_response"}
    statement_date = re.search(
        r"(?P<date>(?:20\d{2}년\s*)?(?:\d{1,2}월\s*)?\d{1,2}일)\s*"
        r"(?:(?:배포한|낸|발표한|공개한)\s*)?(?:입장문|해명자료|설명자료|반박자료)", snippet,
    )
    if statement_date:
        result["statement_date"] = re.sub(r"\s+", "", statement_date["date"])
    return result


def portfolio_prefixed_acquisition_parties(title: str) -> tuple[str, str] | None:
    """Keep an existing holding separate from the next acquisition in a headline.

    Both current parties are explicit after the portfolio description. The
    short buyer name is used exactly as written, without inferring a global
    alias to any similarly named fund or legal entity in the snippet.
    """
    match = re.match(
        r"^(?:\[[^\]]+\]\s*)*[가-힣A-Za-z0-9&.+㈜-]{2,40}(?:을|를)?\s+"
        r"(?:보유한|거느린|품은|인수한)\s+(?P<buyer>[가-힣A-Za-z0-9&.+㈜-]{2,40})\s*[,，]\s*"
        r"(?P<target>[가-힣A-Za-z0-9&.+㈜-]{2,40}?)(?:도|까지)?\s+"
        r"(?:품는다|인수(?:\s|$)|사들인다)",
        title,
    )
    if not match:
        return None
    buyer, target = (clean_company_candidate(match[role]) for role in ("buyer", "target"))
    if not buyer or not target or buyer == target:
        return None
    return buyer, target


def joint_acquisition_evidence(title: str, snippet: str = "") -> dict[str, object]:
    """Bind an explicitly joint buyer list to its current named target.

    Group representation is evidence local to this target and article. It is
    never a global assertion that a parent and its subsidiary are one company.
    """
    # Preferred bidders and auction participants are not a new closed buyer
    # group. Preserve the existing target sale-process identity; promoting
    # their list to buyers would split it from the seller's process coverage.
    if re.search(r"우선협상|예비입찰|본입찰|인수전", title):
        return {}
    if not re.search(r"공동|함께|컨소시엄", f"{title} {snippet}"):
        return {}
    lead = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*[\"'‘“][^\"'’”]{1,60}[\"'’”]\s*", "", title)
    match = re.match(
        rf"^(?P<buyers>{COMPANY_CORE}(?:\s*[·ㆍ/-]\s*{COMPANY_CORE})+)\s*[,，]\s*"
        rf"(?P<target>{COMPANY_CORE})\s+(?:\d[\d,.]*\s*(?:억|조|만)?\s*원?(?:에)?\s*)?"
        r"(?:공동\s*)?(?:인수|품었|품는다)", lead,
    )
    if not match:
        return {}
    buyers = [clean_company_candidate(value) for value in re.split(r"\s*[·ㆍ/-]\s*", match["buyers"])]
    target = clean_company_candidate(match["target"])
    if len(set(buyers)) < 2 or not target or any(not name or name == target for name in buyers):
        return {}
    if re.search(r"사업부|공장|사업$|주택|건물|부지", target):
        return {}
    representation = {}
    for buyer in buyers:
        group = buyer.removesuffix("그룹")
        if not group:
            continue
        pattern = (
            rf"(?<![가-힣A-Za-z0-9]){re.escape(group)}(?:그룹)?\s+"
            r"(?:(?:계열사인?|계열|산하)\s+)?"
            rf"(?P<entity>{COMPANY_CORE}?)(?:이|가|은|는)(?=\s)"
        )
        represented = {clean_company_candidate(m["entity"]) for m in re.finditer(pattern, snippet)} - {"", buyer, group}
        if len(represented) == 1:
            representation[group] = next(iter(represented))
    return {"target": target, "buyers": buyers, "group_representatives": representation,
            "source": "explicit_joint_headline_and_same_article_group_relation"}


def issuer_tender_response_target(title: str, snippet: str = "") -> str:
    """An issuer answering a bid rumour is the target, not 'foreign capital'."""
    if not re.search(r"공개매수설\s*해명|인수설\s*부인|(?:지분\s*)?인수\s*제안.{0,12}(?:없|않)", title):
        return ""
    lead = re.match(r"^\s*(?:\[[^\]]+\]\s*)*(?P<issuer>[^,，…]{2,45})\s*[,，]", title)
    if not lead:
        return ""
    issuer = clean_company_candidate(lead["issuer"])
    if not issuer or not re.search(r"당사\s*지분|제안.{0,12}(?:없|않)|인수설.{0,8}부인", f"{title} {snippet}"):
        return ""
    return issuer


VOTING_CAP_CHANGE = re.compile(
    r"(?:의결권|의결\s*지분)\s*(?:행사\s*)?(?:한도|상한)\s*"
    r"(?P<old>\d{1,3}(?:\.\d+)?)\s*%\s*(?:→|⇒|에서)\s*"
    r"(?P<new>\d{1,3}(?:\.\d+)?)\s*%"
)


def voting_cap_subscription_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Resolve the investor and share issuer for an existing subscription amendment."""
    if "의결" not in title or not (cap := VOTING_CAP_CHANGE.search(title)):
        return {}
    if (max(float(cap["old"]), float(cap["new"])) > 100
            or re.search(r"추진|검토|목표|제안|예정|가능성|경영권|공동\s*지배|최대주주|[?？]", title)
            or re.search(r"(?:지분|주식)\s*\d+(?:\.\d+)?\s*%\s*(?:를|을)?\s*(?:취득|확보|보유)", title)
            or re.search(r"(?:경영권|지배권)\s*(?:을|를)?\s*(?:취득|이전|인수|확보)|공동\s*지배\s*계약", snippet)):
        return {}
    # The actor named in the headline must also be the subscription counterparty.
    # The mining project or asset mentioned in the headline does not name its issuer.
    lead = re.match(rf"^\s*(?:\[[^\]]+\]\s*)*(?P<actor>{COMPANY_CORE})\s*[,，]", title)
    parties = re.search(
        rf"['‘“\"](?P<issuer>{COMPANY_CORE})(?:\s*\([^)]+\))?['’”\"](?:은|는|이|가)\s+"
        rf"(?P<investor>{COMPANY_CORE}?)(?:과|와)\s+(?:[\d,.]+\s*(?:조|억|만)?\s*(?:원|달러)\s*(?:규모의?\s*)?)?"
        r"(?:주식|신주)\s*인수\s*계약", snippet,
    )
    if not lead or not parties:
        return {}
    buyer = clean_company_candidate(parties['investor'])
    target = clean_company_candidate(parties['issuer'])
    actor = lead['actor'].removesuffix('그룹')
    if not actor or not target or buyer == target or not buyer.startswith(actor):
        return {}
    if not re.search(r"투자\s*(?:규모|금액).{0,45}기존\s*계약과\s*동일|투자\s*약정\s*유지", snippet):
        return {}
    return {"buyer": buyer, "target": target, "new_cap": cap["new"]}


def subsidiary_sale_rumor_evidence(title: str, snippet: str = "") -> dict:
    """Bind a bank sale denial to its named local bank and jurisdiction."""
    if not re.search(r"(?:인수|매각)설", title) or not re.search(r"인도네시아|인니", title):
        return {}
    regulator = bool(re.search(r'(?:당국|감독청).{0,20}공식\s*보고\s*없', title))
    if not regulator and not re.search(r"계획\s*없|부인|선\s*그어|정면\s*진화|지배구조\s*변화\s*없", title):
        return {}
    # A plan to sell the subsidiary's assets or another affiliate is a
    # distinct transaction, even when the local bank appears as the seller.
    if re.search(r"(?:대출|채권|부동산|자산|자회사|지점)\s*(?:의\s*)?(?:인수|매각)설", title):
        return {}
    bank = r"[A-Za-z가-힣0-9]{1,16}뱅크"
    named = re.search(rf"(?P<bank>{bank})(?:의)?\s*(?:지분\s*)?(?:매각|인수)설", title)
    if not named:
        named = re.search(rf"(?P<bank>{bank})[.…⋯]+\s*(?:인니|인도네시아)\s*(?:인수|매각)설", title)
    relation = re.search(rf"(?P<owner>[A-Za-z가-힣]+은행)(?:의)?\s*현지법인\s+(?P<bank>{bank})", snippet)
    if not named and relation:
        # A parent-led headline must identify the same parent; a passing
        # subsidiary mention cannot disambiguate some other issuer's rumour.
        parent = relation['owner']
        if re.match(re.escape(parent) + r"(?=\s|[,，])", title.replace('銀', '은행')):
            named = relation
    if not named or (relation and named['bank'] != relation['bank']):
        return {}
    target = named['bank']
    owner = relation['owner'] if relation else ''
    if not owner and re.match(r"^(?:KB)?국민은행[,，]", title) and re.search(r"KB국민은행", snippet):
        owner = 'KB국민은행'
    return {'owner': owner, 'target': target, 'jurisdiction': '인도네시아',
            'regulator_no_filing': regulator}


def _subsidiary_business_sale(lead: str, snippet: str) -> dict[str, str]:
    # A parent-led description may name a subsidiary as the actual owner.
    # Bind the same buyer, parent and unit in the affirmative current clause.
    if '자회사' not in snippet or '사업' not in lead:
        return {}
    match = re.match(rf"^(?P<buyer>{COMPANY_CORE}(?:\s+PE)?)\s*[,，]\s*(?P<parent>{COMPANY_CORE}?)(?:의)?\s+"
                     r"(?P<asset>[가-힣]{2,15}사업(?:부문|부)?)\s*(?:인수|양수)(?:\s*(?:추진|계약|완료|검토))?\s*$", lead)
    if not match:
        return {}
    buyer, parent, asset = (match[k] for k in ('buyer', 'parent', 'asset'))
    sellers = set()
    for clause in re.split(r'\s+\|\s+|[.!?…⋯]', snippet):
        evidence = re.search(rf"(?:^|[ (]){re.escape(buyer)}\)?(?:가|이|는|은)\s+{re.escape(parent)}(?:의)?\s+"
                             rf"자회사\s+(?P<seller>{COMPANY_CORE}?)의\s+{re.escape(asset)}\s*"
                             r"(?:인수|양수)(?:를)?\s*(?:추진|검토|완료|계약|했다|한다)", clause)
        if evidence and not re.search(r'당시|과거|지난해|작년|부인|아니|않|무관', clause):
            sellers.add(clean_company_candidate(evidence['seller']))
    if len(sellers) != 1 or '' in sellers:
        return {}
    seller = sellers.pop()
    return {'kind': 'business_unit', 'seller': seller, 'buyer': buyer, 'parent': parent,
            'asset': asset, 'source': 'subsidiary_owned_business_sale'}


def scoped_asset_transaction_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Keep a headline's named property or owner/product unit as an asset.

    Only the current headline supplies the asset. A second facility mentioned
    in background copy cannot replace it. Bare product acronyms are hints for
    same-owner, unique-unit reconciliation, never standalone company targets.
    """
    lead = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", title)
    if subsidiary_asset := _subsidiary_business_sale(lead, snippet):
        return subsidiary_asset
    joint = re.match(rf"^(?P<a>{COMPANY_CORE})[·ㆍ](?P<b>{COMPANY_CORE})\s*[,，]\s*(?P<body>.+)", lead)
    if joint and re.search(r"합작|공동\s*출자", joint["body"]):
        transfer = re.search(
            rf"(?P<buyer>{COMPANY_CORE}?)(?:이|가)\s+(?P<seller>{COMPANY_CORE})의\s+"
            r"(?P<product>[A-Z][A-Z0-9]{1,11})\s*사업(?:부)?(?:을|를)\s*인수", snippet,
        )
        if transfer and {transfer["buyer"], transfer["seller"]} == {joint["a"], joint["b"]}:
            unit = re.search(r"(?:[가-힣]{2,8}\s+)?" + re.escape(transfer["product"]) + r"\s*사업(?:부)?", joint["body"])
            if unit:
                # Both named parties and the same product are explicit in the
                # current ownership-transfer sentence of this JV article.
                lead = f"{transfer['seller']}, {unit[0]} {transfer['buyer']}에 매각"
    price = r"(?:\d[\d,.천백십조억만\s]*(?:원|달러)?(?:에|규모)?\s*)?"
    property_match = re.match(
        rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*[‘'“\"]?"
        r"(?P<asset>[가-힣A-Za-z0-9&.]{2,25}\s*(?:물류센터|데이터센터))\s*"
        rf"{price}(?:전격\s*)?인수", lead,
    )
    if not property_match:
        property_match = re.match(
            rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*{price}\s*"
            rf"(?:[가-힣0-9]+(?:역|동|구)\s+)?[‘'“\"]?"
            rf"(?P<asset>[가-힣A-Za-z0-9&.]{{2,25}}빌딩)[’'”\"]?(?:을|를)?\s*{price}\s*인수", lead,
        )
    if property_match:
        buyer = clean_company_candidate(property_match["buyer"])
        asset = re.sub(r"\s+", "", property_match["asset"])
        qualifier = re.sub(r"(?:물류센터|데이터센터)$", "", asset)
        if buyer and qualifier not in {"신규", "우량", "대형", "신축", "국내", "해외", "새로운"}:
            return {"kind": "property", "buyer": buyer, "asset": asset,
                    "source": "headline_named_property_acquisition"}
    owner_lead = re.match(rf"^(?P<seller>{COMPANY_CORE})\s*[,，]\s*(?P<body>.+)", lead)
    if not owner_lead or not re.search(r"매각|양도|사업\s*정리", owner_lead["body"]):
        return {}
    seller = clean_company_candidate(owner_lead["seller"])
    body = owner_lead["body"]
    buyer = ""
    buyer_match = re.search(rf"(?P<buyer>{COMPANY_CORE}?)(?:에게|에)\s*(?:매각|양도|[A-Za-z가-힣]+\s*사업)", body)
    if buyer_match:
        buyer = clean_company_candidate(buyer_match["buyer"])
    # Uppercase product abbreviations and an optional place qualifier are
    # explicitly typed by 사업/사업부. Do not absorb the destination buyer.
    unit = re.search(
        r"(?:(?P<place>[가-힣]{2,8})\s+)?(?P<product>[A-Z][A-Z0-9]{1,11})\s*"
        r"사업(?:부문|부)?(?=\s|[을를은는,.…]|$)", body,
    )
    if unit and seller:
        place = unit["place"] or ""
        if buyer and place in {buyer + "에", buyer + "에게"}:
            place = ""
        product = unit["product"]
        return {"kind": "business_unit", "seller": seller, "buyer": buyer,
                "asset": place + product + "사업", "product": product, "place": place,
                "source": "headline_owner_product_business_unit"}
    hint = re.match(r"(?P<product>[A-Z][A-Z0-9]{1,11})\s+매각", body)
    if hint and seller:
        return {"kind": "business_unit_hint", "seller": seller, "product": hint["product"],
                "source": "headline_owner_acronym_sale_hint"}
    return {}


def target_led_tender_parties(title: str, snippet: str = "") -> tuple[str, str] | None:
    """Resolve 'Target, Bidder-side tender outcome' with target corroboration.

    The side suffix is grammatical evidence local to this headline. It is
    never stripped from arbitrary company names or registered as an alias.
    """
    match = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<target>{COMPANY_CORE})\s*[,，]\s*"
        rf"(?P<buyer>{COMPANY_CORE}?)\s*측\s+공개매수", title,
    )
    if not match:
        return None
    target = clean_company_candidate(match.group("target"))
    buyer = clean_company_candidate(match.group("buyer"))
    if not target or not buyer or target == buyer:
        return None
    if not re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(target)}(?:의|에\s*대한)?\s+공개매수", snippet):
        return None
    return buyer, target


@lru_cache(maxsize=8192)
def paid_new_share_owner_evidence(title: str, snippet: str = "") -> dict[str, object]:
    """Bind a holder-changing paid issuance to its named issuer and investor.

    Exact possessive source grammar protects names ending in a case-like
    syllable; it does not relax the generic company-name cleaner.
    """
    headline = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    if not re.search(r"최대\s*주주.{0,18}(?:바뀐|변경|교체)", headline) or not re.search(r"투자\s*유치|유상\s*증자|신주", headline):
        return {}
    lead = re.match(rf"^(?P<target>{COMPANY_CORE})\s*[,，]", headline)
    if not lead:
        return {}
    raw_target = lead["target"]
    for clause in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", clean_html_text(snippet)):
        if re.search(r"지난해|작년|과거|당시|예정|계획|납입이\s*완료되면|납입.{0,12}(?:아니|않|못|부인)", clause):
            continue
        match = re.search(
            rf"(?<![가-힣A-Za-z0-9])(?P<buyer>{COMPANY_CORE}?)(?:은|는|이|가)\s+"
            rf"{re.escape(raw_target)}의\s*신주[^.!?。]{{0,100}}(?:인수|취득)(?:했|했고|했으며|하고)", clause,
        )
        if not match or not re.search(r"(?:대금|주금|신주|증자)?\s*납입.{0,12}(?:마쳤|완료|끝냈)", clause):
            continue
        buyer = clean_company_candidate(match["buyer"])
        target = clean_company_candidate(raw_target, bound_name=True)
        if not buyer or not target or buyer == target or buyer not in headline:
            continue
        payment = re.search(r"(?:(?P<year>20\d{2})년\s*)?(?:(?P<month>\d{1,2})월\s*)?"
                            r"(?P<day>\d{1,2})일\s*(?:대금|주금)?\s*납입", clause)
        return {"buyer": buyer, "target": target, "evidence_clause": clause.strip(),
                "payment_date_parts": {key: int(value) for key, value in payment.groupdict().items() if value} if payment else {}}
    return {}


def largest_shareholder_change_parties(title: str, snippet: str = "") -> tuple[str, str] | None:
    """Identify a stated ownership change in either headline word order."""
    headline = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    paid = paid_new_share_owner_evidence(title, snippet)
    if paid:
        return str(paid["buyer"]), str(paid["target"])
    if re.search(r"최대주주.{0,10}(?:눈앞|유력|가능|예정|될까|돼도|되면|될\s*경우)", headline):
        return None
    role = r"(?:\s+(?:회장|부회장|사장|대표))?"
    issuer = rf"{COMPANY_CORE}(?:\s+[A-Z][A-Z0-9&.]{{1,9}})?"
    result = r"(?:등극|됐다|되었다|올랐다|올라|로(?=\s|…|⋯|·|\.|$))"
    patterns = (
        rf"^(?P<buyer>{COMPANY_CORE}){role}\s*[,，]\s*(?P<target>{issuer})\s+최대주주\s*{result}",
        rf"^(?:\d+년간\s+지분\s+늘린\s+)?(?P<buyer>{COMPANY_CORE}){role}\s*[,，]\s*"
        rf"(?:(?:{COMPANY_CORE})\s+제치고\s+)?(?P<target>{issuer})\s+최대주주\s*{result}",
        rf"^(?P<target>{issuer})\s*[,，]?\s+최대주주\s*[,，]?\s*(?P<buyer>{COMPANY_CORE}?){role}(?:으로|로)\s+변경",
        rf"^(?P<buyer>{COMPANY_CORE}){role}\s*[,，]\s*\d[\d,.]*\s*(?:조|억|만)?원\s*"
        rf"공개매수\s*(?:마무리|완료|종료)(?:…|⋯|\.{{2,}})\s*(?P<target>{issuer})\s+최대주주\s*{result}",
    )
    # An analytical headline can report the same completed ownership result
    # without repeating 'largest shareholder'. Require the named issuer and
    # person in the headline AND one current lead sentence linking their
    # tender result to the ownership-change filing. A mere stake holding or
    # historical reference must not manufacture a change of control.
    indirect = re.match(
        rf"^(?P<buyer>[가-힣]{{2,4}}){role}\s*[,，]\s*(?P<target>{issuer})\s+"
        r"(?:지휘봉|지분\s*\d+(?:\.\d+)?\s*%\s*확보)", headline,
    )
    if indirect:
        buyer, target = indirect["buyer"], indirect["target"]
        for clause in re.split(r"(?<=[.!?。])\s+|\n", clean_html_text(snippet)):
            if re.search(r"지난해|작년|과거|당시|한때|앞서|변경\s*(?:예정|가능|검토)", clause):
                continue
            if re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(target)}(?:은|는|이|가)\s+"
                rf"{re.escape(buyer)}{role}(?:의)?\s+(?:주식\s+)?공개매수\s+결과"
                r"[^.!?。]{0,100}최대주주\s+변경[^.!?。]{0,30}공시", clause,
            ):
                return buyer, target
    for pattern in patterns:
        match = re.match(pattern, headline)
        if not match:
            continue
        buyer = clean_company_candidate(match["buyer"])
        target = clean_company_candidate(match["target"])
        if buyer and target and buyer != target:
            # A report can name the operating company in its headline and
            # refer to the same shareholder-change filing under the group
            # name in the lead. This is article-local co-reference evidence,
            # not a global group/subsidiary alias.
            for group in re.finditer(
                rf"(?<![가-힣A-Za-z0-9])(?P<name>{COMPANY_CORE}?그룹)(?:은|는|이|가)\s+최대주주\s+변경", snippet,
            ):
                stem = group["name"].removesuffix("그룹")
                if len(stem) >= 2 and buyer.startswith(stem):
                    buyer = group["name"]
                    break
            return buyer, target
    return None


@lru_cache(maxsize=8192)
def disclosed_holder_sale(title: str, snippet: str) -> tuple[str, str, str] | None:
    """Bind a signed controlling-block sale to its seller, issuer and buyer."""
    # A minority percentage alone says nothing about a change of control. Bind
    # the signed sale to the issuer's own disclosure of a new largest holder.
    if "최대주주" not in snippet or not re.search(r"매각\s*계약(?:\s*체결)?$", title):
        return None
    headline = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    stake = re.fullmatch(
        rf"(?P<seller>[가-힣]{{2,4}})\s*[,，]\s*(?P<issuer>{COMPANY_CORE})\s+"
        r"(?:보유\s+)?지분\s+\d+(?:\.\d+)?\s*%\s+매각\s*계약(?:\s*체결)?", headline,
    )
    if not stake or re.search(r"(?:경영권|지배권|지배력)(?:은|이|에는)?\s*(?:변동\s*없|그대로|유지|이전되지\s*않)", snippet):
        return None
    seller, issuer = stake["seller"], clean_company_candidate(stake["issuer"])
    # Require both clauses to concern these same shares. The buyer is the
    # recipient of the sale, not another entity mentioned later in the report.
    deal = re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(issuer)}(?:\(\d+\))?(?:의)?\s+최대주주\s+"
        rf"{re.escape(seller)}\s+(?:부?회장|사장|대표)(?:이|가|은|는)\s+보유한\s+"
        rf"(?:보통주|주식)\s*[\d,.만천백십]+\s*주를\s+(?:주식회사\s+|㈜|\(주\)\s*)?"
        rf"(?P<buyer>{COMPANY_CORE}?)(?:에|에게)\s+(?:매각|양도)하는\s+계약을\s+(?:체결했다|맺었다)[.]\s*"
        rf"{re.escape(issuer)}(?:은|는|이|가)\s+(?:\d{{1,2}}일\s+)?최대주주\s*변경을\s*수반하는\s*"
        r"주식\s*(?:매매|양수도)\s*계약을\s*(?:공시했|공시하였)", clean_html_text(snippet),
    )
    if deal:
        buyer = clean_company_candidate(deal["buyer"])
        if buyer and buyer not in {seller, issuer, "제3자", "법인", "타인", "투자자"}:
            return seller, issuer, buyer
    return None


@lru_cache(maxsize=8192)
def personal_share_disposal_parties(
    title: str, snippet: str = "", *, require_person_evidence: bool = True,
    holder_candidates: tuple[tuple[str, str], ...] = (),
) -> tuple[str, str] | None:
    """Bind an individual's disposed shares to their named issuer.

    Employment is not issuer evidence. If a headline omits the issuer, only
    that holder's explicitly reduced issuer stake in the lead can supply it.
    This identity intentionally survives a change from announced to completed
    disposal and matches the existing holder/issuer strategic-stake ledger.
    """
    headline = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    lead = clean_html_text(snippet)
    headline = re.sub(r"㈜|\(주\)|주식회사\s*", "", headline)
    lead = re.sub(r"㈜|\(주\)|주식회사\s*", "", lead)
    first_clause = re.split(r"…|⋯|\.{2,}", headline, maxsplit=1)[0]
    if not re.search(r"매각|매도|처분|팔았", first_clause):
        later_clause = headline[len(first_clause):].lstrip("…⋯. ")
        if re.match(r"[가-힣]{2,4}\s*[,，]", later_clause):
            headline = later_clause
    if not re.search(r"매각|매도|처분|팔았", headline):
        return None
    if re.search(r"경영권|최대주주\s*(?:변경|교체)|지배권\s*(?:이전|매각)", headline):
        return None
    role = r"(?:회장|부회장|사장|대표|창업주|창업자)"
    issuer_first = re.match(
        rf"^(?P<issuer>{COMPANY_CORE}?)\s+(?:지분|주식)\s+"
        r"[^…⋯.!?]{0,45}(?:매각|매도|처분)\s*(?:완료|마무리)", headline,
    )
    if issuer_first:
        issuer = clean_company_candidate(issuer_first["issuer"])
        # Anonymous headlines must identify this issuer's disposing holder in
        # the lead. A surname alone is resolved only against unique same-day
        # named-holder evidence supplied by preflight, never world knowledge.
        reference = re.search(
            rf"(?<![가-힣])(?P<holder>[가-힣]{{1,4}})\s+{role}의\s+"
            rf"{re.escape(issuer)}\s+(?:보유\s+)?지분율(?:은|이)?\s+(?:기존\s+)?"
            r"\d+(?:\.\d+)?\s*%에서\s*\d+(?:\.\d+)?\s*%로"
            r"[^\n。]{0,25}(?:낮아|하락|줄|감소|떨어졌)", lead,
        ) if issuer else None
        if reference:
            holder = reference["holder"]
            if len(holder) >= 2:
                return holder, issuer
            matches = {
                name for name, company in holder_candidates
                if name.startswith(holder) and len(name) >= 2
                and clean_company_candidate(company).casefold().replace(" ", "") == issuer.casefold().replace(" ", "")
            }
            if len(matches) == 1:
                return next(iter(matches)), issuer
        return None
    # Start with a personal subject, including a leading quotation describing
    # the purpose. A short Korean company name alone is never a person.
    person = re.match(
        rf"^(?:[‘'\"][^’'\"]+[’'\"]\s*(?:마련한\s+)?)?"
        rf"(?P<holder>[가-힣]{{2,4}})(?=\s|[,，])", headline,
    )
    if not person:
        return None
    holder = person["holder"]
    if not clean_company_candidate(holder) or re.search(
        r"(?:그룹|은행|증권|보험|공사|공단|재단)$", holder,
    ):
        return None
    holder_context = headline[person.start():person.end() + 35]
    if require_person_evidence and not (re.search(role, holder_context)
            or re.search(rf"(?<![가-힣])(?:{re.escape(holder)}|{re.escape(holder[:1])})\s+(?:{COMPANY_CORE}\s+)?{role}", lead)
            or re.search(r"재산\s*분할|이혼|개인\s*자금", headline + " " + lead)):
        return None
    # Restrict direct evidence to the same headline clause, before later news
    # about another manager or another transaction starts.
    segment = re.split(r"…|⋯|\.{2,}", headline, maxsplit=1)[0]
    if not re.search(r"매각|매도|처분|팔았", segment):
        remainder = headline[len(segment):]
        if re.search(r"[가-힣]{2,4}\s*[,，]", remainder):
            return None
        segment = headline
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9])(?P<issuer>{COMPANY_CORE}?)\s*"
        r"(?:주식|지분)(?:을|를)?\s*[^…⋯.!?]{0,55}?(?:매각|매도|처분|팔았)", segment,
    )
    if not match:
        match = re.search(
            rf"(?<![가-힣A-Za-z0-9])(?P<issuer>{COMPANY_CORE}?)\s+"
            r"\d[\d,.만천백십]*\s*주\s*(?:추가\s*)?(?:매도|매각|처분)", segment,
        )
    issuer = clean_company_candidate(match["issuer"]) if match else ""
    if not issuer:
        # 'X Group chairman sold shares' is not enough. Recover only the
        # issuer whose same holder's stake is explicitly reported as falling.
        reduced = re.search(
            rf"(?<![가-힣])(?:{re.escape(holder)}|{re.escape(holder[:1])})\s+{role}의\s+"
            rf"(?P<issuer>{COMPANY_CORE}?)\s*지분율(?:은|이)?\s+"
            r"\d+(?:\.\d+)?\s*%에서\s*\d+(?:\.\d+)?\s*%로\s*"
            r"(?:낮아|하락|줄|감소)", lead,
        )
        issuer = clean_company_candidate(reduced["issuer"]) if reduced else ""
    if not issuer or issuer == holder or issuer in {"사임", "퇴진", "용퇴", "은퇴"}:
        return None
    return holder, issuer


def personal_stake_transaction_parties(title: str, snippet: str = "") -> tuple[str, str] | None:
    """Bind a named individual to the issuer of an explicit share purchase.

    Job titles, funding sources and verbs between the issuer and the tender
    action are grammar, not additional companies. A person's employer alone
    never establishes a target for an unrelated acquisition.
    """
    title = LEADING_BRACKET_RE.sub("", clean_html_text(title))
    title = re.sub(r"^[\"'‘“]([^\"'’”]+)[\"'’”](?:\.{2,}|…)?\s*", r"\1 ", title)
    role = r"(?:(?:미래전략총괄|미래전략실장|총괄)\s*)?(?:회장|부회장|사장|대표|실장)"
    patterns = []
    if re.search(r"공개\s*매수", snippet):
        patterns.extend((
            rf"^(?P<target>{COMPANY_CORE})\s+최대주주\s+(?P<buyer>[가-힣]{{2,4}})\s+{role}(?:으로|로)\s+변경",
            rf"^(?P<buyer>[가-힣]{{2,4}})\s*[,，]\s*(?P<target>{COMPANY_CORE})\s+최대주주\s+(?:등극|확정)",
        ))
    if re.search(r"공개\s*매수", title):
        patterns.extend((
            rf"^(?P<buyer>[가-힣]{{2,4}})\s+(?P<target>{COMPANY_CORE})\s+{role}\s*[,，]",
            rf"^(?P<target>{COMPANY_CORE})\s+(?P<buyer>[가-힣]{{2,4}})\s+{role}\s*[,，]",
            rf"^(?:[가-힣A-Za-z]+\s+\d(?:세|남)\s+)?(?P<buyer>[가-힣]{{2,4}})(?:\s+{role})?\s*[,，]\s*"
            r"(?:(?:개인\s*자금\s*)?[‘'\"]?\d[\d,.]*(?:억|만|조)?(?:원|주)?\s*(?:규모)?[’'\"]?\s*(?:들여|투입해)?\s*)?"
            rf"(?P<target>{COMPANY_CORE})\s+(?=(?:공개매수|지분|주식|보통주|\d))",
            rf"^(?P<buyer>[가-힣]{{2,4}})\s+(?P<target>{COMPANY_CORE})\s*['\"]공개매수['\"]",
        ))
    patterns.append(
        rf"^지분\s*\d+(?:\.\d+)?\s*%\s*매입\s+(?P<buyer>[가-힣]{{2,4}})\s*[,，]\s*"
        rf"(?P<target>{COMPANY_CORE})\s+최대주주(?:로|에)"
    )
    prospective_owner = (
        rf"^(?P<buyer>[가-힣]{{2,4}})\s*[,，]\s*(?P<target>{COMPANY_CORE})"
        r"\s+최대주주\s+눈앞(?=\s|…|\.|$)"
    )
    if owner_match := re.match(prospective_owner, title):
        buyer_name, issuer_name = owner_match.group("buyer"), owner_match.group("target")
        # A prospective ownership headline alone is not an offer. Require a
        # current clause in which that same person, bearing an executive role,
        # explicitly tenders for the same named issuer's quantified stake.
        current_offer = (
            rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer_name)}\s+"
            rf"(?:{COMPANY_CORE}(?:\([^()]{{1,50}}\))?\s+)?"
            rf"{role}(?:은|는|이|가)\s+{re.escape(issuer_name)}(?:의)?\s+"
            r"지분\s+\d+(?:\.\d+)?\s*%\s*공개\s*매수(?:에|를)?\s+"
            r"(?:나선다|추진한다|진행한다)(?=[.!?。…⋯\s]|$)"
        )
        for clause in re.split(r"(?<=[.!?。])\s+|\n|\|", clean_html_text(snippet)):
            if re.search(r"지난해|작년|과거|당시|한때|앞서|(?:19|20)\d{2}년|"
                         r"사실(?:이)?\s*아니|부인|취소|철회", clause):
                continue
            if re.search(current_offer, clause):
                patterns.append(prospective_owner)
                break
    for pattern in patterns:
        match = re.search(pattern, title)
        if not match:
            continue
        buyer = clean_company_candidate(match.group("buyer"))
        target = clean_company_candidate(match.group("target"))
        # A short Korean corporate name can fit the person's name grammar.
        # Neither a corporate suffix nor a money/quantity token is a person or
        # issuer, even when another executive's private funds appear nearby.
        if (re.search(r"(?:그룹|홀딩스|은행|증권|보험|캐피탈|벤처스|파트너스|재단|공사)$", buyer)
                or re.fullmatch(r"[\d,.]+(?:억|만|조)?(?:원|주|%)?", target)):
            continue
        head = title[:match.end()]
        family_context = bool(re.match(r"[가-힣A-Za-z]+\s+\d(?:세|남)\s+", title))
        if not re.search(role, head) and not family_context and not title.startswith("지분"):
            if not (re.search(rf"{re.escape(buyer)}[^.!?]{{0,70}}{role}", snippet)
                    or re.search(rf"{re.escape(buyer[:1])}\s+(?:회장|사장|대표|실장)", snippet)
                    or re.search(r"사재|개인\s*자금", title + " " + snippet)):
                continue
        # Employment does not mean the employer is being bought. Prefer an
        # explicitly different tender target instead of inventing a self bid.
        if re.search(role, head):
            other = re.search(rf"(?P<target>{COMPANY_CORE})\s+공개\s*매수", title[match.end():])
            if other and (named := clean_company_candidate(other.group("target"))) and named != target:
                continue
        # Bare '머시너리' is not a global alias. The Hanwha family context
        # identifies the shorthand used in the Oct 12 Bloter announcement.
        if target == "머시너리" and re.match(r"한화\s+\d(?:세|남)\s+", title):
            target = "한화M&S"
        if buyer and target and buyer != target:
            return buyer, target
    return None


def qualified_acquisition_parties(title: str) -> tuple[str, str] | None:
    """Bind named parties across an explicit target-company descriptor."""
    cleaned_title = LEADING_BRACKET_RE.sub("", clean_html_text(title))
    match = re.match(
        rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
        r"(?:[가-힣A-Za-z]+\s+){1,3}(?:설립|창업한|세운)\s+"
        rf"(?P<target>{COMPANY_CORE})(?:와|과)(?:\s+조건부)?\s+인수\s*계약",
        cleaned_title, flags=re.IGNORECASE,
    )
    if not match:
        match = re.match(
            rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
            r"(?:[가-힣A-Za-z0-9·/-]+\s+){0,4}(?:개발사|제조사)\s+"
            rf"[‘'\"“]?(?P<target>{COMPANY_CORE})[’'\"”]?\s+인수(?=$|\s|[.…⋯,，])",
            cleaned_title, flags=re.IGNORECASE,
        )
    if not match:
        match = re.match(
            rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
            r"\d[\d,.]*\s*(?:조|억|만)(?:\s*\d[\d,.]*\s*(?:억|만))?\s*"
            r"(?:원|달러|유로|파운드)에\s+"
            rf"[‘'\"“]?(?P<target>{COMPANY_CORE})[’'\"”]?\s+인수(?=$|\s|[.…⋯,，])",
            cleaned_title, flags=re.IGNORECASE,
        )
    if not match:
        # Country-prefixed listed-company tender headlines need this new
        # grammar. Keep the earlier acquisition grammars unchanged: widening
        # those paths bypasses an established deal alias for one spelling and
        # splits it from the remaining reports of that same transaction.
        listed_tender_title = re.sub(r"^\s*(?:美|英|日|中|獨|佛|加|豪|印)\s*", "", cleaned_title)
        match = re.match(
            rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
            r"(?:코스닥|코스피|유가증권시장)\s*(?:상장사|상장기업|상장법인)\s+"
            rf"[‘'\"“]?(?P<target>{COMPANY_CORE})[’'\"”]?\s+"
            r"(?:잔여\s*지분\s*)?공개\s*매수(?=$|\s|[.…⋯,，])",
            listed_tender_title, flags=re.IGNORECASE,
        )
    if not match:
        return None
    buyer, target = (clean_company_candidate(match.group(key)) for key in ("buyer", "target"))
    if target.endswith(("공장", "사업부", "사업부문")):
        return None
    return (buyer, target) if buyer and target and buyer != target else None


def corroborated_article_target(title: str, snippet: str) -> tuple[str, str, str] | None:
    """Resolve a headline typo only from a same-document signed-deal clause.

    This does not create a reusable entity alias. Require the same buyer, one
    explicit current target, a closely matching name and an absent headline
    variant, so another purchase mentioned in background cannot replace it.
    """
    pair = _named_acquisition_pair(LEADING_BRACKET_RE.sub("", clean_html_text(title)))
    if not pair or pair[1] in snippet or re.search(r"과거|지난해|작년|앞서|별도|추가로|다른", snippet):
        return None
    buyer, headline_target = pair
    if not re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer)}(?:는|가|에\s*따르면)", snippet):
        return None
    targets = {clean_company_candidate(m.group("target")) for m in re.finditer(
        rf"(?P<target>{COMPANY_CORE})\s+지분\s*100\s*%를\s*인수하는\s*"
        r"주식양수도계약을\s*체결했", snippet,
    )}
    targets.discard("")
    if len(targets) != 1:
        return None
    target = next(iter(targets))
    if target == headline_target:
        return None
    old = re.fullmatch(r"(?P<stem>.{2,})(?:화물|항공|물류)", headline_target)
    new = re.fullmatch(r"(?P<stem>.{2,})(?:화물|항공|물류)", target)
    if not old or not new or old.group("stem") != new.group("stem"):
        return None
    return buyer, headline_target, target


def editorial_transaction_subject(title: str, snippet: str = "") -> str:
    """Keep a named series subject when the headline action is generic.

    A series about one company may discuss another target. Require both a
    generic control-sale headline and the same named company in its text.
    """
    match = re.match(rf"^\s*\[(?P<name>{COMPANY_CORE})\s+미스터리\]\s*(?P<rest>.+)$", title)
    if not match or not re.match(r"(?:(?:수상한|논란의|의문의|불투명한)\s+)?경영권\s*(?:매각|거래|분쟁)", match.group("rest")):
        return ""
    name = clean_company_candidate(match.group("name"))
    if name and re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|[^가-힣A-Za-z0-9]|은|는|이|가|의)", snippet):
        return name
    return ""


def current_subsidiary_tender_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Bind a parent's current residual-share offer to its named subsidiary.

    A newsroom short name may be expanded only by the same article's current
    subsidiary/ADS clause. This never establishes a global prefix-name alias.
    """
    if re.search(r"지난해|작년|과거|철회|실패|무산|매각|전세|공장", title):
        return {}
    if not (re.search(r"공개\s*매수|완전\s*자회사|자회사\s*완전\s*인수", title)
            or (re.search(r"잔여\s*지분", title) and re.search(r"공개\s*매수", snippet))):
        return {}
    actor = re.search(rf"(?:^|…|⋯|\.{{2,}})\s*(?P<buyer>{COMPANY_CORE})\s*[,，](?P<body>.+)", title)
    if not actor:
        return {}
    buyer = clean_company_candidate(actor["buyer"])
    if not buyer:
        return {}
    body = actor["body"]
    title_targets = {clean_company_candidate(match["target"]) for match in re.finditer(
        rf"[‘'\"“]?(?P<target>{COMPANY_CORE})[’'\"”]?\s+"
        r"(?:잔여\s*지분|완전\s*자회사화|공개\s*매수)", body,
    )} - {"", buyer}
    if len(title_targets) > 1:
        return {}
    short_target = next(iter(title_targets), "")
    candidates: dict[str, str] = {}
    for clause in re.split(r"(?<=[다요])\.|[!?…⋯|]|\.{3}", snippet):
        if re.search(r"지난해|작년|과거|당시|앞서|지난\s*\d+월|비구속적\s*제안", clause):
            continue
        for pattern in (
            rf"자회사(?:인)?\s+(?P<target>{COMPANY_CORE}?)(?:\([A-Za-z][A-Za-z0-9 .-]{{1,45}}\))?(?:의)?\s+"
            r"(?:잔여\s*지분|완전\s*자회사화)",
            rf"(?P<target>{COMPANY_CORE}?)(?:의)?\s+미국예탁증서\s*\(ADS\)",
            rf"{re.escape(buyer)}(?:은|는|이|가)\s+이번\s*거래가\s*완료되면\s+"
            rf"(?P<target>{COMPANY_CORE}?)의\s+나스닥\s*상장폐지",
        ):
            for match in re.finditer(pattern, clause, flags=re.I):
                target = clean_company_candidate(match["target"])
                if target and target != buyer:
                    # Anonymous subsidiary headlines need an attributable
                    # buyer in the same clause, not another company's deal.
                    if not (short_target and (target == short_target or
                            (len(short_target) >= 4 and target.startswith(short_target)))):
                        if not re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer)}(?:은|는|이|가|의|\s)", clause):
                            continue
                    candidates[target] = clause.strip()
    if len(candidates) > 1:
        return {}
    named_target = next(iter(candidates), "")
    if short_target and named_target and short_target != named_target:
        if len(short_target) < 4 or not named_target.startswith(short_target):
            return {}
        # A country-qualified subsidiary is not its similarly named sister.
        country_tokens = {"美": "미국", "미국": "미국", "英": "영국", "영국": "영국",
                          "日": "일본", "일본": "일본", "中": "중국", "중국": "중국"}
        countries = {country_tokens[m[1]] for m in re.finditer(r"(美|미국|英|영국|日|일본|中|중국)\s*(?:(?:나스닥|증시)\s*)?(?:상장\s*)?자회사", title + " " + snippet)}
        if len(countries) > 1:
            return {}
    target = named_target or short_target
    if not target:
        return {}
    if not re.search(r"잔여\s*지분|완전\s*자회사|자회사\s*완전\s*인수", title + " " + snippet):
        return {}
    return {"buyer": buyer, "target": target, "headline_target": short_target,
            "evidence_clause": candidates.get(target, actor.group(0))}


# Analysts, rating agencies and officials describe a tender; they never run it.
_TENDER_REPORTER_SUFFIX = r"(?:증권|투자증권|리서치|연구원|연구소|신용평가|평가|애널리스트|관계자|전문가)$"


def target_led_tender_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Bind a target-led delisting/tender headline to the parent named in its lead.

    ``한국철강 상폐 수순…공개매수가·매수청구가…`` reports the same current
    offer as ``KISCO홀딩스, 한국철강 공개매수``. Only one parent, named as the
    subject of a current lead clause that makes the headline company its
    wholly owned subsidiary, tenders for it or delists it, can be bound.
    """
    if re.search(r"지난해|작년|과거|철회|실패|무산|매각|공장|[?？]", title):
        return {}
    head = re.split(r"[…⋯]|\.{2,}", title, maxsplit=1)[0]
    lead = re.match(rf"^\s*[‘'\"“]?(?P<target>{COMPANY_CORE})[’'\"”]?\s+(?:(?:자진\s*)?상폐|(?:자진\s*)?상장\s*폐지|공개\s*매수)", head)
    if not lead or not re.search(r"공개\s*매수|매수\s*청구|주식\s*교환|상폐|상장\s*폐지", title):
        return {}
    target = clean_company_candidate(lead["target"])
    if not target:
        return {}
    buyers: dict[str, str] = {}
    for clause in re.split(r"(?<=[다요])\.|[!?…⋯|]|\.{3}", snippet):
        if re.search(r"지난해|작년|과거|당시|앞서|철회|무산|가정|만약", clause):
            continue
        if re.search(r"공개\s*매수\s*주체.{0,24}서류\s*제출", title):
            filing = re.search(
                rf"{re.escape(target)}(?:\(\d+\))?(?:은|는|이|가)\s+공개매수를\s*추진하는\s+"
                rf"(?P<buyer>{COMPANY_CORE}?)(?:\s+유한회사)?가\s+[^.!?|]{{0,65}}?서류를\s*[^.!?|]{{0,25}}?제출했다", clause,
            )
            if filing and (buyer := clean_company_candidate(filing["buyer"])):
                buyers[buyer] = clause.strip()
        # The parent must itself perform the step: make the company its
        # wholly owned subsidiary, run the offer, or pursue the delisting.
        # Shareholders reacting to the delisting are not its acquirer.
        pattern = re.compile(
            rf"(?<![가-힣A-Za-z0-9])(?P<buyer>{COMPANY_CORE}?)(?:은|는|이|가)\s+[^.!?]{{0,60}}?"
            rf"{re.escape(target)}(?:을|를|의)?\s*[^.!?]{{0,30}}?"
            r"(?:완전\s*자회사로?\s*편입(?:하|할|한|했)|공개\s*매수(?:를|에)?\s*(?:진행|실시|마감|개시|추진|나서|나선|나설|나섰|진행\s*중)|"
            r"상장\s*폐지를?\s*(?:추진|신청|결정)|상폐를?\s*(?:추진|결정))"
        )
        # The subject nearest the target performs the step. In "누리증권은
        # KISCO홀딩스가 한국철강을 완전자회사로 편입한다고 밝혔다" the
        # brokerage only reports it.
        match, position = None, 0
        while (found := pattern.search(clause, position)):
            match, position = found, found.start() + 1
        if match:
            buyer = clean_company_candidate(match["buyer"])
            if (buyer and buyer != target and not buyer.endswith("들")
                    and not re.search(_TENDER_REPORTER_SUFFIX, buyer)
                    and buyer not in {"주주", "소액주주", "투자자", "시장", "업계", "회사", "당국", "거래소", "증권가"}):
                buyers[buyer] = clause.strip()
    if len(buyers) != 1:
        return {}
    buyer, clause = next(iter(buyers.items()))
    return {"buyer": buyer, "target": target, "headline_target": target, "evidence_clause": clause}


def funding_operator_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Bind a brand-led raise to its explicitly named current legal operator.

    This is a relation for this financing observation, never a global company
    alias. A brand sale, former operator or separate spin-out remains distinct.
    """
    if not re.search(r"투자\s*유치|투자를?\s*유치", title):
        return {}
    found: dict[tuple[str, str], str] = {}
    for clause in re.split(r"(?<=[다요])\.|[!?…⋯|]|\.{3}", snippet):
        if re.search(r"지난해|작년|과거|당시|이전|직전|앞서|20\d{2}년|옛\s*운영사|전\s*운영사", clause):
            continue
        match = re.search(
            rf"(?:브랜드|서비스|플랫폼)\s+[\"'‘“]*(?P<brand>{COMPANY_CORE})[\"'’”]*"
            r"(?:\([A-Za-z][A-Za-z .-]{1,45}\))?\s*"
            r"(?:(?:을|를)\s*운영하는|운영사(?:인)?)\s+"
            rf"(?P<operator>{COMPANY_CORE}?)(?:은|는|이|가)\s+"
            r"[^.!?…⋯|]{0,95}?투자를?\s*유치", clause,
        )
        if not match:
            continue
        brand, operator = (clean_company_candidate(match[key]) for key in ("brand", "operator"))
        if not brand or not operator or brand == operator:
            continue
        if not any(re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|\W|[은는이가])", title)
                   for name in (brand, operator)):
            continue
        if re.search(r"분사|독립\s*법인|운영사\s*변경", clause):
            continue
        found[(brand, operator)] = clause.strip()
    if len(found) != 1:
        return {}
    (brand, operator), clause = next(iter(found.items()))
    return {"brand": brand, "operator": operator, "evidence_clause": clause}


def acquisition_participation_evidence(title: str, snippet: str = "") -> dict[str, object]:
    """Identify a named investor's minority contribution to another buyer's deal.

    'Joint acquisition' alone proves neither control nor a contribution. Require
    the headline actor's own stake and a current contributor/lead-buyer clause.
    """
    headline_actor = re.match(rf"^\s*(?:\[[^\]]+\]\s*)*(?P<actor>{COMPANY_CORE})\s*[,，]", title)
    if not headline_actor or not re.search(r"인수", title):
        return {}
    investor = clean_company_candidate(headline_actor["actor"])
    aliases = {investor}
    for match in re.finditer(rf"(?P<full>{COMPANY_CORE})\((?P<short>[A-Za-z][A-Za-z0-9&.-]{{1,15}})\)", snippet):
        if investor.casefold() in {match["full"].casefold(), match["short"].casefold()}:
            aliases.update((match["full"], match["short"]))
    if not investor:
        return {}
    actor_pattern = "(?:" + "|".join(re.escape(value) for value in sorted(aliases)) + ")"
    target_pattern = rf"(?P<target>{COMPANY_CORE})(?:\([A-Za-z][A-Za-z .-]{{1,45}}\))?"
    matches = []
    for clause in re.split(r"(?<=[다요])\.|[!?…⋯|]|\.{3}", snippet):
        if re.search(r"지난해|작년|과거|당시|직전|앞서|20\d{2}년", clause):
            continue
        stake = re.search(
            actor_pattern + r"(?:은|는|의)\s+" + target_pattern
            + r"\s+지분(?:율)?(?:은|는|이|가)?\s*(?:약\s*)?(?P<stake>\d+(?:\.\d+)?)\s*%", clause, flags=re.I,
        )
        if stake:
            target = clean_company_candidate(stake["target"])
            if target:
                matches.append((target, float(stake["stake"]), clause.strip()))
    if len({(target, stake) for target, stake, _ in matches}) != 1:
        return {}
    target, stake, stake_clause = matches[0]
    if not 0 < stake < 50:
        return {}
    lead = re.search(
        rf"(?P<buyer>{COMPANY_CORE}?)(?:이|가)\s*(?:주도|추진)하는\s+"
        rf"(?:[^.!?…⋯|]{{0,35}}?\s+)?{re.escape(target)}(?:\([^()]{{1,45}}\))?\s+"
        r"지분\s*(?:전량\s*)?인수\s*거래에\s*(?:공동\s*투자자로\s*)?참여", snippet,
    )
    if not lead:
        return {}
    buyer = clean_company_candidate(lead["buyer"])
    if not buyer or buyer.casefold() in {value.casefold() for value in aliases}:
        return {}
    if re.search(actor_pattern + r"(?:은|는|이|가)\s+[^.!?…⋯|]{0,50}(?:공동\s*지배|경영권\s*확보)", snippet, flags=re.I):
        return {}
    return {"investor": investor, "target": target, "lead_buyer": buyer,
            "stake_percent": stake, "non_control_evidence": True,
            "evidence_clause": lead.group(0), "stake_clause": stake_clause}


def owned_funding_parties(title: str) -> tuple[str, str] | None:
    """Read the owner and the recipient named before a headline raise."""
    owned = re.match(
        r"^\s*(?:\[[^\]]+\]\s*)*(?P<owner>[가-힣A-Za-z0-9&.+㈜-]{2,40}?)"
        rf"(?:(?:이|가)?\s+(?:품은|인수한)|\s+품에\s+안긴)\s+(?P<recipient>{COMPANY_CORE})\s*[,，]"
        r"[^…⋯]{0,30}투자\s*유치", title,
    )
    if not owned or re.search(r"(?:사|기업|업체|회사|스타트업|법인)$", owned["recipient"]):
        return None
    return owned["owner"], owned["recipient"]


def explicit_funding_recipient(title: str, snippet: str = "") -> str:
    """Bind a raise to its recipient, including previously unknown companies.

    Investor names and technology descriptors cannot substitute for an omitted
    recipient. Snippet recovery requires a local, current fundraising clause.
    """
    if name := funding_value_issuer(title):
        return clean_company_candidate(name)
    operator = funding_operator_evidence(title, snippet)
    if operator:
        return operator["operator"]
    # "삼성이 품은 레인보우로보틱스, 500억 투자 유치": the owner introduces
    # the company that raises.
    if owned := owned_funding_parties(title):
        owner, name = owned
        if recipient := clean_company_candidate(name):
            return recipient
        # An ordinary word may double as a brand. Require the lead to
        # repeat the owner, a service descriptor and the brand as subject.
        if re.search(
            rf"(?<!\w){re.escape(owner)}(?:이|가)?\s+(?:인수한|품은)\s+"
            rf"(?:포털|플랫폼|브랜드|앱)(?:\s+서비스)?\s+{re.escape(name)}[은는이가]\s+"
            r"[^.!?…]{0,60}(?:투자금|투자를?\s*유치)", snippet,
        ):
            return name
    # 12/01 "교보증권, 뮤즈엠 IPO 주관계약…시리즈B 리드 투자자로도 참여": the
    # lead is the investor; the round belongs to the company it invested in.
    investor_lead = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<investor>{COMPANY_CORE})\s*[,，]\s*(?P<recipient>{COMPANY_CORE})\s+"
        r"[^…⋯]{0,30}(?:[…⋯]|\.{2,})?[^…⋯]{0,25}(?:리드\s*)?투자자로(?:도)?\s*참여", title,
    )
    if investor_lead:
        recipient = clean_company_candidate(investor_lead["recipient"])
        if recipient and recipient != clean_company_candidate(investor_lead["investor"]):
            return recipient
    # A quoted statement belongs to its speaker, not to the investor inside
    # the quote: A "B 투자 유치 예정". Bind both names within this clause;
    # do not choose the only familiar investor from extracted metadata.
    quoted_raise = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<recipient>{COMPANY_CORE})\s*[,，]?\s*"
        rf"[\"‘“](?P<investor>{COMPANY_CORE}?)(?:로부터|으로부터|의)?\s+"
        r"(?:투자\s*유치|투자를?\s*받)", title,
    )
    if quoted_raise:
        recipient = clean_company_candidate(quoted_raise['recipient'])
        investor = clean_company_candidate(quoted_raise['investor'])
        if recipient and investor and recipient != investor:
            return recipient
    # Receipt headlines may not expose an explicit round. Current source
    # prose can bind the recipient through A가 B로부터 투자를 받는다, but
    # only when A is also in the headline and this is not a historical raise.
    recipients: set[str] = set()
    for sentence in re.split(r"(?<=[다요])\.|[!?…]", snippet):
        if re.search(r"지난해|작년|과거|당시|이전|직전|앞서|20\d{2}년", sentence):
            continue
        for match in re.finditer(
            rf"(?<![가-힣A-Za-z0-9])(?P<recipient>{COMPANY_CORE}?)(?:은|는|이|가)\s+"
            rf"(?P<investor>{COMPANY_CORE}?)(?:으로부터|로부터)\s+"
            r"(?:[^.!?…]{0,25}?\s+)?투자를?\s*받", sentence,
        ):
            name = clean_company_candidate(match['recipient'])
            if name and re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|\W|[은는이가])", title):
                recipients.add(name)
    if len(recipients) == 1:
        return next(iter(recipients))
    # A named recipient followed by a source-marked investor is unambiguous
    # headline evidence. Resolve it before snippets, whose sentence grammar
    # can mistake a name's final 이/가 for a particle (e.g. an AI brand).
    recipient_title = re.sub(
        rf"^\s*[\"'‘“][^\"'’”]{{1,80}}[\"'’”]\s+(?={COMPANY_CORE}\s*[,，])",
        "", title,
    )
    multiword = re.search(
        rf"(?P<name>{COMPANY_CORE}\s+{MULTIWORD_ENTITY_SUFFIX})\s*[,，]\s*"
        r"(?:시리즈\s*[a-f]|프리\s*시리즈\s*[a-f]|시드|\d[\d,.억만천백 ]*원?\s*투자)",
        recipient_title, flags=re.IGNORECASE,
    )
    if multiword:
        return clean_company_candidate(multiword["name"])
    # A descriptive clause may separate a named recipient from its round.
    # Require the same recipient in the current raise sentence so an investor
    # headline such as 'A, B의 투자 유치 주도' cannot acquire B's round.
    leading = re.match(rf"^\s*(?:\[[^\]]+\]\s*)*(?P<name>{COMPANY_CORE})\s*[,，]", recipient_title)
    if leading and re.search(r"투자\s*유치", recipient_title) and not re.search(r"(?:유치|투자)\s*(?:주도|지원|돕)", recipient_title):
        name = clean_company_candidate(leading["name"])
        if name and re.search(
            rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:\([^()]{{1,60}}\))?(?:은|는|이|가)\s+"
            r"[^.!?…⋯]{0,130}?(?:투자를?\s*유치|투자\s*유치)", snippet,
        ):
            return name
    # The prefix belongs to the round, never to the issuer. A comma-led
    # recipient is stronger than a later loose 'name 시리즈B' match.
    pre_series = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<name>{COMPANY_CORE})\s*[,，]\s*"
        r"(?:\d[\d,.]*\s*(?:억|만)?\s*원?\s*)?"
        r"(?:프리\s*시리즈|pre[- ]*series)\s*[a-f]\s*투자\s*유치",
        recipient_title, flags=re.IGNORECASE,
    )
    if pre_series:
        name = clean_company_candidate(pre_series["name"])
        if name:
            return name
    recipient_led = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*[\"'‘“]*(?P<name>{COMPANY_CORE})[\"'’”]*\s*[,，]\s*"
        rf"{COMPANY_NAME}(?:\s+등)?(?:으로부터|로부터|에서|서)\s+"
        r"[^.!?…⋯,，]{0,65}?투자\s*유치", recipient_title, flags=re.IGNORECASE,
    )
    if recipient_led and not re.match(
        r"\s*(?:를\s*)?(?:주도|지원|돕)", recipient_title[recipient_led.end():],
    ):
        name = clean_company_candidate(recipient_led.group("name"))
        if name:
            return name

    patterns = (
        # A quoted amount/raise comes before the actual recipient in some
        # headlines. Keep that explicit headline subject ahead of an
        # abbreviated legal name encountered later in a search snippet.
        rf"^[\"'‘“]\s*\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*투자\s*유치[\"'’”]\s*"
        rf"(?P<name>{COMPANY_CORE})\s*[,，]",
        rf"(?P<name>{COMPANY_CORE})\s+[\"'‘“]?"
        r"(?:시드|시리즈\s*[a-f]|프리\s*[a-f])\s*투자[\"'’”]?\s*유치",
        rf"(?P<name>{COMPANY_CORE})[\"'’”]*\s*[,，]\s*"
        r"(?:\d[\d,.억만천백 ]*(?:원|달러|유로|파운드)?\s*)?"
        r"(?:규모\s*)?(?:시리즈\s*[a-f]|series\s*[a-f]|프리\s*ipo|pre[- ]*ipo|프리\s*[a-f]|시드)",
        rf"(?:스타트업|개발사|기업)\s+[\"'‘“]*(?P<name>{COMPANY_CORE})"
        r"(?:\([A-Za-z][A-Za-z .-]{1,45}\))?[\"'’”]*(?:의|가|는|이|은)\s*"
        r"[^.!?…]{0,80}?(?:투자\s*유치|투자를?\s*유치)",
    )
    for text in (title, snippet):
        recipients: set[str] = set()
        for sentence in re.split(r"(?<=[다요])\.|[!?…]|\.{3}", text):
            if re.search(r"지난해|작년|과거|당시|이전|직전|앞서|20\d{2}년", sentence):
                continue
            for pattern in patterns:
                for match in re.finditer(pattern, sentence, flags=re.IGNORECASE):
                    name = clean_company_candidate(match.group("name"))
                    investor_action = re.match(r"\s*(?:투자(?:에|를)?\s*)?(?:참여|주도)", sentence[match.end():])
                    if name and not investor_action and not re.search(r"(?:유치|투자)\s*주도", sentence[:match.start()]):
                        recipients.add(name)
        if recipients:
            return next(iter(recipients)) if len(recipients) == 1 else ""
    return ""


def headline_has_generic_acquisition_target(title: str) -> bool:
    return bool(re.search(r"(?:[가-힣]+업체|[가-힣]+판매사|딜러|(?:英|美|日|英國|영국\s*|미국\s*)?보험사)\s+(?:공동\s*)?인수", title))


def advised_current_sale_subject(title: str, snippet: str = "") -> str:
    """Bind a described issuer to its own current adviser-led sale process."""
    if "매각" not in title or re.search(r"자회사|계열사|사업부|점포|공장|부동산|자산", title):
        return ""
    targets = set()
    # Canonical-URL coalescing joins independently retained query excerpts
    # with this separator. Use only each excerpt's lead, never later history.
    for excerpt in snippet.split(" | "):
        lead = re.split(r"…|⋯|\.{3}|(?<=[다요])\.", excerpt, maxsplit=1)[0]
        coordinated_sale = re.match(
            rf"\s*(?P<target>{COMPANY_CORE}?)(?:와|과)\s+매각\s*주관사(?:인)?\s+{COMPANY_CORE}", lead,
        )
        if (coordinated_sale
                and not re.search(r"지난해|작년|과거|당시|이전\s*매각", lead)
                and re.search(r"인수\s*의향서|인수\s*후보|예비\s*입찰|본입찰", lead)
                and re.search(r"접수|협의|추진|진행|수정", lead)):
            target = clean_company_candidate(coordinated_sale["target"])
            if target and re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(target)}\s*(?:…|⋯|\.{{2,}})", title,
            ):
                # The issuer and its sale adviser jointly describe this
                # process; an adjacent risk word is not the sale target.
                targets.add(target)
    return next(iter(targets)) if len(targets) == 1 else ""


def evidence_transaction_target(title: str, snippet: str = "") -> str:
    """Resolve named targets from a direct headline or its lead deal clause.

    A generic target in a headline can be filled from a current lead clause;
    later portfolio/history text and multiple named targets remain ambiguous.
    """
    if subject := executive_background_sale_target(title):
        return subject
    if subject := advised_current_sale_subject(title, snippet):
        return subject
    multiword = re.search(
        rf"(?P<name>{COMPANY_CORE}\s+{MULTIWORD_ENTITY_SUFFIX})\s+(?:지분\s+)?(?:인수|매각)",
        title, flags=re.IGNORECASE,
    )
    if multiword:
        return clean_company_candidate(multiword["name"])
    named = re.search(
        r"(?:판매사|기업|업체|스타트업)\s+"
        r"(?P<name>[A-Z][A-Za-z0-9&.-]+(?:\s+[A-Z][A-Za-z0-9&.-]+){1,3})\s+인수", title,
    )
    if named:
        return clean_company_candidate(named.group("name"))
    # Descriptive prose between the traded issuer and the share-sale action
    # must not make the intervening verb the issuer ("키옥시아 주가 오르자").
    shares = re.search(
        rf"(?P<name>{COMPANY_CORE})\s+주가\s+[^,，…]{{0,18}}\s+지분\s*(?:일부\s*)?매각", title,
    )
    if shares:
        return clean_company_candidate(shares.group("name"))
    acquired = re.search(rf"(?P<name>{COMPANY_CORE})\s+품었", title)
    if acquired and re.search(r"경영권\s*인수|지분\s*\d", title):
        return clean_company_candidate(acquired.group("name"))
    if re.search(r"비핵심\s*(?:자산|사업).*?(?:매각|정리)|광고\s*사업\s*손떼", title):
        first = re.split(r"…|⋯|\.{3}|(?<=[다요])\.", snippet, maxsplit=1)[0]
        current_unit = re.search(
            rf"(?P<seller>{COMPANY_CORE}?)(?:그룹)?(?:이|가)\s+"
            rf"[^.!?]{{0,20}}(?:자회사|계열사인?)\s+(?P<target>{COMPANY_CORE})\s+"
            r"매각(?:에\s*나서|\s*작업에\s*돌입)", first,
        )
        if current_unit and not re.search(r"지난해|과거|당시|앞서", first):
            seller = current_unit.group("seller")
            if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(seller)}(?=\W|$)", title):
                return clean_company_candidate(current_unit.group("target"))
    if not headline_has_generic_acquisition_target(title):
        return ""
    lead = re.split(r"…|⋯|\.{3}|(?<=[다요])\.", snippet, maxsplit=1)[0]
    if re.search(r"지난해|작년|과거|당시|이전|직전|앞서|20\d{2}년", lead):
        return ""
    related_party = re.search(
        r"(?P<name>[가-힣]{2,15}(?:\s+[가-힣]{2,15})?)의\s+이사와\s+매도인\s+법인\s+주주", lead,
    )
    if related_party:
        return clean_company_candidate(related_party.group("name").replace(" ", ""))
    targets = {
        name for match in re.finditer(
            rf"[\"'‘“]?(?P<name>{COMPANY_CORE})[\"'’”]?\s+"
            r"(?:공개매수|인수(?:를|\s)|지분\s*인수)", lead,
        ) if (name := clean_company_candidate(match.group("name")))
    }
    return next(iter(targets)) if len(targets) == 1 else ""


def headline_equity_parties(title: str) -> tuple[str, str] | None:
    """Extract an investor and recipient without treating descriptors as names."""
    match = re.search(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<investor>{COMPANY_CORE})\s*[,，]\s*"
        rf"(?:(?:스타트업|기업|로봇기업)\s+)?[\"'‘’“”]*(?P<target>{COMPANY_CORE}?)[\"'‘’“”]*"
        r"(?:에게|에)?\s+(?:\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*)?"
        r"(?:전략적\s+)?지분\s*투자",
        title,
        flags=re.IGNORECASE,
    )
    if not match:
        # Industry and business-type labels can separate the investor from
        # a named minority-stake target; those labels are not counterparties.
        match = re.match(
            rf"^\s*(?:\[[^\]]+\]\s*)*(?P<investor>{COMPANY_CORE})\s*[,，]\s*"
            r"(?:[가-힣A-Za-z]+\s+){0,2}(?:장비사|장비업체|제조사|제조업체)\s+"
            rf"[\"'‘’“”]*(?P<target>{COMPANY_CORE})[\"'‘’“”]*\s+"
            r"소수\s*지분(?:을)?\s*인수(?=\s|[…⋯,.]|$)",
            title, flags=re.IGNORECASE,
        )
    if not match:
        return None
    investor = clean_company_candidate(match.group("investor"))
    target = clean_company_candidate(match.group("target"))
    if not investor or not target or target in {"스타트업", "스타트업에", "기업", "기업에"} or investor == target:
        return None
    return investor, target


def headline_control_sale_parties(title: str) -> tuple[str, str] | None:
    """Bind a target-led control sale to its named buyer and traded company.

    In ``Target 최대주주, Buyer에 경영권 매각`` the unnamed shareholder
    sells the target's control; the buyer does not become the sale subject.
    Require that explicit control-sale grammar instead of inferring roles
    from company order or arbitrary shared words.
    """
    normalized = LEADING_BRACKET_RE.sub("", clean_html_text(title))
    match = re.match(
        rf"^[\"'‘“]*(?P<target>{COMPANY_NAME})[\"'’”]*"
        r"(?:\s+(?:최대주주|지배주주|대주주))?\s*[,，]\s*"
        r"(?:(?:美|英|日|中|獨|佛|加|豪|印)\s*)?"
        r"(?:(?:미국|영국|일본|중국|국내|해외)\s+)?"
        r"(?:(?:금융사|투자사|사모펀드|기업)\s+)?"
        rf"[\"'‘“]*(?P<buyer>{COMPANY_NAME})[\"'’”]*(?:에게|에|와|과)\s+"
        r"경영권(?:을)?\s*매각", normalized, flags=re.IGNORECASE,
    )
    if not match:
        # A numbered company series may put its subject after the headline:
        # "Buyer에 경영권 매각… I Target①". The buyer's 에 particle and
        # the bounded, numbered target suffix supply both roles explicitly.
        match = re.match(
            rf"^[\"'‘“]*(?P<buyer>{COMPANY_NAME})[\"'’”]*(?:에게|에)\s+"
            r"경영권(?:을)?\s*매각(?!\s*(?:관련\s*)?(?:자문|주관|지원))"
            r"[^|\n]{0,100}?\s+[I|｜]\s+"
            rf"(?P<target>{COMPANY_CORE})\s*(?:[①-⑳]|\(\d{{1,2}}\))\s*$",
            normalized, flags=re.IGNORECASE,
        )
    if not match or re.match(r"\s*(?:관련\s*)?(?:자문|주관|지원)", normalized[match.end():]):
        return None
    buyer = clean_company_candidate(match.group("buyer"))
    target = clean_company_candidate(match.group("target"))
    if not buyer or not target or buyer == target:
        return None
    return buyer, target


def headline_share_disposal_target(title: str) -> str:
    """Bind the traded issuer before share quantities or a stake-sale phrase."""
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE})\s+"
        r"(?:(?:주식\s*)?\d[\d,.만천백]*주\s*(?:추가\s*)?(?:장내\s*)?매도|"
        r"(?:주식|지분)\s*(?:전량\s*)?(?:장내\s*)?(?:매도|매각|처분))",
        title,
    )
    if not match:
        return ""
    # Ellipses separate clauses. In "대표 사임... 지분 매각 때문?" the
    # token before the stake clause is an action, not the traded issuer.
    if re.search(r"\.{2,}", match.group("target")):
        return ""
    # 12/02 "유진투자증권, 다올투자증권 인수 결정…우리금융 주식 처분 여부
    # 주목": a lead clause that already decides an acquisition owns the
    # headline; a later clause about funding it is commentary on that deal.
    lead_end = re.search(r"…|⋯|\.{2,}", title)
    if lead_end and match.start() > lead_end.start() and re.search(
        r"(?:인수|매각|합병|양수|양도)\s*(?:계약|결정|완료|확정|체결|추진|협상)?", title[:lead_end.start()],
    ) and re.search(r"여부|주목|관심|가능성|전망|변수|\?", title[match.end():]):
        return ""
    personnel_subject = headline_personnel_change_subject(title)
    if personnel_subject:
        return ""
    target = clean_company_candidate(match.group("target"))
    contextual = clean_company_candidates(_from_title(title), limit=20)
    if target and target[-1:] in {"이", "가", "의"} and target[:-1] in contextual:
        return target[:-1]
    return target


def headline_personnel_change_subject(title: str) -> str:
    """Resolve the issuer of an executive change, without treating people as issuers.

    This identifies the current headline event only. A quote by an executive
    announcing a purchase is not a personnel change, and an explicit takeover
    followed by a leadership plan remains a transaction.
    """
    title = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    change = re.search(r"사임|사퇴|퇴임|해임|대표\s*교체|사명\s*변경", title)
    if not change:
        return ""
    # A signed/control transaction in the leading clause takes precedence.
    lead = re.split(r"…|⋯|\.{3}", title, maxsplit=1)[0]
    if re.search(r"(?:인수|매각|양수도|합병)\s*(?:계약|완료|종결|결정|체결)", lead):
        return ""
    # "person 사임·person 지분 매각…Issuer, 사명 변경"
    renamed = re.search(
        rf"(?:^|…|⋯|\.{{3}})\s*(?P<company>{COMPANY_CORE})\s*[,，]\s*"
        r"[^.!?]{0,40}사명\s*변경", title,
    )
    if renamed:
        return clean_company_candidate(renamed.group("company"))
    executive = re.match(
        rf"^(?P<first>{COMPANY_CORE})\s+(?P<second>{COMPANY_CORE})\s+"
        r"(?:공동\s*)?(?:대표이사|대표|회장|부회장|사장)\s*"
        r"(?:돌연\s*|갑작스레\s*|이달\s*말\s*)?(?:사임|사퇴|퇴임|해임)",
        title,
    )
    if not executive:
        return ""
    first, second = executive.group("first"), executive.group("second")
    # Korean personal names require a name-position clue. Never remove a
    # three-character company globally (카카오, 네이버, etc.).
    first_person = bool(re.fullmatch(r"[가-힣]{2,3}", first))
    second_person = bool(re.fullmatch(r"[가-힣]{2,3}", second))
    if second_person and (len(first) >= 4 or not first_person):
        return clean_company_candidate(first)
    if first_person and (len(second) >= 4 or not second_person):
        return clean_company_candidate(second)
    return ""


@lru_cache(maxsize=8192)
def _headline_process_target(clause: str) -> str:
    """Bind the target of a process clause before comparing whole headlines."""
    clause = LEADING_BRACKET_RE.sub("", clause).strip()
    clause = re.sub(r'^[“"‘\'](?:공개경쟁입찰|공개매각)[”"’\']\s*', '', clause)
    multiword = re.search(
        rf"(?P<name>{COMPANY_CORE}\s+{MULTIWORD_ENTITY_SUFFIX})\s+(?:지분\s+)?(?:인수|매각)",
        clause, flags=re.IGNORECASE,
    )
    if multiword:
        return clean_company_candidate(multiword["name"])
    issuer_contract = re.match(
        rf"^(?P<target>{COMPANY_CORE})\s*[,，]\s*[^.!?…⋯]{{2,65}}"
        r"(?:와|과)\s+(?:조건부\s*)?신주\s*인수\s*계약\s*체결", clause,
    )
    if issuer_contract:
        return clean_company_candidate(issuer_contract["target"])
    milestone = r"(?:우선협상(?:대상자?|자)?|우협(?:대상자)?|예비입찰|본입찰)"
    patterns = (
        # Relative dates and discourse words describe the process. They do
        # not replace the named subject with a word next to '매각'.
        rf"^(?P<target>{COMPANY_CORE})\s*[,，]?\s*"
        r"(?:(?:결국|오늘(?:부터)?|이날|본격(?:적으로)?|내년\s*\d{1,2}월|올해\s*\d{1,2}월|\d{1,2}월|중)\s*)*"
        r"새\s*주인\s*찾(?:는다|기|아)",
        rf"^(?P<target>{COMPANY_CORE})\s+새\s*주인\s*누가\s*될까",
        rf"^(?P<target>{COMPANY_CORE})\s*[,，]?\s*"
        r"(?:신규|외부)\s*자본\s*유치(?:로|를\s*통해)\s*경영권\s*매각",
        rf"^(?P<target>{COMPANY_CORE})\s*[,，]?\s*"
        r"(?:오늘(?:\(\d+일\))?|이날|\d{1,2}일)\s*(?:부터\s*)?매각\s*공고",
        rf"^(?P<target>{COMPANY_CORE})\s*[,，]?\s*(?:본격\s+)?"
        r"(?:매각\s*절차|공개\s*매각\s*공고|공개경쟁입찰(?:로|을\s*통해)\s*매각)",
        rf"^(?P<target>{COMPANY_CORE})\s*[,，]\s*"
        r"(?:[가-힣]{2,15}(?:업체|기업|회사|사))(?:에게|에)\s*(?:경영권\s*|지분\s*)?매각",
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)(?:도)?\s+매물로(?=\s|…|⋯|\.|$)",
        # Buyer-first reports still identify Target as the acquired issuer.
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)\s+인수\s+{milestone}",
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)\s+인수\s+(?:협상|교섭)",
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)\s+인수\s+(?:공식화|추진)",
        rf"[,，]\s*(?P<target>{COMPANY_CORE}?)(?:은|는)?\s+{milestone}",
        rf"^(?P<target>{COMPANY_CORE}?)(?:은|는)?\s+(?:인수\s+)?{milestone}",
        # Target는 Buyer 우선협상 속도: the intervening name is the bidder.
        rf"^(?P<target>{COMPANY_CORE}?)(?:은|는)\s+{COMPANY_CORE}\s+{milestone}",
        rf"^(?P<target>{COMPANY_CORE}?)(?:은|는)?\s+새\s*주인\s*(?:후보|윤곽)",
        rf"^(?P<target>{COMPANY_CORE}?)(?:은|는)?\s+인수전\s+[‘'\"]",
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)(?:은|는)?\s+"
        r"매각(?:은|는)?\s*(?:공고|본입찰|추진|속도|재개|재추진|내달|다음\s*달|\d+월|연기)",
    )
    for pattern in patterns:
        match = re.search(pattern, clause, flags=re.I)
        if match:
            if re.match(r"\s*(?:팀|컨소시엄|컨소|연합)", clause[match.end():]):
                # 'Buyer 우협 팀에 참여' describes the bidder's team; Buyer
                # is not the acquired issuer despite the nearby milestone.
                continue
            name = clean_company_candidate(match["target"])
            if re.fullmatch(r"(?:토지|건물|부동산|부지|공장|점포|지점|사업부|사업부문)", name):
                # A bare asset category cannot replace an owner/location-
                # qualified asset identity (e.g. 부산 건물 vs 서울 건물).
                continue
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9&.+-]*", name) and re.search(
                r"[A-Za-z][A-Za-z0-9&.+-]*\s+$", clause[:match.start("target")],
            ):
                # COMPANY_CORE is one token. Do not let its last token
                # override an evidenced multiword company such as Direct
                # Bullion; otherwise leave recovery to the existing parser.
                complete_name = evidence_transaction_target(clause)
                if complete_name:
                    return complete_name
                continue
            if name and name not in {"인수", "매각", "컨소시엄", "주관사"}:
                return name
    return ""


@lru_cache(maxsize=8192)
def executive_current_deal(title: str) -> str:
    """Keep the new action following the incoming executive's previous deal."""
    match = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<name>{COMPANY_CORE})\s*[,，]\s*[^,，…]{{1,50}}?"
        r"(?:매각|인수|합병)(?:을|를)?\s*(?:이끈|주도한|성사시킨)\s*"
        r"(?:CEO|대표|최고경영자|주역)[^…⋯,，]{0,24}(?:…|⋯|\.{2,})\s*"
        r"(?P<action>.+)$", title, re.I,
    )
    if not match or not re.search(r"매각|인수|합병|공개매수", match["action"]):
        return ""
    name = clean_company_candidate(match["name"])
    if not name:
        return ""
    action = match["action"]
    if re.match(r"(?:분리\s*|경영권\s*)?매각", action):
        return f"{name} {action}"
    return f"{name}, {action}"


def executive_background_sale_target(title: str) -> str:
    match = re.match(rf"({COMPANY_CORE})\s+(?:분리\s*|경영권\s*)?매각", executive_current_deal(title))
    return match[1] if match else ""


@lru_cache(maxsize=8192)
def headline_primary_transaction_clause(title: str) -> str:
    """Scope mixed headlines to the live transaction while preserving the source title."""
    if current := executive_current_deal(title):
        return current
    clauses = re.split(r"\s*(?:…|⋯|\.{2,}|·{2,})\s*", title, maxsplit=1)
    if len(clauses) != 2:
        return title
    first, second = clauses
    # A bidder leaving one deal may deploy capital to another company.
    other_investment = re.match(
        rf"(?P<other>{COMPANY_CORE})\s+[0-9][\d,.]*\s*(?:조|억)\s*원?\s*(?:투자|출자)", second,
    )
    if other_investment and other_investment["other"] not in first and is_bidder_withdrawal(first):
        return first.strip()
    if (re.search(r"(?:매각|인수|협상).{0,18}(?:무산|불발|결렬)", first)
        and re.search(r"(?:인수로|인수에)\s*(?:선회|눈\s*돌)", second)):
        return first.strip()
    left, right = _headline_process_target(first), _headline_process_target(second)
    if left and right and left != right:
        return first.strip()
    return title


def primary_transaction_evidence_snippet(title: str, snippet: str) -> str:
    """Keep named secondary headline events out of the first deal's facts."""
    primary = headline_primary_transaction_clause(title)
    if primary == title or executive_current_deal(title):
        return snippet
    secondary_clause = title[len(primary):].lstrip(" …⋯.")
    secondary = _headline_process_target(secondary_clause)
    if not secondary:
        # Without a name to separate the second bid from the first,
        # the snippet cannot supply transaction facts for the leading bid.
        if re.search(r"(?:인수로|인수에)\s*(?:선회|눈\s*돌)|(?:조|억)\s*원?\s*(?:투자|출자)", secondary_clause):
            return ""
        return snippet
    # Strip an additive particle only when the body confirms the bare name.
    if secondary.endswith("도") and re.search(re.escape(secondary[:-1]) + r"(?:은|는|이|가)\s", snippet):
        secondary = secondary[:-1]
    clauses = re.split(r"(?<=[다요])\.|[!?…⋯|]|\.{3}", snippet)
    return ". ".join(clause.strip() for clause in clauses if clause.strip() and not re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(secondary)}(?=$|\W|[은는이가도의를])", clause,
    ))


def issuer_led_consortium_evidence(title: str, snippet: str = "") -> dict[str, object]:
    """Require the entire named buyer roster in an issuer-led contract."""
    match = re.match(
        rf"^\s*(?P<target>{COMPANY_CORE})\s*[,，]\s*"
        rf"(?P<buyers>{COMPANY_CORE}(?:\s*[·ㆍ]\s*{COMPANY_CORE})+)\s*"
        r"컨소(?:시엄)?(?:와|과|\s+품에)(?=\s|…|⋯|\.{2,}|$)", title,
    )
    if not match or not re.search(r"(?:신주\s*)?인수\s*계약\s*체결", title):
        return {}
    target = headline_primary_transaction_target(title, snippet) or clean_company_candidate(match["target"])
    buyers = [clean_company_candidate(value) for value in re.split(r"\s*[·ㆍ]\s*", match["buyers"])]
    if not target or len(set(buyers)) < 2 or not all(buyers) or target in buyers:
        return {}
    return {"target": target, "buyers": sorted(set(buyers)), "evidence_clause": match.group(0)}


@lru_cache(maxsize=8192)
@lru_cache(maxsize=8192)
def failed_sale_headline_target(title: str) -> str:
    """Named repeat-sale subjects, not the bidder or a neighbouring verb."""
    for pattern in (
        rf"^(?:일곱|\d+)\s*번째\s*매각\s*(?:시도)?도?\s*(?:무산|불발)\s*[…⋯.]+\s*(?P<name>{COMPANY_CORE})\s*[,，]",
        rf"^(?:일곱|\d+)\s*번째\s*매각도?\s*(?:무산|불발)된\s+(?P<name>{COMPANY_CORE})\s*[…⋯.]",
        rf"^(?P<name>{COMPANY_CORE})[,\s]+(?:일곱|\d+)\s*번째\s*매각.{{0,12}}(?:무산|불발|결렬)",
        rf"매각\s*\d+수생[’'\s]+(?P<name>{COMPANY_CORE})[,\s]+(?:다시\s*)?매물로",
        rf"매각\s*불발.{{0,45}}\[표류하는\s+(?P<name>{COMPANY_CORE})(?=\]|\.|…|$)",
        rf"새\s*주인\s*못\s*찾은\s+(?P<name>{COMPANY_CORE})\s*(?:…|⋯|\.{{2,}}).{{0,20}}인수\s*불발",
        rf"^매각\s*(?:무산|불발)된\s+(?P<name>{COMPANY_CORE})\s*(?:…|⋯|\.{{2,}})",
    ):
        if match := re.search(pattern, title, re.I):
            return clean_company_candidate(match["name"])
    return ""


def ownership_headline_roles(title: str) -> dict[str, list[str]]:
    """Identify the company whose control changes, even when the headline omits the buyer."""
    head = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", title.strip())
    name = r"[가-힣A-Za-z0-9&.]{2,32}"
    resale = re.match(
        rf"({name})\s*[,，]\s*['‘“]?({name})['’”]?\s+완전\s*자회사\s*편입"
        r"\s*(?:이?후|\d+\s*(?:년|개월)\s*만에)\s*재?매각\s*(?:추진|검토|착수)", head,
    )
    if resale:
        # A group name in the lead need not be the legal seller.
        return {"target": [resale[2]]}
    change = re.match(
        rf"({name})\s*[,，]?\s+최대주주\s*(?:교체|변경)[…⋯.,\s]+[\d,만억]+\s*주\s*(?:인수|양수)\s*완료", head,
    )
    if change:
        return {"target": [change[1]]}
    stake = re.search(rf"['‘“]({name})['’”]\s*지분\s*\d+(?:\.\d+)?\s*%\s*(?:까지|로)?\s*(?:확대|늘려)", head)
    if stake and not re.search(r"인수|매각|양도|합병|공개매수|[…⋯]", head[:stake.start()]):
        return {"target": [stake[1]]}
    denial = re.match(
        rf"({name})\s*[,，]\s*['‘“]?(?:\d+년\s+)?{name}\s*사업\s*매각설['’”]?\s*(?:정면\s*)?(?:부인|일축)", head,
    )
    if denial:
        # The location of a business division is independent of its parent's headquarters.
        return {"seller": [denial[1]]}
    return {}


def headline_primary_transaction_target(title: str, snippet: str = "") -> str:
    """Resolve a process target, including a company framed through its owners.

    A person named before '인수' is not the acquired company. A snippet can
    complete that headline only when its explicit sale target is also named
    in the headline; another portfolio company cannot supply the target.
    """
    if target := executive_background_sale_target(title):
        return target
    if targets := ownership_headline_roles(title).get("target"):
        return targets[0]
    if target := failed_sale_headline_target(title):
        return target
    portfolio_pair = portfolio_prefixed_acquisition_parties(title)
    if portfolio_pair:
        return portfolio_pair[1]
    tender_pair = target_led_tender_parties(title, snippet)
    if tender_pair:
        return tender_pair[1]
    personal_pair = personal_stake_transaction_parties(title, snippet)
    if personal_pair:
        return personal_pair[1]
    response_target = issuer_tender_response_target(title, snippet)
    if response_target:
        return response_target
    target_first = re.match(rf'^(?P<target>{COMPANY_CORE})\s+눈독들이는\s+', title)
    if target_first and re.search(
        rf'(?:…|\.{{2,}})\s*{re.escape(target_first["target"])}\s+(?:공개\s*)?매각\s*공고', title,
    ):
        return clean_company_candidate(target_first['target'])
    proposal = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<target>{COMPANY_CORE})\s+인수하겠다(?:는데|던)", title,
    )
    if proposal:
        return clean_company_candidate(proposal["target"])
    dispute_target = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<target>{COMPANY_CORE})\s*[,，]\s*"
        r"경영권\s*분쟁\s*(?:번지나|우려|촉발)(?=\s*(?:…|⋯|\.{2,}|[?？]|$))",
        title,
    )
    if dispute_target and re.search(r"공개\s*매수\s*예고", title):
        # 'A, 경영권 분쟁 번지나…B 공개매수 예고' names A as the
        # disputed target. A buyer discussing another company's dispute does
        # not match the immediate post-comma ownership-dispute clause.
        return clean_company_candidate(dispute_target["target"])
    tender_target_patterns = (
        # A quoted leading issuer can be followed by the acting bidder:
        # "'Target', Bidder가 공개매수". Leave that syntax to the existing
        # quote/particle parser instead of promoting Bidder가 to a target.
        rf"[,，]\s*(?P<target>{COMPANY_CORE})\s+(?:지분\s*(?:(?:최대|최소)\s*)?\d+(?:[~∼-]\d+)?%?\s*)?공개\s*매수",
        rf"^\s*(?:금감원|금융감독원|당국)\s*[,，]?\s*['\"‘“]?(?P<target>{COMPANY_CORE})\s+공개\s*매수",
        rf"^\s*신고서(?:도)?\s*없이\s+(?P<target>{COMPANY_CORE})\s+공개\s*매수",
        rf"^[\"“‘'][^\"”’']{{1,50}}인수한다더니[\"”’']\s*(?:…|⋯|\.{{2,}})\s*(?P<target>{COMPANY_CORE})\s*[,，]",
    )
    for pattern in tender_target_patterns:
        if match := re.search(pattern, title):
            if pattern == tender_target_patterns[0]:
                if title[:match.start()].rstrip().endswith(("'", '"', "’", "”")):
                    continue
                if re.match(r"\s*(?:소식|발표)(?:에|로|으로)(?=\s|[,.…])", title[match.end():]):
                    # 'Target, Bidder 공개매수 소식에 상한가' is a market
                    # reaction. Its post-comma name is not a target hint.
                    continue
            if candidate := clean_company_candidate(match["target"]):
                return candidate
    scoped = headline_primary_transaction_clause(title)
    # When the first clause is a signed/completed deal, a second process
    # clause cannot supply its target merely because the parser knows it.
    first = re.split(r"…|⋯|\.{2,}|·{2,}", scoped, maxsplit=1)[0]
    target = _headline_process_target(first)
    if not target:
        additive = re.search(
            rf"(?P<target>{COMPANY_CORE}?)(?:까지|마저|도)\s+(?:(?:지분|경영권)\s*)?매각", first,
        )
        if additive:
            candidate = clean_company_candidate(additive["target"])
            if candidate and re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(candidate)}(?:의)?\s+(?:경영권|지분|매각)", snippet,
            ):
                target = candidate
    if target:
        # A newsroom abbreviation is recoverable only from the same current
        # target clause. Do not register short words such as '중앙' globally.
        if len(target) >= 2 and re.match(rf"^{re.escape(target)}\s*[,，]", first):
            expanded = re.search(
                rf"(?<![가-힣A-Za-z0-9])(?P<full>{re.escape(target)}[가-힣A-Za-z0-9]{{2,20}})\s+"
                r"(?:인수합병|경영권\s*(?:인수|매각)|인수|매각)", snippet,
            )
            if expanded and (name := clean_company_candidate(expanded["full"])):
                return name
        for particle in ("까지", "마저", "도"):
            base = target.removesuffix(particle)
            if base != target and len(base) >= 2 and re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(base)}(?=$|\W|[은는이가의를])", snippet,
            ):
                return base
        return target
    if not re.search(r"인수|매각", scoped) or not re.search(
        r"손자|손녀|외손|창업주|회장|사장|대표|세운", scoped,
    ):
        return ""
    targets = {
        name for match in re.finditer(
            rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)\s+"
            r"(?:매각\s+주관사|인수\s+우선협상|매각\s+본입찰)", snippet,
        )
        if (name := clean_company_candidate(match["target"]))
        and re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|[^가-힣A-Za-z0-9]|[은는이가의를])", scoped)
    }
    return next(iter(targets)) if len(targets) == 1 else ""


def governance_succession_evidence(
    title: str, snippet: str = "", *, company_hint: str = "",
) -> dict[str, str]:
    # Every caller gets its own flat evidence record. Only text parsing is
    # cached; per-article reconciliation must never modify another article.
    return dict(_governance_succession_evidence(title, snippet, company_hint))


def shareholder_engagement_evidence(title: str, snippet: str = "") -> dict:
    """Bind a current shareholder demand to its addressee and sender.

    An acquisition discussed in the demand is not the company receiving the
    letter. Parallel, independently authored letters retain all senders and
    cannot furnish a single campaign identity.
    """
    evidence = _shareholder_engagement_evidence(title, snippet)
    return {**evidence, "actors": list(evidence["actors"])} if evidence else {}


@lru_cache(maxsize=8192)
def _shareholder_engagement_evidence(title: str, snippet: str) -> dict:
    headline = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    if re.match(r"^(?:지난해|작년|과거|당시)\s", headline):
        return {}
    if re.search(
        r"공개서한.{0,12}(?:발송|전달|발표).{0,12}"
        r"(?:부인|사실무근|(?:사실|적)(?:이|은)?\s*없|하지\s*않)",
        headline,
    ):
        return {}
    if re.search(r"(?:인수|공개매수)(?:를)?\s*(?:제안|제의)|인수\s*(?:가격|대금).{0,25}제시", headline) and not re.search(
        r"(?:제안|제의)(?:을|를|의)?\s*(?:철회|거부|중단).{0,12}(?:요구|촉구|하라)", headline,
    ):
        # A public acquisition proposal is still a proposed transaction;
        # its delivery by open letter does not make it shareholder activism.
        return {}
    # The company's actual decision remains a transaction, even when a
    # previous shareholder letter explains why it happened.
    if re.search(
        r"(?:인수|입찰|매각)(?:전|\s*추진|\s*참여)?(?:을|를|에서)?\s*"
        r"(?:철회|포기|중단)(?!하라)(?:\s*(?:결정|확정|발표|완료|공시|했다|한다|하기로)|\s*$)",
        headline,
    ):
        return {}
    # The objector, investee and acquisition target are three distinct
    # participants. A fund's nationality does not locate the underlying deal.
    opposition = re.match(
        rf"^(?:(?:[美英日佛獨]|미국|영국|일본|프랑스|독일)\s+)?(?:운용사|자산운용사|행동주의\s*펀드)\s+"
        rf"(?P<actor>{COMPANY_CORE})\s*[,，]\s*(?P<company>{COMPANY_CORE}?)의\s+"
        rf"{COMPANY_CORE}\s+인수(?:에|를)?\s+공개\s*반대(?=$|\s*[….\"“'‘])", headline,
    )
    if opposition and re.search(r"주주\s*가치|주주\s*이익|주주로서", f"{headline} {snippet}"):
        actor = clean_company_candidate(opposition["actor"])
        company = clean_company_candidate(opposition["company"])
        if actor and company and actor != company:
            return {"company": company, "actor": actor, "actors": (actor,), "ambiguous": False,
                    "action": "shareholder-demand", "source": "explicit_public_transaction_opposition"}
    if not re.search(
        r"행동주의|공개서한|(?:주주|투자사)(?:들)?(?:의)?\s*(?:반발|반대)|주주들?[^.!?]{0,50}제동|"
        r"공세|저격|촉구|중단하라|택일|(?:오너|지배주주).{0,30}(?:무보수|책임)|"
        r"(?:주주|배당|보수|인수|경영).{0,30}요구",
        headline,
    ):
        return {}
    if not re.search(r"공개서한|행동주의|주주|오너|이사회|등기이사|무보수", f"{headline} {snippet}"):
        return {}

    company = ""
    subject_patterns = (
        rf"(?:공세|공격)\s*맞은\s+(?P<company>{COMPANY_CORE})",
        rf"[\"“'‘](?P<company>{COMPANY_CORE})\s+(?:오너|지배주주|이사회)",
        rf"[\"“'‘](?P<company>{COMPANY_CORE})[\"”'’]\s*(?:오너|이사회)",
        rf"(?:^|[,，]\s*|[\"“])(?P<company>{COMPANY_CORE})\s*(?:에게|에)\s+[\"“]?(?:공개서한|배당|(?:{COMPANY_CORE}\s+)?인수|경영|주주|오너|등기이사)",
        rf"[,，]\s*(?P<company>{COMPANY_CORE})\s+(?:공개서한|오너|지배주주)",
        rf"[,，]\s*(?P<company>{COMPANY_CORE})\s+비판한\s+공개서한",
        rf"[,，]\s*(?P<company>{COMPANY_CORE})\s+대상\s+(?:주주\s*)?캠페인\s*(?:개시|시작|착수)",
        rf"^[\"“'‘]?(?P<company>{COMPANY_CORE})\s*[,，]\s*(?:행동주의|[^.!?]{{0,70}}(?:주주\s*반발|중단하라))",
        rf"^(?P<company>{COMPANY_CORE})\s+주주들?\s*[,，]",
    )
    for pattern in subject_patterns:
        match = re.search(pattern, headline)
        if match:
            company = clean_company_candidate(match["company"])
            if company:
                break
    if not company:
        return {}

    actors: list[str] = []
    actor_names = rf"{COMPANY_CORE}(?:\s*·\s*(?:美\s*|미국\s*)?{COMPANY_CORE})*"
    actor_patterns = (
        rf"행동주의\s*(?:펀드|투자사)?\s*(?P<actors>{actor_names})(?=\s*[,，\"“]|\s|$)",
        rf"^(?P<actors>{actor_names})\s*[,，]\s*(?:이번엔|{re.escape(company)}(?:에|\s))",
        rf"^(?P<actors>{actor_names})\s*[\"“]\s*{re.escape(company)}\s+",
        rf"(?P<actors>{actor_names})\s*[,，]\s*(?:이사회에\s*)?공개서한",
    )
    for text in (headline, snippet):
        for pattern in actor_patterns:
            match = re.search(pattern, text)
            if not match:
                continue
            candidates = [clean_company_candidate(re.sub(r"^(?:美|미국)\s*", "", v.strip())) for v in match["actors"].split("·")]
            candidates = [v for v in candidates if v and v != company and v not in {"펀드", "캠페인", "공세", "투자사"}]
            if candidates:
                actors = candidates
                break
        if actors:
            break
    if not actors:
        # A named sender must perform the demand in this clause. A company
        # merely mentioned in an older acquisition cannot supply this role.
        for clause in re.split(r"[|.!?]|\.{3}|…", snippet):
            if not re.search(r"요구|촉구|공개서한", clause):
                continue
            match = re.search(
                rf"(?<![가-힣A-Za-z0-9])(?P<actor>{COMPANY_CORE}?)(?:은|는|가|측은|측이)\s+",
                clause,
            )
            if match:
                candidate = clean_company_candidate(match["actor"])
                if candidate and candidate != company and candidate not in {"이사회", "투자사", "양사", "두투자사", "이들"}:
                    actors = [candidate]
                    break
    actors = list(dict.fromkeys(actors))
    return {
        "company": company, "actor": actors[0] if len(actors) == 1 else "",
        "actors": tuple(actors), "ambiguous": len(actors) != 1,
        "action": "shareholder-demand", "source": "explicit_current_shareholder_demand",
    }


@lru_cache(maxsize=8192)
def _governance_succession_evidence(
    title: str, snippet: str, company_hint: str,
) -> dict[str, str]:
    """Separate the issuer from people in a current succession report.

    Adoption is a method of succession, not a company or a new acquisition.
    Anonymous recipient reports retain the company and method; only a unique
    matching same-day named recipient may complete their identity later.
    """
    text = f"{title} {snippet}"
    if not re.search(r"승계|증여|경영권\s*(?:이양|맡겨)", title):
        return {}
    # Scope this evidence to concrete ownership succession, not generic
    # management appointments or speculative plans unrelated to share gifts.
    if not re.search(r"지분|주식|경영권|양자|양아들|입양", text):
        return {}
    clean_title = LEADING_BRACKET_RE.sub("", title)
    candidates: set[str] = set()
    patterns = (
        rf"(?P<company>{COMPANY_CORE}?)(?:은|는|이|가)\s+[‘'\"“]?(?:비혈연\s*)?승계",
        rf"(?P<company>{COMPANY_CORE}?)\s+(?:창업주|후계자|경영권\s*승계)",
        rf"(?P<company>{COMPANY_CORE}?)\s+[가-힣]{{2,4}}\s+(?:회장|사장|대표)",
        rf"(?P<company>{COMPANY_CORE}?)\s+(?P<person>[가-힣]{{2,4}})\s+(?:파격\s*)?승계",
        rf"[가-힣]{{2,4}}\s+(?P<company>{COMPANY_CORE}?)\s+(?:창업주|회장|사장)",
        rf"(?:^|…|⋯|\.{2,}|[”\"])\s*(?P<company>{COMPANY_CORE})\s*[,，]",
        rf"(?P<company>{COMPANY_CORE})\s+회장의\s+[^.!?]{{0,12}}승계",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, clean_title):
            person = match.groupdict().get("person")
            if person and not re.search(
                rf"(?<![가-힣]){re.escape(person)}\s*(?:\(\d+\))?\s*(?:회장|대표|창업주|사장)", text,
            ):
                continue
            name = clean_company_candidate(match["company"])
            if name:
                candidates.add(name)
    for match in re.finditer(rf"(?P<company>{COMPANY_CORE}?)(?:은|는)\s+", snippet):
        name = clean_company_candidate(match["company"])
        if name and name not in {"증여", "승계", "입양", "지분", "이번", "이런", "경영권", "성인", "양자", "전문경영인"} and re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|[^가-힣A-Za-z0-9]|(?:은|는|이|가|의)\s)", title):
            candidates.add(name)
    if not candidates and re.search(r"양자|양아들|입양", title):
        for clause in re.split(r"(?<=[.!?])\s+|\|", snippet):
            if re.search(r"지난해|작년|과거|당시|다른\s*사례", clause):
                continue
            match = re.search(rf"(?:기업|회사)\s+(?P<company>{COMPANY_CORE}?)(?:의|은|는)\s", clause)
            if match and re.search(r"지분|주식|증여|승계", clause):
                candidates.add(clean_company_candidate(match["company"]))
    candidates = {
        name for name in candidates
        if not re.fullmatch(r"창업주|전문경영인|회장|사장|대표|CEO(?:에)?|어린|독특한|파격|직원|양자(?:에게)?|입양(?:한|해|하고)?", name, flags=re.I)
    }
    # Repeated grammatical company anchors disambiguate Company Person 회장
    # from Person Company 회장, without a hardcoded list of family names.
    anchored = {
        name for name in candidates
        if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:은|는|이|가|의)\s", snippet)
        or re.search(rf"(?:기업|회사)\s+{re.escape(name)}(?=\W|의|은|는|$)", snippet)
        or re.search(rf"{re.escape(name)}\s+(?:창업주|후계자|경영권\s*승계|회장의)", clean_title)
        or re.search(rf"(?:^|…|⋯|\.{2,}|[”\"])\s*{re.escape(name)}\s*[,，]", clean_title)
        or re.search(rf"{re.escape(name)}(?:은|는|이|가)\s+[‘'\"“]?(?:비혈연\s*)?승계", clean_title)
    }
    hinted = bool(company_hint and re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(company_hint)}(?=$|[^가-힣A-Za-z0-9]|[은는이가의])", text,
    ))
    if hinted:
        company = company_hint
    elif len(anchored) == 1:
        company = next(iter(anchored))
    elif len(candidates) == 1:
        company = next(iter(candidates))
    else:
        return {}
    if company in {"대표", "회장", "창업주", "전문경영인", "양아들", "양자"}:
        return {}
    donors, recipients = set(), set()
    company_re = re.escape(company)
    for pattern in (
        rf"{company_re}\s+(?P<person>[가-힣]{{2,4}})\s*(?:\(\d+\))?\s*(?:회장|창업주)",
        # A free preceding token also matched verbs in '택한 Company 창업주'.
        # In the reversed name/company order require a clause opening.
        rf"(?:^|[.!?…⋯,，]\s*)(?P<person>[가-힣]{{2,4}})\s+{company_re}\s+(?:회장|창업주)",
        rf"{company_re}(?:의)?\s+창업주\s+(?P<person>[가-힣]{{2,4}})",
    ):
        donors.update(m["person"] for part in (title, snippet) for m in re.finditer(pattern, part))
    recipient_text = title + " " + " ".join(
        clause for clause in re.split(r"(?<=[.!?])\s+|\|", snippet)
        if not re.search(r"지난해|작년|과거|당시|다른\s*사례", clause)
        and re.search(rf"(?<![가-힣A-Za-z0-9]){company_re}(?=$|[^가-힣A-Za-z0-9]|[은는이가의])", clause)
    )
    for pattern in (
        r"(?P<person>[가-힣]{2,4})\s*(?:\(\d+\))?\s*대표(?:이사)?(?:에게|에)\s+(?:지분|주식|경영권|승계)",
        r"(?P<person>[가-힣]{2,4})\s*(?:\(\d+\))?\s*대표(?:이사)?(?:가|를)?\s+(?:(?:성인\s*)?양자|아들로\s*입양|입양|승계)",
        r"(?:전문경영인(?:인)?|후계자)\s+(?P<person>[가-힣]{2,4})\s*(?:\(\d+\))?\s*대표",
    ):
        recipients.update(m["person"] for m in re.finditer(pattern, recipient_text))
    recipients.difference_update({company, "전문경영인", "차세대"})
    donors.discard(company)
    method = "adoption" if re.search(r"입양|양자|양아들", text) else "share-succession"
    return {
        "company": company,
        "donor": next(iter(donors)) if len(donors) == 1 else "",
        "recipient": next(iter(recipients)) if len(recipients) == 1 else "",
        "method": method,
        "source": "headline_company_and_succession_roles",
    }


def parent_absorption_parties(title: str) -> tuple[str, str] | None:
    match = re.match(
        rf"^(?P<survivor>{COMPANY_CORE})\s*[,，]\s*"
        rf"(?:자신의\s+)?모회사\s+(?P<parent>{COMPANY_CORE})\s*흡수합병", title,
    )
    if not match or re.search(r"스팩|SPAC|신규\s*인수|인수\s*후", title, flags=re.I):
        return None
    pair = tuple(clean_company_candidate(match[k]) for k in ("survivor", "parent"))
    return pair if all(pair) and pair[0] != pair[1] else None


def is_plausible_transaction_entity(
    value: str, *, title: str = "", snippet: str = "",
) -> bool:
    """Reject non-entities before a heuristic target becomes a trusted ID.

    This is a negative validation layer, not proof of incorporation or a
    transaction role. Explicit personal buyers should be validated separately
    with personal_stake_transaction_parties; they are not traded companies.
    """
    if is_dart_schema_label_value(value):
        return False
    paid_owner = paid_new_share_owner_evidence(title, snippet) if title else {}
    if paid_owner and value.strip() in {paid_owner["buyer"], paid_owner["target"]}:
        return True
    if re.fullmatch(r"[가-힣]{2,4}\s*외\s*\d+\s*인", value.strip()):
        return True
    # DART can identify the named transferred unit rather than an incorporated
    # company. The company formatter deliberately drops such units; that is
    # not evidence that an independently bound transaction asset is invalid.
    named_unit = re.fullmatch(
        r"(?P<name>[가-힣A-Za-z0-9&.]{2,30})\s*(?:사업부|사업부문|영업부문)",
        value.strip(),
    )
    if named_unit and named_unit["name"] not in {"특수", "해당", "주요", "핵심", "관련"}:
        return True
    # Legal filings often retain a bilingual legal-name parenthesis. The
    # registry decides whether the two names are aliases; this negative check
    # only validates the independently named leading party.
    unqualified = re.sub(r"\s*\([^()]*[A-Za-z][^()]*\)\s*$", "", value)
    cleaned = clean_company_candidate(unqualified)
    if not cleaned:
        return False
    if re.fullmatch(r"(?:팀|노조|직원|주주|관계자)(?:에|에게|는|가|의|도)", cleaned):
        return False
    if re.fullmatch(r"입양(?:해|하고|한)?|삼아|맡겨", cleaned) and re.search(
        r"승계|증여|양자|양아들|경영권", f"{title} {snippet}",
    ):
        return False
    if title and re.search(
        rf"(?:손자|손녀|외손자|외손녀|장남|차남|장녀|차녀)\s+{re.escape(cleaned)}(?=\W|[은는이가의]|$)",
        title,
    ) and not personal_stake_transaction_parties(title, snippet):
        return False
    if re.fullmatch(
        r"(?:사임|사퇴|퇴임|취임|유임|해임|현금|전액|전량|지분|주식|"
        r"기술이전|전략|공유|거쳐|확정하고|현재까지|토대로|따라|만나|외에|"
        r"보험|전통보험|잔여지분|역합병|흡수합병|인적분할|물적분할)",
        cleaned,
    ):
        return False
    subject = headline_personnel_change_subject(title) if title else ""
    if subject and cleaned != subject and re.fullmatch(r"[가-힣]{2,4}", cleaned):
        if re.search(
            re.escape(cleaned) + r"\s*(?:(?:공동\s*)?(?:대표이사|대표|회장|사장)|"
            r"사임|사퇴|지분\s*매각)", title,
        ):
            return False
    # A dative particle is not part of the identity when the clean name is
    # independently present in this article. Do not truncate actual names.
    if cleaned.endswith(("에게", "에")):
        base = cleaned.removesuffix("에게") if cleaned.endswith("에게") else cleaned[:-1]
        if len(base) >= 2 and re.search(
            rf"(?<![가-힣A-Za-z0-9]){re.escape(base)}(?=\s|[,，]|(?:은|는|이|가|의)\s)",
            f"{title} {snippet}",
        ):
            return False
    return True


def headline_sale_process_subject(title: str) -> str:
    """Bind a named issuer before a process milestone, not its advisers."""
    title = headline_primary_transaction_clause(LEADING_BRACKET_RE.sub("", title))
    scoped_target = _headline_process_target(title)
    if scoped_target and is_plausible_transaction_entity(scoped_target, title=title):
        return scoped_target
    match = re.match(
        rf"^(?P<target>{COMPANY_CORE}?)\s+"
        r"(?:(?:경영권\s*)?(?:인수|매각)\s*)?"
        r"(?:예비입찰|본입찰|우선협상대상자?|우선협상자|우협)"
        r"(?=\s|에|로|선정|마감|결과|$)", title,
    )
    if not match:
        match = re.match(
            rf"^(?P<target>{COMPANY_CORE}?)\s+매각(?:은|는)?\s+(?:속도|재개|재추진)",
            title,
        )
    target = clean_company_candidate(match["target"]) if match else ""
    return target if is_plausible_transaction_entity(target, title=title) else ""


def named_subsidiary_merger_parties(title: str, snippet: str) -> tuple[str, str] | None:
    """Use the current issuer's explicit named subsidiary merger clause."""
    lead = re.match(rf"^(?P<issuer>{COMPANY_CORE})\s*[,，]", title)
    if not lead or not re.search(r"자회사|종속회사", title) or "흡수합병" not in title:
        return None
    issuer = clean_company_candidate(lead["issuer"])
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(issuer)}(?:은|는|이|가)?\s+"
        rf"(?:종속회사|자회사)(?:인)?\s+(?P<target>{COMPANY_CORE}?)(?:를|을)\s+"
        r"[^.!?]{0,30}흡수합병(?:한다고|하기로|할|한다|했다)", snippet,
    )
    target = clean_company_candidate(match["target"]) if match else ""
    if issuer and target and issuer != target:
        return issuer, target
    return None


def regulatory_acquisition_parties(title: str, snippet: str) -> tuple[str, str] | None:
    """Bind the acquisition explicitly named as a shareholder-review subject."""
    if not re.search(r"인수|품나|품는다|출범|대주주", title):
        return None
    pairs: set[tuple[str, str]] = set()
    pattern = re.compile(
        rf"(?P<buyer>{COMPANY_CORE})의\s+(?P<target>{COMPANY_CORE})\s*인수(?:를)?\s*위한\s+"
        r"대주주\s*변경\s*(?:심사\s*)?승인안"
    )
    headline_pair = qualified_acquisition_parties(title)
    explicit_headline = re.match(
        rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*(?P<target>{COMPANY_CORE})\s+인수",
        LEADING_BRACKET_RE.sub("", title),
    )
    if explicit_headline and explicit_headline["target"] not in {
        "기업", "회사", "업체", "은행", "저축은행", "사업", "사업부", "경영권", "지분",
    }:
        headline_pair = (
            clean_company_candidate(explicit_headline["buyer"]),
            clean_company_candidate(explicit_headline["target"]),
        )
    for sentence in re.split(r"(?<=[.!?。])\s+|[\r\n]+", snippet):
        for match in pattern.finditer(sentence):
            prefix = sentence[:match.start()]
            if re.search(
                r"과거|지난해|작년|재작년|\d{4}년|"
                r"(?:다른|별개|종전|이전)\s*(?:거래|주주|사례)|비교\s*사례",
                prefix,
            ):
                continue
            buyer, target = (
                clean_company_candidate(match["buyer"]),
                clean_company_candidate(match["target"]),
            )
            if not buyer or not target or buyer == target:
                continue
            if not any(re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|[^가-힣A-Za-z0-9]|[은는이가의를])",
                title,
            ) for name in (buyer, target)):
                continue
            if headline_pair and headline_pair != (buyer, target):
                continue
            if not all(is_plausible_transaction_entity(name, title=title, snippet=sentence)
                       for name in (buyer, target)):
                continue
            pairs.add((buyer, target))
    return next(iter(pairs)) if len(pairs) == 1 else None


def business_unit_transaction_evidence(title: str, snippet: str) -> dict[str, object]:
    """Extract a current owner/buyer/unit tuple with local unit-name evidence.

    Short owner names are expanded only when the same article explicitly
    names a longer owner of that unit. Unit synonym links come from parentheses
    in that article; they are never global company or asset aliases.
    """
    unit = r"(?:[가-힣A-Za-z]{1,20}\s*)?(?:특수사업부문|특수사업부|사업부문|사업부|영업부문|사업)|방산"
    amount = r"(?:\d[\d,.]*\s*(?:조|억|만)?\s*(?:원)?(?:에)?\s*)?"
    # Newspaper headlines may omit the comma and insert the buyer's strategic
    # rationale. Require a priced, explicitly named seller/unit acquisition;
    # the intervening rationale cannot become part of the owner or asset.
    unpunctuated = re.match(
        rf"^(?P<buyer>{COMPANY_CORE})\s+"
        r"[^,，.!?…]{0,45}?(?:강화|확대|완성|확보|일원화)\s+"
        rf"(?P<seller>{COMPANY_CORE})\s+(?P<asset>{unit})\s+"
        r"(?P<price>\d[\d,.]*\s*(?:조|억|만)\s*원?(?:에)?)\s*인수", title,
    )
    if unpunctuated:
        title = (f"{unpunctuated['buyer']}, {unpunctuated['seller']} "
                 f"{unpunctuated['asset']} {unpunctuated['price']} 인수")
    buyer_lead = re.match(rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]", title)
    if buyer_lead:
        lead_clause, *later_clauses = re.split(r"…|⋯|\.{3}", title)
        if not re.search(r"인수|매각|양도|양수", lead_clause):
            for clause in later_clauses:
                if re.match(r"\s*(?:과거|지난해|작년|당시)", clause):
                    continue
                if re.match(rf"\s*{amount}{COMPANY_CORE}?(?:의)?\s+{unit}\s*{amount}인수", clause):
                    title = buyer_lead["buyer"] + ", " + clause.strip()
                    break
    match = re.match(
        rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*{amount}[‘'“\"]?"
        rf"(?P<seller>{COMPANY_CORE}?)(?:의)?\s+"
        rf"(?P<asset>{unit})[’'”\"]?\s*{amount}인수", title,
    )
    if match:
        seller, buyer, asset = match["seller"], match["buyer"], match["asset"]
    else:
        match = re.match(
            rf"^(?P<seller>{COMPANY_CORE})\s*[,，]\s*"
            rf"(?P<asset>{unit})\s*떼고[^…⋯]*[⋯…]\s*"
            rf"(?P<buyer>{COMPANY_CORE}?)(?:에게|에)\s*{amount}매각", title,
        )
        if not match:
            standard = _seller_led_business_transfer(title)
            if not standard:
                # A seller-led title can omit the buyer while its current
                # transaction sentence explicitly names the unit recipient.
                seller_lead = re.match(
                    rf"^(?P<seller>{COMPANY_CORE})\s*[,，]\s*"
                    rf"(?P<asset>{unit})\s*{amount}매각", title,
                )
                recipients = list(re.finditer(
                    rf"(?:이번\s*거래|해당\s*사업|동\s*사업|이\s*사업)"
                    rf"[^.!?]{{0,140}}?\s+(?P<buyer>{COMPANY_CORE}?)(?:에게|에)\s*"
                    r"(?:넘기|양도|이전)", snippet,
                ))
                buyers = {
                    clean_company_candidate(m["buyer"]) for m in recipients
                    if not re.search(r"과거|지난해|당시", m.group())
                } - {""}
                if not seller_lead or len(buyers) != 1:
                    return {}
                standard = (seller_lead["seller"], next(iter(buyers)), seller_lead["asset"])
            seller, buyer, asset = standard
        else:
            seller, buyer, asset = match["seller"], match["buyer"], match["asset"]
    seller, buyer = clean_company_candidate(seller), clean_company_candidate(buyer)
    display_asset = re.sub(r"\s+", " ", asset).strip()
    asset = re.sub(r"\s+", "", asset)
    if not seller or not buyer or seller == buyer or not asset:
        return {}
    # "지갑사업 인수" can denote acquisition of the named operating company.
    # Do not replace its established company identity with a unit based only
    # on the loose noun 사업. A typed unit, stated price, or explicit unit
    # description is needed before imposing an asset-level scope boundary.
    if not re.search(r"사업부|영업부문|방산", asset) and not (
        re.search(r"\d[\d,.]*\s*(?:조|억|만)\s*(?:원|달러|유로)", title)
        or re.search(r"사업부|영업부문", snippet)
    ):
        return {}
    # "위아 특수사업부" / "현대위아의 특수사업부(방산사업)".
    owner_matches = list(re.finditer(
        rf"(?P<owner>[가-힣A-Za-z0-9&.]*{re.escape(seller)})(?:의|가|는)?\s+"
        rf"(?P<asset>{unit})(?=[(（\s를은가의·]|$)", snippet,
    ))
    longer = {
        clean_company_candidate(m["owner"]) for m in owner_matches
        if m["owner"].endswith(seller) and len(m["owner"]) > len(seller)
        and not re.search(r"과거|지난해|이전에", snippet[max(0, m.start() - 12):m.start()])
    }
    if len(longer) == 1:
        seller = next(iter(longer))
    aliases = {asset}
    # A shortened unit label can be completed only by the same owner's
    # explicit local name. Labour-union reaction text is not an asset owner.
    for m in re.finditer(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(seller)}(?:의)?\s+"
        rf"(?P<long>{re.escape(asset)}(?:부문|부))(?=[은는이가의\s(（]|$)", snippet,
    ):
        aliases.add(m["long"])
    for m in re.finditer(
        rf"(?P<first>{unit})\s*[(（](?P<second>{unit})[)）]", snippet,
    ):
        first, second = (re.sub(r"\s+", "", m[k]) for k in ("first", "second"))
        first = first.removeprefix(seller).removeprefix("의")
        if asset in {first, second} or asset.removesuffix("사업") in {
            first.removesuffix("사업"), second.removesuffix("사업")
        }:
            aliases.update((first, second))
    # Bare sector wording is the same unit label as "sector사업" only in a
    # headline that has already supplied the explicit owner and buyer.
    if asset == "방산":
        aliases.add("방산사업")
    return {"seller": seller, "buyer": buyer, "asset": asset, "display_asset": display_asset, "asset_aliases": sorted(aliases)}


def union_merger_company(title: str) -> str:
    if not re.search(r"합병.{0,15}반대|합병.{0,15}반발", title):
        return ""
    match = re.match(r"([가-힣A-Za-z0-9&.]{2,30})\s+인적분할.{0,20}노조", title)
    if not match:
        match = re.search(r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&.]{2,30}?)\s*노조", title)
    return clean_company_candidate(match.group(1)) if match else ""


def headline_sale_process_target(title: str) -> str:
    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", title)
    match = re.search(
        rf"(?:^|\s)(?P<target>{COMPANY_CORE})\s*[,，]\s*(?:재)?매각\s*(?:추진|착수|검토|재추진)", title,
    ) or re.match(rf"(?P<target>{COMPANY_CORE})\s+인수전\s+\d+파전", title) or re.search(
        rf"(?P<target>{COMPANY_CORE})\s*[,，]\s*상폐[^,，…]{{0,35}}경영권\s*매각", title,
    ) or re.match(
        rf"(?P<target>{COMPANY_CORE})\s+새\s*주인\s*찾(?:는다|기|아).{{0,60}}매각", title,
    ) or re.match(
        rf"새\s*주인\s*찾는\s+(?P<target>{COMPANY_CORE})(?=\s|…|\.{3}|$)", title,
    ) or re.search(
        rf"(?:제조사|제조업체|전문기업|업체)\s+(?P<target>{COMPANY_CORE})"
        r"[\s…⋯,.‘’'\"“”\d兆조억원만]*매각\s*(?:절차|추진|착수|개시)", title,
    ) or re.match(
        rf"(?P<target>{COMPANY_CORE})\s*[,，]\s*"
        # The headline subject is the sale target only when the passive clause
        # ends here. In "Buyer, 750억에 팔리는 Target 인수" the same words
        # instead modify the following target and must not assign Buyer that role.
        r"\d[\d,.]*\s*(?:조|억|만)\s*(?:원)?\s*에\s*팔리는데(?=\s*(?:[.…⋯!?]|$))", title,
    ) or re.match(
        # 분리 qualifies the sale method, not a company. The named company
        # whose sales weakened is the subject of this target-led headline.
        rf"(?P<target>{COMPANY_CORE})\s+(?:매출|실적)\s*"
        r"(?:부진|악화)(?:에|로|으로)?\s+분리\s*매각(?=\s|…|\.|$)", title,
    )
    return clean_company_candidate(match.group("target")) if match else ""


def headline_reported_transaction_target(title: str) -> str:
    """Resolve the subject of an audit or reaction, excluding its speaker.

    A modifier before ``매각`` describes the transaction, not an entity.
    Keep the named subject before those modifiers even when a quote contains
    another sale mention later (``YTN 민영화 ... 헐값 매각은 아냐``).
    """
    if not re.search(r"감사|부당\s*개입|불법\s*매각|승인\s*취소|취소.{0,15}(?:촉구|요구|해야|잡아야)", title):
        return ""
    pattern = (
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE}?)"
        r"(?:의|을|를)?\s+[\"'‘’“”]*"
        r"(?:(?:지분|주식)\s*)?(?:(?:전량|통|불법|헐값|저가|강제|특혜)\s*)?"
        r"(?:매각|민영화|인수|최대\s*주주\s*(?:변경\s*)?승인)"
    )
    targets = {
        target for match in re.finditer(pattern, title)
        if (target := clean_company_candidate(match.group("target")))
        and target not in {"정부", "정권", "전정권", "윤정부", "변경", "부당", "즉각"}
        and not re.search(r'\s+["“]매각$', match.group(0))
    }
    return next(iter(targets)) if len(targets) == 1 else ""


def headline_acquisition_financing_target(title: str) -> str:
    """The acquired company remains the subject when financiers change."""
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9])(?P<target>{COMPANY_CORE})\s+"
        r"인수\s*(?:자금|금융|재원|대금)", title,
    )
    if not match:
        # "RCPS 상환권 없애고 750억 유치…SK스토아 인수 속도": funds raised
        # for a named pending acquisition.
        match = re.search(
            rf"(?:유치|조달|확보|마련)[^…⋯]{{0,6}}(?:…|⋯|\.{{2,}}|,|·)\s*(?P<target>{COMPANY_CORE})\s+"
            r"인수\s*(?:속도|탄력|가속|청신호|박차)", title,
        )
    if match and re.search(r"(?:과|와)$", match.group("target")):
        # "우리투자증권과 인수금융 협의": the lender, not the acquired company.
        # The target is then the quoted acquisition ("'윌비에스엔티 인수'").
        quoted = re.search(rf"['‘\"“](?P<target>{COMPANY_CORE})\s+인수['’\"”]", title)
        return clean_company_candidate(quoted.group("target")) if quoted else ""
    return clean_company_candidate(match.group("target")) if match else ""


def named_overseas_subsidiary_parties(title: str, snippet: str) -> tuple[str, str] | None:
    """Retain a country-qualified subsidiary only with an explicit legal entity.

    A country in a market-expansion headline cannot stand in for an unnamed
    target. The headline must identify the owner and country before a stake
    acquisition, and the snippet must call that same compound name a legal entity.
    """
    match = re.match(
        rf"^\s*(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
        rf"(?P<target>{OVERSEAS_SUBSIDIARY_NAME_RE.pattern})\s+"
        r"지분\s+(?:\d+(?:\.\d+)?\s*%\s*)?인수", clean_html_text(title),
    )
    if not match:
        return None
    if match.group("owner") in {"현지", "해외", "국내", "해당", "자회사", "계열사", "법인", "기업"}:
        return None
    buyer = clean_company_candidate(match.group("buyer"))
    target = clean_company_candidate(match.group("target"))
    observed = re.sub(r"\s+", "", clean_html_text(snippet))
    legal_entity = re.escape(match.group("owner")) + r"(?:의)?" + re.escape(match.group("country")) + r"법인"
    if not buyer or not target or buyer == target or not re.search(legal_entity, observed):
        return None
    return buyer, target


def explicit_funding_investors(title: str, snippet: str) -> list[str]:
    """Names from this funding round's investor list, not customers or old rounds."""
    if not re.search(r"투자\s*유치|시리즈\s*[A-E]\s*(?:투자|유치)", title, re.IGNORECASE):
        return []
    investors: list[str] = []
    for match in re.finditer(
        r"(?:이번|신규)\s*(?:투자|라운드)(?:에는|에)\s+([^.!?\n|]{2,240})", snippet,
    ):
        clause = re.sub(r"\s+", "", match.group(1))
        if re.search(r"불참|부인|사실(?:이)?아니|사실무근|사실과다르|가능성|소문|참여(?:하지|여부|할|하면|예정|계획)|(?:검토|논의)중", clause):
            continue
        asserted_participation = bool(re.search(r"(?:참여|합류|주도)(?:했|한다|하고있다)", clause))
        # Search excerpts can end inside an explicit investor list. Accept
        # that truncated list only when its immediately preceding sentence
        # confirms that this round was actually received or raised.
        prior_sentence = re.split(r"[.!?]\s*", snippet[:match.start()].rstrip().rstrip('.!?'))[-1]
        confirmed_round = bool(
            not re.search(r"지난|작년|당시|앞서", prior_sentence)
            and re.search(r"투자를?\s*받았|투자를?\s*유치했|투자\s*유치에\s*성공했", prior_sentence)
        )
        truncated_list = snippet[match.end():].startswith(('...', '…'))
        if not asserted_participation and not (confirmed_round and truncated_list):
            continue
        names = re.split(r"\s+(?:등이?|및|참여|주도)|(?:참여했|참여한|참여할|나섰)", match.group(1), maxsplit=1)[0]
        for name in re.split(r"[,，·ㆍ]|(?:와|과)\s+", names):
            name = name.strip()
            if name.endswith(("이", "가", "은", "는")):
                base = name[:-1]
                if (STRONG_COMPANY_ENDING_RE.search(base) or base.endswith("기술투자")
                        or re.fullmatch(ACRONYM_COMPANY, base)):
                    name = base
            company = clean_company_candidate(name)
            if company and company not in investors:
                investors.append(company)
    return investors


_ADVERB_BEFORE_TRANSACTION_RE = re.compile(
    r"\s+(?:결국|끝내|마침내|사실상|전격|다시|또)\s+(?=(?:통)?(?:매각|인수|매물|합병|양도)(?![가-힣]{0,1}설))"
)


def _extract_company_evidence(item: NewsItem) -> dict[str, object]:
    if item.origin != "dart" and (sale := disclosed_holder_sale(item.title, item.raw_snippet)):
        seller, issuer, buyer = sale
        return {"companies": [issuer, buyer], "provenance": {issuer: ["title"], buyer: ["disclosed_sale_recipient"]},
                "candidates_by_source": {"title": [issuer], "structured": [], "snippet": [buyer]},
                "holder_sale_roles": {"seller": [seller], "target": [issuer], "buyer": [buyer]}}
    if item.origin != "dart" and (bid := new_bid_after_failed_talks(item.title)):
        buyer, target, _ = bid
        return {"companies": [buyer, target], "provenance": {buyer: ["title"], target: ["title"]},
                "candidates_by_source": {"title": [buyer, target], "structured": [], "snippet": []}}
    if pair := reviewed_acquisition_pair(item):
        return {"companies": list(pair), "provenance": {name: ["title"] for name in pair},
                "candidates_by_source": {"title": list(pair), "structured": [], "snippet": []},
                "filing_party_roles": {"buyer": [pair[0]], "target": [pair[1]]}}
    title = headline_primary_transaction_clause(
        LEADING_BRACKET_RE.sub("", clean_html_text(item.title))
    )
    # 12/02 "LG생건, 2100억 투입한 해태htb 결국 매각": an adverb between the
    # target and its verb hid 해태htb, so the seller keyed the sale.
    title = _ADVERB_BEFORE_TRANSACTION_RE.sub(" ", title)
    # 12/03 "BNK금융, 경남·부산은행 합병": a shared suffix names both banks.
    title = re.sub(r"(?<![가-힣])([가-힣]{2,4})·([가-힣]{2,4})(은행|저축은행|증권|생명|화재|카드|캐피탈)(?![가-힣])",
                   lambda m: m[0] if re.search(r"(?:은행|증권|생명|화재|카드|캐피탈)$", m[1]) else f"{m[1]}{m[3]}·{m[2]}{m[3]}", title)
    # 12/02 "다올 품는 유진증권, 3002억원에 인수 추진" yielded no company and
    # joined an unrelated 유진증권 filing. "X 품는 Y," names target and buyer.
    embrace = re.match(rf"^\s*(?P<target>{COMPANY_CORE})\s+품는\s+(?P<buyer>{COMPANY_CORE})\s*[,，]", title)
    if embrace and item.origin != "dart":
        buyer, target = clean_company_candidate(embrace["buyer"]), clean_company_candidate(embrace["target"])
        if buyer and target and buyer != target:
            return {"companies": [buyer, target], "provenance": {buyer: ["headline_embracing_buyer"], target: ["headline_embraced_target"]},
                    "candidates_by_source": {"title": [buyer, target], "structured": [], "snippet": []}}
    snippet = clean_html_text(primary_transaction_evidence_snippet(item.title, item.raw_snippet))
    subscription = item.metadata.get("voting_cap_subscription_evidence")
    if subscription:
        companies = [subscription["buyer"], subscription["target"]]
        return {"companies": companies, "provenance": {v: ["share_subscription_agreement"] for v in companies},
                "candidates_by_source": {"title": [v for v in companies if v in title], "structured": [],
                                         "snippet": companies}}
    rumor = item.metadata.get('subsidiary_sale_rumor_evidence')
    if rumor:
        companies = [v for v in (rumor['target'], rumor['owner']) if v]
        return {'companies': companies, 'provenance': {v: ['local_bank_sale_response'] for v in companies},
                'candidates_by_source': {'title': [v for v in companies if v in item.title], 'structured': [],
                                         'snippet': [v for v in companies if v in item.raw_snippet]}}
    advised_subject = advised_current_sale_subject(item.title, item.raw_snippet) if item.origin != "dart" else ""
    if advised_subject:
        return {"companies": [advised_subject],
                "provenance": {advised_subject: ["current_sale_subject_with_adviser"]},
                "candidates_by_source": {"title": [advised_subject], "structured": [], "snippet": [advised_subject]}}
    paid_owner = paid_new_share_owner_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if paid_owner:
        companies = [paid_owner["target"], paid_owner["buyer"]]
        return {"companies": companies,
                "provenance": {name: ["paid_new_share_owner"] for name in companies},
                "candidates_by_source": {"title": [name for name in companies if name in title],
                    "structured": [], "snippet": [name for name in companies if name not in title]}}
    tender = (current_subsidiary_tender_evidence(item.title, item.raw_snippet)
              or target_led_tender_evidence(item.title, item.raw_snippet)) if item.origin != "dart" else {}
    if tender:
        companies = [tender["buyer"], tender["target"]]
        return {"companies": companies,
                "provenance": {name: ["current_subsidiary_tender"] for name in companies},
                "candidates_by_source": {"title": [name for name in companies if name in title],
                    "structured": [], "snippet": [name for name in companies if name not in title]}}
    participation = acquisition_participation_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if participation:
        companies = [str(participation["investor"]), str(participation["target"]), str(participation["lead_buyer"])]
        return {"companies": companies,
                "provenance": {name: ["explicit_acquisition_participation"] for name in companies},
                "candidates_by_source": {"title": [name for name in companies if name in title],
                    "structured": [], "snippet": [name for name in companies if name not in title]}}
    operator = funding_operator_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if operator:
        companies = list(dict.fromkeys([operator["operator"], *explicit_funding_investors(title, snippet)]))
        return {"companies": companies,
                "provenance": {name: ["explicit_funding_operator"] for name in companies},
                "candidates_by_source": {"title": [name for name in companies if name in title],
                    "structured": [], "snippet": [name for name in companies if name not in title]}}
    described_recipient = re.match(
        rf"^\s*[\"'‘“][^\"'’”]{{1,80}}[\"'’”]\s+(?P<name>{COMPANY_CORE})\s*[,，]", title,
    )
    if (item.origin != "dart" and (value_issuer := funding_value_issuer(item.title))
            and (issuer := clean_company_candidate(value_issuer))):
        companies = list(dict.fromkeys([issuer, *explicit_funding_investors(item.title, snippet)]))
        return {"companies": companies, "provenance": {name: ["explicit_funding_party"] for name in companies},
                "candidates_by_source": {"title": [issuer], "structured": [], "snippet": companies[1:]}}
    if described_recipient and re.search(r"투자\s*유치", title):
        recipient = explicit_funding_recipient(title, snippet)
        if recipient and recipient == clean_company_candidate(described_recipient["name"]):
            investors = explicit_funding_investors(title, snippet)
            companies = list(dict.fromkeys([recipient, *investors]))
            return {"companies": companies,
                    "provenance": {name: ["explicit_funding_party"] for name in companies},
                    "candidates_by_source": {"title": [name for name in companies if name in title],
                        "structured": [], "snippet": [name for name in companies if name not in title]}}
    statistics = ownership_statistics_evidence(item.title, item.raw_snippet)
    if item.origin != "dart" and statistics:
        return {"companies": [], "provenance": {},
                "candidates_by_source": {"title": [], "structured": [], "snippet": []}}
    response = portfolio_finance_rebuttal_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if response:
        companies = list(dict.fromkeys([response["speaker"], *response["targets"]]))
        return {"companies": companies,
                "provenance": {name: ["named_portfolio_finance_response"] for name in companies},
                "candidates_by_source": {"title": companies, "structured": [], "snippet": []}}
    joint = joint_acquisition_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if joint:
        companies = list(dict.fromkeys([*joint["buyers"], joint["target"], *joint["group_representatives"].values()]))
        return {"companies": companies,
                "provenance": {name: ["explicit_joint_transaction"] for name in companies},
                "candidates_by_source": {"title": [*joint["buyers"], joint["target"]],
                    "structured": [], "snippet": list(joint["group_representatives"].values())}}
    portfolio_pair = portfolio_prefixed_acquisition_parties(item.title) if item.origin != "dart" else None
    if portfolio_pair:
        companies = list(portfolio_pair)
        return {"companies": companies,
                "provenance": {name: ["current_headline_after_portfolio_context"] for name in companies},
                "candidates_by_source": {"title": companies, "structured": [], "snippet": []}}
    response_target = issuer_tender_response_target(item.title, item.raw_snippet) if item.origin != "dart" else ""
    if response_target:
        return {"companies": [response_target], "provenance": {response_target: ["explicit_issuer_response"]},
                "candidates_by_source": {"title": [response_target], "structured": [], "snippet": []}}
    asset = scoped_asset_transaction_evidence(title, snippet) if item.origin != "dart" else {}
    if asset:
        companies = list(dict.fromkeys(asset[role] for role in ("buyer", "seller") if asset.get(role)))
        return {"companies": companies,
                "provenance": {name: ["explicit_asset_transaction_party"] for name in companies},
                "candidates_by_source": {"title": companies, "structured": [], "snippet": []}}
    engagement = shareholder_engagement_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if engagement:
        companies = list(dict.fromkeys([engagement["company"], *engagement["actors"]]))
        return {
            "companies": companies,
            "provenance": {value: ["explicit_shareholder_demand"] for value in companies},
            "candidates_by_source": {"title": companies, "structured": [], "snippet": []},
        }

    succession = item.metadata.get("canonical_succession") or item.metadata.get("governance_succession_evidence")
    if isinstance(succession, dict) and succession.get("company"):
        # Reconciliation may have resolved an anonymous headline from an
        # explicit same-article issuer clause. Re-parsing a shortened headline
        # must not replace that typed issuer with a modifier such as '파격'.
        bound = governance_succession_evidence(
            item.title, item.raw_snippet, company_hint=str(succession["company"]),
        )
        if bound:
            companies = [bound["company"]]
            in_title = bool(re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(bound['company'])}(?=$|[^가-힣A-Za-z0-9]|[은는이가의])",
                item.title,
            ))
            return {
                "companies": companies,
                "provenance": {bound["company"]: ["explicit_succession_issuer"]},
                "candidates_by_source": {
                    "title": companies if in_title else [], "structured": [],
                    "snippet": [] if in_title else companies,
                },
            }

    dart_candidates: list[str] = []
    if item.origin == "dart":
        match = CORP_REPORT_RE.search(title)
        if match:
            dart_candidates.append(match.group(1))

    primary_title_candidates = _from_title(title)
    personnel_subject = headline_personnel_change_subject(title)
    process_subject = headline_primary_transaction_target(title, snippet) or headline_sale_process_subject(title)
    succession = governance_succession_evidence(title, snippet)
    subsidiary_merger = named_subsidiary_merger_parties(title, snippet) or parent_absorption_parties(title)
    unit_evidence = business_unit_transaction_evidence(title, snippet)
    primary_title_candidates.extend(
        value for value in (personnel_subject, process_subject) if value
    )
    primary_title_candidates.extend(subsidiary_merger or ())
    if unit_evidence:
        primary_title_candidates.extend((str(unit_evidence["seller"]), str(unit_evidence["buyer"])))
    personal_pair = personal_stake_transaction_parties(title, snippet)
    qualified_pair = qualified_acquisition_parties(title)
    regulatory_pair = regulatory_acquisition_parties(title, snippet)
    corrected_target = corroborated_article_target(title, snippet)
    if personal_pair or qualified_pair:
        primary_title_candidates = list(personal_pair or qualified_pair)
    elif corrected_target:
        primary_title_candidates = [corrected_target[0], corrected_target[2]]
    # A series header can carry the only explicit company in an analysis
    # headline. Keep its named subject, but do not fabricate the unnamed
    # subsidiary or assign the parent's buyer/target role.
    series_subject = re.match(
        rf"^\s*\[(?P<name>{COMPANY_CORE})\s+"
        r"(?:(?:자회사|계열사)\s+)?"
        r"(?:흡수합병|합병|인적분할|물적분할|기업재편|지배구조|승계|상속)(?=\s|[,，\]])[^\]]*\]",
        clean_html_text(item.title),
    )
    if series_subject:
        primary_title_candidates.append(series_subject.group("name"))
    control_sale_pair = headline_control_sale_parties(title)
    primary_title_candidates.extend(control_sale_pair or ())
    subsidiary_pair = named_overseas_subsidiary_parties(title, snippet)
    primary_title_candidates.extend(subsidiary_pair or ())
    tender_pair = target_led_tender_parties(item.title, snippet)
    editorial_subject = editorial_transaction_subject(item.title, snippet)
    primary_title_candidates.extend(tender_pair or ())
    if editorial_subject:
        primary_title_candidates.append(editorial_subject)
    recovered_target = evidence_transaction_target(title, snippet)
    recovered_recipient = explicit_funding_recipient(title, snippet)
    primary_title_candidates.extend(value for value in (
        evidence_transaction_target(title), explicit_funding_recipient(title),
    ) if value)
    for target in (headline_reported_transaction_target(title), headline_acquisition_financing_target(title)):
        if target:
            primary_title_candidates.append(target)
    equity_parties = headline_equity_parties(title)
    primary_title_candidates.extend(equity_parties or ())
    disposal_target = headline_share_disposal_target(title)
    if disposal_target:
        primary_title_candidates.append(disposal_target)
    sale_target = headline_sale_process_target(title)
    if sale_target:
        primary_title_candidates.append(sale_target)
    primary_title_candidates.extend(re.findall(
        rf"[\"'‘“]({COMPANY_CORE})[\"'’”]\s*(?:인수|매각|매입)", title,
    ))
    union_company = union_merger_company(title)
    if union_company:
        primary_title_candidates.append(union_company)
    funding_action = re.search(r"투자\s*유치", title)
    if funding_action:
        # Investor lists use a middle dot and sometimes the abbreviated
        # source particle '서'. Both are explicit headline evidence.
        funding_lead = title[:funding_action.start()]
        for match in re.finditer(rf"({COMPANY_CORE})(?=·)|({COMPANY_CORE}?)(?:으로부터|로부터|에서|서)\s+", funding_lead):
            primary_title_candidates.append(match.group(1) or match.group(2))
    primary_title_candidates.extend(explicit_ipo_roundup_title_issuers(title))
    title_candidates = primary_title_candidates + _from_known_phrases(title)
    title_candidates.extend(_known_transaction_parties(title, snippet))
    if unit_evidence:
        seller, buyer = str(unit_evidence["seller"]), str(unit_evidence["buyer"])
        def unit_party_candidate(value: str) -> bool:
            cleaned = clean_company_candidate(value)
            return not (
                cleaned in {buyer + "에", buyer + "에게"}
                or (len(cleaned) >= 2 and cleaned != seller and seller.endswith(cleaned))
            )
        title_candidates = [value for value in title_candidates if unit_party_candidate(value)]
        primary_title_candidates = [
            value for value in primary_title_candidates if unit_party_candidate(value)
        ]
    if succession:
        title_candidates = primary_title_candidates = [succession["company"]]
    elif personnel_subject:
        title_candidates = primary_title_candidates = [personnel_subject]
    elif process_subject:
        primary_title_candidates = [process_subject]
    explicit_pair = personal_pair or qualified_pair or regulatory_pair
    if explicit_pair:
        title_candidates = list(explicit_pair)
        primary_title_candidates = list(explicit_pair)
    if corrected_target:
        title_candidates = [name for name in title_candidates if name != corrected_target[1]]
    structured_candidates: list[str] = []
    existing = item.metadata.get("companies")
    if isinstance(existing, str):
        structured_candidates.append(existing)
    elif isinstance(existing, list):
        structured_candidates.extend(str(value) for value in existing if str(value).strip())
    transaction_parties = item.metadata.get("transaction_parties")
    if isinstance(transaction_parties, str):
        structured_candidates.append(transaction_parties)
    elif isinstance(transaction_parties, list):
        structured_candidates.extend(
            str(value) for value in transaction_parties if str(value).strip()
        )
    snippet_candidates = _from_known_phrases(snippet)
    funding_investors = explicit_funding_investors(title, snippet)
    snippet_candidates.extend(funding_investors)
    snippet_candidates.extend(value for value in (recovered_target, recovered_recipient) if value and value not in primary_title_candidates)

    by_source = {
        "title": clean_company_candidates(title_candidates, limit=20),
        "structured": clean_company_candidates(
            dart_candidates + structured_candidates,
            limit=20,
        ),
        "snippet": clean_company_candidates(snippet_candidates, limit=20),
    }
    title_context_companies = set(by_source["title"])
    # Only direct headline-structure matches are trusted for particle conflict
    # cleanup. A permissive known-phrase match may retain ``회사에`` while
    # structured metadata correctly supplies ``회사``; treating the former as
    # trusted would drop both variants.
    trusted_title_companies = set(
        clean_company_candidates(primary_title_candidates, limit=20)
    )
    accepted_snippet = [
        company
        for company in by_source["snippet"]
        if company in {recovered_target, recovered_recipient, *funding_investors} or not _is_unlinked_background_company(
            company,
            title=title,
            snippet=snippet,
            title_companies=title_context_companies,
        )
    ]
    candidates = by_source["title"] + by_source["structured"] + accepted_snippet
    if succession:
        candidates = [succession["company"]]
    companies = _drop_conjunction_particle_variants(
        _drop_dative_particle_variants(clean_company_candidates(candidates, limit=20))
    )
    companies = [company for company in companies if not any(
        company.endswith(particle) and company[:-len(particle)] in companies
        for particle in ("까지", "마저", "도")
    )]
    companies = [company for company in companies if not (
        company.endswith("서") and company[:-1] in companies
    )]
    if tender_pair:
        companies = [company for company in companies if company != tender_pair[0] + "측"]
    if subsidiary_pair:
        # The geography is part of the observed subsidiary name, not a
        # second company. Retain unresolved evidence when no such name exists.
        companies = [company for company in companies if company not in OVERSEAS_SUBSIDIARY_COUNTRIES]
    companies = [
        company
        for company in companies
        if not any(
            f"{company}{particle}" in trusted_title_companies
            or any(company == f"{trusted}{particle}" for trusted in trusted_title_companies)
            for particle in ("으로부터", "로부터", "에게", "에서", "으로", "은", "는", "이", "가", "을", "를", "의", "에")
        )
    ]
    trusted_numeric_brands = _trusted_numeric_brands(title)
    companies = [
        company
        for company in companies
        if company not in NUMERIC_BRAND_NAMES or company in trusted_numeric_brands
    ]
    companies = [
        company
        for company in companies
        if not _is_transaction_adviser_only(
            company,
            title=title,
            snippet=snippet,
        )
    ]
    companies = [
        company for company in companies
        if is_plausible_transaction_entity(company, title=title, snippet=snippet)
        and (not personnel_subject or company == personnel_subject)
    ]
    if explicit_pair:
        companies = [name for name in companies if name in explicit_pair or name in by_source["structured"]]
    if corrected_target:
        companies = [name for name in companies if name != corrected_target[1]]
    provenance: dict[str, list[str]] = {}
    accepted_by_source = {
        "title": by_source["title"],
        "structured": by_source["structured"],
        "snippet": accepted_snippet,
    }
    for company in companies:
        sources = [
            source
            for source, source_companies in accepted_by_source.items()
            if company in source_companies
        ]
        provenance[company] = sources
    return {
        "companies": companies[:8],
        "provenance": {
            company: provenance.get(company, [])
            for company in companies[:8]
        },
        "candidates_by_source": by_source,
    }


def _remove_dart_schema_parties(item: NewsItem) -> None:
    """Quarantine leaked table labels while preserving independently named parties."""
    rejected = set(item.metadata.get("dart_rejected_schema_parties") or [])

    def parties(value):
        if isinstance(value, list):
            return [entry for entry in value if parties(entry) is not None]
        if isinstance(value, str) and is_dart_schema_label_value(value):
            rejected.add(value)
            return None
        return value

    for field in ("companies", "transaction_parties", "canonical_entities"):
        if field in item.metadata:
            item.metadata[field] = parties(item.metadata[field])
    for field in ("transaction_party_roles", "transaction_material_fields"):
        values = item.metadata.get(field)
        if not isinstance(values, dict):
            continue
        for role in list(values):
            if field == "transaction_material_fields" and role not in {
                "parties", "target", "buyer", "seller", "surviving_company", "dissolving_company",
            }:
                continue
            cleaned = parties(values[role])
            if cleaned:
                values[role] = cleaned
            else:
                values.pop(role)
    if rejected:
        item.metadata["dart_rejected_schema_parties"] = sorted(rejected)


def _bind_dart_merger_issuer_spelling(item: NewsItem) -> None:
    """Bind an issuer's exact acronym spelling inside its own merger filing.

    This is scoped official-ID evidence, not a general transliteration alias:
    both the issuer reference and a structured merger role must exist, and the
    complete company suffix must match after pronouncing only a Latin acronym.
    """
    if item.metadata.get("transaction_type") != "merger":
        return
    references = item.metadata.get("entity_refs")
    roles = item.metadata.get("transaction_party_roles")
    corp_code = str(item.metadata.get("corp_code") or "").strip()
    title_issuer = CORP_REPORT_RE.match(item.title)
    if not isinstance(references, list) or not isinstance(roles, dict) or not corp_code or not title_issuer:
        return
    official_id = f"dart:{corp_code}"
    issuer = next((
        reference for reference in references
        if isinstance(reference, dict)
        and reference.get("role") == "issuer"
        and reference.get("entity_id") == official_id
        and compact_entity_text(str(reference.get("name") or ""))
        == compact_entity_text(title_issuer.group(1))
    ), None)
    if issuer is None:
        return

    def spelling_key(value: str) -> str:
        name = clean_company_candidate(value)
        match = re.fullmatch(r"([A-Z]{2,6})([가-힣]{2,})", name)
        if match:
            return acronym_to_hangul(match[1]) + match[2]
        return name

    issuer_name = str(issuer["name"])
    issuer_key = spelling_key(issuer_name)
    for role in ("surviving_company", "dissolving_company"):
        candidates = roles.get(role) or []
        if isinstance(candidates, str):
            candidates = [candidates]
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, str) or candidate == issuer_name:
                continue
            if spelling_key(candidate) != issuer_key:
                continue
            existing = [
                reference for reference in references
                if isinstance(reference, dict)
                and compact_entity_text(str(reference.get("name") or ""))
                == compact_entity_text(candidate)
            ]
            if existing:
                continue
            references.append({
                **issuer,
                "name": candidate,
                "role": role,
                "identity_evidence": "dart_merger_issuer_exact_acronym_spelling",
            })


@lru_cache(maxsize=8192)
def proposed_stake_sale(title: str, snippet: str) -> tuple[str, str, str, str] | None:
    """One current, source-bound seller/issuer/stake/buyer assertion."""
    if "%" not in snippet or not re.search(r"매각|지분.{0,8}인수", title):
        return None
    claims = set()
    for match in re.finditer(
        r"(?<![가-힣A-Za-z0-9])(?P<seller>[가-힣A-Za-z0-9]{2,25}?)(?:은|는|이|가)\s+"
        r"(?P<target>[가-힣A-Za-z0-9]{2,25}?)(?:의)?\s+(?:보유\s*)?지분\s*"
        r"(?P<pct>\d+(?:\.\d+)?)%를\s+(?P<buyer>[가-힣A-Za-z0-9]{2,25})에(?:게)?\s*"
        r"매각하는\s*방안을\s*(?:논의|검토)하고\s*있(?:다|다고)", snippet,
    ):
        seller, target, buyer, pct = match["seller"], match["target"], match["buyer"], match["pct"]
        if (len({seller, target, buyer}) == 3 and seller in title and target in title
            and all(clean_company_candidate(v) for v in (seller, target, buyer)) and 0 < float(pct) <= 100):
            claims.add((seller, target, pct, buyer))
    return next(iter(claims)) if len(claims) == 1 else None


@lru_cache(maxsize=4096)
def project_stake_parties(title: str, snippet: str) -> tuple[str, str, str] | None:
    """Bind a project stake purchase to its project, rather than its exiting owner."""
    if "지분" not in title or "인수" not in title:
        return None
    match = re.match(
        r"^(?P<buyer>[가-힣A-Za-z0-9&]{2,30})[,，]?\s+"
        r"(?P<project>[가-힣]{2,8}\s+(?:해상풍력|육상풍력|태양광))\s+"
        r"(?:(?P<owner>[가-힣A-Za-z0-9&]{2,30})\s+)?지분(?:을|의)?\s*"
        r"(?:[\d,.]+\s*억(?:원)?(?:에)?\s*)?인수", title,
    )
    if not match:
        return None
    buyer, project, seller = match["buyer"], match["project"], match["owner"]
    purchase_verb = r"(?:인수|취득)(?:한다|했다|하기로\s*(?:했다|결정했다))(?=[.!?…\s]|$)"
    if seller:
        purchase = re.search(
            re.escape(buyer) + r"(?:은|는|이|가)\s+[^.!?…]{0,18}" + re.escape(project)
            + r"\s*(?:발전)?사업에\s*참여한\s+[^.!?…]{0,20}(?:파트너|합작사|주주)의\s*"
            + r"(?:보유\s*)?지분을\s*(?:전량\s*)?" + purchase_verb,
            snippet,
        )
        if not purchase:
            return None
    else:
        owners = re.findall(
            r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&]{2,30}?)(?:이|가)\s+보유한\s*지분은\s*"
            r"[\d.]+%[^.!?…]{0,45}" + re.escape(buyer) + r"(?:은|는|이|가)\s*이를\s*(?:전량\s*)?" + purchase_verb,
            snippet,
        )
        if len(set(owners)) != 1:
            return None
        seller = owners[0]
    if seller == buyer or not clean_company_candidate(buyer) or not clean_company_candidate(seller):
        return None
    return buyer, project, seller


_NAMED_PERSON_RE = re.compile(
    r"(?:배우|가수|탤런트|방송인|아나운서|공동\s*창업자(?:인|이자)?|창업자(?:인|이자)?)\s+([가-힣]{2,4}?)"
    r"(?=씨|[의이가은는과와를을도]\s|[의이가은는과와를을도]$|\s|$|[,.…])"
    r"|(?<![가-힣])([가-힣]{2,4}?)\s*(?:배우|씨)(?=[의이가은는과와를을도]|\s|[,.…'’\"”]|$)"
)


def named_people(text: str) -> set[str]:
    """Names the text itself calls an actor, entertainer or co-founder.

    11/27: "공동 창업자인 정우성의 사내이사 사임", "이정재 배우 개인의 이익" —
    a person can sell shares but is never the company sold, and never a
    related company on the card.
    """
    names = set()
    for match in _NAMED_PERSON_RE.finditer(text or ""):
        name = match.group(1) or match.group(2)
        if name and name not in {"전속", "소속", "주연", "조연", "신인", "여성", "남성", "해외", "국내"}:
            names.add(name)
    return names


def additive_particle_subject(name: str, title: str, snippet: str) -> str:
    """Read the additive particle off a headline subject the body names without it.

    11/27: "더플레이어스도 매각…팩텀PE 춘천 골프장 회수 막바지" means
    "더플레이어스(CC), too, is being sold"; the article body names only
    더플레이어스CC. The full form with 도 must be absent from the body, and
    the body must name one form of the bare name.
    """
    if not name.endswith("도") or len(name) < 4:
        return name
    bare = name[:-1]
    boundary = r"(?=$|[^가-힣A-Za-z0-9]|[은는이가을를의와과에])"
    if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}{boundary}", snippet):
        return name
    if not re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}\s+(?:매각|인수|매물|합병|팔)", title):
        return name
    forms = {match[1] for match in re.finditer(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(bare)}((?:[A-Z]{{1,4}}|컨트리클럽|골프클럽|골프장)?){boundary}", snippet)}
    return bare + next(iter(forms)) if len(forms) == 1 else name


def attach_companies(item: NewsItem) -> None:
    previous_roles = item.metadata.pop("_reviewed_acquisition_roles", None)
    if previous_roles and item.metadata.get("transaction_party_roles") == previous_roles:
        item.metadata.pop("transaction_party_roles")
        if item.metadata.get("transaction_parties") == previous_roles["buyer"] + previous_roles["target"]:
            item.metadata.pop("transaction_parties")
    previous = item.metadata.pop("acquisition_inquiry_parties", None)
    if isinstance(previous, list) and len(previous) == 2:
        actor, target = previous
        if item.metadata.get("transaction_party_roles") == {"buyer": [actor], "target": [target]}:
            item.metadata.pop("transaction_party_roles")
        if item.metadata.get("transaction_parties") == previous:
            item.metadata.pop("transaction_parties")
    if item.origin == "dart":
        _remove_dart_schema_parties(item)
        _bind_dart_merger_issuer_spelling(item)
    elif not item.metadata.get("transaction_party_roles") and (roles := ownership_headline_roles(item.title)):
        item.metadata["transaction_party_roles"] = roles
        item.metadata["transaction_parties"] = [name for names in roles.values() for name in names]
    elif project_stake := project_stake_parties(item.title, item.raw_snippet):
        buyer, project, seller = project_stake
        item.metadata["transaction_party_roles"] = {"buyer": [buyer], "target": [project], "seller": [seller]}
        item.metadata["transaction_parties"] = [buyer, project, seller]
    elif inquiry := acquisition_inquiry_evidence(item.title, item.raw_snippet):
        item.metadata["transaction_party_roles"] = {"buyer": [inquiry["actor"]], "target": [inquiry["target"]]}
        parties = [inquiry["actor"], inquiry["target"]]
        item.metadata["transaction_parties"] = parties
        item.metadata["acquisition_inquiry_parties"] = list(parties)
    elif sale := proposed_stake_sale(item.title, item.raw_snippet):
        seller, target, _, buyer = sale
        item.metadata["transaction_party_roles"] = {"seller": [seller], "target": [target], "buyer": [buyer]}
        item.metadata["transaction_parties"] = [seller, target, buyer]
    elif review := item.metadata.get("corporate_equity_review"):
        item.metadata["transaction_party_roles"] = {"target": [review["issuer"]]}
        item.metadata["transaction_parties"] = [review["issuer"]]
    elif subscription := voting_cap_subscription_evidence(item.title, item.raw_snippet):
        item.metadata["voting_cap_subscription_evidence"] = subscription
        item.metadata["transaction_party_roles"] = {"buyer": [subscription["buyer"]], "target": [subscription["target"]]}
        item.metadata["transaction_parties"] = [subscription["buyer"], subscription["target"]]
        item.metadata["transaction_type"] = "strategic-stake"
    rumor = subsidiary_sale_rumor_evidence(item.title, item.raw_snippet) if item.origin != 'dart' else {}
    if rumor:
        item.metadata['subsidiary_sale_rumor_evidence'] = rumor
        item.metadata['transaction_party_roles'] = {'target': [rumor['target']]}
        item.metadata['transaction_parties'] = [rumor['target']]
    primary_title = headline_primary_transaction_clause(item.title)
    if subject := executive_background_sale_target(item.title):
        item.metadata["transaction_party_roles"] = {"target": [subject]}
        item.metadata["transaction_parties"] = [subject]
    advised_subject = advised_current_sale_subject(item.title, item.raw_snippet) if item.origin != "dart" else ""
    if advised_subject:
        item.metadata["transaction_party_roles"] = {"target": [advised_subject]}
        item.metadata["transaction_parties"] = [advised_subject]
    paid_owner = paid_new_share_owner_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if paid_owner:
        item.metadata["paid_new_share_owner_evidence"] = paid_owner
        item.metadata["transaction_party_roles"] = {"investor": [paid_owner["buyer"]], "target": [paid_owner["target"]]}
        item.metadata["transaction_parties"] = [paid_owner["target"], paid_owner["buyer"]]
        item.metadata["transaction_type"] = "strategic-stake"
    tender = (current_subsidiary_tender_evidence(item.title, item.raw_snippet)
              or target_led_tender_evidence(item.title, item.raw_snippet)) if item.origin != "dart" else {}
    if tender:
        item.metadata["current_subsidiary_tender_evidence"] = tender
        item.metadata["transaction_party_roles"] = {"buyer": [tender["buyer"]], "target": [tender["target"]]}
        item.metadata["transaction_parties"] = [tender["buyer"], tender["target"]]
        item.metadata["transaction_type"] = "acquisition"
    participation = acquisition_participation_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    operator = funding_operator_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if participation:
        item.metadata["acquisition_participation_evidence"] = participation
        item.metadata["transaction_party_roles"] = {"investor": [participation["investor"]], "target": [participation["target"]]}
        item.metadata["transaction_parties"] = [participation["investor"], participation["target"]]
    if operator:
        item.metadata["funding_operator_evidence"] = operator
    if primary_title != item.title:
        item.metadata["event_evidence_snippet"] = primary_transaction_evidence_snippet(item.title, item.raw_snippet)
    statistics = ownership_statistics_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    portfolio_response = portfolio_finance_rebuttal_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    joint = joint_acquisition_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    portfolio_pair = portfolio_prefixed_acquisition_parties(item.title) if item.origin != "dart" else None
    response_target = issuer_tender_response_target(item.title, item.raw_snippet) if item.origin != "dart" else ""
    asset = scoped_asset_transaction_evidence(primary_title, item.raw_snippet) if item.origin != "dart" else {}
    if asset:
        item.metadata["scoped_asset_evidence"] = asset
    if statistics:
        item.metadata["ownership_statistics_evidence"] = statistics
        item.metadata["transaction_party_roles"] = {}
        item.metadata.pop("transaction_parties", None)
    elif portfolio_response:
        item.metadata["portfolio_finance_rebuttal_evidence"] = portfolio_response
        item.metadata["transaction_party_roles"] = {}
        item.metadata.pop("transaction_parties", None)
    elif joint:
        item.metadata["joint_acquisition_evidence"] = joint
        item.metadata["transaction_party_roles"] = {"buyer": joint["buyers"], "target": [joint["target"]]}
    elif portfolio_pair:
        item.metadata["transaction_party_roles"] = {"buyer": [portfolio_pair[0]], "target": [portfolio_pair[1]]}
    elif response_target:
        item.metadata["transaction_party_roles"] = {"target": [response_target]}
        item.metadata["issuer_tender_response_target"] = response_target
    elif asset and asset["kind"] != "business_unit_hint":
        item.metadata["transaction_party_roles"] = {
            **{role: [asset[role]] for role in ("buyer", "seller") if asset.get(role)},
            "target": [asset["asset"]],
        }
    if primary_title != item.title:
        item.metadata["primary_event_title"] = primary_title
    succession = governance_succession_evidence(primary_title, item.raw_snippet)
    if succession:
        item.metadata["governance_succession_evidence"] = succession
    engagement = shareholder_engagement_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if engagement:
        item.metadata["shareholder_engagement_evidence"] = engagement
        # The letter sender and recipient are not buyer/seller/target roles.
        item.metadata["transaction_party_roles"] = {}
        item.metadata.pop("transaction_parties", None)
    evidence = _extract_company_evidence(item)
    if roles := evidence.get("holder_sale_roles"):
        item.metadata["transaction_party_roles"] = roles
        item.metadata["transaction_parties"] = [name for names in roles.values() for name in names]
    if roles := evidence.get("filing_party_roles"):
        item.metadata["transaction_party_roles"] = roles
        item.metadata["_reviewed_acquisition_roles"] = roles
        item.metadata["transaction_parties"] = roles["buyer"] + roles["target"]
    people = named_people(item.title + " " + item.raw_snippet) if item.origin != "dart" else set()
    companies = list(dict.fromkeys(
        additive_particle_subject(company, item.title, item.raw_snippet) if item.origin != "dart" else company
        for company in evidence["companies"] if company not in people
    ))
    if companies:
        item.metadata["companies"] = companies
        item.metadata["company_provenance"] = evidence["provenance"]
    else:
        item.metadata.pop("companies", None)
        item.metadata.pop("company_provenance", None)
    item.metadata["company_candidates_by_source"] = evidence["candidates_by_source"]
    if item.origin != "dart" and not isinstance(
        item.metadata.get("transaction_party_roles"),
        dict,
    ):
        subsidiary_pair = named_overseas_subsidiary_parties(primary_title, item.raw_snippet)
        tender_pair = target_led_tender_parties(item.title, item.raw_snippet)
        personal_pair = personal_stake_transaction_parties(item.title, item.raw_snippet)
        qualified_pair = qualified_acquisition_parties(item.title)
        regulatory_pair = regulatory_acquisition_parties(primary_title, item.raw_snippet)
        corrected_target = corroborated_article_target(item.title, item.raw_snippet)
        editorial_subject = editorial_transaction_subject(item.title, item.raw_snippet)
        personnel_subject = headline_personnel_change_subject(primary_title)
        process_subject = headline_primary_transaction_target(primary_title, item.raw_snippet) or headline_sale_process_subject(primary_title)
        subsidiary_merger = named_subsidiary_merger_parties(primary_title, item.raw_snippet) or parent_absorption_parties(primary_title)
        unit_evidence = business_unit_transaction_evidence(primary_title, item.raw_snippet)
        funding_recipient = explicit_funding_recipient(item.title, item.raw_snippet) if re.search(r"투자\s*유치", item.title) else ""
        known_roles = _known_transaction_party_roles(
            primary_title, item.raw_snippet, set(companies),
        )
        if personnel_subject or succession:
            roles = {}
        elif funding_recipient:
            roles = {"target": [funding_recipient]}
            investors = explicit_funding_investors(item.title, item.raw_snippet)
            if investors:
                roles["investor"] = investors
        elif subsidiary_merger:
            roles = {"surviving_company": [subsidiary_merger[0]], "dissolving_company": [subsidiary_merger[1]]}
            item.metadata["transaction_parties"] = list(subsidiary_merger)
            item.metadata["transaction_type"] = "merger"
        elif known_roles:
            # A vetted transaction alias already binds the exact transferred
            # business across name/language variants. Keep that stronger
            # evidence ahead of the generic owner/unit parser.
            roles = known_roles
        elif regulatory_pair:
            roles = {"buyer": [regulatory_pair[0]], "target": [regulatory_pair[1]]}
            item.metadata["transaction_type"] = "acquisition"
            item.metadata["transaction_parties"] = list(regulatory_pair)
            item.metadata["regulatory_acquisition_subject"] = {
                "buyer": regulatory_pair[0], "target": regulatory_pair[1],
                "source": "explicit_shareholder_change_review_clause",
            }
        elif unit_evidence:
            item.metadata["business_unit_evidence"] = unit_evidence
            roles = {"seller": [str(unit_evidence["seller"])], "buyer": [str(unit_evidence["buyer"])], "target": [str(unit_evidence["display_asset"])]}
        elif tender_pair:
            roles = {"buyer": [tender_pair[0]], "target": [tender_pair[1]]}
        elif personal_pair:
            roles = {"buyer": [personal_pair[0]], "target": [personal_pair[1]]}
        elif process_subject:
            inferred = (_infer_news_transaction_party_roles(primary_title, item.raw_snippet, companies)
                        if re.search(r"공개\s*매수", primary_title) else {})
            # A target hint must not discard an explicit buyer-target pair.
            # Keep the pair only when it independently names this same target.
            roles = inferred if inferred.get("target") == [process_subject] else {"target": [process_subject]}
        elif qualified_pair:
            roles = {"buyer": [qualified_pair[0]], "target": [qualified_pair[1]]}
        elif corrected_target:
            roles = {"buyer": [corrected_target[0]], "target": [corrected_target[2]]}
            item.metadata["article_target_correction"] = {
                "headline_name": corrected_target[1], "evidenced_name": corrected_target[2],
                "source": "snippet_signed_share_acquisition",
            }
        elif subsidiary_pair:
            roles = {"buyer": [subsidiary_pair[0]], "target": [subsidiary_pair[1]]}
        elif editorial_subject:
            roles = {"target": [editorial_subject]}
        else:
            roles = _infer_news_transaction_party_roles(
                LEADING_BRACKET_RE.sub("", clean_html_text(primary_title)),
                clean_html_text(item.raw_snippet),
                companies,
            )
        if people and isinstance(roles, dict) and roles.get("target"):
            # A named actor or co-founder selling shares is a seller, not
            # the company sold (11/27 "정우성 지분 매각→…").
            targets = [value for value in roles["target"] if value not in people]
            roles = {**roles, "target": targets} if targets else {k: v for k, v in roles.items() if k != "target"}
        if roles:
            item.metadata["transaction_party_roles"] = roles
    resource = resource_asset_transaction(item.title, item.raw_snippet)
    if item.origin != "dart" and resource:
        # The parent is named in the article, but the unnamed subsidiary
        # owns the asset. Do not silently turn its parent into the seller.
        item.metadata["transaction_party_roles"] = {
            "buyer": [resource["buyer"]],
            "target": [resource["asset"]],
            "seller_parent": [resource["seller_parent"]],
        }
        item.metadata["asset"] = resource["asset"]
        item.metadata["target_country"] = resource["country"]


def resource_asset_transaction(title: str, snippet: str) -> dict[str, str]:
    """Extract a resource asset only with a named owner, basin and current deal.

    A generic overseas investment headline cannot establish an asset identity.
    Require the same resource type in the current title and the explicit
    acquisition sentence, plus a named basin in its immediate continuation.
    """

    lead = re.match(
        rf"^\s*(?:\[[^\]]+\]\s*)*(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
        r"(?:美|미국)\s+(?P<kind>셰일가스|셰일오일|유전|가스전)",
        title,
    )
    if not lead or any(term in title for term in ("지난해", "작년", "과거", "당시")):
        return {}
    buyer = clean_company_candidate(lead.group("buyer"))
    kind = lead.group("kind")
    ownership = re.search(
        rf"(?P<parent>{COMPANY_CORE})의\s+자회사가\s+보유한\s+{kind}\s*자산"
        r"(?:을|의)?\s*(?:지분\s*)?(?:100\s*%\s*)?인수"
        r"[^.!?。]{0,45}(?:본계약|계약)을?\s*체결했다(?=\s*(?:[.。]|$))",
        snippet,
    )
    if not buyer or not ownership:
        return {}
    prefix = re.split(r"[.!?。]", snippet[:ownership.start()])[-1]
    actors = re.findall(
        r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&.+㈜-]{2,40}?)(?:은|는|이|가)\s+",
        prefix,
    )
    buyer_names = {buyer}
    if buyer in {"포스코인터", "포스코인터내셔널"}:
        buyer_names.update({"포스코인터", "포스코인터내셔널"})
    # The acquisition sentence must explicitly name the headline buyer as
    # its actor. A headline alone cannot lend its buyer to another company's
    # contract in a following sentence or a later clause of this sentence.
    if not actors or actors[-1] not in buyer_names:
        return {}
    clause = prefix + snippet[ownership.start():ownership.end()]
    if any(term in clause for term in ("지난해", "작년", "과거", "당시")):
        return {}
    continuation = re.sub(r"^\s*[.。]\s*", "", snippet[ownership.end():]).strip()
    asset_sentence = re.split(r"[.!?。]", continuation, maxsplit=1)[0]
    if re.search(r"한편|반면|다른\s*(?:기업|회사|자산)|별도", asset_sentence):
        return {}
    # Accept only the immediately following asset/location description. A
    # later sentence about another producer cannot name this asset's basin.
    if not re.match(
        r"^(?:(?:인수\s*대상|해당\s*자산|이\s*자산)(?:은|는|이|가)?\s*|"
        r"(?:미국\s+)?[가-힣A-Za-z-]{2,30}(?:주\s+|\s+분지))",
        asset_sentence,
    ):
        return {}
    basin = re.search(
        r"(?P<name>[가-힣A-Za-z-]{2,30})\s+분지",
        asset_sentence[:150],
    )
    parent = clean_company_candidate(ownership.group("parent"))
    if not parent or not basin:
        return {}
    return {
        "buyer": buyer,
        "seller_parent": parent,
        "asset": f"{parent} 자회사 미국 {basin.group('name')} 분지 {kind} 자산",
        "country": "US",
    }


def _is_transaction_adviser_only(
    company: str,
    *,
    title: str,
    snippet: str,
) -> bool:
    """Exclude a named adviser from transaction-party identity."""

    escaped = re.escape(company)
    # Keep headline and snippet as separate clauses so an adviser at the end
    # of the headline cannot accidentally become the subject of an action at
    # the beginning of the snippet.
    text = f"{title}。{snippet}"
    leading_adviser_context = bool(
        re.search(
            rf"^\s*{escaped}\s*[,，].{{0,50}}"
            r"(?:매각|인수)?\s*(?:주관사|자문사|자문역)(?:로)?\s*"
            r"(?:선정|내정|선임)",
            title,
            flags=re.IGNORECASE,
        )
    )
    if leading_adviser_context:
        return True

    adviser_context = bool(
        re.search(
            rf"{escaped}(?:을|를|이|가|은|는)?\s*"
            r"(?:매각|인수)?\s*(?:주관사|자문사|자문역|주관)"
            r"|(?:매각|인수)?\s*(?:주관사|자문사|자문역|주관)(?:로|에)?\s*"
            rf"{escaped}(?:을|를|이|가|은|는)?",
            text,
            flags=re.IGNORECASE,
        )
    )
    if not adviser_context:
        return False
    transaction_role = bool(
        re.search(
            rf"{escaped}(?:이|가|은|는)?\s*[^.!?。…⋯]{{0,16}}"
            r"(?:경영권|회사|지분|주식|사업부)?[^.!?。…⋯]{0,8}"
            r"(?:인수|매입|매각|양도|취득)"
            rf"|{escaped}(?:을|를)\s*(?:인수|매입|매각|양도|취득)"
            rf"|{escaped}(?:에|에게)\s*.{{0,16}}(?:매각|양도)",
            text,
            flags=re.IGNORECASE,
        )
    )
    return not transaction_role


def announced_corporate_acquisition_parties(title: str) -> tuple[str, str] | None:
    """Read a current A-acquires-B headline, including a quoted/described B.

    Require a complete acquisition assertion and keep facility/asset objects
    out of this company pair. An acquisition in background or an acquisition
    plan does not become a confirmed announcement through this helper.
    """
    headline = LEADING_BRACKET_RE.sub("", clean_html_text(title)).strip()
    clauses = re.split(r"…|⋯|\.{3}", headline, maxsplit=1)
    if len(clauses) == 2 and not re.search(r"인수|매각|합병|공개매수", clauses[0]):
        headline = clauses[1].strip()
    headline = re.sub(r"^(?:美|英|日|中|獨|佛|加|豪|印)\s*|^(?:미|영|일|독)\s+", "", headline)
    amount = r"\d[\d,.]*\s*(?:조|억|만)\s*(?:원|달러|엔|유로|파운드)?\s*(?:에|규모로)?"
    descriptor = r"(?:(?:[가-힣A-Za-z0-9·]+\s+){0,4}(?:기업|회사|업체|스타트업)\s+|(?:포토레지스트|반도체소재|화학소재)\s+)?"
    # A location immediately before the acquiree qualifies the name. It
    # cannot stand in for a company or establish its legal domicile.
    agreement = re.search(r"인수(?:에)?\s*합의(?:했다|해)?\s*$",
                          re.split(r"[…⋯]|\.{3}", headline, maxsplit=1)[0])
    if agreement:
        if re.search(r"철회|결렬|취소|무산|부인|사실\s*무근|오보|반박|해지|번복|한때|과거|지난해|[?？]", headline):
            return None
        descriptor = (r"(?:(?:서울|부산|대구|인천|광주|대전|울산|세종|국내|한국|미국|일본|영국|독일)"
                      r"\s+(?:소재\s+)?)?" + descriptor)
    match = re.match(
        rf"^(?P<buyer>{COMPANY_CORE})\s*(?:[,，]\s*|\s+(?=[‘'\"“]))"
        rf"{descriptor}[‘'\"“]?(?P<target>{COMPANY_CORE})[’'\"”]?\s*"
        rf"(?:{amount}\s*)?인수(?P<tail>.*)$", headline, flags=re.I,
    )
    if not match:
        return None
    tail = match["tail"]
    reported_agreement = bool(agreement and re.match(r"^(?:에)?\s*합의", tail))
    if not reported_agreement and not re.match(r"^(?:\s*발표(?=$|[\s.…⋯,，])|한다(?=$|[\s.…⋯,，])|$|[.…⋯,，])", tail):
        return None
    if not reported_agreement and re.search(r"철회|취소|무산|부인|사실\s*무근|예정|계획|가능성|검토|추진", tail[:28]):
        return None
    buyer, target = (clean_company_candidate(match[key]) for key in ("buyer", "target"))
    if (not buyer or not target or buyer == target
            or target.endswith(("사업", "사업부", "사업부문", "공장", "건물", "데이터센터", "채무", "보증금"))
            or target in {"기업", "회사", "업체", "자회사", "계열사", "사업권", "잔액", "낙찰자"}
            or re.search(r"(?:에게|에|을|를|의)$", target)):
        return None
    if reported_agreement and (not all(is_plausible_transaction_entity(n) for n in (buyer, target))
                               or target in {"채권", "회사채", "사채", "전환사채", "전세금", "대출", "보험", "재고", "주택", "부동산", "물량", "미분양"}):
        return None
    return buyer, target


def _named_acquisition_pair(title: str) -> tuple[str, str] | None:
    """Return an explicit buyer/target pair from an acquisition headline.

    Global tech-deal headlines often put a role description before a quoted
    target, for example ``Anthropic, AI startup 'Decart AI' acquisition``.
    Korean observation headlines can instead lead with the target, for example
    ``HMM acquisition retry preparation by Dongwon``.  Recognize only that
    anchored preparation grammar so generic market commentary is unaffected.
    The generic company patterns either keep only the buyer or mistake ``AI``
    for the target.  Keep this recognizer title-anchored and require the
    acquisition action so ordinary company lists are unaffected.
    """

    announced = announced_corporate_acquisition_parties(title)
    if announced:
        return announced
    new_owner = re.match(
        rf"^[\"'‘’“”]*(?P<target>{COMPANY_CORE})\s+(?:새\s*주인|인수자)(?:에|은)\s+"
        rf"(?P<buyer>{COMPANY_CORE})(?=$|[\s.…⋯,:;!?‘’“”\[])",
        title,
        flags=re.IGNORECASE,
    )
    if new_owner:
        buyer = clean_company_candidate(new_owner.group("buyer"))
        target = clean_company_candidate(new_owner.group("target"))
        if buyer and target and buyer != target:
            return buyer, target

    target_led = re.match(
        rf"^[\"'‘’“”]*(?P<target>{COMPANY_CORE})\s+"
        r"인수(?:\s+재도전)?\s+(?:채비|준비)\s*"
        r"(?:에\s*)?(?:나서는|나선|하는|중인)\s+"
        rf"(?P<buyer>{COMPANY_CORE}?)(?=$|[\s.…⋯,:;!?‘’“”\[])",
        title,
        flags=re.IGNORECASE,
    )
    if target_led:
        buyer = clean_company_candidate(target_led.group("buyer"))
        target = clean_company_candidate(target_led.group("target"))
        if buyer and target and buyer != target:
            return buyer, target

    quoted_equity = re.match(
        rf"^[\"'‘’“”]*(?P<buyer>{COMPANY_CORE})[\"'’”]?\s*[,，]\s*"
        r"[^,，\"'‘’“”]{0,45}[\"'‘“]"
        rf"(?P<target>{COMPANY_CORE})[\"'’”]\s+"
        r"(?:지분|주식|경영권)\s*[^!?…]{0,40}?인수", title,
    )
    if quoted_equity:
        buyer = clean_company_candidate(quoted_equity.group("buyer"))
        target = clean_company_candidate(quoted_equity.group("target"))
        if buyer and target and buyer != target:
            return buyer, target

    match = re.match(
        rf"^[\"'‘’“”]*(?P<buyer>{COMPANY_CORE})[\"'’”]?\s*[,，]\s*"
        r"(?:\d[\d,.]*\s*(?:(?:조|억|만)\s*(?:원|달러|유로|파운드)?|원|달러|유로|파운드)\s*(?:에|규모(?:로)?)?\s*)?"
        r"(?:AI\s+(?:[가-힣A-Za-z0-9&.+-]+\s+){0,2}"
        r"(?:스타트업|기업|업체)\s+)?"
        rf"[\"'‘’“”]*(?P<target>{COMPANY_CORE})(?:\s+AI)?[\"'’”]?"
        r"\s*(?:(?:잔여|나머지|2차|최종)\s*(?:지분|주식)(?:을|를)?\s*)?"
        r"\s*(?:\d[\d,.]*\s*(?:조|억|만)?\s*원?(?:에|규모로)?\s*)?"
        r"인수(?:\s*(?:추진|협상|검토|합의|완료|계약|체결))?",
        title,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    raw_target = match.group("target")
    if re.search(r"(?:에게|에|을|를|의)$", raw_target):
        # ``Target, Buyer에 인수 완료`` is passive Korean grammar: the
        # title-leading company is the target, not the buyer.  Let the existing
        # passive-target logic handle it instead of emitting a reversed pair
        # and a particle-suffixed company candidate.
        return None
    buyer = clean_company_candidate(match.group("buyer"))
    target = clean_company_candidate(raw_target)
    if not buyer or not target or buyer == target:
        return None
    return buyer, target


def _shareholder_meeting_sale_target(title: str) -> str:
    """Return the company whose meeting advances a control-sale process."""

    match = re.search(
        rf"(?<![가-힣A-Za-z0-9&.㈜-])(?P<target>{COMPANY_CORE})\s+"
        r"(?:임시\s*)?(?:주주총회|주총).{0,60}?"
        r"(?:경영권\s*)?매각\s*(?:본격화|추진|안건|승인|결정)",
        title,
        flags=re.IGNORECASE,
    )
    if not match:
        return ""
    return clean_company_candidate(match.group("target"))


def _named_business_transaction_pair(title: str) -> tuple[str, str, str] | None:
    """Return subject, named counterparty/owner, and transaction direction."""

    # Seller-led carve-out grammar carries three distinct values (seller,
    # buyer and asset).  It cannot be represented safely by this two-party
    # helper; parsing it here used to retain the buyer's ``에`` particle as a
    # fake target company.  The dedicated helper below handles that grammar.
    if _seller_led_business_transfer(title):
        return None

    normalized = re.sub(
        r"^\s*(?:美|英|日|中|獨|佛|加|豪|印)\s*",
        "",
        title,
    )
    lead = re.match(
        rf"^[\"'‘’“”]*(?P<buyer>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        r"(?P<remainder>.+)$",
        normalized,
        flags=re.IGNORECASE,
    )
    if not lead:
        return None

    buyer = clean_company_candidate(lead.group("buyer"))
    remainder = lead.group("remainder").strip()

    merger = re.match(
        rf"{MERGER_DATE}[\"'‘’“”]*(?P<target>{COMPANY_CORE})\s*[\"'’”]?\s*"
        r"(?:무증자\s+)?"
        r"(?P<action>흡수합병|합병)",
        remainder,
        flags=re.IGNORECASE,
    )
    raw_target = merger.group("target") if merger else ""
    action = merger.group("action") if merger else ""

    if not raw_target:
        quoted_asset = re.search(
            r"[\"'‘“](?P<asset>[^\"'’”]{2,70}?"
            r"(?:사업부문|사업부|영업부문|사업))[\"'’”]\s*"
            r"(?:\d[\d,.]*(?:조|억|만)?(?:원|달러)?(?:에|으로)?\s*)?"
            r"(?P<action>인수|매각)",
            remainder,
            flags=re.IGNORECASE,
        )
        direct_asset = re.match(
            r"(?P<asset>[가-힣A-Za-z0-9&.+㈜\- ]{2,70}?"
            r"(?:사업부문|사업부|영업부문|사업))\s*"
            r"(?:\d[\d,.]*(?:조|억|만)?(?:원|달러)?(?:에|으로)?\s*)?"
            r"(?P<action>인수|매각)",
            remainder,
            flags=re.IGNORECASE,
        )
        asset_match = quoted_asset or direct_asset
        if asset_match:
            raw_target = asset_match.group("asset").strip().split()[0]
            action = asset_match.group("action")

    if raw_target.lower() in {
        "ai",
        "게임",
        "로봇",
        "방산",
        "모빌리티",
        "플랫폼",
        "반도체",
        "자동차",
    }:
        return None

    target = clean_company_candidate(raw_target)
    if not buyer or not target or not action or buyer == target:
        return None
    if action == "흡수합병":
        from newsclipper.transaction_pairs import verified_target_name
        target = verified_target_name(buyer, target) or target
    return buyer, target, action


def _seller_led_business_transfer(title: str) -> tuple[str, str, str] | None:
    """Return seller, buyer and asset from ``A, B에 사업부 매각`` grammar."""

    normalized = re.sub(
        r"^\s*(?:美|英|日|中|獨|佛|加|豪|印)\s*",
        "",
        title,
    )
    match = re.match(
        rf"^[\"'‘’“”]*(?P<seller>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        r"[\"'‘’“”]*(?P<buyer>[가-힣A-Za-z0-9&.+㈜\- ]{2,50}?)"
        r"[\"'’”]?(?:에게|에)\s+"
        r"(?P<asset>[가-힣A-Za-z0-9&.+㈜\- ]{2,70}?"
        r"(?:사업부문|사업부|영업부문|사업))"
        r"(?:를|을)?\s*"
        r"(?:넘긴다|넘기기로|양도한다|매각(?:한다)?)"
        r"(?=$|[\s.…,:;!?\"'’”\[])",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        return None

    seller = clean_company_candidate(match.group("seller"))
    buyer = clean_company_candidate(match.group("buyer"))
    asset = re.sub(r"\s+", " ", match.group("asset")).strip()
    if not seller or not buyer or seller == buyer or not asset:
        return None
    return seller, buyer, asset


def _internal_business_unit_transfer(
    title: str,
) -> tuple[str, str, str] | None:
    """Return seller, recipient and asset from a named intra-group transfer.

    Headlines such as ``현대로템 일원화…현대위아 특수사업부 연내 이관``
    do not use the usual comma-led sale grammar.  Requiring both the
    consolidation phrase and a named operating unit keeps ordinary corporate
    reorganisation commentary outside this path.
    """

    normalized = re.sub(
        r"^\s*(?:美|英|日|中|獨|佛|加|豪|印)\s*",
        "",
        title,
    )
    match = re.search(
        rf"(?P<buyer>{COMPANY_CORE})\s+일원화"
        r"\s*(?:…|⋯|\.{3}|[,，:;\-–—])\s*"
        rf"(?P<seller>{COMPANY_CORE})\s+"
        r"(?P<asset>[가-힣A-Za-z0-9&.+㈜\- ]{2,70}?"
        r"(?:사업부문|사업부|영업부문))"
        r"(?:를|을)?\s*(?:연내\s*)?이관"
        r"(?=$|[\s.…,:;!?\"'’”\[])",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        return None

    seller = clean_company_candidate(match.group("seller"))
    buyer = clean_company_candidate(match.group("buyer"))
    asset = re.sub(r"\s+", " ", match.group("asset")).strip()
    if not seller or not buyer or seller == buyer or not asset:
        return None
    return seller, buyer, asset


def _infer_news_transaction_party_roles(
    title: str,
    snippet: str,
    companies: list[str],
) -> dict[str, list[str]]:
    company_set = set(companies)

    control_sale_pair = headline_control_sale_parties(title)
    if control_sale_pair and set(control_sale_pair).issubset(company_set):
        return {"buyer": [control_sale_pair[0]], "target": [control_sale_pair[1]]}

    recovered_target = evidence_transaction_target(title, snippet)
    if recovered_target and recovered_target in company_set:
        return {"target": [recovered_target]}

    contextual_target = headline_reported_transaction_target(title) or headline_acquisition_financing_target(title)
    if contextual_target and contextual_target in company_set:
        return {"target": [contextual_target]}

    equity_pair = headline_equity_parties(title)
    if equity_pair and set(equity_pair).issubset(company_set):
        return {"buyer": [equity_pair[0]], "target": [equity_pair[1]]}
    disposal_target = headline_share_disposal_target(title)
    if disposal_target and disposal_target in company_set:
        return {"target": [disposal_target]}
    sale_target = headline_sale_process_target(title)
    if sale_target and sale_target in company_set:
        return {"target": [sale_target]}

    known_roles = _known_transaction_party_roles(title, snippet, company_set)
    if known_roles:
        return known_roles

    meeting_sale_target = _shareholder_meeting_sale_target(title)
    if meeting_sale_target and meeting_sale_target in company_set:
        return {"target": [meeting_sale_target]}

    tender_offer = re.match(
        rf"^[\"'‘’“”]*(?P<buyer>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        rf"[\"'‘’“”]*(?P<target>{COMPANY_CORE})[\"'’”]?\s+"
        r"(?:보통주\s+|주식\s+|지분\s+)?"
        r"(?:\d{1,3}(?:\.\d+)?\s*%\s*)?공개매수",
        title,
        flags=re.IGNORECASE,
    )
    if tender_offer:
        trailing = title[tender_offer.end() :]
        is_market_reaction = bool(
            re.match(
                r"\s*(?:소식|보도|기대감?|영향)\s*(?:에|으로)?",
                trailing,
                flags=re.IGNORECASE,
            )
        )
        if not is_market_reaction:
            buyer = clean_company_candidate(tender_offer.group("buyer"))
            target = clean_company_candidate(tender_offer.group("target"))
            if buyer in company_set and target in company_set and buyer != target:
                return {"buyer": [buyer], "target": [target]}

    acquisition = re.match(
        rf"^[\"'‘’“”]*(?P<buyer>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        rf"[\"'‘’“”]*(?P<target>{COMPANY_NAME})[\"'’”]?\s+품는다",
        title,
        flags=re.IGNORECASE,
    )
    if acquisition:
        buyer = clean_company_candidate(acquisition.group("buyer"))
        target = clean_company_candidate(acquisition.group("target"))
        if buyer in company_set and target in company_set:
            return {"buyer": [buyer], "target": [target]}

    named_pair = _named_acquisition_pair(title)
    if named_pair:
        buyer, target = named_pair
        if buyer in company_set and target in company_set:
            return {"buyer": [buyer], "target": [target]}

    seller_led_transfer = _seller_led_business_transfer(title)
    if seller_led_transfer:
        seller, buyer, asset = seller_led_transfer
        if seller in company_set and buyer in company_set:
            return {
                "seller": [seller],
                "buyer": [buyer],
                "target": [asset],
            }

    internal_transfer = _internal_business_unit_transfer(title)
    if internal_transfer:
        seller, buyer, asset = internal_transfer
        if seller in company_set and buyer in company_set:
            return {
                "seller": [seller],
                "buyer": [buyer],
                "target": [asset],
            }

    business_pair = _named_business_transaction_pair(title)
    if business_pair:
        subject, target, action = business_pair
        if subject in company_set and target in company_set:
            if action == "매각":
                return {"seller": [subject], "target": [target]}
            if action == "흡수합병":
                return {
                    "surviving_company": [subject],
                    "dissolving_company": [target],
                }
            if action == "합병":
                return {"merger_party": [target]}
            return {"buyer": [subject], "target": [target]}

    sale_launch = re.match(
        rf"^[\"'‘’“”]*(?P<target>{COMPANY_NAME})[\"'’”]?\s+"
        r"(?:재매각|매각)\s*(?:시동|착수|재개|본격화)",
        title,
        flags=re.IGNORECASE,
    )
    if sale_launch:
        target = clean_company_candidate(sale_launch.group("target"))
        seller_match = re.search(
            r"(?P<seller>[가-힣A-Za-z0-9&.㈜-]{2,40}?)"
            r"(?:은|는|이|가)\s+매각\s+주관사",
            snippet,
            flags=re.IGNORECASE,
        )
        seller = (
            clean_company_candidate(seller_match.group("seller"))
            if seller_match
            else ""
        )
        roles: dict[str, list[str]] = {}
        if seller in company_set and seller != target:
            roles["seller"] = [seller]
        if target in company_set:
            roles["target"] = [target]
        if roles:
            return roles

    business_transfer = re.match(
        r"^(?:[\"'‘’“”][^\"'‘’“”]{2,60}[\"'‘’“”]\s*)?"
        rf"(?P<seller>{COMPANY_NAME})\s*[,，]\s*"
        rf"(?P<buyer>{COMPANY_NAME})(?:에|에게)\s+"
        r"(?P<asset>[가-힣A-Za-z0-9&.㈜\- ]{2,60}?"
        r"(?:사업부문|사업부|영업부문))"
        r"(?:를|을)?\s*(?:넘긴다|넘기기로|양도한다|매각한다)",
        title,
        flags=re.IGNORECASE,
    )
    if business_transfer:
        seller = clean_company_candidate(business_transfer.group("seller"))
        buyer = clean_company_candidate(business_transfer.group("buyer"))
        asset = re.sub(r"\s+", " ", business_transfer.group("asset")).strip()
        if seller in company_set and buyer in company_set:
            return {
                "seller": [seller],
                "buyer": [buyer],
                "target": [asset],
            }
    return {}


def _known_transaction_parties(title: str, snippet: str) -> list[str]:
    """Return parties for two narrowly identified Aug. 12 transactions.

    These headlines alternate between a brand and its legal owner, or between
    seller-led and buyer-led descriptions of a carve-out.  Requiring the
    transaction-specific target/asset and a current action keeps background
    snippets and similarly named advisers from becoming deal parties.
    """

    title_compact = _compact_identity_text(title)
    evidence_compact = _compact_identity_text(f"{title} {snippet}")
    result: list[str] = []

    if _is_current_hanwha_austal_title(title_compact):
        result.extend(("한화", "오스탈USA"))
    if _is_current_lotte_rental_tpg_title(title_compact):
        result.extend(("롯데", "롯데렌탈", "TPG"))

    if _is_current_norang_sale_title(title_compact):
        if "노랑통닭" in evidence_compact:
            result.append("노랑통닭")
        if "노랑푸드" in evidence_compact:
            result.append("노랑푸드")

    if _is_current_hline_coal_transfer_title(title_compact, evidence_compact):
        result.extend(("에이치라인해운", "SW해운"))
    if _is_current_coffeebay_business_transfer(title_compact, evidence_compact):
        result.extend(("페트리코", "커피베이"))
    return result


def _known_transaction_party_roles(
    title: str,
    snippet: str,
    company_set: set[str],
) -> dict[str, list[str]]:
    title_compact = _compact_identity_text(title)
    evidence_compact = _compact_identity_text(f"{title} {snippet}")

    if (
        _is_current_hanwha_austal_title(title_compact)
        and {"한화", "오스탈USA"}.issubset(company_set)
    ):
        return {"buyer": ["한화"], "target": ["오스탈USA"]}
    if (
        _is_current_lotte_rental_tpg_title(title_compact)
        and {"롯데렌탈", "TPG"}.issubset(company_set)
    ):
        roles: dict[str, list[str]] = {
            "buyer": ["TPG"],
            "target": ["롯데렌탈"],
        }
        if "롯데" in company_set:
            roles["seller"] = ["롯데"]
        return roles

    if _is_current_norang_sale_title(title_compact):
        roles: dict[str, list[str]] = {}
        if "노랑통닭" in company_set:
            roles["target"] = ["노랑통닭"]
            if "노랑푸드" in company_set:
                roles["seller"] = ["노랑푸드"]
        elif "노랑푸드" in company_set:
            roles["target"] = ["노랑푸드"]
        if roles:
            return roles

    if (
        _is_current_hline_coal_transfer_title(title_compact, evidence_compact)
        and {"에이치라인해운", "SW해운"}.issubset(company_set)
    ):
        return {
            "seller": ["에이치라인해운"],
            "buyer": ["SW해운"],
            "target": ["석탄 수송 사업부"],
        }
    if (
        _is_current_coffeebay_business_transfer(title_compact, evidence_compact)
        and {"페트리코", "커피베이"}.issubset(company_set)
    ):
        return {"buyer": ["페트리코"], "target": ["커피베이"]}
    return {}


def _is_current_hanwha_austal_title(title_compact: str) -> bool:
    return (
        "한화" in title_compact
        and any(term in title_compact for term in ("오스탈usa", "austalusa"))
        and any(term in title_compact for term in ("인수", "매입", "취득"))
    )


def _is_current_lotte_rental_tpg_title(title_compact: str) -> bool:
    return (
        "롯데렌탈" in title_compact
        and "tpg" in title_compact
        and any(term in title_compact for term in ("매각", "인수", "본계약", "계약체결"))
    )


def _is_current_norang_sale_title(title_compact: str) -> bool:
    has_target = "노랑통닭" in title_compact or (
        "노랑푸드" in title_compact
        and any(term in title_compact for term in ("재매각", "bda파트너스", "주관사"))
    )
    return has_target and any(
        term in title_compact
        for term in ("재매각", "매각재추진", "매각시동", "매각착수", "새주인")
    )


def _is_current_hline_coal_transfer_title(
    title_compact: str,
    evidence_compact: str,
) -> bool:
    has_seller = any(
        term in title_compact
        for term in ("에이치라인해운", "h라인해운", "hline해운", "hlineshipping")
    )
    has_buyer = any(
        term in evidence_compact
        for term in ("sw해운", "에스더블유해운", "swshipping")
    )
    has_asset = "석탄" in title_compact and any(
        term in title_compact for term in ("수송사업", "운송사업", "전용선사업")
    )
    has_action = any(
        term in title_compact
        for term in ("인수", "매각", "양도", "양수", "넘긴", "넘기", "이전")
    )
    return has_seller and has_buyer and has_asset and has_action


def _is_current_coffeebay_business_transfer(
    title_compact: str,
    evidence_compact: str,
) -> bool:
    if not all(term in title_compact for term in ("페트리코", "커피베이")):
        return False
    if not any(term in title_compact for term in ("인수", "양수", "취득")):
        return False
    return any(
        term in evidence_compact
        for term in (
            "가맹사업",
            "영업권",
            "운영조직",
            "포괄양수",
            "자산일체",
            "사업자산",
            "가맹점계약",
            "커피베이법인",
        )
    )


def _compact_identity_text(value: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]+", "", str(value or "").lower())


def _is_unlinked_background_company(
    company: str,
    *,
    title: str,
    snippet: str,
    title_companies: set[str],
) -> bool:
    """Reject a snippet-only party that cannot be tied to the headline deal.

    Search snippets can append another transaction without an explicit
    ``앞서``/``과거`` lead-in.  Treating every company in that appended clause
    as a current party pollutes the semantic event identity and can merge two
    otherwise unrelated cards.  A snippet-only company is therefore retained
    only when its clause names a headline company or completes the same
    concrete milestone as the headline.
    """

    if not snippet or not title_companies:
        return False
    clauses = [
        clause.strip()
        for clause in re.split(r"(?<=[.!?？])\s+|(?:…|⋯)", snippet)
        if clause.strip()
    ]
    company_clauses = [
        clause for clause in clauses if company.lower() in clause.lower()
    ]
    if not company_clauses:
        return False
    background_lead = re.compile(
        r"^\s*(?:앞서|과거|이전|지난해|종전|한편|반면|비교하면|예컨대|"
        r"비교\s+사례|다른\s+사례로)",
        flags=re.IGNORECASE,
    )
    background_milestone = re.compile(
        r"(?:우선협상대상자|우협|양해각서|mou|본계약|계약\s*체결|"
        r"인수\s*완료|매각\s*완료|거래\s*종결)",
        flags=re.IGNORECASE,
    )
    title_milestones = _transaction_milestone_kinds(title)
    for clause in company_clauses:
        links_title = any(
            title_company.lower() in clause.lower()
            for title_company in title_companies
        )
        if links_title:
            return False
        if background_lead.search(clause):
            continue
        if _snippet_company_has_current_transaction_role(
            company,
            title=title,
            clause=clause,
        ):
            return False
        if background_milestone.search(clause):
            if title_milestones.intersection(
                _transaction_milestone_kinds(clause)
            ):
                # The snippet is completing the current headline with a newly
                # named counterparty at the same milestone, not describing a
                # separate historical deal.
                return False
            continue
        # No explicit background marker does not prove that this is the
        # headline transaction. Search-result snippets frequently concatenate
        # a second deal as an unmarked sentence, so keep scanning and reject
        # the company unless another clause supplies a trusted link.
    return True


def _snippet_company_has_current_transaction_role(
    company: str,
    *,
    title: str,
    clause: str,
) -> bool:
    """Recognize a narrow legal-role continuation of the headline deal."""

    if not re.search(
        r"(?:최대주주\s*변경|주식양수도|경영권|"
        r"(?:인수|매각|합병).{0,16}(?:본계약|계약\s*체결))",
        title,
        flags=re.IGNORECASE,
    ):
        return False
    escaped = re.escape(company)
    role_patterns = (
        rf"{escaped}(?:에게|에)\s*.{{0,20}}(?:주식|지분|경영권)"
        r".{0,16}(?:양도|매각|이전)",
        rf"{escaped}(?:으로부터|로부터)\s*.{{0,20}}"
        r"(?:주식|지분|경영권).{0,16}(?:양수|인수|취득)",
        rf"{escaped}(?:이|가|은|는)?\s*.{{0,16}}"
        r"(?:양수인|양도인|매수인|매도인|인수자|매각자)",
    )
    return any(
        re.search(pattern, clause, flags=re.IGNORECASE)
        for pattern in role_patterns
    )


def _transaction_milestone_kinds(text: str) -> set[str]:
    patterns = {
        "preferred-bidder": r"(?:우선협상대상자|우협)",
        "mou": r"(?:양해각서|mou)",
        "signed": r"(?:본계약|계약\s*체결)",
        "completed": r"(?:인수\s*완료|매각\s*완료|거래\s*종결)",
    }
    lowered = str(text or "").lower()
    return {
        kind
        for kind, pattern in patterns.items()
        if re.search(pattern, lowered, flags=re.IGNORECASE)
    }


@lru_cache(maxsize=2)
def _compiled_company_patterns(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    """Keep the two immutable company-pattern lists outside re's evicting cache."""
    return tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)


def _from_title(title: str) -> list[str]:
    title = re.sub(
        r"^\s*(?:美|英|日|中|獨|佛|加|豪|印)\s*",
        "",
        title,
    )
    candidates: list[str] = []
    personnel_subject = headline_personnel_change_subject(title)
    if personnel_subject:
        return [personnel_subject]
    # A named bilateral M&A headline is usable even when the article only
    # discusses the coming negotiation deadline, rather than a sale verb.
    bilateral = re.search(
        rf"(?<![가-힣A-Za-z0-9])(?P<first>{COMPANY_CORE})\s*[-·]\s*"
        rf"(?P<second>{COMPANY_CORE})\s+M&A", title, flags=re.IGNORECASE,
    )
    if bilateral:
        candidates.extend((bilateral.group("first"), bilateral.group("second")))

    # A truncated feed headline can omit the amount and ``투자 유치`` suffix
    # while still exposing the legal investee immediately before its round:
    # ``..., ㈜Tionlab Therapeutics Series A...``.  The legal marker plus a
    # concrete round is strong enough to outrank prose such as ``first`` before
    # the comma, which otherwise becomes the apparent company.
    legal_marker_funding = re.search(
        rf"(?:㈜|\(주\)|주식회사\s+)(?P<subject>{COMPANY_CORE})\s+"
        r"(?:시리즈\s*[A-E]|Series\s*[A-E]|프리\s*[A-E]|Pre-?\s*[A-E]|시드)\b",
        title,
        flags=re.IGNORECASE,
    )
    if legal_marker_funding:
        return [legal_marker_funding.group("subject")]

    # A quoted amount-and-raise phrase directly after the investee keeps its
    # name as the recipient: ``연구소기업 큐어버스 '230억 투자유치'…``.
    quoted_raise = re.search(
        rf"(?<![가-힣A-Za-z0-9])(?P<subject>{COMPANY_CORE})\s+[\"'‘“]\s*\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*"
        r"(?:규모(?:의)?\s*)?(?:(?:프리\s*-?\s*ipo|pre-?\s*ipo|시리즈\s*[a-f]|프리\s*-?\s*[a-f]|시드)\s*)?"
        r"투자\s*유치\s*[\"'’”]",
        title,
        flags=re.IGNORECASE,
    )
    if quoted_raise:
        return [quoted_raise.group("subject")]

    # Product-led funding coverage can place a database or technology list
    # before an ellipsis and the actual investee immediately after it:
    # ``graph/vector/relational DB in one engine...GraphAI, KRW17bn Series A``.
    # Returning the post-ellipsis subject prevents product words such as
    # ``graph`` from outranking the investee in funding identity.
    product_led_funding = re.search(
        rf"(?:…|⋯|\.{{3}})\s*"
        rf"(?P<subject>{FUNDING_COMPANY_NAME})\s*[,，]\s*"
        r"\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*"
        r"(?:규모\s*)?(?:시리즈\s*[A-E]|Series\s*[A-E]|"
        r"프리\s*[A-E]|Pre-?\s*[A-E]|시드)\b",
        title,
        flags=re.IGNORECASE,
    )
    if product_led_funding:
        return [product_led_funding.group("subject")]

    sector_led_subject = re.match(
        rf"^(?:LCC|저가항공)\s+({COMPANY_CORE})(?=\s*[,，])",
        title,
        flags=re.IGNORECASE,
    )
    if sector_led_subject:
        candidates.append(sector_led_subject.group(1))

    rhetorical_subject = re.match(
        rf"^(?:기로에\s+선|갈림길에\s+선|시험대에\s+선)\s+"
        rf"({COMPANY_CORE})(?=\s*[,，])",
        title,
        flags=re.IGNORECASE,
    )
    if rhetorical_subject:
        candidates.append(rhetorical_subject.group(1))

    executive_subject = re.match(
        rf"^(?:[가-힣]{{2,4}}\s+)?({COMPANY_CORE})\s+"
        r"(?:회장|부회장|대표이사|대표|사장)\b",
        title,
        flags=re.IGNORECASE,
    )
    if executive_subject:
        candidates.append(executive_subject.group(1))

    quoted_transaction_statement = re.match(
        rf"^({COMPANY_CORE})\s+[\"'‘“]"
        r"(?P<statement>[^\"'’”]{2,140})[\"'’”]",
        title,
        flags=re.IGNORECASE,
    )
    if quoted_transaction_statement:
        statement = quoted_transaction_statement.group("statement")
        if (
            re.search(r"(?:경영권\s*)?인수", statement, flags=re.IGNORECASE)
            and re.search(
                r"(?:지분.{0,10})?전략적\s*(?:지분\s*)?투자",
                statement,
                flags=re.IGNORECASE,
            )
        ):
            # In quote-led corporate statements, the reporting company can sit
            # immediately before the opening quote instead of a comma. Keep
            # this narrow to a transaction denial/SI statement so ordinary
            # quoted speakers (officials, unions, ministries) are not promoted.
            candidates.append(quoted_transaction_statement.group(1))

    # A quoted product or sector description often precedes the real company
    # name in funding headlines: "'바이오항공유 원료' 그린다, 49억 ...".
    # Treat only the short token immediately before the headline delimiter as
    # the company; the quoted description itself is not an entity.
    quoted_descriptor = re.match(
        rf"^[\"'‘’“”][^\"'‘’“”]{{2,60}}[\"'‘’“”]\s*({COMPANY_CORE})"
        r"(?=\s*[,，:·\-–—])",
        title,
        flags=re.IGNORECASE,
    )
    if quoted_descriptor:
        candidates.append(quoted_descriptor.group(1))

    meeting_sale_target = _shareholder_meeting_sale_target(title)
    if meeting_sale_target:
        candidates.append(meeting_sale_target)

    # 기사 제목의 첫 주체는 가장 신뢰도가 높다. 긴 설명형 선두 문구는
    # 그대로 회사로 보지 않고, "스타트업 인피니티"처럼 역할 뒤의
    # 마지막 토큰만 취한다.
    leading = re.match(
        rf"^[\"'‘’“”]*({COMPANY_NAME})(?=\s*[\"'’”]?\s*[,，:·\-–—])",
        title,
        flags=re.IGNORECASE,
    )
    if leading:
        candidates.append(leading.group(1))

    named_acquisition = re.match(
        rf"^[\"'‘’“”]*(?P<buyer>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        rf"[\"'‘’“”]*(?P<target>{COMPANY_NAME})[\"'’”]?\s+품는다",
        title,
        flags=re.IGNORECASE,
    )
    if named_acquisition:
        candidates.extend(
            [
                named_acquisition.group("buyer"),
                named_acquisition.group("target"),
            ]
        )

    named_pair = _named_acquisition_pair(title)
    if named_pair:
        candidates.extend(named_pair)

    seller_led_transfer = _seller_led_business_transfer(title)
    if seller_led_transfer:
        candidates.extend(seller_led_transfer[:2])

    internal_transfer = _internal_business_unit_transfer(title)
    if internal_transfer:
        candidates.extend(internal_transfer[:2])

    business_pair = _named_business_transaction_pair(title)
    if business_pair:
        candidates.extend(business_pair[:2])

    sale_launch_target = re.match(
        rf"^[\"'‘’“”]*(?P<target>{COMPANY_NAME})[\"'’”]?\s+"
        r"(?:재매각|매각)\s*(?:시동|착수|재개|본격화)",
        title,
        flags=re.IGNORECASE,
    )
    if sale_launch_target:
        candidates.append(sale_launch_target.group("target"))

    # Feature-style sale headlines can lead with a quoted customer/product
    # description and place the actual target after ``매물로…``.  Recover the
    # named target next to the sale-process phrase; the quoted background must
    # not become the transaction entity (or determine deal geography).
    post_ellipsis_sale_target = re.search(
        rf"(?:매물로\s*)?(?:…|⋯|\.{{3}})\s*"
        rf"(?P<target>{COMPANY_NAME})\s+새\s*주인\s*"
        r"(?:찾(?:는|는다|기)|후보|물색)",
        title,
        flags=re.IGNORECASE,
    )
    if post_ellipsis_sale_target:
        candidates.append(post_ellipsis_sale_target.group("target"))

    business_transfer = re.match(
        r"^(?:[\"'‘’“”][^\"'‘’“”]{2,60}[\"'‘’“”]\s*)?"
        rf"(?P<seller>{COMPANY_NAME})\s*[,，]\s*"
        rf"(?P<buyer>{COMPANY_NAME})(?:에|에게)\s+"
        r"[가-힣A-Za-z0-9&.㈜\- ]{2,60}?"
        r"(?:사업부문|사업부|영업부문)(?:를|을)?\s*"
        r"(?:넘긴다|넘기기로|양도한다|매각한다)",
        title,
        flags=re.IGNORECASE,
    )
    if business_transfer:
        candidates.extend(
            [
                business_transfer.group("seller"),
                business_transfer.group("buyer"),
            ]
        )

    # Control-transfer headlines often state the acquirer first and then the
    # target whose largest shareholder it will become: ``그래피, 레이 최대주주
    # 오른다``.  The generic transaction patterns below see only the leading
    # company because the target is not immediately followed by ``인수``.
    # Keep this deliberately title-anchored and require an explicit largest-
    # shareholder transition so ordinary ``A, B`` headlines are unaffected.
    largest_shareholder_relation = re.match(
        rf"^[\"'‘’“”]*(?P<first>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        rf"[\"'‘’“”]*(?P<second>{COMPANY_NAME})[\"'’”]?\s+"
        r"(?:의\s+)?최대주주(?:로)?\s*"
        r"(?:오른다|올랐다|오를\s+예정|등극(?:한다|했다|할\s+예정)?|"
        r"변경(?:된다|됐다|될\s+예정)?|된다)",
        title,
        flags=re.IGNORECASE,
    )
    if largest_shareholder_relation:
        candidates.extend(
            [
                largest_shareholder_relation.group("first"),
                largest_shareholder_relation.group("second"),
            ]
        )
    # The same control change is also written target-first: ``레이, 최대주주
    # 그래피로 변경 예정``.  Capture both sides so the news article can join
    # the buyer filing instead of falling back to a URL-only event ID.
    inverse_largest_shareholder_relation = re.match(
        rf"^[\"'‘’“”]*(?P<target>{COMPANY_NAME})[\"'’”]?\s*[,，]\s*"
        r"최대주주(?:가|는|를)?\s*"
        rf"[\"'‘’“”]*(?P<buyer>{COMPANY_NAME})[\"'’”]?(?:으)?로\s*"
        r"변경(?:\s*예정|된다|됐다|될\s+예정)?",
        title,
        flags=re.IGNORECASE,
    )
    if inverse_largest_shareholder_relation:
        candidates.extend(
            [
                inverse_largest_shareholder_relation.group("target"),
                inverse_largest_shareholder_relation.group("buyer"),
            ]
        )
    # In feature-style headlines the transaction subject can sit immediately
    # before an ellipsis, while a calendar word sits immediately before the
    # action: ``SK실트론…이번주 매각 협상``.  Capture the subject rather
    # than allowing the nearby temporal expression to become the company.
    ellipsis_subjects = re.findall(
        rf"({COMPANY_NAME})\s*(?:…|⋯|\.{{3}})"
        r".{0,24}?(?:인수|매입|매각|양도|취득|처분|합병|공개매수)",
        title,
        flags=re.IGNORECASE,
    )
    candidates.extend(
        subject
        for subject in ellipsis_subjects
        if re.search(r"[A-Z]{2}", subject)
        or STRONG_COMPANY_ENDING_RE.search(subject)
    )
    candidates.extend(
        re.findall(
            rf"(?:…|\.{3})\s*[\"'‘’“”]*({COMPANY_NAME})(?=\s*[\"'’”]?\s*[,，:·\-–—])",
            title,
            flags=re.IGNORECASE,
        )
    )
    descriptor = re.search(
        rf"(?:스타트업|기업|업체|개발사|운용사|제약사|제조사|플랫폼)\s+({COMPANY_NAME})"
        r"(?=\s*[,，:·\-–—]|$)",
        title,
        flags=re.IGNORECASE,
    )
    if descriptor:
        candidates.append(descriptor.group(1))

    funding_subject = re.search(
        rf"({FUNDING_COMPANY_NAME})(?=\s*[,，]\s*"
        r"(?:시리즈\s*[A-E]|Series\s*[A-E]|프리\s*[A-E]|Pre-?\s*[A-E]|"
        r"프리\s*IPO|Pre-?\s*IPO|시드)\s*"
        r"\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*(?:투자\s*유치|투자유치))",
        title,
        flags=re.IGNORECASE,
    )
    if funding_subject:
        candidates.append(funding_subject.group(1))

    investor_led_subject = re.search(
        rf"^[^,，]{{2,40}}\s*[,，]\s*({COMPANY_CORE})(?:에|에게)?\s+"
        r"(?:(?:프리\s*IPO|Pre-?\s*IPO|시리즈\s*[A-E]|Series\s*[A-E])\s+)?"
        r"투자(?:한다|결정|참여|추진|단행)",
        title,
        flags=re.IGNORECASE,
    )
    if investor_led_subject:
        candidates.append(investor_led_subject.group(1))

    action_match = TRANSACTION_LEAD_RE.search(title)
    if action_match:
        transaction_lead = title[: action_match.start()].strip(" \t,，:;\"'‘’“”")
        transaction_lead = re.split(r"[,，]", transaction_lead)[-1].strip()
        parties = re.split(
            r"\s*(?:·|/)\s*|(?<=[가-힣A-Za-z0-9])(?:와|과|의)\s+|"
            r"\s+(?:및|와|과|의)\s+|(?<=[가-힣]{2})-(?=[가-힣]{2})",
            transaction_lead,
        )
        if len(parties) >= 2:
            candidates.extend(parties)

    # 거래 행동 바로 앞의 주체/대상을 수집한다. 일반 문장의 모든
    # 은·는·이·가를 잡던 과거 패턴은 의도적으로 사용하지 않는다.
    patterns = [
        r"([가-힣A-Za-z0-9&.+㈜-]{2,40}"
        r"(?:카드|은행|증권|보험|금융|홀딩스|그룹|캐피탈|캐피털|"
        r"파트너스|전자|산업|테크))\s+M&A(?=\s*[,，:]|\s)",
        rf"({COMPANY_NAME})\s+(?:m&a\s+)?매물로",
        rf"({COMPANY_NAME})(?=(?:의|가|이|은|는|에|에게)\s+)(?:의|가|이|은|는|에|에게)\s+"
        r"(?:보통주\s+|주식\s+|지분\s+)?공개매수",
        rf"({COMPANY_NAME})\s+(?:보통주\s+|주식\s+|지분\s+)?공개매수",
        rf"({COMPANY_NAME})(?=(?:의|가|이|은|는|에|에게)\s+)(?:의|가|이|은|는|에|에게)\s+"
        r"(?:지분|경영권|주식)\s*(?:전량\s*)?(?:인수|매각|양도|취득|처분)",
        rf"({COMPANY_NAME})\s+(?:지분|경영권|주식)\s*(?:전량\s*)?(?:인수|매각|양도|취득|처분)",
        rf"({COMPANY_NAME})(?=(?:을|를)\s+)(?:을|를)\s+(?:인수|매입|매각|양도|취득|처분)",
        rf"({COMPANY_NAME})(?=(?:에|에게)\s+)(?:에|에게)\s+"
        r"(?:(?:지분|주식|경영권)\s*)?(?:양도|매각)",
        rf"({COMPANY_NAME})(?=(?:에|에게)\s+)(?:에|에게)\s+"
        r"(?:전략적\s+)?(?:지분|주식)\s*투자",
        rf"({COMPANY_NAME})(?=으로부터\s+)으로부터\s+"
        r"(?:전략적\s+)?투자\s*(?:유치)?",
        rf"({COMPANY_NAME})(?<!으)(?=로부터\s+)로부터\s+"
        r"(?:전략적\s+)?투자\s*(?:유치)?",
        rf"({COMPANY_NAME})(?=(?:가|이|은|는)\s+)(?:가|이|은|는)\s+"
        r"(?:추가\s+|후속\s+|시드\s+|프리\s?A\s+|시리즈\s?[A-E]\s+)?투자\s*유치",
        rf"({COMPANY_NAME})\s+합병",
        rf"(?:^|[,，…])\s*({COMPANY_NAME})\s+(?:투자\s*유치|투자유치)",
        rf"({COMPANY_NAME})\s+\d[\d,.가-힣%]*\s+(?:투자\s*유치|투자유치)",
        rf"({COMPANY_NAME})\s+\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*"
        r"(?:안팎|대|가량|규모)?\s+(?:인수|매입|매각|양도|취득|처분)",
        rf"({COMPANY_NAME})\s+\d[\d,.가-힣]*?(?:에|으로)?\s+(?:인수|매입)",
        rf"({COMPANY_NAME})\s+(?:주식|지분)\s+\d[\d,.가-힣%]*\s+(?:취득|인수|매각|양도|처분)",
    ]
    for pattern in _compiled_company_patterns(tuple(patterns)):
        candidates.extend(pattern.findall(title))

    # 지배구조 기사에서 쉼표 뒤에 명시된 별도 회사만 제한적으로 수집한다.
    candidates.extend(
        re.findall(
            rf"(?:^|[,，·…])\s*({COMPANY_NAME})(?=(?:은|는|이|가)\s+)(?:은|는|이|가)\s+"
            r"(?=(?:운영|지배구조|거버넌스|경영권|승계|주주|오너))",
            title,
            flags=re.IGNORECASE,
        )
    )
    if meeting_sale_target and re.match(r"^(?:실리|균형)\s*[·ㆍ・]", title):
        # ``실리·균형 다 챙긴`` is an editorial descriptor before the
        # actual company, not a pair of transaction parties.
        candidates = [
            value for value in candidates if str(value).strip() not in {"실리", "균형"}
        ]
    return _drop_context_particle_variants(candidates)


def _from_known_phrases(text: str) -> list[str]:
    patterns = [
        r"([가-힣A-Za-z0-9&.㈜-]{2,40}?)(?:은|는|이|가)\s+"
        r"매각\s+주관사",
        rf"({COMPANY_NAME})(?=(?:가|이|은|는)\s+)(?:가|이|은|는)\s+"
        r"(?:추가\s+|후속\s+|시드\s+|프리\s?A\s+|Pre-?A\s+|시리즈\s?[A-E]\s+|Series\s?[A-E]\s+)?"
        r"투자\s*유치",
        rf"(?:^|[,，…])\s*({COMPANY_NAME}),?\s*"
        r"(?:추가|후속|시드|프리\s?A|Pre-?A|시리즈\s?[A-E]|Series\s?[A-E])?\s*투자\s*유치",
        rf"({COMPANY_NAME})\s+\d[\d,.가-힣%]*\s+(?:투자\s*유치|투자유치)",
        rf"({COMPANY_NAME})(?=(?:에|에게)\s+)(?:에|에게)\s+(?:주주가치|주주행동|캠페인|저평가)",
        rf"({COMPANY_NAME})\s+대상\s+(?:주주가치|주주행동|캠페인|저평가)",
        rf"({COMPANY_NAME})(?=(?:의|가|이|은|는|에|에게)\s+)(?:의|가|이|은|는|에|에게)\s+(?:지분|경영권)",
        rf"({COMPANY_NAME})\s+(?:지분|경영권)",
        rf"({COMPANY_NAME})(?=(?:을|를)\s+)(?:을|를)\s+(?:인수|매각|합병)",
        rf"({COMPANY_NAME})\s+(?:인수|매각|합병)",
        rf"^({COMPANY_NAME})\s+(?:승계|지배구조|오너|후계|경영권)",
        rf"({COMPANY_NAME})\s+오너",
        rf"(?:양수인|매수인|매도인|양도인|인수자|투자자)(?:은|는|가|로)?\s*[:\-]?\s*({COMPANY_NAME})",
        rf"({COMPANY_NAME})(?=(?:가|이)\s+)(?:가|이)\s+{COMPANY_NAME}(?:을|를)\s+(?:인수|매수|양수|매각)",
        rf"({COMPANY_NAME})(?=(?:가|이)\s+)(?:가|이)\s+(?:이번\s+)?투자에\s+참여",
        rf"({COMPANY_NAME})(?=(?:에|에게)\s+)(?:에|에게)\s+(?:지분|주식|경영권)(?:을|를)?\s+(?:양도|매각)",
        rf"({COMPANY_NAME})(?=(?:에|에게)\s+)(?:에|에게)\s+"
        r"(?:전략적\s+)?(?:지분|주식)\s*투자",
        rf"({COMPANY_NAME})(?=으로부터\s+)으로부터\s+"
        r"(?:전략적\s+)?투자\s*(?:유치)?",
        rf"({COMPANY_NAME})(?<!으)(?=로부터\s+)로부터\s+"
        r"(?:전략적\s+)?투자\s*(?:유치)?",
        rf"({COMPANY_CORE}(?:\s+{COMPANY_CORE}){{0,2}}\s+(?:{COMPANY_SUFFIX}))",
        r"([가-힣A-Za-z0-9&.]+(?:인베스트먼트|벤처스|캐피탈|캐피털|파트너스|자산운용|PEF?))",
    ]
    found: list[str] = []
    for pattern in _compiled_company_patterns(tuple(patterns)):
        found.extend(pattern.findall(text))
    return _drop_context_particle_variants(found)


def _drop_context_particle_variants(values: list[str]) -> list[str]:
    value_set = {str(value).strip() for value in values if str(value).strip()}
    brand_stems = {brand[:-1] for brand in NUMERIC_BRAND_NAMES & value_set if brand.endswith("가")}
    return [
        value
        for value in values
        if value not in brand_stems and (value in NUMERIC_BRAND_NAMES or not any(
            str(value).endswith(particle)
            and len(str(value)) > len(particle) + 1
            and str(value)[: -len(particle)] in value_set
            for particle in ("에게", "에서", "으로", "은", "는", "이", "가", "을", "를", "의", "에")
        ))
    ]


def _drop_dative_particle_variants(values: list[str]) -> list[str]:
    """Drop a trailing Korean dative particle only when its base is present.

    Applying the full particle list after all extraction passes would damage
    real names such as ``카카오페이`` when a stale truncated alias also exists.
    The cross-pass artifact observed in acquisition snippets is specifically
    the ``회사에 인수됐다`` form, so keep this cleanup deliberately narrow.
    """

    value_set = {str(value).strip() for value in values if str(value).strip()}
    return [
        value
        for value in values
        if not (
            str(value).endswith("에")
            and len(str(value)) > 2
            and str(value)[:-1] in value_set
        )
    ]


def _drop_conjunction_particle_variants(values: list[str]) -> list[str]:
    """Drop ``회사와/회사과`` only when the clean base was also extracted."""

    value_set = {str(value).strip() for value in values if str(value).strip()}
    return [
        value
        for value in values
        if not any(
            str(value).endswith(particle)
            and len(str(value)) > len(particle) + 1
            and str(value)[: -len(particle)] in value_set
            for particle in ("와", "과")
        )
    ]


def _trusted_numeric_brands(title: str) -> set[str]:
    trusted = set(ownership_headline_roles(title).get("target", [])) & NUMERIC_BRAND_NAMES
    for brand in NUMERIC_BRAND_NAMES:
        if re.search(
            rf"(?:^|(?:기업|스타트업|회사|플랫폼)\s+)[\"'‘’“”]*{re.escape(brand)}"
            r"(?=\s*[\"'’”]?(?:[,，:·\-–—]|(?:은|는|이|가)\s+|\s+(?:투자|인수|매각|합병)))",
            title,
            flags=re.IGNORECASE,
        ):
            trusted.add(brand)
    return trusted


def clean_company_candidates(values: list[str], *, limit: int = 8) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = clean_company_candidate(str(raw))
        if not value:
            continue
        if value not in seen:
            result.append(value)
            seen.add(value)
    return result[:limit]


_GENERIC_DEAL_NOUNS = frozenset({
    "임상", "부채", "자산", "일체", "인력", "출자증권", "당사", "사옥", "본사", "건물",
    "입찰가", "희망가", "매각가", "인수가", "제시가", "공모가", "지배구조", "경영권분쟁", "사업부문",
})
_CONTEXT_NOUNS = frozenset({
    "누적", "공시상", "없었다", "불투명해졌다", "웃도", "공개매수로", "등이",
    "부진", "실적부진", "주가부진", "여파", "압박", "부담", "악화", "적자", "침체", "경영난", "자금난", "재정난",
    "마련", "위해", "만큼", "내외", "재산권", "점포", "폐점", "매장", "유치", "자금조달", "조달", "부동산",
    "소송", "사채", "상환", "지출", "차입", "배당", "주주환원",
})


def clean_company_candidate(raw: str, *, bound_name: bool = False) -> str:
    value = re.sub(r"\s+", " ", str(raw or "")).strip(" .,:;()[]'\"‘’“”|·")
    if ".." in value:
        value = re.split(r"\.{2,}", value)[-1].strip()
    if "…" in value:
        value = value.rsplit("…", 1)[-1]
    if "⋯" in value:
        value = value.rsplit("⋯", 1)[-1]
    value = value.replace("주식회사 ", "").replace("㈜", "").replace("(주)", "").strip()
    if value == "어치" or re.fullmatch(r"[\d,.]+(?:조|억|만)(?:원)?어치", value):
        return ""
    if not bound_name and re.fullmatch(r"다시|번째|차례|원대|무산된|불발된|투자유치냐|(?:쏟|붓|넣)고도|(?:지분|물량|가격)(?:도|까지|마저)|\d+개사", value):
        return ""
    acronym_particle = re.fullmatch(r"(?P<name>[A-Za-z][A-Za-z0-9&.+-]{1,14})(?:은|는|을|를|의|와|과|가)", value)
    if acronym_particle:
        value = acronym_particle["name"]
    if re.fullmatch(r"(?:위기|위험|우려|난항|불확실성)(?:에|로|으로|를|을|의|는|은|가|이|도|까지|마저)?", value):
        return ""
    # "내년 캐피탈 자회사 출범" supplies a date and business type.
    if not bound_name and re.fullmatch(
        r"(?:내년|올해|금년|연내|지난해|내달|이달|다음\s*달)\s*(?:캐피탈|캐피털|저축은행|증권사|보험사)", value
    ):
        return ""
    # Process modifiers and inflected predicates are grammatical evidence,
    # never transaction parties merely because they precede an action verb.
    if re.fullmatch(
        r"(?:공정|투명|신속|공평|엄격|원활)하게|(?:투자\s*)?유치(?:로|를|에)|"
        r"공개|비공개|통한|(?:밝혔|나섰|전망입니|시작했|확정했)습니다|"
        r"(?:접수|진행|절차)(?:에|로)|(?:발표|공고|게시)(?:하며|하고)", value,
    ):
        return ""
    if re.fullmatch(r"\d+\s*(?:년|개월|월|일|주|분기)\s*(?:간|째|동안)", value):
        return ""
    ticker_shares = re.fullmatch(r"([A-Za-z][A-Za-z0-9&.+-]{1,15})주식", value)
    if ticker_shares:
        value = ticker_shares[1]
    # Country badges are editorial prefixes, not part of a company name.
    # They are often attached without whitespace (``美아폴로``), which used
    # to make otherwise identical cross-border headlines produce two events.
    value = re.sub(
        r"^(?:美|英|日|中|獨|佛|加|豪|印)\s*(?=[가-힣A-Za-z0-9&.]{2,})",
        "",
        value,
    ).strip()
    # Entity extractors sometimes retain a descriptive role plus its Korean
    # particle before the actual legal name, for example
    # ``사모펀드인 하빈저 스포츠 파트너스``.  Strip only standalone role
    # tokens; names such as ``한화그룹`` are unaffected.
    value = LEADING_ROLE_PARTICLE_PREFIX_RE.sub("", value).strip()
    # SPAC names often appear immediately before a Korean conjunction.  Cover
    # both common numbering orders: ``블루스팩7호와`` and
    # ``한화플러스제5호스팩과``.
    if re.fullmatch(
        r".*(?:(?:스팩|spac)\d*호|(?:제?\d+호)?(?:스팩|spac))(?:와|과)",
        value,
        flags=re.IGNORECASE,
    ):
        value = value[:-1]
    # `폴리펩타이드그룹과`처럼 회사명 뒤 조사가 붙어 수집된 경우에는
    # 법인명 형태가 분명할 때만 조사를 제거한다. `카카오페이`, `메가`처럼
    # 실제 상호의 마지막 글자를 훼손하지 않도록 일반 명사에는 적용하지 않는다.
    for particle in ("으로부터", "에게", "에서", "으로", "와", "과", "은", "는", "이", "가", "을", "를", "의", "에", "로", "도"):
        if value.endswith(particle) and len(value) > len(particle) + 1:
            base = value[: -len(particle)].strip()
            if STRONG_COMPANY_ENDING_RE.search(base):
                value = base
                break
    words = value.split()
    while len(words) > 1 and (
        words[0] in LEADING_COMPANY_DESCRIPTORS
        or re.fullmatch(r"\d+(?:분기|년|월|일)", words[0])
        or words[0] in {"중남미", "북미", "유럽", "아시아", "한국", "미국", "중국", "일본"}
    ):
        words.pop(0)
    value = " ".join(words)
    # A role/category can be extracted next to a transaction verb, but it
    # does not identify a company. Match the whole description so named
    # firms such as 한국투자금융그룹 or 더넥스록그룹 remain intact.
    if re.fullmatch(
        r"(?:(?:국내|해외|외국|일본계|중국계|미국계|영국계|유럽계|글로벌|대형)\s*)?"
        r"투자\s*(?:자\s*)?그룹(?:들)?", value,
    ):
        return ""
    owned_business_unit = re.fullmatch(
        r"(?P<owner>.+?)\s+(?:[^\s]+(?:사업부문|사업부|사업|영업부문))",
        value,
        flags=re.IGNORECASE,
    )
    if owned_business_unit:
        value = owned_business_unit.group("owner").strip()
    if not value or value in STOPWORDS or value.upper() in STOPWORDS or value in {
        "직접", "본격", "변경", "무증자", "프리", "맞불", "회생법원", "회생법원에", "공개경쟁입찰로",
    }:
        return ""
    # 12/01 parties: "다올투자증권|사법리스크", 관련 회사 "임상", "부채·일체",
    # "출자증권", "ownership-transfer:입찰가", 11/30 "ownership-transfer:사옥".
    # Accounting, legal, price and building nouns and abstract issue nouns
    # describe a deal; they never name a party to it.
    if value in _GENERIC_DEAL_NOUNS or re.fullmatch(r"[가-힣]{1,8}(?:리스크|논란|의혹|우려|기대감|가능성|불확실성)", value):
        return ""
    # 12/02 IDs "ownership-transfer:부진" (주가 부진에 매각 무산), "점포도"
    # (폐점 점포도 매각), "가상자산거래소", "governance:마련", 관련 회사 "내외"
    # (2년 내외 합병): causes, amounts, sectors and time words, with or
    # without a trailing particle, never name a party.
    base = re.sub(r"(?:까지|마저|부터|에서|으로|도|가|이|은|는|을|를|과|와|에|의|만|로)$", "", value) if len(value) > 2 else value
    if value in _CONTEXT_NOUNS or base in _CONTEXT_NOUNS or base in _GENERIC_DEAL_NOUNS or re.fullmatch(
        r"수(?:십|백|천)?(?:억|조)(?:원)?(?:대)?|\d{1,2}월(?:부터|까지)?|(?:가상자산|코인|암호화폐|가상화폐)\s*거래소(?:들)?", base,
    ):
        return ""
    if re.fullmatch(r"[가-힣]{1,3}(?:어도|아도|해도|여도|더라도)", value):
        # 11/27 "deal:hlb|넘어도" from "200억 넘어도 합병 추진 검토".
        return ""
    if re.fullmatch(r"(?:조|억|만|천)?원|달러|유로|파운드|(?:화장품|금융|보험|제약|바이오|반도체|게임|통신|유통|건설)사", value):
        return ""
    if re.fullmatch(
        r"(?:투입|확보|투자|집행)(?:해|하여|하고|한|하며)|얹어|들여|"
        r"(?:사재|개인자금|자기자금)(?:로|으로)|조건부|무조건부|"
        r"(?:주식|지분)\s*교환|책임경영|보다|만에|곳이|운용사들|원대에|맺었다|들어갔다|분리|다만", value,
    ):
        return ""
    if re.fullmatch(r"(?:인수|매각|취득|양도)(?:하며|하고|했던|하던|했다|했으며)", value):
        return ""
    if re.fullmatch(r"(?:(?:외부|내부|일반|소액|기존|신규)\s*)?주주|많은|적은|높은|낮은|투자\s*유치|유치", value):
        return ""
    if re.fullmatch(r"(?:(?:외국|해외|국내|일본|중국|미국|일본계|중국계|미국계)\s*)?자본|오너\s*일가|총수\s*일가", value):
        return ""
    # Categories and conjugated predicates are evidence about a company, not
    # legal names. Never let adjacency to an action turn them into event IDs.
    if re.fullmatch(r"(?:[가-힣]*업체|[가-힣]*판매사|딜러|본사|자가점포|대형마트|점포|오르자|확보해|털고|나섰고|나서고|나선|찾는|찾는다|수상한|논란의|의문의|불투명한|(?:검증|확보|선택|확정|결정|예정)(?:된|한))", value):
        return ""
    if re.fullmatch(r"\d+(?:개점|개매장|개점포|개|곳)(?:의|도|만|은|는|이|가|을|를)?", value):
        return ""
    # November split cards: a company's situation, an option term or a category
    # description beside a deal verb is not a party ("자금난에 매각",
    # "냉각전문기업 인수", "콜옵션엔 주식 매각 조건", "지난달까지").
    if re.fullmatch(
        r"(?:자금\s*난|자금\s*조달|악순환|유동성\s*위기|경영\s*난|콜\s*옵션|풋\s*옵션)(?:엔|에|은|는|이|가|을|를|도|까지)?|"
        r"[가-힣]*전문\s*(?:기업|업체|회사)|(?:대체\s*)?자산\s*운용(?:사(?:들)?)?|(?:지난|이번)\s*(?:달|주)\s*(?:까지|부터)?|"
        # A wire service quoted as the source ("블룸버그 “삼성전자…인수 추진”").
        r"블룸버그|로이터|월스트리트저널|WSJ|CNBC|AFP|연합뉴스|외신",
        value,
    ):
        return ""
    if BUSINESS_UNIT_LABEL_RE.fullmatch(re.sub(r"\s+", "", value)):
        return ""
    # 11/26: a time, a scope, a category of firm or a predicate noun beside a
    # deal word is not a party ("내달 지분 확보", "티맵 외국 매각", "의료용품
    # 공급사 인수", "종합 제조기업 도약").
    if re.fullmatch(
        r"(?:내달|이달|다음\s*달|연내|연말|연초|올해|내년|금년|하반기|상반기)"
        r"|(?:외국|해외|국내|현지)"
        r"|(?:공급사|납품사|협력사|간납사|고객사|원매자|인수자|매도자|매수자)"
        r"|(?:도약|성장|확대|진출|강화|재편|전환|안착|순항|본격화)",
        value,
    ):
        return ""
    # A verb joined by -고 in a list of troubles ("매출 줄고 월급 밀리고
    # 매각도 지연") is not the company being sold. Only verb stems qualify,
    # so names that end in 고 (레고) are kept.
    if re.fullmatch(r"[가-힣]{0,3}(?:리|지|키|오르|내리|줄|늘|빠|막히|끊기|쌓이|떨어지|흔들리|미뤄지)고", value):
        return ""
    if re.fullmatch(r"\d+번째", value):
        return ""
    if re.fullmatch(r"(?:국부\s*펀드|컨소시엄)(?:에)?", value):
        return ""
    if _looks_like_sentence_fragment(value):
        return ""
    if value not in NUMERIC_BRAND_NAMES and value.upper() not in NUMERIC_BRAND_NAMES_UPPER and _looks_like_amount(value):
        return ""
    if re.search(r"[^가-힣A-Za-z0-9&+._\- ]", value):
        return ""
    if re.fullmatch(r"[A-Za-z]사", value) or re.fullmatch(r"제\d+자", value):
        return ""
    if not bound_name and re.search(r"(?:에게|에서|으로|을|를|의)$", value):
        return ""
    if " " in value:
        if re.search(r"(?:^|\s)(?:따르면|그러나|하지만|다만)(?:\s|$)", value):
            return ""
        is_acronym_company = bool(re.fullmatch(ACRONYM_COMPANY, value))
        subsidiary_name = OVERSEAS_SUBSIDIARY_NAME_RE.fullmatch(value)
        is_acronym_company = is_acronym_company or bool(
            subsidiary_name and clean_company_candidate(subsidiary_name.group("owner"))
        )
        is_acronym_company = is_acronym_company or bool(re.fullmatch(
            r"[가-힣]{2,20}\s+[A-Z][A-Z0-9&.]{1,9}|[A-Z][A-Za-z0-9&.-]+(?:\s+[A-Z][A-Za-z0-9&.-]+){1,3}", value,
        ))
        is_sector_suffix_company = bool(
            re.search(
                rf"(?:{FUNDING_SECTOR_SUFFIX}|{MULTIWORD_ENTITY_SUFFIX})$",
                value,
                flags=re.IGNORECASE,
            )
        )
        if not is_acronym_company and (
            len(value.split()) > 4
            or not (
                re.search(rf"(?:{COMPANY_SUFFIX})$", value, flags=re.IGNORECASE)
                or is_sector_suffix_company
            )
        ):
            return ""
    lowered = value.lower()
    if any(word in lowered for word in ["논란", "수준", "가능성", "검토", "추진", "파트너사"]):
        return ""
    if re.search(
        r"(?:인수하|매각하|양도하|매수하|합병하|참여하|운용하|발생하|설립되|"
        r"이어졌|이어졌다|포장하고|집중하겠다|완주하|강해지|내다보|내놓|달하|"
        r"구축한다|폐지하겠다|활용한다|선정하고|선정했다|밝혔다|참여했다|"
        r"병행해|투자해|취득하|잇달아|한다|된다|됐다)$",
        value,
    ):
        return ""
    if len(value) < 2 or len(value) > 40:
        return ""
    return value


def _looks_like_sentence_fragment(value: str) -> bool:
    """Reject prose accidentally captured up to a corporate suffix.

    A permissive ``... 캐피탈/저축은행`` pattern is useful for real multiword
    names, but snippets such as ``참여했으나 캐피탈`` or
    ``현금으로 내야 하지만 저축은행`` are ordinary sentences.
    """

    compact = re.sub(r"\s+", " ", value).strip()
    if re.search(r"[.!?]\s+[가-힣]", compact):
        return True
    if re.search(
        r"(?:^|\s)(?:현금으로|지분율이|금융당국도|불가능하다|앞서)(?:\s|[.!?]|$)",
        compact,
    ):
        return True
    return bool(
        re.search(
            r"[가-힣]+(?:했으나|였으나|하지만|하는데|했는데|하면서|내야|해야|"
            r"없지만|있지만|불가능하(?:다|지만)?)(?:\s|[.!?]|$)",
            compact,
        )
    )


def _looks_like_amount(value: str) -> bool:
    normalized = value.replace(",", "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", normalized):
        return True
    return bool(
        re.fullmatch(
            r"(?:제)?\d[\d.가-힣]*?(?:원|억원|조원|만원|달러|불|위안|엔|유로|명|인|세|주|"
            r"퍼센트|회|차|호|배|%|조|억|만|년|개월|월|일|분기)"
            r"(?:대|가량|규모|에|으로|까지|도|만|은|는|이|가|을|를|의|과|와)?",
            normalized,
        )
    )


_KOREAN_PLACE = (r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|"
                 r"평택|여수|광양|당진|포항|군산|목포|창원|거제|구미|천안|청주|전주|이천|화성|김해)")
_DOMESTIC_ROLE = (r"(?:사모펀드\s*(?:\(\s*PEF\s*\)\s*)?|PEF\s*|벤처캐피털\s*|VC\s*)?"
                  r"(?:운용사|자산운용사|투자사|금융사|기업|업체|제조사|회사|법인)")


def snippet_declared_korean_parties(snippet: str) -> set[str]:
    """Companies the article itself places in Korea.

    12/02: "국내 사모펀드(PEF) 운용사 오케스트라프라이빗에쿼티(PE)가 일본 동관
    제조업체 KMCT를 인수", "시몬느자산운용은 2014년에 설립된 국내 사모펀드
    (PEF) 운용사다", "울산항 탱크터미널 운영사 센트럴터미널코리아(CTK)". A
    foreign PE name or the word 글로벌 elsewhere does not move these abroad.
    """
    text = clean_html_text(snippet or "")
    names: set[str] = set()
    for match in re.finditer(rf"국내\s*{_DOMESTIC_ROLE}\s+(?:인\s+)?(?P<name>{COMPANY_CORE})", text):
        names.add(match["name"])
    for match in re.finditer(
        rf"(?P<name>{COMPANY_CORE})(?:은|는)\s+[^.!?]{{0,40}}?국내\s*{_DOMESTIC_ROLE}(?:다|이다|로\s)", text,
    ):
        names.add(match["name"])
    for match in re.finditer(
        rf"{_KOREAN_PLACE}\s*(?:항|시|도|공장|산단|산업단지)?\s*(?:[가-힣]{{1,8}}\s*){{0,2}}운영사\s+(?P<name>{COMPANY_CORE})", text,
    ):
        names.add(match["name"])
    cleaned = set()
    for name in names:
        name = re.sub(r"\(.*$", "", name)
        name = clean_company_candidate(re.sub(r"(?:이|가|은|는|을|를|의|와|과)$", "", name))
        if name and is_plausible_transaction_entity(name):
            cleaned.add(name)
    return cleaned


def korean_name_stem(name: str) -> str:
    """오케스트라프라이빗에쿼티 → 오케스트라, 나우IB캐피탈 → 나우IB."""
    return re.sub(r"(?:프라이빗\s*에쿼티|PE|파트너스|캐피탈|자산운용|인베스트먼트|홀딩스|그룹)$", "", name, flags=re.IGNORECASE).strip()
