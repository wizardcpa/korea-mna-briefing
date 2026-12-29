from __future__ import annotations

from newsclipper.editorial_updates import bidder_entry, disclosed_family_gift, loi_receipt, quoted_sale_subject, supervision_topic

from newsclipper.event_semantics import (
    announced_tender_relaxation,
    acquisition_payment_completed,
    current_combination_approval,
    spac_merger_vote_passed,
    completed_spac_milestones,
    has_ambiguous_rejected_bid_and_tender,
    has_confirmed_regulatory_approval,
    has_regulatory_subcommittee_passage,
    has_rejected_transaction_application,
    has_invalidated_transaction_ruling,
    is_funding_program_cumulative_result,
    is_operating_contract,
    is_investment_fund_raising,
    is_investment_recommendation_article,
    is_business_dispute_without_current_deal,
    is_unconfirmed_transaction_headline,
    is_owner_stake_tender_offer,
    is_self_tender_offer,
    self_tender_issuer,
    is_transaction_education_event,
)

from newsclipper import regex as re
from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from newsclipper.property_assets import is_property_only_report
from newsclipper.sale_objects import regional_share_trade
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from newsclipper.geography_evidence import all_headline_subjects_verified_foreign
from newsclipper.corporate_funding_review import clear_equity_review, equity_review_matches_article, financing_review_issuer

from newsclipper.tracked_agreements import current_announcement
from newsclipper.company_extractor import (
    attach_companies, executive_background_sale_target, extract_companies, headline_primary_transaction_clause,
    korean_name_stem, snippet_declared_korean_parties,
    headline_primary_transaction_target, is_plausible_transaction_entity,
    headline_personnel_change_subject,
    portfolio_finance_rebuttal_evidence,
    shareholder_engagement_evidence,
    announced_corporate_acquisition_parties,
)
from newsclipper.filing_parties import normalize_filing_parties
from newsclipper.dart_reports import (
    is_supporting_financial_report,
    is_transaction_cancellation_report,
)
from newsclipper.termination_evidence import contract_termination
from newsclipper.deal_background import deal_background_reason
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.transaction_evidence import (
    merger_withdrawal_demand,
    is_deal_failure_rebuttal,
    current_action_after_background,
    current_disposal_parties,
    confirmed_contract_clauses,
    pending_signing_only,
    failure_is_transaction_outcome,
    has_only_background_failure,
    has_only_conditional_failure,
    headline_is_operational_investment,
    is_project_finance_fundraising,
    is_support_selection_with_past_funding,
    is_bidder_withdrawal,
)
from newsclipper.taxonomy import (
    COMBINATION_APPROVAL_STAGE,
    STATUS_REGULATORY_APPROVED,
    CONTROL_BUSINESS_TRANSFER,
    CONTROL_JOINT,
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    EVENT_GOVERNANCE,
    EVENT_IPO,
    EVENT_MARKET_INSIGHT,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_NON_DEAL,
    EVENT_REVIEW,
    EVENT_STARTUP_FUNDING,
    GEO_FOREIGN,
    GEO_INBOUND,
    GEO_OUTBOUND,
    GEO_CROSS_BORDER,
    GEO_KOREA_RELATED,
    ROLE_ANALYSIS,
    ROLE_POLICY,
    ROLE_ROUNDUP,
    ROLE_SERVICE,
    STATUS_RUMOR,
    contract_failure_state,
    current_event_evidence_text,
    current_transaction_clause,
    current_buyout_after_ipo_withdrawal,
    is_retrospective_business_profile,
    is_public_investment_promotion,
    is_personal_liquidity_share_sale,
    is_self_tender_shareholder_disposal,
    transaction_claim_context,
    is_funding_support_content,
    is_incidental_governance_content,
    is_funded_largest_holder_change,
    is_transaction_comment_or_demand,
    is_future_transaction_completion,
    has_current_contract_assertion,
    has_current_contract_headline,
    has_transaction_rumor_expression,
    infer_editorial_taxonomy,
    merger_closing_clause,
    infer_control_effect,
    infer_geography,
    is_foreign_news_desk,
    is_acquisition_investment_participation,
    is_existing_subsidiary_stake_increase,
    is_current_sale_after_prior_acquisition_cancellation,
    is_current_transaction_restart,
    is_concrete_corporate_governance_event,
    is_concrete_equity_transaction,
    is_current_completion_with_background_opposition,
    is_material_governance_analysis,
    governance_feature,
    has_current_ownership_transaction_action,
    is_transaction_enforcement_coverage,
    is_transaction_enforcement_event,
    tender_offer_claim_context,
    is_current_property_acquisition_announcement,
    is_corporate_hierarchy_reorganization,
    is_completed_acquisition_diligence,
    is_material_legal_reform_event,
    is_material_mna_market_insight,
    is_multi_target_deal_outlook,
    is_named_business_transfer_transaction,
    is_bundled_operating_business_sale,
    is_non_deal_transaction_content,
    is_non_control_capital_restructuring,
    is_active_samsung_sdi_display_stake_sale,
    is_active_named_sale_process,
    is_domestic_portfolio_rebalancing_insight,
    is_samsung_sdi_display_stake_sale_title,
    is_specific_ipo_event,
    is_specific_minority_equity_event,
    is_specific_startup_funding_event,
    is_tentative_transaction_milestone,
    is_transaction_action_negated_or_contrasted,
    is_unconfirmed_corporate_governance_action,
    is_regulatory_application_withdrawal,
    is_filing_correction_request,
    has_terminated_spa_after_application_withdrawal,
)


DEFAULT_STAGE = "확인 필요"
DEFAULT_SECTOR = "기타"
FAILED_DEAL_STAGE = "딜 무산/후속"
REGULATORY_STAGE = "공정위/규제"
GOVERNANCE_STAGE = "지배구조/승계"
STRATEGIC_INVESTMENT_STAGE = "전략적 투자"
STARTUP_VC_STAGE = "VC/스타트업 투자"
DEAL_STAGES = {"진행 중 딜/매각설", "확정 딜/공시", FAILED_DEAL_STAGE}
LEGACY_STRATEGIC_INVESTMENT_STAGE = "전략적 투자/소수지분"
LEGACY_STARTUP_VC_STAGE = "스타트업/VC"
FAILED_DEAL_TERMS = [
    "불발",
    "무산",
    "실패",
    "철회",
    "취하",
    "취소",
    "결렬",
    "중단",
    "몰취",
    "원점으로",
]
DEAL_DENIAL_TERMS = [
    "추진 없다",
    "추진없다",
    "계획 없다",
    "계획없다",
    "검토하지 않는다",
    "검토한 바 없다",
    "논의한 바 없다",
    "확정된 것 없다",
    "확정된 바 없다",
    "사실이 아니다",
    "사실 아니다",
    "금시초문",
    "부인",
    "사실무근",
    "아니다",
]
TRANSACTION_TERMS = [
    "인수",
    "합병",
    "매각",
    "지분",
    "영업양수",
    "영업양도",
    "포괄양수도",
    "포괄 양수도",
    "사업부 넘긴다",
    "사업부를 넘긴다",
    "주식양수도",
    "주식양수도계약체결",
    "최대주주변경을수반하는주식양수도계약체결",
    "경영권 양수도",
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
    "Seed",
    "Pre-A",
    "Series A",
    "Series B",
    "Series C",
    "Series D",
    "Series E",
    "시드",
    "프리A",
    "프리 A",
    "시리즈A",
    "시리즈B",
    "시리즈C",
    "시리즈D",
    "시리즈E",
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
    "최대주주",
]
EDITORIAL_TERMS = ["사설", "칼럼", "기고", "오피니언", "이코노미스트"]
KNOWN_FOREIGN_STARTUP_TERMS = {
    "테라퍼마",
    "terra firma",
    "데이터브릭스",
    "databricks",
}
STRONG_TRANSACTION_PHRASES = [
    "M&A",
    "경영권 인수",
    "경영권 매각",
    "회사 매각",
    "인수 추진",
    "인수 검토",
    "공동 인수",
    "공동인수",
    "인수 컨소시엄",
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
    "주식양수도계약체결",
    "최대주주변경을수반하는주식양수도계약체결",
    "영업양수",
    "영업양도",
    "포괄양수도",
    "포괄 양수도",
    "사업부 넘긴다",
    "사업부를 넘긴다",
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
    "최대주주변경을수반하는주식양수도계약체결",
    "최대주주 변경을 수반하는 주식양수도 계약 체결",
    "주식양수도계약체결",
    "경영권 양수도",
    "인수희망자",
    "실사 시작",
    "실사 돌입",
    "실사 착수",
    "부동산 매각",
    "품는",
    "품는다",
    "품었다",
    "품어",
    "품게",
    "품고",
    "새 주인",
    "새주인",
    "매물로",
]
SOFT_TRANSACTION_PHRASES = {
    "m&a",
    "품는",
    "품는다",
    "품었다",
    "품어",
    "품게",
    "품고",
}
SOFT_TRANSACTION_SUPPORT_TERMS = {
    "경영권",
    "회사 매각",
    "매각",
    "인수 완료",
    "인수 계약",
    "인수계약",
    "인수 거래",
    "관계사 인수",
    "지분",
    "주식양수도",
    "영업양수",
    "영업양도",
    "포괄양수도",
    "포괄 양수도",
    "사업부 넘긴다",
    "사업부를 넘긴다",
    "합병",
    "기업결합",
    "공개매수",
    "우선협상",
    "본입찰",
    "예비입찰",
    "실사",
    "인수금융",
    "타법인 주식",
    "새 주인",
    "새주인",
    "거래 종결",
    "잔금",
    "대금 완납",
}
WEAK_CONFIRMATION_TERMS = {"공시", "계약 체결", "승인", "심사"}
STRATEGIC_INVESTMENT_TERMS = [
    "전략적 투자",
    "지분 투자",
    "추가 지분 투자",
    "추가 투자",
    "1대 주주",
    "1대주주",
    "최대주주 지위",
    "최대 주주",
    "주요 주주로",
]
CONTROL_TRANSFER_TERMS = [
    "최대주주변경을수반",
    "최대주주 변경을 수반",
    "주식양수도",
    "경영권 양수도",
    "경영권 이전",
    "보유 지분 전량 매각",
    "지분 전량 매각",
    "지분 전량 인수",
    "fi 지분 전량 인수",
    "재무적 투자자 지분 전량 인수",
    "영업양수도",
]
NO_CONTROL_CHANGE_TERMS = [
    "경영권 변동은 없",
    "경영권 변동 없음",
    "경영권 변동이 없",
    "경영권 변동은 없을 전망",
    "소수지분",
    "소수 지분",
]
VC_INVESTOR_TERMS = [
    "vc",
    "벤처캐피탈",
    "벤처 투자",
    "벤처투자",
    "벤처스",
    "창업투자",
    "액셀러레이터",
    "투자조합",
    "cvc",
    "기업형 벤처캐피탈",
    "벤처펀드",
    "벤처 펀드",
    "기술투자",
    "인베스트먼트",
    "스톤브릿지",
    "한국투자파트너스",
    "kb인베스트먼트",
    "컴퍼니케이",
    "미래에셋벤처투자",
    "소프트뱅크벤처스",
]
STARTUP_MARKET_COMMENTARY_NOISE_TERMS = [
    "핫이슈",
    "시장 판세",
    "판세",
    "기술기업 ipo",
    "보험자금",
    "해외 시장 해설",
    "상용화",
    "연매출",
    "arr",
    "창업자는 사업만",
    "초기창업패키지",
    "최우수 기관",
    "워커홀릭",
    "80년대생",
    "리걸테크 플랫폼 도입",
    "도입 사례",
    "시장 확장",
    "시장 공략",
    "시장 진출",
    "기술 개발",
    "기술개발",
    "사업 확장",
    "제품 고도화",
    "서비스 고도화",
    "골다공증 선별",
    "ai 두뇌",
    "데이터 병목",
    "글로벌 vc",
    "vc 시장",
    "vc 업계",
    "벤처투자 시장",
    "벤처투자 전망",
    "초장기펀드",
    "초장기 펀드",
    "경업금지",
    "펀드 정책",
    "펀드 제도",
]
GOVERNANCE_NOISE_TERMS = [
    "절세가인",
    "가업승계 골든타임",
    "골든타임",
    "승계 금융",
    "재벌가 며느리",
    "며느리들",
    "상속 넘어 m&a",
    "창업가 5인방",
    "오너가 상무",
    "상속받은 빌딩",
    "가족 갈등",
    "개인 자산관리",
    "부동산 상속",
]
KOREAN_CONTEXT_TERMS = [
    "국내",
    "한국",
    "韓",
    "K-",
    "코리아",
    "한국거래소",
    "코스닥",
    "코스피",
    "삼성",
    "현대",
    "SK",
    "LG",
    "롯데",
    "한화",
    "CJ",
    "GS",
    "네이버",
    "카카오",
    "쿠팡",
    "VC",
    "벤처캐피탈",
    "스팩",
]
KOREAN_LOCATION_CONTEXT_TERMS = [
    "국내",
    "한국",
    "韓",
    "K-",
    "코리아",
]
KOREAN_PARTY_MARKET_CONTEXT_TERMS = [
    "한국거래소",
    "코스닥",
    "코스피",
    "금융감독원",
    "금융위원회",
    "공정거래위원회",
    "공정위",
    "산업은행",
    "기업은행",
    "IBK",
    "한국투자",
    "미래에셋",
    "NH투자",
    "KB인베스트먼트",
    "KB증권",
    "신한",
    "우리은행",
    "우리벤처",
    "하나은행",
    "하나벤처",
    "삼성",
    "현대",
    "SK",
    "LG",
    "롯데",
    "한화",
    "CJ",
    "GS",
    "네이버",
    "카카오",
    "쿠팡",
    "두나무",
    "포스코",
]
FOREIGN_FUNDING_CONTEXT_TERMS = [
    "미국",
    "美",
    "중국",
    "中",
    "일본",
    "日",
    "영국",
    "英",
    "독일",
    "獨",
    "프랑스",
    "유럽",
    "캐나다",
    "호주",
    "싱가포르",
    "베트남",
    "실리콘밸리",
    "프리마켓",
    "애프터마켓",
    "뉴욕증시",
    "나스닥",
    "nasdaq",
    "nyse",
    "a16z",
    "andreessen horowitz",
    "베세머",
    "bessemer",
    "세쿼이아",
    "sequoia",
]
OVERSEAS_IPO_NOISE_TERMS = [
    "스페이스X",
    "SpaceX",
    "스타링크",
    "오픈AI",
    "OpenAI",
    "앤트로픽",
    "Anthropic",
    "메타",
    "애플",
    "테슬라",
]
OVERSEAS_STARTUP_VALUATION_NOISE_TERMS = [
    "프로메테우스",
    "Prometheus",
    "베이조스",
    "Bezos",
]
MATURE_COMPANY_CAPITAL_MARKET_TERMS = [
    "스타벅스",
    "starbucks",
    "일본 법인",
    "日 법인",
    "중국 법인",
    "中 법인",
    "해외 법인",
    "자회사",
    "성숙기업",
]
BRIEFING_NOISE_TERMS = [
    "산업 뉴스브리핑",
    "챗GPT 전용 앱",
    "앱 출시",
    "제품 검색",
    "제품 출시",
]
SNIPPET_BACKGROUND_NOISE_TERMS = {
    "유증",
    "유상증자",
    "수의계약",
    "파업",
}
DEAL_EVENT_NOISE_TERMS = [
    "리그테이블",
    "league table",
    "주관사 순위",
    "주관 1위",
    "법률자문",
    "m&a법률자문",
    "kddx",
    "차기 구축함",
    "구축함",
    "수주",
    "사업자 선정",
    "사업자선정",
    "우선협상대상 함정",
    "디벨로퍼",
    "도심 개발",
    "개발사업",
    "개발 사업",
    "도시개발",
    "성수4지구",
    "한남2",
    "정비사업",
    "도시정비",
    "시공권",
    "시공사",
    "건설 수주",
    "공사 수주",
    "표준계약서",
    "적용 방법",
    "m&a 나침반",
    "법률상식",
    "입법 과제",
    "재정준칙",
    "거래 구조 설계",
    "m&a 분쟁",
    "단상",
    "adr 상장",
    "adr상장",
    "해외 상장 자문",
    "상장 법률자문",
    "상장 거래 자문",
    "주가조작",
    "부당이득 산정",
    "과징금 체계",
    "불공정거래 제도",
]
DISTRESS_TERMS = ["파산", "회생", "운영자금 고갈", "운영자금 바닥", "휴업", "영업중단", "유동성 위기", "임금"]
ACTIVE_RESTRUCTURING_SALE_TERMS = [
    "공개 m&a",
    "공개매각",
    "공개 매각",
    "매각 추진",
    "매각 절차",
    "매각 입찰",
    "인수자 모집",
    "원매자 모집",
    "스토킹호스",
    "매각 주관사",
]
SECTOR_ENTITY_HINTS = {
    "에너지/인프라": [
        "sk오션플랜트",
        "솔라스틱",
        "태양광",
    ],
    "제조/산업재": [
        "한국항공우주산업",
        "kai",
        "넥스플렉스",
        "fccl",
        "연성동박적층판",
        "연성 동박 적층판",
        "동박적층판",
        "동박 적층판",
        "케이피티유",
        "kptu",
        "알루텍",
        "씨이케이",
        "그린리소스",
        "다시물결",
        "유림테크",
        "대양금속",
    ],
    "바이오/헬스케어": [
        "바로팜",
        "약국 플랫폼",
        "약국 유통",
        "의약품 유통",
        "메디큐스타",
        "이노보테라퓨틱스",
        "일양약품",
        "오너브",
        "한의약",
        "한약",
        "그래피",
        "레이",
    ],
    "소비재/유통": [
        "공차",
        "밀크티",
        "본촌",
        "bonchon",
        "치킨",
        "외식",
        "하나투어",
        "여행사",
        "여행 플랫폼",
    ],
    "부동산/물류": [
        "이지젯",
        "저가항공",
        "lcc",
        "항공사",
        "에이치라인해운",
        "sw해운",
        "석탄 수송",
        "해운",
    ],
    "테크/AI/SW": [
        "sk실트론",
    ],
    "금융/핀테크": [
        "수협은행",
        "수협銀",
        "상상인증권",
    ],
}
CONCRETE_DEAL_AMOUNT_RE = re.compile(
    r"(?<!\d)\d[\d,]*(?:\.\d+)?\s*(?:조|억|만)\s*(?:원|달러)?",
    flags=re.IGNORECASE,
)
NON_VC_FUNDING_HEADLINE_TERMS = [
    "회사채",
    "사모채",
    "전환사채",
    "교환사채",
    "신주인수권부사채",
    "채권 발행",
    "채권발행",
    "대출",
    "차입",
    "차환",
    "리파이낸싱",
    "브릿지론",
    "프로젝트파이낸싱",
    "프로젝트 파이낸싱",
    "유상증자",
    "주주배정",
    "일반공모",
    "인수금융",
    "인수 자금",
    "인수자금",
    "pf",
    "cb",
    "bw",
    "eb",
]
ENTERTAINMENT_STORY_NOISE_TERMS = [
    "신입사원 강회장",
    "신입사원강회장",
    "드라마",
    "출연",
    "주연",
    "방영",
    "방송",
    "시청률",
    "회차",
    "예고",
    "캐스팅",
    "인물관계도",
    "줄거리",
    "ost",
    "티저",
]
AD_MARKET_COMMENTARY_TERMS = [
    "광고",
    "광고시장",
    "스폰서십",
    "f1",
    "포뮬러1",
    "열광",
    "브랜드 가치",
    "미디어의",
]
STARTUP_EVENT_NOISE_TERMS = [
    "kmf",
    "kmf2026",
    "비바테크",
    "vivatech",
    "서울포워드",
    "행사",
    "개최",
    "박람회",
    "컨퍼런스",
    "전시",
    "부스",
    "참가",
    "홍보",
    "데모데이",
    "경진대회",
    "오픈리그",
    "참여기업 모집",
    "참가기업 모집",
    "입주기업 모집",
    "입주 스타트업 모집",
    "쇼케이스",
    "밋업",
    "네트워킹",
    "지원사업",
    "지원 강화",
    "투자 지원",
    "투자유치 지원",
    "투자 유치 지원",
    "생태계",
    "창업축제",
    "창업 축제",
    "창업 페스티벌",
    "페스티벌",
    "협약",
    "mou",
    "글로벌 홍보",
    "인사",
    "대표 합류",
    "임원 영입",
    "포커스",
    "인터뷰",
    "프로필",
    "스타트업파크 ceo",
]
STARTUP_REAL_FUNDING_TERMS = [
    "투자유치 성공",
    "투자유치 완료",
    "투자를 유치",
    "투자 유치에 성공",
    "투자 유치 완료",
    "시드 투자",
    "시리즈a",
    "시리즈b",
    "시리즈c",
    "시리즈d",
    "시리즈e",
    "series a",
    "series b",
    "series c",
    "series d",
    "series e",
    "프리ipo",
    "프리 ipo",
    "pre-ipo",
]


def _scope_funding_roundup(item: NewsItem) -> NewsItem:
    """Keep the original evidence, but isolate a round from a second firm's guarantee."""
    if item.origin == "dart" or "보증" not in item.title:
        return item
    parts = re.split(r"\s*(?:…|⋯|\.{3,}|[;|])\s*", item.title)
    if len(parts) != 2:
        return item
    lead, tail = parts
    subject = re.match(r"^([가-힣A-Za-z0-9&.-]{2,30})\s*[,，]", lead)
    other = re.match(r"^([가-힣A-Za-z0-9&.-]{2,30})\s*[,，]", tail)
    if (not subject or not other or subject[1] == other[1]
            or not re.search(r"\d[\d,.]*\s*억.{0,20}투자\s*유치", lead)
            or not re.search(r"보증\s*(?:지원|선정|확보|제공|계약)", tail)
            or re.search(r"투자|출자|인수|매각", tail)):
        return item
    # Search snippets may lead with the other recipient. Never discard a
    # competing financing claim merely because it shares a roundup sentence.
    clauses = re.split(r"(?<=[다요])\.\s*|[,，]\s+|▲|…|\.{3,}", item.raw_snippet)
    if any(other[1] in s and re.search(r"투자\s*유치|투자를\s*유치|출자", s) for s in clauses):
        return item
    evidence = " ".join(s.strip() for s in clauses if other[1] not in s)
    return replace(item, title=lead, raw_snippet=evidence, metadata={
        **item.metadata, "roundup_source_title": item.title, "roundup_source_snippet": item.raw_snippet,
    })


