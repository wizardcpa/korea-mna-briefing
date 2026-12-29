from __future__ import annotations

from newsclipper.sale_packages import sale_package
from newsclipper.subsidiary_closing import subsidiary_closing
from newsclipper.tender_responses import pending_tender, tender_demand_context
from newsclipper.editorial_updates import (
    bidder_entry, scheduled_binding_bid,
    BEAR_HUG_TOPIC, bear_hug_evidence, company_denied_sale, corrected_owner_date,
    disclosed_family_gift, loi_receipt, quoted_sale_subject,
)

import hashlib
import html
import json
from decimal import Decimal, ROUND_HALF_UP
from newsclipper import regex as re
from newsclipper.tender_terms import review_tender_terms
from newsclipper.tender_results import result_for_items, result_terms
from newsclipper.tender_refiling import renewed_tender
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from newsclipper.amounts import (
    canonical_korean_won_amount,
    grant_funding_amount_role,
    financing_or_valuation_role,
    is_bid_offer_amount,
    is_cumulative_funding_amount,
    iter_korean_won_amounts,
    korean_won_amounts_compatible,
    parse_funding_amount_fact,
    parse_korean_won_amount,
)
from newsclipper.dart_details import is_dart_schema_label_value
from newsclipper.filing_names import filing_display_text
from newsclipper.filing_summaries import filing_summary, is_misread_option_date, option_correction_terms
from newsclipper.diligence import diligence_schedule, visible_diligence_month
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.company_extractor import (
    clean_company_candidate, named_people,
    editorial_transaction_subject,
    explicit_ipo_roundup_title_issuers,
    headline_primary_transaction_clause,
    primary_transaction_evidence_snippet,
    headline_primary_transaction_target,
    explicit_funding_recipient,
    owned_funding_parties,
    funding_operator_evidence,
    issuer_led_consortium_evidence,
    is_plausible_transaction_entity,
    joint_acquisition_evidence,
    largest_shareholder_change_parties,
    ownership_statistics_evidence,
    paid_new_share_owner_evidence,
    personal_share_disposal_parties,
    shareholder_engagement_evidence,
    subsidiary_sale_rumor_evidence,
    VOTING_CAP_CHANGE,
    voting_cap_subscription_evidence,
)
from newsclipper.proposal_clusters import proposal
from newsclipper.merger_proposals import merger_review_parties
from newsclipper.entity_identity import compact_entity_text, legacy_acronym_event_ids
from newsclipper.transaction_evidence import (
    merger_withdrawal_demand,
    is_deal_failure_rebuttal,
    current_disposal_parties,
    confirmed_contract_clauses,
    pending_signing_only,
    failure_is_transaction_outcome,
    has_only_conditional_failure,
    headline_is_operational_investment,
)
from newsclipper.event_semantics import (
    announced_tender_relaxation,
    acquisition_payment_completed,
    current_combination_approval,
    minority_sale_proposal_adviser, minority_sale_subject,
    spac_merger_vote_passed,
    completed_spac_milestones,
    NAMED_SPAC_MERGER_HEADLINE,
    amount_is_share_cancellation,
    has_confirmed_regulatory_approval,
    has_regulatory_subcommittee_passage,
    has_cleared_transaction_challenge,
    has_non_transaction_amount_context,
    is_fund_closing_context,
)
from newsclipper.identity_hygiene import clean_event_identity, clean_identity_name
from newsclipper.issues import (
    headline_percentage_purchase,
    _coordinated_affiliate_merger_key,
    abandoned_ipo_buyout_target,
    historic_preipo_in_current_tender,
    ALIAS_ACTION_OVERRIDES,
    FUNDING_NEWS_WINDOW,
    IssueCluster,
    canonical_company_name,
    cluster_event_id,
    cluster_items,
    dart_acquisition_withdrawal_cluster_key,
    entity_identity_context,
    entity_name_variants,
    event_item_chronology_key,
    funding_amount_review,
    funding_headline_rounds,
    funding_rounds_in_text,
    funding_headline_tranches,
    merger_remedy_policy_event_key,
    issue_key,
    regulatory_asset_cluster_key,
    union_merger_event_key,
    enforcement_cluster_key,
    bidder_withdrawal_event_key,
    verified_typed_event_key,
)
from newsclipper.termination_evidence import termination_evidence
from newsclipper.acquisition_approval import pending_acquisition
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.tracked_agreements import (
    VerifiedAgreementFollowup, agreement_for_items, direct_contract_url, earlier_agreement_report,
)
from newsclipper.receipt_transfers import (
    TransferReceipt, append_transfer_receipt, prior_stake_closing_facts, prior_transfer_report,
)
from newsclipper.history_context import collect_verified_contexts, merge_verified_contexts
from newsclipper.sources.dart import dart_event_family_keys
from newsclipper.sources.title_recovery import _is_completion, _looks_truncated, _title_text, strip_publisher_suffix
from newsclipper.taxonomy import (
    COMBINATION_APPROVAL_STAGE,
    STATUS_REGULATORY_APPROVED,
    split_launch_entity,
    EVENT_MARKET_INSIGHT,
    contract_failure_state,
    current_event_evidence_text,
    transaction_claim_context,
    is_transaction_comment_or_demand,
    is_future_transaction_completion,
    has_partial_transaction_completion,
    current_consortium_participants,
    has_current_contract_assertion,
    is_current_transaction_restart,
    is_material_legal_reform_event,
    is_regulatory_application_withdrawal,
    is_filing_correction_request,
    has_terminated_spa_after_application_withdrawal,
    is_transaction_enforcement_coverage,
    is_transaction_enforcement_event,
    tender_offer_claim_context,
    is_completed_acquisition_diligence,
    is_current_property_acquisition_announcement,
    has_reported_property_closing,
    has_current_owner_result_control_denial,
    current_buyout_after_ipo_withdrawal,
)


LEDGER_VERSION = 1
FACTS_SCHEMA_VERSION = 4
KST = timezone(timedelta(hours=9))
EVENT_REUSE_AFTER = timedelta(days=120)
SEED_HYDRATION_WINDOW = timedelta(hours=36)
LEADING_COUNTERPARTY_RE = re.compile(
    r"^\s*(?:\[[^\]]+\]\s*)?(?P<party>[가-힣A-Za-z0-9&.㈜ ]{2,40})\s*[,，]"
)
FUNDING_ACTION_RE = re.compile(r"(?:투자\s*유치|투자를\s*유치|투자유치)", flags=re.IGNORECASE)
FUNDING_AMOUNT_RE = re.compile(
    r"(?<!\d)(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>조|억|만)?\s*(?P<currency>원|달러)",
    flags=re.IGNORECASE,
)
FUNDING_BARE_WON_RE = re.compile(
    r"(?<!\d)(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>조|억|만)"
    r"(?=\s*(?:원\s*)?(?:규모\s*)?(?:투자|시드|시리즈|조달))",
    flags=re.IGNORECASE,
)
FUNDING_MATERIAL_CONTEXT_RE = re.compile(
    r"(?:투자\s*유치(?:액)?|유치액|자금\s*조달(?:액)?|조달액|펀딩|"
    r"투자액|투자금|시리즈\s*[a-e]|series\s*[a-e]|프리\s*[a-e]|"
    r"pre-?\s*[a-e]|프리\s*시드|pre-?\s*seed|"
    r"(?<![가-힣A-Za-z0-9])시드(?=(?:투자|라운드|펀딩|유치|조달|[^가-힣A-Za-z0-9]|$))|"
    r"(?<![A-Za-z0-9])seed(?![A-Za-z0-9])|라운드|round|증액)",
    flags=re.IGNORECASE,
)
FUNDING_BACKGROUND_AMOUNT_RE = re.compile(
    r"(?:기업\s*가치|밸류에이션|매출(?:액)?|영업\s*이익|순이익|거래액|"
    r"몸값|시가\s*총액|자산|부채|적자|흑자|주당|주가|공모가|"
    # Licensing deal values are not proceeds of the raise.
    r"기술\s*(?:이전|수출)|라이선스|라이센스|계약금|마일스톤|선급금|"
    r"앞서|과거|지난해|기존|종전|이전\s*라운드|누적)",
    flags=re.IGNORECASE,
)
FUNDING_AMOUNT_CONTEXT_DISTANCE = 32
AMBIGUOUS_FUNDING_SUBJECTS = {
    "ai",
    "기업",
    "대기업",
    "벤처",
    "삼성",
    "스타트업",
    "시장",
    "정부",
    "중소기업",
    "투자",
    "한국",
}
TRUSTED_DEAL_ACTIONS = {
    "acquisition",
    "control-transfer",
    "failed-deal",
    "merger",
    "regulatory",
    "sale-process",
    "strategic-stake",
    "take-private",
}
MNA_PROCESS_PHASE_RANK = {
    "status:preliminary-bid": 1,
    "status:preliminary-bid-closed": 2,
    "status:due-diligence": 3,
    "status:binding-bid": 4,
    "status:preferred-bidder": 5,
    "status:contract": 6,
    "status:completed": 7,
}

# Event identity became stricter after the 2026-07-22 delivery.  These aliases
# connect the malformed IDs already persisted by that run to their corrected
# identities.  The mapping is deliberately one-way: once a corrected event is
# observed, record_sent_events carries the original first/last-sent history
# forward without making the old parser output authoritative again.
LEGACY_EVENT_IDS_BY_CURRENT_ID: dict[str, tuple[str, ...]] = {
    "event:enforcement:ssc:2026-09-16:insider-information:meeting-16:cases-4": (
        "event:ownership-transfer:증선위",
    ),
    "event:alias:네이버진도그린태양광|strategic-stake": (
        "event:article:d3bc6f489aadb90e4f68e0ad",
        "event:deal:네이버|태양광|strategic-stake",
    ),
    "event:deal:교보라이프플래닛생명|교보생명|merger": (
        "event:deal:교보라이프플래닛생명보험|교보생명보험|merger",
        "event:deal:교보생명|라이프플래닛|merger",
    ),
    "event:ownership-transfer:케이조선": (
        "event:alias:태광산업케이조선|failed-deal",
    ),
    "event:alias:삼성sdi삼성디스플레이지분매각|acquisition": (
        # Aug. 26 delivered the same transaction under the shorthand target
        # ``삼디플``.  Preserve that receipt baseline after the reports are
        # consolidated under a transaction-specific alias.
        "event:ownership-transfer:삼디플",
    ),
    "event:alias:kdb생명|acquisition": (
        # Before the curated KDB sale alias became authoritative, an explicit
        # Korea Investment Financial Holdings buyer/target pair produced a
        # separate bilateral ID.  Carry its sent baseline forward so the
        # canonical alias does not resend the same preferred-bidder event.
        "event:deal:kdb생명|한국투자금융지주|acquisition",
        "event:deal:kdb생명|한국금융지주|acquisition",
        "event:deal:kdb생명|한투금융|acquisition",
    ),
    "event:deal:kat|한국카본|merger": (
        # The Aug. 17 한국카본 DART batch incorrectly collapsed four separate
        # merger filings under 립스 even though the delivered facts also named
        # 한국항공기술케이에이티.  Compatibility is receipt- and party-gated in
        # _legacy_event_mapping_is_compatible; a genuine 립스 merger must not
        # become a general alias for KAT.
        "event:deal:립스|한국카본|merger",
    ),
    "event:ownership-transfer:ea": (
        "event:deal:ea|컨소시엄에|acquisition",
    ),
    "event:alias:카카오게임즈라인게임즈합병|merger": (
        "event:article:3b2d93a7492e3ab485342f6d",
    ),
    "event:ownership-transfer:알에프메디컬": (
        "event:article:f9ffd47ebd973b7cbdcc18fd",
    ),
    "event:deal:한진칼|호반|strategic-stake": (
        "event:article:eb2a903904799c9f702d276d",
    ),
    "event:deal:물류사업|주성코퍼레이션|acquisition": (
        "event:article:4d811559825b53a6f473bf46",
        "event:deal:물류사업|주성코퍼레이션|strategic-stake",
    ),
    "event:funding:라이너:amount:krw:500억": (
        "event:article:31311e9e44414330bbeb3fe4",
    ),
    "event:funding:모드하우스": (
        "event:funding:모드하우스:round:seed",
    ),
    "event:governance:hd현대:succession:정기선": (
        "event:article:ba2c99972ea6db5ca1cdb081",
        "event:article:04e64d50b8b48a54837f5799",
        "event:article:9739c76d8cfbd52d27c29bb2",
        "event:article:5d91a828daad876bce756de6",
        "event:article:4607cab80ac5b98ff070351d",
        "event:article:871a40d4f9c71248b203f45b",
        "event:article:657218cbee614c58f155556b",
        "event:governance:hd현대:succession:현대",
    ),
    "event:alias:sk실트론매각|acquisition": (
        "event:ownership-transfer:7개월",
        "event:ownership-transfer:sk실트론",
    ),
    "event:alias:롯데카드매각|acquisition": (
        "event:ownership-transfer:롯데카드",
        "event:ownership-transfer:연내",
    ),
    "event:alias:공차매각|acquisition": (
        "event:ownership-transfer:공차",
        "event:ownership-transfer:ta어소시에이츠",
        "event:deal:ta어소시에이츠|베인캐피털|acquisition",
        "event:deal:공차|베인캐피탈|acquisition",
        "event:article:59457f3cdcec07de4eb168d9",
    ),
    "event:alias:아폴로이지젯|acquisition": (
        "event:ownership-transfer:아폴로",
        "event:article:02d5c71f81aa98d1252c2e4a",
    ),
    "event:alias:수협상상인증권|acquisition": (
        "event:ownership-transfer:상상인증권",
        "event:ownership-transfer:안팎",
    ),
    "event:funding:오너브:round:series-a": (
        "event:article:fc4613ac9cd5386660b5e0cb",
        "event:article:aa11c12ff3824e53a4e9d2d2",
        "event:funding:조제오너브:amount:krw:62억",
    ),
    "event:alias:cj제일제당전분당매각|acquisition": (
        "event:article:cf67646c97c44b9f80ff0476",
        "event:ownership-transfer:분할",
    ),
    "event:alias:sk하이닉스키옥시아지분관측|strategic-stake": (
        "event:ownership-transfer:키옥시아",
    ),
    "event:alias:sk하이닉스키옥시아인수관측|acquisition": (
        "event:deal:sk하이닉스|키옥시아|acquisition",
    ),
    "event:alias:토스토스페이먼츠합병|merger": (
        "event:deal:비바리퍼블리카|채권|merger",
        "event:article:184934c5ef8a83477d25b456",
    ),
    "event:alias:bnkjb합병|merger": (
        "event:alias:bnkjb합병반대|shareholder-activism",
        "event:deal:jb|지방금융|failed-deal",
        "event:deal:bnk|jb|failed-deal",
    ),
    "event:alias:fifa월드컵자회사|strategic-stake": (
        "event:ownership-transfer:fifa",
        "event:ownership-transfer:민간",
    ),
    "event:alias:이지스두산타워|acquisition": (
        "event:article:512e58dac748b8e7b225a131",
    ),
    "event:alias:알에프텍에코볼트합병|merger": (
        "event:article:0a89bec311241f031afa149d",
        "event:article:ae324cbc2319ae0b45387580",
    ),
    "event:alias:삼성바이오폴리펩타이드|acquisition": (
        "event:ownership-transfer:인수와",
    ),
    "event:ownership-transfer:가비아": (
        "event:ownership-transfer:끌어들여",
        "event:ownership-transfer:상폐",
        "event:ownership-transfer:맥쿼리",
    ),
    "event:alias:테일러메이드매각|acquisition": (
        "event:deal:엔트라다파트너스|테일러메이드|acquisition",
        "event:deal:큰손|테일러메이드|acquisition",
    ),
    "event:deal:파라택시스이더리움|파라택시스코리아|merger": (
        "event:deal:파라택시스이더리움주|파라택시스코리아|merger",
    ),
    "event:funding:바드림:round:pre-a": (
        "event:funding:액스벤처스:round:pre-a",
    ),
    "event:funding:그린다:round:pre-a": (
        "event:funding:블루포인트파트너스:round:pre-a",
    ),
    "event:alias:gs건설서초타워|acquisition": (
        "event:deal:에스원|젠스타메이트|acquisition",
    ),
    "event:alias:템퍼스퍼스날리스|acquisition": (
        "event:deal:전격|퍼스날리스|acquisition",
    ),
    "event:alias:넷플릭스인터포지티브|acquisition": (
        "event:deal:넷플릭스|달러에|acquisition",
    ),
    "event:alias:인텔렉추얼데이터프론테오코리아|acquisition": (
        "event:deal:부상|코리아|acquisition",
    ),
    "event:alias:팍스톤씨엠디기술단|acquisition": (
        "event:deal:ibk캐피탈|ibk캐피탈팍스톤|acquisition",
    ),
    "event:alias:dl그룹카리플렉스|acquisition": (
        "event:deal:dl그룹|카리플렉스|acquisition",
    ),
    "event:capital-market:글로벌테크놀로지:ipo": (
        "event:article:900031d43682fd436b1692ed",
    ),
    "event:capital-market:넥스아이:ipo": (
        "event:article:4900af850d02b5452472bc78",
    ),
    "event:capital-market:덕산넵코어스:ipo": (
        "event:article:6d82647f4abae8933115e015",
    ),
    "event:capital-market:디티에스:ipo": (
        "event:article:0246f15ff0fd25460bbc427a",
        "event:article:726ce0f0620f8074010c83bb",
        "event:article:edc494381538fd625d70e69a",
        "event:article:2e759f8ef3d1c0cde7b58548",
    ),
    "event:capital-market:아델:ipo": (
        "event:article:8e40422fe50fbbbebb73b08d",
    ),
    "event:capital-market:에스에프씨:ipo": (
        "event:capital-market:sfc:ipo",
    ),
    # DART detail enrichment can be temporarily unavailable.  Preserve the
    # already-delivered filing even when the corrected parser falls back to
    # article identity, and cover the legal-suffix normalization when detail
    # extraction succeeds.
    "event:article:2a8f8c9adec04139edecca82": (
        "event:deal:우정바이오|콜마바이오텍주식회사|merger",
    ),
    "event:deal:우정바이오|콜마바이오텍|merger": (
        "event:deal:우정바이오|콜마바이오텍주식회사|merger",
    ),
    "event:deal:엠오디머티어리얼즈|우정바이오|merger": (
        "event:deal:우정바이오|콜마바이오텍주식회사|merger",
    ),
    "event:article:d21b68f03a7d0e6959d3def6": (
        "event:deal:대표이사|미래에셋|acquisition",
    ),
    # The 2026-08-11 briefing split each of these transactions before the
    # entity/asset corrections below.  Carry the delivered history forward so
    # consolidation does not look like a new update on the next run.
    "event:deal:kai|한화그룹|strategic-stake": (
        "event:deal:kai|한화|strategic-stake",
    ),
    "event:deal:그래피|레이|acquisition": (
        "event:article:f286554e90ed1f42477d68ef",
        "event:deal:그래피|양도주식수|acquisition",
    ),
    "event:ownership-transfer:충칭공장": (
        "event:article:847aadf304fd24577e40be1b",
        "event:ownership-transfer:sk하이닉스",
    ),
    "event:ownership-transfer:현대모비스램프사업": (
        "event:ownership-transfer:현대모비스",
    ),
    # The 2026-08-12 delivery split these two transactions because some
    # headlines omitted a legal party name.  Consolidation must inherit every
    # delivered identity so the corrected card is not treated as a new event.
    "event:alias:한화오스탈usa|acquisition": (
        "event:ownership-transfer:오스탈usa",
        "event:ownership-transfer:한화",
        "event:article:7cba1b7d05b86e5f8c5dfbe5",
    ),
    "event:alias:롯데렌탈tpg|acquisition": (
        "event:ownership-transfer:1위",
    ),
    # The 2026-08-14 delivery split one Series A round after ``그래파이`` was
    # truncated to ``그래프`` in a publisher headline.  Both cards were
    # delivered, so the corrected company identity must inherit the shorter
    # ID instead of looking like a fresh or updated round tomorrow.
    "event:funding:그래파이:round:series-a": (
        "event:funding:그래프:round:series-a",
    ),
    # Anthropic/Decart was delivered under a URL fallback on Aug. 14, after an
    # Aug. 11 headline had already produced a malformed ownership subject.
    # The canonical party-pair identity must inherit both deliveries.
    "event:alias:앤트로픽데카르트|acquisition": (
        "event:article:592ab98fff1509ee5145649f",
        "event:ownership-transfer:가치로",
    ),
    # The Aug. 20 SGC Green Power minority-stake article inherited the KAI
    # curated alias from background snippet prose.  Compatibility is gated to
    # that exact polluted delivery in _legacy_event_mapping_is_compatible.
    "event:deal:sgc그린파워|노앤파트너스|strategic-stake": (
        "event:alias:kai인수전|acquisition",
    ),
    # The Aug. 20 SJG Sejong merger filing exposed a DART schema label as the
    # counterparty.  The receipt/corp family gate below prevents this from
    # becoming a general alias for arbitrary placeholder filings.
    "event:deal:sjg세종|에스제이지중앙연구소|merger": (
        "event:deal:sjg세종|거래대상회사|merger",
    ),
    # Hyundai's Aurora holding was a minority-stake exit.  It was delivered
    # under an article fallback before that control classification was fixed.
    "event:ownership-transfer:오로라": (
        "event:article:8c858affcf3244083ea1f926",
    ),
    "event:ownership-transfer:하나투어": (
        "event:ownership-transfer:돌리",
    ),
}
LEGACY_SENT_FACTS_BY_CURRENT_ID: dict[str, tuple[str, ...]] = {
    # The denial label was visible in the delivered card, but the old
    # delivered-fact baseline kept only status:observed.
    "event:alias:카카오게임즈라인게임즈합병|merger": (
        "status:failed",
    ),
    # The delivered headline itself contained 20.15%; only the old renderer's
    # metadata baseline omitted it. The separate 0.41%p comparison remains
    # intentionally absent so it can never become a transaction stake fact.
    "event:deal:한진칼|호반|strategic-stake": (
        "stake-ratio:20.15",
    ),
    # Both the 62억원 amount and Series A label were visible across the two
    # split Onerve cards sent on 2026-08-07. Recombining them must not create a
    # synthetic update the following morning.
    "event:funding:오너브:round:series-a": (
        "amount:krw:62억",
        "round:series-a",
    ),
    # Both ratios were plainly visible in the KAI headlines sent on Aug 11,
    # but the old delivered-fact baseline retained only the no-control label.
    "event:deal:kai|한화그룹|strategic-stake": (
        "stake-ratio:15.89",
        "stake-ratio:15.9",
    ),
    # Aurora's Aug. 20 card visibly described Hyundai's holding exit.  The old
    # control-transfer parser omitted the minority-control fact, so correcting
    # that taxonomy alone must not resend the same divestment.
    "event:ownership-transfer:오로라": (
        "control:non_control",
    ),
}

# Facts below were visibly sent on 2026-08-20 but did not describe the current
# transaction/round. Remove them only from that polluted historical baseline;
# a later genuine disclosure of the same amount must be deliverable and then
# persist as an ordinary fact.
INVALIDATED_SENT_FACTS_BY_CURRENT_ID: dict[str, tuple[str, ...]] = {
    "event:alias:kdb생명|acquisition": ("price:6000억원",),
    "event:funding:ihw:round:series-a": ("amount:krw:120억",),
    "event:ownership-transfer:플랙트": ("price:2400억원",),
}

# Verified against delivery receipts and their observed article URLs. Match
# the exact send instant so a genuine later delivery, even that day, survives.
VERIFIED_STATUS_BASELINE_CORRECTIONS: dict[str, tuple[str, str, str]] = {
    "event:capital-market:무신사:ipo": (
        "2026-09-09T08:11:33.682232+09:00",
        # https://economist.co.kr/article/view/ecn202609080027
        "9cb1241a89c34e2658d6850f147956afcd2361b962dd96391d8627ce671c9907",
        "status:ipo-listed",
    ),
    "event:article:c82de82a00df5e4868f8d8bd": (
        "2026-09-09T08:11:33.682232+09:00",
        # https://www.khan.co.kr/article/202609081535011
        "68e68b39de024ed27742ff7a70dbb3f939ac06b03569fa880511068a665d01f9",
        "policy-status:effective",
    ),
    "event:capital-market:원프레딕트:ipo": (
        "2026-09-14T10:42:38.283263+09:00",
        # https://www.digitaltoday.co.kr/news/articleView.html?idxno=700262
        # The archived snippet says a year-end application is planned.
        "848777905ddb8794f1dbe8be7ac76d6c15d6cb0f174ed713acbfb1b6d185d4b3",
        "status:ipo-applied",
    ),
}

# One legacy event contained facts from two unrelated transactions.  On the
# first corrected SGC observation, inherit only its most recent observed facts
# plus the already-visible stage, rather than importing KAI parties and DART
# fields into the new stable event.
CURRENT_FACT_BASELINE_LEGACY_SPLITS = {
    "event:deal:sgc그린파워|노앤파트너스|strategic-stake",
}

# The September 18 legacy card attached two filings without preserving facts
# per source. Its aggregate observed facts cannot prove which document owned
# a value. These exact URL/title and complete fact digests were verified from
# the saved collection and successful receipt; they are comparison-only.
# See tests/fixtures/sep18_filing_followup_raw.json. A changed field (including
# another attachment's old value) must not match this immutable observation.
VERIFIED_DART_OBSERVATION_BASELINES: dict[str, tuple[str, str]] = {
    # DART 20260917000340: Terra Science disposal correction.
    "8bab1d39f904103852901eb716def4169fa01cf2782ea6e1bb0aa535db5f32d6": (
        "2026-09-18T08:15:28.282146+09:00",
        "6887327f59801013f810c687ec593e00e5a627d9e3be25e9c588adbfded8a24e",
    ),
    # DART 20260917900374: Dabolink control-transfer contract correction.
    "4f8c5eedfecd3340511b2b3b80aeea23f9d996c0acc4c16049018634ab7a6aa3": (
        "2026-09-18T08:15:28.282146+09:00",
        "bc4ab0b2cd08a8c1bbe037c15acd0c636a924e02cd6cf87511b7df4aeba4c11f",
    ),
}


class EventLedgerError(RuntimeError):
    """Raised when the persisted event ledger cannot be trusted."""


def evaluate_event_history(
    items: list[ClassifiedItem],
    ledger_path: str | Path,
    *,
    as_of: datetime | None = None,
    clusters: list[IssueCluster] | None = None,
    fact_deltas: dict[str, list[str]] | None = None,
    receipt_dir: str | Path | None = None,
) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """Classify current transaction events as new, updated, or unchanged.

    Article titles, URLs, sources, and article counts are deliberately excluded
    from the material comparison.  A new publisher repeating an existing fact
    must not make yesterday's transaction look new again.
    """

    current_time = _as_kst(as_of or datetime.now(timezone.utc))
    ledger = load_event_ledger(ledger_path)
    previous_events = ledger.get("events", {})
    if not isinstance(previous_events, dict):
        raise EventLedgerError("Event ledger 'events' must be an object.")
    receipts = Path(receipt_dir) if receipt_dir is not None else Path(ledger_path).parent.parent / ".delivery-receipts"
    receipt_ipo_facts = _delivered_ipo_roundup_facts(receipts, current_time)
    delivered_cards: list[tuple[str, str, datetime]] = []
    transfer_receipts: list[TransferReceipt] = []
    previous_ids_by_url_hash = _recent_event_ids_by_url_hash(previous_events, current_time)
    receipt_title_facts = _delivered_semantic_facts_by_url(
        receipts, current_time, delivered_cards=delivered_cards,
        transfer_receipts=transfer_receipts, transfer_owners={
            url_hash: {key for key in owners if previous_events[key].get("last_sent")
                       and _parse_ledger_timestamp(previous_events[key]["last_sent"]) <= current_time}
            for url_hash, owners in previous_ids_by_url_hash.items()
        },
    )

    event_order: list[str] = []
    current_facts: dict[str, set[str]] = {}
    current_items: dict[str, list[ClassifiedItem]] = {}
    current_url_hashes: dict[str, set[str]] = {}
    current_family_keys: dict[str, set[str]] = {}
    current_has_dart_correction: dict[str, bool] = {}
    observed_clusters = clusters if clusters is not None else cluster_items(items)
    _annotate_uncertain_enforcement_republication(observed_clusters, previous_events, receipt_title_facts, current_time)
    for cluster in observed_clusters:
        for row in cluster.items:
            prior = row.item.metadata.get("_prior_inquiry_report")
            if isinstance(prior, dict) and prior.get("basis") == "receipt-to-definitive-agreement":
                row.item.metadata.pop("_prior_inquiry_report")
        event_id = history_event_id(cluster)
        if event_id not in current_facts:
            event_order.append(event_id)
            current_facts[event_id] = set()
            current_items[event_id] = []
            current_url_hashes[event_id] = set()
            current_family_keys[event_id] = set()
            current_has_dart_correction[event_id] = False
        current_facts[event_id].update(material_event_facts(cluster))
        current_items[event_id].extend(cluster.items)
        current_url_hashes[event_id].update(
            value
            for item in cluster.items
            if (value := event_url_hash(item.item.url))
        )
        for item in cluster.items:
            current_family_keys[event_id].update(_dart_item_family_keys(item))
            current_has_dart_correction[event_id] = (
                current_has_dart_correction[event_id]
                or _is_dart_correction(item)
            )

    previous_ids_by_family_key = _recent_event_ids_by_family_key(
        previous_events,
        current_time,
    )
    corrected_receipt_facts = _receipt_identity_comparison_facts(
        delivered_cards, current_items, previous_events, previous_ids_by_url_hash, as_of=current_time,
    )
    receipt_invalidated_facts = _receipt_conditional_failure_exclusions(
        delivered_cards, previous_events, previous_ids_by_url_hash,
    )
    statuses: dict[str, str] = {}
    display_event_ids: list[str] = []
    serialized_facts: dict[str, list[str]] = {}
    for event_id in event_order:
        facts = sorted(current_facts[event_id])
        serialized_facts[event_id] = facts
        _mark_already_delivered_co_listings(event_id, current_items[event_id], previous_events, current_time)
        previous_entries = _matching_previous_entries(
            event_id,
            current_url_hashes[event_id],
            current_family_keys[event_id],
            current_has_dart_correction[event_id],
            previous_events,
            previous_ids_by_url_hash,
            previous_ids_by_family_key,
            current_time,
            receipt_title_facts=receipt_title_facts,
            receipt_invalidated_facts=receipt_invalidated_facts,
            current_joint_id_is_verified=(
                event_id.startswith("event:deal:")
                and _same_source_bound_joint_target(current_items[event_id])
                and "event:" + verified_typed_event_key(current_items[event_id]) == event_id
            ),
            current_personal_disposal_pair=_current_personal_disposal_pair(current_items[event_id]),
            current_titles=tuple(item.item.title for item in current_items[event_id] if item.item.origin != "dart"),
            current_texts=tuple(item.item.title + " " + item.item.raw_snippet
                                for item in current_items[event_id] if item.item.origin != "dart"),
        )
        tracked_prior = earlier_agreement_report(event_id, current_items[event_id], transfer_receipts)
        if tracked_prior:
            earlier = previous_events.get(tracked_prior.owner)
            if earlier and earlier not in previous_entries:
                previous_entries.append(earlier)
        if historic_closing := prior_stake_closing_facts(event_id, current_items[event_id], transfer_receipts):
            corrected_receipt_facts.setdefault(event_id, set()).update(historic_closing)
        if repeat := _reported_business_unit_purchase(event_id, current_items[event_id], previous_events, facts, current_time):
            corrected_receipt_facts.setdefault(event_id, set()).update(repeat)
        if _reported_purchase_progress(current_items[event_id], previous_events, current_time, receipt_title_facts):
            corrected_receipt_facts.setdefault(event_id, set()).add("stage:confirmed")
        if "status:completed" in facts and _reported_merger_completion(
            event_id, current_items[event_id], previous_events, current_time,
        ):
            corrected_receipt_facts.setdefault(event_id, set()).update({"stage:confirmed", "status:completed"})
        if not previous_entries and not receipt_ipo_facts.get(event_id) and not corrected_receipt_facts.get(event_id):
            status = "new"
            additions = {
                fact for fact in facts if fact != "status:observed"
            }
        else:
            previous_facts: set[str] = set(receipt_ipo_facts.get(event_id, ()))
            previous_facts.update(corrected_receipt_facts.get(event_id, ()))
            for previous in previous_entries:
                entry_facts = {
                    str(value)
                    for value in previous.get("facts", [])
                    if str(value).strip()
                }
                entry_facts.difference_update(
                    _invalidated_sent_facts_for_entry(event_id, previous)
                )
                # A reviewed correction can invalidate a delivered assertion
                # for comparison while preserving the immutable delivery
                # facts. Only explicit, evidence-backed correction plans
                # populate this field; extraction never guesses exclusions.
                entry_facts.difference_update(previous.get("reviewed_comparison_excluded_facts", []))
                previous_facts.update(entry_facts)
                if previous.get("last_sent"):
                    for url_hash in _entry_url_hashes(previous):
                        visible = receipt_title_facts.get(url_hash, set())
                        previous_facts.update(f for f in visible if f.startswith("condition:diligence-month:"))
                        previous_facts.update(visible if event_id.startswith("event:enforcement:") else
                            visible.intersection({"status:unconfirmed", "status:denied", "status:failure-rebutted"}))
                        if _receipt_funding_round_matches(event_id, visible):
                            previous_facts.update(value for value in visible if value.startswith("round:"))
                        if url_hash in current_url_hashes[event_id]:
                            # A corrected failure parser can recover a fact
                            # explicitly visible in this exact sent source.
                            # Never borrow it from another article in a broad
                            # or previously polluted ownership event.
                            previous_facts.update(visible.intersection({"status:failed"}))
                    observed = {str(value) for value in previous.get("observed_facts", [])}
                    # A split may have had only one known target; the other
                    # filing was attached without a target. Exact URL/title
                    # provenance plus an actually delivered filing link can
                    # retain its unchanged observed values for comparison.
                    # This never marks those hidden values as displayed facts.
                    prior_fingerprints = set(previous.get("observed_fingerprints", []))
                    for item in current_items[event_id]:
                        if item.item.origin != "dart":
                            continue
                        url_hash = event_url_hash(item.item.url)
                        item_facts = material_event_facts([item])
                        verified_snapshot = any(
                            (baseline := VERIFIED_DART_OBSERVATION_BASELINES.get(fingerprint))
                            and str(previous.get("last_sent")) == baseline[0]
                            and hashlib.sha256("\n".join(sorted(item_facts)).encode("utf-8")).hexdigest() == baseline[1]
                            for fingerprint in _observation_fingerprints(item)
                        )
                        legacy_multi_target = len([value for value in observed if value.startswith("deal-field:target:")]) > 1
                        if (
                            url_hash in _entry_url_hashes(previous)
                            and "provenance:linked-dart" in receipt_title_facts.get(url_hash, set())
                            and (legacy_multi_target or (
                                verified_snapshot and _observation_fingerprints(item).intersection(prior_fingerprints)
                            ))
                        ):
                            previous_facts.update(item_facts.intersection(observed))
            previous_facts.update(
                _identity_implied_sent_facts(event_id, previous_entries)
            )
            previous_facts.update(
                LEGACY_SENT_FACTS_BY_CURRENT_ID.get(event_id, ())
            )
            if (
                event_id in CURRENT_FACT_BASELINE_LEGACY_SPLITS
                and not isinstance(previous_events.get(event_id), dict)
            ):
                split_baseline = _legacy_split_baseline_facts(previous_entries)
                if split_baseline:
                    # The legacy ID combined two unrelated events.  Preserve
                    # only what its latest observation proves was already sent
                    # for this corrected event, plus the visible stage.
                    previous_facts = split_baseline
            # An event that was excluded from delivery still needs its
            # observations as a baseline so the same unchanged candidate does
            # not appear on every run. Once an event has been sent, however,
            # only facts actually exposed by the renderer are the delivery
            # baseline; hidden correction fields must remain eligible.
            previous_facts.update(
                str(value)
                for previous in previous_entries
                if not previous.get("last_sent")
                for value in previous.get("observed_facts", [])
                if str(value).strip()
            )
            # A reviewed parser correction can establish what the already
            # covered source meant without claiming that every corrected fact
            # appeared in the sent card.  This baseline is comparison-only.
            previous_facts.update(
                str(value)
                for previous in previous_entries
                for value in previous.get("reviewed_comparison_facts", [])
                if str(value).strip()
            )
            if all(item.item.origin != "dart" for item in current_items[event_id]):
                # An optional snippet price deliberately omitted from an
                # already delivered card is not newly reported merely because
                # another publisher repeats that same snippet. Keep it only
                # as a comparison baseline; never rewrite delivered facts.
                # An explicit price revision remains eligible, as do
                # previously unseen amounts. This applies only to news;
                # undisplayed structured filing corrections remain eligible.
                prior_observed_prices = {
                    str(value) for previous in previous_entries if previous.get("last_sent")
                    for value in previous.get("observed_facts", [])
                    if str(value).startswith("price:")
                    and str(value) not in _invalidated_sent_facts_for_entry(event_id, previous)
                    and str(value) not in previous.get("reviewed_comparison_excluded_facts", [])
                }
                if not any(_has_explicit_transaction_price_revision(item.item.title)
                           for item in current_items[event_id]):
                    previous_facts.update(prior_observed_prices.intersection(facts))
                    previous_facts.update(_signed_foreign_contract_recap(
                        set(facts), previous_events.get(event_id, {}), current_items[event_id],
                    ))
            undelivered_structured_facts = {
                str(value)
                for previous in previous_entries
                if previous.get("last_sent")
                for value in previous.get("observed_facts", [])
                if str(value).startswith("deal-field:")
                and str(value) not in {
                    str(sent_value)
                    for sent_value in previous.get("facts", [])
                    if str(sent_value).strip()
                }
            }
            observed_fingerprints = {
                str(value)
                for previous in previous_entries
                for value in previous.get("observed_fingerprints", [])
                if str(value).strip()
            }
            for item in current_items[event_id]:
                if _observation_fingerprints(item).intersection(observed_fingerprints):
                    # The exact article was already recorded after a successful
                    # delivery.  Hydrate any parser-only fact changes so an ID
                    # refactor cannot turn the same article into an update.
                    item_facts = material_event_facts([item])
                    # An earlier briefing may have reported the collapse, then
                    # observed and silently dropped the correction. Require
                    # delivery facts or a verified receipt for that correction.
                    item_facts.discard("status:failure-rebutted")
                    verified_legacy_source = item.item.origin == "dart" and bool(
                        _observation_fingerprints(item).intersection(VERIFIED_DART_OBSERVATION_BASELINES)
                    )
                    previous_facts.update(
                        fact for fact in item_facts.difference(undelivered_structured_facts)
                        if not verified_legacy_source or not fact.startswith("deal-field:")
                    )
            for previous in previous_entries:
                if not _seed_hydration_is_allowed(previous, current_time):
                    continue
                seed_fingerprints = {
                    str(value)
                    for value in previous.get("seed_fingerprints", [])
                    if str(value).strip()
                }
                for item in current_items[event_id]:
                    if _observation_fingerprints(item).intersection(seed_fingerprints):
                        verified_legacy_source = item.item.origin == "dart" and bool(
                            _observation_fingerprints(item).intersection(VERIFIED_DART_OBSERVATION_BASELINES)
                        )
                        previous_facts.update(
                            fact for fact in material_event_facts([item]).difference(undelivered_structured_facts)
                            if not verified_legacy_source or not fact.startswith("deal-field:")
                        )
            facts_schema_is_outdated = any(
                _facts_schema_version(previous) < FACTS_SCHEMA_VERSION
                for previous in previous_entries
            )
            fingerprint_groups = [_observation_fingerprints(item) for item in current_items[event_id]]
            current_fingerprints = set().union(*fingerprint_groups)
            exact_articles_were_already_observed = bool(
                fingerprint_groups
            ) and all(group.intersection(observed_fingerprints) for group in fingerprint_groups)
            schema_migration_matches_observation = any(
                current_url_hashes[event_id].intersection(
                    _entry_url_hashes(previous)
                )
                or current_fingerprints.intersection(
                    {
                        str(value)
                        for field in (
                            "observed_fingerprints",
                            "seed_fingerprints",
                        )
                        for value in previous.get(field, [])
                        if str(value).strip()
                    }
                )
                for previous in previous_entries
            )
            if facts_schema_is_outdated and schema_migration_matches_observation:
                # Taxonomy control facts were added after ledger v1 was
                # already in production.  Hydrate parser-only facts only when
                # URL/fingerprint provenance proves this is the same observed
                # article.  A genuinely new article disclosing control or a
                # signed contract must still surface as an update.
                previous_facts.update(
                    _facts_added_by_schema_migrations(set(facts))
                )
            # A newly confirmed failure after a published rebuttal is a
            # change even though the earlier failure *report* remains in
            # the immutable set of delivered facts. Never revive its recap.
            rebutted_at = previous_events.get(event_id, {}).get("failure_rebutted_at")
            if (rebutted_at and "status:failed" in facts and not exact_articles_were_already_observed
                    and any(row.item.published_at
                            and _as_kst(row.item.published_at) > _parse_ledger_timestamp(rebutted_at)
                            and failure_is_transaction_outcome(row.item.title)
                            and re.search(r"최종\s*(?:결렬|무산|불발)|(?:무산|불발|결렬)\s*(?:확정|공시|발표)|계약\s*(?:해지|해제|파기)",
                                          row.item.title)
                            for row in current_items[event_id])):
                previous_facts.discard("status:failed")
            # An original report filed after the result of a prior offer is
            # a new visible filing, even if the target and terms are unchanged.
            if not exact_articles_were_already_observed and renewed_tender(current_items[event_id]):
                previous_facts.discard("status:tender-offer")
            # A parser correction over the exact same URL/title set cannot
            # prove that a failed or completed transaction actually restarted.
            if (
                not exact_articles_were_already_observed
                and _is_new_generation(set(facts), previous_facts)
            ):
                status = "new"
                additions = {
                    fact for fact in facts if fact != "status:observed"
                }
            else:
                additions = _material_additions(
                    set(facts), previous_facts,
                    explicit_price_change=any(
                        _has_explicit_transaction_price_revision(item.item.title)
                        for item in current_items[event_id]
                    ),
                )
                status = "updated" if additions else "unchanged"
        if status == "updated" and "status:contract" in additions and tracked_prior:
            for row in current_items[event_id]:
                row.item.metadata["_prior_inquiry_report"] = VerifiedAgreementFollowup(
                    title=tracked_prior.title, url=tracked_prior.url, sent_at=tracked_prior.sent_at.isoformat(),
                    basis="receipt-to-definitive-agreement",
                )
        if status == "updated" and additions.intersection({"status:contract", "status:completed"}):
            if prior := prior_transfer_report(event_id, current_items[event_id], transfer_receipts):
                if ("status:contract" in additions and direct_contract_url(current_items[event_id])
                        and re.search(r"인수\s*(?:협상|추진|논의|검토)(?:\s*(?:중|착수))?$", prior["title"])):
                    prior = VerifiedAgreementFollowup(dict(prior, basis="receipt-to-definitive-agreement"))
                for item in current_items[event_id]:
                    item.item.metadata.setdefault("_prior_inquiry_report", prior)
        statuses[event_id] = status
        if fact_deltas is not None:
            fact_deltas[event_id] = sorted(additions)
        if status != "unchanged":
            display_event_ids.append(event_id)

    return display_event_ids, statuses, serialized_facts


def visible_signed_purchase_parties(title: str) -> tuple[str, str] | None:
    """An explicit buyer and target in a displayed acquisition signing."""
    match = re.match(
        r"^(?:\[[^]]+\]\s*)?([\w&]+)\s*[,，]\s*['‘“\"]?([\w&]+)['’”\"]?\s+"
        r"인수\s*(?:본)?계약(?:\s*체결)?(?=$|[.…⋯,·])",
        title,
    )
    if not match or re.search(r"예정|검토|추진|협상|가능성|전망|계획|임박|해지|취소|철회|무산|불발|부인|[?？]", title):
        return None
    buyer, target = map(canonical_company_name, match.groups())
    if buyer == target or not all(is_plausible_transaction_entity(name) for name in (buyer, target)):
        return None
    return buyer, target


def visible_priced_purchase_contract(title: str) -> tuple[str, str] | None:
    """Only a named, priced signing explicitly printed in a card title."""
    match = re.match(
        r"^(?:\[[^]]+\]\s*)?([\w&]+)\s*[,，]\s*(?:약\s*)?([\d,.조억만원\s]+)에\s+"
        r"['‘“\"]?[\w&]+['’”\"]?\s+인수\s*(?:본)?계약(?:\s*체결)?(?=$|[.…⋯,])",
        title,
    )
    if not match or re.search(r"예정|검토|추진|협상|가능성|전망|계획|임박|해지|취소|철회|무산|불발|부인|[?？]", title):
        return None
    amounts = list(iter_korean_won_amounts(match[2]))
    buyer = canonical_company_name(match[1])
    if not buyer or len(amounts) != 1:
        return None
    return buyer, "price:" + canonical_korean_won_amount(amounts[0].eok)


def _reported_business_unit_purchase(
    event_id: str, rows: list[ClassifiedItem], events: dict[str, Any], facts: list[str], as_of: datetime,
) -> set[str]:
    """Compare a buyer's dated recap with the seller's delivered unit transfer.

    Require a contract dated before our report of the same unit and price.
    Only the generic stage and the buyer named for that old signing are
    covered. A closing, amendment or new consideration stays eligible.
    """
    old = events.get(event_id, {})
    if (len(rows) != 1 or not old.get("last_sent") or rows[0].item.origin == "dart"
            or "control:business_transfer" not in old.get("facts", [])):
        return set()
    item = rows[0].item
    unit = item.metadata.get("business_unit_evidence")
    if not isinstance(unit, dict) or not item.published_at or not all(
            isinstance(unit.get(k), str) and unit[k] for k in ("seller", "asset", "buyer")):
        return set()
    seller, asset, buyer = unit["seller"], unit["asset"], unit["buyer"]
    if event_id != "event:ownership-transfer:" + canonical_company_name(seller) + compact_entity_text(asset):
        return set()
    prices = {value for value in facts if value.startswith("price:")}
    if len(prices) != 1 or prices != {fact for fact in old["facts"] if fact.startswith("price:")}:
        return set()
    if re.search(r"변경|해지|철회|종결|완료|정정|재계약|신규|추가|무산|재매각|잔금|조건부", item.title):
        return set()
    if re.search(r"계약\s*(?:해지|변경|취소)|(?:양수인|매수인|양도가액|양수대금)(?:을|를|이|가)?\s*(?:교체|변경|조정)", item.raw_snippet):
        return set()
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer)}(?:\s+자회사\s+[^.!?…|]{{1,55}})?(?:는|은|이|가)\s+지난\s*(\d{{1,2}})일\s+"
        rf"{re.escape(seller)}(?:와|과)\s+{re.escape(asset)}(?:에\s*대한)?\s+영업양수도\s+계약을\s*체결했", item.raw_snippet,
    )
    if not match:
        return set()
    published = item.published_at.astimezone(KST).date()
    sent = _parse_ledger_timestamp(old["last_sent"]).astimezone(KST).date()
    if not (sent < published <= as_of.date() and published - sent <= timedelta(days=14)):
        return set()
    # "지난 2일" is unambiguous inside the report's own calendar month.
    if (published.year, published.month) != (sent.year, sent.month) or not 1 <= int(match[1]) < sent.day:
        return set()
    return {"stage:confirmed", "party:" + canonical_company_name(buyer)}


def _reported_purchase_progress(
    items: list[ClassifiedItem], events: dict[str, Any], as_of: datetime,
    receipt_title_facts: dict[str, set[str]] | None = None,
) -> bool:
    """A stock quote recapping a known signed purchase adds no stage.

    Match both legal names and the resulting stake. Compare only the generic
    stage so a changed price, delay, closing or another buyer still surfaces.
    """
    if len(items) != 1 or items[0].item.origin == "dart":
        return False
    item = items[0].item
    match = re.fullmatch(
        r"([\w&]+)\s+(?:주가\s*)?[\d만천백,.\s]+원(?:으로|에)?\s*(?:하락|상승|마감)"
        r"(?:…|\.{2,}|[,·])\s*([\w&]+)\s+인수\s*절차\s*진행[.]?",
        item.title.strip(),
    )
    if not match:
        return False
    buyer, target = map(canonical_company_name, match.groups())
    prior = events.get("event:deal:" + "|".join(sorted((buyer, target))) + "|acquisition")
    if not prior or not prior.get("last_sent") or not _entry_is_recent(prior, as_of):
        return False
    ratios = set(re.findall(
        rf"{re.escape(match[1])}(?:이|가|의)\s*(?:확보하는\s*)?지분(?:율)?(?:은|는)?\s*([\d.]+)\s*%",
        item.raw_snippet or "",
    ))
    if len(ratios) != 1:
        return False
    ratio = ratios.pop()
    sent = set(prior.get("facts", []))
    if "status:contract" not in sent:
        # Older renderers kept the filing and price but sometimes lost the
        # signing printed in the headline. Require the same verified card
        # to name the legal target and resulting stake beneath the brand.
        if ("filing:share-acquisition" not in sent or "status:contract" not in prior.get("observed_facts", [])
                or not any(
                    f"receipt:purchase-contract:{buyer}|{target}|{price}|{ratio}" in (receipt_title_facts or {}).get(url, set())
                    for url in _entry_url_hashes(prior) for price in sent if price.startswith("price:")
                )):
            return False
    observed = set(prior.get("observed_facts", [])) | set(prior.get("facts", []))
    return ("stake-ratio:" + ratio in observed
            or "deal-field:holding-ratio:" + _stable_material_value_digest(ratio, field_label="holding-ratio") in observed)


def _merger_decision_issuers(entry: dict[str, Any]) -> set[str]:
    return {
        match[1] for family in entry.get("observed_family_keys", [])
        if (match := re.fullmatch(r"dart:family:(\d{8}):[^:]*회사합병결정", family))
    }


def bind_merger_completions(items: list[NewsItem], events: dict[str, Any], as_of: datetime) -> None:
    """Recover an unnamed merger party only from a unique, delivered DART decision."""
    completions: dict[tuple[str, str], list[NewsItem]] = {}
    for item in items:
        meta = item.metadata
        if item.origin != "dart" or meta.get("dart_report_family") != "합병등종료보고서합병":
            continue
        code = str(meta.get("corp_code") or "")
        fields = meta.get("transaction_material_fields") or {}
        if not re.fullmatch(r"\d{8}", code) or not isinstance(fields, dict):
            continue
        day = _canonical_material_field_value(fields.get("effective_date"), field_label="effective-date")
        try:
            if datetime.fromisoformat(str(day)).date() > _as_kst(as_of).date():
                continue
        except ValueError:
            continue
        date_fact = "deal-field:effective-date:" + _stable_material_value_digest(day, field_label="effective-date")
        completions.setdefault((code, date_fact), []).append(item)

    for (code, date_fact), reports in completions.items():
        if len(reports) != 1:
            continue
        item = reports[0]
        meta = item.metadata
        issuer = item.title.partition(" - ")[0].strip()
        name = canonical_company_name(issuer)
        if (not name or meta.get("dart_detail_status") != "ok" or meta.get("dart_is_correction")
                or meta.get("transaction_party_roles")
                or meta.get("transaction_parties") != [issuer]
                or meta.get("companies", [issuer]) != [issuer]
                or meta.get("transaction_material_fields", {}).get("parties", [issuer]) != [issuer]):
            continue
        matches = []
        for key, entry in events.items():
            observed = set(entry.get("observed_facts", [])) | set(entry.get("facts", []))
            if date_fact not in observed or "filing:merger-decision" not in observed:
                continue
            issuers = _merger_decision_issuers(entry)
            if code in issuers:
                matches.append((key, entry, observed, issuers))
        if len(matches) != 1:
            continue
        key, decision, observed, issuers = matches[0]
        pair = re.fullmatch(r"event:deal:([^|]+)\|([^|]+)\|merger", key)
        if (not pair or name not in pair.groups() or len(set(pair.groups())) != 2 or issuers != {code}
                or not decision.get("last_sent") or _parse_ledger_timestamp(decision["last_sent"]) >= _as_kst(as_of)
                or not _entry_is_recent(decision, as_of)
                or "filing:merger-decision" not in decision.get("facts", [])
                or "status:failed" in observed
                or {v for v in observed if v.startswith("deal-field:effective-date:")} != {date_fact}
                or {v[6:] for v in decision.get("facts", []) if v.startswith("party:")} != set(pair.groups())):
            continue
        other = next(party for party in pair.groups() if party != name)
        meta["transaction_parties"] = [issuer, other]
        meta["companies"] = [issuer, other]
        meta["merger_decision_event_id"] = key


def _reported_merger_completion(
    event_id: str, items: list[ClassifiedItem], events: dict[str, Any], as_of: datetime,
) -> bool:
    """An old issuer-only DART completion can lack the other party.

    Require the same effective date in the named decision, the delivered
    completion and this news. Do not transfer completion across two possible
    mergers of that issuer on the same date.
    """
    pair = re.fullmatch(r"event:deal:([^|]+)\|([^|]+)\|merger", event_id)
    decision = events.get(event_id)
    if (not pair or not decision or "filing:merger-decision" not in decision.get("facts", [])
            or not decision.get("last_sent") or not _entry_is_recent(decision, as_of)
            or any(row.item.origin == "dart" for row in items)):
        return False
    dates = set()
    for row in items:
        for year, month, day in re.findall(
            r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일(?:을|이)?\s*합병\s*기일",
            row.item.title + " " + (row.item.raw_snippet or ""),
        ):
            try:
                date = datetime(int(year or as_of.year), int(month), int(day)).date()
                if not year and date > as_of.date():
                    date = date.replace(year=date.year - 1)
            except ValueError:
                continue
            if date > as_of.date():
                return False
            dates.add("deal-field:effective-date:" + _stable_material_value_digest(
                date.isoformat(), field_label="effective-date",
            ))
    if len(dates) != 1 or not dates.issubset(decision.get("observed_facts", [])):
        return False
    issuers = _merger_decision_issuers(decision)
    if len(issuers) != 1:
        return False
    completion_family = f"dart:family:{issuers.pop()}:합병등종료보고서합병"
    for issuer in pair.groups():
        same_date = [
            (key, set(entry.get("facts", []))) for key, entry in events.items()
            if entry.get("last_sent") and dates.issubset(entry.get("observed_facts", []))
            and "party:" + issuer in entry.get("facts", []) and _entry_is_recent(entry, as_of)
        ]
        decisions = {key for key, facts in same_date if "filing:merger-decision" in facts}
        if decisions == {event_id} and any(
            key.startswith("event:article:") and {"filing:deal-completion", "status:completed"} <= facts
            and completion_family in events[key].get("observed_family_keys", [])
            and {f for f in facts if f.startswith("party:")} == {"party:" + issuer}
            for key, facts in same_date
        ):
            return True
    return False


def _annotate_uncertain_enforcement_republication(
    clusters: list[IssueCluster], previous_events: dict[str, Any],
    receipt_facts: dict[str, set[str]], as_of: datetime,
) -> None:
    """Request review of a possible repeat without inventing event identity.

    A generic authority and case count do not establish the same enforcement
    batch. A verified prior delivery, matching action/category and a close
    publication date can flag the uncertainty, but never suppress or merge it.
    """
    anchors: dict[str, dict[str, Any]] = {}
    for current_id in set(previous_events).union(LEGACY_EVENT_IDS_BY_CURRENT_ID):
        match = re.fullmatch(r"event:enforcement:(ssc):(\d{4}-\d{2}-\d{2}):insider-information:meeting-\d+:cases-(\d+)", current_id)
        if not match:
            continue
        for prior_id in (current_id, *LEGACY_EVENT_IDS_BY_CURRENT_ID.get(current_id, ())):
            entry = previous_events.get(prior_id)
            if not isinstance(entry, dict) or not entry.get("last_sent") or not _entry_is_recent(entry, as_of):
                continue
            if prior_id != current_id and not _legacy_event_mapping_is_compatible(current_id, prior_id, entry):
                continue
            if not any("status:regulatory-criminal-referral" in receipt_facts.get(value, set()) for value in _entry_url_hashes(entry)):
                continue
            anchors[current_id] = {"date": datetime.fromisoformat(match[2]).date(), "count": int(match[3])}
    for cluster in clusters:
        for item in cluster.items:
            item.item.metadata.pop("_history_duplicate_review", None)
        if not history_event_id(cluster).startswith("event:article:"):
            continue
        candidates: set[str] = set()
        for item in cluster.items:
            title, snippet = item.item.title, item.item.raw_snippet
            if not is_transaction_enforcement_event(title, snippet) or not item.item.published_at:
                continue
            if "status:regulatory-criminal-referral" not in _regulatory_enforcement_facts(title, snippet):
                continue
            text = f"{title} {snippet}"
            if not re.search(r"미공개\s*(?:중요\s*)?정보|내부자\s*거래", text):
                continue
            if not re.search(r"금융당국|증선위|증권선물위원회", title):
                continue
            if re.search(r"금감원|금융감독원|경찰|공정위|미국|중국|일본|SEC|금융청", title):
                continue
            counts = {int(value) for value in re.findall(r"(?:불공정\s*거래\s*)?(\d+)\s*건(?:을|의|에|\s|[·…,.])", text)}
            if len(counts) != 1:
                continue
            published = _as_kst(item.item.published_at)
            action_days = {int(day) for day in re.findall(r"(?<!\d)(\d{1,2})일.{0,25}(?:고발|통보|의결|회의)", text)}
            explicit_dates = re.findall(r"20\d{2}[-./]\d{1,2}[-./]\d{1,2}|(?:20\d{2}\s*년\s*)?\d{1,2}\s*월\s*\d{1,2}\s*일", text)
            if explicit_dates:
                continue  # A full date requires an exact, separately parsed event.
            for event_id, anchor in anchors.items():
                anchor_start = datetime.combine(anchor["date"], datetime.min.time(), tzinfo=published.tzinfo)
                elapsed = published - anchor_start
                if not timedelta(0) <= elapsed <= timedelta(hours=48) or counts != {anchor["count"]}:
                    continue
                if action_days and action_days != {anchor["date"].day}:
                    continue
                candidates.add(event_id)
        if candidates:
            review = {
                "candidate_event_ids": sorted(candidates),
                "matched_evidence": ["same_explicit_case_count", "same_misconduct_category:insider-information", "same_action:criminal-referral", "published_within_48h"],
                "missing_evidence": ["meeting_or_action_date", "specific_case_identity"],
                "prior_delivery_verified": True,
            }
            for item in cluster.items:
                item.item.metadata["_history_duplicate_review"] = review


def _delivered_ipo_roundup_facts(receipt_dir: Path, as_of: datetime) -> dict[str, set[str]]:
    """Recover visible IPO milestones missed by older per-issuer recording.

    An observed alias is insufficient: it may have appeared only behind a
    generic related-article link. Read the successful delivery receipt's exact
    numbered title, verify its stored digest and time, and infer only the
    shared milestone explicitly shown beside all named issuers.
    """

    result: dict[str, set[str]] = {}
    if not receipt_dir.is_dir():
        return result
    for path in sorted(receipt_dir.glob("*/*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("status") != "delivered" or payload.get("channel") != "telegram":
                continue
            sent_at = _parse_ledger_timestamp(payload.get("sent_at"))
            if not timedelta(0) < as_of - sent_at <= EVENT_REUSE_AFTER:
                continue
            messages = payload.get("delivery", {}).get("messages", [])
            for message in messages:
                text = message.get("text", "")
                if hashlib.sha256(text.encode("utf-8")).hexdigest() != message.get("sha256"):
                    continue
                for line in text.splitlines():
                    visible = _receipt_card_title(line)
                    numbered = re.match(r"^\d+\.\s+(.+)$", visible)
                    if not numbered:
                        continue
                    title = numbered.group(1)
                    issuers = explicit_ipo_roundup_title_issuers(title)
                    facts = _capital_market_status_facts(title)
                    if not issuers and facts == {"status:ipo-registration-filed"}:
                        issuer = _visible_ipo_registration_issuer(title)
                        issuers = [issuer] if issuer else []
                    if not issuers or len(facts) != 1:
                        continue
                    for issuer in issuers:
                        company = canonical_company_name(issuer)
                        if company:
                            result.setdefault(f"event:capital-market:{company}:ipo", set()).update(facts)
        except (OSError, ValueError, TypeError, AttributeError, EventLedgerError):
            # Optional migration evidence fails open. It must never invent a
            # sent baseline when a receipt is incomplete or malformed.
            continue
    return result


def _visible_ipo_registration_issuer(title: str) -> str:
    """A single visible IPO issuer whose new filing predated issuer IDs."""

    if not re.search(r"\bipo\b|기업공개|상장|코스닥|코스피", title, re.IGNORECASE):
        return ""
    cleaned = re.sub(r"^\s*(?:\[[^]]+\]\s*)*(?:['\"‘“][^'\"’”]+['\"’”]\s*)?", "", title)
    match = re.match(
        r"(?P<issuer>[가-힣A-Za-z0-9&.+]{2,40})\s*[,，]\s*"
        r"(?:(?:코스닥|코스피)\s*상장\s*(?:향한\s*)?)?"
        r"증권신고서\s*(?:제출|접수)", cleaned,
    )
    return canonical_company_name(match.group("issuer")) if match else ""


def _delivered_semantic_facts_by_url(
    receipt_dir: Path, as_of: datetime, *,
    delivered_cards: list[tuple[str, str, datetime]] | None = None,
    transfer_receipts: list[TransferReceipt] | None = None,
    transfer_owners: dict[str, set[str]] | None = None,
) -> dict[str, set[str]]:
    """Recover only semantics visible in a verified prior delivery.

    Older parsers missed responses and funding rounds or labelled enforcement
    news as transactions. A matched event alone cannot prove a fact was sent;
    its title, primary article URL, receipt digest, and strictly earlier
    delivery time must agree.
    """

    result: dict[str, set[str]] = {}
    if not receipt_dir.is_dir():
        return result
    for path in sorted(receipt_dir.glob("*/*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("status") != "delivered" or payload.get("channel") != "telegram":
                continue
            sent_at = _parse_ledger_timestamp(payload.get("sent_at"))
            if not timedelta(0) < as_of - sent_at <= EVENT_REUSE_AFTER:
                continue
            for message in payload.get("delivery", {}).get("messages", []):
                text = message.get("text", "")
                if hashlib.sha256(text.encode("utf-8")).hexdigest() != message.get("sha256"):
                    continue
                # Old cards linked the numbered headline itself. New cards put
                # a plain headline above a dedicated primary-source link.
                for card in re.split(r"(?m)(?=^\d+\.\s)", text):
                    lines = card.splitlines()
                    if not lines:
                        continue
                    title = _receipt_card_title(lines[0])
                    if not re.match(r"^\d+\.\s", title):
                        continue
                    primary_link = re.search(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', lines[0])
                    if not primary_link:
                        primary_link = next((match for line in lines[1:]
                            if (match := re.search(r'<a\s+href="([^"]+)"[^>]*>원문\s*(?:열기|보기)[^<]*</a>', line))), None)
                    if (delivered_cards is not None and primary_link
                            and as_of - sent_at <= timedelta(days=7) and len(delivered_cards) < 1000):
                        delivered_cards.append((re.sub(r"^\d+\.\s+", "", title),
                            html.unescape(primary_link.group(1)), sent_at))
                    if primary_link and transfer_receipts is not None and transfer_owners:
                        url = html.unescape(primary_link.group(1))
                        delivered = payload.get("briefing", {}).get("delivered_event_facts")
                        if isinstance(delivered, dict):
                            append_transfer_receipt(
                                transfer_receipts, transfer_owners.get(event_url_hash(url), set()), delivered,
                                re.sub(r"^\d+\.\s+", "", title), url, sent_at,
                            )
                    fact = "status:failure-rebutted" if is_deal_failure_rebuttal(title) else _deal_disclaimer_status_fact(title)
                    facts = {fact} if fact else set()
                    if month := visible_diligence_month(title, sent_at):
                        facts.add(month)
                    if is_transaction_enforcement_event(title):
                        facts.update(_regulatory_enforcement_facts(title, ""))
                    elif failure_is_transaction_outcome(title):
                        facts.add("status:failed")
                    funding_title = re.sub(r"^\d+\.\s+", "", title)
                    if purchase := visible_priced_purchase_contract(funding_title):
                        buyer, price = purchase
                        for line in lines[1:]:
                            stake = re.match(r"^-\s*([\w&]+)\s+지분\s*([\d.]+)%\s*취득", _receipt_card_title(line))
                            if stake and (target := canonical_company_name(stake[1])):
                                facts.add(f"receipt:purchase-contract:{buyer}|{target}|{price}|{stake[2]}")
                    funding_lead = LEADING_COUNTERPARTY_RE.match(funding_title)
                    funding_rounds = _round_facts(funding_title)
                    funding_recipient = explicit_funding_recipient(funding_title)
                    if (funding_lead or funding_recipient) and len(funding_rounds) == 1 and FUNDING_ACTION_RE.search(funding_title):
                        subject = _normalize_funding_subject(canonical_company_name(funding_recipient or funding_lead.group("party")))
                        if subject and subject not in AMBIGUOUS_FUNDING_SUBJECTS:
                            facts.update(funding_rounds)
                            facts.add("funding-subject:" + subject)
                            for tranche in re.findall(r'(?:시리즈\s*[a-f]|series\s*[a-f])\s*(?:라운드\s*)?(\d{1,2})\s*차', funding_title, flags=re.IGNORECASE):
                                facts.add('round-tranche:' + str(int(tranche)))
                    for source in re.finditer(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', card):
                        source_url = html.unescape(source.group(1))
                        label = html.unescape(re.sub(r"<[^>]*>", "", source.group(2)))
                        if urlsplit(source_url).hostname == "dart.fss.or.kr" and re.search(r"원문|공시|타법인|주요사항", label):
                            result.setdefault(event_url_hash(source_url), set()).add("provenance:linked-dart")
                    if not facts:
                        continue
                    link = re.search(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', lines[0])
                    if not link:
                        link = next((match for line in lines[1:]
                            if (match := re.search(r'<a\s+href="([^"]+)"[^>]*>원문\s*(?:열기|보기)[^<]*</a>', line))), None)
                    if link and (url_hash := event_url_hash(html.unescape(link.group(1)))):
                        result.setdefault(url_hash, set()).update(facts)
        except (OSError, ValueError, TypeError, AttributeError, EventLedgerError):
            continue
    return result


def _receipt_card_title(line: str) -> str:
    """Visible card headline from a sent line.

    Cards may append a display-only note after the bold headline (an amount
    tag such as " · 약 850억 원 거론"). Only the numbered bold headline is the
    title; older cards that linked the headline keep the whole line.
    """
    number = re.match(r"^\s*(\d+\.\s+)<b>(.*?)</b>", line)
    if number:
        return html.unescape(number.group(1) + re.sub(r"<[^>]*>", "", number.group(2))).strip()
    return html.unescape(re.sub(r"<[^>]*>", "", line)).strip()


def _receipt_conditional_failure_exclusions(
    cards: list[tuple[str, str, datetime]],
    events: dict[str, Any],
    ids_by_url_hash: dict[str, set[str]],
) -> dict[str, set[str]]:
    """Correct a conditional failure or demand only in the comparison view.

    The receipt parser already verified delivery, digest and recency. An old
    failed fact is invalidated only when its own source URL was delivered in
    the entry's latest sent batch and that headline explicitly states a
    contingency or third-party demand. A verified actual failure vetoes
    the correction; a later real failed delivery therefore remains a baseline.
    """
    conditional: set[str] = set()
    asserted: set[str] = set()
    for title, url, sent_at in cards:
        for event_id in ids_by_url_hash.get(event_url_hash(url), ()):
            entry = events.get(event_id)
            if not isinstance(entry, dict) or "status:failed" not in entry.get("facts", []):
                continue
            if failure_is_transaction_outcome(title):
                asserted.add(event_id)
            if (entry.get("last_sent")
                    and abs(_parse_ledger_timestamp(entry["last_sent"]) - sent_at) <= timedelta(minutes=2)
                    and re.search(r"인수|매각|합병|공개\s*매수|계약|협상", title)
                    and (has_only_conditional_failure(title) or merger_withdrawal_demand(title))):
                conditional.add(event_id)
    return {event_id: {"status:failed"} for event_id in conditional - asserted}


def _receipt_transaction_signature(item: ClassifiedItem) -> tuple[str, str, str] | None:
    """Require two explicit parties, never a company-only history alias."""
    from newsclipper.company_extractor import (
        COMPANY_CORE, headline_control_sale_parties, personal_stake_transaction_parties,
    )

    title, snippet = item.item.title, item.item.raw_snippet
    # Some issuer names have two words in both languages (ams OSRAM /
    # ams 오스람). Only accept the text between the named buyer and an
    # explicit percentage acquisition; retain the ratio to distinguish legs.
    if stake := headline_percentage_purchase(title):
        buyer, target, percentage = stake
        return buyer, target, "stake:" + percentage
    # A sent headline can use a quoted brand instead of the legal issuer.
    # Bind it to this buyer and a whole-company acquisition only. Compare
    # the actual displayed terms below, never the parent company's ledger.
    if (item.item.origin != "dart" and "인수" in title
            and not re.search(r"자회사|지분|계열사|사업부|분리매각|공개매수|추가\s*인수|%", title)):
        from newsclipper.transaction_pairs import transaction_pair, verified_target_name
        pair = transaction_pair({"title": title})
        if pair and verified_target_name(*pair):
            return *pair, "acquisition"
    if item.item.origin != "dart" and (inquiry := acquisition_inquiry_evidence(title, snippet)):
        if inquiry["role"] == "disclosure":
            return compact_entity_text(inquiry["actor"]), compact_entity_text(inquiry["target"]), "acquisition"
        return None
    consortium = issuer_led_consortium_evidence(title, snippet)
    if consortium:
        buyers = sorted(canonical_company_name(str(value)) for value in consortium['buyers'])
        target = canonical_company_name(str(consortium['target']))
        if target and all(buyers):
            return '|'.join(buyers), target, 'acquisition'
    unit = item.item.metadata.get("canonical_business_unit") or item.item.metadata.get("business_unit_evidence")
    if isinstance(unit, dict):
        buyer = canonical_company_name(str(unit.get("buyer") or ""))
        seller = canonical_company_name(str(unit.get("seller") or ""))
        labels = [str(unit.get("asset") or ""), *map(str, unit.get("asset_aliases", []))]
        qualifiers = {
            re.sub(r"(?:특수)?(?:사업부문|영업부문|사업부|사업)$", "", re.sub(r"\s+", "", value))
            for value in labels
        } - {"", "특수"}
        # Owner-qualified assets prevent two units sold by the same companies
        # from inheriting one another's delivery history. Generic units alone
        # cannot borrow a specific unit's receipt facts.
        if buyer and seller and buyer != seller and len(qualifiers) == 1:
            return buyer, seller + next(iter(qualifiers)) + "사업", "business-transfer"
        return None
    roles = item.item.metadata.get("transaction_party_roles", {})
    buyers = {canonical_company_name(value) for value in roles.get("buyer", [])}
    targets = {canonical_company_name(value) for value in roles.get("target", [])}
    personal = personal_stake_transaction_parties(title, snippet)
    if personal:
        buyers, targets = {canonical_company_name(personal[0])}, {canonical_company_name(personal[1])}
    if not buyers or not targets:
        # A quoted description before the buyer can hide its role from the
        # original parser. Recover only this explicit two-party review.
        review = re.match(
            rf"^(?:\[[^]]+\]\s*)?(?:['‘“\"][^'’”\"]+['’”\"]\s+)?(?P<buyer>{COMPANY_CORE})\s*[,，]\s*"
            rf"(?:[\w-]+\s+)?브랜드\s+['‘“\"](?P<brand>{COMPANY_CORE})['’”\"]\s+인수\s*검토",
            title,
        )
        if review:
            pair = (canonical_company_name(review["buyer"]), canonical_company_name(review["brand"]))
            if not (buyers - {pair[0]} or targets - {pair[1]}) and all(pair) and pair[0] != pair[1]:
                return pair[0], pair[1], "acquisition"
    all_share = bool(re.search(r"(?:전량|전액)?\s*주식교환\s*(?:합병|인수)", title))
    if all_share and (len(buyers) != 1 or len(targets) != 1):
        pair = re.match(rf"^(?P<buyer>{COMPANY_CORE})\s*[,，]\s*(?P<target>{COMPANY_CORE})(?:와|과)\s", title)
        if pair:
            buyers = {canonical_company_name(pair.group("buyer"))}
            targets = {canonical_company_name(pair.group("target"))}
    if len(buyers) != 1 or len(targets) != 1 or not all(buyers | targets) or buyers == targets:
        return None
    if personal or re.search(r"공개\s*매수", title):
        family = "stake"
    elif re.search(r"인수|양수", title) or all_share:
        family = "acquisition"
    elif (item.story_role == "transaction"
          and (sale_pair := headline_control_sale_parties(title))
          and buyers == {canonical_company_name(sale_pair[0])}
          and targets == {canonical_company_name(sale_pair[1])}
          and not re.search(r"지난해|작년|과거|당시|전년|매각\s*(?:했던|한\s*후|이후)", title)):
        # Target-led control sales and acquisitions describe the same deal
        # only when the headline binds both roles. An unscoped sale mention
        # or background company cannot bridge an old, polluted event ID.
        family = "acquisition"
    else:
        return None
    return next(iter(buyers)), next(iter(targets)), family


def _receipt_analysis_signature(
    item: ClassifiedItem, *, delivered_headline: bool = False,
) -> tuple[str, str] | None:
    """Match an identical named-company analysis, preserving dated event IDs."""
    from newsclipper.company_extractor import COMPANY_CORE, clean_company_candidate

    if not delivered_headline and (item.event_type != "governance" or item.story_role != "analysis"):
        return None
    title = re.sub(r"\s+", " ", html.unescape(item.item.title)).strip()
    subject = re.match(
        rf"^\[(?P<company>{COMPANY_CORE})\s+(?:인적분할|물적분할)(?=\s|[,，\]])",
        title,
    )
    if not subject or not (name := clean_company_candidate(subject.group("company"))):
        return None
    return canonical_company_name(name), title


def _receipt_corrected_event_signature(item: ClassifiedItem) -> tuple[str, str] | None:
    """Recognize only an evidenced actor event or issuer self-tender.

    These are not company-only aliases for all M&A. Personnel requires the
    same named departing executive. Self-tender excludes a director's purchase
    and external targets; price, stake and outcome remain material facts.
    """
    from newsclipper.event_semantics import self_tender_issuer
    from newsclipper.company_extractor import governance_succession_evidence

    if item.item.origin != "dart" and (inquiry := acquisition_inquiry_evidence(item.item.title, item.item.raw_snippet)):
        if inquiry["role"] == "analysis":
            return "inquiry-analysis", "|".join((compact_entity_text(inquiry["actor"]),
                                                  compact_entity_text(inquiry["target"]), inquiry["angle"]))
    rumor = subsidiary_sale_rumor_evidence(item.item.title, item.item.raw_snippet)
    if rumor:
        return 'local-bank-sale-rumor', rumor['jurisdiction'] + '|' + canonical_company_name(rumor['target'])
    personnel = _current_named_executive_departure(item)
    if personnel:
        return "personnel", personnel[0]
    succession = governance_succession_evidence(item.item.title, item.item.raw_snippet)
    if succession.get("company") and succession.get("recipient"):
        # Never infer the recipient from the company alone. A different named
        # beneficiary is a different event even when every other word matches.
        return "succession", "|".join((
            canonical_company_name(succession["company"]),
            succession.get("donor", ""), succession["recipient"], succession.get("method", ""),
        ))
    issuer = canonical_company_name(self_tender_issuer(item.item.title, item.item.raw_snippet))
    if issuer:
        return "issuer-self-tender", issuer
    return None


def _sent_inquiry_pair(title: str, sent_entries: dict[str, Any]) -> tuple[str, str] | None:
    inquiry = acquisition_inquiry_evidence(title)
    if inquiry:
        if inquiry["role"] == "disclosure":
            return compact_entity_text(inquiry["actor"]), compact_entity_text(inquiry["target"])
        return None
    # A company-prefixed person's name may need the original snippet to
    # resolve. A corrected sent ID can supply its roles if the prior card
    # actually displayed the inquiry and still names both parties.
    if not re.search(r"인수.{0,12}(?:타진|검토)", title):
        return None
    visible = compact_entity_text(title)
    pairs = set()
    for event_id, entry in sent_entries.items():
        match = re.fullmatch(r"event:deal:([^|:]+)\|([^|:]+)\|acquisition-inquiry", event_id)
        if (match and "status:acquisition-inquiry" in entry.get("facts", [])
                and all(name in visible for name in match.groups())):
            pairs.add(match.groups())
    return next(iter(pairs)) if len(pairs) == 1 else None


def _operator_purchase_evidence(
    event_id: str, items: list[ClassifiedItem],
) -> tuple[str, str, str, str] | None:
    """Resolve a brand-led purchase only for the buyer and legal entity in this story."""
    if not any(
        "운영사" in row.item.title or "운영사" in (row.item.raw_snippet or "") for row in items
    ):
        return None
    if event_id.startswith("event:ownership-transfer:"):
        brand = event_id.removeprefix("event:ownership-transfer:")
    elif event_id.startswith("event:article:") and len(items) == 1:
        # A lone story may lack a transaction ID. Require the headline
        # itself to identify the acquired brand's operator as the object.
        match = re.match(
            r"^[\w&]+\s*[,，]\s*['‘“\"]?([\w&]+)['’”\"]?\s+운영사(?:인)?\s+[^…|]{1,55}?\s+인수",
            items[0].item.title,
        )
        if not match:
            return None
        brand = compact_entity_text(match[1])
    else:
        return None
    buyers, operators, prices = set(), set(), set()
    relation = re.compile(
        rf"(?<!\w){re.escape(brand)}['’”\"]?\s+운영사(?:인)?\s+['‘“\"]?([\w&]+)", re.I,
    )
    for row in items:
        title = row.item.title
        if row.item.origin == "dart":
            continue
        snippet = row.item.raw_snippet or ""
        if (re.search(r"상표권|브랜드권|판권|영업권", title)
                or re.search(r"(?:옛|전)\s*운영사|운영사\s*변경", title + " " + snippet)):
            return None
        for text in (title, snippet):
            for match in relation.finditer(text):
                # The next token may be a price or '지분', not a company.
                if name := canonical_company_name(match[1].removesuffix("의")):
                    operators.add(name)
        actor = _headline_actor(title)
        if not actor or actor[0] != "buyer" or brand not in compact_entity_text(title):
            continue
        buyer = actor[1]
        buyers.add(canonical_company_name(buyer))
        prices.update("price:" + canonical_korean_won_amount(a.eok) for a in iter_korean_won_amounts(title))
        if not re.search(rf"{re.escape(brand)}['’”\"]?\s+운영사", title, flags=re.I):
            continue
        for owner in re.finditer(
            rf"(?<!\w){re.escape(buyer)}(?:은|는|이|가)\s+([\w&]+)의\s+최대주주",
            snippet, flags=re.I,
        ):
            operators.add(canonical_company_name(owner[1]))
    if len(buyers) != 1 or len(operators) != 1 or len(prices) != 1:
        return None
    buyer, operator = buyers.pop(), operators.pop()
    if not buyer or not operator or len({buyer, brand, operator}) != 3:
        return None
    return buyer, brand, operator, prices.pop()


def _issuer_response_pair(items: list[ClassifiedItem], parties: list[str]) -> tuple[str, str] | None:
    """Both parties of a current issuer's own response must be visible in its headline."""
    observed = set()
    for row in items:
        title = row.item.title
        if row.item.origin == "dart" or "인수설" not in title or not _deal_disclaimer_status_fact(title):
            continue
        actor = _headline_actor(title)
        if not actor or actor[0] != "buyer" or actor[1] not in parties:
            continue
        target = next((name for name in parties if name != actor[1]), "")
        if (not clean_company_candidate(target) or target in _HEADLINE_BRIDGE_GENERIC
                or re.search(r"(?:업체|기업|회사|제조사|대상|매물|플랫폼)$", target)):
            continue
        if re.search(rf"(?<![\w]){re.escape(target)}(?:의|을|를)?\s+인수설", title, re.I):
            observed.add((actor[1], target))
    return next(iter(observed)) if len(observed) == 1 else None


def _issuer_own_sale_response(title: str) -> tuple[str, str] | None:
    """An issuer explicitly responding to its own controlling-stake sale."""
    match = re.match(r"^([\w&]+)\s*[,，]?\s+경영권\s+매각(?:설|\s*추진)", title)
    if match and re.search(r"(?:회사\s*측|회사|사측)(?:은|는)?\s*[“'\"]", title):
        subject = canonical_company_name(match[1])
        status = _deal_disclaimer_status_fact(title)
        if subject and status:
            return subject, status
    return None


def _receipt_identity_comparison_facts(
    cards: list[tuple[str, str, datetime]],
    current_items: dict[str, list[ClassifiedItem]], events: dict[str, Any],
    ids_by_url_hash: dict[str, set[str]],
    *, as_of: datetime | None = None,
) -> dict[str, set[str]]:
    """Rebuild a comparison baseline from actual delivered headline evidence.

    Corrected entity parsing may replace a polluted old ID while a new publisher
    repeats the same deal. Only a successful, digest-verified receipt, a primary
    URL owned by a ledger entry sent in that batch, and an exact bilateral party
    match bridge that change. A named split-analysis also requires its entire
    headline to match; its dated ID policy remains unchanged. No old entry's
    unscoped facts are imported. Parsing
    is bounded to 1,000 recent cards and each source/title is parsed only once.
    """
    wanted: dict[tuple[str, str, str], set[str]] = {}
    known_transfers = {
        key for key in current_items if key.startswith("event:ownership-transfer:") and key in events
    }
    named_deal_parties = {
        event_id: match[1].split("|") for event_id in current_items
        if (match := re.fullmatch(r"event:deal:([^:|]+\|[^:|]+)\|acquisition", event_id))
        and event_id in events
    }
    issuer_responses = {
        event_id: pair for event_id, parties in named_deal_parties.items()
        if (pair := _issuer_response_pair(current_items[event_id], parties))
        and not {"status:unconfirmed", "status:denied"}.intersection(events[event_id].get("facts", []))
    }
    own_sale_responses = {}
    for event_id, items in current_items.items():
        if event_id.startswith("event:ownership-transfer:"):
            target = canonical_company_name(event_id.removeprefix("event:ownership-transfer:"))
            for row in items:
                response = _issuer_own_sale_response(row.item.title)
                if response and response[0] == target:
                    own_sale_responses.setdefault(response, set()).add(event_id)
    wanted_analyses: dict[tuple[str, str], set[str]] = {}
    wanted_corrections: dict[tuple[str, str], set[str]] = {}
    inquiry_commentaries: dict[tuple[str, str], list[ClassifiedItem]] = {}
    inquiry_steps: dict[tuple[str, str], set[str]] = {}
    wanted_owner_results: dict[tuple[str, str], set[str]] = {}
    wanted_scopes: dict[tuple[str, str], set[str]] = {}
    owned_raises: dict[tuple[tuple[str, str], str], str] = {}
    wanted_bridges: dict[str, tuple[list[set[str]], str, set[str], list[str]]] = {}
    merger_reviews: dict[str, set[str]] = {}
    # Older cards could acquire a failed-sale ID when the first half of the
    # headline described an earlier auction. Only compare an actual bilateral
    # merger review, never a general sale or a new decision on the merger.
    reviewed_merger_ids = {
        event_id for event_id, items in current_items.items()
        if event_id.endswith("|merger") and (review := proposal(items))
        and "status:merger-review" in review["facts"]
    }
    signed_exchanges = {
        event_id: tuple(event_id.split(":")[-1].split("|")) for event_id in current_items
        if re.fullmatch(r"event:exchange:signed:\d{8}\|\d{8}", event_id)
    }
    prior_decisions: dict[str, list[tuple[datetime, str, str]]] = {}
    operator_purchases = {
        event_id: evidence for event_id, items in current_items.items()
        if (evidence := _operator_purchase_evidence(event_id, items))
    }
    bridged_cards: dict[str, tuple[datetime, str, str]] = {}
    for event_id, items in current_items.items():
        # A source-named person need not resolve as a company. Bridge an
        # otherwise unscoped signing/closing only to a verified sent inquiry
        # with the exact same inquirer and target in the same order.
        if event_id.startswith("event:funding:") and ":amount:" in event_id:
            for row in items:
                pair = owned_funding_parties(row.item.title)
                if pair and explicit_funding_recipient(row.item.title, row.item.raw_snippet) == pair[1]:
                    amount = event_id.split(":", 3)[-1]
                    owned_raises[pair, amount] = event_id
        if event_id.startswith("event:article:") and len(items) == 1:
            step = re.fullmatch(r"([가-힣A-Za-z0-9&.]+)\s*[,，]\s*([가-힣A-Za-z0-9&.]+)\s+"
                                r"인수\s*(?:(?:본)?계약\s*체결|완료|종결)[.!]?", items[0].item.title.strip())
            if step:
                pair = (compact_entity_text(step[1]), compact_entity_text(step[2]))
                inquiry_steps.setdefault(pair, set()).add(event_id)
        for item in items:
            item.item.metadata.pop("_prior_inquiry_report", None)
            inquiry = acquisition_inquiry_evidence(item.item.title, item.item.raw_snippet)
            if item.item.origin != "dart" and inquiry.get("role") == "analysis":
                pair = (compact_entity_text(inquiry["actor"]), compact_entity_text(inquiry["target"]))
                inquiry_commentaries.setdefault(pair, []).append(item)
        scoped = {_receipt_process_or_funding_scope(item) for item in items}
        scoped.discard(None)
        if len(scoped) == 1:
            scope = next(iter(scoped))
            if ((scope[0] in {'sale-process', 'minority-sale'} and event_id == 'event:ownership-transfer:' + scope[1])
                    or (scope[0] == 'funding' and event_id.startswith('event:funding:' + scope[1] + ':'))
                    or (scope[0] == 'funding' and event_id == 'event:funding:' + scope[1])):
                wanted_scopes.setdefault(scope, set()).add(event_id)
                if scope[0] == 'funding':
                    # A source can prove that yesterday's brand-led raise and
                    # today's legal-name raise have the same recipient. Scope
                    # this bridge to the verified receipt and same round below;
                    # never register the brand as a global company alias.
                    relations = [funding_operator_evidence(item.item.title, item.item.raw_snippet) for item in items]
                    for relation in relations:
                        if relation and canonical_company_name(relation['operator']) == scope[1]:
                            wanted_scopes.setdefault(('funding', canonical_company_name(relation['brand'])), set()).add(event_id)
        owner_pairs = {
            tuple(canonical_company_name(value) for value in pair) if pair else None
            for item in items
            for pair in [largest_shareholder_change_parties(item.item.title, item.item.raw_snippet)]
        }
        if len(owner_pairs) == 1 and None not in owner_pairs:
            wanted_owner_results.setdefault(next(iter(owner_pairs)), set()).add(event_id)
        corrections = {_receipt_corrected_event_signature(item) for item in items}
        if len(corrections) == 1 and None not in corrections:
            wanted_corrections.setdefault(next(iter(corrections)), set()).add(event_id)
        if event_id.startswith("event:governance-analysis:"):
            analysis_signatures = [_receipt_analysis_signature(item) for item in items]
            if analysis_signatures and all(analysis_signatures) and len(set(analysis_signatures)) == 1:
                wanted_analyses.setdefault(analysis_signatures[0], set()).add(event_id)
            continue
        if (bridge := _headline_bridge_candidate(event_id, items, events, ids_by_url_hash)):
            wanted_bridges[event_id] = bridge
        for row in items:
            if re.search(r"(?:합병|통합)\s*(?:검토|논의)", row.item.title):
                if key := _coordinated_affiliate_merger_key(row):
                    merger_reviews.setdefault(key, set()).add(event_id)
        if not event_id.startswith(("event:deal:", "event:ownership-transfer:")):
            continue
        signatures = {signature for item in items if (signature := _receipt_transaction_signature(item))}
        if len(signatures) == 1:
            wanted.setdefault(next(iter(signatures)), set()).add(event_id)
    if not (wanted or wanted_analyses or wanted_corrections or wanted_owner_results or wanted_scopes
            or inquiry_steps or wanted_bridges or named_deal_parties or operator_purchases or merger_reviews
            or signed_exchanges or reviewed_merger_ids or known_transfers or own_sale_responses or owned_raises) or not cards:
        return {}
    current_time = as_of or (max(sent_at for _title, _url, sent_at in cards) if cards else None)
    from newsclipper.classifier import classify_item
    from newsclipper.config import load_queries

    queries = load_queries()
    result: dict[str, set[str]] = {}
    seen: set[tuple[str, str]] = set()
    for title, url, sent_at in cards:
        url_hash = event_url_hash(url)
        if (url_hash, title) in seen:
            continue
        seen.add((url_hash, title))
        sent_entries = {
            key: entry for key in ids_by_url_hash.get(url_hash, ())
            if isinstance((entry := events.get(key)), dict) and entry.get("last_sent")
            and abs(_parse_ledger_timestamp(entry["last_sent"]) - sent_at) <= timedelta(minutes=2)
        }
        if not sent_entries:
            continue
        # A legacy receipt can be indexed under the parent. Match both
        # parties and the precise round amount before restoring that fact.
        if owned_raises and timedelta(0) < current_time - sent_at <= FUNDING_NEWS_WINDOW:
            pair = owned_funding_parties(title)
            if pair and not _round_facts(title):
                amounts = _funding_material_amount_discriminators(title)
                if len(amounts) == 1:
                    amount = next(iter(amounts))
                    if funding_id := owned_raises.get((pair, amount)):
                        result.setdefault(funding_id, set()).add(amount)
        # A legacy short-name ledger can omit the issuer's actual public
        # response. Compare only the same quoted response about its own sale.
        if own_sale_responses and timedelta(0) < current_time - sent_at <= HEADLINE_BRIDGE_WINDOW:
            old_response = _issuer_own_sale_response(title)
            if old_response in own_sale_responses and any(
                key.startswith("event:ownership-transfer:")
                and canonical_company_name(key.removeprefix("event:ownership-transfer:")) == old_response[0]
                for key in sent_entries
            ):
                for event_id in own_sale_responses[old_response]:
                    result.setdefault(event_id, set()).add(old_response[1])
        # A response to a reported resale should point back to the actual
        # headline that readers saw. Require its same ledger owner, sent
        # timestamp, primary URL and named target as well as the sale action.
        for event_id in known_transfers.intersection(sent_entries):
            sale = current_items[event_id][0].item.metadata.get("_corroborated_sale_target") or {}
            if (sale.get("kind") == "resale_response" and sale["target"] in compact_entity_text(title)
                    and "재매각" in title and not _deal_disclaimer_status_fact(title)
                    and current_time - sent_at <= HEADLINE_BRIDGE_WINDOW
                    and (event_id not in bridged_cards or bridged_cards[event_id][0] < sent_at)):
                bridged_cards[event_id] = (sent_at, title, url)
        # An older headline can have a legacy ID in the receipt while its URL
        # belongs to the corrected buyer/target ledger. Link only the actual
        # transaction talks, without importing a press estimate as new terms.
        for event_id in issuer_responses.keys() & sent_entries.keys():
            buyer, target = issuer_responses[event_id]
            if (timedelta(0) < current_time - sent_at <= HEADLINE_BRIDGE_WINDOW
                    and _headline_actor(title) == ("buyer", buyer)
                    and re.search(rf"(?<!\w){re.escape(target)}(?:와|과|의)?\s+인수\s*협상(?=$|[ .…⋯·])", title, re.I)
                    and not re.search(r"부인|미확정|종료|결렬|철회|검토|중단|무산|사실무근|[?？]", title)
                    and not _deal_disclaimer_status_fact(title) and not _price_facts(title)
                    and (event_id not in bridged_cards or bridged_cards[event_id][0] < sent_at)):
                bridged_cards[event_id] = (sent_at, title, url)
        if signed_exchanges and re.search(r"주요사항보고서\(주식교환[ㆍ·]?이전결정\)$", title):
            for entry in sent_entries.values():
                keys = set(entry.get("observed_family_keys", []))
                for key in keys:
                    family = re.fullmatch(r"dart:family:(\d{8}):주요사항보고서주식교환이전결정", key)
                    if family and "dart:receipt:" + family[1] + ":" + url.split("rcpNo=")[-1] in keys:
                        prior_decisions.setdefault(family[1], []).append((sent_at, title, url))
        # Match the brand in the visible signing headline and the operator
        # in the same delivery's legal deal ID. Never alias a brand globally
        # or borrow a later closing, amendment, or other hidden observation.
        for event_id, (buyer, brand, operator, price) in operator_purchases.items():
            source = "event:deal:" + "|".join(sorted((buyer, operator))) + "|acquisition"
            sent = set(sent_entries.get(source, {}).get("facts", []))
            if price not in sent or _headline_actor(title) != ("buyer", buyer):
                continue
            amounts = list(iter_korean_won_amounts(title))
            if {"price:" + canonical_korean_won_amount(a.eok) for a in amounts} != {price}:
                continue
            subject = rf"(?<!\w){re.escape(brand)}['’”\"]?\s+"
            signed = re.search(subject + r"인수\s*(?:본)?계약(?:\s*체결)?(?=$|[.…·,])", title, re.I)
            # Some cards put the signing in the status line under a short
            # "brand + price + acquisition" headline. Require that same
            # legal deal's delivered contract fact, never another card in
            # the same batch or a contract observed only in the article.
            if not signed and not (
                "status:contract" in sent and len(amounts) == 1
                and timedelta(0) < current_time - sent_at <= HEADLINE_BRIDGE_WINDOW
                and re.search(subject + r"(?:약\s*)?$", title[:amounts[0].start], re.I)
                and re.fullmatch(r"\s*에\s*인수[.!]?", title[amounts[0].end:])
            ):
                continue
            result.setdefault(event_id, set()).update({price, "status:contract", "stage:confirmed", "party:" + buyer})
            result[event_id].update(f for f in sent if f.startswith("stake-ratio:"))
        # The prior card itself may have named a legal party before the
        # parser recorded it as a separate fact. Only recover visible names
        # from the same trusted bilateral deal's own recorded delivery.
        # Older cards can omit the buyer from stored facts when the printed
        # signing uses a short name. Credit only that buyer on the exact target.
        if known_transfers and (pair := visible_signed_purchase_parties(title)):
            key = "event:ownership-transfer:" + pair[1]
            if key in known_transfers and key in sent_entries:
                result.setdefault(key, set()).add("party:" + pair[0])
        for event_id in sent_entries.keys() & named_deal_parties.keys():
            for party in named_deal_parties[event_id]:
                if re.search(rf"(?<![가-힣a-z0-9]){re.escape(party)}(?=$|\W|[은는이가의에와과를을])", title, flags=re.I):
                    result.setdefault(event_id, set()).add("party:" + party)
        # The empty snippet is deliberate: metadata and an unseen article body
        # cannot supply facts that the recipient never saw in the sent card.
        projected = classify_item(NewsItem(title, url, urlsplit(url).hostname or "", sent_at, "", "news_search"), queries)
        if (reviewed_merger_ids and timedelta(0) < current_time - sent_at <= HEADLINE_BRIDGE_WINDOW
                and re.search(r"합병\s*(?:검토|논의|추진)(?=$|[\s…⋯,·])", title)
                and not re.search(r"[?？]|부인|가능성|전망|미확정|유보|중단|철회|종료", title)
                and not _deal_disclaimer_status_fact(title)
                and (pair := merger_review_parties(projected))):
            parties = "|".join(sorted(canonical_company_name(name).casefold() for name in pair))
            candidate = f"event:deal:{parties}|merger"
            if candidate in reviewed_merger_ids and (candidate in sent_entries
                    or f"event:deal:{parties}|failed-deal" in sent_entries):
                result.setdefault(candidate, set()).update({"stage:ongoing", "status:merger-review"})
        if merger_reviews and re.search(r"(?:합병|통합)\s*(?:검토|논의)", title):
            for event_id in merger_reviews.get(_coordinated_affiliate_merger_key(projected), ()):
                result.setdefault(event_id, set()).add("stage:ongoing")
        if (inquiry_commentaries or inquiry_steps) and (pair := _sent_inquiry_pair(title, sent_entries)):
            for event_id in inquiry_steps.get(pair, ()):
                result.setdefault(event_id, set()).add("status:acquisition-inquiry")
            for commentary in inquiry_commentaries.get(pair, ()):
                prior = commentary.item.metadata.get("_prior_inquiry_report")
                if url != commentary.item.url and (not prior or prior["sent_at"] < sent_at.isoformat()):
                    commentary.item.metadata["_prior_inquiry_report"] = {
                        "title": title, "url": url, "sent_at": sent_at.isoformat(),
                        "principal": pair[0], "target": pair[1],
                    }
        if re.search(r'(?:당국|감독청).{0,20}공식\s*보고\s*없', title):
            # Older sends did not record the regulator's statement as a fact.
            # Bind its exact visible title and URL to current source-backed
            # bank evidence, never to an unqualified geographic legacy ID.
            for signature, event_ids in wanted_corrections.items():
                if signature[0] != 'local-bank-sale-rumor':
                    continue
                for event_id in event_ids:
                    if any(event_url_hash(row.item.url) == url_hash and row.item.title == title and
                           row.item.metadata.get('subsidiary_sale_rumor_evidence', {}).get('regulator_no_filing')
                           for row in current_items[event_id]):
                        result.setdefault(event_id, set()).add('status:regulator-no-filing')
        scope = _receipt_process_or_funding_scope(projected)
        for event_id in wanted_scopes.get(scope, ()):
            current = current_items[event_id]
            if scope[0] == 'funding':
                # A later separate round cannot borrow a prior round's facts.
                # The sent headline must name the same round; a generic title
                # can bridge only when its exact source belongs to this run.
                current_rounds = set().union(*(funding_headline_rounds(item) for item in current))
                sent_rounds = funding_headline_rounds(projected)
                current_tranches = set().union(*(funding_headline_tranches(item) for item in current))
                sent_tranches = funding_headline_tranches(projected)
                same_source = any(event_url_hash(item.item.url) == url_hash for item in current)
                if sent_rounds and current_rounds and sent_rounds != current_rounds:
                    continue
                if sent_tranches and current_tranches and sent_tranches != current_tranches:
                    continue
                if bool(sent_tranches) != bool(current_tranches) and not same_source:
                    continue
                if not sent_rounds and current_rounds and not same_source:
                    continue
                if not any(item.item.published_at and abs(item.item.published_at - sent_at) <= FUNDING_NEWS_WINDOW for item in current):
                    continue
            visible = material_event_facts([projected])
            result.setdefault(event_id, set()).update(visible or {'status:observed'})
        delivered_owner = largest_shareholder_change_parties(title)
        owner_pair = tuple(canonical_company_name(value) for value in delivered_owner) if delivered_owner else None
        for event_id in wanted_owner_results.get(owner_pair, ()):
            result.setdefault(event_id, set()).update(_delivered_owner_result_comparison_facts(
                title, url, sent_at, current_items[event_id],
            ))
        # A saved headline has no original article body, so today's classifier
        # may conservatively label it review. The current article must be a
        # governance analysis, and the full named-company headline must still
        # match exactly; the verified receipt proves that headline was sent.
        analysis_signature = _receipt_analysis_signature(projected, delivered_headline=True)
        if analysis_signature in wanted_analyses:
            for event_id in wanted_analyses[analysis_signature]:
                result.setdefault(event_id, set()).add("status:observed")
        correction_signature = _receipt_corrected_event_signature(projected)
        if correction_signature in wanted_corrections:
            visible_facts = material_event_facts([projected])
            for event_id in wanted_corrections[correction_signature]:
                result.setdefault(event_id, set()).update(visible_facts or {"status:observed"})
        for event_id, (groups, family, party_facts, titles) in wanted_bridges.items():
            if (current_time is not None and current_time - sent_at > HEADLINE_BRIDGE_WINDOW
                    or not _headline_bridge_matches(groups, family, titles, title, projected)):
                continue
            visible = compact_entity_text(title)
            delivered_names = _headline_bridge_names([projected])
            result.setdefault(event_id, set()).update(material_event_facts([projected]) or {"status:observed"})
            # The delivered headline named these parties; repeating them is
            # not a new counterparty.
            result[event_id].update(
                fact for fact in party_facts
                if (name := compact_entity_text(fact.removeprefix("party:"))) in visible
                or any(len(other) >= 2 and (other in name or name in other) for other in delivered_names)
            )
            if event_id not in bridged_cards or bridged_cards[event_id][0] < sent_at:
                bridged_cards[event_id] = (sent_at, title, url)
        signature = _receipt_transaction_signature(projected)
        if signature not in wanted:
            continue
        facts = material_event_facts([projected])
        facts.update({"party:" + party for party in signature[0].split('|')} | {"party:" + signature[1]})
        if ("stage:confirmed" in facts and re.search(r"(?:인수|합병|주식양수도)\s*계약", title)
                and not re.search(r"예정|검토|추진|가능성|협상|논의", title)):
            facts.add("status:contract")
        for event_id in wanted[signature]:
            result.setdefault(event_id, set()).update(facts)
            result[event_id].update(_preexisting_receipt_cohort_prices(
                current_items[event_id], url_hash, sent_at, signature, facts,
            ))
    # An issuer may have other exchanges. Link a previous decision only
    # when both legal issuers each had one verified filing in that delivery.
    for event_id, (parent, target) in signed_exchanges.items():
        left, right = prior_decisions.get(parent, []), prior_decisions.get(target, [])
        if len(left) == len(right) == 1 and left[0][0] == right[0][0]:
            result.setdefault(event_id, set()).add("status:observed")
            bridged_cards[event_id] = left[0]
    for event_id, (sent_at, title, url) in bridged_cards.items():
        # An update to a deal delivered under another ID names that card.
        for item in current_items[event_id]:
            if not item.item.metadata.get("_prior_inquiry_report"):
                item.item.metadata["_prior_inquiry_report"] = {
                    "title": title, "url": url, "sent_at": sent_at.isoformat(), "basis": "headline-bridge",
                }
    return result


# A delivered card names the same deal when its headline names at least two
# of today's distinct parties and the same kind of transaction, within three
# weeks. Wording changes ("셰일가스" → "셰일가스전", "MBK가" → "MBK파트너스",
# an amount moved between the parties) no longer make the deal look new.
HEADLINE_BRIDGE_WINDOW = timedelta(days=21)
_HEADLINE_BRIDGE_GENERIC = {
    "채권단", "정부", "업계", "주주", "소액주주", "당국", "금융당국", "회사", "그룹", "투자자", "시장",
    "증권가", "외신", "국내", "해외", "미국", "일본", "중국",
}


_ROLLOVER_DECLINED = re.compile(
    r"^(?P<buyer>[\w&]{2,})\s*[,，]\s*(?P<target>[\w&]{2,})\s+(?:품는다|인수(?:\s*후속)?)"
    r"\s*(?:[…⋯]|\.{2,})\s*(?P<seller>[\w&]{2,})\s+(?P<term>재(?:출자|투자)\s*불참)$"
)


def rollover_followup_title(item: NewsItem) -> str:
    """Report the seller's decision without portraying an old purchase as a new bid."""
    prior = item.metadata.get("_prior_inquiry_report") or {}
    match = _ROLLOVER_DECLINED.fullmatch(item.title)
    if match and _same_seller_closing(match, prior.get("title", "")):
        return f"{match['buyer']}, {match['target']} 인수 후속…{match['seller']} {match['term']}"
    return ""


def _same_seller_closing(match: re.Match, prior: str) -> bool:
    return bool(re.fullmatch(
        rf"{re.escape(match['target'])}\s+매각\s*(?:\d{{1,2}}일\s*)?(?:종결|완료)\s*[…⋯]"
        rf"{re.escape(match['seller'])}\s*[,，]\s*(?:첫\s*)?(?:엑시트|투자금\s*회수)", prior,
    ))


def _headline_deal_family(title: str) -> str:
    if re.search(r"공개\s*매수", title):
        return "transfer"
    if re.search(r"인수|매각|매물|양수|양도|사들|팔았|팔기|경영권", title):
        return "transfer"
    if re.search(r"합병", title):
        return "merger"
    return ""


def _headline_bridge_names(items: list[ClassifiedItem]) -> set[str]:
    names: set[str] = set()
    for item in items:
        if item.item.origin == "dart":
            continue
        metadata = item.item.metadata
        candidates = metadata.get("company_candidates_by_source")
        values = list(candidates.get("title", []) or []) if isinstance(candidates, dict) else []
        roles = metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            for role in ("buyer", "seller", "target"):
                if isinstance(roles.get(role), list):
                    values.extend(roles[role])
        # The lead before the comma names an actor the extractor can miss
        # behind a group prefix ("SM그룹 에스엠국일, 한덕철광 합병 완료").
        lead = re.match(r"^\s*(?:\[[^\]]*\]\s*)?(?:[가-힣A-Za-z0-9&·]+\s+)?([가-힣A-Za-z0-9&·]{2,})\s*[,，]",
                        item.item.title)
        if lead and clean_company_candidate(lead.group(1)):
            values.append(lead.group(1))
        people = named_people(item.item.title + " " + item.item.raw_snippet)
        for value in values:
            if not isinstance(value, str) or value in people:
                continue
            for form in (value, canonical_company_name(value)):
                compact = compact_entity_text(form)
                # "포스코그룹" reports the same buyer that another day called "포스코인터".
                for name in {compact, re.sub(r"그룹$", "", compact)}:
                    if len(name) >= 2 and name not in _HEADLINE_BRIDGE_GENERIC:
                        names.add(name)
    return names


def _headline_bridge_candidate(
    event_id: str, items: list[ClassifiedItem], events: dict[str, Any], ids_by_url_hash: dict[str, set[str]],
) -> tuple[list[set[str]], str, set[str], list[str]] | None:
    """Today's distinct headline parties and deal kind, for an otherwise unmatched transaction."""
    if event_id.startswith(("event:funding:", "event:capital-market:", "event:enforcement:",
                            "event:governance-analysis:", "event:report:")):
        return None
    news = [item for item in items if item.item.origin != "dart"]
    if isinstance(events.get(event_id), dict) or any(
            event_url_hash(item.item.url) in ids_by_url_hash for item in items):
        return None
    if not news and (corrected := _corrected_transfer_filing_issuer(items)):
        # A correction refers to an earlier filing whose news card may have
        # been delivered under an article ID (11/23 드림인사이트).
        party_facts = {fact for fact in material_event_facts(items) if fact.startswith("party:")}
        return [{corrected}], "transfer", party_facts, [item.item.title for item in items]
    if not news or not any(item.story_role in {"transaction", "status_update"} for item in news):
        return None
    if len(news) == 1 and (exit_terms := _ROLLOVER_DECLINED.fullmatch(news[0].item.title)):
        # Seller and target name the earlier sale even if no buyer was given.
        return [{compact_entity_text(exit_terms[k])} for k in ("target", "seller")], "transfer", set(), [exit_terms[0]]
    families = {family for item in news if (family := _headline_deal_family(item.item.title))}
    if len(families) != 1:
        return None
    groups: list[set[str]] = []
    for name in sorted(_headline_bridge_names(news), key=len):
        for group in groups:
            if any(name in other or other in name for other in group):
                group.add(name)
                break
        else:
            groups.append({name})
    # One named party can still match a delivered filing that names only its
    # issuer (completion, correction or business-transfer filings); every
    # other delivered card must name two of today's parties.
    if not groups:
        return None
    party_facts = {fact for fact in material_event_facts(items) if fact.startswith("party:")}
    titles = [item.item.title for item in news if item.story_role in {"transaction", "status_update"}]
    return groups, next(iter(families)), party_facts, titles


def _headline_units(title: str) -> set[str]:
    """Named business units ("방산사업", "철도부문") of a headline."""
    # Only a unit that is itself bought, sold or split counts; "유지관리 부문
    # 실적 견인" describes the seller's results, not the asset being sold.
    return {match.group(1) for match in re.finditer(
        r"([가-힣A-Za-z0-9]{1,8}?)\s*(?:사업부문|사업부|사업|부문)(?:을|를|의)?\s*[^…⋯,·]{0,12}?"
        r"(?:인수|매각|양수|양도|매입|물적\s*분할|분할)", title)
        if match.group(1) not in {"신", "전", "주력", "핵심", "비주력", "해외", "국내", "일부", "전체"}}


def _headline_actor(title: str) -> tuple[str, str] | None:
    """The headline's acquirer of an acquisition, or seller of a sale."""
    head = re.split(r"[…⋯|]|\.{2,}", re.sub(r"^\s*\[[^\]]*\]\s*", "", title), maxsplit=1)[0]
    lead = re.match(r"^\s*['‘\"“]?([가-힣A-Za-z0-9&·]+)['’\"”]?\s*[,，]", head)
    if re.search(r"인수|사들|매입", head):
        subject = re.search(r"(?:^|[\s,，])([가-힣A-Za-z0-9&]+)(?:가|이)\s+[^,，]{0,20}?(?:인수|사들|매입)", head)
        name = subject.group(1) if subject else lead.group(1) if lead else ""
        return ("buyer", compact_entity_text(name)) if name else None
    if re.search(r"매각|매물|팔", head) and lead:
        return "seller", compact_entity_text(lead.group(1))
    return None


def _same_actor(left: str, right: str) -> bool:
    left, right = re.sub(r"그룹$", "", left), re.sub(r"그룹$", "", right)
    return bool(left and right and (left in right or right in left))


def _headline_bridge_matches(groups: list[set[str]], family: str, titles: list[str], title: str,
                             projected: ClassifiedItem) -> bool:
    if len(titles) == 1 and (terms := _ROLLOVER_DECLINED.fullmatch(titles[0])):
        return _same_seller_closing(terms, title)
    if _headline_deal_family(title) != family:
        return False
    # A delivered headline about a past sale is background, not this deal.
    if re.search(r"했던|했었|한\s*바\s*있|지난해|작년|과거", title):
        return False
    # Another business unit of the same two companies is another deal.
    current_units = set().union(*(_headline_units(value) for value in titles)) if titles else set()
    if current_units and not any(compact_entity_text(unit) in compact_entity_text(title) for unit in current_units):
        return False
    # The same pair with buyer and target reversed is another deal.
    delivered_actor = _headline_actor(title)
    if delivered_actor:
        same_role = [actor for value in titles if (actor := _headline_actor(value)) and actor[0] == delivered_actor[0]]
        if same_role and not any(_same_actor(actor[1], delivered_actor[1]) for actor in same_role):
            return False
    visible = compact_entity_text(title)
    delivered = _headline_bridge_names([projected])
    named = sum(
        any(name in visible or any(len(other) >= 2 and (other in name or name in other) for other in delivered)
            for name in group)
        for group in groups
    )
    if named >= 2:
        return True
    return named == 1 and (_delivered_completion_filing_covers(title, groups, titles)
                           or _delivered_report_of_corrected_filing(title, groups, titles)
                           or _delivered_unit_transfer_filing_covers(title, groups, titles))


_UNIT_TRANSFER_FILING_RE = re.compile(
    r"^\s*([^\s-][^-]*?)\s*-\s*(?:\[[^\]]*\]\s*)?(?:주요사항보고서\s*[(（])?영업양(?:도|수)결정")
_UNIT_SALE_HEADLINE_RE = re.compile(r"(?:사업부|사업\s*부문|영업)\s*(?:매각|양도|양수|대금)")


def _delivered_unit_transfer_filing_covers(title: str, groups: list[set[str]], titles: list[str]) -> bool:
    """A delivered business-transfer filing covers today's report of that issuer's unit sale.

    11/24 sent "아티스트컴퍼니 - [기재정정]주요사항보고서(영업양도결정)";
    11/27 reported the delayed payment for that unit. The filing title names
    only its issuer, so like a completion filing it can name one party.
    """
    match = _UNIT_TRANSFER_FILING_RE.match(title)
    if not match:
        return False
    issuer = compact_entity_text(canonical_company_name(match.group(1)) or match.group(1))
    if len(issuer) < 2 or not any(any(name == issuer or _same_actor(name, issuer) for name in group) for group in groups):
        return False
    return bool(titles) and all(_UNIT_SALE_HEADLINE_RE.search(value) for value in titles)


_CORRECTED_TRANSFER_FILING_RE = re.compile(
    r"^\s*([^\s-][^-]*?)\s*-\s*\[(?:기재|첨부)?정정\]\s*(?:주요사항보고서\s*[(（])?"
    r"(?:최대주주변경을수반하는주식양수도계약체결|타법인주식및출자증권(?:양수|양도|취득|처분)결정)"
)


def _corrected_transfer_filing_issuer(items: list[ClassifiedItem]) -> str:
    """The issuer of a share-transfer correction filing, when that is all the card holds."""
    issuers = set()
    for item in items:
        match = _CORRECTED_TRANSFER_FILING_RE.match(item.item.title)
        if item.item.origin != "dart" or not match:
            return ""
        issuers.add(compact_entity_text(canonical_company_name(match.group(1)) or match.group(1)))
    return next(iter(issuers)) if len(issuers) == 1 and len(next(iter(issuers))) >= 2 else ""


def _delivered_report_of_corrected_filing(title: str, groups: list[set[str]], titles: list[str]) -> bool:
    """A delivered report led by the issuer of today's share-transfer correction.

    The headline must lead with that issuer and report its share transfer
    contract; a later analysis or another deal of the issuer is not enough.
    """
    if not titles or not all(_CORRECTED_TRANSFER_FILING_RE.match(value) for value in titles):
        return False
    issuer = next(iter(groups[0])) if len(groups) == 1 and len(groups[0]) == 1 else ""
    lead = re.match(r"^\s*(?:\[[^\]]*\]\s*)*['‘\"“]?([가-힣A-Za-z0-9&·]+)", title)
    if not issuer or not lead or compact_entity_text(lead.group(1)) != issuer:
        return False
    return bool(re.search(r"(?:지분|주식|경영권)[^…⋯]{0,14}(?:양도|양수|매각|처분|취득)\s*(?:계약|결정)|최대\s*주주\s*변경", title))


# 11/25 sent "에스엠국일 - 합병등종료보고서(합병)"; on 11/26 "SM그룹 에스엠국일,
# 한덕철광 합병 완료…" reported the same completion as a new deal. A filing
# title names only its issuer, so it can never name two of today's parties.
_COMPLETION_FILING_RE = re.compile(r"^\s*([^\s-][^-]*?)\s*-\s*(?:\[[^\]]*\])?\s*[^-]*(?:합병등종료보고서|종료보고서|거래종결)")
_COMPLETION_HEADLINE_RE = re.compile(r"(?:합병|인수|양수|양도|매각|거래)\s*(?:을|를|이|가)?\s*(?:완료|종결|마무리|마쳤|끝냈)")


def _delivered_completion_filing_covers(title: str, groups: list[set[str]], titles: list[str]) -> bool:
    """A delivered completion filing covers today's report of that issuer's completion."""
    match = _COMPLETION_FILING_RE.match(title)
    if not match:
        return False
    issuer = compact_entity_text(canonical_company_name(match.group(1)) or match.group(1))
    if len(issuer) < 2 or not any(any(name == issuer or _same_actor(name, issuer) for name in group) for group in groups):
        return False
    return bool(titles) and all(_COMPLETION_HEADLINE_RE.search(value) for value in titles)


def _preexisting_receipt_cohort_prices(
    items: list[ClassifiedItem], delivered_url_hash: str, sent_at: datetime,
    signature: tuple[str, str, str], visible_facts: set[str],
) -> set[str]:
    """Compare old same-deal coverage without recording an unseen sent price.

    This is called only after a digest-verified receipt, ledger timestamp and
    exact bilateral transaction match. A classifier repair can recover a price
    article from the very same pre-delivery coverage. That enrichment alone is
    not a newly reported development. Require the actually sent primary source
    in this cohort and all price-bearing evidence to predate that delivery.
    A later announcement, missing timestamp, conflicting receipt price or any
    explicit revision remains eligible. No stages/rounds are imported here.
    """
    if any(fact.startswith('price:') for fact in visible_facts):
        return set()
    if not any(event_url_hash(item.item.url) == delivered_url_hash for item in items):
        return set()
    if any(_has_explicit_transaction_price_revision(item.item.title + ' ' + item.item.raw_snippet)
           for item in items):
        return set()
    prices: set[str] = set()
    for classified in items:
        item_prices = {fact for fact in material_event_facts([classified]) if fact.startswith('price:')}
        if not item_prices:
            continue
        item = classified.item
        if (item.origin == 'dart' or not item.published_at or item.published_at.tzinfo is None
                or item.published_at >= sent_at
                or _receipt_transaction_signature(classified) != signature):
            return set()
        prices.update(item_prices)
    return prices


def _receipt_process_or_funding_scope(item: ClassifiedItem) -> tuple[str, str] | None:
    """Bind a sent headline directly, without trusting its old event ID."""
    title = item.item.title
    if subject := minority_sale_subject(title):
        return "minority-sale", canonical_company_name(subject)
    recipient = explicit_funding_recipient(title, item.item.raw_snippet)
    if not recipient and issue_key(item).startswith('funding:'):
        recipient = issue_key(item).removeprefix('funding:')
    if recipient and re.search(r'투자\s*유치|투자를?\s*받', title):
        return 'funding', canonical_company_name(recipient)
    target = headline_primary_transaction_target(title, item.item.raw_snippet)
    if (target and re.search(r'매각|새\s*주인', title)
            and not re.search(r'인수\s*(?:완료|계약)|매각\s*완료|지분\s*\d', title)):
        return 'sale-process', canonical_company_name(target)
    return None


def _delivered_owner_result_comparison_facts(
    title: str, url: str, sent_at: datetime, items: list[ClassifiedItem],
) -> set[str]:
    """Compare contemporaneous coverage of a verified delivered owner result.

    A parser correction can unite cards that were previously withheld. Their
    already-published tender result is not a second ownership change. Require
    the original sent source in this same verified party-pair cohort, a visible
    stake ratio, and publication before delivery. Never persist these facts as
    displayed facts or absorb later reporting/explicit price revisions.
    """
    if not any(event_url_hash(item.item.url) == event_url_hash(url) for item in items):
        return set()
    ratios = re.findall(r"지분(?:율)?\s*(\d+(?:\.\d+)?)\s*%", title)
    if len(ratios) != 1:
        return set()
    from decimal import Decimal, ROUND_HALF_UP
    baseline_ratio = Decimal(ratios[0])
    eligible = []
    for item in items:
        published = item.item.published_at
        if not published or not timedelta(0) <= sent_at - published <= timedelta(days=2):
            continue
        headline = item.item.title
        if _has_explicit_transaction_price_revision(headline) or re.search(
            r"추가\s*(?:매입|취득|확보|공개\s*매수)|재차|다시\s*(?:최대주주|공개매수)|"
            r"공개\s*매수\s*(?:가|가격|대금).{0,24}(?:인상|인하|변경|조정)", headline,
        ):
            return set()
        claimed = re.findall(r"지분(?:율)?\s*(\d+(?:\.\d+)?)\s*%", headline)
        if any(
            baseline_ratio.quantize(Decimal(1).scaleb(Decimal(value).as_tuple().exponent), rounding=ROUND_HALF_UP)
            != Decimal(value) for value in claimed
        ):
            return set()
        eligible.append(item)
    return material_event_facts(eligible) if eligible else set()


def _same_owner_result_denies_control(items: list[ClassifiedItem]) -> bool:
    """Share an explicit denial only within one evidenced owner/issuer result."""
    if not items or any(row.item.origin == "dart" or row.event_type != "governance" for row in items):
        return False
    pairs = {
        (canonical_company_name(pair[0].removesuffix("그룹")), canonical_company_name(pair[1]))
        for row in items
        if (pair := largest_shareholder_change_parties(row.item.title, row.item.raw_snippet))
    }
    if len(pairs) != 1:
        return False
    _, issuer = next(iter(pairs))
    for row in items:
        title = row.item.title
        if _normalize_material_text(issuer) not in _normalize_material_text(title):
            return False
        if (re.search(r"경영권\s*(?:인수|확보|취득|이전|양수도)|공동\s*지배|"
                      r"50(?:\.0+)?\s*%\s*\+\s*1\s*주", title)
                or any(float(value) > 50 for value in re.findall(r"(?:지분|주식)\s*(\d+(?:\.\d+)?)\s*%", title))):
            return False
    return any(has_current_owner_result_control_denial(row.item.title, row.item.raw_snippet) for row in items)


def _merger_lead_departure(title: str) -> str:
    """A named executive leaving during a merger review is a separate development."""
    if not re.search(r"합병|기업\s*결합|주식\s*교환", title):
        return ""
    if not re.search(r"심사|규제|지연|무산될까|승인\s*대기", title):
        return ""
    if re.search(r"사임설|사퇴설|촉구|요구|가능성|번복|철회|부인|과거|지난해|작년|거부", title):
        return ""
    match = re.search(
        r"(?<![가-힣])([가-힣]{2,4})\s+(?:부?회장|대표(?:이사)?|사장)(?:이|은|의)?\s*"
        r"(?:사임|사퇴|사의(?:\s*표명)?)(?=$|[,…⋯.·])", title.strip(),
    )
    if not match or match[1] in {"그룹", "이사회", "대주주", "최대주주", "오너", "공동"}:
        return ""
    return "condition:merger-lead-departure:" + match[1]


def regulatory_deadline(items: list[ClassifiedItem]) -> tuple[ClassifiedItem, str] | None:
    """A dated KFTC statement advances a pending review, never a ruling."""
    candidates = []
    for row in items:
        article = row.item
        title = article.title
        if not article.published_at or "공정" not in title:
            continue
        if not re.search(r"공정(?:거래)?위", title) or re.search(
                r"전망|예상|관측|가능성|희망|목표|촉구|요구|증권|연기|불투명|승인|불허|듯|[?？]", title):
            continue
        match = re.search(
            r"(?:기업\s*결합|결합\s*심사|합병)[,，]?\s*(?:오는\s*)?(?:(\d{1,2})월\s*)?"
            r"(\d{1,2})일\s*(이전|전|까지)\s*(결론|발표)(?:\s*(?:낸다|예정))?[\"”’']?$", title)
        if not match:
            continue
        published = article.published_at.astimezone(KST).date()
        try:
            target = published.replace(month=int(match[1] or published.month), day=int(match[2]))
        except ValueError:
            continue
        if target < published:
            continue
        priority = ("위원장" in title, match[3] == "이전", match[4] == "결론", article.url)
        candidates.append((priority, row, "condition:regulatory-decision-by:" + target.isoformat()))
    if len({fact for _, _, fact in candidates}) != 1:
        return None
    if any(row.item.origin == "dart" or row.deal_status not in {"regulatory_review", "unknown", "review", "rumor"}
           or re.search(r"불허|승인\s*(?:결정|완료)|(?:거래|합병)\s*(?:종결|완료)", row.item.title)
           for row in items):
        return None
    _, primary, fact = max(candidates, key=lambda entry: entry[0])
    return primary, fact


def material_event_facts(cluster: IssueCluster | list[ClassifiedItem]) -> set[str]:
    if isinstance(cluster, IssueCluster) and termination_evidence(cluster):
        # The current event is cessation. Combined valuations and historical terms are not new consideration.
        return {"status:failed"}
    items = cluster.items if isinstance(cluster, IssueCluster) else list(cluster)
    items = [item for item in items if item.item.origin == "dart" or not headline_is_operational_investment(item.item.title, item.item.raw_snippet)]
    if not items:
        return {"status:observed"}
    # An exiting bidder's acquisition is distinct from the target's ongoing
    # sale. Past investments, valuations and expected proceeds in these
    # reports are not competing purchase prices for the exit.
    if all(row.item.origin != "dart" and bidder_withdrawal_event_key(row) for row in items):
        return {"status:failed"}
    if len(items) == 1 and (rollover := _ROLLOVER_DECLINED.fullmatch(items[0].item.title)):
        return {"condition:rollover-declined:" + compact_entity_text(rollover["seller"])}
    if review := proposal(items):
        return set(review["facts"])
    if closing := subsidiary_closing(items):
        return closing.facts()
    if isinstance(cluster, IssueCluster) and (package := sale_package(items)):
        # The total, subscription and existing shares have distinct meanings.
        facts = set(package["facts"])
        for row in items:
            if row.item.origin == "dart":
                facts.update(_dart_structured_material_facts(row))
                facts.add("filing:share-acquisition" if package["kind"] == "whole_purchase"
                          else "filing:share-disposal")
        return facts
    if all(row.item.metadata.get("_mandatory_tender_policy") for row in items):
        stages = {"policy-status:reported"}
        for row in items:
            stages.update(_policy_status_facts(_normalize_material_text(row.item.title)).intersection(POLICY_PHASE_RANK))
        return {max(stages, key=POLICY_PHASE_RANK.get)}
    if all(row.item.metadata.get("_tender_response") for row in items):
        return {"condition:tender-decision-pending"}
    if agreement := agreement_for_items(items):
        return {"status:contract", agreement["price_fact"]}
    policy_stages = [bear_hug_stage(row.item) for row in items]
    if all(policy_stages):
        return {max(policy_stages, key=POLICY_PHASE_RANK.get)}
    independent = []
    inquiry_facts: set[str] = set()
    for row in items:
        if row.item.origin != "dart" and (demand := tender_demand_context(row.item.title)):
            if demand == "denied":
                inquiry_facts.add("condition:tender-demand-denied")
            continue
        inquiry = acquisition_inquiry_evidence(row.item.title, row.item.raw_snippet) if row.item.origin != "dart" else {}
        if not inquiry:
            independent.append(row)
        elif inquiry["role"] == "disclosure":
            inquiry_facts.add("status:acquisition-inquiry")
    if len(independent) < len(items):
        # Neither an exploratory budget nor a retrospective description is a
        # price or an agreement. Independently sourced later steps still count.
        if independent:
            inquiry_facts.update(material_event_facts(independent))
        return inquiry_facts or {"status:observed"}
    if items and all(row.item.metadata.get("_exchange_update") for row in items):
        return {row.item.metadata["_exchange_update"]["fact"] for row in items}
    schedules = [row for row in items if row.item.origin == "dart" and row.item.metadata.get("_corrected_payment_schedule")]
    if schedules:
        # The filing name repeats the original contract. Only the corroborated
        # amendment is new; other independently reported actions keep their facts.
        other = [row for row in items if row not in schedules]
        facts = material_event_facts(other) if other else set()
        return facts.union("condition:payment-schedule:" + row.item.metadata["_corrected_payment_schedule"]["label"]
                           for row in schedules)
    if all(item.item.metadata.get("corporate_equity_review") for item in items):
        return {"stage:ongoing"}
    if all(item.item.origin != "dart" and "의결" in item.item.title for item in items):
        terms = [voting_cap_subscription_evidence(item.item.title, item.item.raw_snippet) for item in items]
        if all(terms):
            # Only the contract ceiling changed. Neither historical subscription
            # money nor a completed equity acquisition is a new deal fact.
            return {"condition:voting-cap:" + _canonical_decimal_text(term["new_cap"]) for term in terms}
    if all(item.item.origin != 'dart' and re.search(r'인수설|매각설', item.item.title) for item in items):
        responses = [subsidiary_sale_rumor_evidence(item.item.title, item.item.raw_snippet) for item in items]
        if all(responses):
            # Ownership and price in the source background often refer to a
            # completed sale of a different local affiliate. Only the expressly
            # attributed response is new on this rumour's timeline.
            return {'status:regulator-no-filing' if row['regulator_no_filing'] else 'status:denied'
                    for row in responses}
    if items and all(
        item.event_type == EVENT_MARKET_INSIGHT for item in items
    ):
        # Amounts and deal names in a market roundup are examples, not facts
        # about a single transaction represented by this commentary card.
        return {"status:observed"}
    personal_disposal = all(row.event_type == "governance" for row in items) and any(
        personal_share_disposal_parties(row.item.title, row.item.raw_snippet)
        or row.item.metadata.get("personal_share_disposal_evidence")
        for row in items
    )
    owner_control_denied = _same_owner_result_denies_control(items)
    facts: set[str] = set()
    state_observations: list[
        tuple[tuple[datetime, int, str, int], str, bool]
    ] = []
    completed_reopenings: set[tuple[datetime, int, str, int]] = set()
    regulatory_observations: list[
        tuple[tuple[datetime, int, str, int], str]
    ] = []
    personnel_observations: list[tuple[tuple[datetime, int, str, int], str]] = []
    headline_round_facts: set[str] = set()
    has_current_renewed_contract = False
    event_id = cluster_event_id(items)
    is_funding_event = event_id.startswith("funding:") or (
        event_id.startswith("alias:") and event_id.endswith("|startup-funding")
    )
    amount_review = funding_amount_review(items) if is_funding_event else {}
    is_policy_event = event_id.startswith("policy:tax-reform:")
    is_legal_reform_event = (
        event_id.startswith("alias:")
        and event_id.endswith("|legal-reform")
    ) or event_id.startswith('policy:kftc:')
    ownership_subject = (
        event_id.removeprefix("event:ownership-transfer:")
        if event_id.startswith("event:ownership-transfer:")
        else ""
    )
    for index, classified in enumerate(items):
        item = classified.item
        if item.origin != "dart" and is_deal_failure_rebuttal(item.title):
            # Retain the correction as a distinct, headline-visible update.
            # It neither announces a restart nor denies the deal itself.
            facts.add("status:failure-rebutted")
            state_observations.append((event_item_chronology_key(classified, index), "ongoing", True))
            continue
        if loi_receipt(item.title)[1] == "confirmed":
            facts.add("status:loi-receipt-confirmed")
            continue
        if quoted_sale_subject(item.title, item.raw_snippet):
            facts.add("status:sale-review")
            if company_denied_sale(item.title, item.raw_snippet):
                facts.add("status:company-denied-sale")
            continue
        if item.origin != "dart" and current_disposal_parties(item.title):
            # The withdrawn merger demand is not the outcome of the disposal.
            facts.update("price:" + canonical_korean_won_amount(a.eok) for a in iter_korean_won_amounts(item.title))
            continue
        if item.origin != "dart" and (completion := completed_spac_milestones(item.title, item.raw_snippet)):
            facts.update(completion)
            if "status:completed" in completion:
                state_observations.append((event_item_chronology_key(classified, index), "completed", False))
            continue
        if item.origin != "dart" and spac_merger_vote_passed(item.title, item.raw_snippet):
            facts.add("status:merger-shareholder-approved")
            state_observations.append((event_item_chronology_key(classified, index), "shareholder-vote", False))
            continue
        if item.origin != "dart" and ownership_statistics_evidence(item.title, item.raw_snippet):
            # Aggregated ownership research is not a purchase by the ranked
            # person. Its methodology may count future tenders and historic
            # gifts; those cannot become this card's price or deal milestone.
            facts.add("status:ownership-survey")
            state_observations.append((event_item_chronology_key(classified, index), "survey", False))
            continue
        if item.origin != "dart" and merger_withdrawal_demand(item.title, item.raw_snippet):
            # An anonymous appeal or a round-up of opposition isn't a new
            # milestone. Require a named third-party speaker in the headline
            # and don't promote a background quote in a general update.
            if (re.search(r"""[가-힣A-Za-z]{2,}(?:도당|시당|노조|노동조합|시의회|도의회|시민단체)"""
                          r"""\s*(?:[,，"“‘']|은\s|는\s|이\s|가\s)""", item.title.split("합병", 1)[0])
                    and all(merger_withdrawal_demand(r.item.title, r.item.raw_snippet) for r in items)):
                facts.add("status:merger-withdrawal-demand")
            continue
        claim = tender_offer_claim_context(item.title, item.raw_snippet) if item.origin != "dart" else ""
        if claim:
            # Preserve the assertion and the target's response separately.
            # Neither establishes that an offer was filed, financed or closed.
            facts.add({"claim": "status:tender-claim", "warning": "status:tender-claim-warning",
                       "denied": "status:tender-claim-denied"}[claim])
            state_observations.append((event_item_chronology_key(classified, index), "tender-claim", False))
            continue
        if item.origin != "dart" and abandoned_ipo_buyout_target(item.title, item.raw_snippet):
            facts.add("condition:ipo-withdrawal-full-buyout")
        current_buyout = current_buyout_after_ipo_withdrawal(item.title) if item.origin != "dart" else ""
        previous_round = historic_preipo_in_current_tender(item.title, item.raw_snippet)
        if item.origin != "dart":
            primary_title = current_buyout or headline_primary_transaction_clause(item.title)
            if primary_title != item.title:
                # A second named transaction in a mixed headline must not
                # donate its delay/price to the leading event. Preserve the
                # complete original article on the source item.
                item = replace(item, title=primary_title,
                               raw_snippet=primary_transaction_evidence_snippet(item.title, item.raw_snippet))
                classified = replace(classified, item=item)
        if item.origin != "dart" and is_transaction_enforcement_coverage(item.title, item.raw_snippet):
            # A regulator's action can describe a cancelled takeover, tender
            # offer or trading gain as background. None of those descriptions
            # is a fresh transaction milestone or purchase price.
            facts.update(_regulatory_enforcement_facts(item.title, item.raw_snippet))
            state_observations.append((event_item_chronology_key(classified, index), "enforcement", False))
            continue
        if item.origin != "dart" and (is_legal_reform_event or is_material_legal_reform_event(item.title, item.raw_snippet)):
            # A tender-offer rule passing a committee is legislation, not a
            # company's tender offer or a transfer of control.
            facts.update(_policy_status_facts(item.title))
            state_observations.append((event_item_chronology_key(classified, index), "policy", False))
            continue
        if item.origin == "dart" and is_filing_correction_request(item.title):
            facts.add("status:filing-correction-requested")
            facts.add("filing:correction-request")
            state_observations.append((event_item_chronology_key(classified, index), "correction-requested", False))
            continue
        if item.origin != "dart" and shareholder_engagement_evidence(item.title, item.raw_snippet):
            # A shareholder's request is its own current action. Acquisition
            # prices, failed past investments and control changes discussed in
            # that letter do not describe the outcome of this request.
            facts.add("status:shareholder-reaction")
            facts.update(_visible_shareholder_demand_facts(item.title))
            state_observations.append((event_item_chronology_key(classified, index), "shareholder-demand", False))
            continue
        departure = _current_named_executive_departure(classified)
        if departure:
            # The actor's current departure is the event. A sale described as
            # its background cannot donate transaction milestones or prices.
            if departure[1]:
                personnel_observations.append((event_item_chronology_key(classified, index), departure[1]))
            state_observations.append((event_item_chronology_key(classified, index), "personnel", False))
            continue
        if item.origin != "dart" and (
            classified.story_role in {"analysis", "service", "roundup", "policy", "reaction"}
            or is_transaction_comment_or_demand(item.title)
        ):
            # An article's background transaction is not a new assertion merely
            # because the article was published today.
            continue
        headline_text = _normalize_material_text(item.title)
        if (re.search(r"(?:공정위|기업결합)\s*심사\s*(?:\.{3,}|…+|⋯+)$", item.title)
                and any(row.deal_status == STATUS_REGULATORY_APPROVED for row in items)):
            # A clipped review headline has no outcome. It cannot reopen a
            # completed review solely due to source order or publication time.
            continue
        if has_cleared_transaction_challenge(item.title):
            facts.add("condition:litigation-cleared")
        if (item.origin != "dart" and re.search(r"낮춰|낮췄|깎아|인하|하향|감액|올려|올렸|인상|상향|증액", item.title)
                and not re.search(r"요구|촉구|검토|거론|계획|예정|가능성|부인|무산|전망|[?？]", item.title)):
            for amount in iter_korean_won_amounts(item.title):
                role = financing_or_valuation_role(item.title, amount.start, amount.end)
                if role in {"price_decrease", "price_increase"}:
                    facts.add(f"condition:{role.replace('_', '-')}:{canonical_korean_won_amount(amount.eok)}")
        facts.update(
            "party:" + _normalize_material_text(canonical_company_name(party) or party)
            for party in current_consortium_participants(item.title)
        )
        text = _normalize_material_text(f"{item.title} {item.raw_snippet}")
        transaction_evidence_source = _transaction_material_evidence_text(item)
        transaction_evidence_text = _normalize_material_text(
            transaction_evidence_source
        )
        headline_status_facts = _status_facts(headline_text, source_text=item.title)
        if item.origin != "dart" and (approval := _named_merger_approval(item.title, item.raw_snippet)):
            # Bare "합병 승인" currently trips the regulatory keyword. The
            # issuer's vote is distinct, even when the lead recaps clearance.
            headline_status_facts.add(approval)
            if not re.search(r"공정위|위원회|금융위|당국|기업결합|인가|조건부\s*승인", item.title):
                headline_status_facts.discard("status:regulatory-approved")
        if _has_closed_preliminary_bid(item.title, published_at=item.published_at):
            # A scheduled bid and receipt of actual bids are different
            # milestones. Only the current, visible headline can establish
            # the latter; a historical bid in the snippet cannot.
            headline_status_facts.add("status:preliminary-bid-closed")
        combination_approved = item.origin != "dart" and current_combination_approval(item.title, item.raw_snippet)
        if combination_approved:
            headline_status_facts = {"status:regulatory-approved"}
        if "status:regulatory-approved" in headline_status_facts:
            regulatory_observations.append(
                (event_item_chronology_key(classified, index), "approved")
            )
        elif (
            "status:regulatory-review" in headline_status_facts
            or classified.deal_status == "regulatory_review"
        ):
            regulatory_observations.append(
                (event_item_chronology_key(classified, index), "review")
            )
        if item.origin != "dart" and (
            headline_status_facts
            or classified.deal_status
            in {"process", "review", "rumor", "regulatory_review"}
        ):
            # A search snippet often recaps an older signed contract while the
            # current headline only reports review, bidding, or negotiation.
            # Do not promote that background phrase into a material update.
            item_status_facts = headline_status_facts
        else:
            item_status_facts = _status_facts(
                transaction_evidence_text, source_text=transaction_evidence_source
            )
        if classified.deal_status in {
            "rumor",
            "review",
            "process",
            "regulatory_review",
        }:
            # A phrase such as ``본계약설`` or ``계약 체결 여부`` is not a
            # signed-contract fact.  Keeping it here would make the later,
            # genuine signing look unchanged even though the public card was
            # correctly rendered as a rumor.
            item_status_facts.discard("status:contract")
        current_supplements = _current_process_supplement_facts(
            classified, transaction_evidence_source
        )
        current_supplements |= _current_schedule_change_facts(classified)
        current_supplements |= _closing_target_date_facts(classified)
        current_supplements |= _current_contract_signing_facts(classified)
        if minority_sale_proposal_adviser(item.title, item.raw_snippet):
            current_supplements.add("status:stake-proposals-received")
        if is_future_transaction_completion(item) and has_current_contract_assertion(item):
            current_supplements.add("status:contract")
        item_status_facts.update(current_supplements)
        if (
            classified.deal_status == "regulatory_review"
            and has_regulatory_subcommittee_passage(
                transaction_evidence_source, title=item.title, published_at=item.published_at,
            )
            and "status:regulatory-approved" not in headline_status_facts
        ):
            item_status_facts.add("status:regulatory-subcommittee-passed")
        if item.origin != "dart" and "status:contract" in item_status_facts:
            scoped_snippet = transaction_evidence_source.removeprefix(item.title).strip()
            if not confirmed_contract_clauses(item.title, scoped_snippet):
                item_status_facts.discard("status:contract")
        if classified.event_type != "ipo":
            item_status_facts.discard("status:ipo-registration-filed")
        if is_current_property_acquisition_announcement(item.title):
            # Historical auction steps in the body do not describe the current
            # named-property acquisition announcement. This does not assert
            # signing or closing; those still require their own evidence.
            item_status_facts.discard("status:preferred-bidder")
            if classified.deal_status == "completed" and has_reported_property_closing(item):
                item_status_facts.add("status:completed")
        has_current_renewed_contract |= not combination_approved and "status:contract" in current_supplements
        current_state = _classified_current_state(classified, transaction_evidence_text)
        bid_states = _bid_milestone_states(transaction_evidence_source)
        if has_partial_transaction_completion(item):
            item_status_facts.add("status:partial-completed")
        if (
            current_state == "ongoing"
            and "우선협상대상자 선정" in classified.tags
            and not is_current_property_acquisition_announcement(item.title)
            and _preferred_bidder_tag_applies_to_event(
                event_id,
                classified,
            )
            and "status:preferred-bidder" not in (
                (bid_states["pending"] | bid_states["negated"]) - bid_states["asserted"]
            )
        ):
            # The headline can say only ``새 주인`` while a scoped current
            # evidence sentence names the actual milestone.  The classifier
            # exposes that reviewed semantic result as a tag; preserve it as
            # the event state instead of falling back to generic progress.
            item_status_facts.add("status:preferred-bidder")
        item_status_facts.difference_update(SALE_LAUNCH_PATTERNS)
        item_status_facts.update(_sale_launch_facts(item.title, published_at=item.published_at))
        # Headlines often omit 'planned' after a calendar month, while the
        # source sentence explicitly says it will select a bidder later.
        # Require an achieved predicate before overriding that local evidence.
        for fact in bid_states['pending'] | bid_states['negated']:
            if not re.search(
                '(?:' + MNA_BID_STATUS_PATTERNS[fact] + r').{0,12}(?:선정|낙점|마감|완료)(?:했다|됐다|했|됐|완료|확정|된)',
                _normalize_material_text(item.title),
            ):
                item_status_facts.discard(fact)
        if item.origin != "dart" and item.published_at:
            for fact in item_status_facts.intersection(MNA_BID_STATUS_PATTERNS):
                if _only_historical_bid_mentions(item, MNA_BID_STATUS_PATTERNS[fact]):
                    item_status_facts.discard(fact)
        # A reaction can quote words such as "철회", "취소" or "중단"
        # without establishing that the transaction itself ended.  Treat the
        # reaction role as a hard provenance boundary: a terminal fact must
        # come from a transaction/status article, not from an opponent's
        # demand or threat.
        if classified.story_role == "reaction":
            item_status_facts.difference_update(
                {"status:completed", "status:failed"}
            )
        else:
            # Search snippets routinely recap an older completion, failure, or
            # abandoned attempt.  The title-driven classifier resolves which
            # state the current article is reporting, so keep at most that
            # terminal state from this item.
            item_status_facts.difference_update(
                {"status:completed", "status:failed"}
            )
            if current_state in {"completed", "failed"}:
                item_status_facts.add(f"status:{current_state}")
        if combination_approved:
            # Keep this source scoped to the ruling. Historical bids, a prior
            # contract and tomorrow's expected payment are not new milestones.
            # Other sources can independently establish a later closing.
            item_status_facts = {"status:regulatory-approved"}
            current_state = "confirmed"
        elif item.origin != "dart" and announced_tender_relaxation(item.title):
            item_status_facts = {"status:tender-offer"}
            current_state = "confirmed"
        elif item.origin != "dart" and acquisition_payment_completed(item.title, item.raw_snippet):
            item_status_facts = {"status:completed"}
            current_state = "completed"
        if current_state:
            observation_order = event_item_chronology_key(classified, index)
            state_observations.append(
                (
                    observation_order,
                    current_state,
                    _is_current_process_headline(classified),
                )
            )
            if _is_current_process_headline(classified, require_milestone=True):
                completed_reopenings.add(observation_order)
        if _is_explicit_restart_headline(classified):
            # A restarted sale can legitimately return from binding bid to a
            # fresh preliminary bid. Preserve that lifecycle reset so the
            # monotonic phase guard below does not hide a real new process.
            item_status_facts.add("status:process-restart")
        if is_completed_acquisition_diligence(item.title):
            item_status_facts.add("status:due-diligence-completed")
        facts.update(item_status_facts)
        if is_funding_event:
            # The source-aware round extractor checks the current recipient
            # and historical qualifiers before admitting snippet evidence.
            # A past raise mentioned below an unlabelled headline must not
            # become the identity or material fact of today's financing.
            facts.update("round:" + value for value in funding_headline_rounds(classified))
            facts.update('round-tranche:' + value for value in funding_headline_tranches(classified))
        elif not current_buyout and not previous_round:
            facts.update(_round_facts(transaction_evidence_source))
        headline_round_facts.update(_round_facts(item.title))
        if is_policy_event:
            facts.update(_policy_status_facts(item.title))
        if is_legal_reform_event or is_material_legal_reform_event(
            item.title,
            item.raw_snippet,
        ):
            facts.update(_policy_status_facts(item.title))
        if is_fund_closing_context(item.title):
            facts.update(_fund_size_facts(item.title))
        if not is_funding_event and classified.deal_status != "rumor":
            if item.origin == "dart":
                facts.update(_price_facts(transaction_evidence_source))
            elif not _superseded_estimate(item, items):
                # News snippets are useful discovery evidence, but they routinely
                # append financing, valuation, penalties, or another deal's
                # amount.  Treat the current headline as the default price source
                # and admit snippet-only amounts only when the amount is directly
                # labelled as this transaction's price.
                price_headline = headline_primary_transaction_clause(
                    _owner_result_primary_price_title(item.title, item.raw_snippet)
                )
                facts.update(_price_facts(price_headline, role_evidence=item.raw_snippet))
                if not personal_disposal and price_headline == item.title:
                    facts.update(
                        _price_facts(
                            transaction_evidence_source,
                            explicit_only=True,
                            role_evidence=item.raw_snippet,
                        )
                    )
                    facts.update(_linked_aggregate_acquisition_price_facts(item, transaction_evidence_source))
                # Personal liquidity reports can split a headline total into
                # a block sale and PRS financing. Snippet components are not
                # alternate deal prices; retain only the headline's amounts.
        if item.origin != "dart":
            facts.update(_confirmed_news_stake_ratio_facts(classified))
            facts.update(_paid_owner_issuance_facts(classified))
        if item.origin == "dart":
            facts.update(_dart_structured_material_facts(classified))
        if classified.control_effect in {
            "control_transfer",
            "business_transfer",
            "joint_control",
            "non_control",
        } and not (owner_control_denied and classified.control_effect == "control_transfer"):
            control_conditions = _explicit_control_condition_facts(
                classified.control_effect, transaction_evidence_text,
            )
            if item.origin != "dart" and classified.control_effect == "control_transfer":
                # '경영권 인수 우선협상대상자' describes the known deal,
                # not a newly announced change to its control conditions.
                # A headline or a directly asserted current change in the
                # body can still establish that separate material fact.
                control_conditions = _explicit_control_condition_facts(
                    classified.control_effect, headline_text,
                )
                if _has_current_control_condition_change(transaction_evidence_source):
                    control_conditions.add("condition:control-transfer")
            # Governance coverage can receive a default non-control label
            # without asserting a deal term. A corrected succession identity
            # must not turn that hidden label into next day's material update.
            # Explicit no-control conditions and equity-investment evidence
            # retain their existing update behavior.
            if not (classified.event_type == "governance"
                    and classified.control_effect == "non_control"
                    and not control_conditions):
                facts.add(f"control:{classified.control_effect}")
            facts.update(control_conditions)
        if is_funding_event and classified.event_type != "minority_equity" and not amount_review.get("suppress_amount"):
            # Round identity deliberately stays stable when a raise grows.
            # Keep the announced amount as a material fact so, for example,
            # a Series B increase from 70억 to 120억 is still surfaced.
            headline_amounts = _funding_material_amount_discriminators(
                item.title
            )
            funding_amounts = headline_amounts or {
                value
                for claim in amount_review.get("claims", [])
                if claim.get("url") == item.url
                and claim.get("source") == "snippet"
                and claim.get("role") in {"round_total", "round_target"}
                and (
                    not _round_facts(item.title)
                    or not _round_facts(str(claim.get("evidence") or ""))
                    or _round_facts(item.title) == _round_facts(str(claim.get("evidence") or ""))
                )
                for value in (
                    _funding_material_amount_discriminators(str(claim.get("evidence") or ""))
                    & _funding_amount_discriminators(str(claim.get("raw") or ""))
                )
            }
            if any(claim.get("role") == "round_target" and claim.get("url") == item.url for claim in amount_review.get("claims", [])):
                facts.update(value.replace("amount:", "funding-target:", 1) for value in funding_amounts)
                facts.add("status:funding-process")
            else:
                facts.update(funding_amounts)
        if item.origin == "dart":
            filing = _dart_filing_family(text)
            if filing:
                facts.add(f"filing:{filing}")
        if ownership_subject:
            editorial_subject = editorial_transaction_subject(item.title, item.raw_snippet)
            anchored_subject = _normalize_material_text(canonical_company_name(editorial_subject) or editorial_subject)
            # The company extractor has already grounded this generic series
            # headline in its named subject and snippet. Its descriptive lead
            # (e.g. "수상한 경영권 매각") cannot name an additional bidder.
            counterparty = "" if anchored_subject == _normalize_material_text(ownership_subject) else _leading_counterparty(item.title, ownership_subject, item.raw_snippet)
            if counterparty:
                facts.add(f"party:{counterparty}")

    if is_funding_event and len(headline_round_facts) == 1:
        # Search snippets often recap an earlier seed round beneath a current
        # Series headline.  A single, explicit headline round is authoritative
        # for the current cluster and removes that background-only conflict.
        facts.difference_update(
            {fact for fact in facts if fact.startswith("round:")}
        )
        facts.update(headline_round_facts)
    elif is_funding_event and amount_review.get("round"):
        facts.difference_update({fact for fact in facts if fact.startswith("round:")})
        facts.add("round:" + str(amount_review["round"]))

    if personnel_observations:
        facts.add("status:executive-departure-" + max(personnel_observations, key=lambda value: value[0])[1])
    latest_state = _latest_material_event_state(
        state_observations, completed_reopenings=completed_reopenings,
    )
    if not latest_state:
        if any(item.stage == "확정 딜/공시" for item in items):
            latest_state = "confirmed"
        elif any(item.stage == "진행 중 딜/매각설" for item in items):
            latest_state = "ongoing"

    facts.discard("stage:confirmed")
    facts.discard("stage:ongoing")
    if latest_state in {"completed", "confirmed"}:
        facts.add("stage:confirmed")
    elif latest_state in {"ongoing", "unconfirmed", "denied"}:
        facts.add("stage:ongoing")

    facts = _reconcile_current_event_facts(
        facts,
        current_state=latest_state,
        has_current_renewed_contract=has_current_renewed_contract,
        current_regulatory_state=(
            max(regulatory_observations, key=lambda value: value[0])[1]
            if regulatory_observations
            else ""
        ),
    )
    sale = items[0].item.metadata.get("_corroborated_sale_target") or {}
    if sale.get("kind") == "sale_review" and (buyer := sale.get("parties", {}).get("buyer")):
        # The newly named interested buyer is a material change even though
        # an older round for this seller had reached an advanced milestone.
        facts.add("party:" + compact_entity_text(buyer))
    if sale.get("kind") == "joint_venture_sale" and all(
        row.item.metadata.get("_corroborated_sale_target") == sale for row in items
    ):
        # A plant identifies the JV. Its partner sells *shares* in that JV,
        # so a plant headline alone cannot prove a separate business transfer.
        facts.discard("control:business_transfer")
        if not any(re.search(r"경영권|단독\s*(?:지배|소유)|지분\s*100\s*%\s*(?:로|를)?\s*(?:확보|취득)",
                             row.item.title + " " + row.item.raw_snippet) for row in items):
            facts.discard("control:control_transfer")
    if (sale.get("kind") in {"resale_response", "sale_review"}
            and all(row.item.metadata.get("_corroborated_sale_target") == sale for row in items)
            and not facts.intersection({"status:contract", "status:failed", "status:completed", "status:denied"})
            and any(_deal_disclaimer_status_fact(row.item.title) == "status:unconfirmed" for row in items)):
        # A further outlet repeating the original report does not withdraw
        # the issuer's separate, explicitly unconfirmed response.
        facts.add("status:unconfirmed")
    if all((row.item.metadata.get("_corroborated_sale_target") or {}).get("reported_contract") for row in items):
        facts.difference_update({"status:contract", "stage:confirmed"})
    if unpriced_acquisition_response(items):
        # An outside estimate is not a price accepted by the company.
        facts.add("status:unconfirmed")
        facts.difference_update({fact for fact in facts if fact.startswith("price:")})
    entries = [entry for row in items if row.item.origin != "dart" and (entry := bidder_entry(row.item.title))]
    if entries and (any(entry["old"] for entry in entries)
                    or any(scheduled_binding_bid(row.item.title) for row in items)):
        facts.add("status:bidder-entry")
        if any(entry["old"] for entry in entries) and len({entry["target"] for entry in entries}) == 1:
            target = entries[0]["target"]
            if all(row.item.origin != "dart" and target in row.item.title and "인수전" in row.item.title for row in items):
                # A bidder joining the next contest has not won it or made a binding bid.
                for fact, assertion in (
                    ("status:preferred-bidder", r"(?:우선협상대상자|우협)(?:로|에|를)?\s*선정(?:됐다|했다|$)|우협\s*확정"),
                    ("status:binding-bid", r"본입찰(?:에|을)?\s*(?:참여|응찰|제출)|본입찰\s*제안서.{0,5}제출"),
                ):
                    if not any(re.search(assertion, row.item.title) or any(
                        target in clause and re.search(assertion, clause) for clause in re.split(r"[.!?…|]", row.item.raw_snippet)
                    ) for row in items):
                        facts.discard(fact)
    if _current_sale_price_is_unset(items) or negotiated_price_only(items):
        facts.difference_update({fact for fact in facts if fact.startswith("price:")})
    if plan := diligence_schedule(items):
        facts.add(plan["fact"])
    # The same extraction runs against the rendered headline. A hidden
    # contributor alone therefore cannot mark the departure as delivered.
    for row in items:
        if row.item.origin != "dart" and (departure := _merger_lead_departure(row.item.title)):
            facts.add(departure)
    if "filing:tender-offer-report" in facts:
        prices = sorted(fact for fact in facts if fact.startswith("price:"))
        review = review_tender_terms(items, prices) or {}
        if terms := review.get("verified_tender_terms"):
            # Preserve the units in observed and delivered history. Neither
            # the share price nor the tender ceiling is a signed deal price.
            facts.difference_update(prices)
            facts.update(terms["facts"])
    if ("status:tender-offer" in facts and "filing:merger-decision" in facts
            and any(row.item.origin == "dart" and
                    str(row.item.metadata.get("_transaction_leg", "")).startswith("event:leg:merger|")
                    for row in items)
            and all("공개매수" not in row.item.title and
                    ("공개매수" not in row.item.raw_snippet or
                     re.search(r"공개매수[^.!?…|]{0,40}(?:마쳤|거치|거쳐|완료했)", row.item.raw_snippet))
                    for row in items)):
        # Reports of a filed absorption often recap an earlier tender by the parent.
        facts.discard("status:tender-offer")
    if "status:failed" in facts:
        # 12/02 케이쓰리아이 "매각 무산" printed "거래 종결 목표일 1/15로 변경":
        # the postponement preceded the termination and no longer applies.
        facts.difference_update({fact for fact in facts if fact.startswith("condition:closing-target:")})
    if pending_acquisition(items):
        facts.difference_update({"status:completed", "status:regulatory-review", "stage:ongoing"})
        facts.update({"stage:confirmed", "status:regulatory-approved"})
    if schedule := regulatory_deadline(items):
        facts.update({"status:regulatory-review", schedule[1]})
    if filing := result_for_items(items):
        facts.update(result_terms(filing)[1])
    return facts or {"status:observed"}


_NEGOTIATED_TERMS = re.compile(
    r"(?:인수|매각)\s*조건.{0,19}(?:논의|협상|조율)|조건\s*상향\s*(?:논의|협상)|"
    r"(?:인수|매각)(?:가|가격|대금|금액).{0,12}(?:미정|미확정|협상\s*중)"
)


def _superseded_estimate(item: NewsItem, items: list[ClassifiedItem]) -> bool:
    """Keep pre-signing estimates out of the signed amount and follow-ups."""
    return bool(
        len(items) > 1
        and re.search(r"(?:인수|매각)\s*(?:추진|협상|검토)", item.title)
        and (re.search(r"성사되면|성사될\s*(?:경우|시)|성사\s*시", item.raw_snippet)
             or _NEGOTIATED_TERMS.search(item.title + " " + item.raw_snippet))
        and not has_current_contract_assertion(item)
        and any(has_current_contract_assertion(other.item) for other in items)
    )


def unpriced_acquisition_response(items: list[ClassifiedItem]) -> bool:
    """The issuer hasn't confirmed a rumoured deal whose price appears in a press estimate."""
    if not any(row.item.origin != "dart" and re.search(r"(?:인수|매각)설", row.item.title)
               and _deal_disclaimer_status_fact(row.item.title) == "status:unconfirmed" for row in items):
        return False
    estimates = [row for row in items if row.item.origin != "dart"
                 and re.search(r"(?:인수|매각)\s*(?:추진|협상|검토)|인수설|매각설", row.item.title)
                 and _price_facts(row.item.title)]
    if not estimates:
        return False
    return not any(has_current_contract_assertion(row.item)
                   or row.item.origin == "dart" and (row.item.metadata.get("transaction_material_fields") or {}).get("transaction_amount")
                   for row in items)


def negotiated_price_only(items: list[ClassifiedItem]) -> bool:
    """An offer under negotiation is not the price of a signed agreement."""
    news = [r.item for r in items]
    if not news or any(i.origin == "dart" for i in news):
        return False
    # Tie the qualification to the acquisition itself. An acquirer can still
    # be negotiating financing or employment terms after the SPA is signed.
    if not any(re.search(r"인수\s*(?:협상|추진|검토)|매각\s*협상", i.title)
               and _NEGOTIATED_TERMS.search(i.title + " " + i.raw_snippet)
               for i in news):
        return False
    if not any(pending_signing_only(i.title, i.raw_snippet) or re.search(r"(?:인수|매각)\s*협상", i.title) for i in news):
        return False
    return not any(confirmed_contract_clauses(i.title, i.raw_snippet) or
                   re.search(r"(?:거래|매각|인수)\s*(?:종결|완료)|(?:인수가|매각가|거래가격)\s*(?:합의|확정)", i.title)
                   for i in news)


def _current_sale_price_is_unset(items: list[ClassifiedItem]) -> bool:
    """Retain an unpriced process when peer headlines quote an estimate.

    A later signed price establishes a new fact. Earlier purchase costs and
    projections cannot override an explicit current statement that the sale
    price is still undecided.
    """
    undecided = []
    for index, classified in enumerate(items):
        item = classified.item
        if item.origin == "dart" or not re.search(r"매각|인수", item.title):
            continue
        for clause in re.split(r"(?<=[다요])\.|[!?]|\|", item.title + " " + item.raw_snippet):
            if re.search(r"지난해|작년|과거|당시|다른\s*거래|별도\s*거래", clause):
                continue
            if re.search(r"(?:매각|인수|거래)\s*(?:가격|대금|금액|규모).{0,18}(?:미정|확정되지\s*않|정해지지\s*않|미확정)", clause):
                undecided.append(event_item_chronology_key(classified, index))
    if not undecided:
        return False
    latest = max(undecided)
    return not any(
        event_item_chronology_key(classified, index) > latest
        and has_current_contract_assertion(classified.item)
        and _price_facts(classified.item.title)
        for index, classified in enumerate(items)
    )


def _visible_shareholder_demand_facts(title: str) -> set[str]:
    """Distinguish demands explicitly stated in the current public headline.

    This helper is called only after actor/issuer/action evidence is verified.
    Snippet-only requests cannot become a sent baseline through a generic
    'public letter' title. Nor does asking for withdrawal assert withdrawal.
    """
    facts: set[str] = set()
    for clause in re.split(r"…|⋯|\.{3}|[|;]", title):
        dense = re.sub(r"\s+", "", clause)
        if re.search(r"지난해|작년|당시|과거|요구했던|촉구했던", dense):
            continue
        if re.search(
            r"(?:요구|촉구|제안)(?:는|은|를|을)?(?:하지않|안했|안한다|안했다|없|아니|부인|"
            r"검토|예정|계획|가능성)|(?:요구|촉구|제안).{0,6}(?:계획없|사실없|사실무근)", dense,
        ):
            continue
        if re.search(r"등기이사.{0,24}(?:복귀|책임|무보수|택일)", dense):
            facts.add("condition:shareholder-demand:board-accountability")
        if re.search(r"배당(?:금|성향)?(?:을|를)?(?:확대|상향|증액)|(?:확대|상향|증액).{0,8}배당", dense):
            facts.add("condition:shareholder-demand:dividend-increase")
        withdrawal = re.search(
            r"(?P<target>[가-힣A-Za-z0-9&.·-]{2,40})(?:의)?\s+(?:경영권\s+)?"
            r"인수(?:를)?\s*(?:중단|철회|포기)", clause,
        )
        if withdrawal:
            target = canonical_company_name(withdrawal["target"]).casefold()
            if target:
                facts.add("condition:shareholder-demand:acquisition-withdrawal:" + target)
    return facts


def _regulatory_enforcement_facts(title: str, snippet: str) -> set[str]:
    if not is_transaction_enforcement_event(title, snippet):
        return {"status:observed"}
    facts = {"status:regulatory-enforcement"}
    dense = _normalize_material_text(title)
    if re.search(r"고발|검찰통보", dense):
        facts.add("status:regulatory-criminal-referral")
    if re.search(r"과징금(?:을)?(?:부과|의결|결정)|과징금\d", dense):
        facts.add("status:regulatory-fine")
    if re.search(r"수사의뢰|송치", dense):
        facts.add("status:regulatory-investigation-referral")
    return facts


def _current_contract_signing_facts(classified: ClassifiedItem) -> set[str]:
    """A signed agreement stated beneath a process headline.

    11/26: "LB PE, '삼전닉스 협력사' 유정시스템 인수 추진" reads as a plan, but its
    lead says "LB PE는 최근 유정시스템 인수를 위한 주식매매계약(SPA)을
    체결했다". A confirmed signing clause naming the headline's company, and
    not a past year or an earlier deal, is today's contract.
    """
    if classified.item.origin == "dart" or classified.deal_status not in {"process", "review", "rumor"}:
        return set()
    candidates = classified.item.metadata.get("company_candidates_by_source")
    title_companies = {
        _normalize_material_text(str(value))
        for value in (candidates.get("title", []) if isinstance(candidates, dict) else [])
    } - {""}
    if not title_companies:
        return set()
    published = classified.item.published_at
    current_days = {str(day.day) for day in (published, published - timedelta(days=1))} if published else set()
    for clause in confirmed_contract_clauses(classified.item.title, classified.item.raw_snippet or ""):
        dense = _normalize_material_text(clause)
        if not any(company in dense for company in title_companies):
            continue
        if re.search(r"지난해|작년|\d{4}년|당시|과거|바있|앞서|이전에|지난달|지난\d", dense):
            continue
        # A snippet often recaps an older signing; only a clause dated the
        # article's own day (or the day before) is today's contract.
        dated = {match.group(1) for match in re.finditer(r"(?<!\d)(\d{1,2})일", clause)}
        if not (dated & current_days or re.search(r"이날|오늘", clause)):
            continue
        return {"status:contract"}
    return set()


def _closing_target_date_facts(classified: ClassifiedItem) -> set[str]:
    """The new date a delayed closing is moved to, as reported today.

    12/01: "상상인저축은행 매각 협상 해 넘기나…내달 31일까지 재협상" is the
    eighth delay; the ledger already held a delay, so only the new date
    (12/31) tells the reader what changed.
    """
    item = classified.item
    published = item.published_at
    if item.origin == "dart" or not published:
        return set()
    text = f"{item.title} {item.raw_snippet}"
    if not re.search(r"연기|연장|재협상|미뤄|미루|해\s*넘", text):
        return set()
    dates = set()
    for sentence in re.split(r"(?<=[다요])\.\s*|[!?…⋯|]", text):
        # The date must be the deal's moved closing, in a sentence about the
        # deal ("매각·인수·처분·종결·잔금·거래"), never another event's date.
        if not re.search(r"매각|인수|처분|종결|잔금|거래|주식매매", sentence):
            continue
        for match in re.finditer(
                r"(?:(?P<next>내달|다음\s*달)|(?P<month>\d{1,2})\s*월)\s*(?P<day>\d{1,2})\s*일(?:로|까지)?\s*"
                r"(?:[^.!?…]{0,8})?(?:연기|연장|재협상|미뤄|미뤘|늦춰)", sentence):
            month = (published.month % 12) + 1 if match["next"] else int(match["month"])
            day = int(match["day"])
            if 1 <= month <= 12 and 1 <= day <= 31:
                dates.add(f"condition:closing-target:{month:02d}-{day:02d}")
    return dates if len(dates) == 1 else set()


def _current_schedule_change_facts(classified: ClassifiedItem) -> set[str]:
    """A decided change to the sale schedule stated beneath a process headline.

    11/09: "홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항" reads only
    as difficulty, but its snippet says the October deadline for letters of
    intent was dropped ("당초 … 접수할 예정이었으나, 최근 접수 기한을 정하지
    않고 … 방식으로 변경했다"). That changes the deal's status. Difficulty
    alone ("난항", "안갯속", "불투명") does not, and a past year, a
    possibility or a plan does not either.
    """

    if classified.item.origin == "dart" or classified.deal_status not in {"process", "review", "rumor"}:
        return set()
    candidates = classified.item.metadata.get("company_candidates_by_source")
    title_companies = {
        _normalize_material_text(str(value))
        for value in (candidates.get("title", []) if isinstance(candidates, dict) else [])
    } - {""}
    if not title_companies:
        return set()
    # The raw snippet, because the transaction evidence filter can drop the
    # clause; a clause counts only when it names the headline's company.
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", classified.item.raw_snippet or ""):
        dense = _normalize_material_text(clause)
        if not dense or not any(company in dense for company in title_companies):
            continue
        if re.search(r"지난해|작년|\d{4}년|당시|과거|바있", dense):
            continue
        # "예정이었으나 … 변경했다" contrasts the old plan with the change.
        uncontrasted = re.sub(r"(?:예정|계획)이었(?:으나|지만)|(?:으려|려)했(?:으나|지만)", "", dense)
        if re.search(r"예정|계획|가능성|검토|전망|우려|할수|될수|여부|부인|사실무근", uncontrasted):
            continue
        withdrawn = _has_sale_deadline_withdrawal(dense) and re.search(
            r"변경했|바꿨|전환했|이어가기로|하기로했|방식으로|않기로", dense
        )
        delayed = _has_transaction_process_delay(dense) and re.search(
            r"(?:연기|지연|순연)(?:됐|되었|했|하기로)|미뤄(?:졌|지게)|미루기로", dense
        )
        if withdrawn or delayed:
            return {"status:process-delayed"}
    return set()


def _current_process_supplement_facts(
    classified: ClassifiedItem,
    evidence_source: str,
) -> set[str]:
    """Keep proven new terms beneath risk/reapplication process headlines.

    The ordinary process guard still rejects historical signing references.
    This exception consumes only transaction-scoped snippet clauses and only
    a completed delay or explicitly renewed contract, never a terminal state.
    """

    if classified.deal_status != "process" or classified.item.origin == "dart":
        return set()
    title = classified.item.title
    is_risk = contract_failure_state(title) == "risk"
    is_restart = is_current_transaction_restart(title)
    if not is_risk and not is_restart:
        return set()
    snippet = evidence_source.removeprefix(title).strip()
    facts: set[str] = set()
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", snippet):
        dense = _normalize_material_text(clause)
        if not dense or re.search(r"(?<![가-힣])과거(?=\s|[,，]|$)", clause) or re.search(
            r"지난해|작년|종전|당시|지난\d{1,2}월|기존계약|"
            r"예정|계획|목표|검토|전망|가능성|여부|부인|사실무근|"
            r"(?:하지|되지)않|(?:할|될)수|했다는보도",
            dense,
        ):
            continue
        if is_risk and _has_transaction_process_delay(dense) and re.search(
            r"(?:연기|지연|순연|연장)(?:됐|되었|했)|미뤄(?:졌|왔)", dense,
        ):
            facts.add("status:process-delayed")
        if is_restart and re.search(r"재체결|새로|새롭게|새로운", dense) and re.search(
            r"(?:계약(?:\(spa\))?|spa)(?:을|를|도)?"
            r"(?:새로|새롭게|다시)?재?체결(?:했|해)", dense,
        ):
            facts.add("status:contract")
    return facts


def _transaction_material_evidence_text(item: NewsItem) -> str:
    """Scope material facts to the headline's transaction, with legacy support."""

    if item.origin == "dart":
        return f"{item.title} {item.raw_snippet}"

    scoped = current_event_evidence_text(item)
    if _normalize_material_text(scoped) != _normalize_material_text(item.title):
        return scoped

    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    if isinstance(metadata.get("company_candidates_by_source"), dict):
        return scoped

    # Old seeds and hand-built fixtures predate source-level company
    # provenance. Keep a snippet only when it repeats a concrete title entity;
    # a comparison paragraph about another company still stays excluded.
    title_text = re.sub(r"^\s*\[[^\]]+\]\s*", "", item.title)
    leading = re.match(r"(?P<company>[가-힣A-Za-z0-9&.㈜]{2,40})", title_text)
    candidates: list[object] = []
    companies = metadata.get("companies") or []
    if isinstance(companies, list):
        candidates.extend(companies)
    elif companies:
        candidates.append(companies)
    if leading:
        candidates.append(leading.group("company"))
    normalized_title = _normalize_material_text(item.title)
    normalized_snippet = _normalize_material_text(item.raw_snippet)
    if any(
        len(candidate) >= 2
        and candidate in normalized_title
        and candidate in normalized_snippet
        for value in candidates
        if (candidate := _normalize_material_text(str(value)))
    ):
        return f"{item.title} {item.raw_snippet}"
    return scoped


def _classified_current_state(
    classified: ClassifiedItem,
    normalized_text: str,
) -> str:
    """Return the state asserted by this article, excluding reactions."""

    if classified.story_role == "reaction":
        return ""
    if is_filing_correction_request(classified.item.title):
        return "correction-requested"
    if (
        classified.item.origin == "dart"
        and _dart_filing_family(_normalize_material_text(classified.item.title)) == "deal-cancellation"
    ):
        # Official cancellation form names may contain ``취소ㆍ부인`` as a
        # fixed label. That is not a journalistic denial of the cancellation.
        return "failed"
    if has_terminated_spa_after_application_withdrawal(classified.item):
        return "failed"
    if is_regulatory_application_withdrawal(classified.item.title, classified.item.raw_snippet):
        return "ongoing"
    if has_partial_transaction_completion(classified.item):
        return "ongoing"
    if is_future_transaction_completion(classified.item):
        return "confirmed" if has_current_contract_assertion(classified.item) else "ongoing"
    if _has_only_pending_or_negated_completion(classified.item.title):
        return "confirmed" if has_current_contract_assertion(classified.item) else "ongoing"
    headline = _normalize_material_text(classified.item.title)
    if (
        contract_failure_state(headline) == "risk"
        and not _has_actual_failed_status(headline)
    ):
        return "ongoing"
    if (
        classified.stage == "딜 무산/후속"
        and failure_is_transaction_outcome(classified.item.title,
            _transaction_material_evidence_text(classified.item).removeprefix(classified.item.title).strip())
    ):
        return "failed"
    if classified.deal_status == "completed":
        return "completed"
    if classified.deal_status == "failed":
        # A classifier label alone is not enough to terminate an event.  A
        # roundup can describe a seventh sale attempt (``6전7기``) and be
        # incorrectly tagged from historical failures even though its current
        # headline says a new owner was selected.  Require the current
        # headline itself to state the cancellation.
        headline = _normalize_material_text(classified.item.title)
        if failure_is_transaction_outcome(classified.item.title):
            return "failed"
        if _is_current_process_headline(classified):
            return "ongoing"
        return ""
    disclaimer_fact = _deal_disclaimer_status_fact(
        _normalize_material_text(classified.item.title)
    )
    if disclaimer_fact:
        return disclaimer_fact.removeprefix("status:")
    if (
        classified.deal_status in {"process", "review", "rumor"}
        and classified.stage == "진행 중 딜/매각설"
    ):
        return "ongoing"
    if classified.deal_status in {"signed", "announced"}:
        if classified.stage == "확정 딜/공시":
            return "confirmed"
        if classified.stage == "진행 중 딜/매각설":
            return "ongoing"
    # Legacy seeds and a few tests predate structured deal status.  Preserve
    # their material title/snippet transitions only when the structured status
    # is genuinely unavailable; live-classified process articles never take
    # this fallback, so stale snippets cannot override the current headline.
    terminal_facts = _status_facts(normalized_text).intersection(
        {"status:completed", "status:failed"}
    )
    if "status:failed" in terminal_facts and not failure_is_transaction_outcome(
        classified.item.title,
        _transaction_material_evidence_text(classified.item).removeprefix(classified.item.title).strip(),
    ):
        terminal_facts.discard("status:failed")
    if len(terminal_facts) == 1:
        return next(iter(terminal_facts)).removeprefix("status:")
    if classified.stage == "진행 중 딜/매각설":
        return "ongoing"
    if classified.stage == "확정 딜/공시":
        return "confirmed"
    return ""


def _is_explicit_restart_headline(classified: ClassifiedItem) -> bool:
    if classified.stage != "진행 중 딜/매각설":
        return False
    if is_current_transaction_restart(
        classified.item.title,
        future_completion=is_future_transaction_completion(classified.item),
    ):
        return True
    # Keep lexical boundaries: '새빛소재 매각' must not become '재매각'
    # when whitespace is removed. The scoped restart parser above handles
    # dense transaction phrases such as '매각재추진' independently.
    return bool(re.search(
        r"(?<![가-힣A-Za-z0-9])(?:재\s*추진|다시\s*추진|재\s*매각|재\s*입찰|"
        r"협상\s*재개|입찰\s*재개|새\s*원매자)", classified.item.title,
    ))


def _is_current_process_headline(
    classified: ClassifiedItem, *, require_milestone: bool = False,
) -> bool:
    """Return whether an ongoing headline can supersede an older terminal state.

    Publication time alone is not enough: search results can publish a recap
    after a closing or cancellation.  Require a present-tense transaction
    milestone in the headline, and reject explicit retrospective framing.
    """

    title = _normalize_material_text(classified.item.title)
    retrospective_terms = (
        "과정재조명",
        "재조명",
        "과거보도",
        "과거기사",
        "당시",
        "회고",
        "되짚",
        "비하인드",
        "전말",
    )
    if (
        any(term in title for term in retrospective_terms)
        or _has_actual_failed_status(title)
        or _deal_disclaimer_status_fact(title)
    ):
        return False
    if classified.stage == "확정 딜/공시" and classified.deal_status in {
        "signed",
        "announced",
    }:
        return any(
            term in title
            for term in (
                "본계약체결",
                "인수계약체결",
                "매각계약체결",
                "주식양수도계약체결",
                "합병계약체결",
                "인수결정",
                "매각결정",
                "합병결정",
                "인수계약",
                "매각계약",
                "합병계약",
            )
        )
    if classified.stage != "진행 중 딜/매각설":
        return False
    if _is_explicit_restart_headline(classified):
        return True
    if re.search(
        r"(?:인수금융|대출|차입).{0,18}(?:계약기간|계약기한|만기)"
        r".{0,12}(?:연장|연기|지연)",
        title,
    ):
        return False

    current_process_terms = (
        "우선협상대상자선정",
        "우협선정",
        "본입찰",
        "예비입찰",
        "실사착수",
    )
    if not require_milestone:
        current_process_terms += (
            "매각추진",
            "인수추진",
            "매각착수",
            "인수검토",
            "매각검토",
            "협상중",
            "계약기간연장",
            "계약기한연장",
            "협상연장",
            "재협의",
            "재협상",
        )
    return any(term in title for term in current_process_terms)


def _latest_material_event_state(
    observations: list[
        tuple[tuple[datetime, int, str, int], str, bool]
    ],
    *,
    completed_reopenings: set[tuple[datetime, int, str, int]] | None = None,
) -> str:
    if not observations:
        return ""

    terminal = [
        value
        for value in observations
        if value[1] in {"completed", "failed"}
    ]
    if not terminal:
        return max(observations, key=lambda value: value[0])[1]

    latest_terminal = max(terminal, key=lambda value: value[0])
    later_current_processes = [
        value
        for value in observations
        if value[1] in {"confirmed", "ongoing", "unconfirmed"}
        and value[2]
        and value[0] > latest_terminal[0]
        # A late article saying only "인수 추진" can recap the same closing.
        # Reopening an explicitly completed deal requires an actual milestone
        # or restart, not publication time plus a generic progress label.
        and (latest_terminal[1] != "completed" or value[0] in (completed_reopenings or set()))
    ]
    if later_current_processes:
        return max(
            later_current_processes,
            key=lambda value: value[0],
        )[1]
    # Process articles often repeat an older milestone after a closing or
    # cancellation.  Only a current-tense process headline may supersede it.
    return latest_terminal[1]


def _reconcile_current_event_facts(
    facts: set[str],
    *,
    current_state: str = "",
    current_regulatory_state: str = "",
    has_current_renewed_contract: bool = False,
) -> set[str]:
    """Remove mutually exclusive current-state facts from one event card.

    Event history compares the facts visible in the current cluster.  Earlier
    process milestones remain useful until a terminal outcome is present, but
    once the transaction is completed or genuinely failed they must not make
    the same card look simultaneously ongoing.
    """

    reconciled = set(facts)
    if current_state in {"failed", "completed"}:
        reconciled.discard("status:failure-rebutted")
    if reconciled.intersection(
        {
            "control:control_transfer",
            "control:business_transfer",
            "control:joint_control",
        }
    ):
        # A residual minority stake discussed alongside the controlling
        # transaction is supporting context, not the control state of the
        # event as a whole.
        reconciled.discard("control:non_control")
    process_facts = {
        "status:preferred-bidder",
        "status:binding-bid",
        "status:preliminary-bid",
        "status:preliminary-bid-closed",
        "status:due-diligence",
        "status:due-diligence-completed",
    }
    if "status:public-sale-preparation" in reconciled:
        # A switch from bilateral talks to a public sale starts a fresh process
        # generation.  Earlier bidder and bid-stage labels are no longer the
        # current state of the transaction.
        reconciled.difference_update(process_facts)
    if current_state == "completed" or (
        not current_state and "status:completed" in reconciled
    ):
        reconciled.discard("status:failed")
        reconciled.discard("status:unconfirmed")
        reconciled.discard("status:denied")
        reconciled.discard("status:partial-completed")
        reconciled.difference_update(process_facts)
        reconciled.discard("stage:ongoing")
        reconciled.add("stage:confirmed")
    elif current_state == "failed" or (
        not current_state and "status:failed" in reconciled
    ):
        reconciled.discard("status:completed")
        reconciled.discard("status:contract")
        reconciled.discard("status:unconfirmed")
        reconciled.discard("status:denied")
        reconciled.difference_update(process_facts)
        reconciled.discard("stage:ongoing")
        reconciled.discard("stage:confirmed")
    elif current_state == "ongoing":
        reconciled.discard("status:completed")
        reconciled.discard("status:failed")
        if "status:process-restart" in reconciled and not has_current_renewed_contract:
            # A reopened sale begins a new process generation.  The terminated
            # generation's signed contract is history, not the current badge.
            reconciled.discard("status:contract")
        reconciled.discard("status:unconfirmed")
        reconciled.discard("status:denied")
        reconciled.discard("stage:confirmed")
        reconciled.add("stage:ongoing")
    elif current_state == "unconfirmed":
        reconciled.discard("status:completed")
        reconciled.discard("status:failed")
        reconciled.discard("status:denied")
        reconciled.discard("stage:confirmed")
        reconciled.add("status:unconfirmed")
        reconciled.add("stage:ongoing")
    elif current_state == "denied":
        reconciled.discard("status:completed")
        reconciled.discard("status:failed")
        reconciled.discard("status:unconfirmed")
        reconciled.discard("stage:confirmed")
        reconciled.add("status:denied")
        reconciled.add("stage:ongoing")
    elif current_state == "confirmed":
        reconciled.discard("status:failed")
        reconciled.discard("status:unconfirmed")
        reconciled.discard("status:denied")
        reconciled.discard("stage:ongoing")
        reconciled.add("stage:confirmed")
    if current_regulatory_state == "approved":
        reconciled.discard("status:regulatory-review")
    elif current_regulatory_state == "review":
        reconciled.discard("status:regulatory-approved")
    return reconciled


def _preferred_bidder_tag_applies_to_event(
    event_id: str,
    classified: ClassifiedItem,
) -> bool:
    """Keep a classifier milestone scoped to the event named by the card.

    A multi-target insurance roundup can correctly infer that KDB Life has a
    preferred bidder while its issue key points at Lotte Insurance.  Promoting
    that article-level tag without checking the target writes KDB's milestone
    into Lotte's history and creates a false daily update.
    """

    alias_subjects = {
        "alias:kdb생명|acquisition": ("kdb생명",),
        "alias:롯데손보매각|acquisition": ("롯데손보", "롯데손해보험"),
    }
    subjects = alias_subjects.get(event_id)
    if not subjects:
        return True

    roles = classified.item.metadata.get("transaction_party_roles")
    if isinstance(roles, dict):
        raw_targets = roles.get("target") or []
        if isinstance(raw_targets, str):
            raw_targets = [raw_targets]
        targets = {
            _normalize_material_text(str(value))
            for value in raw_targets
            if str(value).strip()
        }
        if targets:
            return any(
                subject in target
                for subject in subjects
                for target in targets
            )

    headline = _normalize_material_text(classified.item.title)
    milestone = r"(?:우선협상대상자|우협|새주인|찜)"
    return any(
        re.search(rf"{re.escape(subject)}.{{0,24}}{milestone}", headline)
        or re.search(rf"{milestone}.{{0,24}}{re.escape(subject)}", headline)
        for subject in subjects
    )


def history_event_id(cluster: IssueCluster) -> str:
    """Return a conservative cross-day identity.

    Semantic identity is limited to ownership transfers with an explicit
    subject, canonical deals with two parties, curated aliases that describe a
    specific transaction, concrete issuer-level IPOs, and funding events with
    an explicit round or amount.
    Noisy keys such as ``funding:삼성`` and all company/topic/url keys retain
    the representative article URL (or title), so ambiguity fails open.
    """

    if closing := subsidiary_closing(cluster.items):
        return "event:deal:" + "|".join(sorted((closing.buyer.casefold(), closing.target.casefold()))) + "|acquisition"
    if termination := termination_evidence(cluster):
        kind = "merger" if termination["stage"] == "merger_talks_ended" else "acquisition"
        return "event:deal:" + "|".join(sorted(name.replace(" ", "").casefold() for name in termination["parties"])) + "|" + kind

    # A history identity must depend only on this event.  Reusing a
    # delivery-wide registry can let an unrelated filing introduce a short
    # alias and mutate an already evaluated event ID during rendering.
    with entity_identity_context(cluster.items, inherit_active=False):
        event_id = _history_event_id_with_entity_identity(cluster)
    # 12/09 "ownership-transfer:한투와", "funding:두달새": particles and time
    # phrases are grammar, not a company. A subject that is nothing else
    # falls back to the article identity.
    cleaned = clean_event_identity(event_id)
    if cleaned is None or cleaned == event_id:
        return event_id
    return cleaned or _article_event_id(cluster)


def cluster_event_aliases(cluster: IssueCluster) -> set[str]:
    """Return conservative issuer-level aliases carried by an IPO roundup."""

    aliases: set[str] = set()
    for item in cluster.items:
        item_key = issue_key(item)
        if item_key.startswith("capital-market:") and item_key.endswith(":ipo"):
            aliases.add(f"event:{item_key}")

        title = item.item.title
        if item.event_type != "ipo" or not re.search(
            r"(?:상장\s*)?(?:예비심사|예심).{0,12}(?:승인|통과|결과)",
            title,
            flags=re.IGNORECASE,
        ):
            continue
        raw_companies = item.item.metadata.get("companies") or []
        if isinstance(raw_companies, str):
            raw_companies = [raw_companies]
        if not isinstance(raw_companies, list):
            continue
        companies = _explicit_ipo_roundup_issuers(title, raw_companies)
        if len(companies) < 2:
            continue
        aliases.update(
            f"event:capital-market:{company}:ipo"
            for company in companies
        )
    return aliases


def _explicit_ipo_roundup_issuers(
    title: str,
    raw_companies: list[object],
) -> set[str]:
    """Return companies explicitly enumerated as IPO issuers in the title."""

    title_issuers = {
        company
        for raw in explicit_ipo_roundup_title_issuers(title)
        if (company := canonical_company_name(raw))
    }
    if len(title_issuers) >= 2:
        return title_issuers

    milestone = re.search(
        r"(?:상장\s*)?(?:예비심사|예심).{0,12}(?:승인|통과|결과)",
        title,
        flags=re.IGNORECASE,
    )
    if not milestone:
        return set()
    prefix = title[: milestone.start()]
    positioned: list[tuple[int, int, str]] = []
    ignored = {"한국거래소", "코스닥시장본부", "코스닥", "거래소"}
    for raw_company in raw_companies:
        company = canonical_company_name(str(raw_company))
        if not company or company in ignored:
            continue
        matches: list[tuple[int, int]] = []
        for variant in entity_name_variants(company):
            if not variant:
                continue
            for match in re.finditer(re.escape(variant), prefix, flags=re.IGNORECASE):
                matches.append((match.start(), match.end()))
        if matches:
            start, end = min(matches, key=lambda value: (value[0], -value[1]))
            positioned.append((start, end, company))

    positioned.sort(key=lambda value: (value[0], value[1], value[2]))
    if len(positioned) < 2:
        return set()

    groups: list[list[tuple[int, int, str]]] = []
    current = [positioned[0]]
    for previous, candidate in zip(positioned, positioned[1:]):
        separator = prefix[previous[1] : candidate[0]]
        if re.fullmatch(
            r"\s*(?:(?:[·ㆍ・,/&+]|\b및\b|\b와\b|\b과\b|\b하고\b)\s*)+",
            separator,
        ):
            current.append(candidate)
            continue
        groups.append(current)
        current = [candidate]
    groups.append(current)

    explicit_groups = [group for group in groups if len(group) >= 2]
    if not explicit_groups:
        return set()
    best_group = max(
        explicit_groups,
        key=lambda group: (len(group), -group[0][0]),
    )
    return {company for _start, _end, company in best_group}


def _history_event_id_with_entity_identity(cluster: IssueCluster) -> str:
    if (cluster.key.startswith("event:leg:") and cluster.items
            and all(item.item.metadata.get("_transaction_leg") == cluster.key for item in cluster.items)):
        return cluster.key
    if (cluster.items and cluster.key.startswith("event:")
            and all(item.item.metadata.get("_coalesced_event_id") == cluster.key for item in cluster.items)):
        # Same-day variants coalesced in preflight keep the winner's ID.
        return cluster.key
    semantic_id = cluster_event_id(cluster)
    if semantic_id.startswith("exchange:") and all(
        item.item.metadata.get("_exchange_update", {}).get("key") == semantic_id for item in cluster.items
    ):
        return "event:" + semantic_id
    if semantic_id.startswith("event:ownership-transfer:"):
        return semantic_id
    if any(_coordinated_affiliate_merger_key(item) for item in cluster.items):
        # 12/03: seven reports of the 부산·경남은행 merger debate, each naming
        # the banks differently, are one merger.
        merger = verified_typed_event_key(cluster)
        if merger.startswith("deal:") and merger.endswith("|merger"):
            return "event:" + merger
    if semantic_id.startswith(("report:", "deal:", "asset-acquisition:", "asset-sale:")):
        # Rebuild the entire typed key from source evidence. A saved prefix or
        # canonical metadata alone must never establish a durable history ID.
        if verified_typed_event_key(cluster) == semantic_id:
            return "event:" + semantic_id
    if _is_trusted_editorial_event_id(cluster, semantic_id):
        return "event:" + semantic_id
    if _is_trusted_deal_event_id(cluster, semantic_id):
        return "event:" + semantic_id
    if _is_trusted_alias_event_id(semantic_id):
        return "event:" + semantic_id
    if _is_trusted_capital_market_event_id(cluster, semantic_id):
        return "event:" + semantic_id
    funding_id = _conservative_funding_event_id(cluster, semantic_id)
    if funding_id:
        return funding_id
    return _article_event_id(cluster)


def _article_event_id(cluster: IssueCluster) -> str:
    representative = cluster.representative
    url = _normalize_event_url(representative.item.url)
    if url:
        anchor = "url:" + url
    else:
        title = _normalize_material_text(representative.item.title)
        anchor = "title:" + title
    return "event:article:" + hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:24]


def event_url_hash(url: str) -> str:
    normalized = _normalize_event_url(url)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _entry_url_hashes(entry: dict[str, Any]) -> set[str]:
    """Return URL provenance from both current and legacy seed fields."""

    return {
        str(value)
        for field in ("observed_url_hashes", "seed_url_hashes")
        for value in entry.get(field, [])
        if str(value).strip()
    }


def _dart_item_family_keys(item: ClassifiedItem) -> set[str]:
    if item.item.origin != "dart":
        return set()
    metadata = item.item.metadata
    stored = metadata.get("dart_event_family_keys")
    if isinstance(stored, list):
        values = {
            str(value).strip()
            for value in stored
            if str(value).strip()
        }
        if values:
            return values
    report_name = item.item.raw_snippet or item.item.title.partition(" - ")[2]
    parties = metadata.get("transaction_parties") or ()
    return set(
        dart_event_family_keys(
            report_name=report_name,
            corp_code=metadata.get("corp_code"),
            corp_name=item.item.title.partition(" - ")[0],
            receipt_no=metadata.get("receipt_no"),
            original_receipt_no=metadata.get("dart_original_receipt_no"),
            transaction_parties=parties,
            is_correction=_is_dart_correction(item),
        )
    )


def _is_dart_correction(item: ClassifiedItem) -> bool:
    if item.item.origin != "dart":
        return False
    metadata_value = item.item.metadata.get("dart_is_correction")
    if isinstance(metadata_value, bool):
        return metadata_value
    return bool(
        re.match(
            r"^\s*(?:[^-]+-\s*)?\[(?:기재|첨부|일괄)?정정\]",
            item.item.title,
        )
    )


def _entry_family_keys(entry: dict[str, Any]) -> set[str]:
    return {
        str(value)
        for value in entry.get("observed_family_keys", [])
        if str(value).strip()
    }


def _recent_event_ids_by_url_hash(
    events: dict[str, Any],
    current_time: datetime,
) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for event_id, entry in events.items():
        if not isinstance(entry, dict) or not _entry_is_recent(entry, current_time):
            continue
        for value in _entry_url_hashes(entry):
            result.setdefault(value, set()).add(event_id)
    return result


def _recent_event_ids_by_family_key(
    events: dict[str, Any],
    current_time: datetime,
) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for event_id, entry in events.items():
        if not isinstance(entry, dict) or not _entry_is_recent(entry, current_time):
            continue
        for value in _entry_family_keys(entry):
            result.setdefault(value, set()).add(event_id)
    return result


def _event_ids_matching_family_keys(
    family_keys: set[str],
    event_ids_by_family_key: dict[str, set[str]],
    *,
    allow_broad_fallback: bool,
) -> set[str]:
    """Match only receipt- or party-qualified DART identities."""

    for prefix in ("dart:receipt:", "dart:deal:"):
        matches = {
            event_id
            for key in family_keys
            if key.startswith(prefix)
            for event_id in event_ids_by_family_key.get(key, set())
        }
        if matches:
            return matches
    # Issuer + report family omits both the counterparty and original receipt.
    # Even one recent match can be a different transaction, so it remains
    # provenance only and is never sufficient for resend suppression.
    _ = allow_broad_fallback
    return set()


def _reviewed_history_owner_id(
    event_id: str, events: dict[str, Any], current_time: datetime,
) -> str:
    """Resolve only explicit, reviewed ID links to their one ledger owner.

    Collection/identity heuristics never populate these links.  They are an
    auditable correction of existing coverage, not a same-company alias rule.
    """
    owners = {
        key for key, entry in events.items()
        if isinstance(entry, dict)
        and event_id in entry.get("reviewed_history_aliases", [])
        and _entry_is_recent(entry, current_time)
    }
    if len(owners) > 1 or (owners and event_id in events and event_id not in owners):
        raise EventLedgerError(f"Ambiguous reviewed history alias: {event_id}")
    return next(iter(owners)) if owners else event_id


def _portfolio_response_sources(cluster: IssueCluster) -> list[dict[str, str]]:
    """Keep raw members of one proved response, not a global company alias."""
    key = verified_typed_event_key(cluster)
    if not key.startswith("report:portfolio-response:"):
        return []
    return [
        {"title": item.item.title, "url": item.item.url,
         "raw_snippet": item.item.raw_snippet,
         "published_at": item.item.published_at.isoformat()}
        for item in cluster.items if item.item.published_at
    ]


def _same_source_bound_joint_target(items: list[ClassifiedItem]) -> bool:
    targets: set[str] = set()
    for item in items:
        evidence = joint_acquisition_evidence(item.item.title, item.item.raw_snippet)
        if not evidence or len(evidence.get("buyers", [])) < 2:
            return False
        target = canonical_company_name(str(evidence.get("target") or ""))
        if not target:
            return False
        targets.add(target)
    return bool(items) and len(targets) == 1


def _joint_acquisition_sources(cluster: IssueCluster) -> list[dict[str, str]]:
    """Retain only exact-source joint buyer roles for one named target."""
    if not _same_source_bound_joint_target(cluster.items):
        return []
    key = verified_typed_event_key(cluster)
    if not key.startswith("deal:") or key != cluster_event_id(cluster):
        return []
    return [
        {"title": item.item.title, "url": item.item.url,
         "raw_snippet": item.item.raw_snippet,
         "published_at": item.item.published_at.isoformat()}
        for item in cluster.items if item.item.published_at
    ]


def _validated_portfolio_response_aliases(
    event_id: str, entry: dict[str, Any], current_time: datetime,
) -> set[str]:
    return _validated_source_member_aliases(event_id, entry, current_time,
        semantic_prefix="report:portfolio-response:", source_field="portfolio_response_sources")


def _validated_joint_acquisition_aliases(
    event_id: str, entry: dict[str, Any], current_time: datetime,
) -> set[str]:
    return _validated_source_member_aliases(event_id, entry, current_time,
        semantic_prefix="deal:", source_field="joint_acquisition_sources")


def _validated_source_member_aliases(
    event_id: str, entry: dict[str, Any], current_time: datetime,
    *, semantic_prefix: str, source_field: str,
) -> set[str]:
    """Rebuild exact source-member scopes before comparing a later repost.

    A response may use a locally proved short subject, or a joint-acquisition
    source may name the buyer's group instead of the legal buyer. Its own key
    can match the delivered event only while the entire saved source set still
    proves that event. Joint deals additionally require one exact named target
    and explicit joint buyer roles in every source. Saved canonical metadata
    or arbitrary alias strings cannot establish these links.
    """
    if not event_id.startswith("event:" + semantic_prefix) or not entry.get("last_sent"):
        return set()
    rows = entry.get(source_field)
    if not isinstance(rows, list) or not rows or len(rows) > 40:
        return set()
    items = []
    try:
        sent = _parse_ledger_timestamp(entry["last_sent"])
        for row in rows:
            if not isinstance(row, dict) or any(not isinstance(row.get(key), str)
                    for key in ("title", "url", "raw_snippet", "published_at")):
                return set()
            published = datetime.fromisoformat(row["published_at"])
            if (published.tzinfo is None or published > sent or sent > current_time
                    or not row["url"].startswith(("https://", "http://"))):
                return set()
            source = NewsItem(title=row["title"], url=row["url"], source="event-history",
                              raw_snippet=row["raw_snippet"], published_at=published)
            items.append(ClassifiedItem(source, "", "", "", 0, ""))
    except (ValueError, TypeError):
        return set()
    if semantic_prefix == "deal:" and not _same_source_bound_joint_target(items):
        return set()
    if "event:" + verified_typed_event_key(items) != event_id:
        return set()
    return {"event:" + key for item in items
            if (key := verified_typed_event_key([item])).startswith(semantic_prefix)}


def _owner_result_primary_price_title(title: str, snippet: str = "") -> str:
    """Keep a rival's purchase amount out of a completed owner-change card.

    The first clause must independently establish the same named ownership
    result. Thus a buyer's own amount followed by its target/result remains
    intact, as does a standalone rival purchase or regulatory-review article.
    """
    pair = largest_shareholder_change_parties(title, snippet)
    clauses = re.split(r"…|⋯|\.{2,}|·{2,}", title, maxsplit=1)
    if not pair or len(clauses) != 2:
        return title
    primary_pair = largest_shareholder_change_parties(clauses[0], snippet)
    if primary_pair != pair:
        return title
    rival = re.match(
        r"\s*(?P<party>[가-힣A-Za-z][가-힣A-Za-z0-9&.]{1,39})"
        r"(?:\s+(?:회장|부회장|사장|대표))?\s*[,，]?\s*"
        r"\d[\d,.]*\s*(?:조|억|만)(?:원)?[^.!?。]{0,24}"
        r"(?:맞불|인수|매입|매수|취득)", clauses[1],
    )
    if not rival or not clean_company_candidate(rival['party']):
        return title
    owner = canonical_company_name(pair[0].removesuffix("그룹"))
    rival_owner = canonical_company_name(rival['party'].removesuffix("그룹"))
    return clauses[0] if rival_owner and rival_owner != owner else title


def _current_personal_disposal_pair(items: list[ClassifiedItem]) -> tuple[str, str] | None:
    pairs = {
        tuple(canonical_company_name(value) for value in pair)
        for item in items
        if (pair := personal_share_disposal_parties(item.item.title, item.item.raw_snippet))
    }
    return next(iter(pairs)) if len(pairs) == 1 else None


def _mark_already_delivered_co_listings(event_id: str, items: list[ClassifiedItem], events: dict[str, Any],
                                        current_time: datetime) -> None:
    """Name the co-listed companies a multi-company IPO headline repeats.

    12/01 "링크플로우·트위니, 코스닥 상장예비심사 신청" keyed 트위니 (new);
    링크플로우's filing went out on 11/27. The headline stays as published,
    and the card says which part was already delivered.
    """
    match = re.fullmatch(r"event:capital-market:([^:]+):ipo", event_id)
    if not match:
        return
    subject = match.group(1)
    for item in items:
        item.item.metadata.pop("_already_delivered_co_listings", None)
        head = re.split(r"[,，…⋯]", re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", item.item.title), maxsplit=1)[0]
        names = [value.strip() for value in re.split(r"[·ㆍ]", head)] if re.search(r"[·ㆍ]", head) else []
        delivered = []
        for name in names:
            key = canonical_company_name(name)
            entry = events.get(f"event:capital-market:{key}:ipo") if key and key != subject else None
            if isinstance(entry, dict) and entry.get("last_sent") and _entry_is_recent(entry, current_time):
                delivered.append({"name": name, "sent_at": str(entry["last_sent"])})
        if delivered:
            item.item.metadata["_already_delivered_co_listings"] = delivered


_RECENT_DEAL_ID_RE = re.compile(r"event:deal:([^|:]+)\|([^|:]+)\|(?:acquisition|strategic-stake|merger)")
_STOCK_MOVE_HEADLINE_RE = re.compile(
    r"주가|특징주|상한가|하한가|급등|급락|\d[\d만천백,.]*\s*원(?:으로|에)?\s*(?:하락|상승|마감|반등)"
)
_DEAL_HEADLINE_WORD_RE = re.compile(r"인수|매각|양도|양수|최대주주|지분|경영권|넘겨|넘긴|품어|품었|품는|합병")
_GRAMMAR_INDEX: dict[int, tuple[int, dict[str, set[str]]]] = {}


def _unkeyed_report_of_recent_deal(titles, texts, events, current_time) -> set[str]:
    """A report with no deal key that covers a deal delivered in the last week.

    12/09 "한익스프레스 최대주주 '산뜻'으로 변경…배우자 1인 회사에 넘겨" and
    "다이나믹솔루션, 로봇 자동화 알짜 '흥성엔지니어링' 77억에 인수" got article
    IDs and went out again, though deal:이석환|한익스프레스 and
    deal:다이나믹솔루션|흥성엔지니어링 were sent on 12/08. Every headline must
    name a party and a transaction word, and every article both parties.
    A share-price story ("에이피알 31만5500원으로 하락…브랜드501 인수 절차
    진행") is linked only by the receipt-verified recap rule.
    """
    if any(_STOCK_MOVE_HEADLINE_RE.search(title) for title in titles):
        return set()
    headlines = [compact_entity_text(title) for title in titles]
    articles = [compact_entity_text(text) for text in texts]
    owners = set()
    for previous_id, entry in events.items():
        parts = _RECENT_DEAL_ID_RE.fullmatch(previous_id)
        if not parts or not isinstance(entry, dict) or not entry.get("last_sent"):
            continue
        first, second = parts.groups()
        if min(len(first), len(second)) < 2 or first == second:
            continue
        if not timedelta(0) <= current_time - _parse_ledger_timestamp(entry["last_sent"]) <= timedelta(days=7):
            continue
        if (all((first in headline or second in headline) and _DEAL_HEADLINE_WORD_RE.search(headline)
                for headline in headlines)
                and all(first in article and second in article for article in articles)):
            owners.add(previous_id)
    # Two recent deals sharing a party ("A, B 인수" and "A, C 인수") stay apart.
    return owners if len(owners) == 1 else set()


def _legacy_grammar_variants(event_id: str, events: dict[str, Any]) -> set[str]:
    """Ledger IDs recorded with a particle or sale verb attached.

    About 90 delivered IDs carry grammar ("alias:mbk가",
    "ownership-transfer:jtbc는", "ownership-transfer:hll중앙도"). Current IDs
    are cleaned (identity_hygiene), so the old form must still match.
    """
    cleaned = clean_event_identity(event_id)
    if not cleaned:
        return set()
    cached = _GRAMMAR_INDEX.get(id(events))
    if cached is None or cached[0] != len(events):
        index: dict[str, set[str]] = {}
        for previous_id in events:
            variant = clean_event_identity(previous_id) if isinstance(previous_id, str) else None
            if variant and variant != previous_id:
                index.setdefault(variant, set()).add(previous_id)
        _GRAMMAR_INDEX.clear()
        cached = _GRAMMAR_INDEX[id(events)] = (len(events), index)
    return cached[1].get(cleaned, set()) - {event_id}


def _matching_previous_entries(
    event_id: str,
    url_hashes: set[str],
    family_keys: set[str],
    allow_broad_family_fallback: bool,
    events: dict[str, Any],
    event_ids_by_url_hash: dict[str, set[str]],
    event_ids_by_family_key: dict[str, set[str]],
    current_time: datetime,
    *,
    receipt_title_facts: dict[str, set[str]] | None = None,
    receipt_invalidated_facts: dict[str, set[str]] | None = None,
    current_joint_id_is_verified: bool = False,
    current_personal_disposal_pair: tuple[str, str] | None = None,
    current_titles: tuple[str, ...] = (),
    current_texts: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    matching_ids: set[str] = set()
    if event_id.startswith("event:article:") and current_titles and len(current_texts) == len(current_titles):
        matching_ids.update(_unkeyed_report_of_recent_deal(current_titles, current_texts, events, current_time))
    if event_id == "event:policy:supervision:" + BEAR_HUG_TOPIC:
        # Earlier releases used a calendar week, and initially mistook the
        # bill itself for a sale target. Neither legacy key proves passage.
        matching_ids.add("event:ownership-transfer:베어허그법")
        matching_ids.update(key for key in events if re.fullmatch(re.escape(event_id) + r":\d{4}-W\d{2}", key))
    if event_id.startswith("event:ownership-transfer:") and current_titles:
        # 11/24 sent "인스피언 - 타법인주식및출자증권취득결정" as
        # event:deal:라온시큐리티|인스피언; 12/01 "인스피언, 라온시큐리티 인수
        # 계약 체결" keyed the target alone. The same target with its buyer
        # named in today's headline is that delivered deal.
        target = event_id.removeprefix("event:ownership-transfer:")
        titles = [compact_entity_text(title) for title in current_titles]
        unit_candidates = set()
        unit_sale = all(re.search(r"사업(?:부|부문)?(?:매각|양도)|영업양도", title) and target in title
                        for title in titles)
        for previous_id, entry in events.items():
            parts = re.fullmatch(r"event:deal:([^|:]+)\|([^|:]+)\|acquisition", previous_id)
            if not parts or target not in parts.groups() or not isinstance(entry, dict):
                continue
            other, = set(parts.groups()) - {target} or {""}
            # 12/02 "케이쓰리아이, 주가 부진에 매각 무산" ends the 9/24 sale by
            # "이재영 외 3인": individual sellers are rarely named again.
            person_group = bool(re.search(r"외\d+(?:인|명)$", other))
            # 12/03 "영진약품, 소송·사채 상환에 378억원 지출…KT&G 차입 이어
            # 사업부 매각" revisits the unit sale to 안국약품 sent on 12/02.
            if len(other) < 2 or not entry.get("last_sent") or not _entry_is_recent(entry, current_time):
                continue
            if all((person_group or other in title) and target in title for title in titles):
                matching_ids.add(previous_id)
            elif (unit_sale and "control:business_transfer" in entry.get("facts", [])
                  and timedelta(0) <= current_time - _parse_ledger_timestamp(entry["last_sent"]) <= timedelta(days=7)):
                unit_candidates.add(previous_id)
        # A generic division sale cannot identify which of two recent transfers
        # it follows. Never borrow a second deal's history alongside a named one.
        if not matching_ids and len(unit_candidates) == 1 and event_id not in events:
            matching_ids.update(unit_candidates)
    merger = re.fullmatch(r"event:deal:([^|:]+)\|([^|:]+)\|merger", event_id)
    if merger and current_titles:
        # 11/17 sent the 진에어·에어부산·에어서울 merger as
        # event:deal:에어부산|에어서울|merger (party 진에어); 12/02 "진에어의
        # 에어서울·에어부산 합병" keyed 에어서울|진에어. A multi-party merger is
        # one deal when every company of both keys was a recorded party and
        # today's headlines name them all.
        current = set(merger.groups())
        titles = [compact_entity_text(title) for title in current_titles]
        for previous_id, entry in events.items():
            previous = re.fullmatch(r"event:deal:([^|:]+)\|([^|:]+)\|merger", previous_id)
            if (not previous or previous_id == event_id or not isinstance(entry, dict)
                    or not entry.get("last_sent") or not _entry_is_recent(entry, current_time)):
                continue
            recorded = set(previous.groups()) | {
                canonical_company_name(value.removeprefix("party:"))
                for value in entry.get("facts", []) if isinstance(value, str) and value.startswith("party:")
            }
            union = current | set(previous.groups())
            if len(union) >= 3 and union <= recorded | current and current & set(previous.groups()) and all(
                all(compact_entity_text(name) in title for name in union) for title in titles
            ):
                matching_ids.add(previous_id)
    reviewed_owner = _reviewed_history_owner_id(event_id, events, current_time)
    if reviewed_owner != event_id:
        matching_ids.add(reviewed_owner)
    exact = events.get(event_id)
    if isinstance(exact, dict) and _entry_is_recent(exact, current_time):
        matching_ids.add(event_id)
    if current_personal_disposal_pair:
        holder, issuer = current_personal_disposal_pair
        expected_id = "event:deal:" + "|".join(sorted((holder, issuer))) + "|strategic-stake"
        legacy_id = "event:ownership-transfer:" + issuer
        legacy_entry = events.get(legacy_id)
        if event_id == expected_id and isinstance(legacy_entry, dict):
            named_parties = {
                canonical_company_name(value.removeprefix("party:"))
                for value in legacy_entry.get("facts", [])
                if isinstance(value, str) and value.startswith("party:")
            }
            # Old issuer-only keys must prove the same personal holder. A
            # company match alone would borrow another shareholder's history.
            if holder in named_parties and not named_parties.difference({holder, issuer}):
                matching_ids.add(legacy_id)
    if event_id.startswith("event:report:portfolio-response:"):
        response_owners = {
            previous_id for previous_id, entry in events.items()
            if isinstance(entry, dict) and _entry_is_recent(entry, current_time)
            and event_id in _validated_portfolio_response_aliases(previous_id, entry, current_time)
        }
        if len(response_owners) == 1:
            matching_ids.update(response_owners)
    if current_joint_id_is_verified and event_id.startswith("event:deal:"):
        joint_owners = {
            previous_id for previous_id, entry in events.items()
            if isinstance(entry, dict) and _entry_is_recent(entry, current_time)
            and event_id in _validated_joint_acquisition_aliases(previous_id, entry, current_time)
        }
        if len(joint_owners) == 1:
            matching_ids.update(joint_owners)
    if receipt_title_facts and event_id.startswith("event:funding:"):
        subject, separator, discriminator = event_id.removeprefix("event:funding:").partition(":")
        legacy_id = "event:funding:" + subject
        legacy_entry = events.get(legacy_id)
        if (
            separator and discriminator.startswith("round:")
            and isinstance(legacy_entry, dict)
            and legacy_entry.get("last_sent")
            and timedelta(0) < current_time - _parse_ledger_timestamp(legacy_entry["last_sent"]) <= FUNDING_NEWS_WINDOW
            and _receipt_funding_rounds_for_entry(subject, legacy_entry, receipt_title_facts) == {discriminator}
        ):
            # A newly understood round can refine yesterday's generic ID,
            # but only its verified delivered headline proves which round.
            # The short news window avoids linking a later independent raise
            # merely because the recipient and round label happen to recur.
            matching_ids.add(legacy_id)
    for legacy_id in LEGACY_EVENT_IDS_BY_CURRENT_ID.get(event_id, ()):
        legacy_entry = events.get(legacy_id)
        if isinstance(legacy_entry, dict) and _legacy_event_mapping_is_compatible(
            event_id,
            legacy_id,
            legacy_entry,
        ):
            matching_ids.add(legacy_id)
    matching_ids.update(legacy_acronym_event_ids(event_id))
    matching_ids.update(_legacy_grammar_variants(event_id, events))
    for value in url_hashes:
        matching_ids.update(event_ids_by_url_hash.get(value, set()))
    matching_ids.update(
        _event_ids_matching_family_keys(
            family_keys,
            event_ids_by_family_key,
            allow_broad_fallback=allow_broad_family_fallback,
        )
    )
    entries: list[dict[str, Any]] = []
    for matching_id in sorted(matching_ids):
        entry = events.get(matching_id)
        if not isinstance(entry, dict) or not _entry_is_recent(entry, current_time):
            continue
        if receipt_invalidated_facts and (excluded := receipt_invalidated_facts.get(matching_id)):
            # Evaluation must never rewrite the sent ledger. Correct only the
            # comparison copy, including observed state used by legacy matching.
            entry = dict(entry)
            for field in ("facts", "observed_facts"):
                if field in entry:
                    entry[field] = [value for value in entry[field] if value not in excluded]
        if receipt_title_facts and event_id.startswith("event:funding:"):
            subject, _, discriminator = event_id.removeprefix("event:funding:").partition(":")
            if matching_id == "event:funding:" + subject and discriminator.startswith("round:"):
                delivered_rounds = _receipt_funding_rounds_for_entry(subject, entry, receipt_title_facts)
                if delivered_rounds.difference({discriminator}):
                    # A generic old entry may aggregate several rounds. Its
                    # amount facts have no source ownership, so even a known
                    # bridge headline cannot attribute a Series B amount to
                    # that bridge. Fail closed, including URL-linked matches.
                    continue
        if (
            event_id == "event:ownership-transfer:케이조선"
            and matching_id == "event:alias:태광산업케이조선|failed-deal"
            and isinstance(exact, dict)
            and exact.get("last_sent") and entry.get("last_sent")
            and _parse_ledger_timestamp(exact["last_sent"]) > _parse_ledger_timestamp(entry["last_sent"])
            and "status:process-restart" in exact.get("facts", [])
            and not {"status:failed", "status:completed"}.intersection(exact.get("facts", []))
        ):
            # Keep historical provenance and commercial facts, but do not
            # resurrect the old bidder's terminal phase after a later target
            # restart has already been delivered. Work on a copy; never edit
            # the operational ledger during history evaluation.
            entry = dict(entry)
            for field in ("facts", "observed_facts"):
                if field in entry:
                    entry[field] = [value for value in entry[field] if value not in {"status:failed", "status:completed"}]
        entries.append(entry)
    return entries


def _receipt_funding_round_matches(event_id: str, visible: set[str]) -> bool:
    if not event_id.startswith("event:funding:"):
        return False
    subject, _, discriminator = event_id.removeprefix("event:funding:").partition(":")
    round_name, _, tranche = discriminator.partition(':tranche:')
    return (
        discriminator.startswith("round:")
        and "funding-subject:" + subject in visible
        and {value for value in visible if value.startswith("round:")} == {round_name}
        and {value for value in visible if value.startswith('round-tranche:')} == ({'round-tranche:' + tranche} if tranche else set())
    )


def _receipt_funding_rounds_for_entry(
    subject: str,
    entry: dict[str, Any],
    receipt_title_facts: dict[str, set[str]],
) -> set[str]:
    result: set[str] = set()
    for url_hash in _entry_url_hashes(entry):
        visible = receipt_title_facts.get(url_hash, set())
        if 'funding-subject:' + subject not in visible:
            continue
        tranches = {value.removeprefix('round-tranche:') for value in visible if value.startswith('round-tranche:')}
        suffix = ':tranche:' + next(iter(tranches)) if len(tranches) == 1 else ''
        result.update(fact + suffix for fact in visible if fact.startswith('round:'))
    return result


def _current_event_provenance(
    items: list[ClassifiedItem],
    clusters: list[IssueCluster] | None = None,
) -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    observed_clusters = clusters if clusters is not None else cluster_items(items)
    for cluster in observed_clusters:
        event_id = history_event_id(cluster)
        values = result.setdefault(
            event_id,
            {
                "url_hashes": set(),
                "fingerprints": set(),
                "family_keys": set(),
                "event_aliases": set(),
                "dart_correction": set(),
            },
        )
        values["url_hashes"].update(
            value
            for item in cluster.items
            if (value := event_url_hash(item.item.url))
        )
        values["fingerprints"].update(
            value
            for item in cluster.items
            for value in _observation_fingerprints(item)
        )
        values["event_aliases"].update(cluster_event_aliases(cluster))
        for item in cluster.items:
            values["family_keys"].update(_dart_item_family_keys(item))
            if _is_dart_correction(item):
                values["dart_correction"].add("1")
    return result


def _merge_record_entries(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge recent URL-linked history before recording a stabilized ID."""

    if not entries:
        return {}

    merged: dict[str, Any] = {
        "facts": sorted(
            {
                str(value)
                for entry in entries
                for value in entry.get("facts", [])
                if str(value).strip()
            }
        ),
        "observed_url_hashes": sorted(
            {value for entry in entries for value in _entry_url_hashes(entry)}
        ),
        "observed_family_keys": sorted(
            {value for entry in entries for value in _entry_family_keys(entry)}
        ),
        "observed_facts": sorted(
            {
                str(value)
                for entry in entries
                for value in entry.get("observed_facts", [])
                if str(value).strip()
            }
        ),
        "observed_event_aliases": sorted(
            {
                str(value)
                for entry in entries
                for value in entry.get("observed_event_aliases", [])
                if str(value).strip()
            }
        ),
        "facts_schema_version": max(
            (_facts_schema_version(entry) for entry in entries),
            default=1,
        ),
    }
    reviewed_comparison_facts = {
        str(value)
        for entry in entries
        for value in entry.get("reviewed_comparison_facts", [])
        if str(value).strip()
    }
    if reviewed_comparison_facts:
        merged["reviewed_comparison_facts"] = sorted(reviewed_comparison_facts)
    reviewed_exclusions = {
        str(value) for entry in entries
        for value in entry.get("reviewed_comparison_excluded_facts", [])
        if str(value).strip()
    }
    if reviewed_exclusions:
        merged["reviewed_comparison_excluded_facts"] = sorted(reviewed_exclusions)
    reviewed_history_aliases = {
        str(value)
        for entry in entries
        for value in entry.get("reviewed_history_aliases", [])
        if str(value).strip()
    }
    if reviewed_history_aliases:
        merged["reviewed_history_aliases"] = sorted(reviewed_history_aliases)
    contexts = merge_verified_contexts([
        row for entry in entries for row in entry.get("verified_contexts", [])
        if isinstance(row, dict)
    ])
    if contexts:
        merged["verified_contexts"] = contexts
    first_seen = [str(entry["first_seen"]) for entry in entries if entry.get("first_seen")]
    last_seen = [
        str(entry.get("last_seen") or entry.get("last_sent"))
        for entry in entries
        if entry.get("last_seen") or entry.get("last_sent")
    ]
    if first_seen:
        merged["first_seen"] = _earliest_timestamp_value(first_seen)
    if last_seen:
        merged["last_seen"] = _latest_timestamp_value(last_seen)

    sent_entries = [entry for entry in entries if entry.get("last_sent")]
    if sent_entries:
        latest_sent = max(
            sent_entries,
            key=lambda entry: _parse_ledger_timestamp(entry["last_sent"]),
        )
        merged["last_sent"] = str(latest_sent["last_sent"])
        if latest_sent.get("failure_rebutted_at"):
            merged["failure_rebutted_at"] = latest_sent["failure_rebutted_at"]
        if latest_sent.get("last_sent_status"):
            merged["last_sent_status"] = str(latest_sent["last_sent_status"])
    disposition_entries = [
        entry
        for entry in entries
        if entry.get("delivery_disposition")
    ]
    if disposition_entries:
        latest_disposition = max(
            disposition_entries,
            key=lambda entry: _parse_ledger_timestamp(
                entry.get("last_seen") or entry.get("last_sent")
            ),
        )
        merged["delivery_disposition"] = str(
            latest_disposition["delivery_disposition"]
        )

    observed_fingerprints = {
        str(value)
        for entry in entries
        for value in entry.get("observed_fingerprints", [])
        if str(value).strip()
    }
    if observed_fingerprints:
        merged["observed_fingerprints"] = sorted(observed_fingerprints)

    seeded_entries = [entry for entry in entries if entry.get("seed_incomplete") is True]
    if seeded_entries:
        merged["seed_incomplete"] = True
        merged["seed_url_hashes"] = sorted(
            {
                str(value)
                for entry in seeded_entries
                for value in entry.get("seed_url_hashes", [])
                if str(value).strip()
            }
        )
        merged["seed_fingerprints"] = sorted(
            {
                str(value)
                for entry in seeded_entries
                for value in entry.get("seed_fingerprints", [])
                if str(value).strip()
            }
        )
        seeded_at = [str(entry["seeded_at"]) for entry in seeded_entries if entry.get("seeded_at")]
        if seeded_at:
            merged["seeded_at"] = _latest_timestamp_value(seeded_at)
    return merged


def _facts_schema_version(entry: dict[str, Any]) -> int:
    """Return a safe positive fact-schema version for old or malformed ledgers."""

    try:
        return max(1, int(entry.get("facts_schema_version", 1) or 1))
    except (TypeError, ValueError):
        return 1


def _observation_fingerprints(item: ClassifiedItem) -> set[str]:
    """Match a verified title restoration to the same observed URL/title.

    This preserves the ledger's existing URL/title observation contract.
    Different source URLs or different collected titles must still surface
    real follow-ups, even if they also went through title recovery.
    """

    current = _seed_item_fingerprint(item)
    fingerprints = {current} if current else set()
    recovery = item.item.metadata.get("title_recovery")
    if not isinstance(recovery, dict) or recovery.get("status") != "recovered":
        return fingerprints
    allowed_fields = {
        "same_url_observation": {"title"},
        "publisher_page": {"og:title", "twitter:title", "title"},
    }
    source_field = recovery.get("source_field")
    if not isinstance(source_field, str) or source_field not in allowed_fields.get(
        str(recovery.get("method")), set()
    ):
        return fingerprints
    original = recovery.get("original_title")
    restored = recovery.get("recovered_title")
    evidence_url = recovery.get("evidence_url")
    if not all(isinstance(value, str) and value.strip() for value in (original, restored, evidence_url)):
        return fingerprints
    article_key = canonical_article_url_key(item.item.url)
    if (
        not article_key
        or canonical_article_url_key(evidence_url) != article_key
        or _title_text(item.item.title) not in {_title_text(restored), strip_publisher_suffix(restored, original)}
        or not _looks_truncated(original)
        or not _is_completion(original, restored)
    ):
        return fingerprints
    original_item = replace(item, item=replace(item.item, title=original))
    if original_fingerprint := _seed_item_fingerprint(original_item):
        fingerprints.add(original_fingerprint)
    return fingerprints


def _seed_item_fingerprint(item: ClassifiedItem) -> str:
    """Fingerprint the exact URL/title pair captured by a seed baseline."""

    normalized_url = _normalize_event_url(item.item.url)
    normalized_title = _normalize_material_text(item.item.title)
    if not normalized_url or not normalized_title:
        return ""
    value = f"url:{normalized_url}\ntitle:{normalized_title}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _seed_hydration_is_allowed(entry: dict[str, Any], current_time: datetime) -> bool:
    """Allow one short, exact-article hydration after an artifact seed.

    Older ledgers intentionally fail open: without both a seed timestamp and
    URL/title fingerprints, newly discovered facts are treated as updates
    rather than silently absorbed into the baseline.
    """

    if entry.get("seed_incomplete") is not True or not entry.get("seeded_at"):
        return False
    fingerprints = entry.get("seed_fingerprints")
    if not isinstance(fingerprints, list) or not fingerprints:
        return False
    seeded_at = _parse_ledger_timestamp(entry["seeded_at"])
    elapsed = _as_kst(current_time) - seeded_at
    return timedelta(0) <= elapsed <= SEED_HYDRATION_WINDOW


def baseline_observed_events(
    items: list[ClassifiedItem],
    ledger_path: str | Path,
    *,
    observed_at: datetime | None = None,
) -> int:
    """Record a no-send observation baseline while preserving sent history.

    This is an explicit migration operation, not part of normal collection.
    Every current event receives its material facts, ``last_seen`` timestamp,
    source URL hashes, exact URL/title fingerprints, and a seed timestamp.
    Entries that have never been delivered do not get ``last_sent``.  When a
    stronger semantic ID replaces a legacy URL-based ID, matching seed URL
    hashes merge the old entry into the new one and keep the original delivery
    timestamp.
    """

    timestamp = _as_kst(observed_at or datetime.now(timezone.utc)).isoformat()
    current_time = datetime.fromisoformat(timestamp)
    observations: dict[str, dict[str, set[str]]] = {}
    for cluster in cluster_items(items):
        event_id = history_event_id(cluster)
        observation = observations.setdefault(
            event_id,
            {"facts": set(), "url_hashes": set(), "fingerprints": set()},
        )
        observation["facts"].update(material_event_facts(cluster))
        observation["url_hashes"].update(
            value
            for item in cluster.items
            if (value := event_url_hash(item.item.url))
        )
        observation["fingerprints"].update(
            value
            for item in cluster.items
            for value in _observation_fingerprints(item)
        )

    if not observations:
        return 0

    payload = load_event_ledger(ledger_path)
    events = payload.setdefault("events", {})
    if not isinstance(events, dict):
        raise EventLedgerError("Event ledger 'events' must be an object.")

    ids_by_url_hash: dict[str, set[str]] = {}
    for legacy_id, entry in events.items():
        if not isinstance(entry, dict) or not _entry_is_recent(entry, current_time):
            continue
        for value in _entry_url_hashes(entry):
            ids_by_url_hash.setdefault(value, set()).add(legacy_id)

    matching_ids_by_event: dict[str, set[str]] = {}
    target_ids_by_legacy: dict[str, set[str]] = {}
    for event_id, observation in observations.items():
        matching_ids = {event_id} if event_id in events else set()
        matching_ids.update(
            legacy_id
            for legacy_id in legacy_acronym_event_ids(event_id)
            if legacy_id in events
        )
        for url_hash in observation["url_hashes"]:
            matching_ids.update(ids_by_url_hash.get(url_hash, set()))
        matching_ids_by_event[event_id] = matching_ids
        for legacy_id in matching_ids:
            target_ids_by_legacy.setdefault(legacy_id, set()).add(event_id)

    migrated_legacy_ids = {
        legacy_id
        for matching_ids in matching_ids_by_event.values()
        for legacy_id in matching_ids
    }
    merged_events = {
        event_id: entry
        for event_id, entry in events.items()
        if event_id not in migrated_legacy_ids
    }
    for event_id, observation in observations.items():
        matching_ids = matching_ids_by_event[event_id]
        source_entries: list[dict[str, Any]] = []
        for legacy_id in matching_ids:
            source = events.get(legacy_id)
            if not isinstance(source, dict):
                continue
            source_copy = dict(source)
            if len(target_ids_by_legacy.get(legacy_id, set())) > 1:
                # A legacy cluster can split after identity rules improve.  In
                # that case each current event inherits the delivery timestamp
                # but only the provenance hashes that actually belong to it.
                source_copy["seed_url_hashes"] = sorted(
                    set(str(value) for value in source.get("seed_url_hashes", []))
                    .intersection(observation["url_hashes"])
                )
                source_copy["observed_url_hashes"] = sorted(
                    set(str(value) for value in source.get("observed_url_hashes", []))
                    .intersection(observation["url_hashes"])
                )
            source_entries.append(source_copy)
        merged = _merge_baseline_entries(
            source_entries,
            facts=observation["facts"],
            url_hashes=observation["url_hashes"],
            fingerprints=observation["fingerprints"],
            timestamp=timestamp,
        )
        merged_events[event_id] = merged

    payload["events"] = merged_events

    payload["version"] = LEDGER_VERSION
    payload["updated_at"] = _latest_timestamp_value(
        [value for value in [payload.get("updated_at"), timestamp] if value]
    )
    _write_json_atomic(Path(ledger_path), payload)
    return len(observations)


def load_event_ledger(path: str | Path) -> dict[str, Any]:
    ledger_path = Path(path)
    if not ledger_path.exists():
        return {"version": LEDGER_VERSION, "updated_at": None, "events": {}}
    try:
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EventLedgerError(f"Cannot read event ledger: {ledger_path}") from exc
    if not isinstance(payload, dict) or payload.get("version") != LEDGER_VERSION:
        raise EventLedgerError(
            f"Unsupported event ledger schema in {ledger_path}; expected version {LEDGER_VERSION}."
        )
    if not isinstance(payload.get("events"), dict):
        raise EventLedgerError(f"Event ledger has an invalid events object: {ledger_path}")
    _validate_ledger_payload(payload, ledger_path)
    return payload


def record_sent_events(
    briefing: Briefing,
    ledger_path: str | Path,
    recorded_at: datetime | None = None,
    *,
    seed_url_hashes: dict[str, list[str]] | None = None,
) -> None:
    """Persist event state only after Telegram delivery has succeeded."""

    if briefing.display_event_ids is None:
        return
    timestamp = (recorded_at or datetime.now(timezone.utc)).astimezone(KST).isoformat()
    current_time = datetime.fromisoformat(timestamp)
    receipt_title_facts = _delivered_semantic_facts_by_url(
        Path(ledger_path).parent.parent / ".delivery-receipts", current_time,
    )
    payload = load_event_ledger(ledger_path)
    events = payload.setdefault("events", {})
    observed_clusters = (
        briefing.delivery_clusters
        if briefing.delivery_clusters is not None
        else cluster_items(briefing.items)
    )
    current_provenance = _current_event_provenance(
        briefing.items,
        clusters=observed_clusters,
    )
    current_contexts: dict[str, list[dict[str, Any]]] = {}
    current_portfolio_sources: dict[str, list[dict[str, str]]] = {}
    current_joint_sources: dict[str, list[dict[str, str]]] = {}
    for cluster in observed_clusters:
        context_id = history_event_id(cluster)
        current_contexts.setdefault(context_id, []).extend(
            collect_verified_contexts(cluster, context_id, current_time)
        )
        if context_id.startswith("event:report:portfolio-response:") and (sources := _portfolio_response_sources(cluster)):
            current_portfolio_sources[context_id] = sources
        if context_id.startswith("event:deal:") and (sources := _joint_acquisition_sources(cluster)):
            current_joint_sources[context_id] = sources
    event_ids_by_url_hash = _recent_event_ids_by_url_hash(events, current_time)
    event_ids_by_family_key = _recent_event_ids_by_family_key(
        events,
        current_time,
    )
    seed_fingerprints: dict[str, list[str]] = {}
    if seed_url_hashes is not None:
        for cluster in observed_clusters:
            event_id = history_event_id(cluster)
            allowed_hashes = set(seed_url_hashes.get(event_id, []))
            if not allowed_hashes:
                continue
            seed_fingerprints[event_id] = sorted(
                {
                    value
                    for item in cluster.items
                    if event_url_hash(item.item.url) in allowed_hashes
                    for value in _observation_fingerprints(item)
                }
            )
    current_event_ids = set(briefing.event_statuses)
    delivered_event_facts = (
        briefing.event_facts
        if briefing.delivered_event_facts is None
        else briefing.delivered_event_facts
    )
    delivered_event_aliases = briefing.delivered_event_aliases
    displayed_event_ids = set(briefing.display_event_ids)
    # Apply issuer-level delivery evidence after the ordinary entries. A
    # standalone observation later in this loop must not overwrite a visible
    # milestone carried by today's roundup.
    pending_alias_deliveries: list[tuple[str, dict[str, Any], set[str]]] = []
    # A quality-gate hold is a pending editorial decision, not an observation
    # baseline.  Persisting its current facts would make the next run classify
    # the same unsent event as unchanged, so a later rule correction could
    # never release it.  A renderer-confirmed delivery wins defensively if a
    # malformed caller ever places an ID in both collections.
    quality_review_event_ids = {
        str(entry.get("event_id") or "").strip()
        for entry in (briefing.quality_review or [])
        if isinstance(entry, dict)
        and str(entry.get("event_id") or "").strip()
    }.difference(displayed_event_ids)
    for event_id in list(events):
        entry = events[event_id]
        if event_id not in current_event_ids and not _entry_is_recent(entry, current_time):
            del events[event_id]
    for event_id, status in briefing.event_statuses.items():
        if event_id in quality_review_event_ids:
            continue
        record_event_id = _reviewed_history_owner_id(event_id, events, current_time)
        provenance = current_provenance.get(
            event_id,
            {
                "url_hashes": set(),
                "fingerprints": set(),
                "family_keys": set(),
                "event_aliases": set(),
                "dart_correction": set(),
            },
        )
        exact_previous = events.get(event_id)
        has_exact_previous = isinstance(exact_previous, dict) and _entry_is_recent(
            exact_previous,
            current_time,
        )
        previous_entries = _matching_previous_entries(
            event_id,
            provenance["url_hashes"],
            provenance["family_keys"],
            bool(provenance["dart_correction"]),
            events,
            event_ids_by_url_hash,
            event_ids_by_family_key,
            current_time,
            receipt_title_facts=receipt_title_facts,
            current_joint_id_is_verified=event_id in current_joint_sources,
        )
        # A newly corrected parser ID can match a reviewed owner by the exact
        # article URL before anyone has approved that new ID as an alias.
        # Refresh the owner, without cloning its reviewed links or inventing a
        # new reusable alias from this one article.
        linked_reviewed_owners = {
            key for key, previous in events.items()
            if isinstance(previous, dict) and previous.get("reviewed_history_aliases")
            and any(previous is matched for matched in previous_entries)
        }
        if linked_reviewed_owners:
            if len(linked_reviewed_owners) != 1 or (
                event_id in events and event_id not in linked_reviewed_owners
            ):
                raise EventLedgerError(f"Ambiguous reviewed history owner: {event_id}")
            record_event_id = next(iter(linked_reviewed_owners))
        entry = _merge_record_entries(previous_entries)
        needs_facts_schema_migration = (
            _facts_schema_version(entry) < FACTS_SCHEMA_VERSION
        )
        matched_by_url = bool(previous_entries) and not has_exact_previous
        sent_facts: set[str] = set()
        for previous in previous_entries:
            entry_facts = {
                str(value)
                for value in previous.get("facts", [])
                if str(value).strip()
            }
            entry_facts.difference_update(
                _invalidated_sent_facts_for_entry(event_id, previous)
            )
            sent_facts.update(entry_facts)
        if not previous_entries:
            sent_facts.update(
                str(value)
                for value in entry.get("facts", [])
                if str(value).strip()
            )
        if (
            event_id in CURRENT_FACT_BASELINE_LEGACY_SPLITS
            and not has_exact_previous
        ):
            split_baseline = _legacy_split_baseline_facts(previous_entries)
            if split_baseline:
                sent_facts = split_baseline
        comparison_facts = sent_facts.union(
            {
                str(value)
                for field in ("observed_facts", "reviewed_comparison_facts")
                for value in entry.get(field, [])
                if str(value).strip()
            }
        )
        if status == "new" and _is_new_generation(
            set(briefing.event_facts.get(event_id, [])),
            comparison_facts,
        ):
            # Reviewed ID links describe the transaction subject and survive a
            # real restart; the old generation's comparison facts do not.
            entry = {
                "reviewed_history_aliases": entry["reviewed_history_aliases"]
            } if entry.get("reviewed_history_aliases") else {}
            sent_facts = set()
        reviewed_comparison_facts = set(entry.get("reviewed_comparison_facts", []))
        was_seed_incomplete = entry.get("seed_incomplete") is True
        same_observed_article = bool(
            provenance["fingerprints"].intersection(
                {
                    str(value)
                    for previous in previous_entries
                    for value in previous.get("observed_fingerprints", [])
                    if str(value).strip()
                }
            )
        )
        same_observed_url = bool(
            provenance["url_hashes"].intersection(
                {
                    value
                    for previous in previous_entries
                    for value in _entry_url_hashes(previous)
                }
            )
        )
        was_displayed = event_id in displayed_event_ids
        renderer_confirmed_delivery = (
            briefing.delivered_event_facts is None
            or event_id in briefing.delivered_event_facts
        )
        was_delivered = (
            status in {"new", "updated"}
            and was_displayed
            and renderer_confirmed_delivery
        )
        if was_delivered or was_seed_incomplete or matched_by_url or same_observed_article:
            # The ledger is a record of facts that were actually delivered,
            # not every fact merely observed by the collector.  Unchanged
            # events only refresh last_seen.
            sent_facts.update(delivered_event_facts.get(event_id, []))
        # A fact omitted from the material delta is not necessarily an old
        # delivered fact: new control/filing classifications are non-material
        # by design. Preserve the actual prior sent facts and explicit renderer
        # evidence above, without promoting current observations into delivery.
        if needs_facts_schema_migration and (
            same_observed_article or same_observed_url
        ):
            sent_facts.update(
                _facts_added_by_schema_migrations(
                    set(briefing.event_facts.get(event_id, []))
                ).difference(reviewed_comparison_facts)
            )
        entry["facts"] = sorted(sent_facts)
        entry["observed_facts"] = sorted(
            {
                str(value)
                for value in briefing.event_facts.get(event_id, [])
                if str(value).strip()
            }
        )
        entry["facts_schema_version"] = FACTS_SCHEMA_VERSION
        contexts = merge_verified_contexts(
            list(entry.get("verified_contexts", [])) + current_contexts.get(event_id, [])
        )
        if contexts:
            entry["verified_contexts"] = contexts
        entry["first_seen"] = entry.get("first_seen") or timestamp
        entry["last_seen"] = timestamp
        entry["observed_url_hashes"] = sorted(
            _entry_url_hashes(entry).union(provenance["url_hashes"])
        )
        entry["observed_family_keys"] = sorted(
            _entry_family_keys(entry).union(provenance["family_keys"])
        )
        entry["observed_event_aliases"] = sorted(
            {
                str(value)
                for value in entry.get("observed_event_aliases", [])
                if str(value).strip()
            }.union(provenance["event_aliases"])
        )
        if seed_url_hashes is None:
            entry["observed_fingerprints"] = sorted(
                {
                    str(value)
                    for value in entry.get("observed_fingerprints", [])
                    if str(value).strip()
                }.union(provenance["fingerprints"])
            )
        if was_delivered:
            visible = set(delivered_event_facts.get(event_id, []))
            if "status:failure-rebutted" in visible:
                entry["failure_rebutted_at"] = timestamp
            elif visible.intersection({"status:failed", "status:completed"}):
                entry.pop("failure_rebutted_at", None)
            if sources := current_portfolio_sources.get(event_id):
                entry["portfolio_response_sources"] = sources
            if sources := current_joint_sources.get(event_id):
                entry["joint_acquisition_sources"] = sources
            exclusions = set(entry.get("reviewed_comparison_excluded_facts", []))
            exclusions.difference_update(delivered_event_facts.get(event_id, []))
            if exclusions:
                entry["reviewed_comparison_excluded_facts"] = sorted(exclusions)
            else:
                entry.pop("reviewed_comparison_excluded_facts", None)
            entry["last_sent"] = timestamp
            entry["last_sent_status"] = status
            entry["delivery_disposition"] = "delivered"
        elif status in {"new", "updated"}:
            entry["delivery_disposition"] = "ignored_by_policy"
        if seed_url_hashes is not None and event_id in seed_url_hashes:
            entry["seed_incomplete"] = True
            entry["seed_url_hashes"] = sorted(
                {value for value in seed_url_hashes[event_id] if value}
            )
            entry["seed_fingerprints"] = seed_fingerprints.get(event_id, [])
            entry["seeded_at"] = timestamp
        else:
            for field in (
                "seed_incomplete",
                "seed_url_hashes",
                "seed_fingerprints",
                "seeded_at",
            ):
                entry.pop(field, None)
        events[record_event_id] = entry
        sent_aliases = (
            set(provenance["event_aliases"])
            if delivered_event_aliases is None
            else set(delivered_event_aliases.get(event_id, []))
        )
        for alias_event_id in provenance["event_aliases"]:
            if alias_event_id == event_id:
                continue
            if not was_delivered or alias_event_id not in sent_aliases:
                # Keep the observed relationship on the delivered event, but
                # do not create an issuer-level ledger entry.  Such an entry
                # would make a later standalone issuer article look already
                # sent even though its name was hidden behind "기사 N".
                continue
            alias_facts: set[str] = set()
            for cluster in observed_clusters:
                if history_event_id(cluster) != event_id:
                    continue
                for article in cluster.items:
                    single = IssueCluster(cluster.key, article, [article])
                    if alias_event_id in cluster_event_aliases(single):
                        alias_facts.update(material_event_facts([article]))
            alias_facts.intersection_update(delivered_event_facts.get(event_id, []))
            if alias_facts:
                pending_alias_deliveries.append((alias_event_id, dict(entry), alias_facts))

    for alias_event_id, source_entry, alias_facts in pending_alias_deliveries:
        existing_alias = events.get(alias_event_id)
        if isinstance(existing_alias, dict) and _entry_is_recent(existing_alias, current_time):
            alias_entry = dict(existing_alias)
            alias_entry["facts"] = sorted(set(alias_entry.get("facts", [])).union(alias_facts))
            alias_entry["observed_facts"] = sorted(
                set(alias_entry.get("observed_facts", [])).union(alias_facts)
            )
            for field in ("last_seen", "last_sent", "last_sent_status", "delivery_disposition", "facts_schema_version"):
                alias_entry[field] = source_entry[field]
        else:
            alias_entry = source_entry
            alias_entry["facts"] = sorted(alias_facts)
            alias_entry["observed_facts"] = sorted(alias_facts)
            alias_entry["observed_url_hashes"] = []
            alias_entry["observed_fingerprints"] = []
            alias_entry["observed_family_keys"] = []
            # An issuer alias must not inherit other issuers as its aliases.
            alias_entry["observed_event_aliases"] = [alias_event_id]
        for field in ("seed_incomplete", "seed_url_hashes", "seed_fingerprints", "seeded_at"):
            alias_entry.pop(field, None)
        events[alias_event_id] = alias_entry

    payload["version"] = LEDGER_VERSION
    payload["updated_at"] = timestamp
    _write_json_atomic(Path(ledger_path), payload)


def _is_trusted_alias_event_id(semantic_id: str) -> bool:
    if not semantic_id.startswith("alias:") or "|" not in semantic_id:
        return False
    alias_text, _action = semantic_id.removeprefix("alias:").rsplit("|", 1)
    aliases = {value for value in alias_text.split("|") if value}
    return bool(aliases.intersection(ALIAS_ACTION_OVERRIDES))


def _current_named_executive_departure(item: ClassifiedItem) -> tuple[str, str] | None:
    """Validate the existing company/person key using the current headline only."""
    if item.event_type != "governance":
        return None
    from newsclipper.issues import _personnel_event_key

    key = _personnel_event_key(item)
    if not re.fullmatch(
        r"governance:[^:]+:executive-departure:[가-힣]{2,4}", key,
    ):
        return None
    lead = re.split(r"…|⋯|\.{3}", html.unescape(item.item.title), maxsplit=1)[0]
    action = re.search(r"사임|사퇴|퇴임|해임", lead)
    if not action or re.search(
        r"과거|지난해|작년|재작년|당시|\d{4}년|\d+\s*년\s*전|회고|재취임|복귀\s*후|다시|재차", lead,
    ) or re.search(r"[?？]", lead):
        return None
    suffix = lead[action.end():].strip()
    if re.match(
        r"(?:(?:을|를)\s*)?(?:가능성|설|전망|검토|요구|압박|촉구|부인|사실\s*무근|"
        r"하나|할까|할지|인지|할\s*수|할\s*경우|한다면|하지\s*않|안\s*(?:해|한다|했다))", suffix,
    ):
        return None
    terminal = re.match(r"(?:(?:을|를)\s*)?(?P<state>완료|철회|취소|했다|하였다)", suffix)
    if terminal and not re.match(
        r"\s*(?:(?:은|는|이|가)\s*)?(?:예정|계획|목표|가능|전망|검토|여부|부인|사실\s*무근|"
        r"아니|보도\s*(?:를\s*)?부인|하지\s*않|안\s*했)", suffix[terminal.end():],
    ):
        state = "withdrawn" if terminal["state"] in {"철회", "취소"} else "completed"
        return key, state
    return key, ""


def _is_trusted_editorial_event_id(
    cluster: IssueCluster,
    semantic_id: str,
) -> bool:
    if semantic_id.startswith("bidder-withdrawal:"):
        return all(bidder_withdrawal_event_key(item) == semantic_id for item in cluster.items)
    if semantic_id.startswith("reorg:") and semantic_id.endswith(":split-launch"):
        name = semantic_id.removeprefix("reorg:").removesuffix(":split-launch")
        return bool(name) and all(
            item.item.origin == "dart"
            or canonical_company_name(split_launch_entity(item.item.title)) == name
            for item in cluster.items
        )
    if semantic_id.startswith("enforcement:"):
        return semantic_id == enforcement_cluster_key(cluster.items)
    if semantic_id.startswith("reaction:"):
        return all(union_merger_event_key(item) == semantic_id for item in cluster.items)
    if semantic_id.startswith("governance-analysis:"):
        parts = semantic_id.rsplit(":", 1)
        return (
            len(parts) == 2
            and bool(parts[0].removeprefix("governance-analysis:"))
            and bool(re.fullmatch(r"20\d{2}-\d{2}-\d{2}", parts[1]))
            and all(
                item.event_type == "governance"
                and item.story_role == "analysis"
                for item in cluster.items
            )
        )
    if semantic_id.startswith("dart-withdrawal:"):
        # Trust only the target/receipt-scoped identity rebuilt from the
        # current component.  An issuer-only withdrawal key can collapse
        # unrelated targets and must fall back to article provenance.
        return semantic_id == dart_acquisition_withdrawal_cluster_key(
            cluster.items
        )
    if semantic_id.startswith("regulatory-asset:"):
        return semantic_id == regulatory_asset_cluster_key(cluster.items)
    if semantic_id.startswith("regulatory:"):
        parties, separator, action = semantic_id.removeprefix(
            "regulatory:"
        ).rpartition(":")
        return (
            separator == ":"
            and action == "combination"
            and len([value for value in parties.split("|") if value]) == 2
            and all(item.stage in {"공정위/규제", COMBINATION_APPROVAL_STAGE} for item in cluster.items)
        )
    if semantic_id.startswith("governance:") and ":family-stake:" in semantic_id:
        return all((gift := disclosed_family_gift(row.item.title, row.item.raw_snippet))
                   and semantic_id == f"governance:{canonical_company_name(gift[0])}:family-stake:{gift[1]}"
                   for row in cluster.items)
    if semantic_id.startswith("governance:"):
        parts = semantic_id.split(":")
        if len(parts) == 4 and parts[2] == "executive-departure":
            return bool(cluster.items) and all(
                (evidence := _current_named_executive_departure(item))
                and evidence[0] == semantic_id for item in cluster.items
            )
        if len(parts) == 4 and parts[2] == "shareholder-demand":
            for item in cluster.items:
                evidence = shareholder_engagement_evidence(item.item.title, item.item.raw_snippet)
                if (item.event_type != "governance" or not evidence
                        or evidence.get("ambiguous") or not evidence.get("actor")
                        or evidence.get("action") != "shareholder-demand"
                        or canonical_company_name(evidence["company"]).casefold() != parts[1]
                        or canonical_company_name(evidence["actor"]).casefold() != parts[3]):
                    return False
            return bool(cluster.items)
        return (
            len(parts) == 4
            and parts[2] == "succession"
            and all(item.stage == "지배구조/승계" for item in cluster.items)
        )
    if semantic_id.startswith("policy:tax-reform:"):
        parts = semantic_id.split(":")
        return len(parts) == 4 and parts[2].isdigit()
    if semantic_id.startswith(('policy:kftc:', 'policy:supervision:')):
        return bool(cluster.items) and all(merger_remedy_policy_event_key(item) == semantic_id for item in cluster.items)
    return False


def _is_trusted_deal_event_id(cluster: IssueCluster, semantic_id: str) -> bool:
    if not semantic_id.startswith("deal:"):
        return False
    parts = semantic_id.removeprefix("deal:").split("|")
    if len(parts) != 3 or parts[-1] not in TRUSTED_DEAL_ACTIONS:
        return False
    if semantic_id == "deal:kai|한화그룹|strategic-stake":
        evidence = _normalize_material_text(
            " ".join(
                f"{item.item.title} {item.item.raw_snippet}"
                for item in cluster.items
            )
        )
        return bool(
            ("kai" in evidence or "한국항공우주산업" in evidence)
            and any(
                term in evidence
                for term in ("한화", "한화그룹", "한화시스템", "한화에어로")
            )
            and "지분" in evidence
        )
    if _structured_parties_cover_entities(cluster, parts[:2]):
        return True
    # A representative can use a short newsroom alias while another member
    # spells out the legal entity.  Trust the pair only when one current
    # headline itself names both canonical parties; do not combine evidence
    # from two unrelated single-party articles.
    return any(
        all(
            any(
                _normalize_material_text(variant) in title
                for variant in entity_name_variants(entity)
            )
            for entity in parts[:2]
        )
        for title in (
            _normalize_material_text(item.item.title)
            for item in cluster.items
        )
    )


def _is_trusted_capital_market_event_id(cluster: IssueCluster, semantic_id: str) -> bool:
    if not semantic_id.startswith("capital-market:"):
        return False
    if semantic_id.endswith(":ipo"):
        suffix = ":ipo"
        required_terms = (
            "ipo",
            "기업공개",
            "상장예비심사",
            "상장예심",
            "코스닥상장",
            "코스피상장",
            "공모",
        )
    elif semantic_id.endswith(":spac-merger"):
        suffix = ":spac-merger"
        required_terms = ("스팩합병", "spac합병")
    else:
        return False
    subject = semantic_id.removeprefix("capital-market:").removesuffix(suffix)
    if not subject or subject in AMBIGUOUS_FUNDING_SUBJECTS:
        return False
    if suffix == ":spac-merger" and "|" in subject:
        for row in cluster.items:
            parties = NAMED_SPAC_MERGER_HEADLINE.match(row.item.title)
            if (parties and tuple(subject.split("|")) == (
                    canonical_company_name(parties["spac"]), canonical_company_name(parties["issuer"]))
                    and (spac_merger_vote_passed(row.item.title, row.item.raw_snippet)
                         or completed_spac_milestones(row.item.title, row.item.raw_snippet))):
                return True
    normalized = _normalize_material_text(
        " ".join(
            f"{item.item.title} {item.item.raw_snippet}"
            for item in cluster.items
        )
    )
    return any(term in normalized for term in required_terms)


def _structured_parties_cover_entities(cluster: IssueCluster, entities: list[str]) -> bool:
    for classified in cluster.items:
        parties = classified.item.metadata.get("transaction_parties")
        if isinstance(parties, list) and len(parties) >= 2:
            normalized_parties = [_normalize_material_text(str(value)) for value in parties]
            if all(
                any(
                    _normalize_material_text(variant) in party
                    for party in normalized_parties
                    for variant in entity_name_variants(entity)
                )
                for entity in entities
            ):
                return True

        # DART encodes the issuer in the title and may list only the real
        # counterparty in structured fields. Issuer plus a role-verified party
        # is strong enough; schema placeholders are filtered by canonical name.
        if classified.item.origin != "dart":
            continue
        issuer = canonical_company_name(classified.item.title.partition(" - ")[0])
        if not issuer:
            continue
        structured_values = list(parties) if isinstance(parties, list) else []
        roles = classified.item.metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            for role_values in roles.values():
                if isinstance(role_values, str):
                    role_values = [role_values]
                if isinstance(role_values, list):
                    structured_values.extend(role_values)
        verified = {
            value
            for raw in structured_values
            if (value := canonical_company_name(str(raw)))
        }
        if issuer in entities and all(
            entity == issuer or entity in verified
            for entity in entities
        ):
            return True
    return False


def _conservative_funding_event_id(cluster: IssueCluster, semantic_id: str) -> str:
    if not semantic_id.startswith("funding:"):
        return ""
    subject = _normalize_funding_subject(semantic_id.removeprefix("funding:"))
    if not subject or subject in AMBIGUOUS_FUNDING_SUBJECTS:
        return ""

    rounds: set[str] = set()
    amounts: set[str] = set()
    has_explicit_funding_action = False
    has_material_funding_context = False
    for classified in cluster.items:
        if classified.event_type == "minority_equity":
            if classified.item.metadata.get("corporate_equity_review"):
                # Same issuer-level financing review as the original report.
                # The structure source identifies no amount, round or investor.
                has_explicit_funding_action = True
            # Investor contribution is not the investee's total round size.
            continue
        title = classified.item.title
        item_rounds = {"round:" + value for value in funding_headline_rounds(classified)} or _round_facts(title)
        explicit_action = bool(FUNDING_ACTION_RE.search(title))
        material_context = bool(FUNDING_MATERIAL_CONTEXT_RE.search(title))
        if not explicit_action and not item_rounds and not material_context:
            continue
        has_explicit_funding_action = has_explicit_funding_action or explicit_action
        has_material_funding_context = has_material_funding_context or material_context
        rounds.update(item_rounds)
        amounts.update(_funding_material_amount_discriminators(title))

    if len(rounds) == 1:
        tranches = set().union(*(funding_headline_tranches(item) for item in cluster.items))
        suffix = ':tranche:' + next(iter(tranches)) if len(tranches) == 1 else ''
        return f"event:funding:{subject}:{next(iter(rounds))}{suffix}"
    if (has_explicit_funding_action or has_material_funding_context) and len(amounts) == 1:
        return f"event:funding:{subject}:{next(iter(amounts))}"
    if (
        not rounds
        and not amounts
        and (has_explicit_funding_action or has_material_funding_context)
    ):
        # A concrete raise without a trustworthy round or proceeds amount is
        # still safer to group by a non-ambiguous investee than by a valuation
        # figure or publisher URL.  Generic "투자 소식" does not satisfy the
        # context guard and continues to fail open to article identity.
        return f"event:funding:{subject}"
    return ""


def _normalize_funding_subject(value: str) -> str:
    subject = re.sub(r"[^가-힣a-z0-9&.+-]", "", str(value or "").lower())
    # Korean and Latin spellings commonly alternate between outlets.  Limit
    # this normalization to the company-name suffix to avoid broad phonetic
    # matching that could merge unrelated issuers.
    return re.sub(r"에이아이$", "ai", subject)


def _funding_amount_discriminators(value: str) -> set[str]:
    return {fact for _, fact in _funding_amount_candidates(value)}


def _funding_amount_candidates(value: str) -> list[tuple[tuple[int, int], str]]:
    """Use the same compound-KRW parser as review and display."""
    text = str(value or "").lower().replace(",", "")
    candidates: list[tuple[tuple[int, int], str]] = []
    occupied: list[tuple[int, int]] = []
    for amount in iter_korean_won_amounts(text, include_small_amounts=True):
        span = (amount.start, amount.end)
        occupied.append(span)
        if amount.eok >= 1:
            if "." in amount.raw:
                value_text = (
                    format(amount.eok.scaleb(-4), "f") + "조"
                    if amount.eok >= 10000 else format(amount.eok, "f") + "억"
                )
            else:
                value_text = canonical_korean_won_amount(amount.eok).removesuffix("원")
        else:
            value_text = format((amount.eok * 10000).normalize(), "f") + "만"
        candidates.append((span, "amount:krw:" + value_text))
    for pattern in (FUNDING_AMOUNT_RE, FUNDING_BARE_WON_RE):
        for match in pattern.finditer(text):
            if any(start <= match.start() < end for start, end in occupied):
                continue
            unit = match.group("unit") or ""
            currency = (
                "usd" if pattern is FUNDING_AMOUNT_RE and match.group("currency") == "달러"
                else "krw"
            )
            candidates.append((match.span(), f"amount:{currency}:{match.group('number')}{unit}"))
            occupied.append(match.span())
    return candidates


def _funding_material_amount_discriminators(value: str) -> set[str]:
    """Return only amounts locally described as funding proceeds.

    A funding article often includes valuation and operating metrics alongside
    the actual raise.  The nearest local label wins, so ``기업가치 1000억`` is
    excluded even when the same headline also says ``70억 투자 유치``.
    """

    text = str(value or "").lower().replace(",", "")
    positive_spans = [
        match.span() for match in FUNDING_MATERIAL_CONTEXT_RE.finditer(text)
    ]
    if not positive_spans:
        return set()
    background_spans = [
        match.span() for match in FUNDING_BACKGROUND_AMOUNT_RE.finditer(text)
    ]

    candidates = _funding_amount_candidates(text)

    result: set[str] = set()
    for amount_span, fact in candidates:
        if is_cumulative_funding_amount(text, *amount_span) or grant_funding_amount_role(text, *amount_span):
            continue
        positive_distance = min(
            _span_distance(amount_span, context_span)
            for context_span in positive_spans
        )
        background_distance = min(
            (
                _span_distance(amount_span, context_span)
                for context_span in background_spans
            ),
            default=FUNDING_AMOUNT_CONTEXT_DISTANCE + 1,
        )
        if (
            positive_distance <= FUNDING_AMOUNT_CONTEXT_DISTANCE
            and positive_distance < background_distance
        ):
            result.add(fact)
    return result


def _span_distance(left: tuple[int, int], right: tuple[int, int]) -> int:
    if left[1] <= right[0]:
        return right[0] - left[1]
    if right[1] <= left[0]:
        return left[0] - right[1]
    return 0


def _merge_baseline_entries(
    source_entries: list[dict[str, Any]],
    *,
    facts: set[str],
    url_hashes: set[str],
    fingerprints: set[str],
    timestamp: str,
) -> dict[str, Any]:
    merged_facts = {str(value) for value in facts if str(value).strip()}
    merged_hashes = {str(value) for value in url_hashes if str(value).strip()}
    observed_fingerprints: set[str] = set()
    first_seen_values = [timestamp]
    last_seen_values = [timestamp]
    sent_candidates: list[tuple[datetime, str, str | None]] = []

    for entry in source_entries:
        merged_facts.update(
            str(value)
            for value in entry.get("facts", [])
            if str(value).strip()
        )
        merged_hashes.update(_entry_url_hashes(entry))
        observed_fingerprints.update(
            str(value)
            for value in entry.get("observed_fingerprints", [])
            if str(value).strip()
        )
        if entry.get("first_seen"):
            first_seen_values.append(str(entry["first_seen"]))
        if entry.get("last_seen"):
            last_seen_values.append(str(entry["last_seen"]))
        elif entry.get("last_sent"):
            last_seen_values.append(str(entry["last_sent"]))
        if entry.get("last_sent"):
            sent_value = str(entry["last_sent"])
            sent_candidates.append(
                (
                    _parse_ledger_timestamp(sent_value),
                    sent_value,
                    str(entry.get("last_sent_status")) if entry.get("last_sent_status") else None,
                )
            )

    merged: dict[str, Any] = {
        "facts": sorted(merged_facts),
        "first_seen": _earliest_timestamp_value(first_seen_values),
        "last_seen": _latest_timestamp_value(last_seen_values),
        # Seed JSON intentionally omits snippets.  An exact URL/title
        # fingerprint lets the next live observation hydrate richer facts for
        # a short window without hiding a changed or genuinely updated story.
        "seed_incomplete": True,
        "seed_url_hashes": sorted(merged_hashes),
        "observed_url_hashes": sorted(merged_hashes),
        "seed_fingerprints": sorted(
            str(value) for value in fingerprints if str(value).strip()
        ),
        "seeded_at": timestamp,
    }
    if observed_fingerprints:
        merged["observed_fingerprints"] = sorted(observed_fingerprints)
    if sent_candidates:
        _sent_at, sent_value, sent_status = max(
            sent_candidates,
            key=lambda value: (value[0], value[2] or ""),
        )
        merged["last_sent"] = sent_value
        if sent_status:
            merged["last_sent_status"] = sent_status
    return merged


def _earliest_timestamp_value(values: list[str]) -> str:
    return min(values, key=lambda value: _parse_ledger_timestamp(value))


def _latest_timestamp_value(values: list[str]) -> str:
    return max(values, key=lambda value: _parse_ledger_timestamp(value))


def _has_closed_preliminary_bid(title: str, *, published_at: datetime | None = None) -> bool:
    """Recognize an asserted close of bidding for a named current deal."""

    headline = headline_primary_transaction_clause(str(title or ""))
    if not headline_primary_transaction_target(headline):
        return False
    # Retrospectives and schedules do not establish a new completed bidding
    # step. A date without an affirmative verb can itself be a deadline.
    if re.search(r"지난해|작년|재작년|과거|당시|\d+\s*년\s*전|회고|회상|사례|기념", headline):
        return False
    years = [int(value) for value in re.findall(r"(?<!\d)(20\d{2})\s*년", headline)]
    if years and (published_at is None or any(year < published_at.year for year in years)):
        return False
    for match in re.finditer(r"예비\s*입찰\s*(?:접수\s*)?(?:을|이|은|는|가)?\s*(?:마감|종료)", headline):
        prefix = headline[:match.start()]
        suffix = headline[match.end():]
        if re.search(r"내일|다음\s*(?:주|달)|내주|내달|오는|향후|앞으로|추후", prefix):
            continue
        if re.match(r"\s*(?:[\"'‘’“”])?\s*(?:예정|계획|추진|가능|전망|목표|임박|앞두|앞둔|직전|여부|할|후|전|까지|취소|철회|연기|실패|못|않|아니|안\s|하지|되지|된\s*것은|한\s*것은)", suffix):
            continue
        if re.search(r"[?？]|사실무근|마감.{0,12}(?:부인|취소|철회|연기|불발)", headline):
            continue
        if re.search(r"\d{1,2}\s*(?:일|월)\s*$", prefix) and not re.match(r"\s*(?:했다|됐다|하였다|되었다|완료)", suffix):
            continue
        if re.match(r"\s*(?:$|[,，…⋯]|\.{2,}|·{2,}|했다|됐다|하였다|되었다|완료)", suffix):
            return True
    return False


def _status_facts(text: str, *, source_text: str | None = None) -> set[str]:
    groups = {
        "status:completed": [
            "거래종결", "인수완료", "매각완료", "양도완료", "양수완료",
            "잔금완납", "대금완납", "클로징",
        ],
        "status:contract": [
            "주식양수도계약",
            "주식매매계약",
            "본계약",
            "spa체결",
            "인수계약체결",
            "인수계약",
            "매각계약",
            "합병계약",
        ],
        "status:tender-offer": ["공개매수"],
        "status:take-private": ["자진상폐", "자진상장폐지", "상장폐지추진"],
        "status:preferred-bidder": ["우선협상대상자", "우협대상자"],
        "status:binding-bid": ["본입찰"],
        "status:preliminary-bid": ["예비입찰"],
        "status:due-diligence": ["실사착수", "본실사", "실사돌입"],
        "status:public-sale-preparation": [
            "공개매각전환초읽기",
            "공개매각전환",
            "공개매각채비",
            "공개매각준비",
        ],
        "status:regulatory-blocked": ["기업결합불허", "승인불허", "심사기각"],
        "status:shareholder-reaction": ["주주서한", "주주가치", "행동주의", "대체인수자"],
    }
    facts = {
        fact
        for fact, terms in groups.items()
        if any(term in text for term in terms)
    }
    if scheduled_binding_bid(source_text or text) and not re.search(r"본입찰(?:에|을)?\s*(?:참여|응찰|제출)", source_text or text):
        facts.discard("status:binding-bid")
    if pending_tender(source_text or text):
        facts.discard("status:tender-offer")
        facts.add("condition:tender-decision-pending")
    # Explicit commencement is distinct from a reported timetable.
    if re.search(r"실사(?:에|를)?(?:착수|돌입|시작)(?:할|예정|전망|계획|가능|준비|전|못|불발|여부|할까)", text):
        facts.discard("status:due-diligence")
    elif re.search(r"실사(?:에|를)?(?:착수|돌입|시작)(?:했다|했으며|했다는|했고|$)", text):
        facts.add("status:due-diligence")
    # A proposed January bidder selection is not today's chosen bidder.
    # Preserve concise achieved-stage headlines, but honor local future and
    # negative qualifiers instead of promoting the mere milestone keyword.
    bid_states = _bid_milestone_states(source_text or text)
    facts.difference_update((bid_states["pending"] | bid_states["negated"]) - bid_states["asserted"])
    facts.update(_sale_launch_facts(source_text or text))
    if re.search(
        r"공개매각.{0,16}(?:판(?:을)?바꾼|전환|채비|준비|재입찰|재추진)",
        text,
    ):
        facts.add("status:public-sale-preparation")
    if is_fund_closing_context(text) or _has_only_pending_or_negated_completion(source_text or text):
        facts.discard("status:completed")
    if "우선협상대상자지정기간" in text and "연장" in text:
        facts.discard("status:preferred-bidder")
    # A list of prerequisites to a future closing does not establish that
    # an application was filed or the regulator has already cleared it.
    remaining = re.sub(
        r"(?:합병승인(?:과|및)(?:미국등)?(?:각국의?)?(?:규제당국의?)?)?(?:기업결합|공정위)(?:승인|심사)"
        r"(?:등)?(?:의)?(?:선행조건|[을를]?거쳐(?=.{0,32}(?:예정|계획|전망|목표|내년|분기)))",
        "", text,
    )
    if _has_regulatory_approval_status(remaining):
        facts.add("status:regulatory-approved")
    if is_regulatory_application_withdrawal(source_text or text):
        facts.add("status:regulatory-application-withdrawn")
    if _has_transaction_process_delay(text):
        facts.add("status:process-delayed")
    if _TERMS_REVISION_RE.search(re.sub(r"\s+", "", str(text or "").lower())):
        facts.add("status:terms-revised")
    if any(
        term in remaining
        for term in (
            "기업결합심사",
            "공정위심사",
            "승인심사",
            "기업결합승인신청",
            "인수승인신청",
            "합병승인신청",
            "승인을기다",
            "승인대기",
            "심사지연",
        )
    ):
        facts.add("status:regulatory-review")
    disclaimer_status = _deal_disclaimer_status_fact(text)
    if disclaimer_status:
        facts.add(disclaimer_status)
    if _has_actual_failed_status(text):
        facts.discard("status:unconfirmed")
        facts.discard("status:denied")
        facts.add("status:failed")
    facts.update(
        _capital_market_status_facts(source_text if source_text is not None else text)
    )
    return facts


def _has_only_pending_or_negated_completion(text: str) -> bool:
    """Keep an explicitly qualified closing out of visible completion facts.

    The title-only renderer clears inferred status labels, so the legacy fact
    fallback must observe these qualifiers too. In particular, adding sale and
    transfer synonyms must not turn ``매각 완료 예정`` into a delivered closing.
    """

    dense = re.sub(r"\s+", "", str(text or "").lower())
    matches = list(re.finditer(
        r"(?:인수|매각|양도|양수|합병|거래)(?:가|를)?(?:완료|종결)|클로징",
        dense,
    ))
    if not matches:
        return False
    for match in matches:
        tail = dense[match.end():]
        prefix = dense[max(0, match.start() - 20):match.start()]
        if (
            re.match(r"(?:[\"'‘’“”])?(?:예정|계획|추진|가능성|전망|목표|임박|직전|앞두|앞둔|눈앞|관측|여부|변수|불확실|관건|난항|조건|설(?:$|[에이은는]))", tail)
            or re.match(r"(?:하지|되지|한것은|된것은|된게|한게)(?:못|않|아니)|(?:하지|되지)못|아직아니", tail)
            or re.search(r"내년|다음달|내달|다음주|내주|익월", prefix)
        ):
            continue
        return False
    return True


# 11/26: "삐걱대는 SK이노·SKIET 흡수합병…매수가 30% 인상 '승부수'" changed the
# deal's terms; the amended filing carried it only in hashed condition fields,
# so the update had no visible fact and was dropped.
_TERMS_REVISION_RE = re.compile(
    r"(?:주식매수청구가격|매수청구가격|매수청구가|매수가|공개매수가격|공개매수가|인수가격|인수가|매각가|합병비율|교환비율|합병가액)"
    r"(?:를|을|도)?\d*(?:\.\d+)?(?:%|퍼센트)?(?:인상|상향|하향|인하|재조정|조정|변경|올려|올린|높여|낮춰)"
)


_SALE_DEADLINE_WITHDRAWAL_RE = re.compile(
    # 11/09: "접수 기한을 정하지 않고 … 협의를 이어가는 방식으로 변경",
    # "상시 접수 전환": the scheduled deadline is gone, so the sale is late.
    r"(?:기한|마감|시한)(?:을|를|은|는)?(?:별도로)?(?:정하지않|정해두지않|두지않|없애|철회|폐지)"
    r"|별도의?(?:기한|마감|시한)(?:을|를)?(?:정하지않|정해두지않|두지않)"
    r"|(?:상시|수시)(?:접수|입찰)(?:로|방식으로|체제로)?(?:전환|변경|바꾸|바꿨)"
    r"|(?:인수제안|인수의향서|매수제안|입찰제안서)(?:을|를)?(?:상시|수시)접수"
    r"|무기한(?:연기|연장|보류)"
    r"|(?:매각|입찰|거래)일정(?:을|이)?(?:전면)?백지화"
)


def _has_sale_deadline_withdrawal(dense: str) -> bool:
    return bool(_SALE_DEADLINE_WITHDRAWAL_RE.search(dense))


def _has_transaction_process_delay(text: str) -> bool:
    """Return true for an explicitly delayed transaction milestone or schedule."""

    dense = re.sub(r"\s+", "", str(text or "").lower())
    if not re.search(
        r"(?:매각|인수|합병|경영권|지분|주식양수도|영업양수|영업양도|공개매수|"
        # Sale-procedure milestones name the deal on their own
        # ("홈플러스 본입찰 일정 내년으로 연기").
        r"예비입찰|본입찰|인수의향서|loi|우선협상|딜클로징|거래종결)",
        dense,
    ):
        return False
    if _has_sale_deadline_withdrawal(dense):
        return True
    if re.search(
        r"(?:인수금융|대출|차입).{0,18}(?:계약기간|계약기한|만기).{0,12}"
        r"(?:연장|연기|지연)",
        dense,
    ):
        # A financing maturity extension is not a change to the acquisition
        # timetable itself, even though the same headline contains ``인수``.
        return False
    milestone = (
        r"(?:임시주총|임시주주총회|주주총회|주총|거래일|본계약|"
        r"(?:인수|매각|합병)?계약(?:기간|기한|종료일)?|협상|"
        r"일정|기한|중도금|잔금|대금)"
    )
    delay = r"(?:연기|미뤄|지연|순연|연장|재협의|재협상)"
    return bool(
        re.search(rf"{milestone}.{{0,24}}{delay}|{delay}.{{0,24}}{milestone}", dense)
    )


def _deal_disclaimer_status_fact(text: str) -> str:
    """Return a non-terminal fact for a company's transaction response."""

    dense = re.sub(r"\s+", "", str(text or "").lower())
    if not any(term in dense for term in ("매각", "인수", "합병", "m&a", "지분")):
        return ""
    if any(
        term in dense
        for term in (
            "확정된것없다",
            "확정된바없다",
            "결정된것없다",
            "결정된바없다",
            "구체적으로정해진바없다",
            "정해진바없다",
            "정해진것없다",
        )
    ) or re.search(r"(?:결정|확정|정해)(?:된|진)?(?:사항|사안|것|바)(?:은|이|는)?없|(?:재?매각설|인수설)(?:에|관련)?.{0,5}미확정", dense):
        # 11/26: "다올투자증권, 경영권 매각설에 '구체적으로 결정된 사항 없어'".
        return "status:unconfirmed"
    if any(
        term in dense
        for term in (
            "추진없다",
            "계획없다",
            "검토하지않는다",
            "검토한바없다",
            "논의한바없다",
            "사실이아니다",
            "금시초문",
            "사실무근",
            "인수설부인",
            "매각설부인",
            "합병설부인",
        )
    ):
        return "status:denied"
    return ""


def _named_merger_approval(title: str, snippet: str = "") -> str:
    """Match a named issuer approving the same set of merging companies.

    Keep the approver out of the participant set. Sorting the entire set
    recovers legacy receipts even when a different pair keyed the event.
    """
    match = re.match(
        r"^(?:\[[^]]+\]\s*)*(?P<actor>[\w&]+)\s*(?P<body>이사회|주주총회|주총)?\s*[,，]\s*"
        r"(?P<names>[\w&]+(?:의\s+|\s*[·ㆍ]\s*)[\w&]+(?:\s*[·ㆍ]\s*[\w&]+)*)\s+"
        r"(?:흡수\s*)?합병(?:안)?\s*(?:추진\s*)?(?:승인|의결|가결)"
        r"(?!\s*(?:예정|계획|전망|여부|검토|신청|요청|불발|보류|실패|가능|철회|연기|[?？]))"
        r"(?=$|[\s….,!·]|했다)",
        title.strip(),
    )
    if not match or re.search(r"공정위|위원회|금융위|당국|법원|정부|부처", match["actor"]):
        return ""
    parties = sorted(set(re.split(r"의\s+|\s*[·ㆍ]\s*", match["names"])))
    if len(parties) < 2:
        return ""
    body = match["body"]
    if not body:
        # Omitted vote body: only resolve it from an explicit decision in
        # the lead. A future shareholder meeting is not a second approval.
        votes = re.findall(
            r"(이사회|주주총회|주총)(?:에서|서|가|는)?\s*(?:합병안(?:을|이)?\s*)?"
            r"(?:의결|승인|가결)(?!\s*(?:예정|계획|전망|여부|필요|요청|불발|연기|실패|대기))",
            (snippet or "")[:160],
        )
        if len(set(votes)) != 1:
            return ""
        body = votes[0]
    body = "shareholder" if body in {"주주총회", "주총"} else "board"
    return "status:merger-approval:" + "|".join([body, match["actor"], *parties])


def _has_regulatory_approval_status(text: str) -> bool:
    """Distinguish a final approval from an application or pending review."""

    return has_confirmed_regulatory_approval(text)


def _has_actual_failed_status(text: str) -> bool:
    if transaction_claim_context(text) == "requested":
        return False
    text = re.sub(
        r"(?:특구|지정|허가|면허|자격)취소",
        "",
        text,
    )
    contract_state = contract_failure_state(text)
    if contract_state == "failed":
        return True
    if not any(
        term in text
        for term in ("무산", "불발", "철회", "취소", "결렬", "중단", "몰취")
    ):
        return False
    uncertain_failure = re.search(
        r"(?:무산|불발|철회|취소|결렬|중단|몰취)"
        r"(?:되나|될까|될(?:가능성|우려|위기|수도|수있|전망|관측)|"
        r"가능성|우려|위기|기로|갈림길|수도|여부|전망|관측|설)",
        text,
    )
    explicit_failure = re.search(
        r"(?:결국|끝내|최종|공식)?(?:무산|불발|철회|취소|결렬|중단|몰취)"
        r"(?:됐다|되었다|확정|결정|통보|발표|완료|공식)",
        text,
    ) or re.search(
        r"(?:결국|끝내|최종|공식)(?:무산|불발|철회|취소|결렬|중단|몰취)",
        text,
    )
    if (uncertain_failure or contract_state == "risk") and not explicit_failure:
        return False
    requested_stop = re.search(
        r"(?:철회|취소|중단).{0,12}(?:하라|촉구|요구|요청|압박|주장)",
        text,
    )
    completed_stop = re.search(
        r"(?:철회|취소|중단)(?:결정|확정|통보|발표|완료|했다|됐다)",
        text,
    )
    return not requested_stop or bool(completed_stop)


MNA_BID_STATUS_PATTERNS = {
    "status:preferred-bidder": r"우선협상(?:대상자?|자)|우협(?:대상자)?",
    "status:binding-bid": r"본입찰",
    "status:preliminary-bid": r"예비입찰",
}
SALE_LAUNCH_PATTERNS = {
    "status:sale-notice-published": r"매각공고(?!안)(?:를)?(?:게시|게재|공개|발표|냈|내고)|(?:오늘|이날)(?:부터)?(?:매각공고(?!안)|공개매각)",
    "status:loi-opened": r"(?:인수의향서(?:\(loi\))?|loi)(?:를)?접수(?:를)?(?:시작|개시|착수)",
}


def _sale_launch_facts(text: str, *, published_at: datetime | None = None) -> set[str]:
    # A later planned bidder selection terminates the notice's clause scope.
    # '오늘 공고 게시하고 내년 우협 선정 예정' has an achieved notice.
    states = _milestone_states(text, {**SALE_LAUNCH_PATTERNS, **MNA_BID_STATUS_PATTERNS})
    facts = set(states['asserted']).intersection(SALE_LAUNCH_PATTERNS)
    # A bare future date in a headline is meaningful only against its source
    # publication clock. '9일 공고 게시' on the 3rd is still a schedule.
    if published_at and facts:
        for clause in _status_fact_clauses(text):
            for fact, pattern in SALE_LAUNCH_PATTERNS.items():
                for match in re.finditer(pattern, clause):
                    prefix = clause[max(0, match.start() - 18):match.start()]
                    date_hint = re.search(r"(?:(\d{1,2})월)?(\d{1,2})일[^\d]*$", prefix)
                    if not date_hint:
                        continue
                    month = int(date_hint[1]) if date_hint[1] else published_at.month
                    day = int(date_hint[2])
                    if (month, day) > (published_at.month, published_at.day):
                        facts.discard(fact)
    return facts


def _only_historical_bid_mentions(item: NewsItem, pattern: str) -> bool:
    """A prior bidder selection in a retrospective cannot advance today's deal."""
    seen = False
    for clause in re.split(r"[.!?。|…⋯\n]", item.title + "\n" + item.raw_snippet):
        dense = re.sub(r"\s+", "", clause)
        for match in re.finditer(pattern, dense):
            seen = True
            before = re.split(r"이번|현재|새로|다시|그러나|하지만|이후", dense[:match.start()])[-1]
            after = dense[match.end():]
            if re.search(r"(?:선정|지정|낙점)(?:했으나|됐으나|했지만|됐지만|해|돼|하고).{0,65}"
                         r"(?:협상.{0,7}(?:종료|결렬|중단)|인수.{0,5}포기|이견을좁히지못)", after):
                continue
            if (re.search(r"앞서|지난달|지난해|당시", before)
                    and re.search(r"(?:협상|매각|인수).{0,12}(?:종료|결렬|중단|포기)", after)):
                continue
            if re.search(r"(?:과거|당시|재작년|수년전).{0,38}$", before):
                continue
            # A date after '선정되자' dates the response to that selection.
            # A future timetable mentioned after a current bid is unrelated.
            dates = re.findall(r"((?:19|20)\d{2})년", before[-40:])
            if re.match(r"(?:로|으로)?(?:선정|지정|낙점|마감)(?:되자|되면서|됐을때|당시)", after):
                dates.extend(re.findall(r"((?:19|20)\d{2})년", after[:28]))
            if not dates or int(dates[-1]) >= item.published_at.year - 1:
                return False
    return seen


def _bid_milestone_states(text: str) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {'asserted': set(), 'pending': set(), 'negated': set()}
    for clause in _status_fact_clauses(text):
        states = _milestone_states(clause, {**SALE_LAUNCH_PATTERNS, **MNA_BID_STATUS_PATTERNS})
        for fact, pattern in MNA_BID_STATUS_PATTERNS.items():
            mentions = list(re.finditer(pattern, clause))
            # A completed predicate closes this milestone before another
            # company's plan: 'A 우협대상자가 선정된 가운데 B 공고는 예정'.
            # Keep this rule local to bids; it must not broaden IPO timing.
            for mention in mentions:
                suffix = clause[mention.end():]
                achieved = re.match(
                    r'(?:은|는|이|가|을|를|로)*(?:최종)?'
                    r'(?:선정(?:까지|을)?(?:마쳤|완료|확정|했다|됐다|했|됐|된)|'
                    r'지정(?:했다|됐다|된)|낙점(?:했다|됐다|된)|'
                    r'마감(?:했다|됐다|된)|완료(?:했다|됐다|된))', suffix,
                )
                if not achieved:
                    continue
                tail = suffix[achieved.end():]
                if re.match(r'(?:것(?:은|이)?아니|바없|사실(?:은|이)?아니)', tail):
                    states['asserted'].discard(fact)
                    states['pending'].discard(fact)
                    states['negated'].add(fact)
                elif not re.match(r'(?:예정|계획|경우|다면)', tail):
                    states['asserted'].add(fact)
                    states['pending'].discard(fact)
            if mentions and all(re.match(
                r'(?:은|는|선정|실시|진행)*(?:내년|내달|내주|내일|다음(?:달|주|해))',
                clause[match.end():],
            ) for match in mentions):
                # Only an immediately following calendar qualifier modifies
                # this bid. A future action later in the sentence cannot
                # erase a completed IPO or another current milestone.
                states['asserted'].discard(fact)
                states['pending'].add(fact)
        for state in result:
            result[state].update(states[state].intersection(MNA_BID_STATUS_PATTERNS))
    return result


IPO_STATUS_PATTERNS = {
    "status:ipo-technical-evaluation-passed": r"기술성평가(?:를)?(?:승인|통과)",
    "status:ipo-applied": r"(?:상장)?(?:예비심사|예심)(?:신청|청구|접수)|상장신청서제출",
    "status:ipo-approved": r"(?:상장)?(?:예비심사|예심)(?:승인|통과)|상장승인",
    "status:ipo-registration-filed": r"증권신고서(?:를)?(?:제출|접수)(?!요구)",
    "status:ipo-listed": r"상장(?:완료|성공|첫날)|(?:거래|매매)개시|(?:코스닥|코스피|증시)입성",
}
POLICY_STATUS_PATTERNS = {
    "policy-status:passed": r"(?:국회|본회의|법안)통과",
    "policy-status:promulgated": r"공포",
    "policy-status:effective": r"시행(?!령|세칙|규칙)",
    "policy-status:confirmed": r"국무회의의결|정부안확정|시행령확정",
    "policy-status:proposal": r"발의",
}
LEGISLATIVE_STAGE_PATTERNS = {
    "policy-status:subcommittee-passed": r"(?:법안심사소위원회|법안소위|법안소위원회|소위원회|소위)(?:를|에서)?(?:심사|전체회의)?(?:통과|의결|가결)",
    "policy-status:committee-passed": r"(?:정무위원회|정무위|법제사법위원회|법사위|상임위원회|상임위)(?:를|에서)?(?:전체회의)?(?:통과|의결|가결)",
    "policy-status:passed": r"(?:국회본회의|본회의|국회)(?:를|에서)?(?:최종)?(?:통과|의결|가결)",
}
POLICY_PHASE_RANK = {
    "policy-status:reported": 0,
    "policy-status:proposal": 1,
    "policy-status:subcommittee-passed": 2,
    "policy-status:committee-passed": 3,
    "policy-status:passed": 4,
    "policy-status:promulgated": 5,
    "policy-status:effective-pending": 5,
    "policy-status:effective": 6,
}


def _status_fact_clauses(text: str) -> list[str]:
    """Keep temporal/negative evidence local, including Korean joined clauses."""

    clauses: list[str] = []
    for part in re.split(r"[.!。！,，;；:：\n…]+|(?<=[?？])", str(text or "")):
        compact = re.sub(r"[\s\"'“”‘’]+", "", html.unescape(part).lower())
        clauses.extend(
            re.split(
                r"(?<=했고)|(?<=됐고)|(?<=했으며)|(?<=됐으며)|"
                r"(?<=했지만)|(?<=됐지만)|(?<=되었으며)|(?<=되었지만)|"
                r"(?<=예정이며)|(?<=목표이며)|(?<=목표였지만)|(?<=예정이지만)",
                compact,
            )
        )
    return [clause for clause in clauses if clause]


def _milestone_states(text: str, patterns: dict[str, str]) -> dict[str, set[str]]:
    states: dict[str, set[str]] = {"asserted": set(), "pending": set(), "negated": set()}
    for clause in _status_fact_clauses(text):
        mentions = sorted(
            (match.start(), match.end(), fact)
            for fact, pattern in patterns.items()
            for match in re.finditer(pattern, clause)
        )
        for index, (start, end, fact) in enumerate(mentions):
            left = mentions[index - 1][1] if index else 0
            right = mentions[index + 1][0] if index + 1 < len(mentions) else len(clause)
            prefix = clause[max(left, start - 28) : start]
            suffix = clause[end : min(right, end + 40)]
            negated = re.search(
                r"^(?:[은는이가을를도]|조차)*(?:"
                r"아니|안(?:했|됐|된|하|되|돼)|못(?:했|한|하|받)|"
                r"(?:하지|되지|되지는|하지는|받지)(?:않|못)|"
                r"한바없|(?:한|된)것(?:은|이)아니|"
                r"(?:계획|예정)(?:이|은|는)?(?:없|아니)|"
                r"사실(?:이)?(?:아니|확인되지않)|사실무근|"
                r"불발|무산|철회|취소|실패|미정|불확실|유예|보류|연기|부인|"
                r"(?:했다는|됐다는)(?:보도|사실|주장)?(?:를|을)?부인)",
                suffix,
            ) or re.search(r"(?<!이)미$|아직안$", prefix)
            if negated:
                states["negated"].add(fact)
                continue
            pending = re.search(
                r"예정|계획|목표|추진|검토|논의|전망|예상|기대|가능성|유력|관측|준비|대기|"
                r"위해|위한|도전|정조준|"
                r"앞두|앞둔|^앞|^(?:을|를)?앞|^전(?:$|까지|에)|"
                r"d-\d+|(?:할|될)(?:듯|까|수|것)|(?:하|되)면|(?:한|된)다면|(?:할|될)경우|여부|[?？]",
                suffix,
            )
            completed = re.search(
                r"(?:했다|됐다|했으며|됐으며|했고|됐고|했지만|됐지만|"
                r"되었다|하였|마쳤|완료했|제출했|접수했|통과했)",
                suffix,
            )
            # A completed predicate ends this milestone's temporal scope;
            # a later plan must not erase an already achieved application.
            if completed and (not pending or completed.start() < pending.start()):
                states["asserted"].add(fact)
            elif pending or re.search(
                r"연내|월내|분기\s*내|내년|내달|내주|내일|향후|다음(?:달|주|해)|오는|d-\d+|"
                r"예정된|계획된|예상되는|기대되는|목표인|목표로한|목표로하는",
                prefix,
            ):
                states["pending"].add(fact)
            else:
                states["asserted"].add(fact)
    return states


def _capital_market_status_facts(text: str) -> set[str]:
    """Extract achieved IPO milestones, not goals, expectations or denials."""

    facts = _milestone_states(text, IPO_STATUS_PATTERNS)["asserted"]
    # An existing issuer's financing prospectus is not an IPO milestone.
    if re.search(r"유상증자|전환사채|신주인수권부사채|회사채", text) and not re.search(
        r"기업공개|\bipo\b|신규상장|상장예비심사|코스닥상장|코스피상장", text, re.IGNORECASE,
    ):
        facts.discard("status:ipo-registration-filed")
    return facts


def _capital_market_pending_status_facts(text: str) -> set[str]:
    return _milestone_states(text, IPO_STATUS_PATTERNS)["pending"]


def _entry_is_recent(entry: object, as_of: datetime) -> bool:
    if not isinstance(entry, dict):
        return False
    timestamp = entry.get("last_seen") or entry.get("last_sent")
    if not timestamp:
        return False
    seen_at = _parse_ledger_timestamp(timestamp)
    return _as_kst(as_of) - seen_at <= EVENT_REUSE_AFTER


def _parse_ledger_timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise EventLedgerError(f"Invalid event ledger timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise EventLedgerError(f"Event ledger timestamp must include a timezone: {value!r}")
    return parsed.astimezone(KST)


def _as_kst(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Event history timestamps must include a timezone.")
    return value.astimezone(KST)


def _has_material_addition(current: set[str], previous: set[str]) -> bool:
    return bool(_material_additions(current, previous))


def filing_headline_facts(item: NewsItem, title: str | None = None) -> set[str]:
    headline, fields = filing_summary(item)
    if not fields or (title is not None and title != headline and title != filing_display_text(item, headline)):
        return set()
    facts = set()
    for key, value in fields.items():
        if key == "completed_purchase":
            facts.update({"stage:confirmed", "status:completed", "filing:share-acquisition"})
        elif key == "deferred_from":
            facts.add("condition:acquisition-date-deferred:" + value)
        elif key == "exercised_call":
            facts.update({"condition:call-option-exercised", "filing:share-acquisition"})
        elif key in {"buyer", "target"}:
            facts.add("party:" + _normalize_material_text(value))
        else:
            label = key.replace("_", "-")
            facts.add(f"deal-field:{label}:" + _stable_material_value_digest(value, field_label=label))
    return facts


def _dart_structured_material_facts(classified: ClassifiedItem) -> set[str]:
    """Return stable facts from fields parsed from an official DART document."""

    metadata = classified.item.metadata
    facts = filing_headline_facts(classified.item)
    facts.update(fact for _label, fact in option_correction_terms(metadata))
    if correction := corrected_owner_date(metadata):
        facts.add(correction[1])
    transaction_value = metadata.get("transaction_value")
    if transaction_value not in (None, ""):
        facts.add(
            "deal-field:transaction-value:"
            + _stable_material_value_digest(
                transaction_value,
                field_label="transaction_value",
            )
        )

    parties: list[object] = []
    transaction_parties = metadata.get("transaction_parties")
    if isinstance(transaction_parties, list):
        parties.extend(transaction_parties)
    elif transaction_parties not in (None, ""):
        parties.append(transaction_parties)
    party_roles = metadata.get("transaction_party_roles")
    if isinstance(party_roles, dict):
        for role_values in party_roles.values():
            if isinstance(role_values, list):
                parties.extend(role_values)
            elif role_values not in (None, ""):
                parties.append(role_values)
    for party in parties:
        if is_dart_schema_label_value(party):
            continue
        normalized = _normalize_material_text(str(party))
        if normalized:
            facts.add(f"party:{normalized}")

    material_fields = metadata.get("transaction_material_fields")
    if not isinstance(material_fields, dict):
        return facts
    for raw_label, raw_value in material_fields.items():
        label = re.sub(r"[^a-z0-9가-힣]+", "-", str(raw_label).strip().lower()).strip("-")
        if (
            not label
            or (label == "closing-date" and is_misread_option_date(metadata, raw_value))
            or raw_value in (None, "", [], {})
            or any(
                term in label
                for term in (
                    "attachment",
                    "receipt",
                    "report-name",
                    "correction-kind",
                    "typo",
                    "첨부",
                    "접수",
                    "보고서명",
                    "오탈자",
                )
            )
        ):
            continue
        if label in {"parties", "transaction-parties"} and facts.intersection(
            {f"party:{_normalize_material_text(str(party))}" for party in parties}
        ):
            # Individual party facts are order-insensitive and already carry
            # the same information.  A second digest of the aggregate list
            # would turn a harmless list-order change into a fake update.
            continue
        digest = _stable_material_value_digest(raw_value, field_label=label)
        facts.add(f"deal-field:{label}:{digest}")
    return facts


def _has_current_control_condition_change(text: str) -> bool:
    for clause in re.split(r"(?<=[.!?])\s+|[。|]", text):
        for match in re.finditer(
            r"경영권\s*(?:인수|이전)(?:하는)?\s*(?:조건|방식|구조)(?:을|으로|이)?\s*"
            r"(?:(?:새로|새롭게)\s*)?(?:변경했|전환했|바꿨|확정했|확정됐)|"
            r"비경영권.{0,16}(?:경영권\s*(?:인수|이전)|경영권)(?:으로|\s*거래로|\s*인수로)?\s*"
            r"(?:변경했|전환했|바꿨|확정했|확정됐)", clause,
        ):
            if transaction_claim_context(clause, match.start(), match.end()) == "current":
                return True
    return False


def _explicit_control_condition_facts(
    control_effect: str,
    normalized_text: str,
) -> set[str]:
    """Promote explicit deal terms while ignoring a classifier label alone."""

    terms_by_effect = {
        "joint_control": ("공동지배", "공동경영권"),
        "control_transfer": (
            "경영권이전",
            "경영권인수",
            "최대주주변경",
        ),
        "non_control": (
            "경영권변동은없",
            "경영권변동이없",
            "경영권변경은없",
            "경영권변경이없",
        ),
    }
    if any(
        term in normalized_text
        for term in terms_by_effect.get(control_effect, ())
    ):
        return {f"condition:{control_effect.replace('_', '-')}"}
    return set()


def _paid_owner_issuance_facts(classified: ClassifiedItem) -> set[str]:
    """Keep distinct, evidenced payments without making the URL an event ID."""
    proof = paid_new_share_owner_evidence(classified.item.title, classified.item.raw_snippet)
    parts = proof.get("payment_date_parts") if proof else None
    if not isinstance(parts, dict) or not parts.get("day"):
        return set()
    published = classified.item.published_at
    if not published:
        return set()
    # A bare day is anchored to the nearest preceding date, including month
    # rollover. Reject impossible dates and old/forward payment references.
    candidates = []
    for offset in range(2):
        month = published.month - offset
        year = published.year
        if month < 1:
            month, year = 12, year - 1
        try:
            candidate = published.date().replace(
                year=int(parts.get("year", year)),
                month=int(parts.get("month", month)),
                day=int(parts["day"]),
            )
        except (TypeError, ValueError):
            continue
        if 0 <= (published.date() - candidate).days <= 31:
            candidates.append(candidate)
    if not candidates:
        return set()
    return {"deal-field:capital-payment-date:" + max(candidates).isoformat()}


def _confirmed_news_stake_ratio_facts(
    classified: ClassifiedItem,
) -> set[str]:
    """Return current stake ratios asserted as facts by a news headline.

    A change in a strategic holding is a material update even when the event
    remains an announced minority investment. Search snippets are deliberately
    excluded because they often recap an earlier holding, and tentative
    headlines must not turn a proposed percentage into an established fact.
    """

    if classified.deal_status not in {"announced", "signed", "completed"}:
        return set()

    title = html.unescape(classified.item.title).lower()
    title = VOTING_CAP_CHANGE.sub(" ", title)
    stake_terms = re.compile(r"(?:지분(?:율)?|보유\s*지분|주식|의결권)")
    conclusive_actions = re.compile(
        r"(?:취득|인수|매입|확보|보유|늘렸|늘려|확대|매각|처분|양도|"
        r"넘겼|매수|품었|결정|체결|완료)"
    )
    tentative_terms = re.compile(
        r"(?:인수설|매각설|취득설|투자설|검토|추진|가능성|전망|관측|"
        r"예정|계획|목표|논의|협의|협상|제안|유력|물망|저울질)"
    )

    facts: set[str] = set()
    for match in re.finditer(
        r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%(?!\s*[pP])",
        title,
    ):
        value = float(match.group(1))
        if value > 100:
            continue
        context = title[max(0, match.start() - 28) : match.end() + 28]
        if not stake_terms.search(context) or not conclusive_actions.search(context):
            continue
        if tentative_terms.search(context):
            continue
        canonical = _canonical_decimal_text(match.group(1))
        if canonical:
            facts.add(f"stake-ratio:{canonical}")
    return facts


def _stable_material_value_digest(
    value: object,
    *,
    field_label: str = "",
) -> str:
    value = _canonical_material_field_value(value, field_label=field_label)
    try:
        serialized = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        serialized = str(value)
    normalized = re.sub(r"\s+", "", serialized.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:20]


def _canonical_material_field_value(
    value: object,
    *,
    field_label: str,
) -> object:
    """Normalize harmless DART formatting differences before fact hashing."""

    if isinstance(value, dict):
        return {
            str(key): _canonical_material_field_value(
                nested,
                field_label=str(key),
            )
            for key, nested in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple, set)):
        normalized_values = [
            _canonical_material_field_value(
                nested,
                field_label=field_label,
            )
            for nested in value
        ]
        return sorted(
            normalized_values,
            key=lambda nested: json.dumps(
                nested,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    if not isinstance(value, str):
        return value

    text = html.unescape(value).strip()
    label = re.sub(r"[^a-z0-9가-힣]+", "-", field_label.lower()).strip("-")
    if any(
        term in label
        for term in (
            "date",
            "일자",
            "기일",
            "효력발생",
        )
    ):
        date_match = re.fullmatch(
            r"\s*(\d{4})\s*(?:년|[./-])\s*(\d{1,2})\s*(?:월|[./-])\s*"
            r"(\d{1,2})\s*(?:일)?\s*",
            text,
        )
        if date_match:
            year, month, day = (int(part) for part in date_match.groups())
            return f"{year:04d}-{month:02d}-{day:02d}"

    if any(
        term in label
        for term in (
            "amount",
            "value",
            "share-count",
            "transaction-value",
            "금액",
            "가액",
            "대금",
            "주식수",
        )
    ):
        numeric = re.fullmatch(
            r"\s*[-+]?[\d,]+(?:\.\d+)?\s*(?:원|주)?\s*",
            text,
        )
        if numeric:
            return _canonical_decimal_text(text)

    if any(
        term in label
        for term in (
            "ratio",
            "비율",
            "지분율",
        )
    ):
        ratio_parts = re.split(r"\s*[:：]\s*", text.rstrip("%％ "))
        if ratio_parts and all(
            re.fullmatch(r"[-+]?[\d,]+(?:\.\d+)?", part)
            for part in ratio_parts
        ):
            return ":".join(_canonical_decimal_text(part) for part in ratio_parts)

    return re.sub(r"\s+", " ", text)


def _canonical_decimal_text(value: str) -> str:
    numeric = re.sub(r"[^0-9.+-]", "", value.replace(",", ""))
    if not numeric:
        return ""
    if "." in numeric:
        numeric = numeric.rstrip("0").rstrip(".")
    if numeric in {"-0", "+0", ""}:
        return "0"
    return numeric.lstrip("+")


def _signed_foreign_contract_recap(
    current: set[str], prior: dict, items: list[ClassifiedItem],
) -> set[str]:
    """Compare rounded translations of a previously reported full acquisition.

    Require the same event, named buyer, delivered won figure, observed full
    stake and an explicit currency pair. Do not equate similarly priced bids
    or let abbreviations from one deal become global company aliases.
    """
    excluded = set(prior.get("reviewed_comparison_excluded_facts", ()))
    sent = set(prior.get("facts", ())) - excluded
    observed = set(prior.get("observed_facts", ())) - excluded
    if (not prior.get("last_sent") or "status:contract" not in sent
            or "stake-ratio:100" not in current.intersection(observed)):
        return set()
    common = current.intersection(sent)
    buyers = {fact[6:] for fact in common if fact.startswith("party:")}
    won = {fact for fact in common if fact.startswith("price:") and fact.endswith("원")}
    if len(buyers) != 1 or not won:
        return set()
    buyer = next(iter(buyers))
    # Only a currency pair expressly quoted with the buyer in the current
    # report can corroborate an FX translation. No exchange rate is assumed.
    amounts = []
    for row in items:
        if _has_explicit_transaction_price_revision(row.item.raw_snippet):
            return set()
        if buyer not in _normalize_material_text(row.item.title):
            continue
        text = row.item.raw_snippet
        for m in re.finditer(r"지분\s*(?:100\s*%|전량)(?:을|를)?\s*(?:약\s*)?"
                             r"[\d.,천만억 ]+(?:달러|유로|엔|파운드|위안)\s*[(（]\s*(?:한화|원화)?\s*(?:약\s*)?", text):
            # Merged excerpts often compare another 100% purchase made
            # years earlier by the same buyer, in a different currency.
            if transaction_claim_context(text, m.start(), m.end()) != "current":
                continue
            pair = next(iter_korean_won_amounts(text[m.end():]), None)
            if pair and pair.start == 0:
                amounts.append(pair.eok)
    if not amounts or not korean_won_amounts_compatible(amounts):
        return set()
    prices = {fact for fact in current if fact.startswith("price:") and fact.endswith("원")}
    # Prefer the most precise quoted conversion over a rounded headline.
    converted = min(amounts, key=lambda value: value.normalize().as_tuple().exponent)
    for fact in prices:
        value = parse_korean_won_amount(fact[6:])
        if value is None:
            return set()
        if korean_won_amounts_compatible([value, converted]):
            continue
        # A coarse trillion-won headline can use a different FX date. An
        # independently quoted exact price still requires review.
        if not re.fullmatch(r"price:\d+(?:\.\d)?조원", fact) or abs(value - converted) > converted * Decimal("0.01"):
            return set()
    repeated = prices | {"stake-ratio:100"}
    for fact in current - sent:
        if not fact.startswith("party:"):
            continue
        short = fact[6:]
        if len(short) != 2 or not (fact in observed or buyer.startswith(short)):
            continue
        if not any(short in current_consortium_participants(row.item.title) for row in items):
            repeated.add(fact)
    return repeated


def _material_additions(
    current: set[str], previous: set[str], *, explicit_price_change: bool = False,
) -> set[str]:
    additions = current - previous
    if previous.intersection({"status:contract", "status:completed", "status:binding-bid", "status:preferred-bidder"}):
        additions.discard("status:acquisition-inquiry")
    if not additions:
        return set()

    # Party facts in older ledgers can predate entity normalization. Reusing
    # the established alias registry avoids treating "맥쿼리PE" after
    # "맥쿼리" as a changed counterparty while keeping distinct legal names.
    previous_parties = {
        canonical_company_name(fact.removeprefix("party:"))
        for fact in previous
        if fact.startswith("party:")
    }
    additions = {
        fact
        for fact in additions
        if not (
            fact.startswith("party:")
            and canonical_company_name(fact.removeprefix("party:")) in previous_parties
        )
    }

    if not explicit_price_change:
        prior_funding = [value for fact in previous
                         if (value := parse_funding_amount_fact(fact)) is not None]
        additions = {
            fact for fact in additions
            if not (
                (value := parse_funding_amount_fact(fact)) is not None
                and any(korean_won_amounts_compatible([value, prior]) for prior in prior_funding)
            )
        }

    previous_prices = {
        fact for fact in previous if fact.startswith("price:")
    }
    if previous_prices and not explicit_price_change:
        additions = {
            fact
            for fact in additions
            if not (
                fact.startswith("price:")
                and any(
                    price_facts_are_currency_equivalent(fact, prior)
                    or _same_rounded_trillion_won_price(fact, prior)
                    for prior in previous_prices
                )
            )
        }
        if not additions:
            return set()

    phase_rank = {"stage:ongoing": 1, "stage:confirmed": 2}
    previous_phase = max((phase_rank.get(value, 0) for value in previous), default=0)
    if any(fact.startswith("status:merger-approval:") for fact in current & previous):
        # "합병 추진 승인" and "합병 승인" can receive different generic
        # stages. Suppress only that label when the exact vote repeats.
        previous_phase = phase_rank["stage:confirmed"]
    if previous.intersection({"status:contract", "status:completed"}):
        # Signing/closing already establishes the coarser confirmed phase.
        # A parser later learning that phase label is not another milestone,
        # including when the signing exists only in a reviewed comparison
        # baseline. Keep the original delivered facts unchanged.
        previous_phase = max(previous_phase, phase_rank["stage:confirmed"])
    ipo_phase_rank = {
        "status:ipo-technical-evaluation-passed": 1,
        "status:ipo-applied": 2,
        "status:ipo-approved": 3,
        "status:ipo-registration-filed": 4,
        "status:ipo-listed": 5,
    }
    previous_ipo_phase = max(
        (ipo_phase_rank.get(value, 0) for value in previous),
        default=0,
    )
    previous_policy_phase = max((POLICY_PHASE_RANK.get(value, -1) for value in previous), default=-1)
    previous_mna_phase = max(
        (MNA_PROCESS_PHASE_RANK.get(value, 0) for value in previous),
        default=0,
    )
    if previous.intersection({"filing:share-acquisition", "filing:share-disposal", "filing:share-transfer-contract"}):
        # 11/24 delivered "인스피언 - 타법인주식및출자증권취득결정"; 12/01
        # "인스피언, 라온시큐리티 인수 계약 체결" reports the same signed
        # purchase. A delivered decision filing already carries the contract.
        previous_mna_phase = max(previous_mna_phase, MNA_PROCESS_PHASE_RANK["status:contract"])
        previous_phase = max(previous_phase, phase_rank["stage:confirmed"])
    process_restarted = "status:process-restart" in current
    legacy_denial_correction = bool(
        current.intersection({"status:unconfirmed", "status:denied"})
        and "status:failed" in previous
    )
    material: set[str] = set()
    for fact in additions:
        if fact == "status:observed":
            continue
        if not _is_material_update_fact(fact):
            continue
        if fact == "stage:ongoing" and previous and not process_restarted:
            # A generic progress label is parser enrichment, not a milestone.
            # Bids, signing and explicit restarts have their own status facts.
            continue
        if fact.startswith("price:") and previous_prices and not explicit_price_change:
            currency = _foreign_price_currency(fact)
            prior_currencies = {_foreign_price_currency(value) for value in previous_prices}
            if currency and all(prior_currencies) and currency not in prior_currencies:
                # Different foreign currencies alone cannot prove a price
                # change. Do not invent an exchange rate or assert equality;
                # retain the observations and await like-currency terms or
                # an explicit price-revision assertion.
                continue
        if fact.startswith("stage:") and phase_rank.get(fact, 0) <= previous_phase:
            continue
        if (
            fact == "status:regulatory-subcommittee-passed"
            and previous.intersection({"status:regulatory-approved", "status:completed"})
            and not process_restarted
        ):
            # Learning an earlier committee step after a delivered final
            # approval/closing is not another advancement of the same deal.
            continue
        if fact in ipo_phase_rank and ipo_phase_rank[fact] <= previous_ipo_phase:
            continue
        if (
            fact == "status:due-diligence-completed"
            and previous.intersection({"status:contract", "status:completed"})
            and not process_restarted
        ):
            # Diligence can finish after preferred-bidder selection, so it is
            # not a lower-ranked bidding phase. A later recap after signing or
            # closing, however, is not a new milestone without an explicit restart.
            continue
        if fact in POLICY_PHASE_RANK and POLICY_PHASE_RANK[fact] <= previous_policy_phase:
            continue
        if (
            fact in MNA_PROCESS_PHASE_RANK
            and MNA_PROCESS_PHASE_RANK[fact] <= previous_mna_phase
            and not process_restarted
        ):
            continue
        if (
            fact in {"status:unconfirmed", "status:denied"}
            and legacy_denial_correction
        ):
            # Before these states existed, denials were persisted as failed.
            # Correcting that taxonomy must not resend the identical response.
            continue
        if fact == "stage:ongoing" and legacy_denial_correction:
            continue
        if fact == "stage:ongoing" and not process_restarted and previous and all(
            value.startswith("control:") or value == "status:observed" for value in previous
        ):
            # Early ledgers sometimes recorded only the ownership effect.
            # Re-extracting a generic ongoing label proves no new milestone.
            continue
        material.add(fact)
    return material


def _same_rounded_trillion_won_price(left: str, right: str) -> bool:
    """Compare headline precision for a known deal, outside price revisions."""
    for coarse, fine in ((left, right), (right, left)):
        rounded = re.fullmatch(r"price:(\d+\.\d)조원", coarse)
        exact = re.fullmatch(r"price:(\d+\.\d{3,})조원", fine)
        if rounded and exact:
            return Decimal(exact[1]).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) == Decimal(rounded[1])
    return False


def _foreign_price_currency(fact: str) -> str:
    match = re.fullmatch(r"price:[\d,.]+(?:조|억|만)?(달러|유로|엔|위안|파운드)", fact)
    return match.group(1) if match else ""


def _has_explicit_transaction_price_revision(title: str) -> bool:
    dense = _normalize_material_text(title)
    amount = r"(?:인수가|매각가|거래가|거래대금|거래금액|인수대금|매각대금|투자유치액|투자금액|조달액)"
    change = r"(?:변경|인상|인하|상향|하향|증액|감액|조정|정정|올렸|낮췄)"
    match = re.search(rf"{amount}.{{0,28}}{change}|{change}(?:된|한)?{amount}", dense)
    return bool(match and transaction_claim_context(dense, match.start(), match.end()) == "current")


def price_facts_are_currency_equivalent(left: str, right: str) -> bool:
    """Return whether two price facts are plausible FX representations.

    Korean coverage commonly republishes a USD deal value as a won conversion
    on the same day.  The conversion is not a new commercial term.  Broad,
    currency-specific sanity bands avoid depending on a live FX service while
    still rejecting unrelated amounts whose implied exchange rate is absurd.
    """

    if left == right or not (
        left.startswith("price:") and right.startswith("price:")
    ):
        return left == right

    left_value = left.removeprefix("price:").replace(",", "")
    right_value = right.removeprefix("price:").replace(",", "")
    left_won = parse_korean_won_amount(left_value)
    right_won = parse_korean_won_amount(right_value)
    if left_won is not None and right_won is not None:
        return korean_won_amounts_compatible([left_won, right_won])
    if (left_won is None) == (right_won is None):
        return False

    won_eok = left_won if left_won is not None else right_won
    foreign_text = right_value if left_won is not None else left_value
    match = re.fullmatch(
        r"(?P<number>\d+(?:\.\d+)?)"
        r"(?P<unit>조|억|만)?"
        r"(?P<currency>달러|유로|엔|위안|파운드)",
        foreign_text,
        flags=re.IGNORECASE,
    )
    if not match or won_eok is None:
        return False
    unit_multiplier = {
        "": 1.0,
        "만": 10_000.0,
        "억": 100_000_000.0,
        "조": 1_000_000_000_000.0,
    }
    foreign_value = float(match.group("number")) * unit_multiplier[
        match.group("unit") or ""
    ]
    if foreign_value <= 0:
        return False
    implied_rate = float(won_eok) * 100_000_000.0 / foreign_value
    rate_bands = {
        "달러": (900.0, 2_000.0),
        "유로": (1_000.0, 2_500.0),
        "엔": (5.0, 20.0),
        "위안": (100.0, 350.0),
        "파운드": (1_200.0, 3_000.0),
    }
    lower, upper = rate_bands[match.group("currency").lower()]
    return lower <= implied_rate <= upper


def _legacy_event_mapping_is_compatible(
    current_id: str,
    legacy_id: str,
    entry: dict[str, Any],
) -> bool:
    """Gate malformed historical IDs that must not become broad aliases."""

    facts = {
        str(value)
        for key in ("facts", "observed_facts")
        for value in (entry.get(key) or [])
    }
    observed_facts = {
        str(value) for value in (entry.get("observed_facts") or [])
    }
    family_keys = {
        str(value)
        for key in ("family_keys", "observed_family_keys")
        for value in (entry.get(key) or [])
    }
    url_hashes = _entry_url_hashes(entry)

    if current_id == "event:enforcement:ssc:2026-09-16:insider-information:meeting-16:cases-4":
        # A generic agency ID is compatible only with the particular report
        # actually delivered for this dated meeting and four-case batch.
        return bool(
            legacy_id == "event:ownership-transfer:증선위"
            and entry.get("last_sent")
            and event_url_hash("https://www.yna.co.kr/view/AKR20260916177700002?input=1195m") in url_hashes
        )

    if current_id == "event:alias:네이버진도그린태양광|strategic-stake":
        # Sept. 17 actually delivered both 216 MW Jindo/Gurin source titles.
        # The old generic Naver/solar key must not become an alias for every
        # solar investment; require its exact archived article provenance.
        source_by_legacy = {
            "event:article:d3bc6f489aadb90e4f68e0ad": "http://www.wowtv.co.kr/NewsCenter/News/Read?articleId=A202609160274&t=NN",
            "event:deal:네이버|태양광|strategic-stake": "https://www.dailian.co.kr/news/view/1691058/?sc=Naver",
        }
        source = source_by_legacy.get(legacy_id)
        return bool(entry.get("last_sent") and source and event_url_hash(source) in url_hashes)

    sgc_current = "event:deal:sgc그린파워|노앤파트너스|strategic-stake"
    polluted_kai = "event:alias:kai인수전|acquisition"
    if (current_id, legacy_id) == (sgc_current, polluted_kai):
        return bool(
            str(entry.get("last_sent") or "").startswith("2026-08-20T")
            and "control:non_control" in observed_facts
            and "status:contract" in observed_facts
        )

    sjg_current = "event:deal:sjg세종|에스제이지중앙연구소|merger"
    sjg_placeholder = "event:deal:sjg세종|거래대상회사|merger"
    if (current_id, legacy_id) == (sjg_current, sjg_placeholder):
        return bool(
            "dart:receipt:00134510:20260819000385" in family_keys
            and {"party:sjg세종", "party:에스제이지중앙연구소"}.issubset(
                facts
            )
        )

    aurora_current = "event:ownership-transfer:오로라"
    aurora_article = "event:article:8c858affcf3244083ea1f926"
    if (current_id, legacy_id) == (aurora_current, aurora_article):
        return bool(
            "4598d98044a2ef8fc27a9d843a3644bacb35c401554ca844d6ed59c85e6280bd"
            in url_hashes
            and str(entry.get("last_sent") or "").startswith("2026-08-20T")
        )

    hanatour_current = "event:ownership-transfer:하나투어"
    hanatour_predicate = "event:ownership-transfer:돌리"
    if (current_id, legacy_id) == (hanatour_current, hanatour_predicate):
        return bool(
            "03ec3755f83aabecbc25ee1081ad1478bb2c4ecfbbc81fecf953d45bf8173524"
            in url_hashes
            and "party:하나투어" in facts
            and str(entry.get("last_sent") or "").startswith("2026-08-20T")
        )

    kat_current = "event:deal:kat|한국카본|merger"
    collapsed_legacy = "event:deal:립스|한국카본|merger"
    if (current_id, legacy_id) != (kat_current, collapsed_legacy):
        return True
    return (
        {"party:한국카본", "party:한국항공기술케이에이티"}.issubset(facts)
        and "dart:receipt:00159795:20260814002642" in family_keys
    )


def _legacy_split_baseline_facts(
    previous_entries: list[dict[str, Any]],
) -> set[str]:
    """Return only facts attributable to the latest side of a split event."""

    observed = {
        str(value)
        for entry in previous_entries
        for value in (entry.get("observed_facts") or [])
        if str(value).strip()
    }
    stages = {
        str(value)
        for entry in previous_entries
        for value in (entry.get("facts") or [])
        if str(value).startswith("stage:")
    }
    return observed.union(stages)


def _invalidated_sent_facts_for_entry(
    event_id: str,
    entry: dict[str, Any],
) -> set[str]:
    """Invalidate only individually verified polluted delivery baselines.

    A later genuine disclosure can reuse the same fact. Once that
    fact is delivered again, ``last_sent`` advances and it remains a
    normal baseline instead of being removed on every subsequent run.
    """

    last_sent = str(entry.get("last_sent") or "")
    if last_sent.startswith("2026-08-20T"):
        return set(INVALIDATED_SENT_FACTS_BY_CURRENT_ID.get(event_id, ()))
    correction = VERIFIED_STATUS_BASELINE_CORRECTIONS.get(event_id)
    if correction is not None:
        sent_at, url_hash, fact = correction
        observed_hashes = entry.get("observed_url_hashes")
        if (
            last_sent == sent_at
            and isinstance(observed_hashes, list)
            and url_hash in observed_hashes
        ):
            return {fact}
    return set()


def _is_material_update_fact(fact: str) -> bool:
    """Keep parser taxonomy changes out of cross-day update decisions."""

    if fact == "policy-status:effective-pending":
        return False
    if fact == "control:non_control":
        # Backward-compatible condition evidence: an explicit no-control
        # statement can materially distinguish a minority investment.
        return True
    if fact.startswith(("control:", "filing:")):
        return False
    return fact.startswith(
        (
            "stage:",
            "status:",
            "price:",
            "party:",
            "condition:",
            "round:",
            "round-tranche:",
            "amount:",
            "funding-amount:",
            "funding-target:",
            "fund-size:",
            "policy-status:",
            "stake-ratio:",
            "deal-field:",
        )
    )


def _facts_added_by_schema_migrations(facts: set[str]) -> set[str]:
    """Facts introduced or broadened with taxonomy/history schema migrations."""

    return {
        fact
        for fact in facts
        if fact.startswith(
            (
                "control:",
                "condition:",
                "deal-field:",
                "party:",
                "stake-ratio:",
                "fund-size:",
                "policy-status:",
            )
        )
        or fact == "status:contract"
    }


def _identity_implied_sent_facts(
    event_id: str,
    previous_entries: list[dict[str, Any]],
) -> set[str]:
    """Recover facts necessarily visible in the earlier delivery."""

    if event_id == "event:policy:supervision:" + BEAR_HUG_TOPIC and any(
        entry.get("last_sent") for entry in previous_entries
    ):
        return {"policy-status:reported"}
    if not event_id.startswith("event:funding:"):
        return set()
    discriminator = event_id.removeprefix("event:funding:").partition(":")[2]
    if not discriminator.startswith(("round:", "amount:")):
        return set()
    return {
        discriminator
        for previous in previous_entries
        if previous.get("last_sent")
        and discriminator
        in {
            str(value)
            for value in previous.get("observed_facts", [])
            if str(value).strip()
        }
    }


def _is_new_generation(current: set[str], previous: set[str]) -> bool:
    terminal = {"status:failed", "status:completed"}
    if current.intersection({"status:unconfirmed", "status:denied"}):
        # A disclaimer can be the corrected interpretation of an old parser's
        # ``failed`` label. It does not prove that a terminated deal restarted,
        # even though the public section remains the active-rumor stream.
        return False
    active = {
        # A generic ongoing label can be a syndicated recap after closing.
        # Require an actual process assertion to create a new generation.
        "status:process-restart",
        "status:tender-offer",
        "status:preliminary-bid",
        "status:binding-bid",
        "status:due-diligence",
    }
    return bool(
        previous.intersection(terminal)
        and current.intersection(active)
        and not current.intersection(terminal)
    )


def _round_facts(text: str) -> set[str]:
    return {"round:" + label for label in funding_rounds_in_text(text or "")}


def _fund_size_facts(text: str) -> set[str]:
    if not is_fund_closing_context(text):
        return set()
    return {
        f"fund-size:{canonical_korean_won_amount(amount.eok)}"
        for amount in iter_korean_won_amounts(text)
    }


def bear_hug_stage(item: NewsItem) -> str:
    # A policy mention may sit beside the passage of an unrelated act.
    # Require the bill to be named again before using an article lead.
    topic, clauses = bear_hug_evidence(item.title, item.raw_snippet)
    if not topic or item.origin == "dart":
        return ""
    facts = {"policy-status:reported"}
    for clause in clauses:
        facts.update(_policy_status_facts(clause).intersection(POLICY_PHASE_RANK))
    return max(facts, key=lambda fact: (POLICY_PHASE_RANK[fact], fact))


def _policy_status_facts(text: str) -> set[str]:
    states = _milestone_states(text, POLICY_STATUS_PATTERNS)
    legislative = _milestone_states(text, LEGISLATIVE_STAGE_PATTERNS)["asserted"]
    # Headlines often put the committee actor before a comma and the bill
    # before its verb. Join that one actor-led headline while preserving the
    # action's own future/negative modifiers.
    actor_led = re.match(r"^\s*(?:\[[^\]]+\]\s*)?(정무위(?:원회)?|법사위|상임위|법안소위|국회\s*본회의)\s*[,，]\s*(.+)$", text)
    if actor_led:
        actor, rest = actor_led.groups()
        passed = re.search(r"통과|의결|가결", rest)
        if passed:
            localized = actor + passed.group() + rest[passed.end():]
            legislative.update(_milestone_states(localized, LEGISLATIVE_STAGE_PATTERNS)["asserted"])
    if legislative:
        states["asserted"].discard("policy-status:passed")
        states["asserted"].update(legislative)
    compact = re.sub(r"\s+", "", str(text or "").lower())
    for clause in _status_fact_clauses(text):
        if (
            any(term in compact for term in ("상법", "자본시장법"))
            and any(term in clause for term in ("시행후", "시행첫해"))
            and any(term in compact for term in ("증가", "감소", "늘었", "줄었", "%"))
            and "policy-status:effective" in _milestone_states(
                clause, POLICY_STATUS_PATTERNS
            )["asserted"]
        ):
            return {"policy-status:impact"}
    if states["asserted"]:
        return {max(states["asserted"], key=lambda value: POLICY_PHASE_RANK.get(value, 1))}
    if "policy-status:effective" in states["pending"]:
        return {"policy-status:effective-pending"}
    if any(term in compact for term in ("세제개편", "세법개정안", "세제개편안")):
        return {"policy-status:proposal"}
    return {"policy-status:reported"}


def _linked_aggregate_acquisition_price_facts(item: NewsItem, scoped: str) -> set[str]:
    """Retain an adjacent explicit total after its scoped share-purchase clause.

    Company-free totals are normally excluded from snippet evidence. A literal
    old/new share total can refer back to the immediately preceding accepted
    new-share purchase, but cannot cross search observations or unrelated prose.
    """
    facts: set[str] = set()
    for observation in str(item.raw_snippet or "").split("|"):
        clauses = [part.strip() for part in re.split(r"(?<=[.!?])\s+|。", observation) if part.strip()]
        for previous, current in zip(clauses, clauses[1:]):
            if previous not in scoped or not re.search(r"신주.{0,100}인수", previous):
                continue
            if re.fullmatch(
                r"구주와\s*신주를\s*(?:합친|합산한)\s*(?:총\s*)?인수\s*대금은?\s*"
                r"(?:약\s*)?\d[\d,.]*\s*(?:조|억|만)\s*원(?:이다|입니다)[.!]?",
                current,
            ):
                facts.update(_price_facts(current, explicit_only=True))
    return facts


_MAN_PER_UNIT = {"조": 100_000_000, "억": 10_000, "천만": 1_000, "만": 1}


def _amount_is_recurring_return(source: str, start: int, end: int) -> bool:
    """An annual return or saving ("연 1000억원 수익원") is not a deal price."""
    before = source[max(0, start - 12):start]
    after = source[end:end + 8]
    return bool(re.search(r"(?:^|[^가-힣])연(?:간|평균)?\s*(?:약\s*)?$", before)
                or re.search(r"(?:영업\s*익|영업\s*이익|순\s*익|순이익|매출(?:액)?|이익|수익|배당)\s*(?:은|는|이|가|약|도)?\s*$", before)
                or re.match(r"\s*(?:의\s*)?(?:규모의\s*)?(?:수익|매출|이익|영업\s*익|영업이익|순\s*익|순이익|비용|절감|시너지|배당|이자)", after))


def _price_facts(
    text: str,
    *,
    explicit_only: bool = False,
    role_evidence: str = "",
) -> set[str]:
    facts: set[str] = set()
    source = str(text or "")
    for match in re.finditer(
        r"(?:공개매수가|매수가|주당)\s*(\d[\d,]*(?:\.\d+)?\s*원)",
        source,
    ):
        # Subscription prices belong to newly issued shares, not to the total
        # consideration. Keep tender offer unit prices as material terms.
        before = source[max(0, match.start() - 55):match.start()]
        if match.group().startswith("주당") and re.search(
            # 11/24 "정우신약이 새로 발행하는 주식 2000만2000주를 주당 500원에"
            r"신주|증자|발행\s*가|발행\s*가격|새로\s*발행|발행하는\s*(?:주식|보통주)", before,
        ) and not re.search(r"공개매수|매수가", before):
            continue
        normalized_price = re.sub(r"\s+", "", match.group(1)).replace(",", "")
        facts.add(f"price:{normalized_price}")

    currency_labels = {
        "달러": "달러",
        "미달러": "달러",
        "usd": "달러",
        "유로": "유로",
        "eur": "유로",
        "엔": "엔",
        "엔화": "엔",
        "jpy": "엔",
        "위안": "위안",
        "cny": "위안",
        "파운드": "파운드",
        "gbp": "파운드",
    }
    for match in re.finditer(
        r"(?<![\d.])(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
        r"(?P<unit>조|억|만)?\s*"
        r"(?:(?P<sub>\d[\d,]*)\s*(?P<subunit>억|천만|만)\s*)?"
        r"(?P<currency>미달러|달러|usd|유로|eur|엔화|엔|jpy|위안|cny|파운드|gbp)"
        r"(?![a-z])",
        source,
        flags=re.IGNORECASE,
    ):
        if amount_is_share_cancellation(source, match.start(), match.end()):
            continue
        if _amount_is_recurring_return(source, match.start(), match.end()):
            continue
        # A past acquisition sets the record being compared with. Its price
        # is not the consideration of the acquisition now under negotiation.
        if (re.search(r"(?:인수(?:액|금액)?|성사되면|성사시|종전|(?:19|20)\d{2}년)[^.!?…⋯]{0,26}$", source[max(0, match.start() - 32):match.start()])
                and re.match(r"\s*[)）]?\s*(?:를|을)?\s*(?:넘|웃돌|넘어설|상회)", source[match.end():])):
            continue
        if _amount_is_bound_capital_spending(source, match.start(), match.end(), role_evidence):
            continue
        prefix = source[max(0, match.start() - 32) : match.start()]
        context = source[
            max(0, match.start() - 48) : min(len(source), match.end() + 48)
        ]
        if re.search(
            r"(?:매출(?:액)?|영업\s*이익|순이익|시가\s*총액|기업\s*가치|"
            r"총자산|자산\s*가치|부채\s*총액)"
            r"\s*(?:은|는|이|가|약)?\s*$",
            prefix,
        ):
            continue
        if _amount_is_historical_purchase_cost_before_current_sale(
            source,
            match.start(),
            match.end(),
        ):
            continue
        if _amount_has_closer_background_financial_context(
            source,
            match.start(),
            match.end(),
        ):
            continue
        if has_non_transaction_amount_context(context):
            continue
        if explicit_only and not _amount_has_explicit_deal_price_context(
            source,
            match.start(),
            match.end(),
        ):
            continue
        if not re.search(
            r"인수|매각|합병|거래|양수|양도|경영권|지분|공개매수|"
            r"주식양수도|투자\s*유치|투자금|투자액",
            context,
            flags=re.IGNORECASE,
        ):
            continue
        number = match.group("number").replace(",", "")
        unit = match.group("unit") or ""
        if financing_or_valuation_role(source, match.start(), match.end()):
            continue
        if match.group("sub") and unit in _MAN_PER_UNIT and _MAN_PER_UNIT[unit] > _MAN_PER_UNIT[match.group("subunit")]:
            # "5억5000만달러" is 5.5억 달러, not 5000만 달러.
            total = (float(number) * _MAN_PER_UNIT[unit]
                     + float(match.group("sub").replace(",", "")) * _MAN_PER_UNIT[match.group("subunit")])
            number = f"{total / _MAN_PER_UNIT[unit]:g}"
        currency = currency_labels[match.group("currency").lower()]
        facts.add(f"price:{number}{unit}{currency}")

    for amount in iter_korean_won_amounts(source):
        if _amount_is_recurring_return(source, amount.start, amount.end):
            continue
        if financing_or_valuation_role(source, amount.start, amount.end):
            continue
        after = source[amount.end:amount.end + 36]
        if re.match(r"[’'”\s]*(?:의\s*)?(?:증자|자본\s*확(?:충|…|\.{2})|쏟아?붓|쏟고|넣어|초과\s*시\s*무산)", after):
            continue
        before = source[max(0, amount.start - 25):amount.start]
        if re.search(r"(?:계약서비스마진(?:\s*\(CSM\))?|\bCSM)\s*(?:은|이|도)?\s*$", before, re.I):
            continue
        if (not _amount_has_explicit_deal_price_context(source, amount.start, amount.end)
            and (re.search(r"발목\s*잡은\s*['‘“\"]?\s*$", before)
                 or re.match(r"[’'”\s]*(?:에\s*갈린|더\s*달라)", after))):
            continue
        if amount_is_share_cancellation(source, amount.start, amount.end):
            continue
        if _amount_is_bound_capital_spending(source, amount.start, amount.end, role_evidence):
            continue
        prefix = source[max(0, amount.start - 32) : amount.start]
        context = source[
            max(0, amount.start - 48) : min(len(source), amount.end + 48)
        ]
        if re.search(
            r"(?:매출(?:액)?|영업\s*이익|순이익|시가\s*총액|"
            r"총자산|자산\s*가치|부채\s*총액)"
            r"\s*(?:은|는|이|가|약)?\s*$",
            prefix,
        ):
            continue
        if _amount_is_historical_purchase_cost_before_current_sale(
            source,
            amount.start,
            amount.end,
        ):
            continue
        if _amount_has_closer_background_financial_context(
            source,
            amount.start,
            amount.end,
        ):
            continue
        if has_non_transaction_amount_context(context):
            continue
        if explicit_only and not _amount_has_explicit_deal_price_context(
            source,
            amount.start,
            amount.end,
        ):
            continue
        if not re.search(
            r"인수|매각|합병|거래|양수|양도|경영권|지분|공개매수|"
            r"주식양수도|투자\s*유치|투자금|투자액",
            context,
            flags=re.IGNORECASE,
        ) and not is_bid_offer_amount(source, amount.start, amount.end):
            continue
        facts.add(f"price:{canonical_korean_won_amount(amount.eok)}")

    # Preserve sub-억원 transaction prices handled by the legacy parser.
    for match in re.finditer(
        r"(?:거래\s*대금|인수\s*가|매각\s*가)\s*"
        r"(\d[\d,]*(?:\.\d+)?\s*(?:만원|원))",
        source,
    ):
        normalized_price = re.sub(r"\s+", "", match.group(1)).replace(",", "")
        facts.add(f"price:{normalized_price}")
    facts.difference_update(_trailing_truncated_orphan_price_facts(source))
    return facts


def _amount_is_bound_capital_spending(source: str, start: int, end: int, role_evidence: str = "") -> bool:
    """Bind a construction/capacity budget to its amount, not to every deal.

    A portal lead can begin with ``이는 ... 건설을 위한 투자 계획`` referring
    to the headline's last investment amount. It corrects that weak investment
    label only; a separately labelled acquisition price is never erased merely
    because the same article also discusses capex or undisclosed consideration.
    """
    before, after = source[max(0, start - 65):start], source[end:end + 100]
    facility = r"(?:데이터\s*센터|공장|설비|시설|생산\s*능력|생산\s*거점)"
    work = r"(?:건설|신설|증설|확충|구축)"
    capex = rf"(?:{facility}\s*(?:{work})?(?:을|를)?\s*(?:위한\s*)?투자|{work}\s*(?:비용|비|투자)|capex)"
    if re.search(rf"{capex}(?:\s*(?:계획|예산|금액|규모|액|금))?(?:은|는|이|가)?\s*(?:총\s*)?(?:약\s*)?$", before, flags=re.IGNORECASE):
        return True
    if re.match(rf"\s*(?:을|를|의)?\s*{capex}", after, flags=re.IGNORECASE):
        return True
    # Generic investment labels also occur in explicit capex phrases above.
    # Protect a separate deal-price assertion only after resolving those roles.
    if _amount_has_explicit_deal_price_context(source, start, end):
        return False
    # The anaphor must immediately follow this investment assertion, and must
    # not cross a new amount or an unrelated actor/sentence.
    local_tail = re.split(r"(?<=[.!?])\s+|[|]", after, maxsplit=1)[0]
    if not re.match(r"\s*(?:을|를)?\s*투자(?:\s|[.!?…]|$|할|하|했|한다)", local_tail):
        return False
    if re.search(r"\d[\d,.]*\s*(?:억|조|만|원|달러)", local_tail):
        return False
    following = source[end + len(local_tail):].lstrip(" .!?…")
    if not following:
        following = str(role_evidence or "").strip()
    explanatory = re.match(r"^(?:이는|이\s*(?:금액|투자금|투자액|자금)(?:은|는))\s*([^.!?|]{1,180})", following)
    return bool(explanatory and re.search(capex, explanatory.group(1), flags=re.IGNORECASE))


def _trailing_truncated_orphan_price_facts(source: str) -> set[str]:
    """Return an unlabeled trailing amount cut off by a portal headline.

    Search portals can truncate a headline immediately after a financing or
    balance-sheet amount.  When an earlier amount is already followed by the
    transaction action, treating the final bare number as a second deal price
    creates a false conflict (for example, a 2.7조 acquisition followed by a
    truncated ``3조원...`` rights-offering clause).  An explicit price label or
    price-change wording keeps the trailing value intact.
    """

    amounts = list(iter_korean_won_amounts(source))
    if len(amounts) < 2:
        return set()
    trailing = amounts[-1]
    tail = source[trailing.end :].strip()
    if not tail or not re.fullmatch(r"(?:\.{2,}|…+|\.\.\.|[·~\-])+", tail):
        return set()
    if _amount_has_explicit_deal_price_context(
        source,
        trailing.start,
        trailing.end,
    ):
        return set()
    prefix = source[max(0, trailing.start - 28) : trailing.start]
    if re.search(
        r"(?:거래금액|거래대금|인수가|매각가|인수대금|매각대금)"
        r".{0,10}(?:변경|정정|조정|증액|감액|상향|하향)\s*$",
        prefix,
        flags=re.IGNORECASE,
    ):
        return set()
    for earlier in reversed(amounts[:-1]):
        between = source[earlier.end : trailing.start]
        if re.search(
            r"(?:인수|매각|합병|양수|양도|경영권|지분|공개매수|주식양수도)",
            between,
            flags=re.IGNORECASE,
        ):
            return {f"price:{canonical_korean_won_amount(trailing.eok)}"}
    return set()


def _amount_is_historical_purchase_cost_before_current_sale(
    source: str,
    start: int,
    end: int,
) -> bool:
    """Reject a prior purchase cost when the headline gives a new sale price."""

    suffix = source[end : min(len(source), end + 80)]
    return bool(
        re.match(
            r"\s*(?:에)?\s*(?:인수한\s*)?(?:회사|법인)(?:를|을)?\s*"
            r"\d[\d,.천백십]*\s*(?:조|억|만)?\s*원?(?:에)?\s*"
            r"매각",
            suffix,
            flags=re.IGNORECASE,
        )
    )


def _amount_has_closer_background_financial_context(
    source: str,
    start: int,
    end: int,
) -> bool:
    """Reject a nearby operating/financing metric masquerading as deal price."""

    amount_span = (start, end)
    window_start = max(0, start - 40)
    window_end = min(len(source), end + 40)
    window = source[window_start:window_end]
    background_pattern = re.compile(
        r"(?:대출(?:금)?|차입(?:금)?|인수금융|브릿지론|담보대출|"
        r"유상증자|주주배정증자|제3자배정증자|유증|증자대금|증자규모|"
        r"자금조달|조달자금|조달액|회사채|신주발행|인수재원|"
        r"\bpf\b|평가차익|평가이익|평가손익|기업가치|지분가치|"
        r"(?:블라인드)?펀드(?:\s*결성|\s*규모|\s*클로징)?|"
        r"\d+호\s*펀드|재무\s*벽|재무\s*부담|자금\s*부담|장기\s*자금|"
        r"보유\s*지분\s*가치|매출(?:액)?|영업\s*이익|순이익|"
        r"쏟은\s*돈|누적\s*투입(?:액|금액|자금)?|누적\s*투자(?:액|금액|자금)?|"
        r"시가\s*총액|총\s*자산|"
        r"자산(?!운용|신탁|관리)(?=\s|$)(?:\s*(?:규모|가치))?|부채\s*총액|"
        r"과징금|벌금|손실|(?:누적|총|연간|시장|플랫폼)\s*거래액|"
        r"거래\s*플랫폼|\d+\s*명에|선수.{0,8}영입|초호화\s*영입|"
        r"장전|인수\s*실탄|매각\s*실탄|출자\s*여력|자본\s*여력|"
        r"투자\s*여력|인수.{0,16}(?:년|개월)\s*만에|"
        r"(?:설비|시설|공장|생산능력)\s*투자|\bcapex\b)",
        flags=re.IGNORECASE,
    )
    deal_pattern = re.compile(
        r"(?:인수|매각|합병|양수|양도|공개매수|주식양수도|"
        r"거래\s*(?:대금|금액)|매매\s*대금|매각가|인수가|"
        r"양수가액|양도가액|투자\s*유치|투자금|투자액)",
        flags=re.IGNORECASE,
    )
    background_distance = min(
        (
            _span_distance(
                amount_span,
                (
                    window_start + match.start(),
                    window_start + match.end(),
                ),
            )
            for match in background_pattern.finditer(window)
        ),
        default=41,
    )
    deal_distance = min(
        (
            _span_distance(
                amount_span,
                (
                    window_start + match.start(),
                    window_start + match.end(),
                ),
            )
            for match in deal_pattern.finditer(window)
        ),
        default=41,
    )
    return background_distance <= 20 and background_distance <= deal_distance


def _amount_has_explicit_deal_price_context(
    source: str,
    start: int,
    end: int,
) -> bool:
    """Require a direct price label for an amount sourced only from a snippet."""

    prefix = source[max(0, start - 28) : start]
    suffix = source[end : min(len(source), end + 28)]
    return bool(
        re.search(
            r"(?:공개매수가|공개매수\s*가격|매수가|주당|매각가|"
            r"인수가|(?:인수|매각|거래)\s*(?:대금|금액)|매매\s*대금|"
            r"양수가액|양도가액|투자금|투자액)"
            r"\s*(?:은|는|이|가)?\s*(?:총\s*)?(?:약\s*)?$",
            prefix,
            flags=re.IGNORECASE,
        )
        or re.match(
            r"\s*(?:원)?\s*(?:에|으로|규모로?)\s*"
            r"(?:인수|매각|양수|양도|공개매수|투자\s*유치)",
            suffix,
            flags=re.IGNORECASE,
        )
    )


def _dart_filing_family(text: str) -> str:
    families = [
        (
            "deal-cancellation",
            [
                "기업인수목적회사관련합병취소부인사실발생",
                "합병취소결정",
                "합병계약해제",
            ],
        ),
        ("tender-offer-report", ["공개매수신고서"]),
        ("share-transfer-contract", ["최대주주변경을수반하는주식양수도계약체결"]),
        ("merger-decision", ["회사합병결정", "합병결정"]),
        ("share-acquisition", ["타법인주식및출자증권양수", "타법인주식및출자증권취득"]),
        ("share-disposal", ["타법인주식및출자증권양도", "타법인주식및출자증권처분"]),
        ("deal-completion", ["합병등종료보고서", "자산양수도종료보고서"]),
    ]
    for label, terms in families:
        if any(term in text for term in terms):
            return label
    return ""


def _normalize_material_text(value: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]", "", value.lower())


def _leading_counterparty(title: str, ownership_subject: str, snippet: str = "") -> str:
    if is_transaction_comment_or_demand(title):
        return ""
    normalized_title = _normalize_material_text(title)
    if re.search(
        r"(?:철회|취소|중단).{0,12}(?:하라|촉구|요구|요청|압박|주장)",
        normalized_title,
    ) or any(
        term in normalized_title
        for term in ("매각제동", "매각반대", "매각반발", "매각강행시", "취소불사")
    ):
        # The leading municipality, union or shareholder is the source of an
        # objection, not a transaction counterparty.
        return ""
    match = LEADING_COUNTERPARTY_RE.search(title)
    if not match:
        return ""
    remainder = _normalize_material_text(title[match.end():])
    if "매각" in remainder and not re.search(r"인수|공개매수|우선협상|컨소시엄", remainder):
        # A parent announcing its subsidiary sale (or answering a rumor) is
        # the seller. Naming it again does not establish a newly joined buyer.
        return ""
    raw_party = match.group("party").strip()
    if raw_party in {"공정위", "공정거래위원회"}:
        return ""
    # A family/industry grouping is not a named bidder. Keep the individual
    # companies elsewhere in the article, never this collective label.
    if re.search(r"^범\s*[가-힣]{2,12}가(?:\s|$)|(?:기업|업체|계열사|그룹)들$|오너\s*일가$", raw_party):
        return ""
    owner_qualified = re.fullmatch(
        r"[가-힣]{2,4}(?:\s*(?:회장|사장|대표))?의\s+(?P<company>[가-힣A-Za-z0-9&.]{2,30})",
        raw_party,
    )
    if owner_qualified:
        raw_party = owner_qualified["company"]
    # Preserve spaces until entity validation: deleting them first turns
    # '대상기업 매각 속도전' and '대상기업 새 주인' into plausible-looking names.
    candidate = re.sub(r"^(?:기로에\s*선|갈림길에\s*선|시험대에\s*선)\s*", "", raw_party)
    candidate = re.sub(r"\s*(?:경영권|지분|주식)?\s*(?:인수전|인수|매각|합병|공개매수)$", "", candidate)
    candidate = re.sub(r"\s*(?:대표이사|회장|대표|사장|의장)$", "", candidate)
    candidate = clean_company_candidate(candidate)
    if not candidate or not is_plausible_transaction_entity(candidate, title=title):
        return ""
    party = _normalize_material_text(candidate)
    bare_target = headline_primary_transaction_target(title)
    evidenced_target = headline_primary_transaction_target(title, snippet)
    if (bare_target and canonical_company_name(candidate) == canonical_company_name(bare_target)
            and canonical_company_name(evidenced_target) == canonical_company_name(ownership_subject)):
        return ""
    # A descriptive headline lead naming the target is not a new bidder:
    # '50년 주방가구 에넥스', '태광 빠진 넥스플렉스', etc.
    if party.endswith(_normalize_material_text(ownership_subject)):
        return ""
    if re.search(
        r"(?:\d+(?:조|억|만)?원(?:에)?|공개매수(?:한|해|를)|"
        r"인수(?:한|해|를)|매각(?:한|해|을)|투자(?:한|해|를))",
        party,
    ):
        # An analytical lead such as "3만3000원에 공개매수한 얼라인,"
        # is article prose, not a newly disclosed counterparty fact.
        return ""
    party = re.sub(
        r"^(?:기로에선|갈림길에선|시험대에선)",
        "",
        party,
    )
    party = re.sub(
        r"(?:경영권|지분|주식)?(?:인수전|인수|매각|합병|공개매수)$",
        "",
        party,
    )
    party = re.sub(r"(?:대표이사|회장|대표|사장|의장)$", "", party)
    # Removing the trailing action can expose a descriptive target lead such
    # as '태광 빠진 넥스플렉스 매각'. Revalidate the resulting name; otherwise
    # title-only rendering records that whole phrase as a new counterparty.
    if not party or party.endswith(_normalize_material_text(ownership_subject)):
        return ""
    if party in {"단독", "속보", "뉴스", "공시"} or re.fullmatch(r"\d+(?:조|억|만)?원(?:에)?", party):
        return ""
    return party


def _normalize_event_url(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return text
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path,
            parts.query,
            "",
        )
    )


def _validate_ledger_payload(payload: dict[str, Any], ledger_path: Path) -> None:
    updated_at = payload.get("updated_at")
    if updated_at is not None:
        _reject_implausible_future(_parse_ledger_timestamp(updated_at))
    events = payload["events"]
    for event_id, entry in events.items():
        if not isinstance(event_id, str) or not event_id.strip():
            raise EventLedgerError(f"Event ledger contains an invalid event ID: {ledger_path}")
        if not isinstance(entry, dict):
            raise EventLedgerError(f"Event ledger entry must be an object: {event_id}")
        for field in ("facts", "observed_facts", "reviewed_comparison_facts", "reviewed_comparison_excluded_facts"):
            facts = entry.get(field, [])
            if not isinstance(facts, list) or any(
                not isinstance(value, str) for value in facts
            ):
                raise EventLedgerError(
                    f"Event ledger {field} must be a string array: {event_id}"
                )
        if not set(entry.get("reviewed_comparison_excluded_facts", [])).issubset(entry.get("facts", [])):
            raise EventLedgerError(f"Reviewed comparison exclusions must reference recorded delivery facts: {event_id}")
        for field in ("first_seen", "last_seen", "last_sent", "seeded_at"):
            value = entry.get(field)
            if value is not None:
                _reject_implausible_future(_parse_ledger_timestamp(value))
        if "seed_incomplete" in entry and not isinstance(entry["seed_incomplete"], bool):
            raise EventLedgerError(f"Event ledger seed_incomplete must be boolean: {event_id}")
        hashes = entry.get("seed_url_hashes", [])
        if not isinstance(hashes, list) or any(not isinstance(value, str) for value in hashes):
            raise EventLedgerError(f"Event ledger seed_url_hashes must be a string array: {event_id}")
        fingerprints = entry.get("seed_fingerprints", [])
        if not isinstance(fingerprints, list) or any(
            not isinstance(value, str) for value in fingerprints
        ):
            raise EventLedgerError(
                f"Event ledger seed_fingerprints must be a string array: {event_id}"
            )
        for field in (
            "observed_url_hashes",
            "observed_fingerprints",
            "observed_family_keys",
            "observed_event_aliases",
            "reviewed_history_aliases",
        ):
            values = entry.get(field, [])
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                raise EventLedgerError(f"Event ledger {field} must be a string array: {event_id}")
        disposition = entry.get("delivery_disposition")
        contexts = entry.get("verified_contexts", [])
        if not isinstance(contexts, list) or any(not isinstance(row, dict) for row in contexts):
            raise EventLedgerError(f"Event ledger verified_contexts must be an object array: {event_id}")
        if disposition is not None and disposition not in {
            "delivered",
            "ignored_by_policy",
        }:
            raise EventLedgerError(
                f"Event ledger delivery_disposition is invalid: {event_id}"
            )


def _reject_implausible_future(value: datetime) -> None:
    if value > datetime.now(timezone.utc).astimezone(KST) + timedelta(days=2):
        raise EventLedgerError(f"Event ledger timestamp is implausibly far in the future: {value.isoformat()}")


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
