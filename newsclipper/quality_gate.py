from __future__ import annotations

from newsclipper.editorial_updates import quoted_sale_subject, supervision_topic
from newsclipper.acquisition_inquiry import bank_control_plan
from newsclipper.termination_evidence import termination_evidence
from newsclipper.models import NewsItem

from newsclipper import regex as re
from newsclipper.tender_terms import review_tender_terms
from newsclipper.reported_milestones import reviewed_acquisition_pair
from newsclipper.company_extractor import (
    OVERSEAS_SUBSIDIARY_COUNTRIES,
    evidence_transaction_target,
    headline_primary_transaction_target,
    explicit_funding_recipient,
    is_plausible_transaction_entity,
    personal_stake_transaction_parties,
    resource_asset_transaction,
    acquisition_participation_evidence,
    paid_new_share_owner_evidence,
)
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable
from urllib.parse import parse_qs, urlsplit

from newsclipper.amounts import (
    canonical_korean_won_amount,
    iter_foreign_currency_amounts,
    iter_korean_won_amounts,
    korean_won_amounts_compatible,
    parse_funding_amount_fact,
    parse_korean_won_amount,
)
from newsclipper.transaction_claims import amount_role_claims
from newsclipper.geography_evidence import validated_geography_parties
from newsclipper.target_market import needs_participant_review, verified_cross_border_asset
from newsclipper.dart_details import is_dart_schema_label_value
from newsclipper.event_history import (
    _material_additions,
    history_event_id,
    material_event_facts,
    price_facts_are_currency_equivalent,
)
from newsclipper.issues import (
    abandoned_ipo_buyout_target,
    IssueCluster,
    bidder_withdrawal_event_key,
    canonical_company_name,
    explicit_transaction_company_keys,
    funding_amount_review,
    funding_headline_rounds,
    funding_headline_tranches,
    entity_name_variants,
    issue_debug,
    source_bound_inquiry_parties,
    verified_typed_event_key,
)
from newsclipper.renderers import (
    MA_CROSS_BORDER_SECTION,
    MA_KOREA_RELATED_SECTION,
    MA_DOMESTIC_SECTION,
    MA_GLOBAL_SECTION,
    REGULATORY_GOVERNANCE_SECTION,
    delivery_cluster_title,
    display_cluster_section,
    verified_cluster_geography,
)
from newsclipper.sources.title_recovery import is_truncated_title
from newsclipper.taxonomy import (
    current_transaction_clause,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    GEO_FOREIGN,
    GEO_KOREA_RELATED,
    GEO_UNKNOWN,
    ROLE_REGULATORY,
    ROLE_STATUS_UPDATE,
    ROLE_TRANSACTION,
    FOREIGN_ACTOR_TERMS,
    KOREAN_PARTY_TERMS,
    effective_event_type,
    effective_geography,
    effective_story_role,
    verified_transaction_geography,
    is_merger_remedy_supervision_reform,
)


# The quality gate is deliberately conservative.  These are not aliases or
# classifier hints; they are values that can never be a transaction party.
_GENERIC_PARTIES = {
    "m&a",
    "ma",
    "기업",
    "기업들",
    "회사",
    "업체",
    "자회사",
    "계열사",
    "법인",
    "그룹",
    "업계",
    "시장",
    "국내",
    "해외",
    "글로벌",
    "전부",
    "일반주주",
    "창립자",
    "창업자",
    "최대주주",
    "대주주",
    "소액주주",
    "잔여주식",
    "지분",
    "주식",
    "경영권",
    "사업",
    "사업부",
    "사업부문",
    "영업부문",
    "본사",
    "국채",
    "장기채",
    "직접",
    "대상기간",
    "직업",
    "성명",
    "회사명",
    "법인명",
    "상호",
    "관계",
    "거래상대방",
    "양도인",
    "양수인",
    "매도인",
    "매수인",
    "인수자",
    "대상회사",
    "거래대상회사",
    # Asset classes do not identify the company or the owner-qualified asset
    # being acquired. Keep named units (e.g. 안양물류센터) distinct.
    "데이터센터",
    "AI데이터센터",
    "물류센터",
    "생산설비",
    *OVERSEAS_SUBSIDIARY_COUNTRIES,
}

_TRANSACTION_ACTION_RE = re.compile(
    r"(?:경영권|최대주주|지분|주식|사업(?:부문|부)?|영업부문)?\s*"
    r"(?:인수|매각|합병|양수|양도|공개매수)",
    flags=re.IGNORECASE,
)
_POLICY_RE = re.compile(
    r"(?:상법|자본시장법|공정거래법|금융투자업법).{0,24}"
    r"(?:개정|개정안|법안|입법|시행령|의무공개매수)|"
    r"(?:의무공개매수)|"
    r"(?:잔여주식|최대주주).{0,40}공개매수.{0,40}"
    r"(?:법안|발의|의무화|도입)",
    flags=re.IGNORECASE,
)
_FINANCING_ONLY_RE = re.compile(
    r"(?:인수금융|acquisition financing).{0,24}"
    r"(?:연장|만기|차환|리파이낸싱|대출|조달|상환)|"
    r"(?:연장|만기|차환|리파이낸싱|대출|조달|상환).{0,24}인수금융",
    flags=re.IGNORECASE,
)
_ACQUIRER_FUNDING_COMMENTARY_RE = re.compile(
    r"(?:취득|인수|매입)(?:에|하느라|으로|비용(?:으로)?)\s*[\d.,]+\s*(?:조|억)[^…⋯]{0,20}[…⋯]"
    r".{0,30}(?:CP|기업어음|단기\s*차입|차입금|회사채|부채\s*비율|현금\s*(?:유출|부족|소진)|자금\s*부담)",
    flags=re.IGNORECASE,
)
# 11/26: "신한은행 성수동 합숙소 매각 '난항'" led 국내 M&A; a staff dormitory,
# training centre or site is a property, not a company.
_PROPERTY_NOUNS = (r"(?:백화점|은행\s*(?:지점|점포|영업점)|지점|점포|영업점|사옥|빌딩|오피스|호텔|토지|부동산"
                   r"|합숙소|기숙사|연수원|사택|부지|물류센터)")
_SINGLE_PROPERTY_RE = re.compile(
    _PROPERTY_NOUNS + r".{0,28}(?:매각|매입|우선협상대상자|우협)|"
    r"(?:매각|매입|우선협상대상자|우협).{0,28}" + _PROPERTY_NOUNS,
    flags=re.IGNORECASE,
)
_CORPORATE_TRANSACTION_RE = re.compile(
    r"(?:경영권|최대주주|회사|법인|기업|자회사|사업(?:부문|부)?|영업부문|지분|주식)"
    r".{0,20}(?:인수|매각|합병|양수|양도)|"
    r"(?:인수|매각|합병|양수|양도).{0,20}"
    r"(?:경영권|최대주주|회사|법인|기업|자회사|사업(?:부문|부)?|영업부문|지분|주식)",
    flags=re.IGNORECASE,
)
_KOREAN_COUNTRY_CODES = {"KR", "KOR", "KOREA", "SOUTH KOREA"}
_FOREIGN_ONLY_ACTOR_RE = re.compile(
    r"(?:스페이스x|space\s*x|코그니션|cognition|스트라이프|stripe|"
    r"오픈라우터|openrouter|앤트로픽|anthropic|메타|meta|"
    r"마이크로소프트|microsoft|구글|google|아마존|amazon)",
    flags=re.IGNORECASE,
)
_KOREAN_ACTOR_RE = re.compile(
    r"(?:한국|대한|코리아|삼성|현대|한화|롯데|신세계|카카오|네이버|"
    r"포스코|에스케이|sk|lg|케이비|kb|신한|하나|우리|교보|수협)",
    flags=re.IGNORECASE,
)
_STALE_CLOCK_HARD_LIMIT_DAYS = 14
# Portal search results occasionally expose an old publisher URL with a fresh
# search timestamp (for example, when a paid article becomes free).  Fourteen
# days is an emergency backstop, not a safe daily-news freshness threshold.
# Keep these observations in the review queue once the two clocks diverge by
# more than three days; a human can still promote a genuine material update.
_STALE_REPUBLICATION_LIMIT_DAYS = 3
KST = timezone(timedelta(hours=9))
_AUTHORITATIVE_DART_TRANSACTION_FILINGS = {
    "filing:deal-cancellation",
    "filing:deal-completion",
    "filing:merger-decision",
    "filing:share-acquisition",
    "filing:share-disposal",
    "filing:share-transfer-contract",
    "filing:tender-offer-report",
}


@dataclass(slots=True)
class QualityReviewEntry:
    event_id: str
    title: str
    reason_codes: list[str]
    confidence: str
    evidence: dict[str, Any] = field(default_factory=dict)
    duplicate_of: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_id": self.event_id,
            "title": self.title,
            "reason_codes": self.reason_codes,
            "confidence": self.confidence,
            "evidence": self.evidence,
        }
        if self.duplicate_of:
            payload["duplicate_of"] = self.duplicate_of
        return payload


@dataclass(slots=True)
class QualityGateResult:
    public_event_ids: list[str]
    review_entries: list[QualityReviewEntry]
    duplicate_groups: list[dict[str, Any]] = field(default_factory=list)
    field_reviews: list[dict[str, Any]] = field(default_factory=list)

    @property
    def quarantined_event_ids(self) -> list[str]:
        return [entry.event_id for entry in self.review_entries]


def _past_change_filing(item: NewsItem, window_start: datetime | None) -> str:
    """Require this report to cite its own issuer's dated completion filing."""
    if not window_start or not item.published_at or item.origin == "dart":
        return ""
    issuer = re.match(
        r"^(?:\[[^\]]+\]\s*)*([가-힣A-Za-z0-9&.]{2,32})[,，]?\s+최대주주\s*(?:교체|변경)"
        r"[…⋯.,\s]+[\d,만억]+\s*주\s*(?:인수|양수)\s*완료[.!]?$", item.title.strip(),
    )
    if not issuer or re.search(
        r"추가\s*(?:취득|인수|매입)|정정|철회|무산|불발|미완료|완료\s*(?:못|불가|예정)|"
        r"(?:매수자|양수인|인수자|인수인)\s*(?:가|이)?\s*(?:변경|교체|바뀌)", item.raw_snippet,
    ):
        return ""
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(issuer[1])}(?:의)?\s+(?:(\d{{4}})년\s*)?(\d{{1,2}})월\s*(\d{{1,2}})일\s*"
        r"['‘“]?최대주주\s*변경['’”]?\s*공시에\s*따르면[^.|\n]{0,100}?거래\s*종결(?:이다|됐다|되었다)",
        item.raw_snippet,
    )
    if not match:
        return ""
    published = item.published_at.astimezone(KST).date()
    year, month, day = match.groups()
    try:
        filed = date(int(year or published.year), int(month), int(day))
        if not year and filed > published and published.month == 1 and filed.month == 12:
            filed = filed.replace(year=published.year - 1)
    except ValueError:
        return ""
    return filed.isoformat() if filed < window_start.astimezone(KST).date() else ""


def location_review_only(reasons) -> bool:
    """A fresh registry lookup cannot clear a separate identity or price issue."""
    return bool(reasons) and set(reasons) <= {
        "unresolved_transaction_geography", "crossborder_transaction_evidence_missing",
    }


def run_pre_send_quality_gate(
    clusters: list[IssueCluster],
    *,
    selected_event_ids: list[str],
    event_facts: dict[str, list[str]] | None = None,
    as_of: datetime | None = None,
    window_start: datetime | None = None,
) -> QualityGateResult:
    """Quarantine unsafe delivery cards without blocking the whole briefing.

    This runs after history but before editorial caps.  It never treats rumor
    or an unconfirmed state as an error by itself.  A card is held only when
    its evidence, identity, or internal facts are unsafe to publish.  Geography
    is an optional field for an otherwise identified corporate transaction.
    """

    selected_order = list(dict.fromkeys(selected_event_ids))
    selected = set(selected_order)
    # History deliberately returns only new/updated events.  Duplicate safety
    # must nevertheless compare those candidates with every eligible event
    # observed in the same run: a previously sent unchanged event can acquire
    # a second legacy ID after an extractor or alias change.  The unchanged
    # event is comparison evidence only and must never be added back to public
    # delivery.
    comparison_order = list(
        dict.fromkeys(history_event_id(cluster) for cluster in clusters)
    )
    comparison_order.extend(
        event_id for event_id in selected_order if event_id not in comparison_order
    )
    cluster_by_id = _selected_clusters_by_event_id(
        clusters,
        set(comparison_order),
    )
    facts_by_id = event_facts or {}
    reasons: dict[str, set[str]] = {event_id: set() for event_id in comparison_order}
    evidence: dict[str, dict[str, Any]] = {}
    signatures: dict[str, str] = {}
    comparison_facts: dict[str, set[str]] = {}

    for event_id in comparison_order:
        cluster = cluster_by_id.get(event_id)
        if cluster is None:
            if event_id in selected:
                reasons[event_id].add("selected_event_missing_cluster")
            evidence[event_id] = {"event_id": event_id}
            comparison_facts[event_id] = set()
            continue
        for item in cluster.items:
            item.item.metadata.pop("_publication_geography", None)
            item.item.metadata.pop("_publication_amount", None)
            item.item.metadata.pop("_publication_tender_terms", None)
            item.item.metadata.pop("_publication_primary_url", None)
            item.item.metadata.pop("_publication_rejected_parties", None)
        facts = set(facts_by_id.get(event_id) or material_event_facts(cluster))
        comparison_facts[event_id] = facts
        card_evidence = _cluster_evidence(cluster, facts=facts, as_of=as_of)
        evidence[event_id] = card_evidence
        filing_dates = {_past_change_filing(item.item, window_start) for item in cluster.items}
        if filing_dates and "" not in filing_dates:
            card_evidence["completion_filing_dates"] = sorted(filing_dates)
            reasons[event_id].add("completion_reported_before_window")
        signatures[event_id] = str(card_evidence["semantic_signature"])
        reasons[event_id].update(_cluster_reason_codes(cluster, event_id, facts, card_evidence))
        if card_evidence.get("transaction_amount_review", {}).get("suppress_amount"):
            comparison_facts[event_id] = {
                fact for fact in facts if not fact.startswith("price:")
            }
        elif card_evidence.get("transaction_amount_review", {}).get("resolved_rounding"):
            comparison_facts[event_id] = {
                fact for fact in facts if not fact.startswith("price:")
            } | set(card_evidence["transaction_amount_review"]["normalized_price_facts"])

    duplicate_groups: list[dict[str, Any]] = []
    grouped: dict[str, list[str]] = {}
    for event_id, signature in signatures.items():
        if signature:
            grouped.setdefault(signature, []).append(event_id)
    for signature, event_ids in grouped.items():
        if len(event_ids) < 2:
            continue
        selected_members = [event_id for event_id in event_ids if event_id in selected]
        if not selected_members:
            continue
        reference_members = [
            event_id for event_id in event_ids if event_id not in selected
        ]
        ranked_members = sorted(
            event_ids,
            key=lambda value: _duplicate_keep_score(
                cluster_by_id[value],
                value,
                reasons[value],
            ),
            reverse=True,
        )
        reference_facts = set().union(
            *(comparison_facts.get(event_id, set()) for event_id in reference_members)
        )
        material_update_members = {
            event_id
            for event_id in selected_members
            if reference_members
            and _material_additions(
                comparison_facts.get(event_id, set()),
                reference_facts,
            )
        }
        # A real status/price update may survive a split legacy ID, but only
        # one representative of the same update is public.  Otherwise two
        # syndicated copies with the same material delta would both escape
        # the unchanged-reference duplicate guard.
        keeper_pool = material_update_members or set(reference_members) or set(event_ids)
        keeper = max(
            keeper_pool,
            key=lambda value: _duplicate_keep_score(
                cluster_by_id[value],
                value,
                reasons[value],
            ),
        )
        duplicate_members = [
            event_id
            for event_id in selected_members
            if event_id != keeper
        ]
        group_facts = set().union(
            *(comparison_facts.get(event_id, set()) for event_id in event_ids)
        )
        fact_conflicts = _duplicate_group_fact_conflicts(
            group_facts,
            clusters=[cluster_by_id[event_id] for event_id in event_ids],
        )
        review_members = (
            list(selected_members) if fact_conflicts else duplicate_members
        )
        duplicate_groups.append(
            {
                "semantic_signature": signature,
                "kept_event_id": keeper,
                "comparison_event_ids": ranked_members,
                "reference_event_ids": reference_members,
                "material_update_event_ids": sorted(material_update_members),
                "quarantined_event_ids": review_members,
                "fact_conflicts": sorted(fact_conflicts),
            }
        )
        for event_id in duplicate_members:
            reasons[event_id].add("semantic_duplicate")
            evidence[event_id]["duplicate_of"] = keeper
        if fact_conflicts:
            for event_id in selected_members:
                reasons[event_id].update(fact_conflicts)
                evidence[event_id]["duplicate_group_facts"] = sorted(group_facts)

    review_entries: list[QualityReviewEntry] = []
    for event_id in selected_order:
        if not reasons[event_id]:
            continue
        cluster = cluster_by_id.get(event_id)
        title = cluster.representative.item.title if cluster else ""
        reason_codes = sorted(reasons[event_id])
        duplicate_of = evidence[event_id].get("duplicate_of")
        review_entries.append(
            QualityReviewEntry(
                event_id=event_id,
                title=title,
                reason_codes=reason_codes,
                confidence=_review_confidence(reason_codes),
                evidence=evidence[event_id],
                duplicate_of=str(duplicate_of) if duplicate_of else None,
            )
        )

    quarantined = {entry.event_id for entry in review_entries}
    return QualityGateResult(
        public_event_ids=[
            event_id for event_id in selected_order if event_id not in quarantined
        ],
        review_entries=review_entries,
        duplicate_groups=duplicate_groups,
        field_reviews=[
            {"event_id": event_id, "field": "amount", "evidence": evidence[event_id]["funding_amount_review"]}
            for event_id in selected_order
            if evidence[event_id].get("funding_amount_review", {}).get("suppress_amount")
        ] + [
            {
                "event_id": event_id,
                "field": "amount",
                "disposition": "omit_amount",
                "reason_codes": ["mixed_transaction_amount_roles"],
                "evidence": evidence[event_id]["transaction_amount_review"],
            }
            for event_id in selected_order
            if evidence[event_id].get("transaction_amount_review", {}).get("suppress_amount")
        ] + [
            {"event_id": event_id, "field": "amount", "disposition": "prefer_precise_source",
             "reason_codes": ["corroborated_coarse_headline_rounding"],
             "evidence": evidence[event_id]["transaction_amount_review"]}
            for event_id in selected_order
            if evidence[event_id].get("transaction_amount_review", {}).get("resolved_rounding")
        ] + [
            {
                "event_id": event_id,
                "field": "transaction_parties",
                "disposition": "omit_unverified_party_values",
                "reason_codes": ["non_entity_party_values"],
                "evidence": evidence[event_id]["party_field_review"],
            }
            for event_id in selected_order
            if evidence[event_id].get("party_field_review")
        ] + [
            {
                "event_id": event_id,
                "field": "geography",
                "disposition": "omit_geography_label",
                "reason_codes": [evidence[event_id]["geography_review_reason"]],
                "evidence": {
                    "geographies": evidence[event_id]["geographies"],
                    "validated_parties": evidence[event_id]["validated_parties"],
                    "article_urls": evidence[event_id]["article_urls"],
                },
            }
            for event_id in selected_order
            if evidence[event_id].get("geography_review_reason")
        ],
    )