def classify_item(item: NewsItem, queries_config: dict) -> ClassifiedItem:
    normalize_filing_parties(item)
    item = _scope_funding_roundup(item)
    if "corporate_equity_review" in item.metadata and not equity_review_matches_article(item):
        clear_equity_review(item)
    attach_companies(item)
    text = f"{item.title} {item.raw_snippet}"
    current_event_evidence_text(item)
    event_snippet = str(item.metadata.get("event_evidence_snippet") or "")
    if (
        item.origin != "dart"
        and _is_comprehensive_ip_business_acquisition(
            item.title,
            item.raw_snippet,
        )
    ):
        # The headline's explicit IP noun can cause snippet entity extraction
        # to fail closed even when the snippet clearly says the legal entity,
        # franchise operation and workforce are transferred together.
        event_snippet = item.raw_snippet
    if (
        item.origin != "dart"
        and is_active_samsung_sdi_display_stake_sale(
            item.title,
            item.raw_snippet,
        )
    ):
        # The syndicated broker headlines share a transaction-specific title
        # identity, so a matching live-process sentence is safe even when the
        # generic title/snippet overlap filter drops it for mentioning a JV.
        event_snippet = item.raw_snippet
    if (
        item.origin != "dart"
        and _has_non_vc_funding_signal(item.raw_snippet)
        and not _has_current_transaction_outcome_headline(item.title)
    ):
        # Debt, loans, PF and rights offerings are disqualifying evidence, not
        # transaction milestones. Preserve those narrow negative signals even
        # when the snippet lacks a title-company overlap.
        event_snippet = " ".join(
            value for value in (event_snippet, item.raw_snippet) if value
        )
    exclude_tags = _matched_keywords(text, queries_config.get("exclude_keywords", []))
    stage, stage_tags = _classify_stage(
        current_buyout_after_ipo_withdrawal(item.title) or headline_primary_transaction_clause(item.title),
        event_snippet,
        queries_config.get("stage_keywords", {}),
        item.origin,
        bool(exclude_tags),
    )
    if merger_closing_clause(item):
        stage, stage_tags = "확정 딜/공시", ["합병 종결"]
    elif item.origin == "dart" and is_filing_correction_request(item.title):
        stage, stage_tags = DEFAULT_STAGE, ["정정신고서 제출 요구"]
    elif has_terminated_spa_after_application_withdrawal(item):
        stage, stage_tags = FAILED_DEAL_STAGE, ["계약 해지"]
    elif is_regulatory_application_withdrawal(item.title, item.raw_snippet):
        stage, stage_tags = "진행 중 딜/매각설", ["승인신청 철회"]
    if stage in {DEFAULT_STAGE, "확정 딜/공시", "진행 중 딜/매각설"} and is_future_transaction_completion(item) and not is_bidder_withdrawal(item.title):
        if is_current_transaction_restart(item.title, future_completion=True):
            stage, stage_tags = "진행 중 딜/매각설", ["거래 재추진"]
        elif has_current_contract_assertion(item):
            stage, stage_tags = "확정 딜/공시", ["계약 체결"]
        else:
            stage, stage_tags = "진행 중 딜/매각설", ["거래 종결 예정"]
    if item.origin != "dart" and is_active_named_sale_process(item):
        stage = "진행 중 딜/매각설"
        stage_tags = ["매각 진행"]
    if (
        item.origin != "dart"
        and _is_succession_fund_control_acquisition(item.title, text)
    ):
        # Quoted Korean targets are not always recovered by the company-name
        # extractor. This tightly scoped rule restores the explicit 70%/control
        # purchase without reopening generic snippet milestone contamination.
        stage = "확정 딜/공시"
        stage_tags = ["경영권 인수"]
    sector_evidence = _sector_evidence_text(
        item,
        fallback=text,
        sector_keywords=queries_config.get("sector_keywords", {}),
    )
    sector, sector_tags = _classify_sector(
        sector_evidence,
        queries_config.get("sector_keywords", {}),
    )
    sector_hint = _sector_entity_hint(sector_evidence)
    if sector_hint:
        sector = sector_hint
        sector_tags = [sector_hint]
    risk_tags = _matched_keywords(text, queries_config.get("risk_keywords", []))
    subcommittee_passed = (
        item.origin != "dart"
        and has_regulatory_subcommittee_passage(
            current_event_evidence_text(item), title=item.title, published_at=item.published_at,
        )
        and not has_confirmed_regulatory_approval(item.title)
        and not failure_is_transaction_outcome(item.title)
    )
    if subcommittee_passed:
        stage, stage_tags = REGULATORY_STAGE, ["안건소위 통과"]
    if item.origin != "dart" and item.metadata.get("voting_cap_subscription_evidence"):
        # An amendment to an existing subscription can be described entirely
        # as a change in voting rights, without a new acquisition verb.
        stage, stage_tags = STRATEGIC_INVESTMENT_STAGE, ["의결권 한도 변경"]
    if item.metadata.get("corporate_equity_review"):
        stage, stage_tags = STRATEGIC_INVESTMENT_STAGE, ["투자유치 검토"]
    if item.origin != "dart" and (inquiry := acquisition_inquiry_evidence(item.title, item.raw_snippet)):
        if inquiry["role"] == "disclosure":
            stage, stage_tags = "진행 중 딜/매각설", ["인수 가능성 타진"]
        else:
            stage, stage_tags = "시장 해설", [inquiry["subject"] + " 분석"] if inquiry["role"] == "analysis" else []
    if item.origin != "dart" and (disposal := current_disposal_parties(item.title)):
        stage, stage_tags = STRATEGIC_INVESTMENT_STAGE, ["지분 매각"]
        item.metadata["transaction_party_roles"] = {"seller": [disposal[0]], "target": [disposal[1]]}
    if item.origin != "dart" and (target := quoted_sale_subject(item.title, item.raw_snippet)):
        item.metadata["transaction_party_roles"] = {"target": [target]}
        stage, stage_tags = "진행 중 딜/매각설", ["매각 검토"]
    if exchange := item.metadata.get("_exchange_update"):
        label = "주식교환 계약 날인" if exchange["fact"] == "status:exchange-signed" else "주식교환 일정 변경"
        stage, stage_tags = "진행 중 딜/매각설", [label]
    if item.origin != "dart" and (feature := governance_feature(item.title)):
        stage = GOVERNANCE_STAGE
        stage_tags = ["주주행동주의 사례" if feature == "activism_case" else "최대주주 변경 후속"]
    taxonomy = infer_editorial_taxonomy(item, stage)
    if item.origin != "dart" and contract_termination(item.title, item.raw_snippet):
        stage, stage_tags = FAILED_DEAL_STAGE, ["계약 해지"]
        taxonomy = replace(taxonomy, event_type=EVENT_MNA, deal_status="failed", story_role="transaction")
    if item.origin != "dart" and (followup := _discontinued_deal_followup(item.title)):
        stage, stage_tags = FAILED_DEAL_STAGE, [followup]
        taxonomy = replace(taxonomy, event_type=EVENT_MNA, deal_status="failed", story_role="transaction")
    if taxonomy.event_type == EVENT_NON_DEAL and is_retrospective_business_profile(item.title):
        stage, stage_tags = DEFAULT_STAGE, []
    if taxonomy.event_type == EVENT_MARKET_INSIGHT and is_multi_target_deal_outlook(item.title):
        stage, stage_tags = "시장 해설", []
    if taxonomy.event_type == EVENT_MARKET_INSIGHT and portfolio_finance_rebuttal_evidence(item.title, item.raw_snippet):
        # A current explanation of an old buyout's financing is commentary.
        # Its past tender completion must not survive as today's deal stage.
        stage, stage_tags = "시장 해설", ["과거 인수금융 해명"]
    if item.origin != "dart" and (entry := bidder_entry(item.title)) and entry["old"]:
        # The failed acquisition names a different target in the modifier.
        stage, stage_tags = "진행 중 딜/매각설", ["인수전 참여"]
        taxonomy = replace(taxonomy, event_type=EVENT_MNA, deal_status="process", story_role="transaction")
        item.metadata["transaction_party_roles"] = {"buyer": [entry["bidder"]], "target": [entry["target"]]}
        item.metadata["transaction_parties"] = [entry["bidder"], entry["target"]]
    if current_announcement(item):
        taxonomy = replace(taxonomy, event_type=EVENT_MNA, deal_status="signed", story_role="transaction")
    if subcommittee_passed:
        # A completed intermediate review remains a live acquisition even
        # when its headline asks whether the buyer will eventually close.
        taxonomy = replace(
            taxonomy, event_type=EVENT_MNA, deal_status="regulatory_review",
            story_role="transaction",
        )
    if taxonomy.event_type == EVENT_GOVERNANCE and (
        taxonomy.story_role == ROLE_ANALYSIS
        or is_transaction_enforcement_coverage(item.title, item.raw_snippet)
    ):
        stage = GOVERNANCE_STAGE
        stage_tags = ["규제 집행" if is_transaction_enforcement_event(item.title, item.raw_snippet) else "지배구조 분석"]
        taxonomy = infer_editorial_taxonomy(item, stage)
    if taxonomy.event_type == EVENT_GOVERNANCE and shareholder_engagement_evidence(
        item.title, item.raw_snippet,
    ).get("source") == "explicit_public_transaction_opposition":
        stage, stage_tags = GOVERNANCE_STAGE, ["주주 공개 반대"]
    if is_non_control_capital_restructuring(item.title, item.raw_snippet) and not is_personal_liquidity_share_sale(item.title, item.raw_snippet):
        # This is a governance/capital-restructuring update, not a control
        # sale. The transaction-local snippet can be narrower than the raw
        # evidence, so keep the explicit PRS/retained-control pair here too.
        stage = GOVERNANCE_STAGE
        stage_tags = ["자본재조정"]
        taxonomy = infer_editorial_taxonomy(item, stage)
    if (
        taxonomy.event_type == EVENT_STARTUP_FUNDING
        and stage == GOVERNANCE_STAGE
    ):
        # A funding article can mention an owner's background, but the current
        # event remains the financing round. This also repairs truncated feed
        # titles when the transaction phrase survives only in the raw snippet.
        stage = STARTUP_VC_STAGE
        stage_tags = ["투자 유치"]
        taxonomy = infer_editorial_taxonomy(item, stage)
    if item.origin != "dart" and merger_withdrawal_demand(item.title, item.raw_snippet):
        stage, stage_tags = "진행 중 딜/매각설", ["거래 반대 요구"]
        taxonomy = replace(taxonomy, event_type=EVENT_MNA, deal_status="process", story_role="status_update")
    elif taxonomy.deal_status == STATUS_REGULATORY_APPROVED:
        stage, stage_tags = COMBINATION_APPROVAL_STAGE, [COMBINATION_APPROVAL_STAGE]
    elif item.origin != "dart" and taxonomy.event_type == EVENT_MNA and announced_tender_relaxation(item.title):
        stage, stage_tags = "확정 딜/공시", ["공개매수 조건 완화"]
        taxonomy = replace(taxonomy, deal_status="announced")
    score = _score_item(item, stage, risk_tags)
    confidence = _confidence(item, stage, risk_tags)
    if taxonomy.event_type == EVENT_NON_DEAL:
        score = 0
        confidence = "낮음"
    elif taxonomy.event_type == EVENT_MARKET_INSIGHT:
        score = min(40, max(20, score))
        if confidence == "높음":
            confidence = "보통"
    elif taxonomy.deal_status == STATUS_RUMOR:
        # A concrete named rumor remains useful market intelligence, but it
        # must rank below reported process milestones and never look confirmed.
        if not any(
            tag in risk_tags
            for tag in ("검토", "가능성", "루머", "관측", "거론")
        ):
            score = max(0, score - 12)
        confidence = "낮음"
    elif (
        taxonomy.event_type == EVENT_MINORITY_EQUITY
        and taxonomy.control_effect == CONTROL_NON_CONTROL
    ):
        score = min(100, score + 4)
    needs_review = (
        confidence != "높음"
        or bool(risk_tags)
        or taxonomy.event_type in {EVENT_REVIEW, EVENT_NON_DEAL}
    )
    summary = make_summary(
        item,
        stage,
        event_type=taxonomy.event_type,
        control_effect=taxonomy.control_effect,
    )
    taxonomy_tags = []
    if taxonomy.investor_type == "corporate" and taxonomy.event_type == EVENT_MINORITY_EQUITY:
        taxonomy_tags.append("SI")
    tags = sorted(
        set(
            stage_tags
            + sector_tags
            + risk_tags
            + exclude_tags
            + taxonomy_tags
            + [item.origin]
        )
    )
    return ClassifiedItem(
        item=item,
        stage=stage,
        sector=sector,
        confidence=confidence,
        score=score,
        summary=summary,
        tags=tags,
        needs_review=needs_review,
        event_type=taxonomy.event_type,
        deal_status=taxonomy.deal_status,
        control_effect=taxonomy.control_effect,
        investor_type=taxonomy.investor_type,
        geography=taxonomy.geography,
        story_role=taxonomy.story_role,
    )


def _is_sports_governing_body_story(title: str) -> bool:
    """FIFA or Olympic rights and governance are not corporate M&A (11/25 FIFA World Cup stake)."""
    return bool(re.search(r"FIFA|피파|IOC|UEFA|국제축구연맹|국제올림픽위원회|월드컵|올림픽", title))


def _is_celebrity_question_headline(title: str, snippet: str) -> bool:
    """"정우성·이정재, 정말 갈라섰나? 지분 매각에도…" is entertainment coverage."""
    return bool(re.search(r"(?:정말|진짜|과연)[^?？…]{0,20}[?？]", title)
                and re.search(r"배우|가수|연예인|아이돌|소속사|이혼|열애|결별|동업", f"{title} {snippet}"))


def _is_celebrity_event_headline(title: str, snippet: str) -> bool:
    """"…이정재, 잡음 속 청룡영화상 등장 [셀럽…" is entertainment coverage of a holder."""
    return bool(re.search(r"영화상|영화제|시상식|레드\s*카펫|화보|\[셀럽|셀럽\s*(?:톡|이슈|픽)", title)
                and re.search(r"배우|가수|연예인|아이돌|소속사|청룡|영화", f"{title} {snippet}"))


def _is_record_date_notice(title: str) -> bool:
    """A record date for an already announced merger or split is procedure, not a new deal."""
    return bool(re.search(r"(?:주주\s*)?기준일|주주명부\s*폐쇄|명의개서\s*정지", title)
                and re.search(r"합병|분할|주식\s*교환", title)
                and not re.search(r"계약|체결|결정|승인|완료|무산|철회|인수|매각|표\s*대결|위임장|분쟁", title))


def _is_entry_strategy_shift_headline(title: str) -> bool:
    if not re.search(r"(?:→|에서)\s*['‘\"“]?(?:지분\s*투자|인수|m&a|합작)['’\"”]?\s*(?:로|으로)\s*(?:선회|전환|방향\s*전환|가닥)", title, re.I):
        return False
    # A named counterparty ("X 지분 인수로 선회") makes it a transaction story.
    return not re.search(r"[가-힣A-Za-z0-9&]{2,}\s*(?:의\s*)?(?:지분|경영권)\s*(?:\d+\s*%\s*)?(?:인수|취득|투자)", title.split("…")[-1].split("→")[0])


def _has_current_sale_step(subject: str, title: str, snippet: str) -> bool:
    # Other portfolio exits in an executive profile cannot establish this sale.
    current = re.split(r"…|⋯|\.{2,}", title, maxsplit=1)[-1]
    for clause in [current, *re.split(r"[.!?…⋯|\n]", snippet)]:
        if clause != current and subject not in clause:
            continue
        if re.search(r"지난해|과거|당시|경우|가정|관측|전망|예상|가능성|미선정|검토하지|계획이?\s*없", clause):
            continue
        if re.search(r"매각설\s*(?:부인|해명)|사실무근|매각\s*(?:주관사|자문사|공고|착수|추진|철회|중단|계약|완료)|"
                     r"(?:예비|본)입찰|우선\s*협상|(?:원매자|인수\s*후보)\s*(?:와|에)?\s*(?:접촉|협상)", clause):
            return True
    return False


def _is_post_acquisition_promotion(title: str, snippet: str) -> bool:
    if not re.search(r"(?:협력|시너지|제휴)\s*(?:강화|확대|창출|본격화)|공동\s*마케팅", title):
        return False
    past = re.compile(r"(?:인수|합병)\s*(?:이?후|\d+\s*(?:주년|년|개월)|한\s*지)|(?:지난해|작년|과거).{0,50}?(?:인수|합병)")
    if not past.search(title) and not past.search(snippet):
        return False
    if re.search(r"인수|매각|합병|지분|증자|경영권|분할|손상차손|영업권|구조조정|통합\s*(?:비용|완료)|"
                 r"매출|영업이익|순이익|손실|흑자|적자", past.sub("", title)):
        return False
    return not re.search(r"(?:추가|잔여)\s*지분.{0,15}(?:취득|인수|매입)|(?:이번|신규|추가)\s*(?:유상증자|합병|인수)|"
                         r"지분.{0,12}추가\s*(?:취득|인수|매입)|합병\s*(?:결의|승인)|영업권\s*손상", snippet)


def _discontinued_deal_followup(title: str) -> str:
    """A refund dispute or pivot after dropping a bid is no live signing."""
    if re.search(r"재계약|다시\s*인수|새\s*계약|재추진|재개|재협상|무산설|사실무근", title):
        return ""
    if re.search(r"(?:인수|매각)\s*계약(?:을)?\s*깨고.{0,28}(?:돌려달|반환\s*(?:요구|청구))", title):
        return "계약 해제 후 반환 요구"
    if re.search(r"""M&A['’"]?\s*를?\s*접고.{0,25}내실\s*(?:다지|다진)""", title, re.I):
        return "인수 추진 중단 후속"
    return ""


def is_relevant(
    item: NewsItem,
    classified: ClassifiedItem,
    *,
    exclusion_reasons: dict[int, str] | None = None,
) -> bool:
    if item.metadata.get("_prior_public_completion"):
        if exclusion_reasons is not None:
            exclusion_reasons[id(classified)] = "previously_reported_milestone"
        return False
    if item.origin != "dart" and classified.deal_status == "failed" and contract_termination(item.title, item.raw_snippet):
        return True
    if item.metadata.get("_exchange_update") or current_announcement(item):
        return True
    text = f"{item.title} {item.raw_snippet}"
    title = item.title
    if reason := deal_background_reason(item):
        if exclusion_reasons is not None:
            exclusion_reasons[id(classified)] = reason
        return False
    if item.metadata.get("_loi_question_superseded"):
        return False
    if item.origin == "dart" and (item.metadata.get("dart_in_kind_distribution")
                                  or item.metadata.get("dart_affiliate_capital_injection")):
        # A liquidation payout received in shares (12/02 유진증권) or new
        # shares of a subsidiary the issuer already controls (12/01 썬테크·
        # 서진시스템) is not a transaction and must not join deal coverage.
        return False
    if item.origin != "dart" and supervision_topic(title, item.raw_snippet):
        return not ("컨퍼런스" in title and "수상" in title)
    if item.origin != "dart":
        reason = ""
        if (re.search(r"우선\s*협상|우협|선정|낙점", title)
                and re.search(r"\bOCIO\b|위탁\s*(?:투자|운용)|외부\s*위탁\s*운용", title, re.I)
                and not re.search(r"경영권|지분|인수|매각|합병|영업\s*양[수도]", title)):
            reason = "investment_management_mandate"
        elif item.metadata.get("_divestiture_financial_recap"):
            reason = "divestiture_financial_recap"
        elif re.search(r"(?:매각|인수|합병)\s*(?:무산|불발|실패|철회)에도\s*(?:불구하고\s*)?"
                       r"(?:[가-힣]+\s+)?(?:승진|연임|선임|발탁)", title):
            reason = "personnel_change_after_failed_deal"
        elif (re.search(r"거래소(?:만|에|의)?\s*(?:대주주\s*)?지분\s*강제\s*매각", title)
              and re.search(r"논란|비판|반발|형평성|민간\s*소유", title)
              and re.search(r"지분.{0,10}(?:제한|규제|상한)|공청회", item.raw_snippet)
              and not re.search(r"매각\s*(?:명령|계약|결정|완료)|의결|입법예고|법안\s*발의", title)):
            reason = "ownership_policy_commentary"
        elif is_operating_contract(title, item.raw_snippet):
            reason = "operating_contract"
        elif is_property_only_report(title, item.raw_snippet):
            reason = "property_asset"
        elif (re.search(r"클러스터|창업단지|창업캠퍼스|\d+\s*기\b", title)
              and is_funding_program_cumulative_result(title, item.raw_snippet)):
            reason = "funding_program_total"
        if reason:
            if exclusion_reasons is not None:
                exclusion_reasons[id(classified)] = reason
            return False
        target = executive_background_sale_target(title)
        if target and re.search(r"매각설|매각\s*(?:관측|가능성)", title):
            if _has_current_sale_step(target, title, item.raw_snippet):
                return True
            if exclusion_reasons is not None:
                exclusion_reasons[id(classified)] = "executive_background_without_current_sale"
            return False
        if _is_post_acquisition_promotion(title, item.raw_snippet):
            if exclusion_reasons is not None:
                exclusion_reasons[id(classified)] = "post_acquisition_promotion"
            return False
    if item.origin != "dart" and re.match(r"^\s*\[[^\]]*(?:캘린더|주간\s*일정|이번\s*주)[^\]]*\]", title):
        # "[M&A 캘린더] [11월 30일~12월 4일] 이음PE, … 디앤티 인수 마무리" lists
        # the week's scheduled steps; it is not a report that they happened.
        return False
    buyback = re.search(r"(?:자사주|자기\s*주식)\s*(?:[\d,.]+\s*(?:조|억)\s*원?\s*(?:규모)?\s*)?(?:을|를)?\s*"
                        r"(?:매입|소각|취득|매수)(?:[·ㆍ,\s]*(?:매입|소각|취득))*", title)
    if item.origin != "dart" and buyback and not re.search(
            r"공개\s*매수|경영권|최대\s*주주|지분\s*(?:확대|인수|취득|매입)|인수|합병|매각(?!\s*대금)",
            title[:buyback.start()] + " " + title[buyback.end():]):
        # 12/02 "포스코홀딩스, 자사주 2500억원 매입·소각 결정": a buyback is
        # capital return, not M&A.
        return False
    if (item.origin != "dart" and re.search(r"(?:배당|주주\s*환원)\s*(?:을|를)?\s*(?:확대|강화|기대|정책|결정|늘|실시|상향|수익률)", title)
            and not re.search(r"지분|승계|상속|증여|지배\s*구조|경영권|계열\s*분리|인수|매각|합병|공개\s*매수|입찰|우선\s*협상|"
                              r"상법|자본시장법|법\s*개정|개정|시행|구조조정|주장|반박|해명", title)):
        # 12/03 "[종목뷰]SK, 자회사 배당 확대에 주주환원 강화 기대": payout
        # policy is neither M&A nor an ownership change.
        return False
    epithet = re.match(r"^\s*(?:\[[^\]]*\]\s*)*[‘'\"“][^’'\"”]*(?:인수|매각|합병)[^’'\"”]*[’'\"”]\s*[^\s,，]{2,30}\s*[,，]\s*(?P<rest>.+)$", title)
    if (item.origin != "dart" and epithet
            and re.search(r"펀드|결성|비결|인터뷰|성공\s*스토리|운용\s*자산|AUM", epithet["rest"], re.I)
            and not re.search(r"인수|매각|합병|지분|경영권|투자\s*유치|우선협상|매물|컨소|합류|참여|입찰|협상", epithet["rest"])):
        # 11/24 "[PE 라이징스타] ‘리멤버 흥행·화해 인수’ 아크앤파트너스, 5000억
        # 펀드 ‘탄력’": the quoted deal describes the firm; the story is its fund.
        return False
    if item.origin != "dart" and _is_entry_strategy_shift_headline(title):
        # 12/02 "삼성카드, 12년 만에 해외 진출 재추진…'법인 설립→지분 투자'로
        # 선회": a plan to invest somewhere, with no counterparty, is not a deal.
        return False
    if item.origin != "dart" and (disclosed_family_gift(title, item.raw_snippet) or loi_receipt(title)[1] == "confirmed"):
        return True
    if (item.origin != "dart" and classified.event_type == EVENT_MNA
            and acquisition_inquiry_evidence(title, item.raw_snippet).get("role") == "disclosure"):
        return True
    if classified.event_type == EVENT_MINORITY_EQUITY and current_disposal_parties(title):
        return True
    # An agency's aggregate performance metric is not a funding round for
    # that agency. Named beneficiaries remain eligible on their own evidence.
    if (re.search(r"지원기업\s*\d[\d,]*\s*억\s*원\s*투자\s*유치\s*성과", title)
            and re.search(r"누적\s*경제\s*효과", title)):
        return False
    if item.origin != "dart" and (
        _is_sports_governing_body_story(title)
        or _is_celebrity_question_headline(title, item.raw_snippet)
        or _is_celebrity_event_headline(title, item.raw_snippet)
        or _is_record_date_notice(title)
    ):
        return False
    if item.origin != "dart" and "합병설" in title and financing_review_issuer(item):
        # The old merger disclosure cannot qualify as a new transaction.
        return bool(item.metadata.get("corporate_equity_review"))
    if item.origin != "dart" and (
        is_retrospective_business_profile(title)
        or is_public_investment_promotion(title, item.raw_snippet)
        or is_incidental_governance_content(title, item.raw_snippet)
    ):
        return False
    if classified.event_type == EVENT_GOVERNANCE and (is_personal_liquidity_share_sale(title, item.raw_snippet) or is_self_tender_shareholder_disposal(title, item.raw_snippet)):
        return True
    if item.origin != "dart" and (
        headline_is_operational_investment(title, item.raw_snippet)
        or is_project_finance_fundraising(title, item.raw_snippet)
        or is_support_selection_with_past_funding(title, item.raw_snippet)
    ):
        return False
    if is_funding_support_content(title, item.raw_snippet):
        return False
    if classified.item.origin == "system_error":
        return False
    if classified.event_type == EVENT_GOVERNANCE and shareholder_engagement_evidence(
        title, item.raw_snippet,
    ).get("source") == "explicit_public_transaction_opposition":
        # This is a named fund's current objection to its investee's deal.
        # The source-bound governance event must reach country enrichment
        # before geography can be judged from the investee.
        return True
    if item.origin != "dart" and (
        tender_offer_claim_context(title, item.raw_snippet)
        or is_corporate_hierarchy_reorganization(title)
        or is_completed_acquisition_diligence(title)
    ):
        # A disputed offer's target response and a current hierarchy change
        # remain useful, even without a conventional acquisition milestone.
        return True
    if is_transaction_education_event(title):
        return False
    if (item.origin != "dart" and classified.event_type == EVENT_MNA and named_deal_milestone_stage(title, item.raw_snippet)
            and not re.search(r"특징주|주가|급등|급락|상한가|하한가|랠리", title.split("…")[0])):
        # A named deal milestone in the headline's lead outranks text-wide
        # noise terms in a price-reaction tail or a snippet (12/01 클라리언트).
        return True
    if (
        classified.event_type == EVENT_MNA
        and has_regulatory_subcommittee_passage(
            current_event_evidence_text(item), title=item.title, published_at=item.published_at,
        )
    ):
        # The future post-acquisition board appointment in a snippet is not
        # the current event; do not let personnel-noise rules erase the review.
        return True
    if classified.event_type == EVENT_GOVERNANCE and is_transaction_enforcement_coverage(title, item.raw_snippet):
        return is_transaction_enforcement_event(title, item.raw_snippet)
    if classified.event_type == EVENT_GOVERNANCE and (
        is_owner_stake_tender_offer(title, item.raw_snippet)
        or self_tender_issuer(title, item.raw_snippet)
    ):
        # A named issuer buying/cancelling its own shares is a concrete
        # capital action. After classification moves it out of M&A, generic
        # governance keywords must not discard the same verified event.
        return True
    if (
        classified.event_type == EVENT_GOVERNANCE
        and classified.story_role == ROLE_ANALYSIS
    ):
        return is_material_governance_analysis(
            item.title,
            item.raw_snippet,
            source=item.source,
            url=item.url,
        )
    if _is_non_enterprise_asset_resale_headline(title):
        return False
    if _is_non_transactional_phumneunda_headline(title, text):
        return False
    if classified.event_type == EVENT_MARKET_INSIGHT:
        return (
            classified.story_role == ROLE_ANALYSIS
            and is_material_mna_market_insight(title, item.raw_snippet)
            and (
                _has_korean_transaction_context(item, text)
                or is_domestic_portfolio_rebalancing_insight(title, item.raw_snippet)
                or bool(
                    re.search(
                        r"(?:국내|한국|코리아).{0,16}"
                        r"(?:m&a|인수합병|인수·합병)",
                        title,
                        flags=re.IGNORECASE,
                    )
                )
            )
        )
    if classified.event_type == EVENT_NON_DEAL or classified.story_role in {
        ROLE_ANALYSIS,
        ROLE_ROUNDUP,
        ROLE_POLICY,
        ROLE_SERVICE,
    }:
        return False
    if classified.item.origin == "dart":
        dense_title = re.sub(r"\s+", "", title.lower())
        if (
            classified.event_type == EVENT_REVIEW
            and "회사분할결정" in dense_title
            and "분할합병" not in dense_title
        ):
            return False
        return (
            classified.event_type != EVENT_NON_DEAL
            and not is_supporting_financial_report(f"{item.title} {item.raw_snippet}")
        )
    if _is_non_ma_facility_or_operator_selection(title, text):
        return False
    if _is_non_equity_debt_transaction(title):
        return False
    if is_bidder_withdrawal(title) and classified.event_type == EVENT_MNA:
        return True
    if classified.event_type == EVENT_MNA and (
        _is_explicit_sale_launch_headline(title)
        or _is_named_acquisition_preparation_headline(title)
        or is_named_business_transfer_transaction(title)
        or is_active_named_sale_process(item)
        or _has_named_preferred_negotiation_progress(title)
    ):
        # These are narrow, title-led transaction milestones. Search snippets
        # can contain market commentary or historical context, but must not
        # overrule what the current headline explicitly reports.
        return True
    if _is_secondary_share_sale_analysis_noise(title):
        return False
    if _is_personal_holder_stake_sale_analysis_noise(title):
        return False
    if _is_profile_or_post_transaction_analysis_noise(title, item.raw_snippet):
        return False
    if _is_editorial_series_without_current_transaction(title):
        return False
    if _is_repackaged_historical_transaction(item, classified):
        return False
    if _is_current_transaction_litigation_outcome(title):
        return True
    if _is_transition_committee_noise(text):
        return False
    if _is_ma_service_partnership_noise(title, text):
        return False
    if _is_historical_transaction_litigation_or_retrospective_noise(title, text):
        return False
    if _is_general_governance_feature_noise(title, text):
        return False
    if _is_governance_policy_impact_noise(title):
        return False
    if _is_post_transaction_accounting_commentary_noise(title):
        return False
    if _is_post_funding_dispute_noise(title):
        return False
    if _is_market_reaction_without_new_transaction(title):
        return False
    if _is_targetless_spac_listing_noise(title, text):
        return False
    if _is_non_ma_capital_market_or_advice(title):
        return False
    if _is_distress_without_active_sale(title):
        return False
    if _is_generic_ma_strategy_noise(title):
        return False
    if _is_low_signal_transaction_analysis(title):
        return False
    if _is_generic_post_deal_analysis_noise(title):
        return False
    if _is_acquisition_financing_commentary_noise(title):
        return False
    if _is_historical_case_study_noise(title):
        return False
    if _is_generation_business_profile_noise(title):
        return False
    if _is_speculative_governance_commentary(title):
        return False
    if _is_generic_regulatory_policy_noise(title):
        return False
    if _is_non_transaction_investment_policy_commentary(title, text):
        return False
    if _is_public_investment_plan_noise(title, text):
        return False
    if _is_overseas_startup_valuation_noise(text):
        return False
    if _is_entertainment_story_noise(text):
        return False
    if _is_ad_market_commentary_noise(text):
        return False
    if _is_primary_naver_dunamu_regulatory_article(title, text):
        return True
    if item.origin != "dart" and classified.event_type == "mna" and regional_share_trade(title):
        return True
    if _is_board_change_noise(text):
        return False
    if _is_non_deal_event_noise(text):
        return False
    if (
        classified.event_type == EVENT_STARTUP_FUNDING
        and _has_negative_startup_deal_context(text)
    ):
        return False
    if _is_startup_market_commentary_noise(
        text,
        include_adverse=(classified.event_type == EVENT_STARTUP_FUNDING),
    ):
        return False
    if _is_startup_event_noise(text):
        return False
    if _is_startup_profile_or_personnel_noise(text):
        return False
    if _is_capital_market_roundup_noise(text, title=title):
        return False
    if _is_court_approved_restructuring_acquisition(title):
        # The rights issue finances the court-approved acquisition; it is not
        # a reason to discard the named restructuring transaction.
        return True
    if _has_noise_tag(classified):
        return False
    if classified.event_type == EVENT_REVIEW or classified.stage == DEFAULT_STAGE:
        return False
    if classified.event_type == EVENT_MNA and classified.story_role == "regulatory":
        return _has_regulatory_deal_signal(text, title=title)
    if classified.event_type == EVENT_MNA:
        # A named transaction with an explicit contract-rumor suffix remains
        # useful market intelligence.  Labour or stakeholder reaction in the
        # rest of the headline must not erase the underlying transaction; it
        # is rendered as a rumor, never as a signed agreement.
        if _is_specific_contract_rumor_headline(title):
            return True
        if _is_named_transaction_rumor_headline(title):
            return True
        if _is_explicit_named_stake_sale_headline(title):
            return True
        if is_non_deal_transaction_content(title, item.raw_snippet):
            return False
        if _is_take_private_tender_offer(text):
            return True
        if classified.control_effect in {
            CONTROL_TRANSFER,
            CONTROL_BUSINESS_TRANSFER,
            CONTROL_JOINT,
        } and is_concrete_equity_transaction(title, item.raw_snippet):
            return True
        return (
            _is_court_transaction_pause(title)
            or (_is_deal_denial(title) and _has_transaction_signal(title))
            or _is_transaction_opposition_or_withdrawal_demand(title)
            or _is_current_sale_with_background_failure(title)
            or _is_explicit_sale_launch_headline(title)
            or _is_sale_review_headline(title)
            or _is_succession_fund_control_acquisition(title, text)
            or _has_event_level_transaction_signal(title, text)
            or named_deal_milestone_stage(title, item.raw_snippet) is not None
            # 12/02 "LG생건, 2100억 투입한 해태htb 결국 매각": a concluded
            # decision to sell or buy is a milestone of that deal.
            or bool(re.search(r"(?:결국|끝내|마침내)\s+(?:매각|인수|매물로|품)", title))
        )
    if classified.event_type == EVENT_IPO:
        if spac_merger_vote_passed(title, item.raw_snippet) or completed_spac_milestones(title, item.raw_snippet):
            return _has_korean_transaction_context(item, text)
        return (
            is_specific_ipo_event(title, item.raw_snippet)
            and _has_concrete_ipo_milestone_headline(title)
            and _has_korean_transaction_context(item, text)
        )
    if classified.event_type == EVENT_STARTUP_FUNDING:
        return (
            is_specific_startup_funding_event(title, item.raw_snippet)
            and _has_korean_transaction_context(item, text)
        )
    if classified.event_type == EVENT_MINORITY_EQUITY:
        return (
            is_specific_minority_equity_event(title, item.raw_snippet)
            and _has_korean_transaction_context(item, text)
        )
    if classified.event_type == EVENT_GOVERNANCE:
        return _has_governance_signal(classified, text)
    if _has_strong_transaction_signal(title):
        return True
    return False


