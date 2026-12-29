from __future__ import annotations

from newsclipper.editorial_updates import disclosed_family_gift, supervision_topic

from newsclipper import regex as re
from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from dataclasses import dataclass
from datetime import date, timedelta, timezone
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from newsclipper.non_transaction import funding_background_reason
from newsclipper.event_semantics import (
    acquisition_payment_completed,
    current_combination_approval,
    is_merger_remedy_supervision_reform,
    spac_merger_vote_passed,
    completed_spac_milestones,
    has_ambiguous_rejected_bid_and_tender,
    is_funding_program_cumulative_result,
    is_operating_contract,
    is_investment_fund_raising,
    is_named_acquisition_financing_headline,
    is_investment_recommendation_article,
    is_business_dispute_without_current_deal,
    is_unconfirmed_transaction_headline,
    is_owner_stake_tender_offer,
    is_self_tender_offer,
    is_transaction_education_event,
)

from newsclipper.dart_reports import is_transaction_cancellation_report
from newsclipper.company_extractor import (
    business_unit_transaction_evidence,
    headline_personnel_change_subject,
    headline_primary_transaction_clause,
    headline_primary_transaction_target,
    parent_absorption_parties,
    ownership_statistics_evidence,
    portfolio_finance_rebuttal_evidence,
    scoped_asset_transaction_evidence,
    shareholder_engagement_evidence,
    largest_shareholder_change_parties,
    personal_share_disposal_parties,
    disclosed_holder_sale,
    explicit_funding_recipient,
    acquisition_participation_evidence,
    voting_cap_subscription_evidence,
    paid_new_share_owner_evidence,
)
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.geography_evidence import korean_transaction_target_operations, validated_geography_parties, validated_geography_subjects, transaction_asset_location, transaction_geography_headline
from newsclipper.transaction_evidence import (
    is_deal_failure_rebuttal,
    current_action_after_background,
    current_disposal_parties,
    confirmed_contract_clauses,
    failure_is_transaction_outcome,
    has_only_conditional_failure,
    headline_is_operational_investment,
    is_project_finance_fundraising,
    is_support_selection_with_past_funding,
    is_bidder_withdrawal,
    is_fundraising_process_headline,
)


EVENT_MNA = "mna"
EVENT_MINORITY_EQUITY = "minority_equity"
EVENT_STARTUP_FUNDING = "startup_funding"
EVENT_IPO = "ipo"
EVENT_GOVERNANCE = "governance"
EVENT_MARKET_INSIGHT = "market_insight"
EVENT_NON_DEAL = "non_deal"
EVENT_REVIEW = "review"
EVENT_UNKNOWN = "unknown"

STATUS_RUMOR = "rumor"
STATUS_REVIEW = "review"
STATUS_PROCESS = "process"
STATUS_SIGNED = "signed"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_ANNOUNCED = "announced"
STATUS_REGULATORY = "regulatory_review"
STATUS_REGULATORY_APPROVED = "regulatory_approved"
COMBINATION_APPROVAL_STAGE = "기업결합 승인"
STATUS_UNKNOWN = "unknown"

CONTROL_TRANSFER = "control_transfer"
CONTROL_BUSINESS_TRANSFER = "business_transfer"
CONTROL_JOINT = "joint_control"
CONTROL_NON_CONTROL = "non_control"
CONTROL_INTERNAL_REORGANIZATION = "internal_reorganization"
CONTROL_UNKNOWN = "unknown"

INVESTOR_CORPORATE = "corporate"
INVESTOR_PE = "pe"
INVESTOR_VC = "vc"
INVESTOR_CVC = "cvc"
INVESTOR_UNKNOWN = "unknown"

GEO_DOMESTIC = "domestic"
GEO_INBOUND = "inbound"
GEO_OUTBOUND = "outbound"
GEO_CROSS_BORDER = "cross_border"
GEO_KOREA_RELATED = "korea_related"
GEO_FOREIGN = "foreign"
GEO_UNKNOWN = "unknown"

ROLE_TRANSACTION = "transaction"
ROLE_STATUS_UPDATE = "status_update"
ROLE_REGULATORY = "regulatory"
ROLE_FILING = "filing"
ROLE_REACTION = "reaction"
ROLE_ANALYSIS = "analysis"
ROLE_ROUNDUP = "roundup"
ROLE_POLICY = "policy"
ROLE_SERVICE = "service"
ROLE_UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class EditorialTaxonomy:
    event_type: str
    deal_status: str
    control_effect: str
    investor_type: str
    geography: str
    story_role: str


IPO_MILESTONE_PATTERNS = (
    r"기술성\s*평가(?:를)?\s*(?:승인|통과)",
    r"상장\s*(?:예비심사|예심)(?:\s*(?:신청|청구|승인|통과))?",
    r"증권신고서\s*(?:제출|정정|효력)",
    r"(?:공모주\s*)?청약\s*(?:돌입|시작|마감|예정)",
    r"(?:코스닥|코스피)\s*(?:재)?상장",
    r"(?:나스닥|nyse|뉴욕증권거래소)\s*(?:재)?상장"
    r"(?:\s*(?:신청|추진|예정|완료))?",
    r"상장\s*(?:철회|취하|승인|완료)",
    r"공모가\s*(?:확정|결정)",
    r"수요예측\s*(?:돌입|시작|마감|결과)",
    r"(?:ipo|기업공개)\s*(?:절차\s*)?(?:착수|개시|본격화|추진)",
    r"(?:스팩|spac)\s*합병",
    r"(?:스팩|spac)[가-힣a-z0-9]*\s*\d*\s*호(?:와|과)?\s*합병"
    r"(?:\s*(?:예비심사|예심|청구|신청|승인|결정|계약|상장|추진))?",
)
FUNDING_TERMS = (
    "투자유치",
    "투자 유치",
    "투자를 유치",
    "투자받",
    "시리즈a",
    "시리즈 a",
    "시리즈b",
    "시리즈 b",
    "시리즈c",
    "시리즈 c",
    "시리즈d",
    "시리즈 d",
    "시리즈e",
    "시리즈 e",
    "프리a",
    "프리 a",
    "시드 투자",
    "프리ipo",
    "프리 ipo",
    "pre-ipo",
    "자금조달",
    "자금 조달",
    "펀딩",
)
STARTUP_FUNDING_CONTEXT_TERMS = (
    "스타트업",
    "벤처기업",
    "벤처 기업",
    "신생기업",
    "신생 기업",
    "창업기업",
    "창업 기업",
    "초기기업",
    "초기 기업",
    "스케일업",
    "유니콘",
    "ai 모델 개발",
    "벤처캐피탈",
    "액셀러레이터",
    "창업투자",
    "벤처스",
)
STARTUP_FUNDING_ROUND_TERMS = (
    "시리즈",
    "series",
    "프리a",
    "프리 a",
    "pre-a",
    "시드",
    "seed",
    "프리ipo",
    "프리 ipo",
    "pre-ipo",
    "라운드",
    "round",
    "브릿지",
    "브리지",
)
MATURE_CORPORATE_INVESTEE_TERMS = (
    "네이버",
    "카카오",
    "삼성",
    "현대",
    "롯데",
    "한화",
    "포스코",
    "lg",
)
NON_EQUITY_FUNDING_TERMS = (
    "회사채",
    "채권 발행",
    "은행 대출",
    "대출",
    "차입",
    "pf",
    "프로젝트파이낸싱",
    "유상증자",
    "전환사채",
    "cb",
    "신주인수권부사채",
    "bw",
)
MINORITY_EQUITY_HEADLINE_TERMS = (
    "전략적 지분 투자",
    "전략적 지분투자",
    "지분 투자",
    "지분투자",
    "소수지분",
    "소수 지분",
    "지분 취득",
    "지분 인수",
    "주식 취득",
    "출자 결정",
    "추가 지분",
)
CONTROL_TRANSFER_TERMS = (
    "경영권 인수",
    "경영권 매각",
    "경영권 이전",
    "경영권 양수도",
    "최대주주 변경",
    "최대주주변경",
    "주식양수도",
    "지분 전량 인수",
    "지분 전량 매각",
    "보유 지분 전량",
    "자진상장폐지",
    "자진 상장폐지",
)
NO_CONTROL_TERMS = (
    "경영권 변동은 없",
    "경영권 변동 없",
    "경영권 이전은 없",
    "경영권 이전 없",
    "경영권과 무관",
    "경영권 목적이 아니",
    "소수지분",
    "소수 지분",
)
JOINT_CONTROL_TERMS = (
    "공동 지배",
    "공동지배",
    "공동 경영",
    "공동경영",
    "이사회 과반",
    "경영권 공동",
)
BUSINESS_TRANSFER_TERMS = (
    "사업 인수",
    "사업부 인수",
    "사업부문 인수",
    "영업부문 인수",
    "사업부 매각",
    "사업부문 매각",
    "사업부 넘긴다",
    "사업부를 넘긴다",
    "사업부문 넘긴다",
    "사업부문을 넘긴다",
    "사업 양수도",
    "포괄양수도",
    "포괄 양수도",
    "영업양수도",
    "영업 양수도",
    "영업양수",
    "영업 양수",
    "영업양도",
    "영업 양도",
)

KOREAN_PARTY_TERMS = (
    # Exact Korean legal entities verified from their official company profile
    # and Korea Institute of Fusion Energy's participating-company directory:
    # https://premierpartners.co.kr/kr/about-premier-partners/
    # https://www.ace4u.kr/sub0710/fcompanyfull/download/id/934/type/etc
    # The ambiguous shorthand '프리미어' is deliberately not a country alias.
    "프리미어파트너스",
    "삼영검사엔지니어링",
    # Named transaction party in the November 26 briefing, documented by the
    # company as a Korean enterprise selected in the 2024 national program.
    # https://yjsys.co.kr/company/history.php
    "유정시스템",
    # The company's own footer identifies the Korean legal entity and Seoul
    # address: https://hectohealthcare.com/career/welfare?mkey=43
    "헥토헬스케어",
    "헥토헬스",
    "삼성",
    "sk",
    "현대",
    "롯데",
    "한국타이어",
    "한국앤컴퍼니",
    "롯데렌탈",
    "sk렌터카",
    "디앤티",
    "이음pe",
    "제네시스pe",
    "한화",
    "kcc",
    "kg",
    "네이버",
    "cj제일제당",
    "lg생활건강",
    "lg생건",
    "대호에이엘",
    "hmm",
    "kdb생명",
    "산업은행",
    # A statutory Korean cooperative (새마을금고법) and its subsidiary;
    # 12/02 "새마을금고, 시몬느운용 인수 검토…MG캐피탈 실사 진행".
    "새마을금고",
    "mg캐피탈",
    "수협은행",
    "sh수협은행",
    "수협銀",
    "상상인증권",
    "롯데카드",
    "대양금속",
    "크라우드웍스",
    "오너브",
    "토스",
    "토스페이먼츠",
    "비바리퍼블리카",
    "센트로이드",
    "카카오",
    "두나무",
    "신한",
    "하나금융",
    "하나은행",
    "db손보",
    "db손해보험",
    "청호나이스",
    "동아",
    "위메이드",
    "하이브",
    "가비아",
    "에스앤아이",
    "s&i",
    "동하메디칼",
    "알에프메디컬",
    "스틱인베스트먼트",
    "대선조선",
    "sb선보",
    "에스비선보",
    "화승인더스트리",
    "bnk",
    "jb금융",
    "jb 금융",
    "에이엔피",
    "anp",
    "대백",
    "대구백화점",
    "세경인베스트",
    "이지스운용",
    "이지스자산운용",
    "두산타워",
    "제노헬릭스",
    "에스벤처스",
    "로바이",
    "한투ac",
    "한국투자액셀러레이터",
    "한진칼",
    "골프존홀딩스",
    "골프존",
    "케이스톤파트너스",
    "케이스톤",
    "핌즈",
    # Domestic parties recovered from the Aug. 20 live candidate audit.
    # Exact names are preferable to treating every Hangul company as Korean.
    "원마운트",
    "리딩자산운용",
    "성원에너텍",
    "유일에너테크",
    "비욘드뮤직",
    "프랙시스캐피탈",
    "에스에스알",
    "지란지교에스앤씨",
    "방림",
    "노앤파트너스",
    "sgc그린파워",
    "구다이글로벌",
    "토리든",
    "엠아이디",
    "시지바이오",
    "cgbio",
    "h&q",
    "hnq",
    "신세계",
    "이마트",
    "ssg닷컴",
    "ssgcom",
    "쓱닷컴",
    # Verified domestic parties recovered from the Aug. 21 live replay.
    "호산인베스트먼트",
    "채운패키지",
    "대신pe",
    "대신피이",
    "유니드",
    "넥스플러스",
    "교보생명",
    "악사손보",
    "악사손해보험",
    "유틸렉스",
    "태광산업",
    "케이조선",
    "바임",
    "쥬베룩",
    "ns홈쇼핑",
    "홈플러스",
    "하림그룹",
    "코오롱",
    "코오롱인더스트리",
    "예별손보",
    "예별손해보험",
    "참존",
    "대한항공",
    "대한항공씨앤디서비스",
    "에스디바이오",
    "에스디바이오센서",
    "sd바이오",
    "sd바이오센서",
    "아스타",
    "에넥스",
    "에넥스미래성장조합",
    "jtbc",
    "메테우스자산운용",
    "메테우스",
    "버킷스튜디오",
    "배민",
    "배달의민족",
    "본촌",
    "bonchon",
    "vig파트너스",
    "율곡",
    "맘스터치",
    "이엠앤아이",
    "리클",
    "한국투자금융지주",
    "카디프생명",
    "노랑통닭",
    "노랑푸드",
    "에이치라인해운",
    "sw해운",
    "포스코인터내셔널",
    "포스코dx",
    "페트리코",
    "커피베이",
    "kb국민은행",
    "이노피아테크",
    # Verified Korean issuer (DART corp_code 01081844). Keep this exact-party
    # recovery narrow instead of inferring that every Hangul company is Korean.
    "아인스스카이",
    "gs칼텍스",
    "stx엔진",
    "유암코",
    "우리은행",
    "우리銀",
    "케이뱅크",
    "케뱅",
    "고려아연",
    "영풍",
    "dl그룹",
    "dl케미칼",
    "글랜우드pe",
    "글랜우드",
    "한앤컴퍼니",
    "한앤코",
    "한국전력",
    "국내",
    "한국",
    "코스피",
    "코스닥",
)
FOREIGN_ACTOR_TERMS = (
    # TROOPS 2025 Form 20-F (filed 2026): principal executive office Hong Kong.
    # https://www.sec.gov/Archives/edgar/data/1412095/000110465926052000/troo-20251231x20f.htm
    "troops",
    "트룹스",
    "파라마운트",
    "paramount",
    "워너브라더스",
    "워너브러더스",
    "warner bros",
    "warner brothers",
    "캐노피우스",
    "canopius",
    "카리플렉스",
    "cariflex",
    "미스트랄",
    "mistral ai",
    "웨스팅하우스",
    "westinghouse",
    "알리바바",
    "alibaba",
    "블랙스톤",
    "blackstone",
    "칼라일",
    "carlyle",
    "맥쿼리",
    "macquarie",
    "소프트뱅크",
    "softbank",
    "엔비디아",
    "nvidia",
    "페이워드",
    "payward",
    "크라켄",
    "kraken",
    "매직랩스",
    "magic labs",
    "우버",
    "uber",
    "딜리버리히어로",
    "delivery hero",
    "스트라이프",
    "stripe",
    "오픈라우터",
    "openrouter",
    "sap",
    "페이팔",
    "paypal",
    "세븐앤아이",
    "seven & i",
    "tpg",
    "엘맥스",
    "lmax",
    "b2c2",
    "트랜스다임",
    "transdigm",
    "kkr",
    "dcc에너지",
    "dcc energy",
    "마크 큐번",
    "아르젠엑스",
    "argenx",
    "포르테 바이오사이언스",
    "forte biosciences",
    "fifa",
    "uefa",
    "테일러메이드",
    "taylormade",
    "공차",
    "gong cha",
    "ta어소시에이츠",
    "사이에라",
    "cyera",
    "오아시스 시큐리티",
    "oasis security",
    "키옥시아",
    "kioxia",
    "도시바메모리",
    "toshiba memory",
    "해시키",
    "hashkey",
    "에이펙스",
    "apex",
    "터톤캐피탈",
    "terton capital",
    "오피모빌리티",
    "opmobility",
    "마이너그룹",
    "minor group",
    "오스탈usa",
    "오스탈 usa",
    "austalusa",
    "austal usa",
    "스페이스x",
    "spacex",
    "코그니션",
    "cognition",
    "버투",
    "virtu",
    "에이본",
    "avon",
)
FOREIGN_CONTEXT_TERMS = (
    "미국",
    "美",
    "일본",
    "日",
    "독일",
    "獨",
    "스위스",
    "폴란드",
    "유럽",
    "영국",
    "英",
    "프랑스",
    "태국",
    "베트남",
    "인도",
    "싱가포르",
    "홍콩",
    "중국",
    "中",
    "사우디",
    "사우디아라비아",
    "중동",
    "북미",
    "외국계",
)


def infer_editorial_taxonomy(item: NewsItem, stage: str) -> EditorialTaxonomy:
    if item.origin != "dart" and governance_feature(item.title):
        return EditorialTaxonomy(EVENT_GOVERNANCE, STATUS_UNKNOWN, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_ANALYSIS)
    if item.origin != "dart" and current_combination_approval(item.title, item.raw_snippet):
        return EditorialTaxonomy(EVENT_MNA, STATUS_REGULATORY_APPROVED, infer_control_effect(item.title),
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_REGULATORY)
    # A dispute over the fairness of a historical sale is governance
    # coverage. Keep fresh bids, contracts and cancellations on the deal path.
    if (item.origin != "dart"
            and re.search(r"매각.{0,18}(?:공방|적정성\s*논란)", item.title)
            and re.search(r"경영권\s*분쟁|주주\s*간\s*분쟁|배임\s*의혹", item.raw_snippet)
            and not re.search(r"매각\s*(?:추진|재개|철회|무산|완료|공고)|계약\s*체결|입찰|우선\s*협상", item.title)):
        return EditorialTaxonomy(EVENT_GOVERNANCE, STATUS_UNKNOWN, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_ANALYSIS)
    if item.origin != "dart" and is_tender_practice_commentary(item.title, item.raw_snippet):
        return EditorialTaxonomy(EVENT_MARKET_INSIGHT, STATUS_UNKNOWN, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_ANALYSIS)
    if merger_closing_clause(item):
        return EditorialTaxonomy(EVENT_MNA, STATUS_COMPLETED, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_TRANSACTION)
    if exchange := item.metadata.get("_exchange_update"):
        return EditorialTaxonomy(
            EVENT_MNA, STATUS_PROCESS,
            CONTROL_INTERNAL_REORGANIZATION if exchange["internal"] else CONTROL_UNKNOWN,
            INVESTOR_UNKNOWN, infer_geography(item), ROLE_FILING if item.origin == "dart" else ROLE_STATUS_UPDATE,
        )
    if item.origin != "dart" and supervision_topic(item.title, item.raw_snippet):
        return EditorialTaxonomy(EVENT_GOVERNANCE, STATUS_REGULATORY, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, GEO_DOMESTIC, ROLE_REGULATORY)
    if item.origin != "dart" and disclosed_family_gift(item.title, item.raw_snippet):
        return EditorialTaxonomy(EVENT_GOVERNANCE, STATUS_ANNOUNCED, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_STATUS_UPDATE)
    if item.origin != "dart" and (inquiry := acquisition_inquiry_evidence(item.title, item.raw_snippet)):
        if inquiry["role"] == "recap":
            return EditorialTaxonomy(EVENT_NON_DEAL, STATUS_UNKNOWN, CONTROL_UNKNOWN,
                                     INVESTOR_UNKNOWN, infer_geography(item), ROLE_ANALYSIS)
        if inquiry["role"] == "analysis":
            return EditorialTaxonomy(EVENT_MARKET_INSIGHT, STATUS_UNKNOWN, CONTROL_UNKNOWN,
                                     INVESTOR_UNKNOWN, infer_geography(item), ROLE_ANALYSIS)
        return EditorialTaxonomy(EVENT_MNA, STATUS_REVIEW, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_TRANSACTION)
    if item.origin != "dart" and disclosed_holder_sale(item.title, item.raw_snippet):
        return EditorialTaxonomy(EVENT_MNA, STATUS_SIGNED, CONTROL_TRANSFER,
                                 infer_investor_type(item.title), infer_geography(item), ROLE_TRANSACTION)
    if item.origin != "dart" and current_disposal_parties(item.title):
        return EditorialTaxonomy(EVENT_MINORITY_EQUITY, STATUS_ANNOUNCED, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_TRANSACTION)
    if item.metadata.get("corporate_equity_review"):
        return EditorialTaxonomy(EVENT_MINORITY_EQUITY, STATUS_REVIEW, CONTROL_UNKNOWN,
                                 INVESTOR_UNKNOWN, infer_geography(item), ROLE_STATUS_UPDATE)
    title = _compact(current_buyout_after_ipo_withdrawal(item.title) or headline_primary_transaction_clause(item.title))
    snippet = _compact(_transaction_local_snippet(item))
    story_role = infer_story_role(item, stage)
    # The headline describes the current article event. Search snippets often
    # contain a prior or comparison transaction, so a concrete headline fact
    # must not be overwritten by a stronger-looking background phrase.
    control_effect = (
        CONTROL_NON_CONTROL
        if (
            is_non_control_capital_restructuring(item.title, item.raw_snippet)
            or bool(acquisition_participation_evidence(item.title, item.raw_snippet))
            or _is_full_exit_of_disclosed_minority_holding(
                item.title,
                item.raw_snippet,
            )
        )
        else _structured_control_effect(item)
    )
    if control_effect == CONTROL_UNKNOWN:
        control_effect = infer_control_effect(title)
    unconfirmed_transaction = is_unconfirmed_transaction_headline(item.title)
    if (control_effect == CONTROL_UNKNOWN and not has_transaction_rumor_expression(title)
            and not unconfirmed_transaction
            and not _is_partial_share_disposal(title)
            and not is_acquisition_investment_participation(title, snippet)):
        control_effect = infer_control_effect(_stake_comparison_removed(item.title, snippet))
    if (
        item.origin != "dart"
        and control_effect in {CONTROL_UNKNOWN, CONTROL_BUSINESS_TRANSFER}
        and (is_explicit_internal_business_transfer(item.title, item.raw_snippet)
             or has_current_named_internal_merger(item))
    ):
        control_effect = CONTROL_INTERNAL_REORGANIZATION
    if item.origin != "dart" and _is_existing_direct_stake_increase(title, snippet):
        # An increase in the buyer's direct holding does not establish a
        # change of ultimate control. Group ownership is only asserted when
        # the evidence explicitly says it remains with the same controller.
        control_effect = (
            CONTROL_INTERNAL_REORGANIZATION
            if (
                _has_explicit_continuing_group_control(snippet)
                or any(
                    re.match(r"\s*(?:이번|이)\s*(?:거래|인수|지분\s*인수)", clause)
                    and _has_explicit_continuing_group_control(clause)
                    for clause in re.split(r"(?<=[.!?])\s+|\n+", item.raw_snippet)
                )
            )
            else CONTROL_UNKNOWN
        )
    if item.origin != "dart" and largest_shareholder_change_parties(item.title, item.raw_snippet):
        # Being the largest holder does not by itself prove control. A
        # shareholder-rank result needs an explicit control fact or majority
        # holding before it can become a takeover rather than governance.
        percentages = _ownership_percentages(title)
        explicit_control = re.search(r"경영권\s*(?:인수|확보|취득|이전|양수도)|공동\s*지배", title + " " + snippet)
        if has_current_owner_result_control_denial(item.title, item.raw_snippet):
            control_effect = CONTROL_NON_CONTROL
        elif not explicit_control and not (percentages and max(percentages) > 50):
            control_effect = CONTROL_NON_CONTROL if percentages else CONTROL_UNKNOWN
    if item.origin != "dart" and is_self_tender_shareholder_disposal(item.title, item.raw_snippet):
        control_effect = CONTROL_NON_CONTROL
    event_type = infer_event_type(
        item,
        stage,
        story_role=story_role,
        control_effect=control_effect,
    )
    if item.origin != "dart" and (
        is_owner_stake_tender_offer(item.title, item.raw_snippet)
        or is_self_tender_offer(item.title, item.raw_snippet)
        or has_ambiguous_rejected_bid_and_tender(item.title, item.raw_snippet)
    ):
        # A personal stake increase and an issuer buyback do not establish an
        # external control transfer. Do not inherit one from another clause.
        control_effect = CONTROL_UNKNOWN
    if event_type == EVENT_MARKET_INSIGHT or (
        event_type == EVENT_GOVERNANCE
        and (story_role == ROLE_ANALYSIS or is_transaction_enforcement_coverage(item.title, item.raw_snippet))
    ):
        deal_status = STATUS_UNKNOWN
        if control_effect != CONTROL_INTERNAL_REORGANIZATION:
            control_effect = CONTROL_UNKNOWN
        investor_type = INVESTOR_UNKNOWN
    else:
        deal_status = infer_deal_status(title, stage)
        if has_terminated_spa_after_application_withdrawal(item):
            deal_status = STATUS_FAILED
        if has_partial_transaction_completion(item):
            deal_status = STATUS_PROCESS
        if is_future_transaction_completion(item) and not failure_is_transaction_outcome(title):
            deal_status = STATUS_SIGNED if has_current_contract_assertion(item) else STATUS_PROCESS
        if is_bidder_withdrawal(title):
            deal_status = STATUS_FAILED
            control_effect = infer_control_effect(title)
        investor_type = infer_investor_type(current_event_evidence_text(item))
    if event_type == EVENT_NON_DEAL:
        deal_status = STATUS_UNKNOWN
        control_effect = CONTROL_UNKNOWN
    elif item.origin != "dart" and voting_cap_subscription_evidence(item.title, item.raw_snippet):
        deal_status = STATUS_ANNOUNCED
        control_effect = CONTROL_UNKNOWN
    elif item.origin != "dart" and is_self_tender_offer(item.title, item.raw_snippet):
        deal_status = _owner_tender_status(item.title)
        control_effect = CONTROL_NON_CONTROL
    elif item.origin != "dart" and has_ambiguous_rejected_bid_and_tender(item.title, item.raw_snippet):
        deal_status = STATUS_REVIEW
    elif item.origin != "dart" and is_owner_stake_tender_offer(item.title, item.raw_snippet):
        deal_status = _owner_tender_status(item.title)
    elif item.origin != "dart" and unconfirmed_transaction:
        deal_status = STATUS_REVIEW
    elif item.origin != "dart" and is_existing_subsidiary_stake_increase(item.title, item.raw_snippet):
        # The parent's separate sale process is background to this holding
        # increase. It provides neither control transfer nor a failure stage.
        current_title = item.title.split(",", 1)[-1]
        current_status = infer_deal_status(current_title, "")
        deal_status = (
            current_status
            if current_status in {STATUS_SIGNED, STATUS_COMPLETED, STATUS_FAILED}
            else STATUS_ANNOUNCED
        )
    if item.origin != "dart" and (tender_context := tender_offer_claim_context(item.title, item.raw_snippet)):
        deal_status = "denied" if tender_context == "denied" else STATUS_REVIEW
        control_effect = CONTROL_UNKNOWN
        investor_type = INVESTOR_UNKNOWN
    elif item.origin != "dart" and is_current_property_acquisition_announcement(item.title):
        # A retrospective auction paragraph does not change the headline's
        # present acquisition announcement back into preferred-bidder selection.
        # An announcement alone also does not prove that closing has happened.
        headline_status = infer_deal_status(item.title, "")
        deal_status = headline_status if headline_status in {STATUS_SIGNED, STATUS_COMPLETED, STATUS_FAILED} else STATUS_ANNOUNCED
        if deal_status == STATUS_ANNOUNCED and has_reported_property_closing(item):
            deal_status = STATUS_COMPLETED
    elif item.origin != "dart" and is_personal_liquidity_share_sale(item.title, item.raw_snippet):
        # Personal disposal is separate from another group's buyout, IPO or
        # personnel news in the snippet. Retained control/PRS does not erase
        # an explicit current closing in the headline.
        deal_status = infer_deal_status(item.title, "진행 중 딜/매각설")
        if not is_tentative_transaction_milestone(item.title) and re.search(
            r"(?:매각|처분)\s*(?:끝냈|마쳤|했다|완료|종결)|팔았다", item.title,
        ):
            deal_status = STATUS_COMPLETED
        control_effect = CONTROL_NON_CONTROL if re.search(
            r"(?:최대주주|경영권|지배력|지배권).{0,15}(?:유지|변동\s*없|영향\s*없)",
            item.title + " " + item.raw_snippet,
        ) else CONTROL_UNKNOWN
    return EditorialTaxonomy(
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        investor_type=investor_type,
        geography=infer_geography(item),
        story_role=story_role,
    )


def _owner_tender_status(title: str) -> str:
    dense = re.sub(r"\s+", "", title)
    if re.search(r"공개매수(?:를|가|에)?(?:실패|철회|취소|무산)(?!가능|우려|위험|전망|검토|하나|되나|할까|될까|하면|되면)", dense):
        return STATUS_FAILED
    if re.search(r"공개매수(?:를|가|에)?(?:완료|성공)(?!예정|시|하면|할|가능|전망|목표)", dense):
        return STATUS_COMPLETED
    return STATUS_PROCESS


def effective_event_type(item: ClassifiedItem) -> str:
    if item.event_type and item.event_type != EVENT_UNKNOWN:
        return item.event_type
    return infer_editorial_taxonomy(item.item, item.stage).event_type


def effective_story_role(item: ClassifiedItem) -> str:
    if item.story_role and item.story_role != ROLE_UNKNOWN:
        return item.story_role
    return infer_editorial_taxonomy(item.item, item.stage).story_role


def effective_geography(item: ClassifiedItem) -> str:
    verified = verified_transaction_geography(item.item)
    if verified:
        return verified
    if item.geography == GEO_KOREA_RELATED:
        # This new classification requires evidence, not a caller-supplied label.
        return GEO_UNKNOWN
    if item.geography and item.geography != GEO_UNKNOWN:
        return item.geography
    return infer_geography(item.item)


def infer_event_type(
    item: NewsItem,
    stage: str,
    *,
    story_role: str,
    control_effect: str,
) -> str:
    text = _compact(f"{item.title} {item.raw_snippet}")
    if item.origin != "dart":
        if is_incidental_governance_content(item.title, item.raw_snippet):
            return EVENT_NON_DEAL
        if (is_underwriting_or_acquisition_support(item.title, item.raw_snippet)
                or is_partnership_after_past_bid(item.title, item.raw_snippet)):
            return EVENT_NON_DEAL
        if spac_merger_vote_passed(item.title, item.raw_snippet) or completed_spac_milestones(item.title, item.raw_snippet):
            return EVENT_IPO
        if is_funded_largest_holder_change(item.title, item.raw_snippet):
            return EVENT_MNA if control_effect in {CONTROL_TRANSFER, CONTROL_JOINT} else EVENT_GOVERNANCE
        if is_operating_contract(item.title, item.raw_snippet):
            return EVENT_NON_DEAL
        if is_retrospective_business_profile(item.title) or is_public_investment_promotion(item.title, item.raw_snippet):
            return EVENT_NON_DEAL
        if is_governance_deal_history_analysis(item.title, item.raw_snippet):
            return EVENT_MARKET_INSIGHT
        if is_portfolio_transaction_impact_analysis(item.title, item.raw_snippet):
            return EVENT_MARKET_INSIGHT
        if is_acquisition_outcome_review(item.title, item.raw_snippet):
            return EVENT_MARKET_INSIGHT
        if is_personal_liquidity_share_sale(item.title, item.raw_snippet) or is_self_tender_shareholder_disposal(item.title, item.raw_snippet):
            return EVENT_GOVERNANCE
        if (re.search(r"승계|오너\s*일가|[234][·ㆍ][345]세", item.title)
                and not re.search(r"인수|매각|양도|합병|공개매수", item.title)
                and re.search(r"지분\s*\d+(?:\.\d+)?\s*%\s*(?:까지|로)?\s*확대", item.title)):
            return EVENT_GOVERNANCE
        if largest_shareholder_change_parties(item.title, item.raw_snippet) and control_effect not in {CONTROL_TRANSFER, CONTROL_JOINT}:
            return EVENT_GOVERNANCE
        if is_transaction_earnings_recap(item.title, item.raw_snippet) or is_general_enforcement_administration(item.title):
            return EVENT_NON_DEAL
        if portfolio_finance_rebuttal_evidence(item.title, item.raw_snippet):
            return EVENT_MARKET_INSIGHT
        if ownership_statistics_evidence(item.title, item.raw_snippet) or is_corporate_hierarchy_reorganization(item.title):
            return EVENT_GOVERNANCE
        if tender_offer_claim_context(item.title, item.raw_snippet):
            return EVENT_MNA
        if is_completed_acquisition_diligence(item.title):
            return EVENT_MNA
        if shareholder_engagement_evidence(item.title, item.raw_snippet):
            return EVENT_GOVERNANCE
        if is_municipal_facility_investment(item.title, item.raw_snippet):
            evidence = _secondary_acquisition_review_evidence(item.raw_snippet)
            if evidence:
                item.metadata["editorial_review"] = {
                    "reason_codes": ["municipal_capex_not_funding", "secondary_acquisition_requires_review"],
                    "source_url": item.url,
                    "headline": item.title,
                    "evidence_text": evidence,
                }
                return EVENT_REVIEW
            return EVENT_NON_DEAL
        if is_bidder_operating_outlook(item.title) or is_bond_issuance_with_deal_background(item.title):
            return EVENT_NON_DEAL
        if headline_personnel_change_subject(item.title):
            return EVENT_GOVERNANCE
        if (is_existing_subsidiary_stake_increase(item.title, item.raw_snippet)
                or voting_cap_subscription_evidence(item.title, item.raw_snippet)):
            return EVENT_MINORITY_EQUITY
        if _is_stock_price_reaction(item.title) and (
            is_owner_stake_tender_offer(item.title, item.raw_snippet)
            or re.search(r"공개\s*매수\s*첫날", item.title)
        ):
            return EVENT_NON_DEAL
        if is_self_tender_offer(item.title, item.raw_snippet) or is_owner_stake_tender_offer(item.title, item.raw_snippet):
            return EVENT_GOVERNANCE
        if has_ambiguous_rejected_bid_and_tender(item.title, item.raw_snippet):
            return EVENT_REVIEW
        if (
            is_investment_recommendation_article(item.title, item.raw_snippet)
            or is_business_dispute_without_current_deal(item.title, item.raw_snippet)
            or is_transaction_education_event(item.title)
            or is_funding_program_cumulative_result(item.title, item.raw_snippet)
            or is_investment_fund_raising(item.title, item.raw_snippet)
        ):
            return EVENT_NON_DEAL
    if item.origin != "dart" and is_transaction_enforcement_coverage(item.title, item.raw_snippet):
        return EVENT_GOVERNANCE
    if item.origin != "dart" and is_bidder_withdrawal(item.title):
        return EVENT_MNA
    if story_role == ROLE_ANALYSIS and is_material_governance_analysis(
        item.title,
        item.raw_snippet,
        source=item.source,
        url=item.url,
    ):
        return EVENT_GOVERNANCE
    if story_role == ROLE_ANALYSIS and is_material_mna_market_insight(
        item.title,
        item.raw_snippet,
    ):
        return EVENT_MARKET_INSIGHT
    if _is_partial_share_disposal(item.title) and control_effect == CONTROL_UNKNOWN:
        # A partial disposal is an actual share transaction, but background
        # discussion of another shareholder's convertible bonds proves no
        # current change in control.
        return EVENT_MINORITY_EQUITY
    if (story_role == ROLE_ANALYSIS and is_evaluative_deal_commentary(item.title)
            and re.search(r"매물|매각|인수|원매자|경영권|새\s*주인", item.title)):
        # Commentary on a named sale is kept so it can join that deal's card,
        # or stand as market commentary when no deal card exists today.
        return EVENT_MARKET_INSIGHT
    if story_role in {ROLE_ANALYSIS, ROLE_ROUNDUP, ROLE_POLICY, ROLE_SERVICE}:
        return EVENT_NON_DEAL
    if item.origin != "dart" and is_non_deal_transaction_content(
        item.title,
        item.raw_snippet,
    ):
        return EVENT_NON_DEAL
    if is_non_control_capital_restructuring(item.title, item.raw_snippet):
        return EVENT_GOVERNANCE

    if item.origin == "dart":
        if is_transaction_cancellation_report(item.title):
            return EVENT_MNA
        if any(
            term in text
            for term in (
                "회사합병",
                "합병등종료",
                "공개매수",
                "주식양수도",
                "영업양수",
                "영업양도",
                "최대주주변경",
            )
        ):
            return EVENT_MNA
        if any(term in text for term in ("타법인주식", "출자증권취득", "출자증권처분")):
            return EVENT_MINORITY_EQUITY if control_effect == CONTROL_NON_CONTROL else EVENT_REVIEW
        return EVENT_REVIEW

    # A named corporate investor funding an established enterprise is a
    # strategic corporate investment, not a startup financing round.
    if _is_mature_corporate_investment_event(item.title, item.raw_snippet):
        return EVENT_MINORITY_EQUITY
    if _is_fifa_subsidiary_stake_sale(item.title, item.raw_snippet):
        return EVENT_MINORITY_EQUITY

    # Funding headlines must win over accidental transaction substrings.  For
    # example, ``무인수상정`` contains the characters ``인수`` but describes
    # an unmanned surface vessel, not an acquisition.
    if is_specific_startup_funding_event(item.title, item.raw_snippet):
        return EVENT_STARTUP_FUNDING

    # The current headline's concrete M&A/governance classification wins over
    # IPO or funding background copied into a search snippet.
    if stage in {"공정위/규제", COMBINATION_APPROVAL_STAGE}:
        return EVENT_MNA
    if stage == "지배구조/승계":
        return EVENT_GOVERNANCE
    if (stage == "딜 무산/후속" and failure_is_transaction_outcome(item.title)
            and re.search(r"(?:인수|매각|합병|공개매수)", item.title)
            and not re.search(r"소수\s*지분|지분\s*투자", item.title)):
        # A bidder's current withdrawal must not become a minority investment
        # because the lead recalls an old stake purchase or consortium plan.
        return EVENT_MNA
    # A concrete stake purchase remains an equity investment even when the
    # legacy stage classifier saw words such as "인수 계약".  Control facts
    # take precedence; otherwise the card explicitly says that control still
    # needs confirmation instead of silently calling it M&A.
    if (
        _is_existing_direct_stake_increase(item.title, _transaction_local_snippet(item))
        and any(value > 50 for value in _ownership_percentages(item.title))
    ):
        # A majority block being transferred is corporate restructuring even
        # when the evidence does not establish a new ultimate controller.
        return EVENT_MNA
    if is_specific_minority_equity_event(item.title, item.raw_snippet):
        if control_effect in {
            CONTROL_TRANSFER,
            CONTROL_BUSINESS_TRANSFER,
            CONTROL_JOINT,
            CONTROL_INTERNAL_REORGANIZATION,
        }:
            return EVENT_MNA
        if control_effect == CONTROL_UNKNOWN and _has_max_shareholder_transition(text):
            return EVENT_REVIEW
        return EVENT_MINORITY_EQUITY
    if stage in {"진행 중 딜/매각설", "확정 딜/공시", "딜 무산/후속"}:
        if is_non_deal_transaction_content(item.title, item.raw_snippet):
            return EVENT_NON_DEAL
        return EVENT_MNA

    if is_specific_ipo_event(item.title, item.raw_snippet):
        return EVENT_IPO
    if is_specific_startup_funding_event(item.title, item.raw_snippet):
        return EVENT_STARTUP_FUNDING
    if stage == "전략적 투자":
        if control_effect in {
            CONTROL_TRANSFER,
            CONTROL_BUSINESS_TRANSFER,
            CONTROL_JOINT,
        }:
            return EVENT_MNA
        if not is_specific_minority_equity_event(item.title, item.raw_snippet):
            return EVENT_NON_DEAL
        if control_effect == CONTROL_UNKNOWN and _has_max_shareholder_transition(text):
            return EVENT_REVIEW
        return EVENT_MINORITY_EQUITY
    return EVENT_REVIEW