def _selected_clusters_by_event_id(
    clusters: list[IssueCluster],
    selected: set[str],
) -> dict[str, IssueCluster]:
    grouped: dict[str, list[Any]] = {}
    representatives: dict[str, Any] = {}
    for cluster in clusters:
        event_id = history_event_id(cluster)
        if event_id not in selected:
            continue
        members = grouped.setdefault(event_id, [])
        known = {
            (item.item.url, item.item.title, item.item.origin)
            for item in members
        }
        members.extend(
            item
            for item in cluster.items
            if (item.item.url, item.item.title, item.item.origin) not in known
        )
        current = representatives.get(event_id)
        candidate = cluster.representative
        if current is None or _representative_key(candidate) > _representative_key(current):
            representatives[event_id] = candidate
    return {
        event_id: IssueCluster(
            key=event_id,
            representative=representatives[event_id],
            items=members,
        )
        for event_id, members in grouped.items()
    }


def _representative_key(item: Any) -> tuple[int, float, str]:
    published = item.item.published_at
    return (
        int(item.score),
        published.timestamp() if published is not None else 0.0,
        item.item.url,
    )


def review_queue_payload(
    result: QualityGateResult,
    *,
    generated_at: datetime,
    delivered_event_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "generated_at": generated_at.isoformat(),
        "counts": {
            "review": len(result.review_entries),
            "semantic_duplicate_groups": len(result.duplicate_groups),
            "gate_approved": len(result.public_event_ids),
            "public_delivery": len(
                result.public_event_ids
                if delivered_event_ids is None
                else delivered_event_ids
            ),
        },
        "duplicate_groups": result.duplicate_groups,
        "field_reviews": result.field_reviews,
        "items": [entry.to_dict() for entry in result.review_entries],
    }


def _cluster_reason_codes(
    cluster: IssueCluster,
    event_id: str,
    facts: set[str],
    evidence: dict[str, Any],
) -> set[str]:
    reasons: set[str] = set()
    text = _cluster_text(cluster)
    section = str(evidence["section"])
    primary = cluster.representative
    if termination := termination_evidence(cluster):
        evidence["termination"] = termination
        for item in cluster.items:
            item.item.metadata["_publication_amount"] = "omit"
            item.item.metadata["_publication_primary_url"] = termination["source_url"]
    is_mna = effective_event_type(primary) == EVENT_MNA
    policy_topic = str(evidence.get("policy_topic") or "")
    prior_duplicate_reviews = [
        marker for item in cluster.items
        if isinstance(marker := item.item.metadata.get("_history_duplicate_review"), dict)
        and marker.get("prior_delivery_verified") is True
        and marker.get("candidate_event_ids")
        and marker.get("missing_evidence")
    ]
    if prior_duplicate_reviews:
        # This is an unresolved comparison, not proof of a duplicate. Preserve
        # its new-event status and evidence for review, never mark it as sent.
        reasons.add("uncertain_prior_enforcement_duplicate")
        evidence["prior_duplicate_review"] = prior_duplicate_reviews

    if policy_topic and section in {
        MA_DOMESTIC_SECTION,
        MA_CROSS_BORDER_SECTION,
        MA_KOREA_RELATED_SECTION,
        MA_GLOBAL_SECTION,
    }:
        reasons.add("policy_in_mna_section")

    invalid_parties = list(evidence.get("invalid_parties") or [])
    # Policy topics do not require corporate transaction parties.  Keep the
    # invalid values in audit evidence, but do not suppress a valid reform
    # card merely because a headline extractor once treated ``M&A`` or
    # ``일반주주`` as a company.
    if invalid_parties and not policy_topic:
        dart_items = [item for item in cluster.items if item.item.origin == "dart"]
        dart_parties, dart_invalid = ([], [])
        if dart_items:
            dart_cluster = IssueCluster(cluster.key, dart_items[0], dart_items)
            dart_parties, dart_invalid = _validated_parties(dart_cluster)
        safe_counterparties = _safe_dart_counterparty_role_review(cluster, dart_invalid, facts)
        if dart_invalid and safe_counterparties:
            evidence["party_field_review"] = {
                "rejected_values": dart_invalid,
                "provenance": "filing_counterparty_group",
                "validated_filing_parties": dart_parties,
            }
            for item in cluster.items:
                item.item.metadata["_publication_rejected_parties"] = dart_invalid
        elif dart_invalid:
            # Only an invalid value originating in a filing is a DART schema
            # failure. News-side extraction fragments must retain provenance.
            reasons.add("dart_schema_party")
            evidence["dart_invalid_parties"] = dart_invalid
        elif (len(dart_parties) >= 2 and _has_authoritative_dart_transaction_evidence(cluster, facts)
              and _explicit_buyer_target_action(cluster)):
            evidence["party_field_review"] = {"rejected_values": invalid_parties,
                                               "provenance": "news_extraction",
                                               "validated_filing_parties": dart_parties}
        elif evidence.get("headline_bound_withdrawal_parties"):
            evidence["party_field_review"] = {"rejected_values": invalid_parties,
                                               "provenance": "news_extraction",
                                               "validated_headline_parties": evidence["headline_bound_withdrawal_parties"]}
        elif (cluster.key.startswith("event:leg:acquisition|")
              and len({r.item.source for r in cluster.items}) >= 2
              and all(r.item.metadata.get("_transaction_leg") == cluster.key for r in cluster.items)):
            evidence["party_field_review"] = {"rejected_values": invalid_parties, "provenance": "bound_acquisition_roles"}
            for r in cluster.items:
                r.item.metadata["_publication_rejected_parties"] = invalid_parties
        elif _corroborated_named_transaction(cluster):
            # A generic word extracted from background prose is a field error,
            # not a veto over independently corroborated buyer/target evidence.
            # Filing schema/target failures above remain hard failures.
            evidence["party_field_review"] = {
                "rejected_values": invalid_parties,
                "provenance": "corroborated_news_transaction",
            }
            for item in cluster.items:
                item.item.metadata["_publication_rejected_parties"] = invalid_parties
        elif not evidence.get("validated_parties") or any(
            _normalize_token(value) in {_normalize_token(term) for term in _GENERIC_PARTIES}
            for value in invalid_parties
        ):
            reasons.add("invalid_or_generic_party")
        else:
            # An incidental bad extraction must not hide a separately proved
            # named deal. It also must not enter the duplicate signature.
            evidence["party_field_review"] = {"rejected_values": invalid_parties}
    if not policy_topic and _invalid_identity_subjects(event_id, cluster=cluster):
        # A nonempty hash/ID is not independent proof of a corporate subject.
        # Check the subject encoded by the legacy ID even if its producer
        # omitted the offending value from transaction_parties metadata.
        reasons.add("invalid_identity_subject")

    if _dart_asset_transfer_without_control_evidence(cluster):
        reasons.add("dart_asset_transfer_without_control_evidence")

    geography_reason = "" if policy_topic else _geography_reason(
        cluster,
        event_id,
        section,
        text,
        facts=facts,
    )
    if geography_reason:
        if (
            is_mna
            and geography_reason in {
                "unresolved_transaction_geography",
                "foreign_only_in_domestic_section",
                "crossborder_transaction_evidence_missing",
            }
            and _has_resolved_transaction_subject(cluster, event_id, evidence)
        ):
            # A section/optional country field must not discard a named deal.
            # Keep the unverified classification visible in the audit without
            # presenting it as a confirmed domestic/cross-border transaction.
            evidence["geography_review_reason"] = geography_reason
            for item in cluster.items:
                item.item.metadata["_publication_geography"] = GEO_UNKNOWN
        else:
            reasons.add(geography_reason)

    round_facts = {fact for fact in facts if fact.startswith("round:")}
    if len(round_facts) > 1:
        reasons.add("conflicting_rounds")

    price_facts = sorted(fact for fact in facts if fact.startswith("price:"))
    tender_terms = {fact for fact in facts if fact.startswith(("condition:tender-unit-krw:", "condition:tender-cap-eok:"))}
    if tender_terms or (_has_conflicting_price_facts(price_facts, clusters=[cluster])
                        and not _has_explicit_price_change([cluster])):
        if tender_terms:
            amount_review = review_tender_terms(cluster.items) or {}
            verified = set(amount_review.get("verified_tender_terms", {}).get("facts", []))
            if not tender_terms <= verified:
                amount_review = {"suppress_amount": False}
        else:
            amount_review = (_coarse_headline_total_role_review(cluster, price_facts)
                             or _transaction_amount_role_review(cluster, price_facts))
        evidence["transaction_amount_review"] = amount_review
        if amount_review.get("resolved_rounding"):
            for item in cluster.items:
                item.item.metadata["_publication_primary_url"] = amount_review["selected_precise_url"]
        elif amount_review["suppress_amount"]:
            for item in cluster.items:
                item.item.metadata["_publication_amount"] = "omit"
                if amount_review.get("selected_amount_free_url"):
                    item.item.metadata["_publication_primary_url"] = amount_review["selected_amount_free_url"]
                if (terms := amount_review.get("verified_tender_terms")) and item.item.url == amount_review["selected_amount_free_url"]:
                    item.item.metadata["_publication_tender_terms"] = terms
        else:
            reasons.add("conflicting_transaction_amounts")
    amount_facts = {fact for fact in facts if fact.startswith("amount:")}
    amount_values = [parse_funding_amount_fact(fact) for fact in amount_facts]
    if len(amount_facts) > 1 and not (
        all(value is not None for value in amount_values)
        and korean_won_amounts_compatible(amount_values)
    ):
        reasons.add("conflicting_funding_amounts")
    if _has_conflicting_current_status(facts):
        reasons.add("conflicting_current_status")

    if evidence.get("stale_clock_conflict"):
        reasons.add("stale_dual_clock_conflict")
    elif evidence.get("republished_clock_conflict"):
        reasons.add("stale_republication_clock")

    if (
        is_mna
        and event_id.startswith("event:article:")
        and (
            _claimed_transaction(cluster)
            or (
                effective_story_role(primary) in {ROLE_TRANSACTION, ROLE_STATUS_UPDATE}
                and not any(
                    len(party := _normalize_token(value)) >= 2
                    and party in _normalize_token(_cluster_title_text(cluster))
                    for value in evidence.get("validated_parties", [])
                    if not _is_invalid_party(value)
                )
            )
        )
        and not _has_authoritative_dart_transaction_evidence(cluster, facts)
        and not _has_resolved_transaction_subject(cluster, event_id, evidence)
        # History matched a delivered card of this deal by its headline; that
        # card's identity stands in for the article's missing one.
        and not any(isinstance(prior := row.item.metadata.get("_prior_inquiry_report"), dict)
                    and prior.get("basis") == "headline-bridge" for row in cluster.items)
    ):
        reasons.add("article_fallback_transaction_identity")

    if is_mna and _FINANCING_ONLY_RE.search(text) and not _explicit_buyer_target_action(cluster):
        reasons.add("acquisition_financing_not_transaction")
    if effective_event_type(primary) in {EVENT_MNA, EVENT_MINORITY_EQUITY} and all(
        _ACQUIRER_FUNDING_COMMENTARY_RE.search(row.item.title) for row in cluster.items if row.item.origin != "dart"
    ) and any(row.item.origin != "dart" for row in cluster.items):
        # 12/02 "SK㈜, 에코플랜트 지분 취득에 1.9조…단기 CP 두 달 새 62% 증가":
        # what an acquisition cost the buyer's balance sheet is commentary on
        # a deal already reported, not a new transaction.
        reasons.add("acquisition_financing_not_transaction")
    if (
        is_mna
        and _SINGLE_PROPERTY_RE.search(text)
        and not _CORPORATE_TRANSACTION_RE.search(text)
        # Branch sales in a financing alternative do not turn a verified
        # majority acquisition of the bank itself into a real-estate sale.
        and not (source_bound_inquiry_parties(cluster) and any(
            bank_control_plan(row.item.title, row.item.raw_snippet).get("scope") == "majority"
            for row in cluster.items))
    ):
        reasons.add("single_property_not_corporate_mna")

    if is_truncated_title(delivery_cluster_title(cluster)):
        reasons.add("incomplete_delivery_title")
    return reasons


def _has_resolved_transaction_subject(
    cluster: IssueCluster,
    event_id: str,
    evidence: dict[str, Any],
) -> bool:
    """Require an evidenced subject before relaxing geography or a hash ID.

    A hash ID alone proves nothing. Companies found solely in background
    snippets, generic parties, and non-transaction commentary still fail.
    """
    if evidence.get("policy_topic"):
        return False
    subjects = {
        _normalize_token(str(value))
        for value in (
            list(evidence.get("validated_parties") or [])
            + list(evidence.get("target_or_asset") or [])
        )
        if not _is_invalid_party(str(value))
    }
    for item in cluster.items:
        target = quoted_sale_subject(item.item.title, item.item.raw_snippet)
        if target and is_plausible_transaction_entity(target) and target in (item.item.metadata.get("transaction_party_roles", {}).get("target") or []):
            return True
        bilateral = re.search(
            r"(?P<left>[가-힣A-Za-z0-9]+)\s*[-·]\s*(?P<right>[가-힣A-Za-z0-9]+)\s+M&A",
            item.item.title, flags=re.IGNORECASE,
        )
        if bilateral and item.deal_status in {"process", "review", "rumor"}:
            pair = {_normalize_token(bilateral.group("left")), _normalize_token(bilateral.group("right"))}
            if len(pair) == 2 and pair.issubset(subjects) and re.search(r"협상|타결|논의", item.item.title):
                return True
        if not _TRANSACTION_ACTION_RE.search(item.item.title):
            continue
        if not _claimed_transaction(cluster):
            continue
        primary_target = headline_primary_transaction_target(item.item.title, item.item.raw_snippet)
        if primary_target:
            # An owner-led headline may name several people before "인수".
            # Only the independently bound company is the acquired subject;
            # the person's presence in a legacy ID cannot replace that proof.
            if (
                _normalize_token(canonical_company_name(primary_target)) in subjects
                and is_plausible_transaction_entity(
                    primary_target, title=item.item.title, snippet=item.item.raw_snippet,
                )
            ):
                return True
            continue
        recovered = evidence_transaction_target(item.item.title, item.item.raw_snippet)
        if (
            recovered
            and is_plausible_transaction_entity(
                recovered, title=item.item.title, snippet=item.item.raw_snippet,
            )
            and _normalize_token(canonical_company_name(recovered)) in subjects
        ):
            # This helper only fills a named target from a current, local
            # transaction clause tied to the headline. Geography remains
            # unconfirmed; unrelated background companies do not qualify.
            return True
        # The legacy ID format is not the proof boundary. A named company
        # immediately bound to a current acquisition clause can be evidenced
        # even when older extraction fell back to an article hash.
        for subject in subjects:
            if not is_plausible_transaction_entity(
                subject, title=item.item.title, snippet=item.item.raw_snippet,
            ):
                continue
            if re.search(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(subject)}(?:의)?\s*"
                r"(?:경영권|지분(?:\s*\d+(?:\.\d+)?\s*%)?)?\s*"
                r"(?:인수|매각|합병|양수|양도)(?:\s|[은는이가를을,，…]|$)",
                item.item.title, flags=re.I,
            ):
                return True
        title = _normalize_token(item.item.title)
        headline_subjects = {subject for subject in subjects if len(subject) >= 2 and subject in title}
        if len(headline_subjects) < 2 and re.search(
            r"(?<![가-힣A-Za-z0-9])(?:기업|회사|업체)(?:을|를|의)?\s*(?:추가\s*)?인수",
            item.item.title,
        ):
            # A named buyer's plan to acquire an unspecified company is not
            # a resolved deal. A named seller's own sale remains eligible.
            continue
        # A hash fallback needs an independently recovered target. Merely
        # mentioning a named buyer does not prove which company is for sale.
        if headline_subjects and not event_id.startswith("event:article:"):
            return True
    return False