def make_summary(
    item: NewsItem,
    stage: str,
    *,
    event_type: str = EVENT_REVIEW,
    control_effect: str = "unknown",
) -> str:
    base = item.title.strip()
    base = re.sub(r"^\[[^\]]+\]\s*", "", base)
    inquiry = acquisition_inquiry_evidence(item.title, item.raw_snippet) if item.origin != "dart" else {}
    if inquiry.get("role") == "disclosure":
        state = "인수 가능성을 타진한 뒤 검토를 중단했다는 보도" if inquiry.get("inactive") else "인수 가능성을 타진했다는 보도"
        return f"{state}입니다. {base}"
    if inquiry.get("role") == "analysis":
        return f"앞서 보도된 인수 타진에 관한 해설입니다. 분석 주제는 {inquiry['subject']}입니다. {base}"
    if event_type == EVENT_STARTUP_FUNDING:
        return f"스타트업 자금조달 관점에서 확인할 항목입니다: {base}"
    if event_type == EVENT_IPO:
        return f"구체적인 IPO 또는 상장 절차 이정표입니다: {base}"
    if event_type == EVENT_MINORITY_EQUITY:
        if control_effect == CONTROL_NON_CONTROL:
            return f"경영권 변동이 없는 지분 투자로 확인된 항목입니다: {base}"
        return f"비경영권 지분 투자 여부를 확인할 항목입니다: {base}"
    if event_type == EVENT_MARKET_INSIGHT:
        return f"국내 M&A 시장 흐름을 해설한 기사입니다: {base}"
    if event_type == EVENT_REVIEW and item.origin == "dart":
        return f"거래 성격을 추가 확인할 공시입니다: {base}"
    if stage == "확정 딜/공시":
        return f"공시 또는 확정 발표 기반으로 확인된 M&A 관련 건입니다: {base}"
    if stage == "진행 중 딜/매각설":
        return f"보도 기준 진행 중인 딜 또는 매각 가능성으로 분류됩니다: {base}"
    if stage == FAILED_DEAL_STAGE:
        return f"인수, 합병, 매각이 무산됐거나 후속 모니터링이 필요한 항목입니다: {base}"
    if stage == COMBINATION_APPROVAL_STAGE:
        return f"기업결합 승인이 확인된 건입니다: {item.title}"
    if stage == REGULATORY_STAGE:
        return f"기업결합 심사 또는 규제 변화와 연결된 항목입니다: {base}"
    if stage == GOVERNANCE_STAGE:
        return f"경영권, 승계, 지배구조 변화 관점에서 모니터링할 항목입니다: {base}"
    return f"M&A 관련성 확인이 필요한 후보입니다: {base}"


_TENTATIVE_MILESTONE_RE = re.compile(r"이르면|근접|임박|가능성|논의|협상|추진|검토|속도|초읽기|가시권|접근|기대|전망|관측|설(?:$|[^립정명계])")