# 11/26 국내 M&A carried "SK스퀘어 '국민내비' 티맵 외국 매각 … 안이한 보안의식
# '도마'", "…현대모비스, A/S 다음 먹거리 통할까" and "다올투증 매물에 원매자
# '두 갈래 셈법'" as deal news. An evaluative frame without a current
# milestone is commentary on a deal, not a development of it.
_EVALUATIVE_FRAME_RE = re.compile(
    r"['‘\"“]?도마['’\"”]?(?:\s*위)?|통할까|먹힐까|셈법|득실|명암|딜레마|관전\s*포인트"
)
_CURRENT_MILESTONE_RE = re.compile(
    r"체결|완료|종결|확정|선정|승인|공시|본입찰|예비입찰|인수한다|매각한다|합병한다|품는다|품었다|발표|착수|돌입"
    # A stake action is a current transaction even beside an evaluative word
    # ("시지메드텍 지분 확대에 담긴 셈법").
    r"|지분\s*(?:확대|확보|취득|인수|매입|추가|매각|처분)|증자|인수했|매각했|처분했|흡수\s*합병"
    # "다우키움, 중앙일보 인수 추진…김동준 승계와 맞물린 셈법" reports the bid.
    r"|(?:인수|매각|합병)\s*(?:추진|검토|협상|타진)"
    # A sale-procedure step is news of the process ("공개경쟁입찰 JTBC 새 주인
    # 누가 될까?…내년 1월 우선협상대상자").
    r"|입찰|우선협상|우협|매각\s*공고|인수의향서"
)


def is_evaluative_deal_commentary(title: str) -> bool:
    return bool(_EVALUATIVE_FRAME_RE.search(title)) and not _CURRENT_MILESTONE_RE.search(title)