def _cluster_evidence(
    cluster: IssueCluster,
    *,
    facts: set[str],
    as_of: datetime | None,
) -> dict[str, Any]:
    parties, invalid_parties = _validated_parties(cluster)
    withdrawal_parties = _headline_bound_withdrawal_parties(cluster)
    unbound_parties = []
    if withdrawal_parties:
        unbound_parties = sorted(set(parties).difference(withdrawal_parties))
        parties = withdrawal_parties
    action = _cluster_action(cluster)
    # A policy reference in a search snippet is background, not the current
    # article's intent.  Only headlines may turn a card into a policy event;
    # otherwise a real tender offer can be suppressed merely because the
    # snippet mentions a capital-markets-law debate.
    policy_topic = _policy_topic(_cluster_title_text(cluster))
    if matched_topic := supervision_topic(cluster.representative.item.title, cluster.representative.item.raw_snippet):
        policy_topic = "policy:" + matched_topic
    if any(is_merger_remedy_supervision_reform(item.item.title, item.item.raw_snippet)
           for item in cluster.items):
        policy_topic = "policy:competition-law:merger-remedy-supervision"
    if (
        policy_topic
        and effective_event_type(cluster.representative) == EVENT_MNA
        and _explicit_buyer_target_action(cluster)
    ):
        # A law-reform phrase can be the introductory context of a concrete
        # buyer-target transaction.  The validated transaction roles and
        # action outrank that background phrase for identity and sectioning.
        policy_topic = ""
    target_asset = _target_asset_values(cluster)
    clock_rows: list[dict[str, Any]] = []
    for item in cluster.items:
        row = _dual_clock_evidence(item.item.url, item.item.published_at)
        if row is None:
            continue
        row.update(
            {
                "url": item.item.url,
                "origin": item.item.origin,
                "is_representative": item is cluster.representative,
            }
        )
        clock_rows.append(row)
    representative_clock = next(
        (row for row in clock_rows if row["is_representative"]),
        None,
    )
    uses_search_clock = bool(
        representative_clock
        and representative_clock["origin"] in {"naver_news", "news_search"}
    )
    stale = bool(
        uses_search_clock
        and int(representative_clock["gap_days"])
        > _STALE_CLOCK_HARD_LIMIT_DAYS
    )
    republished = bool(
        uses_search_clock
        and _is_thebell_url(str(representative_clock["url"]))
        and int(representative_clock["gap_days"])
        > _STALE_REPUBLICATION_LIMIT_DAYS
    )
    signature = _semantic_signature(
        policy_topic=policy_topic,
        parties=parties,
        target_asset=target_asset,
        action=action,
        cluster=cluster,
    )
    return {
        "section": display_cluster_section(cluster),
        "semantic_signature": signature,
        "policy_topic": policy_topic or None,
        "action": action,
        "validated_parties": parties,
        "invalid_parties": invalid_parties,
        "headline_bound_withdrawal_parties": withdrawal_parties,
        "unbound_context_parties": unbound_parties,
        "target_or_asset": target_asset,
        "facts": sorted(facts),
        "funding_amount_review": funding_amount_review(cluster),
        "story_roles": sorted({effective_story_role(item) for item in cluster.items}),
        "geographies": sorted({effective_geography(item) for item in cluster.items}),
        "article_urls": [item.item.url for item in cluster.items],
        "dual_clock": clock_rows,
        "stale_clock_conflict": stale,
        "republished_clock_conflict": republished,
        "evaluated_at": (as_of or datetime.now(timezone.utc)).isoformat(),
    }


def _headline_bound_withdrawal_parties(cluster: IssueCluster) -> list[str]:
    keys = {bidder_withdrawal_event_key(item) for item in cluster.items}
    if len(keys) != 1 or "" in keys:
        return []
    match = re.fullmatch(r"bidder-withdrawal:([^|:]+)\|([^|:]+):acquisition", next(iter(keys)))
    if not match or any(_is_invalid_party(value) for value in match.groups()):
        return []
    return sorted(match.groups())


def _strip_dart_name_note(value: str) -> str:
    """12/03 "메타바이오메드(이하 \"대상회사\")": a defined term is no name.

    A nationality-qualified name ("시나몬(대한민국)") still needs the filing's
    own target field to confirm it, so only the defined-term note is removed.
    """
    return re.sub(r"\s*\(\s*이하[^)]*\)\s*$", "", value)


def _validated_parties(cluster: IssueCluster) -> tuple[list[str], list[str]]:
    if pair := source_bound_inquiry_parties(cluster):
        actor, target = pair
        # A named individual can end in a Korean particle-like syllable.
        # A named office or the same principal in a verified earlier report
        # corroborates the current attribution; a generic role never qualifies.
        earlier_report = any(
            isinstance(prior := row.item.metadata.get("_prior_inquiry_report"), dict)
            and prior.get("principal") == _normalize_token(actor) and prior.get("target") == _normalize_token(target)
            and prior.get("url") != row.item.url
            for row in cluster.items
        )
        identified_person = actor not in _GENERIC_PARTIES and re.fullmatch(r"[가-힣]{2,4}", actor) and (earlier_report or any(
            re.search(rf"(?<![가-힣]){re.escape(actor)}(?:\s+[가-힣A-Za-z0-9&]{{1,20}}){{0,2}}\s*(?:회장|대표|창업자)",
                      f"{row.item.title} {row.item.raw_snippet}")
            for row in cluster.items
        ))
        invalid = [value for value in pair if _is_invalid_party(value)
                   and not (value == actor and identified_person)]
        return sorted(_normalize_token(value) for value in pair if value not in invalid), invalid
    raw_values: list[str] = []
    party_values: set[str] = set()
    for item in cluster.items:
        party_values.update(explicit_transaction_company_keys(item))
        metadata = item.item.metadata
        for key in ("transaction_parties", "companies"):
            values = metadata.get(key) or []
            if isinstance(values, str):
                values = [values]
            if isinstance(values, list):
                raw_values.extend(_strip_dart_name_note(str(value)) for value in values if str(value).strip())
        roles = metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            for values in roles.values():
                if isinstance(values, str):
                    values = [values]
                if isinstance(values, list):
                    raw_values.extend(_strip_dart_name_note(str(value)) for value in values if str(value).strip())
        debug = issue_debug(item)
        canonical_entities = debug.get("canonical_entities") or []
        if isinstance(canonical_entities, list):
            party_values.update(str(value) for value in canonical_entities)

    context_title = " | ".join(item.item.title for item in cluster.items)
    context_snippet = " | ".join(item.item.raw_snippet for item in cluster.items)
    personal_parties = {
        _normalize_party(value)
        for item in cluster.items
        for value in (personal_stake_transaction_parties(item.item.title, item.item.raw_snippet) or ())
    }

    legal_names = _authoritative_dart_legal_names(cluster) | _reviewed_acquisition_names(cluster)
    paid_names = _source_bound_paid_owner_names(cluster)
    # A project descriptor can contain spaces while its legal issuer has a
    # different name. Accept the descriptor only when this filing's verified
    # buyer, seller and project still match the current article.
    for item in cluster.items:
        if "geography_evidence" in item.item.metadata:
            legal_names.update(
                _normalize_token(row["name"]) for row in validated_geography_parties(item.item)
                if row["role"] == "target" and row.get("relationship") == "notified_transaction_party"
                and (row.get("transaction_scope") or {}).get("project_stake") is True
            )

    def invalid_in_context(value: str) -> bool:
        if _normalize_token(value) in legal_names | paid_names:
            return False
        return _is_invalid_party(value) or (
            _normalize_party(value) not in personal_parties
            and not is_plausible_transaction_entity(
                value, title=context_title, snippet=context_snippet,
            )
        )

    invalid = sorted(
        {
            raw
            for raw in [*raw_values, *party_values]
            if invalid_in_context(raw)
        }
    )
    for raw in raw_values:
        if invalid_in_context(raw):
            continue
        if canonical := canonical_company_name(raw):
            party_values.add(canonical)
        elif _normalize_token(raw) in paid_names:
            party_values.add(_normalize_token(raw))
    valid = sorted(
        {
            normalized
            for value in party_values
            if (normalized := (_normalize_token(value) if _normalize_token(value) in paid_names else _normalize_party(value)))
            and not invalid_in_context(normalized)
        }
    )
    return valid, invalid


def _reviewed_acquisition_names(cluster: IssueCluster) -> set[str]:
    """Accept a multiword legal name only in the same documented buyer/target clause."""
    pair = reviewed_acquisition_pair(cluster.representative.item)
    if pair and all(reviewed_acquisition_pair(row.item) == pair for row in cluster.items):
        return {_normalize_token(name) for name in pair}
    return set()


def _source_bound_paid_owner_names(cluster: IssueCluster) -> set[str]:
    """Only recomputed, same-source paid issuance roles permit a case-like name."""
    names: set[str] = set()
    for item in cluster.items:
        proof = paid_new_share_owner_evidence(item.item.title, item.item.raw_snippet)
        if proof:
            names.update(_normalize_token(str(proof[key])) for key in ("buyer", "target"))
    return names


def _authoritative_dart_legal_names(cluster: IssueCluster) -> set[str]:
    """Preserve verified filing issuers and structured target names.

    This is provenance-bound, not a global alias rule: a bilingual suffix in a
    news extraction cannot make an arbitrary phrase a corporate identity.
    """
    accepted: set[str] = set()
    for item in cluster.items:
        meta = item.item.metadata
        if item.item.origin != "dart" or meta.get("dart_detail_status") != "ok":
            continue
        if not re.fullmatch(r"\d{14}", str(meta.get("receipt_no", ""))):
            continue
        fields = meta.get("transaction_material_fields") or {}
        roles = meta.get("transaction_party_roles") or {}
        target = str(fields.get("target") or "").strip()
        targets = roles.get("target") or []
        if isinstance(targets, str):
            targets = [targets]
        if not target or target not in targets or target not in (meta.get("transaction_parties") or []):
            continue
        # A one-character issuer is ambiguous in prose. Its receipt, role
        # and exact DART entity reference must all agree in this exchange.
        issuer = item.item.title.partition(" - ")[0]
        if (meta.get("_exchange_update") and roles.get("buyer") == [issuer]
                and re.fullmatch(r"\d{8}", str(meta.get("corp_code", "")))
                and any(ref.get("role") == "issuer" and ref.get("name") == issuer
                        and ref.get("entity_id") == "dart:" + meta["corp_code"]
                        for ref in meta.get("entity_refs", []) if isinstance(ref, dict))):
            accepted.add(_normalize_token(issuer))
        # A foreign issuer's legal name, followed by the filing's jurisdiction
        # annotation, is not a schema label. Keep the full scoped identity.
        foreign = re.fullmatch(r"([A-Za-z][A-Za-z0-9 .&,'-]{1,60}\s+(?:LIMITED|LTD\.?|INC\.?|LLC))"
                               r"\s*\((미국|영국|싱가포르|싱가폴|독일|일본|캐나다|호주)\)", target, re.I)
        if foreign and meta.get("dart_is_correction") and not _is_invalid_party(foreign[1].replace(" ", "")):
            accepted.update({_normalize_token(target), _normalize_token(_normalize_party(target))})
            continue
        bare = re.sub(r"\s*\([^()]*[A-Za-z][^()]*\)\s*$", "", target).strip()
        # These are presentations of the *filing field*, not transferable
        # aliases. Keep jurisdiction qualifiers in the accepted identity.
        bare = re.sub(r"\s*(?:\(주\)|㈜)$", "주식회사", bare)
        domestic = re.fullmatch(r"([가-힣A-Za-z0-9&. -]{2,60})\((?:한국|대한민국)\)", target)
        if domestic and not _is_invalid_party(domestic[1]) and not is_dart_schema_label_value(domestic[1]):
            accepted.add(_normalize_token(target))
            continue
        if not re.fullmatch(r"[가-힣A-Za-z0-9&. -]{2,80}(?:유한회사|주식회사|Limited|Ltd\.?|Inc\.?)", bare, re.I):
            continue
        base = re.sub(r"(?:유한회사|주식회사|Limited|Ltd\.?|Inc\.?)$", "", bare, flags=re.I)
        compact_base = re.sub(r"\s+", "", base)
        if _is_invalid_party(compact_base) or is_dart_schema_label_value(bare):
            continue
        accepted.update({_normalize_token(target), _normalize_token(_normalize_party(target))})
    accepted |= _dart_role_legal_names(cluster)
    return accepted


_LEGAL_FORM_PREFIX_RE = re.compile(
    r"^\s*(?:\(주\)|㈜|주식회사|\(유\)|유한회사|재단법인|사단법인|학교법인|의료법인|사회복지법인|공익재단법인)\s*"
)
_LEGAL_FORM_SUFFIX_RE = re.compile(r"\s*(?:\(주\)|㈜|주식회사|\(유\)|유한회사)\s*$")
_ENGLISH_ALIAS_RE = re.compile(r"\s*\([^()가-힣]*[A-Za-z][^()가-힣]*\)\s*$")


def strip_legal_form(value: str) -> str:
    """The name inside a filing's legal presentation.

    "재단법인 아산사회복지재단" -> "아산사회복지재단",
    "SK이노베이션(주) (SK Innovation Co., Ltd.)" -> "SK이노베이션".
    """
    name = str(value or "").strip()
    for _ in range(3):
        previous = name
        name = _ENGLISH_ALIAS_RE.sub("", name).strip()
        name = _LEGAL_FORM_PREFIX_RE.sub("", name).strip()
        name = _LEGAL_FORM_SUFFIX_RE.sub("", name).strip()
        if name == previous:
            break
    return name


def _dart_role_legal_names(cluster: IssueCluster) -> set[str]:
    """Accept every party role a parsed filing states, in its legal presentation.

    11/26: the 현대그린푸드 share-acquisition filing names its seller
    "재단법인 아산사회복지재단", and the SK이노베이션–SKIET merger filing writes
    "SK이노베이션(주) (SK Innovation Co., Ltd.)". The legal form and the
    English alias made the filing's own parties look invalid, and both deals
    were withheld. A role value counts only from a parsed filing with a
    receipt number, and only when the bare name is itself a plausible entity.
    """
    accepted: set[str] = set()
    for item in cluster.items:
        meta = item.item.metadata
        if item.item.origin != "dart" or meta.get("dart_detail_status") != "ok":
            continue
        if not re.fullmatch(r"\d{14}", str(meta.get("receipt_no", ""))):
            continue
        parties = {str(value) for value in (meta.get("transaction_parties") or [])}
        roles = meta.get("transaction_party_roles") or {}
        for role, values in (roles.items() if isinstance(roles, dict) else []):
            if role == "target":
                # A target needs the filing's own target field to confirm it;
                # _authoritative_dart_legal_names checks that provenance.
                continue
            for value in ([values] if isinstance(values, str) else values or []):
                value = str(value)
                if value not in parties or is_dart_schema_label_value(value):
                    continue
                group = re.fullmatch(r"(.+?)\s*외\s*\d+\s*(?:인|명|사|개사)", value)
                if group and role in {"buyer", "seller"}:
                    name = re.sub(r"\s+", "", group[1])
                    if is_plausible_transaction_entity(name) and not _is_invalid_party(name):
                        accepted.update({_normalize_token(value), _normalize_token(_normalize_party(value))})
                        continue
                bare = strip_legal_form(value)
                if (bare == value or len(bare) < 2 or _is_invalid_party(bare)
                        or not is_plausible_transaction_entity(bare) or is_dart_schema_label_value(bare)):
                    continue
                accepted.update({_normalize_token(value), _normalize_token(_normalize_party(value)),
                                 _normalize_token(bare)})
    return accepted