def named_deal_milestone_stage(title: str, snippet: str = "") -> tuple[str, list[str]] | None:
    """Deal milestones the stage keywords miss, read from the headline only.

    12/01: "SK에코플랜트, SK㈜와 포괄적 주식교환 의결", "스페이스X·테슬라,
    이르면 연내 합병 합의", "SK㈜, … RCPS 4220억에 매입 확정", "더와이즈그룹
    컨소시엄, 홈플러스 인수에 1조원대 제시", "액사이트, 화성코스메틱 인수 참여"
    and "1조 '통매각' 접은 이지스" all fell to 확인 필요 and were dropped
    without review. A tentative word keeps the milestone a live process.
    """
    head = re.split(r"[…⋯]|\.{2,}", re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", title), maxsplit=1)[0]
    if not re.match(r"^\s*['‘\"“]?[가-힣A-Za-z0-9&㈜·]{2,}", head):
        return None
    if re.search(r"스팩|SPAC", head, re.I):
        # SPAC mergers keep their own IPO milestones (11/27 솔리스).
        return None
    # Only a Korean deal is recovered here: a named Korean party, or Korean
    # deal context with no foreign currency or place. A purely foreign merger
    # (스페이스X·테슬라, 클라리언트–애슐랜드) still needs the overseas
    # evidence the geography step requires.
    from newsclipper.target_market import _FOREIGN_CURRENCY, _FOREIGN_PLACE, _KOREAN_CONTEXT, _KRW, _korean_party_pattern
    text = f"{title} {snippet}"
    # 12/02 "국내 사모펀드(PEF) 운용사 오케스트라프라이빗에쿼티(PE)가 일본 동관
    # 제조기업 KMCT를 인수": the article names the Korean buyer itself.
    declared = any(
        key and key.casefold() in head.replace(" ", "").casefold()
        for name in snippet_declared_korean_parties(snippet)
        for key in {name.replace(" ", ""), korean_name_stem(name).replace(" ", "")} if len(key) >= 2
    )
    if not declared and not _korean_party_pattern().search(head) and (
            _FOREIGN_CURRENCY.search(text) or _FOREIGN_PLACE.search(text)
            or not (_KOREAN_CONTEXT.search(text) or _KRW.search(text))):
        return None
    tentative = bool(_TENTATIVE_MILESTONE_RE.search(head))
    if re.search(r"(?:통\s*)?매각|인수|합병", head) and re.search(r"(?:을|를|은|는)?\s*(?:접은|접었|접고|백지화|포기했|포기한)", head):
        return FAILED_DEAL_STAGE, ["거래 포기"]
    if re.search(r"(?:합병|주식\s*교환|완전\s*자회사(?:화|\s*편입))\s*(?:을|를|안)?\s*(?:의결|결정|합의|계약|승인|확정|추진|논의|협상)", head):
        if tentative:
            return "진행 중 딜/매각설", ["합병·주식교환 논의"]
        return "확정 딜/공시", ["합병·주식교환 결정"]
    if re.search(r"(?:지분|RCPS|우선주|보통주|주식|경영권)[^…⋯,]{0,25}(?:매입|인수|취득|양수)\s*확정", head):
        return "확정 딜/공시", ["지분 매입 확정"]
    if re.search(r"인수(?:에|가로|가격으로)?\s*[\d,.]+\s*(?:조|억)\s*원?\s*(?:대|안팎)?\s*(?:을|를)?\s*(?:제시|써내|써냈|베팅|제안)", head):
        return "진행 중 딜/매각설", ["인수 제시가"]
    if re.search(r"인수(?:\s*투자)?(?:에)?\s*(?:공동\s*)?참여", head) and not re.search(r"인수위|컨퍼런스|행사", head):
        return "진행 중 딜/매각설", ["인수 참여"]
    # "클라리언트, 美 애슐랜드 47억달러대 인수": a buyer lead, a named target
    # and a price before the verb.
    priced = re.match(
        r"^\s*(?P<buyer>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]\s*(?:(?:美|英|日|中|獨|佛|豪|印)\s*)?"
        r"(?P<target>[가-힣A-Za-z0-9&.]{2,30})\s+[\d,.]+\s*(?:조|억|만)\s*(?:원|달러|유로|엔|파운드)?\s*(?:대|규모)?\s*(?:에)?\s*"
        r"(?:인수|매입|사들)", head)
    if priced and all(is_plausible_transaction_entity(priced[role], title=title) for role in ("buyer", "target")):
        return ("진행 중 딜/매각설", ["인수 추진"]) if tentative else ("확정 딜/공시", ["인수"])
    # "오케스트라PE, 日 동관 제조기업 KMCT 인수" with "KMCT 지분 100%를 인수하는
    # 주식매매계약(SPA)을 체결했다" in the article: a signed acquisition.
    lead = re.match(r"^\s*(?P<buyer>[가-힣A-Za-z0-9&.㈜]{2,30})\s*[,，]\s*.{0,40}?(?P<target>[가-힣A-Za-z0-9&.]{2,30})\s+"
                    r"(?:지분\s*\d+(?:\.\d+)?%\s*)?(?:경영권\s*)?(?:인수|품는다|품어|확보)(?=\s*$|\s*[…⋯,.·]|\s*(?:계약|완료)\b)", head)
    signed = [sentence for sentence in re.split(r"(?<=[다요])\.\s*|[|…⋯]", snippet)
              if re.search(r"(?:주식\s*매매\s*계약|\bSPA\b|인수\s*계약|양수도\s*계약)\s*(?:\(SPA\))?\s*(?:을|를)?\s*체결", sentence, re.I)
              and not re.search(r"앞서|지난해|작년|당시|과거|이전에", sentence)]
    if lead and not tentative and is_plausible_transaction_entity(lead["buyer"], title=title) and signed:
        return "확정 딜/공시", ["인수 계약"]
    return None


_SNIPPET_DEAL_FAILURE_RE = re.compile(
    r"(?:매각|인수|거래|딜|협상|합병|계약|입찰|인수전)\s*(?:이|가|은|는|도|을|를|에)?\s*(?:[가-힣]{0,6}\s*)?"
    r"(?:무산|결렬|불발|철회|해제|파기|좌초|실패)"
)
_HISTORICAL_CLAUSE_RE = re.compile(r"지난해|작년|재작년|지난\s*\d+월|\d{4}년|과거|당시|전례|바\s*있|이전에|앞서\s*\d")


def _current_snippet_deal_failure(snippet: str) -> bool:
    """A failure bound to a deal noun in a current, non-historical sentence.

    12/02 "“홈플러스 다시 살리겠다”…인수 나선 더와이즈그룹은?" was marked
    무산 from "운영이 다시 중단된 홈플러스 점포" and "지난해 10월 공개매각에서도
    … 매각이 무산된 바 있다": an operations halt and a past attempt.
    """
    for sentence in re.split(r"(?<=[다요])\.\s*|[|…⋯]", snippet or ""):
        if _SNIPPET_DEAL_FAILURE_RE.search(sentence) and not _HISTORICAL_CLAUSE_RE.search(sentence):
            return True
    return False


def _classify_stage(title: str, snippet: str, stage_keywords: dict[str, list[str]], origin: str, has_exclude_signal: bool = False) -> tuple[str, list[str]]:
    if origin != "dart" and is_deal_failure_rebuttal(title):
        return "진행 중 딜/매각설", ["무산 보도 반박"]
    if origin != "dart" and (current := current_action_after_background(title)):
        return _classify_stage(current, "", stage_keywords, origin, has_exclude_signal)
    text = f"{title} {snippet}"
    if origin == "dart":
        if is_transaction_cancellation_report(title) or (
            _has_failed_deal_signal(title) and _has_transaction_signal(title)
        ):
            return (
                FAILED_DEAL_STAGE,
                _matched_keywords(title, FAILED_DEAL_TERMS)
                or ["거래 취소·부인"],
            )
        return "확정 딜/공시", ["공시"]
    if current_combination_approval(title, snippet):
        return COMBINATION_APPROVAL_STAGE, [COMBINATION_APPROVAL_STAGE]
    if acquisition_payment_completed(title):
        return "확정 딜/공시", ["인수대금 납입 완료"]
    if (is_operating_contract(title, snippet)
            or is_investment_recommendation_article(title, snippet)
            or is_business_dispute_without_current_deal(title, snippet)
            or is_transaction_education_event(title)
            or is_funding_program_cumulative_result(title, snippet)
            or is_investment_fund_raising(title, snippet)
            or has_ambiguous_rejected_bid_and_tender(title, snippet)):
        return DEFAULT_STAGE, []
    if is_self_tender_offer(title, snippet):
        return GOVERNANCE_STAGE, ["자사주 공개매수"]
    if is_owner_stake_tender_offer(title, snippet):
        return GOVERNANCE_STAGE, ["주주 지분 확대"]
    if is_unconfirmed_transaction_headline(title):
        return "진행 중 딜/매각설", ["거래 미확정"]
    if is_existing_subsidiary_stake_increase(title, snippet):
        return STRATEGIC_INVESTMENT_STAGE, ["기존 자회사 지분 확대"]
    if is_transaction_enforcement_coverage(title, snippet):
        return GOVERNANCE_STAGE, ["규제 관련 보도"]
    if is_transaction_comment_or_demand(title):
        return "진행 중 딜/매각설", ["거래 관련 의견"]
    if is_bidder_withdrawal(title):
        return FAILED_DEAL_STAGE, ["인수 참여 철회"]
    if is_active_samsung_sdi_display_stake_sale(title, snippet):
        # This event already has a transaction-specific identity/geography
        # guard. Preserve its syndicated broker headlines without weakening
        # the general rule for research about historical ownership changes.
        return "진행 중 딜/매각설", ["지분 매각"]
    if (
        _is_non_ma_facility_or_operator_selection(title, text)
        or _is_non_equity_debt_transaction(title)
        or headline_is_operational_investment(title, snippet)
        or is_project_finance_fundraising(title, snippet)
        or is_support_selection_with_past_funding(title, snippet)
        or _is_profile_or_post_transaction_analysis_noise(title, snippet)
        or _is_editorial_series_without_current_transaction(title)
        or _is_non_enterprise_asset_resale_headline(title)
        or _is_non_transactional_phumneunda_headline(title, text)
        or is_transaction_action_negated_or_contrasted(title)
    ):
        return DEFAULT_STAGE, []
    if is_funded_largest_holder_change(title, snippet):
        return GOVERNANCE_STAGE, ["신주 납입·최대주주 변경"]
    if is_specific_startup_funding_event(title, snippet):
        return STARTUP_VC_STAGE, ["투자 유치"]
    if is_acquisition_investment_participation(title, snippet):
        return STRATEGIC_INVESTMENT_STAGE, ["인수 투자 참여"]
    if _is_explicit_minority_stake_headline(title):
        return STRATEGIC_INVESTMENT_STAGE, ["소수지분 취득"]
    if _is_primary_naver_dunamu_regulatory_article(title, text):
        return REGULATORY_STAGE, ["네이버-두나무"]
    if is_material_legal_reform_event(title, snippet):
        return GOVERNANCE_STAGE, ["법·제도 확정"]
    if is_non_control_capital_restructuring(title, snippet):
        return GOVERNANCE_STAGE, ["자본재조정"]
    if (
        _is_boston_dynamics_existing_holder_investment(text)
        and not _confirmed_headline_transaction_tags(title)
    ):
        return STRATEGIC_INVESTMENT_STAGE, ["기존 주주 추가 투자"]
    if has_rejected_transaction_application(title) or has_invalidated_transaction_ruling(title):
        return FAILED_DEAL_STAGE, ["거래 불허·무효 판결"]
    if _is_current_transaction_litigation_outcome(title):
        if _has_unambiguous_failure_outcome(title) or _is_court_transaction_pause(title):
            return FAILED_DEAL_STAGE, ["거래 소송 판결"]
        # A dismissed shareholder challenge can remove a closing obstacle.
        # The existence of a judgment alone proves neither deal failure nor
        # completion; retain it as a live transaction update.
        return "진행 중 딜/매각설", ["거래 소송 판결"]
    # Court-approved restructuring acquisitions often mention a rights issue,
    # which is otherwise an exclusion signal.  The named buyer and approved
    # plan are the current transaction milestone and must win first.
    if _is_court_approved_restructuring_acquisition(title):
        return "진행 중 딜/매각설", ["회생계획 인가"]
    if _is_explicit_acquisition_intent_headline(title):
        return "진행 중 딜/매각설", ["인수 의향"]
    if _is_named_acquisition_preparation_headline(title):
        return "진행 중 딜/매각설", ["인수 준비"]
    if (
        has_exclude_signal
        and not _has_strong_transaction_signal(text)
        and not _has_concrete_startup_funding_headline(title)
        and not _is_control_transfer_signal(title)
    ):
        return DEFAULT_STAGE, []

    # A third party demanding withdrawal is reporting opposition to an active
    # process, not announcing that the buyer or seller actually withdrew.
    if (
        _is_transaction_opposition_or_withdrawal_demand(title)
        and not is_current_completion_with_background_opposition(title)
    ):
        return "진행 중 딜/매각설", ["거래 반대"]

    # A feature-series headline can discuss a current sale while ending with
    # a question about why a different, older deal failed.  The background
    # failure must not label the current sale itself as withdrawn.
    if _is_current_sale_with_background_failure(title):
        return "진행 중 딜/매각설", ["매각 검토"]

    # Preserve a newly completed transaction when the headline explicitly
    # describes an older failure as history.  This exception is intentionally
    # narrower than moving every completion term ahead of failure terms:
    # ``인수 완료 발표 뒤 계약 취소`` must still be classified as failed.
    if _is_historical_failure_then_current_completion(title):
        return (
            "확정 딜/공시",
            _confirmed_headline_transaction_tags(title) or ["거래 종결"],
        )

    # A preferred-bidder selection is the current process milestone even when
    # the article recaps several failed sale attempts.  Failure words in those
    # historical clauses must not overwrite the live event.  An explicit
    # current collapse (for example, the bidder returning its status) still
    # wins and proceeds through the failed-deal branch below.
    if tender_offer_claim_context(title, snippet):
        return "진행 중 딜/매각설", ["공개매수 주장·해명"]
    if is_current_property_acquisition_announcement(title):
        return "확정 딜/공시", _confirmed_headline_transaction_tags(title) or ["인수"]
    if _has_current_preferred_bidder_milestone(title, snippet):
        return "진행 중 딜/매각설", ["우선협상대상자 선정"]

    if _has_named_preferred_negotiation_progress(title):
        # A named target/bidder can be negotiating without this article
        # announcing a new selection. Do not borrow another deal's delay
        # from a second headline clause or the search snippet.
        return "진행 중 딜/매각설", ["우선협상 진행"]

    if is_current_transaction_restart(title):
        return "진행 중 딜/매각설", ["거래 재추진"]

    # A current company disclaimer is evidence about a rumor or review, not
    # proof that a signed transaction was cancelled.  Keep it in the active
    # transaction stream so readers still see the rumor and the company's
    # response, while the structured status distinguishes a soft
    # ``unconfirmed`` response from an explicit ``denied`` one.
    if (
        _is_deal_denial(title)
        and _has_transaction_signal(title)
        and not _has_unambiguous_failure_outcome(title)
    ):
        return "진행 중 딜/매각설", [_deal_disclaimer_label(title)]

    # A failed or forfeited headline must win over words such as
    # "인수계약" that would otherwise make it look like a newly signed deal.
    # Keep explicit restart headlines in the ongoing path below.
    if _is_transaction_opposition_or_withdrawal_demand(title) and not re.search(
            r"완료|종결|체결|마무리|확정|성사|무산|철회했|중단했|백지화했", title):
        # 12/03 "민주 경남도당 'BNK금융, 경남·부산은행 합병 논의 중단해야'": a
        # demand to stop is not a stopped deal; a completed deal stays completed.
        return "진행 중 딜/매각설", ["거래 반대 요구"]
    if (
        _has_failed_deal_signal(title)
        and _has_transaction_signal(title)
        and not is_current_transaction_restart(title)
    ):
        return FAILED_DEAL_STAGE, _matched_keywords(title, FAILED_DEAL_TERMS)

    # A restored headline can reveal a deposit forfeiture *risk*.  Historical
    # signing or failure words in coalesced search snippets are not its outcome.
    if contract_failure_state(title) == "risk" and _has_transaction_signal(title):
        return "진행 중 딜/매각설", ["거래 이행 불확실"]

    if _is_court_transaction_pause(title):
        return FAILED_DEAL_STAGE, ["법원 일시중단"]

    # The current headline is the source of truth for a tentative sale. Search
    # snippets often repeat an older failed process; that historical word must
    # not turn a new "매각 저울질" story into a withdrawal.
    if _is_sale_review_headline(title):
        return "진행 중 딜/매각설", ["매각 검토"]

    if has_transaction_rumor_expression(title):
        return "진행 중 딜/매각설", ["거래 관측"]

    if _is_named_pre_signing_acquisition_headline(title):
        return "진행 중 딜/매각설", ["인수 협상"]

    if _is_comprehensive_ip_business_acquisition(title, snippet):
        return "진행 중 딜/매각설", ["사업 인수"]

    if _is_concrete_joint_acquisition_headline(title):
        return "진행 중 딜/매각설", ["공동 인수"]

    if _is_transaction_feasibility_headline(title):
        return "진행 중 딜/매각설", ["거래 가능성"]

    if _is_pending_negotiation_headline(title):
        # "협상을 중단할..." in a truncated search snippet is one possible
        # outcome of live talks, not proof of withdrawal. The current headline
        # explicitly says the negotiations are unresolved.
        return "진행 중 딜/매각설", ["인수 협상"]

    if _is_acquisition_financing_commentary_noise(title):
        return DEFAULT_STAGE, []

    if milestone := named_deal_milestone_stage(title, snippet):
        return milestone

    if _is_explicit_sale_launch_headline(title):
        return "진행 중 딜/매각설", ["매각 추진"]

    # A business-transfer mechanism is not a signed contract. In particular,
    # "M&A 착수" must remain a process when the lead only explains how a future
    # contract would be executed. DART decisions were handled above.
    if re.search(r"(?:m&a|인수합병|영업\s*양수도).{0,18}(?:착수|추진|돌입|검토)", title, re.I):
        if not confirmed_contract_clauses(title, snippet):
            return "진행 중 딜/매각설", ["거래 추진"]
    if re.search(r"영업\s*양수도", text) and not confirmed_contract_clauses(title, snippet):
        if not _confirmed_headline_transaction_tags(title):
            return "진행 중 딜/매각설", ["사업 양수도 검토"]

    if _is_contract_term_extension_headline(title):
        return "진행 중 딜/매각설", ["계약기간 연장"]

    completed_tags = _confirmed_headline_transaction_tags(title)
    if completed_tags and any(
        term in title.lower()
        for term in (
            "거래 종결",
            "인수 완료",
            "합병 완료",
            "매각 완료",
            "잔금 완납",
            "대금 완납",
            "품었",
        )
    ):
        return "확정 딜/공시", completed_tags

    # A current signed/decided headline outranks older negotiation language in
    # the search snippet.  Tentative forms are already rejected by the helper.
    confirmed_headline_tags = _confirmed_headline_transaction_tags(title)
    if confirmed_headline_tags and not pending_signing_only(title):
        return "확정 딜/공시", confirmed_headline_tags

    # "체결이 임박" in the lead cannot confirm a proposed acquisition.
    # An independently confirmed headline or a signed SPA was handled above.
    if origin != "dart" and pending_signing_only(title, snippet):
        return "진행 중 딜/매각설", ["계약 체결 예정"]

    # A bare news headline that reports a named operating-unit transfer does
    # not prove signing or closing.  It is nevertheless a real M&A process,
    # including when a quote mark or disclosed amount separates the business
    # label from the acquisition/sale verb.
    if is_named_business_transfer_transaction(title):
        if "이관" in title:
            action = "사업 이관"
        elif "매각" in title or "양도" in title:
            action = "사업 매각"
        else:
            action = "사업 인수"
        return "진행 중 딜/매각설", [action]

    ongoing_matches = _ongoing_transaction_matches(title, snippet)
    if ongoing_matches:
        return "진행 중 딜/매각설", ongoing_matches

    if _is_acquisition_financing_article(title):
        return "진행 중 딜/매각설", ["인수자금 조달"]

    if _is_post_deal_followup(title, text):
        return FAILED_DEAL_STAGE, ["후속"]

    if _is_regulatory_transaction_outcome_headline(title):
        matches = _matched_keywords(
            text,
            _stage_keywords(stage_keywords, REGULATORY_STAGE),
        )
        return REGULATORY_STAGE, matches or ["규제 승인·결정"]

    if "공정위" in title or "기업결합" in title:
        matches = _matched_keywords(text, _stage_keywords(stage_keywords, REGULATORY_STAGE))
        if matches and _has_regulatory_deal_signal(text, title=title):
            return REGULATORY_STAGE, matches

    # A concrete action stated in the current headline is authoritative.
    # Search snippets often contain historical fundraising or IPO background;
    # that context must not turn an acquisition, merger, or tender offer into
    # an investment/IPO item.
    if _is_confirmed_merger_signal(title):
        return "확정 딜/공시", ["합병"]

    if _is_concrete_amount_acquisition_headline(title):
        return "확정 딜/공시", ["인수"]

    if _is_business_unit_acquisition_process_headline(title):
        return "진행 중 딜/매각설", ["사업 인수 절차"]

    if _is_unqualified_control_transaction_headline(title):
        return "확정 딜/공시", ["경영권 인수"]

    if _is_control_transfer_signal(title) or (_has_strong_transaction_signal(title) and _is_control_transfer_signal(text)):
        return "확정 딜/공시", _matched_keywords(text, _stage_keywords(stage_keywords, "확정 딜/공시")) or ["주식양수도"]

    # A succession-focused buyout fund is still an acquisition when the
    # article states that it bought control.  Without this guard, the word
    # "기업승계" wins first and puts a completed buyout in governance.
    if _is_succession_fund_control_acquisition(title, text):
        return "확정 딜/공시", ["경영권 인수"]

    if (
        _is_deal_denial(text)
        and _has_transaction_signal(text)
        and not _has_unambiguous_failure_outcome(text)
    ):
        return "진행 중 딜/매각설", [_deal_disclaimer_label(text)]

    # A live take-private process is an M&A transaction even when the
    # headline is framed around an activist dispute or the delisting hurdle.
    # Evaluate the paired tender-offer/delisting evidence before generic
    # governance keywords so one commentary-style supporting headline cannot
    # conflict with the transaction articles and quarantine the whole event.
    if _is_take_private_tender_offer(text):
        return "확정 딜/공시", ["공개매수"]

    # A title-level acquisition or sale rumor is the current event. A
    # governance ambition in the same headline is supporting rationale and
    # must not turn one transaction cluster into mixed M&A/governance types.
    if re.search(
        r"(?:인수|매각|합병)\s*설(?:\s|['\"‘’“”]|$)",
        title,
        flags=re.IGNORECASE,
    ):
        return "진행 중 딜/매각설", ["거래설"]

    if is_concrete_corporate_governance_event(title, snippet):
        return GOVERNANCE_STAGE, ["지배구조 변화"]
    if (
        any(law_name in title for law_name in ("상법", "자본시장법"))
        and any(term in title for term in ("개정", "개정안", "시행령", "법안"))
    ):
        return DEFAULT_STAGE, []
    if is_unconfirmed_corporate_governance_action(title):
        return DEFAULT_STAGE, []
    governance_matches = _matched_keywords(text, _stage_keywords(stage_keywords, GOVERNANCE_STAGE))
    if _is_existing_holder_stake_change(title):
        return GOVERNANCE_STAGE, ["최대주주 지분 확대"]
    if governance_matches and not _has_strong_transaction_signal(title):
        return GOVERNANCE_STAGE, governance_matches

    # Some news feeds expose only a self-contained funding headline and omit
    # the snippet that would normally contain a round or "투자 유치" wording.
    # Admit that narrow form here, while keeping debt, bond, PF and rights-
    # offering financing out of the VC section.
    if _has_concrete_neutral_funding_headline(title) and not _has_non_vc_funding_signal(text):
        return STARTUP_VC_STAGE, ["자금조달"]

    capital_matches = _matched_keywords(text, _stage_keywords(stage_keywords, STARTUP_VC_STAGE, LEGACY_STARTUP_VC_STAGE))
    strategic_matches = _matched_keywords(text, _stage_keywords(stage_keywords, STRATEGIC_INVESTMENT_STAGE, LEGACY_STRATEGIC_INVESTMENT_STAGE))

    if capital_matches and _has_startup_vc_text_signal(text, title=title) and (
        _has_vc_investor_signal(text) or not _has_explicit_strategic_stake_headline(title)
    ):
        return STARTUP_VC_STAGE, capital_matches

    if strategic_matches and _has_strategic_investment_signal(text, title=title):
        return STRATEGIC_INVESTMENT_STAGE, strategic_matches

    if _has_strategic_investment_signal(text, title=title):
        return STRATEGIC_INVESTMENT_STAGE, ["전략적 투자"]

    if capital_matches and _has_startup_vc_text_signal(text, title=title):
        return STARTUP_VC_STAGE, capital_matches

    if "스팩" in text and "합병" in text:
        return STARTUP_VC_STAGE, ["스팩", "합병"]

    if (_has_failed_deal_signal(text) and _has_strong_transaction_signal(text)
            and (_has_failed_deal_signal(title) or _current_snippet_deal_failure(snippet))):
        return FAILED_DEAL_STAGE, _matched_keywords(text, FAILED_DEAL_TERMS)

    for stage, keywords in stage_keywords.items():
        normalized_stage = _normalize_stage_label(stage)
        if normalized_stage in {REGULATORY_STAGE, STRATEGIC_INVESTMENT_STAGE, STARTUP_VC_STAGE}:
            continue
        if normalized_stage == FAILED_DEAL_STAGE and not _has_failed_deal_signal(text):
            continue
        matches = _matched_keywords(text, keywords)
        if normalized_stage == "확정 딜/공시" and not _has_strong_transaction_signal(text):
            matches = [match for match in matches if match not in WEAK_CONFIRMATION_TERMS]
        if matches:
            if normalized_stage in {"확정 딜/공시", "진행 중 딜/매각설", FAILED_DEAL_STAGE} and not (
                _has_strong_transaction_signal(title) or _has_strong_transaction_signal(text)
            ):
                continue
            return normalized_stage, matches
    return DEFAULT_STAGE, []


def _normalize_stage_label(stage: str) -> str:
    if stage == LEGACY_STRATEGIC_INVESTMENT_STAGE:
        return STRATEGIC_INVESTMENT_STAGE
    if stage == LEGACY_STARTUP_VC_STAGE:
        return STARTUP_VC_STAGE
    return stage


def _stage_keywords(stage_keywords: dict[str, list[str]], *names: str) -> list[str]:
    values: list[str] = []
    for name in names:
        values.extend(stage_keywords.get(name, []))
    return values


def _classify_sector(text: str, sector_keywords: dict[str, list[str]]) -> tuple[str, list[str]]:
    # A reporting verb or a tactical "card" does not identify the target's
    # industry. Keep medical diagnosis products and actual payment cards.
    text = re.sub(
        r"(?:반전|승부|비장의|히든|협상|브릿지|자구|대안|전략)\s*카드|"
        r"진단(?:했다|했으며|했고|하며|하고|한다|하는|할\s*수)",
        "",
        text,
        flags=re.IGNORECASE,
    )
    best_sector = DEFAULT_SECTOR
    best_matches: list[str] = []
    for sector, keywords in sector_keywords.items():
        matches = _matched_keywords(text, keywords)
        if len(matches) > len(best_matches):
            best_sector = sector
            best_matches = matches
    return best_sector, best_matches


def _sector_entity_hint(text: str) -> str | None:
    lowered = text.lower()
    for sector, terms in SECTOR_ENTITY_HINTS.items():
        for term in terms:
            needle = term.lower()
            if needle == "레이":
                # ``레이`` is a short company name. Substring matching also
                # catches unrelated targets such as 디스플레이, 플레이디 and
                # 레이더, forcing them into healthcare.
                if re.search(
                    rf"(?<![가-힣a-z0-9]){re.escape(needle)}"
                    rf"(?![가-힣a-z0-9])",
                    lowered,
                ):
                    return sector
                continue
            if needle in lowered:
                return sector
    return None


def _sector_evidence_text(
    item: NewsItem,
    *,
    fallback: str,
    sector_keywords: dict[str, list[str]] | None = None,
) -> str:
    """Prefer the target or funding recipient over investors and advisers."""

    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    roles = metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        raw_targets = roles.get("target") or roles.get("merger_party")
        if isinstance(raw_targets, list):
            targets = [str(value).strip() for value in raw_targets if str(value).strip()]
            if targets:
                related = [
                    clause.strip()
                    for clause in re.split(r"(?<=[.!?])\s+|[。|]", item.raw_snippet)
                    if any(target.lower() in clause.lower() for target in targets)
                ]
                headline_clauses = [
                    clause.strip()
                    for clause in re.split(r"[,，;；]", item.title)
                    if any(target.lower() in clause.lower() for target in targets)
                ]
                headline = " ".join(targets + headline_clauses)
                if _has_sector_evidence(headline, sector_keywords):
                    return headline
                # A sentence can name both an asset manager buyer and its
                # target. The buyer's company suffix is not target evidence.
                other_names = [
                    str(name)
                    for name in metadata.get("companies", [])
                    if str(name) and not any(
                        str(name).lower() in target.lower()
                        for target in targets
                    )
                ]
                scoped_related = []
                for clause in related:
                    for name in sorted(other_names, key=len, reverse=True):
                        clause = re.sub(re.escape(name), "", clause, flags=re.IGNORECASE)
                    scoped_related.append(_without_sector_financing_context(clause))
                return " ".join(targets + scoped_related)

    title = item.title.strip()
    if re.search(r"투자\s*유치|투자를\s*유치|투자받|펀딩|자금\s*조달", title, flags=re.IGNORECASE):
        recipient, separator, remainder = title.partition(",")
        recipient = recipient.strip()
        if recipient:
            if not separator:
                return title
            funding_action = re.search(
                r"투자\s*유치|투자를\s*유치|투자받|펀딩|자금\s*조달",
                remainder,
                flags=re.IGNORECASE,
            )
            # Descriptions such as ``AI 기반 의료기기 개발`` often sit
            # between the recipient and the funding action. Keep that target
            # evidence instead of reducing the sector input to the company
            # name alone. Text after the action is omitted because it usually
            # contains investors or background coverage.
            descriptor = (
                remainder[: funding_action.start()].strip()
                if funding_action
                else remainder.strip()
            )
            return " ".join(value for value in (recipient, descriptor) if value)

    if "," in title:
        first_clause, remainder = [value.strip() for value in title.split(",", 1)]
        if (
            re.search(r"경영권\s*매각|(?:회사|사업부|지분)\s*매각", remainder)
            and _has_sector_evidence(first_clause, sector_keywords)
        ):
            return first_clause
        if re.search(r"(?:에게|에)\s*(?:경영권|지분|회사)?\s*(?:을\s*)?(?:매각|팔)", remainder):
            return first_clause
        target_match = re.match(
            r"(?P<target>[가-힣A-Za-z0-9&.㈜'‘’“”\- ]{2,60}?)\s*"
            r"(?:경영권\s*)?(?:인수|매입|합병|공개매수|최대주주|지분\s*인수|품는다|품었다)",
            remainder,
            flags=re.IGNORECASE,
        )
        if target_match:
            return target_match.group("target").strip()
    # The target's headline description outranks background references to
    # financing, advisers, or unrelated technology in a search snippet.
    headline = _without_sector_financing_context(title)
    if _has_sector_evidence(headline, sector_keywords):
        return headline
    return _without_sector_financing_context(fallback)


def _has_sector_evidence(text: str, keywords: dict[str, list[str]] | None) -> bool:
    return bool(
        _sector_entity_hint(text)
        or (keywords and _classify_sector(text, keywords)[0] != DEFAULT_SECTOR)
    )


def _without_sector_financing_context(text: str) -> str:
    """Remove financing/advisory context without assigning a target industry."""

    clauses = re.split(r"(?<=[.!?])\s+|[。|]", text)
    return " ".join(
        re.sub(
            r"금융\s*투자\s*업계|금융\s*투자업|인수\s*금융|금융\s*시장|"
            r"금융\s*자문|금융\s*주관|금융\s*지원|금융\s*조달",
            "",
            clause,
            flags=re.IGNORECASE,
        )
        for clause in clauses
        if not (
            re.search(
                r"주관사|자문사|자문을|자문에|인수\s*금융|"
                r"자금.{0,20}(?:조달|마련)|(?:조달|마련).{0,20}자금|"
                r"투자\s*유치|벤처캐피털|자기자본|현금|차입|대출",
                clause,
            )
            and re.search(r"자산운용|증권사|은행|금융", clause)
        )
    )


def _matched_keywords(text: str, keywords: list[str]) -> list[str]:
    return [keyword for keyword in keywords if _keyword_in_text(text, keyword)]


def _keyword_in_text(text: str, keyword: str) -> bool:
    lowered = text.lower()
    needle = str(keyword or "").lower()
    if not needle:
        return False
    # Short Latin abbreviations such as VC, CVC, AI and IPO must be tokens;
    # substring matching turns EVCM and ordinary English words into deals.
    if re.fullmatch(r"[a-z0-9]{1,4}", needle):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", lowered))
    if needle == "오너":
        return bool(
            re.search(
                r"오너(?=$|[^가-힣a-z0-9]|일가|경영|가문|리스크|십|승계|[234]세)",
                lowered,
            )
        )
    if needle == "마트":
        return bool(
            re.search(
                r"(?<![가-힣a-z0-9])마트(?:[은는이가의도냐]|에서|으로|로)?"
                r"(?=$|[^가-힣a-z0-9])|대형마트|할인마트",
                lowered,
            )
        )
    return needle in lowered


def _score_item(item: NewsItem, stage: str, risk_tags: list[str]) -> int:
    score = 40
    text = f"{item.title} {item.raw_snippet}"
    if item.origin == "dart":
        score += 35
    if stage == "확정 딜/공시":
        score += 25
    elif stage in {REGULATORY_STAGE, COMBINATION_APPROVAL_STAGE}:
        score += 20
    elif stage == "진행 중 딜/매각설":
        score += 12
    elif stage == FAILED_DEAL_STAGE:
        score += 4
    elif stage == STARTUP_VC_STAGE:
        score += 8
        if _has_startup_funding_signal(text):
            score += 8
        if _is_overseas_ipo_noise(text):
            score -= 22
        if _is_overseas_startup_valuation_noise(text):
            score -= 30
    elif stage == STRATEGIC_INVESTMENT_STAGE:
        score += 10
        if _has_no_control_change_signal(text):
            score += 4
    elif stage == GOVERNANCE_STAGE:
        score += 2
    if "단독" in risk_tags:
        score += 5
    if any(
        tag in risk_tags
        for tag in ["검토", "가능성", "루머", "관측", "거론"]
    ):
        score -= 12
    if _has_failed_deal_signal(text) and not _is_pending_negotiation_headline(item.title):
        score -= 18
    relevant_signal = (
        _has_strong_transaction_signal(item.title)
        or _is_pending_negotiation_headline(item.title)
        or _is_concrete_amount_acquisition_headline(item.title)
        or _has_capital_market_signal(text)
        or _has_strategic_investment_signal(text, title=item.title)
        or _has_regulatory_deal_signal(text, title=item.title)
        or is_material_legal_reform_event(item.title, item.raw_snippet)
        or is_concrete_corporate_governance_event(
            item.title,
            item.raw_snippet,
        )
        or (stage == GOVERNANCE_STAGE and any(term in text for term in GOVERNANCE_TERMS))
    )
    if item.origin != "dart" and not relevant_signal:
        score -= 25
    return max(0, min(score, 100))


def _is_pending_negotiation_headline(title: str) -> bool:
    return bool(
        re.search(r"타결\s*(?:가능성|여부)|협상\s*(?:기한|마감)|(?:인수|매각|m&a).{0,15}성사\s*(?:가능성|여부)", title, re.IGNORECASE)
        and (_has_transaction_signal(title) or re.search(r"\bm&a\b", title, re.IGNORECASE))
        and not _has_unambiguous_failure_outcome(title)
    )


def _confidence(item: NewsItem, stage: str, risk_tags: list[str]) -> str:
    if item.origin == "dart":
        return "높음"
    if stage == FAILED_DEAL_STAGE:
        return "보통"
    if stage == GOVERNANCE_STAGE:
        return "보통"
    if stage == STRATEGIC_INVESTMENT_STAGE:
        return "보통"
    if not _has_strong_transaction_signal(f"{item.title} {item.raw_snippet}"):
        return "보통" if stage != DEFAULT_STAGE else "낮음"
    confirmed_title_terms = ["완료", "계약 체결", "본계약", "거래 종결", "대금 완납", "잔금 완납", "공개매수", "합병 결정", "기업결합 승인"]
    if stage in {REGULATORY_STAGE, COMBINATION_APPROVAL_STAGE, "확정 딜/공시"} and not risk_tags and any(term in item.title for term in confirmed_title_terms):
        return "높음"
    if any(tag in risk_tags for tag in ["가능성", "알려졌다", "전해졌다", "루머"]):
        return "낮음"
    return "보통"


def _has_transaction_signal(text: str) -> bool:
    return any(term in text for term in TRANSACTION_TERMS)


def _has_strong_transaction_signal(text: str) -> bool:
    if _is_non_deal_event_noise(text):
        return False
    lowered = text.lower()
    hard_terms = [term for term in STRONG_TRANSACTION_PHRASES if term.lower() not in SOFT_TRANSACTION_PHRASES]
    if any(term.lower() in lowered for term in hard_terms):
        return True
    if any(term in lowered for term in SOFT_TRANSACTION_PHRASES):
        return any(term.lower() in lowered for term in SOFT_TRANSACTION_SUPPORT_TERMS)
    return False


def _has_capital_market_signal(text: str) -> bool:
    return any(_keyword_in_text(text, term) for term in CAPITAL_MARKET_TERMS)


def _has_startup_vc_signal(item: NewsItem, text: str) -> bool:
    if item.origin == "direct_source":
        return _has_startup_vc_text_signal(text, title=item.title)
    if _is_overseas_ipo_noise(text):
        return False
    return _has_startup_vc_text_signal(text, title=item.title)


def _has_korean_transaction_context(item: NewsItem, text: str) -> bool:
    """Require positive Korean deal context for investment and IPO items.

    A Korean-language publisher is not evidence that the investee or investor
    is Korean.  Ambiguous search results therefore fail closed unless the
    article exposes a Korean party, local market, won-denominated transaction,
    trusted Korea-focused direct source, or explicit metadata.
    """

    if item.origin == "dart" or item.metadata.get("korea_relevant") is True:
        return True
    country = str(item.metadata.get("country") or "").strip().upper()
    if country in {"KR", "KOR", "KOREA", "SOUTH KOREA"}:
        return True
    if item.origin == "direct_source" and item.metadata.get("direct_source") == "thevc":
        return True

    lowered = text.lower()
    has_korean_party_or_market = any(
        _keyword_in_text(lowered, term) for term in KOREAN_PARTY_MARKET_CONTEXT_TERMS
    )
    has_korean_location = any(
        _keyword_in_text(lowered, term) for term in KOREAN_LOCATION_CONTEXT_TERMS
    )

    has_foreign_signal = any(term.lower() in lowered for term in FOREIGN_FUNDING_CONTEXT_TERMS)
    has_foreign_currency = bool(
        re.search(
            r"(?:\$\s*\d|\d[\d,.]*\s*(?:조|억|만)?\s*(?:달러|usd|유로|eur|파운드|gbp))",
            lowered,
            flags=re.IGNORECASE,
        )
    )
    geography = infer_geography(item)
    if geography == GEO_FOREIGN:
        return False
    if geography in {GEO_INBOUND, GEO_OUTBOUND, GEO_CROSS_BORDER, GEO_KOREA_RELATED}:
        return True
    if all_headline_subjects_verified_foreign(item) and not has_korean_party_or_market:
        # Verified overseas investees cannot become Korean solely because
        # the publisher transliterated their names into Hangul.
        return False
    if has_foreign_signal or has_foreign_currency or is_foreign_news_desk(item) or any(
        term in lowered for term in KNOWN_FOREIGN_STARTUP_TERMS
    ):
        return has_korean_party_or_market

    if has_korean_party_or_market or has_korean_location:
        return True

    if item.origin == "direct_source" and item.metadata.get("direct_source") == "venturesquare":
        return bool(re.search(r"[가-힣]{2,}", item.title))

    companies = item.metadata.get("companies")
    if isinstance(companies, str):
        companies = [companies]
    if isinstance(companies, list):
        generic = {"기업", "회사", "스타트업", "투자", "라운드", "파트너스", "창업자", "대표"}
        for company in companies:
            value = str(company).strip()
            if (
                value not in generic
                and 2 <= len(value) <= 30
                and re.search(r"[가-힣]{2,}", value)
                and value.lower() in item.title.lower()
            ):
                return True

    return bool(re.search(r"(?<![가-힣A-Za-z0-9])\d[\d,.]*\s*(?:조|억|만)?\s*원(?![가-힣])", text))


def _has_startup_vc_text_signal(text: str, title: str | None = None) -> bool:
    headline = title or text
    if is_funding_support_content(headline, text):
        return False
    if _is_mature_company_capital_market_case(text):
        return False
    if _is_startup_market_commentary_noise(text):
        return False
    if _has_negative_startup_deal_context(text):
        return False
    if _is_startup_event_noise(text):
        return False
    if _is_startup_profile_or_personnel_noise(text):
        return False
    if _is_startup_partnership_or_business_noise(text):
        return False
    if _is_public_investment_attraction_noise(headline, text):
        return False
    if _is_startup_support_program_noise(text):
        return False
    if _has_startup_funding_signal(text):
        # Search snippets often mention a company's old fundraising merely as
        # background.  Requiring the headline itself to describe a round keeps
        # product stories, market commentary and public-policy pieces out of
        # the daily deal list while preserving titles such as "Series A
        # participation" and "seed funding".
        if not _has_concrete_startup_funding_headline(headline):
            return False
        if not _has_funding_transaction_evidence(headline, text):
            return False
        if _has_concrete_neutral_funding_headline(headline) and _has_non_vc_funding_signal(text):
            return False
        return not _is_foreign_startup_funding_noise(text)
    if "스팩" in text and "합병" in text:
        return True
    if _has_capital_market_signal(headline):
        return any(term.lower() in text.lower() for term in KOREAN_CONTEXT_TERMS)
    return False


def _has_startup_funding_signal(text: str) -> bool:
    lowered = text.lower()
    terms = [
        "투자유치",
        "투자 유치",
        "시드",
        "seed",
        "pre-a",
        "프리a",
        "프리 a",
        "series a",
        "series b",
        "series c",
        "series d",
        "series e",
        "시리즈a",
        "시리즈b",
        "시리즈c",
        "시리즈d",
        "시리즈e",
        "프리ipo",
        "프리 ipo",
        "자금조달",
        "자금 조달",
        "펀딩",
    ]
    if any(term in lowered for term in ["투자유치 지원", "투자 유치 지원", "투자지원", "투자 지원"]):
        return False
    return any(_keyword_in_text(lowered, term) for term in terms)


def _has_concrete_startup_funding_headline(title: str) -> bool:
    lowered = title.lower()
    if any(
        term in lowered
        for term in [
            "투자유치 지원",
            "투자 유치 지원",
            "투자유치 프로그램",
            "투자 유치 프로그램",
            "투자유치 경진대회",
            "투자 유치 경진대회",
        ]
    ):
        return False
    if any(term in lowered for term in ["투자유치", "투자 유치", "투자를 유치", "투자받", "투자를 받"]):
        return True
    if _has_concrete_neutral_funding_headline(title):
        return True
    round_terms = [
        "시드",
        "seed",
        "프리a",
        "프리 a",
        "pre-a",
        "시리즈a",
        "시리즈b",
        "시리즈c",
        "시리즈d",
        "시리즈e",
        "series a",
        "series b",
        "series c",
        "series d",
        "series e",
        "프리ipo",
        "프리 ipo",
        "pre-ipo",
    ]
    if not any(term in lowered for term in round_terms):
        return False
    return any(term in lowered for term in ["투자", "유치", "참여", "조달", "완료", "성공", "마무리"])


def _has_funding_transaction_evidence(title: str, text: str) -> bool:
    lowered_title = title.lower()
    round_terms = [
        "시드",
        "seed",
        "프리a",
        "프리 a",
        "pre-a",
        "시리즈a",
        "시리즈b",
        "시리즈c",
        "시리즈d",
        "시리즈e",
        "series a",
        "series b",
        "series c",
        "series d",
        "series e",
        "프리ipo",
        "프리 ipo",
        "pre-ipo",
    ]
    has_amount = bool(
        CONCRETE_DEAL_AMOUNT_RE.search(lowered_title)
        or re.search(r"(?:\$\s*\d|\d[\d,.]*\s*(?:usd|eur|gbp))", lowered_title, flags=re.IGNORECASE)
    )
    return has_amount or any(term in lowered_title for term in round_terms) or _has_vc_investor_signal(text)


def _has_concrete_neutral_funding_headline(title: str) -> bool:
    """Recognize neutral startup-style funding while excluding debt instruments."""

    lowered = title.lower()
    if not any(term in lowered for term in ["자금조달", "자금 조달", "펀딩"]):
        return False
    if _has_non_vc_funding_signal(lowered):
        return False
    return bool(
        CONCRETE_DEAL_AMOUNT_RE.search(lowered)
        and any(term in lowered for term in ["완료", "성공", "확보", "마감", "클로징"])
    )


def _has_non_vc_funding_signal(text: str) -> bool:
    return any(_keyword_in_text(text, term) for term in NON_VC_FUNDING_HEADLINE_TERMS)


def _has_vc_investor_signal(text: str) -> bool:
    return any(_keyword_in_text(text, term) for term in VC_INVESTOR_TERMS)


def _is_startup_partnership_or_business_noise(text: str) -> bool:
    lowered = text.lower()
    if _has_startup_funding_signal(text) or any(term in lowered for term in ["ipo", "기업공개", "상장예비심사", "스팩합병"]):
        return False
    noise_terms = [
        "생산 협의",
        "협의",
        "협력",
        "파트너십",
        "사업 본격화",
        "사업 확대",
        "브랜드 빌더",
        "파운드리",
        "투자유치 날개",
        "투자 유치 날개",
    ]
    return any(term in lowered for term in noise_terms)


def _is_overseas_ipo_noise(text: str) -> bool:
    lowered = text.lower()
    if not any(term.lower() in lowered for term in OVERSEAS_IPO_NOISE_TERMS):
        return False
    return any(term.lower() in lowered for term in ["ipo", "상장", "기업공개", "공모주"])


def _is_overseas_startup_valuation_noise(text: str) -> bool:
    lowered = text.lower()
    if not any(term.lower() in lowered for term in OVERSEAS_STARTUP_VALUATION_NOISE_TERMS):
        return False
    if any(term.lower() in lowered for term in KOREAN_CONTEXT_TERMS):
        return False
    return any(term.lower() in lowered for term in ["기업가치", "가치", "평가", "valuation"])


def _is_mature_company_capital_market_case(text: str) -> bool:
    lowered = text.lower()
    if _has_startup_funding_signal(text) or ("스팩" in text and "합병" in text):
        return False
    if not any(term.lower() in lowered for term in MATURE_COMPANY_CAPITAL_MARKET_TERMS):
        return False
    return any(term in text for term in ["매각", "지분", "IPO", "기업공개", "상장"])


def _has_strategic_investment_signal(text: str, title: str | None = None) -> bool:
    lowered = text.lower()
    headline = title or text
    headline_lowered = headline.lower()
    if _is_operational_investment_noise(text):
        return False
    if _is_ad_market_commentary_noise(text):
        return False
    if _is_board_change_noise(text):
        return False
    if _is_non_deal_event_noise(text):
        return False
    if _is_take_private_tender_offer(text):
        return False
    if _is_control_transfer_signal(text):
        return False
    if _is_startup_market_commentary_noise(text):
        return False
    if _has_vc_investor_signal(text) and _has_startup_funding_signal(text):
        return False
    title_terms = ["지분 투자", "추가 지분", "소수지분", "소수 지분"]
    if any(term.lower() in headline_lowered for term in title_terms):
        return True
    if "투자 확대" in headline_lowered:
        return any(
            term in headline_lowered
            for term in ("지분 투자", "지분투자", "추가 지분", "소수지분", "소수 지분")
        )
    if any(term.lower() in headline_lowered for term in ["추가투자", "추가 투자"]):
        has_named_recipient = bool(
            re.search(
                r"[가-힣A-Za-z0-9&.㈜]{2,40}(?:에|에게)\s+(?:\d[\d,.]*(?:조|억|만)?원?\s*)?추가\s*투자",
                headline,
                flags=re.IGNORECASE,
            )
        )
        has_equity_context = any(
            term in lowered
            for term in ["지분", "주주", "출자", "전략적 투자", "전략적투자"]
        )
        return has_named_recipient and has_equity_context
    if any(term.lower() in headline_lowered for term in ["1대 주주", "1대주주", "최대주주", "최대 주주"]):
        if any(term in lowered for term in ["개인", "오너", "2세", "3세", "4세", "승계", "상속"]):
            return False
        if any(term in headline_lowered for term in ["1대 주주 올라", "1대주주 올라", "최대주주로", "최대 주주로", "최대주주가 됐", "지위 확보", "등극"]):
            return True
        return _has_no_control_change_signal(text) or any(term in lowered for term in ["전략적 투자", "시리즈", "추가 투자", "추가투자", "지분 투자", "지분 취득", "주식 취득"])
    if "전략적 투자" in headline_lowered:
        return any(term in lowered for term in ["지분", "주주", "출자", "투자유치", "투자 유치", "시리즈", "1대 주주", "1대주주", "최대주주"])
    if _has_no_control_change_signal(text) and any(term in lowered for term in ["지분", "투자", "주주"]):
        return True
    return "전략적 투자자로 참여" in lowered


def _has_no_control_change_signal(text: str) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in NO_CONTROL_CHANGE_TERMS)