def infer_story_role(item: NewsItem, stage: str) -> str:
    title = _compact(item.title)
    text = _compact(f"{item.title} {item.raw_snippet}")
    if item.origin == "dart":
        return ROLE_FILING
    if is_incidental_governance_content(item.title, item.raw_snippet):
        return ROLE_SERVICE
    if (is_governance_deal_history_analysis(item.title, item.raw_snippet)
            or is_portfolio_transaction_impact_analysis(item.title, item.raw_snippet)
            or is_acquisition_outcome_review(item.title, item.raw_snippet)):
        return ROLE_ANALYSIS
    if is_retrospective_business_profile(item.title):
        return ROLE_ANALYSIS
    if is_public_investment_promotion(item.title, item.raw_snippet):
        return ROLE_SERVICE
    if is_personal_liquidity_share_sale(item.title, item.raw_snippet) or is_self_tender_shareholder_disposal(item.title, item.raw_snippet):
        return ROLE_STATUS_UPDATE
    if largest_shareholder_change_parties(item.title, item.raw_snippet):
        return ROLE_STATUS_UPDATE
    if portfolio_finance_rebuttal_evidence(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_transaction_earnings_recap(item.title, item.raw_snippet) or is_general_enforcement_administration(item.title):
        return ROLE_ANALYSIS
    if ownership_statistics_evidence(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_corporate_hierarchy_reorganization(item.title):
        return ROLE_STATUS_UPDATE
    if is_completed_acquisition_diligence(item.title):
        return ROLE_STATUS_UPDATE
    tender_context = tender_offer_claim_context(item.title, item.raw_snippet)
    if tender_context:
        # A warning about an asserted offer is a response within that deal,
        # not a separate merger-review or completed enforcement proceeding.
        return ROLE_REACTION
    if shareholder_engagement_evidence(item.title, item.raw_snippet):
        return ROLE_STATUS_UPDATE
    if is_bidder_operating_outlook(item.title) or is_bond_issuance_with_deal_background(item.title):
        return ROLE_ANALYSIS
    if is_municipal_facility_investment(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if headline_personnel_change_subject(item.title):
        return ROLE_REACTION
    if is_self_tender_offer(item.title, item.raw_snippet) or is_owner_stake_tender_offer(item.title, item.raw_snippet):
        return ROLE_STATUS_UPDATE
    if is_investment_recommendation_article(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_business_dispute_without_current_deal(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_operating_contract(item.title, item.raw_snippet):
        return ROLE_SERVICE
    if is_transaction_education_event(item.title) or is_funding_program_cumulative_result(item.title, item.raw_snippet):
        return ROLE_SERVICE
    if is_investment_fund_raising(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_bidder_withdrawal(item.title):
        return ROLE_STATUS_UPDATE
    if is_support_selection_with_past_funding(item.title, item.raw_snippet):
        return ROLE_SERVICE
    if headline_is_operational_investment(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_transaction_enforcement_coverage(item.title, item.raw_snippet):
        return ROLE_REGULATORY
    if is_funding_support_content(item.title, item.raw_snippet):
        return ROLE_SERVICE
    if is_transaction_comment_or_demand(item.title):
        return ROLE_REACTION
    if is_material_legal_reform_event(item.title, item.raw_snippet):
        return ROLE_REGULATORY
    if _is_policy_event(title):
        return ROLE_POLICY
    # After the evidence-based roles above (shareholder engagement, tender
    # context, enforcement): an evaluative frame alone is commentary.
    if is_evaluative_deal_commentary(item.title):
        return ROLE_ANALYSIS
    if is_material_governance_analysis(
        item.title,
        item.raw_snippet,
        source=item.source,
        url=item.url,
    ):
        return ROLE_ANALYSIS
    if is_material_mna_market_insight(item.title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_active_named_sale_process(item):
        return ROLE_STATUS_UPDATE
    if stage in {"공정위/규제", COMBINATION_APPROVAL_STAGE}:
        return ROLE_REGULATORY
    if is_non_control_capital_restructuring(item.title, item.raw_snippet):
        return ROLE_STATUS_UPDATE
    if _is_new_owner_post_deal_series(title):
        return ROLE_ANALYSIS
    if _is_broker_research_without_current_deal(title, item.raw_snippet):
        return ROLE_ANALYSIS
    if is_concrete_corporate_governance_event(item.title, item.raw_snippet):
        return ROLE_STATUS_UPDATE
    if _is_policy_event(title):
        return ROLE_POLICY
    if _is_service_or_interview(title):
        return ROLE_SERVICE
    if _is_ipo_roundup(title) and stage not in {
        "진행 중 딜/매각설",
        "확정 딜/공시",
        "딜 무산/후속",
    }:
        return ROLE_ROUNDUP
    if _is_market_or_strategy_analysis(title, text):
        return ROLE_ANALYSIS
    opposition_signal = (
        any(
            term in title
            for term in (
                "주주 반발",
                "주주반발",
                "논란",
                "공정성 전쟁",
                "문제 제기",
                "재반박",
                "철회하라",
                "철회 촉구",
                "철회를 촉구",
                "철회 요구",
                "철회를 요구",
                "매각 반대",
                "인수 반대",
                "합병 반대",
                "중단하라",
                "중단 촉구",
                "중단 요구",
                "강행시",
                "강행 시",
            )
        )
        or bool(
            re.search(
                r"(?:철회|중단)(?:를|을)?\s*(?:즉각\s*|재차\s*)?"
                r"(?:하라|촉구|요구|요청|주장)",
                title,
            )
        )
        or (
            any(
                term in title
                for term in (
                    "지자체",
                    "시민",
                    "주민",
                    "노조",
                    "고성군",
                    "군수",
                    "시장",
                    "도지사",
                    "지역사회",
                )
            )
            and any(
                term in title
                for term in (
                    "제동",
                    "반대",
                    "중단",
                    "훼손",
                    "말라",
                    "철회",
                    "촉구",
                )
            )
        )
    )
    if (
        opposition_signal
        and not is_current_completion_with_background_opposition(title)
    ):
        return ROLE_REACTION
    if any(term in title for term in ("후속", "업데이트", "재추진", "다시 추진")):
        return ROLE_STATUS_UPDATE
    return ROLE_TRANSACTION


def is_tentative_transaction_milestone(title: str) -> bool:
    """Return whether a milestone phrase is explicitly qualified as not final."""

    compact = _compact(title)
    if has_transaction_rumor_expression(compact):
        return True
    if _is_delayed_or_uncertain_transaction_milestone(compact):
        return True
    if re.search(
        r"새\s*주인.{0,12}(?:맞나|일까|되나|될까|누가|찾나|여부|가능성)",
        compact,
    ):
        return True
    if re.search(
        r"(?:본계약|인수계약|매각계약|합병계약|계약\s*체결|"
        r"인수\s*완료|매각\s*완료|거래\s*종결)\s*설"
        r"(?:$|[에이은는로을를])",
        compact,
    ):
        return True
    strong_milestone = (
        r"(?:거래\s*종결|"
        r"본\s*계약|"
        r"(?<![a-z])spa(?![a-z])\s*체결|"
        r"(?:인수|매각|합병|공개매수)\s*"
        r"(?:계약(?:\s*체결)?|결정|완료|종결)|"
        r"계약\s*체결|주식양수도\s*계약)"
    )
    finality_qualifier = (
        r"(?:검토|추진|예정|계획|가능성|전망|목표|임박|"
        r"앞두|앞둔|앞둬|예상|관측|시사|유력|가시화|눈앞|물망|"
        r"거론|이냐|일까|되나|할까|맞나|여부)"
    )
    speculative_qualifier = (
        r"(?:예정|계획|가능성|전망|목표|임박|"
        r"앞두|앞둔|앞둬|예상|관측|시사|유력|가시화|눈앞|물망|"
        r"거론|이냐|일까|되나|할까|맞나|여부)"
    )
    qualified_milestone = bool(
        re.search(
            rf"{strong_milestone}\s*"
            rf"(?:을|를|이|가|은|는|할|될)?\s*{finality_qualifier}",
            compact,
        )
    )
    qualified_action = bool(
        re.search(
            rf"(?:인수|매각|합병|공개매수)\s*"
            rf"(?:검토|추진|실시)?\s*"
            rf"(?:을|를|이|가|은|는|할|될)?\s*{speculative_qualifier}",
            compact,
        )
    )
    process_milestone = (
        r"(?:(?:본입찰|예비입찰)(?:\s*(?:참여|불참))?|"
        r"우선협상대상자(?:\s*선정)?|우협\s*선정|"
        r"실사(?:\s*착수|\s*돌입)|"
        r"매각\s*주관사(?:\s*선정)?)"
    )
    process_speculative_qualifier = (
        r"(?:가능성?|전망|예상|관측|유력|물망|거론|"
        r"여부|일까|되나|할까)"
    )
    qualified_process_milestone = bool(
        re.search(
            rf"{process_milestone}\s*"
            rf"(?:을|를|이|가|은|는|할|될)?\s*"
            rf"{process_speculative_qualifier}",
            compact,
        )
    )
    return (
        qualified_milestone
        or qualified_action
        or qualified_process_milestone
    )


def has_transaction_rumor_expression(title: str) -> bool:
    """Recognize a qualified deal claim independent of feed whitespace.

    Keep the suffix local to the transaction verb: ``인수 설명회`` is not
    an acquisition rumor, while ``인수 설…`` and ``인수설 확산`` are.
    """

    compact = _compact(title)
    matches = re.finditer(
        r"(?:인수|매각|합병|공개매수)\s*설"
        r"(?=$|[^가-힣a-z0-9]|은|는|이|에|을|로|과|도|부터)",
        compact,
    )
    for match in matches:
        following = compact[match.end():]
        # An explicitly resolved earlier rumor is background to the current
        # decision. A mere forecast or question still leaves the claim open.
        if re.match(r"\s*(?:현실로|현실화|사실로|공식화|끝에|딛고)(?=[\s…,.]|$)", following):
            milestone = re.search(
                r"(?:인수|매각|합병|공개매수)\s*"
                r"(?:계약\s*(?:체결|서명)|결정|완료|종결)",
                following,
            )
            if milestone and not re.match(
                r"\s*(?:[?？]|설|가능성|전망|예정|계획|검토|추진|임박|여부|관측)",
                following[milestone.end():],
            ):
                continue
        return True
    return False


def _is_delayed_or_uncertain_transaction_milestone(title: str) -> bool:
    """Recognize a referenced milestone whose completion remains uncertain."""

    compact = _compact(title)
    milestone = (
        r"(?:본계약|인수\s*계약|매각\s*계약|합병\s*계약|"
        r"계약\s*체결|거래\s*종결)"
    )
    uncertainty = (
        r"(?:안갯속|불확실|불투명|난항|지연|연기|"
        r"미뤄|늦어|여부|미정)"
    )
    contract_term_extension = bool(
        re.search(
            r"(?:(?:인수|매각|합병)\s*)?계약\s*(?:기간|기한)"
            r".{0,18}(?:재?연장|변경|재협의)",
            compact,
        )
        or re.search(
            r"(?:재?연장|변경|재협의).{0,18}"
            r"(?:(?:인수|매각|합병)\s*)?계약\s*(?:기간|기한)",
            compact,
        )
    )
    return contract_term_extension or bool(
        re.search(rf"{milestone}.{{0,20}}{uncertainty}", compact)
        or re.search(rf"{uncertainty}.{{0,20}}{milestone}", compact)
        or re.search(
            rf"(?:인수|매각)?\s*협상.{{0,16}}"
            rf"(?:재?연장|지연|연기).{{0,30}}{milestone}",
            compact,
        )
    )


def _is_active_pre_signing_process(title: str) -> bool:
    """Recognize a live negotiation that explicitly has not signed yet."""

    compact = _compact(title)
    if not any(term in compact for term in ("인수", "매각", "합병")):
        return False
    return bool(
        re.search(
            r"(?:본\s*계약|(?<![a-z])spa(?![a-z])\s*체결)"
            r".{0,12}(?:임박|앞두|앞둔|앞둬|예정|목표|협상\s*중)"
            r"|(?:임박|앞두|앞둔|앞둬|예정|목표|협상\s*중)"
            r".{0,12}(?:본\s*계약|(?<![a-z])spa(?![a-z])\s*체결)",
            compact,
            flags=re.IGNORECASE,
        )
    )


def is_hypothetical_regulatory_analysis(title: str) -> bool:
    """Return whether regulatory wording describes a scenario, not a ruling."""

    compact = _compact(title)
    if not any(
        term in compact
        for term in ("공정위", "기업결합", "반독점", "승인", "심사", "통과")
    ):
        return False

    tentative_outcome = (
        r"(?:가능성?|유력|전망|예상|관측|확실시|예정|계획|임박|듯|무난|"
        r"무리\s*없|점쳐|기대|여부|될까|할까)"
    )
    outcome = (
        r"(?:조건부\s*)?"
        r"(?:승인|불허|제동|기각|(?:심사|문턱)\s*통과)"
    )
    decisive_suffix = (
        r"(?:결정|확정|발표|통보|의결|완료|유지|했다|됐다|나왔다)"
    )
    post_outcome_tentative = (
        rf"(?:[,·:;…-]\s*)?(?:은|는|이|가|도)?\s*"
        rf"(?:[?？]|{tentative_outcome}|가능할까|"
        r"(?:될|할)\s*(?:가능성?|전망|듯|까))"
    )
    if re.search(
        rf"(?:승인|불허|제동|기각)\s*{decisive_suffix}"
        rf"(?!\s*{post_outcome_tentative})",
        compact,
    ):
        # An explicit ruling later in a mixed headline overrides an earlier
        # forecast or question about the same review.
        return False

    conditional_transaction = bool(
        re.search(
            r"(?:인수|매각|합병)\s*(?:"
            r"시(?=\s|,|공정위|기업결합|승인|통과|규제|심사|$)|"
            r"할\s*경우|한다면|하면|(?:할\s*)?(?:때|땐)|"
            r"전제(?:로|하면))",
            compact,
        )
    )
    immediate_tentative_outcome = bool(
        re.search(
            rf"{outcome}\s*{post_outcome_tentative}",
            compact,
        )
        or re.search(
            rf"{outcome}\s*(?:[,·:;…-]\s*)?[?？]",
            compact,
        )
    )
    if conditional_transaction or immediate_tentative_outcome:
        return True

    decisive_outcome = (
        r"(?:조건부\s*)?(?:기업결합\s*)?(?:인수\s*|합병\s*)?"
        r"(?:승인|불허|제동|기각)"
        rf"(?!\s*{decisive_suffix})"
        rf"(?!\s*{post_outcome_tentative})"
    )
    if re.search(decisive_outcome, compact):
        # A real outcome remains authoritative even when a later clause asks
        # about integration, an appeal, or the closing outlook.
        return False

    outcome_local_tentative = bool(
        re.search(
            rf"{outcome}.{{0,10}}{tentative_outcome}",
            compact,
        )
        or re.search(
            rf"{tentative_outcome}.{{0,10}}{outcome}",
            compact,
        )
        or re.search(
            rf"{outcome}.{{0,10}}[?？]",
            compact,
        )
    )
    return outcome_local_tentative


def current_consortium_participants(title: str) -> set[str]:
    """Return named participants explicitly joining this acquisition now.

    A company merely mentioned near a transaction is insufficient. The
    participant must be the subject of a current joining/participation clause.
    """

    participants: set[str] = set()
    headline = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", title)
    pattern = (
        r"^(?:(?:中|美|日|중국|미국|일본)\s+)?"
        r"(?P<party>[가-힣A-Za-z0-9&.]{2,30})\s*[,，]\s*"
        r"[^,，.!?…]{2,55}?(?:인수전|인수\s*컨소시엄|최대주주\s*컨소시엄)"
        r"(?:에|으로)?\s*(?:공식\s*)?(?P<action>합류|참여)"
    )
    match = re.search(pattern, headline)
    if match:
        suffix = re.split(r"[.!?…]", headline[match.end():], maxsplit=1)[0]
        local = headline[:match.end()] + suffix
        if (
            transaction_claim_context(local, match.start("action"), match.end("action")) == "current"
            and not re.search(r"예정|계획|검토|가능성|전망|불참|미참여|철회|거부|합류설|참여설", local)
            and not re.match(r"(?:한\s*(?:뒤|이후|당시)|했던|했었던|설)", suffix.strip())
        ):
            participants.add(match.group("party"))
    return participants


def has_current_contract_headline(title: str) -> bool:
    """Recognize a signed transaction, including natural-language 맺어 forms."""
    if is_tentative_transaction_milestone(title) or failure_is_transaction_outcome(title):
        return False
    transaction_contract = re.search(
        r"주식\s*(?:매매|양수도)\s*계약|(?:인수|매각|합병|영업\s*양수도)\s*계약|본계약",
        title,
        flags=re.IGNORECASE,
    )
    return bool(transaction_contract and confirmed_contract_clauses(title))


def has_current_contract_assertion(item: NewsItem) -> bool:
    """A current signing is independent of a later scheduled completion."""

    if has_current_contract_headline(item.title):
        return True
    evidence = current_event_evidence_text(item)
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", evidence):
        dense = re.sub(r"\s+", "", clause.lower())
        for match in re.finditer(
            r"(?:(?:본계약|인수계약|매각계약|주식양수도계약|주식매매계약)(?:\(spa\))?|spa)"
            r"(?:을|를)?(?:새로|새롭게|다시)?재?체결(?:했다|했|해|$|(?=[,·…]))",
            dense,
        ):
            if transaction_claim_context(dense[:match.end()], match.start(), match.end()) != "current":
                continue
            if re.match(r"(?:다는|다는보도|했다는보도).{0,20}(?:부인|사실무근)", dense[match.end():]):
                continue
            return True
    return False


def is_future_transaction_completion(item: NewsItem) -> bool:
    """Identify a future closing relative to publication, never today's clock.

    The guard concerns completion only. A contract signed today remains a
    signed contract even when closing is scheduled for a later calendar date.
    """

    evidence = current_event_evidence_text(item)
    snippet = evidence.removeprefix(item.title).strip()
    provenance = item.metadata.get("company_candidates_by_source", {})
    title_parties = provenance.get("title", []) if isinstance(provenance, dict) else []
    snippet_parties = provenance.get("snippet", []) if isinstance(provenance, dict) else []
    if title_parties and snippet_parties:
        # A fallback snippet may still contain a different named deal. Such
        # a future deadline cannot contradict this title's actual completion.
        clauses = re.split(r"(?<=[.!?])\s+|[。|]", snippet)
        snippet = " ".join(
            clause for clause in clauses
            if not (
                any(str(party).lower() in clause.lower() for party in snippet_parties)
                and not any(str(party).lower() in clause.lower() for party in title_parties)
            )
        )
    title = re.sub(r"\s+", "", f"{item.title} {snippet}".lower())
    if re.search(
        r"(?:잔여|나머지|2차).{0,16}(?:지분|주식|거래|인수|취득).{0,20}"
        r"(?:마치면|완료되면|예정|계획)",
        title,
    ) and not re.search(r"(?:잔여|나머지|2차).{0,24}(?:완료|종결|마쳤)", re.sub(r"\s+", "", item.title)):
        return True
    completion = r"(?:인수|매각|합병|거래)(?:가|를)?(?:종결|완료)|클로징"
    if not re.search(completion, title):
        return False
    published = item.published_at
    published_date = published.astimezone(timezone(timedelta(hours=9))).date() if published else None
    for match in re.finditer(completion, title):
        prefix = title[max(0, match.start() - 40):match.start()]
        if re.search(r"내년|다음달|내달|다음주|내주|익월", prefix):
            return True
        dates = list(re.finditer(r"(?:(20\d{2})년)?(\d{1,2})월(\d{1,2})일", prefix))
        if dates and published_date:
            stated = dates[-1]
            try:
                closing_date = date(int(stated[1] or published_date.year), int(stated[2]), int(stated[3]))
            except ValueError:
                continue
            if closing_date > published_date:
                return True
    # Search-title truncation can hide "예정". A scoped sentence about
    # performing the remaining closing steps is contrary evidence of closing.
    return bool(re.search(
        r"(?:다음\s*달|내달|내년|익월).{0,60}(?:종결|완료).{0,30}"
        r"(?:위한|절차|예정|계획)|(?:인수|거래)\s*(?:가\s*)?완료되면",
        snippet,
    ))


def has_partial_transaction_completion(item: NewsItem) -> bool:
    """Distinguish a completed tranche from the still-pending whole deal.

    Both the achieved step and remaining acquisition must be explicit in the
    same transaction's evidence. A later full-closing headline takes priority
    over a snippet recapping the earlier staged purchase.
    """

    headline = re.sub(r"\s+", "", item.title.lower())
    if (re.search(r"(?:인수|매각|거래)(?:완료|종결)", headline)
            and not re.search(r"1차|일부|첫", headline)
            and not is_tentative_transaction_milestone(item.title)):
        return False
    if re.search(
        r"(?:잔여|나머지|최종|2차|전체).{0,24}"
        r"(?:인수|거래|취득|양수|잔금).{0,12}(?:완료|종결|완납|마쳤)",
        headline,
    ) and not is_tentative_transaction_milestone(item.title):
        return False
    scoped = current_event_evidence_text(item)
    # A sentence beginning "15일 1차 거래..." refers back to the named deal
    # in its immediately preceding sentence. The general snippet scoper may
    # omit it because it repeats neither company name.
    previous_is_scoped = False
    continuations: list[str] = []
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", item.raw_snippet):
        dense_clause = re.sub(r"\s+", "", clause)
        is_scoped = bool(clause.strip() and clause.strip() in scoped)
        if previous_is_scoped and re.match(
            r"(?:(?:오는)?\d{1,2}일)?(?:1차|2차|잔여|나머지|후속)", dense_clause,
        ):
            continuations.append(clause)
            is_scoped = True
        previous_is_scoped = is_scoped
    evidence = re.sub(r"\s+", "", (scoped + " " + " ".join(continuations)).lower())
    completed_step = re.search(
        r"(?:1차|일부|첫).{0,35}(?:거래|인수|최대주주변경|지분취득)"
        r".{0,25}(?:완료됐|완료했|완료되었|마쳤|종결됐|종결했)",
        evidence,
    )
    pending_step = re.search(
        r"(?:잔여|나머지|2차|후속).{0,24}(?:지분|주식|거래|인수|취득|양도)"
        r".{0,35}(?:예정|계획|마치면|완료되면|남아|남았)",
        evidence,
    )
    return bool(completed_step and pending_step)


def transaction_claim_context(text: str, start: int = 0, end: int | None = None) -> str:
    """Classify the assertion surrounding one transaction predicate.

    Company overlap does not prove that a sentence reports today's decision.
    Consumers share this boundary before promoting a mention to a deal fact.
    """

    end = len(text) if end is None else end
    prefix = re.split(r"[.!?。;|…]", text[:start])[-1]
    suffix = re.split(r"[.!?。;|…]", text[end:])[0]
    local = text[start:end] + suffix
    dense_prefix = re.sub(r"\s+", "", prefix.lower())
    dense = re.sub(r"\s+", "", local.lower())
    # A demand is not a decision, including coordinated objects such as
    # "계약 파기와 재계약 중단을 요구했다".
    if re.search(r"(?:요구|촉구|요청|주장)(?:했|한|하|에|$)|하라|해야(?:한다|한|$)|바로잡아야", dense):
        if not re.search(r"(?:결정|통보|확정|의결|체결)(?:했|됐|되었)", dense):
            return "requested"
    if re.search(r"부인|사실무근|사실이아니|(?:하지|되지)않", dense):
        return "denied"
    if re.search(r"(?:지난해|작년|재작년|과거|종전|당시|예전|기존계약|첫거래|지난\d{1,2}월)", dense_prefix):
        return "historical"
    if re.match(r"(?:당시|때|됐던|되었던|던|된바|된뒤|된이후)", re.sub(r"\s+", "", suffix)):
        return "historical"
    if re.search(r"(?:할|될)경우|(?:되|하)면|예정|가능성|우려|여부|전망|관측|(?:할|될)수", dense):
        return "conditional"
    return "current"


def is_transaction_comment_or_demand(title: str) -> bool:
    """A finding, challenge or request does not execute the quoted transaction."""

    dense = re.sub(r"\s+", "", title.lower())
    if not re.search(r"인수|매각|합병|최대주주|변경승인", dense):
        return False
    actual = re.search(
        r"(?:취소|철회|중단|해제|파기)(?:결정|확정|통보|의결|했다|됐다|되었다)|"
        r"(?:인수|매각|합병|거래)(?:완료|종결)|(?:계약|spa)(?:을|를)?체결",
        dense,
    )
    if actual and transaction_claim_context(dense, actual.start(), actual.end()) == "current":
        return False
    if transaction_claim_context(title) == "requested":
        return True
    if re.search(r"(?:취소|철회|중단)(?:를|을)['’\"”]?(?:[.!?…]|$)", dense):
        return True
    if re.search(r"(?:취소|철회|중단).{0,18}(?:숙의|논의|검토|여부|언제|근거.{0,5}(?:없|안돼|안되))", dense):
        return True
    return bool(
        re.search(r"감사원|감사결과|감사보고서", dense)
        and re.search(r"부당|개입|저가|헐값|수사참고자료|수사자료", dense)
    )


def current_transaction_clause(clause: str, *, reference_year: int | None = None) -> str:
    """Remove retrospective/request clauses while retaining a current contrast."""

    marker = re.search(r"(?:지난해|작년|재작년|과거|종전|당시|예전|기존\s*계약|첫\s*거래|지난\s*\d{1,2}월)", clause)
    if not marker and reference_year is not None:
        for dated in re.finditer(r"(?<!\d)(20\d{2})년", clause):
            if int(dated.group(1)) >= reference_year:
                continue
            following = clause[dated.end():]
            action = re.search(r"인수|매각|취득|지분\s*확보|투자|계약", following)
            # A company profile or financial reporting year does not date the
            # later acquisition verb: "2025년 매출 ... 기록한 회사를 인수" is
            # current deal evidence. Only let a transaction's own year remove
            # its clause; explicit current contrasts below remain eligible.
            dated_profile = re.search(
                r"설립|창업|창립|출범|출시|매출|영업\s*이익|순이익|당기\s*순손익|"
                r"영업\s*손실|순손실|실적|재무\s*제표|회계\s*연도",
                following[:action.start()] if action else following,
            )
            if action and not dated_profile:
                marker = dated
                break
    if marker:
        current_year = rf"|(?<!\d){reference_year}년" if reference_year is not None else ""
        current = re.search(
            rf"(?:이번(?:에는|엔|에)?|현재|새로(?:운|이|운)?|새롭게|올해(?:에는|엔|에)?{current_year})",
            clause[marker.end():],
        )
        if current:
            clause = clause[marker.end() + current.start():]
        else:
            return ""
    if transaction_claim_context(clause) in {"requested", "denied"}:
        return ""
    return clause.strip()


def is_bidder_operating_outlook(title: str) -> bool:
    """A bidder's earnings outlook does not update the acquisition process."""

    dense = re.sub(r"\s+", "", title)
    current_milestone = re.search(
        r"우선협상.{0,8}선정|(?:인수|매각|합병|거래|계약).{0,10}(?:체결|종결|완료|승인|철회|무산)|"
        r"(?:예비|본|신규)?입찰.{0,12}(?:참여|제출|돌입|착수|개시|실시)|"
        r"인수전.{0,8}(?:합류|참여|참전|진출)", dense,
    )
    if current_milestone:
        return False
    relieved_bidder_outlook = bool(
        re.search(r"인수전.{0,18}(?:부담|불확실성|우려).{0,12}(?:완화|해소|줄어|감소)", dense)
        and re.search(r"성장|실적|매출|이익|수익성|주가|투자심리", dense)
    )
    # The acquisition is an attention-grabbing backdrop here. The article's
    # subject is the bidder's ordinary operating/return strategy; an old bid
    # or another consortium's milestone in a snippet cannot create a new deal.
    overshadowed_operations = bool(
        re.search(r"인수전(?:에가려진|에가려졌던|이가린)", dense)
        and re.search(r"본업|주주환원|배당|실적|매출|수익성", dense)
    )
    return relieved_bidder_outlook or overshadowed_operations


def is_bond_issuance_with_deal_background(title: str) -> bool:
    """Keep a bond issuance separate from its old ownership/CoC background."""

    dense = re.sub(r"\s+", "", title)
    main = re.split(r"…|⋯|\.{3}", dense, maxsplit=1)[0]
    if not re.search(r"(?:공모채|회사채|채권).{0,16}(?:\d|발행|수요예측|조달)", main):
        return False
    if is_named_acquisition_financing_headline(title) or re.search(r"인수(?:금융|자금|대금|재원)", dense):
        return False
    financed_target = re.search(
        r"(?:공모채|회사채|채권).{0,16}(?:발행|조달)(?:해|하여|으로|로)\s*"
        r"(?P<target>[가-힣A-Za-z0-9&.·-]{2,40})\s+"
        r"(?:(?:경영권|지분|사업부)\s+)?인수\s*(?:추진|검토|계획|착수)", title,
    )
    if financed_target and not re.search(
        r"채권|회사채|공모채|전환사채|신주인수권부사채|본드|^(?:CB|BW)$",
        financed_target["target"], re.IGNORECASE,
    ):
        # Issuing debt *to acquire the named company* is a current acquisition
        # action, unlike a bond story merely recalling an ownership change.
        return False
    return not bool(re.search(
        r"(?:인수|매각|합병|거래|계약).{0,10}(?:체결|종결|완료|승인|철회|무산)|"
        r"최대주주.{0,6}(?:변경|교체).{0,6}(?:확정|완료)", dense,
    ))


def is_public_investment_promotion(title: str, snippet: str = "") -> bool:
    """Municipal attraction targets and trade shows are not company funding."""
    clean = re.sub(r"^(?:\[[^]]+\]\s*)+", "", title).strip()
    public_subject = re.match(r"[가-힣]{1,12}(?:특례시|특별시|광역시|시|군|구|도)(?:[,，]|\s)", clean)
    funding_action = re.search(r"투자\s*유치", clean)
    if not funding_action or not public_subject:
        return False
    if _municipal_named_completed_funding(clean, snippet):
        return False
    # A named investee's actual round can appear in a municipality's headline.
    if re.search(r"시리즈\s*[A-Fa-f]|시드|프리\s*[A-Fa-f]|브리[지짓]|브릿지|지분\s*투자", clean):
        return False
    return bool(re.search(r"엑스포|박람회|설명회|투자\s*유치.{0,24}(?:목표|도전|본격화)|투자\s*거점|청사진|공공혁신", clean)) or bool(
        # The municipality itself is attracting development projects; a named
        # company's new financing result was explicitly protected above.
        re.match(r"\s*\d[\d,.]*\s*(?:조|억|만)\s*원\s*투자\s*유치\s*추진", clean[public_subject.end():])
        and re.search(r"거점\s*조성|도시\s*개발|기업\s*입지|투자\s*대상지|자족\s*용지", clean + " " + snippet)
    )


def is_governance_deal_history_analysis(title: str, snippet: str) -> bool:
    """A current ownership dispute can introduce an acquirer's old failures."""
    if not re.search(r"지분\s*경쟁|최대주주|경영권\s*분쟁", title):
        return False
    if not re.search(r"선택은|세\s*번째|세번째|행보|되짚|돌아본|과거", title):
        return False
    if not re.search(r"과거\s*인수\s*합병|과거\s*인수합병|거슬러\s*올라|과거.{0,15}행보", snippet, re.I):
        return False
    return not bool(re.search(r"(?:오늘|이날|이번에).{0,30}(?:인수|매각|합병).{0,12}(?:계약|완료|철회|무산)", snippet))


def is_acquisition_outcome_review(title: str, snippet: str = "") -> bool:
    """An assessment of how a completed deal fared years later is commentary.

    ``1587억 쏟아부은 베트남 손보사 인수 2년…DB손보 '외형' 얻고 '내실' 놓쳤다``
    reviews a past acquisition. A current step in the same headline, such as
    ``인수 2년 만에 재매각 추진``, remains a transaction.
    """
    elapsed = re.search(r"(?:인수|합병|M&A)\s*(?:후\s*|이후\s*)?\d+\s*(?:년|개월)(?:\s*(?:만에?|째|차))?", title, re.I)
    if not elapsed:
        return False
    if not re.search(r"명암|성과|성적|득실|평가|과제|해부|외형|내실|놓쳤|얻고|부진|적자|흑자|시너지|효과|실패|성공|"
                     r"결실|그늘|후유증|청구서|되짚|돌아본|중간\s*점검", title):
        return False
    rest = title[:elapsed.start()] + " " + title[elapsed.end():]
    if re.search(r"(?:인수|매각|합병|공개매수|지분).{0,12}(?:추진|계약|완료|종결|무산|검토|착수|결정|나서|나선)|"
                 r"재매각|재인수|매물|매각설|품었다|사들였다|청산|철수", rest):
        return False
    # "인수 2년 만에 성공" can mean the deal took two years and closed today:
    # a lead that dates a completion or signing to now is a transaction.
    for clause in re.split(r"(?<=[다요])\.|[…⋯|]", snippet):
        if re.search(r"지난해|작년|당시|과거|20\d\d년|년\s*전", clause):
            continue
        if re.search(r"(?:오늘|이날|\d{1,2}일)[^.]{0,40}?(?:인수|합병|M&A)[^.]{0,8}?"
                     r"(?:완료|마무리|종결|마쳤|계약을?\s*체결|체결)", clause, re.I):
            return False
    return True


def is_portfolio_transaction_impact_analysis(title: str, snippet: str) -> bool:
    """Separate financial-effect commentary from a new named transaction."""
    if not re.search(r"재무\s*구조|원가\s*경쟁력|실적\s*회복|수익성", title):
        return False
    if not re.search(r"비주력\s*매각|사업\s*재편|자산\s*매각", title):
        return False
    if re.search(r"(?:인수|매각|합병).{0,10}(?:계약\s*체결|완료|종결|본입찰|예비입찰|착수|결정)", title):
        return False
    return bool(re.search(r"언론\s*보도에\s*따르면|언론\s*추정|투자의견|목표주가|증권.{0,20}연구원", snippet))


def _municipal_named_completed_funding(title: str, snippet: str) -> bool:
    """Protect an actual named investee's financing result in a city report."""
    event = re.split(r"[,，]", title, maxsplit=1)
    if len(event) != 2:
        return False
    match = re.match(
        r"\s*(?:(?:관내\s*기업|스타트업|벤처기업)\s+)?"
        r"(?P<target>[가-힣A-Za-z][가-힣A-Za-z0-9&.]{1,39})(?:이|가)?\s+"
        r"\d[\d,.]*\s*(?:억|만|조)\s*원(?:의|\s*규모)?\s*투자\s*유치",
        event[1],
    )
    if not match or match["target"] in {"기업", "기업들", "스타트업", "벤처기업", "지역기업", "관내기업", "투자"}:
        return False
    target = re.escape(match["target"])
    for clause in re.split(r"(?<=[.!?])\s+|[|\r\n]+", snippet):
        if re.search(r"과거|지난해|작년|누적|목표|계획|예정|추진|사례", clause):
            continue
        if not re.search(rf"(?<![가-힣A-Za-z0-9]){target}(?:은|는|이|가)?\s", clause):
            continue
        if not re.search(r"투자사|투자자|벤처캐피탈|신주|유상증자|신규\s*자금|투자금", clause):
            continue
        if re.search(r"(?:투자|자금|투자금).{0,35}(?:유치했|유치를\s*완료|조달했|납입됐)", clause):
            return True
    return False


def is_retrospective_business_profile(title: str) -> bool:
    """Bind a past deal to the current personnel or new-business story."""
    # A farewell/history series asking why a business was put up for
    # sale explains the past. A subsequent live deal clause still wins.
    if re.fullmatch(
        r"\[(?:굿바이|돌아본|되짚어본|다시\s*보는)\s+[^]]+\]\s*[^…⋯|?]{1,65}왜\s+"
        r"(?:매물로\s*나왔나|매각됐나|팔렸나)\s*[?？]?", title,
    ):
        return True
    # A dated deal in the first clause supplies context for an operating
    # strategy in the second. A fresh transaction in that clause still wins.
    anniversary = re.search(
        r"(?:인수|매각|합병)[’'”\"]?\s*(?:후\s*)?\d+\s*(?:년|주년)\s*(?:…|⋯|\.{2,}|[,，])", title,
    )
    if anniversary:
        current = title[anniversary.end():]
        if re.search(r"체질\s*(?:개선|전환)|사업\s*전략|사업\s*구조\s*재편|사업\s*다각화", current):
            return not re.search(r"인수|매각|합병|지분|경영권|사업권|영업\s*양[수도]", current)
    history = re.search(r"(?:인수계약|인수|매각)(?:\s*(?:을|를)?\s*(?:체결|완료)(?:한|하고)?)?\s*(?:후|이후)", title)
    if not history:
        return False
    # The historical phrase can follow a separate current deal in the first
    # clause. Protect either side's actual transaction, excluding the past
    # acquisition/sale phrase itself from the check.
    current_action = r"(?:인수|매각|합병|공개매수).{0,12}(?:추진|계약|완료|종결|무산|검토|착수)|재매각|재인수|품었다|사들였다"
    if any(re.search(current_action, part) for part in (title[:history.start()], title[history.end():])):
        return False
    return bool(re.search(r"임기\s*만료|연임|인사\s*전망|상조업\s*진출|상조사업\s*진출|신사업\s*진출|경영\s*복귀", title))


def has_current_owner_result_control_denial(title: str, snippet: str = "") -> bool:
    """A reported largest holder can explicitly disclaim a control transfer.

    Bind investment-purpose evidence to the same named owner. An explicit
    control acquisition or a majority in the current headline takes priority;
    another company's or a historical investment purpose is not a denial.
    """
    pair = largest_shareholder_change_parties(title, snippet)
    if not pair:
        return False
    if re.search(r"경영권\s*(?:인수|확보|취득|이전|양수도)|공동\s*지배", title):
        return False
    percentages = _ownership_percentages(title)
    if (percentages and max(percentages) > 50) or re.search(r"50(?:\.0+)?\s*%\s*\+\s*1\s*주", title):
        return False
    owner, issuer = pair
    owner = owner.removesuffix("그룹")
    owner_pattern = rf"(?<![가-힣A-Za-z0-9]){re.escape(owner)}(?:그룹)?(?:은|는|이|가|의)?(?=\s|[,，])"
    denial = False
    for clause in re.split(r"(?<=[.!?。])\s+|\n|\|", snippet):
        if re.search(r"지난해|작년|과거|당시|종전|예전|앞서|(?:19|20)\d{2}년", clause):
            continue
        current_denial = bool(re.search(
            r"(?:이번\s*)?최대주주\s*변경.{0,35}경영권\s*(?:이전|변동|인수).{0,30}"
            r"(?:아니|않|없|어렵)", clause,
        ))
        current_denial = current_denial and bool(issuer in clause and re.search(owner_pattern, clause))
        current_purpose = bool(re.search(
            owner_pattern + rf"\s*(?:공시한\s*)?(?:{re.escape(issuer)}(?:의)?\s*)?"
            r"(?:지분\s*(?:보유|인수)|주식\s*보유|투자)\s*목적.{0,25}단순\s*투자", clause,
        ))
        # Keep explicit control acquisition by this same owner/issuer. The
        # contrary purpose may describe an earlier holding, not today's deal.
        if not current_denial and re.search(owner_pattern, clause) and issuer in clause and re.search(
            r"경영권(?:을|의)?\s*(?:인수|확보|취득|이전)(?:를|을)?\s*(?:했다|완료|확정|체결)|"
            r"지분\s*(?:5[1-9]|[6-9]\d|100)(?:\.\d+)?\s*%.{0,15}(?:인수|취득|확보)", clause,
        ):
            return False
        if current_denial or current_purpose:
            denial = True
    return denial


def is_personal_liquidity_share_sale(title: str, snippet: str = "") -> bool:
    if headline_personnel_change_subject(title):
        return False
    if re.search(r"(?:매각|처분)(?:한|했던)\s*(?:속사정|배경|이유)", title):
        return False
    if re.search(r"시나리오|가능성|전망|할까|할지|대안|선택지", title) and not re.search(r"(?:매각|처분).{0,10}(?:완료|종결|계약\s*체결|결정)", title):
        return False
    parties = personal_share_disposal_parties(title, snippet)
    if parties:
        # The holder/issuer pair proves this is a personal share disposal.
        # Purpose need not be repeated in every outlet's headline. Control
        # sales remain M&A, and background deals cannot supply that claim.
        return not bool(re.search(r"경영권\s*(?:매각|이전|인수)|최대주주\s*(?:변경|교체|상실)", title))
    if not re.search(r"(?:재산\s*분할|이혼|상속세|증여세).{0,20}(?:마련|확보|대비)|(?:재산분할금|상속세|증여세)", title):
        return False
    if not re.search(r"(?:주식|지분).{0,24}(?:매각|처분)", title):
        return False
    return not bool(re.search(r"경영권\s*(?:매각|이전|인수)|최대주주\s*(?:변경|교체|상실)", title + " " + snippet))


def is_self_tender_shareholder_disposal(title: str, snippet: str = "") -> bool:
    """An existing holder sells into the issuer's own-share offer, not a bid."""
    headline = re.sub(r"^(?:\s*\[[^\]]+\]\s*)+", "", title)
    holder = re.match(r"(?P<name>[가-힣A-Za-z0-9&.㈜]+)\s*[,，]", headline)
    if not holder or not re.search(r"공개\s*매수.{0,8}(?:참여|응모)|(?:지분|주식).{0,20}(?:매각|매도|처분)", headline):
        return False
    if re.search(r"경영권\s*(?:인수|확보|취득)", headline):
        return False
    issuer = re.match(r"\s*(?P<name>[가-힣A-Za-z0-9&.㈜]+)\s+", headline[holder.end():])
    if not issuer:
        return False
    for clause in re.split(r"(?<=[.!?])\s+|[|\r\n]+", snippet):
        if re.search(r"과거|지난해|작년|당시|이전\s*거래", clause):
            continue
        if not re.search(re.escape(holder["name"]) + r"(?:은|는|이|가|의)?(?:\s|,)", clause):
            continue
        if not re.search(re.escape(issuer["name"]) + r"(?:의|이|가|은|는)?\s*(?:(?:진행|실시)하는\s*)?(?:자사주|자기\s*주식)\s*공개\s*매수", clause):
            continue
        if re.search(r"(?:자사주|자기\s*주식)\s*공개\s*매수.{0,18}(?:참여|응모)", clause) and re.search(r"(?:보유\s*)?(?:지분|주식).{0,20}(?:매각|매도|처분)", clause):
            return True
    return False


def current_buyout_after_ipo_withdrawal(title: str) -> str:
    """An IPO withdrawal does not cancel the parallel buyout of shareholders."""
    if not re.search(r"(?:ipo|기업공개|상장).{0,10}(?:철회|포기|취소|중단|접고|대신)", title, re.I):
        return ""
    clauses = re.split(r"…|⋯|\.{2,}|[;；]", title)
    current = [clause for clause in clauses if re.search(
        r"(?:지분|주식).{0,24}(?:매수|인수|확보|품는다)|완전\s*자회사(?:화|\s*전환|\s*편입)", clause,
    ) and not re.search(r"(?:매수|인수|계약).{0,8}(?:철회|포기|취소|중단|무산)", clause)]
    if not current:
        return ""
    result = " ".join(current)
    return re.sub(r"(?:ipo|기업공개|상장).{0,10}(?:철회|포기|취소|중단|접고|대신)[,，·\s]*", "", result, flags=re.I).strip()


def is_municipal_facility_investment(title: str, snippet: str = "") -> bool:
    """A city's factory-location investment is CAPEX, not the firm's round."""

    clean = re.sub(r"^(?:\[[^]]+\]\s*)+", "", str(title or "")).strip()
    if not re.match(r"[가-힣]{1,12}(?:시|군|구|도)(?:[,，]|\s)", clean):
        return False
    dense = re.sub(r"\s+", "", clean)
    if not re.search(r"투자(?:유치|협약)", dense):
        return False
    if re.search(r"시리즈[a-fA-F]|시드|브릿지|브리지|지분투자|유상증자", dense):
        return False
    return bool(
        re.search(r"(?:공장|생산시설|제조시설|제조설비|산업단지).{0,12}(?:건립|증설|신설|조성|이전)", dense)
        or (re.search(r"투자(?:양해각서|협약)|투자\s*mou", snippet, re.IGNORECASE)
            and re.search(r"(?:공장|생산시설|제조시설|제조설비).{0,16}(?:건립|증설|신설|이전)", snippet))
    )


def _secondary_acquisition_review_evidence(snippet: str) -> str:
    # Preserve source text for editorial review; never synthesize another card
    # or treat the facility budget as the separate acquisition's consideration.
    return " | ".join(dict.fromkeys(
        clause.strip() for clause in re.split(r"(?<=[.!?])\s+|\s*\|\s*", snippet)
        if re.search(r"(?:을|를)\s*(?:인수|합병)|인수[·ㆍ\s]*합병", clause)
    ))


def _is_funding_provider_aggregate_result(title: str, snippet: str) -> bool:
    dense = re.sub(r"\s+", "", title)
    if re.search(r"시리즈[a-fA-F]|시드|브릿지|브리지|(?:로부터|에서).{0,16}투자유치", dense):
        return False
    main = re.split(r"…|⋯|\.{3}", dense, maxsplit=1)[0]
    if (re.search(r"\d[\d,.]*(?:조|억|만)(?:원|달러)?.{0,12}투자(?:를)?유치", main)
            and not re.search(r"\d+개(?:사|기업|회사|팀)|누적|지원성과", main)):
        # A recipient's current raise wins over aggregate program history in
        # its snippet or a later headline clause.
        return False
    provider = re.search(r"펀드(?:를)?만들|펀드(?:조성|결성)|창업지원|성장지원|상생금융대상|지원성과", dense)
    aggregate = re.search(
        r"(?:지원|육성|보육).{0,40}(?:스타트업|기업|회사|팀).{0,12}\d+개.{0,25}"
        r"(?:\d+개(?:회사|기업|사|팀))?.{0,20}투자(?:를)?유치", re.sub(r"\s+", "", snippet),
    )
    return bool(provider and aggregate)


def _headline_named_current_raise(title: str) -> bool:
    """A complete recipient-led raise can precede its service/use-of-funds."""
    primary = re.split(r"…|⋯|\.{3}", title, maxsplit=1)[0].strip()
    recipient = explicit_funding_recipient(primary)
    return bool(
        recipient and recipient.casefold() not in {"ai", "vc", "기업", "스타트업", "벤처캐피탈"}
        and re.search(r"(?:시드|시리즈\s*[a-f]|프리\s*[a-f]|브릿지|브리지|(?:으로부터|로부터)).{0,45}"
                      r"투자(?:를)?\s*유치(?:\s*(?:완료|성공))?\s*$", primary, re.I)
    )


def is_funding_support_content(title: str, snippet: str = "") -> bool:
    """Distinguish fundraising as a service/purpose from an actual raise."""

    if funding_background_reason(title, snippet) or _is_funding_provider_aggregate_result(title, snippet):
        return True
    # An investor showcase is not money received. Require both the stated
    # purpose and an exploratory action, not just a count of participants.
    if (re.search(r"\d+\s*개사", title)
        and re.search(r"투자\s*유치.{0,16}(?:위한|위해)", title)
        and re.search(r"(?:가능성.{0,5}타진|투자.{0,10}상담|사업.{0,12}발표)", snippet)
        and not re.search(r"유치(?:에\s*성공|했다|\s*완료)|투자받", title)):
        return True
    if _headline_named_current_raise(title):
        return False
    dense = re.sub(r"\s+", "", title.lower())
    support = bool(re.search(
        r"투자유치.{0,24}(?:코칭|교육|멘토링|컨설팅|경쟁력|역량|지원|캠프|프로그램|설명회|상담|자문|협력)|"
        r"(?:코칭|교육|멘토링|캠프|프로그램).{0,24}투자유치",
        dense,
    ))
    support = support or bool(
        re.search(r"투자유치|스케일업|스타트업", dense)
        and re.search(r"투자쇼|투자박람회|투자설명회|데모데이|(?:ir|아이알)데이", dense)
    )
    # A funding phrase can describe the purpose of a service. Read the current
    # source action as well as the headline; sector names and support agencies
    # are not companies receiving capital merely because they precede it.
    support = support or bool(
        re.search(r"투자\s*유치", title)
        and re.search(r"(?:투자\s*유치|사업\s*확장)[^.!?。|]{0,55}(?:위한|과정|지원)[^.!?。|]{0,35}(?:자문|상담|교육|코칭|협력)|"
                      r"(?:자문|상담|교육|코칭)(?:을|를)?\s*(?:제공|진행)", snippet)
    )
    if not support:
        return False
    # A training company can itself receive investment. Require the main
    # headline's actual receipt, not a participant's past funding in a snippet.
    actual = bool(re.search(
        r"(?:\d[\d,.]*(?:조|억|만)원?|(?:로부터|에서)).{0,20}투자(?:를)?유치"
        r"(?!['’\"”]*(?:를위한|목표|코칭|교육|멘토링|지원|역량|경쟁력|캠프|프로그램|자문|협력))|"
        r"투자(?:를)?유치(?:했다|했|완료|성공)|투자(?:를)?받았다",
        dense,
    ))
    if actual:
        return False
    # Amounts need not be disclosed. Protect a named recipient's current round
    # or receipt, but not a consultant's advice about somebody else's funding.
    recipient = explicit_funding_recipient(title, snippet)
    if recipient and recipient.casefold() not in {"ai", "vc", "스타트업", "기업", "벤처캐피탈"}:
        for clause in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", snippet):
            if re.search(r"지난해|작년|과거|당시|누적|목표|예정|계획", clause):
                continue
            if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(recipient)}(?:은|는|이|가)\s+[^.!?。]{{0,110}}"
                         r"(?:투자(?:를)?\s*유치했|투자\s*유치를\s*완료|투자를?\s*받았)", clause):
                return False
        if re.search(r"시리즈\s*[a-f]|프리\s*[a-f]|시드|브릿지|브리지", dense) and not re.search(r"(?:유치|투자).{0,10}(?:자문|협력|지원|교육)", dense):
            return False
    return True


def is_current_transaction_restart(title: str, *, future_completion: bool = False) -> bool:
    """Keep a new application/process separate from an earlier withdrawal."""

    dense = re.sub(r"\s+", "", str(title or "").lower())
    # Resuming a SPAC listing review remains an IPO milestone.  The word
    # "merger" in that procedure does not make it a restarted acquisition.
    if re.search(r"스팩|spac", dense) and is_specific_ipo_event(title):
        return False
    restart = re.search(r"(?:인수|매각|합병).{0,24}?(?:재신청|재추진|재시동|재도전|다시추진|재개|조건손본|구조바꿔)", dense)
    if not restart:
        return False
    following = dense[restart.end():]
    if re.match(r"(?:을|를)?(?:채비|준비|계획|예정|검토|가능성|전망|관측)", following):
        # Preparing for a retry does not establish that the process restarted.
        return False
    if future_completion:
        following = re.sub(r"(?:인수|매각|합병|거래)(?:가|를)?(?:종결|완료)", "", following)
    # A restart can itself fail, or advance to signing/closing. Neither is
    # merely the restarted process, and the ordinary outcome rules must win.
    if re.search(r"무산|불발|철회|취하|취소|결렬|중단|몰취|계약해제|계약파기|완료|종결|체결", following):
        return False
    preceding = dense[:restart.end()]
    if re.search(r"무산|불발|철회|취하|취소|결렬|중단", preceding):
        return bool(re.search(
            r"(?:무산|불발|철회|취하|취소|결렬|중단).{0,16}(?:후|이후|딛고|끝에).{0,36}"
            r"(?:재신청|재추진|재시동|다시추진|재개)", preceding,
        ))
    return True


def contract_failure_state(text: str) -> str:
    """Separate a deposit/contract loss risk from an asserted loss outcome."""

    dense = re.sub(r"\s+", "", str(text or "").lower())
    states: set[str] = set()
    for match in re.finditer(
        r"몰취|계약(?:해제|파기)|계약금[^.!。！,，;；…]{0,16}?반환불가|"
        r"(?:인수|매각|합병)계약(?:을|의)?철회(?=추진|검토)",
        dense,
    ):
        context = transaction_claim_context(dense, match.start(), match.end())
        if context in {"requested", "denied", "historical"}:
            continue
        prefix = dense[max(0, match.start() - 20):match.start()]
        suffix = dense[match.end():match.end() + 28]
        conditional = bool(re.search(
            r"(?:되면|하면|할경우|될경우|미납시|해제시)[^.!。！,，;；…]*$",
            prefix,
        ))
        tentative = bool(re.match(
            r"(?:(?:결정|확정)(?:될|할)?)?"
            r"(?:우려|가능성|위기|위험|여부|추진|검토|논의|전망|관측|예정|설|"
            r"되나|될까|하나|할까|할지|되면|하면|시(?:에는|에|,|$)|"
            r"(?:될|할)(?:가능성|우려|위기|위험|수|전망|관측)|"
            r"(?:하지|되지)않|(?:보도|설)(?:를|은|는)?부인)",
            suffix,
        ))
        states.add("risk" if conditional or tentative else "failed")
    if "failed" in states:
        return "failed"
    return "risk" if states else ""


def is_filing_correction_request(title: str) -> bool:
    """A regulator's request is not a corrected filing or deal approval."""

    return bool(re.search(r"정정\s*신고서\s*제출\s*요구", str(title or "")))


def is_regulatory_application_withdrawal(title: str, snippet: str = "") -> bool:
    """Distinguish withdrawing an approval application from ending the SPA.

    An explicit current contract cancellation remains terminal. The scope of
    a bare ``철회`` attached to an approval application is only that procedure,
    even when an article discusses the risk that negotiations could fail.
    """

    dense = re.sub(r"[^가-힣a-z0-9]", "", str(title or "").lower())
    withdrawal = re.search(r"(?:승인|인가)(?:신청|심사)(?:서)?(?:을|를)?(?:철회|취하)", dense)
    if not withdrawal:
        return False
    suffix = dense[withdrawal.end():withdrawal.end() + 18]
    if re.match(r"(?:하지않|하지못|안했|않았|예정|검토|가능성|할까|여부)", suffix):
        return False
    # Removing the application clause makes a separate actual SPA failure
    # distinguishable from the withdrawn procedural application itself.
    remaining = dense[:withdrawal.start()] + dense[withdrawal.end():]
    if contract_failure_state(remaining) == "failed":
        return False
    if re.search(r"(?:거래|인수|매각|협상)(?:가|는|은|이)?(?:최종)?(?:무산|결렬|포기|중단)(?:됐다|했다|확정|결정|통보)", remaining):
        return False
    if _current_spa_cancellation_in_snippet(title, title) or _current_spa_cancellation_in_snippet(title, snippet):
        return False
    return True


def _current_spa_cancellation_in_snippet(title: str, snippet: str) -> bool:
    """Use an explicit same-party current cancellation, not a recap or risk."""

    parties = set(re.findall(r"[A-Z][A-Z0-9]{1,}|[가-힣]{2,}(?:은행|그룹|보험|생명)", title))
    lead = re.match(r"^([가-힣A-Za-z][가-힣A-Za-z0-9&]{1,30})\s*[,，]", title)
    if lead:
        parties.add(lead.group(1))
    for original in re.split(r"(?<=[.!?])\s+|[。|]", snippet):
        clause = current_transaction_clause(original)
        if not clause or not (any(party in clause for party in parties) or re.match(r"\s*(?:양측|양사|이번\s*거래)", clause)):
            continue
        dense = re.sub(r"\s+", "", clause.lower())
        match = re.search(
            r"(?:주식매매|주식양수도|인수|매각|본)?계약(?:자체)?(?:을|를|이|가|은|는)?"
            r"(?:최종)?(?:해제|해지|파기)(?:하기로(?:결정|합의)|(?:가)?확정|했|됐|되었|통보)", dense,
        )
        if match and transaction_claim_context(dense, match.start(), match.end()) == "current":
            return True
    return False


def has_terminated_spa_after_application_withdrawal(item: NewsItem) -> bool:
    return is_regulatory_application_withdrawal(item.title) and _current_spa_cancellation_in_snippet(item.title, item.raw_snippet)


def infer_deal_status(title: str, stage: str) -> str:
    if stage == COMBINATION_APPROVAL_STAGE or current_combination_approval(title):
        return STATUS_REGULATORY_APPROVED
    if acquisition_payment_completed(title):
        return STATUS_COMPLETED
    if is_deal_failure_rebuttal(title):
        return STATUS_PROCESS
    title = current_action_after_background(title) or title
    buyout = current_buyout_after_ipo_withdrawal(title)
    if buyout:
        return infer_deal_status(buyout, "진행 중 딜/매각설")
    compact = _compact(title)
    dense = re.sub(r"\s+", "", compact)
    tender_context = tender_offer_claim_context(title)
    if tender_context:
        return "denied" if tender_context == "denied" else STATUS_REVIEW
    if is_completed_acquisition_diligence(title):
        return STATUS_PROCESS
    if is_unconfirmed_transaction_headline(title):
        return STATUS_REVIEW
    if is_filing_correction_request(title):
        return STATUS_REVIEW
    if is_regulatory_application_withdrawal(title):
        return STATUS_PROCESS
    if is_transaction_comment_or_demand(title):
        return STATUS_PROCESS if transaction_claim_context(title) == "requested" else STATUS_REVIEW
    if is_current_transaction_restart(title):
        return STATUS_PROCESS
    contract_state = contract_failure_state(title)
    if contract_state == "failed":
        return STATUS_FAILED
    if contract_state == "risk" and stage != "딜 무산/후속":
        return STATUS_PROCESS
    if "기술성평가" in dense:
        # Share the achieved/pending/denied evidence rules with the history
        # extractor. Import lazily because history also consumes taxonomy.
        from newsclipper.event_history import _capital_market_status_facts

        if "status:ipo-technical-evaluation-passed" in _capital_market_status_facts(title):
            # The evaluation is achieved even when the next IPO application
            # is only planned. This does not assert that the IPO is approved.
            return STATUS_ANNOUNCED
    if "매각" in dense and any(
        term in dense
        for term in ("투자설명서발송", "im발송", "티저레터발송")
    ):
        return STATUS_PROCESS
    future_ipo_application = bool(
        re.search(
            r"(?:연내|월내|분기내|내달|내주|내년|향후|오는20\d{2}년|20\d{2}년).{0,24}"
            r"(?:상장)?(?:예비심사|예심)(?:신청|청구)"
            r"(?!서제출|했다|했으며|했고|완료)",
            dense,
        )
        or re.search(
            r"(?:상장)?(?:예비심사|예심)(?:신청|청구).{0,10}"
            r"(?:예정|계획|목표|추진)",
            dense,
        )
    )
    if future_ipo_application:
        return STATUS_REVIEW
    if re.match(
        r"^[\"'‘’“”]*[가-힣a-z0-9&.+㈜-]{2,40}\s+"
        r"인수(?:\s+재도전)?\s+(?:채비|준비)\s*"
        r"(?:에\s*)?(?:나서는|나선|하는|중인)\s+"
        r"[가-힣a-z0-9&.+㈜-]{2,40}",
        compact,
        flags=re.IGNORECASE,
    ):
        # The named bidder is reported as preparing for a possible retry, not
        # as having entered a formal sale process.  Keep it as an observation.
        return STATUS_RUMOR
    if _is_active_pre_signing_process(compact):
        # ``SPA 체결 임박`` and ``본계약 앞둬`` describe a live negotiation,
        # not a signed agreement and not a free-standing market rumor.
        return STATUS_PROCESS
    if stage == "VC/스타트업 투자" and (
        is_fundraising_process_headline(title)
        or re.search(
            r"투자유치(?:를)?(?:추진|계획|예정|검토|나서|시동|착수|본격화|돌입)",
            dense,
        )
        or re.search(
            r"(?:시리즈[a-e]|프리[a-e]|프리ipo).{0,10}"
            r"(?:돌입|추진|계획|예정)",
            dense,
        )
    ):
        return STATUS_PROCESS
    if _is_delayed_or_uncertain_transaction_milestone(compact):
        return STATUS_PROCESS
    if is_current_sale_after_prior_acquisition_cancellation(title):
        # The cancelled buyer belongs to the previous lifecycle.  A question
        # about how long the renewed buyer search may take is current market
        # intelligence, but it is not a second failure announcement.
        return (
            STATUS_RUMOR
            if re.search(r"(?:갈까|될까|찾을까|언제|[?？])", title)
            else STATUS_PROCESS
        )
    if _is_uncertain_failure_reference(compact):
        return STATUS_REVIEW
    if (
        any(term in compact for term in ("자문단", "자문사", "인수 자문"))
        and any(term in compact for term in ("속내", "시선", "관심", "행보"))
        and not any(
            term in compact
            for term in (
                "본입찰",
                "예비입찰",
                "우선협상대상자",
                "인수의향서",
                "인수 추진",
                "인수 검토",
            )
        )
    ):
        # Hiring advisers can be a preparatory signal, but an article framed
        # around the bidder's "intent" or market attention is not proof that
        # the bidder has entered the sale process.
        return STATUS_REVIEW
    if stage == "딜 무산/후속":
        return STATUS_FAILED
    if not is_tentative_transaction_milestone(title) and any(
        term in compact
        for term in (
            "거래 종결",
            "인수 완료",
            "인수 종결",
            "매각 종결",
            "합병 종결",
            "매각 완료",
            "합병 완료",
            "잔금 완납",
            "대금 완납",
            "합병등종료보고서",
            "자산양수도종료보고서",
            "종료보고서",
        )
    ) or (
        "품었" in compact
        and any(term in compact for term in ("인수", "매입", "거래", "지분"))
    ):
        return STATUS_COMPLETED
    if has_current_contract_headline(title) or (
        not is_tentative_transaction_milestone(title)
        and any(
            term in compact
            for term in (
                "계약 체결",
                "계약체결",
                "인수 계약",
                "인수계약",
                "매각 계약",
                "합병 계약",
                "본계약",
                "주식양수도계약",
                "합병 결정",
            )
        )
    ) or (
        not is_tentative_transaction_milestone(title)
        and re.search(r"(?<![a-z])spa(?![a-z]).{0,8}체결", compact)
        and any(term in compact for term in ("인수", "매각", "지분", "주식"))
    ):
        return STATUS_SIGNED
    if not is_tentative_transaction_milestone(title) and any(
        term in compact
        for term in (
            "인수 결정",
            "매각 결정",
            "공개매수 결정",
            "지분 인수 결정",
            "지분 매각 결정",
        )
    ):
        return STATUS_ANNOUNCED
    if stage == "공정위/규제":
        return STATUS_REGULATORY
    if re.search(
        r"(?:인수|매각|합병|경영권|지분).{0,12}"
        r"(?:검토|저울질|논의|타진)",
        compact,
    ):
        return STATUS_REVIEW
    if _is_explicit_acquisition_intent(compact):
        return STATUS_REVIEW
    if has_transaction_rumor_expression(compact):
        return STATUS_RUMOR
    if (
        any(
            term in dense
            for term in (
                "쏠리는관심",
                "관심이쏠",
                "주목하는이유",
                "시장관심",
                "후보로거론",
            )
        )
        and not any(
            term in dense
            for term in (
                "본입찰",
                "예비입찰",
                "우선협상대상자",
                "인수의향서",
                "인수추진",
                "매각추진",
                "인수검토",
                "매각검토",
            )
        )
    ):
        # Market attention and named possible buyers are observations until a
        # bidder or seller is reported to have taken a process action.
        return STATUS_RUMOR
    if stage == "진행 중 딜/매각설":
        if (
            any(term in compact for term in ("회생계획 인가", "회생 계획 인가"))
            and re.search(r"(?:최종\s*)?인수\s*예정자", compact)
        ):
            return STATUS_PROCESS
        if is_tentative_transaction_milestone(title):
            return STATUS_RUMOR
        if any(term in compact for term in ("검토", "저울질", "논의", "타진")):
            return STATUS_REVIEW
        if any(
            term in compact
            for term in (
                "본입찰",
                "예비입찰",
                "우선협상대상자",
                "우협 선정",
                "실사 착수",
                "실사 돌입",
                "매각 주관사",
                "공개매각",
                "매각 추진",
                "인수 추진",
                "공개매수 추진",
            )
        ):
            return STATUS_PROCESS
        if re.search(
            r"(?:인수|매각|합병|경영권|공개매수).{0,12}"
            r"(?:가능성|거론|전망|관측|유력|물망|시사|여부|일까|되나|할까)"
            r"|(?:가능성|거론|전망|관측|유력|물망|시사).{0,12}"
            r"(?:인수|매각|합병|경영권|공개매수)",
            compact,
        ):
            return STATUS_RUMOR
        return STATUS_PROCESS
    if stage in {"전략적 투자", "VC/스타트업 투자", "확정 딜/공시"}:
        return STATUS_ANNOUNCED
    return STATUS_UNKNOWN


def is_current_sale_after_prior_acquisition_cancellation(title: str) -> bool:
    """Separate a renewed buyer search from the previously cancelled buyer.

    This deliberately requires three local facts: a completed acquisition
    cancellation before a headline break, elapsed-time wording that makes it
    historical, and a current ``새 주인 찾기`` process after the break.  A
    plain cancellation headline therefore remains terminal.
    """

    parts = re.split(r"(?:…|⋯|\.{3})", str(title or ""), maxsplit=1)
    if len(parts) != 2:
        return False
    prior, current = (re.sub(r"\s+", " ", part).strip().lower() for part in parts)
    prior_cancellation = re.search(
        r"(?:인수|매입).{0,16}(?:취소|철회|무산|불발)",
        prior,
    )
    if not prior_cancellation:
        return False
    historical_tail = prior[prior_cancellation.end() :]
    elapsed_time = bool(
        re.search(
            r"(?:후|뒤|이후|"
            r"(?:한|두|세|네|\d+)\s*(?:일|주|주일|개월|달|년)"
            r"(?:\s*(?:만|째|여))?)",
            historical_tail,
        )
    )
    if not elapsed_time:
        return False
    return bool(
        re.search(
            r"(?:새\s*주인|새주인).{0,18}(?:찾|물색)",
            current,
        )
    )


def infer_control_effect(text: str) -> str:
    compact = _compact(text)
    if is_non_control_capital_restructuring(compact):
        return CONTROL_NON_CONTROL
    if _is_internal_reorganization(compact):
        return CONTROL_INTERNAL_REORGANIZATION
    if _has_positive_minority_investment_after_negated_takeover(compact):
        return CONTROL_NON_CONTROL
    if is_named_business_transfer_transaction(compact):
        return CONTROL_BUSINESS_TRANSFER
    if _is_explicit_takeover_denial_strategic_investment(compact):
        return CONTROL_NON_CONTROL
    if any(term in compact for term in JOINT_CONTROL_TERMS):
        return CONTROL_JOINT
    if re.search(
        r"(?:경영권|최대주주(?:\s*지위)?).{0,30}"
        r"(?:넘어간다|이전된다|변경된다|상실한다)"
        r"|최대주주가.{0,12}(?:바뀐다|변경된다)",
        compact,
    ):
        return CONTROL_TRANSFER
    if _has_explicit_control_transfer_milestone(compact):
        return CONTROL_TRANSFER
    if _has_asserted_control_acquisition(compact):
        return CONTROL_TRANSFER
    percentages = _ownership_percentages(compact)
    if (
        percentages
        and max(percentages) <= 50
        and _is_speculative_control_interpretation(compact)
    ):
        # A reported minority holding is the current fact.  Phrases such as
        # ``경영권 인수를 위한 사전 작업`` are an analyst's interpretation,
        # not evidence that control has already transferred.
        return CONTROL_NON_CONTROL
    if any(term in compact for term in CONTROL_TRANSFER_TERMS):
        return CONTROL_TRANSFER
    if any(term in compact for term in BUSINESS_TRANSFER_TERMS):
        return CONTROL_BUSINESS_TRANSFER
    if re.search(
        r"50(?:\.0+)?\s*%\s*(?:\+|및)\s*1\s*주",
        compact,
        flags=re.IGNORECASE,
    ):
        # ``50%+1주`` is the conventional expression for a bare voting
        # majority.  Parsing only the percentage would incorrectly route an
        # explicit control acquisition to the minority-equity section.
        return CONTROL_TRANSFER
    if percentages and max(percentages) > 50:
        return CONTROL_TRANSFER
    if percentages and max(percentages) >= 50 and re.search(
        r"(?:인수|취득|확보|품).{0,40}(?:합병|최대\s*주주|자회사\s*편입)"
        r"|(?:합병|최대\s*주주|자회사\s*편입)[^…⋯]{0,40}(?:인수|취득|확보|품)", compact,
    ):
        # 12/02 "유진투자증권, 다올투자증권 지분 50% 인수…2년 내 합병 추진":
        # half the shares with a planned merger or top-holder status is a
        # takeover, not a minority stake beside the same deal's control card.
        return CONTROL_TRANSFER
    # A disclosed holding of 50% or less is minority ownership unless the same
    # evidence explicitly says it transfers control (handled above). This is
    # intentionally based on the current evidence unit, not a background
    # transaction found elsewhere in a search snippet.
    if percentages:
        return CONTROL_NON_CONTROL
    if any(term in compact for term in NO_CONTROL_TERMS):
        return CONTROL_NON_CONTROL
    return CONTROL_UNKNOWN


def _has_positive_minority_investment_after_negated_takeover(text: str) -> bool:
    compact = _compact(text)
    return bool(
        re.search(
            r"(?:경영권\s*)?인수\s*(?:아닌|아니라|대신|없이)"
            r".{0,30}(?:지분(?:율)?\s*(?:약\s*)?\d{1,3}(?:\.\d+)?\s*%"
            r"|\d{1,3}(?:\.\d+)?\s*%\s*(?:의\s*)?지분)"
            r".{0,24}(?:전략적\s*투자|지분\s*투자|소수\s*지분\s*(?:취득|투자))",
            compact,
            flags=re.IGNORECASE,
        )
    )


def is_transaction_action_negated_or_contrasted(title: str) -> bool:
    """Return true when every headline transaction verb is locally rejected.

    A bare keyword check mistakes contrastive strategy headlines such as
    ``사업 인수 검토 없이 자체 개발`` and ``사업 매각 대신 투자 확대``
    for live transactions.  Scope the rejection to the words immediately
    following each action and require *all* transaction actions in the title
    to be rejected, so ``매각 아닌 합병 추진`` can still describe a deal.

    This deliberately does not treat ordinary company denials such as
    ``인수 계획 없다`` as non-events.  Those remain useful rumor/response
    coverage under the existing denial policy.
    """

    headline = _compact(title)
    actions = list(
        re.finditer(
            r"(?:영업\s*양수|영업\s*양도|사업\s*양수|사업\s*양도|인수|매각|합병)",
            headline,
            flags=re.IGNORECASE,
        )
    )
    if not actions:
        return False

    # ``경영권 인수 아닌 지분 20% 전략적 투자`` rejects a takeover but
    # positively states a concrete minority investment. Let the existing
    # minority-equity taxonomy handle it instead of erasing the whole title.
    if _has_positive_minority_investment_after_negated_takeover(headline):
        return False

    local_contrast = re.compile(
        r"^\s*(?:(?:추진|검토|계획)(?:가|는|도)?\s*)?"
        r"(?:없이|아닌|아니라|대신|하지\s*않고|안\s*하고|않고|접고|접은|중단하고|중단해)",
        flags=re.IGNORECASE,
    )
    return all(
        local_contrast.match(headline[action.end() : action.end() + 24])
        for action in actions
    )


def is_named_business_transfer_transaction(title: str) -> bool:
    """Recognize a named company buying or selling an operating unit.

    Search headlines often insert a business description, a quote mark, or a
    disclosed amount between ``사업부`` and the transaction verb.  The plain
    phrase table therefore misses reports such as ``게임 사업부 15억달러에
    매각`` and ``자율이동로봇 사업 인수``.  Keep this title-led and require a
    named subject before a comma so generic strategy commentary stays out.
    """

    headline = _compact(title)
    if is_transaction_action_negated_or_contrasted(headline):
        return False
    if _is_explicit_business_unit_igwan(headline):
        return True
    if not re.match(
        r"^(?:(?:美|英|日|中|獨|佛|加|豪|印)\s*)?"
        r"[^,，]{2,60}\s*[,，]",
        headline,
    ):
        return False
    subject, remainder = re.split(r"[,，]", headline, maxsplit=1)
    subject = re.sub(
        r"^(?:美|英|日|中|獨|佛|加|豪|印)\s*",
        "",
        subject,
    ).strip(" \"'‘’“”")
    if subject in {
        "업계",
        "산업",
        "시장",
        "기업들",
        "회사들",
        "금융권",
        "외식업계",
        "사모펀드",
    }:
        return False
    business_unit = (
        r"(?:[가-힣a-z0-9&.+\-]{1,30}\s+){0,3}"
        r"(?:사업부문|사업부|영업부문|사업)"
    )
    amount = (
        r"(?:\d[\d,.]*\s*(?:조|억|만)?\s*"
        r"(?:원|달러|usd|유로|eur|파운드|gbp)?\s*(?:에|으로)?\s*)?"
    )
    direct_business_transfer = bool(
        re.search(
            rf"{business_unit}[\"'’”]?\s*{amount}"
            r"(?:인수|매각)(?:\s*(?:추진|검토|협상|예정|계획))?"
            r"(?=$|[\s.…,:;!?\"'’”\[])",
            remainder,
            flags=re.IGNORECASE,
        )
    )
    comprehensive_transfer = bool(
        re.search(
            rf"{business_unit}.{{0,32}}"
            r"(?:영업권|가맹점\s*계약|운영\s*조직|인력).{0,28}"
            r"(?:포괄\s*)?(?:양도|양수)"
            r"(?=$|[\s.…,:;!?\"'’”\[])",
            remainder,
            flags=re.IGNORECASE,
        )
    )
    company_sale = bool(
        re.search(
            r"(?:\d[\d,.천백십]*\s*(?:조|억|만)?\s*원?(?:에)?\s*)?"
            r"(?:인수한\s*)?(?:회사|법인)(?:를|을)?\s*"
            r"(?:\d[\d,.천백십]*\s*(?:조|억|만)?\s*원?(?:에)?\s*)"
            r"매각(?:한다|결정|추진|예정|계획)?"
            r"(?=$|[\s.…,:;!?\"'’”\[])",
            remainder,
            flags=re.IGNORECASE,
        )
    )
    return direct_business_transfer or comprehensive_transfer or company_sale


def _is_explicit_business_unit_igwan(title: str) -> bool:
    """Recognize a current transfer of a named operating unit.

    ``이관`` is also used for ordinary asset reclassification, so this path
    requires a business-unit noun and rejects tentative editorial wording.
    """

    compact = _compact(title)
    if any(
        term in compact
        for term in (
            "이관 무게",
            "이관 가능성",
            "이관 검토",
            "이관 시나리오",
            "이관 여부",
        )
    ):
        return False
    return bool(
        re.search(
            r"(?:사업부문|사업부|영업부문)(?:를|을)?"
            r".{0,18}(?:연내\s*|올해\s*)?이관"
            r"(?:한다|하기로|예정|추진|결정|완료)?"
            r"(?=$|[\s.…,:;!?\"'’”\[])",
            compact,
            flags=re.IGNORECASE,
        )
    )


def _ownership_percentages(text: str) -> list[float]:
    percentage_patterns = (
        r"(?:지분(?:율)?|주식|의결권|보유\s*지분)\s*(?:약\s*)?"
        r"(\d{1,3}(?:\.\d+)?)\s*%",
        r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:의\s*)?(?:지분|주식|의결권)",
        r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:를|을)?\s*(?:취득|인수|보유|매입|확보|확대)",
    )
    return [
        float(value)
        for pattern in percentage_patterns
        for value in re.findall(pattern, text)
        if float(value) <= 100
    ]


def _is_speculative_control_interpretation(text: str) -> bool:
    return bool(
        re.search(
            r"(?:경영권\s*)?(?:인수|확보).{0,16}"
            r"(?:사전\s*작업|포석)"
            r"|(?:사전\s*작업|포석)"
            r".{0,16}(?:경영권\s*)?(?:인수|확보)",
            text,
        )
    )


def _has_explicit_control_transfer_milestone(text: str) -> bool:
    """Let a concluded management-rights action outrank minority math."""

    if is_tentative_transaction_milestone(text):
        return False
    control_action = (
        r"(?:경영권\s*(?:인수|매각|이전|양수도)|"
        r"최대주주\s*변경|주식양수도)"
    )
    milestone = r"(?:본계약|계약(?:\s*체결)?|결정|체결|완료|종결)"
    return bool(
        re.search(rf"{control_action}.{{0,24}}{milestone}", text)
        or re.search(rf"{milestone}.{{0,24}}{control_action}", text)
    )


def _structured_control_effect(item: NewsItem) -> str:
    """Prefer DART's structured relationship over a generic report title."""

    if item.origin != "dart" or not isinstance(item.metadata, dict):
        return CONTROL_UNKNOWN
    metadata = item.metadata
    transaction_type = str(metadata.get("transaction_type") or "").lower()
    if transaction_type == "asset-transfer":
        evidence = _compact(current_event_evidence_text(item))
        if any(term in evidence for term in BUSINESS_TRANSFER_TERMS):
            return CONTROL_BUSINESS_TRANSFER
        return CONTROL_UNKNOWN
    if transaction_type != "merger":
        return CONTROL_UNKNOWN
    if metadata.get("internal_reorganization") is True:
        return CONTROL_INTERNAL_REORGANIZATION
    return CONTROL_UNKNOWN


def _is_explicit_takeover_denial_strategic_investment(text: str) -> bool:
    """Recognize an explicit denial of takeover intent paired with an SI stake."""

    compact = _compact(text)
    has_takeover_denial = bool(
        re.search(
            r"(?:경영권\s*)?인수.{0,8}?"
            r"(?:안냐|아냐|아니다|아니야|아닌(?:\s+것)?|아니라고)",
            compact,
        )
    )
    has_strategic_stake = bool(
        re.search(
            r"(?:지분.{0,10})?전략적\s*(?:지분\s*)?투자",
            compact,
        )
    )
    return has_takeover_denial and has_strategic_stake


def has_current_named_internal_merger(item: NewsItem) -> bool:
    """Bind an explicit subsidiary relationship to both current merger parties."""
    roles = item.metadata.get("transaction_party_roles", {})
    if not isinstance(roles, dict) or not re.search(r"흡수\s*합병", item.title):
        return False
    survivors = roles.get("surviving_company", [])
    absorbed = roles.get("dissolving_company", [])
    if isinstance(survivors, str):
        survivors = [survivors]
    if isinstance(absorbed, str):
        absorbed = [absorbed]
    if not isinstance(survivors, list) or not isinstance(absorbed, list):
        return False
    for parent in survivors:
        for child in absorbed:
            if not isinstance(parent, str) or not isinstance(child, str) or parent == child:
                continue
            pattern = (
                rf"(?<![가-힣A-Za-z0-9]){re.escape(parent)}(?:은|는|이|가)?\s*[,，]?\s*"
                rf"(?:자신의\s*|완전\s*|100%\s*)?(?:자회사|계열사)\s+"
                rf"{re.escape(child)}(?:을|를)?\s*(?:와의\s*|와\s*)?흡수\s*합병"
            )
            for clause in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", item.title + "\n" + item.raw_snippet):
                if re.search(r"과거|지난해|작년|당시|경쟁사|타사|다른\s*(?:회사|그룹)", clause):
                    continue
                if re.search(r"(?:합병|자회사).{0,18}(?:아니|않|부인|사실\s*무근|철회|취소)", clause):
                    continue
                if re.search(pattern, clause):
                    return True
    return False


def _is_internal_reorganization(text: str) -> bool:
    """Recognize mergers that reorganize entities under the same owner."""

    compact = _compact(text)
    if parent_absorption_parties(text):
        # A named subsidiary absorbing its own named parent changes the legal
        # structure; its existing parent's 100% holding is not a new takeover.
        return True
    # The main action can reorganize existing ownership without a merger.
    # A cancelled sponsor holding is not a purchase price or a new owner;
    # later "sale momentum" language does not change that event's nature.
    main_clause = re.split(r"…|⋯|\.{3}", compact, maxsplit=1)[0]
    if not re.search(
        r"(?:경영권|회사|사업부|지분).{0,12}(?:인수|매각).{0,12}(?:계약|완료|종결)|"
        r"최대주주\s*변경|외부\s*(?:매각|인수)",
        main_clause,
    ):
        if (
            re.search(r"(?:지분|주식).{0,32}(?:전량|무상)\s*소각", main_clause)
            and not re.search(r"자사주|자기\s*주식", main_clause)
        ):
            return True
        if re.search(r"계열사\s*(?:간\s*)?지분\s*(?:정리|이관|재배치)", main_clause):
            return True
    has_merger = any(
        term in compact
        for term in ("합병", "흡수합병", "통합", "그룹 내부 재편", "그룹내 재편")
    )
    if not has_merger:
        return False
    # "Subsidiary" describes a relationship to its owner, not automatically
    # to the headline acquirer. Explicit competitors and a different named
    # parent are external parties even when the merger absorbs a subsidiary.
    if re.search(r"(?:경쟁사|타사|다른\s*(?:회사|기업|그룹)|타\s*그룹).{0,40}(?:자회사|계열사)", compact):
        return False
    subject = re.match(r"\[?(?P<party>[가-힣a-z0-9&.·-]{2,40})(?:,|\s)", compact)
    if subject:
        parent = subject.group("party")
        descriptors = {
            "완전", "보유", "산하", "비상장", "상장", "주요", "핵심", "직속",
            "국내", "해외", "미국", "일본", "중국", "유럽", "한국", "현지",
            "물류", "부동산", "금융", "보험", "바이오", "제약", "제조", "판매", "생산",
        }
        for owner in re.finditer(
            r"(?P<party>[가-힣a-z0-9&.·-]{2,40})\s+(?:완전\s*|100%\s*)?(?:자회사|계열사)",
            compact,
        ):
            if (
                owner.group("party").endswith(("을", "를"))
                and re.match(r"로\s*(?:편입|전환|만들)", compact[owner.end():])
            ):
                # "A가 B를 100% 자회사로 편입" names B as the subsidiary
                # object, not as a separate parent owning the subsidiary.
                continue
            name = owner.group("party").removesuffix("의")
            if not owner.group("party").endswith("의") and re.fullmatch(
                r"(?:(?:특수|산업용|의료용|전자|고순도)\s*가스|정밀\s*화학|"
                r"반도체|자동차\s*부품|정보\s*기술|소프트웨어|재생\s*에너지)", name,
            ):
                # An industry modifier is not an independently named owner.
                # Keep explicit 'B의 자회사' and unknown names conservative.
                continue
            if re.fullmatch(
                r"(?:발행|교부|출자|투자)(?:해|하여|하고|하며)|통해|위해", name
            ):
                # The token immediately before "자회사" can be a connective
                # verb ("신주 발행해 자회사 흡수합병"), not another owner.
                continue
            if name != parent and name not in descriptors:
                return False
    explicit_internal = any(
        term in compact
        for term in (
            "자회사 통합",
            "자회사 흡수합병",
            "자회사를 흡수합병",
            "자회사와 합병",
            "자회사와의 합병",
            "계열사 통합",
            "계열사 흡수합병",
            "계열사를 흡수합병",
            "계열사와 합병",
            "계열사와의 합병",
            "계열사 간 합병",
            "계열사간 합병",
            "그룹 내부 합병",
            "그룹내 합병",
            "그룹 내부 재편",
            "그룹내 재편",
            "완전자회사",
            "완전 자회사",
            "100% 자회사",
            "100%자회사",
        )
    )
    if not explicit_internal:
        return False
    return not any(
        term in compact
        for term in (
            "경영권 매각",
            "경영권 인수",
            "최대주주 변경",
            "최대주주변경",
            "외부 매각",
        )
    )


@lru_cache(maxsize=2048)
def is_explicit_internal_business_transfer(title: str, snippet: str) -> bool:
    """Bind the current intra-group relationship to the headline's unit deal."""
    if not is_named_business_transfer_transaction(title):
        return False
    unit = business_unit_transaction_evidence(title, snippet)
    seller, buyer = str(unit.get("seller") or ""), str(unit.get("buyer") or "")
    if not seller or not buyer:
        return False
    clauses = re.split(r"(?<=[.!?])\s+|[|\r\n]+", snippet)
    different_event = re.compile(r"^\s*(?:한편|이와\s*(?:별개|별도)로|별도로|다른\s*거래)")

    def mentions(text: str, company: str) -> bool:
        return bool(re.search(
            rf"(?<![가-힣a-z0-9]){re.escape(company)}"
            r"(?:의|은|는|이|가|을|를|와|과|에|에서)?(?=$|[\s,.'\"’”()·])",
            text, re.I,
        ))

    def bound_transaction(text: str) -> bool:
        if different_event.search(text) or re.search(r"과거|지난(?:해|달|주)|작년|전년", text):
            return False
        if mentions(text, seller) and mentions(text, buyer):
            return True
        # A named seller's explicitly stated transaction target may describe
        # the same unit more formally than the headline (방산/특수사업부).
        return bool(
            mentions(text, seller)
            and re.search(r"(?:인수|매각|거래|양도|양수)\s*대상", text)
            and re.search(r"사업부|사업|영업부문", text)
        )

    for index, clause in enumerate(clauses):
        if different_event.search(clause):
            continue
        if re.search(r"과거|지난(?:해|달|주)|작년|전년|(?:과거|종전|이전)에|아니|아닌|외부\s*(?:매각|인수)|다른\s*그룹", clause):
            continue
        if not re.search(
            r"(?:계열사|계열회사)\s*간\s*(?:영업\s*양수도|사업\s*양수도|사업부\s*이관)"
            r"|(?:그룹\s*(?:내|내부)|동일\s*그룹).{0,20}(?:영업\s*양수도|사업\s*양수도|사업부\s*이관)",
            clause,
        ):
            continue
        if not re.search(r"이번|이날|양사|계약(?:을)?\s*체결|이사회\s*승인", clause):
            continue
        if bound_transaction(clause):
            return True
        # "양사" may refer to an adjacent, explicitly bound transaction.
        # A sentence naming a different pair cannot borrow that antecedent.
        named_pair = re.search(
            r"([가-힣a-z0-9&.+-]{2,40}?)(?:와|과|·|및)\s*"
            r"([가-힣a-z0-9&.+-]{2,40}?)(?:은|는|이|가)(?=\s|,|$)",
            clause, re.I,
        )
        if named_pair and not all(
            mentions(clause, company) for company in (seller, buyer)
        ):
            continue
        if re.search(r"양사|이번\s*거래|이\s*거래|해당\s*거래", clause) and any(
            bound_transaction(clauses[neighbor])
            for neighbor in (index - 1, index + 1)
            if 0 <= neighbor < len(clauses)
        ):
            return True
    return False


def _is_existing_direct_stake_increase(title: str, snippet: str) -> bool:
    if is_existing_subsidiary_stake_increase(title, snippet):
        return True
    headline = _compact(title)
    detail = _compact(snippet)
    if not re.search(r"지분.{0,22}(?:인수|취득|매입)", headline):
        return False
    if re.search(r"경영권\s*(?:인수|취득|확보)|최대주주\s*(?:변경|등극)", headline):
        return False
    return bool(re.search(
        r"직접\s*지분율.{0,14}(?:기존|현재).{0,14}(?:확대|늘어|높아)|"
        r"(?:기존|현재).{0,8}직접\s*지분율.{0,18}(?:확대|늘어|높아)",
        detail,
    ))


def is_existing_subsidiary_stake_increase(title: str, snippet: str = "") -> bool:
    """Bind an achieved increase to the already-owned subsidiary in the title."""
    headline = _compact(title)
    if re.search(r"경영권\s*(?:인수|취득|확보)|최대주주\s*(?:변경|등극)", headline):
        return False
    target = re.search(r"(?P<name>[가-힣a-z0-9&.]{2,40})(?:의)?\s+지분\s*(?:추가\s*)?(?:확대|확보|매입|인수|취득)", headline)
    if not target:
        return False
    name = target['name']
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", _compact(snippet)):
        if re.search(r"지난해|작년|과거|당시|(?:19|20)\d{2}년|별개\s*거래", clause):
            continue
        if not re.search(rf"자회사(?:인)?\s*{re.escape(name)}(?:의)?\s*지분", clause):
            continue
        if re.search(r"경영권\s*(?:인수|취득|확보)|최대주주\s*(?:변경|등극)", clause):
            continue
        if re.search(r"지분(?:을|은|이)?\s*추가\s*(?:확보|취득|매입)(?:하면서|했다|한|해|했)", clause):
            return True
    return False


def _has_explicit_continuing_group_control(text: str) -> bool:
    """Direct ownership can move while the ultimate controller stays put."""
    compact = _compact(text)
    continuing = re.search(
        r"최종\s*지배(?:력|주주|권)(?:은|는|이|가)?.{0,28}(?:유지|그대로|변동\s*없)",
        compact,
    )
    if not continuing:
        return False
    clause = compact[continuing.start():continuing.end() + 16]
    return not re.search(r"유지되지|유지하지|유지할지|유지\s*여부|유지.{0,6}(?:불확실|미정|의문)", clause)


def is_active_named_sale_process(item: NewsItem) -> bool:
    """Recover a named sale only from a current, subject-bound process clause."""

    title = _compact(item.title)
    if re.search(
        r"(?:매각|인수).{0,12}(?:무산|철회|결렬|취소|중단|완료|이후|후\s)|"
        r"(?:목표주가|투자의견|실적.{0,8}전망)",
        title,
    ) or is_transaction_action_negated_or_contrasted(title):
        return False
    # A current, named search for a new owner is itself sale-process evidence.
    # Do not require a search snippet about another company in a mixed headline
    # to supply the missing transaction verb or a later milestone.
    search_title = _compact(headline_primary_transaction_clause(item.title))
    search_title = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", search_title)
    search_target = _compact(headline_primary_transaction_target(search_title))
    if (
        search_target
        and not re.fullmatch(r"[가-힣]{2,3}", search_target)
        and search_target not in {"회사", "기업", "사업", "새 주인"}
        and not re.search(
            r"(?:씨$|구직|사용자|노조|반려|유기동물|강아지|고양이|"
            r"부동산|아파트|주택|청사|건물|상가|오피스텔)",
            search_target,
        )
        and re.fullmatch(
            rf"{re.escape(search_target)}\s*[,，]?\s*새\s*주인\s*"
            r"찾(?:는다|기\s*(?:속도|본격화|착수|재개))[.!]?",
            search_title,
        )
    ):
        return True
    subjects = {
        match.group("subject")
        for match in re.finditer(
            r"(?P<subject>[가-힣a-z][가-힣a-z0-9&.]{1,39})"
            r"(?:\s+(?:[가-힣a-z0-9]+\s+)?사업부?)?\s+(?:재)?매각",
            title,
        )
    }
    if match := re.search(
        r"새\s*주인\s*찾는\s+(?P<subject>[가-힣a-z][가-힣a-z0-9&.]{1,39})",
        title,
    ):
        subjects.add(match.group("subject"))
    subjects.difference_update({"사업", "사업부", "회사", "기업", "부동산", "아파트", "지분"})
    if not subjects:
        return False

    active = False
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", item.raw_snippet):
        if re.search(r"(?:지난해|과거|당시|종전|작년|추진했었|진행했었)", clause):
            continue
        if not any(
            re.search(
                rf"(?<![가-힣a-z0-9]){re.escape(subject)}"
                r"(?:이|가|은|는|을|를|의|에서)?(?![가-힣a-z0-9])",
                clause.lower(),
            )
            for subject in subjects
        ):
            continue
        dense = re.sub(r"\s+", "", clause.lower())
        if re.search(
            r"(?:매각|협상).{0,30}(?:무산됐다|무산됐|철회했다|결렬됐다|중단했다|"
            r"추진하지|계획없|검토하지|볼수없|사실이아니)",
            dense,
        ):
            return False
        if re.search(
            r"매각(?:작업|절차|협상)?(?:이|을|에|은|는)?"
            r".{0,18}(?:순항중|진행중|협의중|협상중|추진중|나서면서|"
            r"잠재인수자.{0,8}물색|조건.{0,8}협상|법인분할.{0,4}추진)",
            dense,
        ):
            active = True
    return active


def current_event_evidence_text(item: NewsItem) -> str:
    """Return evidence tied to the transaction asserted by the headline.

    Search snippets often append a comparison or a previous deal. A snippet
    clause is reusable for transaction facts only when it contains a company
    also found in the title. Vague headlines without a transaction anchor keep
    the snippet as a fail-open fallback.
    """

    snippet = _transaction_local_snippet(item)
    return " ".join(value for value in (item.title, snippet) if value).strip()


def merger_closing_clause(item: NewsItem) -> str:
    """Bind a retrospective closing headline to the effective merger date.

    Earlier bidders' failed attempts, contract prices and regulatory reviews
    in a long timeline are not facts about the operative closing.
    """
    if (item.origin == "dart" or not item.published_at or item.published_at.tzinfo is None
            or "합병" not in item.raw_snippet or "흡수" not in item.raw_snippet
            or not re.search(r"(?:M&A|인수|합병)\s*(?:마침표|대장정\s*마무리)", item.title, re.I)
            or re.search(r"무산|불발|결렬|해제|파기|철회|중단|취소|연기|예정|전망|눈앞|임박|[?？]", item.title)):
        return ""
    subject = re.search(r"([가-힣A-Za-z0-9&.]{2,30})\s+(?:\d+년(?:\s*만에)?\s*)?(?:M&A|인수|합병)\s*(?:마침표|대장정)", item.title, re.I)
    if not subject or subject[1] not in item.raw_snippet:
        return ""
    published = item.published_at.astimezone(timezone(timedelta(hours=9))).date()
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", item.raw_snippet):
        match = re.search(r"합병\s*기일(?:인|은)?\s*(?:지난\s*)?(?:([0-9]{1,2})월\s*)?([0-9]{1,2})일"
                          r".{0,55}?([가-힣A-Za-z0-9&.]{2,30})에\s*흡수(?:된다|됐다|되었다)(?:[.。]|$)", clause)
        if (match and int(match[1] or published.month) == published.month
                and 1 <= int(match[2]) <= published.day
                and (subject[1] in clause or any(subject[1] in part and match[3] in part for part in item.raw_snippet.split("|")))
                and not re.search(r"예정|계획|목표|오는|다음|내년|지난해|작년|과거|가정|조건|\d{4}년", clause)):
            return clause.strip()
    return ""


def _transaction_local_snippet(item: NewsItem) -> str:
    if item.origin == "dart":
        return item.raw_snippet
    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    if target := metadata.get("_full_purchase_target"):
        # A report of a current signed purchase can recap the same buyer's
        # preferred-bidder or bidding status for a wholly different company.
        return " ".join(clause for clause in re.split(r"(?<=[.!?])\s+|[。|]", item.raw_snippet)
                        if target in re.sub(r"\s+", "", clause.casefold())
                        and not re.search(r"우선\s*협상|우협|본입찰|예비입찰|지난해|작년", clause))
    if closing := merger_closing_clause(item):
        metadata["event_evidence_snippet"] = closing
        return closing
    candidates = metadata.get("company_candidates_by_source")
    title_companies: list[str] = []
    snippet_companies: list[str] = []
    if isinstance(candidates, dict):
        raw_title_companies = candidates.get("title")
        if isinstance(raw_title_companies, list):
            title_companies = [
                _compact_entity_evidence(value)
                for value in raw_title_companies
                if _compact_entity_evidence(value)
            ]
        raw_snippet_companies = candidates.get("snippet")
        if isinstance(raw_snippet_companies, list):
            snippet_companies = [
                _compact_entity_evidence(value)
                for value in raw_snippet_companies
                if _compact_entity_evidence(value)
            ]

    headline_has_anchor = bool(
        re.search(
            r"(?:인수|매각|합병|공개매수|지분|주식|영업양수|영업양도|"
            r"투자\s*유치|상장\s*(?:예비심사|예심)|ipo)",
            item.title,
            flags=re.IGNORECASE,
        )
    )
    # The extractor may identify a company only in the snippet even though
    # the exact same name appears later in a quoted/feature-style headline.
    compact_title = _compact_entity_evidence(item.title)
    title_companies.extend(
        company for company in snippet_companies
        if headline_has_anchor and company in compact_title and company not in title_companies
    )
    if not title_companies:
        selected = "" if headline_has_anchor else item.raw_snippet
        metadata["event_evidence_snippet"] = selected
        return selected

    clauses = [
        value.strip()
        for value in re.split(
            r"(?<=[.!?])\s+|[。]|(?:\s*[|]\s*)",
            item.raw_snippet,
        )
        if value.strip()
    ]
    selected_clauses: list[str] = []
    title_milestones = _transaction_milestone_kinds(item.title)
    # Resolve a title party's named counterpart once, from an ownership clause.
    # This supports an omitted buyer in "SK텔레콤과 새 SPA를 체결했다" without
    # admitting an unrelated transaction merely because it has the same stage.
    linked_parties = set(title_companies)
    contract_counterparties = [
        _compact_entity_evidence(match.group(1))
        for clause in clauses
        for match in re.finditer(r"([가-힣A-Za-z][가-힣A-Za-z0-9&.]{1,30})(?:과|와)\s*(?:주식매매계약|주식양수도계약|거래\s*구조)", clause)
    ]
    for clause in clauses:
        dense_clause = _compact_entity_evidence(clause)
        if any(company in dense_clause for company in title_companies) and re.search(
            r"(?:지분|주식|경영권).{0,30}(?:보유|인수|매각)|주주", clause,
        ):
            linked_parties.update(
                company for company in snippet_companies + contract_counterparties
                if company in dense_clause
            )
    background_clauses: list[str] = []
    for original_clause in clauses:
        clause = current_transaction_clause(original_clause, reference_year=item.published_at.year if item.published_at else None)
        if clause != original_clause and re.search(
            r"지난해|작년|재작년|과거|종전|당시|예전|기존\s*계약|첫\s*거래|지난\s*\d{1,2}월",
            original_clause,
        ) and any(company in _compact_entity_evidence(original_clause) for company in title_companies):
            background_clauses.append(original_clause)
        if not clause:
            continue
        compact_clause = _compact_entity_evidence(original_clause)
        links_title_company = any(
            company in compact_clause for company in title_companies
        )
        if not links_title_company and is_current_transaction_restart(item.title) and re.search(
            r"(?:새로|새롭게|새로운|재체결)", clause,
        ):
            links_title_company = any(company in compact_clause for company in linked_parties)
        shares_current_milestone = bool(
            title_milestones.intersection(
                _transaction_milestone_kinds(clause)
            )
        )
        if not links_title_company and not shares_current_milestone:
            continue
        if shares_current_milestone and re.match(
            r"^\s*(?:앞서|과거|이전|지난해|종전|한편|반면|비교하면|"
            r"비교\s+사례|다른\s+사례로)",
            clause,
        ):
            continue
        if not re.search(
            r"(?:인수|매각|합병|공개매수|지분|주식|영업양수|영업양도|"
            r"투자|유치|상장|ipo|계약|입찰|우선협상|철회|무산|종결)",
            clause,
            flags=re.IGNORECASE,
        ):
            continue
        selected_clauses.append(clause)
    if not selected_clauses and not snippet_companies:
        # Some search snippets continue the headline with an omitted subject:
        # "전략적 투자자로 참여했다. 경영권 변동은 없다."  With no
        # competing company named, these clauses are safer than discarding the
        # explicit control condition. Retrospective lead-ins still stay out.
        selected_clauses = [
            current_transaction_clause(clause, reference_year=item.published_at.year if item.published_at else None)
            for clause in clauses
            if not re.match(
                r"^\s*(?:앞서|과거|이전|지난해|종전|당시|한편|반면|"
                r"비교하면|비교\s+사례|다른\s+사례로|예컨대)",
                clause,
            )
            and re.search(
                r"(?:인수|매각|합병|공개매수|지분|주식|투자|유치|상장|"
                r"ipo|계약|입찰|우선협상|철회|무산|종결|경영권)",
                clause,
                flags=re.IGNORECASE,
            )
        ]
    selected = " ".join(clause for clause in selected_clauses if clause)
    metadata["event_evidence_snippet"] = selected
    metadata["event_background_snippet"] = " ".join(background_clauses)
    return selected


def _compact_entity_evidence(value: object) -> str:
    return re.sub(r"[^가-힣a-z0-9&]", "", str(value or "").lower())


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


def _is_uncertain_failure_reference(text: str) -> bool:
    """Return true when failure is discussed as an option, not an outcome."""

    if has_only_conditional_failure(text):
        return True
    compact = _compact(text)
    contract_state = contract_failure_state(text)
    if contract_state == "failed":
        return False
    if re.search(
        r"(?:(?:결국|끝내|최종|공식).{0,12})?무산\s*"
        r"(?:됐다|되었다|확정(?:됐다|되었다)?|결정(?:됐다|되었다|했다)?)"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        compact,
    ):
        return False
    if re.search(
        r"(?:철회|취소|중단)\s*(?:결정|확정)\s*"
        r"(?:여부|할지|하나|가능성|검토|논의|[?？])",
        compact,
    ):
        return True
    if re.search(
        r"(?:철회|취소|중단)\s*"
        r"(?:결정(?:했다|됐다|되었다|해|으로)?|확정(?:됐다|되었다)?|"
        r"발표|했다|됐다|되었다|하기로)"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        compact,
    ):
        return False
    if re.search(
        r"무산\s*(?:되나|될까|되나\?|될까\?|가능성|우려|위기|"
        r"여부|전망|관측|시나리오|설|[?？]|"
        r"될\s*(?:가능성|우려|위기|수도|전망|관측)|"
        r"될\s*수\s*(?:있|도)|될지도)",
        compact,
    ):
        return True
    if contract_state == "risk":
        return True
    return bool(
        re.search(
            r"(?:매각|인수|합병|거래)\s*(?:혹은|또는)\s*"
            r"(?:철회|취소|중단)"
            r"|(?:철회|취소|중단)\s*(?:가능성|가능할지|여부|검토|논의|"
            r"관측|전망|거론|시나리오|카드|론|설)"
            r"|(?:철회|취소|중단)(?:할까|하나|하나\?|할지|냐)",
            compact,
        )
    )


def infer_investor_type(text: str) -> str:
    compact = _compact(text)
    if any(term in compact for term in ("cvc", "기업형 벤처캐피탈", "사내 벤처캐피탈")):
        return INVESTOR_CVC
    if any(term in compact for term in ("벤처캐피탈", " vc ", "vc투자", "액셀러레이터")):
        return INVESTOR_VC
    if any(term in compact for term in ("pef", "사모펀드", "pe ", "프라이빗에쿼티", "투자목적회사")):
        return INVESTOR_PE
    if any(term in compact for term in ("전략적 투자", "전략적투자", "si ", "사업 제휴", "사업협력")):
        return INVESTOR_CORPORATE
    return INVESTOR_UNKNOWN


def is_samsung_sdi_display_stake_sale_title(title: str) -> bool:
    """Identify the Samsung Display stake-sale event without a global SDC alias."""

    compact = _compact(title)
    dense = re.sub(r"\s+", "", compact)
    has_target = any(
        term in dense
        for term in (
            "삼성디스플레이",
            "삼디플",
            "디스플레이지분",
        )
    ) or bool(re.search(r"(?<![a-z0-9])sdc(?![a-z0-9])", compact))
    return "삼성sdi" in dense and has_target and "매각" in dense


def is_active_samsung_sdi_display_stake_sale(
    title: str,
    snippet: str = "",
) -> bool:
    """Require current-process evidence for Samsung Display sale analysis.

    Several syndicated broker notes name the transaction only as a valuation
    premise.  The special event alias may keep those articles together, but it
    must not turn a historical or purely prospective note into a fresh deal.
    """

    if not is_samsung_sdi_display_stake_sale_title(title):
        return False

    evidence = _compact(f"{title} {snippet}")
    if re.search(
        r"(?:지난해|작년|과거|이미).{0,32}"
        r"(?:지분\s*)?매각.{0,12}(?:완료|종결|마쳤|끝냈)",
        evidence,
    ):
        return False

    if _has_explicit_current_deal_action(title):
        return True

    snippet_compact = _compact(snippet)
    snippet_dense = re.sub(r"\s+", "", snippet_compact)
    has_same_parties = "삼성sdi" in snippet_dense and any(
        term in snippet_dense
        for term in ("삼성디스플레이", "삼디플", "sdc")
    )
    has_stake_sale = bool(
        re.search(r"지분.{0,8}매각|매각.{0,8}지분", snippet_compact)
    )
    has_live_process = bool(
        re.search(
            r"(?:매각|지분).{0,36}"
            r"(?:추진\s*중|추진하고|착수|주관사\s*선정|"
            r"원매자.{0,12}협상|매각\s*절차.{0,12}진행)",
            snippet_compact,
        )
    )
    return has_same_parties and has_stake_sale and has_live_process


def infer_geography(item: NewsItem) -> str:
    engagement = shareholder_engagement_evidence(item.title, item.raw_snippet)
    if engagement.get("source") == "explicit_public_transaction_opposition":
        countries = {row["country"] for row in validated_geography_subjects(item)
                     if row["name"] == engagement["company"]}
        if len(countries) == 1:
            return GEO_DOMESTIC if countries == {"KR"} else GEO_FOREIGN
        return GEO_UNKNOWN
    verified = verified_transaction_geography(item)
    if verified:
        return verified
    metadata_geography = _metadata_geography(item.metadata)
    if metadata_geography:
        return metadata_geography

    # IPOs have an issuer and a listing venue, not an acquirer and a target.
    # Therefore foreign-market or investor background must never manufacture
    # an inbound/outbound M&A direction.
    if is_specific_ipo_event(item.title, ""):
        return _infer_ipo_issuer_geography(item)

    if is_samsung_sdi_display_stake_sale_title(item.title):
        # Some reports recap Samsung SDI's foreign joint ventures in their
        # snippets.  Those are financing background, not parties to this
        # domestic Samsung Display stake sale.
        return GEO_DOMESTIC

    if (
        "골프존홀딩스" in item.title.lower()
        and "공개매수" in item.title.lower()
        and any(
            term in item.title.lower()
            for term in ("제동", "반대", "철회", "중단")
        )
    ):
        return GEO_DOMESTIC

    compact_title = _compact(item.title)
    if (
        "공차" in compact_title
        and any(term in compact_title for term in ("베인캐피탈", "베인캐피털"))
        and any(term in compact_title for term in ("인수", "매각", "새 주인"))
    ):
        # Gong Cha's Korean operation is the target of this foreign-PE deal.
        # The bare global brand is otherwise treated as foreign, so retain
        # this transaction-specific direction instead of changing every use.
        return GEO_INBOUND

    from newsclipper.target_market import foreign_partner_buyer
    if foreign_partner_buyer(item):
        return GEO_FOREIGN
    headline_geography = _headline_transaction_geography(transaction_geography_headline(item.title))
    if headline_geography:
        return headline_geography

    structured_dart_geography = _structured_dart_acquisition_geography(item)
    if structured_dart_geography:
        return structured_dart_geography

    text = _compact(_geography_evidence_text(item))
    # Every OpenDART filing has a Korean reporting issuer even when the
    # counterparty named in the filing is foreign.
    has_korean = (
        item.origin == "dart"
        or _has_known_korean_company_metadata(item)
        or any(
            _contains_geography_term(text, term)
            for term in KOREAN_PARTY_TERMS
            if term not in {"국내", "한국"}
        )
        or _has_korean_party_context(text)
    )
    has_foreign_actor = any(
        _contains_geography_term(text, term) for term in FOREIGN_ACTOR_TERMS
    )
    has_foreign_context = _has_foreign_party_context(text)

    if has_korean and (has_foreign_actor or has_foreign_context):
        target_first_direction = _target_first_direction(item.title)
        if target_first_direction:
            return target_first_direction
        # Party order is not transaction direction. When the title does not
        # identify who buys/invests in whom and the two nationalities are only
        # recoverable from surrounding evidence, retain a neutral cross-border
        # label instead of guessing inbound or outbound.
        return GEO_CROSS_BORDER
    if has_foreign_actor or has_foreign_context:
        return GEO_FOREIGN
    if has_korean:
        return GEO_DOMESTIC
    if is_specific_startup_funding_event(item.title, item.raw_snippet) and is_foreign_news_desk(item):
        # A foreign-news desk is useful negative context for a translated
        # funding headline. Won conversions and Hangul names cannot establish
        # a Korean party when the feed has omitted the issuer's nationality.
        return GEO_FOREIGN
    if _has_strong_domestic_transaction_evidence(item):
        return GEO_DOMESTIC
    return GEO_UNKNOWN


def verified_transaction_geography(item: NewsItem) -> str:
    """Separate a proved Korean connection from an unproved deal direction.

    Evidence belongs to the actual legal entity in a current transaction role.
    A parent's country cannot be inherited by an overseas subsidiary or brand.
    An empty result means no accepted evidence; ``unknown`` means accepted but
    insufficient or contradictory evidence and must not fall back to a guess.
    """

    parties = validated_geography_parties(item)
    asset = transaction_asset_location(item)
    korean_operation = bool(korean_transaction_target_operations(item))
    if not parties and not asset:
        # The target's Korean operation is proved, but the brand/operator's
        # incorporation and an unnamed buyer's country are not inferred.
        if korean_operation:
            # Preserve an explicit buyer/target direction already stated in
            # the headline before using the less specific operation scope.
            return _headline_transaction_geography(item.title) or GEO_KOREA_RELATED
        return ""
    entity_countries: dict[str, set[str]] = {}
    role_countries: dict[str, set[str]] = {}
    for party in parties:
        country = party["country"]
        entity_countries.setdefault(party["canonical_name"].casefold(), set()).add(country)
        role_countries.setdefault(party["role"], set()).add(country)
    if asset:
        role_countries["target"] = {asset["country"]}
    if any(len(countries) > 1 for countries in entity_countries.values()):
        return GEO_UNKNOWN
    for role, countries in role_countries.items():
        prior_country = str(item.metadata.get(f"{role}_country") or "").strip().upper()
        if prior_country in {"KOR", "KOREA", "SOUTH KOREA"}:
            prior_country = "KR"
        if prior_country and prior_country not in countries:
            return GEO_UNKNOWN
    buyers = role_countries.get("buyer", set())
    targets = role_countries.get("target", set())
    sellers = role_countries.get("seller", set())
    korean = korean_operation or "KR" in set().union(*role_countries.values())
    roles = item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        for role in ("buyer", "target"):
            if asset and role == "target":
                # The target is a facility, not the company that owns it.
                continue
            raw_names = roles.get(role, [])
            if isinstance(raw_names, str):
                raw_names = [raw_names]
            if not isinstance(raw_names, list):
                continue
            proved_names = {
                _compact(party[field])
                for party in parties if party["role"] == role
                for field in ("name", "canonical_name")
            }
            if any(_compact(name) not in proved_names for name in raw_names if name):
                # A known Korean co-buyer does not establish the nationality
                # of the rest of its consortium.
                return GEO_KOREA_RELATED if korean else GEO_UNKNOWN
    if "merger_party" in role_countries:
        participants = [p for p in parties if p["role"] == "merger_party" and p["relationship"] == "exact_legal_entity"]
        if (len({p["canonical_name"].casefold() for p in participants}) == 2
                and role_countries["merger_party"] == {"KR"}
                and not any(str(item.metadata.get(f"{role}_country") or "").upper()
                            not in {"", "KR", "KOR", "KOREA", "SOUTH KOREA"} for role in ("buyer", "seller", "target"))):
            return GEO_DOMESTIC
        return GEO_KOREA_RELATED if korean else GEO_UNKNOWN
    if buyers and targets:
        if buyers == targets == {"KR"}:
            return GEO_KOREA_RELATED if sellers - {"KR"} else GEO_DOMESTIC
        if buyers == {"KR"} and "KR" not in targets:
            return GEO_OUTBOUND
        if "KR" not in buyers and targets == {"KR"}:
            return GEO_INBOUND
        if not korean:
            return GEO_FOREIGN
    return GEO_KOREA_RELATED if korean else GEO_UNKNOWN


def is_foreign_news_desk(item: NewsItem) -> bool:
    """Recognize an explicit international-news section, never a hostname."""
    return bool(re.search(r"/(?:world|international|global-news)(?:/|$)", urlsplit(item.url).path.lower()))


def _geography_evidence_text(item: NewsItem) -> str:
    """Return only the headline clause that owns the current transaction.

    A quoted product accolade can name a famous foreign customer before an
    ellipsis even though the deal itself is a sale of the Korean maker.  The
    customer is commercial background, not a transaction party.  Strip only
    that narrow descriptor-led shape; ordinary buyer/target headlines retain
    the full evidence and continue through the existing direction rules.
    """

    bounded_title = transaction_geography_headline(item.title)
    if bounded_title != item.title:
        return bounded_title + " " + _transaction_local_snippet(item)
    title = _compact(item.title)
    descriptor = re.match(
        r"^\s*[\"'‘’“”][^\"'‘’“”]{2,100}[\"'‘’“”]\s*"
        r"(?:매물로\s*)?(?:…|⋯|\.{3})\s*(?P<event>.+)$",
        title,
        flags=re.IGNORECASE,
    )
    if not descriptor:
        return current_event_evidence_text(item)
    event_clause = descriptor.group("event").strip()
    if not re.search(
        r"(?:인수|매각|합병|공개매수|경영권|지분|매물로|새\s*주인)",
        event_clause,
        flags=re.IGNORECASE,
    ):
        return current_event_evidence_text(item)
    return event_clause


def _has_known_korean_company_metadata(item: NewsItem) -> bool:
    """Use only curated entity evidence; Hangul alone is not nationality."""

    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    bounded_title = transaction_geography_headline(item.title)
    values: list[str] = []
    for key in ("companies", "transaction_parties"):
        raw_values = metadata.get(key)
        if isinstance(raw_values, str):
            values.append(raw_values)
        elif isinstance(raw_values, list):
            values.extend(str(value) for value in raw_values if value)
    if bounded_title != item.title:
        values = [value for value in values if _contains_geography_term(bounded_title, value)]
    return any(
        _contains_geography_term(value, term)
        for value in values
        for term in KOREAN_PARTY_TERMS
        if term not in {"국내", "한국"}
    )


def _has_strong_domestic_transaction_evidence(item: NewsItem) -> bool:
    """Resolve a narrow Korean-deal headline without a company allowlist.

    New domestic issuers otherwise remain ``unknown`` until their names are
    manually added to ``KOREAN_PARTY_TERMS``.  A Korean-language headline is
    not enough by itself: this fallback requires two named transaction parties
    plus a local deal-process marker, and fails closed whenever a foreign
    country, actor, or currency is present.
    """

    if item.origin == "dart":
        return False

    title = _compact(item.title)
    evidence_text = _compact(current_event_evidence_text(item))
    if any(
        _contains_geography_term(evidence_text, term)
        for term in FOREIGN_ACTOR_TERMS + FOREIGN_CONTEXT_TERMS
    ):
        return False
    if re.search(
        r"(?:미화|달러|usd|유로|eur|엔화|엔\b|jpy|파운드|gbp|위안|cny|"
        r"루피|디르함|[$€£¥])",
        evidence_text,
        flags=re.IGNORECASE,
    ):
        return False

    if _is_domestic_medical_entity_sale_headline(title):
        return True

    parties = _headline_transaction_party_candidates(item)
    if len(parties) < 2:
        return False
    if not re.search(
        r"(?:인수|매각|합병|공개매수|주식양수도|경영권|최대주주)",
        title,
    ):
        return False

    has_local_process = bool(
        re.search(
            r"(?:최대주주|주식양수도|우선협상대상자|우협|"
            r"(?:인수|매각)\s*(?:재시동|재추진|재개|재매각))",
            title,
        )
    )
    has_quoted_control_target = bool(
        "경영권" in title
        and re.search(
            r"[\"'‘’“”][가-힣A-Za-z][가-힣A-Za-z0-9&.㈜]{1,39}"
            r"[\"'‘’“”]",
            item.title,
        )
    )
    has_krw_preparation = bool(
        re.search(r"\d[\d,.]*\s*(?:억|조)\s*(?:원)?", title)
        and re.search(r"(?:인수|매각).{0,12}(?:채비|준비)", title)
    )
    return has_local_process or has_quoted_control_target or has_krw_preparation


def _is_domestic_medical_entity_sale_headline(title: str) -> bool:
    """Resolve a Korea-located medical-foundation sale without guessing names."""

    compact = _compact(title)
    local_place = (
        r"(?:수도권|서울(?:시)?|경기(?:도)?|인천(?:시)?|시흥(?:시)?|"
        r"부산(?:시)?|대구(?:시)?|대전(?:시)?|광주(?:시)?|울산(?:시)?|"
        r"세종(?:시)?|제주(?:도)?|강원(?:도)?|충청[남북]도?|전라[남북]도?|"
        r"경상[남북]도?)"
    )
    has_local_medical_entity = bool(
        re.search(
            rf"{local_place}.{{0,18}}(?:의료\s*법인|의료\s*재단|병원)",
            compact,
        )
    )
    has_named_entity = bool(
        re.search(
            r"[가-힣a-z0-9&.㈜]{2,40}(?:의료\s*재단|의료\s*법인|병원)",
            compact,
            flags=re.IGNORECASE,
        )
    )
    has_sale_process = bool(
        re.search(
            r"(?:매물로|매각(?:\s*(?:추진|착수|절차|입찰))?|"
            r"새\s*주인\s*(?:찾기|물색))",
            compact,
        )
    )
    return has_local_medical_entity and has_named_entity and has_sale_process


def _headline_transaction_party_candidates(item: NewsItem) -> set[str]:
    """Return conservative party names explicit in a transaction headline."""

    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    candidates_by_source = metadata.get("company_candidates_by_source")
    raw_candidates: list[object] = []
    if isinstance(candidates_by_source, dict):
        title_candidates = candidates_by_source.get("title")
        if isinstance(title_candidates, list):
            raw_candidates.extend(title_candidates)

    title = item.title
    patterns = (
        r"(?P<party>[가-힣A-Za-z][가-힣A-Za-z0-9&.㈜]{1,39})\s*(?:,|…|⋯)",
        r"(?:,|…|⋯)\s*[\"'‘’“”]?"
        r"(?P<party>[가-힣A-Za-z][가-힣A-Za-z0-9&.㈜]{1,39})"
        r"[\"'‘’“”]?\s+(?:경영권\s*)?(?:인수|매각|합병)",
        r"(?:우선협상대상자|우협)(?:에|로)?\s*"
        r"(?P<party>[가-힣A-Za-z][가-힣A-Za-z0-9&.㈜]{1,39})"
        r"(?:이|가|은|는)?\s*(?:선정|낙점)",
        r"[\"'‘’“”](?P<party>[가-힣A-Za-z]"
        r"[가-힣A-Za-z0-9&.㈜]{1,39})[\"'‘’“”]",
    )
    for pattern in patterns:
        raw_candidates.extend(
            match.group("party")
            for match in re.finditer(pattern, title, flags=re.IGNORECASE)
        )

    stopwords = {
        "경영권",
        "기업가치",
        "매각",
        "인수",
        "합병",
        "브랜드",
        "우협",
        "재시동",
        "재추진",
        "채비",
        "검토",
        "선정",
        "단독",
    }
    parties: set[str] = set()
    for raw_candidate in raw_candidates:
        candidate = re.sub(
            r"^[\s\[\](){}\"'‘’“”]+|[\s\[\](){}\"'‘’“”]+$",
            "",
            str(raw_candidate),
        )
        normalized = re.sub(r"[^가-힣a-z0-9&.]", "", candidate.lower())
        if (
            len(normalized) < 2
            or normalized in stopwords
            or not re.search(r"[가-힣a-z]", normalized)
        ):
            continue
        parties.add(normalized)
    return parties


def _structured_dart_acquisition_geography(item: NewsItem) -> str:
    """Use DART's parsed target field before applying the domestic default.

    A DART headline normally names only the Korean reporting issuer.  The
    foreign target is available in the enriched filing metadata, so treating
    every such filing as domestic loses the actual direction of the deal.
    """

    if item.origin != "dart":
        return ""
    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    if metadata.get("transaction_type") != "acquisition":
        return ""

    target_values: list[str] = []
    roles = metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        raw_targets = roles.get("target")
        if isinstance(raw_targets, list):
            target_values.extend(str(value) for value in raw_targets if value)

    # Do not guess from transaction_parties[1:].  Depending on the filing
    # layout those entries may be sellers or other counterparties rather than
    # acquisition targets.
    nationalities = [_party_nationality(value) for value in target_values]
    if nationalities and all(value == "foreign" for value in nationalities):
        return GEO_OUTBOUND
    return ""


def _infer_ipo_issuer_geography(item: NewsItem) -> str:
    title = _compact(item.title)
    if item.origin == "dart":
        return GEO_DOMESTIC
    has_korean = any(
        _contains_geography_term(title, term)
        for term in KOREAN_PARTY_TERMS
        if term not in {"국내", "한국"}
    ) or _has_korean_party_context(title)
    has_foreign = any(
        _contains_geography_term(title, term)
        for term in FOREIGN_ACTOR_TERMS
    ) or _has_foreign_party_context(title)
    if has_korean and not has_foreign:
        return GEO_DOMESTIC
    if has_foreign and not has_korean:
        return GEO_FOREIGN
    return GEO_UNKNOWN


def _headline_transaction_geography(title: str) -> str:
    """Infer direction from the parties participating in the headline event.

    Search snippets frequently mention an overseas seller, a prior transaction,
    or a comparison company.  Those background names must not override a
    buyer and target that are both explicit in the current headline.
    """

    compact = _compact(title)
    if "," not in compact:
        return ""
    first_clause, remainder = compact.split(",", 1)
    target_first_direction = _target_first_direction(title)
    if target_first_direction:
        return target_first_direction

    # A foreign bidder mentioned as prior context must not override the
    # nationality of the current candidate.  Example: ``롯데렌탈, TPG 이어
    # 한국타이어도 새주인 후보`` is a Korean buyer and Korean target.
    candidate_match = re.search(
        r"(?:이어|뒤이어)\s*(?P<candidate>.{1,40}?)(?:도|가|이|은|는)?\s*"
        r"(?:새\s*주인|인수)\s*(?:후보|검토|추진|전에)",
        remainder,
    )
    if candidate_match:
        candidate_geography = _party_nationality(candidate_match.group("candidate"))
        target_geography = _party_nationality(first_clause)
        candidate_direction = _geography_from_party_pair(
            candidate_geography,
            target_geography,
        )
        if candidate_direction:
            return candidate_direction

    # Target-first investment headlines: ``네이버, 엔비디아에서 투자 유치``.
    # Here the party before ``에서/로부터`` is the investor, not the target.
    recipient_match = re.search(
        r"(?P<investor>.{1,60}?)(?:에서|로부터|서)"
        r".{0,35}(?:지분\s*)?투자(?:를)?\s*유치",
        remainder,
    )
    if recipient_match:
        return _geography_from_party_pair(
            _party_nationality(recipient_match.group("investor")),
            _party_nationality(first_clause),
        )

    # Buyer-first headlines normally put the acquisition target before the
    # action word in the second clause.
    action_match = re.search(
        r"(?:경영권\s*)?(?:인수|매입|합병)"
        r"|품나|품는다|품었다"
        r"|지분\s*투자|지분투자",
        remainder,
    )
    if not action_match:
        return ""
    target_clause = remainder[: action_match.start()]
    if not target_clause.strip():
        return ""
    return _geography_from_party_pair(
        _party_nationality(first_clause),
        _party_nationality(target_clause),
    )


def _party_nationality(clause: str) -> str:
    compact = _compact(clause)
    explicit_korean_party = _has_korean_party_context(compact) or bool(re.match(
        r"\s*(?:한국|국내)\s+(?!(?:시장|매출|진출|공략|사업|경제)(?:\s|$))"
        r"[가-힣a-z0-9][가-힣a-z0-9&.-]+",
        compact,
    ))
    explicit_foreign_party = _has_foreign_party_context(compact)
    if explicit_korean_party and not explicit_foreign_party:
        return "kr"
    if explicit_foreign_party and not explicit_korean_party:
        return "foreign"
    has_korean = any(
        _contains_geography_term(compact, term)
        for term in KOREAN_PARTY_TERMS
        if term not in {"국내", "한국"}
    ) or explicit_korean_party
    has_foreign = any(
        _contains_geography_term(compact, term)
        for term in FOREIGN_ACTOR_TERMS + FOREIGN_CONTEXT_TERMS
    ) or explicit_foreign_party
    if has_korean and not has_foreign:
        return "kr"
    if has_foreign and not has_korean:
        return "foreign"
    return ""


def _geography_from_party_pair(buyer: str, target: str) -> str:
    if not buyer or not target:
        return ""
    if buyer == "kr" and target == "kr":
        return GEO_DOMESTIC
    if buyer == "kr" and target == "foreign":
        return GEO_OUTBOUND
    if buyer == "foreign" and target == "kr":
        return GEO_INBOUND
    if buyer == "foreign" and target == "foreign":
        return GEO_FOREIGN
    return ""


def _target_first_direction(title: str) -> str:
    """Resolve headlines that name the target before the buyer."""

    compact = _compact(title)
    if "," not in compact:
        return ""
    target_clause, buyer_clause = compact.split(",", 1)
    target_is_korean = any(
        _contains_geography_term(target_clause, term)
        for term in KOREAN_PARTY_TERMS
    )
    target_is_foreign = any(
        _contains_geography_term(target_clause, term)
        for term in FOREIGN_ACTOR_TERMS + FOREIGN_CONTEXT_TERMS
    )
    buyer_is_korean = any(
        _contains_geography_term(buyer_clause, term)
        for term in KOREAN_PARTY_TERMS
    )
    buyer_is_foreign = any(
        _contains_geography_term(buyer_clause, term)
        for term in FOREIGN_ACTOR_TERMS + FOREIGN_CONTEXT_TERMS
    )
    target_first_grammar = bool(
        re.search(
            r"(?:에|에게)\s*(?:경영권|지분|회사)?\s*(?:을\s*)?(?:매각|팔)",
            buyer_clause,
        )
        or re.search(
            r"[가-힣a-z0-9&.]{2,40}(?:이|가)\s+.{0,30}"
            r"(?:인수|품는다|품었다)",
            buyer_clause,
        )
        or "품으로" in buyer_clause
    )
    if not target_first_grammar:
        return ""
    if target_is_korean and buyer_is_foreign and not target_is_foreign:
        return GEO_INBOUND
    if target_is_foreign and buyer_is_korean and not buyer_is_foreign:
        return GEO_OUTBOUND
    return ""


def _contains_geography_term(text: str, term: str) -> bool:
    lowered = _compact(text)
    needle = _compact(term)
    if not needle:
        return False
    if needle == "대백":
        return bool(
            re.search(
                r"(?<![가-힣a-z0-9])대백"
                r"(?:이|가|은|는|을|를|의|과|와|에서)?"
                r"(?![가-힣a-z0-9])",
                lowered,
            )
        )
    if needle in {"美", "日", "中", "英", "獨"}:
        return bool(re.search(rf"(?<!\d){re.escape(needle)}(?!\d)", text))
    if re.fullmatch(r"[a-z0-9&. ]+", needle):
        return bool(
            re.search(
                rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])",
                lowered,
                flags=re.IGNORECASE,
            )
        )
    return needle in lowered


def _has_foreign_party_context(text: str) -> bool:
    compact = _compact(text)
    # An existing overseas subsidiary's operating outlook does not locate
    # another company named in the acquisition headline. Only remove an
    # explicit operating clause with no transaction action of its own.
    places = "|".join(re.escape(_compact(term)) for term in ("해외", *FOREIGN_CONTEXT_TERMS))
    outlooks = list(re.finditer(
        rf"(?:{places})\s*(?:현지\s*)?(?:법인|자회사|사업부)(?:의)?\s*"
        r"(?:성장|실적|매출|이익|수익성|판매|수출|생산량)", compact,
    ))
    for match in reversed(outlooks):
        following_clause = re.split(r"[.!?。|;…⋯]", compact[match.end():], maxsplit=1)[0]
        if not re.search(r"인수|매각|합병|지분|투자", following_clause):
            compact = compact[:match.start()] + compact[match.end():]
    if re.search(
        r"해외\s*.{0,12}(?:기업|회사|업체|법인|자회사|사업부|투자자|펀드)",
        compact,
    ):
        return True
    party_terms = (
        "기업",
        "회사",
        "업체",
        "법인",
        "자회사",
        "사업부",
        "스타트업",
        "그룹",
        "투자자",
        "사모펀드",
        "파트너스",
        "캐피탈",
        "자산운용",
        "pe",
    )
    strategy_terms = (
        "시장",
        "매출",
        "진출",
        "공략",
        "수출",
        "판매",
        "생산",
        "성장",
        "거점",
        "기반",
        "경쟁력",
        "확대",
        "강화",
        "제고",
    )
    for term in FOREIGN_CONTEXT_TERMS:
        for match in re.finditer(re.escape(_compact(term)), compact):
            trailing = compact[match.end() : min(len(compact), match.end() + 20)]
            party_positions = [
                trailing.find(value)
                for value in party_terms
                if value in trailing
            ]
            strategy_positions = [
                trailing.find(value)
                for value in strategy_terms
                if value in trailing
            ]
            # "미국 기업 인수" is party evidence, while "미국 시장에서
            # 기업 경쟁력 강화" is merely operating-strategy background.
            if re.search(
                r"(?:기업|회사|업체|법인|자회사|사업부|스타트업|그룹|펀드)"
                r".{0,8}(?:인수|매각|합병|지분|투자)",
                trailing,
            ):
                return True
            if party_positions and (
                not strategy_positions
                or min(party_positions) < min(strategy_positions)
            ):
                return True
            if strategy_positions:
                continue
            if term in {"美", "日", "中", "英", "獨", "외국계"}:
                return True
    return False


def _has_korean_party_context(text: str) -> bool:
    # "국내외 제약사 접촉" leaves the buyer geography unresolved; counting
    # the ``국내`` substring alone would overstate the transaction as domestic.
    compact = _compact(text).replace("국내외", "")
    for match in re.finditer(r"(?:국내|한국)", compact):
        trailing = compact[match.end() : min(len(compact), match.end() + 20)]
        party_match = re.search(
            r"(?:기업|회사|업체|법인|자회사|사업부|사업부문|"
            r"스타트업|은행|그룹|게임사|제약사|건설사|금융사|"
            r"운용사|증권사|보험사|통신사|유통사|제조사|플랫폼사)",
            trailing,
        )
        if not party_match:
            continue
        strategy_match = re.search(
            r"(?:시장|매출|진출|공략|수출|판매|성장|경쟁력|확대|강화)",
            trailing,
        )
        if not strategy_match or party_match.start() < strategy_match.start():
            return True
        if re.search(
            r"(?:기업|회사|업체|법인|자회사|사업부|사업부문|"
            r"스타트업|은행|그룹|게임사|제약사|건설사|금융사|"
            r"운용사|증권사|보험사|통신사|유통사|제조사|플랫폼사)"
            r".{0,8}(?:인수|매각|합병|지분|투자)",
            trailing,
        ):
            return True
    return False


def is_specific_ipo_event(title: str, snippet: str = "") -> bool:
    compact = _compact(title)
    if _is_ipo_roundup(compact):
        return False
    if spac_merger_vote_passed(title, snippet) or completed_spac_milestones(title, snippet):
        return True
    if any(
        term in compact
        for term in (
            "증권신고서 제출 임박",
            "신고서 제출 임박",
            "상장예심 임박",
            "상장 예심 임박",
        )
    ):
        return False
    return any(
        re.search(pattern, compact, flags=re.IGNORECASE)
        for pattern in IPO_MILESTONE_PATTERNS
    )


def is_material_legal_reform_impact(title: str) -> bool:
    """Return whether a corporate-law article reports measurable effects."""

    headline = _compact(title).lower()
    if not any(term in headline for term in ("상법", "자본시장법")):
        return False
    if not any(term in headline for term in ("시행 후", "시행 첫해")):
        return False
    if not any(
        term in headline
        for term in (
            "배당",
            "주주총회",
            "전자주총",
            "이사회",
            "자사주",
            "감사위원",
            "집중투표",
        )
    ):
        return False
    return bool(
        re.search(r"\d+(?:\.\d+)?\s*%", headline)
        or re.search(r"\d[\d,]*\s*(?:곳|건|개사|개 기업)", headline)
        or any(term in headline for term in ("증가", "감소", "늘었", "줄었"))
    )


def is_material_legal_reform_event(title: str, snippet: str = "") -> bool:
    """Return true only for a concrete Korean corporate-law milestone."""

    headline = _compact(title).lower()
    if supervision_topic(title, snippet) or is_merger_remedy_supervision_reform(title, snippet):
        return True
    if is_mandatory_tender_offer_legal_reform_event(headline):
        return True
    if not any(term in headline for term in ("상법", "자본시장법")):
        return False
    # 12/09 "김의겸 상법 개정안 법사위 의결…재난 아동 보험 특례 본회의 심의
    # 남아", "상법 개정안 법사위 통과… 재난 희생 아동도 단체생명보험
    # 보상받는다": the insurance book of the Commercial Act, not corporate law.
    if (re.search(r"보험|해상\s*편|운송\s*편|어음|수표", headline)
            and not re.search(r"이사|주주|자사주|지배구조|합병|분할|집중투표|감사위원|경영권|공개매수|"
                              r"의무공개매수|소액주주|충실의무|전자주총", headline)):
        return False
    if is_material_legal_reform_impact(title):
        return True
    if any(term in headline for term in ("시행 후", "시행 첫해")):
        return False
    if any(
        term in headline
        for term in (
            "개정 필요",
            "개정해야",
            "정책 제언",
            "입법 과제",
            "전문가 제언",
            "촉구",
            "전망",
            "어떻게",
            "영향은",
        )
    ):
        return False
    uncertain_milestone_patterns = (
        r"(?:통과|의결|확정|공포|시행).{0,12}"
        r"(?:가능성|전망|관측|예상|여부|무산|불발|보류|연기|계류|"
        r"난항|불투명|임박|초읽기|목표|추진)",
        r"(?:가능성|전망|관측|예상|무산|불발|보류|연기|계류|난항|"
        r"불투명).{0,12}(?:통과|의결|확정|공포|시행)",
        r"발의.{0,12}(?:예정|계획|추진|가능성|전망|검토)",
    )
    if any(re.search(pattern, headline) for pattern in uncertain_milestone_patterns):
        return False

    milestone_patterns = (
        r"(?:상법|자본시장법).{0,35}(?:국회|본회의|법사위|정무위|상임위)"
        r".{0,20}(?:통과|의결)",
        r"(?:국회|본회의|법사위|정무위|상임위).{0,35}"
        r"(?:상법|자본시장법).{0,20}(?:통과|의결)",
        r"(?:상법|자본시장법).{0,35}(?:개정안|정부안|시행령)"
        r".{0,20}(?:확정|의결|공포|시행)",
        r"(?:상법|자본시장법).{0,35}(?:공포|시행(?:된다|됐다|예정)?)",
        r"(?:정부안|국무회의).{0,35}(?:상법|자본시장법)"
        r".{0,20}(?:확정|의결)",
        r"(?:상법|자본시장법).{0,35}(?:개정안|법안).{0,20}(?:국회\s*)?발의",
        r"(?:국회\s*)?발의.{0,35}(?:상법|자본시장법).{0,20}(?:개정안|법안)",
    )
    return any(re.search(pattern, headline) for pattern in milestone_patterns)


def named_governance_subject(title: str) -> str:
    """Identify a headline subject without requiring publisher punctuation."""
    generic = {
        "가업", "기업", "중소기업", "중견기업", "상속세", "증여세", "승계", "지배구조",
        "업계", "재계", "금융권", "금융지주", "국내", "한국", "정부", "주주", "오너",
        "사업", "계열", "지분", "주식", "흔들리는", "후계자", "세무사님", "경제", "m&a",
        "기획", "분석", "칼럼", "사설", "오피니언", "어바웃", "about", "일반주주",
        "대주주", "최대주주", "특수관계인", "일가", "투자자", "재벌", "기업주", "증권사", "지주사",
        "계열분리", "제약", "바이오", "반도체", "유통", "건설", "금융", "산업",
        "수상한", "논란의", "의문의", "불투명한", "과거", "재조명", "거래",
        "미스터리", "이면", "돌아본", "다시",
    }
    tags = re.findall(r"^\s*\[([^\]]+)\]", title)
    body = re.sub(r"^(?:\s*\[[^\]]+\])+\s*", "", title).strip()
    # A company series tag can supply a subject, but an editorial badge such
    # as "MD포커스" cannot supply an entity when the headline is generic.
    subject_tags = [
        tag for tag in tags
        if not re.search(r"(?:포커스|기획|칼럼|리포트|브리핑|오피니언)$", tag.strip())
    ]
    for candidate in [body, *subject_tags]:
        match = re.match(r"^[\"'‘’“”]?(?P<subject>[가-힣A-Za-z0-9&.㈜百]{2,35})", candidate)
        if not match:
            continue
        subject = match.group("subject")
        if len(subject) > 3:
            subject = re.sub(r"(?:의|은|는)$", "", subject)
        if subject.lower() not in generic and not re.fullmatch(r"\d+", subject):
            return subject
    return ""


def is_completed_acquisition_diligence(title: str) -> bool:
    """A finished acquisition diligence is progress, never deal completion."""
    headline = _compact(title)
    return bool(
        re.search(r"인수|매각|m&a", headline)
        and re.search(r"실사\s*(?:완료|마쳤|마쳐|종료)", headline)
        and not re.search(r"(?:인수|매각).{0,12}(?:계약\s*체결|종결)|(?:인수|매각)\s*완료", headline)
        and not re.search(r"실사\s*(?:완료|마쳤|마쳐|종료).{0,12}(?:예정|계획|목표|아니|아냐|부인|않|못|[?？])", headline)
        and not re.search(r"지난\s*(?:해|달|분기|\d+월)|과거|당시", headline)
    )


def is_transaction_earnings_recap(title: str, snippet: str = "") -> bool:
    """An earnings effect of an old deal is not a fresh transaction event."""
    headline = _compact(title)
    if not re.search(r"인수|매각|합병", headline):
        return False
    post_deal_results = re.search(
        r"(?:인수|매각|합병)\s*(?:이후|후)\s*(?:첫|첫번째)\s*(?:성적표|분기\s*실적|결산)", headline,
    )
    if post_deal_results:
        current = headline[post_deal_results.end():] + " | " + snippet
        if re.search(
            r"(?:추가|잔여|잔존)\s*(?:보유\s*)?지분.{0,30}(?:취득|인수|매각|처분)|"
            r"(?:주식|지분).{0,22}추가\s*(?:취득|인수)|"
            r"(?:대금|가격|거래\s*조건|계약\s*조건).{0,18}(?:조정|정정|변경|인상|인하)|"
            r"(?:인수|매각|주식양수도|후속|변경)\s*계약(?:을)?\s*(?:체결|해지|서명)|"
            r"(?:재매각|재인수|공개매수|기업결합.{0,12}승인)", current,
        ):
            return False
        if (
            re.search(r"(?:인수|합병|매각|거래)(?:는|가|이)?\s*(?:이미\s*)?(?:지난(?:해|달|\s*\d{1,2}월)|작년)"
                      r"(?:\s*\d{1,2}일)?\s*(?:에|이미)?\s*(?:완료|종결)(?:됐|되었|했|하였)", snippet)
            and re.search(r"연결\s*(?:손익|매출|실적)|(?:분기|반기)\s*(?:실적|이익)|영업\s*(?:이익|손실)", snippet)
        ):
            return True
    if not re.search(r"순이익|순익|영업이익|영업익|순손실|영업손실|매출|실적|회계|중단영업", headline):
        return False
    # Keep the concrete transaction in a mixed earnings/conference-call title.
    if re.search(
        r"(?:인수|매각|합병).{0,12}(?:계약\s*체결|결정|추진|검토|재개|완료|종결)|"
        r"(?:본입찰|예비입찰|우선협상대상자)|실사\s*(?:완료|마쳐|착수)|"
        r"(?:인수|매각)\s*가격.{0,8}(?:합의|확정)|기업결합.{0,10}승인", headline,
    ) and not re.search(r"지난\s*(?:달|해|분기|\d+월)|앞서|과거", headline):
        return False
    return bool(
        re.search(r"(?:인수|매각|합병).{0,16}(?:영향|효과|손익|손실|반영)|"
                  r"(?:이익|순익|실적|손실).{0,16}(?:인수|매각|합병)\s*영향", headline)
        or (re.search(r"[1-4]분기|상반기|하반기|연간", headline)
            and re.search(r"호조|성장|증가|감소|급증|급감|개선|흑자|적자|[↑↓]", headline))
    )


def is_general_enforcement_administration(title: str) -> bool:
    """Routine case allocation is not a company governance transaction."""
    headline = _compact(title)
    return bool(
        re.search(r"증선위|검찰|중수청|금융당국|금감원", headline)
        and re.search(r"주가\s*조작|불공정\s*거래|증권\s*범죄", headline)
        and re.search(r"(?:사건|\d+\s*건).{0,16}(?:배당|이첩)|일선청.{0,8}배당", headline)
        and not re.search(r"(?:공개\s*매수|경영권|인수|합병|지분).{0,24}(?:고발|기소|제재|과징금)", headline)
    )


def is_ownership_structure_analysis(title: str) -> bool:
    """A quantified remaining ownership task is an analysis of control."""
    headline = _compact(title)
    return bool(
        named_governance_subject(title)
        and re.search(r"최대주주.{0,12}(?:돼도|되어도|됐지만|되었지만)", headline)
        and re.search(r"(?:지분|의결권).{0,12}\d+(?:\.\d+)?\s*%", headline)
        and re.search(r"별도\s*과제|남은\s*과제|넘어야|남았다", headline)
        and not re.search(r"(?:인수|매각).{0,12}(?:계약|완료|종결)", headline)
    )


def split_launch_entity(title: str) -> str:
    """The new company of a spin-off launch headline (12/01 '신세계몰').

    "'신세계몰' 독립법인 출범" and "신세계 계열분리 핵심 '신세계몰' 내달 1일
    독립 법인 출범" are one 인적분할 of SSG닷컴, reported twice.
    """
    match = re.search(
        r"[‘'\"“]?(?P<name>[가-힣A-Za-z0-9&]{2,20})[’'\"”]?\s*[,，]?\s*(?:(?:내달|오늘|\d{1,2}\s*월)\s*)?(?:\d{1,2}\s*일\s*)?"
        r"(?:부터\s*)?독립\s*법인\s*(?:으로\s*)?(?:공식\s*)?(?:출범|전환)", title)
    if not match or re.search(r"[?？]|검토|추진|가능성|계획", title):
        return ""
    return match.group("name")


def is_corporate_hierarchy_reorganization(title: str) -> bool:
    """Recognize a current corporate hierarchy change without inferring control.

    The publication belongs under reorganization. This alone does not prove
    common ultimate ownership or justify an internal-control fact.
    """
    headline = _compact(title)
    return bool(
        named_governance_subject(title)
        and re.search(r"자회사(?:로|가)?\s*(?:된다|편입|전환)|계열사\s*간\s*지분\s*(?:이관|재배치)", headline)
        and re.search(r"(?:지배|소유)\s*구조\s*재편|그룹\s*(?:내|내부)\s*재편", headline)
        and not re.search(r"외부\s*(?:매각|인수)|경영권\s*인수|(?:인수|매각).{0,12}(?:계약|종결|완료)|검토|가능성|[?？]", headline)
    )


def is_current_property_acquisition_announcement(title: str) -> bool:
    """A named property acquisition is current; prior auction steps are context."""
    headline = _compact(title)
    evidence = scoped_asset_transaction_evidence(title)
    if evidence.get("kind") != "property":
        return False
    return not re.search(
        r"우선\s*협상|우협|입찰|협상|인수\s*설|검토|추진|예정|계획|전망|"
        r"가능성|유력|후보|나선|나서|채비|타진|[?？]|"
        r"지난해|작년|과거|인수\s*(?:후|이후|당시)", headline,
    )


def has_reported_property_closing(item: NewsItem) -> bool:
    deal = scoped_asset_transaction_evidence(item.title)
    asset, buyer = deal.get("asset"), deal.get("buyer")
    if not asset or not buyer or not item.published_at:
        return False
    published = item.published_at
    date_mention = re.compile(r"(?:(\d{4})년\s*)?(?:(\d{1,2})월\s*)?(?<!\d)(\d{1,2})일")
    closing = re.compile(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer)}(?:자산운용)?(?:은|는|이|가)\s+"
        rf"[^.!?…|]{{0,120}}?{re.escape(asset)}(?:의)?\s*인수(?:를)?\s*(?:완료|마무리)했다"
        r"(?=$|[.\s]|고\s*(?:이날\s*|오늘\s*|\d{1,2}일\s*)?(?:밝혔|공시했|발표했))"
    )
    for clause in re.split(r"(?<=[다요])\.|[!?…⋯|]", item.raw_snippet):
        if not closing.search(clause) or re.search(r"지난해|작년|지난달|지난\s+\d+월|당시|과거|사실무근|부인|오보|허위", clause):
            continue
        dates = list(date_mention.finditer(clause))
        if dates:
            if all((int(m[1] or published.year), int(m[2] or published.month), int(m[3]))
                   == (published.year, published.month, published.day) for m in dates):
                return True
        elif re.search(r"이날|오늘", clause):
            return True
    return False