def _safe_dart_counterparty_role_review(
    cluster: IssueCluster, invalid: list[str], facts: set[str],
) -> bool:
    """A generic tendering seller label need not invalidate a proved target.

    Invalid target/buyer fields and arbitrary schema debris remain blocking.
    """
    if not invalid or not _has_authoritative_dart_transaction_evidence(cluster, facts):
        return False
    allowed = re.compile(r"(?:공개매수\s*)?(?:응모|참여)\s*주주(?:들)?|불특정\s*다수\s*주주")
    if not all(allowed.fullmatch(value.strip()) for value in invalid):
        return False
    invalid_keys = {_normalize_token(value) for value in invalid}
    proved: set[str] = set()
    for item in cluster.items:
        meta = item.item.metadata
        if item.item.origin != "dart" or meta.get("dart_detail_status") != "ok":
            continue
        roles = meta.get("transaction_party_roles") or {}
        fields = meta.get("transaction_material_fields") or {}
        targets = roles.get("target") or []
        buyers = roles.get("buyer") or []
        sellers = roles.get("seller") or []
        if not all(isinstance(values, list) for values in (targets, buyers, sellers)):
            continue
        target = str(fields.get("target") or "")
        if target not in targets or _normalize_token(target) in invalid_keys:
            continue
        if any(_is_invalid_party(value) for value in [*targets, *buyers]):
            # Structured bilingual legal targets can pass the provenance-aware
            # validation above even when the generic text cleaner rejects them.
            legal = _authoritative_dart_legal_names(IssueCluster(cluster.key, item, [item]))
            if any(_is_invalid_party(value) and _normalize_token(value) not in legal
                   for value in [*targets, *buyers]):
                continue
        refs = meta.get("entity_refs") or []
        issuer = any(isinstance(ref, dict) and ref.get("role") == "issuer"
                     and str(ref.get("entity_id", "")).startswith("dart:") for ref in refs)
        if not issuer or not fields.get("transaction_amount") or not fields.get("share_count"):
            continue
        proved.update(_normalize_token(value) for value in sellers if allowed.fullmatch(value.strip()))
    return invalid_keys.issubset(proved)


def _is_invalid_party(value: str) -> bool:
    normalized = _normalize_token(value)
    return bool(
        not normalized
        or not is_plausible_transaction_entity(value)
        or normalized in {_normalize_token(value) for value in _GENERIC_PARTIES}
        # A location or an unnamed affiliate is not a corporate target.
        # Match the whole value so a verified legal name such as
        # KB데이터시스템 인도네시아 remains a valid party.
        or re.fullmatch(r"(?:현지|해외|외국)(?:회사|업체|법인|자회사|계열사)", normalized)
        or re.fullmatch(
            rf"(?:현지)?(?:{'|'.join(OVERSEAS_SUBSIDIARY_COUNTRIES)})(?:법인|회사|자회사|계열사)?",
            normalized,
        )
        or is_dart_schema_label_value(str(value))
        or re.fullmatch(r"(?:대상)?기간|직업|성명(?:명칭)?|관계", normalized)
        # These are grammatical/semantic classes, not company aliases. A
        # price/legal modifier or inflected predicate cannot be an entity
        # merely because the upstream title pattern captured it before 매각.
        or re.fullmatch(r"(?:헐값|[고저]가|불법|부당|적법|합법|전량|일괄|부양용)", normalized)
        or re.fullmatch(r"\d[\d,.]*(?:(?:만|억|조)\d*)?(?:주|원|달러|퍼센트|%)(?:로|으로|을|를)?", normalized)
        or re.fullmatch(r"\d[\d,.]*", normalized)
        or re.fullmatch(r"\d+(?:개)?(?:점|곳|점포|매장|사업장)", normalized)
        or re.search(r"(?:계획에따라|인가이후|인가후|계획인가후)", normalized)
        or re.search(r"(?:했다|한다|는다|한다는|하는|하며|하면서|으면서|되면서|돌아서면서|체결하고|참여하게)$", normalized)
    )


def _invalid_identity_subjects(
    event_id: str, *, cluster: IssueCluster | None = None,
) -> list[str]:
    if event_id.startswith("event:ownership-transfer:"):
        values = [event_id.removeprefix("event:ownership-transfer:")]
    elif event_id.startswith("event:deal:"):
        values = event_id.removeprefix("event:deal:").split("|")[:-1]
    else:
        return []
    if cluster is not None and event_id.endswith("|acquisition-inquiry"):
        pair = source_bound_inquiry_parties(cluster)
        if pair and [_normalize_token(value) for value in pair] == values:
            return _validated_parties(cluster)[1]
    if (
        cluster is not None
        and event_id.endswith("|business-transfer")
        and event_id == "event:" + verified_typed_event_key(cluster)
    ):
        # A verified business-transfer subject contains the seller plus the
        # transferred business, not another legal entity. Validate the actual
        # counterparties instead of rejecting the owner-qualified asset as a
        # malformed company. A saved/prefix-only key cannot enable this path.
        values = [
            str(value)
            for item in cluster.items
            for role in ("buyer", "seller")
            for value in (item.item.metadata.get("transaction_party_roles") or {}).get(role, [])
        ]
    contextual_invalid: set[str] = set()
    bound_names = _source_bound_paid_owner_names(cluster) if cluster is not None else set()
    if cluster is not None:
        names = _reviewed_acquisition_names(cluster)
        if names and event_id == "event:deal:" + "|".join(sorted(names)) + "|acquisition":
            bound_names.update(names)
        _, invalid = _validated_parties(cluster)
        # Reject the invalid spelling itself. Company-name normalization can
        # erase both a generic unit label and a valid owner-qualified asset;
        # two empty normalization results must not invalidate the asset ID.
        contextual_invalid = {_normalize_token(value) for value in invalid}
    return [
        value for value in values
        if (_is_invalid_party(value) and _normalize_token(value) not in bound_names) or _normalize_token(value) in contextual_invalid
    ]


def _normalize_party(value: str) -> str:
    canonical = canonical_company_name(str(value))
    normalized = _normalize_token(canonical)
    normalized = re.sub(
        r"(?:주식회사|유한회사|limited|ltd|inc|corp|corporation)$",
        "",
        normalized,
        flags=re.IGNORECASE,
    )
    return normalized


def _cluster_action(cluster: IssueCluster) -> str:
    actions: list[str] = []
    for item in cluster.items:
        action = str(issue_debug(item).get("action") or "").strip().lower()
        if action and action != "unknown":
            actions.append(action)
    if actions:
        normalized_actions = {
            "acquisition"
            if action
            in {
                "acquisition",
                "control-transfer",
                "control_transfer",
                "divestiture",
                "sale",
                "sale-process",
            }
            else action
            for action in actions
        }
        return sorted(normalized_actions)[0]
    text = _cluster_text(cluster)
    for pattern, action in (
        (r"합병", "merger"),
        (r"공개매수", "tender-offer"),
        (r"(?:인수|양수)", "acquisition"),
        (r"(?:매각|양도)", "divestiture"),
    ):
        if re.search(pattern, text, flags=re.IGNORECASE):
            return action
    return effective_event_type(cluster.representative)


def _target_asset_values(cluster: IssueCluster) -> list[str]:
    result: set[str] = set()
    keys = (
        "target",
        "target_company",
        "asset",
        "asset_name",
        "business_unit",
        "transaction_subject",
    )
    for item in cluster.items:
        metadata = item.item.metadata
        for key in keys:
            raw = metadata.get(key)
            values = raw if isinstance(raw, list) else [raw]
            for value in values:
                normalized = _normalize_party(str(value or ""))
                if normalized and not _is_invalid_party(normalized):
                    result.add(normalized)
        resource = resource_asset_transaction(item.item.title, item.item.raw_snippet)
        if resource:
            # This is a named, owner- and location-qualified asset, not a
            # company. Older collection snapshots lack the derived metadata.
            result.add(_normalize_token(resource["asset"]))
    return sorted(result)


def _policy_topic(text: str) -> str:
    if is_merger_remedy_supervision_reform(text):
        return "policy:competition-law:merger-remedy-supervision"
    normalized = _normalize_token(text)
    if not _POLICY_RE.search(text):
        return ""
    law = (
        "capital-markets-law"
        if (
            "자본시장법" in normalized
            or "의무공개매수" in normalized
            or (
                "공개매수" in normalized
                and ("잔여주식" in normalized or "최대주주" in normalized)
            )
        )
        else "commercial-law"
        if "상법" in normalized
        else "competition-law"
        if "공정거래법" in normalized
        else "securities-law"
    )
    subject = (
        "mandatory-tender-offer"
        if (
            "의무공개매수" in normalized
            or (
                "공개매수" in normalized
                and ("잔여주식" in normalized or "최대주주" in normalized)
            )
        )
        else "merger-ratio"
        if "합병비율" in normalized
        else "treasury-shares"
        if "자사주" in normalized
        else "large-shareholding-report"
        if "대량보유" in normalized
        else "tender-offer"
        if "공개매수" in normalized
        else "general"
    )
    return f"policy:{law}:{subject}"


def _semantic_signature(
    *,
    policy_topic: str,
    parties: list[str],
    target_asset: list[str],
    action: str,
    cluster: IssueCluster,
) -> str:
    if policy_topic:
        return policy_topic
    if source_bound_inquiry_parties(cluster):
        return history_event_id(cluster).removeprefix("event:")
    if cluster.key.startswith("event:leg:") and all(r.item.metadata.get("_transaction_leg") == cluster.key for r in cluster.items):
        return cluster.key
    if anchored := _headline_evidence_signature(cluster):
        return anchored
    if all(
        item.item.origin == "dart" and re.search(r"영업양[수도]", item.item.title)
        for item in cluster.items
    ):
        typed_key = verified_typed_event_key(cluster)
        if typed_key.endswith("|business-transfer"):
            # The same companies can transfer multiple different businesses.
            # Preserve the structured asset scope in the final duplicate gate.
            return typed_key
    subjects = sorted(set(parties).union(target_asset))
    if len(subjects) >= 2:
        return "deal:" + "|".join(subjects) + f"|{action}"
    if len(subjects) == 1:
        # One subject alone is too broad for cross-day identity, but title
        # nouns make a useful same-message duplicate safety signature.
        title_terms = _title_signature_terms(cluster.representative.item.title)
        if title_terms:
            return f"subject:{subjects[0]}|{action}|{'|'.join(title_terms)}"
    return ""


def _headline_evidence_signature(cluster: IssueCluster) -> str:
    """A final same-day check independent of legacy IDs and noisy party bags.

    Restrict this fallback to a named sale process or a named funding round.
    Asset scopes, distinct rounds/tranches, and process versus completion are
    not interchangeable merely because the same company occurs in both.
    """
    dates = {item.item.published_at.astimezone(KST).date().isoformat()
             for item in cluster.items if item.item.published_at}
    if len(dates) != 1 or any(item.item.origin == "dart" for item in cluster.items):
        return ""
    day = next(iter(dates))
    if all(effective_event_type(item) == "startup_funding" for item in cluster.items):
        recipients = {_normalize_party(explicit_funding_recipient(item.item.title, item.item.raw_snippet))
                      for item in cluster.items}
        if "" in recipients or len(recipients) != 1:
            return ""
        rounds = set().union(*(funding_headline_rounds(item) for item in cluster.items))
        if len(rounds) != 1:
            return ""
        qualifiers = set()
        for item in cluster.items:
            title = item.item.title
            tranches = funding_headline_tranches(item)
            if len(tranches) > 1:
                return ""
            extension = bool(re.search(r"(?:추가|후속|연장|확장|브릿지|브리지)\s*(?:라운드|투자|유치|조달)", title))
            planned = bool(re.search(r"(?:투자|유치).{0,16}(?:예정|추진|협의|검토)|(?:예정|추진).{0,12}투자", title))
            qualifiers.add((next(iter(tranches)) if tranches else "base", extension, planned))
        if len(qualifiers) != 1:
            return ""
        return f"headline-funding:{next(iter(recipients))}:{next(iter(rounds))}:{next(iter(qualifiers))}:{day}"

    if not all(effective_event_type(item) == EVENT_MNA for item in cluster.items):
        return ""
    targets = set()
    for item in cluster.items:
        title = item.item.title
        if (not re.search(r"새\s*주인|공개\s*매각|경영권\s*매각|매각\s*(?:공고|절차|추진|검토)", title)
                or re.search(r"사업|영업부문|공장|점포|부동산|자산|무산|철회|취소|완료|종결", title)):
            return ""
        target = _normalize_party(headline_primary_transaction_target(title, item.item.raw_snippet))
        if not target or _is_invalid_party(target):
            return ""
        targets.add(target)
    if len(targets) == 1:
        return f"headline-sale-process:{next(iter(targets))}:{day}"
    return ""


def _title_signature_terms(title: str) -> list[str]:
    text = re.sub(r"\[[^\]]+\]", " ", title)
    text = re.sub(
        r"(?:인수|매각|합병|양수|양도|추진|검토|확정|결정|진행|업데이트|"
        r"우선협상대상자|우협|선정|관련|규모|억원|조원)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    terms = [
        _normalize_token(term)
        for term in re.findall(r"[가-힣A-Za-z0-9]{2,}", text)
    ]
    return sorted(dict.fromkeys(term for term in terms if len(term) >= 2))[:4]


def _geography_reason(
    cluster: IssueCluster,
    event_id: str,
    section: str,
    text: str,
    *,
    facts: set[str],
) -> str:
    geographies = {effective_geography(item) for item in cluster.items}
    event_type = effective_event_type(cluster.representative)
    if (termination := termination_evidence(cluster)) and termination.get("filing"):
        return ""
    verified_geography = verified_cluster_geography(cluster)
    if verified_geography == GEO_UNKNOWN:
        return "unresolved_transaction_geography"
    if verified_geography:
        geographies = {verified_geography}
    if (
        GEO_KOREA_RELATED in geographies
        and not geographies.intersection({"inbound", "outbound", "cross_border"})
        and verified_geography == GEO_KOREA_RELATED
    ):
        # A verified Korean party is enough for the neutral Korea-linked heading.
        # Requiring a foreign counterparty here would invent a deal direction.
        return ""
    if (
        event_type == EVENT_MINORITY_EQUITY
        and geographies
        and geographies.issubset({GEO_FOREIGN, GEO_UNKNOWN})
    ):
        market = cluster.representative.item.metadata.get("_publication_target_market") or {}
        if market.get("korea_link") or market.get("market") == "domestic":
            return ""
        if GEO_FOREIGN in geographies and needs_participant_review(cluster):
            # The final foreign-only stake filter runs after issuer lookup.
            return ""
        if _has_verified_korean_transaction_link(
            cluster,
            event_id,
            facts=facts,
        ):
            return ""
        if GEO_FOREIGN in geographies:
            return "foreign_only_minority_equity"
        return "unresolved_transaction_geography"
    if (
        event_type == EVENT_MNA
        and geographies == {GEO_UNKNOWN}
    ):
        if _has_verified_korean_transaction_link(
            cluster,
            event_id,
            facts=facts,
        ):
            return ""
        return "unresolved_transaction_geography"
    if section == MA_DOMESTIC_SECTION:
        if geographies == {GEO_FOREIGN}:
            return "foreign_only_in_domestic_section"
        if not verified_geography and _FOREIGN_ONLY_ACTOR_RE.search(text) and not _KOREAN_ACTOR_RE.search(text):
            return "foreign_only_in_domestic_section"
    if section == MA_CROSS_BORDER_SECTION:
        if verified_geography in {"inbound", "outbound", "cross_border"}:
            return ""
        country_codes = _country_codes(cluster)
        has_korean = bool(country_codes.intersection(_KOREAN_COUNTRY_CODES))
        has_foreign = bool(country_codes.difference(_KOREAN_COUNTRY_CODES))
        if has_korean and has_foreign:
            return ""
        role_geographies = _structured_role_party_geographies(cluster)
        if {"korean", "foreign"}.issubset(role_geographies):
            return ""
        curated_geographies = _trusted_curated_party_geographies(
            cluster,
            event_id,
        )
        if {"korean", "foreign"}.issubset(curated_geographies):
            return ""
        if verified_cross_border_asset(cluster):
            return ""
        # A classifier geography is only a discovery hint.  A foreign brand
        # in a customer or market description cannot prove that the actual
        # buyer, seller, or target is foreign.
        return "crossborder_transaction_evidence_missing"
    return ""