def _has_regulatory_deal_signal(text: str, title: str | None = None) -> bool:
    lowered = text.lower()
    headline = title or text
    headline_lowered = headline.lower()
    if _is_primary_naver_dunamu_regulatory_article(headline, text):
        return True
    if _is_regulatory_transaction_outcome_headline(headline):
        return True
    if "기업결합" in headline_lowered:
        return True
    if "공정위" in headline and any(
        term.lower() in headline_lowered for term in REGULATORY_DEAL_TERMS
    ):
        return True
    if _has_strong_transaction_signal(headline) and ("공정위" in text or "기업결합" in text):
        return True
    if "공정위" not in headline:
        return False
    return any(term.lower() in headline_lowered for term in REGULATORY_DEAL_TERMS)


def _is_regulatory_transaction_outcome_headline(title: str) -> bool:
    lowered = title.lower()
    if not _has_transaction_signal(title):
        return False
    if any(term in lowered for term in ("기업결합 승인", "기업결합 불허")):
        return True
    has_regulatory_actor = any(
        term in lowered
        for term in (
            "공정위",
            "경쟁당국",
            "규제당국",
            "집행위원회",
            "유럽연합",
            "eu",
            "ftc",
            "doj",
            "법무부",
        )
    )
    return has_regulatory_actor and any(
        term in lowered
        for term in ("조건부 승인", "인수 승인", "합병 승인", "승인", "불허")
    )


def _has_governance_signal(item: ClassifiedItem, text: str) -> bool:
    if _is_entertainment_story_noise(text):
        return False
    if _is_governance_noise(text):
        return False
    if any(term in text for term in EDITORIAL_TERMS):
        return False
    headline = item.item.title
    legal_milestone = is_material_legal_reform_event(
        item.item.title,
        item.item.raw_snippet,
    )
    concrete_action = is_concrete_corporate_governance_event(
        item.item.title,
        item.item.raw_snippet,
    )
    if (
        _is_editorial_governance_series(headline)
        and not _has_explicit_new_governance_action(headline)
        and not legal_milestone
    ):
        return False
    if legal_milestone:
        return True
    companies = extract_companies(item.item)
    meaningful_companies = [
        str(company)
        for company in companies
        if str(company) not in {"기업", "중소기업", "일본", "시장", "정부"}
    ]
    if not meaningful_companies:
        return False
    if _is_ownership_linked_executive_departure(item.item):
        return True
    if is_non_control_capital_restructuring(
        item.item.title,
        item.item.raw_snippet,
    ):
        return True
    return (
        concrete_action
        or any(_keyword_in_text(headline, term) for term in GOVERNANCE_TERMS)
    )


def _is_ownership_linked_executive_departure(item: NewsItem) -> bool:
    """Keep an actual departure linked to an active ownership transaction.

    A question about why a named executive resigned does not make the
    resignation itself speculative. Ordinary appointments and hypothetical
    departures remain outside this narrow governance signal.
    """
    subject = headline_personnel_change_subject(item.title)
    if not subject:
        return False
    lead = re.split(r"…|⋯|\.{3}", item.title, maxsplit=1)[0]
    departure = re.search(r"사임|사퇴|퇴임|해임", lead)
    if not departure:
        return False
    suffix = lead[departure.end():]
    if (
        re.search(r"과거|지난해|작년|재작년|\d{4}년|\d+\s*년\s*전|회고", lead)
        or "?" in lead or "？" in lead
        or re.match(r"\s*(?:(?:을|를)\s*)?(?:가능성|설|전망|검토|예정|요구|압박|"
                    r"촉구|부인|사실\s*무근|하나|할까|할지|인지|할\s*수|할\s*경우|한다면|"
                    r"하지\s*않|안\s*(?:해|한다|했다))", suffix)
    ):
        return False
    if not re.search(
        r"(?:지분|최대\s*주주|대주주|경영권).{0,18}(?:매각|양도|인수|변경|갈등)",
        item.title,
    ):
        return False
    if subject not in item.raw_snippet:
        return False
    for clause in re.split(r"(?<=[.!?。])\s+|\s+\|\s+", item.raw_snippet):
        if re.search(r"과거|지난해|작년|재작년|\d+\s*년\s*전", clause):
            continue
        if re.search(
            r"(?:지분|경영권).{0,40}(?:매각|양도|인수).{0,15}(?:추진|진행|논의)|"
            r"(?:최대\s*주주|대주주).{0,35}(?:변경|매각\s*추진)",
            clause,
        ):
            return True
    return False


def _is_editorial_governance_series(title: str) -> bool:
    lowered = title.lower()
    return bool(
        re.search(
            r"^\s*\[\s*(?:기업인사이트(?:\s*\d+)?|기자수첩|위기의\s*기업|"
            r"김동선의\s*뉴한화|김동선\s*독립경영|핀포인트|"
            r"공익과\s*사익\s*경계선(?:\s*[-–—]\s*[^\]]+)?)"
            r"(?:\s*[①-⑳0-9]+)?\s*\]",
            lowered,
        )
    )


def _has_explicit_new_governance_action(title: str) -> bool:
    """Require a dated-looking outcome, not a retrospective governance noun."""

    lowered = title.lower()
    patterns = (
        r"최대주주\s*(?:변경|교체)\s*(?:결정|확정|공시|완료|됐다|되었다)",
        r"(?:지분|주식).{0,30}(?:양도|매각|증여|상속)\s*"
        r"(?:결정|계약|체결|공시|완료|했다|됐다|되었다)",
        r"(?:회장|대표이사)\s*(?:선임|취임)\s*"
        r"(?:결정|확정|공시|완료|했다|됐다|되었다)?",
        r"주주제안\s*(?:제출|상정|가결)",
        r"(?:상법|자본시장법).{0,30}(?:확정|의결|공포|시행)",
    )
    return any(re.search(pattern, lowered) for pattern in patterns)


def _has_failed_deal_signal(text: str) -> bool:
    lowered = text.lower()
    failure_text = _without_negated_cancellation_claims(lowered)
    # A target's halted operations do not mean its acquisition was cancelled.
    # Keep independent deal-failure wording elsewhere in the sentence.
    failure_text = re.sub(
        r"(?:영업|생산|조업|운영|서비스)(?:이|가|을|를|의)?\s*"
        r"(?:(?:전면|일시(?:적(?:으로)?)?|사실상)\s*)?(?:중단|정지|멈춤)",
        "", failure_text,
    )
    if has_only_background_failure(failure_text) or has_only_conditional_failure(failure_text):
        return False
    if transaction_claim_context(failure_text) == "requested":
        return False
    if _has_unambiguous_failure_outcome(failure_text):
        return True
    if _is_uncertain_failure_reference(failure_text):
        return False
    if _is_transaction_opposition_or_withdrawal_demand(failure_text):
        return _has_unambiguous_failure_outcome(failure_text)
    # "실패하면" and an unsuccessful business strategy are not deal outcomes.
    if "실패" in failure_text and not any(term in failure_text for term in FAILED_DEAL_TERMS if term != "실패"):
        return failure_is_transaction_outcome(failure_text)
    return any(term in failure_text for term in FAILED_DEAL_TERMS)


def _has_named_preferred_negotiation_progress(title: str) -> bool:
    headline = headline_primary_transaction_clause(title)
    match = re.fullmatch(
        r"(?P<target>[가-힣A-Za-z0-9&.]{2,30})(?:은|는)\s+"
        r"(?P<bidder>[가-힣A-Za-z0-9&.]{2,30})\s+"
        r"우선\s*협상\s*(?:속도|진행|본격화)(?:를?\s*(?:낸다|높인다))?",
        headline.strip(),
    )
    if not match or headline_primary_transaction_target(headline) != match["target"]:
        return False
    generic = {"회사", "기업", "업체", "사용자", "구직자", "취업자", "노조", "노사", "근로자", "협상", "정부"}
    return all(
        name not in generic and is_plausible_transaction_entity(name, title=headline)
        for name in (match["target"], match["bidder"])
    )


def _has_current_preferred_bidder_milestone(title: str, snippet: str = "") -> bool:
    """Keep a live preferred-bidder result above historical failed attempts."""

    if has_current_contract_headline(title):
        return False
    if is_current_property_acquisition_announcement(title):
        return False
    headline = re.sub(r"\s+", " ", str(title or "")).strip().lower()
    if (
        "우선협상대상자 지정기간" in headline
        and any(term in headline for term in ("연장", "재연장", "변경"))
    ):
        return False
    text = re.sub(
        r"\s+",
        " ",
        f"{title} {snippet}",
    ).strip().lower()
    selection_mentions = list(
        re.finditer(
            r"(?:우선협상대상자|우선협상자|우협)(?:로|에)?\s*"
            r"(?:선정|낙점|지정)(?:됐|되|했다|확정)?",
            text,
        )
    )
    current_selection = False
    for mention in selection_mentions:
        if transaction_claim_context(text, mention.start(), mention.end()) != "current":
            continue
        prefix = re.split(r"[.!?。;…\n]", text[:mention.start()])[-1][-64:]
        suffix = text[mention.end():mention.end() + 24]
        if re.search(r"지난해|작년|재작년|과거|종전|당초|당시|예전", prefix):
            continue
        if re.match(r"\s*(?:당시|때|됐던|되었던|던|된\s*바)", suffix):
            continue
        current_selection = True
        break
    if not current_selection:
        return False
    if re.search(
        r"(?:우선협상대상자|우선협상자|우협).{0,18}"
        r"(?:선정|낙점|지정).{0,8}"
        r"(?:가능성|전망|관측|예상|유력|후보|여부|될까|되나)",
        text,
    ) or re.search(
        r"(?:새\s*주인|새주인)(?:에|으로).{2,40}"
        r"(?:가능성|전망|관측|예상|유력|후보|될까|되나)",
        headline,
    ):
        return False
    if any(
        term in headline
        for term in (
            "새 주인 찾기",
            "새주인 찾기",
            "새 주인 될까",
            "새주인 될까",
            "새 주인 되나",
            "새주인 되나",
            "새 주인 후보",
            "새주인 후보",
        )
    ):
        return False

    clauses = [
        clause.strip()
        for clause in re.split(r"(?<=[.!?])\s+|[。;]", text)
        if clause.strip()
    ]
    historical_markers = (
        "과거",
        "이전",
        "앞선",
        "종전",
        "그동안",
        "여섯 차례",
        "수차례",
        "6전7기",
    )
    current_evidence = " ".join(
        clause
        for clause in clauses
        if not (
            _has_failed_deal_signal(clause)
            and (
                any(marker in clause for marker in historical_markers)
                or bool(re.search(r"\d+\s*차례", clause))
            )
        )
    )
    if _has_failed_deal_signal(current_evidence):
        return False
    if re.search(
        r"(?:우선협상대상자|우선협상자|우협).{0,16}"
        r"(?:지위\s*)?(?:반납|포기|철회)|협상\s*결렬",
        current_evidence,
    ):
        return False
    return True


def _has_unambiguous_failure_outcome(text: str) -> bool:
    lowered = _without_negated_cancellation_claims(text.lower())
    if contract_failure_state(lowered) == "failed":
        return True
    patterns = (
        r"(?:철회|취소)\s*(?:결정|확정)"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        r"(?:철회|취소)\s*(?:하기로|했다|됐다|되었다)",
        r"(?:거래|계약)\s*취소"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        r"(?:매각|인수|합병|거래|절차)\s*중단"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        r"무산\s*(?:됐다|되었다|확정)",
        r"협상\s*결렬",
    )
    return any(re.search(pattern, lowered) for pattern in patterns)


def _without_negated_cancellation_claims(text: str) -> str:
    """Remove a denial of a cancellation rumor, not a real cancellation.

    The remaining text is still evaluated for an independent terminal outcome,
    so ``계약 취소설은 부인했지만 계약 취소 결정`` remains failed.
    """

    return re.sub(
        r"(?:거래|계약)\s*(?:취소|철회|중단)\s*"
        r"(?:(?:설|보도|주장)\s*)?(?:은|는|이|가|을|를)?\s*"
        r"(?:부인(?:했(?:다|으며|지만)?|해|하며|한다)?|"
        r"사실무근(?:이(?:다|라고)?|이라고)?|"
        r"사실이\s*아니(?:다|라고)?|아니라고(?:\s*밝혔(?:다)?)?)",
        " ",
        text,
        flags=re.IGNORECASE,
    )


def _is_uncertain_failure_reference(text: str) -> bool:
    lowered = text.lower()
    if has_only_conditional_failure(text):
        return True
    contract_state = contract_failure_state(lowered)
    if contract_state == "failed":
        return False
    if re.search(
        r"(?:(?:결국|끝내|최종|공식).{0,12})?무산\s*"
        r"(?:됐다|되었다|확정(?:됐다|되었다)?|결정(?:됐다|되었다|했다)?)"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        lowered,
    ):
        return False
    if re.search(
        r"(?:철회|취소|중단)\s*(?:결정|확정)\s*"
        r"(?:여부|할지|하나|가능성|검토|논의|[?？])",
        lowered,
    ):
        return True
    if re.search(
        r"(?:철회|취소|중단)\s*"
        r"(?:결정(?:했다|됐다|되었다|해|으로)?|확정(?:됐다|되었다)?|"
        r"발표|했다|됐다|되었다|하기로)"
        r"(?!\s*(?:여부|할지|하나|가능성|검토|논의|[?？]))",
        lowered,
    ):
        return False
    if re.search(
        r"무산\s*(?:되나|될까|되나\?|될까\?|가능성|우려|위기|"
        r"여부|전망|관측|시나리오|설|[?？]|"
        r"될\s*(?:가능성|우려|위기|수도|전망|관측)|"
        r"될\s*수\s*(?:있|도)|될지도)",
        lowered,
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
            lowered,
        )
    )


def _is_transaction_opposition_or_withdrawal_demand(text: str) -> bool:
    """Recognize demands and conditional threats without changing deal status."""

    lowered = text.lower()
    if not any(term in lowered for term in ("매각", "인수", "합병", "거래", "m&a")):
        return False
    direct_demand = bool(
        re.search(
            r"(?:철회|중단|백지화)(?:를|을)?\s*(?:즉각\s*|재차\s*)?"
            r"(?:하라|해야|돼야|되어야|촉구|요구|요청|주장)",
            lowered,
        )
    )
    conditional_threat = bool(
        re.search(
            r"(?:매각|인수|합병|거래)\s*강행\s*시.{0,40}"
            r"(?:취소|철회|불사|대응|반대)",
            lowered,
        )
    )
    public_opposition = (
        any(
            term in lowered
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
            term in lowered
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
    return direct_demand or conditional_threat or public_opposition


def _is_current_sale_with_background_failure(title: str) -> bool:
    if is_current_sale_after_prior_acquisition_cancellation(title):
        return True
    lowered = title.lower()
    series_match = re.match(
        r"^\s*\[(?P<label>[^\]]*(?:매각|인수|합병)[^\]]*)\]",
        title,
    )
    if not series_match:
        return False

    label = series_match.group("label").lower()
    specific_label = re.sub(
        r"(?:매각|인수|합병|현장|분석|진단|이슈|포커스|기획|뉴스|동상이몽)",
        "",
        label,
    )
    specific_label = re.sub(r"[^가-힣a-z0-9]", "", specific_label)
    if len(specific_label) < 2:
        return False

    failure_match = re.search(
        r"(?P<subject>[가-힣a-z0-9&.]{2,30})\s*"
        r"(?:인수|매각|합병).{0,20}(?:무산|실패|철회)"
        r"(?:.{0,10}(?:탓|영향|여파|때문)\s*[?？]?|\s*(?:\.{3}|…)\s*)$",
        lowered,
    )
    if not failure_match:
        return False
    failed_subject = re.sub(
        r"[^가-힣a-z0-9]",
        "",
        failure_match.group("subject"),
    )
    return bool(
        failed_subject
        and failed_subject not in specific_label
        and specific_label not in failed_subject
    )


def _is_historical_failure_then_current_completion(title: str) -> bool:
    """Recognize an old failed attempt followed by an explicit current close."""

    lowered = title.lower()
    historical_failure = re.search(
        r"(?:과거|지난해|앞서|이전|한때|종전).{0,35}"
        r"(?:무산|불발|실패|철회|결렬)",
        lowered,
    )
    if not historical_failure:
        return False

    completion = re.search(
        r"(?:인수 완료|합병 완료|매각 완료|거래 종결|잔금 완납|대금 완납)",
        lowered[historical_failure.end() :],
    )
    if not completion:
        return False
    completion_start = historical_failure.end() + completion.start()
    completion_end = historical_failure.end() + completion.end()
    bridge = lowered[historical_failure.end() : completion_start]
    if not any(
        term in bridge
        for term in ("딛고", "끝에", "후", "이후", "재추진해", "재추진 끝에")
    ):
        return False

    completion_context = lowered[max(0, completion_start - 8) : completion_end + 12]
    if any(
        term in completion_context
        for term in ("완료 예정", "완료 계획", "완료 목표", "완료 전망", "완료 가능성", "완료 임박", "완료 앞두고")
    ):
        return False

    trailing = lowered[completion_end:]
    if re.search(
        r"(?:계약|거래|인수|매각|합병|협상|절차)?\s*"
        r"(?:취소|철회|무산|결렬|중단)"
        r"(?:\s*(?:결정|확정|발표|됐다|되었다|했다|하기로))?",
        trailing,
    ):
        return False
    return True


def _is_deal_denial(text: str) -> bool:
    lowered = text.lower()
    if not any(term in lowered for term in ["매각", "인수", "합병", "m&a", "지분"]):
        return False
    # ``목적이 아니다`` qualifies why a transaction is being pursued; it
    # does not deny that the acquisition or sale exists.
    if re.search(
        r"(?:목적|의도|취지)(?:이|은|는)?\s*(?:아니다|아냐|아니라고)",
        lowered,
    ):
        lowered = re.sub(
            r"(?:목적|의도|취지)(?:이|은|는)?\s*(?:아니다|아냐|아니라고)",
            "",
            lowered,
        )
    specific_terms = [term for term in DEAL_DENIAL_TERMS if term != "아니다"]
    if any(term in lowered for term in specific_terms):
        return True
    return bool(
        re.search(
            r"(?:매각|인수|합병|m&a|지분\s*투자)"
            r"(?:은|는|이|가)?\s*(?:아니다|아냐)",
            lowered,
        )
    )


def _deal_disclaimer_status(text: str) -> str | None:
    """Classify a company response without treating it as a failed deal.

    ``확정된 바 없다`` commonly accompanies an acknowledged review and means
    only that no final decision exists.  Stronger language such as
    ``검토한 바 없다`` or ``사실무근`` denies the reported process itself.
    Both remain useful rumor/status coverage, but neither is cancellation.
    """

    lowered = str(text or "").lower()
    if not _is_deal_denial(lowered):
        return None
    if _has_unambiguous_failure_outcome(lowered):
        return None
    unconfirmed_terms = (
        "확정된 것 없다",
        "확정된 바 없다",
        "결정된 것 없다",
        "결정된 바 없다",
        "구체적으로 정해진 바 없다",
    )
    if any(term in lowered for term in unconfirmed_terms):
        return "unconfirmed"
    return "denied"


def _deal_disclaimer_label(text: str) -> str:
    return "미확정" if _deal_disclaimer_status(text) == "unconfirmed" else "부인"


def _is_control_transfer_signal(text: str) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in CONTROL_TRANSFER_TERMS)


def _is_unqualified_control_transaction_headline(title: str) -> bool:
    """Recognize only affirmative control-transfer outcomes."""

    if is_tentative_transaction_milestone(title):
        return False
    lowered = title.lower()
    return bool(
        re.search(
            r"경영권\s*(?:을\s*)?(?:인수|매각)\s*"
            r"(?:완료|확정|결정|계약|체결|성사|종결|"
            r"했다|하였다|해냈다|됐다|되었다)",
            lowered,
        )
    )


def _is_take_private_tender_offer(text: str) -> bool:
    lowered = text.lower()
    has_tender_offer = "공개매수" in lowered
    has_delisting = any(
        term in lowered
        for term in (
            "자진상폐",
            "자진 상폐",
            "자진 상장폐지",
            "상장폐지",
            "상폐",
            "잔여 지분",
            "잔여지분",
        )
    )
    if not has_delisting:
        return False
    if not has_tender_offer:
        has_threshold_hurdle = bool(
            re.search(r"\d{1,3}(?:\.\d+)?\s*%", lowered)
            and any(
                term in lowered
                for term in ("벽", "부딪", "문턱", "실패", "제동", "반발")
            )
        )
        # The current Gavia follow-up is a known continuation of Macquarie's
        # tender offer even though this one headline omits "공개매수".
        # Do not generalize percentage + delisting language: it also appears
        # in ordinary exchange delisting and restructuring coverage.
        if not (
            has_threshold_hurdle
            and "가비아" in lowered
            and "맥쿼리" in lowered
        ):
            return False

    # A policy explainer can mention tender offers and delisting together
    # without describing a company transaction. Keep those generic articles
    # out unless the same current-event evidence states an actual process,
    # dispute, or outcome.
    generic_frame = any(
        term in lowered
        for term in (
            "제도 개선",
            "제도개선",
            "법 개정",
            "법개정",
            "쟁점",
            "해설",
            "일반론",
            "도입 필요",
            "개선 필요",
        )
    )
    current_process = any(
        term in lowered
        for term in (
            "추진",
            "착수",
            "개시",
            "진행",
            "실시",
            "신고",
            "청약",
            "확보",
            "성공",
            "실패",
            "무산",
            "중단",
            "철회",
            "제동",
            "반발",
            "진정",
            "촉구",
            "벽",
            "부딪",
        )
    )
    return not generic_frame or current_process


def _is_specific_contract_rumor_headline(title: str) -> bool:
    """Return whether the headline reports a concrete transaction contract rumor."""

    lowered = title.lower()
    return bool(
        re.search(
            r"(?:본계약|인수\s*계약|매각\s*계약|합병\s*계약|"
            r"주식양수도\s*계약)\s*설",
            lowered,
        )
        and any(
            term in lowered
            for term in ("인수", "매각", "합병", "경영권", "지분", "주식양수도")
        )
    )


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
        "산업 뉴스브리핑",
        "챗GPT 전용 앱",
        "앱 출시",
        "제품 검색",
        "제품 출시",
        "신입사원 강회장",
        "신입사원강회장",
        "리그테이블",
        "주관사 순위",
        "KDDX",
        "차기 구축함",
        "디벨로퍼",
        "성수4지구",
        "한남2",
        "정비사업",
        "도시정비",
        "시공권",
        "시공사",
        "표준계약서",
        "적용 방법",
        "M&A 나침반",
        "대표 합류",
        "임원 영입",
    }
    text = f"{item.item.title} {item.item.raw_snippet}"
    matched_noise_tags = {tag for tag in item.tags if tag in noise_terms}
    if (
        item.event_type == EVENT_MNA
        and _has_current_transaction_outcome_headline(item.item.title)
    ):
        # Search snippets routinely append capital-raising, labour or vendor
        # background from another paragraph.  Those words remain exclusions
        # when they are in the headline, but must not erase a concrete current
        # M&A milestone stated by the headline itself.
        lowered_title = item.item.title.lower()
        lowered_snippet = item.item.raw_snippet.lower()
        matched_noise_tags.difference_update(
            tag
            for tag in SNIPPET_BACKGROUND_NOISE_TERMS
            if tag in lowered_snippet and tag not in lowered_title
        )
    if not _is_transition_committee_noise(text):
        matched_noise_tags.difference_update(
            {"인수위원장", "인수위원회", "대통령직인수위원회", "도지사 인수위", "시장직 인수위", "당선인 인수위"}
        )
    if _is_current_transaction_litigation_outcome(item.item.title):
        matched_noise_tags.discard("소송")
    explicit_vc_financing_form = (
        item.stage == STARTUP_VC_STAGE
        and bool(matched_noise_tags)
        and matched_noise_tags <= {"유증", "유상증자"}
        and _has_concrete_startup_funding_headline(item.item.title)
    )
    return (
        (bool(matched_noise_tags) and not explicit_vc_financing_form)
        or any(term in text for term in BRIEFING_NOISE_TERMS)
        or _is_entertainment_story_noise(text)
        or _is_ad_market_commentary_noise(text)
        or _is_non_deal_event_noise(text)
        or _is_board_change_noise(text)
        or _is_startup_profile_or_personnel_noise(text)
    )


def _is_non_ma_facility_or_operator_selection(title: str, text: str) -> bool:
    """Exclude preferred-bidder selections for facilities and operators.

    A hospital, development project, operator, or service provider can have a
    preferred bidder without any company, business, or equity changing hands.
    Only an explicit transfer in the headline can override this exclusion.
    """

    lowered_title = title.lower()
    lowered_text = text.lower()
    selection_terms = [
        "우선협상대상자",
        "우선협상 대상자",
        "우선협상자",
        "운영기관 선정",
        "운영 기관 선정",
        "사업자 선정",
        "사업자선정",
        "수탁기관 선정",
        "시공사 선정",
    ]
    if not any(term in lowered_title for term in selection_terms):
        return False

    non_transfer_project_terms = [
        "종합병원",
        "병원 건립",
        "병원 운영",
        "의료기관",
        "개원",
        "운영기관",
        "운영 기관",
        "수탁기관",
        "수탁 기관",
        "시공사",
        "건설사업",
        "개발사업",
        "개발 사업",
    ]
    if not any(term in lowered_text for term in non_transfer_project_terms):
        return False

    explicit_transfer_terms = [
        "경영권 인수",
        "경영권 매각",
        "지분 인수",
        "지분 매각",
        "주식양수도",
        "영업양수",
        "영업양도",
        "회사 인수",
        "회사 매각",
        "법인 인수",
        "법인 매각",
        "병원 인수",
        "의료기관 인수",
    ]
    has_explicit_merger = "합병" in lowered_title.replace("종합병원", "")
    return not (
        any(term in lowered_title for term in explicit_transfer_terms)
        or has_explicit_merger
    )


def _is_non_equity_debt_transaction(title: str) -> bool:
    """Exclude bond purchases and debt tender offers from M&A.

    The Korean word ``인수`` is also used when an underwriter or investor
    purchases bonds.  Requiring the debt instrument to appear in the headline
    prevents an old bond reference in a search snippet from suppressing a
    current corporate acquisition.
    """

    lowered = title.lower()
    if _is_new_convertible_equity_investment_headline(lowered):
        return False
    # "채권단" is a creditor group, not the bond instrument itself.
    debt_text = lowered.replace("채권단", "").replace("채권은행", "")
    debt_instrument_terms = [
        "김치본드",
        "외화채",
        "회사채",
        "무보증사채",
        "사모사채",
        "공모사채",
        "국채",
        "장기채",
        "단기채",
        "지방채",
        "금융채",
        "은행채",
        "후순위채",
        "영구채",
        "전환사채",
        "교환사채",
        "신주인수권부사채",
        "신종자본증권",
        "채무증권",
        "채권",
    ]
    if not any(term in debt_text for term in debt_instrument_terms):
        instrument_match = re.search(r"(?<![a-z0-9])(?:cb|eb)(?![a-z0-9])", debt_text)
        if not instrument_match:
            return False
    else:
        instrument_match = None

    debt_positions = [
        position
        for term in debt_instrument_terms
        if (position := debt_text.find(term)) >= 0
    ]
    if instrument_match:
        debt_positions.append(instrument_match.start())
    first_debt_position = min(debt_positions)
    company_acquisition_positions = [
        debt_text.find(term)
        for term in [
            "인수 계약",
            "인수계약",
            "인수 완료",
            "인수 결정",
            "인수 본계약",
            "인수 거래 종결",
        ]
        if debt_text.find(term) >= 0
    ]
    if company_acquisition_positions and min(company_acquisition_positions) < first_debt_position:
        return False

    # A headline that clearly describes shares, control, or a business transfer
    # remains an M&A item even when financing instruments are also discussed.
    equity_or_business_transfer_terms = [
        "보통주",
        "우선주",
        "주식 인수",
        "주식 공개매수",
        "지분 공개매수",
        "지분 인수",
        "지분 매각",
        "주식양수도",
        "경영권",
        "최대주주",
        "영업양수",
        "영업양도",
        "회사 매각",
        "사업부 매각",
        "합병",
        "자진상폐",
        "자진 상폐",
        "상장폐지",
    ]
    if any(term in lowered for term in equity_or_business_transfer_terms):
        return False

    # Debt issuance may finance a separately named acquisition; in that case
    # the acquisition remains the event rather than the security issuance.
    if re.search(
        r"(?:회사채|무보증사채|사모사채|공모사채|외화채|채권|채무증권)"
        r".{0,12}(?:발행|조달).{0,25}(?:인수|매각|합병)\s*"
        r"(?:추진|계약|완료|결정)",
        debt_text,
    ):
        return False

    debt_action_terms = ["인수", "공개매수", "매입", "매수", "매각", "처분", "상환", "조기상환", "발행"]
    return any(term in debt_text for term in debt_action_terms)