def tender_offer_claim_context(title: str, snippet: str = "") -> str:
    """Describe an asserted or disputed tender, not a proved bid milestone.

    The current headline must own the claim or response. A warning in an old
    search snippet cannot downgrade a subsequently filed offer, and a rejected
    proposal is different from the target saying it received no proposal.
    """
    headline = _compact(title)
    tender_headline = bool(re.search(r"공개\s*매수", headline))
    denial_headline = bool(re.search(r"인수\s*설.{0,18}(?:부인|해명)", headline))
    acquisition_claim = bool(re.search(r"인수하겠다던|인수한다더니", headline))
    if not tender_headline and not denial_headline and not acquisition_claim:
        return ""
    target = headline_primary_transaction_target(title)
    current_clauses: list[str] = []
    target_pattern = ""
    if target and snippet:
        from newsclipper.issues import canonical_company_name, entity_name_variants

        names = {target, *entity_name_variants(canonical_company_name(target))}
        target_pattern = "(?:" + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True) if name) + ")"
        target_pattern += r"(?=\s|[.,…('\"“”‘’]|(?:은|는|이|가|의)(?:\s|$))"
        clauses = re.split(r"\s+\|\s+|(?<=[.!?])\s+", snippet)
        current_clauses = [clause for clause in clauses if not re.search(r"지난해|작년|과거|당시", clause)]
    snippet_tender_claim = acquisition_claim and bool(target_pattern) and any(
        re.search(rf"(?<![가-힣A-Za-z0-9]){target_pattern}.{{0,70}}공개\s*매수", clause, re.I)
        for clause in current_clauses
    )
    if not tender_headline and not denial_headline and not snippet_tender_claim:
        return ""
    if re.search(r"(?:지난해|작년|과거|당시).{0,30}(?:제안|부인|경고|주의)", headline):
        return ""
    if re.search(
        r"(?:인수|공개\s*매수)?\s*제안(?:을|이|은|는)?\s*"
        r"(?:없|받(?:은|지).{0,8}(?:없|않))", headline,
    ):
        return "denied"
    if not tender_headline and not snippet_tender_claim:
        return ""
    # An achieved filing/completion is not turned into an unverified offer by
    # a trailing discussion of an old rumour or routine regulatory attention.
    achieved = re.search(r"공개\s*매수\s*(?:신고서\s*(?:제출|접수)|완료|성공)", headline)
    if achieved and not re.search(r"허위|수상한|정체\s*불명", headline[:achieved.end()]):
        if not re.match(r".{0,10}(?:예정|설\s*부인|사실\s*(?:아니|아냐))", headline[achieved.end():]):
            return ""
    if has_current_contract_headline(title):
        return ""
    if re.search(
        r"수상한|정체\s*불명|허위|진위|실체(?:도)?\s*(?:불명|불분명|논란)|신고서(?:도)?\s*없이|"
        r"(?:금감원|금융감독원|당국).{0,24}(?:예의\s*주시|경고|주의)|"
        r"투자자.{0,12}(?:주의|경고)", headline,
    ):
        return "warning"
    if re.search(r"(?:인수|공개\s*매수)\s*하겠다|공개\s*매수.{0,12}(?:주장|공언|예고)", headline):
        return "claim"
    # A neutral process headline can omit the target's explicit denial.
    # Only a statement bound to the same named target in this article may
    # qualify it as an unverified claim; unrelated or historical denials do not.
    if target_pattern:
        own_denial = any(re.search(
            rf"(?<![가-힣A-Za-z0-9]){target_pattern}(?:은|는|측은|측이)?\s+.{{0,55}}"
            r"제안(?:을|은|는)?\s*받(?:은|았|지).{0,10}(?:없|않)", clause, re.I,
        ) for clause in current_clauses)
        actual_filing = any(re.search(
            rf"(?<![가-힣A-Za-z0-9]){target_pattern}.{{0,70}}공개\s*매수\s*신고서(?:를|가)?\s*"
            r"(?:제출했|제출됐|제출했다|접수됐|접수했다)", clause, re.I,
        ) for clause in current_clauses)
        same_target_plan = any(re.search(
            rf"(?<![가-힣A-Za-z0-9]){target_pattern}.{{0,70}}공개\s*매수.{{0,16}}(?:계획|추진|검토)", clause, re.I,
        ) for clause in current_clauses)
        if not actual_filing and (own_denial or (snippet_tender_claim and same_target_plan)):
            return "claim"
    return ""