def _has_verified_korean_transaction_link(
    cluster: IssueCluster,
    event_id: str,
    *,
    facts: set[str],
) -> bool:
    """Resolve an unknown geography only from transaction-bound evidence.

    Publisher domains and a Korean word somewhere in a snippet are deliberately
    insufficient.  The exception is limited to structured country fields,
    validated role parties, curated company identities, or an official DART
    transaction filing with a Korean issuer identity.
    """

    if any(
        verified_transaction_geography(item.item)
        in {"domestic", "inbound", "outbound", GEO_KOREA_RELATED}
        for item in cluster.items
    ):
        return True
    if _country_codes(cluster).intersection(_KOREAN_COUNTRY_CODES):
        return True
    if "korean" in _structured_role_party_geographies(cluster):
        return True
    if "korean" in _trusted_curated_party_geographies(cluster, event_id):
        return True
    if "korean" in _curated_current_transaction_geographies(cluster):
        return True
    if not facts.intersection(_AUTHORITATIVE_DART_TRANSACTION_FILINGS):
        return False

    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        metadata = item.item.metadata
        corp_code = re.sub(r"\D", "", str(metadata.get("corp_code") or ""))
        debug = issue_debug(item)
        official_ids = debug.get("official_entity_ids") or []
        if isinstance(official_ids, str):
            official_ids = [official_ids]
        if len(corp_code) >= 8 or any(
            str(value).startswith("dart:") for value in official_ids
        ):
            return True
    return False


def _country_codes(cluster: IssueCluster) -> set[str]:
    result: set[str] = set()
    for item in cluster.items:
        metadata = item.item.metadata
        if verified_transaction_geography(item.item) != GEO_UNKNOWN:
            result.update(party["country"] for party in validated_geography_parties(item.item))
        for key in ("buyer_country", "seller_country", "target_country", "country"):
            value = str(metadata.get(key) or "").strip().upper()
            if value:
                result.add(value)
    return result


def _curated_current_transaction_geographies(cluster: IssueCluster) -> set[str]:
    """Require the exact known actor to be bound to the current transaction."""
    korean_companies = {
        "gs칼텍스", "stx엔진", "유암코", "우리은행", "케이뱅크", "알에프메디컬",
    }
    result: set[str] = set()
    for classified in cluster.items:
        item = classified.item
        parties = explicit_transaction_company_keys(classified)
        resource = resource_asset_transaction(item.title, item.raw_snippet)
        if resource and _party_matches_known_korean_term(canonical_company_name(resource["buyer"])):
            # Both the buyer's current contract and the foreign resource asset
            # must be bound by the extractor; background overseas mentions
            # alone cannot establish a cross-border transaction.
            result.add("korean")
            if resource["country"] not in _KOREAN_COUNTRY_CODES:
                result.add("foreign")
        if parties.intersection(korean_companies) and re.search(
            r"매각|인수|지분.{0,12}(?:취득|투자)|흡수합병|합병\s*(?:추진|결정)", item.title
        ):
            result.add("korean")
        # Cariflex's Korean seller is evidence of a Korean-linked transaction,
        # not evidence that the target itself is Korean.  A bare company name
        # in a publisher's market background is deliberately insufficient.
        if "카리플렉스" in parties and "매각" in item.title:
            evidence = str(item.metadata.get("event_evidence_snippet") or item.raw_snippet)
            if re.search(r"DL\s*그룹(?:의|이|은|는)?\s*(?:해외\s*자회사(?:인)?\s*)?카리플렉스(?:의|를)?\s*매각", evidence, flags=re.IGNORECASE):
                result.update({"korean", "foreign"})
        if "웨스팅하우스" in parties and re.search(r"지분\s*인수|투자", item.title):
            evidence = item.title + " " + str(item.metadata.get("event_evidence_snippet") or item.raw_snippet)
            if re.search(r"(?:한국|우리나라|대한민국)\s*정부(?:가|는|의)?[^.!?]{0,55}웨스팅하우스[^.!?]{0,25}(?:지분\s*인수|투자)", evidence):
                result.update({"korean", "foreign"})
    return result


def _structured_role_party_geographies(cluster: IssueCluster) -> set[str]:
    result: set[str] = set()
    for item in cluster.items:
        roles = item.item.metadata.get("transaction_party_roles")
        if not isinstance(roles, dict):
            continue
        for values in roles.values():
            if isinstance(values, str):
                values = [values]
            if not isinstance(values, list):
                continue
            for raw in values:
                value = str(raw).strip()
                if not value or _is_invalid_party(value):
                    continue
                if _party_matches_known_korean_term(value):
                    result.add("korean")
                if _FOREIGN_ONLY_ACTOR_RE.search(value):
                    result.add("foreign")
                context = (
                    f"{item.item.title} "
                    f"{item.item.metadata.get('event_evidence_snippet') or item.item.raw_snippet}"
                )
                result.update(_explicit_role_country_context(value, context))
    return result


def _explicit_role_country_context(party: str, text: str) -> set[str]:
    """Resolve nationality only when a country label binds to a role party."""

    escaped_party = re.escape(str(party).strip())
    if not escaped_party:
        return set()
    company_word = r"(?:기업|회사|업체|법인|스타트업|그룹)?"
    korean_label = r"(?:국내|한국|한국계)"
    foreign_label = (
        r"(?:해외|외국계|미국|일본|중국|독일|스위스|폴란드|유럽|영국|"
        r"프랑스|태국|베트남|인도|싱가포르|홍콩|캐나다|호주|대만)"
    )
    result: set[str] = set()
    for label, geography in (
        (korean_label, "korean"),
        (foreign_label, "foreign"),
    ):
        if re.search(
            rf"{label}(?:의|계)?\s*{company_word}\s*[\"'‘’“”]?{escaped_party}",
            text,
            flags=re.IGNORECASE,
        ) or re.search(
            rf"{escaped_party}(?:은|는|이|가)?\s*{label}(?:의|계)?\s*{company_word}",
            text,
            flags=re.IGNORECASE,
        ):
            result.add(geography)
    return result


def _trusted_curated_party_geographies(
    cluster: IssueCluster,
    event_id: str,
) -> set[str]:
    bound_countries = _curated_current_transaction_geographies(cluster)
    if not event_id.startswith(
        ("event:deal:", "event:alias:", "event:ownership-transfer:")
    ):
        return bound_countries
    parties = {
        party
        for item in cluster.items
        for party in explicit_transaction_company_keys(item)
        if party and not _is_invalid_party(party)
    }
    if len(parties) < 2:
        return bound_countries
    for classified in cluster.items:
        for party in explicit_transaction_company_keys(classified):
            if party and not _is_invalid_party(party):
                # A country immediately qualifying an explicit headline party
                # is usable evidence even when the extractor cannot determine
                # its ownership role (e.g. acquiring a named foreign business
                # division). Market/customer mentions remain insufficient.
                bound_countries.update(_explicit_role_country_context(party, classified.item.title))
    korean_terms = {
        str(term).strip().lower()
        for term in KOREAN_PARTY_TERMS
        if _normalize_token(term) not in {"국내", "한국", "코스피", "코스닥"}
    }
    foreign_terms = {_normalize_token(term) for term in FOREIGN_ACTOR_TERMS}
    result: set[str] = set(bound_countries)
    for party in parties:
        normalized = _normalize_token(party)
        if _party_matches_terms(party, korean_terms):
            result.add("korean")
        if any(term and term in normalized for term in foreign_terms):
            result.add("foreign")
    return result


def _party_matches_known_korean_term(party: str) -> bool:
    return _party_matches_terms(party, KOREAN_PARTY_TERMS)


def _party_matches_terms(party: str, terms: Iterable[str]) -> bool:
    lowered = str(party or "").lower()
    normalized_party = _normalize_token(lowered)
    for raw_term in terms:
        term = str(raw_term or "").strip().lower()
        if not term:
            continue
        # Short Latin company aliases are tokens, not safe substrings.  This
        # prevents ``sk``/``kg`` from turning Musk, Riskified, or BKG Partners
        # into Korean transaction parties while preserving ``SK하이닉스``.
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
        # Punctuation-bearing Latin aliases such as ``S&I`` are commonly
        # normalized by the entity registry to ``si...``.  Compare their
        # punctuation-free forms as a prefix, but do not generalize this to
        # arbitrary two-letter aliases (which would create many false Korean
        # party matches).
        normalized_term = _normalize_token(term)
        if (
            "&" in term
            and len(normalized_term) >= 2
            and normalized_party.startswith(normalized_term)
        ):
            return True
    return False


def _dart_asset_transfer_without_control_evidence(
    cluster: IssueCluster,
) -> bool:
    has_asset_transfer_filing = False
    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        metadata = item.item.metadata
        transaction_type = str(metadata.get("transaction_type") or "").lower()
        normalized = _normalize_token(
            f"{item.item.title} {item.item.raw_snippet}"
        )
        if transaction_type == "asset-transfer" or "자산양수도" in normalized:
            has_asset_transfer_filing = True

    if not has_asset_transfer_filing:
        return False

    for item in cluster.items:
        metadata = item.item.metadata
        control_effect = str(
            metadata.get("control_effect") or item.control_effect or ""
        ).lower()
        if control_effect in {
            "control_transfer",
            "control-transfer",
            "business_transfer",
            "business-transfer",
        }:
            return False
        evidence = _normalize_token(
            f"{item.item.title} {item.item.raw_snippet} "
            f"{metadata.get('event_evidence_snippet') or ''}"
        )
        if any(
            term in evidence
            for term in (
                "경영권",
                "최대주주변경",
                "영업양수도",
                "영업양수",
                "영업양도",
                "사업부양수",
                "사업부양도",
                "사업부문양수",
                "사업부문양도",
            )
        ):
            return False
    return True


def _claimed_transaction(cluster: IssueCluster) -> bool:
    for item in cluster.items:
        if effective_story_role(item) in {
            ROLE_TRANSACTION,
            ROLE_STATUS_UPDATE,
            ROLE_REGULATORY,
        } and _TRANSACTION_ACTION_RE.search(item.item.title):
            return True
    return False


def _has_authoritative_dart_transaction_evidence(
    cluster: IssueCluster,
    facts: set[str],
) -> bool:
    """Allow a fallback identity when an official filing proves the event.

    The article fallback remains fail-closed for article-only claims.  This
    exception requires both a DART transaction filing in the same cluster and
    a confirmed/current terminal fact, so a generic or supporting disclosure
    cannot make an otherwise ambiguous card public.
    """

    if not facts.intersection(_AUTHORITATIVE_DART_TRANSACTION_FILINGS):
        return False
    if not facts.intersection(
        {
            "stage:confirmed",
            "status:completed",
            "status:contract",
            "status:failed",
        }
    ):
        return False
    return any(
        item.item.origin == "dart"
        and bool(
            re.search(
                r"(?:회사합병결정|합병결정|합병등종료보고서|"
                r"최대주주변경을수반하는주식양수도계약체결|"
                r"타법인주식및출자증권(?:양수|취득|양도|처분)|"
                r"공개매수신고서|합병취소결정|합병계약해제)",
                f"{item.item.title} {item.item.raw_snippet}",
                flags=re.IGNORECASE,
            )
        )
        for item in cluster.items
    )


def _explicit_buyer_target_action(cluster: IssueCluster) -> bool:
    for item in cluster.items:
        if len(explicit_transaction_company_keys(item)) >= 2 and _TRANSACTION_ACTION_RE.search(
            item.item.title
        ):
            return True
    return False


def _corroborated_named_transaction(cluster: IssueCluster) -> bool:
    targets: dict[str, set[str]] = {}
    event_id = history_event_id(cluster)
    identity_target = event_id.removeprefix("event:ownership-transfer:") if event_id.startswith("event:ownership-transfer:") else ""
    for item in cluster.items:
        if item.item.origin == "dart" or not _TRANSACTION_ACTION_RE.search(item.item.title):
            continue
        target = _normalize_party(evidence_transaction_target(item.item.title, item.item.raw_snippet))
        keys = {key for key in explicit_transaction_company_keys(item)
                if not _is_invalid_party(key)
                and is_plausible_transaction_entity(key, title=item.item.title, snippet=item.item.raw_snippet)}
        if not target and identity_target in keys and re.search(
            re.escape(identity_target) + r".{0,30}(?:인수|매각|취득|양수)", _normalize_token(item.item.title),
        ):
            target = identity_target
        if not target or _is_invalid_party(target) or target not in keys or len(keys) < 2:
            continue
        targets.setdefault(target, set()).add(urlsplit(item.item.url).netloc.removeprefix("www."))
    return any(len(domains) >= 2 for domains in targets.values())


def _has_conflicting_price_facts(
    price_facts: list[str],
    *,
    clusters: list[IssueCluster],
) -> bool:
    if len(price_facts) < 2:
        return False
    for index, left in enumerate(price_facts):
        for right in price_facts[index + 1 :]:
            if not _price_facts_are_compatible(left, right, clusters=clusters):
                return True
    return False


def _transaction_amount_role_review(
    cluster: IssueCluster,
    price_facts: list[str],
) -> dict[str, Any]:
    """Keep a proved process when funding components were mistaken for price.

    This does not choose between disputed amounts.  It requires one evidenced
    transaction total plus separately labelled financing/payment components,
    and a representative headline whose process is useful without any amount.
    Two competing total prices, unscoped amounts, or an amount-bearing primary
    headline keep the existing card quarantine.
    """

    if (cluster.key.startswith("event:leg:disposal|")
            and all(r.item.metadata.get("_transaction_leg") == cluster.key for r in cluster.items)):
        filing = next((r for r in cluster.items if r.item.origin == "dart"), None)
        if filing:
            cash = cluster.key.rsplit(":", 1)[-1]
            if cash.isdigit():
                exact = Decimal(cash) / 100000000
                candidates = sorted(
                    (abs(v.eok - exact), r.item.url)
                    for r in cluster.items if r.item.origin != "dart" and not is_truncated_title(r.item.title)
                    for v in iter_korean_won_amounts(r.item.title)
                    if abs(v.eok - exact) < min(1, exact / 500)
                )
                if candidates:
                    return {"resolved_rounding": True, "suppress_amount": False, "selected_precise_url": candidates[0][1],
                            "normalized_price_facts": [f"price:{canonical_korean_won_amount(exact)}"],
                            "filing_source": filing.item.url, "filing_amount_krw": cash}
    if (cluster.key.startswith("event:leg:acquisition|")
            and all(r.item.metadata.get("_transaction_leg") == cluster.key for r in cluster.items)):
        # Source-backed identity is not agreement on price. Only publish via
        # an actual amount-free headline about the same acquisition.
        safe = sorted(r.item.url for r in cluster.items if "인수" in r.item.title
                      and not is_truncated_title(r.item.title) and not re.search(r"\d", r.item.title))
        if safe:
            return {"suppress_amount": True, "selected_amount_free_url": safe[0],
                    "reason": "bound_deal_disputed_price", "price_facts": price_facts}
    # A tender cap and its one-decimal trillion headline need not prevent
    # a separately sourced, price-free report of the full buyout. Do not
    # promote either funding estimate to agreed or delivered consideration.
    if (len(price_facts) == 2 and all(r.item.origin != "dart" for r in cluster.items)
            and any("공개매수" in r.item.title for r in cluster.items)):
        amounts = {parse_korean_won_amount(f.removeprefix("price:")) for f in price_facts}
        if None not in amounts and len(amounts) == 2:
            low, high = sorted(amounts)
            coarse = next((r.item for r in cluster.items if "공개매수" in r.item.title
                           and re.search(r"\d+\.\d조", r.item.title)
                           and any(a.eok == low for a in iter_korean_won_amounts(r.item.title))), None)
            if coarse and low >= 10000 and high.quantize(Decimal("1E3"), rounding=ROUND_HALF_UP) == low:
                for row in cluster.items:
                    item = row.item
                    target = abandoned_ipo_buyout_target(item.title, item.raw_snippet)
                    if not target or is_truncated_title(item.title) or list(iter_korean_won_amounts(item.title)):
                        continue
                    cap = next((r.item for r in cluster.items
                                if target in re.sub(r"\s+", "", r.item.title).casefold()
                                and re.search(r"공개매수.{0,12}최대\s*\d", r.item.title)
                                and any(a.eok == high for a in iter_korean_won_amounts(r.item.title))), None)
                    if not cap or len({cap.url, coarse.url, item.url}) < 3:
                        continue
                    lead = re.match(r"^(?:\[[^]]+\]\s*)*([가-힣A-Za-z0-9&]{2,30})(?:㈜|\(주\))?\s*[,，]", cap.title)
                    if not lead:
                        continue
                    buyer = re.escape(lead[1]) + r"(?:㈜|\(주\))?"
                    if (re.match(rf"^(?:\[[^]]+\]\s*)*{buyer}\s*[,，]", coarse.title)
                            and re.search(rf"[,，…⋯]\s*{buyer}\s+완전", item.title)
                            and target in re.sub(r"\s+", "", coarse.title + " " + coarse.raw_snippet).casefold()):
                        return {"suppress_amount": True, "safe_to_publish_without_amount": True,
                                "selected_amount_free_url": item.url, "price_facts": price_facts,
                                "reason": "rounded_tender_budget", "cap_source": cap.url,
                                "rounded_source": coarse.url}
    owner_review = _owner_tender_amount_claim_review(cluster, price_facts)
    if owner_review is not None:
        return owner_review
    unit_review = review_tender_terms(cluster.items, price_facts)
    if unit_review is not None:
        return unit_review
    tender_review = _tender_target_scale_amount_review(cluster, price_facts)
    if tender_review is not None:
        return tender_review
    composite_review = _composite_equity_amount_role_review(cluster, price_facts)
    if composite_review is not None:
        return composite_review
    syndicated_review = _syndicated_acquisition_amount_review(cluster, price_facts)
    if syndicated_review is not None:
        return syndicated_review

    claims: list[dict[str, Any]] = []
    totals: set[object] = set()
    components: set[object] = set()
    for item in cluster.items:
        for text in (item.item.title, item.item.raw_snippet):
            amounts = list(iter_korean_won_amounts(text))
            for index, amount in enumerate(amounts):
                # Adjacent amounts are distinct assertions.  A financing verb
                # beside one must not label a later acquisition total as well.
                left_edge = max(amount.start - 55, amounts[index - 1].end if index else 0)
                right_edge = min(amount.end + 45, amounts[index + 1].start if index + 1 < len(amounts) else len(text))
                before = text[left_edge:amount.start]
                after = text[amount.end:right_edge]
                component = bool(
                    re.search(r"(?:계약금|중도금|잔금|출자금|출자액|투자액|대출금|보증액|채무보증|유상증자).{0,12}$", before)
                    or re.match(r"\s*(?:을|를|의|규모(?:의)?)?\s*(?:출자|투자|투입|대여|대출|보증|증자)", after)
                )
                total = bool(
                    re.search(r"(?:거래금액|거래액|인수대금|매각대금|매매대금|인수가|매각가|매매가).{0,12}$", before)
                    or re.match(r"\s*(?:에|으로)\s*.{0,16}?(?:인수|매각|양수|양도)", after)
                )
                role = "component" if component else "transaction_total" if total else "unresolved"
                if role == "component":
                    components.add(amount.eok)
                elif role == "transaction_total":
                    totals.add(amount.eok)
                if role != "unresolved":
                    claims.append({
                        "amount_eok": str(amount.eok), "role": role,
                        "source_url": item.item.url,
                        "evidence": text[left_edge:right_edge],
                    })

    values = [parse_korean_won_amount(fact.removeprefix("price:")) for fact in price_facts]
    def usable_headline(item):
        title = item.item.title
        amount_free = not list(iter_korean_won_amounts(title)) and not re.search(
            r"\d[\d,.]*\s*(?:억|만|조)?\s*(?:달러|유로|위안|USD|EUR|CNY)", title, re.I
        )
        process = bool(_TRANSACTION_ACTION_RE.search(title)
                       and re.search(r"계약|절차|종결|완료|추진|진행|협상|입찰|선정", title))
        return amount_free, process

    primary = cluster.representative
    amount_free_title, process_in_title = usable_headline(primary)
    if not (amount_free_title and process_in_title) and len(totals) == 1:
        # An amount-bearing chosen headline is an editorial choice, not proof
        # that every article about this transaction has an unsafe headline.
        # Recover only an existing, fresh, explicitly same-target process title.
        event_id = history_event_id(cluster)
        target = event_id.removeprefix("event:ownership-transfer:") if event_id.startswith("event:ownership-transfer:") else ""
        target = target or evidence_transaction_target(primary.item.title, primary.item.raw_snippet)
        target = _normalize_party(target)
        latest = max((item.item.published_at for item in cluster.items if item.item.published_at), default=None)
        candidates = []
        for item in cluster.items:
            if not target or _is_invalid_party(target) or not all(usable_headline(item)):
                continue
            current_target = _normalize_party(evidence_transaction_target(item.item.title, item.item.raw_snippet))
            title_bound_target = bool(re.search(
                re.escape(target) + r"(?:의)?(?:경영권|지분(?:추가)?|잔여지분)?(?:인수|매각|양수|양도)",
                _normalize_token(item.item.title),
            ))
            if current_target != target and not title_bound_target:
                continue
            if latest and (not item.item.published_at or latest - item.item.published_at > timedelta(days=2)):
                continue
            clock = _dual_clock_evidence(item.item.url, item.item.published_at)
            if clock and int(clock["gap_days"]) > _STALE_REPUBLICATION_LIMIT_DAYS:
                continue
            if re.search(r"(?:과거|지난해|작년)|\d{4}년\s*(?:당시|완료)", item.item.title):
                continue
            candidates.append(item)
        if candidates:
            primary = max(candidates, key=lambda item: (item.score, item.item.published_at.timestamp() if item.item.published_at else 0, item.item.url))
            amount_free_title, process_in_title = usable_headline(primary)
    suppress = bool(
        amount_free_title and process_in_title
        and len(totals) == 1 and components
        and all(value is not None and value in totals | components for value in values)
        and any(value not in totals for value in components)
    )
    return {
        "suppress_amount": suppress,
        "safe_to_publish_without_amount": suppress,
        "price_facts": price_facts,
        "claims": claims,
        "representative_amount_free": amount_free_title,
        "representative_process_evidence": process_in_title,
        "distinct_transaction_total_count": len(totals),
        "selected_amount_free_url": primary.item.url if suppress else "",
    }