def _is_new_convertible_equity_investment_headline(title: str) -> bool:
    """Keep a new convertible purchase that immediately produces equity."""

    lowered = title.lower()
    has_convertible = bool(
        re.search(
            r"(?:전환사채|(?<![a-z0-9])cb(?![a-z0-9]))",
            lowered,
            flags=re.IGNORECASE,
        )
    )
    has_new_purchase = any(
        term in lowered
        for term in ("신규", "인수", "매입", "취득", "납입")
    )
    has_conversion = any(
        term in lowered
        for term in (
            "주식 전환",
            "주식으로 전환",
            "전환해",
            "전환하여",
            "전환 후",
        )
    )
    has_equity_outcome = any(
        term in lowered
        for term in ("지분", "주식", "의결권")
    )
    return (
        has_convertible
        and has_new_purchase
        and has_conversion
        and has_equity_outcome
    )


def _is_profile_or_post_transaction_analysis_noise(
    title: str,
    context: str = "",
) -> bool:
    """Exclude profiles and retrospective analysis without a current event."""

    lowered = title.lower()
    compact = re.sub(r"\s+", " ", lowered).strip()

    if (
        is_samsung_sdi_display_stake_sale_title(title)
        and not is_active_samsung_sdi_display_stake_sale(title, context)
    ):
        return True
    if _is_new_owner_post_deal_series(title):
        return True
    if _is_broker_research_without_current_deal(title, context):
        return True

    if re.search(r"^\s*\[\s*who\s+is\b", lowered):
        return True

    if (
        re.search(
            r"(?:인수한|인수했던|인수\s*후|인수\s*이후).{0,60}"
            r"(?:(?:모델|제품|서비스|기술)\s*)?공급\s*중단",
            compact,
        )
        and not re.search(
            r"(?:인수|매각|합병|거래|계약|절차|협상)\s*"
            r"(?:중단|철회|취소|결렬|무산)",
            compact,
        )
    ):
        # The acquisition is an adjectival historical clause; the current
        # event is an operating supplier stopping service to the acquired
        # company, not the acquisition itself being terminated.
        return True

    if any(term in compact for term in ["스팩 합병 그 후", "스팩합병 그 후", "spac 합병 그 후"]):
        return any(
            term in compact
            for term in ["실적", "주가", "반등", "괴리", "성과", "전망", "과제", "부진", "회복"]
        )

    if (
        "ipo" in compact
        and "상장 이후" in compact
        and any(term in compact for term in ["경영권 리스크", "경영권 우려", "경영권 불안", "최대주주 지분"])
    ):
        return True

    if (
        any(
            term in compact
            for term in (
                "연임 시험대",
                "리더십 시험대",
                "임기 막판",
                "취임 1년",
                "연임 향방",
            )
        )
        and any(term in compact for term in ("m&a", "인수", "매각", "합병"))
        and not any(
            term in compact
            for term in (
                "계약 체결",
                "인수 계약",
                "매각 계약",
                "인수 완료",
                "매각 완료",
                "우선협상대상자",
                "본입찰",
                "예비입찰",
                "실사 착수",
                "실사 돌입",
                "인수 추진",
                "매각 추진",
            )
        )
    ):
        return True

    if "승계" in compact and "m&a" in compact:
        if _is_specific_succession_ma_contract(title):
            return False
        policy_or_tax_terms = [
            "과세",
            "세금",
            "세제",
            "정책",
            "제도",
            "입법",
            "법안",
            "매각 주저",
        ]
        if any(term in compact for term in policy_or_tax_terms):
            return True

    if (
        any(term in compact for term in ["세금 덫", "세금덫", "과세 논란"])
        and any(term in compact for term in ["오너일가", "무상증자", "배당"])
        and not _has_current_transaction_outcome_headline(title)
    ):
        return True

    return False