def is_transaction_enforcement_coverage(title: str, snippet: str = "") -> bool:
    """A regulator's market-abuse report concerns enforcement, not buying control."""
    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    # Monitoring an unverified tender and promising an investigation *if*
    # misconduct appears is a response to that offer, not a commenced case.
    # Keep actual investigations, charges and sanctions as enforcement events.
    if (
        "공개매수" in headline
        and re.search(r"(?:금감원|금융감독원|당국).{0,30}예의\s*주시", headline)
        and re.search(r"의심\s*시|발견\s*시|확인\s*시", headline)
        and not re.search(r"고발|기소|과징금|제재|송치|수사\s*착수|조사\s*착수\s*(?:했다|결정|발표)", headline)
        and headline_primary_transaction_target(title)
    ):
        return False
    authority = re.search(r"증선위|증권선물위원회|금융위|금감원|금융감독원|검찰|법원|거래소", headline)
    misconduct_pattern = r"미공개(?:중요)?\s*정보|내부자\s*거래|불공정\s*거래|선행\s*매매|주가\s*조작"
    misconduct = re.search(misconduct_pattern, text)
    headline_context = re.search(misconduct_pattern, headline) or re.search(r"고발|통보|기소|과징금|제재|송치|조치", headline)
    return bool(authority and misconduct and headline_context)