def _syndicated_acquisition_amount_review(cluster: IssueCluster, price_facts: list[str]) -> dict[str, Any] | None:
    """Omit amounts when a proved syndicate deal mixes totals and contributions.

    No FX conversion or numeric price selection occurs. Conflicting totals and
    unexplained values remain held; a fresh, already-published process headline
    is required. Coarse contribution headlines are not asserted as exact prices.
    """
    if not _corroborated_named_transaction(cluster):
        return None
    event_id = history_event_id(cluster)
    target = event_id.removeprefix("event:ownership-transfer:") if event_id.startswith("event:ownership-transfer:") else ""
    if not target:
        return None
    source_items, actors = [], set()
    for item in cluster.items:
        participation = acquisition_participation_evidence(item.item.title, item.item.raw_snippet)
        if participation and _normalize_party(str(participation["target"])) == target:
            source_items.append(item)
            actors.update(_normalize_token(str(participation[k])) for k in ("investor", "lead_buyer"))
        elif target in explicit_transaction_company_keys(item) and re.search(
            re.escape(target) + r".{0,30}(?:인수|매각|취득|양수)", _normalize_token(item.item.title),
        ):
            source_items.append(item)
            lead = re.match(r"^\s*(?:\[[^]]+\]\s*)*([가-힣A-Za-z0-9&]+)\s*[,，]", item.item.title)
            if lead and not _is_invalid_party(lead[1]):
                actors.add(_normalize_token(lead[1]))
    actors = {variant for actor in actors for variant in entity_name_variants(actor)} | actors
    def current_contribution(claim):
        clause = claim["clause"]
        dense = _normalize_token(clause)
        # The investor must be the subject, not a rival mentioned as an object.
        # The same clause must link its capital to the current corporate target.
        if not any(re.match(re.escape(actor) + r"(?:은|는|이|가|의|[,，]|\s)", clause, re.I)
                   for actor in actors):
            return False
        return bool(target in dense and re.search(r"인수|취득|지분", clause)
                    and not re.search(r"(?:서버|설비|시설|공장|데이터센터).{0,20}(?:투자|투입|건설|증설)|"
                                      r"(?:투자|투입).{0,20}(?:서버|설비|시설|공장|데이터센터)|경쟁자|제치기", clause))
    claims = [claim for item in source_items for text in (item.item.title, item.item.raw_snippet)
              for claim in amount_role_claims(text, source_url=item.item.url)
              if claim["role"] != "contribution" or current_contribution(claim)]
    if not any(re.search(r"공동\s*투자|공동으로|공동\s*인수", item.item.raw_snippet)
               for item in cluster.items):
        return None
    parsed = {}
    for fact in price_facts:
        raw = fact.removeprefix("price:")
        won = parse_korean_won_amount(raw)
        foreign = list(iter_foreign_currency_amounts(raw))
        if won is not None:
            parsed[fact] = ("krw", won * 100_000_000)
        elif len(foreign) == 1:
            parsed[fact] = (foreign[0].currency, foreign[0].value)
        else:
            return None
    explanations = {}
    for fact, (currency, value) in parsed.items():
        rows = [c for c in claims if c["currency"] == currency and Decimal(c["value"]) == value
                and c["role"] in {"transaction_total", "contribution"}]
        if not rows:
            return None
        explanations[fact] = rows
    totals = {fact for fact, rows in explanations.items() if any(c["role"] == "transaction_total" for c in rows)}
    components = set(explanations) - totals
    if not totals or not components or _has_conflicting_price_facts(sorted(totals), clusters=[cluster]):
        return None
    # Different precise claims about the buyer's contribution are not rounded
    # headlines. Accept only one KRW family, respecting each written precision.
    won_components = [(fact, parsed[fact][1] / 100_000_000) for fact in components if parsed[fact][0] == "krw"]
    if len(won_components) > 1:
        def precision(fact):
            match = re.fullmatch(r"price:(\d+)(?:\.(\d+))?조원", fact)
            return Decimal(10000) / (10 ** len(match.group(2) or "")) if match else Decimal(1)
        exact_fact, exact = min(won_components, key=lambda row: precision(row[0]))
        for fact, value in won_components:
            unit = precision(fact)
            if not (value - unit / 2 <= exact < value + unit):
                return None
    event_id = history_event_id(cluster)
    target = _normalize_party(evidence_transaction_target(cluster.representative.item.title,
                                                         cluster.representative.item.raw_snippet))
    if not target and event_id.startswith("event:ownership-transfer:"):
        target = event_id.removeprefix("event:ownership-transfer:")
    latest = max((item.item.published_at for item in cluster.items if item.item.published_at), default=None)
    candidates = []
    for item in cluster.items:
        title = item.item.title
        if (item.item.origin == "dart" or not target
                or not (target in explicit_transaction_company_keys(item) and re.search(
                    re.escape(target) + r".{0,30}(?:인수|매각|취득|양수)", _normalize_token(title)))
                or list(iter_korean_won_amounts(title)) or list(iter_foreign_currency_amounts(title))
                or not re.search(r"계약|절차|종결|완료|추진|협상", title)
                or is_truncated_title(title)):
            continue
        if latest and (not item.item.published_at or latest - item.item.published_at > timedelta(days=2)):
            continue
        clock = _dual_clock_evidence(item.item.url, item.item.published_at)
        if clock and int(clock["gap_days"]) > _STALE_REPUBLICATION_LIMIT_DAYS:
            continue
        candidates.append(item)
    if not candidates:
        return None
    primary = max(candidates, key=_representative_key)
    return {"suppress_amount": True, "safe_to_publish_without_amount": True,
            "review_kind": "syndicated_transaction_total_and_contributions",
            "price_facts": price_facts, "claims": [c for rows in explanations.values() for c in rows],
            "selected_amount_free_url": primary.item.url,
            "representative_amount_free": True, "representative_process_evidence": True,
            "distinct_transaction_total_count": len(totals)}




def _owner_tender_amount_claim_review(
    cluster: IssueCluster, price_facts: list[str],
) -> dict[str, Any] | None:
    """Isolate an internally inconsistent headline, never choose its amount.

    A verified personal tender may retain an existing amount-free headline
    when its current offer terms agree, but one source's headline disagrees
    with that same source's explicit purchase consideration. Competing current
    consideration in the bodies, unknown prices and different parties still
    fail. The unresolved headline claim remains in the audit, not sent facts.
    """
    event_id = history_event_id(cluster)
    if not event_id.startswith('event:deal:') or not event_id.endswith('|strategic-stake'):
        return None
    parties = set(event_id.removeprefix('event:deal:').rsplit('|', 1)[0].split('|'))
    if len(parties) != 2 or any(effective_event_type(i) != 'governance' for i in cluster.items):
        return None
    rows, totals, unit_prices, claims, candidates = [], set(), set(), [], []
    for item in cluster.items:
        pair = personal_stake_transaction_parties(item.item.title, item.item.raw_snippet)
        if not pair or {canonical_company_name(p) for p in pair} != parties or not item.item.published_at:
            # Do not silently discard a competing total whose party evidence
            # cannot be tied to the verified tender.
            if re.search(r'(?:주식\s*매입대금|공개매수\s*대금|총\s*매수금액)', item.item.raw_snippet):
                return None
            continue
        year = item.item.published_at.year
        clauses = re.split(r'\s*\|\s*|(?<=[.!?])\s+', item.item.raw_snippet)
        detail = ' | '.join(
            c if re.match(r'^\s*전량\s*매수할\s*경우\s*필요한\s*주식\s*매입대금', c)
            else current_transaction_clause(c, reference_year=year)
            for c in clauses
        )
        text = item.item.title + ' ' + detail
        if not re.search(r'공개\s*매수', text) or not re.search(r'(?:지분\s*\d[\d.]*\s*%|\d[\d,]*\s*만\s*주)', text):
            if re.search(r'(?:주식\s*매입대금|공개매수\s*대금|총\s*매수금액)', detail):
                return None
            continue
        own_totals = set()
        for amount in re.finditer(
            r'(?:주식\s*매입대금|공개매수\s*대금|매수\s*대금|총\s*매수금액)'
            r'(?:은|는|이|가)?\s*(?:약\s*)?(?P<eok>\d[\d,.]*)\s*억'
            r'(?:\s*(?P<man>\d[\d,]*)\s*만)?\s*원', detail,
        ):
            value = Decimal(amount['eok'].replace(',', ''))
            if amount['man']:
                value += Decimal(amount['man'].replace(',', '')) / Decimal(10000)
            own_totals.add(value)
            claims.append({'role':'current_tender_consideration','amount_eok':str(value),
                           'source_url':item.item.url,'evidence':amount[0]})
        totals.update(own_totals)
        for match in re.finditer(r'(?:주당|공개매수가(?:격)?(?:는|은)?)\s*(\d[\d,]*)\s*원', detail):
            value = Decimal(match[1].replace(',', '')) / Decimal(100000000)
            unit_prices.add(value)
            claims.append({'role':'price_per_share','amount_eok':str(value),
                           'source_url':item.item.url,'evidence':match[0]})
        for clause in clauses:
            if (re.search(r'지난해|작년|과거|\d{4}년', clause)
                    and not current_transaction_clause(clause, reference_year=year).strip()):
                if list(iter_korean_won_amounts(clause)):
                    claims.append({'role':'historical_background','source_url':item.item.url,'evidence':clause})
        title_amounts = list(iter_korean_won_amounts(item.item.title))
        rows.append((item, own_totals, title_amounts))
        clock = _dual_clock_evidence(item.item.url, item.item.published_at)
        fresh = clock is None or (int(clock['gap_days']) <= _STALE_CLOCK_HARD_LIMIT_DAYS
                 and (not _is_thebell_url(item.item.url) or int(clock['gap_days']) <= _STALE_REPUBLICATION_LIMIT_DAYS))
        if (fresh and not title_amounts and re.search(r'공개\s*매수', item.item.title)
                and not re.search(r'가능성|가정|인수설|매각설|하면|할까', item.item.title)):
            candidates.append(item)
    if len(totals) != 1 or len(unit_prices) != 1 or not candidates:
        return None
    total = next(iter(totals))
    # Audit every current body amount, including reports whose terse wording
    # did not yield a personal pair above. Unknown consideration wording must
    # fail closed, rather than silently bypass a short list of price labels.
    for item in cluster.items:
        if not item.item.published_at:
            return None
        year = item.item.published_at.year
        for original in re.split(r'\s*\|\s*|(?<=[.!?])\s+', item.item.raw_snippet):
            clause = (original if re.match(r'^\s*전량\s*매수할\s*경우\s*필요한\s*주식\s*매입대금', original)
                      else current_transaction_clause(original, reference_year=year))
            amounts = [(a.start, a.end, a.eok) for a in iter_korean_won_amounts(clause)]
            # Preserve the 만 component in consideration such as 1284억8000만.
            for match in re.finditer(r'(\d[\d,.]*)\s*억\s*(\d[\d,]*)\s*만\s*원', clause):
                amounts = [a for a in amounts if not (a[0] < match.end() and match.start() < a[1])]
                amounts.append((match.start(), match.end(), Decimal(match[1].replace(',','')) + Decimal(match[2].replace(',',''))/10000))
            for start, end, value in amounts:
                before, after = clause[max(0,start-24):start], clause[end:end+30]
                future_plan = bool(
                    any(int(y) > year for y in re.findall(r'(\d{4})년까지', clause))
                    and re.search(r'설비투자|연구개발|계열사|회사는', clause)
                    and re.search(r'투자|CAPEX|R&D', clause)
                    and not re.search(r'공개\s*매수|매입대금|인수대금|거래금액', clause)
                )
                fee = bool(re.search(r'(?:매수\s*)?수수료\s*(?:최대|약)?\s*$', before))
                offer_context = bool(re.search(r'공개\s*매수|매수가|지분\s*인수|개인\s*자금|사재|투입되는\s*돈|주식\s*매입대금|발행주식.{0,24}%.*투입', clause))
                lower_bound = bool(re.match(r'\s*이상', after) and offer_context and value <= total)
                same_consideration = bool(offer_context and abs(value-total) <= Decimal('0.5'))
                if future_plan:
                    role = 'future_business_investment_plan'
                elif fee:
                    role = 'tender_fee'
                elif lower_bound:
                    role = 'tender_funding_lower_bound'
                elif same_consideration:
                    role = 'current_tender_consideration'
                else:
                    return None
                claims.append({'role':role,'amount_eok':str(value),'source_url':item.item.url,'evidence':clause})
    quarantine, direct_values, direct_urls = [], set(), set()
    for item, own_totals, title_amounts in rows:
        for amount in title_amounts:
            # An integer 억 headline may round the explicitly stated amount.
            precision = Decimal('0.5') if re.fullmatch(r'\d[\d,]*\s*억\s*원?', amount.raw.strip()) else Decimal('0.00001')
            if abs(amount.eok-total) <= precision:
                direct_values.add(amount.eok)
                direct_urls.add(item.item.url)
            elif own_totals == {total}:
                quarantine.append({'reason':'headline_body_consideration_mismatch',
                    'amount_eok':str(amount.eok), 'source_url':item.item.url,
                    'headline':item.item.title, 'current_body_amount_eok':str(total)})
            else:
                return None
    if not quarantine or len(direct_urls) < 2:
        return None
    values = set()
    for fact in price_facts:
        raw = fact.removeprefix('price:')
        value = parse_korean_won_amount(raw)
        if value is None and re.fullmatch(r'\d[\d,]*원', raw):
            value = Decimal(raw[:-1].replace(',', '')) / Decimal(100000000)
        if value is None:
            return None
        values.add(value)
    explained = direct_values | totals | unit_prices | {Decimal(q['amount_eok']) for q in quarantine}
    if not values.issubset(explained):
        return None
    primary = max(candidates, key=lambda item: (item.score, item.item.url))
    return {'suppress_amount':True, 'safe_to_publish_without_amount':True,
        'review_kind':'owner_tender_headline_claim_quarantine', 'price_facts':price_facts,
        'selected_amount_free_url':primary.item.url, 'claims':claims,
        'quarantined_amount_claims':quarantine, 'distinct_transaction_total_count':1,
        'representative_amount_free':True, 'representative_process_evidence':True}