def _has_explicit_current_deal_action(title: str) -> bool:
    """Return true only for a concrete action newly asserted by the headline.

    This guard is deliberately narrower than a generic transaction-keyword
    check. In particular, a broker can refer to an already completed
    ``최대주주 변경`` and a follow-up can say ``인수 계약기간`` without either
    article announcing a new ownership event.
    """

    lowered = title.lower()
    lowered = re.sub(
        r"(?:인수|매각|합병)\s*계약\s*(?:기간|기한)",
        "계약기간",
        lowered,
    )
    current_terms = (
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
    return any(term in lowered for term in current_terms) or bool(
        re.search(
            r"(?:인수|매각|합병)\s*(?:을|를)?\s*(?:추진|착수|결정|완료)",
            lowered,
        )
    )


def _is_new_owner_post_deal_series(title: str) -> bool:
    """Recognize ``새주인 맞은`` operating reviews as post-deal analysis."""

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
    """Reject broker research that merely models an earlier ownership change."""

    if is_samsung_sdi_display_stake_sale_title(title):
        return not is_active_samsung_sdi_display_stake_sale(title, context)
    compact = re.sub(r"\s+", " ", title.lower()).strip()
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
    analysis_terms = (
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
    return any(term in compact for term in analysis_terms)


def _is_editorial_series_without_current_transaction(title: str) -> bool:
    """Exclude numbered feature-series headlines that only recap an old deal."""

    if not re.match(
        r"^\s*\[[^\]]+\]\s*(?:[①-⑳]|\d+[.)])",
        title,
    ):
        return False
    stripped = re.sub(r"^\s*\[[^\]]+\]\s*", "", title)
    stripped = re.sub(r"^(?:[①-⑳]|\d+[.)])\s*", "", stripped)
    return not bool(
        re.search(
            r"(?:인수|매각|합병|공개매수|주식양수도|영업양수|영업양도)"
            r".{0,20}(?:결정|계약|체결|추진|착수|입찰|협상|완료|종결|"
            r"승인|신청|철회|취소|무산|매각|인수)"
            r"|(?:결정|계약|체결|추진|착수|입찰|협상|완료|종결|승인|"
            r"신청|철회|취소|무산).{0,20}"
            r"(?:인수|매각|합병|공개매수|주식양수도|영업양수|영업양도)",
            stripped,
            flags=re.IGNORECASE,
        )
    )


def _is_secondary_share_sale_analysis_noise(title: str) -> bool:
    """Exclude valuation features about a small secondary-share disposal.

    A partial secondary sale can be useful in an investment-market digest, but
    it is not an M&A control event by itself. Keep it only when the headline
    also states a control change or a concrete sale-process milestone.
    """

    lowered = title.lower()
    if not re.search(r"구주\s*매각", lowered):
        return False
    if not any(
        term in lowered
        for term in (
            "몸값",
            "기업가치",
            "가치 평가",
            "밸류",
            "몇 배",
            "속사정",
            "ib탈탈털기",
        )
    ):
        return False
    return not any(
        term in lowered
        for term in (
            "경영권",
            "최대주주 변경",
            "최대주주변경",
            "지분 전량",
            "구주 전량",
            "주식양수도계약",
            "주식 양수도 계약",
            "우선협상",
            "본입찰",
            "계약 체결",
            "매각 추진",
        )
    )


def _is_personal_holder_stake_sale_analysis_noise(title: str) -> bool:
    """Exclude commentary on an executive's partial holding disposal."""

    lowered = title.lower()
    if "지분 매각" not in lowered:
        return False
    if not re.search(
        r"[가-힣a-z0-9&·]{2,20}\s*(?:회장|부회장|대표|사장|오너)",
        lowered,
    ):
        return False
    if not any(
        term in lowered
        for term in ("속사정", "왜", "이유", "셈법", "주목", "밸류업 외치")
    ):
        return False
    return not any(
        term in lowered
        for term in (
            "경영권",
            "최대주주 변경",
            "최대주주변경",
            "지분 전량",
            "주식양수도계약",
            "주식 양수도 계약",
            "공개매각",
            "우선협상",
            "본입찰",
            "인수",
        )
    )


def _is_repackaged_historical_transaction(
    item: NewsItem,
    classified: ClassifiedItem,
) -> bool:
    """Drop a newly published analysis that merely restates an old deal.

    Article time and transaction time are different.  This deliberately
    requires all three signals—an analytical headline, retrospective wording,
    and a transaction date at least two weeks old—so delayed first reports and
    genuine updates continue to fail open.
    """

    if (
        item.origin == "dart"
        or item.published_at is None
        or classified.event_type
        not in {EVENT_MNA, EVENT_MINORITY_EQUITY, EVENT_STARTUP_FUNDING}
    ):
        return False
    lowered_title = item.title.lower()
    if any(
        term in lowered_title
        for term in (
            "추가 취득",
            "추가 투자",
            "증액",
            "변경 결정",
            "계약 변경",
            "일정 변경",
            "최대주주 변경",
        )
    ):
        return False
    analytical_frame = (
        "?" in lowered_title
        or "？" in lowered_title
        or any(
            term in lowered_title
            for term in (
                "흔드나",
                "시너지",
                "영향은",
                "전망은",
                "판도",
                "주목",
                "셈법",
                "의미는",
                "왜 ",
                "기대감",
            )
        )
    )
    if not analytical_frame:
        return False

    evidence = str(
        item.metadata.get("event_background_snippet")
        or item.metadata.get("event_evidence_snippet")
        or current_event_evidence_text(item).removeprefix(item.title).strip()
    )
    event_date = _retrospective_transaction_date(
        evidence,
        item.published_at,
    )
    if event_date is None:
        return False
    item.metadata["event_occurred_at"] = event_date.isoformat()
    published_date = item.published_at.astimezone(
        timezone(timedelta(hours=9))
    ).date()
    return event_date <= published_date - timedelta(days=14)


def _retrospective_transaction_date(
    text: str,
    published_at: datetime,
) -> date | None:
    published_date = published_at.astimezone(
        timezone(timedelta(hours=9))
    ).date()
    for clause in re.split(r"(?<=[.!?])\s+|[。]", text):
        lowered = clause.lower()
        if not any(term in lowered for term in ("지난", "앞서", "당시", "이미")):
            continue
        if not re.search(
            r"(?:인수|매각|합병|지분|주식|투자|취득|계약|공개매수)",
            lowered,
        ):
            continue
        full_date = re.search(
            r"(20\d{2})\s*[년./-]\s*(\d{1,2})\s*[월./-]\s*"
            r"(\d{1,2})\s*일?",
            lowered,
        )
        if full_date:
            try:
                return date(
                    int(full_date.group(1)),
                    int(full_date.group(2)),
                    int(full_date.group(3)),
                )
            except ValueError:
                continue
        relative_date = re.search(
            r"지난\s*(\d{1,2})\s*월(?:\s*(\d{1,2})\s*일)?",
            lowered,
        )
        if relative_date:
            month = int(relative_date.group(1))
            day = int(relative_date.group(2) or 1)
            year = published_date.year
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            if candidate > published_date:
                candidate = date(year - 1, month, day)
            return candidate
    return None


def _is_specific_succession_ma_contract(title: str) -> bool:
    """Recognize a named succession transaction, not general tax advice."""

    lowered = title.lower()
    if "승계" not in lowered or "m&a" not in lowered or "계약" not in lowered:
        return False
    if any(marker in lowered for marker in ["[deal]", "[딜]"]):
        return True
    return "계약 체결" in lowered and bool(
        re.search(r"[가-힣a-z0-9&.]{2,30}(?:기업|회사|그룹|홀딩스)\s+승계", lowered)
    )


def _is_non_deal_event_noise(text: str) -> bool:
    lowered = text.lower()
    if "인수인계" in lowered:
        return not any(
            term in lowered
            for term in (
                "경영권 인수",
                "지분 인수",
                "주식양수도",
                "영업양수",
                "합병 결정",
                "공개매수",
            )
        )
    if _is_transition_committee_noise(text):
        return True
    if _is_ma_service_partnership_noise(text, text):
        return True
    if _is_general_governance_feature_noise(text, text):
        return True
    if any(term.lower() in lowered for term in DEAL_EVENT_NOISE_TERMS):
        return not any(
            term in lowered
            for term in [
                "경영권 인수",
                "경영권 매각",
                "회사 매각",
                "매각 추진",
                "인수 완료",
                "인수 계약",
                "지분 전량 인수",
                "주식양수도",
                "합병 결정",
                "공개매수",
            ]
        )
    if _is_board_change_noise(text):
        return True
    if any(term in lowered for term in ["표준계약서", "적용 방법", "m&a 나침반"]):
        return True
    if any(term in lowered for term in ["상장 첫날", "공모가 상회", "공모가 하회", "따상", "주가 급등", "주가 급락"]):
        return not any(term in lowered for term in ["인수", "매각", "합병", "경영권", "주식양수도", "공개매수"])
    if any(term in lowered for term in ["노동부", "노조", "교섭 대상", "단체교섭", "파업"]):
        return not any(
            term in lowered
            for term in (
                "회사 매각",
                "경영권 매각",
                "경영권 인수",
                "주식양수도",
                "합병",
                "거래 종결",
                "인수 완료",
                "매각 완료",
            )
        )
    if any(term in lowered for term in ["조직 재편", "조직재편", "판매 조직", "사업 조직", "사업 재도전"]):
        return not any(term in lowered for term in ["지분", "회사 매각", "경영권", "주식양수도", "영업양수", "영업양도", "합병"])
    if any(term in lowered for term in ["상속받은 빌딩", "가족 갈등", "개인 자산관리", "부동산 상속"]):
        return True
    if any(term in lowered for term in ["스포츠 마케팅", "스포츠마케팅", "스폰서 마케팅"]):
        return not any(
            term in lowered
            for term in ["경영권 인수", "경영권 매각", "회사 매각", "지분 인수", "주식양수도", "합병 결정"]
        )
    if "주가 방어" in lowered:
        return not any(term in lowered for term in ["공개매수", "주식양수도", "경영권 매각", "경영권 인수"])
    if any(term in lowered for term in ["글로벌 동맹", "시장 동향", "업계 동향"]) and any(term in lowered for term in ["지분 투자", "전략적 투자"]):
        return not any(term in lowered for term in ["계약 체결", "투자 유치", "투자유치", "지분 인수", "지분 취득"])
    construction_terms = ["성수4지구", "한남2", "정비사업", "도시정비", "시공권", "시공사", "건설 수주", "공사 수주"]
    if any(term.lower() in lowered for term in construction_terms):
        return not any(term in lowered for term in ["지분", "매각", "합병", "경영권", "영업양수", "영업양도", "부동산 매각"])
    if any(term in lowered for term in ["리그테이블", "league table", "주관사 순위", "주관 1위"]):
        return True
    if any(term in lowered for term in ["kddx", "차기 구축함", "구축함"]):
        return not any(term in lowered for term in ["지분", "매각", "인수계약", "주식양수도", "경영권"])
    # 11/26: "한화오션, 태국 해군 호위함 사업 조달 취소…우선협상대상자 지위
    # 상실" is a lost ship order, not a deal; procurement bidders are not buyers.
    if re.search(r"호위함|잠수함|함정\s*사업|전투함|전투기|훈련기|조달\s*(?:사업|취소|절차|공고)|입찰제안요청|발주(?:처|한)", lowered) \
            and re.search(r"우선협상|우협|입찰|수주|조달", lowered):
        return not re.search(r"지분|경영권|주식양수도|영업양수|영업양도|합병|인수\s*(?:계약|완료|추진|합의)|매각", lowered)
    if any(term in lowered for term in ["수주", "사업자 선정", "사업자선정"]):
        return not any(term in lowered for term in ["지분", "매각", "합병", "경영권", "영업양수", "영업양도"])
    if any(term in lowered for term in ["프로젝트", "사업 본궤도", "사업 본격화", "사업 확대"]) and any(
        term in lowered for term in ["품었다", "품고", "품어", "품는"]
    ):
        return not any(term in lowered for term in ["지분", "매각", "합병", "경영권", "영업양수", "영업양도", "주식양수도"])
    if any(term in lowered for term in ["디벨로퍼", "도심 개발", "개발사업", "개발 사업", "도시개발"]):
        return not any(term in lowered for term in ["부동산 매각", "인수", "매각", "지분", "경영권", "영업양수", "영업양도"])
    return False


def _is_transition_committee_noise(text: str) -> bool:
    """Do not treat a public transition committee as an acquisition."""

    lowered = text.lower()
    if not re.search(r"인수(?:위|위원회|위원장)", lowered):
        return False
    if any(
        term in lowered
        for term in (
            "인수 후 통합",
            "인수후 통합",
            "인수 통합",
            "통합 작업",
            "통합작업",
            "pmi",
            "피인수",
        )
    ):
        return False
    return any(
        term in lowered
        for term in (
            "대통령직",
            "당선인",
            "도지사",
            "시장 당선",
            "군수",
            "도정",
            "시정",
            "군정",
            "지자체",
            "지방정부",
            "경기도",
            "시청",
            "도청",
            "공약",
            "채무",
        )
    )


def _is_ma_service_partnership_noise(title: str, text: str) -> bool:
    """Exclude partnerships that sell or support M&A services, not a deal."""

    lowered_title = title.lower()
    lowered_text = text.lower()
    has_ma_service_topic = any(
        term in lowered_text
        for term in [
            "m&a",
            "인수금융",
            "인수 금융",
            "인수·합병",
            "인수합병",
        ]
    )
    if not has_ma_service_topic:
        return False

    service_terms = [
        "업무협약",
        "업무 협약",
        "업무제휴",
        "업무 제휴",
        "협력체계",
        "협력 체계",
        "연계 협력",
        "맞손",
        "m&a 매칭",
        "m&a·인수금융",
        "m&a와 인수금융",
        "인수금융 연계",
        "인수금융 지원",
        "원스톱 지원",
        "자문 서비스",
        "지원 서비스",
        "협업",
    ]
    if not any(term in lowered_title or term in lowered_text for term in service_terms):
        return False
    if re.search(r"공동\s*인수금융", lowered_title):
        return True

    concrete_deal_terms = [
        "경영권 인수",
        "경영권 매각",
        "회사 매각",
        "인수 추진",
        "매각 추진",
        "합병 추진",
        "인수 검토",
        "매각 검토",
        "인수 협상",
        "매각 협상",
        "공동 인수",
        "공동인수",
        "인수 컨소시엄",
        "인수전",
        "인수 완료",
        "인수 계약",
        "인수계약",
        "지분 인수",
        "지분 매각",
        "주식양수도",
        "영업양수",
        "영업양도",
        "합병 결정",
        "공개매수",
        "우선협상대상자",
        "본입찰",
        "예비입찰",
    ]
    return not any(term in lowered_title for term in concrete_deal_terms)


def _is_concrete_joint_acquisition_headline(title: str) -> bool:
    lowered = title.lower()
    if re.search(r"공동\s*인수금융", lowered):
        return False
    if any(
        term in lowered
        for term in (
            "지원 서비스",
            "지원서비스",
            "매칭 서비스",
            "매칭서비스",
            "자문 서비스",
            "자문서비스",
        )
    ):
        return False
    return bool(
        re.search(r"공동\s*인수(?!금융)", lowered)
        or re.search(r"인수\s*컨소시엄", lowered)
    )


def _is_historical_transaction_litigation_or_retrospective_noise(title: str, text: str) -> bool:
    """Drop trials and retrospectives that only mention an old transaction."""

    lowered_title = title.lower()
    lowered_text = text.lower()
    transaction_terms = ["인수", "매각", "합병", "m&a", "공개매수", "지분"]
    if not any(term in lowered_text for term in transaction_terms):
        return False
    if _is_historical_failure_then_current_completion(title):
        return False

    if has_current_ownership_transaction_action(title):
        # An earlier transaction in a secondary clause does not invalidate a
        # named buyer's current bid, signing or renewed sale process.
        return False

    current_transaction_impact_terms = [
        "합병 절차 중단",
        "인수 절차 중단",
        "매각 절차 중단",
        "거래 절차 중단",
        "합병 급제동",
        "인수 급제동",
        "가처분 인용",
        "가처분 기각",
        "거래 승인",
        "합병 승인",
        "인수 승인",
    ]
    if any(term in lowered_title for term in current_transaction_impact_terms):
        return False
    if _is_current_transaction_litigation_outcome(title):
        return False

    litigation_terms = [
        "1심",
        "2심",
        "항소심",
        "상고심",
        "재판",
        "공판",
        "법정",
        "무죄",
        "유죄",
        "시세조종",
        "검찰",
        "피고인",
        "혐의",
        "증언",
    ]
    if any(term in lowered_title for term in litigation_terms):
        return True

    retrospective_terms = [
        "회고",
        "되짚",
        "돌아보",
        "재조명",
        "인수 당시",
        "합병 당시",
        "매각 당시",
        "과거 인수",
        "과거 합병",
        "과거 매각",
    ]
    explicit_years_ago = bool(re.search(r"\b(?:1[0-9]|[2-9])\s*년\s*전\b", lowered_title))
    return explicit_years_ago or any(term in lowered_title for term in retrospective_terms)


def _is_general_governance_feature_noise(title: str, text: str) -> bool:
    """Exclude broad governance features unless a concrete change occurred."""

    lowered_title = title.lower()
    lowered_text = text.lower()
    combined = f"{lowered_title} {lowered_text}"
    if not any(
        term in combined
        for term in [
            "지배구조",
            "오너십",
            "오너",
            "승계",
            "후계자",
            "경영권",
            "지주사",
            "지주회사",
            "창업주",
            "2세 경영",
            "3세 경영",
        ]
    ):
        return False

    # A recurring feature headline can contain the bare phrase "지주사 전환"
    # without reporting a new decision or completed corporate action.  Detect
    # that editorial framing before the concrete-change allowlist below.
    if any(
        term in lowered_title
        for term in [
            "지주사 전환의 두 방식",
            "지주회사 전환의 두 방식",
            "투명성 시험대",
            "리더십 시험",
        ]
    ):
        return True

    concrete_change_terms = [
        "최대주주 변경",
        "최대주주변경",
        "최대주주로",
        "상속 완료",
        "상속 마무리",
        "지분 상속",
        "지분 증여",
        "주식양수도",
        "경영권 인수",
        "경영권 매각",
        "승계 공식화",
        "계열분리 결정",
        "지주회사 전환",
        "지주사 전환",
        "회장 선임",
        "주주제안",
        "공개서한",
    ]
    if any(term in lowered_title for term in concrete_change_terms):
        return False

    if (
        any(term in lowered_title for term in ("배당", "배당금", "이익", "실적"))
        and any(term in lowered_title for term in ("오너", "총수", "일가", "가족"))
    ):
        return True

    if (
        "업계" in lowered_title
        and "지배구조 재편" in lowered_title
    ):
        return True

    feature_terms = [
        "[기획]",
        "[집중분석]",
        "[심층분석]",
        "보이지 않는 지배구조",
        "흔들리는 오너십",
        "지배구조 리스크",
        "오너십 리스크",
        "경쟁력 강화냐",
        "지배구조 개편이냐",
        "성장동력 갉아먹",
        "지배구조 진단",
        "지배구조 지각변동",
        "실적 영향 미미",
        "세기의 이혼",
        "지분 활용법",
        "묘수",
        "투명성 시험대",
        "리더십 시험",
        "[제약가 상속자들",
    ]
    return any(term in lowered_title for term in feature_terms)


def _is_market_reaction_without_new_transaction(title: str) -> bool:
    """Drop price-movement stories that only refer to an old deal or holding.

    Search snippets frequently repeat an earlier investment or SPAC merger.
    Those background words must not turn a market-reaction headline into a new
    transaction.  A concrete current action in the headline still wins.
    """

    lowered = title.lower()
    market_reaction_terms = [
        "52주",
        "최고가",
        "최저가",
        "프리마켓",
        "애프터마켓",
        "주가 상승",
        "주가 하락",
        "주가 급등",
        "주가 급락",
        "주가 강세",
        "주가 약세",
        "급등세",
        "급락세",
        "상한가",
        "하한가",
        "고공행진",
        "신고가",
        "슈퍼사이클",
        "지수 혼조",
    ]
    if not any(term in lowered for term in market_reaction_terms):
        return False
    return not _has_current_transaction_outcome_headline(title)


def _is_succession_fund_control_acquisition(title: str, text: str) -> bool:
    lowered_title = title.lower()
    lowered_text = text.lower()
    if "기업승계" not in lowered_title:
        return False
    if not any(term in lowered_title for term in ["전문펀드", "전문 펀드", "첫 투자처"]):
        return False
    has_named_target = "씨엠디기술단" in lowered_text or bool(
        re.search(r"[‘'\"]?[가-힣a-z0-9&.]{2,30}[’'\"]?\s*(?:지분|경영권)", lowered_text)
    )
    has_control_purchase = any(
        term in lowered_text
        for term in ["경영권 인수", "경영권을 인수", "지분 인수", "지분을 인수", "인수 완료"]
    ) or bool(re.search(r"지분.{0,30}인수", lowered_text))
    return has_named_target and has_control_purchase


def _confirmed_headline_transaction_tags(title: str) -> list[str]:
    """Return a current, concrete transaction action stated in the headline."""

    if is_tentative_transaction_milestone(title):
        return []
    if announced_corporate_acquisition_parties(title):
        return ["인수 발표"]
    lowered = title.lower()
    milestone_text = re.sub(
        r"(?:인수|매각|합병)\s*계약\s*(?:기간|기한)",
        "계약기간",
        lowered,
    )

    if (
        re.search(r"(?<![a-z])spa(?![a-z]).{0,8}체결", lowered)
        and any(term in lowered for term in ("인수", "매각", "지분", "주식"))
    ):
        return ["주식매매계약"]

    if _is_specific_succession_ma_contract(title):
        return ["승계 M&A 계약"]

    if "공개매수" in lowered and not any(
        term in lowered
        for term in ["공개매수 가능성", "공개매수 검토", "공개매수설", "의무공개매수"]
    ):
        return ["공개매수"]

    merger_terms = [
        "흡수합병",
        "흡수 합병",
        "회사합병",
        "회사 합병",
        "합병 결정",
        "합병 계약",
        "합병 승인",
        "합병 완료",
        "합병 종결",
    ]
    if any(term in lowered for term in merger_terms):
        return ["합병"]

    acquisition_terms = [
        "인수 완료",
        "인수 계약",
        "인수계약",
        "인수 결정",
        "인수 본계약",
        "인수 거래 종결",
        "인수대금 완납",
    ]
    if any(term in milestone_text for term in acquisition_terms):
        return ["인수"]
    if (
        "품었" in lowered
        and any(term in lowered for term in ("인수", "매입", "거래", "지분"))
    ):
        return ["인수"]

    sale_terms = [
        "매각 결정",
        "매각 계약",
        "매각 본계약",
        "매각 완료",
        "매각 거래 종결",
    ]
    if any(term in lowered for term in sale_terms):
        return ["매각"]

    transfer_terms = [
        "주식양수도 계약",
        "주식양수도계약",
        "경영권 양수도",
        "영업양수 결정",
        "영업양도 결정",
        "포괄양수도 계약",
        "포괄 양수도 계약",
        "주식 인수",
        "지분 전량 인수",
        "지분 전량 매각",
    ]
    if any(term in lowered for term in transfer_terms):
        if any(term in lowered for term in ("포괄양수도", "포괄 양수도")):
            return ["사업 양수도"]
        return ["주식양수도"]

    if has_current_contract_headline(title):
        return ["계약 체결"]
    return []


def _has_current_transaction_outcome_headline(title: str) -> bool:
    """Return whether a headline itself announces a current concrete event."""

    if announced_corporate_acquisition_parties(title):
        return True
    lowered = title.lower()
    lowered = re.sub(
        r"(?:인수|매각|합병)\s*계약\s*(?:기간|기한)",
        "계약기간",
        lowered,
    )
    concrete_terms = [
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
        "지분 취득",
        "지분 투자",
        "지분 전량",
        "주식양수도",
        "경영권 양수도",
        "합병 결정",
        "합병 승인",
        "합병 계약",
        "기업결합 승인",
        "공개매수",
        "우선협상대상자",
        "본입찰",
        "예비입찰",
        "실사 착수",
        "스팩 합병",
        "스팩합병",
        "흡수합병",
        "투자유치",
        "투자 유치",
        "투자 결정",
        "투자 발표",
        "투자 단행",
        "출자 결정",
        "상장예비심사",
        "상장 예비심사",
        "상장예심",
        "증권신고서",
    ]
    return any(term in lowered for term in concrete_terms)


def _is_contract_term_extension_headline(title: str) -> bool:
    """Treat an existing contract's extended term as a process update."""

    compact = re.sub(r"\s+", " ", title.lower()).strip()
    return bool(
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


def _is_targetless_spac_listing_noise(title: str, text: str) -> bool:
    """Exclude a blank-check SPAC's own IPO when no merger target is named."""

    lowered = title.lower()
    lowered_text = text.lower()
    if "스팩" not in lowered and "spac" not in lowered:
        return False
    if not any(term in lowered for term in ["ipo", "기업공개", "상장", "공모"]):
        return False
    target_missing_terms = [
        "합병 대상이 정해지지",
        "합병 대상은 정해지지",
        "합병대상 미정",
        "합병 대상 미정",
        "합병 대상 물색",
        "합병대상 물색",
        "우량 기업과 합병",
        "우량기업과 합병",
        "비상장 기업과 합병",
        "비상장기업과 합병",
        "유망 기업과 합병",
        "유망기업과 합병",
    ]
    if any(term in lowered_text for term in target_missing_terms):
        return True
    return not any(term in lowered_text for term in ["합병", "피합병", "합병대상", "합병 대상"])


def _is_operational_investment_noise(text: str) -> bool:
    lowered = text.lower()
    if any(term in lowered for term in ["펀드 출시", "대체투자 확대", "설비투자", "투자 확대", "투자 증액", "투자 늘"]):
        return not any(term in lowered for term in ["지분", "주주", "출자", "투자유치", "투자 유치", "소수지분", "1대 주주", "1대주주", "최대주주"])
    if re.search(r"(ai|반도체|공장|설비|데이터센터|채굴|에너지)에\s*\d", lowered):
        return not any(term in lowered for term in ["지분", "주주", "출자", "인수", "매각"])
    return False


def _is_entertainment_story_noise(text: str) -> bool:
    lowered = text.lower()
    if (
        any(
            term in lowered
            for term in ("펜트하우스", "아파트", "주택", "부동산")
        )
        and any(term in lowered for term in ("상속", "물려받"))
        and not any(
            term in lowered
            for term in ("기업 지분", "회사 지분", "주식", "최대주주")
        )
    ):
        return True
    if not any(term.lower() in lowered for term in ENTERTAINMENT_STORY_NOISE_TERMS):
        return False
    return not _has_strong_transaction_signal(text)


def _is_ad_market_commentary_noise(text: str) -> bool:
    lowered = text.lower()
    if not any(term.lower() in lowered for term in AD_MARKET_COMMENTARY_TERMS):
        return False
    if any(term in lowered for term in ["지분", "주주", "출자", "인수", "매각", "합병", "투자유치", "투자 유치"]):
        return False
    return "전략적 투자" in lowered or "글로벌 자본" in lowered


def _is_startup_event_noise(text: str) -> bool:
    lowered = text.lower()
    if (
        re.search(r"투자\s*유치\s*(?:를\s*)?넘어", lowered)
        and any(term in lowered for term in ("지원", "육성", "프로그램", "센터"))
    ):
        return True
    if "맞춤 지원" in lowered and "스타트업" in lowered:
        return True
    if not any(term.lower() in lowered for term in STARTUP_EVENT_NOISE_TERMS):
        return False
    if "모집" in lowered and any(
        term in lowered
        for term in ("입주", "참여기업", "참가기업", "지원기업")
    ):
        return True
    if _has_strong_transaction_signal(text):
        return False
    if any(term.lower() in lowered for term in STARTUP_REAL_FUNDING_TERMS):
        return False
    return True


def _is_confirmed_merger_signal(text: str) -> bool:
    lowered = text.lower()
    if "스팩" in lowered or "spac" in lowered:
        return False
    return any(term in lowered for term in ["흡수합병", "회사합병", "합병결정", "합병등종료보고서"])


def _is_court_transaction_pause(title: str) -> bool:
    lowered = title.lower()
    if "법원" not in lowered:
        return False
    has_transaction = any(term in lowered for term in ["인수", "합병", "매각", "공개매수", "기업결합"])
    has_pause = any(term in lowered for term in ["급제동", "절차 중단", "일시 중단", "절차 중지"])
    has_named_pair = bool(
        re.search(
            r"[가-힣a-z0-9&.]{2,30}\s*[·ㆍ/]\s*[가-힣a-z0-9&.]{2,30}"
            r"\s*(?:인수|합병|매각|공개매수|기업결합)",
            lowered,
        )
    )
    return has_transaction and has_pause and has_named_pair


def _is_non_enterprise_asset_resale_headline(title: str) -> bool:
    """Reject auction/property resale launches that do not transfer a business."""

    lowered = title.lower()
    if not re.search(
        r"(?:재매각|매각)\s*(?:시동|착수|재개|본격화)",
        lowered,
    ):
        return False
    non_enterprise_assets = (
        "미분양 아파트",
        "압류 아파트",
        "담보 아파트",
        "아파트",
        "주택",
        "미술품",
        "경매 작품",
        "경매물건",
        "경매 물건",
        "중고차",
        "압류 차량",
    )
    if not any(term in lowered for term in non_enterprise_assets):
        return False
    enterprise_scope = (
        "회사",
        "법인",
        "기업",
        "사업부",
        "사업부문",
        "영업",
        "경영권",
        "지분",
        "주식",
        "계열사",
        "자회사",
        "브랜드",
    )
    return not any(term in lowered for term in enterprise_scope)


def _is_non_transactional_phumneunda_headline(title: str, text: str) -> bool:
    """Do not interpret editorial ``품는다`` in a partnership as an acquisition."""

    lowered_title = title.lower()
    if "품는다" not in lowered_title:
        return False
    target_match = re.match(
        r"^[^,，]{2,60}\s*[,，]\s*[\"'‘’“”]?"
        r"(?P<target>[가-힣a-z0-9&.㈜\- ]{2,40}?)[\"'‘’“”]?\s+품는다",
        lowered_title,
        flags=re.IGNORECASE,
    )
    if target_match:
        target = re.sub(
            r"[^가-힣a-z0-9]+",
            "",
            target_match.group("target").lower(),
        )
        non_company_targets = {
            "ai",
            "인공지능",
            "기능",
            "기술",
            "플랫폼",
            "서비스",
            "콘텐츠",
            "고객",
            "팬덤",
            "시장",
            "수요",
        }
        if target in non_company_targets or target.endswith(
            ("기능", "기술", "플랫폼", "서비스", "콘텐츠")
        ):
            return True
    non_transaction_frames = (
        "업무협약",
        "협약",
        "제휴",
        "공동 마케팅",
        "멤버십",
        "고객 품는다",
        "팬덤 품는다",
        "서비스 출시",
        "상품 출시",
    )
    if not any(term in lowered_title for term in non_transaction_frames):
        return False
    return not any(
        term in lowered_title
        for term in (
            "인수 추진",
            "인수 계약",
            "인수 완료",
            "경영권",
            "지분 취득",
            "주식양수도",
        )
    )


def _is_named_pre_signing_acquisition_headline(title: str) -> bool:
    """Keep named acquisition negotiations without claiming a signed deal."""

    lowered = title.lower()
    if not re.match(r"^[^,，]{2,60}\s*[,，].{2,100}", lowered):
        return False
    if "인수" not in lowered:
        return False
    return bool(
        re.search(r"인수\s*협상.{0,12}(?:막바지|진행\s*중)", lowered)
        or re.search(
            r"(?:본\s*계약|(?<![a-z])spa(?![a-z])\s*체결)"
            r".{0,12}(?:임박|앞두|앞둔|앞둬|예정|목표)",
            lowered,
            flags=re.IGNORECASE,
        )
    )


def _is_named_acquisition_preparation_headline(title: str) -> bool:
    """Recognize a named buyer preparing a renewed acquisition attempt."""

    headline = re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", title).lower()
    return bool(
        re.search(
            r"^(?P<target>[가-힣a-z0-9&.㈜-]{2,30})\s+"
            r"인수(?:\s+재도전)?\s+(?:채비|준비)\s*"
            r"(?:에\s*)?(?:나서는|나선|하는|중인)\s+"
            r"(?P<buyer>[가-힣a-z0-9&.㈜-]{2,30})"
            r"(?=$|[\s.…,:;!?\"'’”\[])",
            headline,
            flags=re.IGNORECASE,
        )
    )


def _is_comprehensive_ip_business_acquisition(title: str, snippet: str) -> bool:
    """Retain a company/business transfer that incidentally includes IP rights."""

    lowered_title = title.lower()
    text = f"{title} {snippet}".lower()
    if not any(
        term in lowered_title
        for term in ("상표권", "특허권", "저작권", "도메인권", "도메인")
    ):
        return False
    if not re.match(
        r"^[^,，]{2,60}\s*[,，].{2,100}(?:인수|양수)",
        lowered_title,
    ):
        return False
    return any(
        term in text
        for term in (
            "법인",
            "회사",
            "가맹사업",
            "영업권",
            "포괄양수도",
            "포괄 양수도",
            "자산 일체",
            "사업 자산",
            "운영 조직",
            "가맹점 계약",
        )
    )


def _is_explicit_sale_launch_headline(title: str) -> bool:
    lowered = title.lower()
    dense = re.sub(r"\s+", "", lowered)
    if is_bundled_operating_business_sale(title) and not _confirmed_headline_transaction_tags(title):
        return True
    if re.search(r"(?:매각|인수|합병).{0,45}(?:새\s*원매자|신규\s*인수후보).{0,20}(?:재추진|재개)", lowered):
        return True
    if "매각" in dense and any(
        term in dense
        for term in ("투자설명서발송", "im발송", "티저레터발송")
    ):
        return True
    if any(
        term in lowered
        for term in [
            "매각 본격화",
            "매각 작업 본격화",
            "매각 절차 착수",
            "매각 추진 본격화",
            "공개매각 채비",
            "공개 매각 채비",
            "공개매각 준비",
            "공개 매각 준비",
        ]
    ):
        return True
    if any(
        term in dense
        for term in (
            "공개매각전환초읽기",
            "공개매각전환채비",
            "공개매각전환준비",
        )
    ) and re.search(
        r"(?:손보|손해보험|보험|카드|캐피탈|증권|은행|홀딩스|그룹|"
        r"회사|법인|기업|경영권|지분|주식|사업)",
        lowered,
        flags=re.IGNORECASE,
    ):
        return True
    if re.search(
        r"(?:재매각|매각)\s*(?:시동|착수|재개|본격화)",
        lowered,
    ):
        return True
    if "매물로" not in lowered:
        return False
    # "매물로" alone is also used for apartments and personal collectibles.
    # Admit it only when the headline itself exposes a business or enterprise
    # asset.
    enterprise_context = [
        "그룹",
        "건설",
        "타워",
        "빌딩",
        "센터",
        "공장",
        "호텔",
        "리조트",
        "사업부",
        "법인",
        "회사",
        "계열사",
        "점포",
        "백화점",
        "마트",
        "플랫폼",
        "브랜드",
        "홀딩스",
        "캐피탈",
        "산업",
        "조선",
        "화학",
        "제약",
        "바이오",
        "테크",
        "의료",
        "의료기기",
        "메디컬",
        "치료기",
        "항공",
        "금융",
    ]
    return any(term in lowered for term in enterprise_context)


def _is_sale_review_headline(title: str) -> bool:
    lowered = title.lower()
    return any(
        term in lowered
        for term in [
            "매각 저울질",
            "매각을 저울질",
            "매각 '저울질",
            "매각 ‘저울질",
            '매각 "저울질',
            "매각 검토",
            "매각을 검토",
            "매각 가능성 타진",
        ]
    )


def _ongoing_transaction_matches(title: str, snippet: str) -> list[str]:
    lowered_title = title.lower()
    lowered_text = f"{title} {snippet}".lower()
    if _is_uncertain_failure_reference(title) and _has_transaction_signal(title):
        return ["거래 상태 검토"]
    if (
        "우선협상대상자 지정기간" in lowered_title
        and "연장" in lowered_title
    ):
        # This extends the deadline for naming a preferred bidder; it does not
        # establish that a bidder has already been selected.
        return ["우협 선정기한 연장"]
    if "협상" in lowered_title and any(
        term in lowered_title for term in ("연장", "재연장", "지연", "연기")
    ):
        return ["협상 연장"]
    if re.search(
        r"(?:본계약|계약\s*체결).{0,20}"
        r"(?:안갯속|불확실|불투명|난항|지연|미정)",
        lowered_title,
    ):
        return ["계약 불확실"]
    preparation = re.search(
        r"(?P<action>인수|매각).{0,12}(?:채비|준비)",
        lowered_title,
    )
    if preparation:
        return [f"{preparation.group('action')} 준비"]
    if is_tentative_transaction_milestone(title):
        return ["거래 이정표 검토"]
    if re.search(
        r"^[^,，]{2,60}\s*[,，]\s*[\"'‘’“”]?"
        r"[가-힣a-z0-9&.㈜-]{2,40}[\"'‘’“”]?\s+품는다",
        lowered_title,
        flags=re.IGNORECASE,
    ):
        return ["인수 협상"]
    if re.search(
        r"(?:사업부문|사업부).{0,16}(?:넘긴다|넘기기로|양도한다|매각한다)",
        lowered_title,
        flags=re.IGNORECASE,
    ):
        return ["사업부 양도"]
    if re.search(
        r"(?:재매각|매각)\s*(?:시동|착수|재개|본격화)",
        lowered_title,
    ):
        return ["매각 추진"]
    headline_terms = [
        "매각 추진",
        "매각 검토",
        "인수 추진",
        "인수 검토",
        "매각 전략 유지",
        "인수 전략 유지",
        "우선협상대상자",
        "우협",
        "본입찰",
        "예비입찰",
        "실사 착수",
        "실사 돌입",
        "매각 주관사",
        "매각 초읽기",
        "mou",
        "양해각서",
        "공개 m&a",
        "공개매각",
        "공개 매각",
        "인수자 모집",
        "원매자 모집",
        "스토킹호스",
    ]
    matches = [term for term in headline_terms if term in lowered_title]
    if matches:
        return matches
    # A self-contained headline that clearly describes the current sale must
    # keep a generic process label. A more advanced milestone mentioned only
    # in the search snippet may belong to a different comparison transaction.
    if (
        "매각" in lowered_title
        and not any(
            term in lowered_title
            for term in (
                "매각 계약",
                "매각계약",
                "매각 결정",
                "매각 완료",
                "매각 종결",
                "계약 체결",
            )
        )
        and (
            "m&a" in lowered_title
            or "회사" in lowered_title
            or "지분" in lowered_title
            or "경영권" in lowered_title
            or re.search(r"[가-힣a-z0-9&.]{2,30}\s+매각", lowered_title)
        )
    ):
        return ["매각 추진"]
    tentative_terms = (
        "유력",
        "가시화",
        "가능해져",
        "가능해졌다",
        "눈앞",
        "임박",
        "초읽기",
        "전망",
        "관측",
        "급부상",
        "하나",
        "기대",
        "시사",
        "물망",
        "거론",
    )
    tentative_matches = [
        term
        for term in tentative_terms
        if term in lowered_title
    ]
    if tentative_matches and any(
        term in lowered_title
        for term in (
            "경영권 인수",
            "경영권 매각",
            "회사 인수",
            "회사 매각",
        )
    ):
        return tentative_matches
    if any(
        term in lowered_title
        for term in ("경영권 인수", "경영권 매각")
    ) and not _is_unqualified_control_transaction_headline(title):
        return ["경영권 거래"]
    if "매각" in lowered_title and "수순" in lowered_title:
        return ["매각 수순"]
    if (
        "매각" in lowered_title
        and "결론" in lowered_title
        and any(term in lowered_title for term in ("날까", "임박", "이번엔"))
    ):
        return ["매각 협상"]
    if (
        "매각" in lowered_title
        and "협상" in lowered_text
        and not any(term in lowered_text for term in ("협상 결렬", "협상 중단"))
    ):
        return ["매각 협상"]
    if (
        "인수" in lowered_title
        and "협상" in lowered_text
        and not any(term in lowered_text for term in ("협상 결렬", "협상 중단"))
    ):
        return ["인수 협상"]
    return []


def _has_explicit_strategic_stake_headline(title: str) -> bool:
    lowered = title.lower()
    return any(term in lowered for term in ["전략적 투자", "지분 투자", "추가 지분", "소수지분", "소수 지분", "1대 주주", "1대주주"])


def _is_explicit_minority_stake_headline(title: str) -> bool:
    """Recognize a disclosed non-controlling stake in the current headline."""

    lowered = title.lower()
    if infer_control_effect(title) != CONTROL_NON_CONTROL:
        return False
    if not any(term in lowered for term in ("지분", "주식", "의결권")):
        return False
    return any(
        term in lowered
        for term in (
            "취득",
            "인수",
            "매입",
            "투자",
            "확보",
            "품었다",
            "품어",
            "보유",
        )
    )


def _is_existing_holder_stake_change(title: str) -> bool:
    lowered = title.lower()
    return any(term in lowered for term in ["최대주주", "기존 주주", "대주주"]) and any(
        term in lowered for term in ["지분 확대", "지분 늘", "추가 매수", "장내 매수"]
    ) and not any(term in lowered for term in ["최대주주 변경", "경영권", "주식양수도", "지분 전량"])


def _is_post_deal_followup(title: str, text: str) -> bool:
    lowered_title = title.lower()
    lowered_text = text.lower()
    post_deal_terms = ["인수로", "인수 후", "인수효과", "인수 효과", "인수한", "품은 뒤"]
    analysis_terms = ["주주환원", "실적", "재무", "과제", "시너지", "몸집", "체질"]
    if any(term in lowered_title for term in post_deal_terms) and any(term in lowered_title for term in analysis_terms):
        return True
    return False


def _is_concrete_amount_acquisition_headline(title: str) -> bool:
    """Recognize a self-contained acquisition headline without its snippet.

    News-search artifacts do not always retain the source snippet.  A headline
    that names an acquisition and an explicit deal amount is still concrete
    enough to keep, while financing-market and competitive-bid headlines stay
    on their existing paths.
    """

    lowered = title.lower()
    if is_tentative_transaction_milestone(title):
        return False
    has_acquisition_action = bool(
        re.search(
            r"(?<![가-힣])인수(?=$|[\s.…,:;!?\"'’”)]|했|한|해|하|됐|되|당|완료|계약|결정|추진|예정)",
            lowered,
        )
    )
    if not has_acquisition_action or any(
        term in lowered
        for term in [
            "인수금융",
            "인수전",
            "인수 우려",
            "인수 '우려",
            "인수 ‘우려",
            "인수 가능성",
            "인수 전망",
            "인수 후보",
            "부채",
        ]
    ):
        return False
    if "?" in title or "？" in title:
        return False
    return bool(CONCRETE_DEAL_AMOUNT_RE.search(lowered))


def _is_business_unit_acquisition_process_headline(title: str) -> bool:
    return bool(
        re.search(
            r"(?:사업부문|사업부|사업|영업부문)\s*(?:을|를)?\s*인수"
            r".{0,40}?(?:참여|참전|입찰|인수전|검토|추진)",
            title,
            flags=re.IGNORECASE,
        )
    )


def _is_transaction_feasibility_headline(title: str) -> bool:
    """Keep question-style deal analysis out of the confirmed-deal bucket."""

    lowered = title.lower()
    if not any(term in lowered for term in ["인수", "매각", "합병"]):
        return False
    return any(
        term in lowered
        for term in [
            "넘을까",
            "가능할까",
            "성사될까",
            "감당할까",
            "부담될까",
            "관건",
        ]
    )


def _is_primary_naver_dunamu_regulatory_article(title: str, text: str) -> bool:
    normalized_title = re.sub(r"[^가-힣a-z0-9]+", "", title.lower())
    normalized_text = re.sub(r"[^가-힣a-z0-9]+", "", text.lower())
    has_pair_in_title = "두나무" in normalized_title and any(term in normalized_title for term in ["네이버", "네이버파이낸셜", "네이버페"])
    has_regulatory_headline = any(term in title for term in ["공정위", "기업결합", "합병 심사", "대주주 적격"])
    has_pair_in_text = "두나무" in normalized_text and any(term in normalized_text for term in ["네이버", "네이버파이낸셜", "네이버페"])
    if has_regulatory_headline and (has_pair_in_title or has_pair_in_text):
        return True
    has_regulatory_context = any(term in text for term in ["공정위", "기업결합 심사", "대주주 적격성 심사"])
    has_delay_headline = any(term in title for term in ["연기", "미뤘", "지연", "밀린"])
    return has_pair_in_title and has_delay_headline and has_regulatory_context


def _is_non_ma_capital_market_or_advice(title: str) -> bool:
    lowered = title.lower()
    if any(term in lowered for term in ["adr 상장", "adr상장", "상장 법률자문", "상장 거래 자문", "해외 상장 자문"]):
        return True
    if any(term in lowered for term in ["주가조작", "부당이득", "과징금 체계", "불공정거래"]):
        return not any(term in lowered for term in ["회사 매각", "경영권", "주식양수도", "공개매수", "합병 결정"])
    return False


def _is_generic_regulatory_policy_noise(title: str) -> bool:
    lowered = title.lower()
    if (
        any(term in lowered for term in ("담합", "시장지배력 남용"))
        and any(
            term in lowered
            for term in (
                "매각 명령",
                "매각명령",
                "지분매각 명령",
                "지분매각명령",
                "영업양도 명령",
                "영업양도명령",
            )
        )
    ):
        # This describes a generally available enforcement remedy, not a
        # named buyer/target transaction.
        return True
    if is_material_legal_reform_event(title):
        return False
    policy_terms = [
        "의무공개매수제",
        "의무 공개매수제",
        "의무공개매수 제도",
        "제도 도입",
        "제도 개선",
        "정책 제언",
        "상법 개정",
        "자본시장법 개정",
        "입법 과제",
        "법안 발의",
        "시행령 개정",
        "기업승계 특별법",
        "기업 승계 특별법",
        "기업승계 법안",
        "기업 승계 법안",
        "기업승계 입법",
        "기업 승계 입법",
        "가상자산기본법",
        "가상자산 기본법",
        "디지털자산기본법",
        "디지털자산 기본법",
    ]
    if not any(term in lowered for term in policy_terms):
        return False
    concrete_outcome_terms = [
        "기업결합 승인",
        "기업결합 불허",
        "조건부 승인",
        "인수 승인",
        "합병 승인",
        "본입찰",
        "예비입찰",
        "우선협상",
        "실사 착수",
        "계약 체결",
        "거래 종결",
    ]
    return not any(term in lowered for term in concrete_outcome_terms)


def _is_governance_policy_impact_noise(title: str) -> bool:
    """Exclude commentary about a policy's effects without a new milestone."""

    lowered = title.lower()
    if is_material_legal_reform_event(title):
        return False

    if not any(
        term in lowered
        for term in (
            "상속",
            "증여",
            "승계",
            "가업",
            "주가 누르기",
            "주가누르기",
        )
    ):
        return False
    concrete_policy_milestones = (
        "정부안 확정",
        "국무회의 의결",
        "국회 통과",
        "본회의 통과",
        "법안 통과",
        "공포",
        "시행령 확정",
    )
    if any(term in lowered for term in concrete_policy_milestones):
        return False
    commentary_terms = (
        "전략",
        "실효성 논란",
        "줄이기 위해",
        "복잡해지는",
        "어떻게",
        "비상",
        "영향은",
    )
    return any(term in lowered for term in commentary_terms)


def _is_low_signal_transaction_analysis(title: str) -> bool:
    """Reject transaction wording used only as an earnings or outlook hook."""

    lowered = title.lower()
    if not any(
        term in lowered
        for term in ("인수", "매각", "합병", "기업결합", "경영권")
    ):
        return False
    concrete_milestones = (
        "계약 체결",
        "본계약",
        "거래 종결",
        "인수 완료",
        "매각 완료",
        "합병 완료",
        "매각 결정",
        "인수 결정",
        "합병 결정",
        "본입찰",
        "예비입찰",
        "우선협상대상자",
        "실사 착수",
        "심사 착수",
        "심사 개시",
        "신고 접수",
        "승인 결정",
        "조건부 승인",
        "기업결합 불허",
    )
    if any(term in lowered for term in concrete_milestones):
        return False
    earnings_outlook = (
        any(term in lowered for term in ("실적", "매출", "영업익", "주가"))
        and any(term in lowered for term in ("분수령", "변수", "관건", "전망"))
    )
    regulatory_commentary = (
        "기업결합" in lowered
        and any(term in lowered for term in ("셈법", "숙제", "과제", "복잡"))
    )
    return earnings_outlook or regulatory_commentary


def _is_post_funding_dispute_noise(title: str) -> bool:
    lowered = title.lower()
    if not any(term in lowered for term in ("투자 유치 후", "투자유치 후")):
        return False
    return any(
        term in lowered
        for term in (
            "무상감자",
            "지분 0원",
            "분쟁",
            "소송",
            "갈등",
        )
    )


def _is_non_transaction_investment_policy_commentary(title: str, text: str) -> bool:
    lowered_title = title.lower()
    lowered_text = text.lower()
    policy_terms = [
        "지원해야",
        "지원 필요",
        "지원 확대",
        "고려해 지원",
        "국적 아닌",
        "정책 제언",
        "정책 과제",
        "육성해야",
        "제도 개선",
        "규제 개선",
    ]
    if not any(term in lowered_title for term in policy_terms):
        return False

    completed_transaction_terms = [
        "투자를 유치",
        "투자 유치 완료",
        "투자유치 완료",
        "투자 유치 성공",
        "투자유치 성공",
        "투자에 참여",
        "투자했다",
        "투자 결정",
        "출자 결정",
        "지분 취득",
        "인수 계약",
        "합병 결정",
    ]
    return not any(term in lowered_text for term in completed_transaction_terms)


def _is_speculative_governance_commentary(title: str) -> bool:
    lowered = title.lower()
    if not any(term in lowered for term in ["승계", "후계자", "경영권", "오너", "상속", "계열분리"]):
        return False
    concrete_terms = [
        "최대주주 변경",
        "최대주주변경",
        "주식양수도",
        "경영권 매각",
        "경영권 인수",
        "회사 매각",
        "매각 추진",
        "인수 추진",
        "본입찰",
        "예비입찰",
        "우선협상",
        "공개매수",
        "합병 결정",
        "지분 증여",
        "지분 매각",
        "지분 인수",
        "상속 완료",
        "승계 공식화",
        "회장 선임",
    ]
    if any(term in lowered for term in concrete_terms):
        return False
    if "기업 승계" in lowered and any(
        term in lowered
        for term in (
            "서비스",
            "컨설팅",
            "상담",
            "지원",
            "손 잡았다",
            "손잡았다",
        )
    ):
        return True
    if ("?" in title or "？" in title) and any(
        term in lowered for term in ["승계", "후계", "경영권", "상속", "계열분리"]
    ):
        return True
    return any(
        term in lowered
        for term in [
            "승계 언제",
            "후계자들",
            "승계 셈법",
            "승계 적기",
            "후계 구도",
            "후계자로",
            "구설",
            "프로필",
            "누가 잇나",
            "후계자 양성",
            "후계자 육성",
            "후계자 검증",
            "후계자 후보군",
            "상속 다툼",
            "상속 분쟁",
            "상속 갈등",
            "상속세 아끼려",
            "상속세 절세",
            "상속세 개편",
            "상속세 완화",
            "상속세 법안",
            "승계 딜레마",
            "주가 낮춰야",
        ]
    )


def _is_public_investment_plan_noise(title: str, text: str) -> bool:
    lowered_title = title.lower()
    lowered_text = text.lower()
    if "투자" not in lowered_title:
        return False
    public_terms = [
        "광주시",
        "특별시",
        "지자체",
        "도지사",
        "시청",
        "도청",
        "기획위",
        "기획위원회",
        "대전환위원회",
    ]
    plan_terms = ["목표", "청사진", "계획", "비전", "대전환", "지역경제", "소득", "육성"]
    if not any(term in lowered_text for term in public_terms) or not any(term in lowered_title for term in plan_terms):
        return False
    concrete_event_terms = [
        "투자 유치",
        "투자유치",
        "시리즈",
        "series",
        "시드",
        "지분 투자",
        "지분 취득",
        "출자 결정",
    ]
    return not any(term in lowered_title for term in concrete_event_terms)


def _is_court_approved_restructuring_acquisition(title: str) -> bool:
    """Keep a court-approved restructuring M&A process as a live deal."""

    lowered = title.lower()
    if not any(term in lowered for term in ("회생계획 인가", "회생 계획 인가")):
        return False
    return bool(
        re.search(
            r"(?:최종\s*)?인수\s*예정자|최종인수예정자|"
            r"회생\s*m&a|경영권.{0,18}인수",
            lowered,
            flags=re.IGNORECASE,
        )
    )


def _is_explicit_acquisition_intent_headline(title: str) -> bool:
    """Keep a buyer's explicit intent as review, never as a signed deal."""

    lowered = title.lower()
    if "인수" not in lowered:
        return False
    return bool(
        re.search(
            r"인수(?:를|을|하고|하길|할)?\s*"
            r"(?:의향|희망|원한다|원해|하고\s*싶다|하고싶다|뜻\s*밝혔)",
            lowered,
        )
        or re.search(
            r"(?:인수\s*)?의향(?:을|를)?\s*(?:밝혔|표명|내비)",
            lowered,
        )
    )


def _is_distress_without_active_sale(title: str) -> bool:
    lowered = title.lower()
    if not any(term in lowered for term in DISTRESS_TERMS):
        return False
    if _is_court_approved_restructuring_acquisition(title):
        return False
    if (
        _has_failed_deal_signal(title)
        and _has_transaction_signal(title)
        and re.search(
            r"(?:경영권|회사|법인|지분|사업(?:부|부문)?)"
            r".{0,24}(?:매각|인수).{0,24}"
            r"(?:무산|불발|철회|취소|결렬|중단)",
            title,
            flags=re.IGNORECASE,
        )
    ):
        return False
    return not any(term in lowered for term in ACTIVE_RESTRUCTURING_SALE_TERMS)


def _is_generic_ma_strategy_noise(title: str) -> bool:
    lowered = title.lower()
    if "m&a" not in lowered:
        return False
    if not any(term in lowered for term in ["전략", "총공세", "계획", "시장", "전망", "겨냥", "확장"]):
        return False
    event_terms = [
        "회사 매각",
        "매각 추진",
        "매각 검토",
        "인수 완료",
        "인수 계약",
        "인수전",
        "지분 인수",
        "주식양수도",
        "합병 결정",
        "공개매수",
        "예비입찰",
        "본입찰",
        "우선협상",
        "실사 착수",
    ]
    return not any(term in lowered for term in event_terms)


def _is_generic_post_deal_analysis_noise(title: str) -> bool:
    lowered = title.lower()
    post_terms = [
        "인수로",
        "인수 후",
        "인수 이후",
        "인수효과",
        "인수 효과",
        "품은 뒤",
    ]
    analysis_terms = [
        "주주환원",
        "실적",
        "매출",
        "영업이익",
        "순이익",
        "재무",
        "과제",
        "시너지",
        "몸집",
        "체질",
        "기대",
    ]
    return any(term in lowered for term in post_terms) and any(term in lowered for term in analysis_terms)


def _is_post_transaction_accounting_commentary_noise(title: str) -> bool:
    """Exclude accounting commentary about a stake already accumulated."""

    lowered = title.lower()
    if not any(term in lowered for term in ("[컨콜]", "컨퍼런스콜", "회계처리")):
        return False
    if not any(term in lowered for term in ("지분", "주식")):
        return False
    if not any(term in lowered for term in ("확보한", "보유한", "취득한")):
        return False
    if not any(
        term in lowered
        for term in (
            "금융자산으로 분류",
            "금융자산 분류",
            "회계상",
            "평가손익",
            "장부가",
        )
    ):
        return False
    return not any(
        term in lowered
        for term in (
            "추가 확보",
            "추가 취득",
            "추가 매입",
            "투자 결정",
            "인수 추진",
            "매각 추진",
            "계약 체결",
        )
    )


def _is_named_transaction_rumor_headline(title: str) -> bool:
    stripped = re.sub(r"^\s*(?:\[[^\]]+\]\s*)+", "", title)
    return bool(
        re.search(
            r"^[^,，]{2,50}\s*[,，].{2,80}"
            r"(?:인수|매각|합병)\s*설(?:\s|['\"‘’“”]|$)",
            stripped,
            flags=re.IGNORECASE,
        )
    )


def _is_explicit_named_stake_sale_headline(title: str) -> bool:
    return bool(
        re.search(
            r"(?:최대주주\s+)?지분(?:율)?\s*"
            r"\d{1,3}(?:\.\d+)?\s*%?.{0,24}"
            r"[가-힣A-Za-z0-9&.㈜-]{2,40}(?:에|에게)\s*"
            r"(?:매각|양도|처분)",
            title,
            flags=re.IGNORECASE,
        )
    )


def _is_acquisition_financing_commentary_noise(title: str) -> bool:
    lowered = title.lower()
    if "인수금융" not in lowered:
        return False
    active_deal_financing_terms = [
        "매각 추진",
        "매각 검토",
        "인수 추진",
        "인수 검토",
        "우선협상대상자",
        "본입찰",
        "예비입찰",
        "인수 위한",
        "인수를 위한",
        "인수자금 조달",
        "인수 자금 조달",
        "인수금융 조달",
        "인수금융 주선",
        "인수금융 약정",
        "인수금융 구성",
    ]
    if any(term in lowered for term in active_deal_financing_terms):
        return False
    if re.search(
        r"인수금융.{0,32}(?:조달|약정|구성|확보|실행|모집|주선)",
        lowered,
    ):
        # Deal amounts and lender names often sit between "인수금융" and the
        # financing action, so a plain substring check is too brittle.
        return False
    current_milestone = re.search(
        r"(?:본계약\s*체결|(?:인수|매각)\s*계약\s*체결|거래\s*종결|"
        r"(?:인수|매각)\s*완료)",
        lowered,
    )
    historical_milestone = re.search(
        r"(?:본계약\s*체결|(?:인수|매각)\s*계약\s*체결|거래\s*종결|"
        r"(?:인수|매각)\s*완료).{0,16}"
        r"(?:\d+\s*(?:년|개월)|이후|후|전|지난|과거)",
        lowered,
    )
    if current_milestone and not historical_milestone:
        return False
    has_named_lead = bool(
        re.match(r"^\s*(?:\[[^\]]+\]\s*)*[^,，]{2,60}\s*[,，]\s*.+", title)
    )
    has_explicit_transaction_action = bool(
        re.search(
            r"(?:경영권|지분|주식|회사|사업(?:부문|부)?|법인)?\s*"
            r"(?:을|를)?\s*(?:인수(?!금융)|매각|합병)"
            r"(?=$|[\s.…,:;\"'’”)]|한다|하기로|추진|검토|계약|완료|"
            r"결정|성사|종결|착수|협상|예정)",
            lowered,
        )
    )
    if has_named_lead and has_explicit_transaction_action:
        return False

    # "인수금융" names a financing product, not an acquisition event.  Keep
    # it only when the headline also reports an active financing milestone or
    # an explicit buyer-target transaction; otherwise fail closed as analysis,
    # competition or post-deal debt coverage.
    return True


def _is_historical_case_study_noise(title: str) -> bool:
    lowered = title.lower()
    if not any(term in lowered for term in ["사례", "되짚", "회고"]):
        return False
    return bool(re.search(r"(?:19|20)\d{2}\s*[-~–—]\s*(?:19|20)\d{2}년?", lowered))


def _is_generation_business_profile_noise(title: str) -> bool:
    lowered = title.lower()
    if not re.search(r"[234]\s*[·ㆍ/]?\s*[234]?세", lowered):
        return False
    if any(
        term in lowered
        for term in (
            "흡수합병",
            "합병 결정",
            "합병 계약",
            "합병 완료",
            "주식양수도",
            "경영권 인수",
            "경영권 매각",
            "지분 전량 인수",
            "지분 전량 매각",
        )
    ):
        return False
    governance_terms = ["승계", "상속", "후계", "지분", "경영권", "지배구조", "계열분리"]
    return not any(term in lowered for term in governance_terms)


def _has_event_level_transaction_signal(title: str, text: str) -> bool:
    if _is_non_ma_capital_market_or_advice(title) or _is_generic_ma_strategy_noise(title):
        return False
    if _is_non_enterprise_asset_resale_headline(title):
        return False
    if _is_non_transactional_phumneunda_headline(title, text):
        return False
    if _is_court_approved_restructuring_acquisition(title):
        return True
    if _is_explicit_acquisition_intent_headline(title):
        return True
    if _is_uncertain_failure_reference(title) and _has_transaction_signal(title):
        # A dated delay plus a question about collapse is a live status update,
        # even though it must not be promoted to a terminal failed outcome.
        return True
    if _is_named_pre_signing_acquisition_headline(title):
        return True
    if _is_comprehensive_ip_business_acquisition(title, text):
        return True
    if _is_named_corporate_acquisition_headline(title):
        return True
    if is_named_business_transfer_transaction(title):
        return True
    if _is_active_sale_deadline_headline(title):
        return True
    if _is_prs_control_transfer_update(title, text):
        return True
    if _confirmed_headline_transaction_tags(title):
        return True
    lowered_title = title.lower()
    if re.search(
        r"^[^,，]{2,60}\s*[,，]\s*[\"'‘’“”]?"
        r"[가-힣a-z0-9&.㈜-]{2,40}[\"'‘’“”]?\s+품는다",
        lowered_title,
        flags=re.IGNORECASE,
    ):
        return True
    if (
        any(term in lowered_title for term in ("인수", "매각", "합병"))
        and "본계약" in lowered_title
        and any(
            term in lowered_title
            for term in ("연기", "지연", "미정", "불확실", "난항")
        )
    ):
        # A delayed signing is still a material status update for a named
        # transaction even though it is not a completed milestone.
        return True
    if _is_concrete_joint_acquisition_headline(title):
        return True
    if _is_current_sale_with_background_failure(title):
        return True
    if _is_unqualified_control_transaction_headline(title):
        return True
    if _has_failed_deal_signal(title) and _has_transaction_signal(title):
        return True
    if (
        "매각" in lowered_title
        and (
            "협상" in lowered_title
            or (
                "결론" in lowered_title
                and any(
                    term in lowered_title
                    for term in ("날까", "임박", "이번엔")
                )
            )
        )
    ):
        return True
    if any(
        term in lowered_title
        for term in (
            "본입찰",
            "예비입찰",
            "우선협상대상자",
            "실사 착수",
            "실사 돌입",
            "계약 체결",
            "인수 추진",
            "공동 인수",
            "공동인수",
            "인수 컨소시엄",
            "인수 완료",
            "거래 종결",
        )
    ):
        return True
    if _has_strong_transaction_signal(title) or _is_concrete_amount_acquisition_headline(title):
        return True
    headline_terms = ["인수", "매각", "합병", "공개매수", "경영권", "지분", "입찰", "실사", "우선협상", "m&a"]
    return any(term in lowered_title for term in headline_terms) and _has_strong_transaction_signal(text)


def _is_named_corporate_acquisition_headline(title: str) -> bool:
    """A named corporate object remains a deal without the suffix '추진'."""
    match = re.fullmatch(
        r"(?P<buyer>[가-힣A-Za-z0-9&.]{2,30})\s*[,，]\s*"
        r"[^,，.!?…]{0,60}(?:개발사|제조사|운용사|기업|업체|회사)\s+"
        r"(?P<target>[가-힣A-Za-z0-9&.]{2,30})\s+인수",
        title.strip(),
    )
    if not match or re.search(r"과거|지난해|작년|회고|기념|사례|당시|인수했던", title):
        return False
    return all(is_plausible_transaction_entity(name, title=title)
               for name in (match["buyer"], match["target"]))


def _is_active_sale_deadline_headline(title: str) -> bool:
    """Keep a named live sale whose current fact is a dated process deadline."""

    headline = re.sub(r"^\[[^\]]+\]\s*", "", title).lower()
    if "매각" not in headline:
        return False
    if not re.search(r"\d{1,2}\s*월\s*\d{1,2}\s*일까지", headline):
        return False
    if not any(
        term in headline
        for term in (
            "총력전",
            "매각 절차",
            "입찰",
            "인수자",
            "원매자",
            "제출 기한",
        )
    ):
        return False
    return bool(
        re.match(
            r"^[\"'‘’“”]?[가-힣a-z0-9&.+㈜\-]{2,40}(?:에|은|는|이|가)",
            headline,
            flags=re.IGNORECASE,
        )
    )


def _is_prs_control_transfer_update(title: str, text: str) -> bool:
    """Keep a PRS sale only when the current facts affirm a control change."""

    lowered_title = title.lower()
    lowered_text = text.lower()
    if not any(term in lowered_title for term in ("prs", "주가수익스왑")):
        return False
    if not (
        any(term in lowered_title for term in ("지분", "주식"))
        and any(term in lowered_title for term in ("매각", "처분"))
    ):
        return False
    return bool(
        re.search(
            r"(?:이번\s*매각|매각\s*후).{0,30}"
            r"(?:최대주주가.{0,12}(?:변경된다|바뀐다)|"
            r"경영권.{0,20}(?:넘어간다|이전된다)|"
            r"최대주주\s*지위.{0,12}(?:상실한다|유지\s*못))",
            lowered_text,
        )
    )


def _is_current_transaction_litigation_outcome(title: str) -> bool:
    lowered = title.lower()
    compact = re.sub(r"[\s·ㆍ/()\\[\\],:'\"“”‘’_-]+", "", lowered)
    transaction_litigation = re.search(
        r"(?:합병|인수|매각|거래|공개매수).{0,20}"
        r"(?:무효소송|취소소송|금지소송|가처분|소송|재판|판결)",
        compact,
    )
    return bool(
        transaction_litigation
        and any(
            term in compact
            for term in ("기각", "인용", "각하", "판결", "선고", "승소", "패소")
        )
    )


def _is_acquisition_financing_article(title: str) -> bool:
    lowered = title.lower()
    if "인수" not in lowered or _is_acquisition_financing_commentary_noise(title):
        return False
    return any(term in lowered for term in ["인수금융", "인수 자금", "인수자금", "조달 추진", "자금 조달"])


def _is_board_change_noise(text: str) -> bool:
    lowered = text.lower()
    if not any(term in lowered for term in ["board change", "이사회", "사외이사", "이사회 합류", "이사회 분석"]):
        return False
    return not any(term in lowered for term in ["지분 투자", "지분투자", "추가 투자", "추가투자", "투자유치", "주식양수도", "타법인주식", "경영권"])


def _is_startup_profile_or_personnel_noise(text: str) -> bool:
    lowered = text.lower()
    if _has_startup_funding_signal(text) or _has_capital_market_signal(text) or _has_strategic_investment_signal(text):
        return False
    if _has_strong_transaction_signal(text):
        return False
    profile_terms = [
        "#시큐리티 포커스",
        "포커스",
        "인터뷰",
        "기술 개발",
        "기술개발",
        "시장 확장",
        "시장 공략",
        "시장 진출",
        "사업 확장",
        "골다공증 선별",
        "ai 두뇌",
        "데이터 병목",
        "대표 합류",
        "임원 영입",
        "인사",
        "프로필",
    ]
    if not any(term in lowered for term in profile_terms):
        return False
    return any(term in lowered for term in ["스타트업", "벤처", "vc", "ipo", "투자", "라인게임즈", "에스원"])


def _is_naver_dunamu_delay_or_regulatory(text: str) -> bool:
    lowered = text.lower()
    has_naver = any(term in lowered for term in ["네이버", "네이버파이낸셜", "네이버페", "naver"])
    has_dunamu = "두나무" in lowered
    if not (has_naver and has_dunamu):
        return False
    return any(term in lowered for term in ["공정위", "기업결합", "합병", "주식교환", "주식이전", "연기", "미뤘", "밀린", "의견 조회"])


def _is_capital_market_roundup_noise(text: str, *, title: str | None = None) -> bool:
    lowered = text.lower()
    headline = (title or text).lower()
    if any(
        term in lowered
        for term in [
            "리그테이블",
            "league table",
            "주관 1위",
            "주관사 순위",
            "주간투자동향",
            "주간 투자동향",
            "주간 투자 동향",
        ]
    ):
        return True
    if _is_multi_company_ipo_roundup_headline(headline):
        return True
    has_ipo_topic = any(term in headline for term in ["ipo", "기업공개", "공모주", "코스피", "코스닥"])
    if not has_ipo_topic:
        return False
    if _has_concrete_ipo_milestone_headline(headline):
        return False
    if re.search(r"(?:한|두|세|\d+)\s*(?:곳|건)(?:에)?\s*(?:그친|불과)", headline):
        return True
    commentary_terms = [
        "상반기 ipo",
        "하반기 ipo",
        "ipo도 반토막",
        "ipo 급감",
        "ipo 불황",
        "ipo 순위",
        "ipo 주관사",
        "ipo 주간사",
        "주관사 달성",
        "주간사 우선",
        "주관사 목표",
        "ipo 시장 전망",
        "ipo 시장 분석",
        "ipo 시장 침체",
        "ipo 가뭄",
        "ipo 시장",
        "공모시장 냉기",
        "공모 시장 냉기",
        "공모주 펀드",
        "공모주펀드",
        "공모주 시장",
        "연간 공모",
        "공모주 시장 전망",
        "공모주 시장 침체",
        "상반기 ipo 반토막",
        "중복상장 규제",
        "속도 조절론",
        "ipo 엑스레이",
        "분석_ipo예비심사",
        "ib는 깜깜",
        "ib업계는 깜깜",
        "ipo 대어",
        "상장 대어",
        "오버행",
        "고평가 논란",
        "ipo 현장터치",
        "ipo 두각",
    ]
    if any(term in headline for term in commentary_terms):
        return True
    vague_progress_terms = [
        "ipo 본격화",
        "ipo 절차 본격화",
        "ipo 시동",
        "ipo 재시동",
        "ipo 채비",
        "상장 본격화",
        "상장 시동",
        "상장 재시동",
        "상장 채비",
        "상장 도전",
        "상장 속도",
    ]
    if any(term in headline for term in vague_progress_terms):
        return not _has_concrete_ipo_milestone_headline(lowered)
    return False


def _is_multi_company_ipo_roundup_headline(title: str) -> bool:
    """Identify aggregate IPO milestone stories that cover several issuers."""

    lowered = title.lower()
    if not any(term in lowered for term in ["ipo", "기업공개", "상장", "예비심사", "예심"]):
        return False
    if re.search(r"(?:(?:\d+|두|세)\s*개사|여러\s*기업)", lowered):
        return True
    if re.search(r"\[\s*\d{1,2}월\s*상장예비심사", lowered):
        return True
    if lowered.rstrip().endswith("등") and title.count(",") >= 2:
        return True

    aggregate_terms = [
        "중복상장",
        "병목 해소",
        "문턱 넘은",
        "면모",
        "나란히",
        "동시에",
        "무더기",
        "잇따라 승인",
        "잇따라 통과",
    ]
    has_multiple_named_parties = (
        "·" in title
        or bool(re.search(r"[^,]+(?:와|과)\s+[^,]+", title))
        or bool(re.search(r"(?:\d+|두|세|여러)\s*(?:곳|기업)", lowered))
    )
    return has_multiple_named_parties and any(term in lowered for term in aggregate_terms)


def _has_concrete_ipo_milestone_headline(title: str) -> bool:
    lowered = title.lower()
    if "임박" in lowered and any(
        term in lowered
        for term in ("증권신고서", "상장예심", "상장 예심")
    ):
        return False
    if re.search(
        r"(?:스팩|spac)\d*호?.{0,25}합병.{0,25}"
        r"(?:예비심사|예심)\s*(?:청구|신청|승인|통과)",
        lowered,
    ):
        return True
    milestone_terms = [
        "상장예비심사 청구",
        "상장 예비심사 청구",
        "상장예심 청구",
        "상장 예심 청구",
        "상장예비심사 신청",
        "상장 예비심사 신청",
        "상장예심 신청",
        "상장 예심 신청",
        "상장예비심사 통과",
        "상장 예비심사 통과",
        "상장예심 통과",
        "상장 예심 통과",
        "상장예비심사를 통과",
        "상장 예비심사를 통과",
        "상장예심을 통과",
        "상장 예심을 통과",
        "상장예비심사 승인",
        "상장 예비심사 승인",
        "상장예심 승인",
        "상장 예심 승인",
        "상장예비심사를 승인",
        "상장 예비심사를 승인",
        "증권신고서 제출",
        "공모가 확정",
        "수요예측 착수",
        "수요예측 실시",
        "일반청약",
        "공모 청약",
        "신규상장",
        "상장 승인",
        "상장일 확정",
        "상장 철회",
        "상장 취하",
        "상장 연기",
        "스팩 합병",
        "스팩합병",
        "spac 합병",
    ]
    return any(term in lowered for term in milestone_terms)


def _is_startup_market_commentary_noise(
    text: str,
    *,
    include_adverse: bool = True,
) -> bool:
    lowered = text.lower()
    if include_adverse and _has_negative_startup_deal_context(text):
        return True
    if any(term in lowered for term in ["전략적 투자", "지분 투자", "1대 주주", "1대주주", "최대주주"]):
        return False
    if _has_startup_funding_signal(text) or ("스팩" in text and "합병" in text):
        return False
    if _has_strong_transaction_signal(text):
        return False
    return any(term.lower() in lowered for term in STARTUP_MARKET_COMMENTARY_NOISE_TERMS)


def _is_foreign_startup_funding_noise(text: str) -> bool:
    lowered = text.lower()
    if any(term in lowered for term in KNOWN_FOREIGN_STARTUP_TERMS):
        return not any(term.lower() in lowered for term in KOREAN_CONTEXT_TERMS)
    foreign_terms = [
        "미국",
        "美",
        "중국",
        "中",
        "일본",
        "日",
        "독일",
        "獨",
        "영국",
        "英",
        "프랑스",
        "유럽",
        "캐나다",
        "호주",
        "싱가포르",
        "베트남",
        "글로벌",
        "소뱅",
        "메타",
        "실리콘밸리",
    ]
    if not any(term.lower() in lowered for term in foreign_terms):
        return False
    if any(term.lower() in lowered for term in KOREAN_CONTEXT_TERMS):
        return False
    return True


def _is_startup_support_program_noise(text: str) -> bool:
    lowered = text.lower()
    support_terms = [
        "투자유치 지원",
        "투자 유치 지원",
        "투자유치를 지원",
        "투자 유치를 지원",
        "투자유치 역량",
        "투자유치 프로그램",
        "투자유치 설명회",
        "투자유치 상담",
        "투자 연계 지원",
        "창업 지원",
        "스타트업 육성",
        "기업 육성",
        "보육 프로그램",
        "데모데이",
        "업무협약",
    ]
    has_funding_support_action = bool(
        re.search(
            r"투자\s*유치.{0,12}(?:밀착\s*)?지원",
            lowered,
        )
    )
    if not any(term in lowered for term in support_terms) and not has_funding_support_action:
        return False
    completed_funding_terms = [
        "투자를 유치했다",
        "투자 유치 완료",
        "투자유치 완료",
        "투자받았다",
        "투자를 받았다",
        "억원 투자 유치",
        "억 원 투자 유치",
        "시리즈a 투자 유치",
        "시리즈b 투자 유치",
        "시리즈c 투자 유치",
        "시드 투자 유치",
    ]
    return not any(term in lowered for term in completed_funding_terms)


def _is_boston_dynamics_existing_holder_investment(text: str) -> bool:
    lowered = text.lower()
    has_investee = "보스턴다이나믹스" in lowered or "boston dynamics" in lowered
    has_holder = any(term in lowered for term in ["현대차", "현대자동차", "정의선"])
    has_investment = any(term in lowered for term in ["추가 투자", "추가투자", "지분 확대", "지분 늘", "유상증자 참여"])
    return has_investee and has_holder and has_investment


def _is_public_investment_attraction_noise(title: str, text: str) -> bool:
    lowered_title = title.lower()
    lowered_text = text.lower()
    if not any(term in lowered_title for term in ["투자 유치", "투자유치"]):
        return False
    public_terms = ["시장", "도지사", "지자체", "광역시", "시청", "도청", "경제자유구역", "현안 해결", "광폭 행보"]
    if not any(term in lowered_title for term in public_terms):
        return False
    funding_terms = ["시드", "프리a", "시리즈", "series", "벤처캐피탈", "벤처스", "투자조합"]
    return not any(term in lowered_text for term in funding_terms)


def _is_governance_noise(text: str) -> bool:
    lowered = text.lower()
    if _has_strong_transaction_signal(text):
        return False
    return any(term.lower() in lowered for term in GOVERNANCE_NOISE_TERMS)


def _has_negative_startup_deal_context(text: str) -> bool:
    lowered = text.lower()
    if any(
        term in lowered
        for term in [
            "투자유치나 ipo가 아닌",
            "투자 유치나 ipo가 아닌",
            "투자유치가 아닌",
            "투자 유치가 아닌",
            "ipo가 아닌",
            "기업공개가 아닌",
        ]
    ):
        return True
    has_unclosed_fundraising = any(
        term in lowered
        for term in (
            "투자유치 중",
            "투자 유치 중",
            "투자유치 추진",
            "투자 유치 추진",
            "투자유치 시동",
            "투자 유치 시동",
        )
    )
    has_adverse_outcome = any(
        term in lowered
        for term in (
            "사기 의혹",
            "투자 중단",
            "투자유치 중단",
            "투자 유치 중단",
            "투자유치 무산",
            "투자 유치 무산",
            "감사 착수",
            "대표·cfo도 떠났다",
            "대표와 cfo도 떠났다",
        )
    )
    has_completed_funding = any(
        term in lowered
        for term in (
            "투자유치 완료",
            "투자 유치 완료",
            "투자유치 성공",
            "투자 유치 성공",
            "투자를 유치했다",
            "투자를 유치해",
        )
    )
    return has_unclosed_fundraising and has_adverse_outcome and not has_completed_funding