def is_transaction_enforcement_event(title: str, snippet: str = "") -> bool:
    """Require the current action, rather than a proposed or denied sanction."""
    headline = _compact(title)
    action = re.search(r"고발|통보|기소|과징금|제재|송치|조치", headline)
    uncertain = re.search(r"(?:고발|통보|기소|과징금|제재|송치|조치).{0,12}(?:검토|예정|가능성|전망|촉구|해야|요구)", headline)
    negated = re.search(r"(?:고발|통보|기소|과징금|제재|송치|조치)(?:을|를)?\s*(?:안\s|않|없|취소|철회)", headline)
    return bool(is_transaction_enforcement_coverage(title, snippet) and action and not uncertain and not negated)


def is_ownership_trading_concern(title: str, snippet: str = "") -> bool:
    """Keep a named owner's trading concern as analysis, never as a new buyout."""
    headline = _compact(title)
    return bool(
        named_governance_subject(title)
        and re.search(r"오너|대주주|최대주주|특수관계인|일가", headline)
        and re.search(r"지분\s*(?:매집|매수|매입|취득)|선행\s*매매|내부자\s*거래|미공개\s*정보", headline)
        and re.search(r"의혹|수상한|논란|선행\s*매매|내부자\s*거래|지분\s*(?:매입|매수).{0,4}[?？]", headline)
    )


def has_current_ownership_transaction_action(title: str) -> bool:
    """A current ownership milestone outranks a retrospective second clause."""
    if not named_governance_subject(title):
        return False
    headline = _compact(title)
    if not re.search(r"경영권|최대주주|(?:구주|지분)\s*(?:매각|인수|거래)", headline):
        return False
    action_pattern = (
        r"(?:인수|매각|합병)(?:\s*절차)?\s*(?:을|를)?\s*"
        r"(?:재추진|추진|재개|착수|결정|완료|종결|본입찰|예비입찰|(?:본)?계약\s*체결)"
    )
    for clause in re.split(r"[…⋯]|\.{2,}|[;|]|(?<=[.!?])\s+", headline):
        action = re.search(action_pattern, clause)
        if not action and failure_is_transaction_outcome(clause):
            action = re.search(r"무산|철회|중단|불발|실패|취소|계약\s*(?:해제|해지|파기)", clause)
        if not action:
            continue
        prefix, suffix = clause[:action.start()], clause[action.end():]
        historical = re.search(r"과거|당시|\d+\s*년\s*전|지난\s*20\d{2}\s*년", prefix)
        resumed = historical and re.search(
            r"이번|오늘|현재|올해|이날|딛고|넘어", prefix[historical.end():]
        )
        retrospective_object = re.match(r"\s*(?:의\s*)?(?:이면|전말|복기|재조명|당시)", suffix)
        quoted_history = re.search(r"(?:했다는|했던|했었다는|당시).{0,12}(?:증언|회고|진술)", suffix)
        if (not historical or resumed) and not retrospective_object and not quoted_history:
            return True
    return False


def is_ownership_transaction_scrutiny(title: str, snippet: str = "") -> bool:
    """Keep scrutiny of an ownership deal without inventing a live sale.

    Search observations may preserve the investigation headline while cutting
    the year or historical lead. An explicit scrutiny frame plus a named
    ownership transaction is sufficient for analysis; publication time alone
    is never evidence that the transaction is progressing today. A separate
    current deal action in the headline still wins.
    """
    headline = _compact(title)
    detail = _compact(snippet)
    if not named_governance_subject(title):
        return False
    ownership = re.search(
        r"경영권\s*(?:매각|인수|거래|이전|교체)|"
        r"최대주주\s*(?:변경|교체)|(?:구주|지분)\s*(?:매각|인수|거래)",
        headline,
    )
    if not ownership and re.search(r"지분\s*[,，]\s*[가-힣a-z0-9&.]+\s*매각\s*(?:과정.{0,6})?부당\s*개입", headline, re.I):
        ownership = True
    if not ownership:
        return False
    scrutiny = re.search(
        r"수상한|논란의|의문의|불투명한|의혹|주가\s*조작|불공정\s*거래|재조명|"
        r"(?:거래|매각|인수|교체|이전).{0,8}(?:이면|전말|복기)",
        headline,
    )
    historical_lead = (
        re.search(r"과거|당시|\d+\s*년\s*전|지난\s*20\d{2}\s*년", detail)
        and re.search(r"재조명|의혹|주가\s*조작|불공정\s*거래|거래\s*과정", detail)
    )
    if not scrutiny and not historical_lead:
        return False
    return not has_current_ownership_transaction_action(title)


def is_corporate_reorganization_explainer(title: str, snippet: str = "") -> bool:
    """Recognize capital-return coverage tied to a specific ongoing restructuring."""
    headline = _compact(title)
    detail = _compact(snippet)
    return bool(
        named_governance_subject(title)
        and re.search(r"주주\s*환원|자사주\s*소각|매각\s*차익.{0,20}주주", headline)
        and not re.search(r"(?:인수|매각|합병).{0,12}(?:계약\s*체결|완료|종결|합의)", headline)
        and re.search(r"인적\s*분할|무증자.{0,12}합병|주식\s*교환", detail)
        and re.search(r"추진|진행|계획|합병하는|분할.{0,20}(?:하면|예정|결정)|신설회사", detail)
    )


def is_general_succession_guidance(title: str, snippet: str = "") -> bool:
    """Separate tax advice from a company's evidenced ownership change."""
    headline = _compact(title).lower()
    detail = _compact(snippet)
    # A tax-advice brand before a comma is not evidence that its own shares
    # changed hands. General guidance must not pass merely on "주식 증여";
    # retain a company's reported gift when the headline states its concrete
    # size or completed action even if tax planning is discussed.
    succession_guidance = re.search(
        r"(?:절세|세무|상속세|증여세).{0,18}(?:칼럼|상담|조언|컨설팅|가이드|전략|방법)|"
        r"(?:가업\s*승계|비상장\s*주식).{0,25}(?:골든타임|노하우|가이드|준비\s*방법|절세\s*전략)",
        f"{headline} {detail}",
    )
    concrete_succession = re.search(
        r"(?:지분|주식).{0,18}(?:\d+(?:\.\d+)?\s*%|\d[\d,.]*\s*(?:만|억)?\s*주)"
        r".{0,12}(?:증여|상속)(?!\s*(?:시|하면|할\s*경우|하는\s*방법))|"
        r"(?:증여|상속)\s*(?:했다|완료|결정|공시)|(?:승계|후계)\s*(?:공식화|확정|완료)",
        headline,
    )
    return bool(succession_guidance and not concrete_succession)


def governance_feature(title: str) -> str:
    """Identify named activism studies and follow-ups on a change of control."""
    if re.search(r"(?:인수|매각|합병|공개매수|지분\s*(?:취득|처분))\s*(?:계약|추진|완료|결정|철회|승인|개시)"
                 r"|계약\s*(?:체결|해지)|우선협상대상자\s*선정", title):
        return ""
    if (re.search(r"(?:주주\s*)?행동주의\s*(?:사례|분석|연구)", title)
            and (re.search(r"[\w&.]{2,}\s+(?:vs\.?|대)\s+[\w&.]{2,}", title, re.I)
                 or re.search(r"[\w&.]{2,}(?:자산운용|파트너스)(?:의|[,，])?\s*(?:주주\s*)?행동주의\s*사례", title))):
        return "activism_case"
    if (re.search(r"최대\s*주주\s*(?:변경|교체|변동)\s*(?:이?후|뒤|반년|\d+\s*(?:년|개월|분기))", title)
            and named_governance_subject(title) and not _is_broker_research_without_current_deal(title)):
        return "control_followup"
    return ""


def is_material_governance_analysis(
    title: str,
    snippet: str = "",
    *,
    source: str = "",
    url: str = "",
) -> bool:
    """Require a named company and concrete current structure, not a media list."""
    if governance_feature(title):
        return True
    if ownership_statistics_evidence(title, snippet) or is_ownership_structure_analysis(title):
        return True
    headline = _compact(title).lower()
    detail = _compact(snippet)
    structural_detail = re.search(r"주식\s*교환|인적\s*분할|물적\s*분할|분할\s*등기|투자\s*부문|(?:합병|분할)\s*비율|100%\s*자회사|(?:지분|의결권).{0,12}\d+(?:\.\d+)?\s*%", detail)
    current_progress = re.search(r"추진|진행|거쳐|편입|합병하는|마쳐야|남은|기한|승인|현재|올해|(?:분할|합병).{0,12}(?:앞두|준비|계획|예정|작업)", detail)
    current_structure = bool(structural_detail and current_progress)
    if is_general_succession_guidance(title, snippet):
        return False
    if (
        is_ownership_trading_concern(title, snippet)
        or is_ownership_transaction_scrutiny(title, snippet)
        or is_corporate_reorganization_explainer(title, snippet)
    ):
        return True
    if not any(
        term in headline
        for term in (
            "지배구조",
            "승계",
            "계열분리",
            "계열 분리",
            "독자노선",
            "독자 노선",
            "오너 2세",
            "오너 3세",
            "오너 4세",
            "2세승계",
            "3세승계",
            "4세승계",
        )
    ):
        return False
    if not current_structure and any(
        term in headline
        for term in (
            "?",
            "？",
            "가능성",
            "전망",
            "관측",
            "예상",
            "키우나",
            "나설까",
            "될까",
            "할까",
            "셈법",
            "시험대",
            "리스크",
            "딜레마",
            "후보군",
        )
    ):
        return False
    if any(
        term in headline
        for term in (
            "칼럼",
            "사설",
            "오피니언",
            "컨설팅",
            "상담",
            "지원 프로그램",
        )
    ):
        return False

    if not named_governance_subject(title):
        return False
    if re.search(r"회동|간담회|세미나|포럼|토론회|상담|교육", headline):
        return False
    # A current acquisition milestone remains a transaction even when the
    # headline also mentions governance as its rationale.
    if re.search(r"(?:인수|매각|합병).{0,12}(?:계약\s*체결|완료|종결|합의)", headline):
        return False
    structural_patterns = (
        r"(?:사업|계열).{0,12}(?:갈랐|분리|떼어|나눴)",
        r"(?:지분|주식).{0,18}(?:그대로|정리|재배치|이전|증여|상속)",
        r"(?:선분리|선분할).{0,12}(?:후정리|지분정리)",
        r"(?:독자노선|독자 노선).{0,18}(?:사업|계열|지분|승계)",
        r"(?:승계|계열분리).{0,18}(?:구조|단계|정리|분리)",
    )
    if any(re.search(pattern, headline) for pattern in structural_patterns):
        return True
    if not re.search(r"(?:지배|소유|지분)구조.{0,16}(?:개편|재편|변화|정리)", headline):
        return False
    if re.search(r"아직.{0,20}(?:확정|결정).{0,8}(?:않|없)|구체적.{0,20}(?:미정|확정되지)", detail):
        return False
    return current_structure


def is_mandatory_tender_offer_legal_reform_event(title: str) -> bool:
    """Recognize legislation, not a company-specific tender offer.

    Syndicated headlines often truncate ``자본시장법 개정안`` while keeping
    only the proposed 25% threshold, the residual-share obligation, or the
    phrase ``의무공개매수``.  Requiring both that policy subject and a
    legislative marker keeps genuine named-company tender offers in M&A.
    """

    headline = _compact(title).lower()
    mandatory_subject = "의무공개매수" in headline or (
        "공개매수" in headline
        and "잔여주식" in headline
        and "최대주주" in headline
        and bool(
            re.search(
                r"(?<!\d)25(?:\s*[%％]|이상|초과)(?!\d)",
                headline,
            )
        )
    )
    if not mandatory_subject:
        return False
    if any(
        term in headline
        for term in (
            "공개매수 개시",
            "공개매수 결정",
            "공개매수신고서",
            "공개매수 신고",
            "공개매수 완료",
            "공개매수 결과",
        )
    ):
        return False
    # A general recommendation to introduce or revise the regime is not a
    # legislative event.  Keep it out unless the same headline contains a
    # concrete sponsor, party, threshold, or filing milestone that identifies
    # the actual bill being reported.
    if any(
        term in headline
        for term in (
            "개정 필요",
            "도입 필요",
            "입법 과제",
            "정책 제언",
            "전문가 제언",
        )
    ) and not (
        re.search(r"(?<!\d)25(?:\s*[%％]|이상|초과)(?!\d)", headline)
        or any(
            term in headline
            for term in (
                "대표발의",
                "발의",
                "의원",
                "민주당",
                "국민의힘",
                "정부안",
                "국회 통과",
                "본회의 통과",
                "의결",
                "공포",
                "시행",
            )
        )
    ):
        return False
    legislative_markers = (
        "법안",
        "대표발의",
        "발의",
        "입법",
        "도입",
        "의무화",
        "개정",
        "국회",
        "의원",
        "민주당",
        "국민의힘",
    )
    committee_milestone = bool(re.search(
        r"(?:정무위|상임위|법사위|법안\s*소위|소위원회|소위).{0,12}(?:통과|의결|상정)",
        headline,
    ))
    return committee_milestone or any(term in headline for term in legislative_markers)


_UNCONFIRMED_GOVERNANCE_PATTERNS = (
    r"(?:지주회사|지주사)\s*전환.{0,8}"
    r"(?:검토|논의|고려|가능성|거론|추진\s*여부)",
    r"(?:회장|대표이사)\s*(?:선임|취임).{0,8}"
    r"(?:검토|논의|고려|가능성|거론|추진\s*여부)",
    r"주주제안\s*(?:제출|상정).{0,8}"
    r"(?:검토|논의|고려|가능성|거론|추진\s*여부)",
    r"최대주주\s*(?:변경|교체).{0,8}"
    r"(?:검토|논의|고려|가능성|거론|추진\s*여부)",
    r"(?:지분|주식).{0,20}(?:증여|상속).{0,8}"
    r"(?:검토|논의|고려|가능성|거론|추진\s*여부)",
)


def is_unconfirmed_corporate_governance_action(title: str) -> bool:
    """Return true when a named governance action is still only tentative."""

    headline = _compact(title).lower()
    return any(
        re.search(pattern, headline)
        for pattern in _UNCONFIRMED_GOVERNANCE_PATTERNS
    )


def is_incidental_governance_content(title: str, snippet: str = "") -> bool:
    """Separate association appointments and product news from owner events."""
    headline = _compact(title)
    if re.search(r"(?:인수|합병|매각)\s*(?:를|을)?\s*앞두고.{0,35}(?:전문가|임원|부사장).{0,12}(?:중용|발탁|인사)", headline):
        return True
    # A stock outlook can recap a planned share exchange and its vote.
    # Require a separate transaction assertion before promoting the outlook.
    if (re.search(r"지배구조\s*개편\s*(?:기대|전망).{0,20}오버행", headline)
            and not re.search(r"(?:합병|주식\s*교환|분할|인수|매각|지분|최대주주).{0,18}"
                              r"(?:승인|결정|가결|부결|철회|체결|완료|변경)", headline)):
        return True
    if re.search(r"(?:연합회|협회|협의회|상공회의소)(?:장|의)?[^.!?…⋯]{0,35}(?:회장|차기|선임|선출|인선)", headline):
        # A corporate acquisition can still be the headline's separate action.
        return not bool(re.search(r"(?:경영권|지분|사업부).{0,20}(?:인수|매각|양도)|합병\s*(?:계약|결정|완료)", headline))
    background = re.search(r"최대주주\s*(?:변경|교체).{0,10}(?:앞두|예정|이후|후)", headline)
    product = re.search(r"(?:백신|신약|제품|서비스|기술).{0,22}(?:공개|출시|발표|개발)|(?:공개|출시).{0,20}(?:제품|서비스)", headline)
    if not (background and product):
        return False
    # Retain a genuinely new closing/owner result in the same source. Require
    # the headline company in that clause so another firm's history cannot help.
    lead = re.match(r"^(?:\[[^]]+\]\s*)*(?P<name>[가-힣a-z0-9&.·-]{2,40})[,，]", headline)
    if lead:
        for clause in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", _compact(snippet)):
            if re.search(r"지난해|작년|과거|당시|예정|계획|납입이\s*완료되면", clause):
                continue
            if lead["name"] in clause and re.search(r"(?:대금|주금|신주|증자).{0,30}납입.{0,12}(?:완료|마쳤)|최대주주.{0,30}(?:변경됐|변경되었|바뀌었)", clause):
                return False
    return True


def is_funded_largest_holder_change(title: str, snippet: str = "") -> bool:
    """A paid new-share transaction with a holder change is an ownership event.

    This does not establish control or infer the recipient's listing status.
    A conventional startup round without a holder-rank change stays funding.
    """
    return bool(paid_new_share_owner_evidence(title, snippet))


def is_concrete_corporate_governance_event(
    title: str,
    snippet: str = "",
) -> bool:
    """Recognize an executed company-level governance or succession action."""

    headline = _compact(title).lower()
    if is_incidental_governance_content(title, snippet):
        return False
    if _is_broker_research_without_current_deal(headline, snippet) or is_general_succession_guidance(title, snippet):
        return False
    if any(
        term in headline
        for term in (
            "칼럼",
            "사설",
            "오피니언",
            "이코노미스트",
            "서비스",
            "상담",
            "지원 프로그램",
            "세기의 이혼",
            "펜트하우스",
        )
    ):
        return False
    concrete_headline = headline
    for pattern in _UNCONFIRMED_GOVERNANCE_PATTERNS:
        concrete_headline = re.sub(pattern, " ", concrete_headline)
    concrete_patterns = (
        r"최대주주\s*(?:가\s*)?(?:변경|교체)",
        r"(?:지분|주식)(?:의)?\s*(?:약\s*)?"
        r"(?:(?:일부|\d{1,3}(?:\.\d+)?\s*%|"
        r"\d[\d,.]*\s*(?:천|만|억)?\s*주)\s*)?"
        r"(?:를|을)?\s*(?:[가-힣A-Za-z0-9·]{1,12}(?:에게|에)\s*)?"
        r"(?:증여|상속)(?:\s*(?:완료|결정|실시|공시))?",
        r"(?:승계|후계)\s*(?:공식화|확정|완료)",
        r"(?:회장|대표이사)\s*(?:선임|취임)",
        r"계열분리\s*(?:결정|승인|완료)",
        r"(?:지주회사|지주사)\s*전환"
        r"(?:\s*(?:결정|승인|완료|본격화))?",
        r"주주제안\s*(?:제출|상정|가결)",
        r"(?:공개서한|의결권\s*위임장)\s*(?:발송|제출|공개)",
    )
    return any(
        re.search(pattern, concrete_headline)
        for pattern in concrete_patterns
    )


def is_specific_startup_funding_event(title: str, snippet: str = "") -> bool:
    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    if is_funded_largest_holder_change(title, snippet):
        return False
    if is_funding_program_cumulative_result(title, snippet) or is_investment_fund_raising(title, snippet):
        return False
    if (is_project_finance_fundraising(title, snippet)
            or is_support_selection_with_past_funding(title, snippet)):
        return False
    if is_funding_support_content(title, snippet):
        return False
    explicit_amount_raise = (
        any(
            term in headline
            for term in ("투자유치", "투자 유치", "투자를 유치")
        )
        and bool(
            re.search(
                r"\d[\d,.]*\s*(?:"
                r"(?:조|억|만)\s*원?"
                r"|원|달러|usd|유로|eur|파운드|gbp)",
                headline,
                flags=re.IGNORECASE,
            )
        )
    )
    if _is_public_entity_investment_attraction(headline):
        return False
    if any(
        term in headline
        for term in ("클로징 임박", "투자 유치 임박", "투자유치 임박")
    ):
        return False
    if _is_mature_corporate_investment_event(title, snippet):
        return False
    if _is_bilateral_strategic_equity_event(title, snippet):
        return False
    if any(term in headline for term in ("엑시트", "회수 지연", "엑시트 장기화", "지분 축소")):
        return False
    if _is_policy_event(headline) or (
        _is_market_or_strategy_analysis(headline, text)
        and not explicit_amount_raise
    ):
        return False
    if any(term in headline for term in ("vc’s pick", "vc's pick", "투자유치 기업들", "투자 유치 기업들")):
        return False
    if _is_funding_support_program(headline, snippet):
        return False
    current_mna_terms = (
        "경영권 인수",
        "경영권 매각",
        "회사 매각",
        "인수 완료",
        "인수 계약",
        "인수계약",
        "인수 결정",
        "인수 추진",
        "매각 완료",
        "매각 계약",
        "매각 결정",
        "매각 추진",
        "지분 인수",
        "지분 매각",
        "합병 결정",
        "합병 계약",
        "합병 완료",
        "공개매수",
        "주식양수도",
    )
    has_standalone_acquisition = bool(
        re.search(
            r"(?:^|[\s,·…:;!?\"'‘’“”(\[])인수(?!위)",
            headline,
        )
    )
    if any(term in headline for term in current_mna_terms) or has_standalone_acquisition:
        return False
    has_funding = any(term in text for term in FUNDING_TERMS)
    has_amount_funding = (
        explicit_amount_raise
        and not any(term in text for term in NON_EQUITY_FUNDING_TERMS)
        and not any(
            term in headline
            for term in (
                "중견기업",
                "중견 기업",
                "대기업",
                "상장사",
                "코스피 상장",
                "코스닥 상장",
            )
        )
    )
    has_neutral_funding_action = (
        any(term in headline for term in ("자금조달", "자금 조달", "펀딩"))
        and any(term in headline for term in ("완료", "성공", "확보", "마감", "클로징"))
        and bool(
            re.search(
                r"\d[\d,.]*\s*(?:조|억|만)?\s*(?:원|달러|usd)",
                headline,
                flags=re.IGNORECASE,
            )
        )
        and not any(term in text for term in NON_EQUITY_FUNDING_TERMS)
    )
    has_current_action = any(
        term in headline
        for term in (
            "투자유치",
            "투자 유치",
            "유치 성공",
            "투자 완료",
            "투자 결정",
            "투자 참여",
            "프리ipo 투자",
            "프리 ipo 투자",
            "프리ipo 성공",
            "프리 ipo 성공",
            "시리즈",
            "시드 투자",
        )
    ) or has_neutral_funding_action
    has_startup_or_round_context = (
        any(term in text for term in STARTUP_FUNDING_CONTEXT_TERMS)
        or any(term in text for term in STARTUP_FUNDING_ROUND_TERMS)
        or bool(
            re.search(
                r"(?:^|[^a-z])(?:vc|cvc)(?:[^a-z]|$)",
                text,
                flags=re.IGNORECASE,
            )
        )
        or has_amount_funding
    )
    return has_funding and has_current_action and has_startup_or_round_context


def _stake_comparison_removed(title: str, snippet: str) -> str:
    """An investment record excluding takeovers does not assert one."""
    if "제외" not in snippet or not re.search(r"지분\s*투자", title):
        return snippet
    return re.sub(r"경영권\s*인수(?:\s*목적의\s*투자)?를\s*제외(?:한|하고|하면)", "", snippet)


def is_specific_minority_equity_event(title: str, snippet: str = "") -> bool:
    snippet = _stake_comparison_removed(title, snippet)
    if current_disposal_parties(title):
        return True
    if voting_cap_subscription_evidence(title, snippet):
        return True
    if is_acquisition_investment_participation(title, snippet):
        return True
    if is_existing_subsidiary_stake_increase(title, snippet):
        return True
    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    if _is_partial_share_disposal(title):
        return True
    if _is_full_exit_of_disclosed_minority_holding(title, snippet):
        return True
    if _is_new_convertible_equity_investment(headline):
        return True
    if _is_explicit_takeover_denial_strategic_investment(headline):
        return True
    if _is_mature_corporate_investment_event(title, snippet):
        return True
    if _is_fifa_subsidiary_stake_sale(title, snippet):
        return True
    if infer_control_effect(headline) == CONTROL_NON_CONTROL:
        return is_concrete_equity_transaction(title, "")
    if any(
        term in headline
        for term in CONTROL_TRANSFER_TERMS + JOINT_CONTROL_TERMS
    ):
        return False
    if any(term in text for term in CONTROL_TRANSFER_TERMS + JOINT_CONTROL_TERMS):
        return False
    return is_concrete_equity_transaction(title, snippet)


def _is_partial_share_disposal(title: str) -> bool:
    return bool(re.search(r"(?:지분|주식)\s*(?:의\s*)?일부\s*(?:매각|처분|매도)", title)) and not any(
        term in _compact(title) for term in CONTROL_TRANSFER_TERMS + JOINT_CONTROL_TERMS
    ) and not _has_asserted_control_acquisition(_compact(title))


def _is_mature_corporate_investment_event(
    title: str,
    snippet: str = "",
) -> bool:
    """Separate named strategic corporate funding from startup rounds."""

    headline = _compact(title)
    if "," not in headline:
        return False
    investee, remainder = headline.split(",", 1)
    if not any(term in investee for term in MATURE_CORPORATE_INVESTEE_TERMS):
        return False
    if any(
        term in headline
        for term in STARTUP_FUNDING_ROUND_TERMS + STARTUP_FUNDING_CONTEXT_TERMS
    ):
        return False
    if not re.search(
        r"[가-힣a-z0-9&. ]{2,60}?(?:에서|로부터|서)"
        r".{0,35}(?:지분\s*)?투자(?:를)?\s*유치",
        remainder,
        flags=re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(
            r"\d[\d,.]*\s*(?:조|억|만)?\s*(?:원|달러|usd)",
            headline,
            flags=re.IGNORECASE,
        )
    )


def _is_fifa_subsidiary_stake_sale(title: str, snippet: str = "") -> bool:
    text = _compact(f"{title} {snippet}")
    if not all(
        term in text
        for term in ("fifa", "월드컵", "자회사", "지분", "매각")
    ):
        return False
    return not any(
        term in text
        for term in ("경영권", "과반", "전량", "최대주주")
    )


def is_concrete_equity_transaction(title: str, snippet: str = "") -> bool:
    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    if _is_new_convertible_equity_investment(headline):
        return True
    if _is_explicit_takeover_denial_strategic_investment(headline):
        return True
    if _is_market_or_strategy_analysis(headline, text):
        return False
    if "투자 확대" in headline and not any(
        term in headline for term in MINORITY_EQUITY_HEADLINE_TERMS
    ):
        return False
    if _is_bilateral_strategic_equity_event(title, snippet):
        return True
    if is_specific_startup_funding_event(title, snippet):
        return False
    if re.search(
        r"(?:지분(?:율)?|주식|의결권)"
        r"(?:(?!(?:회사채|전환사채|교환사채|신주인수권부사채|채무증권|채권)).){0,24}"
        r"(?:취득|인수|매입|매수)\s*(?:완료|결정|계약|체결)",
        headline,
    ):
        return True
    equity_action = re.search(
        r"(?:지분(?:율)?|주식|의결권)"
        r"(?:(?!(?:회사채|전환사채|교환사채|신주인수권부사채|채무증권|채권)).){0,16}"
        r"(?:취득|인수|매입|매수|확보|확대|품었|보유)",
        headline,
    )
    explicit_stake_percentage = bool(
        re.search(
            r"(?:지분(?:율)?|주식|의결권).{0,16}\d{1,3}(?:\.\d+)?\s*%"
            r".{0,16}(?:취득|인수|매입|확보|확대|품었|보유)",
            headline,
        )
        or re.search(
            r"\d{1,3}(?:\.\d+)?\s*%.{0,12}(?:지분|주식|의결권)"
            r".{0,16}(?:취득|인수|매입|확보|확대|품었|보유)",
            headline,
        )
    )
    if equity_action and (
        explicit_stake_percentage
        or any(term in text for term in NO_CONTROL_TERMS)
    ):
        return True
    if re.search(
        r"[가-힣a-z0-9&.㈜]{2,40}(?:에|에게)\s+"
        r"(?:보유\s*)?지분(?:을|를)?\s*(?:매각|양도)",
        headline,
        flags=re.IGNORECASE,
    ):
        return True
    if any(term in headline for term in MINORITY_EQUITY_HEADLINE_TERMS):
        return True
    if any(
        term in headline
        for term in ("1대 주주", "1대주주", "최대주주", "최대 주주")
    ):
        has_equity_action = any(
            term in text
            for term in (
                "지분 투자",
                "지분투자",
                "지분 취득",
                "주식 취득",
                "추가 투자",
                "추가투자",
                "투자해",
                "투자하여",
            )
        )
        return has_equity_action
    if any(term in headline for term in ("추가 투자", "추가투자")):
        has_specific_amount = bool(
            re.search(r"\d[\d,.]*\s*(?:조|억|만)?\s*(?:원|달러|usd)", headline, flags=re.IGNORECASE)
        )
        has_named_recipient = bool(
            re.search(
                r"[가-힣A-Za-z0-9&.㈜]{2,40}(?:에|에게)\s+"
                r"(?:\d[\d,.]*(?:조|억|만)?원?\s*)?추가\s*투자",
                headline,
                flags=re.IGNORECASE,
            )
        )
        has_equity_context = any(
            term in text for term in ("지분", "기존 주주", "기존주주", "출자", "전략적 투자")
        )
        return (has_specific_amount or has_named_recipient) and has_equity_context
    return False


