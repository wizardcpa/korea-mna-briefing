from __future__ import annotations

from newsclipper.funding_valuation import bind_value_reports
from newsclipper.sale_objects import named_share_sale, regional_share_trade, subsidiary_sale, whole_operator_bid
from newsclipper.editorial_updates import BEAR_HUG_TOPIC, disclosed_family_gift, quoted_sale_subject, supervision_topic

from newsclipper import regex as re
from copy import deepcopy
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from decimal import Decimal

from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from newsclipper.amounts import grant_funding_amount_role, iter_korean_won_amounts, iter_foreign_currency_amounts, korean_won_amounts_compatible
from newsclipper.transaction_evidence import (
    is_deal_failure_rebuttal,
    current_action_after_background, failure_is_transaction_outcome, withdrawal_terminates_contract,
)
from newsclipper.identity_hygiene import strip_trailing_particle
from newsclipper.company_extractor import (
    additive_particle_subject, executive_current_deal, named_people,
    COMPANY_CORE,
    clean_company_candidate, extract_companies, headline_equity_parties,
    headline_share_disposal_target, headline_sale_process_target, union_merger_company,
    headline_reported_transaction_target, headline_acquisition_financing_target,
    explicit_funding_recipient, owned_funding_parties, evidence_transaction_target, acquisition_participation_evidence,
    current_subsidiary_tender_evidence,
    target_led_tender_evidence,
    paid_new_share_owner_evidence,
    headline_has_generic_acquisition_target,
    headline_control_sale_parties,
    personal_stake_transaction_parties, largest_shareholder_change_parties, personal_share_disposal_parties, qualified_acquisition_parties,
    corroborated_article_target,
    resource_asset_transaction,
    headline_personnel_change_subject, headline_primary_transaction_clause,
    headline_sale_process_subject, is_plausible_transaction_entity,
    headline_primary_transaction_target, failed_sale_headline_target, governance_succession_evidence,
    subsidiary_sale_rumor_evidence, shareholder_engagement_evidence, ownership_statistics_evidence, portfolio_finance_rebuttal_evidence,
    joint_acquisition_evidence, scoped_asset_transaction_evidence,
)
from newsclipper.entity_identity import (
    EntityRegistry,
    compact_entity_text,
    metadata_entity_references,
)
from newsclipper.event_semantics import (
    is_fund_closing_context,
    tax_reform_policy_topic,
)
from newsclipper.item_quality import (
    DEAL_DENIAL_HEADLINE_TERMS,
    representative_sort_key,
)
from newsclipper.filing_names import identity_alias_groups
from newsclipper.dart_reports import is_acquisition_withdrawal_report
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.taxonomy import (
    COMBINATION_APPROVAL_STAGE,
    STATUS_REGULATORY_APPROVED,
    split_launch_entity,
    EVENT_MARKET_INSIGHT,
    is_acquisition_investment_participation,
    is_material_governance_analysis,
    is_current_sale_after_prior_acquisition_cancellation,
    is_mandatory_tender_offer_legal_reform_event,
    is_samsung_sdi_display_stake_sale_title,
    is_transaction_enforcement_coverage,
    is_merger_remedy_supervision_reform,
)


TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9&]+")
SPAC_COMPANY_IN_TITLE_RE = re.compile(
    r"(?<![가-힣A-Za-z0-9&.㈜])"
    r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40}?"
    r"(?:(?:스팩|spac)\d*호|(?:제?\d+호)?(?:스팩|spac)))"
    r"(?=(?:와|과|은|는|이|가|의|을|를|에|에서|으로)?"
    r"(?:\s|[,，:·\-–—()]|$))",
    re.IGNORECASE,
)
GENERIC_TOKENS = {
    "eu",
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
    "지배구조와",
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
    "본업",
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
    "전부",
    "일반주주",
    "잔여주식",
    "참전",
    "참전에",
    "바이오",
    "직업",
    "대상기간",
}
GENERIC_COMPANY_TOKENS = {
    "eu",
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
    "지배구조와",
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
    "본업",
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
    "거래소",
    "한국거래소",
    "코스닥",
    "코스피",
    "금융위원회",
    "금융감독원",
    "없이",
    "매칭부터",
    "내역",
    "기재정정",
    "접촉",
    "공개매수개시일",
    "소액주주",
    "흡수",
    "폐열",
    "개방형",
    "롤오버",
    "양수도주식수",
    "양도주식수",
    "양수주식수",
    "생년월일또는사업자등록번호등",
    "생년월일또는법인등록번호등",
    "생년월또는사업자등록번호등",
    "생년월또는법인등록번호등",
    "공개매수가격대상회사",
    "직위명",
    "취득일자",
    "가치로",
    "빌려",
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
    # Numeric/prose fragments observed next to transaction verbs must never
    # become counterparties or stable event subjects.
    "대규모",
    "분할",
    "채권",
    "민간",
    "지방금융",
    # Predicate/schema fragments produced by broad company extraction must not
    # become a counterparty or a durable event subject.  These were observed in
    # the 2026-08-20 delivery (``매각 시계를 돌리``, ``PEF와 손잡고``, and
    # ``계약 체결이나``).
    "돌리",
    "손잡고",
    "체결이나",
    "거래대상회사",
    "소수지분",
    "전부",
    "일반주주",
    "잔여주식",
    "참전",
    "참전에",
    "바이오",
    "직업",
    "대상기간",
    "인수자",
    "인수자측",
    "인수자측에",
    "측",
    "측에",
}
REGULATORY_STAGES = {"공정위/규제", COMBINATION_APPROVAL_STAGE}
FUZZY_CLUSTER_STAGES = REGULATORY_STAGES | {"지배구조/승계"}
DEAL_FUZZY_CLUSTER_STAGES = {"진행 중 딜/매각설", "확정 딜/공시", "딜 무산/후속"}
OWNERSHIP_EVENT_TERMS = {
    "m&a",
    "매물로",
    "경영권매각",
    "경영권양수도",
    "공개매수",
    "상장폐지",
    "자진상장폐지",
    "자진상폐",
    "주식양수도",
    "최대주주변경",
    "사업부이관",
    "사업부문이관",
    "영업부문이관",
    "특수사업부이관",
}
SHARE_TENDER_SUBJECT_RE = re.compile(
    r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})(?:의)?\s+주식\s+공개매수",
    re.IGNORECASE,
)
TENDER_SUBJECT_RE = re.compile(
    r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})(?:의)?\s+"
    r"(?:(?:보통주|주식|지분|잔여지분)\s+)?공개매수(?!가(?:격)?|액)",
    re.IGNORECASE,
)
ACTION_BEFORE_TENDER_TARGET_RE = re.compile(
    r"공개매수(?:로|를\s*통해|를\s*통한)?\s*"
    r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})(?:의|을|를)?\s*"
    r"(?:경영권|지분|주식|최대주주)",
    re.IGNORECASE,
)
ELLIPSIS_TENDER_SUBJECT_RE = re.compile(
    r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})\s*(?:…|\.{3}).*?"
    r"[가-힣A-Za-z0-9&.㈜]{2,40}(?:가|이)\s+공개매수",
    re.IGNORECASE,
)
ACQUISITION_TENDER_SUBJECT_RE = re.compile(
    r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})(?:를|을)?\s+"
    r"(?:품는다|품어|인수한다|인수).*?(?:…|\.{3}|\s).*?공개매수",
    re.IGNORECASE,
)
VALUED_ACQUISITION_TENDER_SUBJECT_RE = re.compile(
    r"^[^,，]{2,40}[,，]\s*(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})\s+"
    r"\d[\d,.]*(?:조|억|만|천|백)?원(?:에|으로)?\s+"
    r"(?:인수|매입).*?공개매수",
    re.IGNORECASE,
)
LEADING_TRANSACTION_SUBJECT_RE = re.compile(
    r"^\s*(?:\[[^\]]+\]\s*)?(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})\s*[-–—,:·]\s*(?P<rest>.+)$",
    re.IGNORECASE,
)
BRACKETED_TRANSACTION_SUBJECT_RE = re.compile(
    r"^\s*\[(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})\s+(?:m&a|인수|매각|공개매수)\]",
    re.IGNORECASE,
)
LEADING_SUBJECT_ACTION_PREFIXES = (
    "경영권매각",
    "경영권양수도",
    "공개매수신고서",
    "공개매수설명서",
    "공개매수에대한의견표명서",
    "주식공개매수",
    "주식양수도",
    "최대주주변경",
)
LEADING_SUBJECT_CONTEXT_TERMS = (
    "공개매수소식",
    "공개매수에상한가",
    "상장폐지",
    "자진상장폐지",
    "자진상폐",
)
TENDER_TARGET_RESPONSE_TERMS = (
    "특별위원회설치",
    "특별위원회구성",
    "특별위설치",
    "특별위구성",
    # ``compact_entity_text`` removes the Chinese abbreviation in ``특별委``.
    "특별설치",
    "특별구성",
)
TENDER_TARGET_REVIEW_TERMS = (
    "공정성",
    "적정성",
    "이해상충",
    "의견표명",
)
TRANSACTION_SUBJECT_STOPWORDS = {
    "보통주",
    "잔여지분",
    "지분",
    "신주",
    "자사주",
    "주식",
    "목적",
    "목적으로",
    "news",
    "navernews",
    "끌어들여",
    "인수와",
    "상폐",
    "대표이사",
    "양수인",
    "양도인",
    "매수인",
    "매도인",
    "eu",
    "없이",
    "매칭부터",
    "내역",
    "기재정정",
    "접촉",
    "공개매수개시일",
    "소액주주",
    "흡수",
    "양수도주식수",
    "양도주식수",
    "양수주식수",
    "생년월일또는사업자등록번호등",
    "생년월일또는법인등록번호등",
    "직위명",
    "취득일자",
    "가치로",
    "빌려",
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
    "대규모",
    "분할",
    "채권",
    "민간",
    "지방금융",
    "돌리",
    "손잡고",
    "체결이나",
    "거래대상회사",
    "소수지분",
    "인수자",
    "인수자측",
    "인수자측에",
    "측",
    "측에",
}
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
    "거래소",
    "한국거래소",
    "코스닥",
    "코스피",
    "금융위원회",
    "금융감독원",
    # Headline prose or a geographic suffix is not a trustworthy standalone
    # company.  Keep the full legal names (for example, 프론테오코리아) but
    # never let these fragments become a two-party deal identity by themselves.
    "전격",
    "달러에",
    "부상",
    "코리아",
}
STRUCTURED_PARTY_STOPWORDS = {
    "대표이사",
    "양수인",
    "양도인",
    "매수인",
    "매도인",
    "거래상대방",
    "대상회사",
    "발행회사",
    "eu",
    "없이",
    "매칭부터",
    "내역",
    "기재정정",
    "접촉",
    "공개매수개시일",
    "소액주주",
    "흡수",
    "양수도주식수",
    "양도주식수",
    "양수주식수",
    "생년월일또는사업자등록번호등",
    "생년월일또는법인등록번호등",
    "직위명",
    "취득일자",
    "가치로",
    "빌려",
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
    "돌리",
    "손잡고",
    "체결이나",
    "거래대상회사",
    "소수지분",
    "전부",
    "일반주주",
    "잔여주식",
    "참전",
    "참전에",
    "바이오",
    "직업",
    "대상기간",
    "인수자",
    "인수자측",
    "인수자측에",
    "측",
    "측에",
}
CANONICAL_ENTITY_ALIASES = {
    "삼성디스플레이": ("삼성디스플레이", "삼성D"),
    "amsosram": ("ams OSRAM", "ams 오스람"),
    # Exact issuer/trading names, not a prefix alias for JYP subsidiaries.
    # Official issuer notice links [JYP Ent] to the Korean legal name:
    # https://www.jype.com/ko/board/ir-news/arhpj33m (2025-03-08).
    # KRX filing identifies JYP Ent. as listed issuer 035900:
    # https://kind.krx.co.kr/external/2019/08/09/000166/20190809000305/00637.htm
    "jyp": ("JYP", "JYP Ent", "JYP Ent.", "JYP Entertainment", "JYP엔터",
            "JYP엔터테인먼트", "제이와이피엔터테인먼트", "주식회사 제이와이피엔터테인먼트"),
    # Oct 12 announcement names the full issuer and M&S abbreviation;
    # Bloter/675412 uses Hanwha Machinery. Bare '머시너리' stays contextual.
    "한화m&s": ("한화M&S", "한화머시너리앤서비스홀딩스", "한화머시너리"),
    "상상인저축은행": ("상상인저축은행", "상상인저축", "상상인저축銀"),
    # config/entity-geography.json records 카디프생명 under the legal name
    # BNP파리바카디프생명; 11/19 reports used both for the same insurer.
    "카디프생명": ("카디프생명", "BNP파리바카디프생명", "BNP파리바카디프생명보험", "카디프생명보험"),
    # 11/25-26 coverage of one sale used every short form of the listed
    # issuer 다올투자증권; each became its own deal and was resent.
    "다올투자증권": ("다올투자증권", "다올투자證", "다올투증", "다올증권", "다올證"),
    # 12/02 "유진증권, 다올증권 인수 계약" (and the DART filer name 유진증권)
    # keyed a separate card from "유진투자증권, 다올투자증권 인수".
    "유진투자증권": ("유진투자증권", "유진투자證", "유진투증", "유진증권", "유진證"),
    # 12/01-02 "SK㈜, 에코플랜트 지분 취득에 1.9조", "글랜우드·한투 보유
    # 에코플랜트 RCPS": the SK affiliate's short name.
    "sk에코플랜트": ("SK에코플랜트", "에스케이에코플랜트", "에코플랜트"),
    # The issuer's Oct 12 EFFORCE merger announcement and Tokenpost's
    # two language variants identify these parties, not similarly named firms.
    "troops": ("TROOPS", "트룹스"),
    "efforce": ("EFFORCE", "EFFORCE Group", "에포스"),
    "교보생명": ("교보생명", "교보생명보험"),
    "교보라이프플래닛생명": (
        "교보라이프플래닛생명", "교보라이프플래닛생명보험",
        "교보라이프플래닛", "라이프플래닛",
    ),
    "헥토헬스케어": ("헥토헬스케어", "헥토헬스"),
    "포스코인터내셔널": ("포스코인터내셔널", "포스코인터"),
    "거린에너지": ("거린에너지", "Gurin Energy"),
    # Legal/trading-name equivalence from the issuer's 2026-09-15 Aquis
    # announcement 5922780; unrelated unnamed dealer proposals stay separate.
    "다이렉트불리언": ("다이렉트 불리언", "Direct Bullion", "DB London Ltd"),
    "스택btc": ("스택BTC", "스택 BTC", "Stack BTC"),
    # Sep 15 newstopkorea/47665 names 영광YKMC in the headline and its
    # full Korean legal name in the matching IPO-approval statement.
    "영광와이케이엠씨": ("영광와이케이엠씨", "영광YKMC"),
    # Legal operator and reported short names. The parent 한화갤러리아 and
    # individual property-sale scopes remain separate entities/events.
    "갤러리아타임월드": ("갤러리아타임월드", "갤러리아 타임월드", "한화갤러리아타임월드", "한화갤러리아 타임월드", "타임월드"),
    "미스트랄ai": ("미스트랄", "미스트랄AI", "미스트랄 AI", "Mistral AI", "Mistral"),
    "gs칼텍스": ("GS칼텍스", "GS Caltex"),
    "카리플렉스": ("카리플렉스", "Cariflex"),
    "알에프메디컬": ("알에프메디컬", "RF Medical"),
    "stx엔진": ("STX엔진", "STX Engine"),
    "유암코": ("유암코", "연합자산관리", "UAMCO"),
    "우리은행": ("우리은행", "Woori Bank"),
    "케이뱅크": ("케이뱅크", "K Bank", "Kbank"),
    "웨스팅하우스": ("웨스팅하우스", "Westinghouse"),
    "sk이노베이션": (
        "sk이노베이션",
        "sk이노",
    ),
    "sk아이이테크놀로지": (
        "sk아이이테크놀로지",
        "sk아이이테크",
        "skiet",
    ),
    "에스앤아이코퍼레이션": (
        "에스앤아이코퍼레이션",
        "에스앤아이 코퍼레이션",
        "s&i코퍼레이션",
        "s&i 코퍼레이션",
        "si코퍼레이션",
        "si 코퍼레이션",
    ),
    "sk가스": ("sk가스", "에스케이가스"),
    "sk어드밴스드": (
        "sk어드밴스드",
        "에스케이어드밴스드",
        "sk advanced",
    ),
    "kb국민은행": (
        "kb국민은행",
        "국민은행",
        "국민銀",
        "kb국민",
    ),
    "테크콤뱅크": ("테크콤뱅크", "techcombank"),
    "뤼튼테크놀로지스": ("뤼튼테크놀로지스", "뤼튼"),
    "케이스톤파트너스": ("케이스톤파트너스", "케이스톤"),
    "핌즈": ("핌즈", "pims"),
    "sk하이닉스": (
        "sk하이닉스",
        "sk하닉",
        "sk hynix",
        "skhynix",
    ),
    "ns홈쇼핑": ("ns홈쇼핑", "엔에스홈쇼핑"),
    "홈플러스익스프레스": ("홈플러스익스프레스", "홈플익스프레스", "홈플러스익스", "홈플익스"),
    "ssg닷컴": ("ssg닷컴", "ssgcom", "쓱닷컴"),
    "네이버": ("네이버", "네이버파이낸셜", "네이버페"),
    "두나무": ("두나무",),
    "대한항공": ("대한항공", "korean air"),
    "아시아나항공": ("아시아나항공", "아시아나", "asiana"),
    "sjg세종": ("sjg세종", "에스제이지세종"),
    "맥쿼리": ("맥쿼리", "맥쿼리운용", "맥쿼리자산운용", "맥쿼리 pe", "맥쿼리pe", "macquarie"),
    "얼라인파트너스": ("얼라인파트너스", "얼라인"),
    "mbk파트너스": ("mbk파트너스", "mbk 파트너스", "mbk", "mbk pe", "mbkpe"),
    "현대자산운용": ("현대자산운용", "현대운용"),
    "대원저축은행": ("대원저축은행", "대원상호저축은행"),
    "ta어소시에이츠": ("ta어소시에이츠", "ta어소", "ta associates"),
    "시지바이오": ("시지바이오", "cgbio", "cg bio"),
    "원스토어": ("원스토어",),
    "넥써쓰": ("넥써쓰", "nexus", "nexxus"),
    "삼성전자": ("삼성전자",),
    "lg생활건강": ("lg생활건강", "lg생건"),
    "에이본": ("에이본", "avon"),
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
    "롯데카드": ("롯데카드",),
    "공차": ("공차", "공차코리아"),
    "베인캐피탈": ("베인캐피탈", "베인캐피털", "bain capital"),
    "수협은행": ("수협은행", "sh수협은행", "수협銀"),
    "상상인증권": ("상상인증권",),
    "아폴로": ("아폴로", "apollo"),
    "이지젯": ("이지젯", "easyjet", "easyJet"),
    "오너브": ("오너브",),
    "대양금속": ("대양금속",),
    "sk실트론": ("sk실트론", "sk siltron"),
    "sk시그넷": ("sk시그넷", "sk signet"),
    "kdb생명": ("kdb생명", "KDB생명", "kdb생명보험", "KDB생명보험"),
    "신한금융": ("신한금융", "신한금융지주", "신한금융그룹", "신한"),
    "한국투자금융지주": (
        "한국투자금융지주",
        "한국투자금융",
        "한국금융지주",
        "한투금융",
        "한투지주",
    ),
    # The Nov 10 Biztribune source explicitly spells 한국투자공사(KIC).
    # This legal-entity acronym is unrelated to 한국투자금융지주/한국투자증권.
    "한국투자공사": ("한국투자공사", "KIC"),
    "그래파이": ("그래파이",),
    "anthropic": ("anthropic", "앤트로픽"),
    "decartai": (
        "decartai",
        "decart ai",
        "decart",
        "데카르트ai",
        "데카르트 ai",
        "데카르트",
        "디카트",
    ),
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
    "오스탈usa": ("오스탈usa", "오스탈 usa", "austal usa", "austalusa"),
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
    "에스에프씨": ("에스에프씨", "sfc"),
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
    "kat": ("kat", "한국항공기술", "한국항공기술케이에이티"),
    "케이피티유": ("케이피티유", "kptu"),
    "알루텍": ("알루텍",),
    "아모레퍼시픽": ("아모레퍼시픽", "아모레"),
    "안성공장": ("안성공장", "안성 공장", "아모레 안성공장"),
    "삼성바이오로직스": ("삼성바이오로직스", "삼성바이오", "samsung biologics"),
    "폴리펩타이드": ("폴리펩타이드", "polypeptide"),
    "보스턴다이나믹스": ("보스턴다이나믹스", "boston dynamics"),
    "대구백화점": ("대구백화점",),
    "넘즈ai": ("넘즈ai", "넘즈 ai", "넘즈에이아이"),
    "에버온": ("에버온",),
    "파라택시스이더리움": (
        "파라택시스이더리움",
        "파라택시스 이더리움",
        "파라택시스이더리움주",
        "파라택시스 이더리움 주식회사",
    ),
    "파라택시스코리아": ("파라택시스코리아", "파라택시스 코리아"),
    "동아쏘시오홀딩스": ("동아쏘시오홀딩스", "동아쏘시오 홀딩스"),
    "동아제약": ("동아제약",),
    "가비아": ("가비아", "가이바"),
    "페이팔": ("페이팔", "페이팔 홀딩스", "PayPal", "PayPal Holdings"),
    "우버": ("우버", "Uber"),
    "딜리버리히어로": ("딜리버리히어로", "Delivery Hero"),
    "우아한형제들": ("우아한형제들", "배달의민족", "배민"),
    "오스코텍": ("오스코텍",),
    "에이프릴바이오": ("에이프릴바이오", "에이프릴 바이오"),
    "티케이지휴켐스": ("티케이지휴켐스", "TKG휴켐스", "TKG Huchems"),
    "콥틱": ("콥틱", "브리즘", "KOPTI"),
    "워너브러더스": (
        "워너브러더스",
        "워너브라더스",
        "워너 브러더스",
        "워너 브라더스",
        "워너브로스",
        "Warner Bros",
        "Warner Brothers",
    ),
    # Payward is Kraken's legal parent.  Korean headlines often replace both
    # legal names with descriptions of the parent and the acquired wallet
    # product, so keep these aliases narrow to the two transaction parties.
    "페이워드": ("페이워드", "payward", "크라켄 모회사"),
    "매직랩스": ("매직랩스", "매직 랩스", "magic labs", "매직 지갑"),
    "sk오션플랜트": (
        "sk오션플랜트",
        "sk 오션플랜트",
        "오션플랜트",
    ),
    "티케이지애강": (
        "티케이지애강",
        "tkg애강",
        "애강",
    ),
    # The particle-aware extractor can read the final syllable in
    # ``아인스스카이가`` as a subject marker and emit ``아인스스카``.
    # Preserve the verified legal name as the canonical event identity.
    "아인스스카이": (
        "아인스스카이",
        "아인스스카",
    ),
    "현대엔지니어링": (
        "현대엔지니어링",
        "현대eng",
        "현대 eng",
    ),
    "한국전기차충전서비스": (
        "한국전기차충전서비스",
        "한충전",
    ),
    "스페이스x": ("스페이스x", "space x", "spacex"),
    "코그니션": ("코그니션", "cognition"),
}
ENTITY_REGISTRY = EntityRegistry(
    CANONICAL_ENTITY_ALIASES,
    entity_ids={
        "에스에프씨": "entity:company:sfc",
    },
)
_ACTIVE_ENTITY_REGISTRY: ContextVar[EntityRegistry | None] = ContextVar(
    "active_entity_registry",
    default=None,
)
_ACTIVE_ISSUE_KEY_CACHE: ContextVar[dict[int, str] | None] = ContextVar(
    "active_issue_key_cache",
    default=None,
)
_ACTIVE_CANONICAL_COMPANY_CACHE: ContextVar[
    dict[int, tuple[str, ...]] | None
] = ContextVar(
    "active_canonical_company_cache",
    default=None,
)
_COMPANY_EXTRACTION_CACHE: OrderedDict[
    tuple[str, str, str, str, str, str], tuple[str, ...]
] = OrderedDict()
_COMPANY_EXTRACTION_CACHE_MAX = 2048


def _entity_registry() -> EntityRegistry:
    return _ACTIVE_ENTITY_REGISTRY.get() or ENTITY_REGISTRY


@contextmanager
def entity_identity_context(
    items: Sequence[ClassifiedItem],
    *,
    inherit_active: bool = True,
) -> Iterator[EntityRegistry]:
    active = _ACTIVE_ENTITY_REGISTRY.get()
    if active is not None and inherit_active:
        yield active
        return

    references = _observed_entity_references(items)
    registry = ENTITY_REGISTRY.with_entity_references(references)
    registry = registry.with_filing_names((group for item in items for group in identity_alias_groups(item.item)), references)
    registry = registry.with_bilingual_legal_names(_verified_dart_bilingual_target_names(items))
    registry = registry.with_observed_names(_observed_entity_names(items))
    token = _ACTIVE_ENTITY_REGISTRY.set(registry)
    try:
        yield registry
    finally:
        _ACTIVE_ENTITY_REGISTRY.reset(token)


def entity_name_variants(value: str) -> tuple[str, ...]:
    return _entity_registry().variants(value)


def _verified_dart_bilingual_target_names(items: Sequence[ClassifiedItem]) -> list[str]:
    names = []
    for classified in items:
        item, meta = classified.item, classified.item.metadata
        if item.origin != 'dart' or meta.get('dart_detail_status') != 'ok':
            continue
        fields, roles = meta.get('transaction_material_fields'), meta.get('transaction_party_roles')
        if not isinstance(fields, dict) or not isinstance(roles, dict):
            continue
        target = str(fields.get('target') or '').strip()
        role_targets = roles.get('target', [])
        if isinstance(role_targets, list) and target and target in role_targets:
            names.append(target)
    return names


def _cached_extract_companies(item: NewsItem) -> list[str]:
    """Cache pure company extraction by the complete observable item input."""

    key = (
        str(getattr(item, "title", "")),
        str(getattr(item, "raw_snippet", "")),
        str(getattr(item, "source", "")),
        str(getattr(item, "origin", "")),
        str(getattr(item, "published_at", "")),
        repr(getattr(item, "metadata", {})),
    )
    cached = _COMPANY_EXTRACTION_CACHE.get(key)
    if cached is not None:
        _COMPANY_EXTRACTION_CACHE.move_to_end(key)
        return list(cached)
    values = tuple(extract_companies(item))
    _COMPANY_EXTRACTION_CACHE[key] = values
    _COMPANY_EXTRACTION_CACHE.move_to_end(key)
    if len(_COMPANY_EXTRACTION_CACHE) > _COMPANY_EXTRACTION_CACHE_MAX:
        _COMPANY_EXTRACTION_CACHE.popitem(last=False)
    return list(values)


@contextmanager
def _cluster_identity_cache_context() -> Iterator[None]:
    """Reuse immutable per-item identity work within one clustering pass."""

    if _ACTIVE_ISSUE_KEY_CACHE.get() is not None:
        yield
        return
    issue_token = _ACTIVE_ISSUE_KEY_CACHE.set({})
    company_token = _ACTIVE_CANONICAL_COMPANY_CACHE.set({})
    try:
        yield
    finally:
        _ACTIVE_CANONICAL_COMPANY_CACHE.reset(company_token)
        _ACTIVE_ISSUE_KEY_CACHE.reset(issue_token)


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
    "sk이노베이션skiet합병": "merger",
    "lg생활건강에이본매각": "acquisition",
    "kdb생명": "acquisition",
    "신한은행카디프생명보유분한투": "stake-sale",
    "카카오뱅크몽골m뱅크": "strategic-stake",
    "홈플러스매각": "acquisition",
    "네이버진도그린태양광": "strategic-stake",
    "현대홈쇼핑분할합병": "governance-analysis",
    "앤트로픽데카르트": "acquisition",
    "태광산업케이조선": "failed-deal",
    "fcp에스원": "shareholder-activism",
    "롯데손보매각": "acquisition",
    "롯데카드매각": "acquisition",
    "공차매각": "acquisition",
    "아폴로이지젯": "acquisition",
    "수협상상인증권": "acquisition",
    "골프존홀딩스공개매수": "take-private",
    "위메이드네오펄스매각": "acquisition",
    "한화생명애큐온": "acquisition",
    "싸이터시리즈a": "startup-funding",
    "씨아이에스케미칼엘앤에프투자": "strategic-stake",
    "예별손보매각": "acquisition",
    "트웰브랩스투자": "startup-funding",
    "롯데렌탈tpg": "acquisition",
    "한화오스탈usa": "acquisition",
    "노랑통닭매각": "acquisition",
    "에이치라인sw석탄수송사업": "acquisition",
    "이지스케이트윈타워": "acquisition",
    "한미임종훈지분매각": "control-transfer",
    "태광산업트러스톤": "shareholder-activism",
    "광진실업최대주주변경": "control-transfer",
    "베노티앤알최대주주변경": "control-transfer",
    "애드바이오텍자산양수도": "control-transfer",
    "ta어소시에이츠시지바이오": "acquisition",
    "대한항공아시아나합병": "regulatory",
    "네이버두나무": "regulatory",
    "카카오게임즈라인게임즈합병": "merger",
    "대동로보틱스투자": "startup-funding",
    "워트인텔리전스시리즈b": "startup-funding",
    "카이버스sb파트너스투자": "startup-funding",
    "비엔엠컴퍼니데일리북스투자": "strategic-stake",
    "한미신동국지분확대": "shareholder-activism",
    "한화그룹승계": "shareholder-activism",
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
    "대구백화점매각": "acquisition",
    "삼성sdi삼성디스플레이지분매각": "acquisition",
    "넘즈ai투자": "startup-funding",
    "에버온ipo": "capital-market",
    "gs건설서초타워": "acquisition",
    "템퍼스퍼스날리스": "acquisition",
    "넷플릭스인터포지티브": "acquisition",
    "스페이스x코그니션": "acquisition",
    "인텔렉추얼데이터프론테오코리아": "acquisition",
    "팍스톤씨엠디기술단": "acquisition",
    "dl그룹카리플렉스": "acquisition",
    "dl그룹dl모터스": "acquisition",
    "kcc롯데건자재": "acquisition",
    "sksk시그넷": "take-private",
    "라포랩스sk스토아": "acquisition",
    "sk스토아매각": "acquisition",
    "우버딜리버리히어로": "acquisition",
    "테일러메이드매각": "acquisition",
    "한국앤컴퍼니렌터카검토": "acquisition",
    "sk하이닉스키옥시아지분관측": "strategic-stake",
    "sk하이닉스키옥시아인수관측": "acquisition",
    "bnkjb합병반대": "shareholder-activism",
    "롯데시티호텔매각": "acquisition",
    "sk실트론매각": "acquisition",
    "cj제일제당전분당매각": "acquisition",
    "토스토스페이먼츠합병": "merger",
    "bnkjb합병": "merger",
    "fifa월드컵자회사": "strategic-stake",
    "엠아이디시리즈a": "startup-funding",
    "상법개정:충실의무": "legal-reform",
    "상법개정:집중투표": "legal-reform",
    "상법개정:감사위원": "legal-reform",
    "상법개정:전자주총": "legal-reform",
    "상법개정:자사주": "legal-reform",
    "상법개정:합병비율": "legal-reform",
    "상법개정:다중대표소송": "legal-reform",
    "상법개정:시행효과:배당": "legal-reform",
    "자본시장법개정:의무공개매수": "legal-reform",
    "자본시장법개정:자사주": "legal-reform",
    "자본시장법개정:합병비율": "legal-reform",
    "자본시장법개정:대량보유보고": "legal-reform",
    "자본시장법개정:공개매수": "legal-reform",
    "자본시장법개정:공시": "legal-reform",
    "자본시장법개정:시행효과:배당": "legal-reform",
    "이지스두산타워": "acquisition",
    "알에프텍에코볼트합병": "merger",
    "kb국민은행테크콤뱅크": "acquisition",
}
_SK_INNOVATION_SKIET_MERGER_DART_RECEIPTS = {
    "20260825000420",
    "20260825000424",
}


@dataclass(slots=True)
class IssueCluster:
    key: str
    representative: ClassifiedItem
    items: list[ClassifiedItem]


def cluster_event_id(cluster_or_items: IssueCluster | Sequence[ClassifiedItem]) -> str:
    """Return an input-order-independent identity for a clustered event.

    Ownership transactions that change labels as they progress (for example,
    tender offer -> shareholder reaction -> share-transfer filing) use the
    transaction subject rather than the current article's label or
    representative.  Other clusters retain their existing issue-key identity.
    """

    if isinstance(cluster_or_items, IssueCluster):
        items = cluster_or_items.items
    else:
        items = list(cluster_or_items)
    if not items:
        raise ValueError("cluster_event_id requires at least one item")
    with entity_identity_context(items):
        with _cluster_identity_cache_context():
            return _cluster_event_id_for_items(items)


def verified_typed_event_key(cluster_or_items: IssueCluster | Sequence[ClassifiedItem]) -> str:
    """Rebuild typed identity from source observations, not a saved key prefix.

    Callers comparing a proposed history ID must require exact equality. Every
    member must independently support the typed event after narrowly scoped
    reconciliation; stale or forged canonical metadata cannot establish trust.
    """
    source = cluster_or_items.items if isinstance(cluster_or_items, IssueCluster) else cluster_or_items
    items = deepcopy(list(source))
    if not items:
        return ""
    for item in items:
        item.item.metadata.pop('subsidiary_sale_rumor_evidence', None)
        if rumor := subsidiary_sale_rumor_evidence(item.item.title, item.item.raw_snippet):
            item.item.metadata['subsidiary_sale_rumor_evidence'] = rumor
        item.item.metadata.pop("joint_acquisition_evidence", None)
        evidence = joint_acquisition_evidence(item.item.title, item.item.raw_snippet)
        if evidence:
            item.item.metadata["joint_acquisition_evidence"] = evidence
        item.item.metadata.pop("scoped_asset_evidence", None)
        asset = scoped_asset_transaction_evidence(item.item.title, item.item.raw_snippet)
        if asset:
            item.item.metadata["scoped_asset_evidence"] = asset
    with entity_identity_context(items):
        with _cluster_identity_cache_context():
            _reconcile_joint_acquisitions(items)
            _reconcile_ownership_statistics(items)
            _reconcile_portfolio_responses(items)
            _reconcile_scoped_assets(items)
            keys = {_acquisition_inquiry_key(item) or _dart_business_transfer_key(item) or _ownership_statistics_key(item) or _portfolio_response_key(item) or _joint_acquisition_key(item) or _scoped_asset_key(item) or _subsidiary_rumor_key(item) or _coordinated_affiliate_merger_key(item) for item in items}
            merger_keys = {key for key in keys if key.startswith("deal:") and key.endswith("|merger")}
            if len(merger_keys) == 1 and keys - merger_keys == {""}:
                # "경남은행 합병 논의 중단하라" names one side of the merger the
                # other reports name in full.
                merger = next(iter(merger_keys))
                parties = merger.removeprefix("deal:").removesuffix("|merger").split("|")
                if all(_coordinated_affiliate_merger_key(item) == merger or (
                        "합병" in item.item.title
                        and any(_entity_occurs_in_title(party, _normalize(item.item.title)) for party in parties))
                       for item in items):
                    return merger
            return next(iter(keys)) if len(keys) == 1 and "" not in keys else ""


def _business_unit_label(value: str) -> str:
    label = _normalize(value).replace("사업부문", "사업부").replace("영업부문", "사업부")
    return "특수사업부" if label == "특수사업" else label


def _acquisition_inquiry_key(item: ClassifiedItem) -> str:
    if item.item.origin == "dart":
        return ""
    inquiry = acquisition_inquiry_evidence(item.item.title, item.item.raw_snippet)
    if not inquiry:
        return ""
    actor, target = compact_entity_text(inquiry["actor"]), compact_entity_text(inquiry["target"])
    if not actor or not target or actor == target:
        return ""
    if inquiry["role"] == "analysis":
        return f"report:inquiry-analysis:{actor}|{target}|{inquiry['angle']}"
    if inquiry["role"] != "disclosure":
        return ""
    # The named principal may be a person who explored financing. Do not
    # substitute a parent group or a law firm incidentally in the snippet.
    return f"deal:{actor}|{target}|acquisition-inquiry"


def source_bound_inquiry_parties(cluster: IssueCluster) -> tuple[str, str] | None:
    """Return the named principal and target only if every source agrees."""
    keys = {_acquisition_inquiry_key(member) for member in cluster.items}
    if len(keys) != 1 or "" in keys:
        return None
    primary = cluster.representative.item
    evidence = acquisition_inquiry_evidence(primary.title, primary.raw_snippet)
    return evidence["actor"], evidence["target"]


def _joint_acquisition_key(item: ClassifiedItem) -> str:
    evidence = item.item.metadata.get("canonical_joint_acquisition") or item.item.metadata.get("joint_acquisition_evidence")
    if not isinstance(evidence, dict):
        return ""
    target = _canonical_company_name(str(evidence.get("target") or ""))
    buyers = {_canonical_company_name(str(value)) for value in evidence.get("buyers", [])} - {"", target}
    if not target or len(buyers) < 2:
        return ""
    return "deal:" + "|".join(sorted({target, *buyers})) + "|acquisition"


def _reconcile_joint_acquisitions(items: Sequence[ClassifiedItem]) -> None:
    evidence_rows = []
    relations: dict[tuple[str, str], set[str]] = {}
    for item in items:
        item.item.metadata.pop("canonical_joint_acquisition", None)
        evidence = item.item.metadata.get("joint_acquisition_evidence")
        if not isinstance(evidence, dict):
            continue
        target = _canonical_company_name(str(evidence["target"]))
        evidence_rows.append((item, evidence, target))
        for group, buyer in evidence.get("group_representatives", {}).items():
            relations.setdefault((target, _canonical_company_name(group)), set()).add(_canonical_company_name(buyer))
    for item, evidence, target in evidence_rows:
        buyers = []
        for raw in evidence["buyers"]:
            buyer = _canonical_company_name(str(raw))
            group = _canonical_company_name(str(raw).removesuffix("그룹"))
            represented = relations.get((target, group), set())
            buyers.append(next(iter(represented)) if len(represented) == 1 else buyer)
        if len(set(buyers)) >= 2:
            item.item.metadata["canonical_joint_acquisition"] = {
                "target": target, "buyers": sorted(set(buyers)),
                "source": "same_target_explicit_group_representation",
            }


def _ownership_statistics_key(item: ClassifiedItem) -> str:
    evidence = item.item.metadata.get("canonical_ownership_statistics") or {}
    if not isinstance(evidence, dict) or not evidence.get("as_of") or not evidence.get("leader"):
        return ""
    return "report:owner-shareholdings:" + ":".join(
        _normalize(str(evidence.get(field) or "unknown"))
        for field in ("organisation", "as_of", "population", "leader")
    )


def _portfolio_response_key(item: ClassifiedItem) -> str:
    evidence = item.item.metadata.get("canonical_portfolio_response") or {}
    if not isinstance(evidence, dict) or not all(evidence.get(key) for key in ("speaker", "as_of", "subjects", "claim_signature")):
        return ""
    return "report:portfolio-response:" + ":".join((
        _normalize(str(evidence["speaker"])), _normalize(str(evidence["as_of"])),
        "|".join(sorted(_normalize(str(subject)) for subject in evidence["subjects"])),
        _normalize(str(evidence["claim_signature"])),
    ))


def _reconcile_portfolio_responses(items: Sequence[ClassifiedItem]) -> None:
    """Join a response only on named subjects and the same explicit claim.

    A short subject can expand locally only when another named portfolio
    subject and the exact financing claim independently match. Ambiguous
    expansions and subsets remain separate; no corporate aliases are saved.
    """
    observations = []
    for item in items:
        item.item.metadata.pop("canonical_portfolio_response", None)
        evidence = portfolio_finance_rebuttal_evidence(item.item.title, item.item.raw_snippet)
        if not evidence or not item.item.published_at:
            continue
        published = item.item.published_at.astimezone(timezone(timedelta(hours=9))).date()
        # A publisher's next-day repost is not a new statement. Only a date
        # explicitly attached to the statement itself distinguishes editions.
        day = "undated"
        if evidence.get("statement_date"):
            date_parts = re.fullmatch(r"(?:(20\d{2})년)?(?:(\d{1,2})월)?(\d{1,2})일", str(evidence["statement_date"]))
            if not date_parts:
                continue
            year, month, date = date_parts.groups()
            try:
                issued = published.replace(year=int(year or published.year), month=int(month or published.month), day=int(date))
                if issued > published and not year:
                    if month:
                        issued = issued.replace(year=issued.year - 1)
                    else:
                        previous_month = published.replace(day=1) - timedelta(days=1)
                        issued = previous_month.replace(day=int(date))
                if issued > published:
                    continue
            except ValueError:
                continue
            day = issued.isoformat()
        speaker = _canonical_company_name(str(evidence["speaker"]))
        subjects = {_canonical_company_name(str(value)) for value in evidence["targets"]} - {"", speaker}
        if subjects:
            observations.append((item, subjects, speaker, day, str(evidence["claim_signature"]), published.isoformat()))
    groups: dict[tuple[str, str, str], list[tuple[ClassifiedItem, set[str]]]] = {}
    for item, subjects, speaker, day, claim, published in observations:
        if day == "undated":
            contemporaries = [row for row in observations if row[2] == speaker and row[4] == claim and row[5] == published]
            connected = set(subjects)
            previous = set()
            while previous != connected:
                previous = set(connected)
                for _, other_subjects, *_ in contemporaries:
                    if connected.intersection(other_subjects):
                        connected.update(other_subjects)
            dates = {row[3] for row in contemporaries if row[3] != "undated" and connected.intersection(row[1])}
            if len(dates) == 1:
                day = next(iter(dates))
        groups.setdefault((speaker, day, claim), []).append((item, subjects))
    for (speaker, day, claim), rows in groups.items():
        expansions: dict[str, set[str]] = {}
        for _, left in rows:
            for _, right in rows:
                if len(left) < 2 or len(right) < 2 or not left.intersection(right):
                    continue
                a, b = left - right, right - left
                if len(a) != 1 or len(b) != 1:
                    continue
                short, long = sorted((next(iter(a)), next(iter(b))), key=len)
                if len(short) >= 3 and long.startswith(short) and long != short:
                    expansions.setdefault(short, set()).add(long)
        resolved = [(item, {next(iter(expansions[name])) if len(expansions.get(name, set())) == 1 else name for name in subjects})
                    for item, subjects in rows]
        subject_sets = {frozenset(subjects) for _, subjects in resolved}
        anchors = {subjects for subjects in subject_sets if not any(subjects < other for other in subject_sets)}
        for item, subjects in resolved:
            matches = [anchor for anchor in anchors if subjects.issubset(anchor)]
            canonical = set(matches[0]) if len(matches) == 1 else subjects
            item.item.metadata["canonical_portfolio_response"] = {
                "speaker": speaker, "as_of": day, "subjects": sorted(canonical), "claim_signature": claim,
                "source_urls": sorted({source.item.url for source, topic in resolved if topic.issubset(canonical)}),
                "source": "same_statement_named_subjects_and_identical_past_finance_claim",
            }


def _subsidiary_rumor_key(item: ClassifiedItem) -> str:
    rumor = item.item.metadata.get('subsidiary_sale_rumor_evidence')
    if not rumor:
        return ''
    return f"report:subsidiary-sale-rumor:{rumor['jurisdiction']}:{_canonical_company_name(rumor['target'])}"


def _scoped_asset_key(item: ClassifiedItem) -> str:
    evidence = item.item.metadata.get("canonical_scoped_asset") or item.item.metadata.get("scoped_asset_evidence")
    if not isinstance(evidence, dict) or not evidence.get("asset"):
        return ""
    asset = _normalize(str(evidence["asset"]))
    if evidence.get("kind") == "property" and evidence.get("buyer"):
        return "asset-acquisition:" + _canonical_company_name(evidence["buyer"]) + ":" + asset
    if evidence.get("kind") == "business_unit" and evidence.get("seller"):
        return "asset-sale:" + _canonical_company_name(evidence["seller"]) + ":" + asset + ":" + _canonical_company_name(evidence.get("buyer") or "unknown")
    return ""


def _reconcile_scoped_assets(items: Sequence[ClassifiedItem]) -> None:
    groups: dict[tuple[str, str], list[tuple[ClassifiedItem, dict]]] = {}
    for item in items:
        item.item.metadata.pop("canonical_scoped_asset", None)
        evidence = item.item.metadata.get("scoped_asset_evidence")
        if not isinstance(evidence, dict):
            continue
        if evidence.get("kind") == "property" or evidence.get("source") == "subsidiary_owned_business_sale":
            item.item.metadata["canonical_scoped_asset"] = dict(evidence)
        elif evidence.get("kind") in {"business_unit", "business_unit_hint"}:
            groups.setdefault((_canonical_company_name(evidence["seller"]), evidence["product"]), []).append((item, evidence))
    for rows in groups.values():
        explicit = [evidence for _, evidence in rows if evidence["kind"] == "business_unit"]
        places = {evidence["place"] for evidence in explicit if evidence.get("place")}
        buyers = {_canonical_company_name(evidence["buyer"]) for evidence in explicit if evidence.get("buyer")}
        if not explicit or len(places) > 1 or len(buyers) > 1:
            continue
        exemplar = max(explicit, key=lambda evidence: (bool(evidence.get("place")), bool(evidence.get("buyer"))))
        canonical = dict(exemplar)
        canonical["buyer"] = next(iter(buyers), "")
        canonical["place"] = next(iter(places), "")
        canonical["asset"] = canonical["place"] + canonical["product"] + "사업"
        canonical["evidence_urls"] = sorted({item.item.url for item, evidence in rows if evidence["kind"] == "business_unit"})
        for item, _ in rows:
            item.item.metadata["canonical_scoped_asset"] = dict(canonical)
            item.item.metadata["transaction_party_roles"] = {
                "seller": [canonical["seller"]], "target": [canonical["asset"]],
                **({"buyer": [canonical["buyer"]]} if canonical["buyer"] else {}),
            }


def _reconcile_ownership_statistics(items: Sequence[ClassifiedItem]) -> None:
    groups: dict[tuple[str, str], list[tuple[ClassifiedItem, dict]]] = {}
    for item in items:
        item.item.metadata.pop("canonical_ownership_statistics", None)
        evidence = ownership_statistics_evidence(item.item.title, item.item.raw_snippet)
        if not evidence or not evidence.get("leader") or not item.item.published_at:
            continue
        published = item.item.published_at.astimezone(timezone(timedelta(hours=9)))
        row = dict(evidence)
        if row.get("as_of"):
            match = re.fullmatch(r"(?:(\d{1,2})월)?(\d{1,2})일", row["as_of"])
            if match:
                try:
                    row["as_of"] = date(published.year, int(match[1] or published.month), int(match[2])).isoformat()
                except ValueError:
                    row.pop("as_of", None)
        if row.get("period") in {"올해", "지난해", "작년"}:
            row["period"] = str(published.year - int(row["period"] != "올해")) + "년"
        if row.get("as_of"):
            item.item.metadata["canonical_ownership_statistics"] = dict(row)
        # Only this delivery's same-day observations can complete absent report
        # dimensions. The resulting ID uses the explicit survey cutoff, never
        # the publication date, so a later outlet does not create a new survey.
        groups.setdefault((published.date().isoformat(), row["leader"]), []).append((item, row))
    for rows in groups.values():
        dimensions = {field: {row[field] for _, row in rows if row.get(field)}
                      for field in ("organisation", "as_of", "population", "leader", "period")}
        if any(len(values) > 1 for values in dimensions.values()):
            continue
        merged = {field: next(iter(values)) for field, values in dimensions.items() if values}
        if not merged.get("as_of"):
            continue
        merged["evidence_urls"] = sorted({item.item.url for item, _ in rows})
        for item, _ in rows:
            item.item.metadata["canonical_ownership_statistics"] = dict(merged)


def _business_unit_subject(item: ClassifiedItem) -> str:
    evidence = item.item.metadata.get("canonical_business_unit") or item.item.metadata.get("business_unit_evidence")
    if not isinstance(evidence, dict):
        return ""
    owner = _canonical_company_name(str(evidence.get("seller") or ""))
    buyer = _canonical_company_name(str(evidence.get("buyer") or ""))
    asset = _business_unit_label(str(evidence.get("asset") or ""))
    if asset == "방산":
        asset = "방산사업"
    if not owner or not buyer or owner == buyer or not asset:
        return ""
    return owner + asset


def _reconcile_business_unit_labels(items: Sequence[ClassifiedItem]) -> None:
    """Share only explicitly evidenced unit synonyms within one owner/buyer pair.

    A generic "특수사업부" may not bridge defence and rail units. A label
    whose evidence points at more than one qualified unit stays unresolved.
    """
    grouped: dict[tuple[str, str], list[tuple[ClassifiedItem, dict]]] = {}
    for item in items:
        item.item.metadata.pop("canonical_business_unit", None)
        evidence = item.item.metadata.get("business_unit_evidence")
        if not isinstance(evidence, dict):
            continue
        pair = tuple(_canonical_company_name(str(evidence.get(role) or "")) for role in ("seller", "buyer"))
        if all(pair) and pair[0] != pair[1]:
            grouped.setdefault(pair, []).append((item, evidence))
    for pair, rows in grouped.items():
        mappings: dict[str, set[str]] = {}
        for _item, evidence in rows:
            labels = {_business_unit_label(str(label)) for label in evidence.get("asset_aliases", [])}
            if len(labels) < 2:
                continue
            qualifiers = {
                re.sub(r"(?:특수)?(?:사업부|사업)$", "", label)
                for label in labels
            } - {"", "특수"}
            if len(qualifiers) != 1:
                continue
            qualifier = next(iter(qualifiers))
            canonical = qualifier + ("특수사업부" if any("특수사업부" in label for label in labels) else "사업")
            for label in labels | {canonical}:
                mappings.setdefault(label, set()).add(canonical)
        for label, candidates in mappings.items():
            qualifiers = {re.sub(r"(?:특수)?(?:사업부|사업)$", "", value) for value in candidates}
            if len(qualifiers) == 1:
                mappings[label] = {max(candidates, key=lambda value: ("특수사업부" in value, len(value)))}
        for item, evidence in rows:
            labels = {_business_unit_label(str(label)) for label in evidence.get("asset_aliases", [])}
            # Prefer the named/qualified label over a shared generic label.
            qualified = {label for label in labels if label not in {"사업부", "특수사업부", "사업"}}
            candidates = set().union(*(mappings.get(label, set()) for label in (qualified or labels)))
            qualifiers = {re.sub(r"(?:특수)?(?:사업부|사업)$", "", value) for value in candidates}
            if candidates and len(qualifiers) == 1:
                candidates = {max(candidates, key=lambda value: ("특수사업부" in value, len(value)))}
            if len(candidates) == 1:
                item.item.metadata["canonical_business_unit"] = {
                    "seller": pair[0], "buyer": pair[1], "asset": next(iter(candidates)),
                }


def _personnel_event_key(item: ClassifiedItem) -> str:
    subject = headline_personnel_change_subject(item.item.title)
    if not subject:
        return ""
    kind = "rename" if re.search(r"사명\s*변경", item.item.title) else "executive-departure"
    actors = {
        match["actor"] for match in re.finditer(
            r"(?P<actor>[가-힣]{2,4})\s+(?:공동\s*)?(?:대표이사|대표|회장|사장)",
            item.item.title,
        ) if match["actor"] != subject
    }
    reverse = re.match(rf"(?P<actor>[가-힣]{{2,4}})\s+{re.escape(subject)}\s+", item.item.title)
    if reverse:
        actors.add(reverse["actor"])
    suffix = ":" + "|".join(sorted(actors)) if actors else ""
    return f"governance:{_canonical_company_name(subject)}:{kind}{suffix}"


def _succession_evidence(item: ClassifiedItem) -> dict:
    value = item.item.metadata.get("canonical_succession") or item.item.metadata.get("governance_succession_evidence")
    return value if isinstance(value, dict) else {}


def _succession_event_key(item: ClassifiedItem) -> str:
    if gift := disclosed_family_gift(item.item.title, item.item.raw_snippet):
        return f"governance:{_canonical_company_name(gift[0])}:family-stake:{gift[1]}"
    evidence = _succession_evidence(item)
    company = _canonical_company_name(str(evidence.get("company") or ""))
    recipient = str(evidence.get("recipient") or "")
    if company and recipient:
        donor = str(evidence.get("donor") or "")
        actors = f"{_normalize(donor)}|{_normalize(recipient)}" if donor else _normalize(recipient)
        return f"governance:{company}:succession:{actors}"
    return ""


def _reconcile_governance_successions(items: Sequence[ClassifiedItem]) -> None:
    """Complete anonymous recipient coverage only from a unique same-day event.

    The issuer, succession method and any named donor must agree. A company
    with two recipients cannot use an anonymous story to bridge the gifts.
    """
    known_companies = {
        str(e["company"]) for item in items
        if isinstance(e := item.item.metadata.get("governance_succession_evidence"), dict)
        and e.get("company")
    }
    for item in items:
        if item.item.metadata.get("governance_succession_evidence") or item.event_type != "governance":
            continue
        text = f"{item.item.title} {item.item.raw_snippet}"
        matches = {
            company for company in known_companies
            if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(company)}(?=$|[^가-힣A-Za-z0-9]|[은는이가의])", item.item.title)
            or (re.search(r"양자|양아들|입양", item.item.title) and re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(company)}\s+(?:지분|주식)", item.item.raw_snippet,
            ))
        }
        if len(matches) == 1:
            evidence = governance_succession_evidence(item.item.title, item.item.raw_snippet, company_hint=next(iter(matches)))
            if evidence:
                item.item.metadata["governance_succession_evidence"] = evidence
                item.item.metadata["companies"] = [evidence["company"]]
    anchors: dict[tuple[str, str], list[dict]] = {}
    for item in items:
        item.item.metadata.pop("canonical_succession", None)
        item.item.metadata.pop("succession_identity_ambiguous", None)
        evidence = item.item.metadata.get("governance_succession_evidence")
        if isinstance(evidence, dict) and evidence.get("recipient"):
            key = (_canonical_company_name(str(evidence["company"])), str(evidence["method"]))
            anchors.setdefault(key, []).append(evidence)
    for item in items:
        evidence = item.item.metadata.get("governance_succession_evidence")
        if not isinstance(evidence, dict):
            continue
        key = (_canonical_company_name(str(evidence["company"])), str(evidence["method"]))
        candidates = anchors.get(key, [])
        if key[1] == "share-succession" and evidence.get("donor"):
            candidates = candidates + [a for (company, _method), rows in anchors.items()
                                       if company == key[0] for a in rows
                                       if a.get("donor") == evidence["donor"]]
        compatible = [a for a in candidates if not (
            a.get("donor") and evidence.get("donor") and a["donor"] != evidence["donor"]
        )]
        if evidence.get("recipient"):
            compatible = [a for a in compatible if a["recipient"] == evidence["recipient"]]
        recipients = {str(a["recipient"]) for a in compatible}
        donors = {str(a["donor"]) for a in compatible if a.get("donor")}
        if (not evidence.get("recipient") and len(recipients) > 1) or (
            not evidence.get("donor") and len(donors) > 1
        ):
            item.item.metadata["succession_identity_ambiguous"] = True
        if len(recipients) == 1 and len(donors) <= 1 and (not evidence.get("recipient") or not evidence.get("donor")):
            item.item.metadata["canonical_succession"] = {
                **evidence, "recipient": next(iter(recipients)),
                "donor": evidence.get("donor") or next(iter(donors), ""),
                "source": "unique_same_delivery_company_method_recipient",
            }


def cluster_items(items: list[ClassifiedItem]) -> list[IssueCluster]:
    bind_value_reports(items)
    with entity_identity_context(items):
        with _cluster_identity_cache_context():
            return _cluster_items_with_entity_identity(items)


def _cluster_items_with_entity_identity(
    items: list[ClassifiedItem],
) -> list[IssueCluster]:
    if not items:
        return []
    _reconcile_business_unit_labels(items)
    _reconcile_governance_successions(items)
    _reconcile_joint_acquisitions(items)
    _reconcile_ownership_statistics(items)
    _reconcile_portfolio_responses(items)
    _reconcile_scoped_assets(items)
    _mark_conflicting_dart_business_terms(items)

    # Pairwise connected components make the result independent of which
    # article happened to become the representative first.  The previous
    # greedy pass could miss A-C when A-B and B-C expressed different stages.
    parents = list(range(len(items)))
    keys = [issue_key(item) for item in items]
    tranches_by_funding_key: dict[str, set[str]] = {}
    for item, key in zip(items, keys):
        if key.startswith('funding:'):
            tranches_by_funding_key.setdefault(key, set()).update(funding_headline_tranches(item))
    enforcement_assignments = _enforcement_anchor_assignments(items)
    keys = [enforcement_assignments.get(id(item), key) for item, key in zip(items, keys)]
    component_members = [{index} for index in range(len(items))]
    component_event_ids = [_component_conflict_event_ids(item) for item in items]
    spac_targets_by_subject: dict[str, set[str]] = {}
    for key in keys:
        spac_identity = _parse_spac_merger_key(key)
        if not spac_identity or not spac_identity[1]:
            continue
        spac_targets_by_subject.setdefault(spac_identity[0], set()).add(
            spac_identity[1]
        )
    ambiguous_spac_subjects = {
        subject
        for subject, targets in spac_targets_by_subject.items()
        if len(targets) > 1
    }
    named_regulatory_owner_scopes: dict[str, set[str]] = {}
    stable_regulatory_owner_scopes: dict[str, set[str]] = {}
    for item, key in zip(items, keys):
        asset = _named_regulatory_transaction_asset(item.item.title)
        if not asset:
            continue
        owner_scope = _explicit_named_regulatory_asset_owner_scope(item, asset)
        if owner_scope:
            named_regulatory_owner_scopes.setdefault(asset, set()).add(
                owner_scope
            )
        key_parts = _parse_regulatory_asset_key(key)
        if key_parts and key_parts[1] == asset:
            stable_regulatory_owner_scopes.setdefault(asset, set()).add(
                key_parts[0]
            )
    unambiguous_regulatory_asset_scopes = {
        asset: next(iter(stable_scopes))
        for asset, stable_scopes in stable_regulatory_owner_scopes.items()
        if len(stable_scopes) == 1
        and named_regulatory_owner_scopes.get(asset, set()).issubset(
            stable_scopes
        )
    }

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left_index: int, right_index: int) -> None:
        left_root = find(left_index)
        right_root = find(right_index)
        if left_root == right_root:
            return
        if any(
            transaction_scope_conflict(items[a], items[b])
            for a in component_members[left_root]
            for b in component_members[right_root]
        ):
            return
        combined_indices = component_members[left_root] | component_members[right_root]
        funding_members = [items[index] for index in combined_indices if keys[index].startswith("funding:")]
        if len(funding_members) > 1 and not funding_items_compatible(funding_members, allow_undated=True):
            return
        left_event_ids = component_event_ids[left_root]
        right_event_ids = component_event_ids[right_root]
        left_kai_directions = {
            value
            for value in left_event_ids
            if value.startswith("kai-stake-direction:")
        }
        right_kai_directions = {
            value
            for value in right_event_ids
            if value.startswith("kai-stake-direction:")
        }
        if (
            left_kai_directions
            and right_kai_directions
            and left_kai_directions.isdisjoint(right_kai_directions)
        ):
            return
        if left_event_ids and right_event_ids and left_event_ids.isdisjoint(right_event_ids):
            return
        if left_root < right_root:
            parents[right_root] = left_root
            component_event_ids[left_root].update(right_event_ids)
            component_members[left_root].update(component_members[right_root])
        else:
            parents[left_root] = right_root
            component_event_ids[right_root].update(left_event_ids)
            component_members[right_root].update(component_members[left_root])

    # Stable edge order also makes assignment of an otherwise ambiguous,
    # subject-less bridge article independent of source arrival order.
    ordered_indices = sorted(range(len(items)), key=lambda index: _component_item_order_key(items[index]))
    # Ownership extraction depends only on the reconciled article. Reuse the
    # same result for all its edges, without sharing state across collections.
    ownership_ids = [_ownership_event_id(item) for item in items]
    for left_position, left_index in enumerate(ordered_indices):
        left = items[left_index]
        for right_index in ordered_indices[left_position + 1 :]:
            right = items[right_index]
            left_exchange = left.item.metadata.get("_exchange_update")
            right_exchange = right.item.metadata.get("_exchange_update")
            if left_exchange or right_exchange:
                if left_exchange == right_exchange:
                    union(left_index, right_index)
                continue
            left_enforcement = is_transaction_enforcement_coverage(left.item.title, left.item.raw_snippet)
            right_enforcement = is_transaction_enforcement_coverage(right.item.title, right.item.raw_snippet)
            same_enforcement_batch = bool(
                enforcement_assignments.get(id(left))
                and enforcement_assignments.get(id(left)) == enforcement_assignments.get(id(right))
            )
            if (left_enforcement or right_enforcement) and not same_enforcement_batch:
                # An institution or an incidental transaction word is not a
                # shared enforcement case. Do not let fuzzy merging bypass
                # the dated announcement and matching-case evidence below.
                continue
            if (
                left.event_type == EVENT_MARKET_INSIGHT
                or right.event_type == EVENT_MARKET_INSIGHT
            ) and left.event_type != right.event_type:
                # Market commentary may cite active deals, but that does not
                # make the commentary supporting evidence for any one deal.
                continue
            named_regulatory_asset_bridge = (
                _should_merge_named_regulatory_asset_support(
                    left,
                    right,
                    unambiguous_owner_scopes=(
                        unambiguous_regulatory_asset_scopes
                    ),
                )
            )
            dart_withdrawal_bridge = (
                _should_merge_dart_acquisition_withdrawal(left, right)
            )
            graphy_ray_dart_bridge = _should_merge_graphy_ray_dart_bridge(
                left,
                right,
            )
            hanwha_kai_regulatory_bridge = (
                _should_merge_hanwha_kai_stake_regulatory_bridge(left, right)
            )
            share_exchange_bridge = _should_merge_share_exchange_acquisition(left, right)
            same_curated_event = (
                keys[left_index] == keys[right_index]
                and keys[left_index].startswith("alias:")
            )
            same_key_merge = (
                keys[left_index] == keys[right_index]
                and not keys[left_index].startswith("company:")
            )
            if (keys[left_index] == keys[right_index]
                    and len(tranches_by_funding_key.get(keys[left_index], set())) > 1
                    and bool(funding_headline_tranches(left)) != bool(funding_headline_tranches(right))):
                # Generic round coverage cannot choose arbitrarily between
                # two explicitly different installments in the same run.
                continue
            if _kdb_life_transaction_role_conflict(left, right):
                continue
            if _kai_stake_direction_conflict(left, right):
                continue
            if _kai_stake_third_party_conflict(left, right):
                continue
            if _dart_acquisition_withdrawal_target_conflict(left, right):
                continue
            if _named_regulatory_asset_owner_conflict(left, right):
                continue
            if _named_regulatory_asset_generic_owner_is_ambiguous(
                left,
                right,
                owner_scopes_by_asset=named_regulatory_owner_scopes,
            ):
                continue
            if (
                _named_regulatory_asset_is_owner_support_pair(left, right)
                and not named_regulatory_asset_bridge
            ):
                # An owner-less headline can join an owner anchor only through
                # the explicit unique-scope/time-window gate.  Otherwise the
                # generic fuzzy matcher would silently defeat that boundary.
                continue
            if (
                _is_dart_acquisition_withdrawal_item(left)
                and _is_dart_acquisition_withdrawal_item(right)
                and not dart_withdrawal_bridge
            ):
                # Same-issuer withdrawal filings are not one transaction by
                # default.  They may describe different targets disclosed in
                # the same batch, so the generic same-company/fuzzy rules are
                # unsafe unless the DART-specific linkage below succeeds.
                continue
            if (
                _transaction_subject_conflict(left, right)
                and not same_curated_event
                and not named_regulatory_asset_bridge
                and not dart_withdrawal_bridge
                and not graphy_ray_dart_bridge
                and not hanwha_kai_regulatory_bridge
                and not same_enforcement_batch
                and not share_exchange_bridge
            ):
                continue
            if (
                same_key_merge
                or share_exchange_bridge
                or named_regulatory_asset_bridge
                or dart_withdrawal_bridge
                or _should_merge_spac_merger_event(
                    left,
                    right,
                    ambiguous_spac_subjects=ambiguous_spac_subjects,
                )
                or (ownership_ids[left_index] and ownership_ids[left_index] == ownership_ids[right_index])
                or _should_merge_funding_equity_filing(left, right)
                or graphy_ray_dart_bridge
                or hanwha_kai_regulatory_bridge
                or _should_merge_ipo_roundup(left, right)
                or _should_merge(left, right)
            ):
                union(left_index, right_index)

    grouped: dict[int, list[ClassifiedItem]] = {}
    for index, item in enumerate(items):
        grouped.setdefault(find(index), []).append(item)

    result: list[IssueCluster] = []
    for component_items in grouped.values():
        # Stable two-pass ordering keeps quality/recency descending while
        # resolving exact ties by URL/title ascending.  This is deterministic
        # without replacing the long-standing representative preference.
        component_items[:] = sort_event_items_for_representative(
            component_items
        )
        result.append(
            IssueCluster(
                key=_cluster_event_id_for_items(component_items),
                representative=component_items[0],
                items=component_items,
            )
        )
    result = _coalesce_funding_round_support(result)
    result.sort(key=lambda cluster: cluster.key)
    result.sort(
        key=lambda cluster: event_representative_sort_key(cluster.representative),
        reverse=True,
    )
    return result


def _cluster_event_id_for_items(items: Sequence[ClassifiedItem]) -> str:
    if items and (exchange := items[0].item.metadata.get("_exchange_update")):
        return exchange["key"]
    sale_subjects = {quoted_sale_subject(row.item.title, row.item.raw_snippet) for row in items}
    if len(sale_subjects) == 1 and "" not in sale_subjects:
        return "event:ownership-transfer:" + _canonical_company_name(next(iter(sale_subjects)))
    inquiry_keys = {_acquisition_inquiry_key(item) for item in items}
    if len(inquiry_keys) == 1 and "" not in inquiry_keys:
        return next(iter(inquiry_keys))
    if items and all(item.item.metadata.get("corporate_equity_review") for item in items):
        issuers = {_canonical_company_name(item.item.metadata["corporate_equity_review"]["issuer"]) for item in items}
        if len(issuers) == 1:
            return f"funding:{next(iter(issuers))}"
    if all(item.event_type == EVENT_MARKET_INSIGHT for item in items):
        # Industry commentary can mention acquisitions without identifying a
        # company being sold. Preserve its article identity instead of later
        # reinterpreting a generic industry label as an ownership target.
        return min(issue_key(item) for item in items)
    reform_keys = {merger_remedy_policy_event_key(item) for item in items}
    if len(reform_keys) == 1 and '' not in reform_keys:
        return next(iter(reform_keys))
    personal_sales = {_personal_share_disposal_key(item) for item in items}
    if len(personal_sales) == 1 and "" not in personal_sales:
        return next(iter(personal_sales))
    ownership_results = {_largest_shareholder_change_key(item) for item in items}
    if len(ownership_results) == 1 and "" not in ownership_results:
        return next(iter(ownership_results))
    named_owner_results = ownership_results - {""}
    if len(named_owner_results) == 1:
        # A terse share-gap headline names the issuer but omits the winning
        # holder. It can support a cluster whose named result unanimously
        # binds that issuer/holder; its background companies cannot replace
        # the tenable headline target. A rival named result never qualifies.
        named_pairs = {
            (_canonical_company_name(pair[0].removesuffix("그룹")), _canonical_company_name(pair[1]))
            for item in items
            if (pair := largest_shareholder_change_parties(item.item.title, item.item.raw_snippet))
        }
        if len(named_pairs) == 1:
            _holder, issuer = next(iter(named_pairs))
            compatible = True
            for item in items:
                if _largest_shareholder_change_key(item):
                    continue
                gap = re.fullmatch(
                    rf"(?P<issuer>{COMPANY_CORE})\s+최대주주\s+\d+(?:\.\d+)?\s*%\s*[Pp]\s*(?:승부|격차|차이)",
                    item.item.title.strip(),
                )
                if not gap or _canonical_company_name(gap['issuer']) != issuer:
                    compatible = False
                    break
            if compatible:
                return next(iter(named_owner_results))
    for resolver in (_ownership_statistics_key, _portfolio_response_key, _joint_acquisition_key, _scoped_asset_key, _subsidiary_rumor_key):
        keys = {resolver(item) for item in items}
        if len(keys) == 1 and "" not in keys:
            return next(iter(keys))
    succession_keys = {_succession_event_key(item) for item in items}
    if len(succession_keys) == 1 and "" not in succession_keys:
        return next(iter(succession_keys))
    enforcement_key = enforcement_cluster_key(items)
    if enforcement_key:
        return enforcement_key
    personal_key = _personal_stake_cluster_key(items)
    if personal_key:
        return personal_key
    issue_keys = sorted({issue_key(item) for item in items})
    if len(issue_keys) == 1 and issue_keys[0].startswith("bidder-withdrawal:"):
        return issue_keys[0]
    reaction_keys = {union_merger_event_key(item) for item in items}
    if len(reaction_keys) == 1 and "" not in reaction_keys:
        return next(iter(reaction_keys))
    # The former bidder-specific alias describes an earlier phase of the
    # same target sale. It must not override the restarted target process.
    if all("케이조선" in item.item.title for item in items) and any(
        re.search(r"재매각|매각\s*재(?:추진|시동)|재도전", item.item.title) for item in items
    ):
        return "event:ownership-transfer:케이조선"
    kai_stake_key = _hanwha_kai_stake_cluster_key(items)
    if kai_stake_key:
        return kai_stake_key
    alias_keys = [value for value in issue_keys if value.startswith("alias:")]
    alias_support = sum(1 for item in items if issue_key(item) in alias_keys)
    if len(alias_keys) == 1 and alias_support * 2 < len(items):
        # 11/26: one "다올투증 매물에…DB손보 지분 우위" analysis carried the
        # DB손해보험 alias into a 44-article 다올투자증권 sale. A curated alias
        # of a minority of the coverage does not name the whole event when
        # the rest agree on another company being sold.
        subjects = {event_id.removeprefix("event:ownership-transfer:")
                    for item in items if (event_id := _ownership_event_id(item))
                    and event_id.startswith("event:ownership-transfer:")}
        alias_names = _normalize(alias_keys[0].removeprefix("alias:").rsplit("|", 1)[0])
        if len(subjects) == 1 and next(iter(subjects)) not in alias_names:
            alias_keys = []
    if len(alias_keys) == 1:
        # Curated aliases intentionally describe a known transaction and must
        # outrank a weak title regex such as "인수와 공개매수".
        aliases = set(alias_keys[0].removeprefix("alias:").rsplit("|", 1)[0].split("|"))
        if aliases.intersection(ALIAS_ACTION_OVERRIDES) or (
            not any(headline_sale_process_target(item.item.title) for item in items)
            and not any(_business_unit_subject(item) for item in items)
        ):
            return alias_keys[0]
        # A dynamically extracted seller target is not a curated deal alias.
        # Let its explicit target-centred identity survive the history gate.

    unit_subjects = {_business_unit_subject(item) for item in items} - {""}
    if len(unit_subjects) == 1:
        return "event:ownership-transfer:" + next(iter(unit_subjects))

    regulatory_asset_key = regulatory_asset_cluster_key(items)
    if regulatory_asset_key:
        return regulatory_asset_key

    dart_withdrawal_key = dart_acquisition_withdrawal_cluster_key(items)
    if dart_withdrawal_key:
        return dart_withdrawal_key

    funding_keys = [value for value in issue_keys if value.startswith("funding:")]
    if len(funding_keys) == 1:
        funding_key = funding_keys[0]
        subject = _funding_subject_from_key(funding_key)
        if subject and all(
            issue_key(item) == funding_key
            or _is_equity_filing_for_subject(item, subject)
            or any(
                _funding_equity_news_link(funding, item)
                for funding in items
                if issue_key(funding) == funding_key
            )
            for item in items
        ):
            # A share-acquisition filing from a round investor is supporting
            # evidence for the investee's funding event, not a second deal.
            return funding_key

    spac_merger_keys = [
        value
        for value in issue_keys
        if _parse_spac_merger_key(value) is not None
    ]
    specific_spac_merger_keys = [
        value
        for value in spac_merger_keys
        if (_parse_spac_merger_key(value) or ("", "", ""))[1]
    ]
    if len(specific_spac_merger_keys) == 1:
        # A target-specific news identity outranks its targetless exchange
        # status article or supporting DART filing.
        return specific_spac_merger_keys[0]
    generic_spac_merger_keys = [
        value
        for value in spac_merger_keys
        if value.endswith(":spac-merger")
    ]
    if not specific_spac_merger_keys and len(generic_spac_merger_keys) == 1:
        return generic_spac_merger_keys[0]

    supporting_equity_filing = any(
        bool(item.item.metadata.get("supporting_delivery_evidence"))
        for item in items
    )
    supporting_business_filing = any(
        _is_business_transfer_filing(item) for item in items
    )
    supporting_merger_filing = any(
        _is_merger_filing(item) for item in items
    )
    supporting_graphy_ray_filing = any(
        _is_graphy_ray_issuer_only_dart_filing(item) for item in items
    )
    news_deal_keys = sorted(
        {
            issue_key(item)
            for item in items
            if item.item.origin != "dart"
            and issue_key(item).startswith("deal:")
        }
    )
    if (
        supporting_equity_filing
        or supporting_business_filing
        or supporting_merger_filing
        or supporting_graphy_ray_filing
    ) and len(news_deal_keys) == 1:
        # A narrowly bridged same-day filing can contain a natural-person
        # counterparty while the news headline names the actual transaction
        # target. Keep the news pair as the durable event identity and retain
        # the filing only as official supporting evidence.
        return news_deal_keys[0]

    target_led_preparation_ids = sorted(
        {
            "event:ownership-transfer:" + subject
            for item in items
            if (subject := _target_led_acquisition_preparation_subject(item))
        }
    )
    if len(target_led_preparation_ids) == 1:
        # A bidder merely preparing to retry has not entered a formal process.
        # Keep the target as the durable event identity so a different bidder
        # observation does not manufacture a second HMM sale event.
        return target_led_preparation_ids[0]

    structured_deal_keys = sorted(
        {
            issue_key(item)
            for item in items
            if _has_structured_transaction_parties(item)
            and issue_key(item).startswith("deal:")
        }
    )
    if len(structured_deal_keys) == 1:
        return structured_deal_keys[0]
    shared_structured_key = _shared_structured_deal_key(items)
    if shared_structured_key:
        return shared_structured_key

    ownership_ids = sorted(
        {
            event_id
            for item in items
            if (event_id := _ownership_event_id(item)) is not None
        }
    )
    if len(ownership_ids) == 1:
        return ownership_ids[0]

    if len(issue_keys) == 1:
        return issue_keys[0]

    specific_ipo_keys = {
        issue_key(item)
        for item in items
        if item.stage == "VC/스타트업 투자" and not _is_ipo_roundup(item)
    }
    if len(specific_ipo_keys) == 1 and any(_is_ipo_roundup(item) for item in items):
        return next(iter(specific_ipo_keys))

    # A conflict here means a legacy fuzzy rule joined variants for which no
    # stronger transaction identity is available.  Choosing the minimum is
    # deterministic and preserves a compact key without depending on the
    # representative or arrival order.
    return issue_keys[0]


def _personal_stake_cluster_key(items: Sequence[ClassifiedItem]) -> str | None:
    """Keep a verified buyer/issuer pair above a broad ownership/theme key."""
    pairs = {
        tuple(_canonical_company_name(value) for value in pair)
        for item in items
        if (pair := personal_stake_transaction_parties(item.item.title, item.item.raw_snippet))
    }
    if len(pairs) != 1:
        return None
    buyer, target = next(iter(pairs))
    verified_observations = {
        (item.item.url, _normalize(item.item.title), item.item.published_at)
        for item in items
        if (pair := personal_stake_transaction_parties(item.item.title, item.item.raw_snippet))
        and tuple(_canonical_company_name(value) for value in pair) == (buyer, target)
    }
    for item in items:
        title = _normalize(item.item.title)
        reconciled = _reconciled_owner_tender_key(item)
        if reconciled == 'deal:' + '|'.join(sorted((buyer, target))) + '|strategic-stake':
            continue
        # Collection queries can return the exact same article with different
        # snippets. Share only its verified pair, never a new URL or headline.
        if (item.item.url, title, item.item.published_at) in verified_observations:
            continue
        if item.item.origin == "dart":
            issuer = _canonical_company_name(item.item.title.partition(" - ")[0])
            if issuer != target or "공개매수" not in title:
                return None
        elif not (_entity_occurs_in_title(buyer, title)
                  and (_entity_occurs_in_title(target, title)
                       or personal_stake_transaction_parties(item.item.title, item.item.raw_snippet))
                  and re.search(r"공개매수|지분", title)):
            return None
    return "deal:" + "|".join(sorted((buyer, target))) + "|strategic-stake"


def _shared_structured_deal_key(items: Sequence[ClassifiedItem]) -> str | None:
    """Recover the common transaction pair from related multi-party filings.

    A seller filing, target-company filing, and acquirer filing can list
    different extra parties.  Requiring each of the two core entities to occur
    in at least two structured filings avoids choosing a one-off role label or
    investor while keeping separate targets apart.
    """

    entity_counts: dict[str, int] = {}
    actions: set[str] = set()
    structured_item_count = 0
    for item in items:
        if not _has_structured_transaction_parties(item):
            continue
        normalized = _normalize(_event_identity_text(item))
        action = _structured_deal_action(item, normalized)
        if action not in CANONICAL_DEAL_ACTIONS:
            continue
        structured_item_count += 1
        actions.add(_canonical_event_action(action, normalized))
        for entity in set(_canonical_entities(item, normalized)):
            entity_counts[entity] = entity_counts.get(entity, 0) + 1

    if structured_item_count < 2 or len(actions) != 1:
        return None
    shared_entities = [
        entity
        for entity, count in sorted(
            entity_counts.items(),
            key=lambda pair: (-pair[1], pair[0]),
        )
        if count >= 2
    ]
    # Three or more repeatedly listed parties are ambiguous without a target
    # role that is trustworthy across filings, so leave that cluster's legacy
    # identity untouched instead of guessing a pair.
    if len(shared_entities) != 2:
        return None
    core_entities = sorted(shared_entities)
    return "deal:" + "|".join(core_entities) + "|" + next(iter(actions))


def _should_merge_share_exchange_acquisition(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    """Bind two reports of one all-share deal despite acquire/merge wording.

    Both reports must identify exactly the same two parties and current signed
    contracts within one week. A mere same-company merger, cash investment,
    older combination, or targetless report cannot supply this bridge.
    """
    left_key, right_key = issue_key(left), issue_key(right)
    if not left_key.startswith("deal:") or not right_key.startswith("deal:"):
        return False
    lp, la = left_key.removeprefix("deal:").rsplit("|", 1)
    rp, ra = right_key.removeprefix("deal:").rsplit("|", 1)
    if lp != rp or len(lp.split("|")) != 2 or {la, ra} != {"acquisition", "merger"}:
        return False
    merger = left if la == "merger" else right
    if not re.search(r"(?:전량|전액)\s*주식\s*(?:교환|교환\s*방식|합병)", merger.item.raw_snippet):
        return False
    if any(item.item.origin == "dart" or item.deal_status not in {"signed", "completed"}
           or not item.item.published_at for item in (left, right)):
        return False
    return abs(left.item.published_at - right.item.published_at) <= timedelta(days=7)


def _should_merge_spac_merger_event(
    left: ClassifiedItem,
    right: ClassifiedItem,
    *,
    ambiguous_spac_subjects: set[str] | None = None,
) -> bool:
    left_key = issue_key(left)
    right_key = issue_key(right)
    left_identity = _parse_spac_merger_key(left_key)
    right_identity = _parse_spac_merger_key(right_key)
    if not left_identity or not right_identity:
        return False

    left_spac, left_target, left_kind = left_identity
    right_spac, right_target, right_kind = right_identity
    if left_spac != right_spac:
        return False
    if left_target and right_target:
        return left_target == right_target
    if not left_target and not right_target:
        return left_key == right_key
    if left_spac in (ambiguous_spac_subjects or set()):
        # A targetless status article or filing cannot be assigned safely when
        # the same batch contains two explicit merger partners for one SPAC.
        return False

    support_item, support_kind = (
        (left, left_kind)
        if not left_target
        else (right, right_kind)
    )
    return (
        support_item.item.origin == "dart"
        or support_kind == "status"
    )


def _parse_spac_merger_key(
    key: str,
) -> tuple[str, str, str] | None:
    prefix = "capital-market:"
    if not key.startswith(prefix):
        return None
    if key.endswith(":spac-merger-status"):
        body = key[len(prefix) : -len(":spac-merger-status")]
        kind = "status"
    elif key.endswith(":spac-merger"):
        body = key[len(prefix) : -len(":spac-merger")]
        kind = "event"
    else:
        return None
    if not body:
        return None
    if "|" in body:
        spac, target = body.split("|", 1)
    else:
        spac, target = body, ""
    if not spac or not ("스팩" in spac or "spac" in spac):
        return None
    return spac, target, kind


def _should_merge_funding_equity_filing(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    left_key = issue_key(left)
    right_key = issue_key(right)
    if left_key.startswith("funding:"):
        funding_item, filing_item, funding_key = left, right, left_key
    elif right_key.startswith("funding:"):
        funding_item, filing_item, funding_key = right, left, right_key
    else:
        return False

    subject = _funding_subject_from_key(funding_key)
    if not subject or issue_key(funding_item) != funding_key:
        return False
    return _is_equity_filing_for_subject(filing_item, subject)


def _funding_subject_from_key(key: str) -> str:
    if not key.startswith("funding:"):
        return ""
    return key.split(":", 2)[1]


def _is_equity_filing_for_subject(item: ClassifiedItem, subject: str) -> bool:
    if item.item.origin != "dart":
        return False
    roles = item.item.metadata.get("transaction_party_roles")
    if not isinstance(roles, dict):
        return False
    targets = roles.get("target") or []
    if isinstance(targets, str):
        targets = [targets]
    canonical_targets = {
        value
        for target in targets
        if (value := _canonical_company_name(str(target)))
    }
    if subject not in canonical_targets:
        return False
    normalized = _normalize(_event_identity_text(item))
    transaction_type = str(item.item.metadata.get("transaction_type") or "").lower()
    return transaction_type in {"acquisition", "control-transfer"} or any(
        term in normalized
        for term in (
            "타법인주식및출자증권취득",
            "타법인주식및출자증권양수",
            "주식취득",
            "출자증권취득",
        )
    )


def _should_merge_graphy_ray_dart_bridge(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    """Join only the known issuer-only Graphy filing to its Ray transaction.

    The 2026-08-10 filing's malformed DART table exposed a schema label where
    the target company should have been.  Once that label is rejected, the
    filing safely retains only its issuer.  Issuer-only filings are otherwise
    far too ambiguous to bridge by company name, so this exception requires
    the exact receipt chain, issuer identity and report family as well as a
    news item whose independently derived deal key names both Graphy and Ray.
    """

    if _is_graphy_ray_issuer_only_dart_filing(left):
        news = right
    elif _is_graphy_ray_issuer_only_dart_filing(right):
        news = left
    else:
        return False
    if news.item.origin == "dart":
        return False
    if issue_key(news) != "deal:그래피|레이|acquisition":
        return False
    title = _normalize(news.item.title)
    return bool(
        "그래피" in title
        and "레이" in title
        and any(
            term in title
            for term in ("최대주주", "경영권인수", "주식양수도", "지분인수")
        )
    )


def _is_graphy_ray_issuer_only_dart_filing(item: ClassifiedItem) -> bool:
    if item.item.origin != "dart":
        return False

    metadata = item.item.metadata
    receipt_anchor = "20260810000702"
    receipt_values = {
        re.sub(r"\D", "", str(metadata.get(field) or ""))
        for field in ("receipt_no", "dart_original_receipt_no")
    }
    family_keys = metadata.get("dart_event_family_keys") or []
    if isinstance(family_keys, str):
        family_keys = [family_keys]
    has_receipt_anchor = receipt_anchor in receipt_values or any(
        str(value).strip()
        == f"dart:receipt:01565054:{receipt_anchor}"
        for value in family_keys
    )
    if not has_receipt_anchor:
        return False

    if re.sub(r"\D", "", str(metadata.get("corp_code") or "")) != "01565054":
        return False
    issuer = item.item.title.partition(" - ")[0].strip()
    if _canonical_company_name(issuer) != "그래피":
        return False

    report_family = _normalize(
        str(metadata.get("dart_report_family") or item.item.raw_snippet or "")
    )
    if report_family != "주요사항보고서타법인주식및출자증권양수결정":
        return False
    if str(metadata.get("transaction_type") or "").lower() != "acquisition":
        return False

    raw_parties = metadata.get("transaction_parties") or []
    if isinstance(raw_parties, str):
        raw_parties = [raw_parties]
    parties = {
        party
        for value in raw_parties
        if (party := _canonical_company_name(str(value)))
    }
    if parties != {"그래피"}:
        return False

    roles = metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        role_parties = {
            party
            for values in roles.values()
            for value in ([values] if isinstance(values, str) else values or [])
            if (party := _canonical_company_name(str(value)))
        }
        if role_parties.difference({"그래피"}):
            return False
    return True


def _component_conflict_event_ids(item: ClassifiedItem) -> set[str]:
    typed_key = _ownership_statistics_key(item) or _portfolio_response_key(item) or _joint_acquisition_key(item) or _scoped_asset_key(item) or _subsidiary_rumor_key(item)
    if typed_key:
        return {typed_key}
    result: set[str] = set()
    engagement_key = _shareholder_engagement_event_key(item)
    if engagement_key:
        return {engagement_key}
    succession_key = _succession_event_key(item)
    if succession_key:
        return {succession_key}
    bidder_key = bidder_withdrawal_event_key(item)
    if bidder_key:
        # A bidder leaving a consortium is not the continuing acquirer's
        # purchase of the target or its parent.
        return {bidder_key}
    ownership_id = _ownership_event_id(item)
    if ownership_id:
        result.add(ownership_id)
    kai_direction = _kai_stake_direction(item)
    if kai_direction:
        # Preserve direction through an otherwise ambiguous bridge article so
        # opposite buyer/target transactions cannot join transitively.
        result.add(f"kai-stake-direction:{kai_direction}")
    third_party_kai_acquirer = _explicit_non_hanwha_kai_stake_acquirer(item)
    if third_party_kai_acquirer:
        # Carry a named competing acquirer through transitive unions. A
        # generic KAI article must not become a bridge between Hanwha's stake
        # build-up and a separate LIG (or other third-party) filing/review.
        result.add(f"kai-stake-acquirer:{third_party_kai_acquirer}")
    item_key = issue_key(item)
    if item_key.startswith("enforcement:"):
        result.add(item_key)
    named_asset = _named_regulatory_transaction_asset(item.item.title)
    named_owner_scope = (
        _explicit_named_regulatory_asset_owner_scope(item, named_asset)
        if named_asset
        else ""
    )
    if named_asset and named_owner_scope:
        # Generic same-asset coverage may support this owner component, but it
        # cannot become a path between two unrelated owners of a colliding
        # numbered project name.
        result.add(
            f"named-regulatory-owner:{named_asset}:{named_owner_scope}"
        )
    if item_key.startswith("dart-withdrawal:") and "|receipt-" not in item_key:
        # Carry a verified target/counterparty through transitive unions.  A
        # target-less paired notice may support one withdrawal, but it must
        # never bridge two different targets from the same issuer.
        result.add(item_key)
    if item_key.startswith("alias:"):
        # Curated aliases identify a specific transaction.  They must not be
        # joined merely because two different disposals share one seller or
        # corporate group (for example, two unrelated DL-group assets).
        result.add(item_key)
    if item_key.startswith("capital-market:"):
        # A multi-company roundup may support one issuer, but it must not act
        # as a bridge that combines two different IPOs into a single event.
        spac_identity = _parse_spac_merger_key(item_key)
        if not spac_identity or spac_identity[1]:
            # Targetless SPAC status articles and issuer filings are supporting
            # evidence.  The target-specific key on the component supplies the
            # conflict guard when two different merger partners are present.
            result.add(item_key)
    return result


def _should_merge_ipo_roundup(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    if left.stage != "VC/스타트업 투자" or right.stage != "VC/스타트업 투자":
        return False
    roundup, specific = (left, right) if _is_ipo_roundup(left) else (right, left)
    if not _is_ipo_roundup(roundup) or _is_ipo_roundup(specific):
        return False
    specific_text = _normalize(f"{specific.item.title} {specific.item.raw_snippet}")
    if not any(term in specific_text for term in ["ipo", "기업공개", "상장예비심사", "상장예심", "코스닥상장"]):
        return False

    roundup_companies = {
        value
        for value in _company_set(roundup)
        if value not in {"한국거래소", "코스닥시장본부", "코스닥", "거래소"}
    }
    specific_companies = {
        value
        for value in _company_set(specific)
        if value not in {"한국거래소", "코스닥시장본부", "코스닥", "거래소"}
    }
    return any(
        len(roundup_company) >= 2
        and (
            roundup_company == specific_company
            or (
                len(specific_company) >= len(roundup_company) + 2
                and specific_company.startswith(roundup_company)
            )
        )
        for roundup_company in roundup_companies
        for specific_company in specific_companies
    )


def _is_ipo_roundup(item: ClassifiedItem) -> bool:
    title = item.item.title
    # Roundup identity belongs to the current headline. Search snippets for a
    # standalone issuer often quote the exchange's batch announcement
    # (``3개사 예심 승인``); using that background would downgrade the issuer
    # to a URL event and let the same IPO milestone resend tomorrow.
    normalized = _normalize(title)
    has_exchange = "한국거래소" in normalized or "코스닥시장본부" in normalized
    has_batch = bool(re.search(r"\d+개사", normalized)) or any(
        term in normalized for term in ["상장예비심사승인", "상장예심승인", "예비심사결과"]
    )
    if has_exchange and has_batch:
        return True

    # Exchange result headlines often enumerate issuers directly without
    # writing "한국거래소" or "3개사".  Treat a concrete multi-issuer list as a
    # roundup so a standalone article for one issuer becomes supporting
    # coverage instead of a duplicate public card.
    has_ipo_result = bool(
        re.search(
            r"(?:상장\s*)?(?:예비심사|예심).{0,12}(?:승인|통과|결과)",
            title,
            flags=re.IGNORECASE,
        )
    )
    companies = {
        value
        for value in _company_set(item)
        if value not in {"한국거래소", "코스닥시장본부", "코스닥", "거래소"}
        and _entity_occurs_in_title(value, normalized)
    }
    return has_ipo_result and len(companies) >= 2


def _transaction_subject_conflict(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    left_response, right_response = _portfolio_response_key(left), _portfolio_response_key(right)
    if left_response or right_response:
        return left_response != right_response
    left_scope = _governance_reorganization_scope(left)
    if left_scope and left_scope == _governance_reorganization_scope(right):
        return False
    if not (_has_ownership_event_signal(left) and _has_ownership_event_signal(right)):
        return False
    left_subjects = _transaction_subjects(left)
    right_subjects = _transaction_subjects(right)
    return bool(left_subjects and right_subjects and left_subjects.isdisjoint(right_subjects))


def explicit_current_transaction_targets(item: ClassifiedItem) -> set[str]:
    """Return targets strong enough to veto a later fuzzy delivery merge.

    Official filing fields are authoritative. News role extraction is only
    trusted when the target is also explicitly present in the current title;
    a historical deal in a search snippet is not a target conflict.
    """
    if issuer := item.item.metadata.get("_value_report_issuer"):
        return {_canonical_company_name(issuer)}
    # Seller-led reports can name the unit while buyer-led reports put its
    # owner in target roles. Compare the same owner-qualified asset in both
    # directions before comparing the coarse company role field.
    unit_key = _business_unit_subject(item)
    if unit_key:
        return {unit_key}
    if re.search(r"사업부|영업부문|공장", item.item.title):
        asset = _transaction_asset_subject(item)
        if asset:
            return {asset}
    roles = item.item.metadata.get("transaction_party_roles") or {}
    fields = item.item.metadata.get("transaction_material_fields") or {}
    raw = _structured_role_party_values(roles, ("target",)) if isinstance(roles, dict) else []
    if item.item.origin == "dart" and isinstance(fields, dict) and fields.get("target"):
        raw.append(str(fields["target"]))
    title = _normalize(item.item.title)
    return {
        target for value in raw
        if (target := _canonical_structured_party_name(value))
        and is_plausible_transaction_entity(value, title=item.item.title, snippet=item.item.raw_snippet)
        and (item.item.origin == "dart" or _entity_occurs_in_title(target, title))
        and (item.item.origin == "dart" or not _headline_names_non_target_role(str(value), item.item.title))
    }


def _headline_names_non_target_role(value: str, title: str) -> bool:
    """A recipient ("한투에 매각") or a seller ("신한은행도 지분 매각") is not the target.

    11/19: these mis-assigned roles made a seller's tranche sale and the
    buyer's acquisition of the same insurer look like two different targets.
    """
    value = value.strip()
    if re.search(r"(?:에게|에서|으로|에|로)$", value):
        return True
    # "신한은행, BNP파리바카디프생명 지분 매각 논의…한투금융 인수 추진과 연계":
    # the head clause states the transaction; a company named only in the
    # trailing context is the buyer's acquisition push, not another target.
    parts = re.split(r"[…⋯]|\.{2,}", title, maxsplit=1)
    if (len(parts) == 2 and compact_entity_text(value) not in compact_entity_text(parts[0])
            and re.search(r"지분|인수|매각", parts[0])):
        return True
    return bool(value and re.search(
        re.escape(value) + r"(?:도|은|는|이|가)?\s+(?:보유\s*)?(?:지분|주식)\s*(?:[^\s…⋯,]+\s*)?(?:매각|처분|정리)", title))


def _headline_acquisition_commentary_subject(item: ClassifiedItem) -> str:
    """Scope a bidder's acquisition-financing/rebuttal report to its named subject.

    This is a merge boundary, not proof of a current acquisition or a role
    assignment. A sponsor can discuss several portfolio companies on one day;
    shared sponsor and background tender-offer language are not one deal.
    """
    if item.item.origin == "dart":
        return ""
    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", item.item.title)
    match = re.match(
        r"(?P<speaker>[가-힣A-Za-z0-9&.+㈜-]{2,40})\s*[,，\"'‘’“”][\s,，\"'‘’“”]*"
        r"(?P<subject>[가-힣A-Za-z0-9&.+㈜-]{2,40}?)(?:의)?\s+"
        r"(?P<context>인수\s*(?:차입금|금융|자금|비용)|차입금|논란\s*반박)",
        title,
    )
    if not match or not re.search(r"인수\s*(?:후|직전|과정|차입금|금융|자금|비용)", title):
        return ""
    subject = match["subject"]
    if not is_plausible_transaction_entity(subject, title=item.item.title, snippet=""):
        return ""
    canonical = _canonical_company_name(subject)
    return canonical if canonical and canonical != _canonical_company_name(match["speaker"]) else ""


def _acquisition_commentary_scope_conflict(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    for commentary, other in ((left, right), (right, left)):
        subject = _headline_acquisition_commentary_subject(commentary)
        if not subject:
            continue
        other_subject = _headline_acquisition_commentary_subject(other)
        if other_subject:
            return subject != other_subject
        targets = explicit_current_transaction_targets(other)
        if targets:
            return subject not in targets
        if _entity_occurs_in_title(subject, _normalize(other.item.title)):
            continue
        # A title-less follow-up can retain a direct, current target statement;
        # an incidental portfolio mention in its search snippet cannot bridge it.
        recovered = evidence_transaction_target(other.item.title, other.item.raw_snippet)
        if recovered and _canonical_company_name(recovered) == subject:
            continue
        return True
    return False


def _unresolved_business_unit_owner_conflict(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    """Do not repair an explicit but unresolved unit owner through fuzzy merging."""
    for unresolved, anchored in ((left, right), (right, left)):
        if unresolved.item.origin == "dart" or unresolved.item.metadata.get("business_unit_evidence"):
            continue
        evidence = anchored.item.metadata.get("canonical_business_unit") or anchored.item.metadata.get("business_unit_evidence")
        if not isinstance(evidence, dict) or not evidence.get("seller") or not evidence.get("buyer"):
            continue
        match = re.search(
            r"(?P<buyer>[가-힣A-Za-z0-9&.+㈜-]{2,40})\s*[,，]\s*"
            r"(?P<owner>[가-힣A-Za-z0-9&.+㈜-]{2,40}?)(?:의)?\s+"
            r"(?:특수사업부|방산(?:사업부|사업)?|[가-힣A-Za-z0-9]{2,15}사업부)"
            r"[^…⋯.]{0,35}인수",
            unresolved.item.title,
        )
        if not match or not is_plausible_transaction_entity(match["owner"], title=unresolved.item.title, snippet=""):
            continue
        buyer = _canonical_company_name(match["buyer"])
        owner = _canonical_company_name(match["owner"])
        if buyer == _canonical_company_name(str(evidence["buyer"])) and owner != _canonical_company_name(str(evidence["seller"])):
            return True
    return False


def _purchase_filing_of_company_for_sale(filing: ClassifiedItem, news: ClassifiedItem) -> bool:
    """A filing in which the company being sold buys another company is another deal.

    11/25: coverage of 이병철's sale of 다올투자증권 mentioned, as background, that
    다올투자증권 would buy more 다올저축은행 shares; the purchase filing became
    the identity of the sale card. The filing joins only news whose headline
    names its own target.
    """
    if filing.item.origin != "dart" or news.item.origin == "dart":
        return False
    roles = filing.item.metadata.get("transaction_party_roles") or {}
    targets = roles.get("target") if isinstance(roles, dict) else None
    issuer = filing.item.title.partition(" - ")[0].strip()
    if not issuer or not isinstance(targets, list) or not targets:
        return False
    if not re.search(r"취득|양수", filing.item.title):
        return False
    title = compact_entity_text(news.item.title)
    if compact_entity_text(issuer) not in title or not re.search(r"매각|매물|판다|팔아|새\s*주인|인수전|인수\s*후보", news.item.title):
        return False
    return not any(compact_entity_text(str(target)) in title for target in targets if str(target).strip())


def transaction_scope_conflict(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    """Hard scope boundaries shared by semantic and fallback clustering."""
    if (subsidiary_sale(left.item.title) or subsidiary_sale(right.item.title)
            or regional_share_trade(left.item.title) or regional_share_trade(right.item.title)):
        # The parent is a seller here, even if the snippet also mentions
        # another bidder buying the parent itself.
        return _specific_sale_object(left) != _specific_sale_object(right)
    if (left.item.origin == right.item.origin == "dart"
            and left.item.metadata.get("transaction_type") == right.item.metadata.get("transaction_type") == "merger"
            and left.item.metadata.get("corp_code") == right.item.metadata.get("corp_code")):
        # One issuer can resolve multiple absorptions on the same board date.
        left_parties = left.item.metadata.get("transaction_party_roles", {}).get("merger_party", [])
        right_parties = right.item.metadata.get("transaction_party_roles", {}).get("merger_party", [])
        if left_parties and right_parties and not set(map(_normalize, left_parties)).intersection(map(_normalize, right_parties)):
            return True
    if _purchase_filing_of_company_for_sale(left, right) or _purchase_filing_of_company_for_sale(right, left):
        return True
    rumor_left, rumor_right = _subsidiary_rumor_key(left), _subsidiary_rumor_key(right)
    if rumor_left or rumor_right:
        return rumor_left != rumor_right
    # The subsidiary-owned unit and a sale of its parent's shares have
    # distinct subjects even when they share the seller group and a buyer.
    if any(row.item.metadata.get('scoped_asset_evidence', {}).get('source') == 'subsidiary_owned_business_sale'
           for row in (left, right)):
        return _scoped_asset_key(left) != _scoped_asset_key(right)
    personal_sale_left = _personal_share_disposal_key(left)
    personal_sale_right = _personal_share_disposal_key(right)
    if personal_sale_left or personal_sale_right:
        # A person's sale of issuer shares is not that issuer's separate
        # acquisition, funding or asset sale. A shared company token must not
        # bridge these events through an otherwise ambiguous supporting item.
        if personal_sale_left == personal_sale_right:
            return False
        # A short headline can omit an executive title but still explicitly
        # name exactly the corroborated holder and issuer. Sharing just the
        # issuer or an unrelated role remains insufficient.
        for known, owner, candidate in ((personal_sale_left, left, right), (personal_sale_right, right, left)):
            if not known:
                continue
            pair = personal_share_disposal_parties(candidate.item.title, candidate.item.raw_snippet, require_person_evidence=False)
            if pair and known == "deal:" + "|".join(sorted(_canonical_company_name(value) for value in pair)) + "|strategic-stake":
                return False
            # "이병철 회장, 다올투자증권 경영권 지분 매각 추진" is the same holder
            # selling the same issuer's shares; "경영권" only says the stake
            # carries control. Only a disposal already reconciled as that
            # control sale may join, so one card never mixes taxonomies.
            evidence = owner.item.metadata.get("personal_control_sale_evidence")
            if not evidence:
                continue
            # Reconciled as the issuer's control sale, it is one event with
            # any current report of that issuer's sale ("다올투자증권 M&A 매물로").
            if (compact_entity_text(str(evidence.get("issuer", ""))) in compact_entity_text(candidate.item.title)
                    and re.search(r"매각|매물|판다|팔아|새\s*주인|인수\s*후보|인수전", candidate.item.title)):
                return False
            unqualified = re.sub(r"경영권\s*(?=지분)", "", candidate.item.title)
            pair = personal_share_disposal_parties(unqualified, candidate.item.raw_snippet, require_person_evidence=False)
            if pair and known == "deal:" + "|".join(sorted(_canonical_company_name(value) for value in pair)) + "|strategic-stake":
                return False
        return True
    if _dart_business_transfer_conflict(left, right):
        return True
    left_response, right_response = _portfolio_response_key(left), _portfolio_response_key(right)
    if left_response or right_response:
        return left_response != right_response
    if _acquisition_commentary_scope_conflict(left, right):
        return True
    if _unresolved_business_unit_owner_conflict(left, right):
        return True
    left_report, right_report = _ownership_statistics_key(left), _ownership_statistics_key(right)
    if left_report or right_report:
        return left_report != right_report
    left_joint, right_joint = _joint_acquisition_key(left), _joint_acquisition_key(right)
    if left_joint and right_joint:
        return left_joint != right_joint
    left_asset, right_asset = _scoped_asset_key(left), _scoped_asset_key(right)
    if left_asset and right_asset:
        return left_asset != right_asset
    engagement_left = _shareholder_engagement_event_key(left)
    engagement_right = _shareholder_engagement_event_key(right)
    if engagement_left or engagement_right:
        # A demand addressed to a bidder is not the bidder's acquisition.
        # An unresolved multi-sender roundup must not join two letters.
        return engagement_left != engagement_right
    property_left = _headline_property_sale_subject(left)
    property_right = _headline_property_sale_subject(right)
    if property_left and property_right and property_left != property_right:
        return True
    succession_left, succession_right = _succession_evidence(left), _succession_evidence(right)
    if succession_left and succession_right:
        if any(item.item.metadata.get("succession_identity_ambiguous") for item in (left, right)):
            return True
        if _canonical_company_name(str(succession_left["company"])) != _canonical_company_name(str(succession_right["company"])):
            return True
        for role in ("donor", "recipient"):
            if succession_left.get(role) and succession_right.get(role) and succession_left[role] != succession_right[role]:
                return True
    personnel_left, personnel_right = _personnel_event_key(left), _personnel_event_key(right)
    if personnel_left or personnel_right:
        return personnel_left != personnel_right
    unit_left, unit_right = _business_unit_subject(left), _business_unit_subject(right)
    if unit_left and unit_right:
        return unit_left != unit_right
    internal_left = _reconciled_internal_transfer_key(left)
    internal_right = _reconciled_internal_transfer_key(right)
    if internal_left and internal_right:
        return internal_left != internal_right
    left_investment = is_acquisition_investment_participation(left.item.title, left.item.raw_snippet)
    right_investment = is_acquisition_investment_participation(right.item.title, right.item.raw_snippet)
    if left_investment != right_investment:
        other = right if left_investment else left
        if other.event_type == 'mna':
            return True
    personal_left = personal_stake_transaction_parties(left.item.title, left.item.raw_snippet)
    personal_right = personal_stake_transaction_parties(right.item.title, right.item.raw_snippet)
    if personal_left and personal_right:
        if tuple(map(_canonical_company_name, personal_left)) != tuple(map(_canonical_company_name, personal_right)):
            return True
    analysis_left = left.event_type == "governance" and left.story_role == "analysis"
    analysis_right = right.event_type == "governance" and right.story_role == "analysis"
    if analysis_left != analysis_right:
        current = right if analysis_left else left
        if current.event_type in {"mna", "minority_equity"} and current.story_role in {"transaction", "status_update", "filing"}:
            return True
    if _unproven_equity_filing_link(left, right):
        return True
    left_key, right_key = issue_key(left), issue_key(right)
    if left_key.startswith("bidder-withdrawal:") or right_key.startswith("bidder-withdrawal:"):
        return left_key != right_key
    if left_key.startswith("alias:") and right_key.startswith("alias:"):
        return left_key != right_key
    # Complementary merger disclosures may reverse survivor/disappearing
    # company roles. Their separate legal linkage guard remains responsible.
    if "합병" in left.item.title or "합병" in right.item.title:
        return False
    targets_left = explicit_current_transaction_targets(left)
    targets_right = explicit_current_transaction_targets(right)
    return bool(targets_left and targets_right and targets_left.isdisjoint(targets_right))


def _dart_business_transfer_identity(item: ClassifiedItem) -> tuple | None:
    if item.item.origin != "dart" or not re.search(r"영업양[수도]", item.item.title):
        return None
    metadata = item.item.metadata
    fields = metadata.get("transaction_material_fields") or {}
    roles = metadata.get("transaction_party_roles") or {}
    buyer = tuple(sorted(_canonical_company_name(value) for value in roles.get("buyer", [])))
    seller = tuple(sorted(_canonical_company_name(value) for value in roles.get("seller", [])))
    scope = str(fields.get("business_scope") or "").lower().split("사업", 1)[0]
    scope = re.sub(r"stainless\s*steel|스테인리스(?:강관|관)?", "sts", scope)
    assets = tuple(sorted(set(re.findall(r"[가-힣a-z0-9]+", scope)) - {"및", "등", "부문"}))
    return (buyer, seller, assets) if buyer and seller and assets else None


def _dart_business_transfer_key(item: ClassifiedItem) -> str:
    identity = _dart_business_transfer_identity(item)
    if not identity or item.item.metadata.get("dart_business_terms_conflict"):
        return ""
    buyer, seller, assets = identity
    return "deal:" + "|".join(("+".join(buyer), "+".join(seller) + "+".join(assets) + "사업", "business-transfer"))


def _mark_conflicting_dart_business_terms(items: Sequence[ClassifiedItem]) -> None:
    candidates = []
    for item in items:
        item.item.metadata.pop("dart_business_terms_conflict", None)
        identity = _dart_business_transfer_identity(item)
        if identity:
            candidates.append((item, identity))
    for index, (left, identity) in enumerate(candidates):
        for right, other_identity in candidates[index + 1:]:
            if identity == other_identity and _dart_business_transfer_conflict(left, right):
                left.item.metadata["dart_business_terms_conflict"] = True
                right.item.metadata["dart_business_terms_conflict"] = True


def _dart_business_transfer_conflict(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    identities = [_dart_business_transfer_identity(item) for item in (left, right)]
    if not all(identities):
        return False
    if identities[0] != identities[1]:
        return True
    # An explicit correction can change consideration or the closing date.
    # Opposite-side filings must agree before they can corroborate one deal.
    if left.item.metadata.get("transaction_type") == right.item.metadata.get("transaction_type"):
        return False
    fields = [item.item.metadata.get("transaction_material_fields") or {} for item in (left, right)]
    for name in ("transaction_amount", "closing_date"):
        values = [re.sub(r"[^\d.]" if name == "transaction_amount" else r"\D", "", str(row.get(name) or "")) for row in fields]
        if all(values) and values[0] != values[1]:
            return True
    return False


def _unproven_equity_filing_link(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    """A shared filing issuer alone does not establish the same contract.

    A seller can dispose of several investments. Missing target/party fields
    must not be filled from another issuer's filing just because that issuer
    names the seller. Correction payment prose is not contract identity: it
    can mix old and revised dates or several instalments.
    """
    if left.item.origin != "dart" or right.item.origin != "dart":
        return False
    equity_form = r"타법인주식|출자증권|주식양수도|최대주주변경"
    if not all(re.search(equity_form, _normalize(item.item.title)) for item in (left, right)):
        return False
    left_issuer = _canonical_company_name(left.item.title.partition(" - ")[0])
    right_issuer = _canonical_company_name(right.item.title.partition(" - ")[0])
    if not left_issuer or not right_issuer:
        return False
    left_receipt, right_receipt = _dart_receipt_number(left), _dart_receipt_number(right)
    left_original = _dart_receipt_number(left, "dart_original_receipt_no")
    right_original = _dart_receipt_number(right, "dart_original_receipt_no")
    if ((left_receipt and left_receipt == right_receipt)
        or (left_original and left_original in {right_receipt, right_original})
        or (right_original and right_original in {left_receipt, left_original})):
        return False
    left_targets = explicit_current_transaction_targets(left)
    right_targets = explicit_current_transaction_targets(right)
    for item, issuer, targets in ((left, left_issuer, left_targets), (right, right_issuer, right_targets)):
        if "최대주주변경을수반하는주식양수도계약" in _normalize(item.item.title):
            targets.add(issuer)
    if left_issuer == right_issuer:
        # An unnamed second disposal cannot inherit the target of the first
        # or obstruct its evidenced link to another issuer's filing.
        return bool(left_targets) != bool(right_targets)
    # A common buyer/seller can transact in several assets. Require a
    # shared target, plus another explicit party, for cross-issuer support.
    shared = explicit_transaction_company_keys(left).intersection(explicit_transaction_company_keys(right))
    return len(shared) < 2 or not left_targets.intersection(right_targets)


_PUBLIC_SELLER_RE = re.compile(
    r"(?:정부|서울시|서울특별시|부산시|부산광역시|대구시|대구광역시|인천시|인천광역시|광주시|광주광역시|"
    r"대전시|대전광역시|울산시|울산광역시|세종시|세종특별자치시|경기도|강원도|강원특별자치도|충청북도|충북도|"
    r"충청남도|충남도|전라북도|전북도|전북특별자치도|전라남도|전남도|경상북도|경북도|경상남도|경남도|"
    r"제주도|제주특별자치도)"
)


def _known_unit_stem_in_title(stem: str, title: str) -> bool:
    """A business-unit key's name, or its last two-plus syllables, is in the headline."""
    compact_title = _normalize(title)
    stem = _normalize(stem)
    return bool(stem) and (stem in compact_title or any(
        stem[i:] in compact_title for i in range(1, max(1, len(stem) - 1)) if len(stem[i:]) >= 2))


def _ownership_event_id(item: ClassifiedItem) -> str | None:
    event_id = _headline_ownership_event_id(item)
    if event_id and item.item.origin != "dart":
        subject = event_id.removeprefix("event:ownership-transfer:")
        if subject in {_canonical_company_name(name)
                       for name in named_people(item.item.title + " " + item.item.raw_snippet)}:
            # A person who sells shares is not the company being sold.
            return None
        unit = re.fullmatch(r"(?P<stem>.+?)(?:사업부문|사업부|사업|부문)", subject)
        if unit and not _known_unit_stem_in_title(unit["stem"], item.item.title):
            # 12/01 "ownership-transfer:유출감수흑자사업부" was assembled from
            # snippet prose ("현금 유출 감수 흑자사업부 매각 의문"). A unit
            # subject must be named by the headline it keys.
            return None
        if _PUBLIC_SELLER_RE.fullmatch(subject):
            # 11/27 "경기도, K-컬처밸리 아레나 704억원에 매각 추진": a province
            # or the government sells an asset; it is not itself for sale.
            asset = re.match(
                rf"^\s*(?:\[[^\]]*\]\s*)*{_PUBLIC_SELLER_RE.pattern}\s*[,，]\s*['‘\"“]?(?P<asset>[^…⋯,，'’\"”]{{2,30}}?)['’\"”]?\s*"
                r"(?:[\d,.]+\s*(?:조|억)\s*원?(?:에|대)?\s*)?(?:매각|양도|민간\s*매각)", item.item.title)
            # A named asset is no company name; keep its compact spelling.
            name = re.sub(r"[^가-힣a-z0-9]", "", asset.group("asset").lower()) if asset else ""
            return "event:ownership-transfer:" + name if name and not _PUBLIC_SELLER_RE.fullmatch(name) else None
        named = next((name for name in re.findall(r"[가-힣A-Za-z0-9&]+도(?=\s)", item.item.title)
                      if _canonical_company_name(name) == subject), "")
        if named and (corrected := additive_particle_subject(named, item.item.title, item.item.raw_snippet)) != named:
            return "event:ownership-transfer:" + _canonical_company_name(corrected)
    return event_id


_SALE_NEWS_REACTION_RE = re.compile(
    r"(?:경영권\s*)?(?:매각|인수|합병)\s*(?:설|기대감?|소식|추진|검토)에\s*[^…⋯,，]{0,12}?"
    r"(?:뛴|급등한|오른|상승한|하락한|급락한|출렁인|요동친)\s+(?P<subject>[가-힣A-Za-z0-9&]{2,20})"
)


def historic_preipo_in_current_tender(title: str, snippet: str) -> bool:
    """A parent offers to buy shares after abandoning a previously funded IPO."""
    if "공개매수" not in title.replace(" ", "") or not re.search(
        r"(?:IPO|기업공개|상장)\s*(?:을|를)?\s*(?:접는다|접고|철회|포기|대신)", title, re.I,
    ):
        return False
    return bool(re.search(
        r"(?:\d+\s*년\s*전|과거|당시|지난해)\s+[^.!?…⋯|]{0,65}?"
        r"(?:상장\s*전\s*투자\s*유치|프리\s*IPO|pre[-\s]*IPO)", snippet, re.I,
    ))


_ABANDONED_IPO_BUYOUT = re.compile(
    rf"^(?:\[[^]]+\]\s*)*(?P<target>{COMPANY_CORE})\s+(?:IPO|상장|기업공개)\s*"
    rf"(?:포기|철회|중단)\s*[,，…⋯]+\s*(?P<buyer>{COMPANY_CORE})\s+"
    r"완전\s*자회사(?:화|\s*편입)\s*(?:추진|결정|계획)(?=$|[\s.…⋯])", re.I,
)


def abandoned_ipo_buyout_target(title: str, snippet: str) -> str:
    # A former pre-IPO financing can explain the seller's position without
    # constituting a fresh round. Bind the current buyout to the named target
    # only when the same source says this buyer is taking the entire stake.
    if "자회사" not in title or not (headline := _ABANDONED_IPO_BUYOUT.match(title)):
        return ""
    buyer, target = headline["buyer"], headline["target"]
    if _canonical_company_name(buyer) == _canonical_company_name(target):
        return ""
    claim = re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer)}(?:은|는|이|가)\s+[^.!?…⋯|]{{0,115}}?"
        rf"{re.escape(target)}(?:의)?\s+(?:지분\s*100\s*%|잔여\s*지분\s*전량)(?:을|를)?\s*"
        r"(?:확보|인수|취득|매입)(?:할\s*(?:계획|예정|방침)|하기로\s*(?:했다|결정)|했다|한다)", snippet,
    )
    if not claim or re.search(r"않|없|철회|취소|무산", snippet[claim.end():claim.end() + 15].split(".")[0]):
        return ""
    return _canonical_company_name(target)


def _specific_sale_object(item: ClassifiedItem) -> str:
    if item.item.origin == "dart":
        return ""
    # A divestiture of an explicitly named subsidiary is distinct from
    # the parent buyout. Confirm the object in this article's own lead.
    if separate := re.match(
            r"^[가-힣A-Za-z0-9&]{2,30}\s*[,，]\s*자회사\s+([A-Za-z가-힣][A-Za-z가-힣0-9&]{1,25})"
            r"\s+분리\s*매각(?=$|[\s…⋯,.])", item.item.title):
        name = separate[1]
        if re.search(rf"자회사\s+(?:[가-힣]+\()?{re.escape(name)}\)?\s+분리\s*매각", item.item.raw_snippet):
            return _canonical_company_name(name)
    if buyout := abandoned_ipo_buyout_target(item.item.title, item.item.raw_snippet):
        return buyout
    if regional := regional_share_trade(item.item.title):
        if actor := _canonical_company_name(regional[1]):
            return actor + regional[3].replace(" ", "").lower()
    if sale := subsidiary_sale(item.item.title):
        seller, place = sale
        if owner := _canonical_company_name(seller):
            return owner + place + "법인"
    if deal := named_share_sale(item.item.title, item.item.raw_snippet):
        return _canonical_company_name(deal[1])
    if operator := whole_operator_bid(item.item.title, item.item.raw_snippet):
        return _canonical_company_name(operator)
    return ""


def _headline_ownership_event_id(item: ClassifiedItem) -> str | None:
    # In editorial labels such as "[회사명의 민낯] 호실적에도 매각설",
    # the performance qualifier is not a company. Require independent
    # mention of the labelled issuer in the article before using its name.
    if item.item.origin != "dart" and (label := re.match(
        r"^\[(?P<issuer>[가-힣A-Za-z0-9&.]{2,30})의\s+[^\]]{1,15}\]\s*"
        r"(?:호실적|흑자|적자|실적\s*개선|실적\s*부진)(?:에도|인데도)\s+(?:경영권\s*)?매각설",
        item.item.title,
    )):
        if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(label['issuer'])}(?:[은는이가의]|\s|$)", item.item.raw_snippet):
            if subject := _canonical_company_name(label["issuer"]):
                return "event:ownership-transfer:" + subject
        return None
    if subject := _specific_sale_object(item):
        return "event:ownership-transfer:" + subject
    if item.item.origin != "dart" and (embrace := re.match(
            r"^\s*(?:\[[^\]]*\]\s*)*(?P<target>[가-힣A-Za-z0-9&.+㈜-]{2,40})\s+품는\s+[가-힣A-Za-z0-9&.+㈜-]{2,40}\s*[,，]",
            item.item.title)):
        # 12/02 "다올 품는 유진증권, 3002억원에 인수 추진": the embraced company
        # is the one sold, not the buyer nearest the verb.
        if subject := _canonical_company_name(embrace["target"]):
            return "event:ownership-transfer:" + subject
    if item.item.origin != "dart" and (reaction := _SALE_NEWS_REACTION_RE.search(item.item.title)):
        # 12/01 "경영권 매각설에 26% 뛴 다올투자증권": the price reaction is
        # coverage of the 다올투자증권 sale already delivered on 11/25.
        if subject := _canonical_company_name(reaction["subject"]):
            return "event:ownership-transfer:" + subject
    # Never let a loose ownership-target regex overrule this headline's
    # explicit seller/tranche or buyer/target identity during coalescing.
    if _headline_stake_alias(item.item.title):
        return None
    if current_subsidiary_tender_evidence(item.item.title, item.item.raw_snippet):
        return None
    if item.item.origin != "dart" and target_led_tender_evidence(item.item.title, item.item.raw_snippet):
        # A target-led delisting report whose lead names the tendering parent
        # shares the parent's bilateral tender identity.
        return None
    if acquisition_participation_evidence(item.item.title, item.item.raw_snippet):
        return None
    if _dart_business_transfer_identity(item):
        return None
    if _ownership_statistics_key(item) or _portfolio_response_key(item) or _joint_acquisition_key(item) or _scoped_asset_key(item) or _subsidiary_rumor_key(item):
        return None
    if _shareholder_engagement_event_key(item):
        return None
    if _personnel_event_key(item) or _succession_evidence(item):
        return None
    unit_subject = _business_unit_subject(item)
    if unit_subject:
        return "event:ownership-transfer:" + unit_subject
    if _reconciled_owner_tender_key(item):
        return None
    if _reconciled_internal_transfer_key(item):
        return None
    if _completed_combination_key(item) or is_acquisition_investment_participation(item.item.title, item.item.raw_snippet):
        return None
    if personal_stake_transaction_parties(item.item.title, item.item.raw_snippet):
        return None
    if qualified_acquisition_parties(item.item.title):
        return None
    if corroborated_article_target(item.item.title, item.item.raw_snippet):
        return None
    if item.event_type == "governance" and item.story_role == "analysis":
        # A scrutiny article can quote the target and its historical sale.
        # Keep its governance identity instead of overriding it with the
        # current takeover's ownership ID during history-card coalescing.
        return None
    if bidder_withdrawal_event_key(item):
        return None
    if is_transaction_enforcement_coverage(item.item.title, item.item.raw_snippet):
        return None
    if union_merger_event_key(item):
        return None
    if headline_control_sale_parties(item.item.title) and not re.search(
        r"경영권(?:을)?\s*매각\s*(?:(?:본계약|계약)\s*)?"
        r"(?:추진|검토|협상|절차|착수|예정|논의|준비|계획|시도)",
        item.item.title,
    ):
        # Explicit target/buyer control-sale roles must retain the bilateral
        # key used by the buyer's acquisition coverage and earlier receipts.
        # A named prospective bidder is still part of the target's sale
        # process until the headline actually asserts the transfer/signing.
        return None
    if _governance_reorganization_scope(item):
        # The described split/merger is context for one governance analysis,
        # not a fresh ownership transfer of whichever affiliate was quoted.
        return None
    # A target that canonicalizes to nothing ("M&A 시장 매물로" -> "시장") is
    # no identity; fall through instead of keying "ownership-transfer:".
    primary_target = _canonical_company_name(
        headline_primary_transaction_target(item.item.title, item.item.raw_snippet) or "")
    if primary_target:
        return "event:ownership-transfer:" + primary_target
    recovered_target = _canonical_company_name(
        evidence_transaction_target(item.item.title, item.item.raw_snippet) or "")
    if recovered_target:
        return "event:ownership-transfer:" + recovered_target
    if headline_has_generic_acquisition_target(item.item.title):
        # An unnamed target cannot become the headline buyer's ownership sale.
        return None
    contextual_target = _canonical_company_name(
        headline_reported_transaction_target(item.item.title) or headline_acquisition_financing_target(item.item.title) or "")
    if contextual_target:
        return "event:ownership-transfer:" + contextual_target
    property_subject = _headline_property_sale_subject(item)
    if property_subject:
        return "event:ownership-transfer:" + property_subject
    explicit_target = _canonical_company_name(
        headline_share_disposal_target(item.item.title) or headline_sale_process_target(item.item.title) or "")
    if explicit_target:
        return "event:ownership-transfer:" + explicit_target
    asset_subject = _transaction_asset_subject(item)
    if asset_subject:
        return "event:ownership-transfer:" + asset_subject

    if _has_ownership_event_signal(item):
        subjects = _transaction_subjects(item)
        if len(subjects) == 1:
            return "event:ownership-transfer:" + next(iter(subjects))

    passive_target = _passive_acquisition_target(item)
    if (
        passive_target
        and _canonical_entity_set(item) == {passive_target}
    ):
        # A passive target-only headline such as ``EA, ...에 인수 완료`` has
        # no trustworthy buyer identity. Target centering is safe only while
        # that target is the sole canonical company; bilateral signed deals
        # must retain both counterparties.
        return "event:ownership-transfer:" + passive_target

    # A target-led headline can move from a pre-contract rumor to a signed
    # milestone without ever naming the buyer: ``램프 매각 본계약설`` ->
    # ``램프 매각 본계약 체결``.  Keep the target identity across that lifecycle
    # so the signing is emitted as an update instead of an unrelated new card.
    signed_target = _target_led_signed_sale_subject(item)
    if signed_target:
        return "event:ownership-transfer:" + signed_target

    # Before a sale contract is signed, bidder names are provisional: a long
    # list, shortlist and preferred bidder can all name different buyers while
    # describing one sale process.  A target that is explicitly adjacent to
    # the transaction phrase is therefore the stable event subject.
    target = _precontract_sale_target(item)
    if target:
        return "event:ownership-transfer:" + target
    return None


def _headline_property_sale_subject(item: ClassifiedItem) -> str:
    """Keep a named property disposal separate from its owner's share sale.

    Only current-title property actions qualify: historical sale-and-leaseback
    background in the snippet must not change a current company-sale ID.
    """
    match = re.search(
        r"(?P<owner>[가-힣A-Za-z0-9&.]{2,40})\s+"
        r"(?P<asset>(?:[가-힣A-Za-z0-9&.]{2,20}\s+)?(?:토지와\s*건물|토지|건물|부동산))\s*"
        r"(?:만\s*)?(?:매각|양도)", item.item.title,
    )
    if not match:
        return ""
    owner = _canonical_company_name(match.group("owner"))
    if not owner:
        return ""
    asset = _normalize(match.group("asset"))
    if re.search(r"세일\s*앤\s*리스백|매각.{0,15}(?:재임차|다시\s*빌려)", item.item.title, re.IGNORECASE):
        asset += ":sale-leaseback"
    return f"{owner}:property:{asset}"


def _target_led_acquisition_preparation_subject(item: ClassifiedItem) -> str:
    if item.deal_status != "rumor":
        return ""
    if not re.match(
        r"^[\"'‘’“”]*[가-힣A-Za-z0-9&.+㈜-]{2,40}\s+"
        r"인수(?:\s+재도전)?\s+(?:채비|준비)\s*"
        r"(?:에\s*)?(?:나서는|나선|하는|중인)\s+"
        r"[가-힣A-Za-z0-9&.+㈜-]{2,40}",
        item.item.title,
        flags=re.IGNORECASE,
    ):
        return ""
    targets = _structured_transaction_targets(item)
    return next(iter(targets)) if len(targets) == 1 else ""


def _target_led_signed_sale_subject(item: ClassifiedItem) -> str:
    if item.deal_status not in {"signed", "completed", "announced"}:
        return ""
    normalized_title = _normalize(item.item.title)
    if not re.search(
        r"매각(?:본계약|계약|결정|완료|종결)",
        normalized_title,
    ):
        return ""

    candidates = {
        entity
        for entity in _canonical_entity_set(item)
        if entity
        and entity not in TRANSACTION_SUBJECT_STOPWORDS
        and any(
            normalized_title.startswith(f"{_normalize(variant)}매각")
            for variant in _entity_registry().variants(entity)
            if _normalize(variant)
        )
    }
    if len(candidates) != 1:
        return ""
    return next(iter(candidates))


def _postposed_control_sale_target(item: ClassifiedItem) -> str:
    """Return a company named immediately after ``경영권 매각``.

    Some target-led headlines put the transaction phrase before the company
    (``경영권 매각 에넥스, ...``).  The general sale-process selector only
    considers companies before the marker because bidder-led headlines are
    otherwise ambiguous.  This compact, comma-bounded form is narrow enough to
    recover the target without treating later prose such as ``인수자 측`` as a
    company.
    """

    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", item.item.title).strip()
    match = re.search(
        r"(?:^|[,:;…])\s*경영권\s*매각\s+"
        r"(?P<target>[가-힣A-Za-z0-9&.+㈜-]{2,40})"
        r"(?=\s*[,，:;…]|$)",
        title,
        flags=re.IGNORECASE,
    )
    if not match:
        return ""
    target = _canonical_company_name(match.group("target"))
    if (
        not target
        or target in TRANSACTION_SUBJECT_STOPWORDS
        or not _is_meaningful_company(target)
    ):
        return ""
    return target


def _explicit_postposed_control_sale_parties(
    item: ClassifiedItem,
) -> list[str]:
    """Recover the target and one explicitly role-bound buyer for a sale.

    Search snippets are normally excluded from durable identities because they
    often recap unrelated deals.  Here the headline supplies a compact control-
    sale target and the snippet must bind the buyer with an acquisition role.
    A legal-entity-like suffix or the target name in the buyer is additionally
    required, which prevents generic fragments such as ``인수자`` and ``측에``
    from becoming counterparties.
    """

    target = _postposed_control_sale_target(item)
    if not target:
        return []
    snippet = str(item.item.raw_snippet or "")
    if not snippet or _normalize(target) not in _normalize(snippet):
        return [target]

    buyer_patterns = (
        r"(?:경영권\s*)?인수(?:를)?\s+추진하는\s+"
        r"(?P<buyer>[가-힣A-Za-z0-9&.+㈜-]{2,40}?)(?:이|가|은|는)"
        r"(?=\s|[,，.:;])",
        r"인수자로\s+나선\s+"
        r"(?P<buyer>[가-힣A-Za-z0-9&.+㈜-]{2,40}?)(?:이|가|은|는)"
        r"(?=\s|[,，.:;])",
        r"(?:지분|경영권).{0,80}?"
        r"(?P<buyer>[가-힣A-Za-z0-9&.+㈜-]{2,40})\s+측에\s+매각",
    )
    for pattern in buyer_patterns:
        match = re.search(pattern, snippet, flags=re.IGNORECASE)
        if not match:
            continue
        raw_buyer = match.group("buyer")
        buyer = _canonical_company_name(raw_buyer)
        strong_buyer_shape = bool(
            re.search(
                r"(?:조합|컨소시엄|홀딩스|파트너스|캐피탈|캐피털|"
                r"인베스트먼트|자산운용|그룹|pe)$",
                buyer,
                flags=re.IGNORECASE,
            )
        )
        if (
            not buyer
            or buyer == target
            or buyer in GENERIC_COMPANY_TOKENS
            or buyer in STRUCTURED_PARTY_STOPWORDS
            or not _is_meaningful_company(buyer)
            or not (buyer.startswith(target) or strong_buyer_shape)
        ):
            continue
        return [target, buyer]
    return [target]


def _precontract_sale_target(item: ClassifiedItem) -> str:
    title = headline_primary_transaction_clause(item.item.title)
    normalized_title = _normalize(title)
    if not _is_precontract_sale_process(
        normalized_title,
        deal_status=item.deal_status,
    ):
        return ""
    named_process = headline_sale_process_subject(title)
    if named_process:
        return _canonical_company_name(named_process)

    postposed_target = _postposed_control_sale_target(item)
    if postposed_target:
        return postposed_target

    # 12/09 "한투와 매각 협상 결렬된 KDB생명, 기업은행이 인수 검토": a
    # negotiation clause modifies the company for sale; the party joined by
    # 와/과 is the counterparty, not the subject.
    negotiated = re.search(
        rf"(?:매각|인수|M&A)\s*(?:협상|협의|논의|작업|딜)(?:이|을|도)?\s*"
        rf"(?:결렬|무산|불발|중단|재개|진행|타결|난항)(?:된|한|중인|하던|되던|을\s*겪는)\s+"
        rf"['‘\"“]?(?P<target>{COMPANY_CORE})",
        title,
    )
    if negotiated:
        target = _canonical_company_name(clean_company_candidate(negotiated["target"]))
        if target and is_plausible_transaction_entity(target, title=title, snippet=item.item.raw_snippet):
            return target

    structured_targets = _structured_transaction_targets(item)
    if len(structured_targets) == 1:
        target = next(iter(structured_targets))
        if _entity_occurs_in_title(target, normalized_title):
            return target

    marker_matches = list(
        re.finditer(
            r"우선협상대상자|우선협상|우협|숏리스트|본입찰|예비입찰|"
            r"인수예정자|인수전|인수추진|인수검토|인수타진|인수모색|인수저울질|인수재(?:신청|도전|추진|시동)|m&a매물|mna매물|"
            r"매물로|매각|실사",
            normalized_title,
        )
    )
    if not marker_matches:
        return ""

    candidates: list[tuple[int, int, str]] = []
    for entity in _canonical_entity_set(item):
        if not entity or entity in TRANSACTION_SUBJECT_STOPWORDS or not is_plausible_transaction_entity(
            entity, title=title, snippet=item.item.raw_snippet,
        ):
            continue
        if any(re.search(r"(?<![가-힣A-Za-z0-9])" + re.escape(variant) + r"(?:와|과|와의|과의)\s",
                         title, flags=re.IGNORECASE) for variant in _entity_registry().variants(entity) if variant.strip()):
            # "X와 매각 협상": X is the counterparty of the talks (12/09).
            continue
        if entity[-1] in "와과" and strip_trailing_particle(entity) != entity:
            # The extractor kept the particle ("한투와").
            continue
        if any(re.search(r"(?<![가-힣A-Za-z0-9])" + re.escape(variant) + r"(?:이|가)?\s+(?:투자한|투자|자회사|계열사?|소유|보유한?)\s",
                         title, flags=re.IGNORECASE) for variant in _entity_registry().variants(entity) if variant.strip()):
            # "하나은행 투자 베트남 BIDV, 정부 지분 매각": the investor
            # describes the company whose shares are sold (12/01).
            continue
        variants = _entity_registry().variants(entity)
        positions: list[tuple[int, int]] = []
        for variant in variants:
            normalized_variant = _normalize(variant)
            if not normalized_variant:
                continue
            for match in re.finditer(re.escape(normalized_variant), normalized_title):
                positions.append((match.start(), match.end()))
        for marker_priority, marker in enumerate(marker_matches):
            for start, end in positions:
                if end > marker.start():
                    continue
                distance = marker.start() - end
                candidates.append((distance, marker_priority, entity))

    if not candidates:
        return ""
    candidates.sort(key=lambda value: (value[0], value[1], value[2]))
    best_distance = candidates[0][0]
    best_entities = {
        entity for distance, _priority, entity in candidates if distance == best_distance
    }
    if len(best_entities) != 1:
        return ""
    return candidates[0][2]


def _is_precontract_sale_process(
    normalized_title: str,
    *,
    deal_status: str = "",
) -> bool:
    if not any(
        term in normalized_title
        for term in (
            "매각",
            "m&a매물",
            "mna매물",
            "매물로",
            "인수전",
            "인수예정자",
            "인수추진",
            "인수검토",
            # Sounding out, exploring and weighing a purchase are the same
            # pre-contract step as "추진/검토" and must share its identity.
            "인수타진",
            "인수모색",
            "인수저울질",
            "인수재신청",
            "인수재도전",
            "인수재추진",
            "인수재시동",
            "우선협상",
            "우협",
            "숏리스트",
            "본입찰",
            "예비입찰",
            "실사",
        )
    ):
        return False
    # A process/review classification is based on current-title qualifiers.
    # It therefore remains a target-led sale event even if the headline
    # references the binding contract whose timing is uncertain.
    if deal_status in {"process", "review", "rumor", "regulatory_review"}:
        return True

    # A signed/closed transaction has concrete counterparties and should keep
    # its bilateral identity.  The target-only identity is for the competitive
    # process that precedes a binding agreement.
    return not any(
        term in normalized_title
        for term in (
            "본계약체결",
            "계약체결",
            "인수계약",
            "매각계약",
            "주식양수도계약",
            "거래종결",
            "인수완료",
            "매각완료",
            "잔금완납",
            "대금완납",
        )
    )


def _entity_occurs_in_title(entity: str, normalized_title: str) -> bool:
    return any(
        _normalize(variant) in normalized_title
        for variant in _entity_registry().variants(entity)
        if _normalize(variant)
    )


def _entity_variant_occurs(
    variant: str,
    *,
    raw_text: str,
    normalized_text: str,
) -> bool:
    """Match short Latin aliases only as standalone company tokens.

    A delivery-wide DART registry can legitimately contain short legal names
    such as ``SK``.  Plain substring matching must not then infer that company
    from a different legal name such as ``SK디앤디`` or ``SK오션플랜트``.
    Korean particles are accepted after a standalone acronym, while a longer
    company-name suffix is not.
    """

    normalized_variant = _normalize(variant)
    if not normalized_variant or normalized_variant not in normalized_text:
        return False
    if _entity_registry().canonical_name(variant) == "jyp":
        # These documented issuer aliases are exact names. In particular,
        # JYP Ent/Entertainment must not match an English subsidiary prefix.
        for match in re.finditer(
            rf"(?<![0-9A-Za-z가-힣]){re.escape(variant)}"
            r"(?=$|[^0-9A-Za-z가-힣]|(?:은|는|이|가|의|을|를|와|과|도)(?![0-9A-Za-z가-힣]))",
            raw_text, flags=re.IGNORECASE,
        ):
            if not re.match(r"\s+[A-Za-z]", raw_text[match.end():]):
                return True
        return False
    if re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", variant):
        # Compact normalization drops Han characters. A newsroom spelling
        # such as '수협銀' must not become '수협' inside '인수 협상'.
        # Require the original alias, including its distinguishing character.
        return bool(re.search(re.escape(variant), raw_text, flags=re.IGNORECASE))
    if normalized_variant in {"태광", "애강"}:
        # ``태광`` is a newsroom shorthand for 태광산업, but it is also a
        # substring of unrelated legal names such as TKG태광 and 태광PE.
        # Accept it only as a standalone token (Korean particles are allowed).
        return bool(
            re.search(
                rf"(?<![0-9A-Za-z가-힣]){re.escape(normalized_variant)}"
                r"(?=$|[^0-9A-Za-z가-힣]|(?:에서|으로|에게|부터|까지|"
                r"가|이|은|는|을|를|의|와|과|도|만|에|로)(?![0-9A-Za-z가-힣]))",
                raw_text,
            )
        )
    if not re.fullmatch(r"[a-z][a-z0-9]{1,3}", normalized_variant):
        return normalized_variant in normalized_text

    raw_variant = str(variant).strip()
    if not raw_variant:
        return False
    particles = (
        "에서",
        "으로",
        "에게",
        "한테",
        "부터",
        "까지",
        "처럼",
        "보다",
        "가",
        "이",
        "은",
        "는",
        "을",
        "를",
        "의",
        "와",
        "과",
        "도",
        "만",
        "로",
    )
    for match in re.finditer(
        rf"(?<![0-9A-Za-z가-힣]){re.escape(raw_variant)}",
        raw_text,
        flags=re.IGNORECASE,
    ):
        suffix = raw_text[match.end() :]
        if not suffix:
            return True
        for particle in particles:
            if not suffix.startswith(particle):
                continue
            remainder = suffix[len(particle) :]
            if not remainder or not re.match(r"[0-9A-Za-z가-힣]", remainder):
                return True
        if suffix[0].isspace():
            remainder = suffix.lstrip()
            # ``SK - ...`` is the standalone issuer, while ``SK eternix`` and
            # ``SK C&C`` are longer legal names and must remain one entity.
            if not remainder or not re.match(r"[0-9A-Za-z가-힣]", remainder):
                return True
            continue
        if not re.match(r"[0-9A-Za-z가-힣]", suffix):
            return True
    return False


def _has_ownership_event_signal(item: ClassifiedItem) -> bool:
    normalized = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    if any(_normalize(term) in normalized for term in OWNERSHIP_EVENT_TERMS):
        return True
    return bool(
        re.search(
            r"(?:사업부문|사업부|영업부문)(?:연내|올해|내년|향후)?이관",
            normalized,
        )
    )


def _transaction_subjects(item: ClassifiedItem) -> set[str]:
    title = item.item.title
    asset_subject = _transaction_asset_subject(item)
    if asset_subject:
        return {asset_subject}

    subjects = _structured_transaction_targets(item)
    if subjects:
        return subjects

    bracketed = BRACKETED_TRANSACTION_SUBJECT_RE.search(title)
    if bracketed:
        subject = _clean_transaction_subject(bracketed.group("subject"))
        if subject:
            subjects.add(subject)

    leading = LEADING_TRANSACTION_SUBJECT_RE.search(title)
    if leading:
        rest = _normalize(leading.group("rest"))
        if rest.startswith(LEADING_SUBJECT_ACTION_PREFIXES):
            subject = _clean_transaction_subject(leading.group("subject"))
            if subject:
                subjects.add(subject)

    passive_target = _passive_acquisition_target(item)
    if passive_target:
        subjects.add(passive_target)

    # "Target shares tender offer" is the strongest compact Korean target
    # construction and is safe even when the headline begins with the bidder.
    strong_matches = list(SHARE_TENDER_SUBJECT_RE.finditer(title))
    if not strong_matches and item.item.raw_snippet:
        strong_matches = list(SHARE_TENDER_SUBJECT_RE.finditer(item.item.raw_snippet))
    for match in strong_matches:
        subject = _clean_transaction_subject(match.group("subject"), item=item)
        if subject:
            subjects.add(subject)

    for pattern in (
        VALUED_ACQUISITION_TENDER_SUBJECT_RE,
        ELLIPSIS_TENDER_SUBJECT_RE,
        ACQUISITION_TENDER_SUBJECT_RE,
    ):
        match = pattern.search(title)
        if match:
            subject = _clean_transaction_subject(match.group("subject"), item=item)
            if subject:
                subjects.add(subject)

    # Target-led market reaction and self-delisting headlines often mention
    # the bidder immediately before "공개매수".  In those forms, the company
    # before the comma is the transaction subject, not that adjacent bidder.
    prefer_leading_subject = False
    if not subjects and leading:
        rest = _normalize(leading.group("rest"))
        tender_target_response = (
            "공개매수" in rest
            and any(term in rest for term in TENDER_TARGET_RESPONSE_TERMS)
            and any(term in rest for term in TENDER_TARGET_REVIEW_TERMS)
        )
        prefer_leading_subject = (
            rest.startswith("주식공개매수")
            or any(term in rest for term in LEADING_SUBJECT_CONTEXT_TERMS)
            or tender_target_response
        )
        if prefer_leading_subject:
            subject = _clean_transaction_subject(leading.group("subject"), item=item)
            if subject:
                subjects.add(subject)

    # The weaker "Target tender offer" construction covers shareholder
    # reactions such as "Activist, Target tender offer concerns".  A noun
    # ending in the subject particles 이/가 is a bidder and is rejected by
    # _clean_transaction_subject.
    if not subjects and not prefer_leading_subject:
        matches = list(TENDER_SUBJECT_RE.finditer(title))
        if not matches and item.item.raw_snippet:
            matches = list(TENDER_SUBJECT_RE.finditer(item.item.raw_snippet))
        for match in matches:
            subject = _clean_transaction_subject(match.group("subject"), item=item)
            if subject:
                subjects.add(subject)

    if not subjects:
        action_before_target = ACTION_BEFORE_TENDER_TARGET_RE.search(title)
        if action_before_target:
            subject = _clean_transaction_subject(
                action_before_target.group("subject"),
                item=item,
            )
            if subject:
                subjects.add(subject)

    if not subjects and "공개매수" in _normalize(title):
        nearest_target = _nearest_tender_offer_entity(item)
        if nearest_target:
            subjects.add(nearest_target)

    if not subjects:
        leading_subject = _leading_target_subject(item)
        if leading_subject:
            subjects.add(leading_subject)

    # DART titles normally expose the issuer before a dash.  Metadata is a
    # safe fallback only when there is exactly one meaningful issuer, so a
    # bidder-target news article cannot silently switch its target to bidder.
    if not subjects and item.item.origin == "dart" and _has_ownership_event_signal(item):
        companies = _company_set(item)
        if len(companies) == 1:
            subjects.update(companies)
    return subjects


def _transaction_asset_subject(item: ClassifiedItem) -> str:
    """Return a stable named asset for a sale process when one is explicit.

    Plant and business-unit sales are frequently reported with the owner as the
    headline lead.  Using that owner as the event subject splits later articles
    that lead with the asset itself.  Only a named asset immediately connected
    to an ownership action is accepted; generic words such as ``자회사`` or
    ``사업`` deliberately fail closed.
    """

    unit_subject = _business_unit_subject(item)
    if unit_subject:
        return unit_subject
    resource = resource_asset_transaction(item.item.title, item.item.raw_snippet)
    if resource:
        return _normalize(resource["asset"])

    structured_subject = _structured_business_unit_asset_subject(item)
    if structured_subject:
        return structured_subject

    evidence = " ".join(
        value
        for value in (item.item.title, item.item.raw_snippet)
        if str(value or "").strip()
    )
    compact = _normalize(evidence)
    if not any(
        term in compact for term in ("매각", "양도", "인수", "양수", "이관")
    ):
        return ""

    # Source headlines alternate among ``中공장``, ``충칭 공장`` and
    # ``충칭 후공정 공장``.  This shorthand is safe only when the owner is
    # explicitly SK hynix; a location-only key would merge another company's
    # unrelated Chongqing plant sale into the same cross-day event.
    sk_hynix_owner = any(
        alias in compact
        for alias in ("sk하이닉스", "sk하닉", "skhynix", "에스케이하이닉스")
    )
    explicit_chongqing_factory = "충칭" in compact and "공장" in compact
    abbreviated_china_factory = bool(
        re.search(
            r"(?:中|중국)\s*(?:(?:후공정|패키징)\s*)?공장",
            evidence,
            flags=re.IGNORECASE,
        )
    )
    if explicit_chongqing_factory:
        return "충칭공장" if sk_hynix_owner else ""
    if sk_hynix_owner and abbreviated_china_factory:
        return "충칭공장"

    if not any(noun in evidence for noun in ("공장", "사업부", "램프사업", "조명사업")):
        return ""
    asset_pattern = re.compile(
        r"(?P<asset>(?:(?:[가-힣A-Za-z0-9&.]{1,24}\s+){0,2}"
        r"[가-힣A-Za-z0-9&.]{1,24}\s*)?"
        r"(?:후공정\s*)?(?:공장|사업부문|사업부|램프사업|조명사업))"
        r"[\"'’”]?\s*(?:지분\s*)?"
        r"(?:\d[\d,.]*\s*(?:조|억|만)?\s*"
        r"(?:원|달러|usd|유로|eur|파운드|gbp)?\s*(?:에|으로)?\s*)?"
        r"(?:(?:연내|올해|내년|향후)\s*)?"
        r"(?:매각|양도|인수|양수|이관)",
        flags=re.IGNORECASE,
    )
    # Match the headline and the snippet separately: a phrase must not run
    # from the end of one into the start of the other.
    matches = [match for value in (item.item.title, item.item.raw_snippet) if str(value or "").strip()
               for match in asset_pattern.finditer(str(value))]
    for match in matches:
        asset = _normalize(_trim_asset_lead_prose(match.group("asset")))
        if _asset_contains_prose(asset):
            continue
        if asset in {
            "공장",
            "후공정공장",
            "사업",
            "사업부",
            "사업부문",
            "자회사",
        }:
            continue
        if asset.endswith(("공장", "사업부", "사업부문", "램프사업", "조명사업")):
            owner = _transaction_asset_owner(item, evidence)
            # Factory and business-unit labels recur across many companies.
            # Without an explicit owner, an asset-only semantic ID would
            # suppress an unrelated transaction. The earlier SK hynix branch
            # remains the sole intentionally owner-qualified short alias.
            if not owner:
                return ""
            if asset.startswith(owner):
                asset = asset[len(owner) :]
            if asset.endswith("조명사업"):
                asset = asset[: -len("조명사업")] + "램프사업"
            if asset in {"공장", "후공정공장", "사업부", "사업부문"}:
                return ""
            return f"{owner}{asset}"
    return ""


def _structured_business_unit_asset_subject(item: ClassifiedItem) -> str:
    """Return an owner-qualified business-unit identity from party roles.

    The same transfer is commonly written from opposite directions::

        seller, buyer에 방산 특수사업부 매각
        buyer, seller 방산 특수사업부 인수

    The buyer is not the asset owner, and a bare ``특수사업부`` is not unique.
    Use the structured seller/target roles to retain both the owner and the
    normalized unit name.  Ambiguous or role-free headlines deliberately fall
    through to the older conservative parser below.
    """

    roles = item.item.metadata.get("transaction_party_roles")
    if not isinstance(roles, dict):
        return ""

    raw_sellers = _structured_role_party_values(roles, ("seller",))
    raw_targets = _structured_role_party_values(roles, ("target",))
    sellers = {
        value
        for raw in raw_sellers
        if (value := _canonical_structured_party_name(raw))
    }

    structured_assets = {
        _context_qualified_business_unit_asset(asset, item)
        for raw in raw_targets
        if (asset := _business_unit_asset_name(raw, sellers))
    }
    if len(sellers) == 1 and len(structured_assets) == 1:
        return f"{next(iter(sellers))}{next(iter(structured_assets))}"
    if sellers:
        # A seller was explicit, but its asset was not.  Do not let a buyer or
        # a second company embedded in the prose become the apparent owner.
        return ""

    owner_candidates = {
        value
        for raw in raw_targets
        if not _looks_like_business_unit(raw)
        and (value := _canonical_structured_party_name(raw))
    }
    if len(owner_candidates) != 1:
        return ""
    owner = next(iter(owner_candidates))

    compact_title = _normalize(item.item.title)
    owner_positions = [
        compact_title.find(_normalize(variant))
        for variant in _entity_registry().variants(owner)
        if _normalize(variant) and compact_title.find(_normalize(variant)) >= 0
    ]
    if not owner_positions:
        return ""
    owner_variants = sorted(
        {
            _normalize(variant)
            for variant in _entity_registry().variants(owner)
            if _normalize(variant) and _normalize(variant) in compact_title
        },
        key=len,
        reverse=True,
    )
    for variant in owner_variants:
        match = re.search(
            re.escape(variant)
            + r"(?P<asset>[가-힣A-Za-z0-9&.+-]{2,40}?(?:사업부문|사업부|영업부문))"
            + r"(?:\d[\d,.]*(?:조|억|만)?(?:원|달러|usd|유로|eur|파운드|gbp)?(?:에|으로)?)?"
            + r"(?:(?:연내|올해|내년|향후))?"
            + r"(?:매각|양도|인수|양수|취득|이관)",
            compact_title,
            flags=re.IGNORECASE,
        )
        if not match:
            continue
        asset = _business_unit_asset_name(match.group("asset"), {owner})
        if asset:
            return f"{owner}{asset}"
    return ""


def _looks_like_business_unit(value: str) -> bool:
    normalized = _normalize(value)
    return normalized.endswith(("사업부", "사업부문", "영업부문"))


def _business_unit_asset_name(value: str, owners: set[str]) -> str:
    normalized = _normalize(value)
    if not _looks_like_business_unit(normalized) or _asset_contains_prose(normalized):
        return ""
    for owner in sorted(owners, key=len, reverse=True):
        normalized_owner = _normalize(owner)
        if normalized.startswith(normalized_owner):
            normalized = normalized[len(normalized_owner) :]
            normalized = normalized.removeprefix("의")
            break
    if normalized in {"사업부", "사업부문", "영업부문"}:
        return ""
    return normalized


_ASSET_LEAD_PROSE_TOKEN_RE = re.compile(
    r"(?:위해|하고|하며|하기|하면서|난항|에서|에게|에|을|를|은|는|의|으로|와|과)$"
)


def _trim_asset_lead_prose(value: str) -> str:
    """Drop the words before an asset noun up to the last one that is prose.

    11/09: "회생·공익채권을 변제하기 위해 대형마트 사업부 매각" named
    "변제하기위해대형마트사업부"; the asset is "대형마트 사업부".
    """
    tokens = value.split()
    last_prose = max((index for index, token in enumerate(tokens[:-1])
                      if _ASSET_LEAD_PROSE_TOKEN_RE.search(token)), default=-1)
    return " ".join(tokens[last_prose + 1:])


def _asset_contains_prose(value: str) -> bool:
    """Reject sentence fragments accidentally captured before an asset noun."""

    return bool(
        re.search(
            r"\d+개(?:매각|점포)|예정이다|덜어낸|본체인|여기에|매각할|"
            r"(?:회생계획안?|계획|방침)에따라|(?:인가|승인)이후|"
            r"(?:발표|공시|밝힌|설명한)(?:뒤|후)|(?:나섰고|나서고|진행하는)|"
            r"(?:노조|노동조합|직원|관계자)(?:는|가|의|도)|"
            # 12/03 "KT&G 차입 이어 사업부 매각": a sequence of financing
            # steps, not the name of the unit sold.
            r"(?:차입|상환|지출|투입|조달|출자|대여)(?:이어|에이어|후|이후|하고|해)|이어사업",
            value,
        )
    )


def _context_qualified_business_unit_asset(
    asset: str,
    item: ClassifiedItem,
) -> str:
    """Recover one unambiguous unit qualifier stated elsewhere in the story."""

    if asset != "특수사업부":
        return asset
    evidence = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    qualifiers = {
        value
        for value in ("방산", "철도", "항공", "자동차", "반도체", "배터리")
        if value in evidence
    }
    if len(qualifiers) == 1:
        return f"{next(iter(qualifiers))}{asset}"
    return asset


def _transaction_asset_owner(item: ClassifiedItem, evidence: str) -> str:
    """Return the explicit owner of a generic factory or business unit."""

    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", item.item.title)
    title_compact = _normalize(title)
    if any(term in title_compact for term in ("매각", "양도", "이관")):
        leading = re.match(
            r"^[\"'‘’“”]*(?P<owner>[가-힣A-Za-z0-9&.㈜]{2,40})"
            r"[\"'‘’“”]*\s*[,，:]",
            title,
            flags=re.IGNORECASE,
        )
        if leading:
            owner = _clean_transaction_asset_owner(leading.group("owner"))
            if owner:
                return owner

    # Buyer-led coverage normally names the seller immediately before the
    # asset (``OPmobility, 현대모비스 반도체 사업부 인수``) or possessively
    # in the snippet (``현대모비스의 램프사업``).
    for match in re.finditer(
        r"(?P<owner>[가-힣A-Za-z0-9&.㈜]{2,40})(?:의)?\s+"
        r"(?:(?:[가-힣A-Za-z0-9&.]{1,24}\s+){0,1}"
        r"[가-힣A-Za-z0-9&.]{1,24}\s*)?"
        r"(?:공장|사업부문|사업부|램프\s*사업|조명\s*사업)",
        evidence,
        flags=re.IGNORECASE,
    ):
        owner = _clean_transaction_asset_owner(match.group("owner"))
        if owner:
            return owner
    return ""


def _clean_transaction_asset_owner(value: str) -> str:
    value = value.strip(" \"'‘’“”,，:;()")
    if value.endswith("의"):
        value = value[:-1]
    if re.search(r"(?:와|과|는|은|이|가|을|를|에게|에서|측)$", value):
        return ""
    if _ASSET_LEAD_PROSE_TOKEN_RE.search(value) or re.search(r"하기$", value):
        # "회생채권을 변제하기 위해 대형마트 사업부" has no owner in it.
        return ""
    owner = _canonical_company_name(value)
    if (
        not owner
        or owner in TRANSACTION_SUBJECT_STOPWORDS
        or not _is_meaningful_company(owner)
    ):
        return ""
    return owner


def _passive_acquisition_target(item: ClassifiedItem) -> str:
    match = re.search(
        r"^\s*(?:\[[^\]]+\]\s*)?"
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})\s*[,，]\s*"
        r".{2,70}?(?:에게|에)\s*인수\s*"
        r"(?:완료|됐다|되어|계약|확정|결정|종결)",
        item.item.title,
        flags=re.IGNORECASE,
    )
    if not match:
        return ""
    return _clean_transaction_subject(match.group("subject"), item=item)


def _structured_transaction_targets(item: ClassifiedItem) -> set[str]:
    roles = item.item.metadata.get("transaction_party_roles")
    if not isinstance(roles, dict):
        return set()
    target_roles = ["target"]
    merger_evidence = _normalize(
        " ".join(
            (
                item.item.title,
                str(item.item.metadata.get("transaction_type") or ""),
                str(item.item.metadata.get("report_name") or ""),
            )
        )
    )
    if "합병" in merger_evidence:
        # DART merger details normally call the absorbed company a
        # ``merger_party`` or ``dissolving_company`` rather than ``target``.
        # Omitting those roles let several same-issuer merger filings collapse
        # into one event and made the first arbitrary counterparty authoritative.
        target_roles.extend(("merger_party", "dissolving_company"))
    targets = _structured_role_party_values(roles, tuple(target_roles))
    return {
        value
        for target in targets
        if (value := _canonical_structured_party_name(str(target)))
    }


def _clean_transaction_subject(value: str, item: ClassifiedItem | None = None) -> str:
    value = value.strip()
    if item is not None and value.endswith(("가", "이")):
        possible_actor = _canonical_company_name(value[:-1])
        if possible_actor and possible_actor in _canonical_entity_set(item):
            return ""
    value = value.rstrip("의을를")
    normalized = _canonical_company_name(value)
    if (
        not normalized
        or normalized in {_normalize(term) for term in OWNERSHIP_EVENT_TERMS}
        or normalized in TRANSACTION_SUBJECT_STOPWORDS
    ):
        return ""
    if item is not None and normalized not in _canonical_entity_set(item):
        return ""
    return normalized


def _nearest_tender_offer_entity(item: ClassifiedItem) -> str:
    """Find the company nearest to the tender-offer phrase in the headline."""

    normalized_title = _normalize(item.item.title)
    marker_index = normalized_title.find("공개매수")
    if marker_index < 0:
        return ""

    candidates: list[tuple[int, str]] = []
    for entity in _canonical_entity_set(item):
        clean_entity = _clean_transaction_subject(entity, item=item)
        if not clean_entity:
            continue
        variants = _entity_registry().variants(entity)
        positions: list[tuple[int, int]] = []
        for variant in variants:
            normalized_variant = _normalize(variant)
            if not normalized_variant:
                continue
            start = normalized_title.find(normalized_variant)
            if start >= 0:
                positions.append((start, start + len(normalized_variant)))
        for start, end in positions:
            distance = marker_index - end if end <= marker_index else start - marker_index
            candidates.append((abs(distance), clean_entity))
    if not candidates:
        return ""
    candidates.sort(key=lambda value: (value[0], value[1]))
    return candidates[0][1]


def _leading_target_subject(item: ClassifiedItem) -> str:
    """Recover target-led tender/delisting headlines after weak matches fail."""

    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)+", "", item.item.title).strip()
    match = re.match(
        r"^[\"'‘’“”]*(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,40})[\"'‘’“”]*(?P<rest>.*)$",
        title,
        flags=re.IGNORECASE,
    )
    if not match:
        return ""
    rest = _normalize(match.group("rest"))
    target_context = (
        rest.startswith(("상폐", "자진상폐", "공개매수", "주식공개매수", "2대주주"))
        or any(
            term in rest
            for term in (
                "공개매수에상",
                "공개매수동일가",
                "공개매수가저평가",
                "자진상장폐지",
            )
        )
    )
    if not target_context:
        return ""
    # This construction is itself the validation signal.  Extractors often
    # miss the true company when the next token is "상폐" or "2대주주" and
    # return that context word instead.
    return _clean_transaction_subject(match.group("subject"))


def _should_merge(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    both_deal_stages = left.stage in DEAL_FUZZY_CLUSTER_STAGES and right.stage in DEAL_FUZZY_CLUSTER_STAGES
    regulatory_deal_pair = (
        left.stage in REGULATORY_STAGES and right.stage in DEAL_FUZZY_CLUSTER_STAGES
    ) or (
        right.stage in REGULATORY_STAGES and left.stage in DEAL_FUZZY_CLUSTER_STAGES
    )
    both_regulatory = left.stage in REGULATORY_STAGES and right.stage in REGULATORY_STAGES
    if left.stage != right.stage and not both_deal_stages and not regulatory_deal_pair and not both_regulatory:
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

    if left.stage in REGULATORY_STAGES:
        left_aliases = _known_aliases(
            _normalize(f"{left.item.title} {left.item.raw_snippet}"),
            item=left,
        )
        right_aliases = _known_aliases(
            _normalize(f"{right.item.title} {right.item.raw_snippet}"),
            item=right,
        )
        if "네이버두나무" in left_aliases or "네이버두나무" in right_aliases:
            return "네이버두나무" in left_aliases and "네이버두나무" in right_aliases
        if "우버딜리버리히어로" in left_aliases or "우버딜리버리히어로" in right_aliases:
            return (
                "우버딜리버리히어로" in left_aliases
                and "우버딜리버리히어로" in right_aliases
            )
        left_entities = _canonical_entity_set(left)
        right_entities = _canonical_entity_set(right)
        shared_entities = left_entities.intersection(right_entities)
        if (
            left_entities.difference(shared_entities)
            and right_entities.difference(shared_entities)
        ):
            return False
        if len(shared_entities) >= 2:
            return True
        return bool(
            shared_entities
            and len(overlap) >= 2
            and _token_similarity(left_tokens, right_tokens) >= 0.25
        )

    if left.stage == "지배구조/승계":
        left_aliases = _known_aliases(
            _normalize(f"{left.item.title} {left.item.raw_snippet}"),
            item=left,
        )
        right_aliases = _known_aliases(
            _normalize(f"{right.item.title} {right.item.raw_snippet}"),
            item=right,
        )
        if left_aliases or right_aliases:
            return bool(left_aliases and right_aliases and left_aliases.intersection(right_aliases))
        left_action = _deal_action(
            _normalize(f"{left.item.title} {left.item.raw_snippet}")
        )
        right_action = _deal_action(
            _normalize(f"{right.item.title} {right.item.raw_snippet}")
        )
        if left_action != right_action:
            return False
        shared_entities = _canonical_entity_set(left).intersection(_canonical_entity_set(right))
        if shared_entities:
            return bool(overlap)
        left_primary = _primary_company(left)
        right_primary = _primary_company(right)
        return bool(
            left_primary
            and right_primary
            and left_primary == right_primary
            and len(overlap) >= 2
            and _token_similarity(left_tokens, right_tokens) >= 0.25
        )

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
    left_aliases = _known_aliases(left_text, item=left)
    right_aliases = _known_aliases(right_text, item=right)
    if left_aliases and right_aliases and left_aliases.intersection(right_aliases):
        return True
    if "우버딜리버리히어로" in left_aliases or "우버딜리버리히어로" in right_aliases:
        return (
            "우버딜리버리히어로" in left_aliases
            and "우버딜리버리히어로" in right_aliases
        )

    left_entities = _canonical_entity_set(left)
    right_entities = _canonical_entity_set(right)
    shared_entities = left_entities.intersection(right_entities)
    if (
        left_entities.difference(shared_entities)
        and right_entities.difference(shared_entities)
    ):
        return False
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
    if (
        left_entities.difference(shared_entities)
        and right_entities.difference(shared_entities)
    ):
        # The shared buyer alone is not enough when both headlines identify a
        # different target.
        return False

    if _action_family(_deal_action(_normalize(f"{left.item.title} {left.item.raw_snippet}"))) != _action_family(
        _deal_action(_normalize(f"{right.item.title} {right.item.raw_snippet}"))
    ):
        return False

    if len(shared_entities) >= 2:
        return True
    return len(overlap) >= 1


def issue_key(item: ClassifiedItem) -> str:
    cache = _ACTIVE_ISSUE_KEY_CACHE.get()
    cache_key = id(item)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    with entity_identity_context([item]):
        value = _issue_key_with_entity_identity(item)
    if cache is not None:
        cache[cache_key] = value
    return value


def union_merger_event_key(item: ClassifiedItem) -> str:
    company = union_merger_company(item.item.title)
    if not company or item.story_role != "reaction":
        return ""

    linked_parties = _headline_linked_snippet_parties(item)
    if linked_parties:
        return linked_parties[1]
    partner = re.search(r"([가-힣A-Za-z0-9&.]{2,30}?)(?:와|과)\s+(?:소규모)?합병", item.item.title)
    scope = _canonical_company_name(company)
    if partner and (name := _canonical_company_name(partner.group(1))) != scope:
        scope += "|" + name
    return "reaction:" + scope + ":merger-opposition"


def _shareholder_engagement_event_key(item: ClassifiedItem) -> str:
    if item.item.origin == "dart":
        return ""
    evidence = shareholder_engagement_evidence(item.item.title, item.item.raw_snippet)
    if not evidence:
        return ""
    company = _canonical_company_name(str(evidence["company"]))
    actor = _canonical_company_name(str(evidence.get("actor") or ""))
    if not company or not actor or evidence.get("ambiguous"):
        return "url:" + (item.item.url.strip().lower() or _normalize(item.item.title))
    return f"governance:{company}:shareholder-demand:{actor}"


def _share_exchange_or_buyout_parties(title: str, snippet: str = "") -> set[str]:
    """Parent and subsidiary of a share exchange or a holder's stake buyout.

    12/01: "SK에코플랜트, SK㈜와 포괄적 주식교환 의결", "SK, SK에코플랜트
    완전자회사 편입 추진" and "SK㈜, 글랜우드·한투 보유 에코플랜트 RCPS 4220억에
    매입 확정" name the parent and the company, never a seller as the target.
    """
    head = re.split(r"[…⋯]|\.{2,}", re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", title), maxsplit=1)[0]
    if re.search(r"완전\s*자회사\s*편입\s*(?:이?후|\d+\s*(?:년|개월)\s*만에)\s*재?매각", head):
        return set()
    patterns = (
        rf"^(?P<a>{COMPANY_CORE})\s*[,，]\s*(?P<b>{COMPANY_CORE})(?:와|과)\s*(?:포괄적\s*)?주식\s*교환",
        rf"^(?P<a>{COMPANY_CORE})\s*[,，]\s*(?P<b>{COMPANY_CORE})\s*(?:를|을)?\s*(?:100%\s*)?완전\s*자회사(?:로)?\s*(?:편입|화)",
        rf"^(?P<a>{COMPANY_CORE})\s*[,，]\s*[^…⋯]{{0,30}}?보유\s+(?P<b>{COMPANY_CORE})\s+(?:RCPS|우선주|보통주|지분|주식)",
    )
    for pattern in patterns:
        match = re.match(pattern, head)
        if match:
            buyer, company = match["a"], match["b"]
            # "SK㈜, … 에코플랜트 RCPS": the body's "SK에코플랜트" is the full name.
            group = re.sub(r"㈜|\(주\)|주식회사", "", buyer).strip()
            if (len(compact_entity_text(group)) <= 4 and not re.search(r"㈜|\(주\)", company)
                    and not compact_entity_text(company).startswith(compact_entity_text(group))
                    and compact_entity_text(group + company) in compact_entity_text(f"{title} {snippet}")):
                company = group + company
            parties = {_canonical_company_name(buyer), _canonical_company_name(company)}
            if len(parties) == 2 and "" not in parties:
                return parties
    return set()


def _issue_key_with_entity_identity(item: ClassifiedItem) -> str:
    if subject := _specific_sale_object(item):
        return "event:ownership-transfer:" + subject
    if exchange := item.item.metadata.get("_exchange_update"):
        return exchange["key"]
    if inquiry_key := _acquisition_inquiry_key(item):
        return inquiry_key
    if item.item.origin != "dart" and (exchange := _share_exchange_or_buyout_parties(item.item.title, item.item.raw_snippet)):
        return "deal:" + "|".join(sorted(exchange)) + "|acquisition"
    if item.item.origin != "dart" and (spun_off := split_launch_entity(item.item.title)):
        if name := _canonical_company_name(spun_off):
            return f"reorg:{name}:split-launch"
    tender = (current_subsidiary_tender_evidence(item.item.title, item.item.raw_snippet)
              or (target_led_tender_evidence(item.item.title, item.item.raw_snippet)
                  if item.item.origin != "dart" else {}))
    if tender:
        normalized = _normalize(_event_identity_text(item))
        aliases = _known_aliases(normalized, item=item)
        if aliases:
            return "alias:" + "|".join(sorted(aliases)) + "|" + _alias_action(aliases, _structured_deal_action(item, normalized))
        parties = {_canonical_company_name(tender[role]) for role in ("buyer", "target")}
        if len(parties) == 2 and "" not in parties:
            return "deal:" + "|".join(sorted(parties)) + "|acquisition"
    participation = acquisition_participation_evidence(item.item.title, item.item.raw_snippet)
    if participation:
        parties = {_canonical_company_name(str(participation[role])) for role in ("investor", "target")}
        if len(parties) == 2 and "" not in parties:
            return "deal:" + "|".join(sorted(parties)) + "|strategic-stake"
    if item.item.metadata.get("dart_business_terms_conflict"):
        return "url:" + item.item.url
    business_transfer = _dart_business_transfer_key(item)
    if business_transfer:
        return business_transfer
    typed_key = _ownership_statistics_key(item) or _portfolio_response_key(item) or _joint_acquisition_key(item) or _scoped_asset_key(item) or _subsidiary_rumor_key(item)
    if typed_key:
        return typed_key
    engagement_key = _shareholder_engagement_event_key(item)
    if engagement_key:
        return engagement_key
    succession_key = _succession_event_key(item)
    if succession_key:
        return succession_key
    personnel_key = _personnel_event_key(item)
    if personnel_key:
        return personnel_key
    owner_key = _reconciled_owner_tender_key(item)
    if owner_key:
        return owner_key
    owner_change_key = _largest_shareholder_change_key(item)
    if owner_change_key:
        return owner_change_key
    personal_sale_key = _personal_share_disposal_key(item)
    if personal_sale_key:
        return personal_sale_key
    internal_key = _reconciled_internal_transfer_key(item)
    if internal_key:
        return internal_key
    combination_key = _completed_combination_key(item)
    if combination_key:
        return combination_key
    if is_acquisition_investment_participation(item.item.title, item.item.raw_snippet):
        roles = item.item.metadata.get('transaction_party_roles', {})
        buyers = roles.get('buyer', []) if isinstance(roles, dict) else []
        targets = roles.get('target', []) if isinstance(roles, dict) else []
        if not buyers or not targets:
            buyer_match = re.match(rf"^(?:\[[^]]+\]\s*)?(?P<buyer>{COMPANY_CORE})\s*[,，]", item.item.title)
            target_matches = list(re.finditer(rf"(?P<target>{COMPANY_CORE})\s*[’'\"]?\s*인수", item.item.title))
            if buyer_match and len(target_matches) == 1:
                buyers = [buyer_match['buyer']]
                targets = [target_matches[0]['target']]
        if len(buyers) == 1 and len(targets) == 1:
            buyer = _canonical_company_name(str(buyers[0]).removesuffix('그룹'))
            target = _canonical_company_name(str(targets[0]))
            if buyer and target and buyer != target:
                return 'deal:' + '|'.join(sorted((buyer, target))) + '|strategic-stake'
    personal_pair = personal_stake_transaction_parties(item.item.title, item.item.raw_snippet)
    if personal_pair:
        return "deal:" + "|".join(sorted(_canonical_company_name(p) for p in personal_pair)) + "|strategic-stake"
    qualified_pair = qualified_acquisition_parties(item.item.title)
    correction = corroborated_article_target(item.item.title, item.item.raw_snippet)
    if correction:
        return "deal:" + "|".join(sorted(_canonical_company_name(p) for p in (correction[0], correction[2]))) + "|acquisition"
    if qualified_pair:
        return "deal:" + "|".join(sorted(_canonical_company_name(p) for p in qualified_pair)) + "|acquisition"
    bidder_key = bidder_withdrawal_event_key(item)
    if bidder_key:
        return bidder_key
    if is_transaction_enforcement_coverage(item.item.title, item.item.raw_snippet):
        evidence = _enforcement_evidence(item)
        return str(evidence.get("key") or "url:" + item.item.url)
    reaction_key = union_merger_event_key(item)
    if reaction_key:
        return reaction_key
    if item.event_type == EVENT_MARKET_INSIGHT:
        return "url:" + (
            item.item.url.strip().lower() or _normalize(item.item.title)
        )
    if _is_hypothetical_sports_roster_story(item.item.title):
        # A club-takeover scenario used only to speculate about player
        # signings is not evidence of the ownership transaction itself.  A
        # URL identity keeps it from mutating or merging into a real deal ID
        # even if an upstream classifier temporarily admits the article.
        return "url:" + (item.item.url.strip().lower() or _normalize(item.item.title))

    text = _event_identity_text(item)
    normalized = _normalize(text)
    action = _structured_deal_action(item, normalized)
    kai_stake_key = _kai_minority_stake_event_key(item, normalized)
    if kai_stake_key:
        return kai_stake_key
    aliases = _known_aliases(normalized, item=item)
    governance_analysis_key = _governance_analysis_event_key(item, aliases)
    if governance_analysis_key:
        return governance_analysis_key
    unit_subject = _business_unit_subject(item)
    if aliases and (not unit_subject or aliases.intersection(ALIAS_ACTION_OVERRIDES)):
        return "alias:" + "|".join(sorted(aliases)) + "|" + _alias_action(aliases, action)

    if unit_subject:
        return "event:ownership-transfer:" + unit_subject

    if coordinated := _coordinated_affiliate_merger_key(item):
        return coordinated
    semantic_key = (
        _dart_acquisition_withdrawal_event_key(item)
        or merger_remedy_policy_event_key(item)
        or _tax_reform_policy_event_key(item)
        or _regulatory_event_key(item)
        or _governance_event_key(item)
        or _fund_financed_deal_key(item)
    )
    if semantic_key:
        return semantic_key

    spac_merger_key = _spac_merger_event_key(item, normalized)
    if spac_merger_key:
        return spac_merger_key

    capital_market_key = _capital_market_event_key(item, normalized, action)
    if capital_market_key:
        return capital_market_key

    funding_key = _funding_event_key(item, normalized, action)
    if funding_key:
        return funding_key

    canonical_key = _canonical_deal_key(item, normalized, action)
    if canonical_key:
        return canonical_key

    companies = _canonical_metadata_companies(item)
    if companies:
        return "company:" + "|".join(sorted(companies[:2])) + "|" + action

    tokens = [token for token in _topic_tokens(item.item.title) if token not in GENERIC_TOKENS]
    if len(tokens) >= 2:
        return "topic:" + "|".join(sorted(tokens[:3])) + "|" + action
    return "url:" + (item.item.url.strip().lower() or _normalize(item.item.title))


def _personal_share_disposal_key(item: ClassifiedItem) -> str:
    pair = personal_share_disposal_parties(item.item.title, item.item.raw_snippet)
    if not pair:
        evidence = item.item.metadata.get("personal_share_disposal_evidence")
        if isinstance(evidence, dict) and evidence.get("corroborated_by"):
            candidate = personal_share_disposal_parties(
                item.item.title, item.item.raw_snippet, require_person_evidence=False,
                holder_candidates=((str(evidence.get("holder", "")), str(evidence.get("issuer", ""))),),
            )
            if candidate == (evidence.get("holder"), evidence.get("issuer")):
                pair = candidate
    if not pair:
        return ""
    return "deal:" + "|".join(sorted(_canonical_company_name(value) for value in pair)) + "|strategic-stake"


def _largest_shareholder_change_key(item: ClassifiedItem) -> str:
    pair = largest_shareholder_change_parties(item.item.title, item.item.raw_snippet)
    if not pair:
        return ""
    buyer, target = pair
    if paid_new_share_owner_evidence(item.item.title, item.item.raw_snippet):
        # Source-bound issuer grammar validates names whose last syllable can
        # otherwise look like a Korean case marker. Keep generic aliases strict.
        buyer, target = (_canonical_structured_party_name(value) for value in pair)
        return "deal:" + "|".join(sorted((buyer, target))) + "|strategic-stake" if buyer and target and buyer != target else ""
    # Group/bare editorial references denote the same named owner here.
    # Operating subsidiaries require article-local co-reference evidence.
    buyer = _canonical_company_name(buyer.removesuffix("그룹"))
    target = _canonical_company_name(target)
    return "deal:" + "|".join(sorted((buyer, target))) + "|strategic-stake"


def _reconciled_owner_tender_key(item: ClassifiedItem) -> str | None:
    evidence = item.item.metadata.get('owner_tender_taxonomy_reconciliation')
    if not isinstance(evidence, dict) or item.event_type != 'governance' or not evidence.get('anchor_url'):
        return None
    buyer = _canonical_company_name(str(evidence.get('buyer', '')))
    issuer = _canonical_company_name(str(evidence.get('issuer', '')))
    return 'deal:' + '|'.join(sorted((buyer, issuer))) + '|strategic-stake' if buyer and issuer and buyer != issuer else None


def _completed_combination_key(item: ClassifiedItem) -> str | None:
    evidence = item.item.metadata.get('completed_combination_identity')
    if not isinstance(evidence, dict) or item.deal_status != 'completed' or not evidence.get('anchor_url'):
        return None
    parties = {_canonical_company_name(str(party)) for party in evidence.get('parties', [])} - {''}
    return 'deal:' + '|'.join(sorted(parties)) + '|acquisition' if len(parties) == 2 else None


def _reconciled_internal_transfer_key(item: ClassifiedItem) -> str | None:
    evidence = item.item.metadata.get('reconciled_internal_transfer')
    if not isinstance(evidence, dict) or item.control_effect != 'internal_reorganization':
        return None
    buyer = _canonical_company_name(str(evidence.get('buyer', '')))
    target = _canonical_company_name(str(evidence.get('target', '')))
    if not buyer or not target or buyer == target or not evidence.get('anchor_url'):
        return None
    return 'deal:' + '|'.join(sorted((buyer, target))) + '|acquisition'


def _governance_analysis_event_key(
    item: ClassifiedItem,
    aliases: set[str],
) -> str | None:
    if (
        item.event_type != "governance"
        or item.story_role != "analysis"
        or not is_material_governance_analysis(
            item.item.title,
            item.item.raw_snippet,
            source=item.item.source,
            url=item.item.url,
        )
        or item.item.published_at is None
    ):
        return None

    reorganization_scope = _governance_reorganization_scope(item)
    if reorganization_scope:
        return f"alias:{reorganization_scope}|governance-analysis"
    subjects = sorted(aliases)
    if not subjects:
        # A numbered profile names the subject in the series tag. Snippets
        # often mention officers or generic prose before the actual company.
        series = re.match(
            r"^\[(?:진단|분석|점검)[^\]]{0,30}[①-⑳]\s*([가-힣A-Za-z0-9&]{2,24})\s*\]",
            item.item.title.strip(),
        )
        subjects = ([_normalize(series[1])] if series else [
            name for name in _canonical_metadata_companies(item)
            if not re.fullmatch(r"(?:수석|총괄|대표)?(?:부?회장|부?사장|대표이사|전무|상무)", name)
        ])
    if subjects:
        subject = subjects[0]
    else:
        bracket = re.match(r"^\[([^\]]{2,60})\]", item.item.title.strip())
        subject = _normalize(bracket.group(1)) if bracket else ""
    if not subject:
        return None

    published_date = item.item.published_at.astimezone(
        timezone(timedelta(hours=9))
    ).date().isoformat()
    return f"governance-analysis:{subject}:{published_date}"


def _governance_reorganization_scope(item: ClassifiedItem) -> str:
    """Identify coverage of the same named restructuring, not a whole group.

    The abbreviated department-store headline reports the broadcasting
    approval deadline of Hyundai Home Shopping's split-and-merger. The other
    account names that subsidiary and its holding company. Require those
    structural steps; a dividend or family gift in the same group is separate.
    """

    if item.event_type != "governance" or item.story_role != "analysis":
        return ""
    title = _normalize(item.item.title.replace("현대百", "현대백화점"))
    detail = _normalize(item.item.raw_snippet)
    if not any(term in title for term in ("현대지에프홀딩스", "현대백화점", "현대홈쇼핑")):
        return ""
    if not re.search(r"지배구조.*개편|개편.*지배구조", title):
        return ""
    if "분할" not in detail or "합병" not in detail:
        return ""
    named_structure = (
        "현대홈쇼핑" in detail
        and "현대지에프홀딩스" in detail
        and any(term in detail for term in ("투자부문", "인적분할", "주식교환"))
    )
    approval_structure = (
        "현대백화점" in title
        and any(term in detail for term in ("방미통위", "방송미디어통신위원회"))
        and "분할등기" in detail
        and "채권자이의제출" in detail
    )
    return "현대홈쇼핑분할합병" if named_structure or approval_structure else ""


def _enforcement_evidence(item: ClassifiedItem) -> dict[str, object]:
    title, snippet = item.item.title, item.item.raw_snippet
    if not is_transaction_enforcement_coverage(title, snippet) or item.item.published_at is None:
        return {}
    text = _normalize(f"{title} {snippet}")
    if "미공개" not in text or "정보" not in text:
        return {}
    # A prosecution or court decision is a later proceeding, even if its
    # background cites the commission's original announcement.
    if re.search(r"(?:^|[.…])\s*(?:검찰|법원|금감원|금융감독원|공정위)\s*[,，]", title):
        return {}
    authority = "ssc" if any(term in text for term in ("증선위", "증권선물위원회")) else (
        "financial-regulator" if "금융위원회" in text or "금융위" in text else ""
    )
    if not authority:
        return {}
    published = item.item.published_at.astimezone(timezone(timedelta(hours=9))).date()
    meeting = re.search(r"제\s*(\d+)\s*차\s*(?:증권선물위원회\s*)?정례회의", f"{title} {snippet}")
    session_day = re.search(
        r"(?<!\d)(?:(?P<year>20\d{2})년\s*)?(?:(?P<month>\d{1,2})월\s*)?"
        r"(?P<day>\d{1,2})일\s*(?:열린\s*)?(?:제\d+차\s*)?정례회의", snippet,
    )
    day = published
    if session_day:
        try:
            day = date(
                int(session_day.group("year") or published.year),
                int(session_day.group("month") or published.month),
                int(session_day.group("day")),
            )
            if day > published:
                return {}
        except ValueError:
            return {}
    elif re.search(r"전날\s*(?:열린\s*)?(?:제\d+차\s*)?정례회의", snippet):
        day -= timedelta(days=1)
    count_match = re.search(r"(?<!\d)(\d+)\s*(?:건|곳)", f"{title} {snippet}")
    count = count_match.group(1) if count_match else "4" if "총네건" in text else ""
    cases: set[str] = set()
    if "공개매수" in text and any(value in text for value in ("임직원", "직원")):
        cases.add("tender-employees")
    if "신기술" in text and any(value in text for value in ("대표", "경영진", "금융전문회사")):
        cases.add("venture-finance-manager")
    if "재무적투자자" in text and any(value in text for value in ("양수도", "경영권", "계약")):
        cases.add("financial-investor-control-contract")
    if "대량취득자" in text and any(value in text for value in ("대리인", "제조업체")):
        cases.add("control-buyer-agent")
    details: set[str] = set()
    if "tender-employees" in cases and "5명" in text and "2024년6월" in text:
        details.add("tender-employee-5-june2024")
    number = meeting.group(1) if meeting else ""
    key = (
        f"enforcement:ssc:{day.isoformat()}:insider-information:meeting-{number}:cases-{count}"
        if authority == "ssc" and number and count and len(cases) >= 2 else ""
    )
    return {"key": key, "date": day.isoformat(), "authority": authority,
            "meeting": number, "count": count, "cases": cases, "details": details}


def _enforcement_anchor_assignments(items: Sequence[ClassifiedItem]) -> dict[int, str]:
    evidence = {id(item): _enforcement_evidence(item) for item in items}
    anchors: dict[str, dict[str, object]] = {}
    assignments: dict[int, str] = {}
    for item_id, value in evidence.items():
        key = str(value.get("key") or "")
        if not key:
            continue
        assignments[item_id] = key
        if key not in anchors:
            anchors[key] = {**value, "cases": set(value["cases"]), "details": set(value["details"])}
        else:
            anchors[key]["cases"].update(value["cases"])
            anchors[key]["details"].update(value["details"])
    # First attach articles with an explicit common batch or several matching
    # cases. Their very specific case detail can then attach a short report
    # that describes just that case. Ambiguous support never joins two anchors.
    for _ in range(2):
        additions: list[tuple[int, str]] = []
        for item_id, value in evidence.items():
            if not value or item_id in assignments:
                continue
            matching: list[str] = []
            for key, anchor in anchors.items():
                if value["date"] != anchor["date"]:
                    continue
                if any(value[field] and value[field] != anchor[field] for field in ("meeting", "count")):
                    continue
                common = set(value["cases"]) & set(anchor["cases"])
                precise = set(value["details"]) & set(anchor["details"])
                explicit_batch = value["meeting"] and value["count"]
                if len(common) >= 2 or precise or (explicit_batch and common):
                    matching.append(key)
            if len(matching) == 1:
                additions.append((item_id, matching[0]))
        for item_id, key in additions:
            assignments[item_id] = key
            anchors[key]["cases"].update(evidence[item_id]["cases"])
            anchors[key]["details"].update(evidence[item_id]["details"])
    return assignments


def enforcement_cluster_key(items: Sequence[ClassifiedItem]) -> str | None:
    if not items:
        return None
    assignments = _enforcement_anchor_assignments(items)
    keys = {assignments.get(id(item)) for item in items}
    return next(iter(keys)) if len(keys) == 1 and None not in keys else None


def _tax_reform_policy_event_key(item: ClassifiedItem) -> str | None:
    topic = tax_reform_policy_topic(item.item.title)
    if not topic:
        return None
    year_match = re.search(r"\b(20\d{2})\b", item.item.title)
    year = (
        year_match.group(1)
        if year_match
        else str(item.item.published_at.year)
        if item.item.published_at is not None
        else "undated"
    )
    return f"policy:tax-reform:{year}:{topic}"


_FINANCIAL_SUFFIX = r"(?:저축은행|은행|증권|생명|화재|손보|카드|캐피탈)"


def _coordinated_affiliate_merger_key(item: ClassifiedItem) -> str:
    """12/02-03: "BNK 부산·경남은행 합병 논의 재점화", "BNK금융, 경남·부산은행
    합병 논의 중단해야", "부산은행·경남은행 합병 논의…" are one merger
    under discussion whatever the order or the shared suffix."""
    if item.item.origin == "dart":
        return ""
    title = re.sub(rf"(?<![가-힣])([가-힣]{{2,4}})[·ㆍ]([가-힣]{{2,4}})({_FINANCIAL_SUFFIX})(?![가-힣])",
                   lambda m: m[0] if re.search(_FINANCIAL_SUFFIX + "$", m[1]) else f"{m[1]}{m[3]}·{m[2]}{m[3]}", item.item.title)
    pair = (rf"(?P<a>[가-힣A-Za-z]{{2,8}}{_FINANCIAL_SUFFIX})\s*(?:[·ㆍ,]|와|과)\s*(?P<b>[가-힣A-Za-z]{{2,8}}{_FINANCIAL_SUFFIX})"
            r"\s*(?:간\s*)?(?:의\s*)?(?:합병|통합\s*(?=검토|논의))")
    match = re.search(pair, title)
    if not match:
        # "경남은행 합병 논의 중단하라": one bank in the headline, the pair in
        # the article's own text.
        one = re.search(rf"([가-힣A-Za-z]{{2,8}}{_FINANCIAL_SUFFIX})\s*(?:과의\s*|와의\s*)?합병", title)
        snippet = re.sub(rf"(?<![가-힣])([가-힣]{{2,4}})[·ㆍ]([가-힣]{{2,4}})({_FINANCIAL_SUFFIX})(?![가-힣])",
                         lambda m: m[0] if re.search(_FINANCIAL_SUFFIX + "$", m[1]) else f"{m[1]}{m[3]}·{m[2]}{m[3]}",
                         item.item.raw_snippet)
        match = re.search(pair, snippet) if one else None
        if not match or one[1] not in {match["a"], match["b"]}:
            return ""
    from newsclipper.transaction_pairs import verified_target_name
    left, right = match["a"], match["b"]
    parties = sorted({_canonical_company_name(verified_target_name(a, b) or b)
                      for a, b in ((left, right), (right, left))} - {""})
    return "deal:" + "|".join(parties) + "|merger" if len(parties) == 2 else ""


def merger_remedy_policy_event_key(item: ClassifiedItem) -> str:
    topic = supervision_topic(item.item.title, item.item.raw_snippet)
    if topic and item.item.published_at:
        if topic.startswith(BEAR_HUG_TOPIC):
            return f"policy:supervision:{topic}"
        if topic.startswith("ownership-cap:"):
            # A proposed cap is debated for days (12/01 한경협 objection,
            # 12/02 proposal report); one card per week, not per day.
            return f"policy:supervision:{topic}:{item.item.published_at:%G-W%V}"
        return f"policy:supervision:{topic}:{item.item.published_at:%Y-%m-%d}"
    if not is_merger_remedy_supervision_reform(item.item.title, item.item.raw_snippet):
        return ''
    if item.item.published_at is None:
        return ''
    # Authority and narrowly identified rule topic remain stable across
    # publisher paraphrases; the annual generation avoids reusing a prior
    # year's amendment. Enactment/proposal are facts, not separate identities.
    return f'policy:kftc:{item.item.published_at.year}:merger-remedy-supervision'


def _dart_acquisition_withdrawal_event_key(
    item: ClassifiedItem,
) -> str | None:
    """Return a target- or receipt-scoped DART withdrawal identity.

    The issuer alone is not a transaction identity: one listed company can
    withdraw acquisitions of several targets in the same disclosure batch.
    Prefer one validated structured counterparty.  If enrichment did not
    expose it, retain the official receipt as a fail-open per-filing scope;
    a separate narrow bridge joins genuine paired notices later.
    """

    if not _is_dart_acquisition_withdrawal_item(item):
        return None
    issuer = _dart_acquisition_withdrawal_issuer(item)
    if not issuer:
        return None
    targets = _dart_acquisition_withdrawal_targets(item)
    if len(targets) == 1:
        return (
            f"dart-withdrawal:{issuer}|{next(iter(targets))}:acquisition"
        )
    receipt_anchor = _dart_acquisition_withdrawal_receipt_anchor(item)
    if not receipt_anchor:
        return None
    return f"dart-withdrawal:{issuer}|receipt-{receipt_anchor}:acquisition"


def dart_acquisition_withdrawal_cluster_key(
    items: Sequence[ClassifiedItem],
) -> str | None:
    """Return a trusted stable key for one linked withdrawal component."""

    if not items or not all(
        _is_dart_acquisition_withdrawal_item(item) for item in items
    ):
        return None
    issuers = {
        issuer
        for item in items
        if (issuer := _dart_acquisition_withdrawal_issuer(item))
    }
    if len(issuers) != 1:
        return None
    targets = {
        target
        for item in items
        for target in _dart_acquisition_withdrawal_targets(item)
    }
    if len(targets) > 1:
        return None

    if len(items) > 1:
        # Revalidate connectedness independently of the caller's cluster.
        # This also protects history IDs if a future generic clustering rule
        # accidentally admits an unrelated same-issuer filing.
        reached = {0}
        pending = [0]
        while pending:
            left_index = pending.pop()
            for right_index in range(len(items)):
                if right_index in reached:
                    continue
                if _should_merge_dart_acquisition_withdrawal(
                    items[left_index],
                    items[right_index],
                ):
                    reached.add(right_index)
                    pending.append(right_index)
        if len(reached) != len(items):
            return None

    issuer = next(iter(issuers))
    if targets:
        return f"dart-withdrawal:{issuer}|{next(iter(targets))}:acquisition"

    receipt_anchors = {
        anchor
        for item in items
        if (anchor := _dart_acquisition_withdrawal_receipt_anchor(item))
    }
    if not receipt_anchors:
        return None
    # Linked corrections use the original receipt when it is supplied.  The
    # actual AlphaAI pair has no original-receipt field, so the earlier of its
    # adjacent official receipts is the deterministic chain anchor.
    receipt_anchor = min(receipt_anchors)
    return f"dart-withdrawal:{issuer}|receipt-{receipt_anchor}:acquisition"


def _is_dart_acquisition_withdrawal_item(item: ClassifiedItem) -> bool:
    return bool(
        item.item.origin == "dart"
        and is_acquisition_withdrawal_report(
            f"{item.item.title} {item.item.raw_snippet}"
        )
    )


def _dart_acquisition_withdrawal_issuer(item: ClassifiedItem) -> str:
    issuer = _canonical_company_name(item.item.title.partition(" - ")[0])
    if issuer:
        return issuer
    companies = _canonical_metadata_companies(item)
    return companies[0] if companies else ""


def _dart_acquisition_withdrawal_targets(item: ClassifiedItem) -> set[str]:
    """Return only a uniquely validated structured target/counterparty."""

    issuer = _dart_acquisition_withdrawal_issuer(item)
    roles = item.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        # A named target outranks a seller/counterparty: the latter may be a
        # shareholder while the underlying acquisition subject is a company.
        for role_names in (("target",), ("counterparty",), ("seller",)):
            role_targets = {
                value
                for raw in _structured_role_party_values(roles, role_names)
                if (value := _canonical_structured_party_name(raw))
                and value != issuer
            }
            if len(role_targets) == 1:
                return role_targets
            if len(role_targets) > 1:
                return set()

    raw_parties = item.item.metadata.get("transaction_parties") or []
    if isinstance(raw_parties, str):
        raw_parties = [raw_parties]
    if not isinstance(raw_parties, list):
        return set()
    counterparties = {
        value
        for raw in raw_parties
        if (value := _canonical_structured_party_name(str(raw)))
        and value != issuer
    }
    return counterparties if len(counterparties) == 1 else set()


def _dart_receipt_number(item: ClassifiedItem, field: str = "receipt_no") -> str:
    raw = re.sub(r"\D", "", str(item.item.metadata.get(field) or ""))
    if raw:
        return raw
    if field == "receipt_no":
        match = re.search(
            r"(?:rcpNo=|receipt[-/:])(?P<receipt>\d{8,20})",
            item.item.url,
            flags=re.IGNORECASE,
        )
        if match:
            return match.group("receipt")
    return ""


def _dart_acquisition_withdrawal_receipt_anchor(
    item: ClassifiedItem,
) -> str:
    return (
        _dart_receipt_number(item, "dart_original_receipt_no")
        or _dart_receipt_number(item)
    )


def _dart_withdrawal_strong_family_keys(item: ClassifiedItem) -> set[str]:
    raw_keys = item.item.metadata.get("dart_event_family_keys") or []
    if isinstance(raw_keys, str):
        raw_keys = [raw_keys]
    if not isinstance(raw_keys, list):
        return set()
    return {
        value
        for raw in raw_keys
        if (value := str(raw).strip()).startswith(
            ("dart:receipt:", "dart:deal:")
        )
    }


def _dart_withdrawal_has_official_receipt_link(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_current = _dart_receipt_number(left)
    right_current = _dart_receipt_number(right)
    left_original = _dart_receipt_number(left, "dart_original_receipt_no")
    right_original = _dart_receipt_number(right, "dart_original_receipt_no")
    if left_current and left_current == right_current:
        return True
    if left_original and left_original in {right_current, right_original}:
        return True
    if right_original and right_original in {left_current, left_original}:
        return True
    return bool(
        _dart_withdrawal_strong_family_keys(left).intersection(
            _dart_withdrawal_strong_family_keys(right)
        )
    )


def _dart_withdrawal_report_kind(item: ClassifiedItem) -> str:
    raw = f"{item.item.raw_snippet} {item.item.title.partition(' - ')[2]}"
    normalized = _normalize(raw)
    if "기타주요경영사항" in normalized and "타법인주식" in normalized:
        return "withdrawal-notice"
    is_correction = bool(item.item.metadata.get("dart_is_correction")) or bool(
        re.search(r"\[(?:기재|첨부|일괄)?정정\]", raw)
    )
    if (
        is_correction
        and "타법인주식및출자증권취득결정" in normalized
    ):
        return "acquisition-correction"
    return ""


def _dart_withdrawal_is_adjacent_paired_family(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    """Recover the narrow AlphaAI-style pair when OpenDART omits linkage."""

    kinds = {_dart_withdrawal_report_kind(left), _dart_withdrawal_report_kind(right)}
    if kinds != {"withdrawal-notice", "acquisition-correction"}:
        return False
    if (
        left.item.published_at is None
        or right.item.published_at is None
        or left.item.published_at != right.item.published_at
    ):
        return False
    left_receipt = _dart_receipt_number(left)
    right_receipt = _dart_receipt_number(right)
    if not (
        len(left_receipt) == 14
        and len(right_receipt) == 14
        and left_receipt[:8] == right_receipt[:8]
    ):
        return False
    return abs(int(left_receipt) - int(right_receipt)) == 1


def _dart_acquisition_withdrawal_target_conflict(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    if not (
        _is_dart_acquisition_withdrawal_item(left)
        and _is_dart_acquisition_withdrawal_item(right)
    ):
        return False
    left_targets = _dart_acquisition_withdrawal_targets(left)
    right_targets = _dart_acquisition_withdrawal_targets(right)
    return bool(
        left_targets
        and right_targets
        and left_targets.isdisjoint(right_targets)
    )


def _should_merge_dart_acquisition_withdrawal(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    if not (
        _is_dart_acquisition_withdrawal_item(left)
        and _is_dart_acquisition_withdrawal_item(right)
    ):
        return False
    left_issuer = _dart_acquisition_withdrawal_issuer(left)
    right_issuer = _dart_acquisition_withdrawal_issuer(right)
    if not left_issuer or left_issuer != right_issuer:
        return False
    if _dart_acquisition_withdrawal_target_conflict(left, right):
        return False

    left_targets = _dart_acquisition_withdrawal_targets(left)
    right_targets = _dart_acquisition_withdrawal_targets(right)
    if left_targets and right_targets:
        return left_targets == right_targets
    if _dart_withdrawal_has_official_receipt_link(left, right):
        return True
    # Do not apply the reconstruction fallback once both filings expose a
    # target: their verified identity, not receipt adjacency, is authoritative.
    if left_targets or right_targets:
        return False
    return _dart_withdrawal_is_adjacent_paired_family(left, right)


def _regulatory_event_key(item: ClassifiedItem) -> str | None:
    if item.stage not in REGULATORY_STAGES and item.story_role != "regulatory":
        return None
    if item.item.metadata.get("regulatory_acquisition_subject"):
        # A shareholder-review milestone belongs to its explicitly bound
        # buyer/target acquisition, including headlines that only say "품나".
        return None

    normalized_title = _normalize(item.item.title)
    named_asset = _named_regulatory_transaction_asset(item.item.title)
    if named_asset:
        owner_scope = _named_regulatory_asset_owner_scope(
            item.item.title,
            named_asset,
        )
        # A project/asset name is not globally unique.  It becomes a trusted
        # ledger identity only when the current headline also supplies a
        # stable owner/party scope.  This prevents unrelated companies that
        # happen to use the same numbered project name from over-merging.
        if owner_scope:
            return f"regulatory-asset:{owner_scope}|{named_asset}:combination"
    if any(
        term in normalized_title
        for term in ("인수", "매각", "공개매수", "합병")
    ):
        # An approval article that names the underlying transaction should
        # keep that transaction's deal identity.  The regulatory key is for
        # combination decisions such as Korail-SR where no buyer/seller action
        # is stated in the headline.
        return None
    parties = {
        entity
        for entity in _canonical_entities(item, normalized_title)
        if entity
        and entity not in TRANSACTION_SUBJECT_STOPWORDS
        and _entity_occurs_in_title(entity, normalized_title)
    }
    if len(parties) < 2:
        pair = re.search(
            r"(?:공정위|금융위|금감원|규제당국|ftc|doj)?\s*[,，:]?\s*"
            r"(?P<left>[가-힣A-Za-z0-9&.㈜]{2,30})\s*"
            r"[·ㆍ・/&+\-–—]\s*"
            r"(?P<right>[가-힣A-Za-z0-9&.㈜]{2,30})\s*"
            r"(?:기업결합|결합|통합|합병)",
            item.item.title,
            flags=re.IGNORECASE,
        )
        if pair:
            parties.update(
                value
                for raw in (pair.group("left"), pair.group("right"))
                if (value := _canonical_company_name(raw))
                and value not in TRANSACTION_SUBJECT_STOPWORDS
            )
    if len(parties) != 2:
        return None
    return "regulatory:" + "|".join(sorted(parties)) + ":combination"


def _parse_regulatory_asset_key(key: str) -> tuple[str, str] | None:
    prefix = "regulatory-asset:"
    suffix = ":combination"
    if not key.startswith(prefix) or not key.endswith(suffix):
        return None
    body = key[len(prefix) : -len(suffix)]
    owner_scope, separator, asset = body.rpartition("|")
    if separator != "|" or not owner_scope or not asset:
        return None
    return owner_scope, asset


def _explicit_named_regulatory_asset_owner_scope(
    item: ClassifiedItem,
    asset: str,
) -> str:
    """Return an explicit owner pair, including non-curated collision scope."""

    curated_scope = _named_regulatory_asset_owner_scope(item.item.title, asset)
    if curated_scope:
        return curated_scope
    asset_match = re.search(
        r"\s*".join(re.escape(character) for character in asset),
        item.item.title,
        flags=re.IGNORECASE,
    )
    if asset_match is None and asset == "대산1호":
        asset_match = re.search(
            r"[\"'‘’“”]석유화학\s*재편\s*1\s*호[\"'‘’“”]",
            item.item.title,
            flags=re.IGNORECASE,
        )
    if not asset_match:
        return ""
    # Owner names must precede the named project.  Product/remedy text after
    # it (for example ``LDPE·EVA 가격 제한``) is not a transaction party.
    owner_context = item.item.title[: asset_match.start()]
    pair = re.search(
        r"(?:공정위|금융위|금감원|규제당국|ftc|doj)?\s*[,，:]?\s*"
        r"(?P<left>[가-힣A-Za-z0-9&.㈜]{2,30})\s*"
        r"[·ㆍ・/&+\-–—]\s*"
        r"(?P<right>[가-힣A-Za-z0-9&.㈜]{2,30})",
        owner_context,
        flags=re.IGNORECASE,
    )
    if not pair:
        return ""
    owners = {
        value
        for raw in (pair.group("left"), pair.group("right"))
        if (value := _canonical_company_name(raw))
        and value not in TRANSACTION_SUBJECT_STOPWORDS
    }
    if len(owners) != 2:
        return ""
    return "|".join(sorted(owners))


def _named_regulatory_asset_owner_conflict(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_asset = _named_regulatory_transaction_asset(left.item.title)
    right_asset = _named_regulatory_transaction_asset(right.item.title)
    if not left_asset or left_asset != right_asset:
        return False
    left_scope = _explicit_named_regulatory_asset_owner_scope(left, left_asset)
    right_scope = _explicit_named_regulatory_asset_owner_scope(right, right_asset)
    return bool(left_scope and right_scope and left_scope != right_scope)


def _named_regulatory_asset_generic_owner_is_ambiguous(
    left: ClassifiedItem,
    right: ClassifiedItem,
    *,
    owner_scopes_by_asset: dict[str, set[str]],
) -> bool:
    left_asset = _named_regulatory_transaction_asset(left.item.title)
    right_asset = _named_regulatory_transaction_asset(right.item.title)
    if not left_asset or left_asset != right_asset:
        return False
    if len(owner_scopes_by_asset.get(left_asset, set())) <= 1:
        return False
    left_scope = _explicit_named_regulatory_asset_owner_scope(left, left_asset)
    right_scope = _explicit_named_regulatory_asset_owner_scope(right, right_asset)
    # With two owner interpretations in one batch, an owner-less headline is
    # ambiguous and must support neither component.
    return bool(left_scope) != bool(right_scope)


def _named_regulatory_asset_is_owner_support_pair(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_asset = _named_regulatory_transaction_asset(left.item.title)
    right_asset = _named_regulatory_transaction_asset(right.item.title)
    if not left_asset or left_asset != right_asset:
        return False
    left_scope = _explicit_named_regulatory_asset_owner_scope(left, left_asset)
    right_scope = _explicit_named_regulatory_asset_owner_scope(right, right_asset)
    return bool(left_scope) != bool(right_scope)


def _named_regulatory_asset_items_within_window(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_time = left.item.published_at
    right_time = right.item.published_at
    if left_time is None or right_time is None:
        return False
    if (left_time.tzinfo is None) != (right_time.tzinfo is None):
        return False
    return abs((left_time - right_time).total_seconds()) <= 24 * 60 * 60


def _should_merge_named_regulatory_asset_support(
    left: ClassifiedItem,
    right: ClassifiedItem,
    *,
    unambiguous_owner_scopes: dict[str, str],
) -> bool:
    if not (
        (left.stage in REGULATORY_STAGES or left.story_role == "regulatory")
        and (right.stage in REGULATORY_STAGES or right.story_role == "regulatory")
    ):
        return False
    left_asset = _named_regulatory_transaction_asset(left.item.title)
    right_asset = _named_regulatory_transaction_asset(right.item.title)
    if not left_asset or left_asset != right_asset:
        return False
    owner_scope = unambiguous_owner_scopes.get(left_asset)
    if not owner_scope:
        return False
    left_scope = _explicit_named_regulatory_asset_owner_scope(left, left_asset)
    right_scope = _explicit_named_regulatory_asset_owner_scope(right, right_asset)
    if left_scope and left_scope != owner_scope:
        return False
    if right_scope and right_scope != owner_scope:
        return False
    if not left_scope and not right_scope:
        return False
    return _named_regulatory_asset_items_within_window(left, right)


def regulatory_asset_cluster_key(
    items: Sequence[ClassifiedItem],
) -> str | None:
    """Promote support coverage only through one owner-scoped asset anchor."""

    if not items:
        return None
    assets = [
        _named_regulatory_transaction_asset(item.item.title)
        for item in items
    ]
    if not assets[0] or any(asset != assets[0] for asset in assets):
        return None
    asset = assets[0]
    stable_keys = {
        key
        for item in items
        if (key := issue_key(item)).startswith("regulatory-asset:")
        and (_parse_regulatory_asset_key(key) or ("", ""))[1] == asset
    }
    if len(stable_keys) != 1:
        return None
    stable_key = next(iter(stable_keys))
    owner_scope, _asset = _parse_regulatory_asset_key(stable_key) or ("", "")
    explicit_scopes = {
        scope
        for item in items
        if (
            scope := _explicit_named_regulatory_asset_owner_scope(item, asset)
        )
    }
    if not owner_scope or explicit_scopes.difference({owner_scope}):
        return None
    owner_items = [item for item in items if issue_key(item) == stable_key]
    if not owner_items:
        return None
    if any(
        issue_key(item) != stable_key
        and not any(
            _named_regulatory_asset_items_within_window(item, owner_item)
            for owner_item in owner_items
        )
        for item in items
    ):
        return None
    return stable_key


def _named_regulatory_asset_owner_scope(title: str, asset: str) -> str:
    compact = _normalize(title)
    if asset == "대산1호" and "롯데" in compact and any(
        term in compact for term in ("hd현대", "현대오일뱅크")
    ):
        return "롯데hd현대"
    return ""


def _named_regulatory_transaction_asset(title: str) -> str:
    compact = _normalize(title)
    if not any(
        term in compact
        for term in (
            "기업결합",
            "조건부승인",
            "결합조건부승인",
            "합병조건부승인",
        )
    ):
        return ""

    if (
        re.search(
            r"[\"'‘’“”]석유화학\s*재편\s*1\s*호[\"'‘’“”]",
            title,
            flags=re.IGNORECASE,
        )
        and re.search(
            r"대산\s*(?:기업결합|결합|합병)\s*조건부\s*승인",
            title,
            flags=re.IGNORECASE,
        )
    ):
        # One Aug. 21 wire headline calls the same owner-scoped project
        # ``석유화학 재편 1호`` and places ``대산`` immediately before the
        # approval action.  Both pieces are required; a numbered reform
        # project in another region remains a different asset.
        return "대산1호"

    patterns = (
        r"[\"'‘’“”](?P<asset>[가-힣A-Za-z][가-힣A-Za-z0-9&.+\- ]{1,36}?"
        r"\s*\d+\s*호(?:\s*프로젝트)?)[\"'‘’“”]",
        r"(?P<asset>[가-힣A-Za-z]{2,20}\s*\d+\s*호(?:\s*프로젝트)?)",
    )
    for pattern in patterns:
        match = re.search(pattern, title, flags=re.IGNORECASE)
        if not match:
            continue
        asset = _normalize(match.group("asset"))
        asset = re.sub(r"프로젝트$", "", asset)
        if len(asset) >= 3:
            return asset
    return ""


def _governance_event_key(item: ClassifiedItem) -> str | None:
    if ownership_statistics_evidence(item.item.title, item.item.raw_snippet):
        return None
    if item.stage != "지배구조/승계" and item.event_type != "governance":
        return None
    compact_title = _normalize(item.item.title)
    if _is_hd_hyundai_jung_succession(compact_title):
        return "governance:hd현대:succession:정기선"
    succession_signal = any(
        term in compact_title
        for term in ("승계", "후계", "상속", "증여")
    ) or (
        "오너" in compact_title
        and any(term in compact_title for term in ("지분", "최대주주"))
    )
    if not succession_signal:
        return None
    direct_subject, direct_actor = _governance_subject_actor_pair(item.item.title)
    actor = direct_actor or _governance_actor(item.item.title)
    subject = direct_subject or _governance_subject(item, actor)
    if not subject or not actor:
        return None
    return f"governance:{subject}:succession:{actor}"


def _is_hd_hyundai_jung_succession(compact_title: str) -> bool:
    if "정기선" not in compact_title:
        return False
    if any(term in compact_title for term in ("김동관", "한화")):
        return False
    return any(
        term in compact_title
        for term in (
            "승계",
            "오너경영",
            "지분",
            "주주",
            "증여세",
            "후계",
            "3세경영",
        )
    )


def _governance_subject_actor_pair(title: str) -> tuple[str, str]:
    pair_patterns = (
        r"(?P<subject>[A-Za-z]{2,10}[가-힣A-Za-z0-9&.]{1,20})\s+"
        r"(?P<actor>[가-힣]{2,4})\s*(?:승계|후계|지분)",
        r"^\s*(?P<actor>[가-힣]{2,4})\s*[,，].{0,100}?"
        r"(?P<subject>[A-Za-z]{2,10}[가-힣A-Za-z0-9&.]{1,20})\s*"
        r"(?:\d대\s*주주|최대주주)",
    )
    for pattern in pair_patterns:
        match = re.search(pattern, title, flags=re.IGNORECASE)
        if not match:
            continue
        actor = match.group("actor")
        if not _is_probable_governance_actor(actor):
            continue
        subject = _normalize_governance_subject(match.group("subject"))
        if subject and subject != _normalize(actor):
            return subject, actor
    return "", ""


def _governance_actor(title: str) -> str:
    patterns = (
        r"(?P<actor>[가-힣]{2,4})\s*(?:대표|회장|부회장|사장|최대주주|號)",
        r"(?:2세|3세|4세|후계자)[\s'‘’\"]*(?P<actor>[가-힣]{2,4})",
        r"^\s*(?P<actor>[가-힣]{2,4})\s*[,，]",
        r"(?:…|\.{3})\s*(?P<actor>[가-힣]{2,4})\s*[,，]",
    )
    for pattern in patterns:
        match = re.search(pattern, title)
        if match and _is_probable_governance_actor(match.group("actor")):
            return match.group("actor")
    return ""


def _is_probable_governance_actor(value: str) -> bool:
    ignored = {
        "경영권",
        "대주주",
        "세대교체",
        "상속",
        "승계",
        "오너가",
        "정부",
        "지배구조",
        "창업주",
        "최대주주",
    }
    company_endings = (
        "건설",
        "그룹",
        "금융",
        "바이오",
        "산업",
        "은행",
        "전자",
        "제약",
        "증권",
        "테크",
        "홀딩스",
    )
    return value not in ignored and not value.endswith(company_endings)


def _governance_subject(item: ClassifiedItem, actor: str) -> str:
    normalized_title = _normalize(item.item.title)
    candidates = [
        entity
        for entity in _canonical_entities(item, normalized_title)
        if entity
        and entity != _normalize(actor)
        and entity not in TRANSACTION_SUBJECT_STOPWORDS
        and _entity_occurs_in_title(entity, normalized_title)
    ]
    if candidates:
        return _normalize_governance_subject(candidates[0])

    patterns = (
        r"^\s*(?:\[[^\]]+\]\s*)*(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]",
        r"(?:완성한|마친|찍은)\s+(?P<subject>[A-Za-z][A-Za-z0-9&.]{1,15}(?:그룹|홀딩스)?)",
        r"(?P<subject>[A-Za-z][A-Za-z0-9&.]{1,15}(?:그룹|홀딩스))",
    )
    for pattern in patterns:
        match = re.search(pattern, item.item.title, flags=re.IGNORECASE)
        if not match:
            continue
        subject = _normalize_governance_subject(match.group("subject"))
        if subject and subject != _normalize(actor):
            return subject
    return ""


def _normalize_governance_subject(value: str) -> str:
    subject = _canonical_company_name(value) or _normalize(value)
    for suffix in ("홀딩스", "그룹"):
        if subject.endswith(suffix) and len(subject) > len(suffix) + 1:
            subject = subject[: -len(suffix)]
            break
    return subject


def _fund_financed_deal_key(item: ClassifiedItem) -> str | None:
    title = item.item.title
    if not is_fund_closing_context(title):
        return None
    buyer_match = re.match(
        r"^\s*(?:\[[^\]]+\]\s*)*(?P<buyer>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]",
        title,
        flags=re.IGNORECASE,
    )
    target_match = re.search(
        r"(?:…|\.{3}|[,'’\"]\s*클로징)\s*"
        r"(?P<target>[가-힣A-Za-z0-9&.㈜]{2,30})\s+"
        r"인수에\s*(?:투입|활용)",
        title,
        flags=re.IGNORECASE,
    )
    if not buyer_match or not target_match:
        return None
    parties = {
        value
        for raw in (buyer_match.group("buyer"), target_match.group("target"))
        if (value := _canonical_company_name(raw))
    }
    if len(parties) != 2:
        return None
    return "deal:" + "|".join(sorted(parties)) + "|acquisition"


def issue_debug(item: ClassifiedItem) -> dict[str, object]:
    with entity_identity_context([item]):
        return _issue_debug_with_entity_identity(item)


def _issue_debug_with_entity_identity(
    item: ClassifiedItem,
) -> dict[str, object]:
    text = _event_identity_text(item)
    normalized = _normalize(text)
    action = _structured_deal_action(item, normalized)
    aliases = sorted(_known_aliases(normalized, item=item))
    canonical_entities = _canonical_entities(item, normalized)
    entity_ids = [
        _entity_registry().entity_id(entity)
        for entity in canonical_entities
    ]
    official_entity_ids = sorted(
        {
            str(reference["entity_id"])
            for reference in metadata_entity_references(item.item.metadata)
        }
    )
    return {
        "key": issue_key(item),
        "action": _alias_action(set(aliases), action) if aliases else action,
        "aliases": aliases,
        "canonical_entities": canonical_entities,
        "entity_ids": entity_ids,
        "official_entity_ids": official_entity_ids,
    }


def entity_identity_diagnostics(
    items: Sequence[ClassifiedItem],
) -> list[dict[str, object]]:
    """Describe aliases and official identifiers resolved in this delivery."""

    with entity_identity_context(items):
        return _entity_identity_diagnostics_with_registry(items)


def _entity_identity_diagnostics_with_registry(
    items: Sequence[ClassifiedItem],
) -> list[dict[str, object]]:
    groups: dict[str, dict[str, object]] = {}
    for item in items:
        raw_values = [
            *_cached_extract_companies(item.item),
            *(_structured_party_values(item)),
        ]
        for reference in metadata_entity_references(item.item.metadata):
            raw_values.append(str(reference["name"]))

        observed_for_item: set[str] = set()
        for raw_value in raw_values:
            canonical = _canonical_company_name(raw_value)
            if not canonical:
                continue
            identity = _entity_registry().resolve(raw_value)
            entity_id = (
                identity.entity_id
                if identity
                else _entity_registry().entity_id(canonical)
            )
            row = groups.setdefault(
                entity_id,
                {
                    "entity_id": entity_id,
                    "canonical_name": canonical,
                    "observed_names": set(),
                    "resolution_sources": set(),
                    "official_entity_ids": set(),
                    "article_urls": set(),
                },
            )
            row["observed_names"].add(str(raw_value).strip())
            row["resolution_sources"].add(
                identity.resolution if identity else "normalized-name"
            )
            if entity_id not in observed_for_item:
                row["article_urls"].add(item.item.url)
                observed_for_item.add(entity_id)

        for reference in metadata_entity_references(item.item.metadata):
            canonical = _canonical_company_name(str(reference["name"]))
            if not canonical:
                continue
            identity = _entity_registry().resolve(str(reference["name"]))
            entity_id = (
                identity.entity_id
                if identity
                else _entity_registry().entity_id(canonical)
            )
            row = groups.setdefault(
                entity_id,
                {
                    "entity_id": entity_id,
                    "canonical_name": canonical,
                    "observed_names": {str(reference["name"]).strip()},
                    "resolution_sources": {"official-reference"},
                    "official_entity_ids": set(),
                    "article_urls": {item.item.url},
                },
            )
            row["official_entity_ids"].add(str(reference["entity_id"]))
            row["resolution_sources"].add("official-reference")

    result: list[dict[str, object]] = []
    for row in groups.values():
        observed_names = sorted(row["observed_names"])
        official_entity_ids = sorted(row["official_entity_ids"])
        resolution_sources = sorted(row["resolution_sources"])
        if (
            len({compact_entity_text(value) for value in observed_names}) < 2
            and not official_entity_ids
            and "acronym-pronunciation" not in resolution_sources
        ):
            continue
        result.append(
            {
                "entity_id": row["entity_id"],
                "canonical_name": row["canonical_name"],
                "observed_names": observed_names,
                "resolution_sources": resolution_sources,
                "official_entity_ids": official_entity_ids,
                "article_count": len(row["article_urls"]),
            }
        )
    return sorted(result, key=lambda row: str(row["entity_id"]))


def _company_set(item: ClassifiedItem) -> set[str]:
    return set(_canonical_metadata_companies(item))


def _metadata_company_values(item: ClassifiedItem) -> list[str]:
    companies = item.item.metadata.get("companies") or []
    if isinstance(companies, str):
        return [companies]
    return [str(company) for company in companies if str(company).strip()]


def _structured_party_values(item: ClassifiedItem) -> list[str]:
    values: list[str] = []
    parties = item.item.metadata.get("transaction_parties") or []
    if isinstance(parties, str):
        parties = [parties]
    if isinstance(parties, list):
        values.extend(str(value) for value in parties if str(value).strip())

    roles = item.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        for role_values in roles.values():
            if isinstance(role_values, str):
                role_values = [role_values]
            if isinstance(role_values, list):
                values.extend(
                    str(value)
                    for value in role_values
                    if str(value).strip()
                )
    return values


def _observed_entity_names(
    items: Sequence[ClassifiedItem],
) -> list[str]:
    values: list[str] = []
    for item in items:
        values.extend(_cached_extract_companies(item.item))
        values.extend(_structured_party_values(item))
        values.extend(
            str(reference["name"])
            for reference in metadata_entity_references(item.item.metadata)
        )
    return values


def _observed_entity_references(
    items: Sequence[ClassifiedItem],
) -> list[dict[str, object]]:
    return [
        dict(reference)
        for item in items
        for reference in metadata_entity_references(item.item.metadata)
    ]


def explicit_transaction_company_keys(item: ClassifiedItem) -> set[str]:
    """Return companies explicit in the headline or structured deal fields.

    Search snippets and collector-level ``companies`` metadata are useful for
    discovery, but they can describe background transactions.  Cross-origin
    news/DART bridges use this stricter evidence set so a sector article cannot
    inherit a filing merely because its snippet names the issuer.
    """

    normalized_title = _normalize(item.item.title)
    result = {
        entity
        for entity in _canonical_entities(
            item,
            _normalize(_event_identity_text(item)),
        )
        if _entity_occurs_in_title(entity, normalized_title)
    }
    for party in _structured_party_values(item):
        canonical = _canonical_structured_party_name(party)
        if canonical:
            result.add(canonical)
    return result


def _canonical_metadata_companies(item: ClassifiedItem) -> list[str]:
    cache = _ACTIVE_CANONICAL_COMPANY_CACHE.get()
    cache_key = id(item)
    if cache is not None and cache_key in cache:
        return list(cache[cache_key])
    result: list[str] = []
    seen: set[str] = set()
    for company in _cached_extract_companies(item.item):
        value = _canonical_company_name(company)
        entity_id = _entity_registry().entity_id(value)
        if value and entity_id not in seen:
            result.append(value)
            seen.add(entity_id)
    parties = item.item.metadata.get("transaction_parties") or []
    if isinstance(parties, str):
        parties = [parties]
    if isinstance(parties, list):
        for company in parties:
            value = _canonical_structured_party_name(str(company))
            entity_id = _entity_registry().entity_id(value)
            if value and entity_id not in seen:
                result.append(value)
                seen.add(entity_id)
    if cache is not None:
        cache[cache_key] = tuple(result)
    return result


def _has_structured_transaction_parties(item: ClassifiedItem) -> bool:
    parties = item.item.metadata.get("transaction_parties")
    if not isinstance(parties, list):
        return False
    return len(
        {
            value
            for party in parties
            if (value := _canonical_structured_party_name(str(party)))
        }
    ) >= 2


def _canonical_structured_party_name(value: str) -> str:
    for _ in range(2):
        value = _DART_NAME_NOTE_RE.sub("", str(value or ""))
    normalized = _normalize(value)
    if not normalized or normalized in STRUCTURED_PARTY_STOPWORDS or _asset_contains_prose(normalized):
        return ""
    if normalized in {"본사", "대형마트", "자가점포", "점포"} or re.fullmatch(r"\d+(?:개점|개점포|곳)", normalized):
        return ""
    identity = _entity_registry().resolve(value)
    if identity:
        return identity.canonical_name
    normalized = re.sub(r"(?:주식회사|유한회사|limited|ltd|inc|corp)$", "", normalized)
    if (
        len(normalized) < 2
        or normalized in GENERIC_COMPANY_TOKENS
        or normalized in STRUCTURED_PARTY_STOPWORDS
        or _is_amount_like(normalized)
    ):
        return ""
    return normalized


def _primary_company(item: ClassifiedItem) -> str:
    companies = _canonical_metadata_companies(item)
    if companies:
        return companies[0]
    return ""


def _canonical_entity_set(item: ClassifiedItem) -> set[str]:
    normalized = _normalize(_event_identity_text(item))
    return set(_canonical_entities(item, normalized))


def _event_identity_text(item: ClassifiedItem) -> str:
    if current := executive_current_deal(item.item.title):
        # The excerpt can repeat the executive's earlier deal or even list
        # their portfolio. Only the current clause names this transaction.
        return current
    parties = item.item.metadata.get("transaction_parties") or []
    if isinstance(parties, str):
        parties = [parties]
    structured_parties = " ".join(str(value) for value in parties if str(value).strip())
    transaction_type = str(item.item.metadata.get("transaction_type") or "")
    return f"{item.item.title} {item.item.raw_snippet} {structured_parties} {transaction_type}".strip()


def _structured_deal_action(item: ClassifiedItem, normalized: str) -> str:
    transaction_type = str(item.item.metadata.get("transaction_type") or "").strip().lower()
    if transaction_type in {"merger", "acquisition", "take-private", "control-transfer"}:
        return transaction_type
    if transaction_type == "sale":
        return "control-transfer"
    # The additive editorial taxonomy has already distinguished a bilateral
    # minority stake from a startup round.  Use that decision for event
    # identity too, so opposite-direction headlines cannot split one deal into
    # ``funding:*`` and ``deal:*`` cards.
    if item.event_type == "minority_equity":
        return "strategic-stake"
    if _is_curacle_memento_issue(normalized):
        # This curated licensing/funding sequence is one event even when one
        # headline happens to describe the partner's fundraise.
        return "curacle-memento"
    # Bidder changes depend on word and clause boundaries lost in normalization.
    headline = current_action_after_background(item.item.title) or item.item.title
    explicit_headline_action = _explicit_headline_transaction_action(headline)
    if explicit_headline_action:
        return explicit_headline_action
    # Search snippets often describe an older funding round, IPO, or another
    # transaction involving one of the same companies.  A concrete action in
    # the current headline is stronger evidence for this article's event and
    # must not be overwritten by that background text.
    headline_action = _deal_action(_normalize(headline))
    if headline_action != "deal":
        return headline_action
    return _deal_action(normalized)


def _explicit_headline_transaction_action(title: str) -> str:
    """Return a current headline milestone before considering future plans."""

    normalized = _normalize(title)
    if headline_control_sale_parties(title):
        return "control-transfer"
    if "최대주주" in normalized and any(
        term in normalized
        for term in (
            "변경",
            "오른다",
            "올랐다",
            "오를예정",
            "등극",
        )
    ):
        return "acquisition"
    if "흡수합병" in normalized:
        return "merger"
    if re.search(
        r"(?:투자\s*유치|투자유치|투자를\s*유치|투자\s*받)",
        title,
        flags=re.IGNORECASE,
    ):
        return "startup-funding"
    if re.search(
        r"합병\s*(?:결정|완료|계약|추진|확정|합의|체결|종결|승인)",
        title,
        flags=re.IGNORECASE,
    ):
        return "merger"
    if re.search(
        r"인수\s*(?:결정|완료|계약|추진|확정|합의|체결|종결|승인)",
        title,
        flags=re.IGNORECASE,
    ):
        return "acquisition"
    if "공개매수" in normalized:
        if re.fullmatch(r"[가-힣a-z0-9&]{2,40}공개매수", normalized):
            # A bare subject + noun phrase has no current milestone.  Keep
            # legacy fail-open identity until a verb, price, reaction, or
            # structured transaction fact establishes the event action.
            return ""
        return "take-private" if _is_take_private_action(normalized) else "acquisition"
    return ""


def _token_similarity(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left.intersection(right)) / max(len(left.union(right)), 1)


def _is_hypothetical_sports_roster_story(title: str) -> bool:
    """Identify club-buyout hypotheticals whose actual topic is recruitment."""

    normalized = _normalize(title)
    hypothetical = any(
        marker in normalized
        for marker in (
            "인수시나리오",
            "인수완료되면",
            "인수한다면",
            "인수할경우",
            "인수시",
            "인수가정",
        )
    )
    roster_story = any(
        marker in normalized
        for marker in (
            "선수영입",
            "초호화영입",
            "영입전",
            "이적료",
            "스쿼드",
            "공격수영입",
            "미드필더영입",
            "수비수영입",
        )
    )
    return hypothetical and roster_story


def _is_anthropic_decart_issue(normalized: str) -> bool:
    """Unify Decart naming variants for the Anthropic acquisition process."""

    target_variants = (
        "decartai",
        "decart",
        "데카르트ai",
        "데카르트",
        "디카트",
    )
    has_target = any(marker in normalized for marker in target_variants)
    if not has_target:
        return False
    has_buyer = "anthropic" in normalized or "앤트로픽" in normalized
    has_transaction = any(
        marker in normalized
        for marker in (
            "인수",
            "매각",
            "매입",
            "매수",
            "acquisition",
            "acquire",
        )
    )
    has_process = any(
        marker in normalized
        for marker in (
            "협상",
            "추진",
            "검토",
            "합의",
            "계약",
            "완료",
        )
    )
    if has_buyer:
        return has_transaction

    # A target-led sale report may precede disclosure of Anthropic's name, but
    # Decart can also be the buyer or the parent selling another asset.  In the
    # buyer-less case require grammar that makes Decart itself the object of
    # the transaction.  A narrow value/price phrase is allowed between a
    # title-leading target and ``sale negotiations``; arbitrary company or
    # subsidiary descriptions are intentionally not.
    target_pattern = "(?:" + "|".join(re.escape(value) for value in target_variants) + ")"
    explicit_target = bool(
        re.search(
            rf"(?:{target_pattern}(?:를|을)?인수(?:협상|추진|검토|합의|계약)?|"
            rf"{target_pattern}매각(?:협상|추진|검토|합의|계약)?)",
            normalized,
        )
    )
    value_led_target_sale = bool(
        re.fullmatch(
            rf"{target_pattern}"
            r"(?:(?:최대|약|기업가치|가치로|몸값|규모|에|로)|"
            r"\d+(?:\.\d+)?(?:조|억|만)?(?:원|달러)?){0,8}"
            r"매각(?:협상|추진|검토|합의|계약)",
            normalized,
        )
    )
    return has_transaction and has_process and (explicit_target or value_led_target_sale)


def _is_kdb_life_sale_issue(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    """Use the KDB Life alias only when KDB Life is the sale target."""

    if "kdb생명" not in normalized:
        return False

    title = item.item.title if item is not None else normalized
    normalized_title = _normalize(title)
    if "kdb생명" not in normalized_title:
        return False

    if _normalize(failed_sale_headline_target(title)) == "kdb생명":
        return True

    if item is not None:
        party_roles = item.item.metadata.get("transaction_party_roles")
        if isinstance(party_roles, dict):
            target_values = party_roles.get("target") or []
            buyer_values = party_roles.get("buyer") or []
            if isinstance(target_values, str):
                target_values = [target_values]
            if isinstance(buyer_values, str):
                buyer_values = [buyer_values]
            target_has_kdb = any(
                "kdb생명" in _normalize(str(value))
                for value in target_values
            )
            buyer_has_kdb = any(
                "kdb생명" in _normalize(str(value))
                for value in buyer_values
            )
            if target_has_kdb:
                return True
            if buyer_has_kdb:
                return False

    # A title-leading "KDB생명, [other target] 인수" describes KDB Life as
    # the buyer.  It must not reuse the curated identity for the KDB Life sale.
    if re.search(
        r"^\s*kdb생명\s*[,，:：]\s*.{2,60}?"
        r"(?:인수|매입|취득|품는다|품어|품기로)",
        title,
        flags=re.IGNORECASE,
    ):
        return False

    # Buyer-led and passive-target headlines can describe the current KDB
    # Life sale without the literal ``KDB Life acquisition`` adjacency used
    # by older coverage: ``Korea Investment holds KDB Life`` or ``KDB Life in
    # Korea Investment's arms``.  Inspect only the current headline (plus
    # structured roles above), never the search snippet, to avoid importing a
    # comparison deal into this long-lived alias.
    if any(
        marker in normalized_title
        for marker in (
            "kdb생명새주인",
            "kdb생명주인",
            "kdb생명찜",
            "kdb생명품는다",
            "kdb생명품에",
            "품에안긴kdb생명",
            "품는kdb생명",
            "품은kdb생명",
        )
    ):
        return True

    if any(
        marker in normalized_title
        for marker in (
            "kdb생명매각",
            "kdb생명인수전",
            "kdb생명인수",
            "kdb생명인수실사",
            "kdb생명인수본입찰",
            "kdb생명인수예비입찰",
            "kdb생명인수우선협상",
            "kdb생명인수우협",
            "kdb생명실사",
            "kdb생명본입찰",
            "kdb생명예비입찰",
            "kdb생명숏리스트",
            "kdb생명우선협상",
            "kdb생명우협",
            "kdb생명새주인",
            "kdb생명주인찾기",
        )
    ):
        return True
    return bool(
        re.search(
            r"kdb생명.{0,28}(?:매각|인수전|인수각축전|본입찰|예비입찰|"
            r"숏리스트|우선협상|우협|실사|새주인|주인찾기)",
            normalized_title,
        )
        or re.search(
            r"(?:본입찰|예비입찰|숏리스트|우선협상|우협|실사).{0,20}kdb생명",
            normalized_title,
        )
    )


def _is_homeplus_company_sale_process_issue(normalized_title: str) -> bool:
    """Recognize only the current sale process for Homeplus itself."""

    if "홈플러스" not in normalized_title:
        return False
    homeplus_context = normalized_title[normalized_title.find("홈플러스") :]
    if any(
        marker in homeplus_context[:16]
        for marker in ("홈플러스무관", "홈플러스와무관", "홈플러스관계없")
    ):
        return False
    if any(
        term in normalized_title
        for term in (
            "홈플러스익스프레스",
            "홈플익스프레스",
            "홈플러스익스",
            "홈플익스",
        )
    ):
        return False
    if any(
        term in normalized_title
        for term in (
            "지배구조톺아보기",
            "톺아보기",
            "29년",
            "역사",
            "되짚",
            "과거",
            "당시",
            "휴업",
            "임금",
            "납품",
            "매대",
            "운영자금",
            "영업재개",
        )
    ):
        return False
    # Bundled remaining-business disposals can include property in the same
    # plan. A subtitle about those properties is not a property-only sale.
    if re.search(r"온라인(?:사업부(?:문)?|사업|부문)?(?:만|단독|별도).{0,4}매각", normalized_title):
        return False
    bundled_operating_scope = bool(
        "온라인" in normalized_title
        and ("점포" in normalized_title or re.search(r"\d+개점", normalized_title))
    )
    bundled_business = bool(
        (any(term in normalized_title for term in ("대형마트", "잔존사업"))
         or bundled_operating_scope)
        and any(term in normalized_title for term in ("m&a", "매각", "새주인찾"))
    )
    # An online-only division disposal is a different asset from the bundled
    # residual business, even when both articles say "sale process".
    if "온라인" in normalized_title and not bundled_business and "본사" not in normalized_title:
        return False
    if any(term in normalized_title for term in ("영등포점", "동대문점")):
        return False
    if not bundled_business and any(
        term in normalized_title
        for term in (
            "점포매각",
            "매장매각",
            "부동산매각",
            "토지매각",
            "영등포점",
            "동대문점",
        )
    ):
        return False

    if bundled_business:
        return True
    # Local coverage may name only the regional stores included in the
    # company sale. The leading clause must name the company-wide process;
    # a standalone store/property sale does not satisfy this grammar.
    if (
        re.match(r"홈플러스(?:매각착수|m&a본격화)", normalized_title)
        and re.search(r"영업(?:점)?\d+(?:개점|곳)", normalized_title)
        and any(term in normalized_title for term in ("포함", "모두매각대상"))
    ):
        return True
    # Sale qualifiers can precede the named company in the headline.
    if re.search(r"(?:매각재시동|매각재추진|재매각).{0,12}홈플러스", normalized_title):
        return True

    current_deadline = bool(
        re.search(
            r"(?:\d{1,2}월\d{1,2}일|\d{1,2}[./-]\d{1,2})(?:까지|마감).{0,12}매각",
            homeplus_context,
        )
        or re.search(
            r"매각.{0,12}(?:\d{1,2}월\d{1,2}일|\d{1,2}[./-]\d{1,2})(?:까지|마감)",
            homeplus_context,
        )
    )
    concrete_process = any(
        marker in homeplus_context
        for marker in (
            "매각총력전",
            "매각추진",
            "매각절차",
            "공개매각",
            "매각입찰",
            "매각주관사",
            "매각본입찰",
            "매각예비입찰",
            "매각우선협상",
            "매각우협",
            "원매자",
            "우선협상대상자",
            "스토킹호스",
            "재매각",
            "매각재시동",
            "매각다시",
            "경영권매각",
            "새주인찾기",
            "새주인찾는",
            "새주인찾는다",
            "통매각",
            "다시매물로",
        )
    )
    return (
        "매각" in homeplus_context and (current_deadline or concrete_process)
    ) or any(term in homeplus_context for term in ("새주인찾기", "새주인찾는", "새주인찾는다", "다시매물로"))


def _is_naver_jindo_solar_stake_issue(item: ClassifiedItem) -> bool:
    """Recognize the evidenced 216 MW Jindo project, not its developer's equity.

    The project name is absent from two syndicated headlines. Their explicit
    developer, capacity and solar asset identify the same project described by
    Naver's release. A bare developer, another capacity/location, or a PPA with
    no equity proposal cannot become this investment event.
    """

    title = _normalize(item.item.title.replace("㎿", "MW"))
    evidence = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    if "네이버" not in title or not any(
        term in evidence for term in ("지분투자", "지분인수", "지분취득", "일부지분")
    ):
        return False
    if not any(term in title for term in ("투자", "인수", "취득", "mou", "협력")):
        return False
    if any(term in title for term in ("지난해", "작년", "과거", "당시")):
        return False
    if "진도그린태양광" in title:
        return True
    return bool(
        re.search(r"거린에너지(?:와)?216mw(?:규모)?(?:진도)?태양광", title)
        or re.search(r"216mw(?:규모)?거린에너지태양광", title)
        or re.search(r"(?:진도216mw|216mw진도)태양광", title)
    )


def _has_explicit_kdb_life_buyer_target(item: ClassifiedItem | None) -> bool:
    """Return whether this article explicitly identifies the live KDB sale.

    Insurance roundups frequently mention KDB Life, Cardif Life and Lotte
    Insurance in one headline.  Only a structured buyer/target pair, or the
    unusually explicit ``한투가 KDB생명 찜`` headline grammar, is strong
    enough to keep the KDB sale identity when another insurance target is
    mentioned in the same article.
    """

    if item is None:
        return False
    roles = item.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        raw_buyers = roles.get("buyer") or []
        raw_targets = roles.get("target") or []
        if isinstance(raw_buyers, str):
            raw_buyers = [raw_buyers]
        if isinstance(raw_targets, str):
            raw_targets = [raw_targets]
        buyers = {_normalize(str(value)) for value in raw_buyers}
        targets = {_normalize(str(value)) for value in raw_targets}
        has_kdb_target = any("kdb생명" in value for value in targets)
        has_korea_investment_buyer = any(
            any(
                marker in value
                for marker in (
                    "한국투자금융지주",
                    "한국금융지주",
                    "한투금융",
                    "한투지주",
                )
            )
            for value in buyers
        )
        if has_kdb_target and has_korea_investment_buyer:
            return True

    title = _normalize(item.item.title)
    return bool(
        "kdb생명찜" in title
        and any(
            marker in title
            for marker in (
                "한국투자금융지주",
                "한국금융지주",
                "한투금융",
                "한투가",
            )
        )
    )


def _kdb_life_transaction_role_conflict(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_evidence = _normalize(
        " ".join([left.item.title, *(_structured_party_values(left))])
    )
    right_evidence = _normalize(
        " ".join([right.item.title, *(_structured_party_values(right))])
    )
    if "kdb생명" not in left_evidence or "kdb생명" not in right_evidence:
        return False
    return _is_kdb_life_sale_issue(
        left_evidence,
        item=left,
    ) != _is_kdb_life_sale_issue(
        right_evidence,
        item=right,
    )


def _headline_linked_snippet_parties(item: ClassifiedItem) -> tuple[str, str] | None:
    """Recover an omitted target from one direct statement by the title actor.

    A named buyer's current action is stronger than a generic headline target
    such as '베트남 민간은행'. Portfolio lists and historical deal recaps do
    not meet this narrow grammar and cannot introduce unrelated alias scope.
    """
    snippet = item.item.raw_snippet.strip()
    if not snippet or len(snippet) > 180 or re.search(
        r"과거|당시|지난|이전|앞서|20\d{2}년|[;；…]|\.{2,}", snippet,
    ):
        return None
    match = re.fullmatch(
        r"(?P<buyer>[가-힣A-Za-z0-9&.+-]{2,40}?)(?:이|가|은|는)\s+"
        r"(?:(?:[가-힣]{2,6})\s+)?"
        r"(?P<target>[가-힣A-Za-z0-9&.+-]{2,40}?)(?:에|의)?\s+"
        r"(?:증권사\s+)?(?:전략적\s+)?(?:지분(?:을|에)?\s*)?"
        r"(?:인수|취득|투자)(?:를|에|했|한|한다|했다|\s).{0,35}[.]?",
        snippet,
    )
    if not match:
        return None
    buyer = _canonical_company_name(match.group("buyer"))
    target = _canonical_company_name(match.group("target"))
    title = _normalize(item.item.title)
    if not buyer or not target or buyer == target or not _entity_occurs_in_title(buyer, title):
        return None
    named_title_parties = {
        entity for entity in _canonical_entities(item, title)
        if _entity_occurs_in_title(entity, title)
    }
    if named_title_parties.difference({buyer, target}):
        return None
    return buyer, target


@lru_cache(maxsize=8192)
def _headline_stake_alias(title: str) -> str:
    # Bind the seller's particular stake, not every acquisition of the
    # insurer or every investment by the same buyer.
    if ("카디프생명" in title and "신한은행" in title
        and re.search(r"한투|한국투자금융지주", title)
        and re.search(r"신한은행(?:도|의)?\s*(?:보유\s*)?지분(?:도|을)?\s*(?:매각|인수)|"
                      r"신한은행[,，]\s*(?:한투(?:지주|금융)?(?:에|와)\s+)?(?:BNP파리바)?카디프생명\s*지분.{0,22}(?:정리|매각)", title)
        and "KDB생명" not in title.upper()):
        return "신한은행카디프생명보유분한투"
    if (re.search(r"카카오뱅크|카뱅", title) and "몽골" in title
        and re.search(r"(?<![a-z])m\s*(?:bank\b|뱅크)", title, re.I)
        and re.search(r"지분.{0,12}(?:투자|확보|취득|인수)", title)
        and not re.search(r"매각|처분|철회|추가\s*투자", title)):
        return "카카오뱅크몽골m뱅크"
    return ""


def _known_aliases(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
    _validated_identity_only: bool = False,
) -> set[str]:
    aliases: set[str] = set()
    if item is not None and _normalize(failed_sale_headline_target(item.item.title)) == "kdb생명":
        return {"kdb생명"}
    if item is not None and (stake_alias := _headline_stake_alias(item.item.title)):
        return {stake_alias}
    samsung_display_title = item.item.title if item is not None else normalized
    if is_samsung_sdi_display_stake_sale_title(samsung_display_title):
        aliases.add("삼성sdi삼성디스플레이지분매각")
    kdb_identity_evidence = normalized
    if item is not None:
        kdb_identity_evidence = _normalize(
            " ".join(
                [
                    item.item.title,
                    *(_structured_party_values(item)),
                ]
            )
        )
    if _is_kdb_life_sale_issue(kdb_identity_evidence, item=item):
        aliases.add("kdb생명")
    homeplus_title = _normalize(item.item.title) if item is not None else normalized
    homeplus_buyer = bool(item and isinstance(item.item.metadata.get("transaction_party_roles"), dict)
                         and "홈플러스" in item.item.metadata["transaction_party_roles"].get("buyer", [])
                         and explicit_current_transaction_targets(item).difference({"홈플러스"}))
    if not homeplus_buyer and _is_homeplus_company_sale_process_issue(homeplus_title):
        aliases.add("홈플러스매각")
    if item is not None and _is_naver_jindo_solar_stake_issue(item):
        aliases.add("네이버진도그린태양광")
    anthropic_decart_evidence = (
        _normalize(item.item.title)
        if item is not None
        else normalized
    )
    if _is_anthropic_decart_issue(anthropic_decart_evidence):
        aliases.add("앤트로픽데카르트")
    if "파이브가이즈" in normalized or "fiveguys" in normalized:
        aliases.add("파이브가이즈")
    if "h&q" in normalized or "hnq" in normalized:
        aliases.add("h&q")
    if "ssg닷컴" in normalized or "ssgcom" in normalized or "쓱닷컴" in normalized:
        aliases.add("ssg닷컴")
    if _is_naver_dunamu_issue(normalized) and not (
        item is not None and supervision_topic(item.item.title, item.item.raw_snippet)
    ):
        # A sector-wide ownership-cap story that cites the merger stays its
        # own policy card (12/02 "가상자산거래소 지분 20% 제한 추진").
        aliases.add("네이버두나무")
    if (
        any(
            term in normalized
            for term in ("kb국민은행", "국민은행", "국민銀", "kb국민")
        )
        and any(
            term in normalized
            for term in (
                "테크콤뱅크",
                "techcombank",
            )
        )
        and any(term in normalized for term in ("지분인수", "지분취득", "인수추진", "인수검토"))
    ):
        aliases.add("kb국민은행테크콤뱅크")
    if _is_sk_innovation_skiet_merger_issue(normalized, item=item):
        aliases.add("sk이노베이션skiet합병")
    if _is_lg_household_avon_sale_issue(normalized):
        aliases.add("lg생활건강에이본매각")
    if all(
        term in normalized
        for term in ("카카오게임즈", "라인게임즈", "합병")
    ):
        aliases.add("카카오게임즈라인게임즈합병")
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
    if item is not None and _structured_business_unit_asset_subject(item):
        # A named operating-unit transfer is its own asset event, not the
        # broad Hyundai-group governance topic.
        aliases.discard("현대차그룹")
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
    if "태광산업" in normalized and "케이조선" in normalized and (
        item is None or "케이조선" in item.item.title
    ):
        aliases.add("태광산업케이조선")
    if ("fcp" in normalized or "플래쉬라이트" in normalized or "flashlight" in normalized) and "에스원" in normalized:
        aliases.add("fcp에스원")
    if "군산조선소" in normalized and any(
        term in normalized for term in ["제이오션", "hd현대중공업", "hd현대", "새주인", "본계약", "7800억", "매각", "인수"]
    ):
        aliases.add("군산조선소제이오션")
    if _is_lotte_nonlife_sale_issue(normalized):
        if "kdb생명" in aliases and _has_explicit_kdb_life_buyer_target(item):
            # The headline's current fact is the named KDB buyer/target
            # milestone; Cardif/Lotte are comparison consequences, not the
            # subject whose event history should receive that fact.
            aliases.discard("롯데손보매각")
        else:
            aliases.add("롯데손보매각")
            aliases.discard("kdb생명")
    if _is_golfzon_holdings_tender_issue(normalized):
        aliases.add("골프존홀딩스공개매수")
    if _is_wemade_neopulse_sale_issue(normalized):
        aliases.add("위메이드네오펄스매각")
    hanwha_acuon_evidence = normalized
    if item is not None:
        hanwha_acuon_evidence = _normalize(
            " ".join(
                [
                    item.item.title,
                    *(_structured_party_values(item)),
                ]
            )
        )
    if _is_hanwha_acuon_issue(hanwha_acuon_evidence):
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
    aug12_identity_evidence = normalized
    if item is not None:
        aug12_identity_evidence = _normalize(
            " ".join(
                [
                    item.item.title,
                    *(_structured_party_values(item)),
                ]
            )
        )
    if _is_lotte_rental_tpg_issue(aug12_identity_evidence, item=item):
        aliases.add("롯데렌탈tpg")
    if _is_hanwha_austal_usa_issue(aug12_identity_evidence):
        aliases.add("한화오스탈usa")
    if _is_norang_sale_issue(aug12_identity_evidence, item=item):
        aliases.add("노랑통닭매각")
    if _is_hline_coal_transfer_issue(aug12_identity_evidence, item=item):
        aliases.add("에이치라인sw석탄수송사업")
    if _is_iges_ktwin_tower_issue(normalized):
        aliases.add("이지스케이트윈타워")
    if _is_hanmi_lim_share_sale_issue(normalized):
        aliases.add("한미임종훈지분매각")
    if _is_hanmi_shin_governance_issue(normalized) and not (
        "한미임종훈지분매각" in aliases and "신동국" not in normalized
    ):
        aliases.add("한미신동국지분확대")
        aliases.discard("한미임종훈지분매각")
    if (
        item is not None
        and item.stage == "지배구조/승계"
        and _is_hanwha_succession_theme(normalized)
        and not re.search(r"공개\s*매수", item.item.title)
    ):
        aliases.add("한화그룹승계")
    taekwang_truston_evidence = normalized
    if item is not None:
        taekwang_truston_evidence = _normalize(
            " ".join(
                [
                    item.item.title,
                    *(_structured_party_values(item)),
                ]
            )
        )
    if _is_taekwang_truston_issue(taekwang_truston_evidence):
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
    # A publisher snippet can recap the unrelated KAI sale process while the
    # current headline reports another transaction.  Curated deal aliases are
    # stronger than ordinary party-pair IDs, so build the KAI alias only from
    # the current headline and explicit transaction roles, never from snippet
    # prose or collector-level company guesses.
    kai_identity_evidence = normalized
    if item is not None:
        roles = item.item.metadata.get("transaction_party_roles")
        role_values = (
            _structured_role_party_values(
                roles,
                ("buyer", "seller", "target", "acquirer", "issuer"),
            )
            if isinstance(roles, dict)
            else []
        )
        kai_identity_evidence = _normalize(
            " ".join([item.item.title, *role_values])
        )
    if _is_kai_sale_issue(kai_identity_evidence, item=item):
        aliases.add("kai인수전")
    if _is_kptu_tender_offer_issue(normalized):
        aliases.add("케이피티유공개매수")
    if _is_amore_anseong_plant_sale_issue(normalized):
        aliases.add("아모레안성공장매각")
    if _is_samsung_biologics_polypeptide_issue(normalized):
        aliases.add("삼성바이오폴리펩타이드")
    if _is_daegu_department_store_sale_issue(normalized):
        aliases.add("대구백화점매각")
    if _is_numz_ai_funding_issue(normalized):
        aliases.add("넘즈ai투자")
    if _is_everon_ipo_issue(normalized):
        aliases.add("에버온ipo")
    if "gs건설서초타워" in normalized or ("gs건설" in normalized and "서초타워" in normalized):
        aliases.add("gs건설서초타워")
    if "템퍼스" in normalized and "퍼스날리스" in normalized:
        aliases.add("템퍼스퍼스날리스")
    if "넷플릭스" in normalized and "인터포지티브" in normalized:
        aliases.add("넷플릭스인터포지티브")
    if "스페이스x" in normalized and "코그니션" in normalized:
        aliases.add("스페이스x코그니션")
    if "인텔렉추얼데이터" in normalized and "프론테오코리아" in normalized:
        aliases.add("인텔렉추얼데이터프론테오코리아")
    if "씨엠디기술단" in normalized and ("팍스톤" in normalized or "ibk캐피탈" in normalized):
        aliases.add("팍스톤씨엠디기술단")
    if "dl그룹" in normalized and "카리플렉스" in normalized:
        aliases.add("dl그룹카리플렉스")
    if "dl그룹" in normalized and "dl모터스" in normalized:
        aliases.add("dl그룹dl모터스")
    if (
        any(term in normalized for term in ("건자재사업부", "건자재사업"))
        and ("롯데케미칼" in normalized or "롯데건자재" in normalized)
        and any(term in normalized for term in ("매각", "인수", "입찰", "우선협상"))
    ):
        aliases.add("kcc롯데건자재")
    if "sk시그넷" in normalized and any(
        term in normalized for term in ("공개매수", "상장폐지", "자진상폐", "상폐")
    ):
        aliases.add("sksk시그넷")
    if (
        item is not None
        and "sk스토아" in _normalize(item.item.title)
        and is_current_sale_after_prior_acquisition_cancellation(
            item.item.title
        )
    ):
        # The named cancelled buyer belongs to the preceding lifecycle.  The
        # current article is about SK Stoa's renewed buyer search, so it must
        # not mutate the old Lapo Labs acquisition event back to failed.
        aliases.add("sk스토아매각")
    elif "sk스토아" in normalized and (
        "라포랩스" in normalized
        or (
            "방미통위" in normalized
            and "인수신청" in normalized
            and any(term in normalized for term in ("철회", "취하"))
        )
    ):
        aliases.add("라포랩스sk스토아")
    if _is_uber_delivery_hero_issue(normalized) and not (item and bidder_withdrawal_event_key(item)):
        aliases.add("우버딜리버리히어로")
    if "테일러메이드" in normalized and any(
        term in normalized for term in ("매각", "인수", "우선협상", "우협", "입찰")
    ):
        aliases.add("테일러메이드매각")
    if item is not None and _is_hankook_rental_review_issue(item):
        aliases.add("한국앤컴퍼니렌터카검토")
        # Background snippets frequently recap the abandoned TPG transaction.
        # That historical counterparty must not split the current
        # Hankook-group review into a second event identity.
        aliases.discard("롯데렌탈tpg")
    headline_normalized = (
        _normalize(item.item.title)
        if item is not None
        else normalized
    )
    if (
        "롯데카드" in headline_normalized
        and any(
            term in headline_normalized
            for term in ("m&a", "매각", "인수전", "새주인", "매물")
        )
    ):
        aliases.add("롯데카드매각")
    if (
        "공차" in headline_normalized
        and any(
            term in headline_normalized
            for term in ("베인캐피탈", "베인캐피털", "ta어소", "밀크티", "프랜차이즈")
        )
        and any(term in headline_normalized for term in ("인수", "매각", "새주인"))
    ):
        aliases.add("공차매각")
    if (
        "아폴로" in headline_normalized
        and "이지젯" in headline_normalized
        and any(term in headline_normalized for term in ("인수", "매각", "거래성사"))
    ):
        aliases.add("아폴로이지젯")
    if (
        "상상인증권" in headline_normalized
        and "수협" in headline_normalized
        and any(term in headline_normalized for term in ("인수", "매각협의"))
    ):
        aliases.add("수협상상인증권")
    sk_kioxia_alias = _sk_hynix_kioxia_observation_alias(
        headline_normalized
    )
    if sk_kioxia_alias:
        aliases.add(sk_kioxia_alias)
    if _is_sk_siltron_sale_issue(headline_normalized):
        aliases.add("sk실트론매각")
    if _is_cj_starch_sale_issue(headline_normalized):
        aliases.add("cj제일제당전분당매각")
    if _is_toss_payments_merger_issue(headline_normalized, item=item):
        aliases.add("토스토스페이먼츠합병")
    if _is_bnk_jb_merger_issue(headline_normalized):
        aliases.add("bnkjb합병")
    if _is_fifa_world_cup_subsidiary_sale_issue(headline_normalized):
        aliases.add("fifa월드컵자회사")
    if _is_mid_series_a_issue(headline_normalized):
        aliases.add("엠아이디시리즈a")
    commercial_act_alias = _material_law_reform_alias(
        headline_normalized,
        "상법",
    )
    if commercial_act_alias:
        aliases.add(commercial_act_alias)
    capital_markets_act_alias = _material_law_reform_alias(
        headline_normalized,
        "자본시장법",
    )
    if capital_markets_act_alias:
        aliases.add(capital_markets_act_alias)
    if _is_iges_doosan_tower_issue(headline_normalized):
        aliases.add("이지스두산타워")
        # Search snippets can recap the unrelated K-Twin Tower purchase.
        aliases.discard("이지스케이트윈타워")
    if _is_rftech_ecovolt_merger_issue(item, headline_normalized):
        aliases.add("알에프텍에코볼트합병")
    if (
        "롯데시티매각동상이몽" in headline_normalized
        and "호텔롯데" in headline_normalized
    ):
        aliases.add("롯데시티호텔매각")
    if aliases and item is not None and not _validated_identity_only:
        roles = item.item.metadata.get("transaction_party_roles")
        validated_roles: list[str] = []
        if isinstance(roles, dict):
            for raw in _structured_role_party_values(
                roles,
                (
                    "buyer",
                    "seller",
                    "target",
                    "acquirer",
                    "issuer",
                    "investor",
                    "investee",
                    "surviving_company",
                    "dissolving_company",
                ),
            ):
                if value := _canonical_structured_party_name(raw):
                    validated_roles.append(value)
        validated_parties: list[str] = []
        raw_parties = item.item.metadata.get("transaction_parties")
        if isinstance(raw_parties, str):
            raw_parties = [raw_parties]
        if isinstance(raw_parties, list):
            for raw in raw_parties:
                if value := _canonical_structured_party_name(raw):
                    validated_parties.append(value)
        linked_parties = _headline_linked_snippet_parties(item)
        if linked_parties:
            validated_parties.extend(linked_parties)
        # Structured roles/parties are stronger than search snippets.  When
        # either exists, a durable alias must also be present in the current
        # headline or that validated identity evidence. A named headline also
        # supplies a scope boundary: a portfolio recap's background target
        # must not relabel every article later joined to that recap. Generic
        # subjectless follow-ups retain their established snippet fallback.
        has_identity_evidence = bool(validated_roles or validated_parties)
        if not has_identity_evidence:
            normalized_title = _normalize(item.item.title)
            has_identity_evidence = any(
                _entity_occurs_in_title(entity, normalized_title)
                for entity in _canonical_entities(item, normalized_title)
            )
        if has_identity_evidence:
            transaction_type = str(
                item.item.metadata.get("transaction_type") or ""
            ).strip()
            strict_evidence = _normalize(
                " ".join(
                    [
                        item.item.title,
                        *validated_roles,
                        *validated_parties,
                        transaction_type,
                    ]
                )
            )
            aliases.intersection_update(
                _known_aliases(
                    strict_evidence,
                    item=item,
                    _validated_identity_only=True,
                )
            )
    return aliases


def _spac_merger_event_key(
    item: ClassifiedItem,
    normalized: str,
) -> str | None:
    normalized_title = _normalize(item.item.title)
    transaction_type = str(
        item.item.metadata.get("transaction_type") or ""
    ).strip().lower()
    if "합병" not in normalized_title and transaction_type != "merger":
        return None

    subject = _explicit_spac_merger_subject(item)
    if not subject:
        return None
    target = _explicit_spac_merger_target(item, subject)
    if target:
        return f"capital-market:{subject}|{target}:spac-merger"
    if item.item.origin == "dart":
        return f"capital-market:{subject}:spac-merger"
    if _is_specific_targetless_spac_merger_status(item):
        return f"capital-market:{subject}:spac-merger-status"
    return None


def _explicit_spac_merger_subject(item: ClassifiedItem) -> str:
    headline_candidates = {
        value
        for match in SPAC_COMPANY_IN_TITLE_RE.finditer(item.item.title)
        if (
            value := _canonical_company_name(match.group("subject"))
        )
        and ("스팩" in value or "spac" in value)
    }
    if len(headline_candidates) == 1:
        return next(iter(headline_candidates))
    if len(headline_candidates) > 1:
        return ""

    structured_candidates = {
        value
        for party in _structured_party_values(item)
        if (value := _canonical_structured_party_name(party))
        and ("스팩" in value or "spac" in value)
    }
    if len(structured_candidates) == 1:
        return next(iter(structured_candidates))
    return ""


def _explicit_spac_merger_target(
    item: ClassifiedItem,
    spac_subject: str,
) -> str:
    structured_targets = {
        value
        for value in _structured_transaction_targets(item)
        if value != spac_subject
        and "스팩" not in value
        and "spac" not in value
    }
    if len(structured_targets) == 1:
        return next(iter(structured_targets))
    if len(structured_targets) > 1:
        return ""

    headline_candidates = {
        value
        for value in explicit_transaction_company_keys(item)
        if value != spac_subject
        and value not in {"spac", "스팩"}
        and "스팩" not in value
        and "spac" not in value
    }
    if len(headline_candidates) == 1:
        return next(iter(headline_candidates))
    return ""


def _is_specific_targetless_spac_merger_status(
    item: ClassifiedItem,
) -> bool:
    normalized_title = _normalize(item.item.title)
    return any(
        term in normalized_title
        for term in (
            "합병예비심사청구",
            "합병상장예심",
            "합병상장예비심사",
            "합병결정",
            "거래정지",
            "심사재개",
        )
    )


def _canonical_deal_key(item: ClassifiedItem, normalized: str, action: str) -> str | None:
    control_sale_pair = headline_control_sale_parties(item.item.title)
    if control_sale_pair:
        parties = {_canonical_company_name(value) for value in control_sale_pair}
        if len(parties) == 2 and "" not in parties:
            return "deal:" + "|".join(sorted(parties)) + "|acquisition"
    if action not in CANONICAL_DEAL_ACTIONS:
        return None
    recovered_target = evidence_transaction_target(item.item.title, item.item.raw_snippet)
    if recovered_target and action in {"acquisition", "control-transfer", "sale-process"}:
        return "event:ownership-transfer:" + _canonical_company_name(recovered_target)

    if headline_acquisition_financing_target(item.item.title):
        # Financing reports mention former bidders and lenders alongside the
        # current buyer. Those names cannot replace the named acquired target.
        target = _canonical_company_name(headline_acquisition_financing_target(item.item.title))
        return "event:ownership-transfer:" + target

    roles = item.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict) and action in {"acquisition", "control-transfer", "sale-process"}:
        targets = _structured_transaction_targets(item)
        buyers = {
            value for raw in _structured_role_party_values(roles, ("buyer", "acquirer"))
            if (value := _canonical_structured_party_name(raw))
        }
        group_buyer = any(re.search(r"\s외\s*\d+\s*인$", str(raw).strip())
                          for raw in _structured_role_party_values(roles, ("buyer", "acquirer")))
        if item.item.origin == "dart" and group_buyer and len(targets) == 1:
            # "멀리건투자조합 외 6인" became "외 1인" in a correction. A buyer
            # group's head count is no identity; the filing seller is.
            sellers = {
                value for raw in _structured_role_party_values(roles, ("seller",))
                if (value := _canonical_structured_party_name(raw))
            }
            issuer = _canonical_company_name(item.item.title.partition(" - ")[0])
            if sellers == {issuer} and targets.isdisjoint(sellers):
                return "deal:" + "|".join(sorted(targets | sellers)) + "|acquisition"
        if len(targets) == 1 and len(buyers) == 1 and targets.isdisjoint(buyers):
            return "deal:" + "|".join(sorted(targets | buyers)) + "|acquisition"

    if action in {"acquisition", "control-transfer"}:
        business_parties = _explicit_headline_business_transfer_parties(item)
        if len(business_parties) == 2:
            return "deal:" + "|".join(sorted(business_parties)) + "|acquisition"

    if action == "strategic-stake":
        # Verified roles outrank loose headline extraction: ``소수지분`` is
        # not a target company in ``SGC그린파워 소수지분 인수``.
        headline_parties = (
            _structured_headline_stake_parties(item)
            or _explicit_headline_stake_parties(item)
            or _validated_transaction_party_pair(item)
        )
        if len(headline_parties) == 2:
            return "deal:" + "|".join(sorted(headline_parties)) + "|strategic-stake"

    entities = _canonical_entities(item, normalized)
    if len(entities) < 2:
        return None

    return "deal:" + "|".join(sorted(entities[:2])) + "|" + _canonical_event_action(action, normalized)


def _explicit_headline_business_transfer_parties(item: ClassifiedItem) -> set[str]:
    """Return the buyer and named business unit without treating the unit as a company."""

    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", item.item.title)
    buyer_match = re.match(
        r"(?P<buyer>[가-힣A-Za-z0-9&.㈜-]{2,30})\s*[,，]",
        title,
        flags=re.IGNORECASE,
    )
    asset_match = re.search(
        r"(?P<asset>[가-힣A-Za-z0-9&.+-]{1,30}\s*(?:사업부문|사업부|사업|영업부문))"
        r"\s*(?:을|를)?\s*(?:(?:연내|올해|내년|향후)\s*)?"
        r"(?:인수|양수|취득|이관)",
        title,
        flags=re.IGNORECASE,
    )
    if not buyer_match or not asset_match:
        return set()

    buyer = _canonical_company_name(buyer_match.group("buyer"))
    asset = _normalize(asset_match.group("asset"))
    if not buyer or not asset:
        return set()
    return {buyer, asset}


def _is_business_transfer_filing(item: ClassifiedItem) -> bool:
    if item.item.origin != "dart":
        return False
    normalized = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    return any(
        term in normalized
        for term in (
            "영업양수",
            "영업양도",
            "사업양수",
            "사업양도",
        )
    )


def _is_merger_filing(item: ClassifiedItem) -> bool:
    if item.item.origin != "dart":
        return False
    transaction_type = str(
        item.item.metadata.get("transaction_type") or ""
    ).strip().lower()
    normalized = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    return transaction_type == "merger" or any(
        term in normalized
        for term in (
            "회사합병결정",
            "합병결정",
            "합병등종료보고서합병",
        )
    )


def _explicit_headline_stake_parties(item: ClassifiedItem) -> set[str]:
    """Return the buyer and target explicitly named in a stake headline."""

    match = re.search(
        r"^\s*(?:\[[^\]]+\]\s*)*"
        r"(?P<buyer>[가-힣A-Za-z0-9&.㈜-]{2,30})\s*[,，]\s*"
        r"(?P<target>[가-힣A-Za-z0-9&.㈜-]{2,30})\s+"
        r"(?:보유\s*)?(?:소수\s*)?(?:지분(?:율)?|주식|의결권)\s*"
        r"(?:\d{1,3}(?:\.\d+)?\s*%\s*)?"
        r"(?:취득|인수|매입|확보|늘렸|늘려|확대|매수|투자)",
        item.item.title,
        flags=re.IGNORECASE,
    )
    if not match:
        return set()
    return {
        party
        for raw in (match.group("buyer"), match.group("target"))
        if (party := _canonical_company_name(raw))
    }


def _structured_headline_stake_parties(item: ClassifiedItem) -> set[str]:
    """Return one role-verified buyer and target explicit in the headline."""

    roles = item.item.metadata.get("transaction_party_roles")
    if not isinstance(roles, dict):
        return set()
    buyers = {
        party
        for raw in _structured_role_party_values(
            roles,
            ("buyer", "acquirer", "investor"),
        )
        if (party := _canonical_structured_party_name(raw))
    }
    targets = {
        party
        for raw in _structured_role_party_values(
            roles,
            ("target", "issuer", "investee"),
        )
        if (party := _canonical_structured_party_name(raw))
    }
    if len(buyers) != 1 or len(targets) != 1:
        return set()
    buyer = next(iter(buyers))
    target = next(iter(targets))
    if buyer == target:
        return set()
    normalized_title = _normalize(item.item.title)
    if not all(
        _entity_occurs_in_title(party, normalized_title)
        for party in (buyer, target)
    ):
        return set()
    return {buyer, target}


def _validated_transaction_party_pair(item: ClassifiedItem) -> set[str]:
    """Use a two-party structured fallback when detailed roles are absent."""

    raw_parties = item.item.metadata.get("transaction_parties")
    if isinstance(raw_parties, str):
        raw_parties = [raw_parties]
    if not isinstance(raw_parties, list):
        return set()
    parties = {
        party
        for raw in raw_parties
        if (party := _canonical_structured_party_name(str(raw)))
    }
    if len(parties) != 2:
        return set()
    normalized_title = _normalize(item.item.title)
    if not all(
        _entity_occurs_in_title(party, normalized_title)
        for party in parties
    ):
        return set()
    return parties


def _capital_market_event_key(item: ClassifiedItem, normalized: str, action: str) -> str | None:
    has_specific_ipo_context = any(
        term in normalized
        for term in (
            "ipo",
            "기업공개",
            "상장예비심사",
            "상장예심",
            "코스닥상장",
            "코스피상장",
            "공모",
        )
    )
    # Once the headline establishes a concrete transaction action (for
    # example, a merger), incidental "상장/IPO" wording in a snippet must not
    # turn the same deal into a second capital-market event.
    if action != "capital-market" or _is_ipo_roundup(item):
        return None
    if not has_specific_ipo_context:
        return None
    subject = _capital_market_primary_subject(item)
    if not subject:
        return None
    return f"capital-market:{subject}:ipo"


def _capital_market_primary_subject(item: ClassifiedItem) -> str:
    title = item.item.title
    patterns = (
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]\s*"
        r"(?:정정\s*)?증권신고서\s*(?:제출|접수)",
        r"^\s*\[(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})\s+IPO\]",
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]\s*"
        r"(?:(?:코스닥|코스피)\s*)?상장\s*(?:예비심사|예심|신청|청구|승인|통과)",
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})\s+"
        r"(?:코스닥|코스피)\s+상장\s*(?:예비심사|예심|신청|청구|승인|통과)",
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]\s*"
        r"(?:IPO|기업공개)\s*(?:본격화|시동|추진|준비|재시동)",
        r"[\"'‘’“”](?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})[\"'‘’“”]"
        r".{0,100}?(?:IPO|기업공개)\s*(?:본격화|시동|추진|준비|재시동)",
    )
    for pattern in patterns:
        match = re.search(pattern, title, flags=re.IGNORECASE)
        if not match:
            continue
        value = _canonical_company_name(match.group("subject"))
        if value and clean_company_candidate(value) and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
            return value

    # A title-leading issuer is acceptable only for a concrete IPO milestone;
    # broad market commentary such as "IPO 반토막" continues to fail open.
    if re.search(
        r"(?:상장\s*(?:예비심사|예심)(?:\s*(?:신청|청구|승인|통과))?|"
        r"상장\s*(?:신청|승인|완료)|기업공개\s*(?:추진|준비)|IPO\s*(?:추진|준비))",
        title,
        flags=re.IGNORECASE,
    ):
        stripped = re.sub(r"^\s*\[[^\]]+\]\s*", "", title)
        leading = re.match(
            r"^[\"'‘’“”]*(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})[\"'‘’“”]*\s*[,，]",
            stripped,
            flags=re.IGNORECASE,
        )
        if leading:
            value = _canonical_company_name(leading.group("subject"))
            if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
                return value
    return ""


def _funding_event_key(item: ClassifiedItem, normalized: str, action: str) -> str | None:
    # "전략적 투자 유치" describes the investee raising a round, not a
    # separate strategic-stake transaction.  Treat explicit raise wording as
    # funding identity even when the section classifier chose strategic
    # investment, so the same round cannot appear in two Telegram sections.
    if item.event_type == "minority_equity":
        return None

    raise_terms = ["투자유치", "투자를유치", "투자받"]
    is_explicit_raise = any(term in normalized for term in raise_terms)
    headline_has_raise = any(
        term in _normalize(item.item.title)
        for term in raise_terms
    )
    if not headline_has_raise and historic_preipo_in_current_tender(item.item.title, item.item.raw_snippet):
        return None
    if action in CANONICAL_DEAL_ACTIONS and not headline_has_raise:
        return None
    if item.stage != "VC/스타트업 투자" and action != "startup-funding" and not is_explicit_raise:
        return None
    primary_subject = _contextual_funding_company(item, _funding_primary_subject(item))
    investor_led_funding = bool(
        primary_subject
        and re.search(
            r"^[^,，]{2,40}\s*[,，].{0,50}"
            r"(?:프리\s*ipo|pre-?\s*ipo|시리즈\s*[a-e]|series\s*[a-e])?"
            r"\s*투자(?:한다|결정|참여|추진|단행)",
            item.item.title,
            flags=re.IGNORECASE,
        )
    )
    if action == "capital-market" and not is_explicit_raise and not investor_led_funding:
        return None

    owned = owned_funding_parties(item.item.title)
    if owned and primary_subject and _canonical_company_name(owned[0]) in {
            primary_subject, strip_trailing_particle(primary_subject)}:
        # 12/09 "업스테이지가 품은 다음, 600억 투자유치": the owner is not the
        # company raising; when the owned brand cannot be named, use the article.
        return None
    if primary_subject and not _funding_investor_context(primary_subject, item.item.title):
        return "funding:" + primary_subject

    # Merely being the only recognized company in a snippet does not bind a
    # recipient role. Large investors are often known before young investees.
    return None


def _headline_company_mentions(item: ClassifiedItem) -> list[tuple[str, int, int]]:
    names = {name: _canonical_company_name(name) for name in _cached_extract_companies(item.item)}
    for identity in _entity_registry().identities():
        names.update((alias, identity.canonical_name) for alias in identity.aliases)
    return list(_headline_company_mentions_cached(item.item.title, tuple(sorted((name, canonical) for name, canonical in names.items() if canonical))))


@lru_cache(maxsize=1024)
def _headline_company_mentions_cached(title: str, names: tuple[tuple[str, str], ...]) -> tuple[tuple[str, int, int], ...]:
    found: list[tuple[str, int, int]] = []
    compact_title = compact_entity_text(title)
    for name, canonical in names:
        compact_name = compact_entity_text(name)
        if not compact_name or compact_name not in compact_title:
            continue
        pattern = r"\s*".join(re.escape(char) for char in compact_name)
        for match in re.finditer(
            rf"(?<![가-힣A-Za-z0-9]){pattern}"
            r"(?=$|[^가-힣A-Za-z0-9]|(?:에게|에서|으로|로부터|은|는|이|가|의|와|과|에)(?![가-힣A-Za-z0-9]))",
            title,
            flags=re.IGNORECASE,
        ):
            found.append((canonical, match.start(), match.end()))
    return tuple(sorted({
        entry for entry in found
        if not any(other[1] <= entry[1] and other[2] >= entry[2] and other[2] - other[1] > entry[2] - entry[1] for other in found)
    }, key=lambda entry: (entry[1], -entry[2], entry[0])))


def _explicit_funding_recipient(item: ClassifiedItem) -> str:
    title = item.item.title
    explicit = explicit_funding_recipient(title, item.item.raw_snippet)
    if explicit:
        name = _canonical_company_name(explicit)
        if not name and owned_funding_parties(title):
            name = _normalize(explicit)
        return _contextual_funding_company(item, name)
    equity_pair = headline_equity_parties(title)
    if equity_pair:
        return _canonical_company_name(equity_pair[1])
    mentions = _headline_company_mentions(item)
    dative: set[str] = set()
    for company, _start, end in mentions:
        after = title[end:]
        if re.match(r"[\"'‘’“”]*\s*(?:에게|에)\s+.{0,45}?(?:투자|출자)", after):
            dative.add(company)
    if not dative:
        for match in re.finditer(
            r"(?<![가-힣A-Za-z0-9])(?P<recipient>[가-힣A-Za-z0-9&.]{2,40}?)[\"'‘’“”]*(?:에게|에)\s+(?:\d[\d,.]*\s*(?:조|억|만)?\s*원?\s*)?(?:지분\s*)?투자",
            title,
        ):
            value = _canonical_company_name(match.group("recipient"))
            if value and _is_meaningful_company(value):
                dative.add(value)
    if len(dative) == 1:
        return next(iter(dative))
    if dative:
        return ""
    # An investor leading a raise remains a participant, not its recipient.
    recipients = {
        company for company, _start, end in mentions
        if re.match(r"[\"'‘’“”]*\s*[,，]\s*[^,，]{0,85}(?:투자\s*유치|시리즈\s*[a-e]\s*유치)", title[end:], flags=re.IGNORECASE)
        and not re.search(r"(?:유치|투자)\s*주도", title[end:])
        and not _funding_investor_context(company, title)
    }
    if len(recipients) == 1:
        return next(iter(recipients))
    if not re.search(r"[,，]", title) and re.search(r"(?:투자\s*유치|시리즈\s*[a-e]\s*유치)", title, flags=re.IGNORECASE):
        candidates = {company for company, _start, _end in mentions if not _funding_investor_context(company, title)}
        if len(candidates) == 1:
            return next(iter(candidates))
    return ""


_FUNDING_ROUND_RE = re.compile(
    r"(?<![A-Za-z])(?:(?P<pre>프리|pre)[\s-]*(?:(?:시리즈|series)[\s-]*)?|"
    r"(?:시리즈|series)[\s-]*)(?P<series>[a-f])(?![a-z])"
    r"(?:[\s-]*(?P<series_bridge>브릿지|브리지|bridge)(?=\s*(?:\d|투자|라운드|펀딩|유치|조달|funding|round|financing|$)))?|"
    r"(?P<bridge>(?<![가-힣A-Za-z0-9])(?:브릿지|브리지|bridge)(?=\s*"
    r"(?:\d[\d,.억만천백조 ]*(?:원|달러|유로)?\s*)?"
    r"(?:투자|라운드|펀딩|유치|조달|funding|round|financing)))|"
    r"(?P<seed>(?<![가-힣A-Za-z0-9])시드(?=투자|라운드|펀딩|유치|조달|[^가-힣A-Za-z0-9]|$)|"
    r"프리\s*-?\s*시드|(?<![A-Za-z0-9])(?:pre[\s-]*)?seed(?![A-Za-z0-9]))|"
    r"(?P<preipo>(?:프리|pre)[\s-]*ipo(?![a-z]))",
    flags=re.IGNORECASE,
)
FUNDING_NEWS_WINDOW = timedelta(days=3)


def funding_headline_rounds(item: ClassifiedItem) -> set[str]:
    text = item.item.title
    if not _FUNDING_ROUND_RE.search(text):
        subject = issue_key(item).removeprefix("funding:") if item.event_type != "minority_equity" else _explicit_funding_recipient(item)
        if subject:
            for sentence in re.split(r"(?<=[다요])\.|[!?]\s*", str(item.item.metadata.get("event_evidence_snippet") or item.item.raw_snippet)):
                if (
                    _entity_occurs_in_title(subject, _normalize(sentence))
                    and re.search(r"(?:유치|조달|투자에\s*참여)", sentence)
                    and not re.search(r"지난해|작년|과거|당시|이전|직전|앞서|예정|추진", sentence)
                ):
                    text += " " + sentence
    return funding_rounds_in_text(text)


def funding_rounds_in_text(text: str) -> set[str]:
    """Use the same round names for grouping, visible evidence and delivery history."""
    rounds: set[str] = set()
    for match in _FUNDING_ROUND_RE.finditer(text):
        if match.group("series"):
            base = ("pre-" if match.group("pre") else "series-") + match.group("series").lower()
            rounds.add(base + "-bridge" if match.group("series_bridge") else base)
        elif match.group("bridge"):
            rounds.add("bridge")
        elif match.group("seed"):
            rounds.add("seed")
        else:
            rounds.add("pre-ipo")
    return rounds


def funding_headline_tranches(item: ClassifiedItem) -> set[str]:
    """Explicit current financing installment, never an unrelated ordinal."""
    title = item.item.title
    if re.search(r'지난해|작년|과거|이전\s*라운드', title):
        return set()
    round_label = r'(?:(?:프리|pre)[\s-]*(?:(?:시리즈|series)\s*)?[a-f]|시리즈\s*[a-f]|series\s*[a-f])'
    matches = re.finditer(
        round_label + r'\s*(?:라운드\s*)?(\d{1,2})\s*차|'
        r'(\d{1,2})\s*차\s*' + round_label,
        title, flags=re.IGNORECASE,
    )
    return {str(int(match[1] or match[2])) for match in matches}


def funding_items_compatible(items: Sequence[ClassifiedItem], *, allow_undated: bool = False) -> bool:
    """Keep distinct recipients, rounds and distant raises out of one component."""
    if len({issue_key(item) for item in items}) != 1:
        return False
    dates = [item.item.published_at for item in items]
    if any(value is None for value in dates) and not (allow_undated and all(value is None for value in dates)):
        return False
    if all(value is not None for value in dates) and max(dates) - min(dates) > FUNDING_NEWS_WINDOW:
        return False
    rounds = set().union(*(funding_headline_rounds(item) for item in items))
    if len(rounds) > 1:
        return False
    if len(set().union(*(funding_headline_tranches(item) for item in items))) > 1:
        return False
    # An explicitly separate/extended financing must not be absorbed into an
    # earlier base round through a generic recipient-only news headline.
    extensions = {bool(re.search(r"(?:브릿지|브리지|별도|후속|추가)\s*(?:라운드|투자|조달)|(?:라운드|시리즈\s*[a-f])\s*(?:연장|확장)", item.item.title, flags=re.IGNORECASE)) for item in items}
    if len(extensions) > 1:
        return False
    # Conflicting amounts without a named round must reach the quality gate
    # together; splitting them creates separately publishable amount-based IDs.
    return True


def _funding_equity_news_link(funding: ClassifiedItem, equity: ClassifiedItem) -> bool:
    if equity.event_type != "minority_equity" or equity.item.origin == "dart":
        return False
    if equity.control_effect not in {"unknown", "non_control"}:
        return False
    if not issue_key(funding).startswith("funding:"):
        return False
    if not funding.item.published_at or not equity.item.published_at:
        return False
    if abs(funding.item.published_at - equity.item.published_at) > FUNDING_NEWS_WINDOW:
        return False
    if re.search(r"구주|기존\s*주주|공개매수|경영권|지분\s*매각|(?:별도|추가|후속)\s*(?:지분|투자)", equity.item.title):
        return False
    subject = issue_key(funding).removeprefix("funding:")
    equity_mentions = _headline_company_mentions(equity)
    if not any(company == subject for company, _start, _end in equity_mentions):
        return False
    equity_target = _explicit_funding_recipient(equity)
    if equity_target and equity_target != subject:
        return False
    if not equity_target and not any(
        company == subject
        and re.match(r"[\"'‘’“”]*\s*(?:와|과).{0,65}지분\s*투자", equity.item.title[end:])
        for company, _start, end in equity_mentions
    ):
        return False
    # Require the same named investor in current headlines, not an unbound
    # snippet mentioning the recipient's earlier investments or customers.
    investors = {company for company, _start, _end in _headline_company_mentions(funding) if company != subject}
    return bool(investors & {company for company, _start, _end in equity_mentions if company != subject})


def is_linked_funding_cluster(items: Sequence[ClassifiedItem]) -> bool:
    funding = [item for item in items if issue_key(item).startswith("funding:")]
    if not funding or not funding_items_compatible(funding):
        return False
    return all(
        item in funding or any(_funding_equity_news_link(anchor, item) for anchor in funding)
        for item in items
    )


def funding_amount_review(cluster_or_items: IssueCluster | Sequence[ClassifiedItem]) -> dict[str, object]:
    """Describe scoped amount uncertainty without choosing a winning claim.

    History/rendering must both honor ``suppress_amount`` before the gate can
    publish a neutral funding card. Raw evidence and contributor claims remain
    available here. Only same-currency, written-precision rounding can equate
    two current values; explicit revisions remain separate claims.
    """
    items = cluster_or_items.items if isinstance(cluster_or_items, IssueCluster) else list(cluster_or_items)
    if not any(
        item.event_type == "startup_funding"
        or item.stage == "VC/스타트업 투자"
        or any(term in _normalize(item.item.title + " " + item.item.raw_snippet) for term in ("투자유치", "투자를유치", "투자받", "시리즈", "프리ipo", "preipo"))
        for item in items
    ):
        return {}
    funding = [item for item in items if issue_key(item).startswith("funding:")]
    if not funding:
        return {}
    subjects = {issue_key(item).removeprefix("funding:") for item in funding}
    rounds = set().union(*(funding_headline_rounds(item) for item in funding))
    claims: list[dict[str, str]] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for classified in items:
        item = classified.item
        for source, text in (
            ("title", item.title),
            ("snippet", item.raw_snippet),
        ):
            for sentence in re.split(r"(?<=[다요])\.|[!?]\s*", text):
                if re.search(r"지난해|작년|과거|당시|이전|직전|앞서|누적", sentence):
                    continue
                if source == "snippet" and not any(_entity_occurs_in_title(subject, _normalize(sentence)) for subject in subjects):
                    # A second sentence can state the named investor's own
                    # contribution, but cannot supply another total round.
                    if not re.search(r"투자\s*참여금|출자액|개별\s*투자금|투자분", sentence):
                        continue
                amounts = [(amount.start, amount.end, amount.raw, "krw", format((amount.eok * Decimal(100000000)).normalize(), "f")) for amount in iter_korean_won_amounts(sentence)]
                for amount in iter_foreign_currency_amounts(sentence):
                    amounts.append((amount.start, amount.end, amount.raw, amount.currency, format(amount.value.normalize(), "f")))
                for start, end, raw, currency, value in amounts:
                    before = sentence[max(0, start - 32):start]
                    after = sentence[end:end + 24]
                    if re.search(r"기업\s*가치|밸류에이션|몸값|매출|영업이익|기술\s*(?:이전|수출)|라이[선센]스|계약금|마일스톤|선급금",
                                 before[-15:] + after[:10]):
                        continue
                    if re.search(r"당초\s*$|당초\s*목표\s*(?:였던|이던|인)?\s*$", before[-12:]):
                        # "당초 150억원이던 목표를 200억원으로": a superseded target.
                        continue
                    scoped_role = grant_funding_amount_role(sentence, start, end)
                    year = re.search(r"(?<!\d)(20\d\d)년(?:에|에는)?\s*$", before)
                    dated_round = re.match(r"\s*(?:규모의?\s*)?시리즈\s*([A-F])(?![a-z])", after, re.I) if year else None
                    if (dated_round and item.published_at and int(year[1]) < item.published_at.year
                            and len(rounds) == 1 and "series-" + dated_round[1].lower() not in rounds):
                        role = "earlier_round"
                    elif scoped_role:
                        role = scoped_role
                    elif re.search(r"투자\s*참여금|출자액|개별\s*투자금|투자분", before + after) or (
                        source == "title" and classified.event_type == "minority_equity"
                        and headline_equity_parties(item.title)
                        and _explicit_funding_recipient(classified) in subjects
                    ):
                        role = "investor_contribution"
                    elif _funding_amount_is_target(before, sentence[end:end + 55]) or re.match(
                        r"\s*(?:원)?\s*규모(?:의)?\s*[^…⋯.,]{0,20}?(?:투자\s*유치|라운드|펀딩)\s*(?:가|이|를|을|는|은)?\s*"
                        r"(?:순항|진행\s*중|모집\s*중)", sentence[end:end + 60]):
                        # "200억원 규모 프리IPO 투자 유치 순항… 155억원 확보": the
                        # size of a round still open, beside what is raised so far.
                        role = "round_target"
                    elif re.search(r"투자\s*유치|투자를?\s*유치|조달|시리즈\s*[a-f].{0,10}유치|시리즈\s*[a-f]\s*투자\s*라운드에서.{0,30}확보", sentence, flags=re.IGNORECASE):
                        role = "round_total"
                    else:
                        role = "unresolved"
                    claim = {"url": item.url, "source": source, "role": role, "currency": currency, "value": value, "raw": raw, "evidence": sentence.strip()}
                    if role in {"round_total", "unresolved"} and re.match(
                        r"\s*(?:규모의?\s*)?(?:시리즈\s*[A-F]\s*)?투자금\s*납입을?\s*완료(?:했|하였|됐|되었)", sentence[end:], re.I,
                    ):
                        claim.update(role="round_total", payment="completed")
                    key = (item.url, source, claim["role"], currency, value, claim.get("payment", ""))
                    if key in seen:
                        continue
                    seen.add(key)
                    claims.append(claim)
    # A completed payment corroborates a headline total for this round, even
    # when another outlet describes the same sum as a target. Never promote
    # a target alone to proceeds or erase a differently sized target.
    paid_totals = {(c["currency"], c["value"]) for c in claims if c.get("payment") == "completed"}
    confirmed_totals = {(c["currency"], c["value"]) for c in claims if c["role"] == "round_total"}
    current_claims = [
        c for c in claims if c["role"] not in {"earlier_round", "government_grant", "credit_guarantee", "funding_and_grant_total"}
    ]
    if len(subjects) == 1 and len(rounds) == 1 and len(confirmed_totals) == 1 and paid_totals == confirmed_totals:
        for claim in current_claims:
            if claim["role"] == "round_target" and (claim["currency"], claim["value"]) in paid_totals:
                claim["role"] = "reported_target_at_paid_total"
        current_claims = [c for c in current_claims if c["role"] != "reported_target_at_paid_total"]
    values_by_role: dict[tuple[str, str], set[str]] = {}
    for claim in current_claims:
        values_by_role.setdefault((claim["role"], claim["currency"]), set()).add(claim["value"])
    explicit_revision = any(
        re.search(r"(?:투자유치액|투자금액|조달액).{0,20}(?:변경|상향|하향|증액|감액|조정|정정)",
                  re.sub(r"\s+", "", claim["evidence"]))
        for claim in claims
    )
    conflicts = sorted(
        f"{role}:{currency}" for (role, currency), values in values_by_role.items()
        if len(values) > 1 and not (
            currency == "krw" and not explicit_revision
            and korean_won_amounts_compatible([
                amount.eok for claim in claims
                if claim["role"] == role and claim["currency"] == currency
                for amount in iter_korean_won_amounts(claim["raw"])
            ])
        )
    )
    # An unclassified paraphrase of the corroborated total does not contradict
    # that total. Differing unresolved values and explicitly different roles
    # (individual contribution/target) still require amount review.
    stated_targets = {(c["currency"], c["value"]) for c in current_claims if c["role"] == "round_target"}
    roles = {
        claim["role"] for claim in current_claims
        if not (claim["role"] == "unresolved"
                and (claim["currency"], claim["value"]) in confirmed_totals | stated_targets)
    }
    multiple_roles = len(roles) > 1
    targets = values_by_role.get(("round_target", "krw"), set())
    totals = values_by_role.get(("round_total", "krw"), set())
    same_sentence = any(
        # "100억 유치 후 500억원 추가 투자유치 목표" is a second tranche.
        target_claim["evidence"] == total_claim["evidence"] and not re.search(r"추가|후속|다음\s*라운드", target_claim["evidence"])
        for target_claim in current_claims if target_claim["role"] == "round_target"
        for total_claim in current_claims if total_claim["role"] == "round_total"
    )
    if (roles == {"round_target", "round_total"} and len(targets) == 1 and len(totals) == 1 and same_sentence
            and Decimal(next(iter(totals))) < Decimal(next(iter(targets)))
            and not [c for c in conflicts if not c.startswith("unresolved:")]
            and all(c["role"] != "unresolved" or (c["currency"], c["value"]) in confirmed_totals | stated_targets
                    for c in current_claims)):
        # Raised so far within the stated round size is one consistent story.
        multiple_roles = False
        conflicts = []
    scoped = len(subjects) == 1 and len(rounds) == 1 and is_linked_funding_cluster(items)
    suppress = scoped and bool(conflicts or multiple_roles)
    return {
        "recipient": next(iter(subjects)) if len(subjects) == 1 else "",
        "round": next(iter(rounds)) if len(rounds) == 1 else "",
        "claims": claims,
        "value_unit": "currency_base_unit",
        "conflicting_roles": conflicts,
        "suppress_amount": suppress,
        "safe_to_publish_without_amount": suppress,
        "review_scope": "amount" if suppress else "event" if conflicts else "",
    }


def _funding_amount_is_target(before: str, after: str) -> bool:
    """A planned raise is a target, never money already received.

    Bind the qualifier to this amount's following clause. A prior completed
    round or a later business expansion must not change the amount's role.
    """
    # Middle-dot runs ("···") separate headline clauses like an ellipsis.
    clause = re.split(r"[,;…]|\.{2,}|[·ㆍ]{2,}|[.!?]\s|\d[\d,.]*\s*(?:조|억|만)\s*원?", after, maxsplit=1)[0]
    funding = r"(?:시리즈\s*[a-f]|프리\s*(?:ipo|[a-f])|시드|투자\s*유치|조달|펀딩)"
    planned = r"(?:추진|목표|계획|예정|나섰|나선|나서|착수|준비|모색|속도\s*(?:낸|내))"
    # A listing plan after the raise ("…코스닥 상장 추진") qualifies the IPO,
    # not the amount already raised.
    clause = re.split(r"(?:코스닥|코스피|유가증권시장|증시|기업공개|ipo)?\s*상장\s*" + planned, clause,
                      maxsplit=1, flags=re.IGNORECASE)[0]
    # 12/03 "37억원 규모의 Pre-A 투자 유치를 완료하고 사업 확대에 나선다".
    if re.search(r"(?:유치|조달)(?:했다|했으며|했고|해\s|에\s*성공)|(?:유치|조달)(?:를|을)?\s*(?:완료|성공|마무리|후|뒤)", clause):
        return False
    if re.search(funding + r".{0,18}" + planned + r"(?:액|금액|규모|는|은|을|를|로|최대|최소|\s|[:：])*$", before, re.IGNORECASE):
        return True
    if re.search(funding + r".{0,22}" + planned, clause, re.IGNORECASE):
        return True
    return bool(
        re.search(funding, before[-24:], re.IGNORECASE)
        and re.match(r"\s*(?:규모(?:의)?\s*)?(?:투자\s*유치\s*)?" + planned, clause)
    )


def _coalesce_funding_round_support(clusters: list[IssueCluster]) -> list[IssueCluster]:
    # Recipient-only articles may support exactly one explicit nearby round.
    # Unlabelled coverage must never bridge two separately named rounds.
    anchors = [cluster for cluster in clusters if all(issue_key(item).startswith("funding:") for item in cluster.items)]
    if not anchors:
        return clusters
    attached: dict[int, list[ClassifiedItem]] = {id(anchor): list(anchor.items) for anchor in anchors}
    consumed: set[int] = set()
    for support in clusters:
        if support in anchors:
            continue
        candidates = []
        for anchor in anchors:
            # A round without a label can anchor investor-side coverage only
            # when it is one explicit, compatible raise; competing nearby
            # rounds keep the support unassigned through the unique match gate.
            if not funding_items_compatible(anchor.items):
                continue
            members = anchor.items + support.items
            if is_linked_funding_cluster(members):
                candidates.append(anchor)
        if len(candidates) == 1:
            anchor = candidates[0]
            prospective = attached[id(anchor)] + support.items
            if is_linked_funding_cluster(prospective):
                attached[id(anchor)] = prospective
                consumed.add(id(support))
    result = []
    for cluster in clusters:
        if id(cluster) in consumed:
            continue
        members = attached.get(id(cluster))
        if members is not None:
            members = sort_event_items_for_representative(members)
            cluster = IssueCluster(key=_cluster_event_id_for_items(members), representative=members[0], items=members)
        result.append(cluster)
    return result


def _contextual_funding_company(item: ClassifiedItem, name: str) -> str:
    # The Korean retailer's legal/brand shorthand collides with a global
    # activist fund. Only the evidenced grocery-commerce context maps it.
    if name != "오아시스":
        return name
    title = _normalize(item.item.title)
    evidence = _normalize(f"{item.item.title} {item.item.raw_snippet}")
    retailer = "오아시스마켓" in evidence or (
        "토스" in title and any(term in evidence for term in ("새벽배송", "신선식품", "커머스"))
    )
    if retailer and not any(term in title for term in ("매니지먼트", "행동주의", "니덱")):
        return "오아시스마켓"
    return name


def _funding_primary_subject(item: ClassifiedItem) -> str:
    if issuer := item.item.metadata.get("_value_report_issuer"):
        return _canonical_company_name(issuer)
    title = re.sub(r"^\[[^\]]+\]\s*", "", item.item.title).strip()
    recipient = _explicit_funding_recipient(item)
    if recipient:
        return recipient
    legal_marker_round = re.search(
        r"(?:㈜|\(주\)|주식회사\s+)"
        r"(?P<subject>[가-힣A-Za-z0-9&.]{2,30})\s+"
        r"(?:시리즈\s*[A-E]|Series\s*[A-E]|프리\s*[A-E]|Pre-?\s*[A-E]|시드)\b",
        title,
        flags=re.IGNORECASE,
    )
    if legal_marker_round:
        value = _canonical_company_name(legal_marker_round.group("subject"))
        if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
            return value
    explicit_raise = re.search(r"(?:투자\s*유치|투자유치|투자받)", title, flags=re.IGNORECASE)
    if explicit_raise:
        before_action = title[: explicit_raise.start()]
        before_action = re.split(
            r"(?:…|⋯|\.{3})",
            before_action,
        )[-1]
        comma_match = re.search(
            r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30}"
            r"(?:\s+(?:바이오|테크|테크놀로지|헬스케어|랩스|로보틱스))?)"
            r"[\"'‘’“”]*\s*[,，][^,，]{0,100}$",
            before_action,
            flags=re.IGNORECASE,
        )
        if comma_match:
            value = _canonical_company_name(comma_match.group("subject"))
            if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
                return value

    investor_led = re.search(
        r"^[^,，]{2,40}\s*[,，]\s*"
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})(?:에|에게)?\s+"
        r"(?:(?:프리\s*ipo|pre-?\s*ipo|시리즈\s*[a-e]|series\s*[a-e])\s+)?"
        r"투자(?:한다|결정|참여|추진|단행)",
        title,
        flags=re.IGNORECASE,
    )
    if investor_led:
        value = _canonical_company_name(investor_led.group("subject"))
        if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
            return value

    target_match = re.search(
        r"(?P<subject>[가-힣A-Za-z0-9&.㈜]{2,30})(?:에|에게)\s+"
        r"(?:\d[\d,.]*(?:조|억|만)?원?\s*)?(?:후속\s+|추가\s+)?투자",
        title,
        flags=re.IGNORECASE,
    )
    if target_match:
        value = _canonical_company_name(target_match.group("subject"))
        if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
            return value

    title_normalized = _normalize(item.item.title)
    companies = _canonical_metadata_companies(item)
    companies.sort(
        key=lambda value: (
            _funding_investor_context(value, item.item.title),
            (
                title_normalized.find(value)
                if value in title_normalized
                else len(title_normalized)
            ),
        )
    )
    for value in companies:
        if (
            value
            and value not in FUNDING_NON_SUBJECTS
            and value in title_normalized
            and _is_meaningful_company(value)
            and not _funding_investor_context(value, item.item.title)
        ):
            return _contextual_funding_company(item, value)

    lead = re.split(
        r"[,·]|\s+(?:시리즈\s?[A-E]|Series\s?[A-E]|투자\s*유치|투자유치|프리\s?A|Pre-?A)",
        title,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    lead = lead.strip(" .,:;()[]'\"‘’“”")
    if 2 <= len(lead) <= 30 and " " not in lead:
        value = _canonical_company_name(lead)
        if value and value not in FUNDING_NON_SUBJECTS and _is_meaningful_company(value):
            return value
    return ""


def _funding_investor_context(company: str, title: str) -> bool:
    normalized_title = _normalize(title)
    variants = _entity_registry().variants(company)
    for variant in variants:
        normalized_variant = _normalize(variant)
        if re.search(
            re.escape(normalized_variant) + r"(?:가|이)?(?:시리즈[a-f]|프리ipo|시드)?투자(?:에|를)?(?:참여|주도)",
            normalized_title,
        ):
            return True
        if any(
            marker in normalized_title
            for marker in (
                normalized_variant + "서",
                normalized_variant + "에서",
                normalized_variant + "로부터",
                normalized_variant + "주도",
                normalized_variant + "참여",
                normalized_variant + "가찜한",
                normalized_variant + "이찜한",
                normalized_variant + "가투자한",
                normalized_variant + "이투자한",
            )
        ):
            return True
    return False


def _canonical_entities(item: ClassifiedItem, normalized: str) -> list[str]:
    found = _canonical_text_entities(item, normalized)
    if item.item.origin == "dart":
        return found
    people = {_canonical_company_name(name) for name in named_people(item.item.title + " " + item.item.raw_snippet)}
    return [name for name in found if name not in people]


def _canonical_text_entities(item: ClassifiedItem, normalized: str) -> list[str]:
    succession = _succession_evidence(item)
    if succession.get("company"):
        # The donor/recipient are typed people, not additional companies.
        # Searching the global registry through the full succession prose
        # would re-introduce people learned from another article's headline.
        company = _canonical_company_name(str(succession["company"]))
        return [company] if company else []
    found: list[str] = []
    seen: set[str] = set()
    normalized_title = _normalize(item.item.title)
    explicit_control_sale_entities = _explicit_postposed_control_sale_parties(item)
    structured_entities = {
        value
        for party in _structured_party_values(item)
        if (value := _canonical_structured_party_name(party))
    }
    structured_entities.update(explicit_control_sale_entities)
    restrict_to_current_headline = _is_precontract_sale_process(
        normalized_title,
        deal_status=item.deal_status,
    )
    searchable = normalized
    raw_searchable = _event_identity_text(item)
    if restrict_to_current_headline:
        searchable = normalized_title + "".join(sorted(structured_entities))
        raw_searchable = (
            item.item.title + " " + " ".join(sorted(structured_entities))
        )

    for value in explicit_control_sale_entities:
        entity_id = _entity_registry().entity_id(value)
        if value and entity_id not in seen:
            found.append(value)
            seen.add(entity_id)

    for identity in _entity_registry().identities():
        if any(
            _entity_variant_occurs(
                variant,
                raw_text=raw_searchable,
                normalized_text=searchable,
            )
            for variant in identity.aliases
        ):
            found.append(identity.canonical_name)
            seen.add(identity.entity_id)

    for value in _canonical_metadata_companies(item):
        if (
            restrict_to_current_headline
            and value not in structured_entities
            and not _entity_occurs_in_title(value, normalized_title)
        ):
            continue
        entity_id = _entity_registry().entity_id(value)
        if value and entity_id not in seen:
            found.append(value)
            seen.add(entity_id)

    return found


_DART_NAME_NOTE_RE = re.compile(
    r"\s*\(\s*(?:대한민국|한국|Republic\s+of\s+Korea|Korea|예정|가칭|설립\s*예정|신설\s*예정|이하[^)]*)\s*\)\s*$", re.IGNORECASE)


def _canonical_company_name(value: str) -> str:
    # Archived and live DART parties such as "전진건설로봇 주식회사 (대한민국)"
    # or "메타바이오메드(이하 \"대상회사\")" carry notes that are not names.
    for _ in range(2):
        value = _DART_NAME_NOTE_RE.sub("", str(value or ""))
    value = re.sub(r"\s*(?:주식회사|㈜|\(주\))\s*$", "", value)
    identity = _entity_registry().resolve(value)
    if identity:
        return identity.canonical_name
    cleaned = clean_company_candidate(value)
    if not cleaned:
        return ""
    normalized = _normalize(cleaned)
    if normalized in GENERIC_COMPANY_TOKENS or len(normalized) < 2 or _is_amount_like(normalized):
        return ""
    identity = _entity_registry().resolve(cleaned)
    return identity.canonical_name if identity else normalized


def canonical_company_name(value: str) -> str:
    """Return the shared canonical company identity used for dedupe and display aliases."""
    return _canonical_company_name(value)


def headline_percentage_purchase(title: str) -> tuple[str, str, str] | None:
    """A headline that directly connects a buyer, an issuer and a stake."""
    match = re.match(rf"^\s*(?P<buyer>{COMPANY_CORE})\s*[,，]\s*['‘“\"]?"
                     rf"(?P<target>{COMPANY_CORE}(?: +{COMPANY_CORE})?)['’”\"]?\s+"
                     r"지분\s*(?P<pct>\d+(?:\.\d+)?)\s*%\s*(?:인수|취득|매입|확보)(?=$|[\s…⋯·.])", title)
    if match:
        buyer, target = (canonical_company_name(match[role]) for role in ("buyer", "target"))
        if buyer and target and buyer != target:
            return buyer, target, match["pct"]
    return None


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
    if "현대차보스턴다이나믹스" in aliases and action == "acquisition":
        return "acquisition"
    for alias, override in ALIAS_ACTION_OVERRIDES.items():
        if alias in aliases:
            return override
    return _canonical_action(action)


def _deal_action(normalized: str) -> str:
    normalized = current_action_after_background(normalized) or normalized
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
    if any(term in normalized for term in ("프리ipo", "preipo")) and "유치" in normalized:
        return "startup-funding"
    if any(
        term in normalized
        for term in (
            "상장예비심사",
            "상장예심",
            "코스닥상장",
            "코스피상장",
            "ipo",
            "기업공개",
        )
    ):
        return "capital-market"
    if _is_take_private_action(normalized):
        return "take-private"
    if _has_actual_failed_deal_signal(normalized):
        return "failed-deal"
    if any(term in normalized for term in ["기업결합", "공정위", "조건부승인", "심사"]):
        return "regulatory"
    if any(term in normalized for term in ["최대주주변경", "주식양수도", "경영권양수도", "본계약", "fi지분", "재무적투자자", "사모펀드보유", "지분전량인수", "전량인수", "지분인수계약", "영업양수도", "영업양도", "영업양수", "거래종결", "잔금완납", "대금완납", "종료보고서자산양수도", "자산양수도", "타법인주식및출자증권양수", "타법인주식및출자증권취득", "타법인주식및출자증권양도", "타법인주식및출자증권처분", "출자증권양수", "출자증권취득", "출자증권양도", "출자증권처분"]):
        return "control-transfer"
    if re.search(
        r"(?:사업부문|사업부|사업|영업부문)(?:을|를)?"
        r"(?:(?:연내|올해|내년|향후))?(?:인수|양수|취득|이관)",
        normalized,
    ):
        return "acquisition"
    if any(term in normalized for term in ["1대주주", "최대주주", "전략적투자", "지분투자", "투자확대", "추가투자"]):
        return "strategic-stake"
    if any(term in normalized for term in ["행동주의", "주주가치", "주주행동", "캠페인", "저평가"]):
        return "shareholder-activism"
    if any(
        term in normalized
        for term in (
            "매각",
            "m&a매물",
            "mna매물",
            "매물로",
            "실사",
            "본입찰",
            "예비입찰",
            "인수전",
            "우선협상",
        )
    ):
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


def _has_actual_failed_deal_signal(normalized: str) -> bool:
    normalized = re.sub(
        r"(?:특구|지정|허가|면허|자격)취소",
        "",
        normalized,
    )
    has_transaction = any(
        term in normalized for term in ("인수", "매각", "합병", "m&a")
    )
    if not has_transaction or not any(
        term in normalized for term in ("무산", "불발", "철회", "결렬", "중단")
    ):
        return False

    # A question or risk formulation is not a terminal transaction state.
    # ``매각 무산되나`` previously became a failed event merely because the
    # normalization step removed its question mark.
    uncertain_failure = re.search(
        r"(?:무산|불발|철회|결렬|중단)"
        r"(?:되나|될까|할|될(?:가능성|우려|위기|수도|수있|전망|관측)|"
        r"가능성|우려|위기|기로|갈림길|수도|여부|전망|관측|설)",
        normalized,
    )
    explicit_failure = re.search(
        r"(?:결국|끝내|최종|공식)?(?:무산|불발|철회|결렬|중단)"
        r"(?:됐다|되었다|확정|결정|통보|발표|완료|공식)",
        normalized,
    ) or re.search(
        r"(?:결국|끝내|최종|공식)(?:무산|불발|철회|결렬|중단)",
        normalized,
    )
    if uncertain_failure and not explicit_failure:
        return False

    # Calls by a municipality, union or shareholder to stop a transaction are
    # opposition updates, not evidence that the deal itself was withdrawn.
    requested_stop = re.search(
        r"(?:철회|취소|중단).{0,12}(?:하라|촉구|요구|요청|압박|주장)",
        normalized,
    )
    completed_stop = re.search(
        r"(?:철회|취소|중단)(?:결정|확정|통보|발표|완료|했다|됐다)",
        normalized,
    )
    return not requested_stop or bool(completed_stop)


def _is_hankook_rental_review_issue(item: ClassifiedItem) -> bool:
    # Search snippets often recap the abandoned TPG process.  Build this
    # curated identity only from the current headline and explicit structured
    # deal fields, never from snippet-only background or collector guesses.
    structured_parties = " ".join(_structured_party_values(item))
    normalized = _normalize(
        f"{item.item.title} {structured_parties} "
        f"{item.item.metadata.get('transaction_type') or ''}"
    )
    structured_targets = _structured_transaction_targets(item)
    has_group = any(
        term in normalized
        for term in (
            "한국타이어",
            "한국앤컴퍼니",
            "한국앤컴퍼니그룹",
        )
    )
    # SK렌터카 can be mentioned as an adjacent business or comparison, but
    # the reviewed target in this event is explicitly Lotte Rental.  Requiring
    # it prevents a separate SK렌터카-only transaction from being absorbed.
    has_rental_target = (
        "롯데렌탈" in _normalize(item.item.title)
        or "롯데렌탈" in structured_targets
    )
    has_review = any(
        term in normalized
        for term in (
            "인수추진",
            "인수검토",
            "검토착수",
            "인수나선",
            "인수나서",
            "인수전",
            "품나",
            "뛰어드나",
            "새주인후보",
            "사업기회모색",
            "눈독",
            "인수후보",
        )
    )
    has_binding_step = any(
        term in normalized
        for term in (
            "본계약",
            "계약체결",
            "우선협상",
            "우협",
            "인수완료",
            "거래종결",
        )
    )
    return has_group and has_rental_target and has_review and not has_binding_step


def _is_bnk_jb_merger_opposition(normalized_title: str) -> bool:
    """Recognize one narrow same-day BNK/JB civic-opposition event."""

    has_both_groups = (
        "bnk" in normalized_title
        and "jb" in normalized_title
    )
    has_merger = "합병" in normalized_title
    has_opposition_actor = any(
        term in normalized_title
        for term in (
            "시민단체",
            "시민사회",
            "지역시민",
            "지역금융",
            "공공성",
        )
    )
    has_opposition_action = any(
        term in normalized_title
        for term in (
            "중단",
            "반대",
            "철회",
            "제동",
            "저지",
            "즉각중단",
            "훼손",
            "훼손말라",
        )
    )
    return (
        has_both_groups
        and has_merger
        and has_opposition_actor
        and has_opposition_action
    )


def _withdrawing_affiliate(buyer: str, target: str, snippet: str) -> str:
    """Only the bidder's own withdrawal from this target can expand a group name."""
    stem = buyer.removesuffix("그룹")
    if stem == buyer or len(stem) < 2:
        return buyer
    actors = set()
    for clause in re.split(r"[.!?…⋯|]", snippet):
        if re.search(r"당시|지난해|과거|철회설|가능성|부인|검토|계획", clause):
            continue
        match = re.search(
            rf"(?<![가-힣A-Za-z0-9])({re.escape(stem)}[가-힣A-Za-z0-9]{{2,20}})(?:은|는|이|가)\s+"
            rf"(?:최근\s+)?{re.escape(target)}\s+"
            r"(?:.{0,65}컨소시엄에서\s*(?:빠지겠다는|빠졌다|탈퇴했)|인수(?:전)?(?:에서|를)?\s*(?:철회했|포기했|철수했))", clause, re.I,
        )
        if match:
            actors.add(_canonical_company_name(match[1]))
    return next(iter(actors)) if len(actors) == 1 and "" not in actors else buyer


def bidder_withdrawal_event_key(item: ClassifiedItem) -> str:
    """Scope an explicitly withdrawing bidder independently of other bidders.

    Only the headline's present action binds the parties. A background
    consortium or a second company's acquisition cannot supply the actor.
    """
    # Company mention offsets are measured in the original headline.
    title = item.item.title
    withdrawal = re.compile(
        r"철회|중단|포기|철수|이탈|접었|접는다|손\s*뗐|발(?:을)?\s*(?:뺀|뺐)|없던\s*일로|"
        r"(?:안\s*(?:한|하)|(?:하지\s*)?않기로)"
    )
    if ("인수" not in title or not withdrawal.search(title)
            or re.search(r"지난해|작년|과거|당시|철회했던", title)
            or withdrawal_terminates_contract(title)
            or not failure_is_transaction_outcome(title)):
        return ""
    names = _headline_company_mentions(item)
    # An initialism such as "A&B" can be missed after an editorial modifier
    # or in the reversed construction "Target 인수 포기한 A&B, ...".
    for actor in re.finditer(r"(?<![\w&])([A-Z]{1,6}&[A-Z]{1,6})(?=\s*[,，])", title):
        company = _canonical_company_name(actor[1])
        if (company and company != "r&d" and _is_meaningful_company(company)
                and not any(start <= actor.start() and end >= actor.end() for _, start, end in names)):
            names.append((company, actor.start(), actor.end()))
    names.sort(key=lambda entry: entry[1])
    # Parenthesized brand aliases can yield two mentions of one target.
    names = [entry for index, entry in enumerate(names)
             if not index or entry[0] != names[index - 1][0]
             or not re.fullmatch(r"[\s(（]*", title[names[index - 1][2]:entry[1]])]
    for match in re.finditer(r"인수(?:전|설)?", title):
        action_end = re.search(r"[.…⋯]|\.{2,}", title[match.end():])
        rest = title[match.end():match.end() + action_end.start()] if action_end else title[match.end():]
        if not withdrawal.search(rest) and not any(entry[1] > match.end() for entry in names):
            # A closing quote after an ellipsis can explain the same named
            # bidder's withdrawal; no later named actor may supply it.
            rest = title[match.end():]
        if not withdrawal.search(rest):
            continue
        # Conditional failure is not an observed withdrawal decision.
        if re.search(r"철회(?:하면|한다면|할\s*경우)|중단(?:하면|할\s*경우)|무산(?:되면|될\s*경우)", rest):
            continue
        before = [entry for entry in names if entry[2] <= match.start()]
        if len(before) >= 2:
            buyer, target = before[-2][0], before[-1][0]
            # A decimal valuation between the parties is not a clause break.
            between = re.sub(r"(?<=\d)\.(?=\d)", "", title[before[-2][2]:before[-1][1]])
            if buyer != target and not re.search(r"[.…⋯]", between):
                buyer = _withdrawing_affiliate(buyer, target, item.item.raw_snippet)
                return f"bidder-withdrawal:{buyer}|{target}:acquisition"
        # "Target acquisition withdrawn by Buyer" order.
        reversed_actor = re.match(r"\s*(?:철회|포기)한\s+", rest)
        after = [entry for entry in names if entry[1] >= match.end()]
        # "Target 인수전, Buyer 철회" is an exit by this bidder only.
        if before and after and match[0] == "인수전":
            actor, start, end = after[0]
            if (re.fullmatch(r"\s*[,，]\s*", title[match.end():start])
                    and re.match(r"(?:은|는|이|가)?\s*철회(?=\s*(?:$|…|⋯|[,.]))", title[end:])
                    and actor != before[-1][0]):
                return f"bidder-withdrawal:{actor}|{before[-1][0]}:acquisition"
        if (before and reversed_actor and after
                and ("포기" not in reversed_actor[0] or after[0][1] == match.end() + reversed_actor.end())):
            return f"bidder-withdrawal:{after[0][0]}|{before[-1][0]}:acquisition"
    return ""


def _is_uber_delivery_hero_issue(normalized: str) -> bool:
    """Join the DH acquisition with Baemin/Woowa regulatory follow-ups."""

    has_buyer = "우버" in normalized or "uber" in normalized
    has_delivery_hero = any(
        term in normalized
        for term in (
            "딜리버리히어로",
            "deliveryhero",
            "dh인수",
        )
    )
    has_baemin = any(
        term in normalized
        for term in (
            "우아한형제들",
            "배달의민족",
            "배민",
        )
    )
    has_transaction = any(
        term in normalized
        for term in ("인수", "기업결합", "공정위", "심사", "품으로")
    )
    has_acquisition = "인수" in normalized or "품으로" in normalized
    return has_buyer and (
        (has_delivery_hero and has_transaction)
        or (has_baemin and has_acquisition)
    )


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


def _is_lotte_rental_tpg_issue(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    explicit_parties = "롯데렌탈" in normalized and any(
        term in normalized
        for term in ("tpg", "텍사스퍼시픽그룹")
    )
    if explicit_parties:
        return any(
            term in normalized
            for term in ["인수", "매각", "지분", "기업결합", "공개매수", "렌터카", "렌탈"]
        )

    # The Aug. 12 restart headline omitted both the asset's legal name and its
    # buyer, leaving the extractor with the generic company token ``1위``.
    # Bind only this highly specific headline family to the known transaction;
    # a broad ``롯데 + 렌터카`` rule could combine a future, unrelated disposal.
    headline = _normalize(item.item.title) if item is not None else normalized
    return (
        "롯데" in headline
        and any(term in headline for term in ("렌터카1위", "렌탈1위"))
        and "매각" in headline
        and any(term in headline for term in ("1조3000억", "1조3천억", "1.3조"))
        and any(term in headline for term in ("재시동", "재추진", "새주인"))
    )


def _is_hanwha_austal_usa_issue(normalized: str) -> bool:
    has_target = any(
        term in normalized
        for term in ("오스탈usa", "austalusa")
    )
    return (
        "한화" in normalized
        and has_target
        and any(term in normalized for term in ("인수", "매입", "acquisition"))
    )


def _is_norang_sale_issue(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    # Search snippets often recap a prior disposal.  Require the current title
    # to identify this target; structured roles may supply the legal owner but
    # cannot make an unrelated headline part of the event.
    title = _normalize(item.item.title) if item is not None else normalized
    has_target = "노랑통닭" in title or (
        "노랑푸드" in title
        and any(term in title for term in ("재매각", "bda파트너스", "주관사"))
    )
    return has_target and any(
        term in title
        for term in (
            "재매각",
            "매각재추진",
            "매각시동",
            "매각착수",
            "새주인",
        )
    )


def _is_hline_coal_transfer_issue(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    title = _normalize(item.item.title) if item is not None else normalized
    has_seller = any(
        term in title
        for term in (
            "에이치라인해운",
            "h라인해운",
            "hline해운",
            "hlineshipping",
        )
    )
    # The buyer can come from a structured role when a seller-led headline
    # abbreviates it, but an unstructured background snippet is not sufficient.
    has_buyer = any(
        term in normalized
        for term in ("sw해운", "에스더블유해운", "swshipping")
    )
    has_asset = "석탄" in title and any(
        term in title for term in ("수송사업", "운송사업", "전용선사업")
    )
    has_action = any(
        term in title
        for term in ("인수", "매각", "양도", "양수", "넘긴", "넘기", "이전")
    )
    return has_seller and has_buyer and has_asset and has_action


def _is_iges_ktwin_tower_issue(normalized: str) -> bool:
    has_iges = any(term in normalized for term in ["이지스운용", "이지스자산운용"])
    has_asset = any(term in normalized for term in ["케이트윈타워", "더케이트윈타워", "k트윈타워"])
    if not has_iges or not has_asset:
        return False
    return any(term in normalized for term in ["인수", "품", "새주인", "본입찰", "매각", "우선협상"])


def _is_sk_siltron_sale_issue(normalized_title: str) -> bool:
    return "sk실트론" in normalized_title and any(
        term in normalized_title
        for term in ("매각", "인수", "매각협상", "지분매각")
    )


def _is_sk_innovation_skiet_merger_issue(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    identity_evidence = normalized
    transaction_type = ""
    if item is not None and item.item.origin != "dart":
        # A search snippet can mention the SK Innovation-SKIET merger only as
        # background for another current event.  Durable news aliases must be
        # supported by the headline or explicit transaction-party metadata.
        transaction_type = str(
            item.item.metadata.get("transaction_type") or ""
        ).strip().lower()
        identity_evidence = _normalize(
            " ".join(
                [
                    item.item.title,
                    *(_structured_party_values(item)),
                    transaction_type,
                ]
            )
        )

    has_parent = (
        "sk이노베이션" in identity_evidence
        or "sk이노" in identity_evidence
    )
    has_target = any(
        term in identity_evidence
        for term in ("skiet", "sk아이이테크놀로지", "sk아이이테크")
    )
    if has_parent and has_target and (
        "합병" in identity_evidence or transaction_type == "merger"
    ):
        return True
    if item is None or item.item.origin != "dart":
        return False
    receipt_numbers = {
        _dart_receipt_number(item),
        _dart_receipt_number(item, "dart_original_receipt_no"),
    }
    return bool(
        receipt_numbers.intersection(
            _SK_INNOVATION_SKIET_MERGER_DART_RECEIPTS
        )
        and "회사합병결정" in normalized
        and (has_parent or has_target)
    )


def _is_lg_household_avon_sale_issue(normalized: str) -> bool:
    has_seller = "lg생활건강" in normalized or "lg생건" in normalized
    has_target = any(
        term in normalized
        for term in ("에이본", "avon", "북미사업", "북미법인")
    )
    has_price_signature = "84억" in normalized and any(
        term in normalized for term in ("1450억", "1502억", "1천502억")
    )
    return has_seller and (
        (
            has_target
            and any(
                term in normalized for term in ("매각", "양도", "지분처분")
            )
        )
        or (has_price_signature and "매각" in normalized)
    )


def _sk_hynix_kioxia_observation_alias(
    normalized_title: str,
) -> str:
    has_hynix = any(
        term in normalized_title
        for term in ("sk하이닉스", "에스케이하이닉스", "skhynix")
    )
    has_kioxia = any(
        term in normalized_title
        for term in ("키옥시아", "kioxia", "도시바메모리", "toshibamemory")
    )
    binding_terms = (
        "본계약",
        "계약체결",
        "계약서명",
        "인수계약",
        "매각계약",
        "합병계약",
        "인수결정",
        "매각결정",
        "합병결정",
        "지분처분결정",
        "지분취득결정",
        "공개매수결정",
        "인수합의",
        "매각합의",
        "공식화",
        "확정",
        "거래성사",
        "클로징",
        "인수완료",
        "매각완료",
        "거래종결",
        "우선협상",
        "우협선정",
        "본입찰",
        "예비입찰",
        "실사착수",
        "실사돌입",
        "양해각서",
        "공시",
    )
    if (
        not has_hynix
        or not has_kioxia
        or any(term in normalized_title for term in binding_terms)
    ):
        return ""

    stake_observation = bool(
        any(
            term in normalized_title
            for term in (
                "매각이냐유지냐",
                "유지냐매각이냐",
                "처분이냐보유냐",
                "보유냐처분이냐",
                "지분향방",
            )
        )
        or re.search(
            r"(?:보유)?지분.{0,12}"
            r"(?:매각설|매각가능성|매각관측|처분가능성|"
            r"향방|거론|전망|관측|유력|여부)",
            normalized_title,
        )
        or re.search(
            r"(?:매각설|매각가능성|매각관측|처분가능성|"
            r"거론|전망|관측|유력).{0,12}(?:보유)?지분",
            normalized_title,
        )
    )
    if stake_observation:
        return "sk하이닉스키옥시아지분관측"

    acquisition_observation = bool(
        re.search(
            r"(?:경영권)?인수(?:추진)?"
            r"(?:설|가능성|관측|유력|전망|여부|물망|시사)",
            normalized_title,
        )
        or re.search(
            r"(?:설|가능성|관측|유력|전망|물망|시사).{0,10}"
            r"(?:경영권)?인수",
            normalized_title,
        )
    )
    if acquisition_observation:
        return "sk하이닉스키옥시아인수관측"
    return ""


def _is_cj_starch_sale_issue(normalized_title: str) -> bool:
    has_cj = "cj제일제당" in normalized_title or "cj" in normalized_title
    has_asset = any(
        term in normalized_title
        for term in (
            "전분당",
            "전분사업",
            "당류사업",
            "백설물엿",
            "물엿",
            "올리고당",
        )
    )
    return has_cj and has_asset and any(
        term in normalized_title for term in ("매각", "분할", "양도")
    )


def _is_toss_payments_merger_issue(
    normalized_title: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    if (
        "토스" in normalized_title
        and "토스페이먼츠" in normalized_title
        and "합병" in normalized_title
    ):
        return True
    if item is None or item.item.origin != "dart":
        return False
    party_text = _normalize(" ".join(_structured_party_values(item)))
    if (
        "비바리퍼블리카" in normalized_title
        and "토스페이먼츠" in party_text
        and "합병" in normalized_title
    ):
        return True
    # The 2026-07-28 filing was delivered before counterparty enrichment was
    # reliable.  Its receipt number is an exact official identity boundary,
    # so it is safe to attach it to the same Toss Payments merger event.
    return (
        "비바리퍼블리카" in normalized_title
        and "회사합병결정" in normalized_title
        and "rcpno=20260728000491" in item.item.url.lower()
    )


def _is_bnk_jb_merger_issue(normalized_title: str) -> bool:
    return (
        "bnk" in normalized_title
        and ("jb" in normalized_title or "전북은행" in normalized_title)
        and "합병" in normalized_title
    )


def _is_fifa_world_cup_subsidiary_sale_issue(normalized_title: str) -> bool:
    return (
        "fifa" in normalized_title
        and any(
            term in normalized_title
            for term in ("월드컵", "상업권", "트럼프")
        )
        and any(
            term in normalized_title
            for term in ("지분매각", "민간매각", "매각추진")
        )
    )


def _is_mid_series_a_issue(normalized_title: str) -> bool:
    return (
        "엠아이디" in normalized_title
        and any(
            term in normalized_title
            for term in ("시리즈a", "157억원", "157억", "우주부품")
        )
        and any(
            term in normalized_title
            for term in ("투자유치", "투자를유치", "시리즈a")
        )
    )


def _is_material_law_reform_issue(
    normalized_title: str,
    law_name: str,
) -> bool:
    return (
        _mentions_law_name(normalized_title, law_name)
        and not any(
            term in normalized_title
            for term in (
                "통과가능성",
                "통과전망",
                "통과예상",
                "통과여부",
                "통과무산",
                "통과불발",
                "통과보류",
                "통과연기",
                "의결가능성",
                "의결전망",
                "의결예상",
                "의결여부",
                "의결무산",
                "의결불발",
                "의결보류",
                "의결연기",
                "발의예정",
                "발의계획",
                "발의추진",
            )
        )
        and any(
            term in normalized_title
            for term in (
                "국회통과",
                "본회의통과",
                "상임위통과",
                "법사위통과",
                "정무위통과",
                "국무회의의결",
                "정부안확정",
                "개정안확정",
                "시행령확정",
                "공포",
                "시행",
                "발의",
            )
        )
    )


def _mentions_law_name(normalized_title: str, law_name: str) -> bool:
    if law_name == "상법":
        return "상법" in normalized_title.replace("자본시장법", "")
    return law_name in normalized_title


LAW_REFORM_SUBJECT_TERMS: dict[
    str,
    tuple[tuple[str, tuple[str, ...]], ...],
] = {
    "상법": (
        (
            "충실의무",
            ("주주충실의무", "이사충실의무", "충실의무"),
        ),
        ("집중투표", ("집중투표",)),
        ("감사위원", ("감사위원", "3%룰", "삼프로룰")),
        ("전자주총", ("전자주총", "전자주주총회")),
        ("자사주", ("자사주", "자기주식")),
        ("합병비율", ("합병비율", "합병가액")),
        ("다중대표소송", ("다중대표소송",)),
    ),
    "자본시장법": (
        ("의무공개매수", ("의무공개매수",)),
        ("자사주", ("자사주", "자기주식")),
        ("합병비율", ("합병비율", "합병가액")),
        ("대량보유보고", ("대량보유보고", "5%룰", "오프로룰")),
        ("공개매수", ("공개매수",)),
        ("공시", ("공시의무", "공시제도", "공시규정")),
    ),
}


def _material_law_reform_alias(
    normalized_title: str,
    law_name: str,
) -> str:
    """Return a subject-scoped alias, never a law-wide permanent identity."""

    if (
        law_name == "자본시장법"
        and is_mandatory_tender_offer_legal_reform_event(normalized_title)
    ):
        return "자본시장법개정:의무공개매수"

    if (
        _mentions_law_name(normalized_title, law_name)
        and any(term in normalized_title for term in ("시행후", "시행첫해"))
        and "배당" in normalized_title
        and (
            re.search(r"\d", normalized_title)
            or any(term in normalized_title for term in ("증가", "감소", "늘었", "줄었"))
        )
    ):
        return f"{law_name}개정:시행효과:배당"
    if not _is_material_law_reform_issue(normalized_title, law_name):
        return ""
    for subject, terms in LAW_REFORM_SUBJECT_TERMS.get(law_name, ()):
        if any(term in normalized_title for term in terms):
            return f"{law_name}개정:{subject}"
        if (
            subject == "합병비율"
            and "합병" in normalized_title
            and "공정가액" in normalized_title
        ):
            return f"{law_name}개정:{subject}"
    return ""


def _is_iges_doosan_tower_issue(normalized_title: str) -> bool:
    has_iges = any(
        term in normalized_title for term in ("이지스운용", "이지스자산운용")
    )
    return (
        has_iges
        and "두산타워" in normalized_title
        and any(
            term in normalized_title
            for term in ("인수", "매각", "품었", "새주인", "거래종결")
        )
    )


def _is_rftech_ecovolt_merger_issue(
    item: ClassifiedItem | None,
    normalized_title: str,
) -> bool:
    if item is None or "합병" not in normalized_title:
        return False
    evidence = _normalize(
        " ".join(
            [
                item.item.title,
                *(_structured_party_values(item)),
            ]
        )
    )
    if "알에프텍" in evidence and "에코볼트" in evidence:
        return True

    # OpenDART detail lookup can fail temporarily, leaving each side of a
    # legally identical merger with only its own issuer name.  These two
    # issuers have one known 2026 merger process; keep correction filings for
    # that process together while limiting the fallback to its operating year.
    published_at = item.item.published_at
    return (
        item.item.origin == "dart"
        and published_at is not None
        and date(2026, 4, 1) <= published_at.date() <= date(2026, 12, 31)
        and "주요사항보고서회사합병결정" in normalized_title
        and any(
            company in normalized_title for company in ("알에프텍", "에코볼트")
        )
    )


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


def _is_hanwha_succession_theme(normalized: str) -> bool:
    has_group_identity = any(
        term in normalized
        for term in (
            "한화그룹",
            "김승연",
            "김동관",
            "김동원",
            "김동선",
            "한화3형제",
        )
    )
    has_succession_theme = any(
        term in normalized
        for term in (
            "승계",
            "후계자",
            "분업체제",
            "독립경영",
            "지분확대",
            "책임경영",
        )
    )
    return has_group_identity and has_succession_theme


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
    has_tender_offer = "공개매수" in normalized
    has_delisting = any(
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
    if not has_delisting:
        return False
    if has_tender_offer:
        return True

    # Some follow-up headlines omit the words "공개매수" and describe the
    # same take-private process only through the delisting threshold.  The
    # normalized text strips the percent sign and decimal point (60.5% ->
    # 605), so use the paired numeric-hurdle context rather than a literal %.
    return bool(
        "가비아" in normalized
        and "맥쿼리" in normalized
        and re.search(r"\d{2,4}", normalized)
        and any(
            term in normalized
            for term in ("벽", "부딪", "문턱", "실패", "제동", "반발")
        )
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


def _should_merge_hanwha_kai_stake_regulatory_bridge(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    """Join Hanwha's KAI stake build-up to its explicit combination review."""

    stake_key = "deal:kai|한화그룹|strategic-stake"
    if issue_key(left) == stake_key:
        stake_item, regulatory_item = left, right
    elif issue_key(right) == stake_key:
        stake_item, regulatory_item = right, left
    else:
        return False

    if _kai_stake_direction(stake_item) != "hanwha-to-kai":
        return False
    regulatory_direction = _kai_stake_direction(regulatory_item)
    if regulatory_direction not in ("", "hanwha-to-kai"):
        return False
    if not (
        regulatory_item.stage in REGULATORY_STAGES
        or regulatory_item.story_role == "regulatory"
    ):
        return False
    if not _is_hanwha_kai_stake_support_item(regulatory_item):
        return False

    normalized = _normalize(_event_identity_text(regulatory_item))
    return any(
        term in normalized
        for term in ("기업결합", "결합심사", "공정위")
    )


def _hanwha_kai_stake_cluster_key(
    items: Sequence[ClassifiedItem],
) -> str | None:
    """Keep a mixed stake/regulatory KAI component on its deal identity."""

    directions = {
        direction
        for item in items
        if (direction := _kai_stake_direction(item))
    }
    if "kai-to-hanwha" in directions or "hanwha-to-kai" not in directions:
        return None
    key = "deal:kai|한화그룹|strategic-stake"
    if not any(issue_key(item) == key for item in items):
        return None
    if not all(_is_hanwha_kai_stake_support_item(item) for item in items):
        return None
    return key


def _is_hanwha_kai_stake_support_item(item: ClassifiedItem) -> bool:
    evidence = _event_identity_text(item)
    normalized = _normalize(evidence)
    has_kai = bool(
        "한국항공우주산업" in normalized
        or re.search(
            r"(?<![A-Za-z0-9])KAI(?![A-Za-z0-9])",
            evidence,
            flags=re.IGNORECASE,
        )
    )
    if not has_kai:
        return False
    if _explicit_non_hanwha_kai_stake_acquirer(item):
        return False
    stake_or_review = any(
        term in normalized
        for term in (
            "지분",
            "주식",
            "의결권",
            "기업결합",
            "결합심사",
            "공정위",
            "타법인주식",
        )
    )
    if not stake_or_review:
        return False
    # Every constituent must independently identify both sides, or expose an
    # unambiguous Hanwha -> KAI direction. KAI-only regulator coverage is too
    # broad: it can describe a separate LIG or other third-party acquisition.
    return "한화" in normalized or _kai_stake_direction(item) == "hanwha-to-kai"


def _kai_stake_direction_conflict(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_direction = _kai_stake_direction(left)
    right_direction = _kai_stake_direction(right)
    return bool(
        left_direction
        and right_direction
        and left_direction != right_direction
    )


def _kai_stake_third_party_conflict(
    left: ClassifiedItem,
    right: ClassifiedItem,
) -> bool:
    left_direction = _kai_stake_direction(left)
    right_direction = _kai_stake_direction(right)
    return bool(
        (
            left_direction == "hanwha-to-kai"
            and _explicit_non_hanwha_kai_stake_acquirer(right)
        )
        or (
            right_direction == "hanwha-to-kai"
            and _explicit_non_hanwha_kai_stake_acquirer(left)
        )
    )


def _explicit_non_hanwha_kai_stake_acquirer(item: ClassifiedItem) -> str:
    """Return a named non-Hanwha buyer of KAI shares, if one is explicit."""

    roles = item.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        buyers = _structured_role_party_values(roles, ("buyer",))
        targets = _structured_role_party_values(roles, ("target",))
        if any(_is_kai_party(value) for value in targets):
            for value in buyers:
                if _is_hanwha_party(value):
                    continue
                buyer = _canonical_company_name(value)
                if buyer and not _is_kai_party(buyer):
                    return buyer

    title = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", item.item.title)
    target = r"(?:KAI|한국항공우주산업)(?:의)?\s*(?:지분|주식|의결권)"
    action = r"(?:취득|인수|매입|매수|확보|확대)"
    for match in re.finditer(
        rf"(?:^|[,，:])\s*"
        rf"(?P<buyer>[가-힣A-Za-z0-9&.㈜]{{2,40}}?)"
        rf"(?:의|가|이|은|는|측이)?\s+{target}.{{0,40}}?{action}",
        title,
        flags=re.IGNORECASE,
    ):
        buyer = _canonical_company_name(match.group("buyer"))
        if (
            buyer
            and not _is_hanwha_party(buyer)
            and not _is_kai_party(buyer)
            and buyer not in {"공정위", "공정거래위원회"}
        ):
            return buyer
    return ""


def _kai_stake_direction(item: ClassifiedItem) -> str:
    """Return a direction only when Hanwha/KAI buyer and target are explicit."""

    roles = item.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        buyers = _structured_role_party_values(roles, ("buyer",))
        targets = _structured_role_party_values(roles, ("target",))
        issuer = item.item.title.partition(" - ")[0].strip()
        if targets:
            if any(_is_kai_party(value) for value in targets) and (
                any(_is_hanwha_party(value) for value in buyers)
                or _is_hanwha_party(issuer)
            ):
                return "hanwha-to-kai"
            if any(_is_hanwha_party(value) for value in targets) and (
                any(_is_kai_party(value) for value in buyers)
                or _is_kai_party(issuer)
            ):
                return "kai-to-hanwha"

    title = item.item.title
    hanwha = r"한화(?:그룹|시스템|에어로스페이스|에어로)?"
    kai = r"(?:KAI|한국항공우주산업)"
    stake = r"(?:보유\s*)?(?:지분(?:율)?|주식|의결권)"
    action = r"(?:취득|인수|매입|매수|확보|확대|늘렸|늘려|늘린|돌파|초과|도달)"

    if re.search(
        rf"{hanwha}\s*[,，:]?\s*.{{0,10}}?{kai}\s*.{{0,12}}?"
        rf"{stake}.{{0,28}}?{action}",
        title,
        flags=re.IGNORECASE,
    ):
        return "hanwha-to-kai"
    if re.search(
        rf"{kai}\s*[,，:]?\s*.{{0,10}}?{hanwha}\s*.{{0,12}}?"
        rf"{stake}.{{0,28}}?{action}",
        title,
        flags=re.IGNORECASE,
    ):
        return "kai-to-hanwha"

    # Target-first Korean constructions put the buyer after the action:
    # ``KAI 지분 15.89% 확보한 한화``.
    if re.search(
        rf"{kai}\s*.{{0,8}}?{stake}.{{0,28}}?{action}"
        rf".{{0,12}}?{hanwha}",
        title,
        flags=re.IGNORECASE,
    ) or re.search(
        rf"{kai}\s*.{{0,8}}?{stake}.{{0,20}}?{hanwha}"
        rf"(?:가|측이|이)?\s*.{{0,10}}?{action}",
        title,
        flags=re.IGNORECASE,
    ):
        return "hanwha-to-kai"
    if re.search(
        rf"{hanwha}\s*.{{0,8}}?{stake}.{{0,28}}?{action}"
        rf".{{0,12}}?{kai}",
        title,
        flags=re.IGNORECASE,
    ) or re.search(
        rf"{hanwha}\s*.{{0,8}}?{stake}.{{0,20}}?{kai}"
        rf"(?:가|측이|이)?\s*.{{0,10}}?{action}",
        title,
        flags=re.IGNORECASE,
    ):
        return "kai-to-hanwha"
    return ""


def _structured_role_party_values(
    roles: dict[object, object],
    names: tuple[str, ...],
) -> list[str]:
    result: list[str] = []
    for name in names:
        values = roles.get(name) or []
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            result.extend(str(value) for value in values if str(value).strip())
    return result


def _is_hanwha_party(value: str) -> bool:
    normalized = _normalize(value)
    return normalized == "한화" or normalized.startswith(
        ("한화그룹", "한화시스템", "한화에어로")
    )


def _is_kai_party(value: str) -> bool:
    normalized = _normalize(value)
    return normalized == "kai" or normalized.startswith("한국항공우주산업")


def _kai_minority_stake_event_key(
    item: ClassifiedItem,
    normalized: str,
) -> str | None:
    """Keep Hanwha's KAI stake build-up separate from takeover speculation."""

    title = _normalize(item.item.title)
    if _kai_stake_direction(item) != "hanwha-to-kai":
        return None
    if "지분" not in normalized and "주식" not in normalized:
        return None

    has_concrete_stake = bool(
        re.search(
            r"(?:보유)?지분(?:율)?\d{1,5}(?:로)?"
            r"(?:확보|확대|초과|이상|넘|돌파|도달)",
            title,
        )
        or re.search(r"\d{1,2}(?:\.\d+)?%", item.item.title)
        or any(
            term in title
            for term in (
                "지분확대",
                "지분취득",
                "지분확보",
                "지분매입",
                "주식취득",
                "추가지분",
            )
        )
    )
    if not has_concrete_stake:
        return None

    speculative_control = "경영권인수" in title and any(
        term in title
        for term in ("사전작업", "포석", "관측", "해석", "가능성", "전망")
    )
    if (
        item.event_type == "minority_equity"
        or item.control_effect == "non_control"
        or speculative_control
    ):
        return "deal:kai|한화그룹|strategic-stake"
    return None


def _is_kai_sale_issue(
    normalized: str,
    *,
    item: ClassifiedItem | None = None,
) -> bool:
    has_kai = "kai" in normalized or "한국항공우주산업" in normalized
    if not has_kai:
        return False
    if item is not None and _kai_minority_stake_event_key(item, normalized):
        return False
    if (
        "전략적투자" in normalized
        and re.search(
            r"(?:경영권)?인수.{0,8}(?:안냐|아냐|아니다|아니야|아닌|아니라고)",
            normalized,
        )
    ):
        return False
    return any(
        term in normalized
        for term in (
            "인수전",
            "매각",
            "분할매각",
            "러브콜",
            "인수추진",
            "인수검토",
            "인수협상",
            "인수입찰",
            "인수계약",
            "인수설",
        )
    )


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
    return has_buyer and has_target and any(
        term in normalized for term in ["인수", "매각", "주식양수도", "주식양수", "지분", "acquisition"]
    )


def _is_daegu_department_store_sale_issue(normalized: str) -> bool:
    has_company = "대구백화점" in normalized or any(
        term in normalized
        for term in ["대백매각", "대백인수", "대백경영권", "대백새주인"]
    )
    return has_company and any(term in normalized for term in ["매각", "인수", "경영권", "새주인"])


def _is_numz_ai_funding_issue(normalized: str) -> bool:
    has_company = any(term in normalized for term in ["넘즈ai", "넘즈에이아이"])
    return has_company and any(term in normalized for term in ["투자유치", "투자를유치", "40억", "시드", "시리즈"])


def _is_everon_ipo_issue(normalized: str) -> bool:
    if "에버온" not in normalized:
        return False
    return any(term in normalized for term in ["ipo", "상장예비심사", "상장예심", "코스닥상장", "기업공개"])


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
    cleaned = clean_company_candidate(value)
    normalized = _normalize(cleaned)
    return bool(normalized) and normalized not in GENERIC_COMPANY_TOKENS and len(normalized) >= 2 and not _is_amount_like(normalized)


def _normalize(value: str) -> str:
    return compact_entity_text(value)


def _is_amount_like(normalized: str) -> bool:
    return bool(
        re.fullmatch(
            r"\d+(?:조\d+억|조|억|만)?(?:원|억원|조원|만원|달러)?"
            r"(?:대|가량|규모|에|으로)?",
            normalized,
        )
        or re.fullmatch(r"\d+(?:년|개월|월|일|분기)", normalized)
    )


def event_representative_sort_key(
    item: ClassifiedItem,
) -> tuple[bool, int, int, int, datetime]:
    """Prefer the most advanced current milestone within one event.

    News still outranks a supporting DART filing.  Within the same origin,
    however, a preferred-bidder selection must outrank an earlier bidder-entry
    or shortlist story even when the earlier article has a higher raw score.
    """

    origin_is_news, quality, score, published = representative_sort_key(item)
    return (
        origin_is_news,
        _transaction_progress_rank(item),
        quality,
        score,
        published,
    )


def sort_event_items_for_representative(
    items: Sequence[ClassifiedItem],
) -> list[ClassifiedItem]:
    """Return one event's items in lifecycle-aware representative order."""

    ordered = list(items)
    lifecycle_generations = _component_lifecycle_generations(ordered)
    ordered.sort(key=_component_item_order_key)
    ordered.sort(
        key=lambda item: (
            event_representative_sort_key(item)[0],
            lifecycle_generations[id(item)],
            *event_representative_sort_key(item)[1:],
        ),
        reverse=True,
    )
    if (
        any(item.event_type == "minority_equity" for item in ordered)
        and any(item.event_type == "startup_funding" for item in ordered)
        and is_linked_funding_cluster(ordered)
    ):
        ordered.sort(key=lambda item: item.event_type != "startup_funding")
    if any(item.item.metadata.get("_value_report_issuer") for item in ordered):
        ordered.sort(key=lambda item: bool(item.item.metadata.get("_value_report_issuer")))
    latest_correction = _latest_same_deal_dart_correction(ordered)
    if latest_correction is not None:
        ordered.remove(latest_correction)
        ordered.insert(0, latest_correction)
    return ordered


def _latest_same_deal_dart_correction(
    items: Sequence[ClassifiedItem],
) -> ClassifiedItem | None:
    """Prefer current corrected text only within one evidenced filing chain."""
    if not items or any(item.item.origin != "dart" for item in items):
        return None
    newest = max(items, key=event_item_chronology_key)
    if not newest.item.metadata.get("dart_is_correction"):
        return None
    issuer_families = {
        (
            _canonical_company_name(item.item.title.partition(" - ")[0]),
            _normalize(str(item.item.metadata.get("dart_report_family") or "")),
        )
        for item in items
    }
    if len(issuer_families) != 1 or not all(next(iter(issuer_families))):
        return None
    # Receipt linkage supports genuine term changes. Without that linkage,
    # require the target and dated lot to match, not merely the report name.
    anchors = {
        _dart_receipt_number(item, "dart_original_receipt_no")
        or ("" if item.item.metadata.get("dart_is_correction") else _dart_receipt_number(item))
        for item in items
    }
    if len(anchors) == 1 and "" not in anchors:
        return newest
    lots = set()
    for item in items:
        fields = item.item.metadata.get("transaction_material_fields") or {}
        target = _canonical_company_name(str(fields.get("target") or ""))
        shares = re.sub(r"[^\d]", "", str(fields.get("share_count") or ""))
        closing = re.sub(r"[^\d]", "", str(fields.get("closing_date") or ""))
        if not target or not shares or not closing:
            return None
        lots.add((target, shares, closing))
    return newest if len(lots) == 1 else None


def select_event_representative(
    items: Sequence[ClassifiedItem],
) -> ClassifiedItem:
    """Select the current representative without losing lifecycle resets."""

    ordered = sort_event_items_for_representative(items)
    if not ordered:
        raise ValueError("select_event_representative requires at least one item")
    return ordered[0]


def event_item_chronology_key(
    item: ClassifiedItem,
    fallback_index: int = 0,
) -> tuple[datetime, int, str, int]:
    """Order same-timestamp DART states by receipt sequence."""

    published = item.item.published_at
    if published is None:
        published = datetime.min.replace(tzinfo=timezone.utc)
    elif published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    else:
        published = published.astimezone(timezone.utc)

    receipt = ""
    if item.item.origin == "dart":
        metadata = (
            item.item.metadata
            if isinstance(item.item.metadata, dict)
            else {}
        )
        receipt = str(
            metadata.get("receipt_no")
            or metadata.get("rcept_no")
            or ""
        )
        if not receipt:
            match = re.search(
                r"(?:rcpNo|rcept_no)=(\d+)",
                item.item.url,
                flags=re.IGNORECASE,
            )
            if match:
                receipt = match.group(1)
        receipt = re.sub(r"\D", "", receipt).zfill(20)
    return published, int(item.item.origin == "dart"), receipt, fallback_index


def _transaction_progress_rank(item: ClassifiedItem) -> int:
    title = _normalize(item.item.title)
    if is_fund_closing_context(item.item.title):
        # A PE fund close is financing progress.  It must not outrank the
        # acquisition's signing or closing milestone just because both use
        # the word "closing".
        return 250
    # ``deal_status`` is derived from current-title evidence and can carry a
    # confirmed milestone even when the display headline uses the concise
    # wording "지분 ... 인수" rather than "인수 결정".  Without this floor, a
    # higher-quality but generic process article can remain the representative
    # after the transaction has been announced.
    status_floor = {
        "failed": 1000,
        "completed": 900,
        STATUS_REGULATORY_APPROVED: 850,
        "signed": 800,
        "announced": 775,
    }.get(item.deal_status, 0)
    if item.deal_status == "failed" and _headline_reports_current_deal_after_prior_failure(title):
        # "불발 석달 만에 새 주인" and "무산 후 ... 매각" describe a
        # newly signed transaction while recapping the prior buyer's failed
        # attempt.  Do not let that historical word outrank the current
        # contract article inside the consolidated event.
        status_floor = 775
    if any(_normalize(term) in title for term in DEAL_DENIAL_HEADLINE_TERMS):
        # A current company denial or no-final-decision statement supersedes
        # the initial sale-review rumor, but must remain below a later bid,
        # signed agreement, or closing milestone.
        status_floor = max(status_floor, 350)
    ranks: tuple[tuple[int, tuple[str, ...]], ...] = (
        (
            1000,
            (
                "합병취소",
                "거래취소",
                "계약취소",
                "인수철회",
                "매각철회",
                "합병철회",
                "거래무산",
                "협상결렬",
                "부인사실발생",
            ),
        ),
        (
            900,
            (
                "거래종결",
                "인수완료",
                "매각완료",
                "잔금완납",
                "대금완납",
                "클로징",
            ),
        ),
        (
            800,
            (
                "본계약체결",
                "계약체결",
                "인수계약",
                "매각계약",
                "주식양수도계약",
                "합병결정",
            ),
        ),
        (
            750,
            (
                "인수재추진",
                "매각재추진",
                "합병재추진",
                "거래재개",
                "협상재개",
                "입찰재개",
                "매각절차재개",
                "인수전재개",
            ),
        ),
        (700, ("우선협상대상자", "우협선정", "우선협상자선정")),
        (600, ("본입찰",)),
        (500, ("숏리스트",)),
        (450, ("예비입찰",)),
        (400, ("실사착수", "본실사", "실사돌입")),
        (300, ("인수추진", "매각추진", "인수검토", "매각검토")),
    )
    for rank, terms in ranks:
        if any(term in title for term in terms):
            return max(rank, status_floor)
    return status_floor


def _headline_reports_current_deal_after_prior_failure(normalized_title: str) -> bool:
    has_prior_failure = any(
        term in normalized_title
        for term in ("불발", "무산후", "계약깨지", "협상결렬후")
    )
    has_current_success = any(
        term in normalized_title
        for term in (
            "새주인찾",
            "본계약체결",
            "본계약완료",
            "매각성사",
            "인수성사",
            "매각대금확보",
        )
    )
    return has_prior_failure and has_current_success


def _component_lifecycle_generations(
    items: Sequence[ClassifiedItem],
) -> dict[int, int]:
    """Keep a restarted deal from being represented by its prior failure.

    Milestone rank is useful inside one lifecycle, but it cannot express a
    state transition such as cancellation -> restart -> completion.  Assign a
    later generation only when a headline has an explicit terminal or restart
    state; ordinary follow-up coverage therefore cannot displace a stronger
    milestone merely because it was published later.
    """

    ordered = sorted(
        enumerate(items),
        key=lambda pair: (
            event_item_chronology_key(pair[1], pair[0]),
            _component_item_order_key(pair[1]),
        ),
    )
    generation = 0
    terminal_state = ""
    result: dict[int, int] = {}
    for _index, item in ordered:
        marker = _transaction_lifecycle_marker(item)
        if marker == "failure-rebutted":
            if terminal_state == "failed":
                generation += 1
                terminal_state = ""
        elif marker == "restart":
            if terminal_state:
                generation += 1
            terminal_state = ""
        elif marker in {"failed", "completed"}:
            if terminal_state and terminal_state != marker:
                generation += 1
            terminal_state = marker
        result[id(item)] = generation
    return result


def _transaction_lifecycle_marker(item: ClassifiedItem) -> str:
    if item.item.origin != "dart" and is_deal_failure_rebuttal(item.item.title):
        return "failure-rebutted"
    title = _normalize(item.item.title)
    if item.deal_status == "completed":
        return "completed"
    if item.deal_status == "failed":
        return "failed"
    if any(
        term in title
        for term in (
            "인수재추진",
            "매각재추진",
            "합병재추진",
            "다시인수추진",
            "다시매각추진",
            "거래재개",
            "협상재개",
            "입찰재개",
            "매각절차재개",
            "인수전재개",
        )
    ):
        return "restart"
    if any(
        term in title
        for term in (
            "거래종결",
            "인수완료",
            "매각완료",
            "잔금완납",
            "대금완납",
            "클로징완료",
        )
    ):
        return "completed"
    if any(
        term in title
        for term in (
            "합병취소",
            "거래취소",
            "계약취소",
            "인수철회",
            "매각철회",
            "합병철회",
            "거래무산",
            "협상결렬",
            "부인사실발생",
        )
    ):
        return "failed"
    return ""


def _component_item_order_key(item: ClassifiedItem) -> tuple[str, str, str]:
    return (
        item.item.url.strip().lower(),
        _normalize(item.item.title),
        item.item.origin.lower(),
    )