def _tender_target_scale_amount_review(
    cluster: IssueCluster,
    price_facts: list[str],
) -> dict[str, Any] | None:
    """Separate a target-size adjective from evidenced tender consideration.

    '3조원대 임대주택업체' does not assert a 3조 purchase price or prove an
    enterprise valuation. Keep that qualifier in the audit only. A different
    direct tender price or an unidentified target remains a hard conflict.
    """
    event_id = history_event_id(cluster)
    if not event_id.startswith("event:ownership-transfer:"):
        return None
    target = event_id.removeprefix("event:ownership-transfer:")
    if _is_invalid_party(target) or "status:tender-offer" not in material_event_facts(cluster):
        return None
    claims = []
    candidates = []
    price_values = {parse_korean_won_amount(fact.removeprefix("price:")) for fact in price_facts}
    if None in price_values or len(price_values) < 2:
        return None
    for item in cluster.items:
        if item.item.origin == "dart":
            continue
        clock = _dual_clock_evidence(item.item.url, item.item.published_at)
        if item.item.origin in {"naver_news", "news_search"} and clock is not None:
            if (int(clock["gap_days"]) > _STALE_CLOCK_HARD_LIMIT_DAYS
                    or (_is_thebell_url(item.item.url) and int(clock["gap_days"]) > _STALE_REPUBLICATION_LIMIT_DAYS)):
                continue
        title = item.item.title
        headline_parties = explicit_transaction_company_keys(item)
        named_headline = target in {_normalize_party(party) for party in headline_parties}
        dense_snippet = _normalize_token(item.item.raw_snippet[:220])
        current_target_offer = bool(re.search(re.escape(target) + r".{0,18}공개매수", dense_snippet))
        if not named_headline and not current_target_offer:
            continue
        amounts = list(iter_korean_won_amounts(title))
        if (named_headline and not amounts and re.search(r"공개매수|인수전?\s*참여", title)
                and effective_story_role(item) in {ROLE_TRANSACTION, ROLE_STATUS_UPDATE}
                and not re.search(r"가능성|가정|인수설|매각설|효과|인수하면", title)):
            candidates.append(item)
        for amount in amounts:
            if amount.eok not in price_values:
                continue
            suffix = title[amount.end:]
            prefix = title[:amount.start]
            qualifier = bool(
                re.match(r"대\s*[^,.…]{0,24}(?:업체|기업|회사)\s*(?:인수|매각)", suffix)
                and not re.search(r"(?:인수가|매각가|대금|거래액|규모)\s*$", prefix)
                and current_target_offer
            )
            role = "target_scale_qualifier" if qualifier else "tender_consideration" if (
                named_headline and re.search(r"공개매수|인수전?", title)
            ) else "unresolved"
            unit = Decimal(10_000) if "조" in amount.raw and "억" not in amount.raw else Decimal(1)
            numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", amount.raw)
            decimals = len(numbers[-1].partition(".")[2]) if numbers else 0
            precision = unit * Decimal(10) ** -decimals
            claims.append({"value": amount.eok, "precision": precision, "role": role,
                           "source_url": item.item.url, "evidence": title})
    direct_values = {claim["value"] for claim in claims if claim["role"] == "tender_consideration"}
    scale_values = {claim["value"] for claim in claims if claim["role"] == "target_scale_qualifier"}
    if (len(direct_values) != 1 or not scale_values or not candidates
            or direct_values.intersection(scale_values)
            or direct_values | scale_values != price_values
            or any(claim["role"] == "unresolved" for claim in claims)):
        return None
    price = next(iter(direct_values))
    precision = min(claim["precision"] for claim in claims if claim["role"] == "tender_consideration")
    for item in cluster.items:
        for amount in iter_korean_won_amounts(item.item.raw_snippet):
            if amount.eok not in scale_values:
                continue
            before = item.item.raw_snippet[max(0, amount.start - 25):amount.start]
            after = item.item.raw_snippet[amount.end:amount.end + 30]
            if (re.search(r"(?:거래금액|인수대금|매각대금|매매대금|공개매수대금)\s*$", before)
                    or re.match(r"\s*(?:을|를|이|가)?\s*(?:투입|지급|지불)", after)
                    or re.match(r"\s*에\s*(?:인수|매수|취득)", after)):
                return None
    # The direct amount must also be supported by current tender proceeds in
    # a source, not just a conflicting pair of headline adjectives.
    direct_urls = {claim["source_url"] for claim in claims if claim["role"] == "tender_consideration"}
    amount_evidence = []
    for item in cluster.items:
        if item.item.url not in direct_urls:
            continue
        for amount in iter_korean_won_amounts(item.item.raw_snippet):
            after = item.item.raw_snippet[amount.end:amount.end + 28]
            before = item.item.raw_snippet[max(0, amount.start - 45):amount.start]
            if (re.search(r"투입|공개매수|인수\s*규모", before + after)
                    and min(price, amount.eok) > 0
                    and abs(price - amount.eok) <= precision / 2):
                amount_evidence.append({"source_url": item.item.url,
                                        "evidence": before + amount.raw + after})
    if not amount_evidence:
        return None
    primary = max(candidates, key=lambda item: (item.score, item.item.url))
    return {
        "suppress_amount": True, "safe_to_publish_without_amount": True,
        "review_kind": "tender_price_and_target_scale_qualifier",
        "price_facts": price_facts,
        "selected_amount_free_url": primary.item.url,
        "target": target,
        "claims": [{"role": claim["role"], "amount_eok": str(claim["value"]),
                    "source_url": claim["source_url"], "evidence": claim["evidence"]} for claim in claims],
        "tender_amount_evidence": amount_evidence,
        "representative_amount_free": True, "representative_process_evidence": True,
        "distinct_transaction_total_count": 1,
    }


def _coarse_headline_total_role_review(cluster: IssueCluster, price_facts: list[str]) -> dict[str, Any] | None:
    values = {fact: parse_korean_won_amount(fact.removeprefix("price:")) for fact in price_facts}
    if any(value is None for value in values.values()):
        return None
    for filing in cluster.items:
        metadata = filing.item.metadata
        if filing.item.origin != "dart" or "타법인주식및출자증권취득결정" not in filing.item.title:
            continue
        fields = metadata.get("transaction_material_fields") or {}
        roles = metadata.get("transaction_party_roles") or {}
        if not isinstance(fields, dict) or not isinstance(roles, dict):
            continue
        targets = roles.get("target") or [fields.get("target")]
        targets = [targets] if isinstance(targets, str) else targets
        if not isinstance(targets, list) or len(targets) != 1 or not targets[0]:
            continue
        buyer = canonical_company_name(re.split(r"\s+[-–—]\s+", filing.item.title, maxsplit=1)[0])
        target = canonical_company_name(str(targets[0]))
        for total in set(values.values()):
            evidence = _corroborated_coarse_headline_totals(
                cluster, buyer=buyer, target=target, total=total, precision=Decimal(1),
            )
            if not evidence or set(values.values()) - {total, *(Decimal(row["coarse_amount_eok"]) for row in evidence)}:
                continue
            candidates = []
            for item in cluster.items:
                if (item.item.origin == "dart" or not item.item.published_at or not filing.item.published_at
                        or abs((item.item.published_at.date() - filing.item.published_at.date()).days) > 3
                        or not {buyer, target}.issubset(explicit_transaction_company_keys(item))
                        or not any(amount.eok == total for amount in iter_korean_won_amounts(item.item.title))):
                    continue
                clock = _dual_clock_evidence(item.item.url, item.item.published_at)
                if clock and (int(clock["gap_days"]) > _STALE_CLOCK_HARD_LIMIT_DAYS
                              or (_is_thebell_url(item.item.url) and int(clock["gap_days"]) > _STALE_REPUBLICATION_LIMIT_DAYS)):
                    continue
                candidates.append(item)
            if not candidates:
                continue
            primary = max(candidates, key=lambda item: (item.score, item.item.url))
            return {"suppress_amount": False, "resolved_rounding": True,
                    "review_kind": "officially_corroborated_coarse_headline_total",
                    "selected_precise_url": primary.item.url,
                    "normalized_price_facts": [fact for fact, value in values.items() if value == total],
                    "coarse_headline_normalizations": evidence}
    return None


def _corroborated_coarse_headline_totals(
    cluster: IssueCluster, *, buyer: str, target: str, total: Decimal, precision: Decimal,
) -> list[dict[str, str]]:
    """Explain coarse headline rounding with the same article and official total.

    This is source-specific precision evidence, not a wider price tolerance.
    A precise competing headline/body, missing same-article support, different
    filing target, correction, or price-change claim prevents the explanation.
    """
    if _has_explicit_price_change([cluster]):
        return []
    official = []
    for item in cluster.items:
        metadata = item.item.metadata
        if (item.item.origin != "dart" or metadata.get("dart_detail_status") != "ok"
                or "타법인주식및출자증권취득결정" not in item.item.title):
            continue
        issuer = canonical_company_name(re.split(r"\s+[-–—]\s+", item.item.title, maxsplit=1)[0])
        fields = metadata.get("transaction_material_fields") or {}
        roles = metadata.get("transaction_party_roles") or {}
        if not isinstance(fields, dict) or not isinstance(roles, dict):
            continue
        targets = roles.get("target") or [fields.get("target")]
        targets = [targets] if isinstance(targets, str) else targets
        if (not isinstance(targets, list) or issuer != buyer
                or {canonical_company_name(str(name)) for name in targets if name} != {target}):
            continue
        if metadata.get("dart_is_correction"):
            return []
        raw = str(fields.get("transaction_amount") or metadata.get("transaction_value") or "").replace(",", "")
        if not re.fullmatch(r"\d+(?:\.\d+)?", raw):
            continue
        value = Decimal(raw) / Decimal(100_000_000)
        if value > 0:
            official.append((item, value))
    if not official or len({value for _, value in official}) != 1:
        return []
    filing, official_total = official[0]
    if abs(official_total - total) > precision / 2:
        return []

    def names_pair(text: str) -> bool:
        tokens = re.findall(r"[가-힣A-Za-z0-9&]+", text)
        keys = {canonical_company_name(token) for token in tokens}
        keys.update(canonical_company_name(re.sub(r"(?:은|는|이|가|의|을|를)$", "", token)) for token in tokens)
        return {buyer, target}.issubset(keys)

    explanations = []
    for item in cluster.items:
        if item.item.origin == "dart" or not names_pair(item.item.title):
            continue
        if (not item.item.published_at or not filing.item.published_at
                or abs((item.item.published_at.date() - filing.item.published_at.date()).days) > 3):
            continue
        for amount in iter_korean_won_amounts(item.item.title):
            # '1천억' reports a thousand-eok unit. '1000억원' states a precise
            # integer-eok amount and deliberately cannot use this exception.
            if not re.fullmatch(r"\d+\s*천\s*억\s*원?", amount.raw.strip()):
                continue
            unit = Decimal(1000)
            if (official_total / unit).quantize(Decimal(1), rounding=ROUND_HALF_UP) * unit != amount.eok:
                continue
            support = []
            for clause in re.split(r"(?<!\d)[.!?。|](?!\d)", item.item.raw_snippet):
                if not names_pair(clause) or re.search(r"과거|지난해|작년|당시|이전|앞서|가능성|가정|추정", clause):
                    continue
                for detail in iter_korean_won_amounts(clause):
                    if (detail.eok == total and abs(detail.eok - official_total) <= precision / 2
                            and re.match(r"\s*(?:에|을|를)?\s*(?:인수|취득)", clause[detail.end:])):
                        support.append(clause.strip())
            if not support:
                continue
            # Every occurrence of this conflicting value must be the same
            # coarse headline convention, never a precise competing claim.
            competing = any(
                observed.eok == amount.eok and (not in_title or not re.fullmatch(
                    r"\d+\s*천\s*억\s*원?", observed.raw.strip()))
                for member in cluster.items if member.item.origin != "dart"
                for in_title, text in ((True, member.item.title), (False, member.item.raw_snippet))
                for observed in iter_korean_won_amounts(text)
            )
            if not competing:
                explanations.append({"coarse_amount_eok": str(amount.eok), "precise_amount_eok": str(total),
                    "official_amount_eok": str(official_total), "headline_unit_eok": str(unit),
                    "source_url": item.item.url, "official_source_url": filing.item.url,
                    "same_article_evidence": support[0]})
    return explanations