def is_acquisition_investment_participation(title: str, snippet: str = "") -> bool:
    """A financial contribution to another bidder's purchase proves no control."""
    headline = _compact(title)
    if acquisition_participation_evidence(title, snippet):
        return True
    if re.search(
        r"공동\s*(?:인수|경영|지배)|경영권\s*인수|단독\s*인수|"
        r"인수\s*금융|대출|브릿지론|브리지론|대주단",
        headline,
    ):
        return False
    has_participation = re.search(r"인수(?:전|거래)?['’\"”]?(?:에)?\s*참여", headline)
    has_contribution = re.search(
        r"\d[\d,.]*\s*(?:(?:조|천|억|만)(?:\s*\d[\d,.]*\s*(?:천|억|만))*\s*(?:원|달러|usd|유로|eur)?|원|달러|usd|유로|eur)"
        r".{0,12}(?:투입|출자|투자)",
        headline,
    )
    direct_investment = re.search(r"인수(?:전|거래)?(?:에)?\s*.{0,24}(?:투자|출자)", headline)
    if not ((has_participation or direct_investment) and has_contribution):
        return False
    # Spending money and joining an acquisition also describes an ordinary
    # bidder. Require an explicit contributor role or another bidder owning
    # the acquisition before treating the headline company as an investor.
    explicit_contributor = re.search(
        r"재무적\s*투자자|소수\s*지분\s*투자자|출자자|투자자로|자금\s*지원|"
        r"(?<![a-z])fi(?:로|로서|참여|\s)",
        headline,
    )
    other_bidder = re.search(
        r"(?:[,…⋯]|\.{3})\s*[가-힣a-z0-9&.·-]{2,40}"
        r"(?:의\s+[^,;…⋯]{2,60}|사\s+['‘\"“][^'’\"”]{2,60})"
        r"인수['’\"”]?(?:에)?\s*참여",
        headline,
    )
    # ``인수전에 투자`` is not a statement that this investor controls the
    # target. Require supporting investor/third-party consortium evidence;
    # ordinary bidders merely announcing an acquisition remain M&A.
    contribution_evidence = bool(direct_investment and re.search(
        r"투자자로\s*참여|인수(?:전|거래)?(?:에)?\s*(?:[가-힣a-z0-9&.]{2,40}(?:가|이)\s*)?투자|"
        r"(?:운용사|캐피털|캐피탈).{0,60}(?:구성한|추진하는).{0,30}컨소시엄.{0,16}참여|"
        r"컨소시엄에\s*참여|신주.{0,16}(?:간접\s*)?투자",
        _compact(snippet),
    ))
    if not (explicit_contributor or other_bidder or contribution_evidence):
        return False
    subject = re.match(
        r"^(?:\[[^]]+\]\s*)*(?P<party>[가-힣a-z0-9&.·-]{2,40})(?:,|\s)",
        headline,
    )
    if subject:
        for clause in re.split(r"(?<=[.!?])\s+|[。|]", _compact(snippet)):
            if not re.search(re.escape(subject.group("party")) + r"(?:은|는|이|가)?\s", clause):
                continue
            if (
                infer_control_effect(clause) in {CONTROL_TRANSFER, CONTROL_JOINT, CONTROL_BUSINESS_TRANSFER}
                and transaction_claim_context(clause) == "current"
            ):
                return False
    return True


def _is_bilateral_strategic_equity_event(
    title: str,
    snippet: str = "",
) -> bool:
    """Distinguish a bilateral minority stake from a startup funding round.

    Newsrooms often describe the same event from opposite directions:
    ``A가 B에 전략적 지분 투자`` versus ``B가 A로부터 전략적 투자 유치``.
    The latter must not become a separate startup-funding event when the
    article also states a concrete share acquisition.
    """

    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    if not any(
        term in headline
        for term in (
            "전략적 투자 유치",
            "전략적투자 유치",
            "전략적 투자를 유치",
            "전략적투자를 유치",
            "지분 투자 유치",
            "지분투자 유치",
            "지분 투자를 유치",
            "지분투자를 유치",
        )
    ):
        return False
    if any(
        term in headline
        for term in (
            "시리즈",
            "series ",
            "프리 a",
            "프리a",
            "pre-a",
            "프리 ipo",
            "프리ipo",
            "pre-ipo",
            "시드",
            "seed",
            "라운드",
        )
    ):
        return False
    return bool(
        re.search(
            r"(?:지분(?:율)?|주식|의결권)"
            r".{0,18}(?:취득|인수|매입|확보)",
            text,
        )
        or re.search(
            r"(?:취득|인수|매입|확보)"
            r".{0,18}(?:지분(?:율)?|주식|의결권)",
            text,
        )
    )


def _is_explicit_acquisition_intent(title: str) -> bool:
    """Recognize a named buyer's stated intent without inventing a contract."""

    compact = _compact(title)
    if "인수" not in compact:
        return False
    return bool(
        re.search(
            r"인수(?:를|을|하고|하길|할)?\s*"
            r"(?:의향|희망|원한다|원해|하고\s*싶다|하고싶다|뜻\s*밝혔)",
            compact,
        )
        or re.search(
            r"(?:인수\s*)?의향(?:을|를)?\s*(?:밝혔|표명|내비)",
            compact,
        )
    )


def _is_deal_arranger_headline(title: str) -> bool:
    """12/09 "우리투자증권, 한화생명 애큐온 인수 5030억원 주선…임종룡 비은행
    승부수": the arranger's business, led by the arranger, is not the deal."""
    lead = re.match(r"^\s*(?:\[[^\]]+\]\s*)*(?P<lead>[^,，…]{2,20}?(?:증권|투자증권|은행|금융|금융지주|캐피탈))\s*[,，]\s*(?P<rest>.+)",
                    title)
    return bool(lead and re.search(r"(?:인수|매각|M&A)[^…⋯]{0,30}?주선(?!\s*(?:무산|철회))", lead["rest"], re.I))


def _is_funding_outlook_commentary(title: str) -> bool:
    """12/09 "[Company Watch] 웍스아웃, 패션업황 변수에 투자유치 '장기전'": an
    outlook on a raise with no round, amount or investor is not a raise."""
    compact = _compact(title)
    if not re.search(r"투자\s*유치", compact):
        return False
    if re.search(r"\d[\d,.]*\s*(?:조|억|만)|시리즈|시드|브릿지|브리지|프리\s*ipo|(?:으로부터|로부터)", compact, re.I):
        return False
    return bool(re.search(r"장기전|난항|안갯속|빨간불|먹구름|고전|험로|가시밭길|변수|제동|지연", compact))


def _is_acquisition_financing_performance(title: str) -> bool:
    """Separate an arranger's franchise/performance from a financed deal."""

    compact = _compact(title)
    if "인수금융" not in compact and "인수 금융" not in compact:
        return False
    active_deal_terms = (
        "인수를 위한",
        "인수 위한",
        "인수자금 조달",
        "인수 자금 조달",
        "인수금융 조달",
        "인수금융 주선",
        "인수금융 약정",
        "우선협상대상자",
        "본입찰",
        "예비입찰",
        "인수 추진",
        "매각 추진",
    )
    if any(term in compact for term in active_deal_terms):
        return False
    current_milestone = re.search(
        r"(?:본계약\s*체결|(?:인수|매각)\s*계약\s*체결|거래\s*종결|"
        r"(?:인수|매각)\s*완료)",
        compact,
    )
    historical_milestone = re.search(
        r"(?:본계약\s*체결|(?:인수|매각)\s*계약\s*체결|거래\s*종결|"
        r"(?:인수|매각)\s*완료).{0,16}"
        r"(?:\d+\s*(?:년|개월)|이후|후|전|지난|과거)",
        compact,
    )
    if current_milestone and not historical_milestone:
        return False
    performance_terms = (
        "독주",
        "실적",
        "성과",
        "강자",
        "경쟁력",
        "시장 점유",
        "시장점유",
        "점유율",
        "리그테이블",
        "수익",
    )
    post_financing_terms = (
        "만기",
        "기한 연장",
        "기간 연장",
        "두달 연장",
        "개월 연장",
        "차환",
        "리파이낸싱",
        "대주단 교체",
        "대주단 변경",
        "상환",
    )
    return any(term in compact for term in performance_terms + post_financing_terms)


def _is_post_acquisition_operating_investment(title: str) -> bool:
    """Exclude CAPEX announced after an already completed acquisition."""

    compact = _compact(title)
    if "인수" not in compact or "투자" not in compact:
        return False
    if any(
        term in compact
        for term in (
            "지분 투자",
            "지분투자",
            "전략적 투자",
            "투자회사 인수",
            "투자사 인수",
            "추가 인수",
        )
    ):
        return False
    return bool(
        re.search(
            r"인수.{0,24}(?:\d+\s*(?:년|개월)\s*만에|후|뒤|이후)"
            r".{0,36}(?:\d[\d,.]*\s*(?:조|억|만)?\s*원?(?:대)?\s*)?투자",
            compact,
        )
    )


def _is_public_entity_investment_attraction(title: str) -> bool:
    """Reject regional/corporate CAPEX attraction as startup fundraising."""

    compact = _compact(title)
    if not any(term in compact for term in ("투자 유치", "투자유치")):
        return False
    subject = re.split(r"[,，]", compact, maxsplit=1)[0].strip()
    return bool(
        re.search(
            r"(?:특별시|광역시|자치시|자치도|도청|시청|군청|구청|"
            r"경제자유구역청|지자체)$",
            subject,
        )
        or subject in {"전남광주특별시", "광주시", "전남도", "전라남도"}
    )


def is_bundled_operating_business_sale(title: str) -> bool:
    """A named operating bundle is distinct from the properties it also sells."""
    dense = re.sub(r"\s+", "", _compact(title))
    if "통매각" not in dense:
        return False
    scope = dense.split("통매각", 1)[0]
    if re.search(r"부동산|건물|토지|사옥|폐점|자가점포", scope):
        return False
    return bool(
        "대형마트" in scope and any(term in scope for term in ("본사", "온라인"))
        or re.search(r"사업(?:부문|부)|영업권|영업조직", scope)
    )


def _is_single_store_asset_sale(title: str, text: str) -> bool:
    """Separate one retail branch/property sale from enterprise M&A."""

    headline = _compact(title)
    combined = _compact(text)
    if "매각" not in headline:
        return False
    if is_bundled_operating_business_sale(title):
        return False
    if any(
        term in headline
        for term in (
            "회사 매각",
            "법인 매각",
            "사업부",
            "사업부문",
            "영업권",
            "영업양수",
            "영업양도",
            "포괄 양수",
            "포괄 양도",
            "경영권",
            "지분",
            "주식",
        )
    ):
        return False
    # A branch name can also be the subject of a genuine operating-business
    # transfer.  Preserve explicit transfer of the operation, people or store
    # contracts even when the short headline only says ``점 매각``.
    if any(
        term in combined
        for term in (
            "영업양수도",
            "영업 양수도",
            "영업양도",
            "영업 양도",
            "영업양수",
            "영업 양수",
            "영업권",
        )
    ) or (
        "운영권" in combined
        and any(
            term in combined
            for term in ("인력", "가맹계약", "가맹점 계약", "계약 승계")
        )
    ):
        return False
    retail_context = any(
        term in combined
        for term in ("백화점", "롯데百", "百", "마트", "아울렛", "쇼핑몰")
    )
    named_branch = bool(
        re.search(
            r"[가-힣a-z0-9]{1,24}점(?:\s*[,，]|\s+).{0,48}매각"
            r"|(?:지점|점포|매장).{0,30}매각",
            headline,
            flags=re.IGNORECASE,
        )
    )
    # A named single branch is itself an asset-level subject.  Do not depend
    # on a search snippet containing the word ``부동산`` because providers
    # often truncate that explanatory clause.
    return retail_context and named_branch


def _is_property_asset_roundup(title: str, text: str) -> bool:
    """Reject multi-property market roundups framed as finding an owner."""

    headline = _compact(title)
    combined = _compact(text)
    if is_bundled_operating_business_sale(title):
        return False
    if any(
        term in combined
        for term in (
            "영업양수도",
            "영업 양수도",
            "영업양도",
            "영업 양도",
            "영업권",
            "경영권",
            "지분 매각",
            "주식 매각",
            "회사 매각",
            "법인 매각",
            "사업부 매각",
        )
    ):
        return False
    has_property_pool = bool(
        re.search(
            r"(?:은행\s*)?(?:점포|지점|매장|건물|사옥|부동산)"
            r".{0,30}(?:쏟아지|매물|공매|경매|매각\s*시장)",
            headline,
            flags=re.IGNORECASE,
        )
    )
    roundup_framing = any(
        term in headline
        for term in (
            "문 닫은",
            "폐점",
            "쏟아지",
            "매물",
            "새 주인 찾기",
            "새주인 찾기",
        )
    )
    return has_property_pool and roundup_framing


def _is_executive_profile_with_transaction_background(title: str) -> bool:
    """Exclude executive-tenure profiles that only reuse M&A background."""

    compact = _compact(title)
    profile_terms = (
        "연임 시험대",
        "리더십 시험대",
        "임기 막판",
        "취임 1년",
        "연임 향방",
    )
    if not any(term in compact for term in profile_terms):
        return False
    if not any(term in compact for term in ("m&a", "인수", "매각", "합병")):
        return False
    return not _has_concrete_current_transaction_fact(compact)


def _is_full_exit_of_disclosed_minority_holding(
    title: str,
    snippet: str = "",
) -> bool:
    """Treat sale of all *held* minority shares as a portfolio exit.

    ``지분 전량`` describes all shares owned by the seller, not necessarily
    100% of the target.  Explicit control or largest-shareholder evidence still
    wins and remains a control transaction.
    """

    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    if not (
        "지분 전량 매각" in headline
        or ("보유 지분 전량" in headline and "매각" in headline)
    ):
        return False
    if any(
        term in text
        for term in (
            "경영권 이전",
            "경영권 매각",
            "경영권 포함",
            "경영권을 포함",
            "최대주주 변경",
            "최대주주로",
            "최대주주가",
            "최대주주 지분",
            "최대주주 보유 지분",
            "지배주주 지분",
            "지배주주 보유 지분",
            "주인 바뀐다",
            "자회사 지분 100%",
            "법인 지분 100%",
        )
    ):
        return False
    if any(
        term in text
        for term in (
            "소수지분",
            "소수 지분",
            "비경영권",
            "경영권과 무관",
            "경영권 변동 없",
            "재무적 투자 회수",
        )
    ):
        return True
    percentages = _ownership_percentages(text)
    return bool(percentages) and max(percentages) <= 50


def is_noncorporate_property_or_lease_transaction(title: str, snippet: str = "") -> bool:
    """Separate personal lease obligations and civic premises from businesses."""
    headline = _compact(title)
    if not re.search(r"인수|매각|양수|양도|승계", headline):
        return False
    # Operating businesses and equity remain eligible even when their assets
    # include premises or the deal transfers a tenant's deposit obligation.
    if re.search(r"(?:경영권|사업부(?:문)?|영업권|영업\s*양수도|회사|기업|법인|지분|주식).{0,24}(?:인수|매각|양수|양도)", headline):
        return False
    civic = r"(?:[가-힣]{1,12}(?:도청|시청|군청|구청)|청사|공유재산|관공서)"
    if re.search(rf"{civic}.{{0,24}}(?:매각|양도)|(?:매각|양도).{{0,24}}{civic}", headline):
        return True
    # The title may name the local authority instead of spelling out its
    # premises. Use source evidence only when the same civic subject is named.
    authority = re.search(r"[가-힣]{1,12}(?:도청|시청|군청|구청)", headline)
    if authority and authority.group() in snippet and re.search(rf"{civic}.{{0,24}}(?:매각|양도)|(?:매각|양도).{{0,24}}{civic}", snippet):
        return True
    lease_context = bool(re.search(r"전세(?:금|보증금)?|임차\s*보증금|보증금\s*(?:반환|회수)", headline))
    obligation_action = bool(re.search(r"(?:잔액|채무|보증금|낙찰자).{0,24}(?:인수|승계)|(?:인수|승계).{0,24}(?:잔액|채무|보증금)", headline))
    return lease_context and obligation_action


def is_underwriting_or_acquisition_support(title: str, snippet: str = "") -> bool:
    """Check what is underwritten, or whose program is reporting results."""
    if re.search(r"(?:\bPF\b|프로젝트\s*파이낸싱)\s*(?:대출채권|대출)?\s*"
                 r"(?:\d[\d,.조억만\s]*원?\s*)?(?:공동\s*)?인수", title, re.I):
        return not re.search(r"(?:지분|경영권|사업부|운영권)\s*(?:을|를)?\s*(?:인수|취득|양수)", title)
    if re.search(r"인수\s*창업", title) and re.search(r"(?:성공\s*)?사례\s*\d+\s*건\s*배출", title):
        return True
    if "보험" not in title or "인수" not in title:
        return False
    if re.search(r"경영권|지분|사업부|영업양수|보험사(?:를|의)?\s*(?:공동\s*)?인수|(?:생명|손보|화재)\s*(?:공동\s*)?인수", title):
        return False
    return bool(re.search(r"(?:보험(?:계약|위험|리스크)|위험).{0,20}(?:공동\s*)?인수", title)
                or (re.search(r"공동\s*인수", title)
                    and re.search(r"보험\s*(?:종목|위험|위험요율|인수능력)|위험.{0,18}평가하고\s*인수", snippet)))


def is_partnership_after_past_bid(title: str, snippet: str = "") -> bool:
    """A new operating partnership may recount an earlier unsuccessful bid."""
    clauses = re.split(r"[…⋯]+|\.{2,}", _compact(title), maxsplit=1)
    if len(clauses) != 2 or not re.search(r"인수\s*(?:검토|타진|논의)\s*$", clauses[0]):
        return False
    if not re.search(r"^(?:협상\s*)?(?:무산|결렬|불발)\s*(?:이후|후|뒤)\s*.{0,35}(?:협력|제휴)", clauses[1]):
        return False
    if re.search(r"지분|합병|인수|매각|경영권|투자\s*유치", clauses[1]):
        return False
    return not re.search(
        r"(?:오늘|이날|이번에)[^.!?…|]{0,45}(?:인수|협상|본계약)[^.!?…|]{0,16}"
        r"(?:재개|재추진|체결|종결|철회|해지|결렬|무산)(?:했|됐|되었|했다)",
        snippet,
    )


def is_non_deal_transaction_content(title: str, snippet: str = "") -> bool:
    headline = _compact(title)
    text = _compact(f"{title} {snippet}")
    if (is_noncorporate_property_or_lease_transaction(title, snippet) or is_incidental_governance_content(title, snippet)
            or is_partnership_after_past_bid(title, snippet)):
        return True
    if (is_investment_recommendation_article(title, snippet)
            or is_business_dispute_without_current_deal(title, snippet)
            or is_transaction_education_event(title)
            or is_funding_program_cumulative_result(title, snippet)
            or is_investment_fund_raising(title, snippet)):
        return True
    if (headline_is_operational_investment(title, snippet)
            or is_support_selection_with_past_funding(title, snippet)):
        return True
    if (
        any(
            term in headline
            for term in ("압수수색", "수사", "조사 착수", "기소", "구속")
        )
        and any(
            term in text
            for term in (
                "미공개정보",
                "공개매수 정보",
                "정보 미리 알고",
                "내부자거래",
                "선행매매",
                "불공정거래",
                "주가조작",
            )
        )
    ):
        return True
    if (
        "의무공개매수" in headline
        and not is_mandatory_tender_offer_legal_reform_event(headline)
        and not any(
            term in headline
            for term in (
                "공개매수 개시",
                "공개매수 결정",
                "공개매수신고서",
                "공개매수 신고",
                "공개매수 완료",
                "공개매수 결과",
            )
        )
    ):
        return True
    if _is_acquisition_financing_performance(headline):
        return True
    if _is_deal_arranger_headline(title):
        return True
    if _is_funding_outlook_commentary(title):
        return True
    if _is_post_acquisition_operating_investment(headline):
        return True
    if _is_public_entity_investment_attraction(headline):
        return True
    if _is_single_store_asset_sale(headline, text):
        return True
    if _is_property_asset_roundup(headline, text):
        return True
    if _is_executive_profile_with_transaction_background(headline):
        return True
    if is_transaction_action_negated_or_contrasted(headline):
        return True
    if _is_ipo_secondary_share_sale(headline, text):
        return True
    if _is_standalone_ip_asset_purchase(headline, text):
        return True
    if _is_training_or_credential_program(headline):
        return True
    if (
        "세무조사" in headline
        and "추징" in headline
        and any(
            term in headline
            for term in ("허위 본점", "허위본점", "휴면법인", "탈세")
        )
    ):
        return True
    if _is_funding_support_program(headline, snippet):
        return True
    if _is_service_or_interview(headline) or _is_policy_event(headline):
        return True
    if _is_market_or_strategy_analysis(headline, text) or _is_ipo_roundup(headline):
        return True
    if _is_stock_price_reaction(headline):
        return True
    if _is_non_equity_security_purchase(headline):
        return True
    if _is_existing_convertible_security_conversion(headline):
        return True
    if (
        any(term in headline for term in ("자사주 매각", "자기주식 매각", "자기주식 처분"))
        and not any(
            term in headline
            for term in (
                "경영권",
                "최대주주",
                "주식양수도",
                "회사 인수",
                "회사 매각",
                "합병",
            )
        )
    ):
        return True
    if _is_non_ma_site_review_or_procurement_bid(headline, text):
        return True
    if _is_non_corporate_succession_usage(headline, text):
        return True
    if _is_targetless_acquisition_plan(headline, text):
        return True
    if any(
        term in headline
        for term in (
            "재산분할",
            "이혼소송",
            "재산 분할",
            "이혼자금",
            "이혼 자금",
            "위자료",
        )
    ) and any(
        term in text for term in ("시나리오", "재원", "배당", "담보대출", "대출")
    ):
        return True
    if "인수전" in headline and any(term in headline for term in ("실적", "주가", "운명", "전망")) and not any(
        term in headline for term in ("입찰 참여", "인수 추진", "인수 검토", "우선협상")
    ):
        return True
    if "청산" in headline and any(term in headline for term in ("m&a 잔혹사", "인수 뒤", "인수 후")):
        return True
    if (
        "매각" in headline
        and not is_bundled_operating_business_sale(title)
        and (
            any(
                term in headline
                for term in (
                    "건물",
                    "저층부",
                    "사옥",
                    "토지",
                    "부지",
                    "오피스",
                    "부동산",
                    "점포",
                    "매장",
                    "지점",
                )
            )
            or re.search(
                r"[가-힣a-z0-9]{2,24}점\s*(?:을|를|의)?\s*매각",
                headline,
                flags=re.IGNORECASE,
            )
        )
        and not any(
            term in headline
            for term in (
                "회사",
                "법인",
                "사업부",
                "사업부문",
                "영업양수",
                "영업양도",
                "운영권",
                "지분",
                "주식",
                "경영권",
                "리츠",
            )
        )
        and not (
            any(
                term in text
                for term in (
                    "영업양수도",
                    "영업 양수도",
                    "영업양도",
                    "영업 양도",
                    "영업양수",
                    "영업 양수",
                    "영업권",
                )
            )
            or (
                "운영권" in text
                and any(
                    term in text
                    for term in (
                        "인력",
                        "가맹계약",
                        "가맹점 계약",
                        "계약 승계",
                    )
                )
            )
        )
    ):
        return True
    if (
        "비영업자산" in headline
        and "매각" in headline
        and not any(
            term in headline
            for term in (
                "회사",
                "법인",
                "사업부",
                "사업부문",
                "지분",
                "주식",
                "경영권",
            )
        )
    ):
        return True
    return False


def _is_training_or_credential_program(title: str) -> bool:
    """Exclude courses and credentials that merely teach M&A/governance."""

    compact = _compact(title)
    has_training_subject = any(
        term in compact
        for term in (
            "교육",
            "강좌",
            "강의",
            "아카데미",
            "자격과정",
            "자격 과정",
            "자격증",
            "지도사",
        )
    )
    has_program_action = any(
        term in compact
        for term in (
            "개강",
            "개설",
            "수강",
            "교육생 모집",
            "수강생 모집",
            "자격시험",
            "양성 과정",
            "양성과정",
        )
    )
    return has_training_subject and has_program_action


def _is_non_ma_site_review_or_procurement_bid(title: str, text: str) -> bool:
    """Block operational uses of M&A milestone words.

    ``실사`` also describes a factory-site inspection, while ``본입찰`` can be
    a procurement or power-market auction.  Only explicit ownership/business
    transfer language may override these contextual exclusions.
    """

    explicit_transfer_terms = (
        "경영권",
        "회사 매각",
        "회사 인수",
        "법인 매각",
        "법인 인수",
        "지분 매각",
        "지분 인수",
        "주식양수도",
        "영업양수",
        "영업양도",
        "사업부 매각",
        "공장 매각",
        "공장 인수",
        "생산시설 매각",
        "생산시설 인수",
        "자산 매각",
        "자산 인수",
        "매각 본입찰",
        "인수 본입찰",
    )
    if any(term in title for term in explicit_transfer_terms):
        return False

    has_site_review = bool(
        re.search(
            r"(?:부지|입지|후보지|공장터|공장|생산공장|생산시설|제조시설)"
            r".{0,16}(?:실사|답사|현장점검|현장 점검)"
            r"|(?:실사|답사).{0,16}"
            r"(?:부지|입지|후보지|공장터|공장|생산공장|생산시설|제조시설)",
            title,
        )
    )
    if has_site_review:
        return True

    has_bid = any(term in title for term in ("본입찰", "예비입찰", "입찰"))
    procurement_terms = (
        "ess",
        "전력시장",
        "용량시장",
        "전력거래",
        "배터리 공급",
        "공급 물량",
        "조달 입찰",
        "조달 사업",
        "사업자 입찰",
        "수주",
    )
    return has_bid and any(term in text for term in procurement_terms)


def _is_stock_price_reaction(title: str) -> bool:
    """Treat transaction-themed price moves as market reaction, not a deal."""

    has_price_move = any(
        term in title
        for term in (
            "급등",
            "급락",
            "치솟",
            "상한가",
            "하한가",
            "강세",
            "약세",
        )
    )
    has_market_evidence = any(
        term in title
        for term in ("주가", "증시", "장중", "공시 pick", "특징주")
    ) or bool(re.search(r"\d+(?:\.\d+)?\s*%대?", title))
    return has_price_move and has_market_evidence


def _is_non_equity_security_purchase(title: str) -> bool:
    """Reject bond purchases where ``인수`` does not mean acquiring a company."""

    if _is_new_convertible_equity_investment(title):
        return False
    if any(
        term in title
        for term in (
            "주식 인수",
            "지분 인수",
            "주식 매입",
            "지분 매입",
            "경영권",
            "주식양수도",
            "영업양수",
            "영업양도",
        )
    ):
        return False
    if (
        any(term in title for term in ("발행", "조달", "자금 마련", "자금마련"))
        and any(
            term in title
            for term in (
                "경영권",
                "회사 인수",
                "인수 추진",
                "인수 계약",
                "인수 완료",
                "합병",
            )
        )
    ):
        return False
    instrument = (
        r"(?:전환사채|교환사채|신주인수권부사채|회사채|무보증사채|"
        r"사모사채|공모사채|채무증권|"
        r"(?<![a-z0-9])cb(?![a-z0-9]))"
    )
    purchase = r"(?:상호\s*)?(?:인수|매입|매수|공개매수|상환)"
    return bool(
        re.search(rf"{instrument}.{{0,24}}{purchase}", title, flags=re.IGNORECASE)
        or re.search(rf"{purchase}.{{0,24}}{instrument}", title, flags=re.IGNORECASE)
    )


def _is_existing_convertible_security_conversion(title: str) -> bool:
    """Separate conversion of an existing bond from a new equity investment."""

    compact = _compact(title)
    if _is_new_convertible_equity_investment(compact):
        return False
    instrument = r"(?:전환사채|(?<![a-z0-9])cb(?![a-z0-9]))"
    conversion = (
        r"(?:(?:조기\s*)?전환|전환청구|전환권\s*행사|"
        r"주식(?:으로)?\s*전환)"
    )
    if not re.search(
        rf"(?:{instrument}.{{0,24}}{conversion}|{conversion}.{{0,24}}{instrument})",
        compact,
        flags=re.IGNORECASE,
    ):
        return False
    # A purchase/subscription and conversion reported in the same headline is
    # a current financing or stake investment.  Do not erase that new event
    # merely because the instrument is converted immediately afterwards.
    new_acquisition_terms = (
        "신규",
        "인수",
        "매입",
        "취득",
        "납입",
        "투자 결정",
        "투자 집행",
    )
    if any(term in compact for term in new_acquisition_terms):
        return False

    # Suppress only when the headline itself establishes that the security was
    # already held and today's event is its later conversion.  A bare ``CB
    # 전환`` without either new-purchase or existing-holder evidence remains
    # reviewable instead of being silently discarded.
    existing_holding_terms = (
        "기존 보유",
        "기존에 보유",
        "보유하던",
        "보유 중인",
        "보유중인",
        "조기전환",
        "조기 전환",
        "전환청구",
        "전환 청구",
        "전환권 행사",
    )
    return any(
        term in compact
        for term in existing_holding_terms
    )


def _is_new_convertible_equity_investment(title: str) -> bool:
    """Recognize a newly purchased convertible immediately turned into equity."""

    compact = _compact(title)
    has_convertible = bool(
        re.search(
            r"(?:전환사채|(?<![a-z0-9])cb(?![a-z0-9]))",
            compact,
            flags=re.IGNORECASE,
        )
    )
    has_new_purchase = any(
        term in compact
        for term in (
            "신규",
            "인수",
            "매입",
            "취득",
            "납입",
            "투자 결정",
            "투자 집행",
        )
    )
    has_conversion = any(
        term in compact
        for term in (
            "주식 전환",
            "주식으로 전환",
            "전환해",
            "전환하여",
            "전환 후",
        )
    )
    has_equity_outcome = any(
        term in compact
        for term in ("지분", "주식", "의결권")
    )
    return (
        has_convertible
        and has_new_purchase
        and has_conversion
        and has_equity_outcome
    )


def _is_non_corporate_succession_usage(title: str, text: str) -> bool:
    # ``약가승계`` is continuity of a regulated medicine price, not ownership
    # succession or a transaction milestone.
    return any(
        term in text
        for term in (
            "약가승계",
            "약가 승계",
            "양도양수 약가",
            "양도·양수 약가",
        )
    )


def _has_max_shareholder_transition(text: str) -> bool:
    compact = _compact(text)
    return any(
        term in compact
        for term in (
            "1대 주주",
            "1대주주",
            "최대주주 등극",
            "최대주주로",
            "최대 주주로",
            "최대주주 지위 확보",
        )
    )


def _is_targetless_acquisition_plan(title: str, text: str = "") -> bool:
    headline = _compact(title)
    cash_outlook = bool(
        re.search(r"파킹\s*통장|실탄|인수\s*예산|인수\s*자금|유휴\s*자금", headline)
        and re.search(r"(?:m&a|인수전|추가\s*인수).{0,18}(?:나설까|나서나|나설지|전망|계획|준비|채비|[.…]{2,}$)", headline)
        and not _has_concrete_current_transaction_fact(headline)
    )
    if cash_outlook:
        # Time/adverb phrases before '인수전' do not name a target. A named
        # target still preserves a preparation story, even alongside cash.
        targets = re.findall(r"([가-힣a-z0-9&.]{2,30})\s+(?:지분\s+)?인수", headline)
        generic = {"연내", "올해", "내년", "향후", "하반기", "상반기", "추가", "기업", "회사", "업체", "본격"}
        if not any(target not in generic for target in targets):
            return True
    has_generic_target = bool(
        re.search(
            r"(?:로봇|ai|바이오|해외|미국)?\s*(?:기업|회사|업체)\s*"
            r"(?:추가\s*)?인수",
            title,
            flags=re.IGNORECASE,
        )
    )
    target_not_named = any(
        term in text
        for term in (
            "구체적인 대상은 아직",
            "구체적 대상은 아직",
            "인수 대상은 정해지지",
            "인수 대상은 아직 정해지지",
            "대상은 정해지지",
            "대상은 아직 정해지지",
            "대상 미정",
            "후보는 정해지지",
            "후보는 아직 정해지지",
            "후보가 정해지지",
            "후보가 아직 정해지지",
            "구체적 후보 미정",
            "구체적인 후보 미정",
        )
    )
    generic_plan = "추가 인수" in title and any(
        term in title
        for term in ("실탄", "본격화", "나설", "전망", "가능성", "계획", "주목")
    )
    return has_generic_target and (target_not_named or generic_plan)


def _is_service_or_interview(title: str) -> bool:
    if any(term in title for term in ("m&a 자문기관", "m&a자문기관", "자문기관 등록")):
        return True
    if any(term in title for term in ("[ib 라운지]", "ib 라운지", "인터뷰")) and "인수금융" in title:
        return True
    return "인수금융 다시" in title and not any(
        term in title for term in ("본입찰", "예비입찰", "우선협상", "계약", "매각")
    )


def _is_policy_event(title: str) -> bool:
    if (
        re.search(r"(?:자본시장|금융시장|금융권).{0,12}(?:구조\s*개혁|제도\s*개편|정책\s*개혁)", title)
        and not re.search(r"(?:인수|매각|합병|공개매수|주식양수도)", title)
    ):
        return True
    return any(term in title for term in ("대통령", "이 대통령", "정부")) and any(
        term in title for term in ("vc", "벤처캐피탈", "투자자 간담회", "투자 확대 요청")
    )


def _is_ipo_roundup(title: str) -> bool:
    compact = _compact(title)
    if any(
        term in compact
        for term in (
            "[ipo챗]",
            "ipo챗",
            "하반기 ipo 기대주",
            "주간 ipo",
            "공모주 일정",
        )
    ):
        return True
    if any(term in compact for term in ("이번 주", "이번주")) and any(
        term in compact
        for term in ("ipo", "기업공개", "상장", "공모주", "청약", "수요예측")
    ):
        return True
    if (
        any(term in compact for term in ("증시어택", "유망 테크·바이오", "유망 테크", "강소기업"))
        and "공모주" in compact
        and bool(re.search(r"\d{1,2}월\s*공모주", compact))
        and not any(
            term in compact
            for term in (
                "상장예비심사",
                "상장 예비심사",
                "증권신고서 제출",
                "공모가 확정",
                "수요예측 시작",
                "청약 시작",
            )
        )
    ):
        return True
    if (
        ("스팩 합병" in compact or "스팩합병" in compact)
        and any(term in compact for term in ("주관 실적", "주관사 실적", "주관 확대"))
        and not re.search(
            r"[가-힣a-z0-9&.]{2,40}(?:스팩|spac)"
            r".{0,25}(?:와|과)?\s*(?:합병|합병상장)",
            compact,
            flags=re.IGNORECASE,
        )
    ):
        return True
    if any(term in compact for term in ("개사 승인", "개사 신청", "개사 청구", "개사 접수")) and not re.search(
        r"[가-힣a-z0-9&.]{2,30},\s*(?:코스닥|코스피|ipo|상장)",
        compact,
        flags=re.IGNORECASE,
    ):
        return True
    return False


