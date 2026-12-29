from __future__ import annotations

from newsclipper.funding_valuation import funding_value_issuer, verified_pre_money
from newsclipper.proposal_clusters import proposal
from newsclipper.sale_packages import sale_package
from newsclipper.subsidiary_closing import closing_appointments, subsidiary_closing
from newsclipper.market_subjects import absorption_pair
from newsclipper.transaction_evidence import merger_withdrawal_demand

from newsclipper.sale_objects import named_share_sale, reported_board_decision, subsidiary_sale
from newsclipper.tender_responses import pending_tender
from newsclipper.editorial_updates import (
    bidder_entry,
    company_denied_sale, corrected_owner_date, disclosed_family_gift, is_owner_date_field,
    loi_receipt, loi_submission_headline, supervision_topic,
)

import html
import hashlib
import json
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from newsclipper import regex as re
from newsclipper.tender_results import result_for_items, result_terms
from newsclipper.tender_refiling import renewed_tender
from newsclipper.transaction_dossiers import displayed_disposal_prices, internal_merger_terms
from newsclipper.dedupe import independent_publisher_count
from newsclipper.termination_evidence import termination_evidence
from newsclipper.acquisition_approval import pending_acquisition
from newsclipper.reported_milestones import reviewed_acquisition_pair, supporting_transaction_filing
from newsclipper.tracked_agreements import agreement_for_items, credited_followup, direct_contract_url
from newsclipper.target_market import (
    foreign_target_signal,
    needs_participant_review,
    korean_unlocated_target_signal,
    foreign_only_transaction_text,
    foreign_partner_buyer,
    foreign_transaction_signal,
    target_market_label,
)
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence, bank_control_plan
from newsclipper.amounts import (
    NON_CONSIDERATION_ROLES,
    financing_or_valuation_role,
    KOREAN_WON_AMOUNT_PATTERN,
    format_korean_won_amount,
    is_bid_offer_amount,
    iter_korean_won_amounts,
    korean_won_amounts_compatible,
    parse_korean_won_amount,
)
from newsclipper.entity_identity import acronym_to_hangul, compact_entity_text
from newsclipper.property_assets import (
    dart_property_vehicle_filing,
    has_corporate_transaction_headline,
    is_property_asset_headline,
)
from newsclipper.company_extractor import (
    VOTING_CAP_CHANGE, named_people,
    clean_company_candidate, extract_companies, explicit_funding_investors, explicit_funding_recipient, proposed_stake_sale,
    korean_name_stem, snippet_declared_korean_parties,
    headline_primary_transaction_clause,
    headline_primary_transaction_target,
    governance_succession_evidence, is_plausible_transaction_entity,
    personal_stake_transaction_parties, business_unit_transaction_evidence,
    largest_shareholder_change_parties,
    shareholder_engagement_evidence,
    acquisition_participation_evidence,
    paid_new_share_owner_evidence,
)
from newsclipper.event_semantics import (
    minority_sale_proposal_adviser,
    spac_merger_vote_passed,
    completed_spac_milestones,
    amount_is_share_cancellation,
    has_confirmed_regulatory_approval,
    has_non_transaction_amount_context,
    is_fund_closing_context,
    is_owner_stake_tender_offer,
    is_self_tender_offer,
    self_tender_issuer,
    is_transaction_education_event,
    is_tax_reform_policy_title,
)
from newsclipper.diligence import diligence_schedule, visible_diligence_month
from newsclipper.event_history import (
    regulatory_deadline,
    unpriced_acquisition_response,
    negotiated_price_only,
    filing_headline_facts,
    _canonical_decimal_text,
    _current_named_executive_departure,
    _confirmed_news_stake_ratio_facts,
    _has_explicit_transaction_price_revision,
    _capital_market_pending_status_facts,
    _capital_market_status_facts,
    _policy_status_facts,
    bear_hug_stage,
    visible_priced_purchase_contract,
    rollover_followup_title,
    visible_signed_purchase_parties,
    _price_facts,
    _amount_is_bound_capital_spending,
    cluster_event_aliases,
    history_event_id,
    material_event_facts,
    price_facts_are_currency_equivalent,
)
from newsclipper.dart_details import is_dart_schema_label_value
from newsclipper.issues import (
    abandoned_ipo_buyout_target,
    bidder_withdrawal_event_key,
    IssueCluster,
    canonical_company_name,
    entity_identity_context,
    entity_name_variants,
    event_item_chronology_key,
    funding_amount_review,
    funding_headline_rounds,
    funding_rounds_in_text,
    issue_debug,
    source_bound_inquiry_parties,
    sort_event_items_for_representative,
)
from newsclipper.item_quality import is_photo_caption, representative_sort_key
from newsclipper.geography_evidence import (
    all_headline_subjects_verified_foreign, validated_geography_parties, validated_geography_subjects,
    transaction_asset_location, transaction_geography_headline,
    current_cross_market_tender_connection, domestic_open_sale_target,
)
from newsclipper.filing_names import disclosure_names, filing_display_text, has_display_name
from newsclipper.filing_summaries import corrected_share_schedule, filing_summary_title, option_correction_terms
from newsclipper.filing_parties import is_form_label
from newsclipper.models import Briefing, ClassifiedItem
from newsclipper.preflight import canonical_article_url, coalesce_history_event_clusters
from newsclipper.sources.title_recovery import complete_headline_prefix, is_truncated_title
from newsclipper.transaction_pairs import displayed_party_aliases
from newsclipper.same_event_reports import corroborated_holder_result
from newsclipper.taxonomy import (
    COMBINATION_APPROVAL_STAGE,
    STATUS_REGULATORY_APPROVED,
    split_launch_entity,
    CONTROL_INTERNAL_REORGANIZATION,
    EVENT_GOVERNANCE,
    EVENT_IPO,
    EVENT_MARKET_INSIGHT,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_REVIEW,
    EVENT_STARTUP_FUNDING,
    GEO_CROSS_BORDER,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    GEO_INBOUND,
    GEO_KOREA_RELATED,
    GEO_OUTBOUND,
    GEO_UNKNOWN,
    FOREIGN_ACTOR_TERMS,
    FOREIGN_CONTEXT_TERMS,
    KOREAN_PARTY_TERMS,
    ROLE_FILING,
    ROLE_REACTION,
    ROLE_REGULATORY,
    ROLE_ROUNDUP,
    current_event_evidence_text,
    current_transaction_clause,
    is_future_transaction_completion,
    has_partial_transaction_completion,
    merger_closing_clause,
    current_consortium_participants,
    effective_event_type,
    effective_geography,
    effective_story_role,
    verified_transaction_geography,
    is_hypothetical_regulatory_analysis,
    is_material_governance_analysis,
    is_explicit_internal_business_transfer,
    is_transaction_enforcement_event,
    is_corporate_hierarchy_reorganization,
    tender_offer_claim_context,
    named_governance_subject,
    is_general_succession_guidance,
    is_material_legal_reform_event,
    is_tentative_transaction_milestone,
)


CROSS_BORDER_SECTION = "해외 PE/크로스보더"
MA_TRANSACTION_SECTION = "M&A 거래"
MA_DOMESTIC_SECTION = "M&A · 국내 거래"
MA_CROSS_BORDER_SECTION = "M&A · 한국 연계 크로스보더"
MA_KOREA_RELATED_SECTION = "M&A · 한국 연계"
MA_GLOBAL_SECTION = "M&A · 해외 거래"
MA_UNKNOWN_GEOGRAPHY_SECTION = "M&A · 지역 확인 필요"
TELEGRAM_MA_SECTION = "M&A · 지역 확인 중"
TELEGRAM_MA_DOMESTIC_SECTION = "국내 M&A"
TELEGRAM_MA_CROSS_BORDER_SECTION = "한국 연계 M&A"
TELEGRAM_MA_GLOBAL_SECTION = "해외 주요 M&A"
REORGANIZATION_SECTION = "기업재편"
TELEGRAM_MA_SECTIONS = {
    TELEGRAM_MA_DOMESTIC_SECTION, TELEGRAM_MA_CROSS_BORDER_SECTION,
    TELEGRAM_MA_GLOBAL_SECTION, TELEGRAM_MA_SECTION,
}
MARKET_INSIGHT_SECTION = "시장 동향·업계 해설"
MINORITY_EQUITY_SECTION = "지분투자"
STARTUP_FUNDING_SECTION = "스타트업 자금조달"
IPO_SECTION = "IPO·자본시장"
REGULATORY_GOVERNANCE_SECTION = "경영권·규제 업데이트"
TELEGRAM_STARTUP_IPO_SECTION = "스타트업·IPO"
TELEGRAM_GOVERNANCE_SECTION = "지배구조·상속·승계"
LEGAL_POLICY_SECTION = "법·제도"
DART_SECTION = "주요 공시"
CORE_SECTION_TITLE = "오늘의 하이라이트"
# Backward-compatible import aliases. These names were previously both stage
# values and display sections; callers should now prefer the explicit names.
STRATEGIC_INVESTMENT_SECTION = MINORITY_EQUITY_SECTION
STARTUP_VC_SECTION = STARTUP_FUNDING_SECTION
DEAL_STAGES = {"진행 중 딜/매각설", "확정 딜/공시", "딜 무산/후속"}
REGULATORY_GOVERNANCE_STAGES = {"공정위/규제", COMBINATION_APPROVAL_STAGE, "지배구조/승계"}
SECTION_ORDER = [
    MA_DOMESTIC_SECTION,
    MARKET_INSIGHT_SECTION,
    MA_CROSS_BORDER_SECTION,
    MA_KOREA_RELATED_SECTION,
    MA_GLOBAL_SECTION,
    MA_UNKNOWN_GEOGRAPHY_SECTION,
    MA_TRANSACTION_SECTION,
    MINORITY_EQUITY_SECTION,
    STARTUP_FUNDING_SECTION,
    IPO_SECTION,
    REGULATORY_GOVERNANCE_SECTION,
    "확인 필요",
    DART_SECTION,
]
TELEGRAM_SECTION_ORDER = [
    TELEGRAM_MA_DOMESTIC_SECTION,
    TELEGRAM_MA_CROSS_BORDER_SECTION,
    TELEGRAM_MA_GLOBAL_SECTION,
    TELEGRAM_MA_SECTION,
    REORGANIZATION_SECTION,
    MARKET_INSIGHT_SECTION,
    MINORITY_EQUITY_SECTION,
    TELEGRAM_STARTUP_IPO_SECTION,
    TELEGRAM_GOVERNANCE_SECTION,
    LEGAL_POLICY_SECTION,
    "확인 필요",
    DART_SECTION,
]
KST = timezone(timedelta(hours=9))
# Korea-linked M&A receives the first slots of the shared editorial budget.
# Purely foreign deals additionally have a small, independently applied cap.
TELEGRAM_TOTAL_CARD_LIMIT = 40
TELEGRAM_CONTINUATION_SECTIONS = {
    TELEGRAM_MA_DOMESTIC_SECTION, TELEGRAM_MA_CROSS_BORDER_SECTION,
    MARKET_INSIGHT_SECTION, TELEGRAM_GOVERNANCE_SECTION, LEGAL_POLICY_SECTION,
}
TELEGRAM_OVERSEAS_CARD_LIMIT = 3
TELEGRAM_SELECTION_PRIORITY = [
    TELEGRAM_MA_DOMESTIC_SECTION,
    TELEGRAM_MA_CROSS_BORDER_SECTION,
    TELEGRAM_MA_SECTION,
    TELEGRAM_MA_GLOBAL_SECTION,
    DART_SECTION,
    REORGANIZATION_SECTION,
    MINORITY_EQUITY_SECTION,
    MARKET_INSIGHT_SECTION,
    TELEGRAM_STARTUP_IPO_SECTION,
    TELEGRAM_GOVERNANCE_SECTION,
    LEGAL_POLICY_SECTION,
    "확인 필요",
]
OVERSEAS_MAJOR_DEAL_MIN_WON = 1_000_000_000_000
OVERSEAS_MAJOR_DEAL_MIN_USD = 1_000_000_000
# Currency-specific editorial cutoffs, not equivalent values or a live FX rate.
HEADLINE_AMOUNT_BOUNDARY_RE = re.compile(
    r"\d+(?:\.\d+)?\s*조(?:\s*\d+(?:\.\d+)?\s*억)?\s*(?:원)?"
    r"|\d+(?:\.\d+)?\s*억\s*(?:원|(?:미\s*)?달러)"
    r"|\d+(?:\.\d+)?\s*만\s*(?:원|(?:미\s*)?달러)"
    r"|\d+(?:\.\d+)?\s*(?:미\s*)?달러"
    r"|(?:us)?\$\s*\d+(?:\.\d+)?\s*"
    r"(?:billion|bn|million|mn|b|m)\b",
    flags=re.IGNORECASE,
)
TELEGRAM_SIMILAR_LINK_LIMIT = 3
TELEGRAM_RELATED_COMPANY_LIMIT = 2
TELEGRAM_MAX_LINK_URL_LENGTH = 1800
KOREAN_COUNTRY_CODES = {"KR", "KOR", "KOREA", "SOUTH KOREA"}
TELEGRAM_KOREAN_BEST_FIT_TERMS = (
    *KOREAN_PARTY_TERMS,
    "cj제일제당",
    "kdb생명",
    "토스",
    "토스페이먼츠",
    "흥국생명",
    "한투",
)
TELEGRAM_FOREIGN_BEST_FIT_TERMS = (
    *FOREIGN_ACTOR_TERMS,
    *FOREIGN_CONTEXT_TERMS,
    "fifa",
    "uefa",
    "테일러메이드",
    "공차",
    "월드컵",
    # 12/02: "글로벌" (글로벌 사모펀드 베인캐피탈, 글로벌 핸드백 ODM 1위) is an
    # adjective, not a country; it sent 새마을금고–시몬느자산운용 abroad.
)
TITLE_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9&]+")
TOPIC_STOPWORDS = {
    "사설",
    "칼럼",
    "기고",
    "오피니언",
    "단독",
    "속보",
    "인수",
    "매각",
    "합병",
    "공개매수",
    "우선협상대상자",
    "우선협상",
    "대상자",
    "선정",
    "완료",
    "추진",
    "검토",
    "본격화",
    "진행",
    "공동",
    "개발",
    "사업",
    "계약",
    "체결",
    "공시",
    "관련",
    "가능성",
    "대상",
    "이번",
    "기업",
    "중소기업",
    "승계",
    "가업",
    "사례",
    "일본",
    "수익성",
    "지원",
    "성장",
    "활성화",
    "IPO",
    "ipo",
    "상장",
    "공모주",
    "스팩",
    "SPAC",
    "spac",
    "청약",
    "흥행",
    "최대",
    "규모",
    "예상",
    "주식",
    "투자자",
}
GENERIC_COMPANY_TOKENS = {"시장", "투자자", "공모", "상장", "증시", "자금", "영향", "예상", "정부", "업계"}
TELEGRAM_COMPANY_NOISE_TOKENS = GENERIC_COMPANY_TOKENS | {
    "관계자",
    "관련 관계자",
    "금리",
    "경향",
    "당국",
    "전망",
    "대표",
    "회장",
    "기자",
    "보도",
    "기사",
    "뉴스",
    "언론",
    "언론사",
    "경향신문",
    "연합뉴스",
    "소식",
    "관련",
    "인수",
    "매각",
    "투자",
    "기업",
    "회사",
    "대상",
    "후보",
    "업체",
    # 문장에서 회사명처럼 잘려 들어온 역할어·서술어·일반명사
    "병행해",
    "나머지",
    "기존",
    "법령상",
    "선정하고",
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
    "대표이사",
    "양수인",
    "양도인",
    "매수인",
    "매도인",
    "사업",
    "사업부",
    "본사",
    "개정안",
    "법안",
    "단독",
    "부문",
    "소재",
    "스팩",
    "spac",
    "계열",
    "투자사",
    "시행사",
    "펀드",
    "법인",
    "신주",
    "기존주주",
    # 실제 dry-run에서 여러 기사에 반복돼 회사로 잘못 승격된 표현
    "글로벌",
    "1분기",
    "방식만으로도",
    "지난",
    "기술기업들도",
    "공개",
    "발송했다",
    "개방형",
    "롤오버",
    "이후에도",
    "지배주주가",
    "양수도주식수",
    "생년월일또는법인등록번호등",
    "구성과",
    "매각하면서도",
    "내역",
    "상장폐지와",
    "당시",
}
TELEGRAM_COMPANY_HINT_RE = re.compile(
    r"(?:그룹|홀딩스|산업|전자|건설|금융|캐피탈|인베스트먼트|자산운용|벤처스|테크|로지스|"
    r"바이오|제약|화학|에너지|증권|은행|보험|상사|공사|코퍼레이션|엔터테인먼트|"
    r"모빌리티|솔루션|시스템|네트웍스|미디어|파트너스|캐피털|"
    r"inc\.?|ltd\.?|corp\.?|corporation|capital|holdings|partners)$",
    flags=re.IGNORECASE,
)
GLOBAL_INVESTOR_TERMS = {
    "칼라일",
    "carlyle",
    "kkr",
    "블랙스톤",
    "blackstone",
    "베인캐피탈",
    "bain capital",
    "tpg",
    "브룩필드",
    "brookfield",
    "eqt",
    "어피너티",
    "affinity",
    "워버그핀커스",
    "warburg pincus",
    "아폴로",
    "apollo",
    "아레스",
    "ares",
    "오크트리",
    "oaktree",
    "맥쿼리",
    "macquarie",
    "gic",
    "테마섹",
    "temasek",
    "무바달라",
    "mubadala",
    "adia",
    "qia",
    "cppib",
    "mbk",
    "mbk파트너스",
}
FOREIGN_CONTEXT_TERMS = {
    "외국계",
    "해외",
    "미국",
    "美",
    "일본",
    "日",
    "중국",
    "中",
    "영국",
    "英",
    "유럽",
    "독일",
    "프랑스",
    "캐나다",
    "호주",
    "홍콩",
    "싱가포르",
    "베트남",
    "인도",
    "동남아",
    "중동",
    "아프리카",
    "u.a.e",
    "uae",
    "사우디",
}
KOREAN_COUNTERPARTY_TERMS = {
    "국내",
    "한국",
    "韓",
    "K-",
    "코리아",
    "삼성",
    "현대",
    "sk",
    "lg",
    "롯데",
    "한화",
    "cj",
    "gs",
    "두산",
    "포스코",
    "네이버",
    "카카오",
    "쿠팡",
    "db",
    "kb",
    "신한",
    "하나",
    "우리",
    "nh",
    "메리츠",
    "교보",
    "미래에셋",
}
CROSS_BORDER_TRANSACTION_TERMS = {
    "인수",
    "매각",
    "합병",
    "지분",
    "m&a",
    "인수금융",
    "본입찰",
    "예비입찰",
    "우선협상",
    "실사",
    "인수전",
    "품었다",
    "품어",
    "새 주인",
    "새주인",
}
GLOBAL_FUND_INVESTMENT_TERMS = {
    "투자유치",
    "프리ipo",
    "사모대출",
    "크레딧",
    "대출",
    "자금지원",
    "인수금융",
}
GLOBAL_COMPANY_CROSS_BORDER_TERMS = {
    "스타벅스",
    "starbucks",
}


@dataclass(slots=True)
class TelegramCluster:
    representative: ClassifiedItem
    items: list[ClassifiedItem]


@dataclass(slots=True)
class FilingPresentationBundle:
    """A proved filing package, not a replacement for its legal event IDs."""

    clusters: list[IssueCluster]
    parent: ClassifiedItem
    survivor: str
    targets: list[str]
    effective_date: str
    filings: list[ClassifiedItem]
    coverage: list[ClassifiedItem] = field(default_factory=list)

    def filing_label(self, item: ClassifiedItem) -> str:
        evidence = _filing_merger_evidence(item)
        if evidence and len(evidence[2]) == 1:
            return filing_display_text(item.item, evidence[2][0][1] + " 합병 결정")
        return filing_display_text(item.item, item.item.title)

    @property
    def title(self) -> str:
        return filing_display_text(self.parent.item, f"{self.survivor}, 계열 {len(self.targets)}사 합병 결정")

    @property
    def details(self) -> list[str]:
        targets = "합병 대상: " + ", ".join(self.targets)
        for filing in self.filings:
            targets = filing_display_text(filing.item, targets)
        return [targets, "합병기일: " + self.effective_date]


@dataclass(slots=True)
class AcquisitionPresentationBundle:
    parent: IssueCluster
    participants: list[tuple[IssueCluster, ClassifiedItem, dict]]
    holding_filings: list[tuple[IssueCluster, ClassifiedItem, dict]] = field(default_factory=list)
    appointments: list[IssueCluster] = field(default_factory=list)

    @property
    def clusters(self) -> list[IssueCluster]:
        return [self.parent, *(cluster for cluster, _item, _evidence in self.participants),
                *(cluster for cluster, _item, _evidence in self.holding_filings), *self.appointments]


def _holding_legal_name_pattern(value: str) -> str:
    """Local spelling matching only; never equate a holdco and its subsidiary."""
    names = [re.sub(r"\([^()]*\)", "", value).strip(), *re.findall(r"\(([^()]+)\)", value)]
    names += [re.sub(r"(?:유한회사|주식회사|\bLimited|\bLtd\.?)$", "", name, flags=re.I).strip() for name in names]
    return "(?:" + "|".join(
        "".join(re.escape(character) + r"\s*" for character in re.sub(r"\s+", "", name))
        for name in sorted(set(names), key=len, reverse=True) if len(re.sub(r"\s+", "", name)) >= 3
    ) + ")"


def _share_count_value(value: str) -> int | None:
    value = re.sub(r"[,\s]", "", value)
    match = re.fullmatch(r"(?:(\d+)억)?(?:(\d+)만)?(\d+)?", value)
    if not match or not any(match.groups()):
        return None
    return int(match[1] or 0) * 100_000_000 + int(match[2] or 0) * 10_000 + int(match[3] or 0)


def _holding_filing_evidence(parent: IssueCluster, filing: IssueCluster) -> dict:
    """Prove the same acquisition via issuer, legal relationship, shares/date.

    This is a display association. Distinct legal targets and event histories
    survive; a shared issuer or a parent/subsidiary relationship alone cannot
    absorb another holding-company transaction.
    """
    if (len(filing.items) != 1 or filing.items[0].item.origin != "dart"
            or not any(item.item.origin != "dart" for item in parent.items)
            or effective_event_type(_cluster_editorial_item(parent)) != EVENT_MNA):
        return {}
    document = filing.items[0]
    metadata = document.item.metadata
    fields = metadata.get("transaction_material_fields") or {}
    if (metadata.get("transaction_type") != "acquisition" or metadata.get("dart_detail_status") != "ok"
            or metadata.get("dart_is_correction") or not isinstance(fields, dict)
            or re.search(r"정정|철회|취소", document.item.title)
            or document.item.published_at is None):
        return {}
    target = str(fields.get("target") or "").strip()
    issuer = document.item.title.split(" - ", 1)[0].strip()
    expected_shares = _share_count_value(str(fields.get("share_count") or ""))
    try:
        expected_date = datetime.strptime(str(fields.get("closing_date") or ""), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return {}
    if not target or not issuer or not expected_shares:
        return {}
    holding_pattern = _holding_legal_name_pattern(target)
    if holding_pattern == "(?:)":
        return {}
    articles = [item for item in parent.items if item.item.origin != "dart" and item.item.published_at is not None
                and abs((item.item.published_at - document.item.published_at).total_seconds()) <= 3 * 86400]
    operating_names: set[str] = set()
    relation_sources: set[str] = set()
    current_clauses: list[tuple[ClassifiedItem, str]] = []
    for article in articles:
        clauses = re.split(r"(?<=[다요])\.\s*|[!?…⋯]|\|+", article.item.raw_snippet)
        for clause in clauses:
            if re.search(r"지난해|작년|과거|당시|지난\s*20\d{2}년|201\d년", clause):
                continue
            current_clauses.append((article, clause))
            for pattern in (
                r"(?P<operating>[가-힣A-Za-z0-9&·]+?)(?:의\s+|\s+)(?:지배\s*회사|지주\s*회사)(?:인)?\s*" + holding_pattern,
                holding_pattern + r"(?:가|이)\s*(?P<operating>[가-힣A-Za-z0-9&·]+?)(?:을|를)\s*100\s*%\s*소유",
            ):
                for match in re.finditer(pattern, clause, flags=re.I):
                    name = clean_company_candidate(match["operating"])
                    if name and any(name in item.item.title and re.search(r"경영권.{0,15}인수|인수.{0,15}경영권", item.item.title) for item in articles):
                        operating_names.add(name)
                        relation_sources.add(article.item.url)
    if len(operating_names) != 1:
        return {}
    operating = next(iter(operating_names))
    issuer_sources = {article.item.url for article, clause in current_clauses
                      if not re.search(r"자문|대출|주관|무관|참여하지|인수하지|별개", clause)
                      and re.search(re.escape(issuer) + r"(?:과|와|이|가|는|은|\s).{0,90}"
                                   + re.escape(operating) + r".{0,35}(?:인수|취득)", clause)}
    if not issuer_sources:
        return {}
    counts: set[int] = set()
    share_sources: set[str] = set()
    for article, clause in current_clauses:
        if re.search(r"발행\s*주식|전체\s*주식|총\s*주식", clause):
            continue
        for match in re.finditer(holding_pattern + r"(?:의)?\s*주식\s*(?P<count>[\d,억만\s]+)주", clause):
            count = _share_count_value(match["count"])
            if count:
                counts.add(count)
                share_sources.add(article.item.url)
    if counts != {expected_shares}:
        return {}
    dates: set[str] = set()
    date_sources: set[str] = set()
    for article in articles:
        # An adjacent sentence can state the date, but this same report must
        # name both the holding target and its current acquisition context.
        snippet = " ".join(clause for candidate, clause in current_clauses if candidate is article)
        if not re.search(holding_pattern, snippet) or operating not in article.item.title:
            continue
        for match in re.finditer(r"(?:주식\s*)?(?:취득|인수|거래\s*종결)\s*예정일(?:은|이)?\s*"
                                 r"(?P<year>20\d{2}년|내년|올해)\s*(?P<month>\d{1,2})월\s*(?P<day>\d{1,2})일", snippet):
            year_text = match["year"]
            year = int(year_text[:-1]) if year_text.endswith("년") and year_text[:4].isdigit() else article.item.published_at.year + (year_text == "내년")
            try:
                dates.add(datetime(year, int(match["month"]), int(match["day"])).date().isoformat())
                date_sources.add(article.item.url)
            except ValueError:
                return {}
    if dates != {expected_date}:
        return {}
    return {"operating_company": operating, "holding_company": target, "issuer": issuer,
            "share_count": expected_shares, "closing_date": expected_date,
            "relation_sources": sorted(relation_sources), "issuer_sources": sorted(issuer_sources),
            "share_sources": sorted(share_sources), "date_sources": sorted(date_sources)}


def _holding_filing_label(evidence: dict, item: ClassifiedItem) -> str:
    holding = re.sub(r"\([^()]*\)", "", str(evidence["holding_company"])).strip()
    return filing_display_text(item.item, f"공시: {holding} 주식 취득 · {evidence['operating_company']} 지주회사")


def _participation_display_label(evidence: dict) -> str:
    # The source binds the post-closing holding, not a completed acquisition.
    return (f"{evidence['investor']}, {evidence['target']} 소수지분 투자 참여"
            f" · 거래 종결 시 지분 약 {float(evidence['stake_percent']):g}%")


def _participation_parent_matches(cluster: IssueCluster, evidence: dict) -> bool:
    if effective_event_type(_cluster_editorial_item(cluster)) != EVENT_MNA:
        return False
    buyer = str(evidence["lead_buyer"])
    target = str(evidence["target"])
    for item in cluster.items:
        if item.control_effect != "control_transfer" or item.item.origin == "dart":
            continue
        title = headline_primary_transaction_clause(item.item.title)
        buyer_patterns = [re.escape(name) for name in entity_name_variants(buyer) if name]
        target_patterns = [re.escape(name) for name in entity_name_variants(target) if name]
        if (buyer_patterns and target_patterns
                and re.match(r"^\s*(?:\[[^\]]+\]\s*)*(?:" + "|".join(buyer_patterns) + r")(?:\s|[,，]|은|는|이|가)", title)
                and re.search("(?:" + "|".join(target_patterns) + r").{0,30}경영권.{0,15}인수", title)):
            return True
    return False


def _presentation_groups(clusters: list[IssueCluster]) -> list:
    """Join explicitly linked investor contributions at the display layer."""
    attached: dict[int, list] = defaultdict(list)
    holding_candidates: dict[int, list] = defaultdict(list)
    attached_filings: dict[int, list] = {}
    consumed: set[int] = set()
    for cluster in clusters:
        if effective_event_type(_cluster_editorial_item(cluster)) != EVENT_MINORITY_EQUITY:
            continue
        evidenced = [(item, acquisition_participation_evidence(item.item.title, item.item.raw_snippet))
                     for item in cluster.items if item.item.origin != "dart"]
        evidenced = [(item, evidence) for item, evidence in evidenced if evidence]
        signatures = {(canonical_company_name(str(e["investor"])), canonical_company_name(str(e["target"])),
                       canonical_company_name(str(e["lead_buyer"])), e["stake_percent"])
                      for _, e in evidenced}
        if len(signatures) != 1:
            continue
        item, evidence = max(evidenced, key=lambda pair: _cluster_item_sort_key(pair[0]))
        parents = [candidate for candidate in clusters if candidate is not cluster
                   and _participation_parent_matches(candidate, evidence)]
        if len(parents) != 1:
            continue
        attached[id(parents[0])].append((cluster, item, evidence))
        consumed.add(id(cluster))
    for filing in clusters:
        if len(filing.items) != 1 or filing.items[0].item.origin != "dart":
            continue
        metadata = filing.items[0].item.metadata
        fields = metadata.get("transaction_material_fields") or {}
        if (metadata.get("transaction_type") != "acquisition" or not isinstance(fields, dict)
                or not all(fields.get(key) for key in ("target", "share_count", "closing_date"))):
            continue
        matches = [(parent, evidence) for parent in clusters if parent is not filing
                   if (evidence := _holding_filing_evidence(parent, filing))]
        if len(matches) == 1:
            parent, evidence = matches[0]
            holding_candidates[id(parent)].append((filing, filing.items[0], evidence))
    for parent_id, filings in holding_candidates.items():
        if len(filings) == 1:
            attached_filings[parent_id] = filings
            consumed.add(id(filings[0][0]))
    appointments = closing_appointments([c for c in clusters if id(c) not in consumed])
    consumed.update(id(c) for links in appointments.values() for c in links)
    remaining = [cluster for cluster in clusters if id(cluster) not in consumed]
    return [AcquisitionPresentationBundle(group, attached[id(group)], attached_filings.get(id(group), []),
                                          appointments.get(id(group), []))
            if isinstance(group, IssueCluster) and (
                id(group) in attached or id(group) in attached_filings or id(group) in appointments) else group
            for group in _filing_presentation_groups(remaining)]


def _presentation_anchor(group) -> IssueCluster:
    if isinstance(group, AcquisitionPresentationBundle):
        return group.parent
    if isinstance(group, FilingPresentationBundle):
        return group.clusters[0]
    return group


def _group_presentations_by_section(clusters: list[IssueCluster]) -> dict[str, list]:
    grouped: dict[str, list] = defaultdict(list)
    for group in _presentation_groups(clusters):
        grouped[_telegram_public_section(_presentation_anchor(group))].append(group)
    for groups in grouped.values():
        groups.sort(key=lambda group: _telegram_editorial_sort_key(_presentation_anchor(group)), reverse=True)
    return grouped


def _participation_visible_facts(item: ClassifiedItem, evidence: dict) -> set[str]:
    facts = material_event_facts([item])
    # No contract/closing/parent-acquisition amount is printed by this line.
    parties = {canonical_company_name(str(evidence[key])) for key in ("investor", "target")}
    return {fact for fact in facts if (
        fact.startswith("party:") and canonical_company_name(fact.removeprefix("party:")) in parties
    ) or fact == "control:non_control"}


def _participation_bundle_dict(bundle: AcquisitionPresentationBundle, briefing: Briefing) -> dict:
    events = [_cluster_to_dict(cluster, briefing=briefing) for cluster in bundle.clusters]
    result = dict(events[0])
    result.update({"event_ids": [event["event_id"] for event in events],
                   "presentation_kind": ("acquisition_with_appointment" if bundle.appointments else
                                         "acquisition_with_investor_participation" if bundle.participants
                                         else "acquisition_with_related_filing"),
                   "transaction_events": events,
                   "participation": [{"event_id": history_event_id(cluster), "label": _participation_display_label(evidence),
                                      "url": item.item.url, "evidence": evidence}
                                     for cluster, item, evidence in bundle.participants],
                   "related_filings": [{"event_id": history_event_id(cluster), "label": _holding_filing_label(evidence, item),
                                        "url": item.item.url, "evidence": evidence}
                                       for cluster, item, evidence in bundle.holding_filings]})
    seen_articles = set(result["article_ids"])
    result["source_links"] = list(result["source_links"])
    result["article_ids"] = list(result["article_ids"])
    for event in events[1:]:
        for source in event["source_links"]:
            if source["article_id"] not in seen_articles:
                seen_articles.add(source["article_id"])
                result["article_ids"].append(source["article_id"])
                result["source_links"].append(source)
    result["article_count"] = len(result["article_ids"])
    return result


def _filing_merger_evidence(item: ClassifiedItem) -> tuple[str, str, list[tuple[str, str]]] | None:
    metadata = item.item.metadata
    if (item.item.origin != "dart" or metadata.get("transaction_type") != "merger"
            or metadata.get("dart_detail_status") != "ok"
            or metadata.get("dart_is_correction")
            or "회사합병결정" not in item.item.title
            or re.search(r"정정|철회|취소|종료", item.item.title)):
        return None
    fields = metadata.get("transaction_material_fields")
    # 12/02 성호전자 absorbed four holding companies it owns; its filings say
    # 자회사 rather than 계열회사 and add "(무증자 합병)" after the ratio.
    if not isinstance(fields, dict) or fields.get("ownership_relationship") not in {"계열회사", "자회사"}:
        return None
    raw_date = str(fields.get("effective_date") or "")
    date_match = re.fullmatch(r"\s*(\d{4})\s*(?:년|[./-])\s*(\d{1,2})\s*(?:월|[./-])\s*(\d{1,2})\s*일?\s*", raw_date)
    if not date_match:
        return None
    try:
        effective_date = datetime(*map(int, date_match.groups())).date().isoformat()
    except ValueError:
        return None
    issuer = clean_company_candidate(item.item.title.split(" - ", 1)[0])
    raw_ratio = re.sub(r"\s*\((?:무증자|소규모|간이)\s*합병\)\s*$", "", str(fields.get("merger_ratio") or ""))
    ratio_pattern = r"(?:^|\s+-\s*)([^:=]+?)\s*:\s*([^:=]+?)\s*=\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)"
    rows = re.findall(ratio_pattern, raw_ratio)
    if re.sub(ratio_pattern, "", raw_ratio).strip(" -\r\n\t"):
        # Do not claim a complete package after silently skipping an
        # unreadable leg or a different form of consideration.
        return None
    pairs: list[tuple[str, str]] = []
    for survivor, target, left_ratio, right_ratio in rows:
        survivor = clean_company_candidate(re.sub(r"\(\s*주\s*\)|㈜|주식회사", "", survivor).strip(" -"))
        target = clean_company_candidate(re.sub(r"\(\s*주\s*\)|㈜|주식회사", "", target).strip())
        # Restrict the package to explicitly proved no-new-share affiliate
        # mergers; differing consideration deserves separate presentation.
        if (float(left_ratio) != 1 or float(right_ratio) != 0
                or not all(is_plausible_transaction_entity(name) for name in (survivor, target))
                or canonical_company_name(survivor) == canonical_company_name(target)):
            return None
        pairs.append((survivor, target))
    if not issuer or not pairs or len(set(pairs)) != len(pairs):
        return None
    return issuer, effective_date, pairs


def _filing_presentation_groups(
    clusters: list[IssueCluster],
) -> list[IssueCluster | FilingPresentationBundle]:
    """Bundle only a parent's explicit multi-target filing and matching legs.

    Shared counterparties/dates alone are insufficient. Every named subsidiary
    must have its own selected filing and event; partial selections stay apart.
    """
    eligible = {id(cluster): [(item, _filing_merger_evidence(item)) for item in cluster.items]
                for cluster in clusters if cluster.items and all(item.item.origin == "dart" for item in cluster.items)}
    consumed: set[int] = set()
    bundles: dict[int, FilingPresentationBundle] = {}
    for owner in clusters:
        if id(owner) in consumed:
            continue
        for parent, evidence in eligible.get(id(owner), []):
            if evidence is None:
                continue
            issuer, date, pairs = evidence
            if len(pairs) < 2 or any(canonical_company_name(left) != canonical_company_name(issuer) for left, _ in pairs):
                continue
            targets = [right for _, right in pairs]
            target_keys = {canonical_company_name(name) for name in targets}
            matches: dict[str, IssueCluster] = {}
            invalid = False
            for candidate in clusters:
                if id(candidate) in consumed:
                    continue
                members = eligible.get(id(candidate), [])
                if not members or any(info is None for _, info in members):
                    continue
                matching_targets = set()
                for item, info in members:
                    member_issuer, member_date, member_pairs = info
                    if (member_date == date and len(member_pairs) == 1
                            and canonical_company_name(member_pairs[0][0]) == canonical_company_name(issuer)
                            and canonical_company_name(member_pairs[0][1]) == canonical_company_name(member_issuer)
                            and canonical_company_name(member_issuer) in target_keys):
                        matching_targets.add(canonical_company_name(member_issuer))
                if len(matching_targets) > 1:
                    invalid = True
                    break
                if matching_targets:
                    key = next(iter(matching_targets))
                    # All member filings must belong to this exact package.
                    expected = {canonical_company_name(issuer), key}
                    if any(info[1] != date or (item is not parent and (
                        len(info[2]) != 1 or {canonical_company_name(name) for name in info[2][0]} != expected
                    )) for item, info in members):
                        invalid = True
                        break
                    if key in matches:
                        invalid = True
                        break
                    matches[key] = candidate
            legs = [cluster for cluster in clusters if cluster in matches.values()]
            if invalid or set(matches) != target_keys or owner not in legs or len(legs) != len(targets):
                continue
            filings = [parent]
            seen = {canonical_article_url(parent.item.url)}
            for cluster in legs:
                for item in cluster.items:
                    url = canonical_article_url(item.item.url)
                    if url not in seen:
                        seen.add(url)
                        filings.append(item)
            bundle = FilingPresentationBundle(legs, parent, issuer, targets, date, filings)
            first = next(cluster for cluster in clusters if cluster in legs)
            bundles[id(first)] = bundle
            consumed.update(id(cluster) for cluster in legs)
            break
    # The survivor can also file one complete decision for each subsidiary.
    # A package is presentation only. Its independently keyed filings remain
    # available for future corrections or completion of a single merger.
    parallel: dict[tuple, list[tuple[IssueCluster, ClassifiedItem, str]]] = {}
    for cluster in clusters:
        members = eligible.get(id(cluster), [])
        if id(cluster) in consumed or len(members) != 1:
            continue
        item, evidence = members[0]
        if evidence is None or len(evidence[2]) != 1 or not item.item.published_at:
            continue
        issuer, effective_date, [(survivor, target)] = evidence
        if canonical_company_name(issuer) == canonical_company_name(survivor):
            key = (issuer, effective_date, item.item.published_at.date())
            parallel.setdefault(key, []).append((cluster, item, target))
    for (issuer, date, _), rows in parallel.items():
        targets = [target for _, _, target in rows]
        if len(rows) < 2 or len({canonical_company_name(target) for target in targets}) != len(rows):
            continue
        legs = [cluster for cluster, _, _ in rows]
        filings = [item for _, item, _ in rows]
        bundles[id(legs[0])] = FilingPresentationBundle(legs, filings[0], issuer, targets, date, filings)
        consumed.update(id(cluster) for cluster in legs)
    for bundle in bundles.values():
        for cluster in clusters:
            if id(cluster) not in consumed and _is_filing_bundle_coverage(cluster, bundle):
                # 12/02 "성호전자, 4개 홀딩스 흡수해 지배구조 재편 추진" reported
                # the four filings as one story; show it inside the package.
                bundle.clusters.append(cluster)
                bundle.coverage.append(_cluster_editorial_item(cluster))
                consumed.add(id(cluster))
    return [bundles[id(cluster)] if id(cluster) in bundles else cluster
            for cluster in clusters if id(cluster) not in consumed or id(cluster) in bundles]


def _is_filing_bundle_coverage(cluster: IssueCluster, bundle: FilingPresentationBundle) -> bool:
    """News naming the survivor and the whole package, published with it."""
    if not cluster.items or any(item.item.origin == "dart" for item in cluster.items):
        return False
    dates = {item.item.published_at.date() for item in bundle.filings if item.item.published_at}
    survivor = compact_entity_text(bundle.survivor)
    target_keys = {compact_entity_text(name) for name in bundle.targets}
    for item in cluster.items:
        title = compact_entity_text(item.item.title)
        published = item.item.published_at.date() if item.item.published_at else None
        count = re.search(r"(\d+)\s*개\s*(?:홀딩스|계열사|자회사|법인|회사)", item.item.title)
        if (survivor not in title or not re.search(r"흡수|합병", item.item.title)
                or not published or not any(abs((published - day).days) <= 1 for day in dates)
                or not ((count and int(count[1]) == len(bundle.targets))
                        or sum(key in title for key in target_keys) >= 2)):
            return False
    return True


def _filing_bundle_lines(bundle: FilingPresentationBundle, idx: int) -> list[str]:
    lines = [f"{idx}. <b>{_tg(bundle.title)}</b>"]
    lines.extend(_tg("- " + detail) for detail in bundle.details)
    primary = bundle.filing_label(bundle.parent)
    primary_label = "원문 열기 ↗" if primary == filing_display_text(bundle.parent.item, bundle.parent.item.title) else "원문 열기 ↗ · " + primary
    lines.append(_telegram_link(bundle.parent.item.url, primary_label))
    links = [_telegram_link(item.item.url, "공시: " + bundle.filing_label(item))
             for item in bundle.filings if item is not bundle.parent]
    lines.append(_tg(f"- 관련 공시 {len(links)}건 | ") + " · ".join(links))
    if bundle.coverage:
        lines.append(_tg(f"- 관련 보도 {len(bundle.coverage)}건 | ") + " · ".join(
            _telegram_link(item.item.url, item.item.title) for item in bundle.coverage))
    return lines + [""]


def _filing_bundle_delivered_facts(bundle: FilingPresentationBundle, cluster: IssueCluster) -> set[str]:
    # Every leg remains independently delivered. Only the named parties,
    # decision labels and printed date are visible; do not mark hidden price,
    # closing, or ratio metadata as delivered by a grouped card.
    evidence = _cluster_facts(cluster)
    visible: set[str] = set()
    for item in cluster.items:
        visible.update(_telegram_link_title_facts(item))
    visible.update(fact for fact in evidence if fact.startswith("party:") and any(
        canonical_company_name(fact.removeprefix("party:")) == canonical_company_name(name)
        for name in [bundle.survivor, *bundle.targets]
    ))
    visible.update(fact for fact in evidence if fact.startswith("deal-field:effective-date:"))
    return visible.intersection(evidence)


def _filing_bundle_dict(bundle: FilingPresentationBundle, briefing: Briefing) -> dict:
    events = [_cluster_to_dict(cluster, briefing=briefing) for cluster in bundle.clusters]
    result = dict(events[0])
    result.update({
        "event_ids": [event["event_id"] for event in events],
        "presentation_kind": "affiliate_merger_package",
        "transaction_events": events,
        "title": bundle.title,
        "title_presentation": {"source_title": bundle.parent.item.title, "display_title": bundle.title,
                               "changes": ["explicit_filing_package"]},
        "representative_article_id": _article_id(bundle.parent),
        "article_ids": [_article_id(item) for item in bundle.filings],
        "article_count": len(bundle.filings),
        "display_metadata": bundle.details,
        "transaction_parties": [bundle.survivor, *bundle.targets],
        "material_facts": [],  # Each legal leg keeps its own facts above.
        "source_links": [{"article_id": _article_id(item), "title": bundle.filing_label(item), "url": item.item.url,
                          "source": item.item.source, "origin": item.item.origin} for item in bundle.filings],
    })
    return result


_RENDER_FACTS: ContextVar[dict[str, frozenset[str]] | None] = ContextVar("render_facts", default=None)


def _reuse_cluster_facts(render):
    """Share evidence only inside one selection or rendering pass."""
    @wraps(render)
    def wrapped(*args, **kwargs):
        if _RENDER_FACTS.get() is not None:
            return render(*args, **kwargs)
        token = _RENDER_FACTS.set({})
        try:
            return render(*args, **kwargs)
        finally:
            _RENDER_FACTS.reset(token)
    return wrapped


def _cluster_facts(cluster: IssueCluster) -> set[str]:
    cache = _RENDER_FACTS.get()
    if cache is None:
        return material_event_facts(cluster)
    # A stable event ID can cover a filtered subset, a new representative,
    # or updated filing metadata. Include the complete dataclass contents.
    key = repr(cluster)
    if key not in cache:
        cache[key] = frozenset(material_event_facts(cluster))
    return set(cache[key])


@_reuse_cluster_facts
def write_outputs(briefing: Briefing, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "markdown": out_dir / "briefing.md",
        "html": out_dir / "briefing.html",
        "telegram": out_dir / "telegram.txt",
        "json": out_dir / "briefing.json",
    }
    timings = {}
    for name, render in (("markdown", render_markdown), ("html", render_html),
                         ("json", render_json), ("telegram", render_telegram)):
        started = perf_counter()
        outputs[name].write_text(render(briefing), encoding="utf-8")
        timings[name] = round(perf_counter() - started, 3)
    # The collection audit is written after all formats, including Telegram.
    briefing.source_statuses["render_seconds_by_format"] = timings
    return outputs


def render_markdown(briefing: Briefing) -> str:
    lines: list[str] = []
    lines.append("# 오늘의 M&A 브리핑")
    lines.append("")
    lines.append(f"- 생성시각: {_fmt_dt(briefing.generated_at_kst)} KST")
    lines.append(f"- 전체 후보: {len(briefing.items)}건")
    dart_text = _dart_status_text(briefing)
    if dart_text:
        lines.append(f"- {dart_text}")
    lines.append("- 원문 문장 재배포 없이 자체 요약과 링크 중심으로 작성")
    lines.append("")
    lines.append("## 섹터 분포")
    lines.append("")
    for sector, count in _sector_counts(briefing.items):
        lines.append(f"- {sector}: {count}건")
    lines.append("")
    grouped = _group_presentations_by_section(_body_clusters(briefing))
    for section in TELEGRAM_SECTION_ORDER:
        section_clusters = grouped.get(section, [])
        if not section_clusters:
            continue
        lines.append(f"## {section}")
        lines.append("")
        for cluster in section_clusters:
            if isinstance(cluster, FilingPresentationBundle):
                lines.extend(["### " + cluster.title, *("- " + detail for detail in cluster.details)])
                lines.extend(f"- [{cluster.filing_label(item)}]({item.item.url})" for item in cluster.filings)
                lines.append("")
                continue
            participation = cluster if isinstance(cluster, AcquisitionPresentationBundle) else None
            cluster = _presentation_anchor(cluster)
            lines.extend(
                _markdown_item(
                    _cluster_primary_item(cluster),
                    disclosure_title=delivery_cluster_title(cluster) if _cluster_primary_item(cluster).item.origin == "dart" else None,
                    display_section_override=section,
                    editorial_item=_cluster_editorial_item(cluster),
                    termination=termination_evidence(cluster),
                )
            )
            if filing := supporting_transaction_filing(cluster):
                lines.extend([f'- [{filing["label"]}]({filing["source_url"]})', ""])
            if participation is not None:
                lines.extend(f"- 공동투자: [{_participation_display_label(evidence)}]({item.item.url})"
                             for _leg, item, evidence in participation.participants)
                lines.extend(f"- 관련 공시: [{_holding_filing_label(evidence, item)}]({item.item.url})"
                             for _leg, item, evidence in participation.holding_filings)
                lines.extend(f"- 후속 인사: [{delivery_cluster_title(leg)}]({leg.representative.item.url})"
                             for leg in participation.appointments)
                lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_telegram(briefing: Briefing) -> str:
    briefing.telegram_blocks.clear()
    observed_clusters = _briefing_delivery_clusters(briefing)
    all_clusters = _visible_telegram_clusters(briefing, observed_clusters)
    lines: list[str] = []
    lines.append(
        _tg(
            "M&A 브리핑 · "
            f"{briefing.collection_cutoff_at_kst.strftime('%Y.%m.%d %H:%M')} 기준"
        )
    )
    dart_text = _dart_status_text(briefing)
    if dart_text and not _telegram_dart_status_is_normal(briefing):
        lines.append(_tg(dart_text))
    if briefing.display_event_ids is not None and not all_clusters:
        _assert_display_event_ids_rendered(briefing, [])
        briefing.delivered_event_facts = {}
        briefing.delivered_event_aliases = {}
        lines.append("")
        lines.append(f"<b>{_tg('오늘 신규·중요 업데이트 없음')}</b>")
        return _compact_telegram_spacing("\n".join(lines))
    selected_clusters, top_clusters, omitted_by_section = _select_telegram_clusters(
        briefing,
        all_clusters,
    )
    _assert_display_event_ids_rendered(briefing, selected_clusters)
    briefing.delivered_event_facts = {
        history_event_id(cluster): sorted(
            _telegram_delivered_facts(
                cluster,
                _telegram_material_fact_delta(briefing, cluster),
            )
        )
        for cluster in selected_clusters
    }
    briefing.delivered_event_aliases = {
        history_event_id(cluster): sorted(
            _telegram_delivered_event_aliases(
                cluster,
                _telegram_material_fact_delta(briefing, cluster),
            )
        )
        for cluster in selected_clusters
    }
    lines.append("")
    section_clusters = _group_presentations_by_section(selected_clusters)
    saved_omitted = briefing.source_statuses.get("selection", {}).get("omitted_by_section", {})
    for section, count in saved_omitted.items():
        omitted_by_section[section] = max(omitted_by_section.get(section, 0), int(count))
    for section in TELEGRAM_SECTION_ORDER:
        clusters = section_clusters.get(section, [])
        if not clusters and not omitted_by_section.get(section):
            continue
        lines.append(f"<b>{_tg(f'[{section}]')}</b>")
        for idx, cluster in enumerate(clusters, 1):
            start = len(lines)
            if isinstance(cluster, FilingPresentationBundle):
                lines.extend(_filing_bundle_lines(cluster, idx))
                briefing.telegram_blocks[history_event_id(cluster.clusters[0])] = tuple(lines[start:])
                for leg in cluster.clusters:
                    briefing.delivered_event_facts[history_event_id(leg)] = sorted(_filing_bundle_delivered_facts(cluster, leg))
                    briefing.delivered_event_aliases[history_event_id(leg)] = []
                continue
            participation = cluster if isinstance(cluster, AcquisitionPresentationBundle) else None
            cluster = _presentation_anchor(cluster)
            lines.extend(
                _telegram_cluster_lines(
                    cluster,
                    idx=idx,
                    include_stage=True,
                    history_status=briefing.event_statuses.get(history_event_id(cluster)),
                    material_fact_delta=_telegram_material_fact_delta(
                        briefing,
                        cluster,
                    ),
                )
            )
            if participation is not None:
                lines.pop()  # Keep contribution lines inside the parent card.
                for leg in participation.appointments:
                    lines.append(_tg("- 후속 인사: ") + _telegram_link(leg.representative.item.url, delivery_cluster_title(leg)))
                for leg, item, evidence in participation.participants:
                    lines.append(_tg("- 공동투자: ") + _telegram_link(item.item.url, _participation_display_label(evidence)))
                    briefing.delivered_event_facts[history_event_id(leg)] = sorted(_participation_visible_facts(item, evidence))
                    briefing.delivered_event_aliases[history_event_id(leg)] = []
                for leg, item, evidence in participation.holding_filings:
                    lines.append(_tg("- 관련 공시: ") + _telegram_link(item.item.url, _holding_filing_label(evidence, item)))
                    # The link names the filing family; no price, closing date
                    # or inferred completion is promoted onto the news card.
                    briefing.delivered_event_facts[history_event_id(leg)] = sorted(
                        fact for fact in _telegram_link_title_facts(item) if fact.startswith("filing:")
                    )
                    briefing.delivered_event_aliases[history_event_id(leg)] = []
                lines.append("")
            briefing.telegram_blocks[history_event_id(cluster)] = tuple(lines[start:])
        if omitted_by_section.get(section, 0):
            limit_text = f"해외 주요 거래 {TELEGRAM_OVERSEAS_CARD_LIMIT}건" if section == TELEGRAM_MA_GLOBAL_SECTION and len(clusters) >= TELEGRAM_OVERSEAS_CARD_LIMIT else f"기본 편집 분량 {TELEGRAM_TOTAL_CARD_LIMIT}건"
            lines.append(_tg(f"추가 {omitted_by_section[section]}건은 {limit_text} 제한으로 전체 후보 목록에 보관했습니다."))
        lines.append("")
    return _compact_telegram_spacing("\n".join(lines))


def render_html(briefing: Briefing) -> str:
    grouped = _group_presentations_by_section(_body_clusters(briefing))
    body_sections: list[str] = []
    for section in TELEGRAM_SECTION_ORDER:
        section_clusters = grouped.get(section, [])
        if not section_clusters:
            continue
        cards = "\n".join(
            (f'<article class="card"><div class="title">{html.escape(cluster.title)}</div>'
             + "".join(f'<div class="summary">{html.escape(detail)}</div>' for detail in cluster.details)
             + "<br>".join(f'<a href="{html.escape(item.item.url, quote=True)}">{html.escape(cluster.filing_label(item))}</a>' for item in cluster.filings)
             + "</article>")
            if isinstance(cluster, FilingPresentationBundle) else _html_card(
                _cluster_primary_item(_presentation_anchor(cluster)),
                disclosure_title=(delivery_cluster_title(_presentation_anchor(cluster))
                                  if _cluster_primary_item(_presentation_anchor(cluster)).item.origin == "dart" else None),
                display_section_override=section,
                geography_override=public_cluster_geography(_presentation_anchor(cluster)),
                editorial_item=_cluster_editorial_item(_presentation_anchor(cluster)),
                termination=termination_evidence(_presentation_anchor(cluster)),
            ) + (f'<p><a href="{html.escape(filing["source_url"], quote=True)}">{html.escape(filing["label"])}</a></p>'
                 if (filing := supporting_transaction_filing(_presentation_anchor(cluster))) else ""
            ) + ("".join(f'<p>공동투자: <a href="{html.escape(item.item.url, quote=True)}">{html.escape(_participation_display_label(evidence))}</a></p>'
                        for _leg, item, evidence in cluster.participants)
                 + "".join(f'<p>관련 공시: <a href="{html.escape(item.item.url, quote=True)}">{html.escape(_holding_filing_label(evidence, item))}</a></p>'
                           for _leg, item, evidence in cluster.holding_filings)
                 + "".join(f'<p>후속 인사: <a href="{html.escape(leg.representative.item.url, quote=True)}">{html.escape(delivery_cluster_title(leg))}</a></p>'
                           for leg in cluster.appointments)
                 if isinstance(cluster, AcquisitionPresentationBundle) else "")
            for cluster in section_clusters
        )
        body_sections.append(f"<section><h2>{html.escape(section)}</h2><div class=\"grid\">{cards}</div></section>")

    source_status_html = f"<div class=\"meta\">{html.escape(_dart_status_text(briefing))}</div>" if _dart_status_text(briefing) else ""
    return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>오늘의 M&A 브리핑</title>
  <style>
    body {{ margin: 0; font-family: Arial, sans-serif; color: #20242a; background: #f7f8fa; }}
    header {{ padding: 32px 24px 18px; background: #ffffff; border-bottom: 1px solid #e5e7eb; }}
    main {{ max-width: 1120px; margin: 0 auto; padding: 24px; }}
    h1 {{ margin: 0 0 8px; font-size: 28px; letter-spacing: 0; }}
    h2 {{ margin: 28px 0 12px; font-size: 20px; letter-spacing: 0; }}
    .meta {{ color: #667085; font-size: 14px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }}
    .card {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 16px; }}
    .company {{ color: #175cd3; font-size: 13px; font-weight: 700; margin-bottom: 6px; }}
    .time {{ color: #667085; font-size: 12px; margin-bottom: 8px; }}
    .title {{ font-weight: 700; margin-bottom: 8px; line-height: 1.4; }}
    .summary {{ font-size: 14px; color: #344054; line-height: 1.55; }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }}
    .tag {{ font-size: 12px; border: 1px solid #d0d5dd; color: #344054; padding: 3px 7px; border-radius: 999px; background: #f9fafb; }}
    a {{ color: #175cd3; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <header>
    <h1>오늘의 M&A 브리핑</h1>
    <div class="meta">{html.escape(_fmt_dt(briefing.generated_at_kst))} KST / 전체 후보 {len(briefing.items)}건</div>
    {source_status_html}
  </header>
  <main>
    {''.join(body_sections)}
  </main>
</body>
</html>
"""


def render_json(briefing: Briefing) -> str:
    with entity_identity_context(briefing.items):
        return _render_json_with_entity_identity(briefing)


def _render_json_with_entity_identity(briefing: Briefing) -> str:
    observed_clusters = _briefing_delivery_clusters(briefing)
    eligible_clusters = _visible_telegram_clusters(briefing, observed_clusters)
    delivery_clusters, top_clusters, _omitted = _select_telegram_clusters(
        briefing,
        eligible_clusters,
    )
    _assert_display_event_ids_rendered(briefing, delivery_clusters)
    top_event_ids = {history_event_id(cluster) for cluster in top_clusters}
    delivery_groups = _presentation_groups(delivery_clusters)
    article_rows = [_item_to_dict(item) for item in briefing.items]
    payload = {
        "schema_version": 2,
        "taxonomy_version": 1,
        "generated_at": briefing.generated_at.isoformat(),
        "generated_at_kst": briefing.generated_at_kst.isoformat(),
        "collection_cutoff_at": (
            briefing.collection_cutoff_at.isoformat()
            if briefing.collection_cutoff_at is not None
            else briefing.generated_at.isoformat()
        ),
        "collection_cutoff_at_kst": briefing.collection_cutoff_at_kst.isoformat(),
        "count": len(briefing.items),
        "article_count": len(article_rows),
        "event_count": len(observed_clusters),
        "eligible_event_count": len(eligible_clusters),
        "delivery_card_count": len(delivery_groups),
        "delivery_event_count": len(delivery_clusters),
        "source_statuses": briefing.source_statuses,
        "top_items": [
            _item_to_dict(_cluster_primary_item(cluster))
            for cluster in top_clusters
        ],
        # ``items`` remains the backward-compatible article list.  New
        # consumers should use articles/events/delivery_cards explicitly.
        "items": article_rows,
        "articles": article_rows,
        "events": [
            _cluster_to_dict(cluster, briefing=briefing)
            for cluster in observed_clusters
        ],
        "eligible_event_ids": [
            history_event_id(cluster)
            for cluster in eligible_clusters
        ],
        "delivery_cards": [
            _filing_bundle_dict(cluster, briefing) if isinstance(cluster, FilingPresentationBundle) else
            _participation_bundle_dict(cluster, briefing) if isinstance(cluster, AcquisitionPresentationBundle) else _cluster_to_dict(
                cluster,
                briefing=briefing,
                is_top=history_event_id(cluster) in top_event_ids,
            )
            for cluster in delivery_groups
        ],
        "sector_counts": [{"sector": sector, "count": count} for sector, count in _sector_counts(briefing.items)],
    }
    if briefing.display_event_ids is not None:
        payload["event_history"] = {
            "display_event_ids": briefing.display_event_ids,
            "statuses": briefing.event_statuses,
            "facts": briefing.event_facts,
        }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _markdown_item(
    item: ClassifiedItem,
    *,
    disclosure_title: str | None = None,
    display_section_override: str | None = None,
    editorial_item: ClassifiedItem | None = None,
    termination: dict | None = None,
) -> list[str]:
    editorial = editorial_item or item
    package = sale_package([item])
    announcement = termination or package
    title = announcement["title"] if announcement else disclosure_title or item.item.title
    lines = [f"### {title}"]
    companies = "" if announcement else filing_display_text(item.item, _companies(item))
    if companies:
        lines.append(f"- 관련 회사: {companies}")
    display_section = display_section_override or _display_section(item)
    if display_section != editorial.stage:
        lines.append(f"- 표시 섹션: {display_section}")
    lines.append(f"- 수집 기준 기사시각: {_fmt_optional_dt(item.item.published_at)}")
    if package:
        lines.append("- " + package["terms"])
    elif not termination:
        lines.append(f"- 요약: {filing_display_text(item.item, item.summary) if disclosure_title else item.summary}")
    status_label = _telegram_title_tag(editorial)
    if status_label:
        lines.append(f"- 상태: {status_label}")
    lines.extend(
        [
            f"- 섹터: {editorial.sector}",
            f"- 출처: {item.item.source}",
            f"- 링크: {item.item.url}",
            "",
        ]
    )
    return lines


def _html_card(
    item: ClassifiedItem,
    *,
    disclosure_title: str | None = None,
    display_section_override: str | None = None,
    geography_override: str | None = None,
    editorial_item: ClassifiedItem | None = None,
    termination: dict | None = None,
) -> str:
    editorial = editorial_item or item
    display_section = display_section_override or _display_section(item)
    tags = [display_section]
    if effective_event_type(editorial) == EVENT_MNA or editorial.item.origin == "dart":
        tags.append(_transaction_status_label(editorial))
    else:
        status_label = _telegram_title_tag(editorial)
        if status_label:
            tags.append(status_label)
    geography_label = {
        GEO_INBOUND: "인바운드",
        GEO_OUTBOUND: "아웃바운드",
        GEO_CROSS_BORDER: "크로스보더",
        GEO_KOREA_RELATED: "한국 연계",
        GEO_FOREIGN: "해외",
    }.get(geography_override or effective_geography(editorial))
    if geography_label:
        tags.append(geography_label)
    tags.append(editorial.sector)
    tag_html = "".join(f"<span class=\"tag\">{html.escape(tag)}</span>" for tag in tags)
    package = sale_package([item])
    announcement = termination or package
    title = announcement["title"] if announcement else disclosure_title or item.item.title
    summary = filing_display_text(item.item, item.summary) if disclosure_title else item.summary
    if package:
        summary = package["terms"]
    summary_html = "" if termination else f'<div class="summary">{html.escape(summary)}</div>'
    companies = "" if announcement else filing_display_text(item.item, _companies(item))
    company_html = f"<div class=\"company\">{html.escape(companies)}</div>" if companies else ""
    time_html = f"<div class=\"time\">수집 기준 기사시각: {html.escape(_fmt_optional_dt(item.item.published_at))}</div>"
    return f"""<article class="card">
  {company_html}
  {time_html}
  <div class="title">{html.escape(title)}</div>
  {summary_html}
  <div class="tags">{tag_html}</div>
  <a href="{html.escape(item.item.url)}" target="_blank" rel="noreferrer">원문 보기</a>
</article>"""


def _telegram_item_lines(
    item: ClassifiedItem,
    idx: int,
    include_stage: bool,
    history_status: str | None = None,
    material_fact_delta: set[str] | None = None,
    related_companies: list[str] | None = None,
    geography_override: str | None = None,
    stage_label_override: str | None = None,
    amount_override: str | None = None,
    sector_override: str | None = None,
    deal_status_override: str | None = None,
    title_override: str | None = None,
    evidence_facts: set[str] | None = None,
    open_domestic_sale: bool = False,
    share_purchase_terms: tuple[str, str] | None = None,
    tender_result: tuple[str, set[str]] | None = None,
    merger_terms: str = "",
) -> list[str]:
    clean_title = title_override or _telegram_display_title(item.item.title, source_url=item.item.url)
    safe_url = _safe_telegram_url(item.item.url)
    lines = [f"{idx}. <b>{_tg(clean_title)}</b>"]
    supplements = _telegram_supplement_entries(
        item,
        title=clean_title,
        include_stage=include_stage,
        stage_label_override=stage_label_override,
        amount_override=amount_override,
        related_companies=related_companies,
        evidence_facts=evidence_facts,
        open_domestic_sale=open_domestic_sale,
        share_purchase_terms=share_purchase_terms,
        tender_result=tender_result,
        merger_terms=merger_terms,
    )
    # An added parser fact is not proof that a transaction changed. The
    # current ledger stores hashes and additions, not verified before/after
    # values, so never turn those into a generic "달라진 점" assertion.
    if supplements:
        lines.append(_tg("- " + " | ".join(label for label, _facts in supplements)))
    if safe_url:
        lines.append(_telegram_link(item.item.url, "원문 열기 ↗"))
    lines.append("")
    return lines


def _telegram_supplement_entries(
    item: ClassifiedItem,
    *,
    title: str | None = None,
    include_stage: bool = True,
    stage_label_override: str | None = None,
    amount_override: str | None = None,
    related_companies: list[str] | None = None,
    evidence_facts: set[str] | None = None,
    open_domestic_sale: bool = False,
    share_purchase_terms: tuple[str, str] | None = None,
    tender_result: tuple[str, set[str]] | None = None,
    merger_terms: str = "",
) -> list[tuple[str, set[str]]]:
    """One optional line of evidenced facts missing from the headline.

    Sector, control taxonomy, investor type and unqualified amounts remain
    internal data. Each returned fact set is also the delivery receipt's
    source, so hidden metadata is never marked as if readers saw it.
    """

    if review := item.item.metadata.get("_reviewed_proposal"):
        return [(review["detail"], set(review["facts"]))] if review.get("detail") else []
    if tender_result:
        return [tender_result]
    if decision := reported_board_decision(item.item.title, item.item.raw_snippet):
        return [(decision, set())]
    if (sale := sale_package([item])) and sale["title"] == title:
        return [(sale["terms"], set(sale["facts"]))]
    title = title or _telegram_display_title(item.item.title, source_url=item.item.url)
    title_facts = _telegram_title_facts(item, title)
    evidence = material_event_facts([item]) if evidence_facts is None else evidence_facts
    sale = item.item.metadata.get("_corroborated_sale_target") or {}
    if sale.get("reported_contract") and sale["reported_contract"] not in title:
        return [(sale["reported_contract"], set())]
    if exchange := item.item.metadata.get("_exchange_update"):
        return [(exchange["listing"], set())] if exchange["listing"] else []
    if terms := item.item.metadata.get("_publication_tender_terms"):
        qualifier = "약 " if terms["approximate"] else ""
        label = (f"공개매수 신고 · 주당 {terms['unit']:,}원 · "
                 f"매수대금 최대 {qualifier}{terms['reported_cap']}억 원")
        return [(label, set(terms["facts"]))]
    if fact := bear_hug_stage(item.item):
        if fact in title_facts or fact not in evidence:
            return []
        label = {
            "policy-status:proposal": "법안 발의",
            "policy-status:subcommittee-passed": "법안소위 통과",
            "policy-status:committee-passed": "상임위 통과",
            "policy-status:passed": "국회 본회의 통과",
            "policy-status:promulgated": "법령 공포",
            "policy-status:effective": "법령 시행",
            "policy-status:effective-pending": "시행 예정",
        }.get(fact)
        return [("베어허그법 " + label, {fact})] if label else []
    entries: list[tuple[str, set[str]]] = []
    # 11/27: a news card keeps the publisher's headline. A company denial or
    # a gift stated only in the article body is shown here, not written into
    # a headline nobody published.
    if "status:company-denied-sale" in evidence and not re.search(r"부인|사실무근|아니", title):
        entries.append(("회사 측 매각 진행 부인", {"status:company-denied-sale"}))
    if (item.item.origin != "dart" and disclosed_family_gift(item.item.title, item.item.raw_snippet)
            and "증여" not in title):
        entries.append(("오너 일가 지분 증여", set()))
    if "status:loi-receipt-confirmed" in evidence and not re.search(r"확인", title):
        entries.append(("매각 측 인수의향서 접수 확인", {"status:loi-receipt-confirmed"}))
    for fact in sorted(value for value in evidence if value.startswith("condition:closing-target:")):
        month, day = (int(part) for part in fact.rsplit(":", 1)[1].split("-"))
        entries.append((f"거래 종결 목표일 {month}/{day}로 변경", {fact}))
        break
    for prior in item.item.metadata.get("_already_delivered_co_listings") or []:
        try:
            sent = datetime.fromisoformat(prior["sent_at"]).astimezone(KST)
            entries.append((f"{prior['name']}: {sent.month}/{sent.day} 브리핑에서 발송", set()))
        except (KeyError, TypeError, ValueError):
            continue
    if item.item.origin == "dart":
        # 12/01: six of twelve filings were corrections whose card said only
        # "[기재정정]…". The filing's own before/after table says what moved.
        correction, correction_facts = _dart_correction_summary(item.item.metadata)
        if correction and corrected_share_schedule(item.item)[0] != title:
            entries.append((correction, correction_facts))
    if share_purchase_terms:
        label, ratio_fact = share_purchase_terms
        entries.append((label, {ratio_fact}.intersection(evidence)))
    if merger_terms:
        entries.append((merger_terms, {f for f in evidence if f.startswith(
            ("deal-field:effective-date:", "deal-field:merger-ratio:"))}))
    if "status:stake-proposals-received" in evidence:
        if adviser := minority_sale_proposal_adviser(item.item.title, item.item.raw_snippet):
            entries.append((f"매각 주관사 {adviser} · 잠재 투자자 지분거래 제안 접수 중", {"status:stake-proposals-received"}))
    if item.item.origin != "dart" and evidence == {"status:acquisition-inquiry"}:
        inquiry = acquisition_inquiry_evidence(item.item.title, item.item.raw_snippet)
        if inquiry.get("role") == "disclosure":
            label = "인수 가능성 타진"
            if inquiry.get("inactive") == "true" and not acquisition_inquiry_evidence(title).get("inactive"):
                label += " · 현재 검토 중단"
            return [(label, evidence)] if label not in title else []
    if open_domestic_sale:
        entries.append(("국내 매물 검토 · 기사상 인수자 미확인", set()))
    if item.item.metadata.get("corporate_equity_review"):
        return [("투자자 미확인 · 모회사 재합병설은 지난달 미확정 공시", set())]
    # A second actual subscription payment can be material even at the same
    # price. Expose its evidenced date so the delivery ledger never treats a
    # hidden timestamp as an update the reader saw.
    payment_dates = {fact for fact in evidence if fact.startswith("deal-field:capital-payment-date:")}
    local_payment_dates = payment_dates.intersection(material_event_facts([item]))
    if len(local_payment_dates) == 1:
        fact = next(iter(local_payment_dates))
        entries.append(("신주 대금 납입 완료 " + fact.rsplit(":", 1)[1], {fact}))
    label = stage_label_override or _telegram_title_tag(item)
    stage_facts = _telegram_supplement_stage_facts(label).intersection(evidence)
    if (
        include_stage
        and item.deal_status != "rumor"
        and stage_facts
        and (
            not stage_facts.intersection(title_facts)
            or (item.deal_status == STATUS_REGULATORY_APPROVED and label == COMBINATION_APPROVAL_STAGE
                and not re.search(r"결합\s*(?:최종\s*)?승인", title))
            # An acquisition update buried after an unrelated lead (for
            # example a weapons test) needs its own visible transaction cue.
            or (label == "실사 완료" and re.search(r"(?:…|⋯|\.{2,}).{0,100}실사", title))
        )
        and re.sub(r"\s+", "", label) not in re.sub(r"\s+", "", title)
        and not _telegram_title_already_describes_stage(title, label)
    ):
        entries.append((label, stage_facts))

    amount = _transaction_amount(item) if amount_override is None else amount_override
    # A bare number has no safe meaning: it could be a deposit, a valuation,
    # operating capex or a different investor's contribution.
    if amount.startswith(("거래액 ", "기업가치 ", "투자액 ", "펀드 결성액 ")):
        amount_facts = _visible_amount_facts(evidence, amount)
        title_amounts = {value.eok for value in iter_korean_won_amounts(title)}
        shown_amounts = {value.eok for value in iter_korean_won_amounts(amount)}
        amount_in_title = bool(title_amounts.intersection(shown_amounts))
        if not shown_amounts:
            amount_in_title = bool(re.sub(r"[\s,]+", "", amount.split(" ", 1)[-1]) in re.sub(r"[\s,]+", "", title))
        if amount_facts and not amount_in_title:
            entries.append((amount, amount_facts.union(_telegram_visible_structured_facts(item, amount))))

    title_key = re.sub(r"[^가-힣a-z0-9]", "", title.lower())
    asset = item.item.metadata.get("scoped_asset_evidence") or {}
    seller = asset.get("seller", "") if asset.get("source") == "subsidiary_owned_business_sale" else ""
    if seller and seller not in title:
        entries.append((f"매도자 {asset['parent']} 자회사 {seller}", set()))
    reviewed = {row["source_name"]: row["display_name"] for row in disclosure_names(item.item)}
    aliases = displayed_party_aliases(title) if related_companies else set()
    related = [
        company for company in (related_companies or [])
        if (key := re.sub(r"[^가-힣a-z0-9]", "", company.lower()))
        and not (has_display_name(title, reviewed[company]) if company in reviewed else key in title_key)
        and key not in aliases
        and key not in _NON_PARTY_TERMS
        and company != seller
        and key not in {"부동산", "분리", "분할", "사업부", "마트사업부", "대형마트", "본체", "경영권", "지분", "자회사", "계열사"}
    ]
    if related:
        entries.append((
            "관련 회사: " + ", ".join(related),
            {"party:" + re.sub(r"[^가-힣a-z0-9&]", "", company.lower()) for company in related},
        ))
    return [(filing_display_text(item.item, label), facts) for label, facts in entries[:2]]


def _telegram_title_already_describes_stage(title: str, label: str) -> bool:
    """Avoid repeating a narrative stage with a stronger parser label.

    An acquisition agreement headline need not call it a signed contract;
    failure to fund the balance already explains the transaction's delay.
    These are presentation guards only and do not manufacture history facts.
    """

    compact = re.sub(r"\s+", "", title).lower()
    if label == "무산·철회" and re.search(r"계약해지|합병협상종료", compact):
        return True
    if label == "계약 체결":
        return bool(re.search(
            r"(?:인수|매각|합병|양수|양도|거래|경영권).{0,18}(?:합의|계약|서명)",
            compact,
        ))
    if label == "거래 일정 연기":
        return bool(re.search(
            r"(?:거래|매각|인수|지급|납입|종결|클로징|일정|기한).{0,18}"
            r"(?:연기|지연|미뤄|늦어|늦춰|밀려|불발|연장)|"
            r"(?:잔금|대금).{0,20}(?:못(?:모|마련|조달|지급|납입|내)|미납|미지급|지연|연기)",
            compact,
        ))
    return False


def _telegram_supplement_stage_facts(label: str) -> set[str]:
    labels = {
        "거래 종결": "status:completed", "계약 체결": "status:contract",
        "주주총회 합병안 가결": "status:merger-shareholder-approved",
        "일부 거래 완료·잔여 거래 예정": "status:partial-completed",
        "우선협상대상자 선정": "status:preferred-bidder",
        "매각공고 게시": "status:sale-notice-published",
        "인수의향서 접수 개시": "status:loi-opened",
        "본입찰": "status:binding-bid", "예비입찰": "status:preliminary-bid",
        "실사 착수": "status:due-diligence", "실사 완료": "status:due-diligence-completed",
        "거래 일정 연기": "status:process-delayed", "거래 조건 변경": "status:terms-revised",
        "무산·철회": "status:failed", "인수 참여 철회": "status:failed", "공개매수": "status:tender-offer",
        "기업결합 심사": "status:regulatory-review", "기업결합 승인": "status:regulatory-approved",
        "조건부 승인": "status:regulatory-approved",
        "안건소위 통과·최종 승인 대기": "status:regulatory-subcommittee-passed",
        "기업결합 불허": "status:regulatory-blocked", "상장예심 신청": "status:ipo-applied",
        "상장예심 승인": "status:ipo-approved", "상장 완료": "status:ipo-listed",
        "증권신고서 제출": "status:ipo-registration-filed",
        "정정신고서 제출 요구": "status:filing-correction-requested",
        "승인신청 철회": "status:regulatory-application-withdrawn",
        "규제 집행": "status:regulatory-enforcement",
        "검찰 고발": "status:regulatory-criminal-referral",
        "수사 의뢰·송치": "status:regulatory-investigation-referral",
        "과징금 부과": "status:regulatory-fine",
        "법안소위 통과": "policy-status:subcommittee-passed",
        "상임위 통과": "policy-status:committee-passed",
        "법안 통과": "policy-status:passed",
        "시드": "round:seed", "프리 A": "round:pre-a", "프리A": "round:pre-a",
        "브리지": "round:bridge", "브릿지": "round:bridge",
        "시리즈 A": "round:series-a", "시리즈 B": "round:series-b",
        "시리즈 C": "round:series-c", "시리즈 D": "round:series-d",
        "시리즈 E": "round:series-e", "프리 IPO": "round:pre-ipo",
    }
    fact = labels.get(label)
    return {fact} if fact else set()


def _paired_share_purchase_terms(cluster: IssueCluster) -> tuple[str, str] | None:
    """Show old/new share legs only when the two filings and a report agree."""
    filings = [row.item for row in cluster.items if row.item.origin == "dart"]
    if (len(filings) != 2 or any(row.item.metadata.get("_publication_amount") == "omit" for row in cluster.items)
            or funding_amount_review(cluster).get("suppress_amount")):
        return None
    amounts = {}
    terms = set()
    for filing in filings:
        meta = filing.metadata
        fields = meta.get("transaction_material_fields") or {}
        if (meta.get("dart_detail_status") != "ok" or meta.get("transaction_type") != "acquisition"
                or meta.get("dart_is_correction") or not filing.published_at):
            return None
        issuer = filing.title.partition(" - ")[0].strip()
        target = re.sub(r"\s*\([A-Za-z][A-Za-z0-9 .&,-]+\)$", "", str(fields.get("target", "")).strip())
        roles = meta.get("transaction_party_roles") or {}
        if roles.get("target") != [fields.get("target")] or not is_plausible_transaction_entity(target):
            return None
        raw_amount = str(fields.get("transaction_amount", "")).replace(",", "")
        ratio = str(fields.get("holding_ratio", "")).rstrip("%")
        date = re.fullmatch(r"(\d{4})[-.년]\s*(\d{1,2})[-.월]\s*(\d{1,2})일?", str(fields.get("closing_date", "")))
        if not raw_amount.isdigit() or not date or not re.fullmatch(r"\d{1,3}(?:\.\d+)?", ratio):
            return None
        if not 0 < Decimal(ratio) <= 100 or int(raw_amount) == 0:
            return None
        terms.add((issuer, target, filing.published_at.date(), tuple(map(int, date.groups())), Decimal(ratio)))
        if "양수결정" in filing.title and roles.get("seller"):
            amounts["구주"] = Decimal(raw_amount).scaleb(-8)
        elif "취득결정" in filing.title and not roles.get("seller"):
            amounts["신주"] = Decimal(raw_amount).scaleb(-8)
    if len(terms) != 1 or set(amounts) != {"구주", "신주"}:
        return None
    issuer, target, filing_day, closing, ratio = terms.pop()
    try:
        closing_day = datetime(*closing).date()
    except ValueError:
        return None
    for row in cluster.items:
        item = row.item
        if (item.origin == "dart" or not item.published_at or item.published_at.date() >= closing_day
                or abs(item.published_at.date() - filing_day) > timedelta(days=1)
                or re.search(r"(?:인수|계약|거래)\s*(?:종결|완료|해지|철회|무산)", item.title)):
            continue
        for observation in item.raw_snippet.split("|"):
            if issuer not in item.title + observation or target not in observation:
                continue
            if re.search(r"지난해|작년|종전|과거|변경\s*전|예시", observation):
                continue
            # The report must identify both legs. Two acquisition forms alone
            # do not prove that a subscription was for newly issued shares.
            match = re.search(r"구주(?:\s*\d+(?:\.\d+)?\s*%)?[^.!?…|]{0,24}?(\d[\d,]*)\s*억"
                              r"[^.!?…|]{0,65}?신주(?:\s*\d+(?:\.\d+)?\s*%)?[^.!?…|]{0,28}?(\d[\d,]*)\s*억", observation)
            if not match:
                continue
            rounded = [Decimal(value.replace(",", "")) for value in match.groups()]
            if not all(korean_won_amounts_compatible((value, amounts[leg])) for value, leg in zip(rounded, ("구주", "신주"))):
                continue
            labels = []
            for value, leg in zip(rounded, ("구주", "신주")):
                approx = "약 " if value != amounts[leg] else ""
                labels.append(f"{leg} {approx}{format_korean_won_amount(value)}")
            pct = format(ratio.normalize(), "f")
            return f"{target} 지분 {pct}% 취득 예정 · " + " / ".join(labels), "stake-ratio:" + pct
    return None


def _telegram_cluster_presentation_kwargs(cluster: IssueCluster) -> dict:
    primary = _cluster_primary_item(cluster)
    editorial = _cluster_editorial_item(cluster)
    stage_label_override = None
    deal_status_override = None
    if effective_event_type(editorial) == EVENT_GOVERNANCE:
        governance_labels = {
            _governance_status_label(cluster_item)
            for cluster_item in cluster.items
            if effective_event_type(cluster_item) == EVENT_GOVERNANCE
        }
        # A representative headline can omit the family relationship even
        # when another report in the same event states it explicitly.
        if "승계" in governance_labels:
            stage_label_override = "승계"
    if effective_event_type(editorial) == EVENT_STARTUP_FUNDING:
        stage_label_override = _cluster_funding_label(cluster, editorial)
    material_status_label = (
        _cluster_material_status_label(cluster)
        if effective_event_type(editorial) == EVENT_MNA
        and _has_explicit_taxonomy(editorial)
        else ""
    )
    if material_status_label:
        # The representative article is selected for readability, not as the
        # sole authority on lifecycle state.  Use the reconciled event facts
        # so one historically misclassified article cannot render a card as
        # both failed and currently in bidding/contract.
        stage_label_override = material_status_label
        deal_status_override = {
            "거래 종결": "completed",
            "계약 체결": "signed",
            "인수 합의·승인 대기": "announced",
            "인수 협상": "process",
            "거래 일정 연기": "process",
            "우선협상대상자 선정": "process",
            "본입찰": "process",
            "예비입찰": "process",
            "실사 착수": "process",
            "실사 완료": "process",
            "무산·철회": "failed",
        }.get(material_status_label)
    supporting_filing_profile = _cluster_supporting_filing_profile(
        cluster,
        editorial,
    )
    if supporting_filing_profile is not None:
        stage_label_override, deal_status_override = supporting_filing_profile
    title = _cluster_title_override(cluster, primary) or None
    return {
        "related_companies": _telegram_cluster_related_companies(cluster),
        "share_purchase_terms": _paired_share_purchase_terms(cluster),
        "open_domestic_sale": (
            effective_event_type(editorial) == EVENT_MNA and editorial.geography == "korea_related"
            and domestic_open_sale_target([member.item for member in cluster.items])
        ),
        "stage_label_override": stage_label_override,
        "amount_override": _cluster_transaction_amount(cluster, primary),
        "title_override": title,
        "merger_terms": internal_merger_terms(cluster, title or primary.item.title),
        "evidence_facts": _cluster_facts(cluster),
        "tender_result": result_terms(filing) if (filing := result_for_items(cluster.items)) else None,
    }


def _reported_sale_stake_line(cluster: IssueCluster, title: str = "") -> str:
    """Show the seller's proposed tranche, never the buyer's resulting holding.

    The line is omitted when the visible headline already states the same
    percentage; the tranche's source article is one of the card's links.
    """
    evidence: dict[tuple[str, str, str], str] = {}
    for row in cluster.items:
        item = row.item
        if (item.origin == "dart" or not item.url or not re.search(r"매각|지분.{0,8}인수", item.title)
            or item.metadata.get("_publication_amount") == "omit"):
            continue
        if sale := proposed_stake_sale(item.title, item.raw_snippet):
            key = sale[:3]
            evidence[key] = min(item.url, evidence.get(key, item.url))
    if len(evidence) != 1:
        return ""
    (seller, target, pct), _url = next(iter(evidence.items()))
    if re.search(rf"(?<![\d.]){re.escape(str(pct))}\s*%", re.sub(r"<[^>]*>", "", title)):
        return ""
    return _tg(f"- 매각 논의 지분: {seller} 보유 {target} {pct}%")


def _telegram_cluster_lines(
    cluster: IssueCluster,
    idx: int,
    include_stage: bool,
    history_status: str | None = None,
    material_fact_delta: set[str] | None = None,
) -> list[str]:
    primary = _cluster_primary_item(cluster)
    suppress_amount = bool(funding_amount_review(cluster).get("suppress_amount"))
    presentation = _telegram_cluster_presentation_kwargs(cluster)
    lines = _telegram_item_lines(
        primary, idx=idx, include_stage=include_stage,
        history_status=history_status, material_fact_delta=material_fact_delta,
        **presentation,
    )
    # Facts about the deal sit above the source link with the other card
    # facts; links to other reports follow the source link.
    source = next((index for index, line in enumerate(lines) if "원문 열기 ↗</a>" in line), None)
    facts_at = source if source is not None else max(len(lines) - 1, 0)
    if not suppress_amount and (closing := subsidiary_closing(cluster.items)):
        lines.insert(facts_at, "- " + _tg(closing.label()) + " · " + _telegram_link(closing.price_url, "지분 보도"))
        facts_at += 1
    if not suppress_amount and (stake_line := _reported_sale_stake_line(cluster, lines[0] if lines else "")):
        lines.insert(facts_at, stake_line)
        facts_at += 1
    if not suppress_amount and (pre_money := verified_pre_money(cluster.items)):
        lines.insert(facts_at, "- 증자 전 기업가치 " + format_korean_won_amount(pre_money))
        facts_at += 1
    if via := _subsidiary_purchase(cluster):
        links = [_telegram_link(via["filing_url"], "자회사 공시")]
        if via["source_url"] != primary.item.url:
            links.insert(0, _telegram_link(via["source_url"], "지분 보도"))
        lines.insert(facts_at, "- " + _tg(_subsidiary_caption(via)) + " · " + " · ".join(links))
        facts_at += 1
    if label := _compact_market_label(cluster):
        lines.insert(facts_at, "- " + _tg(label))
        facts_at += 1
    if prior := primary.item.metadata.get("_prior_inquiry_report"):
        lines.insert(facts_at + 1 if source is not None else facts_at, _prior_report_line(prior))
    if (amount_tag := _card_amount_tag(cluster, primary, lines)) and lines and lines[0].endswith("</b>"):
        # Display only: the tag never becomes a delivered price fact, so a
        # later outlet's slightly different figure cannot cause a resend.
        lines[0] += " · " + _tg(amount_tag)
    if source is not None and (agreement := agreement_for_items(cluster.items)):
        link_at = next(i for i, line in enumerate(lines) if "원문 열기 ↗</a>" in line)
        lines[link_at] += " · " + _telegram_link(agreement["source_url"], "계약 공식 발표")
    if source is not None and (filing := supporting_transaction_filing(cluster)):
        link_at = next(i for i, line in enumerate(lines) if "원문 열기 ↗</a>" in line)
        lines[link_at] += " · " + _telegram_link(filing["source_url"], filing["label"])
    if source is not None and (pair := absorption_pair(primary.item)) and primary.item.origin != "dart":
        market = primary.item.metadata.get("_publication_target_market") or {}
        links = {proof.get("source_url", "") for proof in market.get("evidence", [])
                 if proof.get("basis") == "absorption_filing_address" and proof.get("target") == pair[1]}
        if market.get("country") == "KR" and len(links) == 1:
            url = links.pop()
            if (re.fullmatch(r"https://dart[.]fss[.]or[.]kr/dsaf001/main[.]do[?]rcpNo=[0-9]{14}", url)
                    and all(row.item.url != url for row in cluster.items)):
                link_at = next(i for i, line in enumerate(lines) if "원문 열기 ↗</a>" in line)
                lines[link_at] += " · " + _telegram_link(url, "합병 공시")
    if source is not None and (result := result_for_items(cluster.items)):
        # Link values supplied by another captured article as well as the
        # official filing. Existing card members already get source links.
        evidence = result.metadata.get("tender_result_evidence") or {}
        member_urls = {row.item.url for row in cluster.items}
        source_labels = {"shares": "매수 수량 보도", "eok": "매수대금 보도", "holding": "지분율 보도"}
        links = {}
        for key, label in source_labels.items():
            proof = evidence.get(key) if isinstance(evidence, dict) else None
            if isinstance(proof, dict) and (url := _safe_telegram_url(proof.get("source") or "")) and url not in member_urls:
                links.setdefault(url, []).append(label)
        if links:
            link_at = next(i for i, line in enumerate(lines) if "원문 열기 ↗</a>" in line)
            lines[link_at] += " · " + " · ".join(_telegram_link(url, "·".join(labels)) for url, labels in links.items())
    if len(cluster.items) <= 1:
        return lines

    extras = [item for item in cluster.items if not _same_cluster_item(item, primary)]
    if termination := termination_evidence(cluster):
        extras = [item for item in extras if item.item.url in termination["corroborating_urls"]]
    if not extras:
        return lines
    lines = lines[:-1]
    news_extras = [item for item in extras if item.item.origin != "dart"]
    filing_extras = [item for item in extras if item.item.origin == "dart"]
    material_extra = None
    if not suppress_amount and not termination_evidence(cluster):
        primary_facts, primary_without_related = _telegram_primary_fact_sets(cluster, primary, presentation=presentation)
        material_extra = _telegram_material_update_extra(
            primary, news_extras + filing_extras, material_fact_delta,
            primary_visible_facts=primary_without_related,
        )
    linkable_news_extras = [
        item
        for item in news_extras
        if material_extra is None or not _same_cluster_item(item, material_extra)
    ]
    linkable_filing_extras = [
        item
        for item in filing_extras
        if material_extra is None or not _same_cluster_item(item, material_extra)
    ]
    _news_limit, filing_limit = _telegram_related_link_limits(
        linkable_news_extras,
        linkable_filing_extras,
    )
    if material_extra is not None:
        is_material_filing = material_extra.item.origin == "dart"
        update_title = (
            f"공시: {_telegram_filing_label(material_extra)}"
            if is_material_filing
            else _telegram_display_title(material_extra.item.title, source_url=material_extra.item.url)
        )
        update_prefix = "- 중요 공시: " if is_material_filing else "- 중요 후속: "
        if not is_material_filing and tender_offer_claim_context(material_extra.item.title):
            update_prefix = "- 해명·주의: "
        elif material_extra.item.metadata.get("subsidiary_sale_rumor_evidence", {}).get("regulator_no_filing"):
            update_prefix = "- 현지 당국 입장: "
        update_line = (
            _tg(update_prefix)
            + _telegram_link(material_extra.item.url, update_title)
        )
        covered_facts = _telegram_material_extra_facts(material_extra).intersection(
            material_fact_delta or set()
        ).difference(primary_facts)
        fact_labels = [
            label for label, facts in _telegram_supplement_entries(material_extra)
            if facts.intersection(covered_facts)
        ]
        if fact_labels:
            update_line += " | " + _tg(" · ".join(fact_labels))
        lines.append(update_line)
    if linkable_news_extras:
        # Coverage sits on the source line: the count shows how widely the
        # deal was reported and one alternative source stays one tap away.
        supporting = []
        if package := sale_package(cluster.items):
            supporting = [row for row in linkable_news_extras if row.item.url in package["source_urls"]]
        if plan := diligence_schedule(cluster.items):
            supporting = [row for row in linkable_news_extras if row.item.url in plan["urls"]]
        if schedule := regulatory_deadline(cluster.items):
            supporting = [row for row in linkable_news_extras
                          if (other := regulatory_deadline([row])) and other[1] == schedule[1]]
        if presentation["merger_terms"] and not supporting:
            # A folded explanation of the reorganization is more useful here
            # than another announcement. Material updates keep their own line.
            supporting = [
                row for row in linkable_news_extras
                if not is_photo_caption(row) and re.search(r"지배구조.*(?:실익|영향|효과|분석)", row.item.title)
            ]
        selected_news_extras = _select_related_news_links(
            primary, supporting or linkable_news_extras, _news_limit,
        )
        coverage = _tg(f"유사 보도 {len(linkable_news_extras)}건")
        if selected_news_extras:
            coverage += " | " + " · ".join(_telegram_link(extra.item.url, "추가 보도") for extra in selected_news_extras)
        source_line = next((index for index, line in enumerate(lines) if "원문 열기 ↗</a>" in line), None)
        if source_line is not None:
            lines[source_line] += " · " + coverage
        else:
            lines.append("- " + coverage)
    if linkable_filing_extras:
        def filing_label(extra):
            if presentation["share_purchase_terms"]:
                return "구주 양수" if "양수결정" in extra.item.title else "신주 취득"
            return _telegram_filing_label(extra)

        filing_links = [
            _telegram_link(extra.item.url, f"공시: {filing_label(extra)}")
            for extra in sorted(
                linkable_filing_extras,
                key=_cluster_item_sort_key,
                reverse=True,
            )[:filing_limit]
        ]
        filing_line = _tg(f"- 관련 공시 {len(linkable_filing_extras)}건")
        if filing_links:
            filing_line += " | " + " · ".join(filing_links)
        lines.append(filing_line)
    lines.append("")
    return lines


def _cluster_material_status_label(cluster: IssueCluster) -> str:
    titles = " ".join(item.item.title for item in cluster.items).lower()
    facts = _cluster_facts(cluster)
    primary = _cluster_primary_item(cluster)
    if any(f.startswith("condition:regulatory-decision-by:") for f in facts):
        return "기업결합 심사"
    if ("status:regulatory-approved" in facts and not facts.intersection({"status:completed", "status:failed"})
            and primary.deal_status == STATUS_REGULATORY_APPROVED):
        return _regulatory_status_label(primary)
    if "status:regulatory-subcommittee-passed" in facts and not facts.intersection({
        "status:regulatory-approved", "status:regulatory-blocked", "status:completed",
    }):
        return "안건소위 통과·최종 승인 대기"
    if (
        primary.deal_status == "rumor"
        or is_tentative_transaction_milestone(primary.item.title)
    ) and "status:process-delayed" not in facts:
        return ""
    primary_label = _transaction_status_label(primary)
    fact_labels = {
        "일부 거래 완료·잔여 거래 예정": "status:partial-completed",
        "거래 종결": "status:completed",
        "계약 체결": "status:contract",
        "공개매각 전환": "status:public-sale-preparation",
        "공개매각": "status:public-sale-preparation",
        "매각공고 게시": "status:sale-notice-published",
        "인수의향서 접수 개시": "status:loi-opened",
        "우선협상대상자 선정": "status:preferred-bidder",
        "본입찰": "status:binding-bid",
        "예비입찰": "status:preliminary-bid",
        "실사 착수": "status:due-diligence",
        "실사 완료": "status:due-diligence-completed",
        "거래 일정 연기": "status:process-delayed",
        "거래 조건 변경": "status:terms-revised",
        "인수 참여 철회": "status:failed",
        "무산·철회": "status:failed",
    }
    if fact_labels.get(primary_label) in facts:
        return primary_label
    for fact, label in (
        ("status:partial-completed", "일부 거래 완료·잔여 거래 예정"),
        ("status:completed", "거래 종결"),
        ("status:failed", "무산·철회"),
        ("status:process-delayed", "거래 일정 연기"),
        ("status:terms-revised", "거래 조건 변경"),
        ("status:contract", "계약 체결"),
        ("status:public-sale-preparation", "공개매각 전환"),
        ("status:preferred-bidder", "우선협상대상자 선정"),
        ("status:binding-bid", "본입찰"),
        ("status:preliminary-bid", "예비입찰"),
        ("status:due-diligence-completed", "실사 완료"),
        ("status:due-diligence", "실사 착수"),
        ("status:loi-opened", "인수의향서 접수 개시"),
        ("status:sale-notice-published", "매각공고 게시"),
    ):
        if fact in facts:
            return label
    if (
        primary.deal_status == "announced"
        and _sports_acquisition_approval_pending(primary)
    ):
        return "인수 합의·승인 대기"
    # A negotiation article is a useful public label only while no later,
    # concrete lifecycle fact supersedes it.  Otherwise an old talks headline
    # can make a completed, signed, or failed deal look ongoing again.
    if (
        primary.deal_status in {"process", "review", "rumor"}
        and re.search(r"인수\s*협상", primary.item.title, flags=re.IGNORECASE)
        and not re.search(
            r"협상.{0,8}(?:결렬|무산|취소|중단)",
            primary.item.title,
            flags=re.IGNORECASE,
        )
    ):
        return "인수 협상"
    return ""


def _confirmed_funding_prefix(item: ClassifiedItem) -> str:
    """Keep a complete funding headline when the feed clips a trailing user metric."""
    if effective_event_type(item) != EVENT_STARTUP_FUNDING or not is_truncated_title(item.item.title):
        return ""
    clauses = re.split(r"…+|⋯+|\.{3,}", item.item.title.strip())
    if len(clauses) != 3 or clauses[2] or not re.fullmatch(
        r"\s*(?:사용자|이용자|가입자|회원)\s*(?:수\s*)?\d[\d,.만천백억 ]*명\s*", clauses[1]
    ):
        return ""
    prefix = clauses[0].strip()
    lead = re.split(r"(?<=[다요])[.]|[!?]", item.item.raw_snippet, maxsplit=1)[0]
    if not re.search(r"투자\s*유치(?:\s*(?:성공|완료))?$", prefix) or not re.search(
        r"투자(?:를)?\s*유치(?:했다|하였다|했다고|하는\s*데\s*성공했다)", lead
    ):
        return ""
    if re.search(r"추진|계획|예정|목표|실패|부인|사실무근|의혹|오보|알려[졌진]|사칭|거짓|허위|과거|지난해|작년", prefix + " " + lead):
        return ""
    recipient = explicit_funding_recipient(prefix, lead)
    if not recipient or recipient not in prefix or explicit_funding_recipient(lead) != recipient:
        return ""
    amounts = {value.eok for value in iter_korean_won_amounts(prefix)}
    if not amounts or amounts != {value.eok for value in iter_korean_won_amounts(lead)}:
        return ""
    rounds = funding_rounds_in_text(prefix)
    return prefix if len(rounds) == 1 and rounds == funding_rounds_in_text(lead) else ""


def _funding_display_title(cluster: IssueCluster, primary: ClassifiedItem | None = None) -> str:
    review = funding_amount_review(cluster)
    primary = primary or _cluster_primary_item(cluster)
    if not review.get("suppress_amount"):
        return _confirmed_funding_prefix(primary)
    recipient = re.sub(r"ai$", "AI", str(review["recipient"]))
    # A real headline from this card that names the recipient and the raise
    # but states no amount needs no neutral rewrite. It must not name a
    # different round from the one under review.
    recipient_key = re.sub(r"[^가-힣a-z0-9]", "", str(review["recipient"]).lower())
    amountless = [
        member for member in cluster.items
        if member.item.origin != "dart" and not is_truncated_title(member.item.title)
        and recipient_key and recipient_key in re.sub(r"[^가-힣a-z0-9]", "", member.item.title.lower())
        and re.search(r"투자\s*유치|투자를\s*유치|프리\s*-?\s*ipo|pre-?\s*ipo|시리즈\s*[a-f](?![a-z])",
                      member.item.title, re.IGNORECASE)
        and not re.search(r"\d[\d,.]*\s*(?:조|억|만|천)|\d[\d,.]*\s*(?:원|달러|유로|엔|파운드|위안)|\$\s*\d",
                          member.item.title)
        and funding_headline_rounds(member) <= ({review["round"]} if review.get("round") else set())
    ]
    if amountless:
        chosen = max(amountless, key=_cluster_item_sort_key).item.title
        return re.sub(r"^\s*(?:\[[^\]]+\]\s*)+", "", chosen).strip()
    # Otherwise say what the reader needs to know: outlets disagree on the
    # amount, so none is shown.
    planned_claim = any(claim.get("role") == "round_target" and claim.get("url") == primary.item.url
                        for claim in review.get("claims", []))
    if planned_claim or (primary.deal_status in {"process", "review"} and re.search(
        r"추진|목표|계획|예정|나섰|나선|나서|착수|준비|모색|속도\s*(?:낸|내)", primary.item.title
    )):
        label = _cluster_funding_label(cluster, primary).removesuffix(" 추진")
        round_label = f"{label} " if label and label != "투자유치" else ""
        return f"{recipient} {round_label}투자유치 추진…보도별 금액 엇갈려"
    return f"{recipient} 투자 유치…보도별 금액 엇갈려"


def _cluster_funding_label(
    cluster: IssueCluster,
    primary: ClassifiedItem,
) -> str:
    round_facts = {
        fact
        for fact in _cluster_facts(cluster)
        if fact.startswith("round:")
    }
    if len(round_facts) != 1:
        return _startup_investment_label(primary)
    label = {
        "round:bridge": "브리지",
        "round:seed": "시드",
        "round:pre-a": "프리 A",
        "round:series-a": "시리즈 A",
        "round:series-b": "시리즈 B",
        "round:series-c": "시리즈 C",
        "round:series-d": "시리즈 D",
        "round:series-e": "시리즈 E",
        "round:pre-ipo": "프리IPO",
    }.get(next(iter(round_facts)))
    if not label:
        return _startup_investment_label(primary)
    matching_labels = [
        _startup_investment_label(item)
        for item in cluster.items
        if next(iter(round_facts)) in material_event_facts([item])
    ]
    base_labels = {
        value.removesuffix(" 추진")
        for value in matching_labels
    }
    if len(base_labels) == 1 and "투자유치" not in base_labels:
        # ``round:series-b`` intentionally remains stable across sources, but
        # a single explicit ``프리 시리즈B`` report should keep that more
        # precise public label instead of being flattened to ``시리즈 B``.
        label = next(iter(base_labels))
    if matching_labels and all(value.endswith(" 추진") for value in matching_labels):
        return f"{label} 추진"
    return label


def _cluster_transaction_amount(
    cluster: IssueCluster,
    primary: ClassifiedItem,
) -> str:
    if funding_amount_review(cluster).get("suppress_amount") or any(
        item.item.metadata.get("_publication_amount") == "omit" for item in cluster.items
    ):
        return ""
    if negotiated_price_only(cluster.items):
        return ""
    primary_amount = _transaction_amount(primary)
    amounts = [
        amount
        for item in cluster.items
        if (amount := _transaction_amount(item))
    ]
    if not amounts:
        return ""
    profiles = [_cluster_amount_profile(amount) for amount in amounts]
    values = {value for _category, value in profiles}
    categories = {
        category
        for category, _value in profiles
        if category != "plain"
    }
    corroborated = _corroborated_business_transfer_amount(cluster, primary, profiles)
    if corroborated:
        return corroborated
    if len(values) != 1 or len(categories) > 1:
        return ""
    if primary_amount:
        return primary_amount
    preferred_category = next(iter(categories), "plain")
    return next(
        amount
        for amount, (category, _value) in zip(amounts, profiles)
        if category == preferred_category
    )


def _corroborated_business_transfer_amount(
    cluster: IssueCluster,
    primary: ClassifiedItem,
    profiles: list[tuple[str, str]],
) -> str:
    """Print a missing price only when named same-business headlines agree."""
    subject = business_unit_transaction_evidence(primary.item.title, "")
    if not subject or effective_event_type(primary) != EVENT_MNA:
        return ""
    if any(category not in {"plain", "transaction"} for category, _ in profiles):
        return ""
    if any(_has_explicit_transaction_price_revision(row.item.title) for row in cluster.items):
        return ""
    values = [parse_korean_won_amount(value) for _, value in profiles]
    if any(value is None for value in values) or not korean_won_amounts_compatible(values):
        return ""
    supporting: list[tuple[str, str]] = []
    for row in cluster.items:
        evidence = business_unit_transaction_evidence(row.item.title, "")
        if not evidence or any(
            canonical_company_name(evidence.get(role, "")) != canonical_company_name(subject.get(role, ""))
            for role in ("buyer", "seller")
        ) or not set(evidence.get("asset_aliases", [])).intersection(subject.get("asset_aliases", [])):
            continue
        title_only = replace(row, item=replace(row.item, raw_snippet="", metadata={}))
        amount = _transaction_amount(title_only)
        category, value = _cluster_amount_profile(amount)
        if category in {"plain", "transaction"} and parse_korean_won_amount(value) is not None:
            supporting.append((urlsplit(row.item.url).hostname or row.item.source, amount))
    if len({source for source, _ in supporting}) < 2:
        return ""
    # Every candidate passed the strict precise/coarse rounding comparison;
    # use an actually printed amount, never an average or invented precision.
    chosen = Counter(amount for _, amount in supporting).most_common(1)[0][0]
    return chosen if chosen.startswith("거래액 ") else "거래액 " + chosen


def _cluster_amount_profile(amount: str) -> tuple[str, str]:
    prefixes = (
        ("기업가치", "valuation"),
        ("펀드 결성액", "fund-size"),
        ("투자액", "investment"),
        ("거래액", "transaction"),
    )
    normalized = str(amount or "").strip()
    category = "plain"
    for prefix, label in prefixes:
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :].strip()
            category = label
            break
    value = re.sub(r"[\s,]+", "", normalized.lower())
    return category, value


def _cluster_sector(
    cluster: IssueCluster,
    primary: ClassifiedItem,
) -> str:
    # Some Aug. 12 Austal USA headlines lost either party during extraction,
    # which also let generic US/AI keywords overwrite the obvious
    # shipbuilding-and-defence sector.  The event-level evidence is stronger
    # than any one article's fallback label.
    normalized_event_text = re.sub(
        r"[^가-힣a-z0-9]+",
        "",
        " ".join(item.item.title.lower() for item in cluster.items),
    )
    if (
        "한화" in normalized_event_text
        and any(term in normalized_event_text for term in ("오스탈usa", "austalusa"))
        and "인수" in normalized_event_text
    ):
        return "제조/산업재"
    if primary.sector != "기타":
        return primary.sector
    sectors = {item.sector for item in cluster.items if item.sector != "기타"}
    return next(iter(sectors)) if len(sectors) == 1 else primary.sector


def _cluster_supporting_filing_profile(
    cluster: IssueCluster,
    primary: ClassifiedItem,
) -> tuple[str, str] | None:
    if primary.item.origin == "dart" or effective_event_type(primary) != EVENT_MNA:
        return None
    allowed_labels = {
        "거래 종결": "completed",
        "계약 체결": "signed",
        "경영권 양수도": "announced",
        "합병 결정": "announced",
        "지분 인수": "announced",
        "지분 매각": "announced",
        "사업 양수": "announced",
        "사업 양도": "announced",
        "공개매수": "announced",
    }
    profiles = {
        (label, allowed_labels[label])
        for item in cluster.items
        if item.item.origin == "dart"
        and item.item.metadata.get("supporting_delivery_evidence") is True
        if (label := _transaction_status_label(item)) in allowed_labels
    }
    return next(iter(profiles)) if len(profiles) == 1 else None


def _tender_counterstatement_extra(
    primary: ClassifiedItem, extras: list[ClassifiedItem],
) -> ClassifiedItem | None:
    """Keep a current response beside a disputed claim, including a new card."""
    context = tender_offer_claim_context(primary.item.title)
    if not context or primary.item.published_at is None:
        return None
    target = headline_primary_transaction_target(primary.item.title)
    if not target or not is_plausible_transaction_entity(target):
        return None
    target = canonical_company_name(target)
    primary_time = event_item_chronology_key(primary)[0]
    candidates = []
    for extra in extras:
        other_context = tender_offer_claim_context(extra.item.title)
        if not other_context or other_context == context or extra.item.origin == "dart":
            continue
        other_target = headline_primary_transaction_target(extra.item.title)
        if not other_target or canonical_company_name(other_target) != target:
            continue
        if extra.item.published_at is None or abs(event_item_chronology_key(extra)[0] - primary_time) > timedelta(days=2):
            continue
        candidates.append(extra)
    if not candidates:
        return None
    return max(candidates, key=lambda row: (
        {"denied": 3, "warning": 2, "claim": 1}[tender_offer_claim_context(row.item.title)],
        event_item_chronology_key(row)[0],
    ))


_SPECULATIVE_STAGE_RE = re.compile(
    r"(?:인수|매각|합병)\s*(?:추진|검토|타진|협상(?!\s*(?:타결|완료|마무리))|설|근접|막바지|저울)|인수전|물망|노린다|노리나"
)


def _telegram_material_update_extra(
    primary: ClassifiedItem,
    extras: list[ClassifiedItem],
    material_fact_delta: set[str] | None = None,
    *,
    primary_visible_facts: set[str] | None = None,
) -> ClassifiedItem | None:
    if proposal([primary, *extras]) or sale_package([primary, *extras]):
        return None
    if all(row.item.metadata.get("_tender_response") for row in [primary, *extras]) or all(
            row.item.metadata.get("_mandatory_tender_policy") for row in [primary, *extras]):
        return None
    counterstatement = _tender_counterstatement_extra(primary, extras)
    if counterstatement is not None:
        return counterstatement
    desired_delta = set(material_fact_delta or ())
    if not desired_delta:
        return None
    if primary.deal_status in {"announced", "signed", "completed"} and not _SPECULATIVE_STAGE_RE.search(primary.item.title):
        # 12/09: the 19조 acquisition card printed "모덱서스 인수 추진…20조원
        # 규모" as its important follow-up. An earlier-stage report is not
        # an update to a confirmed deal.
        extras = [row for row in extras
                  if row.deal_status not in {"process", "review", "rumor"} and not _SPECULATIVE_STAGE_RE.search(row.item.title)]
        if not extras:
            return None
    omit_amount = any(
        item.item.metadata.get("_publication_amount") == "omit"
        for item in [primary, *extras]
    )
    primary_facts = (
        set(primary_visible_facts) if primary_visible_facts is not None
        else _telegram_visible_item_facts(primary)
    )
    desired = desired_delta.difference(primary_facts)
    if primary_facts.intersection({"status:contract", "status:completed"}):
        desired.difference_update({
            "status:preferred-bidder", "status:binding-bid",
            "status:preliminary-bid", "status:preliminary-bid-closed", "status:due-diligence",
            "status:sale-notice-published", "status:loi-opened",
        })
    if "status:completed" in primary_facts:
        desired.discard("status:contract")
    if "status:preferred-bidder" in primary_facts:
        desired.difference_update({"status:binding-bid", "status:preliminary-bid", "status:preliminary-bid-closed"})
    elif "status:binding-bid" in primary_facts:
        desired.difference_update({"status:preliminary-bid", "status:preliminary-bid-closed"})
    elif "status:due-diligence" in primary_facts:
        desired.discard("status:preliminary-bid-closed")
    primary_prices = {
        fact for fact in primary_facts if fact.startswith("price:")
    }
    if primary_prices:
        desired = {
            fact
            for fact in desired
            if not (
                fact.startswith("price:")
                and any(
                    price_facts_are_currency_equivalent(fact, primary_price)
                    for primary_price in primary_prices
                )
            )
        }
    if not desired:
        return None
    ranked: list[
        tuple[
            int,
            int,
            datetime,
            int,
            tuple[bool, int, int, datetime],
            ClassifiedItem,
        ]
    ] = []
    for extra in extras:
        if omit_amount and (
            list(iter_korean_won_amounts(extra.item.title))
            or re.search(r"\$\s*\d|\d[\d,.]*\s*(?:억|만)?\s*(?:달러|usd|eur|유로)", extra.item.title, re.IGNORECASE)
        ):
            # Retain its numbered link, without repeating a conflicting amount
            # in the important-update title.
            continue
        extra_facts = _telegram_link_title_facts(extra)
        for _label, visible_facts in _telegram_supplement_entries(extra):
            extra_facts.update(visible_facts)
        # Newly extracted parties and opaque field hashes are not proof of
        # a changed transaction. A follow-up needs a visible concrete fact.
        extra_facts = {
            fact for fact in extra_facts
            if (fact.startswith(("status:", "round:", "price:", "amount:", "funding-target:", "fund-size:", "policy-status:"))
                or fact in {
                    "party:" + re.sub(r"[^가-힣a-z0-9]+", "", (canonical_company_name(party) or party).lower())
                    for party in current_consortium_participants(extra.item.title)
                })
            and fact != "status:observed"
        }
        meaningful = extra_facts.intersection(desired)
        if meaningful:
            desired_coverage = len(meaningful)
            material_priority = max(
                (_material_fact_priority(fact) for fact in meaningful),
                default=0,
            )
            ranked.append(
                (
                    desired_coverage,
                    material_priority,
                    extra.item.published_at or datetime.min.replace(
                        tzinfo=timezone.utc
                    ),
                    len(meaningful),
                    _cluster_item_sort_key(extra),
                    extra,
                )
            )
    if not ranked:
        return None
    return max(ranked, key=lambda value: value[:-1])[-1]


def _telegram_delivered_facts(
    cluster: IssueCluster,
    material_fact_delta: set[str] | None = None,
) -> set[str]:
    primary = _cluster_primary_item(cluster)
    if review := proposal(cluster):
        return set(review["facts"])
    if closing := subsidiary_closing(cluster.items):
        return closing.facts()
    desired_delta = set(material_fact_delta or ())
    primary_facts, primary_without_related = _telegram_primary_fact_sets(cluster, primary)
    delivered = set(primary_facts)
    if funding_amount_review(cluster).get("suppress_amount"):
        # The neutral headline and numbered source links expose no amount.
        return {fact for fact in delivered if not fact.startswith(("amount:", "funding-target:", "price:"))}
    if _cluster_supporting_filing_profile(cluster, _cluster_editorial_item(cluster)) is not None:
        delivered.discard("stage:ongoing")
    extras = [item for item in cluster.items if not _same_cluster_item(item, primary)]
    news_extras = [item for item in extras if item.item.origin != "dart"]
    filing_extras = [item for item in extras if item.item.origin == "dart"]
    material_extra = _telegram_material_update_extra(
        primary,
        news_extras + filing_extras,
        material_fact_delta,
        primary_visible_facts=primary_without_related,
    )
    linkable_news_extras = [
        item
        for item in news_extras
        if material_extra is None or not _same_cluster_item(item, material_extra)
    ]
    linkable_filing_extras = [
        item
        for item in filing_extras
        if material_extra is None or not _same_cluster_item(item, material_extra)
    ]
    _news_limit, filing_limit = _telegram_related_link_limits(
        linkable_news_extras,
        linkable_filing_extras,
    )
    if material_extra is not None:
        delivered.update(_telegram_link_title_facts(material_extra))
        material_extra_delta = _telegram_material_extra_facts(
            material_extra
        ).intersection(desired_delta).difference(primary_facts)
        for _label, facts in _telegram_supplement_entries(material_extra):
            if facts.intersection(material_extra_delta):
                delivered.update(facts)
    for filing in sorted(
        linkable_filing_extras,
        key=_cluster_item_sort_key,
        reverse=True,
    )[:filing_limit]:
        delivered.update(_telegram_link_title_facts(filing))
    if any(item.item.metadata.get("_publication_amount") == "omit" for item in cluster.items):
        delivered = {fact for fact in delivered if not fact.startswith(("amount:", "funding-target:", "price:", "deal-field:transaction-value:"))}
    if negotiated_price_only(cluster.items):
        delivered = {fact for fact in delivered if not fact.startswith("price:")}
    return delivered


def _telegram_primary_card_facts(
    cluster: IssueCluster,
    primary: ClassifiedItem,
    *,
    include_related_party_facts: bool = True,
) -> set[str]:
    complete, without_related = _telegram_primary_fact_sets(cluster, primary)
    return complete if include_related_party_facts else without_related


def _telegram_primary_fact_sets(
    cluster: IssueCluster, primary: ClassifiedItem, *, presentation: dict | None = None,
) -> tuple[set[str], set[str]]:
    """The visible facts, with and without names attached only as related companies."""
    if presentation is None:
        presentation = _telegram_cluster_presentation_kwargs(cluster)
    title = presentation["title_override"] or _telegram_display_title(primary.item.title, source_url=primary.item.url)
    facts = _telegram_title_facts(primary, title)
    if primary.item.origin != "dart" and abandoned_ipo_buyout_target(title, primary.item.raw_snippet):
        facts.add("condition:ipo-withdrawal-full-buyout")
    sale = primary.item.metadata.get("_corroborated_sale_target") or {}
    if sale.get("kind") == "sale_review" and (buyer := sale.get("parties", {}).get("buyer")):
        short = re.sub(r"^[A-Z]{2,4}(?=[가-힣])", "", buyer)
        if short in title and sale["target"] in compact_entity_text(title) and re.search(r"인수\s*검토|인수설", title):
            facts.add("party:" + compact_entity_text(buyer))
    facts.update(displayed_disposal_prices(cluster, title))
    if via := _subsidiary_purchase(cluster):
        facts.add("stake-ratio:" + via["stake"])
    kwargs = dict(presentation)
    kwargs["title"] = kwargs.pop("title_override")
    visible: set[str] = set()
    for _label, supplement_facts in _telegram_supplement_entries(primary, **kwargs):
        visible.update(supplement_facts)
    if visible.intersection({"status:contract", "status:completed"}):
        visible.add("stage:confirmed")
    # A name on a related-company line alone does not describe a newly
    # joined participant. Keep this distinction when choosing follow-up links.
    return facts | visible, facts | {fact for fact in visible if not fact.startswith("party:")}


def _telegram_delivered_event_aliases(
    cluster: IssueCluster,
    material_fact_delta: set[str] | None = None,
) -> set[str]:
    """Return history aliases whose issuer name is visible in this card."""

    aliases = cluster_event_aliases(cluster)
    if not aliases:
        return set()

    primary = _cluster_primary_item(cluster)
    visible_fragments = [primary.item.title]
    kwargs = _telegram_cluster_presentation_kwargs(cluster)
    kwargs["title"] = kwargs.pop("title_override")
    visible_fragments.extend(
        label for label, _facts in _telegram_supplement_entries(primary, **kwargs)
    )

    extras = [
        item
        for item in cluster.items
        if not _same_cluster_item(item, primary)
    ]
    material_extra = _telegram_material_update_extra(
        primary,
        extras,
        material_fact_delta,
        primary_visible_facts=_telegram_primary_card_facts(
            cluster, primary, include_related_party_facts=False,
        ),
    )
    if material_extra is not None:
        # Unlike ordinary "기사 N" links, an important-update link exposes a
        # title and can therefore deliver an issuer-level alias.
        update_title = (
            f"공시: {_telegram_filing_label(material_extra)}"
            if material_extra.item.origin == "dart"
            else _telegram_display_title(material_extra.item.title, source_url=material_extra.item.url)
        )
        visible_fragments.append(update_title)

    normalized_visible = [
        re.sub(r"[^가-힣a-z0-9&]+", "", value.lower())
        for value in visible_fragments
        if value
    ]
    delivered: set[str] = set()
    prefix = "event:capital-market:"
    suffix = ":ipo"
    for alias_event_id in aliases:
        if not (
            alias_event_id.startswith(prefix)
            and alias_event_id.endswith(suffix)
        ):
            continue
        issuer = alias_event_id[len(prefix) : -len(suffix)]
        variants = {
            re.sub(r"[^가-힣a-z0-9&]+", "", variant.lower())
            for variant in entity_name_variants(issuer)
            if variant
        }
        if any(
            variant and variant in fragment
            for variant in variants
            for fragment in normalized_visible
        ):
            delivered.add(alias_event_id)
    return delivered


def _telegram_material_fact_delta(
    briefing: Briefing,
    cluster: IssueCluster,
) -> set[str]:
    event_id = history_event_id(cluster)
    if briefing.event_statuses.get(event_id) != "updated":
        return set()
    return set(briefing.event_fact_deltas.get(event_id, []))


def _telegram_material_extra_facts(item: ClassifiedItem) -> set[str]:
    """Facts available for an explicit, linked important-update line."""

    return material_event_facts([item])


def _telegram_link_title_facts(item: ClassifiedItem) -> set[str]:
    """Facts stated by a linked title or compact filing label only."""

    facts = _telegram_title_facts(item, item.item.title)
    if item.item.origin == "dart":
        label_facts = _telegram_title_facts(item, _telegram_filing_label(item))
        return label_facts.union(fact for fact in facts if fact.startswith("filing:"))
    return facts


def _telegram_title_facts(item: ClassifiedItem, title: str) -> set[str]:
    """Extract headline evidence without inheriting hidden parser metadata."""

    if item.item.metadata.get("_mandatory_tender_policy"):
        return material_event_facts([replace(item, item=replace(item.item, title=title, raw_snippet=""))])
    if item.item.metadata.get("_tender_response") and pending_tender(title):
        return {"condition:tender-decision-pending"}
    if item.item.published_at and title.endswith("현장 실사 예정"):
        if month := visible_diligence_month(title, item.item.published_at):
            return {month}
    if exchange := item.item.metadata.get("_exchange_update"):
        return {exchange["fact"]} if exchange["title"] in title else set()
    if item.item.origin != "dart" and (inquiry := acquisition_inquiry_evidence(title)):
        return {"status:acquisition-inquiry"} if inquiry["role"] == "disclosure" else {"status:observed"}
    if schedule := item.item.metadata.get("_corrected_payment_schedule"):
        if schedule["issuer"] in title and schedule["label"] in title:
            return {"condition:payment-schedule:" + schedule["label"]}
    if loi_receipt(title)[1] == "confirmed":
        return {"status:loi-receipt-confirmed"}
    if ((target := company_denied_sale(item.item.title, item.item.raw_snippet)) and target in title
            and re.search(r"매각\s*(?:검토|추진)", title)):
        # The publisher's headline states the review; a denial is visible
        # only when the headline itself carries it.
        return {"status:sale-review"} | ({"status:company-denied-sale"} if re.search(r"부인|아니", title) else set())
    visible_news = replace(item.item, title=title, raw_snippet="", metadata={})
    visible_item = replace(
        item,
        item=visible_news,
        stage="확인 필요",
        deal_status="unknown",
        control_effect="unknown",
        tags=[],
    )
    facts = material_event_facts([visible_item])
    if item.item.origin != "dart" and visible_priced_purchase_contract(title):
        facts.add("status:contract")
    if item.item.origin != "dart" and (pair := visible_signed_purchase_parties(title)):
        facts.update({"party:" + pair[0], "status:contract"})
    if item.item.metadata.get("voting_cap_subscription_evidence") and (cap := VOTING_CAP_CHANGE.search(title)):
        return {"condition:voting-cap:" + _canonical_decimal_text(cap["new"])}
    # This response can name the bank only in the source's lead. The
    # regulator's distinct statement must still be visible in the shown title.
    if (item.item.metadata.get('subsidiary_sale_rumor_evidence', {}).get('regulator_no_filing')
            and re.search(r'(?:당국|감독청).{0,20}공식\s*보고\s*없', title)):
        facts = {'status:regulator-no-filing'}
    if largest_shareholder_change_parties(title):
        # The title itself proves the ownership result and prints its stake.
        # Recover only that explicit ratio; do not restore hidden classifier
        # status/control fields discarded above or infer ratios from a snippet.
        clauses = re.split(r"…|⋯|\.{2,}|·{2,}", title)
        owner_ratio_title = " … ".join([
            clauses[0],
            *(clause for clause in clauses[1:] if re.match(r"\s*(?:지분(?:율)?|보유\s*지분|의결권|주식)\s*\d", clause)),
        ])
        facts.update(_confirmed_news_stake_ratio_facts(replace(
            visible_item, item=replace(visible_news, title=owner_ratio_title), deal_status="announced",
        )))
    # An acquisition title can insert a product clause before its named asset.
    # Preserve the buyer/seller visible in that title without borrowing roles
    # from an undisplayed snippet or parser metadata.
    title_roles = business_unit_transaction_evidence(title, "") if effective_event_type(item) == EVENT_MNA else {}
    facts.update(
        "party:" + re.sub(r"[^가-힣a-z0-9&]", "", canonical_company_name(name).lower())
        for role in ("buyer", "seller")
        if (name := title_roles.get(role, "")) and is_plausible_transaction_entity(name)
    )
    probe = _presentation_evidence_item(item)
    if is_future_transaction_completion(probe) or has_partial_transaction_completion(probe):
        # The source snippet can disambiguate a truncated closing headline.
        # Removing that snippet for visible-fact extraction must not reinstate
        # a completion already contradicted by the article's current evidence.
        facts.discard("status:completed")
        if "status:contract" not in facts:
            facts.discard("stage:confirmed")
    if facts.intersection({"status:contract", "status:completed"}):
        facts.add("stage:confirmed")
    elif facts.intersection({"status:preferred-bidder", "status:binding-bid", "status:preliminary-bid", "status:due-diligence", "status:process-restart", "status:sale-notice-published", "status:loi-opened"}):
        facts.add("stage:ongoing")
    title_control_patterns = {
        "control_transfer": r"경영권|최대주주",
        "business_transfer": r"사업\s*(?:부|부문|이전|양수|양도)|영업\s*(?:양수|양도)",
        "joint_control": r"공동\s*(?:지배|경영권)",
        "non_control": r"비경영권|경영권\s*(?:없는|과\s*무관)",
    }
    explicit_control = {
        "control:" + item.control_effect
    } if (
        item.deal_status != "rumor"
        and item.control_effect in title_control_patterns
        and re.search(title_control_patterns[item.control_effect], title)
    ) else set()
    amount = "" if item.deal_status == "rumor" else _transaction_amount(visible_item)
    visible_amounts = _visible_amount_facts(facts, amount)
    if paid_new_share_owner_evidence(title, item.item.raw_snippet):
        # The amount is printed in this investment headline; the source-bound
        # paid issuance supplies its role, never an undisplayed numeric value.
        visible_amounts.update(_price_facts(title).intersection(facts))
    # A visible investment budget is not visible acquisition consideration.
    # Use a source-bound role correction only to remove that mislabel; never
    # import a hidden amount from the article into displayed/sent facts.
    if item.deal_status != "rumor" and re.search(
            r"(?:인수|매각|매입)\s*(?:제안|가|가격|전에|에)?\s*[\d,.]+\s*(?:조|억)|[\d,.]+\s*(?:조|억)\s*원?\s*(?:대|규모)?\s*"
            r"(?:에\s*(?:인수|매각|매입)|제시|제안|베팅|써내)", title):
        # 12/02 "홈플러스 인수 제안 1조원대…": an offer price printed beside the
        # deal verb in the shown headline is read even though it is not signed.
        visible_amounts.update(_price_facts(title).intersection(facts))
    rejected_price_roles = _price_facts(title) - _price_facts(title, role_evidence=item.item.raw_snippet)
    visible_amounts.difference_update(rejected_price_roles)
    if effective_event_type(item) == EVENT_STARTUP_FUNDING and item.deal_status != "rumor":
        # These facts were extracted from this displayed title alone. The
        # funding parser distinguishes a current raise from a cumulative total;
        # an adjacent cumulative label must not erase the current visible raise.
        visible_amounts.update(fact for fact in facts if fact.startswith("amount:"))
    return {fact for fact in facts if not fact.startswith(("price:", "amount:", "funding-target:", "control:", "deal-field:"))}.union(
        visible_amounts, explicit_control,
        _telegram_visible_structured_facts(item, title),
    )


def _telegram_visible_structured_facts(item: ClassifiedItem, title: str) -> set[str]:
    """Retain official values only when the actual value is printed."""

    if item.item.origin != "dart":
        return set()
    evidence = material_event_facts([item])
    # The readable name is the same legal person. Keep the original party
    # fact when its verified display name was visible, including the issuer.
    title_key = re.sub(r"[^가-힣a-z0-9&]", "", title.lower())
    reviewed = {re.sub(r"[^가-힣a-z0-9&]", "", row["source_name"].lower()): row["display_name"]
                for row in disclosure_names(item.item) if "(" not in row["source_name"] and "㈜" not in row["source_name"]}
    visible = set()
    for fact in evidence:
        if fact.startswith("party:"):
            name = re.sub(r"[^가-힣a-z0-9&]", "", fact.removeprefix("party:").lower())
            shown = has_display_name(title, reviewed[name]) if name in reviewed else name in title_key
            if shown:
                visible.add(fact)
    value = str(item.item.metadata.get("transaction_value") or "").strip()
    value_amounts = {amount.eok for amount in iter_korean_won_amounts(value)}
    title_amounts = {amount.eok for amount in iter_korean_won_amounts(title)}
    numeric_won = re.sub(r"[,\s원]+", "", value)
    matching_value = bool(value_amounts.intersection(title_amounts)) or (
        numeric_won.isdigit()
        and any(amount * 100_000_000 == int(numeric_won) for amount in title_amounts)
    )
    visible.update(filing_headline_facts(item.item, title))
    if matching_value and re.search(r"거래\s*(?:금액|대금|액)|인수\s*대금|매각\s*대금|양수도\s*대금", title):
        visible.update(fact for fact in evidence if fact.startswith("deal-field:transaction-value:"))
    return visible


def _telegram_material_fact_labels(
    facts: set[str],
    item: ClassifiedItem,
) -> list[str]:
    labels: list[str] = []
    status_labels = {
        "status:failed": "무산·철회",
        "status:unconfirmed": "검토·미확정",
        "status:denied": "거래설 부인",
        "status:completed": "거래 종결",
        "status:contract": "계약 체결",
        "status:tender-offer": "공개매수",
        "status:take-private": "자진 상장폐지",
        "status:preferred-bidder": "우선협상대상자",
        "status:binding-bid": "본입찰",
        "status:preliminary-bid": "예비입찰",
        "status:due-diligence": "실사 착수",
        "status:due-diligence-completed": "실사 완료",
        "status:sale-notice-published": "매각공고 게시",
        "status:loi-opened": "인수의향서 접수 개시",
        "status:process-delayed": "거래 일정 연기",
        "status:terms-revised": "거래 조건 변경",
        "status:regulatory-review": "기업결합 심사",
        "status:regulatory-subcommittee-passed": "안건소위 통과·최종 승인 대기",
        "status:regulatory-approved": "기업결합 승인",
        "status:regulatory-blocked": "기업결합 불허",
        "status:ipo-applied": "상장예심 신청",
        "status:ipo-approved": "상장예심 승인",
        "status:ipo-registration-filed": "증권신고서 제출",
        "status:filing-correction-requested": "정정신고서 제출 요구",
        "status:regulatory-application-withdrawn": "승인신청 철회",
        "status:regulatory-enforcement": "규제 집행",
        "status:regulatory-criminal-referral": "검찰 고발",
        "status:regulatory-investigation-referral": "수사 의뢰·송치",
        "status:regulatory-fine": "과징금 부과",
        "status:ipo-listed": "상장 완료",
        "policy-status:proposal": "세제개편안",
        "policy-status:confirmed": "제도 확정",
        "policy-status:subcommittee-passed": "법안소위 통과",
        "policy-status:committee-passed": "상임위 통과",
        "policy-status:passed": "법안 통과",
        "policy-status:promulgated": "법령 공포",
        "policy-status:effective": "법령 시행",
        "policy-status:effective-pending": "시행 예정",
        "policy-status:impact": "시행 효과",
        "control:control_transfer": "경영권 이전",
        "control:business_transfer": "사업 이전",
        "control:joint_control": "공동지배",
        "control:non_control": "비경영권",
    }
    round_labels = {
        "round:seed": "시드",
        "round:pre-a": "프리A",
        "round:series-a": "시리즈A",
        "round:series-b": "시리즈B",
        "round:series-c": "시리즈C",
        "round:series-d": "시리즈D",
        "round:series-e": "시리즈E",
        "round:pre-ipo": "프리IPO",
    }
    for fact in sorted(
        facts,
        key=lambda value: (-_material_fact_priority(value), value),
    ):
        if fact == "control:non_control" and effective_event_type(item) != EVENT_MINORITY_EQUITY:
            continue
        label = status_labels.get(fact) or round_labels.get(fact)
        if label and label not in labels:
            labels.append(label)
    for label in _telegram_dart_change_labels(facts):
        if label not in labels:
            labels.append(label)
    if any(fact.startswith("price:") for fact in facts):
        amount = _transaction_amount(item)
        if amount:
            labels.append(
                amount
                if amount.startswith(("거래액 ", "기업가치 "))
                else f"거래액 {amount}"
            )
    elif any(fact.startswith("amount:") for fact in facts):
        amount = _transaction_amount(item)
        if amount:
            labels.append(
                amount if amount.startswith("투자액 ") else f"투자액 {amount}"
            )
    elif any(fact.startswith("fund-size:") for fact in facts):
        amount = _fund_closing_amount(item)
        if amount:
            labels.append(amount)
    return labels[:3]


def _telegram_dart_change_fact_groups(
    facts: set[str],
) -> list[tuple[str, set[str]]]:
    field_labels = (
        (("merger-ratio",), "합병비율 변경"),
        (("exchange-ratio",), "교환비율 변경"),
        (("transaction-amount", "transaction-value"), "거래금액 변경"),
        (("holding-ratio",), "지분율 변경"),
        (("share-count",), "주식 수 변경"),
        (("target", "parties"), "거래상대방 변경"),
        (("conditions",), "거래조건 변경"),
        (
            (
                "contract-date",
                "payment-date",
                "effective-date",
                "closing-date",
            ),
            "거래일정 변경",
        ),
    )
    grouped: dict[str, set[str]] = {}
    for field_names, label in field_labels:
        matching = {
            fact
            for fact in facts
            if any(
                fact.startswith(f"deal-field:{field_name}:")
                for field_name in field_names
            )
        }
        if matching:
            grouped.setdefault(label, set()).update(matching)
    party_facts = {
        fact
        for fact in facts
        if fact.startswith("party:")
    }
    if party_facts:
        grouped.setdefault("거래상대방 변경", set()).update(party_facts)
    mapped_facts = {
        fact
        for matching_facts in grouped.values()
        for fact in matching_facts
    }
    unmapped_deal_fields = {
        fact
        for fact in facts
        if fact.startswith("deal-field:")
        and fact not in mapped_facts
    }
    if unmapped_deal_fields:
        # New DART parsers can introduce structured field names before the
        # presentation mapping is expanded. Keep those changes visible and
        # consumable instead of creating a permanent daily update loop.
        grouped.setdefault("거래조건 변경", set()).update(
            unmapped_deal_fields
        )
    return list(grouped.items())


def _telegram_dart_change_labels(facts: set[str]) -> list[str]:
    return [
        label
        for label, _matching_facts in _telegram_dart_change_fact_groups(facts)
    ]


def _telegram_dart_change_facts(facts: set[str]) -> set[str]:
    """Return structured DART deltas represented by changed-field labels."""

    return {
        fact
        for _label, matching_facts in _telegram_dart_change_fact_groups(facts)
        for fact in matching_facts
    }.union(
        fact
        for fact in facts
        if fact.startswith("deal-field:")
    )


def _telegram_dart_change_facts_for_labels(
    facts: set[str],
    visible_labels: list[str],
) -> set[str]:
    """Map the labels actually printed on a card back to their source facts."""

    visible = set(visible_labels)
    return {
        fact
        for label, matching_facts in _telegram_dart_change_fact_groups(facts)
        if label in visible
        for fact in matching_facts
    }


def _material_fact_priority(fact: str) -> int:
    if fact in {
        "status:failed",
        "status:completed",
        "status:contract",
        "status:regulatory-approved",
        "status:regulatory-blocked",
    } or fact.startswith("control:"):
        return 4
    if fact.startswith(("price:", "fund-size:")) or fact.startswith("status:ipo-"):
        return 3
    if fact.startswith("status:") or fact.startswith("stage:"):
        return 2
    return 1


def _telegram_visible_item_facts(item: ClassifiedItem) -> set[str]:
    """Extract facts from fields the Telegram card actually exposes."""

    facts = _telegram_title_facts(item, _telegram_display_title(item.item.title, source_url=item.item.url))
    for _label, visible_facts in _telegram_supplement_entries(item):
        facts.update(visible_facts)
    if facts.intersection({"status:contract", "status:completed"}):
        # A visible signed/completed milestone entails the broader phase.
        facts.add("stage:confirmed")
    elif facts.intersection({"status:preferred-bidder", "status:binding-bid", "status:preliminary-bid", "status:due-diligence", "status:process-restart", "status:sale-notice-published", "status:loi-opened"}):
        facts.add("stage:ongoing")
    return facts


def _visible_amount_facts(facts: set[str], rendered_amount: str) -> set[str]:
    """A visible total cannot stand in for every amount in a hidden snippet."""
    if not rendered_amount:
        return set()
    displayed_won = {amount.eok for amount in iter_korean_won_amounts(rendered_amount)}
    result = set()
    for fact in facts:
        if not fact.startswith(("price:", "amount:", "funding-target:", "fund-size:")):
            continue
        fact_won = {amount.eok for amount in iter_korean_won_amounts(fact)}
        if fact_won and fact_won.intersection(displayed_won):
            result.add(fact)
        elif not fact_won and not displayed_won:
            value = re.sub(r"[\s,]+", "", fact.split(":", 1)[1].lower())
            if value and re.sub(r"[\s,]+", "", rendered_amount.lower()).endswith(value):
                result.add(fact)
    return result


def _telegram_related_link_limits(
    news_extras: list[ClassifiedItem],
    filing_extras: list[ClassifiedItem],
) -> tuple[int, int]:
    if news_extras and filing_extras:
        news_limit = 1
        filing_limit = min(TELEGRAM_SIMILAR_LINK_LIMIT - news_limit, len(filing_extras))
        return news_limit, max(1, filing_limit)
    if news_extras:
        return 1, 0
    return 0, min(TELEGRAM_SIMILAR_LINK_LIMIT, len(filing_extras))


def _telegram_filing_label(item: ClassifiedItem) -> str:
    return filing_display_text(item.item, _filing_label_text(item))


def _filing_label_text(item: ClassifiedItem) -> str:
    if item.item.metadata.get("_exchange_update", {}).get("fact") == "status:exchange-signed":
        return item.item.title.partition(" - ")[0].strip() + " 계약서 날인"
    title = re.sub(r"\s+", " ", item.item.title).strip()
    title = re.sub(r"^[^-–—]{1,50}\s*[-–—]\s*", "", title)
    title = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", title)
    compact_rules = [
        (r"기업인수목적회사관련합병취소부인사실발생", "합병 취소·부인 공시"),
        (r"공개매수신고서", "공개매수 신고"),
        (r"공개매수설명서", "공개매수 설명서"),
        (r"최대주주변경을수반하는주식양수도계약체결", "최대주주 변경 계약"),
        (r"회사합병결정", "합병 결정"),
        (r"주식교환[ㆍ·]?이전결정", "주식교환·이전"),
        (r"타법인주식및출자증권(?:양수|취득)결정", "타법인 주식 취득"),
        (r"타법인주식및출자증권(?:양도|처분)결정", "타법인 주식 처분"),
        (r"합병등종료보고서", "합병 종료보고"),
        (r"영업양도결정", "영업 양도"),
        (r"영업양수결정", "영업 양수"),
        (r"증권발행실적보고서", "증권발행 실적"),
    ]
    compact_source = re.sub(r"[\s()ㆍ·_-]+", "", title)
    title_facts = _telegram_title_facts(item, item.item.title)
    if "회사합병결정" in compact_source:
        for change in item.item.metadata.get("dart_correction_changes") or ():
            if not isinstance(change, dict):
                continue
            after = str(change.get("after") or "")
            if (re.search(r"합병\s*(?:결정|계약|진행)", str(change.get("item") or ""))
                    and re.search(r"(?:합병\s*계약|이사회\s*결의)(?:을|를)?\s*(?:해지|취소|철회)(?:하였|했|하고)", after)
                    and not re.search(r"하지\s*않|하지\s*아니|할\s*경우|예정|가능성", after)):
                return "합병 결정 취소"
    for pattern, label in compact_rules:
        if re.search(pattern, compact_source):
            # A correction can withdraw or complete the original decision.
            # Keep that fact in the actual link text; the filing family on
            # its own would hide the only material update in the document.
            if "status:failed" in title_facts and not re.search(r"철회|취소|무산", label):
                return label + " · 철회"
            if "status:completed" in title_facts and not re.search(r"완료|종료", label):
                return label + " · 완료"
            return label
    title = re.sub(r"^주요사항보고서\s*", "", title)
    title = re.sub(r"^[(（](.+)[)）]$", r"\1", title)
    if item.item.metadata.get("_publication_amount") == "omit" and (
        list(iter_korean_won_amounts(title))
        or re.search(r"\$\s*\d|\d[\d,.]*\s*(?:억|만)?\s*(?:달러|usd|eur|유로)", title, re.IGNORECASE)
    ):
        return "거래 관련 공시"
    return title


def _cluster_telegram_items(items: list[ClassifiedItem]) -> list[IssueCluster]:
    # Preflight's trusted history identity is the final same-delivery card
    # boundary.  Keep every supporting article/filing inside that one card.
    return coalesce_history_event_clusters(items)


def _briefing_delivery_clusters(briefing: Briefing) -> list[IssueCluster]:
    if briefing.delivery_clusters is not None:
        return briefing.delivery_clusters
    return _cluster_telegram_items(briefing.items)


def _visible_telegram_clusters(
    briefing: Briefing,
    clusters: list[IssueCluster],
    *,
    exclusions: list[dict[str, str]] | None = None,
) -> list[IssueCluster]:
    """Return only new/updated events and coalesce identical event IDs.

    The persisted history is deliberately a Telegram presentation filter.  The
    Markdown, HTML, and JSON artifacts continue to retain every collected item
    for audit and troubleshooting.
    """

    policy_reasons: dict[int, str] = {}
    eligible_clusters = filter_telegram_delivery_clusters(clusters, exclusion_reasons=policy_reasons)
    if briefing.display_event_ids is None:
        return eligible_clusters

    visible_ids = set(briefing.display_event_ids)
    if exclusions is not None:
        eligible_ids = {history_event_id(cluster) for cluster in eligible_clusters}
        exclusions.extend(
            {"event_id": history_event_id(cluster), "title": cluster.representative.item.title,
             "public_section": _telegram_public_section(cluster), "reason": "publication_eligibility",
             "policy_reason": policy_reasons[id(cluster)]}
            for cluster in clusters
            if history_event_id(cluster) in visible_ids - eligible_ids
        )
    grouped: dict[str, list[ClassifiedItem]] = {}
    order: list[str] = []
    for cluster in eligible_clusters:
        event_id = history_event_id(cluster)
        if event_id not in visible_ids:
            continue
        if event_id not in grouped:
            grouped[event_id] = []
            order.append(event_id)
        known = {_item_key(item) for item in grouped[event_id]}
        grouped[event_id].extend(item for item in cluster.items if _item_key(item) not in known)

    result: list[IssueCluster] = []
    for event_id in order:
        members = sort_event_items_for_representative(grouped[event_id])
        representative = members[0]
        cluster = IssueCluster(
            key=event_id,
            representative=representative,
            items=members,
        )
        exposes_delta = _updated_cluster_exposes_material_delta(briefing, cluster)
        if not exposes_delta:
            fallback = _owner_result_with_visible_stake_delta(briefing, cluster)
            if fallback is not cluster:
                cluster = fallback
                exposes_delta = _updated_cluster_exposes_material_delta(briefing, cluster)
        if not exposes_delta:
            if exclusions is not None:
                exclusions.append({
                    "event_id": event_id, "title": representative.item.title,
                    "public_section": _telegram_public_section(cluster),
                    "reason": "no_visible_material_delta",
                })
            continue
        result.append(cluster)
    return result


def _owner_result_with_visible_stake_delta(
    briefing: Briefing, cluster: IssueCluster,
) -> IssueCluster:
    """Choose an existing same-owner headline that actually shows the update.

    This is a presentation fallback, not permission to deliver invisible facts.
    Retain the ordinary representative whenever it already explains a delta;
    only a proved current ownership result's explicit changed stake qualifies.
    """
    event_id = history_event_id(cluster)
    if briefing.event_statuses.get(event_id) != "updated":
        return cluster
    ratios = {fact for fact in briefing.event_fact_deltas.get(event_id, []) if fact.startswith("stake-ratio:")}
    if not ratios:
        return cluster
    pairs = {
        (canonical_company_name(pair[0].removesuffix("그룹")), canonical_company_name(pair[1]))
        for item in cluster.items
        if (pair := largest_shareholder_change_parties(item.item.title, item.item.raw_snippet))
    }
    if len(pairs) != 1:
        return cluster
    pair = next(iter(pairs))
    if event_id != "event:deal:" + "|".join(sorted(pair)) + "|strategic-stake":
        return cluster
    for candidate in sort_event_items_for_representative(cluster.items):
        if (candidate.item.origin == "dart" or is_truncated_title(candidate.item.title)
                or effective_event_type(candidate) != EVENT_GOVERNANCE):
            continue
        candidate_pair = largest_shareholder_change_parties(candidate.item.title, candidate.item.raw_snippet)
        if not candidate_pair or (
            canonical_company_name(candidate_pair[0].removesuffix("그룹")),
            canonical_company_name(candidate_pair[1]),
        ) != pair:
            continue
        title_facts = _telegram_title_facts(candidate, _telegram_display_title(candidate.item.title, source_url=candidate.item.url))
        if not ratios.intersection(title_facts):
            continue
        proposed = IssueCluster(key=cluster.key, representative=candidate, items=cluster.items)
        # Existing source overrides and lifecycle selection remain authoritative.
        # A candidate helps only if the actual rendered card exposes the ratio.
        if ratios.intersection(_telegram_primary_card_facts(proposed, _cluster_primary_item(proposed))):
            return proposed
    return cluster


def _updated_cluster_exposes_material_delta(
    briefing: Briefing,
    cluster: IssueCluster,
) -> bool:
    """Suppress an update badge when none of its changed facts is visible."""

    event_id = history_event_id(cluster)
    if briefing.event_statuses.get(event_id) != "updated":
        return True
    material_delta = set(briefing.event_fact_deltas.get(event_id, []))
    if not material_delta:
        return False
    delivered = _telegram_delivered_facts(cluster, material_delta)
    return bool(material_delta.intersection(delivered))


def filter_telegram_delivery_clusters(
    clusters: list[IssueCluster],
    *,
    retain_unresolved_for_review: bool = False,
    exclusion_reasons: dict[int, str] | None = None,
) -> list[IssueCluster]:
    """Apply reader-facing eligibility before event-history evaluation.

    Korea-linked transactions retain the full briefing coverage. Purely
    foreign transactions require a material value in a current headline and
    either an official first-party source or coverage by multiple publishers.
    Unresolved geography is retained for the quality gate to validate the
    transaction itself; an uncertain country alone does not remove a card
    from the separately labelled unresolved section. The final pass also checks
    foreign-only evidence collected immediately before publication.
    """

    retained = []
    for cluster in clusters:
        reason = _telegram_exclusion_reason(cluster, retain_unresolved_for_review)
        if not reason:
            retained.append(cluster)
        elif exclusion_reasons is not None:
            exclusion_reasons[id(cluster)] = reason
    return retained


def _telegram_exclusion_reason(cluster: IssueCluster, retain_unresolved_for_review: bool) -> str:
    if reason := _dart_exclusion_reason(cluster):
        return reason
    if _is_non_mna_self_share_dart_cluster(cluster):
        return "dart_non_mna_self_share"
    if _is_property_asset_cluster(cluster):
        return "property_asset"
    primary = _cluster_editorial_item(cluster)
    if not _has_explicit_taxonomy(primary):
        return ""
    event_type = effective_event_type(primary)
    overseas = _telegram_best_fit_geography(cluster) == GEO_FOREIGN
    if overseas and any(is_self_tender_offer(item.item.title, item.item.raw_snippet) for item in cluster.items):
        return "foreign_self_tender"
    if event_type == EVENT_GOVERNANCE and not _is_public_governance_cluster(cluster):
        return "governance_publication_criteria"
    if (
        event_type == EVENT_STARTUP_FUNDING and overseas
        and all(effective_geography(item) == GEO_FOREIGN for item in cluster.items)
        and not _structured_korean_transaction_party_present(cluster)
    ):
        return "foreign_startup_funding"
    if event_type not in {EVENT_MNA, EVENT_MINORITY_EQUITY}:
        return ""
    market = cluster.representative.item.metadata.get("_publication_target_market") or {}
    if market.get("korea_link") or market.get("market") == "domestic":
        return ""
    if overseas and retain_unresolved_for_review and needs_participant_review(cluster):
        return ""
    if event_type == EVENT_MNA and not retain_unresolved_for_review:
        overseas = _overseas_selection_scope(cluster)
    if not overseas:
        return ""
    if event_type == EVENT_MINORITY_EQUITY:
        return "foreign_minority_equity"
    if credited_followup(cluster):
        return ""
    # A national subsidiary locates the asset. Check the seller before
    # applying the final materiality threshold for overseas-only deals.
    if retain_unresolved_for_review and any(subsidiary_sale(row.item.title) for row in cluster.items):
        return ""
    if retain_unresolved_for_review and (agreement_for_items(cluster.items) or direct_contract_url(cluster.items)):
        return ""
    if _overseas_major_deal_materiality(cluster) is None:
        return "foreign_deal_materiality_unmet"
    termination = termination_evidence(cluster)
    if (not _has_official_transaction_source(cluster) and _independent_publisher_count(cluster) < 2
            and not (termination and termination["issuer_notice"])):
        return "foreign_deal_insufficient_sources"
    return ""


def _is_public_governance_cluster(cluster: IssueCluster) -> bool:
    """Require a current named action or a concrete legal milestone."""

    engagements = [
        evidence for item in cluster.items
        if (evidence := shareholder_engagement_evidence(item.item.title, item.item.raw_snippet))
    ]
    if engagements:
        # Independently authored letters summarized together must not become
        # an inferred single sender's action. The public identity must retain
        # the same proved addressee and sender throughout this event.
        identities = {
            (canonical_company_name(evidence["company"]), canonical_company_name(evidence.get("actor", "")))
            for evidence in engagements
            if not evidence.get("ambiguous") and evidence.get("actor")
            and evidence.get("company") and evidence.get("action") == "shareholder-demand"
        }
        return len(identities) == 1 and len(engagements) == len(cluster.items) and all(
            not evidence.get("ambiguous") and evidence.get("actor") for evidence in engagements
        )
    if any(is_owner_stake_tender_offer(item.item.title, item.item.raw_snippet) for item in cluster.items):
        return True
    issuer_tenders = [
        (item, self_tender_issuer(item.item.title, item.item.raw_snippet))
        for item in cluster.items
        if effective_event_type(item) == EVENT_GOVERNANCE
        and not is_transaction_education_event(item.item.title)
    ]
    issuer_tenders = [(item, issuer) for item, issuer in issuer_tenders if issuer]
    if issuer_tenders:
        # Issuer buybacks belong in the Korean governance brief only when the
        # transaction's Korean connection is proved. A ticker, Hangul headline,
        # or an unrelated company's filing cannot supply that connection.
        for item, issuer in issuer_tenders:
            if verified_transaction_geography(item.item) in {
                GEO_DOMESTIC, GEO_INBOUND, GEO_OUTBOUND, GEO_CROSS_BORDER,
                GEO_KOREA_RELATED,
            }:
                return True
            issuer_key = canonical_company_name(issuer).casefold()
            for filing in cluster.items:
                metadata = filing.item.metadata
                corp_code = str(metadata.get("corp_code") or "").strip()
                if filing.item.origin != "dart" or not corp_code:
                    continue
                refs = metadata.get("entity_refs")
                if not isinstance(refs, list):
                    continue
                if any(
                    isinstance(ref, dict)
                    and ref.get("role") == "issuer"
                    and ref.get("entity_id") == f"dart:{corp_code}"
                    and canonical_company_name(str(ref.get("name") or "")).casefold() == issuer_key
                    for ref in refs
                ):
                    return True
        return False
    if any(is_transaction_enforcement_event(item.item.title, item.item.raw_snippet) for item in cluster.items):
        return True
    if any(
        is_material_legal_reform_event(
            item.item.title,
            item.item.raw_snippet,
        )
        for item in cluster.items
    ):
        return True
    if corroborated_holder_result(cluster.items):
        return True
    if any(_has_named_current_governance_action(item) for item in cluster.items):
        return True
    if any(
        is_material_governance_analysis(
            item.item.title,
            item.item.raw_snippet,
            source=item.item.source,
            url=item.item.url,
        )
        for item in cluster.items
    ):
        return True

    event_id = history_event_id(cluster)
    facts = _cluster_facts(cluster)
    if event_id.startswith("event:article:") and facts.issubset(
        {"status:observed"}
    ):
        return False
    # A thematic succession/governance label is not, by itself, a reader-
    # facing event.  Fail closed even when an extractor happened to form a
    # non-article ID from a prose fragment.
    return False


def _has_named_current_governance_action(item: ClassifiedItem) -> bool:
    if paid_new_share_owner_evidence(item.item.title, item.item.raw_snippet) or disclosed_family_gift(item.item.title, item.item.raw_snippet):
        return True
    title = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", item.item.title).strip()
    if not named_governance_subject(item.item.title):
        return False
    if is_general_succession_guidance(item.item.title, item.item.raw_snippet):
        return False
    if re.search(r"회동|간담회|세미나|포럼|토론회|상담|교육", title):
        return False
    action_patterns = (
        r"(?:지분|주식).{0,24}(?:증여|상속|매각|처분|취득|소각)",
        r"(?:증여|상속).{0,24}(?:지분|주식)",
        r"최대주주.{0,16}(?:변경|교체)",
        r"(?:지주사|지주회사).{0,20}(?:전환|설립|출범)",
        r"지배구조.{0,20}(?:개편|재편).{0,12}(?:속도|추진|착수|결정)",
        r"계열\s*분리.{0,16}(?:결정|완료|승인)",
        r"주주제안.{0,16}(?:제출|가결|통과|철회)",
        r"(?:행동주의|주주행동|주주가치).{0,30}"
        r"(?:요구|캠페인\s*개시|서한|제안|착수)",
        r"(?:대표이사|회장|이사회\s*의장).{0,16}(?:선임|해임|교체)",
    )
    return any(
        re.search(pattern, title, flags=re.IGNORECASE)
        for pattern in action_patterns
    )


def _is_counterpartyless_completion_report(item: ClassifiedItem) -> bool:
    title = re.sub(r"\s+", "", item.item.title)
    if "증권발행실적보고서" in title:
        return True
    if "합병등종료보고서" not in title:
        return False
    issuer = canonical_company_name(re.split(r"\s+[-–—]\s+", item.item.title, maxsplit=1)[0])
    raw = item.item.metadata.get("transaction_parties") or item.item.metadata.get("companies")
    parties = raw if isinstance(raw, list) else []
    return not any(canonical_company_name(str(name)) not in {"", issuer} for name in parties)


def _is_non_mna_self_share_dart_cluster(cluster: IssueCluster) -> bool:
    dart_items = [item for item in cluster.items if item.item.origin == "dart"]
    if not dart_items or len(dart_items) != len(cluster.items) or renewed_tender(dart_items):
        return False
    return all(
        item.item.metadata.get("non_mna_corporate_action") is True
        for item in dart_items
    )


def _top_issue_clusters(top_items: list[ClassifiedItem], all_clusters: list[IssueCluster]) -> list[IssueCluster]:
    result: list[IssueCluster] = []
    seen: set[int] = set()
    for item in top_items:
        cluster = _find_cluster_for_item(item, all_clusters)
        if not cluster:
            continue
        if _is_telegram_roundup_cluster(cluster):
            continue
        cluster_id = id(cluster)
        if cluster_id in seen:
            continue
        result.append(cluster)
        seen.add(cluster_id)
    return result[:5]


def _is_own_subsidiary_injection(item: ClassifiedItem) -> bool:
    if item.item.origin != "dart" or not re.search(r"취득결정|양수결정", item.item.title):
        return False
    fields = item.item.metadata.get("transaction_material_fields") or {}
    target = str(fields.get("target") or "")
    if str(fields.get("holding_ratio") or "").rstrip("%") not in {"100", "100.0", "100.00"} or not target:
        return False
    issuer = re.sub(r"\s+", "", item.item.title.partition(" - ")[0])
    lead = re.match(r"[A-Za-z]{2,6}", target)
    korean = re.sub(r"\s+", "", target)
    return bool((lead and issuer.startswith(acronym_to_hangul(lead.group(0))))
                or (len(issuer) >= 3 and korean.startswith(issuer[:3])))


def _is_low_value_dart_cluster(cluster: IssueCluster) -> bool:
    return bool(_dart_exclusion_reason(cluster))


def _dart_exclusion_reason(cluster: IssueCluster) -> str:
    if not cluster.items or not all(item.item.origin == "dart" for item in cluster.items):
        return ""
    titles = " ".join(item.item.title for item in cluster.items)
    procedural_terms = (
        "효력발생안내",
        "증권신고서효력발생",
    )
    if all(
        any(term in re.sub(r"\s+", "", item.item.title) for term in procedural_terms)
        for item in cluster.items
    ):
        return "dart_procedural_notice"
    # 11/26: "아이윈/에이루트 - 기타경영사항(자율공시) (소규모합병 승인 이사회
    # 결의(주주총회 갈음) 결과보고)" report a procedural step of a merger
    # already decided and disclosed; they took half of the 주요 공시 slots.
    if all(
        re.search(r"(?:소규모|간이)\s*합병.{0,30}결과\s*보고", item.item.title)
        and "기타경영사항" in item.item.title
        for item in cluster.items
    ):
        return "dart_merger_board_procedure"
    # 12/01 "아이티엠반도체 - 타법인주식및출자증권취득결정" bought 100% of ITM
    # SEMICONDUCTOR VIETNAM: capital put into the issuer's own subsidiary,
    # named after the issuer, is not a transaction with another company.
    if all(_is_own_subsidiary_injection(item) for item in cluster.items):
        return "dart_own_subsidiary_injection"
    # 12/02 "우성/유진기업 - 합병등종료보고서(합병)", "로젠 - 증권발행실적보고서
    # (합병등)": procedural reports that name no counterparty. A completion
    # report naming the other company (NH농우바이오–농협경제지주) stays.
    if all(_is_counterpartyless_completion_report(item) for item in cluster.items):
        if all("증권발행실적보고서" in re.sub(r"\s+", "", item.item.title) for item in cluster.items):
            return "dart_issuance_report"
        return "dart_completion_missing_counterparty"
    is_live_dart = any(
        any(
            item.item.metadata.get(key) not in (None, "", [], {})
            for key in ("corp_code", "receipt_no", "rcp_no", "official_entity_ids")
        )
        for item in cluster.items
    )
    if "공개매수결과보고서" in re.sub(r"\s+", "", titles) and is_live_dart:
        evidence = " ".join(
            f"{item.item.title} {item.item.raw_snippet}" for item in cluster.items
        )
        has_control_purpose = any(
            term in re.sub(r"\s+", "", evidence)
            for term in (
                "경영권확보",
                "경영권인수",
                "최대주주변경",
                "지배권확보",
                "자진상장폐지",
                "상장폐지목적",
            )
        )
        if not has_control_purpose and not _dart_cluster_has_distinct_counterparty(
            cluster
        ):
            return "dart_tender_without_control_or_counterparty"
    if "회사합병결정" not in re.sub(r"\s+", "", titles):
        return ""

    # Live OpenDART rows carry an issuer identifier.  When detail enrichment
    # yields no distinct counterparty, hold the issuer-only filing for review
    # instead of presenting a context-free merger as a complete transaction.
    if is_live_dart and not _dart_cluster_has_distinct_counterparty(cluster):
        return "dart_merger_missing_counterparty"
    return ""


def _is_property_asset_cluster(cluster: IssueCluster) -> bool:
    """12/02: a building, site or store changing hands is not company M&A.

    A card stays when any headline in it transfers a company, stake or
    business, or when it carries a DART filing with a non-property
    counterparty.
    """
    if not cluster.items:
        return False
    primary = _cluster_editorial_item(cluster)
    if _has_explicit_taxonomy(primary) and effective_event_type(primary) not in {
        EVENT_MNA, EVENT_MINORITY_EQUITY, EVENT_REVIEW,
    }:
        return False
    news = [row for row in cluster.items if row.item.origin != "dart"]
    filings = [row for row in cluster.items if row.item.origin == "dart"]
    for row in filings:
        raw = row.item.metadata.get("transaction_parties")
        parties = raw if isinstance(raw, list) else [raw] if isinstance(raw, str) and raw else []
        if not dart_property_vehicle_filing(row.item.title, [str(name) for name in parties]):
            return False
    if any(has_corporate_transaction_headline(row.item.title) for row in news):
        return False
    return bool(filings) or any(is_property_asset_headline(row.item.title) for row in news)


def _dart_cluster_has_distinct_counterparty(cluster: IssueCluster) -> bool:
    for classified in cluster.items:
        metadata = classified.item.metadata
        issuer = canonical_company_name(
            re.split(r"\s+[-–—]\s+", classified.item.title, maxsplit=1)[0]
        )
        parties: list[object] = []
        raw_parties = metadata.get("transaction_parties")
        if isinstance(raw_parties, list):
            parties.extend(raw_parties)
        elif raw_parties not in (None, ""):
            parties.append(raw_parties)
        roles = metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            for role in ("buyer", "seller", "target", "surviving_company", "dissolving_company"):
                values = roles.get(role)
                if isinstance(values, list):
                    parties.extend(values)
                elif values not in (None, ""):
                    parties.append(values)
        if any(
            (party := _valid_dart_party_name(value))
            and (not issuer or party != issuer)
            for value in parties
        ):
            return True
    return False


def _valid_dart_party_name(value: object) -> str:
    if is_dart_schema_label_value(value):
        return ""
    party = canonical_company_name(str(value))
    if party in {
        "공개매수",
        "공개매수신고서",
        "공개매수설명서",
        "거래상대방",
        "대상회사",
        "발행회사",
    }:
        return ""
    return party


def _unique_deal_headlines(clusters, exclusions):
    """Last check on the published text, across sections and split history IDs.

    Keep source records separate. Filing templates and truncated headlines
    can describe unrelated instruments and are never keys for suppression.
    """
    winners = {}
    hidden = set()
    for cluster in clusters:
        if cluster.representative.item.origin == "dart" or effective_event_type(cluster.representative) != EVENT_MNA:
            continue
        title = delivery_cluster_title(cluster)
        key = re.sub(r"\s+", " ", html.unescape(title)).strip()
        if (len(key) < 12 or key.endswith(("…", "...", "⋯")) or not re.search(r"인수|매각|합병|공개매수|영업양[수도]", key)
                or any(row.item.origin == "dart" for row in cluster.items)):
            continue
        winner = winners.get(key)
        if winner is None:
            winners[key] = cluster
            continue
        # The main grouping pass retains supporting sources. If an alternate
        # event ID still escapes, never mark that unseen ID as delivered.
        winner, duplicate = sorted(
            (winner, cluster), key=lambda c: (len(c.items), _telegram_editorial_sort_key(c)), reverse=True)
        winners[key] = winner
        hidden.add(id(duplicate))
        if exclusions is not None:
            exclusions.append({"event_id": history_event_id(duplicate), "title": title,
                               "public_section": _telegram_public_section(duplicate),
                               "reason": "duplicate_display_headline"})
    return [cluster for cluster in clusters if id(cluster) not in hidden]


def _select_telegram_clusters(
    briefing: Briefing,
    all_clusters: list[IssueCluster],
    *,
    exclusions: list[dict[str, str]] | None = None,
) -> tuple[list[IssueCluster], list[IssueCluster], dict[str, int]]:
    """Return exactly the clusters that the Telegram renderer will display."""

    selectable_clusters = [
        cluster
        for cluster in all_clusters
        if not _is_low_value_dart_correction(briefing, cluster)
    ]
    if exclusions is not None:
        selectable_ids = {id(cluster) for cluster in selectable_clusters}
        exclusions.extend(
            {"event_id": history_event_id(cluster), "title": cluster.representative.item.title,
             "public_section": _telegram_public_section(cluster), "reason": "low_value_dart_correction"}
            for cluster in all_clusters if id(cluster) not in selectable_ids
        )
    selectable_clusters = _unique_deal_headlines(selectable_clusters, exclusions)
    # Highlights no longer reserve slots or repeat titles above the body.
    # Keep the return shape for old callers while selecting every card once.
    top_clusters: list[IssueCluster] = []
    selected: list[IssueCluster] = []
    grouped: dict[str, list[IssueCluster]] = defaultdict(list)
    for cluster in selectable_clusters:
        grouped[_telegram_policy_section(cluster)].append(cluster)
    for clusters in grouped.values():
        clusters.sort(key=_telegram_editorial_sort_key, reverse=True)

    omitted: dict[str, int] = {}
    omitted_by_foreign_cap: set[int] = set()
    overseas_candidates = sorted(
        (cluster for cluster in selectable_clusters if _overseas_selection_scope(cluster)),
        key=_telegram_editorial_sort_key, reverse=True,
    )
    allowed_overseas = {id(cluster) for cluster in overseas_candidates[:TELEGRAM_OVERSEAS_CARD_LIMIT]}
    remaining = TELEGRAM_TOTAL_CARD_LIMIT
    for section in TELEGRAM_SELECTION_PRIORITY:
        section_clusters = grouped.get(section, [])
        in_scope = []
        for cluster in section_clusters:
            if _overseas_selection_scope(cluster) and id(cluster) not in allowed_overseas:
                omitted_by_foreign_cap.add(id(cluster))
            else:
                in_scope.append(cluster)
        visible = in_scope[:remaining]
        overflow = in_scope[remaining:]
        if section in {MINORITY_EQUITY_SECTION, TELEGRAM_MA_GLOBAL_SECTION, TELEGRAM_MA_SECTION}:
            # A Korean firm's purchase/sale of an overseas stake remains
            # eligible even after the general news budget has been exhausted.
            visible.extend(c for c in overflow if _korean_overseas_stake(c))
        elif section == DART_SECTION:
            visible.extend(c for c in overflow if _dart_cluster_materiality_priority(c) > 0)
        elif section in TELEGRAM_CONTINUATION_SECTIONS:
            visible.extend(c for c in overflow if section not in TELEGRAM_MA_SECTIONS or not _is_telegram_roundup_cluster(c))
        selected.extend(visible)
        visible_ids = {id(c) for c in visible}
        for hidden in section_clusters:
            if id(hidden) not in visible_ids:
                public = _telegram_public_section(hidden)
                omitted[public] = omitted.get(public, 0) + 1
        remaining -= len(visible)
        if remaining <= 0:
            remaining = 0
    if exclusions is not None:
        selected_ids = {id(cluster) for cluster in selected}
        exclusions.extend(
            {"event_id": history_event_id(cluster), "title": cluster.representative.item.title,
             "public_section": _telegram_public_section(cluster),
             "reason": "overseas_cap" if id(cluster) in omitted_by_foreign_cap else "total_cap"}
            for cluster in selectable_clusters if id(cluster) not in selected_ids
        )
    return selected, top_clusters, omitted


def _is_low_value_dart_correction(
    briefing: Briefing,
    cluster: IssueCluster,
) -> bool:
    """Keep correction filings only when the current run found a material delta."""

    if briefing.display_event_ids is None:
        return False
    if not any(
        item.item.origin == "dart"
        and any(term in item.item.title for term in ("기재정정", "첨부정정", "정정공시"))
        for item in cluster.items
    ):
        return False

    material_statuses = {
        "status:completed",
        "status:contract",
        "status:exchange-signed",
        "status:failed",
        "status:regulatory-approved",
    }
    deltas = set(briefing.event_fact_deltas.get(history_event_id(cluster), []))
    visible_deltas = {
        value
        for value in deltas
        if not value.startswith("party:")
        or bool(_valid_dart_party_name(value.removeprefix("party:")))
    }
    non_party_deltas = {
        value for value in visible_deltas if not value.startswith("party:")
    }
    schedule_deltas = {fact for fact in non_party_deltas
                       if fact.startswith(("condition:payment-schedule:", "condition:exchange-date:"))}
    if schedule_deltas:
        primary = _cluster_primary_item(cluster)
        if schedule_deltas.intersection(_telegram_title_facts(primary, delivery_cluster_title(cluster))):
            # Filing and news agree on the revised installments and the card
            # states them. The original contract is not today's milestone.
            return False
    corrected_terms = {value for value in non_party_deltas if value.startswith(
        ("condition:owner-change-date:", "condition:put-option-period:", "condition:joint-venture-end:"))}
    if corrected_terms and corrected_terms.intersection(_telegram_primary_card_facts(cluster, _cluster_primary_item(cluster))):
        return False
    displayable_delta = bool(
        non_party_deltas.intersection(material_statuses)
        or any(
            value.startswith(("price:", "stake-ratio:"))
            for value in non_party_deltas
        )
        # Party facts are validated separately below.  Passing an issuer-only
        # party fact through the generic labeler incorrectly renders
        # ``거래상대방 변경`` for schema-only new corrections.
        or _telegram_dart_change_labels(non_party_deltas)
        or _dart_correction_has_counterparty_delta(cluster, deltas)
    )
    return not (
        _dart_cluster_has_distinct_counterparty(cluster)
        or displayable_delta
    )


def _dart_correction_has_counterparty_delta(
    cluster: IssueCluster,
    deltas: set[str],
) -> bool:
    changed_parties = {
        _valid_dart_party_name(value.removeprefix("party:"))
        for value in deltas
        if value.startswith("party:")
    } - {""}
    if not changed_parties:
        return False

    issuers: set[str] = set()
    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        title_prefix = re.split(
            r"\s+[-–—]\s+",
            item.item.title,
            maxsplit=1,
        )[0]
        if issuer := canonical_company_name(title_prefix):
            issuers.add(issuer)
    # If an unusual filing title does not expose its issuer, preserve the
    # delta rather than risk hiding a genuine counterparty change.
    return not issuers or bool(changed_parties.difference(issuers))


@_reuse_cluster_facts
def select_telegram_delivery_event_ids(
    clusters: list[IssueCluster],
    *,
    top_items: list[ClassifiedItem] | None = None,
    display_event_ids: list[str] | None = None,
    event_statuses: dict[str, str] | None = None,
    event_fact_deltas: dict[str, list[str]] | None = None,
    selection_diagnostics: dict | None = None,
) -> list[str]:
    """Apply the reader-facing section policy before anything is marked sent.

    Event history can identify more new or updated events than a concise daily
    message should carry.  This helper deliberately reuses the renderer's
    eligibility, M&A-first ranking, and shared total budget so the pipeline can
    persist only the exact event IDs that Telegram will render.
    """

    items = [
        item
        for cluster in clusters
        for item in cluster.items
    ]
    briefing = Briefing(
        generated_at=datetime.now(timezone.utc),
        items=items,
        top_items=list(top_items or []),
        delivery_clusters=clusters,
        display_event_ids=(
            None
            if display_event_ids is None
            else list(dict.fromkeys(display_event_ids))
        ),
        event_statuses=dict(event_statuses or {}),
        event_fact_deltas=dict(event_fact_deltas or {}),
    )
    exclusions: list[dict[str, str]] = []
    visible = _visible_telegram_clusters(briefing, clusters, exclusions=exclusions)
    selected, top, omitted = _select_telegram_clusters(briefing, visible, exclusions=exclusions)
    if selection_diagnostics is not None:
        selected_ids = {history_event_id(cluster) for cluster in selected}
        selection_diagnostics.update({
            "total_limit": TELEGRAM_TOTAL_CARD_LIMIT,
            "continuation_sections": sorted(TELEGRAM_CONTINUATION_SECTIONS | {DART_SECTION}),
            "overseas_limit": TELEGRAM_OVERSEAS_CARD_LIMIT,
            "eligible_by_section": dict(Counter(_telegram_public_section(cluster) for cluster in visible)),
            "selected_by_section": dict(Counter(_telegram_public_section(cluster) for cluster in selected)),
            "omitted_by_section": omitted,
            "highlight_event_ids": [history_event_id(cluster) for cluster in top],
            "excluded_events": exclusions,
            "exclusion_reason_counts": dict(Counter(row["reason"] for row in exclusions)),
        })
    return list(
        dict.fromkeys(history_event_id(cluster) for cluster in selected)
    )


def _assert_display_event_ids_rendered(
    briefing: Briefing,
    rendered_clusters: list[IssueCluster],
) -> None:
    """Fail closed if live history would mark a non-rendered event as sent."""

    if briefing.display_event_ids is None:
        return
    expected = list(dict.fromkeys(briefing.display_event_ids))
    suppressed_updates: set[str] = set()
    for event_id in expected:
        if briefing.event_statuses.get(event_id) != "updated":
            continue
        members = [
            item
            for cluster in _briefing_delivery_clusters(briefing)
            if history_event_id(cluster) == event_id
            for item in cluster.items
        ]
        if not members:
            continue
        members = sort_event_items_for_representative(members)
        candidate = IssueCluster(
            key=event_id,
            representative=members[0],
            items=members,
        )
        if not _updated_cluster_exposes_material_delta(briefing, candidate):
            candidate = _owner_result_with_visible_stake_delta(briefing, candidate)
        if not _updated_cluster_exposes_material_delta(briefing, candidate):
            suppressed_updates.add(event_id)
    expected = [event_id for event_id in expected if event_id not in suppressed_updates]
    rendered = list(
        dict.fromkeys(history_event_id(cluster) for cluster in rendered_clusters)
    )
    if set(expected) != set(rendered):
        missing = sorted(set(expected).difference(rendered))
        unexpected = sorted(set(rendered).difference(expected))
        raise RuntimeError(
            "Telegram delivery event mismatch: "
            f"missing={missing[:5]}, unexpected={unexpected[:5]}"
        )


def _body_clusters(briefing: Briefing) -> list[IssueCluster]:
    return _briefing_delivery_clusters(briefing)


def _body_representatives(briefing: Briefing) -> list[ClassifiedItem]:
    return [_cluster_primary_item(cluster) for cluster in _body_clusters(briefing)]


def _find_cluster_for_item(item: ClassifiedItem, clusters: list[IssueCluster]) -> IssueCluster | None:
    for cluster in clusters:
        if any(_same_cluster_item(member, item) for member in cluster.items):
            return cluster
    return None


def _same_cluster_item(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    return left is right or _item_key(left) == _item_key(right)


def _cluster_primary_item(cluster: IssueCluster) -> ClassifiedItem:
    # Prefer the explicit buyer and target. The other headline may count
    # earlier investments toward the scale of the bank acquisition plan.
    for row in cluster.items:
        if "과반" in row.item.title and bank_control_plan(row.item.title, row.item.raw_snippet).get("scope") == "majority":
            return row
    if closing := subsidiary_closing(cluster.items):
        return closing.primary
    if review := proposal(cluster):
        return next((row for row in cluster.items if row.item.url == review["primary"]), cluster.representative)
    if package := sale_package(cluster.items):
        return next(row for row in cluster.items if row.item.url == package["primary_url"])
    response = cluster.representative.item.metadata.get("_tender_response")
    if response and all(row.item.metadata.get("_tender_response") == response for row in cluster.items):
        primary = next((row for row in cluster.items if row.item.url == response["primary"]), None)
        if primary:
            return primary
    reviewed_urls = {
        str(item.item.metadata["_publication_primary_url"])
        for item in cluster.items if item.item.metadata.get("_publication_primary_url")
    }
    if len(reviewed_urls) == 1:
        # The quality gate may select an existing amount-free headline when
        # a proved composite transaction has differently scoped prices. Keep
        # its own source link, rather than rewriting another outlet's title.
        reviewed = [item for item in cluster.items if item.item.url in reviewed_urls]
        if reviewed:
            return max(reviewed, key=_cluster_item_sort_key)
    entries = [(row, match) for row in cluster.items if (match := bidder_entry(row.item.title))]
    if entries and any(match["old"] for _, match in entries) and len({match["target"] for _, match in entries}) == 1:
        direct = [row for row, match in entries if not match["old"]]
        if direct and all(
                entries[0][1]["target"] in row.item.title and "인수전" in row.item.title
                and not re.search(r"우선협상대상자|우협|낙찰|철회|포기|본계약|본입찰.{0,6}(?:참여|제출)", row.item.title)
                for row in cluster.items):
            return max(direct, key=_cluster_item_sort_key)
    sale = cluster.representative.item.metadata.get("_corroborated_sale_target") or {}
    if sale.get("primary_url") == cluster.representative.item.url:
        return cluster.representative
    if plan := diligence_schedule(cluster.items):
        return max((row for row in cluster.items if row.item.url in plan["urls"]),
                   key=lambda row: ("실사" in row.item.title, _cluster_item_sort_key(row)))
    primary = _cluster_editorial_item(cluster)
    if primary.deal_status == STATUS_REGULATORY_APPROVED and primary.item.origin != "dart":
        filings = [r for r in cluster.items if r.item.origin == "dart"]
        if len(filings) == 1:
            _, terms = corrected_share_schedule(filings[0].item)
            if terms and all(r is filings[0] or (
                    r.deal_status == STATUS_REGULATORY_APPROVED and terms["target"] in r.item.title
            ) for r in cluster.items):
                return filings[0]
    if primary.item.origin != "dart" and primary.deal_status == "process":
        filings = [r for r in cluster.items if r.item.origin == "dart"]
        if (len(filings) == 1 and corrected_share_schedule(filings[0].item)[0]
                and all(r.item.origin == "dart" or r.deal_status == "process" for r in cluster.items)):
            return filings[0]
    if withdrawal := bidder_withdrawal_event_key(primary):
        # An explicit waiver distinguishes one bidder's decision from a
        # failed sale. Prefer that report to speculative investment proceeds.
        waivers = [row for row in cluster.items if re.search(
            r"우선매수권\s*(?:미행사|불행사|행사\s*(?:포기|안\s*한다|않기로))", row.item.title)
            and bidder_withdrawal_event_key(row) == withdrawal]
        if waivers:
            primary = max(waivers, key=_cluster_item_sort_key)
    confirmed = [row for row in cluster.items if loi_receipt(row.item.title)[1] == "confirmed" and not is_truncated_title(row.item.title)]
    if confirmed:
        latest = max(confirmed, key=_cluster_item_sort_key)
        newer_outcome = any(
            row.item.published_at and latest.item.published_at and row.item.published_at > latest.item.published_at
            and re.search(r"(?:본계약|인수\s*계약)\s*체결|거래\s*종결|매각\s*철회|인수의향서\s*철회", row.item.title)
            for row in cluster.items
        )
        # A headline of the same coverage that reports the submission itself
        # leads; a reader who never got the first report should not read
        # "재확인" first (11/27 홈플러스). The confirmation is then shown as a
        # supplement line.
        submissions = [row for row in cluster.items if loi_submission_headline(row.item.title)
                       and not is_truncated_title(row.item.title)]
        if submissions and not newer_outcome:
            primary = max(submissions, key=_cluster_item_sort_key)
        elif not newer_outcome:
            primary = latest
    if is_photo_caption(primary):
        body_articles = [item for item in cluster.items
            if item.item.origin != "dart" and not is_photo_caption(item)
            and not is_truncated_title(item.item.title)]
        if body_articles:
            primary = sort_event_items_for_representative(body_articles)[0]
    if tender_offer_claim_context(primary.item.title, primary.item.raw_snippet) and not tender_offer_claim_context(primary.item.title):
        # A neutral headline qualified only by its body would otherwise appear
        # as an established tender. Show an existing same-target headline that
        # states the claim/warning, so delivery facts stay visible and auditable.
        target = canonical_company_name(headline_primary_transaction_target(primary.item.title))
        explicit = [item for item in cluster.items
            if item.item.origin != "dart" and not is_truncated_title(item.item.title)
            and tender_offer_claim_context(item.item.title) in {"claim", "warning"}
            and target and canonical_company_name(headline_primary_transaction_target(item.item.title)) == target]
        if explicit:
            primary = max(explicit, key=lambda item: (
                tender_offer_claim_context(item.item.title) == "warning", _cluster_item_sort_key(item)))
    if effective_event_type(primary) == EVENT_GOVERNANCE:
        departures = [(item, _current_named_executive_departure(item)) for item in cluster.items]
        if all(evidence for _, evidence in departures) and len({evidence[0] for _, evidence in departures}) == 1:
            terminal_items = [item for item, evidence in departures if evidence[1]]
            if terminal_items:
                # Publish the latest explicit personnel outcome itself. An
                # older withdrawal headline must not hide a later completed
                # departure, or silently record that unseen completion.
                primary = max(terminal_items, key=event_item_chronology_key)
    if not is_truncated_title(primary.item.title):
        return primary
    if complete_headline_prefix(primary.item.title, source_url=primary.item.url):
        return primary
    # A same-day complete source headline can supply the link only when its
    # milestone and amount facts agree. The broad "process" status alone
    # cannot distinguish preliminary bidding from preferred-bidder selection.
    milestone_prefixes = ("status:", "stage:", "round:", "price:", "amount:", "stake:")
    current_milestones = {
        fact for fact in material_event_facts([primary])
        if fact.startswith(milestone_prefixes)
    }
    alternatives = [
        item for item in cluster.items
        if item.item.origin != "dart"
        and not is_truncated_title(item.item.title)
        and effective_event_type(item) == effective_event_type(primary)
        and effective_story_role(item) == effective_story_role(primary)
        and item.deal_status == primary.deal_status
        and (
            primary.item.published_at is None
            or (
                item.item.published_at is not None
                and item.item.published_at.date() >= primary.item.published_at.date()
            )
        )
        and {
            fact for fact in material_event_facts([item])
            if fact.startswith(milestone_prefixes)
        } == current_milestones
    ]
    return max(alternatives, key=_cluster_item_sort_key) if alternatives else primary


def _short_won(raw: str) -> str:
    digits = re.sub(r"[^\d]", "", str(raw or ""))
    if not digits:
        return ""
    return format_korean_won_amount(Decimal(digits).scaleb(-8).quantize(Decimal("0.1")))


def _correction_value(value: str) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    if value in {"-", "", "미정"}:
        return "미정"
    date = re.fullmatch(r"(\d{4})\s*[-.년]\s*(\d{1,2})\s*[-.월]\s*(\d{1,2})\s*일?", value)
    if date:
        return "{}.{:02d}.{:02d}".format(*map(int, date.groups()))
    return value


def dart_correction_line(metadata: dict) -> str:
    """Up to two short before→after changes from a DART correction table."""
    return _dart_correction_summary(metadata)[0]


def _dart_correction_summary(metadata: dict) -> tuple[str, set[str]]:
    changes = metadata.get("dart_correction_changes") or []
    schedule = corrected_owner_date(metadata)
    corrections = (([schedule] if schedule else []) + option_correction_terms(metadata))[:2]
    shown = [label for label, _fact in corrections]
    shown_facts = {fact for _label, fact in corrections}
    if len(shown) == 2:
        return "정정: " + " · ".join(shown), shown_facts
    for change in changes:
        if not isinstance(change, dict):
            continue
        before, after = _correction_value(str(change.get("before", ""))), _correction_value(str(change.get("after", "")))
        label = re.sub(r"\((?:주|원)\)$", "", str(change.get("item", ""))).strip()
        if is_owner_date_field(label):
            continue
        if any(re.fullmatch(r"\(?주\s*\d+\)?\s*정정\s*[전후]", v) for v in (before, after)):
            continue
        if re.search(r"대금|금액|가액", label) and all(re.fullmatch(r"[\d,]{11,}원?", value) for value in (before, after)):
            before, after = _short_won(before), _short_won(after)
        if (not label or label.startswith("[") or len(before) > 24 or len(after) > 24 or before == after
                or re.search(r"기타|참고|요약|재무", label)):
            continue
        shown.append(f"{label} {before}→{after}")
        if len(shown) == 2:
            break
    if not shown:
        reason = str(metadata.get("dart_correction_reason") or "").strip()
        return (("정정 사유: " + reason[:40]) if reason else ""), set()
    return "정정: " + " · ".join(shown), shown_facts


def _withdrawal_title(primary: ClassifiedItem) -> str:
    withdrawal = primary.item.metadata.get("dart_withdrawal") or {}
    target = str(withdrawal.get("target") or "")
    if primary.item.origin != "dart" or not target:
        return ""
    issuer = primary.item.title.partition(" - ")[0].strip()
    kind = "양도" if re.search(r"양도|처분", primary.item.title) else "양수" if re.search(r"양수|취득", primary.item.title) else ""
    reason = str(withdrawal.get("reason") or "")
    cause = ("매수인 잔금 미지급" if re.search(r"잔금.{0,20}(?:지급하지|미지급|미납)", reason)
             else "당사자 합의 해제" if "합의" in reason else "")
    amount = _short_won(withdrawal.get("amount", ""))
    head = f"{issuer}, {target} 지분 {kind}결정 철회".replace("  ", " ")
    tail = " · ".join(value for value in (cause, f"{amount} 규모" if amount else "") if value)
    return head + ("…" + tail if tail else "")


def _cluster_title_override(cluster: IssueCluster, primary: ClassifiedItem) -> str:
    override = _editorial_title_override(cluster, primary)
    if primary.item.origin != "dart":
        return override
    title = override or _telegram_display_title(primary.item.title, source_url=primary.item.url)
    display = filing_display_text(primary.item, title)
    return display if override or display != title else ""


def _editorial_title_override(cluster: IssueCluster, primary: ClassifiedItem) -> str:
    if (primary.item.origin != "dart" and merger_withdrawal_demand(primary.item.title, primary.item.raw_snippet)
            and re.search(r"""(?:철회|중단)["”’']\s*$""", primary.item.title)):
        return primary.item.title.rstrip() + " 촉구"
    if followup := rollover_followup_title(primary.item):
        return followup
    if package := sale_package(cluster.items):
        return package["title"]
    if termination := termination_evidence(cluster):
        return termination["title"]
    if pending := pending_acquisition(cluster.items):
        return pending.title
    if agreement := agreement_for_items(cluster.items):
        return f"{agreement['buyer_label']}, {agreement['target']} {agreement['price_label']}에 인수 계약 체결"
    if (plan := diligence_schedule(cluster.items)) and primary.item.url in plan["urls"]:
        return plan["title"]
    if exchange := primary.item.metadata.get("_exchange_update"):
        return exchange["title"]
    if title := _withdrawal_title(primary):
        return title
    if schedule := primary.item.metadata.get("_corrected_payment_schedule"):
        return f"{schedule['issuer']}, 경영권 지분 양도 잔금 일정 정정…{schedule['label']}"
    if review := primary.item.metadata.get("corporate_equity_review"):
        return f"{review['issuer']}, 투자유치 검토…신주 발행·구주 매각 방안 거론"
    terms = primary.item.metadata.get("voting_cap_subscription_evidence")
    if terms and (cap := VOTING_CAP_CHANGE.search(primary.item.title)):
        return (f"{terms['buyer']}·{terms['target']}, 주식 인수 계약의 "
                f"의결권 한도 {cap['old']}%→{cap['new']}%")
    return filing_summary_title(primary.item) or _funding_display_title(cluster, primary)


def delivery_cluster_title(cluster: IssueCluster) -> str:
    """Return the exact title the selected card can safely display."""
    primary = _cluster_primary_item(cluster)
    return _cluster_title_override(cluster, primary) or _telegram_display_title(primary.item.title, source_url=primary.item.url)


def _cluster_editorial_item(cluster: IssueCluster) -> ClassifiedItem:
    """Choose the transaction evidence used for eligibility and ranking.

    An approved source override changes the displayed headline and link only.
    Its individual article taxonomy must not demote a verified transaction or
    bypass the existing publication policy.
    """
    if sale_package(cluster.items) or subsidiary_closing(cluster.items):
        return _cluster_primary_item(cluster)
    if schedule := regulatory_deadline(cluster.items):
        return schedule[0]
    if pending_acquisition(cluster.items):
        # Prefer a source that reports the approval rather than one that
        # prematurely calls it a closing. Preserve the original article data.
        approved = [row for row in cluster.items if row.item.origin != "dart"
                    and "승인" in row.item.title and not re.search(r"완료|종결|예정|대기|신청", row.item.title)]
        source = max(approved, key=_cluster_item_sort_key, default=cluster.representative)
        return replace(source, deal_status="announced")
    news_items = [item for item in cluster.items if item.item.origin != "dart"]
    transaction_news_items = [
        item
        for item in news_items
        if effective_story_role(item) in {"transaction", "status_update"}
    ]
    deal_news_items = [
        item
        for item in transaction_news_items
        if effective_event_type(item) == EVENT_MNA
    ]
    candidates = deal_news_items or transaction_news_items or news_items or cluster.items
    if news_items and len(news_items) == len(cluster.items) and all(
            merger_withdrawal_demand(row.item.title, row.item.raw_snippet) for row in news_items):
        # Prefer an outlet explicitly reporting the demand over a bare
        # quotation that could be mistaken for a decision by the banks.
        return max(news_items, key=lambda r: (
            bool(re.search(r"(?:철회|중단)\s*(?:촉구|요구|요청)", r.item.title)),
            bool(re.search(r"하라|해야", r.item.title)), _cluster_item_sort_key(r)))
    internal_business_transfers = [
        item for item in candidates
        if item.control_effect == CONTROL_INTERNAL_REORGANIZATION
        and is_explicit_internal_business_transfer(item.item.title, item.item.raw_snippet)
    ]
    if internal_business_transfers:
        # A report that explicitly identifies the same-group transaction
        # supplies the control relationship for the common deal. Another
        # outlet's shorter "사업 인수" wording must not erase that evidence.
        return max(internal_business_transfers, key=_cluster_item_sort_key)
    restored_internal = [item for item in candidates if _has_same_event_internal_transfer_history(cluster, item)]
    if restored_internal:
        return replace(max(restored_internal, key=_cluster_item_sort_key),
                       control_effect=CONTROL_INTERNAL_REORGANIZATION)
    current_state_primary = _cluster_current_state_primary(cluster, candidates)
    if current_state_primary is not None:
        return current_state_primary
    if cluster.representative in candidates:
        return cluster.representative
    return max(candidates, key=_cluster_item_sort_key)


def _has_same_event_internal_transfer_history(cluster: IssueCluster, item: ClassifiedItem) -> bool:
    record = item.item.metadata.get("_history_internal_reorganization")
    if not isinstance(record, dict) or record.get("event_id") != history_event_id(cluster):
        return False
    source_title, source_snippet = str(record.get("source_title") or ""), str(record.get("source_snippet") or "")
    if not is_explicit_internal_business_transfer(source_title, source_snippet):
        return False
    current = business_unit_transaction_evidence(item.item.title, item.item.raw_snippet)
    previous = business_unit_transaction_evidence(source_title, source_snippet)
    if not current or not previous or not item.item.published_at:
        return False
    try:
        observed = datetime.fromisoformat(str(record.get("observed_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return False
    if not 0 <= (item.item.published_at.date() - observed.date()).days <= 30:
        return False
    for role in ("buyer", "seller"):
        names = {re.sub(r"\s+", "", canonical_company_name(str(value.get(role) or ""))).casefold()
                 for value in (record, current, previous)}
        if len(names) != 1 or "" in names:
            return False
    def asset_keys(value: dict) -> set[str]:
        return {re.sub(r"\s+", "", str(asset)).casefold() for asset in
                [value.get("asset"), *value.get("asset_aliases", [])] if asset}
    recorded_assets = {re.sub(r"\s+", "", str(asset)).casefold() for asset in record.get("assets", []) if asset}
    return bool(asset_keys(current).intersection(asset_keys(previous), recorded_assets))


def _cluster_current_state_primary(
    cluster: IssueCluster,
    candidates: list[ClassifiedItem],
) -> ClassifiedItem | None:
    """Prefer a headline that states the reconciled lifecycle milestone.

    Issue clustering intentionally optimizes its representative for article
    quality.  A high-scoring historical cancellation can therefore outrank a
    newer sale restart.  Rendering must instead keep the visible headline and
    status badge in the same lifecycle generation.
    """

    if not candidates or not any(_has_explicit_taxonomy(item) for item in candidates):
        return None
    # The seller's "entire stake" may be only a small fraction of the issuer.
    # Prefer the paired purchase report only within that exact set of sources.
    for row in candidates:
        stake = row.item.metadata.get("_corroborated_stake_purchase") or {}
        if stake.get("buyer_report") and all(r.item.url in stake["sources"] for r in cluster.items):
            return row
    facts = _cluster_facts(cluster)
    if ("status:regulatory-approved" in facts and not facts.intersection({"status:completed", "status:failed"})
            and all(row.deal_status in {"rumor", "regulatory_review", STATUS_REGULATORY_APPROVED}
                    or is_truncated_title(row.item.title) for row in candidates)):
        # A truncated '심사 ...' story may be the only transaction-role
        # candidate. Use a complete report of the ruling from the same event.
        approved = [row for row in cluster.items if row.deal_status == STATUS_REGULATORY_APPROVED
                    and not is_truncated_title(row.item.title)]
        if approved:
            return max(approved, key=lambda row: ("승인" in row.item.title, _cluster_item_sort_key(row)))
    fact_labels = (
        ("status:completed", {"거래 종결"}),
        ("status:failed", {"무산·철회"}),
        (
            "status:process-delayed",
            {"거래 일정 연기", "매각 일정 연기", "협상 연장"},
        ),
        ("status:contract", {"계약 체결"}),
        (
            "status:public-sale-preparation",
            {"공개매각 전환", "공개매각"},
        ),
        ("status:preferred-bidder", {"우선협상대상자 선정", "우선협상"}),
        ("status:binding-bid", {"본입찰"}),
        ("status:preliminary-bid", {"예비입찰"}),
        ("status:due-diligence", {"실사 착수", "실사"}),
    )
    for fact, labels in fact_labels:
        if fact not in facts:
            continue
        matching = [
            item for item in candidates if _transaction_status_label(item) in labels
        ]
        if matching:
            return max(matching, key=_cluster_item_sort_key)
    if "stage:confirmed" in facts and "status:failed" not in facts:
        confirmed = [
            item
            for item in candidates
            if item.deal_status in {"announced", "signed"}
            and item.stage == "확정 딜/공시"
        ]
        if confirmed:
            return max(confirmed, key=_cluster_item_sort_key)
    if "stage:ongoing" in facts and not facts.intersection(
        {"status:completed", "status:failed", "status:contract"}
    ):
        negotiations = [
            item
            for item in candidates
            if item.deal_status in {"process", "review", "rumor"}
            and re.search(r"인수\s*협상", item.item.title, flags=re.IGNORECASE)
            and not re.search(
                r"협상.{0,8}(?:결렬|무산|취소|중단)",
                item.item.title,
                flags=re.IGNORECASE,
            )
        ]
        if negotiations:
            return max(negotiations, key=_cluster_item_sort_key)
    return None


def _cluster_display_section(cluster: IssueCluster) -> str:
    if cluster.items and all(
        item.item.origin == "dart" for item in cluster.items
    ):
        return DART_SECTION
    primary = _cluster_editorial_item(cluster)
    if primary.control_effect == CONTROL_INTERNAL_REORGANIZATION:
        return REORGANIZATION_SECTION
    section = _display_section(primary)
    if not _has_explicit_taxonomy(primary) or effective_event_type(primary) != EVENT_MNA:
        return section
    geography = _cluster_geography(cluster)
    return {
        GEO_DOMESTIC: MA_DOMESTIC_SECTION,
        GEO_INBOUND: MA_CROSS_BORDER_SECTION,
        GEO_OUTBOUND: MA_CROSS_BORDER_SECTION,
        GEO_CROSS_BORDER: MA_CROSS_BORDER_SECTION,
        GEO_KOREA_RELATED: MA_KOREA_RELATED_SECTION,
        GEO_FOREIGN: MA_GLOBAL_SECTION,
    }.get(geography, MA_UNKNOWN_GEOGRAPHY_SECTION)


def _telegram_policy_section(cluster: IssueCluster) -> str:
    """Map stable internal taxonomy to simpler reader-facing sections."""

    # A former bidder's injunction or appeal is a legal follow-up. The
    # price of a subsequent sale in the snippet is not the appeal's price.
    if cluster.items and all(row.item.origin != "dart" and re.search(
            r"인수(?:에)?\s*(?:실패한|실패했던|무산된).{1,45}가처분.{0,20}(?:항고|기각|인용|각하)",
            row.item.title) for row in cluster.items):
        return LEGAL_POLICY_SECTION
    if all(row.item.metadata.get("_mandatory_tender_policy") for row in cluster.items):
        return LEGAL_POLICY_SECTION
    if history_event_id(cluster).startswith("event:policy:") or (
        history_event_id(cluster).endswith("|regulatory")
        and any(item.item.origin != "dart" and supervision_topic(item.item.title, item.item.raw_snippet)
                for item in cluster.items)
    ):
        # A policy card stays in 법·제도 whichever report represents it (11/27
        # "세 번 밀린 네이버·두나무 결합…'거래소 대주주 지분 규제' 새 변수"),
        # as does a regulatory deal story joined by those policy reports.
        return LEGAL_POLICY_SECTION
    internal_section = _cluster_display_section(cluster)
    if internal_section in {STARTUP_FUNDING_SECTION, IPO_SECTION}:
        return TELEGRAM_STARTUP_IPO_SECTION
    if internal_section == REGULATORY_GOVERNANCE_SECTION:
        primary = _cluster_editorial_item(cluster)
        if is_corporate_hierarchy_reorganization(primary.item.title) or split_launch_entity(primary.item.title):
            return REORGANIZATION_SECTION
        if (is_material_legal_reform_event(primary.item.title, primary.item.raw_snippet)
                or is_transaction_enforcement_event(primary.item.title, primary.item.raw_snippet)):
            return LEGAL_POLICY_SECTION
        return TELEGRAM_GOVERNANCE_SECTION

    primary = _cluster_primary_item(cluster)
    geography = (
        GEO_UNKNOWN if any(item.item.metadata.get("_publication_geography") == GEO_UNKNOWN for item in cluster.items)
        else _telegram_best_fit_geography(cluster)
    )
    if internal_section not in {
        MA_DOMESTIC_SECTION,
        MA_CROSS_BORDER_SECTION,
        MA_KOREA_RELATED_SECTION,
        MA_GLOBAL_SECTION,
        MA_UNKNOWN_GEOGRAPHY_SECTION,
        MA_TRANSACTION_SECTION,
    }:
        return internal_section
    if _korean_overseas_stake(cluster):
        return TELEGRAM_MA_CROSS_BORDER_SECTION
    return {
        GEO_DOMESTIC: TELEGRAM_MA_DOMESTIC_SECTION,
        GEO_INBOUND: TELEGRAM_MA_CROSS_BORDER_SECTION,
        GEO_OUTBOUND: TELEGRAM_MA_CROSS_BORDER_SECTION,
        GEO_CROSS_BORDER: TELEGRAM_MA_CROSS_BORDER_SECTION,
        GEO_KOREA_RELATED: TELEGRAM_MA_CROSS_BORDER_SECTION,
        GEO_FOREIGN: TELEGRAM_MA_GLOBAL_SECTION,
    }.get(geography, TELEGRAM_MA_SECTION)


def public_cluster_section(cluster: IssueCluster) -> str:
    """Reader-facing section without changing the internal geography taxonomy."""
    return _telegram_public_section(cluster)


def _telegram_public_section(cluster: IssueCluster) -> str:
    # Unversioned legacy clusters do not carry a target-market assessment.
    # Fresh pipeline runs always record one, including an explicit unknown.
    section = _telegram_policy_section(cluster)
    market = cluster.representative.item.metadata.get("_publication_target_market")
    if section not in TELEGRAM_MA_SECTIONS or market is None:
        return section
    located = {"domestic": TELEGRAM_MA_DOMESTIC_SECTION, "overseas": TELEGRAM_MA_GLOBAL_SECTION}.get(market["market"])
    if located == TELEGRAM_MA_GLOBAL_SECTION and (
            market.get("korea_link") is True or _structured_korean_transaction_party_present(cluster)):
        # A Korean company's acquisition or sale abroad is shown right after
        # domestic deals; the acquired business's country stays on the card.
        return TELEGRAM_MA_CROSS_BORDER_SECTION
    if located:
        return located
    if market.get("korea_link") and market.get("reason") == "target_not_located" and any(
        re.search(r"사업\s*매각설.{0,8}(?:부인|일축)", item.item.title)
        for item in cluster.items
    ):
        return TELEGRAM_MA_CROSS_BORDER_SECTION
    # An unlocated target only overrides the quality-reviewed domestic
    # placement when the deal clause names a separate acquired business,
    # which could be abroad, or the articles carry a foreign amount/place.
    # A Korean buyer's acquisition of a named, unresolved target therefore
    # still waits in the unresolved section.
    # A foreign buyer ("프랑스 부품사 OP모빌리티") does not move the business
    # being sold abroad, so only places that could locate the target count.
    if (section == TELEGRAM_MA_DOMESTIC_SECTION and market.get("reason") == "target_not_located"
            and market.get("target_bound") is False and not foreign_target_signal(cluster)):
        return TELEGRAM_MA_DOMESTIC_SECTION
    # A named but unregistered target is domestic on a won price tied to the
    # deal with no foreign evidence at all. A Korean buyer alone is not
    # enough: "한화, 오스탈 인수 추진" names an Australian target without
    # saying so.
    if (section in {TELEGRAM_MA_DOMESTIC_SECTION, TELEGRAM_MA_SECTION}
            and market.get("reason") == "target_not_located") and korean_unlocated_target_signal(
            cluster, require_won_amount=True):
        return TELEGRAM_MA_DOMESTIC_SECTION
    return TELEGRAM_MA_SECTION


def _subsidiary_purchase(cluster: IssueCluster) -> dict:
    market = cluster.representative.item.metadata.get("_publication_target_market") or {}
    return market.get("subsidiary_purchase") or {}


def _subsidiary_caption(via: dict) -> str:
    return f"{via['parent']} 자회사 {via['vehicle']}를 통해 {via['target']} 지분 {via['stake']}% 취득 예정"


def _public_market_label(cluster: IssueCluster) -> str:
    record = cluster.representative.item.metadata.get("_publication_target_market")
    if not record or effective_event_type(_cluster_editorial_item(cluster)) not in {EVENT_MNA, EVENT_MINORITY_EQUITY}:
        return ""
    return target_market_label(record)


def _prior_report_line(prior: dict) -> str:
    """Name the briefing date and headline of the report this card follows."""
    headline = _telegram_display_title(str(prior.get("title") or ""), source_url=str(prior.get("url") or ""))
    try:
        sent = datetime.fromisoformat(str(prior["sent_at"])).astimezone(KST)
        label = f"- {sent.month}/{sent.day} 브리핑: "
    except (KeyError, TypeError, ValueError):
        label = "- 앞선 보도: "
    return _tg(label) + _telegram_link(str(prior.get("url") or ""), f"{headline} ↗" if headline else "원문 ↗")


def _compact_market_label(cluster: IssueCluster) -> str:
    """Target-country label without repeating what the section already says."""
    label = _public_market_label(cluster)
    if not label:
        return ""
    section = _telegram_public_section(cluster)
    if section == TELEGRAM_MA_DOMESTIC_SECTION and label == "대상 지역: 한국":
        return ""
    if section == TELEGRAM_MA_CROSS_BORDER_SECTION:
        return label.removesuffix(" · 한국 연계")
    return label


_CARD_AMOUNT_SECTIONS = {
    TELEGRAM_MA_DOMESTIC_SECTION, TELEGRAM_MA_CROSS_BORDER_SECTION, TELEGRAM_MA_GLOBAL_SECTION,
    TELEGRAM_MA_SECTION, MINORITY_EQUITY_SECTION, REORGANIZATION_SECTION,
}
_CARD_AMOUNT = re.compile(
    r"(?P<qualifier>(?:약|최대|총)\s*)?"
    r"(?P<value>\d[\d,]*(?:\.\d+)?\s*조(?:\s*\d[\d,]*\s*억)?|\d[\d,]*(?:\.\d+)?\s*억(?:\s*\d[\d,]*\s*만)?|"
    r"\d[\d,]*\s*만(?=\s*(?:달러|弗|유로|엔|파운드|위안)))"
    r"\s*(?P<unit>원|달러|弗|유로|엔|파운드|위안)?"
)
_CARD_PRICE_CUE = (
    r"(?:인수가(?:격)?|인수\s*(?:금액|대금)|매각가(?:격)?|매각\s*(?:금액|대금)|"
    r"거래\s*(?:금액|규모|가격|대금|가치)|취득\s*(?:금액|가액)|취득가|양수\s*(?:금액|가액)|양도\s*(?:금액|가액)|"
    r"공개매수\s*(?:금액|규모|대금))"
)
_CARD_DEAL_VERB = r"(?:인수|매각|매입|취득|양수|양도|공개매수|사들|팔)"
_CARD_NOT_PRICE = re.compile(
    r"기업\s*가치|밸류|시가\s*총액|시총|매출|영업\s*(?:이익|익|손실|손)|순이익|순익|차익|설비\s*투자|연구\s*개발|투자금|"
    r"기술\s*(?:이전|수출)|자산\s*규모|부채|적자|흑자|몸값"
)
_CARD_HEDGE = re.compile(r"거론|알려졌|알려진|추정|전망|예상|관측|수준|안팎|가량|내외|추산")
# Background to the current story: an earlier deal, a prior price.
_CARD_PAST = re.compile(r"지난해|작년|당시|과거|20\d\d년|지난달|지난\s*\d+\s*월|앞서|이미|바\s*있")
# A seller's ask or a bidder's offer is not the agreed price.
_CARD_ASK = re.compile(r"^\s*(?:원|달러|유로|엔|파운드|위안)?\s*(?:이상|이하|미만|넘는|넘게|안팎의\s*희망|대의\s*희망)|요구|희망|제시|원하|눈높이")
_CARD_UNDISCLOSED = re.compile(
    r"(?:인수|거래|매각)\s*(?:금액|가격|대금|조건)[은는이가]?\s*(?:공개되지\s*않|비공개|밝히지\s*않|알려지지\s*않)"
)
# Joins a separate deal to the current one in one sentence: "A가 B를 45억달러에
# 인수한 데 이어 C가 D 인수를 추진" (11/23). Each side keeps its own amount.
_CARD_OTHER_DEAL = re.compile(
    r"(?:[한된던은는]\s*)데\s*이어(?:서)?|에\s*이어(?:서)?|뒤를\s*이어|반면(?:에)?|[와과]\s*달리|에\s*비해|처럼"
)
# Generic owners of a price word ("이번 인수 금액", "회사의 인수가") name no other deal.
_CARD_GENERIC_OWNER = {"이번", "해당", "회사", "양사", "당사", "거래", "전체", "최종", "실제"}


def _card_amount_candidates(text: str, *, headline: bool) -> list[tuple]:
    """Amounts bound to a deal price in one headline or one lead sentence.

    Each row is (value in 억, unit, qualifier, hedged, source, display,
    cued, sentence, clause, joined, owner). ``cued`` means a price word names
    the amount directly. ``clause`` is the part of the sentence holding the
    amount when ``joined`` says the sentence also reports another deal;
    ``owner`` is a company named as the price word's owner ("X의 인수 금액").
    """
    found = []
    for sentence in [text] if headline else re.split(r"(?<=[다요])\.\s*|[…⋯|]", text):
        if not headline and _CARD_PAST.search(sentence):
            continue
        bounds = [0, *(m.end() for m in _CARD_OTHER_DEAL.finditer(sentence))] if not headline else [0]
        for match in _CARD_AMOUNT.finditer(sentence):
            if financing_or_valuation_role(sentence, match.start(), match.end()):
                continue
            unit = match["unit"] or "원"
            unit = {"弗": "달러"}.get(unit, unit)
            before, after = sentence[max(0, match.start() - 16):match.start()], sentence[match.end():match.end() + 14]
            if _CARD_NOT_PRICE.search(before[-12:] + " " + after[:8]) or _CARD_PAST.search(sentence[:match.start()][-30:]):
                continue
            if _CARD_ASK.search(after[:12]):
                continue
            # 12/01 파버나인: "약 187억~224억원" is a range; its low end alone
            # is not the price. A range wider than the 10% tolerance is omitted.
            if (re.match(r"\s*[~∼〜]\s*\d", after) or re.search(r"\d\s*(?:억|조|만)?\s*원?\s*[~∼〜]\s*$", before)):
                continue
            cue = re.search(_CARD_PRICE_CUE + r"(?:은|는|이|가|로|으로)?\s*$", before)
            bound = re.match(r"\s*(?:규모(?:로|의)?|에|으로|어치)?\s*[^.,…]{0,14}?" + _CARD_DEAL_VERB,
                             sentence[match.end():])
            if not cue and not bound:
                continue
            value = match["value"].replace(",", "").replace(" ", "")
            won = next(iter(iter_korean_won_amounts(value + "원", include_small_amounts=True)), None)
            if won is None:
                continue
            qualifier = (match["qualifier"] or "").strip()
            if not qualifier and (lead_in := re.search(r"(최대|약|총)\s*" + _CARD_PRICE_CUE + r"\S{0,2}\s*$", before)):
                qualifier = lead_in.group(1)
            hedged = bool(_CARD_HEDGE.search(sentence[match.start():match.end() + 40] if not headline else ""))
            display = format_korean_won_amount(won.eok) if unit == "원" else re.sub(r"\s+", "", match["value"]) + " " + unit
            if re.match(r"\s*대(?=$|[에로의인를가는]|[^\w])", sentence[match.end():]):
                display += "대"
            start = max(bound for bound in bounds if bound <= match.start())
            following = [bound for bound in bounds if bound > match.start()]
            clause = sentence[start:following[0] if following else len(sentence)]
            owner = ""
            if cue:
                prefix = sentence[:match.start() - len(before) + cue.start()]
                owned = re.search(r"([가-힣A-Za-z0-9&·]+)\s*의\s*(?:최대|약|총)?\s*$", prefix)
                owner = owned.group(1) if owned and owned.group(1) not in _CARD_GENERIC_OWNER else ""
            found.append((float(won.eok), unit, qualifier, hedged, "headline" if headline else "lead", display,
                          bool(cue), sentence, clause, len(bounds) > 1, owner))
    return found


def _card_amount_tag(cluster: IssueCluster, primary: ClassifiedItem, lines: list[str]) -> str:
    """A deal amount for a card whose headline names only the parties.

    Source: another headline in the same card, or a lead sentence that ties
    the amount to the deal price. Figures that disagree by more than 10%%,
    valuations, revenues and past-year amounts are never shown. A reported
    estimate keeps its hedge ("거론"); an explicit non-disclosure is stated.
    """
    if sale_package(cluster.items) or result_for_items(cluster.items) or _telegram_public_section(cluster) not in _CARD_AMOUNT_SECTIONS:
        return ""
    # A consortium subscription is not an individual member's purchase price.
    if ("컨소시엄" not in primary.item.title and any(
            re.search(r"컨소시엄.{0,45}\d[\d,]*\s*(?:조|억).{0,14}(?:신주\s*)?인수\s*계약", row.item.raw_snippet)
            for row in cluster.items)):
        return ""
    if effective_story_role(_cluster_editorial_item(cluster)) == "analysis" or bidder_withdrawal_event_key(primary):
        return ""
    if funding_amount_review(cluster).get("suppress_amount"):
        return ""
    if history_event_id(cluster).endswith("|merger"):
        # 12/03 BNK "경남·부산은행 합병 논의 중단해야" showed "약 1조 2,000억 원"
        # from a snippet: a merger has no price beyond what its headline says.
        return ""
    # Cards that deliberately withhold a figure stay that way: a voting-cap
    # change, an exploratory approach's budget, or an amount held for review.
    if proposal(cluster) or unpriced_acquisition_response(cluster.items):
        return ""
    if any(member.item.metadata.get("_tender_response")
           or member.item.metadata.get("voting_cap_subscription_evidence")
           or member.item.metadata.get("_publication_amount") == "omit"
           or (member.item.origin != "dart" and acquisition_inquiry_evidence(member.item.title, member.item.raw_snippet))
           for member in cluster.items):
        return ""
    title = re.sub(r"<[^>]*>", "", lines[0]) if lines else primary.item.title
    supplement = lines[1] if len(lines) > 1 and lines[1].startswith("- ") else ""
    if _CARD_AMOUNT.search(title) or re.search(r"\d\s*(?:만|천)?\s*(?:원|달러|유로|엔|파운드)", title) or _CARD_AMOUNT.search(supplement):
        return ""
    # A lead sentence without a price word must name a company that the
    # card's own headline names; otherwise it may describe another deal.
    title_key = re.sub(r"[^가-힣a-z0-9]", "", title.lower())
    names = {re.sub(r"[^가-힣a-z0-9]", "", str(name).lower())
             for member in cluster.items
             for name in [*member.item.metadata.get("company_candidates_by_source", {}).get("title", []),
                          *[value for values in (member.item.metadata.get("transaction_party_roles") or {}).values()
                            if isinstance(values, list) for value in values]]
             if isinstance(name, str)}
    title_names = {name for name in names if len(name) >= 2 and name in title_key}
    def key(text):
        return re.sub(r"[^가-힣a-z0-9]", "", text.lower())

    need = min(2, len(title_names))
    candidates = []
    undisclosed = False
    for member in cluster.items:
        if member.item.origin == "dart":
            continue
        if not _same_cluster_item(member, primary) and not is_truncated_title(member.item.title):
            # Another headline in the card must name one of this card's parties.
            if not title_names or any(name in key(member.item.title) for name in title_names):
                candidates.extend(_card_amount_candidates(member.item.title, headline=True))
        for row in _card_amount_candidates(member.item.raw_snippet, headline=False):
            # A price word owned by another company ("팔로알토의 인수 금액") is
            # that company's price, not this card's.
            owner = key(row[10])
            if owner and title_names and not any(owner in name or name in owner for name in title_names):
                continue
            # A sentence that reports two deals binds the amount only to the
            # clause naming this card's own parties (11/23: Palo Alto's price
            # beside CrowdStrike's approach to Zscaler).
            if row[9] and title_names and sum(name in key(row[8]) for name in title_names) < need:
                continue
            # Without a price word, the sentence must name both of the
            # headline's parties (or its only one); a photo caption about
            # another deal involving one of them does not qualify.
            named = sum(name in key(row[7]) for name in title_names)
            if row[6] or (title_names and named >= need):
                candidates.append(row)
        undisclosed |= bool(_CARD_UNDISCLOSED.search(member.item.raw_snippet))
    if not candidates:
        return "금액 비공개" if undisclosed else ""
    units = {unit for _value, unit, *_ in candidates}
    values = [value for value, *_ in candidates]
    if len(units) != 1 or max(values) > min(values) * 1.1:
        return ""
    # Prefer the most precise figure; keep "최대" when any source caps it.
    chosen = max(candidates, key=lambda row: (len(f"{row[0]:g}".replace(".", "").strip("0")), row[4] == "headline"))
    text = chosen[5]
    qualifiers = {row[2] for row in candidates}
    hedged = all(row[3] for row in candidates if row[4] == "lead") and not any(row[4] == "headline" for row in candidates)
    prefix = "최대 " if "최대" in qualifiers else "약 " if ("약" in qualifiers or hedged or len(set(values)) > 1) else ""
    # 11/26 LB PE: "유정시스템에 납품하는 업체 한 곳도 함께 인수하기로 했다. 전체
    # 거래 규모는 1000억원 안팎" -- the figure covers more than the named target.
    joint = any(_CARD_JOINT_TARGETS.search(member.item.raw_snippet) for member in cluster.items
                if member.item.origin != "dart")
    if negotiated_price_only(cluster.items):
        return "협상 보도액 " + prefix + text
    return prefix + text + (" 거론" if hedged else "") + ("(복수 대상 합산)" if joint else "")


_CARD_JOINT_TARGETS = re.compile(r"(?:함께|동반|같이|묶어|패키지로)\s*(?:인수|매입|사들이|사들인)")


def public_cluster_geography(cluster: IssueCluster) -> str:
    """Quality-reviewed display geography; persisted taxonomy is untouched."""
    if any(item.item.metadata.get("_publication_geography") == GEO_UNKNOWN for item in cluster.items):
        return GEO_UNKNOWN
    return _cluster_geography(cluster)


_FOREIGN_GOVERNMENT_ACTOR_RE = re.compile(
    r"(?:트럼프|바이든)\s*(?:행정부|정부|대통령)|(?:미국|美|미|중국|中|일본|日)\s*정부|백악관|미\s*상무부"
)


def _telegram_best_fit_geography(cluster: IssueCluster) -> str:
    if (termination := termination_evidence(cluster)) and (filing := termination["filing"]):
        return GEO_DOMESTIC if filing["country"] == "KR" else GEO_FOREIGN
    verified = verified_cluster_geography(cluster)
    if any(item.item.origin != "dart" and _snippet_declared_korean_party_in_title(item)
           for item in _transaction_country_items(cluster)):
        # The article places a headline party in Korea (12/02 오케스트라PE,
        # 시몬느자산운용, 센트럴터미널코리아). A foreign counterparty makes the
        # deal Korea-linked, never foreign-only.
        located = verified or _cluster_geography(cluster)
        if located in {GEO_FOREIGN, GEO_INBOUND, GEO_OUTBOUND, GEO_CROSS_BORDER}:
            return located if located != GEO_FOREIGN else GEO_CROSS_BORDER
        return located if located in {GEO_DOMESTIC, GEO_KOREA_RELATED} else GEO_DOMESTIC
    # 12/02 "트럼프 행정부, 엔비디아 지분 인수 검토": a foreign government
    # buying into a company, with no Korean party in any headline, is a
    # foreign deal even when the articles discuss Korean chipmakers.
    country_items = _transaction_country_items(cluster)
    if country_items and all(
        _FOREIGN_GOVERNMENT_ACTOR_RE.search(item.item.title)
        and not _party_matches_known_korean_term(transaction_geography_headline(item.item.title))
        for item in country_items if item.item.origin != "dart"
    ) and not any(item.item.origin == "dart" for item in country_items):
        return GEO_FOREIGN
    if verified:
        return verified
    geography = _cluster_geography(cluster)
    if geography == GEO_KOREA_RELATED:
        return geography
    if geography in {GEO_INBOUND, GEO_OUTBOUND, GEO_CROSS_BORDER}:
        if _structured_korean_transaction_party_present(cluster):
            return geography
        if _cluster_has_live_party_provenance(cluster):
            # A Korean word somewhere in an article is not transaction-party
            # evidence.  Live items must identify the Korean buyer, seller, or
            # target structurally before receiving the Korea-linked heading.
            return GEO_UNKNOWN
    if geography != GEO_UNKNOWN:
        return geography

    country_items = _transaction_country_items(cluster)
    # Disagreeing guesses across articles do not establish a Korean party in
    # a foreign deal. Keep the same unresolved country in every output.
    member_geographies = {effective_geography(item) for item in country_items}
    if GEO_DOMESTIC in member_geographies and GEO_FOREIGN in member_geographies:
        return GEO_UNKNOWN

    country_codes: set[str] = set()
    for item in country_items:
        metadata = item.item.metadata if isinstance(item.item.metadata, dict) else {}
        for field in ("buyer_country", "target_country", "country"):
            value = str(metadata.get(field) or "").strip().upper()
            if value:
                country_codes.add(value)

    text = " ".join(
        f"{transaction_geography_headline(item.item.title)} {item.item.raw_snippet}"
        for item in country_items
    ).lower()
    has_korean_evidence = (
        any(item.item.origin == "dart" for item in country_items)
        or any(code in KOREAN_COUNTRY_CODES for code in country_codes)
        or any(term.lower() in text for term in TELEGRAM_KOREAN_BEST_FIT_TERMS)
    )
    has_foreign_evidence = (
        any(code not in KOREAN_COUNTRY_CODES for code in country_codes)
        or any(term.lower() in text for term in TELEGRAM_FOREIGN_BEST_FIT_TERMS)
    )
    if has_korean_evidence and has_foreign_evidence and _structured_korean_transaction_party_present(cluster):
        return GEO_CROSS_BORDER
    if has_korean_evidence and _structured_korean_transaction_party_present(cluster):
        return GEO_DOMESTIC
    if has_foreign_evidence:
        return GEO_FOREIGN
    return GEO_UNKNOWN


def _unresolved_geography_requires_overseas_policy(cluster: IssueCluster) -> bool:
    """Keep geographic uncertainty separate from overseas selection rules.

    A verified foreign target with an unidentified buyer does not prove a
    foreign-only deal. It still needs the overseas coverage threshold until a
    Korean link is proved. Completely unidentified local candidates are not
    discarded, and a proved Korean connection always takes precedence.
    """
    if _structured_korean_transaction_party_present(cluster):
        return False
    for member in _transaction_country_items(cluster):
        rows = validated_geography_parties(member.item)
        if any(row["country"] == "KR" for row in rows):
            return False
    market = cluster.representative.item.metadata.get("_publication_target_market")
    if isinstance(market, dict) and market.get("korea_link") is True:
        return False
    # Foreign amounts or places with no won figure and no Korean market
    # context: an unlocated card cannot bypass the overseas-deal threshold.
    if foreign_only_transaction_text(cluster):
        return True
    return any(
        all_headline_subjects_verified_foreign(member.item)
        or any(row["role"] == "target" and row["country"] != "KR"
               for row in validated_geography_parties(member.item))
        for member in _transaction_country_items(cluster)
    )


def _korean_overseas_stake(cluster: IssueCluster) -> bool:
    market = cluster.representative.item.metadata.get("_publication_target_market") or {}
    return bool(market.get("korea_link") and market.get("market") == "overseas")


def _overseas_selection_scope(cluster: IssueCluster) -> bool:
    if effective_event_type(_cluster_editorial_item(cluster)) != EVENT_MNA:
        return False
    market = cluster.representative.item.metadata.get("_publication_target_market")
    if isinstance(market, dict):
        if market.get("market") == "domestic" or market.get("korea_link") is True:
            return False
        if market.get("market") == "overseas" and market.get("foreign_only") is True:
            return True
    geography = _telegram_best_fit_geography(cluster)
    return geography == GEO_FOREIGN or (
        geography == GEO_UNKNOWN and _unresolved_geography_requires_overseas_policy(cluster)
    )


def _cluster_has_live_party_provenance(cluster: IssueCluster) -> bool:
    return any(
        isinstance(item.item.metadata.get("company_candidates_by_source"), dict)
        or isinstance(item.item.metadata.get("transaction_party_roles"), dict)
        or any(
            item.item.metadata.get(field) not in (None, "")
            for field in ("buyer_country", "seller_country", "target_country")
        )
        for item in cluster.items
    )


def _snippet_declared_korean_party_in_title(classified: ClassifiedItem) -> bool:
    # The whole headline: "[단독] 김인號 새마을금고의 M&A 승부수…시몬느운용
    # 인수 추진" names the deal after the ellipsis.
    compact_head = compact_entity_text(classified.item.title)
    names = snippet_declared_korean_parties(classified.item.raw_snippet)
    raw = classified.item.metadata.get("company_candidates_by_source")
    title_candidates = raw.get("title") if isinstance(raw, dict) else None
    if isinstance(title_candidates, list):
        # A company registered as "…코리아" is the Korean entity of its group
        # (센트럴터미널코리아, 타나베파마코리아).
        names.update(str(name) for name in title_candidates if re.search(r"[가-힣A-Za-z]{2,}코리아$", str(name)))
    for name in names:
        stem = korean_name_stem(name)
        if any(len(key) >= 2 and compact_entity_text(key) in compact_head for key in (name, stem)):
            return True
    return False


def _structured_korean_transaction_party_present(cluster: IssueCluster) -> bool:
    if (termination := termination_evidence(cluster)) and (filing := termination["filing"]):
        return filing["country"] == "KR"
    for classified in _transaction_country_items(cluster):
        if classified.item.origin != "dart" and _snippet_declared_korean_party_in_title(classified):
            return True
        # 11/24 "크라우드스트라이크, 지스케일러 … 인수 최종 계약…국내 보안…":
        # an impact clause after the ellipsis is no Korean party.
        head = re.split(r"[…⋯]|\.{2,}", classified.item.title, maxsplit=1)[0]
        geography_item = replace(classified.item, title=head) if head != classified.item.title else classified.item
        if verified_transaction_geography(geography_item) in {
            GEO_DOMESTIC, GEO_INBOUND, GEO_OUTBOUND, GEO_KOREA_RELATED,
        }:
            return True
        metadata = classified.item.metadata
        if foreign_partner_buyer(classified.item):
            continue
        scoped_title = transaction_geography_headline(classified.item.title)
        if _party_matches_known_korean_term(scoped_title):
            return True
        roles = metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            parties: list[str] = []
            for role in ("buyer", "seller", "target"):
                values = roles.get(role)
                if isinstance(values, list):
                    parties.extend(str(value) for value in values if value)
                elif values not in (None, ""):
                    parties.append(str(values))
            if any(
                _party_matches_known_korean_term(party)
                for party in parties
            ):
                return True
        candidates = metadata.get("company_candidates_by_source")
        if isinstance(candidates, dict):
            title_candidates = candidates.get("title")
            if isinstance(title_candidates, list) and any(
                _party_matches_known_korean_term(str(candidate))
                and (scoped_title == classified.item.title or str(candidate).casefold() in scoped_title.casefold())
                for candidate in title_candidates
            ):
                return True
        for role in ("buyer", "seller", "target"):
            country = str(metadata.get(f"{role}_country") or "").strip().upper()
            if country in KOREAN_COUNTRY_CODES:
                return True
    return False


def _party_matches_known_korean_term(party: str) -> bool:
    lowered = str(party or "").lower()
    for raw_term in KOREAN_PARTY_TERMS:
        term = str(raw_term or "").strip().lower()
        if not term:
            continue
        # Short Latin aliases such as SK and KG are company tokens, not safe
        # substrings.  Without boundaries they incorrectly turn ``Musk`` or
        # ``BKG Partners`` into Korean transaction parties.
        if re.fullmatch(r"[a-z0-9&]{1,3}", term):
            if re.search(
                rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])",
                lowered,
                flags=re.IGNORECASE,
            ):
                return True
            continue
        if term in lowered:
            return True
    return False


def _overseas_major_deal_materiality(cluster: IssueCluster) -> float | None:
    """Return a comparable headline-only materiality score when eligible.

    Search snippets often repeat an older, larger transaction. Restricting the
    test to current headlines prevents that background amount from promoting a
    smaller or undisclosed deal.
    """

    termination = termination_evidence(cluster)
    if termination and termination["stage"] == "merger_talks_ended":
        # The proposed all-share combination's scale is a coverage criterion only.
        # Its prospective market capitalization is never presented as a transaction price.
        amounts = [(row["value"], 0) if row["currency"] == "KRW" else (0, row["value"])
                   for row in termination["valuation_evidence"]]
    else:
        amounts = [_headline_transaction_values(member.item.title) for member in cluster.items
                   if not termination or member.item.url in termination["corroborating_urls"]]
    values: list[float] = []
    for won_value, usd_value in amounts:
        if won_value >= OVERSEAS_MAJOR_DEAL_MIN_WON:
            values.append(won_value)
        if usd_value >= OVERSEAS_MAJOR_DEAL_MIN_USD:
            values.append(usd_value * 1_400)
    return max(values) if values else None


def _has_official_transaction_source(cluster: IssueCluster) -> bool:
    """Honor direct filing/company/regulator evidence without a media quota.

    Use the same explicit origin provenance as the evidence model. A newspaper
    quoting a company or a domain that merely looks official is not sufficient.
    The materiality and transaction-quality requirements still apply.
    """
    return any(
        item.item.origin in {"dart", "company_release", "press_release", "regulator", "government"}
        and _safe_telegram_url(item.item.url)
        for item in cluster.items
    ) or supporting_transaction_filing(cluster) is not None


def _independent_publisher_count(cluster: IssueCluster) -> int:
    """Count publisher domains, never search-query duplicates or portal mirrors.

    This is an auditable coverage signal for the short foreign-deal digest,
    not a claim that a company is famous or reports have independent reporting.
    Syndication cannot be inferred solely from distinct publisher domains.
    """
    return independent_publisher_count(cluster.items)


def _headline_transaction_values(title: str) -> tuple[float, float]:
    lowered = title.lower().replace(",", "")
    won_value = 0.0
    usd_value = 0.0

    compound_won = re.finditer(
        r"(?P<trillion>\d+(?:\.\d+)?)\s*조"
        r"(?:\s*(?P<hundred_million>\d+(?:\.\d+)?)\s*억)?"
        r"\s*(?:원)?(?=\s|에|대|규모|[.…,:;!?)]|$)",
        lowered,
    )
    for match in compound_won:
        if not _amount_is_transaction_value(lowered, match.start(), match.end()):
            continue
        won_value = max(
            won_value,
            float(match.group("trillion")) * 1_000_000_000_000
            + float(match.group("hundred_million") or 0) * 100_000_000,
        )
    for match in re.finditer(
        r"(?P<value>\d+(?:\.\d+)?)\s*억\s*(?:원)?"
        r"(?=\s|에|대|규모|[.…,:;!?)]|$)",
        lowered,
    ):
        if not _amount_is_transaction_value(lowered, match.start(), match.end()):
            continue
        won_value = max(won_value, float(match.group("value")) * 100_000_000)

    korean_usd_units = {"조": 1_000_000_000_000, "억": 100_000_000, "만": 10_000}
    for match in re.finditer(
        r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>조|억|만)?\s*(?:미\s*)?달러",
        lowered,
    ):
        if not _amount_is_transaction_value(lowered, match.start(), match.end()):
            continue
        usd_value = max(
            usd_value,
            float(match.group("value"))
            * korean_usd_units.get(match.group("unit") or "", 1),
        )
    for match in re.finditer(
        r"(?:us)?\$\s*(?P<value>\d+(?:\.\d+)?)\s*"
        r"(?P<unit>billion|bn|million|mn|b|m)\b",
        lowered,
    ):
        if not _amount_is_transaction_value(lowered, match.start(), match.end()):
            continue
        unit = match.group("unit")
        multiplier = 1_000_000_000 if unit in {"billion", "bn", "b"} else 1_000_000
        usd_value = max(usd_value, float(match.group("value")) * multiplier)
    return won_value, usd_value


def _amount_is_transaction_value(
    title: str,
    start: int,
    end: int,
) -> bool:
    if (amount_is_share_cancellation(title, start, end)
            or financing_or_valuation_role(title, start, end) in NON_CONSIDERATION_ROLES):
        return False
    amount_spans = [
        match.span()
        for match in HEADLINE_AMOUNT_BOUNDARY_RE.finditer(title)
    ]
    previous_end = max(
        (
            span_end
            for span_start, span_end in amount_spans
            if span_end <= start
        ),
        default=0,
    )
    next_start = min(
        (
            span_start
            for span_start, span_end in amount_spans
            if span_start >= end
        ),
        default=len(title),
    )
    left_scope = title[max(previous_end, start - 64) : start]
    right_scope = title[end : min(next_start, end + 64)]
    non_price_terms = (
        "기업가치",
        "밸류에이션",
        "시가총액",
        "매출",
        "영업이익",
        "순이익",
        "자산",
        "부채",
        "투자액",
        "펀딩",
    )
    explicit_price_terms = (
        "거래대금",
        "거래금액",
        "인수가",
        "인수금액",
        "매각가",
        "매각금액",
        "딜 규모",
    )
    nearest_non_price = max(
        (left_scope.rfind(term) for term in non_price_terms),
        default=-1,
    )
    nearest_price = max(
        (left_scope.rfind(term) for term in explicit_price_terms),
        default=-1,
    )
    if nearest_non_price > nearest_price:
        return False
    if nearest_price > nearest_non_price:
        return True
    if re.match(
        r"\s*(?:의\s*)?(?:기업가치|밸류에이션|시가총액|매출|"
        r"영업이익|순이익|자산|부채)",
        right_scope,
    ):
        return False

    action_terms = (
        "인수",
        "매각",
        "합병",
        "매입",
        "지분",
        "거래",
        "사들",
        "품었",
        "팔리",
    )
    if any(term in left_scope for term in action_terms):
        return True
    if re.match(
        r"\s*(?:에|으로|규모(?:로|의)?)?"
        r"[^\d]{0,40}?(?:인수|매각|합병|매입|지분|거래|사들|품었|팔리)",
        right_scope,
    ):
        return True
    return False


def _transaction_country_items(cluster: IssueCluster) -> list[ClassifiedItem]:
    """Observers' nationality is not the nationality of the deal.

    A reaction or industry commentary can share the deal's issue key while
    discussing a foreign shareholder or adviser. Prefer the reports of the
    actual transaction when determining the countries of its parties.
    """
    transaction_items = [
        item for item in cluster.items
        if effective_story_role(item) in {"transaction", "status_update", "filing", "regulatory"}
    ]
    return transaction_items or cluster.items


def _cluster_geography(cluster: IssueCluster) -> str:
    if (termination := termination_evidence(cluster)) and (filing := termination["filing"]):
        return GEO_DOMESTIC if filing["country"] == "KR" else GEO_FOREIGN
    verified = verified_cluster_geography(cluster)
    if verified:
        return verified
    geographies = {effective_geography(item) for item in _transaction_country_items(cluster)}
    if {GEO_INBOUND, GEO_OUTBOUND}.issubset(geographies):
        return GEO_CROSS_BORDER
    # One direction stated by some reports refines a generic cross-border
    # report of the same deal (10/13 한화투자증권–GI캐피털 "日 현지 거점 확보").
    if GEO_CROSS_BORDER in geographies and not geographies & {GEO_INBOUND, GEO_OUTBOUND}:
        return GEO_CROSS_BORDER
    if GEO_INBOUND in geographies:
        return GEO_INBOUND
    if GEO_OUTBOUND in geographies:
        return GEO_OUTBOUND
    if GEO_KOREA_RELATED in geographies:
        return GEO_KOREA_RELATED
    if GEO_DOMESTIC in geographies and GEO_FOREIGN in geographies:
        # Conflicting per-article guesses are not proof of a cross-border
        # transaction.  Keep the aggregate unresolved unless an article
        # explicitly established inbound, outbound, or cross-border direction.
        return GEO_UNKNOWN
    if GEO_DOMESTIC in geographies:
        return GEO_DOMESTIC
    if GEO_FOREIGN in geographies:
        return GEO_FOREIGN
    return GEO_UNKNOWN


def verified_cluster_geography(cluster: IssueCluster) -> str:
    """Prefer transaction-bound evidence over per-article country guesses.

    Empty means there is no accepted evidence. Unknown means accepted evidence
    conflicts and must not fall back to majority voting or a publisher hint.
    """
    if current_cross_market_tender_connection([member.item for member in cluster.items]):
        return GEO_KOREA_RELATED
    geographies: set[str] = set()
    countries_by_entity: dict[str, set[str]] = defaultdict(set)
    for member in _transaction_country_items(cluster):
        geography = verified_transaction_geography(member.item)
        if not geography:
            continue
        geographies.add(geography)
        for party in validated_geography_parties(member.item):
            entity = canonical_company_name(party["canonical_name"]).casefold()
            if entity:
                countries_by_entity[entity].add(party["country"])
    if not geographies:
        return ""
    if GEO_UNKNOWN in geographies or any(len(values) > 1 for values in countries_by_entity.values()):
        return GEO_UNKNOWN
    if GEO_DOMESTIC in geographies and GEO_FOREIGN in geographies:
        return GEO_UNKNOWN
    if GEO_CROSS_BORDER in geographies or {GEO_INBOUND, GEO_OUTBOUND}.issubset(geographies):
        return GEO_CROSS_BORDER
    if GEO_INBOUND in geographies:
        return GEO_INBOUND
    if GEO_OUTBOUND in geographies:
        return GEO_OUTBOUND
    if GEO_DOMESTIC in geographies:
        return GEO_DOMESTIC
    if GEO_KOREA_RELATED in geographies:
        return GEO_KOREA_RELATED
    return GEO_FOREIGN


def _cluster_sort_key(cluster: IssueCluster) -> tuple[int, bool, int, int, datetime]:
    primary = _cluster_editorial_item(cluster)
    stage_priority = {
        "진행 중 딜/매각설": 3,
        "확정 딜/공시": 2,
        "딜 무산/후속": 1,
    }.get(primary.stage, 0)
    return (stage_priority, *_cluster_item_sort_key(primary))


def _telegram_editorial_sort_key(
    cluster: IssueCluster,
) -> tuple:
    """Rank concrete milestones ahead of plans and commentary within a section."""

    primary = _cluster_editorial_item(cluster)
    role_priority = {
        ROLE_FILING: 5,
        "status_update": 5,
        "transaction": 4,
        ROLE_REGULATORY: 3,
        ROLE_REACTION: 1,
        "analysis": 0,
        "policy": 0,
    }.get(effective_story_role(primary), 2)
    status_priority = {
        "completed": 7,
        "signed": 6,
        "announced": 5,
        "regulatory_review": 4,
        "process": 3,
        "review": 2,
        "rumor": 1,
        "unknown": 0,
    }.get(primary.deal_status, 0)
    domestic_startup_priority = int(
        effective_event_type(primary) not in {EVENT_STARTUP_FUNDING, EVENT_IPO}
        or _cluster_geography(cluster) != GEO_FOREIGN
    )
    concrete_priority = 0 if _is_telegram_roundup_cluster(cluster) else 1
    geography = public_cluster_geography(cluster)
    korea_priority = (2 if geography in {GEO_DOMESTIC, GEO_INBOUND, GEO_OUTBOUND, GEO_CROSS_BORDER, GEO_KOREA_RELATED}
                      else 0 if geography == GEO_FOREIGN else 1)
    return (
        concrete_priority,
        korea_priority if _telegram_public_section(cluster) in TELEGRAM_MA_SECTIONS else 1,
        _dart_cluster_materiality_priority(cluster),
        domestic_startup_priority,
        role_priority,
        status_priority,
        *_cluster_sort_key(cluster),
    )


def _dart_cluster_materiality_priority(cluster: IssueCluster) -> int:
    """Rank complete transaction filings ahead of procedural or sparse rows.

    All sections share the total card budget. A filing that identifies
    a real counterparty and reader-visible terms must not lose its place
    to an issuer-only correction or a procedural notice merely because
    the latter received a slightly higher generic article score.
    """

    if not cluster.items or not all(
        item.item.origin == "dart" for item in cluster.items
    ):
        return 0

    score = 0
    if _dart_cluster_has_distinct_counterparty(cluster):
        score += 50

    titles = " ".join(item.item.title for item in cluster.items)
    compact_titles = re.sub(r"\s+", "", titles)
    if all(
        any(
            term in re.sub(r"\s+", "", item.item.title)
            for term in ("효력발생안내", "증권신고서효력발생")
        )
        for item in cluster.items
    ):
        score -= 60

    has_transaction_value = False
    visible_material_fields: set[str] = set()
    for classified in cluster.items:
        metadata = classified.item.metadata
        if metadata.get("transaction_value") not in (None, "", [], {}):
            has_transaction_value = True
        fields = metadata.get("transaction_material_fields")
        if not isinstance(fields, dict):
            continue
        visible_material_fields.update(
            str(key)
            for key, value in fields.items()
            if value not in (None, "", [], {})
        )

    # Score completeness once per transaction event.  Repeated corrections in
    # the same cluster must not outrank a complete acquisition filing merely
    # because the same amount/date fields appeared in several documents.
    if has_transaction_value:
        score += 20
    if visible_material_fields.intersection(
        {"transaction_amount", "holding_ratio", "share_count"}
    ):
        score += 15
    if visible_material_fields.intersection(
        {
            "contract_date",
            "payment_date",
            "effective_date",
            "closing_date",
            "conditions",
            "merger_ratio",
            "exchange_ratio",
        }
    ):
        score += 8
    has_material_field = has_transaction_value or bool(visible_material_fields)

    is_correction = any(
        term in compact_titles for term in ("기재정정", "첨부정정", "정정공시")
    )
    if is_correction and not (
        _dart_cluster_has_distinct_counterparty(cluster) or has_material_field
    ):
        score -= 30
    return score


def _is_telegram_roundup_cluster(cluster: IssueCluster) -> bool:
    primary = _cluster_editorial_item(cluster)
    if effective_story_role(primary) == ROLE_ROUNDUP:
        return True
    compact = re.sub(r"\s+", "", primary.item.title.lower())
    return any(
        marker in compact
        for marker in (
            "m&a판커졌다",
            "m&a시장판커졌다",
            "매각잇단흥행",
            "다음타자는",
            "m&a장바구니",
            "매물쏟아",
            "인수전잇달아",
        )
    )


def _cluster_item_sort_key(item: ClassifiedItem) -> tuple[bool, int, int, datetime]:
    return representative_sort_key(item)


def _related_news_link_sort_key(
    item: ClassifiedItem,
) -> tuple[bool, bool, int, int, datetime]:
    """Prefer direct transaction reporting over analyst target-price summaries."""

    title = item.item.title.lower()
    direct_transaction = bool(
        re.search(
            r"(?:경영권|지분|사업부|회사).{0,18}(?:인수|매각|합병|"
            r"양수|양도)|(?:인수|매각|합병).{0,18}(?:경영권|지분|사업부|회사)",
            title,
        )
    )
    analyst_summary = any(
        term in title
        for term in (
            "목표주가",
            "적정주가",
            "목표가",
            "투자의견",
            "모닝 리포트",
        )
    )
    origin_is_news, quality, score, published = _cluster_item_sort_key(item)
    return (
        direct_transaction and not analyst_summary,
        origin_is_news,
        quality,
        score,
        published,
    )


def _select_related_news_links(
    primary: ClassifiedItem, candidates: list[ClassifiedItem], limit: int,
) -> list[ClassifiedItem]:
    """Prefer readable coverage from another publisher to duplicate captions."""
    if limit <= 0:
        return []
    body_articles = [item for item in candidates if not is_photo_caption(item)]
    if not body_articles and not is_photo_caption(primary):
        return []
    pool = list(body_articles or candidates)
    seen_sources = {(urlsplit(primary.item.url).hostname or primary.item.source).removeprefix("www.")}
    selected: list[ClassifiedItem] = []
    while pool and len(selected) < limit:
        choice = max(pool, key=lambda item: (
            (urlsplit(item.item.url).hostname or item.item.source).removeprefix("www.") not in seen_sources,
            _related_news_link_sort_key(item),
        ))
        selected.append(choice)
        pool.remove(choice)
        seen_sources.add((urlsplit(choice.item.url).hostname or choice.item.source).removeprefix("www."))
    return selected


def _dart_status_text(briefing: Briefing) -> str:
    status = briefing.source_statuses.get("dart") if briefing.source_statuses else None
    if not isinstance(status, dict):
        return ""
    state = status.get("status")
    count = status.get("count")
    if state == "ok":
        return f"DART: 조회 성공 / M&A 공시 {count}건"
    if state == "partial_failure":
        parts = [f"M&A 공시 {count}건 확보"]
        failed_page = status.get("failed_page")
        if failed_page is not None:
            parts.append(f"{failed_page}페이지 재시도 후 중단")
        return "DART: 부분 조회 / " + " / ".join(parts)
    if state == "not_configured":
        return "DART: API 키 미설정"
    if state == "failed":
        error = _short_status_error(status.get("error"))
        if error:
            return f"DART: 조회 실패 / {error}"
        return "DART: 조회 실패"
    return ""


def _telegram_dart_status_is_normal(briefing: Briefing) -> bool:
    status = briefing.source_statuses.get("dart") if briefing.source_statuses else None
    return isinstance(status, dict) and status.get("status") == "ok"


def _short_status_error(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"\s+", " ", text)
    return text[:120]


def _is_same_topic(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    if _display_section(left) != _display_section(right):
        return False

    left_companies = set(_companies(left).split(", ")) - {""} - GENERIC_COMPANY_TOKENS
    right_companies = set(_companies(right).split(", ")) - {""} - GENERIC_COMPANY_TOKENS

    left_tokens = _topic_tokens(left.item.title)
    right_tokens = _topic_tokens(right.item.title)
    overlap = left_tokens.intersection(right_tokens)
    token_similarity = 0.0
    if left_tokens and right_tokens:
        token_similarity = len(overlap) / max(len(left_tokens.union(right_tokens)), 1)
    if left_companies and right_companies and left_companies.intersection(right_companies):
        if len(overlap) >= 1 or _shared_deal_signal(left.item.title, right.item.title):
            return True
        return _bigram_similarity(left.item.title, right.item.title) >= 0.42

    if token_similarity >= 0.50 and len(overlap) >= 2:
        return True

    return len(overlap) >= 1 and _bigram_similarity(left.item.title, right.item.title) >= 0.56


def _topic_tokens(text: str) -> set[str]:
    tokens = set()
    for token in TITLE_TOKEN_RE.findall(text):
        token = token.strip()
        if len(token) < 2 or token in TOPIC_STOPWORDS:
            continue
        tokens.add(token.lower())
    return tokens


def _shared_deal_signal(left: str, right: str) -> bool:
    signal_groups = [
        {"인수", "품었다", "품어", "인수전"},
        {"매각", "팔린다", "판다"},
        {"합병", "스팩합병", "합병상장"},
        {"상장", "IPO", "기업공개", "공모주", "스팩"},
        {"우선협상", "본입찰", "예비입찰", "실사"},
        {"승계", "상속", "지배구조", "경영권"},
    ]
    for group in signal_groups:
        left_has = any(term.lower() in left.lower() for term in group)
        right_has = any(term.lower() in right.lower() for term in group)
        if left_has and right_has:
            return True
    return False


def _bigram_similarity(left: str, right: str) -> float:
    left_text = re.sub(r"[^가-힣A-Za-z0-9]", "", left).lower()
    right_text = re.sub(r"[^가-힣A-Za-z0-9]", "", right).lower()
    if len(left_text) < 6 or len(right_text) < 6:
        return 0.0
    left_bigrams = {left_text[index : index + 2] for index in range(len(left_text) - 1)}
    right_bigrams = {right_text[index : index + 2] for index in range(len(right_text) - 1)}
    return len(left_bigrams.intersection(right_bigrams)) / max(len(left_bigrams.union(right_bigrams)), 1)


def _item_key(item: ClassifiedItem) -> str:
    url = item.item.url.strip().lower()
    if url:
        return url
    return re.sub(r"[^가-힣A-Za-z0-9]", "", item.item.title).lower()


def _telegram_stage_parts(
    item: ClassifiedItem,
    *,
    geography_override: str | None = None,
    deal_status_override: str | None = None,
) -> list[str]:
    parts: list[str] = []
    # Country remains internal evidence. The unified public section does not
    # turn a classifier geography guess into a reader-facing assertion.
    if (
        effective_event_type(item) == EVENT_MINORITY_EQUITY
    ):
        if item.control_effect == "non_control":
            parts.append("비경영권")
        if item.investor_type == "corporate":
            parts.append("SI")
    elif effective_event_type(item) == EVENT_MNA:
        if item.deal_status == "rumor":
            rumor_context = _rumor_transaction_context_label(item)
            if rumor_context:
                parts.append(rumor_context)
            return parts
        deal_status = deal_status_override or item.deal_status
        is_preliminary = deal_status in {
            "rumor",
            "review",
            "process",
            "unknown",
        }
        control_label = {
            "control_transfer": (
                "경영권 거래" if is_preliminary else "경영권 이전"
            ),
            "business_transfer": (
                "사업 이전 검토" if is_preliminary else "사업 이전"
            ),
            "joint_control": (
                "공동지배 검토" if is_preliminary else "공동지배"
            ),
        }.get(item.control_effect)
        if control_label:
            parts.append(control_label)
    return parts


def _telegram_title_tag(item: ClassifiedItem) -> str:
    event_type = effective_event_type(item)
    if event_type == EVENT_MARKET_INSIGHT:
        return "시장 해설"
    if event_type == EVENT_GOVERNANCE:
        return _governance_status_label(item)
    if effective_story_role(item) == ROLE_REGULATORY:
        return _regulatory_status_label(item)
    if item.item.origin == "dart" or event_type == EVENT_MNA:
        return _transaction_status_label(item)
    if event_type == EVENT_MINORITY_EQUITY:
        return _strategic_investment_label(item)
    if event_type in {EVENT_STARTUP_FUNDING, EVENT_IPO}:
        return _startup_investment_label(item)
    return ""


def display_section(item: ClassifiedItem) -> str:
    # Hand-built legacy objects do not have the additive taxonomy fields.
    # Preserve their old display behavior so saved artifacts and older tests
    # can still be read while live classifications use the new structure.
    has_explicit_taxonomy = _has_explicit_taxonomy(item)
    if not has_explicit_taxonomy:
        if item.item.origin == "dart":
            return DART_SECTION
        if item.stage in DEAL_STAGES:
            return MA_TRANSACTION_SECTION
        if item.stage in REGULATORY_GOVERNANCE_STAGES:
            return REGULATORY_GOVERNANCE_SECTION
        if item.stage in {"전략적 투자", "전략적 투자/소수지분"}:
            return MINORITY_EQUITY_SECTION
        if item.stage in {"VC/스타트업 투자", "스타트업/VC"}:
            return IPO_SECTION if _startup_investment_label(item).startswith(("IPO", "상장")) else STARTUP_FUNDING_SECTION
        return item.stage

    event_type = effective_event_type(item)
    story_role = effective_story_role(item)
    if item.item.origin == "dart" or story_role == ROLE_FILING:
        return DART_SECTION
    if event_type == EVENT_MARKET_INSIGHT:
        return MARKET_INSIGHT_SECTION
    if item.control_effect == CONTROL_INTERNAL_REORGANIZATION:
        return REORGANIZATION_SECTION
    if story_role == ROLE_REGULATORY or event_type == EVENT_GOVERNANCE:
        return REGULATORY_GOVERNANCE_SECTION
    if event_type == EVENT_MNA:
        return {
            GEO_DOMESTIC: MA_DOMESTIC_SECTION,
            GEO_INBOUND: MA_CROSS_BORDER_SECTION,
            GEO_OUTBOUND: MA_CROSS_BORDER_SECTION,
            GEO_CROSS_BORDER: MA_CROSS_BORDER_SECTION,
            GEO_KOREA_RELATED: MA_KOREA_RELATED_SECTION,
            GEO_FOREIGN: MA_GLOBAL_SECTION,
        }.get(effective_geography(item), MA_UNKNOWN_GEOGRAPHY_SECTION)
    if event_type == EVENT_MINORITY_EQUITY:
        return MINORITY_EQUITY_SECTION
    if event_type == EVENT_STARTUP_FUNDING:
        return STARTUP_FUNDING_SECTION
    if event_type == EVENT_IPO:
        return IPO_SECTION
    if event_type == EVENT_REVIEW:
        return "확인 필요"
    return "확인 필요"


def display_cluster_section(cluster: IssueCluster) -> str:
    """Return the final renderer section for a complete delivery card."""

    return _cluster_display_section(cluster)


def _has_explicit_taxonomy(item: ClassifiedItem) -> bool:
    return bool(
        item.event_type
        and item.event_type != "unknown"
        and item.story_role
        and item.story_role != "unknown"
    )


def _regulatory_status_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    if item.deal_status == STATUS_REGULATORY_APPROVED:
        return "조건부 승인" if re.search(r"조건부\s*승인", title) else COMBINATION_APPROVAL_STAGE
    if is_hypothetical_regulatory_analysis(item.item.title):
        return "규제 관측"
    if "불허" in title:
        return "기업결합 불허"
    if "제동" in title:
        return "규제 제동"
    if "기각" in title:
        return "규제 결정"
    if "조건부" in title and has_confirmed_regulatory_approval(title):
        return "조건부 승인"
    if (
        has_confirmed_regulatory_approval(title)
        or re.search(
            r"승인\s*(?:결정|확정|발표|통보|의결|했다|됐다|완료|유지)",
            title,
        )
        or re.search(
            r"(?:심사|문턱)\s*통과"
            r"(?!\s*(?:할|될)?\s*(?:듯|가능|유력|전망|예상|관측|"
            r"확실시|무난|무리\s*없|점쳐|기대|여부|할까|될까))",
            title,
        )
    ):
        return "기업결합 승인"
    return "기업결합 심사"


def _governance_status_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    if is_tax_reform_policy_title(item.item.title):
        return "세제개편안"
    if is_material_governance_analysis(
        item.item.title,
        item.item.raw_snippet,
        source=item.item.source,
        url=item.item.url,
    ):
        return "지배구조 해설"
    if any(term in title for term in ["상법", "자본시장법"]):
        policy_facts = _policy_status_facts(item.item.title)
        for fact, label in (
            ("policy-status:impact", "시행 효과"),
            ("policy-status:proposal", "법안 발의"),
            ("policy-status:subcommittee-passed", "법안소위 통과"),
            ("policy-status:committee-passed", "상임위 통과"),
            ("policy-status:passed", "법안 통과"),
            ("policy-status:promulgated", "법령 공포"),
            ("policy-status:confirmed", "제도 확정"),
            ("policy-status:effective", "법령 시행"),
            ("policy-status:effective-pending", "시행 예정"),
        ):
            if fact in policy_facts:
                return label
        return "법·제도"
    if any(term in title for term in ["행동주의", "주주행동", "캠페인", "주주제안"]):
        return "주주행동"
    if any(
        term in title
        for term in ["승계", "후계", "상속", "2세", "3세", "4세"]
    ):
        return "승계"
    if "증여" in title:
        if any(
            term in title
            for term in [
                "오너일가",
                "가족",
                "자녀",
                "아들",
                "딸",
                "장남",
                "차남",
                "장녀",
                "차녀",
            ]
        ):
            return "승계"
        return "지분 변동"
    if "경영권" in title and any(term in title for term in ["분쟁", "갈등", "다툼"]):
        return "경영권 분쟁"
    return "지배구조"


def _strategic_investment_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    if any(term in title for term in ["추가 투자", "추가투자", "투자 확대"]):
        return "추가 투자"
    if any(term in title for term in ["1대 주주", "1대주주", "최대주주"]):
        return "주요주주"
    return "소수지분"


def _startup_investment_label(item: ClassifiedItem) -> str:
    completion = completed_spac_milestones(item.item.title, item.item.raw_snippet)
    if completion:
        return "상장 완료" if "status:ipo-listed" in completion else "거래 종결"
    if spac_merger_vote_passed(item.item.title, item.item.raw_snippet):
        return "주주총회 합병안 가결"
    title = item.item.title.lower()
    text = f"{item.item.title} {item.item.raw_snippet}".lower()
    event_type = effective_event_type(item)
    ipo_facts = _capital_market_status_facts(title)
    future_ipo_application = _is_future_ipo_application_title(title)
    funding_process = _is_funding_process_title(title)

    ipo_labels = [
        ("상장예심 통과", (r"상장\s*(?:예비심사|예심)\s*(?:통과|승인)",)),
        ("상장예심 신청", (r"상장\s*(?:예비심사|예심)\s*(?:신청|청구|접수)",)),
        ("상장 철회", (r"상장\s*(?:철회|취하)",)),
        ("증권신고서 제출", (r"증권신고서\s*(?:를\s*)?(?:제출|접수)(?!\s*요구)",)),
        ("공모주 청약", (r"청약",)),
        ("재상장", (r"재상장",)),
    ]
    ipo_required_facts = {
        "상장예심 통과": "status:ipo-approved",
        "상장예심 신청": "status:ipo-applied",
        "증권신고서 제출": "status:ipo-registration-filed",
    }
    round_labels = [
        ("브리지", ["브릿지", "브리지", "bridge"]),
        ("프리시드", ["프리시드", "프리 시드", "pre-seed", "pre seed"]),
        ("프리 A2", ["프리a2", "프리 a2", "pre-a2", "pre a2"]),
        (
            "프리 B",
            ["프리b", "프리 b", "프리시리즈b", "프리 시리즈b", "pre-b", "pre b"],
        ),
        (
            "프리 C",
            ["프리c", "프리 c", "프리시리즈c", "프리 시리즈c", "pre-c", "pre c"],
        ),
        (
            "프리 A",
            ["프리a", "프리 a", "프리시리즈a", "프리 시리즈a", "pre-a", "pre a"],
        ),
        ("시리즈 E", ["시리즈e", "series e"]),
        ("시리즈 D", ["시리즈d", "series d"]),
        ("시리즈 C", ["시리즈c", "series c"]),
        ("시리즈 B", ["시리즈b", "series b"]),
        ("시리즈 A", ["시리즈a", "series a"]),
        ("시드", ["시드", "seed"]),
        ("프리IPO", ["프리ipo", "프리 ipo", "pre-ipo"]),
    ]

    # Event type is the provenance boundary.  A funding article must never be
    # relabelled as IPO merely because its snippet recaps a future listing.
    if event_type == EVENT_IPO:
        if "status:ipo-listed" in ipo_facts:
            return "상장 완료"
        if future_ipo_application and not ipo_facts:
            return "상장예심 예정"
        for label, patterns in ipo_labels:
            required_fact = ipo_required_facts.get(label)
            if required_fact and required_fact not in ipo_facts:
                continue
            if any(re.search(pattern, title, flags=re.IGNORECASE) for pattern in patterns):
                return label
        if ("스팩" in title or "spac" in title) and "합병" in title:
            return "스팩합병"
        if "프리ipo" in re.sub(r"\s+", "", title) or "pre-ipo" in title:
            return "프리IPO"
        return "IPO"

    current_rounds = funding_headline_rounds(item)
    if len(current_rounds) == 1 and (compound := re.fullmatch(
        r"(series|pre)-([a-f])-bridge", next(iter(current_rounds))
    )):
        stage = "시리즈" if compound[1] == "series" else "프리"
        label = f"{stage} {compound[2].upper()} 브리지"
        return f"{label} 추진" if funding_process else label

    for label, terms in round_labels:
        if _funding_round_terms_match(title, terms):
            return f"{label} 추진" if funding_process else label

    # Only same-recipient, current transaction evidence may supply a missing
    # headline round. A historical round in an unrestricted snippet is not
    # evidence about this raise.
    round_names = {
        "bridge": "브리지", "seed": "시드", "pre-a": "프리 A",
        "pre-b": "프리 B", "pre-c": "프리 C", "pre-ipo": "프리IPO",
        **{f"series-{letter}": f"시리즈 {letter.upper()}" for letter in "abcdef"},
    }
    if len(current_rounds) == 1:
        label = round_names.get(next(iter(current_rounds)))
        if label:
            return f"{label} 추진" if funding_process else label

    # Backward compatibility for hand-built items without the additive
    # taxonomy: allow explicit title-only IPO milestones, never snippet-only.
    if event_type not in {EVENT_STARTUP_FUNDING, EVENT_IPO}:
        for label, patterns in ipo_labels:
            required_fact = ipo_required_facts.get(label)
            if required_fact and required_fact not in ipo_facts:
                continue
            if any(re.search(pattern, title, flags=re.IGNORECASE) for pattern in patterns):
                return label
        if ("스팩" in title or "spac" in title) and "합병" in title:
            return "스팩합병"
        if any(term in title for term in ("ipo", "기업공개", "상장예비심사")):
            return "IPO"
    return "투자유치 추진" if funding_process else "투자유치"


def _funding_round_terms_match(text: str, terms: list[str]) -> bool:
    if "bridge" in terms:
        return bool(re.search(
            r"(?<![가-힣A-Za-z0-9])(?:브릿지|브리지|bridge)[\s-]*"
            r"(?:투자|라운드|펀딩|조달|유치|round|funding)",
            text, flags=re.IGNORECASE,
        ))
    for term in terms:
        if term not in {"시드", "seed"} and term in text:
            return True
    if "시드" in terms and re.search(
        r"(?<![가-힣A-Za-z0-9])시드(?=(?:투자|라운드|펀딩|유치|조달|[^가-힣A-Za-z0-9]|$))",
        text,
    ):
        return True
    return "seed" in terms and bool(
        re.search(r"(?<![A-Za-z0-9])seed(?![A-Za-z0-9])", text)
    )


def _is_future_ipo_application_title(title: str) -> bool:
    return "status:ipo-applied" in _capital_market_pending_status_facts(title)


def _is_funding_process_title(title: str) -> bool:
    dense = re.sub(r"\s+", "", title.lower())
    confirmed_terms = (
        "투자유치완료",
        "투자유치성공",
        "투자유치했다",
        "투자유치해",
        "투자받았다",
        "클로징완료",
    )
    if any(term in dense for term in confirmed_terms):
        return False
    return bool(
        re.search(
            r"투자유치(?:를)?(?:추진|계획|예정|검토|나서|시동|착수|본격화|돌입)",
            dense,
        )
        or re.search(
            r"(?:시리즈[a-e]|프리[a-e]|프리ipo).{0,10}(?:돌입|추진|계획|예정)",
            dense,
        )
    )


def _transaction_amount(item: ClassifiedItem) -> str:
    if item.item.origin != "dart" and acquisition_inquiry_evidence(item.item.title, item.item.raw_snippet):
        return ""
    if item.item.metadata.get("voting_cap_subscription_evidence"):
        return ""
    if item.deal_status == "rumor" or item.item.metadata.get("_publication_amount") == "omit":
        # The original headline retains the reported figure and uncertainty.
        return ""
    fund_amount = _fund_closing_amount(item)
    if fund_amount:
        return fund_amount

    patterns = [
        KOREAN_WON_AMOUNT_PATTERN.pattern
        + r"(?:대)?(?=\s*(?:에|을|를|으로|규모|투입|투자|유치|중|가운데|"
        + r"조달|제시|(?:프리\s*)?시드|프리\s*ipo|pre-?\s*ipo|시리즈|series|인수(?!전)|매각|거래|평가|"
        + r"(?:초대형|대형)?\s*m&a|"
        + r"[^,.!?…]{1,36}(?:인수(?!전)|매각|합병|양수|양도|공개매수)|$))",
        (
            r"(?<![\d,])(?P<dollar_eok>\d[\d,]*)\s*억\s*"
            r"(?P<dollar_man>\d[\d,]*)\s*만\s*달러"
        ),
        r"(?<![\d,])(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>만\s*달러|억\s*달러)",
    ]

    title = str(item.item.title or "")
    snippet = (
        str(item.item.raw_snippet or "") if item.item.origin == "dart"
        else current_event_evidence_text(_presentation_evidence_item(item)).removeprefix(item.item.title).strip()
    )
    candidates = item.item.metadata.get("company_candidates_by_source", {})
    if not snippet and not candidates.get("snippet"):
        # An omitted subject can still label a transaction price explicitly.
        # Retain the assertion boundary without inventing a competing company.
        snippet = " ".join(
            current_transaction_clause(clause)
            for clause in re.split(r"(?<=[.!?])\s+|[。|]", item.item.raw_snippet)
        )
    sources = [("title", title)]
    if snippet.strip() and _normalize_amount_source(snippet) != _normalize_amount_source(title):
        sources.append(("snippet", snippet))

    for source_name, text in sources:
        for pattern in patterns:
            matches = re.finditer(pattern, text, flags=re.IGNORECASE)
            for match in matches:
                if _amount_is_bound_capital_spending(text, match.start(), match.end(), item.item.raw_snippet):
                    continue
                if (match.groupdict().get("jo") or match.groupdict().get("eok")) and parse_korean_won_amount(match.group().removesuffix("대")) is None:
                    continue
                before = text[max(0, match.start() - 30):match.start()]
                after = text[match.end():match.end() + 24]
                if re.search(r"(?:계약(?:보증)?금|중도금|잔금)(?:은|는|으로|인|이)?\s*(?:약\s*)?$", before) or re.match(r"\s*(?:의\s*)?(?:계약(?:보증)?금|중도금|잔금)", after):
                    continue
                context_start = max(0, match.start() - 48)
                context = text[
                    context_start : min(len(text), match.end() + 48)
                ]
                if not _is_material_transaction_amount(
                    item,
                    source_name=source_name,
                    context=context,
                    prefix=text[max(0, match.start() - 32) : match.start()],
                    amount_span=(
                        match.start() - context_start,
                        match.end() - context_start,
                    ),
                ):
                    continue

                amount = _format_transaction_amount(match)
                if re.search(r"기업\s*가치|밸류에이션", before[-20:], flags=re.IGNORECASE) or re.match(r"\s*(?:의\s*)?(?:기업\s*가치|밸류에이션)", after, flags=re.IGNORECASE):
                    return f"기업가치 {amount}"
                if effective_event_type(item) in {
                    EVENT_MINORITY_EQUITY,
                    EVENT_STARTUP_FUNDING,
                } and re.search(
                    r"투자\s*유치|투자금|투자액|시드|seed|시리즈|series|프리\s*ipo",
                    context,
                    flags=re.IGNORECASE,
                ):
                    return f"투자액 {amount}"
                if re.search(
                    r"거래\s*금액|양수도\s*대금|인수\s*대금|매각\s*대금|"
                    r"양수\s*금액|양도\s*금액|매각가|인수가",
                    before[-24:],
                ):
                    if match.group().endswith("대") and not amount.endswith("대"):
                        amount += "대"
                    return f"거래액 {amount}"
                return amount
    return ""


def _fund_closing_amount(item: ClassifiedItem) -> str:
    title = str(item.item.title or "")
    if not is_fund_closing_context(title):
        return ""
    for match in re.finditer(
        KOREAN_WON_AMOUNT_PATTERN.pattern,
        title,
        flags=re.IGNORECASE,
    ):
        if parse_korean_won_amount(match.group()) is None:
            continue
        context = title[
            max(0, match.start() - 32) : min(len(title), match.end() + 32)
        ]
        if "펀드" not in context or "클로징" not in context:
            continue
        return f"펀드 결성액 {_format_transaction_amount(match)}"
    return ""


def _normalize_amount_source(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def _is_material_transaction_amount(
    item: ClassifiedItem,
    *,
    source_name: str,
    context: str,
    prefix: str,
    amount_span: tuple[int, int] | None = None,
) -> bool:
    """Accept amounts tied to the current transaction, not snippet history."""

    if amount_span is not None and (
        amount_is_share_cancellation(context, *amount_span)
        or financing_or_valuation_role(context, *amount_span)
    ):
        return False
    if _amount_context_is_background_metric(context, amount_span=amount_span):
        return False

    if source_name == "snippet":
        if re.search(
            r"(?:과거|지난해|작년|당시|종전|앞서).{0,24}$",
            prefix,
        ):
            return False
        return bool(
            re.search(
                r"거래\s*(?:금액|대금|가액)|양수도\s*(?:금액|대금|가액)|"
                r"양수\s*(?:금액|대금|가액)|양도\s*(?:금액|대금|가액)|"
                r"인수\s*(?:금액|대금|가액)|매각\s*(?:금액|대금|가액)|"
                r"매각가|인수가|투자\s*(?:유치액|금액|금|액)|유치액|"
                r"기업\s*가치|밸류에이션",
                context,
                flags=re.IGNORECASE,
            )
        )

    event_type = effective_event_type(item)
    # Operating metrics and platform GMV are not transaction consideration,
    # regardless of whether the surrounding card is M&A, IPO, or investment.
    if has_non_transaction_amount_context(context):
        return False
    if re.search(
        r"(?:매출(?:액)?|영업\s*이익|순이익|시가\s*총액|"
        r"총자산|자산\s*가치|부채\s*총액)"
        r"\s*(?:은|는|이|가|약)?\s*$",
        prefix,
    ):
        return False
    if re.search(r"기업\s*가치|밸류에이션", context, flags=re.IGNORECASE):
        return True
    if event_type in {EVENT_MINORITY_EQUITY, EVENT_STARTUP_FUNDING}:
        return bool(
            re.search(
                r"투자\s*유치|투자금|투자액|시드|seed|시리즈|series|프리\s*ipo|"
                r"자금\s*조달|펀딩|지분\s*투자",
                context,
                flags=re.IGNORECASE,
            )
        )
    if amount_span is not None and is_bid_offer_amount(context, *amount_span):
        return True
    return bool(
        re.search(
            r"인수|매각|합병|거래|양수|양도|경영권|지분|공개매수|"
            r"주식양수도",
            context,
            flags=re.IGNORECASE,
        )
    )


def _amount_context_is_background_metric(
    context: str,
    *,
    amount_span: tuple[int, int] | None = None,
) -> bool:
    """Reject only the amount nearest an operating metric in mixed headlines."""

    matches = list(iter_korean_won_amounts(context))
    if not matches:
        return False
    if amount_span is None:
        center = len(context) / 2
        amount = min(
            matches,
            key=lambda value: abs((value.start + value.end) / 2 - center),
        )
        amount_span = (amount.start, amount.end)
    metric_pattern = re.compile(
        r"(?:총\s*자산|자산(?!운용|신탁|관리)(?=\s|$)|자산\s*규모|"
        r"운용\s*자산|영업\s*손실|영업\s*이익|"
        r"유상\s*증자|주주배정\s*증자|제3자배정\s*증자|유증|"
        r"증자\s*(?:대금|규모)|자금\s*조달|조달\s*자금|조달액|"
        r"회사채|신주\s*발행|인수\s*재원|현금(?:성\s*자산)?|"
        r"보유\s*현금|현금\s*곳간|유동성|"
        r"순\s*손실|순\s*이익|매출(?:액)?|(?:누적|총|연간|시장|플랫폼)\s*거래액|"
        r"쏟은\s*돈|누적\s*투입(?:액|금액|자금)?|누적\s*투자(?:액|금액|자금)?|"
        r"거래\s*플랫폼|gmv|선수.{0,8}영입|초호화\s*영입|영입\s*예산|이적료)",
        flags=re.IGNORECASE,
    )
    metric_distance = min(
        (_amount_span_distance(amount_span, match.span()) for match in metric_pattern.finditer(context)),
        default=10_000,
    )
    explicit_price_pattern = re.compile(
        r"(?:거래\s*(?:대금|금액)|매매\s*대금|양수도\s*대금|양수\s*가액|"
        r"양도\s*가액|인수\s*대금|매각\s*대금|인수\s*가|매각\s*가|"
        r"공개매수\s*가|주당)|(?:에|으로)\s*(?:인수|매각|양수|양도)",
        flags=re.IGNORECASE,
    )
    price_distance = min(
        (_amount_span_distance(amount_span, match.span()) for match in explicit_price_pattern.finditer(context)),
        default=10_000,
    )
    return metric_distance <= 18 and metric_distance < price_distance


def _amount_span_distance(left: tuple[int, int], right: tuple[int, int]) -> int:
    if left[1] < right[0]:
        return right[0] - left[1]
    if right[1] < left[0]:
        return left[0] - right[1]
    return 0


def _format_transaction_amount(match: re.Match[str]) -> str:
    won_eok = parse_korean_won_amount(match.group(0).removesuffix("대"))
    if won_eok is not None:
        return format_korean_won_amount(won_eok)

    groups = match.groupdict()
    if groups.get("dollar_eok"):
        eok = _format_amount_number(groups["dollar_eok"])
        man = _format_amount_number(groups.get("dollar_man") or "")
        return f"{eok}억 {man}만 달러"
    if groups.get("jo"):
        jo = _format_amount_number(groups["jo"])
        eok = groups.get("eok")
        if not eok and groups.get("eok_korean"):
            eok = str(_korean_large_number_fragment(groups["eok_korean"]))
        if eok:
            return f"{jo}조 {_format_amount_number(eok)}억 원"
        return f"{jo}조 원"
    number = _format_amount_number(groups.get("number") or "")
    unit = re.sub(r"\s+", "", groups.get("unit") or "")
    normalized_unit = {
        "억원": "억 원",
        "만달러": "만 달러",
        "억달러": "억 달러",
    }.get(unit, unit)
    return f"{number}{normalized_unit}"


def _format_amount_number(value: str) -> str:
    normalized = str(value or "").replace(",", "").strip()
    if not normalized:
        return ""
    if "." in normalized:
        integer, decimal = normalized.split(".", 1)
        return f"{int(integer):,}.{decimal.rstrip('0') or '0'}"
    return f"{int(normalized):,}"


def _korean_large_number_fragment(value: str) -> int:
    normalized = re.sub(r"\s+", "", str(value or ""))
    match = re.fullmatch(r"(?:(\d+)천)?(?:(\d+)백)?", normalized)
    if not match or not any(match.groups()):
        return 0
    return int(match.group(1) or 0) * 1000 + int(match.group(2) or 0) * 100


def _telegram_related_companies(item: ClassifiedItem) -> list[str]:
    cluster = IssueCluster(key="single", representative=item, items=[item])
    return _telegram_cluster_related_companies(cluster)


def _corroborated_cluster_parties(cluster: IssueCluster) -> dict[str, str]:
    # History filtering can choose a later supplementary report as primary.
    # Roles belong to the verified event and must agree across its sources.
    parties = {}
    for row in cluster.items:
        meta = row.item.metadata
        if meta.get("_coalesced_event_id") != cluster.key:
            continue
        response = meta.get("_tender_response")
        candidate = ({role: response[role] for role in ("buyer", "target")} if response
                     else (meta.get("_corroborated_sale_target") or {}).get("parties"))
        if candidate:
            if parties and parties != candidate:
                return {}
            parties = candidate
    return parties


# 12/09 "- 관련 회사: 최대" (삼성전자 "최대 20조원"), DART table labels read
# as parties ("금액", "매출 등", "채권 잔액") and 12/08 "기타수익거래".
_NOT_COMPANY_WORDS = frozenset({"최대", "최소", "최고", "최초", "최근", "최종", "규모", "총액", "기타수익거래",
                                "기타비용거래", "자대위", "커뮤니티", "회사간", "주요주주", "과반", "재협상", "설계"})


def _telegram_cluster_related_companies(cluster: IssueCluster) -> list[str]:
    if review := proposal(cluster):
        title = _cluster_primary_item(cluster).item.title
        return [party for party in review["parties"] if party.casefold() not in title.casefold()]
    # An alternate spelling on a corroborating report is the issuer, not another party.
    aliases = {compact_entity_text(funding_value_issuer(row.item.title)) for row in cluster.items
               if row.item.metadata.get("_value_report_issuer")}
    return [name for name in _telegram_cluster_related_company_candidates(cluster)
            if (not aliases or compact_entity_text(name) not in aliases)
            and str(name).strip() not in _NOT_COMPANY_WORDS and not is_form_label(name)
            and not re.search(r"(?:위원회|특위|전환위)$", str(name).strip())]


def _telegram_cluster_related_company_candidates(cluster: IssueCluster) -> list[str]:
    if pending_acquisition(cluster.items):
        # Both parties identified by the filing are already in the title.
        return []
    if sale_package(cluster.items) or termination_evidence(cluster) or all(row.item.metadata.get("_mandatory_tender_policy") for row in cluster.items):
        return []
    if parties := _corroborated_cluster_parties(cluster):
        title = compact_entity_text(_cluster_primary_item(cluster).item.title)
        return [name for name in parties.values()
                if compact_entity_text(name) not in title
                and re.sub(r"^[A-Z]{2,4}(?=[가-힣])", "", name).casefold() not in title]
    if diligence_schedule(cluster.items):
        # The verified target and adviser are already in the schedule headline.
        return []
    with entity_identity_context(cluster.items):
        return _telegram_cluster_related_companies_with_entity_identity(cluster)


_NON_PARTY_TERMS = frozenset({"간접", "직접", "cb", "eb", "bw", "전환사채", "교환사채", "보통주", "금융", "it", "목적",
                              "광구", "가스전", "유전",
                              "노조", "노동조합", "사측", "회사측", "vc", "cvc", "벤처캐피털", "벤처캐피탈",
                              "기업형 벤처캐피탈", "기업형 벤처캐피털", "투자자", "투자사"})


def _bound_conversion_parties(cluster: IssueCluster) -> list[str] | None:
    if not cluster.key.startswith("event:leg:conversion|") or not all(
        r.item.metadata.get("_transaction_leg") == cluster.key for r in cluster.items
    ):
        return None
    # The dossier already binds the investor and issuer. A nearby instrument,
    # unrelated investment or holding vehicle is not another counterparty.
    return list(dict.fromkeys(name for r in cluster.items for role in ("investor", "target")
                              for name in (r.item.metadata.get("transaction_party_roles") or {}).get(role, [])))


def _telegram_cluster_related_companies_with_entity_identity(
    cluster: IssueCluster,
) -> list[str]:
    if source_bound_inquiry_parties(cluster):
        return []
    if any(minority_sale_proposal_adviser(row.item.title, row.item.raw_snippet) for row in cluster.items):
        # A proposal solicitation names interested parties, not a chosen
        # counterparty. Its bound adviser is already printed with that role.
        return []
    rejected_party_keys = {
        _company_alias_key(str(value))
        for member in cluster.items
        for value in member.item.metadata.get("_publication_rejected_parties", [])
    }
    withdrawal_keys = {bidder_withdrawal_event_key(item) for item in cluster.items}
    if len(withdrawal_keys) == 1 and next(iter(withdrawal_keys)).startswith("bidder-withdrawal:"):
        # Both the withdrawing bidder and target are explicit in the headline.
        # Other bidders/consortium background are not parties to this action.
        return []
    primary = _cluster_primary_item(cluster)
    stake = primary.item.metadata.get("_corroborated_stake_purchase") or {}
    if stake.get("buyer_report"):
        # The lead names the seller, buyer and ticker alias. Show only the
        # issuer's full legal name from its ticker declaration, once.
        issuer = stake.get("issuer")
        return [issuer] if issuer and issuer not in primary.item.title and _company_alias_key(issuer) not in rejected_party_keys else []
    primary_milestone_rank = _deal_milestone_rank(primary.item.title)
    primary_is_open_sale_reset = any(
        term in primary.item.title.lower()
        for term in ("공개매각", "공개 매각", "재입찰")
    )
    normalized_primary_title = re.sub(r"[^가-힣a-z0-9]", "", primary.item.title.lower())
    # A supporting headline can abbreviate the lead buyer to the first
    # syllable of each two-syllable word. Require its own excerpt to give
    # the full name, the same named target and a matching acquisition.
    buyer_pattern = r"^(?:\[[^]]+\]\s*)*([가-힣]{2,4})\s*[,，].{1,60}인수"
    lead = re.match(buyer_pattern, primary.item.title)
    short_buyer = lead[1][::2] if lead and len(lead[1]) == 4 else ""
    current_funding_investors = {
        name
        for item in cluster.items
        for name in explicit_funding_investors(item.item.title, item.item.raw_snippet)
    }
    normalized_funding_investors = {
        re.sub(r"[^가-힣a-z0-9]", "", name.lower())
        for name in current_funding_investors
    }
    title_aliases = {
        alias
        for token in TITLE_TOKEN_RE.findall(primary.item.title)
        if (alias := _company_alias_key(token))
    }
    if (parties := _bound_conversion_parties(cluster)) is not None:
        return [name for name in parties if _company_alias_key(name) not in title_aliases | rejected_party_keys
                and re.sub(r"[^가-힣a-z0-9]", "", name.lower()) not in normalized_primary_title]
    unit_parties = _cluster_bound_business_unit_parties(cluster)
    if unit_parties:
        # The unit, its products, and the owner's remaining businesses are not
        # companies. Preserve the locally evidenced roles instead of extracting
        # fresh company candidates from every supporting article.
        return [
            company for company in unit_parties
            if re.sub(r"[^가-힣a-z0-9]", "", company.lower()) not in normalized_primary_title
            and _company_alias_key(company) not in title_aliases
            and _company_alias_key(company) not in rejected_party_keys
        ]

    families: dict[str, list[str]] = defaultdict(list)
    supporting_items: dict[str, set[int]] = defaultdict(set)
    structured_aliases: set[str] = set()
    seller_aliases: set[str] = set()
    title_role_aliases: set[str] = set()
    title_role_ranks: dict[str, list[int]] = defaultdict(list)
    first_seen: dict[str, int] = {}
    people: set[str] = set()
    for member in cluster.items:
        succession = governance_succession_evidence(member.item.title, member.item.raw_snippet)
        people.update(_company_alias_key(str(succession.get(role) or ""))
                      for role in ("donor", "recipient") if succession.get(role))
        personal = personal_stake_transaction_parties(member.item.title, member.item.raw_snippet)
        if personal:
            people.add(_company_alias_key(personal[0]))
        people.update(_company_alias_key(name) for name in named_people(member.item.title + " " + member.item.raw_snippet))
        references = member.item.metadata.get("entity_refs") or []
        if isinstance(references, list):
            people.update(_company_alias_key(str(reference.get("name") or ""))
                          for reference in references if isinstance(reference, dict)
                          and reference.get("kind") == "person")
    position = 0
    for item_index, classified in enumerate(cluster.items):
        # A second transaction affected by the lead story has different
        # counterparties, even if a reporter mentions both in the headline.
        if (classified is not primary
                and re.search(r"불똥이?\s*튄|여파로\s*번진", classified.item.title)):
            continue
        structured_parties = classified.item.metadata.get("transaction_parties")
        if not isinstance(structured_parties, list):
            structured_parties = []
        structured_parties = list(structured_parties) + explicit_funding_investors(
            classified.item.title, classified.item.raw_snippet,
        )
        structured_keys = {
            alias
            for candidate in structured_parties
            if (alias := _company_alias_key(str(candidate)))
        }
        party_roles = classified.item.metadata.get("transaction_party_roles")
        if isinstance(party_roles, dict):
            raw_sellers = party_roles.get("seller") or []
            if isinstance(raw_sellers, str):
                raw_sellers = [raw_sellers]
            if isinstance(raw_sellers, list):
                seller_aliases.update(
                    alias
                    for candidate in raw_sellers
                    if (alias := _company_alias_key(str(candidate)))
                )
        candidates = explicit_funding_investors(classified.item.title, classified.item.raw_snippet)
        candidates.extend(extract_companies(classified.item))
        candidates.extend(str(candidate) for candidate in structured_parties)
        for candidate in candidates:
            company = clean_company_candidate(candidate)
            if company.casefold() in _NON_PARTY_TERMS:
                continue
            if (
                not company or not _looks_like_company_name(company)
                or not is_plausible_transaction_entity(
                    company, title=classified.item.title, snippet=classified.item.raw_snippet,
                )
            ):
                continue
            if (company == short_buyer and lead and lead[1] in classified.item.raw_snippet
                    and (other := re.match(buyer_pattern, classified.item.title)) and other[1] == company
                    and any(target != company and target in primary.item.title and target in classified.item.title
                            for target in classified.item.metadata.get("companies") or [])):
                continue
            # An alternate headline about the same buyer can describe
            # the asset only by industry, e.g. "美 공조기업 인수".
            if (lead and classified is not primary and company.endswith(("회사", "기업", "업체"))
                    and company not in classified.item.raw_snippet and company not in structured_parties
                    and (other := re.match(buyer_pattern, classified.item.title)) and other[1] == lead[1]
                    and re.search(r"(?:[美日英中獨]|미국|일본|영국|중국|독일)\s*.{0,18}" + re.escape(company),
                                  classified.item.title)):
                continue
            alias = _company_alias_key(company)
            if alias in people or alias in rejected_party_keys:
                continue
            normalized_company = re.sub(r"[^가-힣a-z0-9]", "", company.lower())
            # Headlines may shorten a participating subsidiary to its group.
            # Preserve the explicitly named investor for display only; never
            # turn the group and its subsidiary into a global entity alias.
            if (
                normalized_company not in normalized_funding_investors
                and any(name.startswith(normalized_company) for name in normalized_funding_investors)
            ):
                continue
            if (
                not alias
                or normalized_company in normalized_primary_title
                or alias in title_aliases
                or _is_joined_party_label(company, cluster)
                or (
                    alias in seller_aliases
                    and _looks_like_unlabeled_korean_person(company)
                )
            ):
                continue
            first_seen.setdefault(alias, position)
            position += 1
            families[alias].append(company)
            supporting_items[alias].add(item_index)
            if alias in structured_keys:
                structured_aliases.add(alias)
            if _has_company_title_role_evidence(classified.item.title, company):
                if (
                    primary_is_open_sale_reset
                    and not _same_cluster_item(classified, primary)
                    and any(
                        term in classified.item.title.lower()
                        for term in (
                            "단독협상",
                            "협상 결렬",
                            "우선협상",
                            "우협",
                        )
                    )
                    and not any(
                        term in classified.item.title.lower()
                        for term in (
                            "공개매각 참여",
                            "입찰 참여",
                            "인수 검토",
                            "인수전 참여",
                        )
                    )
                ):
                    # A failed exclusive bidder is context for why the sale
                    # reopened, not a current buyer or generic related party.
                    continue
                if (
                    not _same_cluster_item(classified, primary)
                    and classified.deal_status == "failed"
                    and primary.deal_status != "failed"
                ):
                    continue
                title_role_aliases.add(alias)
                title_role_ranks[alias].append(
                    _deal_milestone_rank(classified.item.title)
                )

    ranked: list[tuple[int, int, str]] = []
    for alias, values in families.items():
        # A corporate-looking name found only in a snippet may be a past
        # bidder, comparison case, lender, or portfolio company.  Display it
        # only when a structured disclosure identifies it as a transaction
        # party or a current cluster headline gives it an explicit deal role.
        if not (
            alias in structured_aliases
            or (
                alias in title_role_aliases
                and max(title_role_ranks[alias], default=0)
                >= primary_milestone_rank
            )
        ):
            continue
        unique_values = list(dict.fromkeys(values))
        representative = max(unique_values, key=_related_company_name_score)
        ranked.append((-len(supporting_items[alias]), first_seen[alias], representative))
    ranked.sort()
    # 12/01 "관련 회사: 공구우먼" on 롯데관광개발–나인앤컴퍼니: "나인앤컴퍼니(옛
    # 공구우먼)" and "'공구우먼'으로 알려진 나인앤컴퍼니" name the same company.
    former_names = set()
    for row in cluster.items:
        text = f"{row.item.title} {row.item.raw_snippet}"
        former_names.update(_company_alias_key(match[1]) for match in re.finditer(
            r"[가-힣A-Za-z0-9&]{2,30}\s*\(\s*(?:옛|구|舊)\s*([가-힣A-Za-z0-9&]{2,30})\s*\)", text))
        former_names.update(_company_alias_key(match[1]) for match in re.finditer(
            r"['‘\"“]([가-힣A-Za-z0-9&]{2,30})['’\"”]\s*(?:으)?로\s*알려진\s*[가-힣A-Za-z0-9&]{2,30}", text))
    return [representative for _, _, representative in ranked[:TELEGRAM_RELATED_COMPANY_LIMIT]
            if _company_alias_key(representative) not in former_names]


def _related_company_name_score(value: str) -> tuple[bool, int]:
    return bool(TELEGRAM_COMPANY_HINT_RE.search(value)), len(value)


def _has_company_title_role_evidence(title: str, company: str) -> bool:
    normalized_title = re.sub(r"\s+", " ", title)
    escaped_company = re.escape(company)
    # "A 인수…B의 1.8배" and "B 인수 10년 만에" compare another deal.
    normalized_title = re.sub(
        rf"{escaped_company}(?=\s*(?:의\s*[\d.]+\s*배|넘(?:어|은)|인수\s*\d+\s*년\s*만))",
        "", normalized_title,
    )
    transaction = (
        r"(?:인수|매각|합병|투자|지분|공개매수|우선협상|본입찰|"
        r"예비입찰|주식양수도|자금조달|투자유치)"
    )
    return bool(
        re.search(
            rf"(?:{escaped_company}.{{0,20}}{transaction}|"
            rf"{transaction}.{{0,20}}{escaped_company})",
            normalized_title,
            flags=re.IGNORECASE,
        )
    )


def _deal_milestone_rank(title: str) -> int:
    """Rank current deal milestones so obsolete bidder context stays hidden."""

    lowered = str(title or "").lower()
    if is_fund_closing_context(lowered):
        return 25
    ranked_terms = (
        (90, ("무산", "불발", "철회", "취소", "결렬", "거래 중단")),
        (80, ("인수 완료", "합병 완료", "매각 완료", "거래 종결", "잔금 완납", "클로징")),
        (70, ("본계약", "인수 계약", "매각 계약", "주식양수도계약")),
        (60, ("우선협상대상자", "우선협상", "우협")),
        (50, ("본입찰",)),
        (40, ("실사 착수", "실사 돌입", "본실사")),
        (30, ("예비입찰", "숏리스트")),
        (
            20,
            (
                "인수 추진",
                "매각 추진",
                "합병 추진",
                "인수 검토",
                "매각 검토",
                "인수전",
                "참전",
                "새주인 후보",
                "새 주인 후보",
                "공개매수",
                "지분 투자",
                "지분투자",
            ),
        ),
    )
    for rank, terms in ranked_terms:
        if any(term in lowered for term in terms):
            return rank
    return 10


def _company_alias_key(value: str) -> str:
    raw = str(value).strip()
    normalized = canonical_company_name(raw) or re.sub(r"[^가-힣a-z0-9&]", "", raw.lower())
    normalized = normalized.replace("상호저축은행", "저축은행")
    special_aliases = {
        "맥쿼리": "맥쿼리",
        "맥쿼리운용": "맥쿼리",
        "맥쿼리자산운용": "맥쿼리",
        "맥쿼리pe": "맥쿼리",
        "맥쿼리pef": "맥쿼리",
        "얼라인": "얼라인",
        "얼라인파트너스": "얼라인",
        "mbk": "mbk",
        "mbkpe": "mbk",
        "mbkpef": "mbk",
        "mbk파트너스": "mbk",
        "현대운용": "현대운용",
        "현대자산운용": "현대운용",
    }
    if normalized in special_aliases:
        return special_aliases[normalized]
    if re.search(r"(?:\s|[가-힣])PEF?$", raw):
        normalized = re.sub(r"pef?$", "", normalized)
    return normalized


def _looks_like_company_name(value: str) -> bool:
    name = clean_company_candidate(value)
    if not name:
        return False
    lowered = name.lower()
    if len(name) < 2 or len(name) > 50:
        return False
    if lowered in {token.lower() for token in TELEGRAM_COMPANY_NOISE_TOKENS}:
        return False
    if any(token in lowered.split() for token in {"관계자", "금리", "경향", "전망", "기자", "기사", "보도"}):
        return False
    if re.search(
        r"(?:선정하고|선정했다|밝혔다|참여했다|병행해|투자해|대표로|법령상|"
        r"본격적인|단순한|잇달아)$",
        name,
    ):
        return False
    if re.search(
        r"^[가-힣]+(?:했다|됐다|있다|없다|전했다|설명했다|강조했다)[.!?]",
        name,
    ):
        return False
    if re.fullmatch(r"[\d\s.,%+\-]+", name):
        return False
    if re.fullmatch(r"\d+(?:분기|년|월|일|명|건|개|곳|%|(?:개)?(?:점|점포|매장|사업장))", name):
        return False
    if re.search(
        r"(?:만으로도|하면서도|이후에도|부터|까지|으로도|로도|와도|과도|들이|들도|했다|한다)$",
        name,
    ):
        return False
    if len(name) >= 4 and re.search(r"(?:은|는|이|가|을|를|와|과|에|로)$", name):
        return False
    if TELEGRAM_COMPANY_HINT_RE.search(name):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9&.\-]{1,19}(?:\s+[A-Z][A-Z0-9&.\-]{1,19}){0,2}", name):
        return True
    return bool(re.fullmatch(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9&+._\-]{1,39}", name))


def _telegram_company_has_verified_shape(value: str) -> bool:
    name = clean_company_candidate(value)
    if not name:
        return False
    if TELEGRAM_COMPANY_HINT_RE.search(name):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9&.\-]{1,19}(?:\s+[A-Z][A-Z0-9&.\-]{1,19}){0,2}", name):
        return True
    return _company_alias_key(name) in {"맥쿼리", "얼라인", "mbk", "현대운용"}


def _is_joined_party_label(value: str, cluster: IssueCluster) -> bool:
    parts = [
        re.sub(r"[^가-힣a-z0-9]", "", part.lower())
        for part in re.split(r"[-–—/]", value)
        if part.strip()
    ]
    if len(parts) < 2 or any(len(part) < 2 for part in parts):
        return False
    cluster_text = " ".join(item.item.title for item in cluster.items).lower()
    normalized_cluster_text = re.sub(r"[^가-힣a-z0-9]", "", cluster_text)
    return all(part in normalized_cluster_text for part in parts)


def _looks_like_unlabeled_korean_person(value: str) -> bool:
    name = clean_company_candidate(value)
    return bool(
        re.fullmatch(r"[가-힣]{2,4}", name)
        and not _telegram_company_has_verified_shape(name)
    )


def _telegram_primary_source_type(item: ClassifiedItem) -> str:
    if item.item.origin == "dart":
        return "공시"
    return ""


def _is_dart_correction_title(title: str) -> bool:
    return bool(
        re.search(
            r"\[(?:기재|첨부|일괄)?정정\]",
            title,
        )
    )


_LEADING_CORNER_TAGS = (
    r"^(?:\[(?:분석|이슈|해설|기획|초점\+?|인터뷰|종합|기업\s*리포트|HIT알공|장외시황|K유니콘\s*리포트|마켓인|"
    r"더벨|글로벌\s*바이오워치|시그널|더시그널|fn마켓워치|M&A복덕방|이슈\s*분석|딜\s*분석|"
    # 12/09 corner and update markers: "[2보] 삼성전자, …", "[종목 브리핑]",
    # "[Company Watch]", "[과기원NOW]".
    r"\d+보|종합\d*보?|종목\s*브리핑|Company\s*Watch|과기원\s*NOW)\]\s*)+"
)


def _telegram_display_title(value: str, *, source_url: str = "") -> str:
    title = re.sub(r"[\ufeff\u200b\u2060]", "", str(value or ""))
    title = re.sub(r"\s+", " ", title).strip()
    # Keep the source intact in the audit. A mixed headline can name two
    # independent sales; the card describes the first, bound transaction.
    title = headline_primary_transaction_clause(title)
    title = complete_headline_prefix(title, source_url=source_url) or title
    # A complete quoted headline can be followed by a clipped known series
    # tag. Remove that tag only; substantive/unknown brackets remain intact.
    title = re.sub(r"\s+\[TD취재기[^\]\[]*(?:\.{2,}|…|⋯)\s*$", "", title)
    # Providers sometimes stack two truncation markers. Retain one marker so
    # this cleanup never pretends that a truncated sentence was recovered.
    title = re.sub(r"(?:…|⋯)(?:\s*\.{2,})+\s*$", "…", title)
    # A publisher's HTML title can append branding after the actual headline.
    # Remove only known trailing brands, never a substantive subtitle.
    title = re.sub(
        r"\s*(?:[|｜]|\s[-–—])\s*(?:서울경제|한국경제|매일경제|조선비즈|연합뉴스|머니투데이|이데일리|뉴스핌|뉴시스|메디컬투데이|뉴스워커|투어코리아|데일리환경|ㅍㅍㅅㅅ(?:\s+PPSS)?)\s*$",
        "", title,
    )
    # Correct an observed publisher typo only in the presentation layer; the
    # source title remains intact in JSON and the linked article.
    title = re.sub(r"(?<=인수)\s+안냐(?=[,，\s])", " 아냐", title)
    if (urlsplit(source_url).hostname or "") != "dart.fss.or.kr":
        # A bracket after the headline is the outlet's corner or update
        # marker ("[시그널]", "[fn마켓워치]", "(종합2보)"), not part of the
        # story. Leading brackets are removed only for known corner names so
        # topical labels such as "[2026 국감]" or "[이나인페이 IPO]" remain.
        stripped = re.sub(r"(?:\s*(?:\[[^\[\]]{1,20}\]|[(（](?:종합\d*보?|\d보)[)）]))+\s*$", "", title)
        stripped = re.sub(_LEADING_CORNER_TAGS, "", stripped, flags=re.IGNORECASE)
        title = stripped.strip() or title
    # Publisher/editorial badges duplicate our own status label.  Preserve
    # topical brackets such as "[우버 배민 인수]" and roundup labels.
    return re.sub(r"^(?:(?:\[(?:단독|속보|invest|더벨|IB탈탈털기)\]|\(단독\))\s*)+", "", title, flags=re.IGNORECASE)


def _compact_telegram_spacing(value: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", value.strip()) + "\n"


def _telegram_link(url: str, label: str) -> str:
    safe_url = _safe_telegram_url(url)
    safe_label = _tg(label)
    if not safe_url:
        return safe_label
    return f'<a href="{html.escape(safe_url, quote=True)}">{safe_label}</a>'


def _safe_telegram_url(url: str) -> str:
    candidate = str(url or "").strip()
    if not candidate or len(candidate) > TELEGRAM_MAX_LINK_URL_LENGTH:
        return ""
    if any(character.isspace() or ord(character) < 32 for character in candidate):
        return ""
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    return candidate


def _sports_acquisition_approval_pending(item: ClassifiedItem) -> bool:
    title = str(item.item.title or "").lower()
    if not (
        any(
            term in title
            for term in ("nba", "nfl", "mlb", "nhl", "레이커스", "스포츠구단")
        )
        and "인수" in title
        and item.deal_status in {"announced", "signed"}
    ):
        return False
    evidence = current_event_evidence_text(item.item).lower()
    return bool(
        re.search(
            r"(?:이사회|리그|구단주|당국|규제).{0,14}(?:승인|동의)"
            r"|(?:승인|동의).{0,14}(?:대기|필요|남아|조건|받아야|거쳐야)",
            evidence,
            flags=re.IGNORECASE,
        )
    )


def _presentation_evidence_item(row: ClassifiedItem):
    # Evidence selection in taxonomy refreshes event_evidence_snippet. A
    # display label must not change the evidence used by later formats or
    # the event ID already selected for the delivery ledger.
    return replace(row.item, metadata=dict(row.item.metadata))


def _transaction_status_label(item: ClassifiedItem) -> str:
    if item.deal_status == STATUS_REGULATORY_APPROVED:
        return _regulatory_status_label(item)
    item = replace(item, item=_presentation_evidence_item(item))
    title = item.item.title.lower()
    if bidder_withdrawal_event_key(item):
        return "인수 참여 철회"
    if item.deal_status == "completed" and merger_closing_clause(item.item):
        return "거래 종결"
    if has_partial_transaction_completion(item.item):
        return "일부 거래 완료·잔여 거래 예정"
    if item.item.origin == "dart":
        text = f"{item.item.title} {item.item.raw_snippet}".lower()
    else:
        # Public status badges must be supported by the current headline.
        # Search snippets can recap another company's bid stage and previously
        # turned a generic sale article into a false ``본입찰`` update.
        text = current_event_evidence_text(item.item).lower()
    if _sports_acquisition_approval_pending(item):
        return "인수 합의·승인 대기"
    if (
        re.search(r"(?:매각|인수|합병|경영권|지분|공개매수)", title)
        and re.search(
            r"(?:(?:계약\s*(?:기간|기한|종료일)).{0,24}"
            r"(?:연기|미뤄|지연|순연|연장|재협의|재협상)|"
            r"(?:계약|본계약|협상).{0,24}(?:재협의|재협상))",
            title,
        )
        and not re.search(
            r"(?:인수금융|대출|차입).{0,18}(?:계약\s*(?:기간|기한)|만기)"
            r".{0,12}(?:연장|연기|지연)",
            title,
        )
    ):
        # ``인수 계약기간 연장`` contains the substring ``인수 계약`` but
        # reports a current timetable change, not a newly signed SPA.
        return "거래 일정 연기"
    if re.search(r"인수\s*협상", title):
        return "인수 협상"
    if item.item.origin == "dart" and any(
        term in title for term in ("영업양수결정", "사업양수결정")
    ):
        return "사업 양수"
    if item.item.origin == "dart" and any(
        term in title for term in ("영업양도결정", "사업양도결정")
    ):
        return "사업 양도"
    if item.item.origin == "dart" and (
        "소규모합병" in title
        and any(term in title for term in ("승인", "이사회 결의", "주주총회 갈음"))
    ):
        return "소규모합병 승인"
    if item.item.origin == "dart" and "효력발생안내" in title:
        return "절차 진행"
    if is_fund_closing_context(item.item.title):
        if "인수" in title and any(term in title for term in ("투입", "활용", "재원")):
            return "인수 재원 확보"
        return "펀드 결성"
    if any(term in title for term in ("정정신고서제출요구", "정정명령부과")):
        return "보완 요구"
    if item.item.origin == "dart" and any(
        term in title for term in ("[기재정정]", "[첨부정정]", "[정정]")
    ):
        return "정정 공시"
    if "거래 소송 판결" in item.tags:
        return "소송 판결"
    if (
        effective_story_role(item) == ROLE_REACTION
        and item.deal_status != "failed"
    ):
        return "매각 반대" if "매각" in title else "거래 반대"
    if (
        re.search(
            r"(?:합병|인수|매각|거래|공개매수).{0,12}(?:무효소송|취소소송|가처분|소송)",
            title,
        )
        and any(
            term in title
            for term in ("기각", "인용", "각하", "판결", "선고", "승소", "패소")
        )
    ):
        return "소송 판결"
    if item.deal_status == "unconfirmed" or any(
        term in title
        for term in (
            "확정된 것 없다",
            "확정된 바 없다",
            "확정된 바 없어",
            "확정된 사항 없다",
            "확정된 사항 없어",
            "결정된 것 없다",
            "결정된 바 없다",
            "결정된 바 없어",
            "결정된 사항 없다",
            "결정된 사항 없어",
            "구체적으로 정해진 바 없다",
            "정해진 바 없다",
        )
    ):
        if "매각" in title:
            return "매각 검토·미확정"
        if "인수" in title:
            return "인수 검토·미확정"
        if "합병" in title:
            return "합병 검토·미확정"
        return "거래 검토·미확정"
    cancellation_denial = bool(
        re.search(
            r"(?:거래|계약)\s*(?:취소|철회|중단)\s*"
            r"(?:(?:설|보도|주장)\s*)?(?:은|는|이|가|을|를)?\s*"
            r"(?:부인|사실무근|사실이\s*아니|아니라고)",
            title,
        )
    )
    if item.deal_status == "denied" or cancellation_denial or any(
        term in title
        for term in (
            "금시초문",
            "사실무근",
            "추진 없다",
            "계획 없다",
            "검토하지 않는다",
            "검토한 바 없다",
            "논의한 바 없다",
            "사실이 아니다",
            "인수설 부인",
            "매각설 부인",
            "합병설 부인",
        )
    ):
        if "인수" in title:
            return "인수설 부인"
        if "매각" in title:
            return "매각설 부인"
        if "합병" in title:
            return "합병설 부인"
        return "거래설 부인"
    # A dated delay is the current observable fact even when the article asks
    # whether the deal may collapse.  Surface that fact before the generic
    # review/rumor badge.
    if (
        "매각" in title
        and re.search(r"(?:중도금|잔금|대금).{0,18}(?:연기|미뤄|지연)", title)
    ):
        return "대금 지급 연기"
    if (
        "매각" in title
        and re.search(r"(?:지분\s*)?거래일.{0,18}(?:연기|미뤄|지연)", title)
    ):
        return "거래 일정 연기"
    if re.search(
        r"(?:매각.{0,14}(?:일정|기한).{0,12}(?:연기|미뤄|순연)|"
        r"(?:일정|기한).{0,12}(?:연기|미뤄|순연).{0,14}매각)",
        title,
    ):
        return "매각 일정 연기"
    if (
        re.search(r"(?:매각|인수|합병|경영권|지분|공개매수)", title)
        and re.search(
            r"(?:임시주총|임시주주총회|주주총회|주총|거래일|본계약|협상|"
            r"일정|기한|중도금|잔금|대금).{0,24}(?:연기|미뤄|지연|순연)",
            title,
        )
    ):
        return "거래 일정 연기"
    if item.deal_status == "rumor":
        return "관측"
    if "인수 전략 유지" in title:
        return "인수 추진"
    if "매각 전략 유지" in title:
        return "매각 추진"
    if item.deal_status == "review":
        if "매각" in title:
            return "매각 검토"
        if "인수" in title:
            return "인수 검토"
        if "합병" in title:
            return "합병 검토"
        return "거래 검토"
    if any(term in title for term in ("공개매각", "공개 매각", "공개 m&a")):
        rehabilitation_context = any(
            term in text
            for term in (
                "회생",
                "법원",
                "파산",
                "스토킹호스",
            )
        )
        if rehabilitation_context:
            return "회생매각"
        if any(
            term in title
            for term in (
                "전환",
                "판 바꾼",
                "판을 바꾼",
                "단독협상 결렬",
                "협상 결렬",
                "재입찰",
            )
        ):
            return "공개매각 전환"
        return "공개매각"
    if "우선협상대상자 지정기간" in title and "연장" in title:
        return "우협 선정기한 연장"
    if any(term in title for term in ("우선협상대상자", "우협")) and any(
        term in title for term in ("선정", "낙점", "뽑혀")
    ):
        return "우선협상대상자 선정"
    if (
        item.deal_status == "process"
        and "우선협상대상자 선정" in item.tags
    ):
        return "우선협상대상자 선정"
    if "협상" in title and any(
        term in title for term in ("연장", "재연장", "지연", "연기")
    ):
        return "협상 연장"
    if re.search(
        r"(?:본계약|계약\s*체결).{0,20}"
        r"(?:안갯속|불확실|불투명|난항|지연|연기|미정)",
        title,
    ):
        return "계약 불확실"
    preparation = re.search(
        r"(?P<action>인수|매각).{0,12}(?:채비|준비)",
        title,
    )
    if preparation:
        return f"{preparation.group('action')} 준비"
    if item.deal_status == "signed" and re.search(
        r"(?:계약\s*체결|본계약|spa\s*체결|인수\s*계약|매매\s*계약|"
        r"주식양수도계약)",
        title,
        flags=re.IGNORECASE,
    ):
        return "계약 체결"
    if item.control_effect == "internal_reorganization":
        return "그룹 내부 합병" if "합병" in title else "그룹 내부 재편"
    if "매각" in title and any(
        term in title for term in ("저울질", "매각 검토", "매각을 검토")
    ):
        return "매각 검토"
    if "매각설" in title and not any(
        term in title for term in ("추진", "본입찰", "예비입찰", "우선협상")
    ):
        return "매각설"
    if "인수" in title and "밑그림" in title:
        return "인수 검토"
    if "법원" in title and any(term in title for term in ["급제동", "절차 중단", "일시 중단"]):
        return "법원 일시중단"
    if "매각" in title and "수순" in title:
        return "매각 추진"
    if "매각" in title and any(
        term in title for term in ("다시 속도", "속도 낸", "속도낸", "절차 재개")
    ):
        return "매각 추진"
    if (
        item.deal_status == "announced"
        and effective_geography(item) == GEO_FOREIGN
    ):
        if "인수" in title:
            return "인수 보도"
        if "매각" in title:
            return "매각 보도"
        if "합병" in title:
            return "합병 보도"
    status_terms = [
        ("무산·철회", ["무산", "불발", "철회", "취소", "결렬", "중단", "몰취"]),
        (
            "거래 종결",
            [
                "인수 완료",
                "거래 종결",
                "잔금 완납",
                "대금 완납",
                "클로징",
                "합병등종료보고서",
                "자산양수도종료보고서",
                "종료보고서",
            ],
        ),
        ("계약 체결", ["본계약", "spa 체결", "인수 계약", "주식양수도계약"]),
        ("공개매수", ["공개매수"]),
        ("우선협상", ["우선협상대상자", "우협"]),
        ("본입찰", ["본입찰"]),
        ("예비입찰", ["예비입찰"]),
        ("실사", ["실사 착수", "실사 돌입", "본실사"]),
        ("매각 MOU", ["매각 mou", "매각 양해각서"]),
        ("스토킹호스 매각", ["스토킹호스"]),
        ("매각 추진", ["매각 추진"]),
        ("인수 추진", ["인수 추진", "인수 검토", "인수전"]),
        ("합병 결정", ["합병 결정", "회사합병결정", "흡수합병"]),
        ("경영권 양수도", ["최대주주변경을수반", "경영권 양수도"]),
        ("지분 인수", ["지분 전량 인수", "타법인주식및출자증권양수", "타법인 주식 및 출자증권 양수", "타법인주식및출자증권취득", "타법인 주식 및 출자증권 취득"]),
        ("지분 매각", ["지분 전량 매각", "타법인주식및출자증권양도", "타법인 주식 및 출자증권 양도", "타법인주식및출자증권처분", "타법인 주식 및 출자증권 처분"]),
    ]
    tentative_milestone = is_tentative_transaction_milestone(
        item.item.title
    )
    tentative_labels = {
        "거래 종결",
        "계약 체결",
        "합병 결정",
        "경영권 양수도",
    }
    for label, terms in status_terms:
        # The classifier has already separated the current event from
        # historical context in the same headline.  Do not let a background
        # word such as ``렌탈 매각 무산`` contradict a structured process or
        # completed status for the actual card.
        if label == "무산·철회" and item.deal_status not in {
            "",
            "unknown",
            "failed",
        }:
            continue
        if tentative_milestone and label in tentative_labels:
            continue
        if any(term in title for term in terms):
            return label
    # The headline is the authoritative description of the current event.
    # Only after every explicit headline milestone has been considered may a
    # trusted snippet supply a more specific stake-acquisition label. This
    # prevents a current tender-offer follow-up from inheriting an older
    # ``지분 50%를 인수`` phrase copied into the search summary.
    if re.search(
        r"지분(?:을|\s)*(?:약\s*)?\d+(?:\.\d+)?%?(?:를|을)?\s*인수",
        text,
    ):
        return "지분 인수"
    if item.item.origin == "dart":
        for label, terms in status_terms:
            if label == "무산·철회" and item.deal_status not in {
                "",
                "unknown",
                "failed",
            }:
                continue
            if tentative_milestone and label in tentative_labels:
                continue
            if any(term in text for term in terms):
                return label
    if item.stage == "딜 무산/후속":
        return "무산·철회"
    if item.stage == "진행 중 딜/매각설":
        return "진행 중"
    return "확정"


def _rumor_transaction_context_label(item: ClassifiedItem) -> str:
    """Describe the transaction scenario without presenting it as a fact."""

    title = item.item.title.lower()
    compact = re.sub(r"\s+", "", title)
    if any(
        term in compact
        for term in (
            "매각이냐유지냐",
            "유지냐매각이냐",
            "처분이냐보유냐",
            "보유냐처분이냐",
            "팔까말까",
        )
    ):
        return "지분 향방 관측" if "지분" in title else "거래 향방 관측"
    if "본입찰" in title:
        if "불참" in title:
            return "본입찰 불참 가능성"
        if "참여" in title:
            return "본입찰 참여 가능성"
        return "본입찰 가능성"
    if "예비입찰" in title:
        if "불참" in title:
            return "예비입찰 불참 가능성"
        if "참여" in title:
            return "예비입찰 참여 가능성"
        return "예비입찰 가능성"
    if any(term in title for term in ("우선협상대상자", "우협")):
        return "우선협상 가능성"
    if "실사" in title and any(term in title for term in ("착수", "돌입")):
        return "실사 착수 가능성"
    if "공개매수" in title:
        return "공개매수 가능성"
    if "경영권" in title and "인수" in title:
        return "경영권 인수 가능성"
    if "경영권" in title and "매각" in title:
        return "경영권 매각 가능성"
    if "지분" in title and "매각" in title:
        return "지분 매각 가능성"
    if "지분" in title and any(term in title for term in ("인수", "취득", "매입")):
        return "지분 인수 가능성"
    if "합병" in title:
        return "합병 가능성"
    if "매각" in title:
        return "매각 가능성"
    if "인수" in title:
        return "인수 가능성"
    return "거래 가능성"


def _display_section(item: ClassifiedItem) -> str:
    return display_section(item)


def _is_cross_border_item(item: ClassifiedItem) -> bool:
    return effective_geography(item) in {
        GEO_INBOUND,
        GEO_OUTBOUND,
        GEO_CROSS_BORDER,
        GEO_FOREIGN,
    }


def _contains_any(text: str, terms: set[str]) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in terms)


def _has_cross_border_transaction(text: str) -> bool:
    if re.search(r"인수(?!단|위|위원)", text):
        return True
    return _contains_any(text, CROSS_BORDER_TRANSACTION_TERMS - {"인수"})


def _item_to_dict(item: ClassifiedItem) -> dict[str, object]:
    issue = issue_debug(item)
    geography_parties = validated_geography_parties(item.item)
    geography_subjects = validated_geography_subjects(item.item)
    geography_evidence = {}
    if geography_parties or geography_subjects:
        raw_evidence = item.item.metadata.get("geography_evidence", {})
        fields = (
            "role", "name", "canonical_name", "country", "source_url", "checked_at",
            "relationship", "verification_method", "evidence_text",
            "relationship_source_url", "relationship_verification_method",
            "registry", "registry_id", "registered_address", "address_country", "registry_status", "entity_status",
        )
        geography_evidence = {"geography_evidence": {
            "schema_version": 1,
            "as_of": raw_evidence.get("as_of"),
            "parties": [{field: row[field] for field in fields if field in row}
                        for row in geography_parties],
        }}
        if geography_subjects:
            geography_evidence["geography_evidence"]["subjects"] = [dict(row) for row in geography_subjects]
    return {
        "article_id": _article_id(item),
        "title": item.item.title,
        "summary": item.summary,
        "url": item.item.url,
        "source": item.item.source,
        "published_at": item.item.published_at.isoformat() if item.item.published_at else None,
        "published_at_kst": item.item.published_at.astimezone(KST).isoformat() if item.item.published_at else None,
        "origin": item.item.origin,
        "companies": _companies(item).split(", ") if _companies(item) else [],
        "display_section": _display_section(item),
        "stage": item.stage,
        "event_type": effective_event_type(item),
        "deal_status": item.deal_status,
        "control_effect": item.control_effect,
        "investor_type": item.investor_type,
        "geography": effective_geography(item),
        **geography_evidence,
        **({"corporate_equity_review": dict(review)} if (review := item.item.metadata.get("corporate_equity_review")) else {}),
        **({"asset_location": asset} if (asset := transaction_asset_location(item.item)) else {}),
        "story_role": effective_story_role(item),
        "sector": item.sector,
        "confidence": item.confidence,
        "score": item.score,
        "needs_review": item.needs_review,
        "tags": item.tags,
        "issue_key": issue["key"],
        "issue_action": issue["action"],
        "issue_aliases": issue["aliases"],
        "canonical_entities": issue["canonical_entities"],
        "entity_ids": issue["entity_ids"],
        "official_entity_ids": issue["official_entity_ids"],
        **({"company_display_names": names} if (names := disclosure_names(item.item)) else {}),
    }


def _cluster_to_dict(
    cluster: IssueCluster,
    *,
    briefing: Briefing,
    is_top: bool = False,
) -> dict[str, object]:
    with entity_identity_context(cluster.items):
        return _cluster_to_dict_with_entity_identity(
            cluster,
            briefing=briefing,
            is_top=is_top,
        )


def _cluster_to_dict_with_entity_identity(
    cluster: IssueCluster,
    *,
    briefing: Briefing,
    is_top: bool = False,
) -> dict[str, object]:
    primary = _cluster_primary_item(cluster)
    editorial = _cluster_editorial_item(cluster)
    event_id = history_event_id(cluster)
    editorial_issue = issue_debug(editorial)
    presentation = _telegram_cluster_presentation_kwargs(cluster)
    presentation["title"] = presentation.pop("title_override")
    supplements = _telegram_supplement_entries(primary, **presentation)
    display_title = presentation["title"] or _telegram_display_title(primary.item.title, source_url=primary.item.url)
    pending = pending_acquisition(cluster.items)
    rollover = rollover_followup_title(primary.item)
    return {
        "event_id": event_id,
        "representative_article_id": _article_id(primary),
        "classification_article_id": _article_id(editorial),
        "article_ids": [_article_id(item) for item in cluster.items],
        "article_count": len(cluster.items),
        "title": display_title,
        "title_presentation": {
            "source_title": primary.item.title,
            "display_title": display_title,
            "changes": (["sale_package"] if sale_package(cluster.items) else
                        ["seller_rollover_update"] if rollover else
                        ["confirmed_termination"] if termination_evidence(cluster) else
                        ["approved_pending_transfer"] if pending else
                        ["financing_options"] if presentation["title"] and primary.item.metadata.get("corporate_equity_review") else
                        ["voting_cap_terms"] if presentation["title"] and primary.item.metadata.get("voting_cap_subscription_evidence") else
                        ["diligence_schedule"] if diligence_schedule(cluster.items) else
                        ["exchange_signed"] if primary.item.metadata.get("_exchange_update", {}).get("fact") == "status:exchange-signed" else
                        ["exchange_schedule_change"] if primary.item.metadata.get("_exchange_update") else
                        ["filing_presentation"] if presentation["title"] and primary.item.origin == "dart" else
                        ["complete_source_clause"] if presentation["title"] and _confirmed_funding_prefix(primary) == display_title else
                        ["funding_amount_uncertainty"] if presentation["title"] else
                        ["complete_source_clause"] if complete_headline_prefix(primary.item.title, source_url=primary.item.url) else
                        ["primary_event_clause"] if headline_primary_transaction_clause(primary.item.title) != primary.item.title else
                        ["display_cleanup"] if display_title != primary.item.title else []),
        },
        "funding_amount_review": funding_amount_review(cluster),
        "summary": display_title if pending or rollover or termination_evidence(cluster) or sale_package(cluster.items) else primary.summary,
        **({"sale_package": package} if (package := sale_package(cluster.items)) else {}),
        **({"tender_result_evidence": filing.metadata["tender_result_evidence"]}
           if (filing := result_for_items(cluster.items)) and filing.metadata.get("tender_result_evidence") else {}),
        "display_metadata": (
            [label for label, _facts in supplements]
            + ([_subsidiary_caption(via)] if (via := _subsidiary_purchase(cluster)) else [])
            + ([market_label] if (market_label := _public_market_label(cluster)) else [])
        ),
        "display_section": _cluster_display_section(cluster),
        "public_section": _telegram_public_section(cluster),
        **({"prior_inquiry_report": primary.item.metadata["_prior_inquiry_report"]}
           if primary.item.metadata.get("_prior_inquiry_report") else {}),
        **({"verified_transaction_filing": filing} if (filing := supporting_transaction_filing(cluster)) else {}),
        "target_market": primary.item.metadata.get("_publication_target_market"),
        "stage": "거래 후속" if rollover else editorial.stage,
        "event_type": effective_event_type(editorial),
        "deal_status": "unknown" if rollover else editorial.deal_status,
        "control_effect": editorial.control_effect,
        "investor_type": editorial.investor_type,
        "geography": _cluster_geography(cluster),
        "public_geography": public_cluster_geography(cluster),
        "story_role": "status_update" if rollover else effective_story_role(editorial),
        "sector": editorial.sector,
        "issue_action": editorial_issue["action"],
        "transaction_parties": _cluster_transaction_parties(cluster),
        "related_companies": _telegram_cluster_related_companies(cluster),
        "status": briefing.event_statuses.get(event_id, "observed"),
        "material_facts": briefing.event_facts.get(event_id, []),
        "is_top": is_top,
        "source_links": [
            {
                "article_id": _article_id(item),
                "title": item.item.title,
                "url": item.item.url,
                "source": item.item.source,
                "origin": item.item.origin,
            }
            for item in cluster.items
        ],
    }


def _article_id(item: ClassifiedItem) -> str:
    anchor = canonical_article_url(item.item.url)
    if not anchor:
        anchor = re.sub(r"\s+", " ", item.item.title).strip().lower()
    digest = hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:24]
    return f"article:{digest}"


def _cluster_transaction_parties(cluster: IssueCluster) -> list[str]:
    # An attributed protest does not make the speaker a merger party.
    if cluster.items and all(merger_withdrawal_demand(r.item.title, r.item.raw_snippet) for r in cluster.items):
        pair = re.fullmatch(r"event:deal:([^|:]+은행)\|([^|:]+은행)\|merger", history_event_id(cluster))
        if pair:
            return list(pair.groups())
    # Preflight wraps the original issue key in the history namespace.
    issue = cluster.key.removeprefix("event:")
    if issue.startswith("governance-analysis:"):
        subject = issue.split(":")[1]
        if subject and re.search(r"[①-⑳]\s*" + re.escape(subject) + r"\s*\]", cluster.representative.item.title):
            return [subject]
    if schedule := regulatory_deadline(cluster.items):
        pair = re.search(r"([\w&]{2,})[·ㆍ]([\w&]{2,})\s+기업\s*결합", schedule[0].item.title)
        if pair:
            return list(pair.groups())
    if len(cluster.items) == 1 and "분리매각" in cluster.representative.item.title:
        sale = re.match(r"([\w&]{2,})[,，]\s*자회사\s+([\w&]{2,})\s+분리매각", cluster.representative.item.title)
        if sale and history_event_id(cluster) == "event:ownership-transfer:" + sale[2].casefold():
            return list(sale.groups())
    if len(cluster.items) == 1:
        item = cluster.items[0].item
        if buyer := foreign_partner_buyer(item):
            return [buyer]
        if item.origin != "dart" and (parties := named_share_sale(item.title, item.raw_snippet)):
            return list(parties)
    if review := proposal(cluster):
        return review["parties"]
    if termination := termination_evidence(cluster):
        return termination["parties"]
    if pending := pending_acquisition(cluster.items):
        return [pending.buyer, pending.target]
    if cluster.key.startswith("event:funding:"):
        title = _cluster_primary_item(cluster).item.title
        # In "A, B서 … 투자 유치" retain the round recipient as well as
        # the funding source. A fund managed by B isn't B's own investment.
        source = re.search(
            r"(?P<issuer>[가-힣A-Za-z0-9&.-]+)\s*[,，]\s*"
            r"(?P<source>[가-힣A-Za-z0-9&.-]{2,30}?(?:\s+운용\s+블라인드\s+조합)?)"
            r"(?:에서|서|로부터)\s+(?:시리즈\s*[A-F]\s+)?"
            r"(?:[\d,.]+\s*억\s*원\s+)?투자\s*유치", title, re.I,
        )
        if source and len(cluster.items) == 1:
            recipient = funding_amount_review(cluster).get("recipient")
            investor = source["source"]
            if (recipient and compact_entity_text(source["issuer"]) == compact_entity_text(recipient)
                    and recipient.casefold() not in _NON_PARTY_TERMS
                    and investor.casefold() not in _NON_PARTY_TERMS
                    and investor not in {"조합", "펀드", "업계", "해외", "국내", "기관"}
                    and compact_entity_text(investor) != compact_entity_text(recipient)):
                return [source["issuer"], investor]
        # The observer in "VC가 주목한 … A, 투자 유치" need not have joined
        # this round. The headline's named subject and round identity must agree.
        subject = re.search(r"(?:이|가)\s+주목한\s+[^,，…]{0,70}?([가-힣a-zA-Z0-9&.-]+)"
                            r"[’'”\"]?\s*[,，]\s*[^.…⋯]{0,45}?투자\s*유치", title)
        if subject:
            recipient = funding_amount_review(cluster).get("recipient")
            if (recipient and compact_entity_text(subject[1]) == compact_entity_text(recipient)
                    and recipient.casefold() not in _NON_PARTY_TERMS):
                investors = [name for row in cluster.items
                             for name in explicit_funding_investors(row.item.title, row.item.raw_snippet)
                             if name.casefold() not in _NON_PARTY_TERMS]
                return list(dict.fromkeys([subject[1], *investors]))
    pair = reviewed_acquisition_pair(cluster.representative.item)
    if pair and all(reviewed_acquisition_pair(row.item) == pair for row in cluster.items):
        return list(pair)
    if parties := _corroborated_cluster_parties(cluster):
        return [compact_entity_text(name) for name in parties.values()]
    with entity_identity_context(cluster.items):
        return _cluster_transaction_parties_with_entity_identity(cluster)


def _cluster_bound_business_unit_parties(cluster: IssueCluster) -> list[str]:
    """Use an unambiguous, locally bound owner/buyer pair for unit transfers."""
    pairs: dict[tuple[str, str], list[str]] = {}
    for classified in cluster.items:
        evidence = (
            classified.item.metadata.get("business_unit_evidence")
            or classified.item.metadata.get("canonical_business_unit")
        )
        if not isinstance(evidence, dict) or not evidence.get("asset"):
            continue
        parties = [
            clean_company_candidate(str(evidence.get(role) or ""))
            for role in ("seller", "buyer")
        ]
        keys = tuple(_company_alias_key(company) for company in parties)
        if all(parties) and all(keys) and keys[0] != keys[1]:
            pairs.setdefault(keys, parties)
    return next(iter(pairs.values())) if len(pairs) == 1 else []


def _cluster_transaction_parties_with_entity_identity(
    cluster: IssueCluster,
) -> list[str]:
    if inquiry_parties := source_bound_inquiry_parties(cluster):
        return list(inquiry_parties)
    if (bound := _bound_conversion_parties(cluster)) is not None:
        return bound
    withdrawal_keys = {bidder_withdrawal_event_key(item) for item in cluster.items}
    if len(withdrawal_keys) == 1:
        match = re.fullmatch(r"bidder-withdrawal:([^|:]+)\|([^|:]+):acquisition", next(iter(withdrawal_keys)))
        if match:
            return list(match.groups())
    unit_parties = _cluster_bound_business_unit_parties(cluster)
    if unit_parties:
        return unit_parties
    parties: list[str] = []
    seen: set[str] = set()
    primary = _cluster_primary_item(cluster)
    primary_title = re.sub(r"[^가-힣a-z0-9]", "", primary.item.title.lower())
    title_support: Counter[str] = Counter()
    structured_aliases: set[str] = set()
    for item in cluster.items:
        title = re.sub(r"[^가-힣a-z0-9]", "", item.item.title.lower())
        for raw_value in issue_debug(item).get("canonical_entities", []):
            value = str(raw_value).strip()
            normalized = re.sub(r"[^가-힣a-z0-9]", "", value.lower())
            if normalized and normalized in title:
                title_support[_company_alias_key(value)] += 1
        raw_parties = item.item.metadata.get("transaction_parties") or []
        if isinstance(raw_parties, str):
            raw_parties = [raw_parties]
        if isinstance(raw_parties, list):
            structured_aliases.update(
                alias
                for raw_value in raw_parties
                if (alias := _company_alias_key(str(raw_value)))
            )

    for item in cluster.items:
        for raw_value in issue_debug(item).get("canonical_entities", []):
            value = str(raw_value).strip()
            alias = _company_alias_key(value)
            normalized = re.sub(r"[^가-힣a-z0-9]", "", value.lower())
            if (
                not value
                or value.casefold() in _NON_PARTY_TERMS
                or not alias
                or alias in seen
                or not _looks_like_company_name(value)
                or (
                    alias not in structured_aliases
                    and normalized not in primary_title
                    and title_support[alias] < 2
                )
            ):
                continue
            seen.add(alias)
            parties.append(value)
    return parties


def _companies(item: ClassifiedItem) -> str:
    return ", ".join(extract_companies(item.item))


def _group_by_section(items: list[ClassifiedItem]) -> dict[str, list[ClassifiedItem]]:
    grouped: dict[str, list[ClassifiedItem]] = defaultdict(list)
    for item in items:
        grouped[_display_section(item)].append(item)
    for stage_items in grouped.values():
        stage_items.sort(key=lambda value: value.score, reverse=True)
    return grouped


def _group_clusters_by_section(
    clusters: list[IssueCluster],
) -> dict[str, list[IssueCluster]]:
    grouped: dict[str, list[IssueCluster]] = defaultdict(list)
    for cluster in clusters:
        grouped[_telegram_public_section(cluster)].append(cluster)
    for section_clusters in grouped.values():
        section_clusters.sort(key=_telegram_editorial_sort_key, reverse=True)
    return grouped


def _tg(text: str) -> str:
    return html.escape(str(text), quote=False)


def _sector_counts(items: list[ClassifiedItem]) -> list[tuple[str, int]]:
    counter = Counter(item.sector for item in items)
    return counter.most_common()


def _fmt_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def _fmt_optional_dt(value: datetime | None) -> str:
    if value is None:
        return "확인 불가"
    return f"{value.astimezone(KST).strftime('%Y-%m-%d %H:%M')} KST"