def _composite_equity_amount_role_review(
    cluster: IssueCluster,
    price_facts: list[str],
) -> dict[str, Any] | None:
    """Verify an old-share purchase plus new equity without guessing a price.

    A control-change filing establishes buyer, target and old-share proceeds.
    Independent same-pair coverage must label both components and their total.
    Seller proceeds are accepted only for a named seller from that filing.
    Every conflicting price must resolve to one of those evidenced roles.
    """

    def compact(value: str) -> str:
        return re.sub(r"[^가-힣a-z0-9]", "", value.lower())

    anchors = []
    for item in cluster.items:
        metadata = item.item.metadata
        if (item.item.origin != "dart" or metadata.get("dart_detail_status") != "ok"
                or "최대주주변경을수반하는주식양수도계약체결" not in item.item.title):
            continue
        roles = metadata.get("transaction_party_roles", {})
        fields = metadata.get("transaction_material_fields", {})
        if not isinstance(roles, dict) or not isinstance(fields, dict):
            continue
        buyers = roles.get("buyer", [])
        buyers = [buyers] if isinstance(buyers, str) else buyers
        sellers = roles.get("seller", [])
        sellers = [sellers] if isinstance(sellers, str) else sellers
        if not isinstance(buyers, list) or len(buyers) != 1 or not isinstance(sellers, list):
            continue
        buyer = canonical_company_name(str(buyers[0]))
        target = canonical_company_name(re.split(r"\s+[-–—]\s+", item.item.title, maxsplit=1)[0])
        value = str(fields.get("transaction_amount", "")).replace(",", "").strip()
        if not buyer or not target or buyer == target or not re.fullmatch(r"\d+(?:\.\d+)?", value):
            continue
        try:
            contract_date = date.fromisoformat(str(fields.get("contract_date", "")))
        except ValueError:
            continue
        old_amount = Decimal(value) / Decimal(100_000_000)
        seller_names = {compact(re.split(r"\s*외\s*\d", str(name))[0]) for name in sellers} - {""}
        anchors.append((buyer, target, old_amount, seller_names, item.item.url, contract_date))
    if not anchors or len({(row[0], row[1], row[2], row[5]) for row in anchors}) != 1:
        return None
    buyer, target, official_old, sellers, filing_url, contract_date = anchors[0]
    parties = (compact(buyer), compact(target))
    # Precision belongs to the quoted evidence. Do not give all disputed
    # amounts a percentage tolerance just because they are in the same deal.
    amount_re = re.compile(
        r"(?<![\d,.])(?P<eok>\d[\d,]*(?:\.\d+)?)\s*억"
        r"(?:\s*(?P<man>\d[\d,]*(?:\.\d+)?)\s*만)?\s*원?"
        r"(?![\d]|\s*(?:달러|유로|엔|위안|파운드))"
    )
    claims: list[dict[str, Any]] = []
    candidates = []
    for item in cluster.items:
        if item.item.origin == "dart":
            continue
        if item.item.published_at is None or abs((item.item.published_at.date() - contract_date).days) > 3:
            continue
        clock = _dual_clock_evidence(item.item.url, item.item.published_at)
        if item.item.origin in {"naver_news", "news_search"} and clock is not None:
            gap = int(clock["gap_days"])
            if (gap > _STALE_CLOCK_HARD_LIMIT_DAYS
                    or (_is_thebell_url(item.item.url) and gap > _STALE_REPUBLICATION_LIMIT_DAYS)):
                # Replacing the representative must not bypass the same
                # publisher/search-clock checks applied to the original.
                continue
        title = item.item.title
        # A shared investor, a mention in a roundup or a different target is
        # not enough to attach a component to this transaction.
        title_tokens = {compact(token) for token in re.findall(r"[가-힣A-Za-z0-9&]+", title)}
        if not all(any(token == party or token in {party + suffix for suffix in ("가", "는", "은", "이", "의", "를", "을", "에")}
                       for token in title_tokens) for party in parties):
            continue
        snippet = item.item.raw_snippet
        clauses = re.split(r"(?<!\d)[.!?。|](?!\d)", snippet)
        combined = any(
            re.search(r"(?:이번\s*거래|인수|취득).{0,80}구주.{0,50}인수.{0,60}(?:유상증자|신주).{0,30}(?:참여|인수)", clause)
            or re.search(r"구주.{0,70}(?:유상증자|신주).{0,40}(?:합한|합계|총액)", clause)
            for clause in clauses
        )
        if (not list(amount_re.finditer(title)) and not list(iter_korean_won_amounts(title))
                and not re.search(r"\d[\d,.]*\s*(?:달러|유로|파운드|엔|위안)", title)
                and _TRANSACTION_ACTION_RE.search(title)
                and effective_story_role(item) in {ROLE_TRANSACTION, ROLE_STATUS_UPDATE}
                and not re.search(r"가능성|가정|인수설|매각설|실적|효과|인수하면", title)):
            candidates.append(item)
        for is_title, text in ((True, title), (False, snippet)):
            for match in amount_re.finditer(text):
                value = Decimal(match.group("eok").replace(",", ""))
                last_number = match.group("eok").replace(",", "")
                unit = Decimal(1)
                if match.group("man"):
                    last_number = match.group("man").replace(",", "")
                    value += Decimal(last_number) / Decimal(10_000)
                    unit = Decimal("0.0001")
                precision = unit * (Decimal(10) ** Decimal(-len(last_number.partition(".")[2])))
                before = text[max(0, match.start() - 90):match.start()]
                after = text[match.end():match.end() + 35]
                role = ""
                if is_title and combined and re.search(r"인수|취득|확보", title):
                    role = "combined_equity_total"
                elif re.search(r"구주.{0,65}$", before) and re.match(r"\s*(?:에|를|을)?\s*인수", after):
                    role = "old_share_consideration"
                elif re.search(r"신주\s*인수대금\s*$", before):
                    role = "new_equity_subscription"
                elif (any(name in compact(before) for name in sellers)
                      and re.search(r"매도인|보유|매각", before)
                      and re.match(r"\s*(?:에|을|를)?\s*(?:매각|양도)", after)):
                    role = "seller_proceeds"
                if role:
                    claims.append({"role": role, "value": value, "precision": precision,
                                   "source_url": item.item.url,
                                   "evidence": text[max(0, match.start() - 90):match.end() + 35]})
    grouped = {role: [claim for claim in claims if claim["role"] == role] for role in
               ("combined_equity_total", "old_share_consideration", "new_equity_subscription", "seller_proceeds")}
    totals, old, new = (grouped[role] for role in
                        ("combined_equity_total", "old_share_consideration", "new_equity_subscription"))
    if not totals or not old or not new or not candidates:
        return None
    if any(claim["value"] <= 0 for claim in claims):
        return None

    def same(left, right):
        return abs(left["value"] - right["value"]) <= max(left["precision"], right["precision"]) / 2

    if any(not same(rows[0], claim) for rows in (totals, old, new) for claim in rows[1:]):
        return None
    if any(abs(claim["value"] - official_old) > claim["precision"] / 2 for claim in old):
        return None
    if abs(totals[0]["value"] - old[0]["value"] - new[0]["value"]) > sum(
            claim["precision"] for claim in (totals[0], old[0], new[0])) / 2:
        return None
    if any(not Decimal(0) < claim["value"] < official_old for claim in grouped["seller_proceeds"]):
        return None
    for fact in price_facts:
        value = parse_korean_won_amount(fact.removeprefix("price:"))
        if value is None:
            return None
        # The event fact may be rounded to whole 억 while its source says
        # 억+만원. Reconcile only within that explicit unit of precision.
        raw = fact.removeprefix("price:")
        precision = Decimal(1) if re.fullmatch(r"[\d,]+억(?:원)?", raw) else Decimal("0.0001")
        if not any(same({"value": value, "precision": precision}, claim) for claim in claims):
            return None
    primary = max(candidates, key=lambda item: (item.score, item.item.url))
    return {
        "suppress_amount": True,
        "safe_to_publish_without_amount": True,
        "review_kind": "evidenced_composite_equity_purchase",
        "price_facts": price_facts,
        "selected_amount_free_url": primary.item.url,
        "buyer": buyer, "target": target, "control_filing_url": filing_url,
        "claims": [{"role": claim["role"], "amount_eok": str(claim["value"]),
                    "precision_eok": str(claim["precision"]), "source_url": claim["source_url"],
                    "evidence": claim["evidence"]} for claim in claims],
        "representative_amount_free": True,
        "representative_process_evidence": True,
        "distinct_transaction_total_count": 1,
    }


def _price_facts_are_compatible(
    left: str,
    right: str,
    *,
    clusters: list[IssueCluster],
) -> bool:
    if _verified_unit_price_and_total(left, right, clusters):
        return True
    if price_facts_are_currency_equivalent(left, right):
        return True
    left_won = parse_korean_won_amount(left.removeprefix("price:"))
    right_won = parse_korean_won_amount(right.removeprefix("price:"))
    if left_won is None or right_won is None or min(left_won, right_won) <= 0:
        return False
    if korean_won_amounts_compatible([left_won, right_won]):
        return True
    # Korean publishers frequently round a large foreign-currency price to the
    # nearest trillion won.  Keep this tolerance deliberately narrow: ordinary
    # domestic KRW prices that differ by 10-15% are potentially material deal
    # changes, not harmless FX conversions.
    return (
        # ``parse_korean_won_amount`` returns values in units of 억원, so
        # 10,000 means one trillion won.
        min(left_won, right_won) >= 10_000
        and max(left_won, right_won) / min(left_won, right_won) <= 1.15
        and _has_explicit_foreign_currency_price_context(clusters)
    )


def _verified_unit_price_and_total(left: str, right: str, clusters: list[IssueCluster]) -> bool:
    """A documented per-ADS tender price and filing total have different units.

    They are compatible assertions, never equivalent prices. Two per-unit
    claims or competing totals still use the ordinary conflict checks.
    """
    for unit_fact, total_fact in ((left, right), (right, left)):
        units = list(iter_foreign_currency_amounts(unit_fact.removeprefix("price:")))
        total = parse_korean_won_amount(total_fact.removeprefix("price:"))
        if len(units) != 1 or total is None:
            continue
        unit = units[0]
        for cluster in clusters:
            unit_items = [item for item in cluster.items if item.item.origin != "dart" and any(
                c["role"] == "price_per_share" and c["currency"] == unit.currency
                and Decimal(c["value"]) == unit.value
                for text in (item.item.title, item.item.raw_snippet) for c in amount_role_claims(text))]
            if not unit_items:
                continue
            for item in cluster.items:
                meta = item.item.metadata
                fields = meta.get("transaction_material_fields") or {}
                if (item.item.origin != "dart" or meta.get("dart_detail_status") != "ok"
                        or not isinstance(fields, dict) or not fields.get("target")
                        or (_is_invalid_party(str(fields["target"]))
                            and _normalize_token(str(fields["target"])) not in _authoritative_dart_legal_names(cluster))):
                    continue
                issuer = canonical_company_name(item.item.title.split(" - ", 1)[0])
                target = canonical_company_name(re.sub(r"\([^()]*\)", "", str(fields["target"])))
                def named_ads_target(news):
                    for clause in re.split(r"[|\n]|(?<!\d)[.!?](?!\d)", news.item.raw_snippet):
                        if re.search(r"지난해|작년|과거|당시|별개|별도\s*거래", clause):
                            continue
                        if re.search(re.escape(target) + r"(?:\([^()]*\))?(?:의)?\s*(?:미국예탁증서\s*\(ADS\)|ADS)"
                                     r".{0,55}(?:전량|매수|취득|인수)", clause, re.I):
                            return True
                    return False
                if not any(issuer and target and issuer != target
                           and (target in explicit_transaction_company_keys(news) or re.search(
                               r"[,，]\s*['‘\"“]?" + re.escape(target) + r"['’\"”]?\s+(?:ADS당|주당|1\s*주당)", news.item.title, re.I)
                                or named_ads_target(news))
                           and re.match(r"^\s*(?:\[[^]]*\]\s*)*" + re.escape(issuer) + r"\s*(?:은|는|이|가|[,，])", news.item.title, re.I)
                           for news in unit_items):
                    continue
                raw = str(fields.get("transaction_amount") or "").replace(",", "")
                if re.fullmatch(r"\d+(?:\.\d+)?", raw) and korean_won_amounts_compatible([Decimal(raw) / 100_000_000, total]):
                    return True
    return False


def _has_explicit_foreign_currency_price_context(
    clusters: list[IssueCluster],
) -> bool:
    has_foreign_transaction = any(
        effective_geography(item)
        in {"foreign", "inbound", "outbound", "cross_border"}
        for cluster in clusters
        for item in cluster.items
    )
    if not has_foreign_transaction:
        return False
    text = " ".join(_cluster_text(cluster) for cluster in clusters)
    return bool(
        re.search(
            r"(?:\d[\d,.]*\s*(?:억|만)?\s*(?:미\s*)?"
            r"(?:달러|유로|엔|파운드|위안)|"
            r"(?:USD|EUR|JPY|GBP|CNY)\s*\d[\d,.]*)",
            text,
            flags=re.IGNORECASE,
        )
    )


def _has_conflicting_current_status(facts: set[str]) -> bool:
    terminal = facts.intersection({"status:completed", "status:failed"})
    if len(terminal) > 1:
        return True
    if "status:denied" in facts and facts.intersection(
        {"status:contract", "status:completed", "status:preferred-bidder"}
    ):
        return True
    return False


def _duplicate_group_fact_conflicts(
    facts: set[str],
    *,
    clusters: list[IssueCluster],
) -> set[str]:
    """Return conflicts that become visible only after split IDs are joined."""

    conflicts: set[str] = set()
    round_facts = {fact for fact in facts if fact.startswith("round:")}
    if len(round_facts) > 1:
        conflicts.add("conflicting_rounds")
    price_facts = sorted(fact for fact in facts if fact.startswith("price:"))
    if _has_conflicting_price_facts(
        price_facts,
        clusters=clusters,
    ) and not _has_explicit_price_change(clusters):
        conflicts.add("conflicting_transaction_amounts")
    if _has_conflicting_current_status(facts):
        conflicts.add("conflicting_current_status")
    return conflicts


def _has_explicit_price_change(clusters: list[IssueCluster]) -> bool:
    amount_term = r"(?:거래금액|인수가|매각가|매매가|가격|대금|인수대금|매각대금)"
    change_term = r"(?:변경|정정|조정|증액|감액|상향|하향)"
    # A closing schedule changing in one sentence does not establish a price
    # change merely because the next sentence mentions acquisition proceeds.
    return any(
        re.search(
            rf"{amount_term}.{{0,24}}{change_term}|{change_term}.{{0,24}}{amount_term}",
            clause,
            flags=re.IGNORECASE,
        )
        for cluster in clusters for item in cluster.items
        for text in (item.item.title, item.item.raw_snippet)
        for clause in re.split(r"(?<!\d)[.!?。|](?!\d)", text)
    )


def _dual_clock_evidence(url: str, published_at: datetime | None) -> dict[str, Any] | None:
    url_date = safe_article_url_date(url)
    if url_date is None or published_at is None:
        return None
    localized = (
        published_at.replace(tzinfo=timezone.utc).astimezone(KST)
        if published_at.tzinfo is None
        else published_at.astimezone(KST)
    )
    published_date = localized.date()
    gap_days = (published_date - url_date).days
    return {
        "published_date": published_date.isoformat(),
        "url_date": url_date.isoformat(),
        "gap_days": gap_days,
        "hard_limit_days": _STALE_CLOCK_HARD_LIMIT_DAYS,
        "republication_limit_days": _STALE_REPUBLICATION_LIMIT_DAYS,
    }


def _is_thebell_url(url: str) -> bool:
    try:
        hostname = (urlsplit(url).hostname or "").casefold()
    except ValueError:
        return False
    return hostname == "thebell.co.kr" or hostname.endswith(".thebell.co.kr")


def safe_article_url_date(url: str) -> date | None:
    """Extract only publisher date fields, never opaque numeric article IDs."""

    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    query = parse_qs(parsed.query)
    # Hankyung's dated article keys include a trailing desk letter. Scope this
    # format to its publisher so opaque alphanumeric IDs elsewhere stay opaque.
    if (parsed.hostname or "").lower() in {"hankyung.com", "www.hankyung.com"}:
        match = re.fullmatch(r"/article/(20\d{6})\d{4}[a-z]?", parsed.path, re.I)
        if match and (value := _parse_yyyymmdd(match.group(1))):
            return value
    date_query_keys = [
        "newskey",
        "news_key",
        "article_date",
        "date",
        "published",
        "ud",
    ]
    if (parsed.hostname or "").lower().endswith("thebell.co.kr"):
        # The Bell embeds its editorial drafting date at the start of ``key``.
        # Treating arbitrary publisher ``key`` values as dates would mistake
        # opaque numeric IDs elsewhere for publication clocks.
        date_query_keys.append("key")
    for key in date_query_keys:
        for raw in query.get(key, []):
            match = re.match(r"(?P<date>20\d{6})", str(raw))
            if match and (value := _parse_yyyymmdd(match.group("date"))):
                return value
    # Hierarchical dates and long publisher keys can carry a real date.  An
    # eight-digit opaque article number (for example ``/article/20080508``)
    # must not be treated as a 2008 publication date; the plausibility check
    # in ``_parse_yyyymmdd`` rejects such legacy-looking numeric IDs.
    path_patterns = (
        r"/(20\d{2})/(0[1-9]|1[0-2])/([0-2]\d|3[01])(?:/|$)",
        r"/(?:article|view)/(20\d{6})\d*(?:[/?&_.-]|$)",
        r"/(20\d{6})\d{6,}(?:[/?&_.-]|$)",
    )
    for pattern in path_patterns:
        match = re.search(pattern, parsed.path, flags=re.IGNORECASE)
        if not match:
            continue
        if len(match.groups()) == 3:
            raw = "".join(match.groups())
        else:
            raw = match.group(1)
        if value := _parse_yyyymmdd(raw):
            return value
    return None


def _parse_yyyymmdd(value: str) -> date | None:
    try:
        parsed = datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None
    if parsed.year < 2020 or parsed.year > date.today().year + 1:
        return None
    return parsed


def _duplicate_keep_score(
    cluster: IssueCluster,
    event_id: str,
    reason_codes: set[str],
) -> tuple[int, int, float, str]:
    score = 0
    section = display_cluster_section(cluster)
    if not event_id.startswith("event:article:"):
        score += 4
    if section == REGULATORY_GOVERNANCE_SECTION and _policy_topic(_cluster_text(cluster)):
        score += 4
    if any(item.item.origin == "dart" for item in cluster.items):
        score += 2
    score -= 5 * len(reason_codes)
    confidence = max((item.score for item in cluster.items), default=0)
    published = max(
        (
            item.item.published_at.timestamp()
            for item in cluster.items
            if item.item.published_at is not None
        ),
        default=0.0,
    )
    return score, confidence, published, event_id


def _review_confidence(reason_codes: Iterable[str]) -> str:
    codes = set(reason_codes)
    high = {
        "semantic_duplicate",
        "policy_in_mna_section",
        "dart_schema_party",
        "conflicting_rounds",
        "conflicting_transaction_amounts",
        "conflicting_funding_amounts",
        "conflicting_current_status",
        "stale_dual_clock_conflict",
        "acquisition_financing_not_transaction",
        "single_property_not_corporate_mna",
        "dart_asset_transfer_without_control_evidence",
    }
    return "high" if codes.intersection(high) else "medium"


def _cluster_text(cluster: IssueCluster) -> str:
    return " ".join(
        f"{item.item.title} {item.item.raw_snippet}" for item in cluster.items
    )


def _cluster_title_text(cluster: IssueCluster) -> str:
    return " ".join(item.item.title for item in cluster.items)


def _normalize_token(value: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", "", str(value).lower())