def _is_market_or_strategy_analysis(title: str, text: str) -> bool:
    if (re.search(r"인수\s*투자", title)
            and re.search(r"그림은|구상은|청사진|셈법", title)
            and not _has_explicit_current_deal_action(title)):
        return True
    if _is_targetless_acquisition_plan(title, text):
        return True
    if _is_comparative_deal_valuation_analysis(title):
        return True
    if (
        re.search(r"['‘\"“][^'’\"”]{2,45}(?:인수|매각|합병)['’\"”]", title)
        and re.search(r"골머리|아픈\s*손가락|실적\s*부진|주주\s*환원|재무\s*부담", title)
        and not _has_explicit_current_deal_action(title)
    ):
        # The quoted transaction identifies the background. The main clause
        # evaluates its financial/operating implications, not a new milestone.
        return True
    if _is_new_owner_post_deal_series(title):
        return True
    if _is_broker_research_without_current_deal(title, text):
        return True
    if _is_use_of_proceeds_analysis(title):
        return True
    if _is_ipo_secondary_share_sale(title, text):
        return True
    has_concrete_current_fact = _has_concrete_current_transaction_fact(title)
    if (
        "매각법" in title
        and any(term in title for term in ("이상한", "feat.", "feat "))
        and not has_concrete_current_fact
    ):
        return True
    if (
        "[지배구조 톺아보기]" in title
        and not has_concrete_current_fact
    ):
        return True
    if (
        "사업승계" in title
        and any(
            term in title
            for term in (
                "후계자 없어",
                "폐업 고려",
                "제3자 길",
                "중소기업",
                "中企",
            )
        )
        and not has_concrete_current_fact
    ):
        return True
    if _is_post_sale_operating_analysis(title):
        return True
    if _is_multi_deal_market_roundup(title) and not has_concrete_current_fact:
        return True
    if _is_cooperation_main_clause_with_background_deal(title):
        return True
    if _is_hypothetical_sports_roster_story(title):
        return True
    if _is_succession_outlook_without_action(title):
        return True
    if (
        any(term in title for term in ("판 커졌다", "판이 커졌다", "자본 싸움"))
        and any(term in title for term in ("m&a", "인수전", "매각"))
        and len(re.findall(r"[·ㆍ/]", title)) >= 2
        and not has_concrete_current_fact
    ):
        # A headline that strings together several issuers to describe the
        # state of a market is not one transaction.  Those issuers may still
        # appear through their own concrete deal articles.
        return True
    if (
        "보험사 인수전" in title
        and any(term in title for term in ("시시각각", "희비", "엇갈", "명암"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        (
            "보험사 사려면" in title
            or "이중레버리지" in title
        )
        and any(term in title for term in ("m&a", "인수", "매각"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        re.search(r"(?:매각|인수|합병).{0,18}성공할까", title)
        and not has_concrete_current_fact
    ):
        return True
    if (
        "m&a" in title
        and any(term in title for term in ("잘나가던", "흔들렸다", "발목 잡"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        any(term in title for term in ("사업 지형 바뀐다", "사업지형 바뀐다"))
        and not has_concrete_current_fact
    ):
        return True
    if title.startswith("[오늘who]") and not has_concrete_current_fact:
        return True
    if (
        "가업승계" in title
        and any(term in title for term in ("성패", "상속 닥치면", "시간에 달렸다"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        "[스페셜리포트]" in title
        and any(term in title for term in ("행동주의", "승계", "지배구조", "m&a"))
        and not has_concrete_current_fact
    ):
        return True
    if "[vc 브리핑]" in title:
        has_specific_funding_fact = bool(
            re.search(
                r"(?:시리즈\s*[a-e]|프리\s*[a-e]|프리\s*ipo|시드)"
                r"|(?:\d[\d,.]*\s*(?:조|억|만)?\s*원).{0,18}투자\s*유치"
                r"|투자\s*유치.{0,18}(?:\d[\d,.]*\s*(?:조|억|만)?\s*원)",
                title,
                flags=re.IGNORECASE,
            )
        )
        if not has_specific_funding_fact:
            return True
    if any(term in title for term in ("vc’s pick", "vc's pick")):
        return True
    if (
        any(
            term in title
            for term in (
                "m&a 바람",
                "인수합병 바람",
                "인수·합병 바람",
                "m&a 체급",
                "인수합병 체급",
                "인수·합병 체급",
            )
        )
        and not _has_concrete_current_transaction_fact(title)
    ):
        return True
    if (
        "기업지배구조 코드" in title
        and any(term in title for term in ("개정", "개편", "시행", "가이드라인"))
        and not _has_concrete_current_transaction_fact(title)
    ):
        return True
    if (
        "승계" in title
        and any(term in title for term in ("세제 지원", "세제지원"))
        and any(term in title for term in ("진입 규제", "규제 완화", "풀어야", "개선해야"))
        and not _has_concrete_current_transaction_fact(title)
    ):
        return True
    if "엑시트" in title and any(term in title for term in ("되나", "조짐", "장기화", "전망", "지연")) and not any(
        term in title for term in ("매각 추진", "지분 매각 결정", "매각 계약", "거래 종결")
    ):
        return True
    if any(
        term in title
        for term in (
            "m&a 소폭 감소",
            "m&a 통계",
            "주식매수청구대금",
            "시장 동향",
            "시장 전망",
            "m&a로 투자 확대",
            "m&a 역사",
            "인수합병 역사",
            "인수·합병 역사",
            "기업들 …",
            "기업들...",
            "기업들 … 미국",
            "m&a 잔혹사",
            "산업 동향",
            "산업동향",
            "업계 동향",
            "업계동향",
        )
    ):
        return True
    if re.search(r"(?:m&a|인수합병|인수·합병)\s*\d+\s*건", title):
        return True
    if (
        re.search(r"(?:보험사|기업|회사|매물|거래)\s*\d+\s*(?:곳|건)", title)
        and any(term in title for term in ("인수전", "매각", "매물", "m&a", "눈독"))
    ):
        return True
    if (
        any(term in title for term in ("빅테크", "cvc", "기업들", "업계"))
        and any(term in title for term in ("투자하고 인수", "투자·인수", "인수 전략", "투자 전략"))
        and not any(
            term in title
            for term in (
                "계약 체결",
                "인수 완료",
                "인수 계약",
                "지분 취득",
                "지분 인수",
                "합병 결정",
                "우선협상대상자",
            )
        )
    ):
        return True
    if "투자 확대" in title and any(term in title for term in ("기업들", "곳간", "호황", "시장", "동향")):
        return True
    if any(term in title for term in ("주주행동주의가", "밸류에이션 정상화")) and "m&a" in text:
        return True
    if (
        "학습효과" in title
        and "무산" in title
        and any(term in title for term in ("인수", "매각", "합병"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        any(term in title for term in ("투자 효과", "인수 효과", "합병 효과"))
        and any(
            term in title
            for term in (
                "매수 유지",
                '"매수" 유지',
                "‘매수’ 유지",
                "투자의견",
                "목표주가",
                "증권 \"매수\"",
                "증권 ‘매수’",
            )
        )
        and not has_concrete_current_fact
    ):
        return True
    concrete_governance_terms = (
        "전환 결정",
        "전환 완료",
        "최대주주 변경",
        "계열분리 결정",
        "합병 결정",
        "주식양수도",
        "지분 매각",
        "지분 인수",
    )
    if (
        (
            any(term in title for term in ("업계", "산업", "가족회사 시대"))
            and any(
                term in title
                for term in (
                    "지주사 전환 가속",
                    "지주회사 전환 가속",
                    "지배구조 재편 본격화",
                    "지배구조 대수술",
                )
            )
        )
        and not any(term in title for term in concrete_governance_terms)
        and not has_concrete_current_fact
    ):
        return True
    if (
        "가족회사" in title
        and "시대" in title
        and any(term in title for term in ("지배구조", "대수술", "재편"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        any(term in title for term in ("[기획]", "[집중분석]", "[심층분석]"))
        and any(
            term in title
            for term in (
                "오너 리스크",
                "오너 리...",
                "세무조사",
                "사모펀드 압박",
            )
        )
        and not has_concrete_current_fact
    ):
        return True
    if (
        "승계" in title
        and any(term in title for term in ("진퇴양난", "어렵다", "승계의 덫", "승계 ‘덫"))
        and not has_concrete_current_fact
    ):
        return True
    if (
        any(term in title for term in ("운영 종료", "사업 철수", "매장 철수", "영업 종료"))
        and any(term in title for term in ("매각 앞두고", "인수 앞두고", "매각 이후", "인수 이후"))
        and not any(
            term in title
            for term in (
                "매각 결정",
                "매각 계약",
                "매각 완료",
                "인수 결정",
                "인수 계약",
                "인수 완료",
            )
        )
    ):
        return True
    if (
        re.search(r"(?:작년|지난해|재작년).{0,50}(?:인수|매각|합병)", title)
        and not any(
            term in title
            for term in (
                "재추진",
                "다시 추진",
                "재매각",
                "추가 인수",
                "신규 인수",
                "새 원매자",
                "협상 재개",
                "매각 결정",
                "매각 계약",
                "매각 완료",
                "합병 결정",
                "합병 계약",
                "합병 완료",
                "지분 취득",
                "지분 인수",
                "주식양수도",
                "계약 체결",
                "거래 종결",
                "본입찰",
                "예비입찰",
                "입찰 참여",
                "우선협상대상자",
                "우선협상",
                "우협 선정",
                "실사 착수",
                "실사 돌입",
                "숏리스트",
            )
        )
    ):
        return True
    return False


def _is_shareholder_return_disposal_analysis(title: str, snippet: str) -> bool:
    headline = _compact(title)
    if _has_concrete_current_transaction_fact(headline) or re.search(
        r"(?:블록딜|지분\s*(?:처분|매각)|주식\s*(?:처분|매각)).{0,16}"
        r"(?:결정|체결|완료|종결|마쳤|실시했)", headline,
    ):
        return False
    return bool(
        re.search(r"주주\s*환원|자사주\s*소각", headline)
        and re.search(r"역설|영향|분석|효과", headline)
        and re.search(r"(?:지분|주식)\s*매각", headline)
        and re.search(r"분석한\s*결과|소각\s*내역|공시.{0,30}분석", snippet)
    )


def is_multi_target_deal_outlook(title: str) -> bool:
    # A list of unrelated targets followed only by a market-wide timing
    # question is commentary. A named bidder, target or new deadline in the
    # tail does not match this frame and is classified on its own evidence.
    return bool(re.search(
        r"^[\w&.-]+(?:\s*[·ㆍ]\s*[\w&.-]+){2,}\s*(?:…|⋯|\.{2,})\s*"
        r"(?:(?:올해|연말|연내)\s*)?[‘'“\"]?(?:빅\s*딜|대형\s*(?:딜|M&A))[’'”\"]?(?:들)?\s*"
        r"(?:해\s*넘길까|해를\s*넘기나|연내\s*마무리될까)\s*[?？]?\s*(?:\[[^\]]+\]\s*)?$", title, re.I,
    ))


def is_tender_practice_commentary(title: str, raw_snippet: str) -> bool:
    """An attributed view on a tender practice gives no new offer terms."""
    return bool(
        re.search(r"(?:포럼|협회|연구소|학회).{0,45}공개매수.{0,10}(?:모범|바람직|좋은 사례)", title)
        and re.search(r"의무공개매수|소액주주|일반주주|주주보호", raw_snippet)
        and not re.search(r"개시|시작|종료|연장|철회|상향|변경|성공|실패|무산|결과|주당|[0-9]\s*(?:원|%)", title)
    )


def is_material_mna_market_insight(title: str, raw_snippet: str = "") -> bool:
    """Keep a narrow set of Korea-focused M&A market commentary.

    These articles add market context but do not establish a transaction
    milestone. The headline itself must clearly be a market roundup, a market
    trend, or attributed expert analysis; snippets cannot promote a deal card
    into this category.
    """

    if is_tender_practice_commentary(title, raw_snippet):
        return True
    if is_multi_target_deal_outlook(title):
        return True
    if acquisition_inquiry_evidence(title, raw_snippet).get("role") == "analysis":
        return True
    if (is_portfolio_transaction_impact_analysis(title, raw_snippet) or is_governance_deal_history_analysis(title, raw_snippet)
            or is_acquisition_outcome_review(title, raw_snippet)):
        return True
    headline = _compact(title)
    if (re.search(r"업계.{0,35}(?:m&a|인수합병).{0,12}(?:재편|통합|구조조정)\s*(?:압력|전망)", headline)
        and re.search(r"분석|전망|보고서", raw_snippet)
        and not _has_concrete_current_transaction_fact(headline)):
        return True
    if (re.search(r"(?:보험사|금융사|계열사|기업)\s*매각\s*협상", headline)
        and re.search(r"[가-힣a-z]{2,}\s*['‘\"](?:결렬|무산)['’\"]\s*[·ㆍ,]\s*"
                      r"[가-힣a-z]{2,}\s*['‘\"](?:협의|협상)\s*중['’\"]", headline)):
        return True
    if (
        re.search(r"[가-힣a-z]+업계\s*[,，].{0,20}(?:통합|인수전|인수합병)", headline)
        and re.search(r"새판|재편|속도|전망|동향", headline)
        and not _has_concrete_current_transaction_fact(headline)
        and re.search(r"국내|한국", raw_snippet)
    ):
        return True
    if (
        re.search(r"(?:韓|한국|국내).{0,12}(?:기업\s*)?ceo", title, re.I)
        and re.search(r"인수|매각|카브아웃|m&a", headline)
        and re.search(r"절반|\d+\s*%|\d+\s*배|급증|설문|조사", headline + " " + raw_snippet)
    ):
        return True
    if (
        re.search(r"m&a(?:를)?\s*하면", headline)
        and re.search(r"한국|국내", headline)
        and re.search(r"산업.{0,20}(?:강해지는가|경쟁력|효과)", headline)
    ):
        return True
    if portfolio_finance_rebuttal_evidence(title, raw_snippet):
        return True
    if _is_shareholder_return_disposal_analysis(title, raw_snippet):
        return True
    if re.search(r"(?:지분|주식).{0,12}(?:매각|처분)\s*(?:시(?!점|장)|하면|할\s*경우)", headline) and re.search(
        r"여력|효과|시기|가능", headline,
    ):
        # A what-if capital calculation is useful context, not evidence that
        # the company has launched or decided a disposal.
        return True
    if _is_comparative_deal_valuation_analysis(title):
        return True
    if is_domestic_portfolio_rebalancing_insight(title, raw_snippet):
        return True
    if not any(term in headline for term in ("m&a", "인수합병", "인수·합병")):
        return False
    if _has_concrete_current_transaction_fact(headline):
        return False
    if any(
        term in headline
        for term in (
            "자문기관 등록",
            "교육과정",
            "세미나 개최",
            "설명회 개최",
            "플랫폼 출시",
            "서비스 출시",
        )
    ):
        return False

    multi_deal_roundup = _is_multi_deal_market_roundup(headline) or (
        "총출동" in headline
        and any(term in headline for term in ("그리고", "까지", "·", "ㆍ"))
    )
    market_frame = any(
        term in headline
        for term in (
            "m&a 시장",
            "인수합병 시장",
            "인수·합병 시장",
            "시장 동향",
            "시장 전망",
            "업계 동향",
            "거래 규모",
            "m&a 활기",
            "m&a 회복",
            "m&a 침체",
        )
    ) and any(
        term in headline
        for term in (
            "전망",
            "동향",
            "증가",
            "감소",
            "회복",
            "침체",
            "활기",
            "재편",
            "규모",
        )
    )
    expert_role = any(
        term in headline
        for term in (
            "부대표",
            "대표",
            "파트너",
            "전무",
            "교수",
            "연구위원",
            "연구원",
        )
    )
    expert_view = expert_role and any(
        term in headline
        for term in (
            "좁은 문",
            "기회",
            "전망",
            "시장",
            "활성화",
            "회복",
            "침체",
            "소부장",
            "전략",
        )
    ) and any(mark in title for mark in ('"', "“", "‘", "'"))
    snippet_has_single_deal_milestone = _has_concrete_current_transaction_fact(
        _compact(raw_snippet)
    )
    return (
        multi_deal_roundup
        or expert_view
        or (market_frame and not snippet_has_single_deal_milestone)
    )


def is_domestic_portfolio_rebalancing_insight(title: str, raw_snippet: str = "") -> bool:
    """Keep aggregate domestic divestment analysis, without inventing a deal."""

    text = _compact(f"{title} {raw_snippet}")
    headline = _compact(title)
    return bool(
        re.search(r"(?:\d+\s*대\s*그룹|주요\s*그룹|대기업|상장사)", headline)
        and re.search(r"(?:사업|사업부|계열사|경영권|지분)\s*(?:처분|매각)", headline)
        and re.search(r"(?:리밸런싱|사업\s*재편|구조\s*재편|매각\s*동향)", text)
        and (
            re.search(r"(?:국내|한국).{0,16}(?:기업|그룹|상장사)", text)
            or re.match(r"\d+\s*대\s*그룹", headline)
        )
        and not re.search(r"(?:미국|중국|일본|유럽|해외).{0,12}(?:그룹|기업)", text)
        and not re.search(r"(?:세미나|설명회|교육과정|서비스\s*출시)", headline)
    )


def _is_post_sale_operating_analysis(title: str) -> bool:
    """Recognize operating-performance coverage of an already completed sale."""

    headline = _compact(title)
    if "매각" not in headline:
        return False
    if any(
        term in headline
        for term in (
            "매각 추진",
            "매각 검토",
            "매각 결정",
            "매각 계약",
            "매각 완료",
            "매각 재개",
            "재매각",
            "본입찰",
            "예비입찰",
            "우선협상대상자",
            "우협 선정",
        )
    ):
        return False
    performance_terms = (
        "영업손실",
        "영업 손실",
        "영업이익",
        "순손실",
        "적자",
        "실적",
        "환율",
        "재무 부담",
    )
    consequence_terms = (
        "부담",
        "영향",
        "악화",
        "감소",
        "줄었다",
        "늘었다",
        "손실",
    )
    return any(term in headline for term in performance_terms) and any(
        term in headline for term in consequence_terms
    )


def _is_comparative_deal_valuation_analysis(title: str) -> bool:
    """A comparison of sale valuations is not a milestone for either company."""

    headline = _compact(title)
    return bool(
        re.match(r"^[가-힣a-z0-9&.]{2,30}\s*[,·ㆍ]\s*[가-힣a-z0-9&.]{2,30}\s", headline)
        and re.search(r"희망\s*매각가|몸값|기업가치", headline)
        and re.search(r"사모펀드|업계|시장", headline)
        and re.search(r"함수|비교|셈법|온도차|엇갈린", headline)
        and not _has_concrete_current_transaction_fact(headline)
        and not _has_explicit_current_deal_action(headline)
    )


def _has_asserted_control_acquisition(text: str) -> bool:
    """An explicit control assertion outranks a sub-50-percent holding."""

    for match in re.finditer(
        r"경영권\s*(?:확보|취득)|최대주주(?:로|에)?\s*(?:등극|올라|올랐)",
        text,
    ):
        if transaction_claim_context(text, match.start(), match.end()) != "current":
            continue
        local = text[max(0, match.start() - 20):match.end() + 25]
        if re.search(r"사전\s*작업|포석|목표|노리|위한|예정|가능성|추진|못했|실패", local):
            continue
        return True
    return False


def _is_multi_deal_market_roundup(title: str) -> bool:
    """Identify sector-wide deal roundups that do not describe one event."""

    headline = _compact(title)
    roundup_phrases = (
        "m&a 잇따라",
        "m&a 활기",
        "m&a 싹쓸이",
        "인수합병 잇따라",
        "인수·합병 잇따라",
        "새 주인 찾기",
        "새주인 찾기",
    )
    market_scopes = (
        "금융권",
        "증권·보험",
        "증권·보험사",
        "외식업계",
        "외국계 pef",
        "사모펀드",
    )
    if any(term in headline for term in roundup_phrases) and any(
        term in headline for term in market_scopes
    ):
        return True

    insurance_deals = {
        name
        for name in (
            "kdb생명",
            "카디프생명",
            "롯데손보",
            "롯데손해보험",
            "예별손보",
        )
        if name in headline
    }
    knock_on_frame = any(
        term in headline
        for term in (
            "우리는 어쩌나",
            "매각 빨",
            "매각 속도",
            "매각 영향",
            "다음 타자",
            "시장 재편",
        )
    )
    return len(insurance_deals) >= 2 and knock_on_frame


def _is_cooperation_main_clause_with_background_deal(title: str) -> bool:
    """Do not promote a cooperation article because a later clause says M&A."""

    parts = re.split(r"…|\.{3,}", _compact(title), maxsplit=1)
    if len(parts) != 2:
        return False
    main_clause, background = parts
    cooperation = any(
        term in main_clause
        for term in (
            "개발 협력",
            "공동 개발",
            "공동개발",
            "사업 협력",
            "업무 협약",
            "mou",
        )
    )
    main_transaction = any(
        term in main_clause
        for term in (
            "인수 추진",
            "매각 추진",
            "인수 계약",
            "매각 계약",
            "합병 결정",
            "지분 취득",
        )
    )
    background_deal = any(
        term in background
        for term in ("인수전", "인수설", "매각설", "m&a", "인수 후보")
    )
    return cooperation and not main_transaction and background_deal


def _is_hypothetical_sports_roster_story(title: str) -> bool:
    """Exclude player-roster speculation conditional on a team acquisition."""

    headline = _compact(title)
    hypothetical = any(
        term in headline
        for term in (
            "인수 시나리오",
            "인수하면",
            "인수 완료되면",
            "인수할 경우",
            "인수를 가정",
        )
    )
    sports_roster = any(
        term in headline
        for term in ("선수 영입", "초호화 영입", "영입 명단", "이적시장")
    )
    return hypothetical and sports_roster


def _is_succession_outlook_without_action(title: str) -> bool:
    """Treat succession outlooks as analysis until an ownership action occurs."""

    headline = _compact(title)
    if not any(term in headline for term in ("승계", "후계")):
        return False
    concrete_actions = (
        "지분 증여",
        "주식 증여",
        "지분 상속",
        "주식 상속",
        "최대주주 변경",
        "회장 선임",
        "대표이사 선임",
        "승계 공식화",
        "계열분리 결정",
    )
    if any(term in headline for term in concrete_actions):
        return False
    outlook_terms = (
        "시험대",
        "시나리오",
        "전망",
        "관측",
        "과제",
        "향방",
        "속도낼까",
        "속도 낼까",
        "풀까",
        "본격화할까",
    )
    return any(term in headline for term in outlook_terms)


def _is_ipo_secondary_share_sale(title: str, text: str) -> bool:
    """Separate employee/existing-holder liquidity from company M&A."""

    compact_title = _compact(title)
    compact_text = _compact(text)
    if not any(term in compact_title for term in ("ipo", "기업공개", "상장")):
        return False
    if not any(
        term in compact_title
        for term in ("지분 매각", "주식 매각", "구주 매각", "지분매각")
    ):
        return False
    if any(
        term in compact_title
        for term in (
            "경영권",
            "최대주주 변경",
            "주식양수도",
            "지분 전량",
            "회사 매각",
        )
    ):
        return False
    if any(
        term in compact_text
        for term in (
            "경영권",
            "최대주주 변경",
            "최대주주로",
            "최대주주가",
            "주식양수도",
            "지분 전량",
            "회사 매각",
        )
    ):
        return False
    if re.search(
        r"[가-힣a-z0-9&.]{2,30}(?:에|에게|와|과)\s*"
        r"(?:보유\s*)?(?:지분|주식)(?:을|를)?\s*(?:매각|양도)",
        compact_text,
        flags=re.IGNORECASE,
    ) and not re.search(
        r"(?:임직원|직원|주주|투자자)(?:에게|와|과)?\s*"
        r"(?:보유\s*)?(?:지분|주식|구주)",
        compact_text,
        flags=re.IGNORECASE,
    ):
        # A named bilateral buyer belongs in M&A/minority-equity taxonomy.
        # Generic IPO investors and employee liquidity remain secondary sales.
        return False
    # Even when a search feed omits the snippet, an IPO-framed partial stake
    # sale is a capital-markets liquidity event, not acquisition of a company.
    # Control/whole-company cases were excluded above and remain M&A.
    return True


def _is_standalone_ip_asset_purchase(title: str, text: str = "") -> bool:
    """Exclude a bare IP-right purchase while retaining a business transfer."""

    compact = _compact(title)
    if not any(
        term in compact
        for term in ("상표권", "특허권", "저작권", "도메인권", "도메인")
    ):
        return False
    if not re.search(
        r"(?:상표권|특허권|저작권|도메인권|도메인)"
        r"(?:만|만을|단독으로)?\s*(?:인수|매입|취득|양수)",
        compact,
    ):
        return False
    business_scope = (
        "영업권",
        "가맹사업",
        "사업부",
        "사업부문",
        "영업양수",
        "영업양도",
        "포괄양수도",
        "포괄 양수도",
        "회사",
        "법인",
        "경영권",
        "지분",
        "주식",
        "자산 일체",
        "사업 자산",
        "운영 조직",
        "가맹점 계약",
    )
    combined = _compact(text or title)
    return not any(term in combined for term in business_scope)


def is_non_control_capital_restructuring(
    title: str,
    snippet: str = "",
) -> bool:
    """Recognize a PRS stake monetisation that explicitly preserves control."""

    headline = _compact(title)
    text = _current_prs_evidence(title, snippet)
    if not any(term in text for term in ("prs", "주가수익스왑")):
        return False
    if not (
        any(term in headline for term in ("지분", "주식"))
        and any(term in headline for term in ("매각", "처분"))
    ):
        return False
    if re.search(
        r"(?:유지|보유)(?:하지)?\s*(?:못|않|어렵|불가)"
        r"|(?:유지|보유)\s*(?:여부|가능성).*?(?:불투명|미정)"
        r"|(?:경영권|최대주주\s*지위).{0,16}(?:이전|변경|상실|넘어)"
        r"|(?:최대주주|경영권).{0,16}(?:바뀌|넘어)",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(
            r"(?:최대주주\s*지위|지배력|경영권).{0,16}(?:유지|변동\s*없)"
            r"|(?:지분(?:율)?\s*)?(?:약\s*)?50(?:\.0+)?\s*%"
            r".{0,24}(?:유지|보유)",
            text,
            flags=re.IGNORECASE,
        )
    )


def _current_prs_evidence(title: str, snippet: str) -> str:
    """Keep current PRS facts while dropping clearly historical clauses."""

    clauses = [
        clause.strip()
        for clause in re.split(r"(?<=[.!?])\s+|[。]", str(snippet or ""))
        if clause.strip()
    ]
    current_clauses = [
        clause
        for clause in clauses
        if not re.match(
            r"^(?:앞서|과거|이전|지난해|재작년|종전|당시)\b",
            clause,
        )
    ]
    return _compact(" ".join([title, *current_clauses]))


def _is_use_of_proceeds_analysis(title: str) -> bool:
    """Recognize post-deal cash-allocation analysis, not a new transaction."""

    compact = _compact(title)
    has_sale_proceeds = any(
        term in compact
        for term in (
            "매각대금",
            "매각 대금",
            "매각자금",
            "매각 자금",
            "매각으로 확보한 현금",
            "매각으로 마련한 실탄",
        )
    )
    asks_about_use = bool(
        re.search(
            r"(?:어디에|어디로|어떻게).{0,10}(?:쓸|쓰나|사용|투입|활용)"
            r"|(?:사용처|활용처|투입처|자금\s*향방|현금\s*활용)",
            compact,
        )
    )
    if not (has_sale_proceeds and asks_about_use):
        return False
    # Preserve a genuinely new named transaction when the same headline also
    # explains how proceeds will be used. Generic categories such as ``AI
    # 기업`` or ``해외 기업`` are allocation ideas, not named deal targets.
    return not _has_named_use_of_proceeds_transaction(compact)


def _has_named_use_of_proceeds_transaction(title: str) -> bool:
    transaction = re.compile(
        r"(?:^|[,，:;…⋯!?]|\.{3})\s*"
        r"(?P<target>[가-힣a-z0-9&.㈜]"
        r"[가-힣a-z0-9&.㈜'‘’“”\- ]{1,60}?)\s+"
        r"(?:인수|매각|합병)\s*"
        r"(?:추진|검토|협상|입찰|계약|결정|체결)",
        flags=re.IGNORECASE,
    )
    generic_targets = {
        "ai기업",
        "ai회사",
        "인공지능기업",
        "인공지능회사",
        "해외기업",
        "해외회사",
        "국내기업",
        "국내회사",
        "로봇기업",
        "로봇회사",
        "유망기업",
        "유망회사",
        "테크기업",
        "바이오기업",
        "게임사",
        "스타트업",
        "자회사",
        "계열사",
        "사업부",
        "사업부문",
        "기업",
        "회사",
        "업체",
    }
    generic_category = re.compile(
        r"(?:(?:유망|국내외|국내|해외|글로벌|중소|대형|ai|인공지능|"
        r"로봇|테크|바이오|게임|플랫폼|신사업)+)"
        r"(?:기업|회사|업체|스타트업)"
    )
    for match in transaction.finditer(title):
        target = re.sub(
            r"[^가-힣a-z0-9&.]",
            "",
            match.group("target").lower(),
        )
        target = re.sub(
            r"^(?:매각대금|매각자금|현금|자금|실탄)"
            r"(?:(?:을|를|으로)|(?:활용|투입|사용)해)*",
            "",
            target,
        )
        if (
            not target
            or target in generic_targets
            or generic_category.fullmatch(target)
        ):
            continue
        return True
    return False


def is_current_completion_with_background_opposition(title: str) -> bool:
    """Keep an explicit closing authoritative when opposition is background."""

    compact = _compact(title)
    if is_tentative_transaction_milestone(title):
        return False
    opposition = re.search(
        r"(?:반대|반발|제동|철회\s*(?:요구|촉구)|중단\s*(?:요구|촉구))",
        compact,
    )
    completion = re.search(
        r"(?:거래\s*종결|인수\s*완료|합병\s*완료|매각\s*완료|"
        r"잔금\s*완납|대금\s*완납)",
        compact,
    )
    if not opposition or not completion:
        return False
    if completion.start() < opposition.start():
        return True
    bridge = compact[opposition.end() : completion.start()]
    return any(
        term in bridge
        for term in (
            "에도",
            "에도 불구하고",
            "속에서도",
            "속",
            "불구하고",
            "넘어",
            "딛고",
            "무릅쓰고",
        )
    )


def _has_concrete_current_transaction_fact(title: str) -> bool:
    """Identify a current named milestone that analysis wording cannot erase."""

    compact = _compact(title)
    if "," in compact:
        subject, remainder = compact.split(",", 1)
        generic_subject_terms = (
            "업계",
            "산업",
            "시장",
            "기업들",
            "회사들",
            "가족회사",
            "재계",
            "정부",
        )
        if (
            subject.strip()
            and not any(term in subject for term in generic_subject_terms)
            and any(
                term in remainder
                for term in ("지주사 전환", "지주회사 전환")
            )
        ):
            return True
    explicit_terms = (
        "계약 체결",
        "계약체결",
        "거래 종결",
        "인수 완료",
        "매각 결정",
        "매각 계약",
        "매각 완료",
        "합병 결정",
        "합병 계약",
        "합병 완료",
        "전환 결정",
        "전환 완료",
        "최대주주 변경",
        "주식양수도",
        "우선협상대상자",
        "우협 선정",
        "본입찰",
        "예비입찰",
        "실사 착수",
        "실사 돌입",
        "매각 착수",
        "매각 절차 착수",
        "매각 주관사 선정",
        "티저레터 발송",
        "우선매수권 행사",
        "지분 투자 결정",
        "지분투자 결정",
        "지분 투자 단행",
        "지분투자 단행",
    )
    if any(term in compact for term in explicit_terms):
        return True
    return bool(
        re.search(
            r"(?:지분|주식|의결권).{0,30}"
            r"(?:\d{1,3}(?:\.\d+)?\s*%|"
            r"\d[\d,.]*\s*(?:조|억|만)?\s*(?:원|달러|usd))"
            r".{0,30}(?:취득|인수|매입|매각|투자(?:\s*(?:결정|단행))?)",
            compact,
            flags=re.IGNORECASE,
        )
        or re.search(
            r"\d[\d,.]*\s*(?:조|억|만)?\s*(?:원|달러|usd)"
            r".{0,30}(?:지분|주식|의결권).{0,30}"
            r"(?:취득|인수|매입|매각|투자(?:\s*(?:결정|단행))?)",
            compact,
            flags=re.IGNORECASE,
        )
    )


def _has_explicit_current_deal_action(title: str) -> bool:
    """Return whether analysis-framed text still reports a new deal action."""

    compact = _compact(title)
    compact = re.sub(
        r"(?:인수|매각|합병)\s*계약\s*(?:기간|기한)",
        "계약기간",
        compact,
    )
    return any(
        term in compact
        for term in (
            "계약 체결",
            "계약체결",
            "본계약 체결",
            "주식양수도",
            "거래 종결",
            "인수 완료",
            "매각 완료",
            "합병 완료",
            "인수 결정",
            "매각 결정",
            "합병 결정",
            "인수 추진",
            "매각 추진",
            "매각 착수",
            "매각 절차 착수",
            "매각 주관사 선정",
            "공개매수 개시",
            "공개매수 착수",
            "우선협상대상자 선정",
            "우협 선정",
            "본입찰",
            "예비입찰",
            "실사 착수",
            "우선매수권 행사",
        )
    ) or bool(
        re.search(
            r"(?:인수|매각|합병)\s*(?:을|를)?\s*(?:추진|착수|결정|완료)",
            compact,
        )
    )


def _is_new_owner_post_deal_series(title: str) -> bool:
    """Recognize an operating review published under a new-owner series."""

    if not re.match(
        r"^\s*\[\s*새\s*주인\s*맞은(?:\s+[^\]]+)?\]",
        title,
        flags=re.IGNORECASE,
    ):
        return False
    return not _has_explicit_current_deal_action(title)


def _is_broker_research_without_current_deal(
    title: str,
    context: str = "",
) -> bool:
    """Recognize valuation/recommendation copy about an existing transaction."""

    if is_samsung_sdi_display_stake_sale_title(title):
        return not is_active_samsung_sdi_display_stake_sale(title, context)
    compact = _compact(title)
    broker_attribution = bool(
        re.match(
            r"^(?:\[[^\]]*(?:리포트|종목|증권)[^\]]*\]\s*)?"
            r"(?:[가-힣a-z0-9&.]{1,24}(?:證|증권)|증권사|증권가)"
            r"\s*[\"'‘’“”]",
            compact,
            flags=re.IGNORECASE,
        )
    )
    if not broker_attribution or _has_explicit_current_deal_action(title):
        return False
    return any(
        term in compact
        for term in (
            "투자의견",
            "목표주가",
            "목표가",
            "매수 유지",
            "점유율",
            "경쟁력",
            "실적",
            "영업이익",
            "주가",
            "밸류",
            "수혜",
            "전망",
        )
    )


def _is_funding_support_program(title: str, snippet: str) -> bool:
    if _headline_named_current_raise(title):
        return False
    if is_funding_support_content(title, snippet):
        return True
    compact = _compact(title)
    has_support_action = bool(
        re.search(
            r"투자\s*유치.{0,12}(?:밀착\s*)?지원",
            compact,
        )
    )
    has_program_context = any(
        term in compact
        for term in (
            "프로그램",
            "랩",
            "lab",
            "첫 가동",
            "지원 사업",
            "지원사업",
            "지원 센터",
            "지원센터",
        )
    )
    has_operational_support_context = any(
        term in compact
        for term in (
            "실전 지원",
            "밀착 지원",
            "컨설팅",
            "교육",
            "참여기업 모집",
            "참여 기업 모집",
        )
    )
    has_program_launch_context = any(
        term in compact
        for term in (
            "첫 가동",
            "프로그램 가동",
            "랩 가동",
            "지원사업",
            "지원 사업",
            "참여기업 모집",
            "참여 기업 모집",
        )
    )
    return (
        has_support_action
        and (has_program_context or has_operational_support_context)
    ) or (
        has_program_context
        and has_program_launch_context
        and any(term in compact for term in ("투자유치", "투자 유치"))
    )


def _metadata_geography(metadata: dict[str, Any]) -> str:
    explicit = str(metadata.get("geography") or "").strip().lower()
    if explicit in {
        GEO_DOMESTIC,
        GEO_INBOUND,
        GEO_OUTBOUND,
        GEO_CROSS_BORDER,
        GEO_FOREIGN,
        GEO_UNKNOWN,
    }:
        return explicit
    buyer_country = str(metadata.get("buyer_country") or "").strip().upper()
    target_country = str(metadata.get("target_country") or "").strip().upper()
    if not buyer_country or not target_country:
        return ""
    buyer_is_kr = buyer_country in {"KR", "KOR", "KOREA", "SOUTH KOREA"}
    target_is_kr = target_country in {"KR", "KOR", "KOREA", "SOUTH KOREA"}
    if buyer_is_kr and target_is_kr:
        return GEO_DOMESTIC
    if buyer_is_kr and not target_is_kr:
        return GEO_OUTBOUND
    if not buyer_is_kr and target_is_kr:
        return GEO_INBOUND
    return GEO_FOREIGN


def _compact(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()
