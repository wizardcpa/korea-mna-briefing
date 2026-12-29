from __future__ import annotations

from newsclipper.package_followups import group_reported_packages
from newsclipper.sale_packages import fold_sale_packages
from newsclipper.subsidiary_closing import fold_subsidiary_closings

from newsclipper.tender_results import bind_tender_results
from newsclipper.tender_refiling import bind_renewed_tenders
from newsclipper.editorial_updates import bind_corrected_payment_schedules, bind_superseded_loi_questions
from newsclipper.termination_evidence import bind_termination_evidence
from newsclipper.share_exchange import bind_share_exchange_updates

import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from newsclipper.amounts import NON_CONSIDERATION_ROLES, financing_or_valuation_role, iter_korean_won_amounts
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries, load_sources
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.delivery_audit import delivery_pair_audit
from newsclipper.event_model_v2 import (
    ArticleObservation,
    ClaimKind,
    DealEventCandidate,
    EditorialDisposition,
    EditorialDecision,
    EmbeddedEvidenceProvenanceError,
    GENERATION_REQUIRED_EVENT_KINDS,
    PUBLISHABLE_EVENT_KINDS,
)
from newsclipper.event_history import bind_merger_completions, evaluate_event_history, history_event_id, load_event_ledger
from newsclipper.history_context import restore_verified_contexts
from newsclipper.corporate_funding_review import bind_corporate_equity_reviews
from newsclipper.reported_milestones import bind_prior_public_completions
from newsclipper.geography_evidence import enrich_unknown_geographies, transaction_asset_location
from newsclipper.event_semantics import (
    has_non_transaction_amount_context,
    is_fund_closing_context,
)
from newsclipper.issues import (
    ENTITY_REGISTRY,
    IssueCluster,
    canonical_company_name,
    explicit_transaction_company_keys,
    issue_debug,
)
from newsclipper.item_quality import representative_quality, representative_sort_key
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.preflight import coalesce_history_event_clusters, run_daily_preflight
from newsclipper.quality_gate import (
    QualityGateResult,
    location_review_only,
    review_queue_payload,
    run_pre_send_quality_gate,
    safe_article_url_date,
)
from newsclipper.renderers import (
    MA_DOMESTIC_SECTION,
    TELEGRAM_MA_SECTIONS,
    display_cluster_section,
    filter_telegram_delivery_clusters,
    public_cluster_section,
    public_cluster_geography,
    select_telegram_delivery_event_ids,
    write_outputs,
)
from newsclipper.sample_data import sample_items
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from newsclipper.sources.dart import DartClient
from newsclipper.sources.direct import DirectSourceClient
from newsclipper.sources.naver import NaverNewsClient
from newsclipper.sources.title_recovery import recover_article_titles, _looks_truncated
from newsclipper.taxonomy import (
    EVENT_MNA,
    EVENT_MINORITY_EQUITY,
    effective_event_type,
    effective_story_role,
    is_material_governance_analysis,
    is_named_business_transfer_transaction,
)


KST = timezone(timedelta(hours=9))
GOVERNANCE_ANALYSIS_RECOVERY_HOURS = 72
COLLECTION_LOOKBACK_OVERLAP_MINUTES = 20

_CANONICAL_TITLE_ACTION_RE = re.compile(
    r"(?:경영권|최대주주|지분|주식|사업(?:부문|부)?|영업부문)?\s*"
    r"(?:인수|매각|합병|양수|양도)",
    flags=re.IGNORECASE,
)
_CANONICAL_TITLE_MILESTONE_RE = re.compile(
    r"(?:우선협상대상자|우협).{0,8}(?:선정|낙점)|"
    r"(?:본계약|spa|주식양수도계약|인수계약|매매계약).{0,6}(?:체결|서명)|"
    r"(?:인수|매각|합병).{0,6}(?:완료|종결|결정)|"
    r"(?:본입찰|예비입찰|실사)\s*(?:실시|착수|마감|참여)|"
    r"공개매수\s*(?:개시|결정|신고)",
    flags=re.IGNORECASE,
)
_CANONICAL_TITLE_SPECULATIVE_MILESTONE_TAIL_RE = re.compile(
    r"^\s*(?:가능(?:성|할까)?|될까|전망|관측|예상|[?？])",
    flags=re.IGNORECASE,
)
_GENERIC_TRANSACTION_PARTY_WORDS = {
    "기업",
    "기업들",
    "업체",
    "회사",
    "자회사",
    "계열사",
    "법인",
    "그룹",
    "금융권",
    "업계",
    "시장",
    "국내",
    "해외",
    "글로벌",
    "미래",
    "성장동력",
    "신사업",
    "사업",
    "사업부",
    "사업부문",
    "영업부문",
    "포트폴리오",
    "브랜드",
    "경영권",
    "지분",
    "주식",
}


def run_pipeline(
    mode: str,
    out_dir: str | Path,
    since_hours: int = 24,
    max_per_query: int = 100,
    event_ledger_path: str | Path | None = None,
    geography_cache_path: str | Path | None = None,
    *,
    morning_review=None,
) -> tuple[Briefing, dict[str, Path]]:
    phase_started = time.perf_counter()
    phase_timings: dict[str, float] = {}

    def record_phase(name: str) -> None:
        nonlocal phase_started
        finished = time.perf_counter()
        phase_timings[name] = round(finished - phase_started, 3)
        phase_started = finished
        print(f"pipeline_phase {name} seconds={phase_timings[name]}", flush=True)

    queries = load_queries()
    sources = load_sources()
    collection_started_at = datetime.now(timezone.utc)

    source_statuses: dict[str, dict] = {"processing_seconds": phase_timings}
    if mode == "sample":
        raw_items = sample_items()
    elif mode == "live":
        raw_items = collect_live_items(queries, sources, since_hours=since_hours, max_per_query=max_per_query, source_statuses=source_statuses)
    else:
        raise ValueError("mode must be 'sample' or 'live'")
    # Preserve collector input before canonical coalescing and classification
    # mutate snippets/provenance. Contains public source data, never settings.
    collection_input = [
        {"title": item.title, "url": item.url, "source": item.source,
         "published_at": item.published_at.isoformat() if item.published_at else None,
         "raw_snippet": item.raw_snippet, "origin": item.origin,
         "metadata": deepcopy(item.metadata)}
        for item in raw_items if item.origin != "system_error"
    ]

    # Record the actual collection completion separately from the conservative
    # public coverage watermark used by the briefing header.
    collection_completed_at = datetime.now(timezone.utc)
    record_phase("collection")
    # A sequential catch-up pass cannot promise coverage through its final
    # query's completion for queries that ran first.  Use the pass start as a
    # conservative public watermark; all catch-up queries begin at or after
    # the configured 08:10 KST publication/indexing buffer.
    collection_cutoff_at = _collection_watermark(
        source_statuses,
        fallback=collection_completed_at,
    )
    _attach_collection_provenance(raw_items)
    # Anchor the lower edge to the start of collection.  A catch-up pass can
    # extend the upper edge by a few minutes; moving the lower edge with it
    # would silently discard otherwise valid articles from the beginning of
    # the requested lookback window.
    cutoff = _collection_lookback_cutoff(collection_started_at, since_hours)
    source_statuses["collection_window"] = {
        "requested_lookback_hours": since_hours,
        "overlap_minutes": COLLECTION_LOOKBACK_OVERLAP_MINUTES,
        "lower_bound": cutoff.isoformat(),
    }
    standard_recent_items = [
        item for item in raw_items if _is_recent_item(item, cutoff)
    ]
    standard_recent_ids = {id(item) for item in standard_recent_items}
    governance_recovery_cutoff = collection_started_at - timedelta(
        hours=max(since_hours, GOVERNANCE_ANALYSIS_RECOVERY_HOURS)
    )
    governance_recovery_items = [
        item
        for item in raw_items
        if id(item) not in standard_recent_ids
        and _is_governance_analysis_recovery_item(
            item,
            governance_recovery_cutoff,
        )
    ]
    for item in governance_recovery_items:
        item.metadata["lookback_recovery"] = "governance_analysis"
    recent_items = standard_recent_items + governance_recovery_items
    # Keep the raw collection snapshot unchanged. Recover only verifiable
    # publisher titles before classification, so a missing final word such as
    # "우려" cannot turn a risk into a completed transaction. Offline replays
    # can still use a complete same-URL observation without network access.
    # Spend the bounded publisher-read budget on likely briefing candidates
    # first. Hundreds of unrelated search results previously consumed it
    # before a selected article's clipped headline could be restored. This is
    # only a fetch priority: classify every item again after title recovery.
    title_priority_urls: set[str] = set()
    if mode == "live":
        title_candidates, _ = _coalesce_recent_canonical_items(recent_items)
        for candidate in title_candidates:
            if not _looks_truncated(candidate.title):
                continue
            preliminary = classify_item(candidate, queries)
            if is_relevant(candidate, preliminary):
                title_priority_urls.add(candidate.url)
    source_statuses["title_recovery"] = recover_article_titles(
        recent_items, evidence_items=raw_items, allow_network=mode == "live", priority_urls=title_priority_urls,
    )
    record_phase("title_recovery")
    # Search providers can return the same canonical article once per query,
    # with slightly different titles or snippets.  Merge that evidence before
    # classification so a URL cannot be both relevant and irrelevant merely
    # because one query exposed a stronger snippet than another.
    classification_items, canonical_merge_diagnostics = (
        _coalesce_recent_canonical_items(recent_items)
    )
    previous_events = load_event_ledger(event_ledger_path)["events"] if event_ledger_path is not None else {}
    bind_merger_completions(classification_items, previous_events, collection_cutoff_at)
    bind_renewed_tenders(classification_items, previous_events, collection_cutoff_at)
    bind_corrected_payment_schedules(classification_items)
    bind_share_exchange_updates(classification_items)
    bind_tender_results(classification_items)
    bind_superseded_loi_questions(classification_items)
    bind_corporate_equity_reviews(classification_items)
    bind_prior_public_completions(classification_items, cutoff, previous_events)
    classified = [classify_item(item, queries) for item in classification_items]
    relevant_candidates = [
        item for item in classified if is_relevant(item.item, item)
    ]
    relevant_candidates.sort(key=lambda value: (value.score, value.item.published_at or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    record_phase("classification")
    # Country evidence is separate from transaction identity and delivery
    # history. Resolve only eligible, geographically incomplete candidates;
    # sample/replay mode can use saved evidence but never fetch article pages.
    geography_before = {
        id(item.item): deepcopy(item.item.metadata.get("geography_evidence"))
        for item in relevant_candidates
    }
    source_statuses["geography_enrichment"] = enrich_unknown_geographies(
        relevant_candidates,
        evidence_items=classified,
        as_of=collection_completed_at.astimezone(KST),
        allow_network=mode == "live",
        cache_path=geography_cache_path if mode == "live" else None,
    )
    classified = [
        classify_item(item.item, queries)
        if id(item.item) in geography_before
        and geography_before[id(item.item)] != item.item.metadata.get("geography_evidence")
        else item
        for item in classified
    ]
    item_exclusions: dict[int, str] = {}
    relevant_candidates = [
        item for item in classified if is_relevant(item.item, item, exclusion_reasons=item_exclusions)
    ]
    relevant_candidates.sort(key=lambda value: (value.score, value.item.published_at or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    record_phase("geography")
    preflight = run_daily_preflight(relevant_candidates)
    relevant = preflight.items
    delivery_clusters, supporting_dart_merges = (
        _merge_same_company_merger_dart_clusters(preflight.clusters)
    )
    delivery_clusters, supporting_dart_equity_merges = (
        _merge_same_company_equity_dart_clusters(delivery_clusters)
    )
    delivery_clusters = fold_sale_packages(delivery_clusters)
    delivery_clusters = fold_subsidiary_closings(delivery_clusters)
    delivery_clusters = group_reported_packages(delivery_clusters, classification_items)
    bind_termination_evidence(delivery_clusters, collection_cutoff_at)
    preflight_diagnostics = dict(preflight.diagnostics)
    relevant_canonical_urls = {
        canonical_article_url_key(item.item.url) for item in relevant_candidates
    }
    relevant_merge_groups = [
        group
        for group in canonical_merge_diagnostics["duplicate_groups"]
        if group["canonical_url"] in relevant_canonical_urls
    ]
    # Preserve the established preflight duplicate metric even though those
    # duplicates are now removed safely before classification.
    preflight_diagnostics["canonical_url_duplicates_collapsed"] = int(
        preflight_diagnostics.get("canonical_url_duplicates_collapsed", 0)
    ) + sum(int(group["duplicates_collapsed"]) for group in relevant_merge_groups)
    preflight_diagnostics["canonical_url_duplicate_groups"] = (
        relevant_merge_groups
        + list(preflight_diagnostics.get("canonical_url_duplicate_groups", []))
    )
    preflight_diagnostics[
        "preclassification_canonical_url_duplicates_collapsed"
    ] = int(canonical_merge_diagnostics["duplicates_collapsed"])
    preflight_diagnostics["supporting_dart_cards_merged"] = (
        supporting_dart_merges
    )
    preflight_diagnostics["supporting_dart_equity_cards_merged"] = (
        supporting_dart_equity_merges
    )
    preflight_diagnostics["delivery_card_count"] = len(delivery_clusters)
    preflight_diagnostics["delivery_candidate_section_counts"] = (
        _cluster_section_counts(delivery_clusters)
    )
    if event_ledger_path is not None:
        restore_verified_contexts(
            delivery_clusters, previous_events,
            collection_cutoff_at, history_event_id,
        )
    prepare_target_markets(delivery_clusters, collection_cutoff_at.astimezone(KST).date())
    policy_exclusions: dict[int, str] = {}
    telegram_delivery_clusters = filter_telegram_delivery_clusters(
        delivery_clusters,
        retain_unresolved_for_review=True,
        exclusion_reasons=policy_exclusions,
    )
    preflight_diagnostics["telegram_eligible_card_count"] = len(
        telegram_delivery_clusters
    )
    preflight_diagnostics["telegram_policy_excluded_count"] = (
        len(delivery_clusters) - len(telegram_delivery_clusters)
    )
    source_statuses["preflight"] = preflight_diagnostics
    record_phase("preflight")

    display_event_ids: list[str] | None = None
    history_candidate_ids: list[str] | None = None
    event_statuses: dict[str, str] = {}
    event_facts: dict[str, list[str]] = {}
    event_fact_deltas: dict[str, list[str]] = {}
    # The public digest has one section card per event, without a repeated
    # highlights block or preferential selection from that old shortlist.
    top_count = 0
    if event_ledger_path is not None:
        history_candidate_ids, event_statuses, event_facts = evaluate_event_history(
            relevant,
            event_ledger_path,
            clusters=telegram_delivery_clusters,
            fact_deltas=event_fact_deltas,
            as_of=collection_cutoff_at,
        )
        preflight_diagnostics["telegram_history_candidate_count"] = len(
            history_candidate_ids
        )
    record_phase("history")

    # Semantic safety is applied after history has identified new/updated
    # candidates but before section and total caps.  This ordering lets a safe
    # lower-ranked card backfill a quarantined high-ranked card instead of
    # producing an artificially sparse briefing.
    quality_candidate_ids = (
        list(history_candidate_ids)
        if history_candidate_ids is not None
        else list(
            dict.fromkeys(
                history_event_id(cluster)
                for cluster in telegram_delivery_clusters
            )
        )
    )
    quality_gate_result = run_pre_send_quality_gate(
        telegram_delivery_clusters,
        selected_event_ids=quality_candidate_ids,
        event_facts=event_facts,
        as_of=collection_cutoff_at,
        window_start=cutoff,
    )
    quality_public_ids = set(quality_gate_result.public_event_ids)
    quality_public_clusters = [
        cluster
        for cluster in telegram_delivery_clusters
        if history_event_id(cluster) in quality_public_ids
    ]
    # Revisit a candidate's acquired business after the quality and history
    # checks, while other same-deal articles and filings are still available.
    # Use the result before the final foreign-deal policy and ranking pass.
    market_candidates = [cluster for cluster in quality_public_clusters
                         if public_cluster_section(cluster) in TELEGRAM_MA_SECTIONS
                         or effective_event_type(cluster.representative) == EVENT_MINORITY_EQUITY]
    # The same bounded lookup can supply missing evidence for watched stories.
    # Keep them quarantined pending a separate editorial and local recheck.
    pending_location = {e.event_id for e in quality_gate_result.review_entries
                        if location_review_only(e.reason_codes) and not e.duplicate_of}
    market_candidates.extend(c for c in telegram_delivery_clusters if history_event_id(c) in pending_location)
    # The listed-issuer directory changes slowly and is cached beside the
    # country evidence under its own weekly freshness rule.
    listed_directory_path = (
        Path(geography_cache_path).with_name("dart-listed-v1.json")
        if mode == "live" and geography_cache_path else None
    )
    source_statuses["target_market_recheck"] = recheck_publication_target_markets(
        market_candidates, classified, as_of=collection_cutoff_at,
        allow_network=mode == "live", cache_path=geography_cache_path if mode == "live" else None,
        listed_directory_path=listed_directory_path,
    )
    provisional_top_items = _select_top_items(
        relevant,
        top_count,
        clusters=quality_public_clusters,
    )
    selection_diagnostics: dict[str, object] = {}
    display_event_ids = select_telegram_delivery_event_ids(
        telegram_delivery_clusters,
        top_items=provisional_top_items,
        display_event_ids=quality_gate_result.public_event_ids,
        event_statuses=event_statuses,
        event_fact_deltas=event_fact_deltas,
        selection_diagnostics=selection_diagnostics,
    )
    source_statuses["selection"] = selection_diagnostics
    visible = set(display_event_ids)
    top_clusters = [
        cluster
        for cluster in quality_public_clusters
        if history_event_id(cluster) in visible
    ]
    preflight_diagnostics["quality_gate_candidate_count"] = len(
        quality_candidate_ids
    )
    preflight_diagnostics["quality_gate_review_count"] = len(
        quality_gate_result.review_entries
    )
    quality_reason_counts: dict[str, int] = {}
    for entry in quality_gate_result.review_entries:
        for reason_code in entry.reason_codes:
            quality_reason_counts[reason_code] = (
                quality_reason_counts.get(reason_code, 0) + 1
            )
    preflight_diagnostics["quality_gate_reason_counts"] = dict(
        sorted(quality_reason_counts.items())
    )
    preflight_diagnostics["quality_gate_public_count"] = len(
        quality_gate_result.public_event_ids
    )
    preflight_diagnostics["quality_public_section_counts"] = (
        _cluster_section_counts(quality_public_clusters)
    )
    preflight_diagnostics["quality_gate_semantic_duplicate_group_count"] = len(
        quality_gate_result.duplicate_groups
    )
    preflight_diagnostics["telegram_delivery_selected_count"] = len(
        display_event_ids
    )
    selected_ids = set(display_event_ids)
    preflight_diagnostics["telegram_selected_section_counts"] = (
        _cluster_section_counts(
            [
                cluster
                for cluster in quality_public_clusters
                if history_event_id(cluster) in selected_ids
            ]
        )
    )
    preflight_diagnostics["telegram_section_policy_excluded_count"] = (
        sum(
            row.get("reason") in {"section_cap", "total_cap", "overseas_cap"}
            for row in selection_diagnostics.get("excluded_events", [])
        )
    )
    preflight_diagnostics["telegram_post_quality_visibility_excluded_count"] = sum(
        row.get("reason") not in {"section_cap", "total_cap", "overseas_cap"}
        for row in selection_diagnostics.get("excluded_events", [])
    )

    record_phase("quality_and_selection")
    generated_at = datetime.now(timezone.utc)
    event_model_v2_shadow, event_model_v2_shadow_path = (
        _write_event_model_v2_shadow_fail_open(
            delivery_clusters,
            generated_at=generated_at,
            out_dir=Path(out_dir),
        )
    )
    event_model_v2_source_status = {
        "status": event_model_v2_shadow.get("status", "error"),
        "coverage_status": event_model_v2_shadow.get(
            "coverage_status",
            "unavailable",
        ),
        "artifact_written": bool(
            event_model_v2_shadow.get("artifact_written")
        ),
        **event_model_v2_shadow["counts"],
    }
    shadow_error = event_model_v2_shadow.get(
        "artifact_error",
        event_model_v2_shadow.get("error"),
    )
    if isinstance(shadow_error, dict):
        event_model_v2_source_status["error"] = shadow_error
    source_statuses["event_model_v2_shadow"] = event_model_v2_source_status
    record_phase("event_model_audit")
    source_statuses["collection"] = {
        "status": "ok",
        "started_at": collection_started_at.isoformat(),
        "completed_at": collection_completed_at.isoformat(),
        "cutoff_at": collection_cutoff_at.isoformat(),
        "generated_at": generated_at.isoformat(),
        "lookback_hours": since_hours,
        "raw_item_count": len(raw_items),
        "recent_item_count": len(recent_items),
        "standard_recent_item_count": len(standard_recent_items),
        "governance_analysis_recovery_count": len(governance_recovery_items),
        "outside_lookback_count": len(raw_items) - len(recent_items),
        "standard_outside_lookback_count": (
            len(raw_items) - len(standard_recent_items)
        ),
        "classified_item_count": len(classified),
        "classification_input_item_count": len(classification_items),
        "preclassification_canonical_url_duplicates_collapsed": int(
            canonical_merge_diagnostics["duplicates_collapsed"]
        ),
        "relevance_pass_count": len(relevant_candidates),
        "canonical_relevant_count": len(relevant),
    }

    briefing = Briefing(
        generated_at=generated_at,
        items=relevant,
        top_items=_select_top_items(
            relevant,
            top_count,
            clusters=top_clusters,
        ),
        collection_cutoff_at=collection_cutoff_at,
        source_statuses=source_statuses,
        delivery_clusters=delivery_clusters,
        display_event_ids=display_event_ids,
        event_statuses=event_statuses,
        event_facts=event_facts,
        event_fact_deltas=event_fact_deltas,
        quality_review=[
            entry.to_dict() for entry in quality_gate_result.review_entries
        ],
    )
    outputs = write_outputs(briefing, Path(out_dir))
    record_phase("render_outputs")
    if mode == "live" and morning_review is not None:
        briefing = morning_review.review(briefing, outputs)
        # Receipt, comparison ledger, and both audits follow the exact same visibility.
        display_event_ids = briefing.display_event_ids
        source_statuses = briefing.source_statuses
        source_statuses["processing_seconds"] = phase_timings
        preflight_diagnostics = source_statuses["preflight"]
        record_phase("morning_review")
    if event_model_v2_shadow_path is not None:
        outputs["event_model_v2_shadow"] = event_model_v2_shadow_path
    review_path = Path(out_dir) / "review_queue.json"
    review_payload = review_queue_payload(
        quality_gate_result, generated_at=generated_at,
        delivered_event_ids=display_event_ids,
    )
    if "morning_review" in source_statuses:
        review_payload["morning_review"] = source_statuses["morning_review"]
    # Manual sends and replays also get the same warning-only final audit.
    review_payload["delivery_pair_audit"] = (
        source_statuses.get("delivery_pair_audit") or delivery_pair_audit(outputs.get("json"))
    )
    review_payload["editorial_candidates"] = [
        deepcopy(item.item.metadata["editorial_review"])
        for item in classified
        if isinstance(item.item.metadata.get("editorial_review"), dict)
    ]
    review_path.write_text(
        json.dumps(
            review_payload,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    outputs["review_queue"] = review_path
    audit_path = Path(out_dir) / "collection_audit.json"
    audit_payload = _build_collection_audit(
        mode=mode,
        since_hours=since_hours,
        collection_started_at=collection_started_at,
        collection_cutoff_at=collection_cutoff_at,
        generated_at=generated_at,
        raw_items=raw_items,
        recent_items=recent_items,
        classified_items=classified,
        relevant_items=relevant_candidates,
        canonical_items=preflight.items,
        preflight_diagnostics=preflight_diagnostics,
        delivery_clusters=delivery_clusters,
        telegram_delivery_clusters=telegram_delivery_clusters,
        policy_exclusions=policy_exclusions,
        item_exclusions=item_exclusions,
        history_candidate_ids=history_candidate_ids,
        display_event_ids=display_event_ids,
        quality_gate_result=quality_gate_result,
        event_model_v2_shadow=event_model_v2_shadow,
        source_statuses=source_statuses,
        canonical_merge_diagnostics=canonical_merge_diagnostics,
    )
    record_phase("collection_audit")
    audit_path.write_text(
        json.dumps(audit_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    outputs["collection_audit"] = audit_path
    collection_input_path = Path(out_dir) / "collection_input.json"
    collection_input_path.write_text(json.dumps({
        "schema_version": 1, "collection_started_at": collection_started_at.isoformat(),
        "lookback_hours": since_hours, "items": collection_input,
    }, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    outputs["collection_input"] = collection_input_path
    return briefing, outputs


def _build_event_model_v2_shadow(
    clusters: list[IssueCluster],
    *,
    generated_at: datetime,
) -> dict[str, object]:
    """Evaluate the evidence-first event model without changing delivery.

    The v2 path is intentionally observational during migration.  It records
    deterministic decisions and exact structured claims beside the existing
    ledger so incomplete metadata can be fixed before any cutover can resend
    or suppress a public event.
    """

    rows: list[dict[str, object]] = []
    disposition_counts: dict[str, int] = {}
    shadow_errors = 0
    for cluster in clusters:
        legacy_event_id: str | None = None
        try:
            legacy_event_id = history_event_id(cluster)
            observations = tuple(
                ArticleObservation.from_current_classified(
                    item,
                    resolver=ENTITY_REGISTRY,
                )
                for item in cluster.items
            )
            candidate = DealEventCandidate.from_observations(observations)
            decision = EditorialDecision.evaluate(candidate)
            disposition = decision.disposition.value
            disposition_counts[disposition] = (
                disposition_counts.get(disposition, 0) + 1
            )
            rows.append(
                {
                    "legacy_event_id": legacy_event_id,
                    "v2_event_id": decision.event_id,
                    "decision": decision.to_dict(),
                    "coverage": _event_model_v2_candidate_coverage(
                        candidate,
                        decision,
                    ),
                    "validation_issues": [
                        issue.to_dict() for issue in candidate.validation_issues()
                    ],
                    "candidate": candidate.to_dict(),
                }
            )
        except EmbeddedEvidenceProvenanceError as exc:
            disposition_counts[EditorialDisposition.QUARANTINE.value] = (
                disposition_counts.get(EditorialDisposition.QUARANTINE.value, 0)
                + 1
            )
            rows.append(
                {
                    "legacy_event_id": legacy_event_id,
                    "v2_event_id": None,
                    "decision": {
                        "disposition": EditorialDisposition.QUARANTINE.value,
                        "reason_codes": [
                            "embedded-evidence-provenance-mismatch"
                        ],
                    },
                    "coverage": {
                        "disposition": "unavailable",
                        "publishability_known": False,
                        "publishable": False,
                        "stable_identity": False,
                        "actor_roles_required": False,
                        "actor_roles": False,
                        "canonical_generation": False,
                        "generation_required": False,
                        "missing": ["embedded_evidence_provenance"],
                    },
                    "error": {
                        "type": type(exc).__name__,
                        "message": _safe_error_message(exc)[:300],
                    },
                }
            )
        except Exception as exc:  # shadow evaluation must not break delivery
            shadow_errors += 1
            disposition_counts["shadow_error"] = (
                disposition_counts.get("shadow_error", 0) + 1
            )
            rows.append(
                {
                    "legacy_event_id": legacy_event_id,
                    "v2_event_id": None,
                    "decision": {
                        "disposition": "shadow_error",
                        "reason_codes": ["shadow-adapter-error"],
                    },
                    "coverage": {
                        "disposition": "unavailable",
                        "publishability_known": False,
                        "publishable": False,
                        "stable_identity": False,
                        "actor_roles_required": False,
                        "actor_roles": False,
                        "canonical_generation": False,
                        "generation_required": False,
                        "missing": ["shadow_adapter"],
                    },
                    "error": {
                        "type": type(exc).__name__,
                        "message": _safe_error_message(exc)[:300],
                    },
                }
            )
    coverage_dispositions: dict[str, int] = {}
    publishable_events = 0
    identity_covered = 0
    actor_role_covered = 0
    actor_role_required = 0
    generation_covered = 0
    generation_required = 0
    coverage_unknown_events = 0
    for row in rows:
        coverage = row.get("coverage")
        if not isinstance(coverage, dict):
            continue
        coverage_disposition = str(coverage.get("disposition") or "unknown")
        coverage_dispositions[coverage_disposition] = (
            coverage_dispositions.get(coverage_disposition, 0) + 1
        )
        publishability_known = bool(coverage.get("publishability_known"))
        coverage_unknown_events += int(not publishability_known)
        is_publishable = bool(coverage.get("publishable"))
        publishable_events += int(is_publishable)
        identity_covered += int(
            is_publishable and bool(coverage.get("stable_identity"))
        )
        requires_actor_roles = bool(coverage.get("actor_roles_required"))
        actor_role_required += int(requires_actor_roles)
        actor_role_covered += int(
            requires_actor_roles and bool(coverage.get("actor_roles"))
        )
        requires_generation = bool(coverage.get("generation_required"))
        generation_required += int(requires_generation)
        generation_covered += int(
            requires_generation and bool(coverage.get("canonical_generation"))
        )
    identity_missing = publishable_events - identity_covered
    coverage_incomplete = sum(
        coverage_dispositions.get(value, 0)
        for value in ("incomplete", "unavailable")
    )
    return {
        "schema_version": 2,
        "mode": "shadow",
        "status": "partial" if shadow_errors else "ok",
        "coverage_status": (
            "incomplete"
            if coverage_incomplete or shadow_errors
            else "complete"
        ),
        "artifact_written": False,
        "generated_at": generated_at.isoformat(),
        "counts": {
            "input_events": len(clusters),
            "events": len(rows),
            "shadow_errors": shadow_errors,
            "top_level_errors": 0,
            "coverage_unknown_events": coverage_unknown_events,
            "publishable_events": publishable_events,
            "v2_identity_covered": identity_covered,
            "v2_identity_missing": identity_missing,
            "actor_role_required": actor_role_required,
            "actor_role_covered": actor_role_covered,
            "actor_role_missing": actor_role_required - actor_role_covered,
            "canonical_generation_required": generation_required,
            "canonical_generation_covered": generation_covered,
            "canonical_generation_missing": (
                generation_required - generation_covered
            ),
            "dispositions": disposition_counts,
            "coverage_dispositions": coverage_dispositions,
        },
        "events": rows,
    }


def _event_model_v2_candidate_coverage(
    candidate: DealEventCandidate,
    decision: EditorialDecision,
) -> dict[str, object]:
    publishable = candidate.event_kind in PUBLISHABLE_EVENT_KINDS
    actor_roles_required = (
        publishable and candidate.event_kind.value != "policy"
    )
    actor_roles = bool(candidate.effective_claims(ClaimKind.ACTOR))
    generation_required = candidate.event_kind in GENERATION_REQUIRED_EVENT_KINDS
    canonical_generation = bool(
        candidate.generation_key.strip()
        and candidate.effective_claims(ClaimKind.GENERATION)
    )
    stable_identity = bool(decision.event_id)
    missing: list[str] = []
    if actor_roles_required and not actor_roles:
        missing.append("actor_roles")
    if generation_required and not canonical_generation:
        missing.append("canonical_generation")
    if publishable and not stable_identity:
        missing.append("stable_event_identity")
    return {
        "disposition": (
            "not_applicable"
            if not publishable
            else "complete"
            if not missing
            else "incomplete"
        ),
        "publishability_known": True,
        "publishable": publishable,
        "stable_identity": stable_identity,
        "actor_roles_required": actor_roles_required,
        "actor_roles": actor_roles,
        "generation_required": generation_required,
        "canonical_generation": canonical_generation,
        "missing": missing,
    }


def _write_event_model_v2_shadow_fail_open(
    clusters: list[IssueCluster],
    *,
    generated_at: datetime,
    out_dir: Path,
) -> tuple[dict[str, object], Path | None]:
    """Build and persist the shadow artifact without affecting delivery.

    Every stage is isolated here, including event adaptation, JSON
    serialization, directory creation, and the final atomic replace.  Failure
    is reported to the collection audit but never changes the legacy briefing,
    ledger, or Telegram selection.
    """

    try:
        payload = _build_event_model_v2_shadow(
            clusters,
            generated_at=generated_at,
        )
    except Exception as exc:
        return _event_model_v2_shadow_failure_payload(
            generated_at=generated_at,
            input_events=len(clusters),
            reason_code="shadow-build-failed",
            exc=exc,
        ), None

    shadow_path = out_dir / "event_model_v2_shadow.json"
    temporary_path = out_dir / ".event_model_v2_shadow.json.tmp"
    payload["artifact_written"] = True
    try:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    except Exception as exc:
        payload["status"] = "error"
        payload["artifact_written"] = False
        payload["artifact_error"] = {
            "reason_code": "shadow-serialization-failed",
            "type": type(exc).__name__,
            "message": _safe_error_message(exc)[:300],
        }
        return payload, None

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        temporary_path.write_text(serialized, encoding="utf-8")
        temporary_path.replace(shadow_path)
        return payload, shadow_path
    except Exception as exc:
        payload["status"] = "error"
        payload["artifact_written"] = False
        payload["artifact_error"] = {
            "reason_code": "shadow-artifact-write-failed",
            "type": type(exc).__name__,
            "message": _safe_error_message(exc)[:300],
        }
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        return payload, None


def _event_model_v2_shadow_failure_payload(
    *,
    generated_at: datetime,
    input_events: int,
    reason_code: str,
    exc: Exception,
) -> dict[str, object]:
    return {
        "schema_version": 2,
        "mode": "shadow",
        "status": "error",
        "coverage_status": "unavailable",
        "artifact_written": False,
        "generated_at": generated_at.isoformat(),
        "counts": {
            "input_events": input_events,
            "events": 0,
            "shadow_errors": 1,
            "top_level_errors": 1,
            "coverage_unknown_events": input_events,
            "publishable_events": 0,
            "v2_identity_covered": 0,
            "v2_identity_missing": 0,
            "actor_role_required": 0,
            "actor_role_covered": 0,
            "actor_role_missing": 0,
            "canonical_generation_required": 0,
            "canonical_generation_covered": 0,
            "canonical_generation_missing": 0,
            "dispositions": {},
            "coverage_dispositions": (
                {"unavailable": input_events} if input_events else {}
            ),
        },
        "events": [],
        "error": {
            "reason_code": reason_code,
            "type": type(exc).__name__,
            "message": _safe_error_message(exc)[:300],
        },
    }


def _collection_watermark(
    source_statuses: dict[str, dict],
    *,
    fallback: datetime,
) -> datetime:
    candidates: list[datetime] = []
    for source_name in ("naver", "direct"):
        source_status = source_statuses.get(source_name)
        if not isinstance(source_status, dict):
            continue
        passes = source_status.get("passes")
        if not isinstance(passes, dict):
            continue
        catchup = passes.get("catchup")
        if not isinstance(catchup, dict) or catchup.get("status") == "failed":
            continue
        raw_started = catchup.get("started_at")
        if not isinstance(raw_started, str) or not raw_started.strip():
            continue
        try:
            parsed = datetime.fromisoformat(raw_started)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        candidates.append(parsed.astimezone(timezone.utc))
    return min(candidates) if candidates else fallback


def _collection_lookback_cutoff(
    collection_started_at: datetime,
    since_hours: int,
) -> datetime:
    """Keep a small overlap so adjacent scheduled runs cannot leave a gap."""

    return collection_started_at - timedelta(
        hours=since_hours,
        minutes=COLLECTION_LOOKBACK_OVERLAP_MINUTES,
    )


def collect_live_items(
    queries: dict,
    sources: dict | None = None,
    since_hours: int = 24,
    max_per_query: int = 100,
    source_statuses: dict[str, dict] | None = None,
) -> list[NewsItem]:
    items: list[NewsItem] = []
    sources = sources or {}
    started = datetime.now(timezone.utc)
    lower_bound = _collection_lookback_cutoff(started, since_hours)
    naver = NaverNewsClient()
    naver_passes: dict[str, dict] = {}
    shadow_rows: list[NewsItem] = []
    if naver.configured:
        initial_items, initial_status = _fetch_naver_pass(
            naver,
            queries.get("naver_queries", []),
            max_per_query=max_per_query,
            pass_name="initial",
            lower_bound=lower_bound,
            pagination_mode=os.environ.get("NAVER_PAGINATION_MODE", "shadow"),
            shadow_rows=shadow_rows,
        )
        items.extend(initial_items)
        naver_passes["initial"] = initial_status

    direct = DirectSourceClient()
    direct_configs = [
        config
        for config in sources.get("direct_sources", [])
        if config.get("enabled", True)
    ]
    direct_passes: dict[str, dict] = {}
    if direct_configs:
        direct_items, direct_status = _fetch_direct_pass(
            direct,
            direct_configs,
            pass_name="initial",
        )
        items.extend(direct_items)
        direct_passes["initial"] = direct_status

    dart = DartClient()
    if dart.configured:
        today = datetime.now(KST).date()
        start = lower_bound.astimezone(KST).date()
        try:
            dart_items = dart.fetch(
                start,
                today,
                queries.get("dart_report_keywords", []),
                queries.get("dart_exclude_keywords", []),
            )
            items.extend(dart_items)
            if source_statuses is not None:
                detail_attempted = sum(
                    item.metadata.get("dart_detail_status") in {"ok", "unavailable"}
                    for item in dart_items
                )
                detail_enriched = sum(
                    item.metadata.get("dart_detail_status") == "ok"
                    for item in dart_items
                )
                fetch_status = getattr(dart, "last_fetch_status", {})
                if not isinstance(fetch_status, dict):
                    fetch_status = {}
                dart_status = {
                    "status": (
                        "partial_failure"
                        if fetch_status.get("status") == "partial_failure"
                        else "ok"
                    ),
                    "count": len(dart_items),
                    "detail_attempted": detail_attempted,
                    "detail_enriched": detail_enriched,
                }
                for key in (
                    "pages_fetched",
                    "total_pages",
                    "failed_page",
                    "retry_count",
                    "error",
                ):
                    if fetch_status.get(key) is not None:
                        dart_status[key] = fetch_status[key]
                source_statuses["dart"] = dart_status
        except Exception as exc:
            if source_statuses is not None:
                source_statuses["dart"] = {"status": "failed", "error": _safe_error_message(exc)}
            items.append(
                NewsItem(
                    title="OpenDART 공시검색 실패",
                    url="https://opendart.fss.or.kr/",
                    source="system",
                    published_at=datetime.now(timezone.utc),
                    raw_snippet=_safe_error_message(exc),
                    origin="system_error",
                )
            )
    elif source_statuses is not None:
        source_statuses["dart"] = {"status": "not_configured", "count": 0}

    # Run high-signal catch-up passes after direct-source and DART enrichment.
    # Specialist sources that opt in are polled again at the same boundary as
    # Naver so an 08:08 listing is not permanently missed by an earlier direct
    # pass.  The broad Naver query set is still not repeated.
    direct_catchup_configs = [
        config
        for config in direct_configs
        if config.get("catchup_enabled") is True
    ]
    catchup_gate: dict[str, object] | None = None
    if naver.configured or direct_catchup_configs:
        catchup_gate = _wait_for_naver_catchup_window()
    if direct_catchup_configs:
        direct_items, direct_status = _fetch_direct_pass(
            direct,
            direct_catchup_configs,
            pass_name="catchup",
        )
        direct_status["not_before_gate"] = catchup_gate or {}
        items.extend(direct_items)
        direct_passes["catchup"] = direct_status
    if naver.configured:
        catchup_items, catchup_status = _fetch_naver_pass(
            naver,
            queries.get("naver_catchup_queries", []),
            max_per_query=max_per_query,
            pass_name="catchup",
        )
        catchup_status["not_before_gate"] = catchup_gate or {}
        items.extend(catchup_items)
        naver_passes["catchup"] = catchup_status

    if source_statuses is not None:
        if not naver.configured:
            source_statuses["naver"] = {
                "status": "not_configured",
                "count": 0,
                "passes": {},
            }
        else:
            failed_query_count = sum(
                int(status.get("failed_query_count", 0))
                for status in naver_passes.values()
            )
            source_statuses["naver"] = {
                "status": _naver_status(
                    failed_query_count, sum(int(s["query_count"]) for s in naver_passes.values()),
                    partial=any(s["status"] == "partial_failure" for s in naver_passes.values()),
                ),
                "count": sum(
                    int(status.get("item_count", 0))
                    for status in naver_passes.values()
                ),
                "query_count": sum(
                    int(status.get("query_count", 0))
                    for status in naver_passes.values()
                ),
                "failed_query_count": failed_query_count,
                "passes": naver_passes,
            }
        if direct_configs:
            failed_source_count = sum(
                int(status.get("failed_source_count", 0))
                for status in direct_passes.values()
            )
            partial_source_count = sum(
                int(status.get("partial_source_count", 0))
                for status in direct_passes.values()
            )
            attempted_source_count = sum(
                int(status.get("source_count", 0))
                for status in direct_passes.values()
            )
            if attempted_source_count and failed_source_count == attempted_source_count:
                direct_overall_status = "failed"
            elif failed_source_count or partial_source_count:
                direct_overall_status = "partial_failure"
            else:
                direct_overall_status = "ok"
            source_statuses["direct"] = {
                "status": direct_overall_status,
                "count": sum(
                    int(status.get("item_count", 0))
                    for status in direct_passes.values()
                ),
                "failed_source_count": failed_source_count,
                "partial_source_count": partial_source_count,
                "passes": direct_passes,
            }
        source_statuses["specialized_watchlist"] = (
            _specialized_watchlist_coverage(
                items,
                sources.get("specialized_watchlist_domains", []),
            )
        )
    if naver_passes.get("initial", {}).get("pagination", {}).get("mode") == "shadow":
        baseline_urls = {canonical_article_url_key(row.url) for row in items if row.origin != "system_error"}
        unseen = [row for row in shadow_rows if canonical_article_url_key(row.url) not in baseline_urls]
        naver_passes["initial"]["pagination"].update(
            missing_from_all_sources=len(unseen),
            missing_examples=[{"title": row.title, "url": row.url} for row in unseen[:20]],
        )
    return items


def _fetch_direct_pass(
    client: DirectSourceClient,
    source_configs: list[dict],
    *,
    pass_name: str,
) -> tuple[list[NewsItem], dict[str, object]]:
    started_at = datetime.now(timezone.utc)
    items: list[NewsItem] = []
    failures: list[dict[str, str]] = []
    partial_failures: list[dict[str, object]] = []
    source_counts: dict[str, int] = {}
    source_fetch_statuses: dict[str, dict[str, object]] = {}
    source_limits: dict[str, int] = {}
    sources_reaching_limit: list[str] = []
    for source_config in source_configs:
        source_name = str(
            source_config.get("name")
            or source_config.get("label")
            or source_config.get("url")
            or "unknown"
        )
        try:
            configured_limit = int(source_config.get("max_items") or 0)
        except (TypeError, ValueError):
            configured_limit = 0
        if configured_limit > 0:
            source_limits[source_name] = configured_limit
        try:
            fetched = client.fetch(source_config)
            for item in fetched:
                item.metadata.setdefault("direct_source", source_name)
                _append_metadata_value(
                    item,
                    "collection_passes",
                    f"direct_{pass_name}",
                )
            items.extend(fetched)
            source_counts[source_name] = len(fetched)
            if configured_limit > 0 and len(fetched) >= configured_limit:
                # This does not prove that the upstream page was truncated,
                # but it makes a saturated collector visible in the audit so
                # a recurring sparse briefing is not mistaken for a quiet day.
                sources_reaching_limit.append(source_name)
        except Exception as exc:
            safe_error = _safe_error_message(exc)
            failures.append({"source": source_name, "error": safe_error})
            items.append(
                NewsItem(
                    title=f"직접 소스 수집 실패: {source_name}",
                    url=str(source_config.get("url") or ""),
                    source="system",
                    published_at=datetime.now(timezone.utc),
                    raw_snippet=safe_error,
                    origin="system_error",
                    metadata={
                        "direct_source": source_name,
                        "collection_passes": [f"direct_{pass_name}"],
                    },
                )
            )
        fetch_status = getattr(client, "last_fetch_status", {})
        if isinstance(fetch_status, dict) and fetch_status:
            visible_status = {
                key: fetch_status[key]
                for key in (
                    "source_type",
                    "status",
                    "reason",
                    "pages_requested",
                    "pages_fetched",
                    "failed_page",
                    "stalled_page",
                    "item_count",
                    "retry_count",
                    "retry_exhausted",
                    "retry_budget_skipped",
                )
                if fetch_status.get(key) is not None
            }
            if fetch_status.get("error"):
                visible_status["error"] = _safe_error_message(RuntimeError(fetch_status["error"]))
            source_fetch_statuses[source_name] = visible_status
            if fetch_status.get("status") == "partial_failure":
                partial_failures.append(
                    {
                        "source": source_name,
                        **visible_status,
                    }
                )
    completed_at = datetime.now(timezone.utc)
    if failures and len(failures) == len(source_configs):
        pass_status = "failed"
    elif failures or partial_failures:
        pass_status = "partial_failure"
    else:
        pass_status = "ok"
    return items, {
        "status": pass_status,
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "source_count": len(source_configs),
        "source_item_counts": source_counts,
        "source_fetch_statuses": source_fetch_statuses,
        "source_limits": source_limits,
        "sources_reaching_configured_limit": sources_reaching_limit,
        "item_count": sum(item.origin != "system_error" for item in items),
        "failed_source_count": len(failures),
        "partial_source_count": len(partial_failures),
        "failures": failures,
        "partial_failures": partial_failures,
    }


def _specialized_watchlist_coverage(
    items: list[NewsItem],
    domain_values: list[str] | tuple[str, ...],
) -> dict[str, object]:
    """Audit specialist-source discovery without treating zero as failure.

    A quiet publication day and a portal-indexing miss both produce zero
    articles.  Recording the per-domain unique URL counts makes that ambiguity
    visible to the next review without fabricating a collection error or
    scraping unstable/paywalled pages directly.
    """

    domains = list(
        dict.fromkeys(
            str(value).strip().lower().removeprefix("www.")
            for value in domain_values
            if str(value).strip()
        )
    )
    urls_by_domain: dict[str, set[str]] = {domain: set() for domain in domains}
    for item in items:
        if item.origin == "system_error":
            continue
        source = str(item.source or "").strip().lower().removeprefix("www.")
        for domain in domains:
            if source == domain or source.endswith(f".{domain}"):
                urls_by_domain[domain].add(
                    canonical_article_url_key(item.url) or item.url
                )
                break
    domain_counts = {
        domain: len(urls_by_domain[domain])
        for domain in domains
    }
    return {
        "status": "observed",
        "domain_counts": domain_counts,
        "unique_item_count": sum(domain_counts.values()),
        "domains_without_results": [
            domain for domain, count in domain_counts.items() if count == 0
        ],
    }


def _wait_for_naver_catchup_window(
    *,
    now_fn=None,
    sleep_fn=None,
) -> dict[str, object]:
    """Delay only an early-morning production catch-up to its safe boundary.

    An optional ``NAVER_CATCHUP_NOT_BEFORE_KST`` enables this boundary. The
    08:10 external schedule leaves it unset. Runs at unrelated hours never
    wait, and an accidentally very early run is
    capped at a 15-minute window instead of sleeping until the next morning.
    """

    if now_fn is None:
        now_fn = datetime.now
    if sleep_fn is None:
        sleep_fn = time.sleep

    configured = os.environ.get("NAVER_CATCHUP_NOT_BEFORE_KST", "").strip()
    result: dict[str, object] = {
        "configured_kst": configured or None,
        "waited_seconds": 0.0,
        "status": "not_configured" if not configured else "not_needed",
    }
    match = re.fullmatch(r"(?P<hour>\d{2}):(?P<minute>\d{2})", configured)
    if not match:
        if configured:
            result["status"] = "invalid_configuration"
        return result

    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    if hour > 23 or minute > 59:
        result["status"] = "invalid_configuration"
        return result

    now = now_fn(KST)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    remaining = (target - now).total_seconds()
    if remaining <= 0:
        result["status"] = "boundary_reached"
        return result
    if remaining > 15 * 60:
        result["status"] = "outside_wait_window"
        return result

    started = now_fn(timezone.utc)
    while True:
        remaining = (target - now_fn(KST)).total_seconds()
        if remaining <= 0:
            break
        sleep_fn(min(30.0, remaining))
    waited = max(0.0, (now_fn(timezone.utc) - started).total_seconds())
    result["waited_seconds"] = round(waited, 3)
    result["status"] = "waited"
    return result


def _naver_status(failed: int, attempted: int, *, partial: bool = False) -> str:
    if failed and failed == attempted:
        return "failed"
    return "partial_failure" if failed or partial else "ok"


def _naver_retryable(error: Exception) -> bool:
    if isinstance(error, HTTPError):
        return error.code in {429, 502, 503, 504}
    return isinstance(error, TimeoutError) or (isinstance(error, URLError) and isinstance(error.reason, TimeoutError))


def _fetch_naver_pass(
    client: NaverNewsClient,
    query_values: list[str] | tuple[str, ...],
    *,
    max_per_query: int,
    pass_name: str,
    lower_bound: datetime | None = None,
    pagination_mode: str = "off",
    shadow_rows: list[NewsItem] | None = None,
) -> tuple[list[NewsItem], dict[str, object]]:
    started_at = datetime.now(timezone.utc)
    items: list[NewsItem] = []
    failures: list[dict[str, str]] = []
    query_item_counts: dict[str, int] = {}
    effective_result_limit = min(max(0, max_per_query), 100)
    queries_reaching_limit: list[str] = []
    pageable: list[str] = []
    retries = 0
    queries = [str(query).strip() for query in query_values if str(query).strip()]
    for query in queries:
        try:
            try:
                fetched = client.fetch(query=query, display=max_per_query, sort="date")
            except (HTTPError, URLError, TimeoutError) as exc:
                if retries >= 2 or not _naver_retryable(exc):
                    raise
                retries += 1
                time.sleep(1)
                fetched = client.fetch(query=query, display=max_per_query, sort="date")
            for item in fetched:
                item.metadata["query"] = query
                _append_metadata_value(item, "query_provenance", query)
                _append_metadata_value(item, "collection_passes", pass_name)
            items.extend(fetched)
            query_item_counts[query] = len(fetched)
            if effective_result_limit > 0 and len(fetched) >= effective_result_limit:
                # Reaching the API page size is a truncation risk, not proof
                # of missing articles.  Persist it so sparse-output diagnosis
                # can distinguish a quiet query from a saturated one.
                queries_reaching_limit.append(query)
                if effective_result_limit == 100 and lower_bound and all(row.published_at and row.published_at.tzinfo
                                       and row.published_at >= lower_bound for row in fetched):
                    pageable.append(query)
        except Exception as exc:
            safe_error = _safe_error_message(exc)
            failures.append({"query": query, "error": safe_error})
            items.append(
                NewsItem(
                    title=f"네이버 뉴스검색 실패: {query}",
                    url="https://developers.naver.com/docs/serviceapi/search/news/news.md",
                    source="system",
                    published_at=datetime.now(timezone.utc),
                    raw_snippet=safe_error,
                    origin="system_error",
                    metadata={
                        "query": query,
                        "query_provenance": [query],
                        "collection_passes": [pass_name],
                    },
                )
            )
    pagination = {"mode": pagination_mode, "eligible_queries": len(pageable), "requests": 0,
                  "extra_unique": 0, "examples": [], "failures": []}
    if lower_bound and pagination_mode in {"shadow", "live"} and pageable:
        seen = {canonical_article_url_key(row.url) for row in items if row.origin != "system_error"}
        # Rotate a bounded sample so a single broad query cannot monopolize
        # collection every day. Catch-up still polls its own fresh first page.
        offset = started_at.astimezone(KST).date().toordinal() % len(pageable)
        for query in (pageable[offset:] + pageable[:offset])[:2]:
            pagination["requests"] += 1
            try:
                extra = client.fetch(query=query, display=effective_result_limit, start=1 + effective_result_limit, sort="date")
            except Exception as exc:
                pagination["failures"].append({"query": query, "error": _safe_error_message(exc)})
                continue
            for row in extra:
                key = canonical_article_url_key(row.url)
                if not key or key in seen or not row.published_at or not row.published_at.tzinfo or row.published_at < lower_bound:
                    continue
                seen.add(key)
                pagination["extra_unique"] += 1
                if len(pagination["examples"]) < 20:
                    pagination["examples"].append({"query": query, "title": row.title, "url": row.url})
                if pagination_mode == "live":
                    row.metadata["query"] = query
                    _append_metadata_value(row, "query_provenance", query)
                    _append_metadata_value(row, "collection_passes", pass_name)
                    items.append(row)
                elif shadow_rows is not None:
                    shadow_rows.append(row)
    completed_at = datetime.now(timezone.utc)
    return items, {
        "status": _naver_status(len(failures), len(queries), partial=pagination_mode == "live" and bool(pagination["failures"])),
        "retry_count": retries,
        "pagination": pagination,
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "query_count": len(queries),
        "configured_result_limit": max_per_query,
        "effective_result_limit": effective_result_limit,
        "query_item_counts": query_item_counts,
        "queries_reaching_configured_limit": queries_reaching_limit,
        "item_count": sum(item.origin != "system_error" for item in items),
        "failed_query_count": len(failures),
        "failures": failures,
    }


def _append_metadata_value(item: NewsItem, key: str, value: str) -> None:
    normalized = str(value or "").strip()
    if not normalized:
        return
    existing = item.metadata.get(key)
    if isinstance(existing, (list, tuple, set)):
        values = [str(entry).strip() for entry in existing if str(entry).strip()]
    elif existing:
        values = [str(existing).strip()]
    else:
        values = []
    if normalized not in values:
        values.append(normalized)
    item.metadata[key] = values


def _attach_collection_provenance(items: list[NewsItem]) -> None:
    """Retain every query/pass that produced the same canonical article.

    Canonical URL variants remain separate in the raw audit, then are merged
    into one classifier input.  Propagating the union to every raw variant
    keeps provenance complete in both views.
    """

    groups: dict[str, list[NewsItem]] = {}
    for index, item in enumerate(items):
        if item.origin == "naver_news":
            if item.published_at is not None:
                item.metadata.setdefault(
                    "search_published_at",
                    item.published_at.isoformat(),
                )
            publisher_url_date = safe_article_url_date(item.url)
            if publisher_url_date is not None:
                item.metadata.setdefault(
                    "publisher_url_date",
                    publisher_url_date.isoformat(),
                )
        query = str(item.metadata.get("query") or "").strip()
        if query:
            _append_metadata_value(item, "query_provenance", query)
        collection_pass = str(item.metadata.get("collection_pass") or "").strip()
        if collection_pass:
            _append_metadata_value(item, "collection_passes", collection_pass)
        key = (
            f"system-error:{index}"
            if item.origin == "system_error"
            else canonical_article_url_key(item.url) or f"item:{index}"
        )
        groups.setdefault(key, []).append(item)

    for members in groups.values():
        queries: list[str] = []
        passes: list[str] = []
        for member in members:
            for query in _metadata_string_values(member, "query_provenance"):
                if query not in queries:
                    queries.append(query)
            for pass_name in _metadata_string_values(member, "collection_passes"):
                if pass_name not in passes:
                    passes.append(pass_name)
        for member in members:
            if queries:
                member.metadata["query_provenance"] = list(queries)
            if passes:
                member.metadata["collection_passes"] = list(passes)


def _cluster_section_counts(clusters: list[IssueCluster]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for cluster in clusters:
        section = display_cluster_section(cluster)
        counts[section] = counts.get(section, 0) + 1
    return dict(sorted(counts.items()))


def _coalesce_recent_canonical_items(
    items: list[NewsItem],
) -> tuple[list[NewsItem], dict[str, object]]:
    """Merge same-URL search hits into one deterministic classifier input.

    Naver can return the same article for several queries while varying the
    title or snippet slightly.  Classifying those copies independently makes
    relevance depend on the query that happened to expose the strongest
    evidence.  This merge retains every distinct snippet and provenance value
    while presenting one stable ``NewsItem`` per canonical URL to the
    classifier.  System-error rows remain independent so collection failures
    are never hidden by URL coalescing.
    """

    groups: dict[str, list[NewsItem]] = {}
    standalone: list[NewsItem] = []
    for item in items:
        canonical_url = canonical_article_url_key(item.url)
        if item.origin == "system_error" or not canonical_url:
            standalone.append(item)
            continue
        groups.setdefault(canonical_url, []).append(item)

    merged: list[NewsItem] = []
    duplicate_groups: list[dict[str, object]] = []
    for canonical_url in sorted(groups):
        members = sorted(groups[canonical_url], key=_canonical_member_stable_key)
        merged_item = _merge_canonical_members(canonical_url, members)
        merged.append(merged_item)
        if len(members) > 1:
            duplicate_groups.append(
                {
                    "canonical_url": canonical_url,
                    "input_count": len(members),
                    "duplicate_count": len(members) - 1,
                    "duplicates_collapsed": len(members) - 1,
                    "representative_title": merged_item.title,
                    "sources": sorted(
                        {member.source for member in members if member.source}
                    ),
                    "origins": sorted(
                        {member.origin for member in members if member.origin}
                    ),
                    "query_provenance": _metadata_union(
                        members,
                        "query_provenance",
                    ),
                    "collection_passes": _collection_pass_union(members),
                }
            )

    merged.extend(sorted(standalone, key=_canonical_member_stable_key))
    merged.sort(key=_canonical_classifier_input_key)
    return merged, {
        "input_count": len(items),
        "output_count": len(merged),
        "duplicates_collapsed": len(items) - len(merged),
        "duplicate_group_count": len(duplicate_groups),
        "duplicate_groups": duplicate_groups,
    }


def _merge_canonical_members(
    canonical_url: str,
    members: list[NewsItem],
) -> NewsItem:
    representative = max(members, key=_canonical_fresh_member_quality_key)
    title_members = [member for member in members if member.title.strip()]
    title_member = max(
        title_members,
        key=_canonical_title_member_quality_key,
        default=representative,
    )
    title = title_member.title.strip()
    snippets = _distinct_evidence_texts(
        member.raw_snippet for member in members
    )
    # Taxonomy's transaction-local evidence parser treats `` | `` as an
    # article-snippet boundary.  Keep query variants in separate clauses so a
    # background phrase from one result cannot contaminate another result's
    # current transaction statement.
    raw_snippet = " | ".join(snippets)

    metadata = _merge_canonical_metadata(members, representative)
    metadata["canonical_article_url"] = canonical_url
    metadata["canonical_duplicate_count"] = len(members)
    metadata["canonical_source_urls"] = sorted(
        {member.url.strip() for member in members if member.url.strip()}
    )
    metadata["canonical_sources"] = sorted(
        {member.source.strip() for member in members if member.source.strip()}
    )
    metadata["canonical_origins"] = sorted(
        {member.origin.strip() for member in members if member.origin.strip()}
    )

    published_values = [
        member.published_at
        for member in members
        if member.published_at is not None
    ]
    published_at = (
        max(published_values, key=_canonical_datetime_sort_key)
        if published_values
        else None
    )
    clean_url = min(
        (member.url.strip() for member in members if member.url.strip()),
        key=_canonical_clean_url_key,
        default=representative.url,
    )
    return NewsItem(
        title=title,
        url=clean_url,
        source=representative.source,
        published_at=published_at,
        raw_snippet=raw_snippet,
        origin=representative.origin,
        metadata=metadata,
    )


def _merge_canonical_metadata(
    members: list[NewsItem],
    representative: NewsItem,
) -> dict[str, object]:
    metadata: dict[str, object] = deepcopy(representative.metadata)
    for member in sorted(members, key=_canonical_member_stable_key):
        for key, value in member.metadata.items():
            if key in {"query", "query_provenance", "collection_passes"}:
                continue
            current = metadata.get(key)
            if current in (None, "", [], {}, ()):
                metadata[key] = deepcopy(value)
            elif isinstance(current, dict) and isinstance(value, dict):
                for nested_key in sorted(value):
                    current.setdefault(nested_key, deepcopy(value[nested_key]))
            elif isinstance(current, (list, tuple, set)) and isinstance(
                value,
                (list, tuple, set),
            ):
                metadata[key] = _merge_metadata_sequences([current, value])

    queries = _metadata_union(members, "query_provenance")
    if queries:
        metadata["query_provenance"] = queries
        metadata["query"] = queries[0]
    passes = _collection_pass_union(members)
    if passes:
        metadata["collection_passes"] = passes
    return metadata


def _merge_metadata_sequences(values: list[object]) -> list[object]:
    entries = {
        _metadata_value_token(entry): entry
        for value in values
        if isinstance(value, (list, tuple, set))
        for entry in value
    }
    return [deepcopy(entries[token]) for token in sorted(entries)]


def _metadata_value_token(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=lambda entry: (
            sorted(entry)
            if isinstance(entry, set)
            else entry.isoformat()
            if isinstance(entry, datetime)
            else str(entry)
        ),
    )


def _metadata_union(members: list[NewsItem], key: str) -> list[str]:
    return sorted(
        {
            value
            for member in members
            for value in _metadata_string_values(member, key)
        }
    )


def _collection_pass_union(members: list[NewsItem]) -> list[str]:
    order = {
        "initial": 0,
        "direct_initial": 1,
        "catchup": 2,
        "direct_catchup": 3,
        "direct": 4,
        "dart": 5,
    }
    return sorted(
        {
            value
            for member in members
            for value in _metadata_string_values(member, "collection_passes")
        },
        key=lambda value: (order.get(value, 100), value.casefold(), value),
    )


def _distinct_evidence_texts(values) -> list[str]:
    by_normalized: dict[str, str] = {}
    for raw_value in values:
        value = str(raw_value or "").strip()
        if not value:
            continue
        normalized = re.sub(r"\s+", " ", value).casefold()
        existing = by_normalized.get(normalized)
        if existing is None or _evidence_text_quality_key(value) > (
            _evidence_text_quality_key(existing)
        ):
            by_normalized[normalized] = value
    return sorted(
        by_normalized.values(),
        key=_evidence_text_quality_key,
        reverse=True,
    )


def _evidence_text_quality_key(value: str) -> tuple[int, int, str, str]:
    normalized = re.sub(r"\s+", " ", value).strip()
    complete = not bool(re.search(r"(?:\.{2,}|…)(?:\s*)$", normalized))
    return (
        int(complete),
        len(normalized),
        normalized.casefold(),
        normalized,
    )


def _canonical_title_quality_key(value: str) -> tuple:
    """Prefer explicit named deals and milestones before headline length.

    A lone transaction word is deliberately insufficient.  A plain action
    such as ``인수`` receives priority only when the headline names both a
    subject before a comma and a target at the start of the remainder.  A
    concrete process milestone may have one named subject because auction
    headlines do not always name a bidder.
    """

    named_transaction = _has_named_transaction_title_pattern(value)
    concrete_milestone = _has_concrete_canonical_title_milestone(value)
    speculative_milestone = _has_speculative_canonical_title_milestone(value)
    milestone_with_named_subject = (
        concrete_milestone and _has_named_title_subject(value)
    )
    return (
        int(milestone_with_named_subject),
        int(named_transaction),
        int(not speculative_milestone),
        *_evidence_text_quality_key(value),
    )


def _has_concrete_canonical_title_milestone(value: str) -> bool:
    """Return true only for milestones stated as facts in the headline."""

    for match in _CANONICAL_TITLE_MILESTONE_RE.finditer(value):
        tail = value[match.end() : match.end() + 16]
        if _CANONICAL_TITLE_SPECULATIVE_MILESTONE_TAIL_RE.match(tail):
            continue
        return True
    return False


def _has_speculative_canonical_title_milestone(value: str) -> bool:
    return any(
        _CANONICAL_TITLE_SPECULATIVE_MILESTONE_TAIL_RE.match(
            value[match.end() : match.end() + 16]
        )
        for match in _CANONICAL_TITLE_MILESTONE_RE.finditer(value)
    )


def _canonical_title_member_quality_key(item: NewsItem) -> tuple:
    """Prefer the freshest same-URL headline, then the strongest same-time title."""

    published_key = _canonical_datetime_sort_key(item.published_at)
    return (
        item.published_at is not None,
        published_key,
        _canonical_title_quality_key(item.title),
        _canonical_member_stable_key(item),
    )


def _canonical_fresh_member_quality_key(item: NewsItem) -> tuple:
    """Keep source and scalar metadata aligned with the freshest URL variant."""

    return (
        item.published_at is not None,
        _canonical_datetime_sort_key(item.published_at),
        _canonical_member_quality_key(item),
    )


def _canonical_datetime_sort_key(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _canonical_clean_url_key(value: str) -> tuple[int, int, str, str]:
    normalized = value.lstrip().lower()
    return (
        0 if normalized.startswith("https://") else 1,
        len(value),
        value.casefold(),
        value,
    )


def _has_named_transaction_title_pattern(value: str) -> bool:
    headline = _without_leading_editorial_tags(value)
    match = re.match(r"^(?P<subject>[^,，]{2,50})[,，]\s*(?P<body>.+)$", headline)
    if not match or not _looks_like_named_title_party(match.group("subject")):
        return False
    action = _CANONICAL_TITLE_ACTION_RE.search(match.group("body"))
    if not action:
        return False
    # Restrict the target to the opening token before the action.  This avoids
    # upgrading strategy headlines such as ``미래 성장동력 위해 신사업 인수``
    # merely because they contain the word ``인수`` later in the sentence.
    target_prefix = match.group("body")[: action.start()].strip()
    target_match = re.match(
        r"^(?:(?:美|英|日|中|獨|佛|加|豪|印)\s*)?"
        r"[\"'‘’“”]?(?P<target>[가-힣A-Za-z][가-힣A-Za-z0-9&.+㈜_-]{1,39})",
        target_prefix,
        flags=re.IGNORECASE,
    )
    return bool(
        target_match
        and _looks_like_named_title_party(target_match.group("target"))
    )


def _has_named_title_subject(value: str) -> bool:
    headline = _without_leading_editorial_tags(value)
    subject = re.split(r"[,，…⋯\s]", headline, maxsplit=1)[0]
    return _looks_like_named_title_party(subject)


def _without_leading_editorial_tags(value: str) -> str:
    return re.sub(r"^(?:\s*\[[^\]]{1,30}\]\s*)+", "", value).strip()


def _looks_like_named_title_party(value: str) -> bool:
    normalized = re.sub(
        r"[^가-힣a-z0-9&.+]",
        "",
        re.sub(r"^(?:美|英|日|中|獨|佛|加|豪|印)\s*", "", value).lower(),
    )
    return (
        len(normalized) >= 2
        and normalized not in _GENERIC_TRANSACTION_PARTY_WORDS
        and bool(re.search(r"[가-힣a-z]", normalized))
    )


def _canonical_member_quality_key(item: NewsItem) -> tuple:
    origin_priority = {
        "dart": 4,
        "direct": 3,
        "direct_source": 3,
        "naver_news": 2,
        "news_search": 1,
    }
    published = _canonical_datetime_sort_key(item.published_at)
    return (
        origin_priority.get(item.origin, 0),
        _canonical_title_quality_key(item.title),
        _evidence_text_quality_key(item.raw_snippet),
        len(item.metadata),
        published,
        _canonical_member_stable_key(item),
    )


def _canonical_member_stable_key(item: NewsItem) -> tuple:
    return (
        canonical_article_url_key(item.url),
        item.url.casefold(),
        item.url,
        item.title.casefold(),
        item.title,
        item.raw_snippet.casefold(),
        item.raw_snippet,
        item.source.casefold(),
        item.source,
        item.origin,
        item.published_at.isoformat() if item.published_at is not None else "",
        _metadata_value_token(item.metadata),
    )


def _canonical_classifier_input_key(item: NewsItem) -> tuple:
    return (
        canonical_article_url_key(item.url),
        item.origin == "system_error",
        _canonical_member_stable_key(item),
    )


def _metadata_string_values(item: NewsItem, key: str) -> list[str]:
    value = item.metadata.get(key)
    if isinstance(value, (list, tuple, set)):
        raw_values = value
    elif value:
        raw_values = [value]
    else:
        raw_values = []
    result: list[str] = []
    for raw_value in raw_values:
        normalized = str(raw_value).strip()
        if normalized and normalized not in result:
            result.append(normalized)
    return result


def _build_collection_audit(
    *,
    mode: str,
    since_hours: int,
    collection_started_at: datetime,
    collection_cutoff_at: datetime,
    generated_at: datetime,
    raw_items: list[NewsItem],
    recent_items: list[NewsItem],
    classified_items: list[ClassifiedItem],
    relevant_items: list[ClassifiedItem],
    canonical_items: list[ClassifiedItem],
    preflight_diagnostics: dict,
    delivery_clusters: list[IssueCluster],
    telegram_delivery_clusters: list[IssueCluster],
    history_candidate_ids: list[str] | None,
    display_event_ids: list[str] | None,
    quality_gate_result: QualityGateResult,
    event_model_v2_shadow: dict[str, object],
    source_statuses: dict[str, dict],
    canonical_merge_diagnostics: dict[str, object] | None = None,
    policy_exclusions: dict[int, str] | None = None,
    item_exclusions: dict[int, str] | None = None,
) -> dict[str, object]:
    recent_raw_ids = {id(item) for item in recent_items}
    classified_by_raw_id = {id(item.item): item for item in classified_items}
    classified_by_canonical_url = {
        canonical_article_url_key(item.item.url): item
        for item in classified_items
        if item.item.origin != "system_error"
        and canonical_article_url_key(item.item.url)
    }
    canonical_owner_by_url: dict[str, NewsItem] = {}
    for item in recent_items:
        canonical_url = canonical_article_url_key(item.url)
        if item.origin == "system_error" or not canonical_url:
            continue
        current = canonical_owner_by_url.get(canonical_url)
        if current is None or _canonical_member_quality_key(item) > (
            _canonical_member_quality_key(current)
        ):
            canonical_owner_by_url[canonical_url] = item
    relevant_ids = {id(item) for item in relevant_items}
    canonical_ids = {id(item) for item in canonical_items}

    item_rows: list[dict[str, object]] = []
    item_outcome_counts: dict[str, int] = {}
    for raw_item in raw_items:
        classified_item = classified_by_raw_id.get(id(raw_item))
        canonical_url = canonical_article_url_key(raw_item.url)
        if (
            classified_item is None
            and raw_item.origin != "system_error"
            and canonical_url
        ):
            classified_item = classified_by_canonical_url.get(canonical_url)
        is_preclassification_duplicate = bool(
            id(raw_item) in recent_raw_ids
            and raw_item.origin != "system_error"
            and canonical_url
            and canonical_owner_by_url.get(canonical_url) is not raw_item
        )
        if id(raw_item) not in recent_raw_ids:
            outcome = "outside_lookback_window"
        elif classified_item is None:
            outcome = "classification_missing"
        elif is_preclassification_duplicate:
            outcome = "canonical_url_duplicate"
        elif isinstance(classified_item.item.metadata.get("editorial_review"), dict):
            outcome = "editorial_review"
        elif id(classified_item) not in relevant_ids:
            outcome = "classifier_irrelevant"
        elif id(classified_item) not in canonical_ids:
            outcome = "canonical_url_duplicate"
        else:
            outcome = "canonical_relevant"
        item_outcome_counts[outcome] = item_outcome_counts.get(outcome, 0) + 1
        reason = (item_exclusions or {}).get(id(classified_item)) if outcome == "classifier_irrelevant" else None
        item_rows.append(
            {
                "title": raw_item.title,
                "url": raw_item.url,
                **({"asset_location": asset} if classified_item is not None and
                   (asset := transaction_asset_location(classified_item.item)) else {}),
                **({"merger_decision_event_id": decision} if classified_item is not None and
                   (decision := classified_item.item.metadata.get("merger_decision_event_id")) else {}),
                **({"title_recovery": deepcopy(raw_item.metadata["title_recovery"])}
                   if isinstance(raw_item.metadata.get("title_recovery"), dict) else {}),
                **({"geography_evidence": deepcopy(classified_item.item.metadata["geography_evidence"])}
                   if classified_item is not None
                   and isinstance(classified_item.item.metadata.get("geography_evidence"), dict) else {}),
                **({"editorial_review": deepcopy(classified_item.item.metadata["editorial_review"])}
                   if classified_item is not None
                   and isinstance(classified_item.item.metadata.get("editorial_review"), dict) else {}),
                "canonical_url": canonical_url,
                "source": raw_item.source,
                "origin": raw_item.origin,
                "published_at": (
                    raw_item.published_at.isoformat()
                    if raw_item.published_at is not None
                    else None
                ),
                "query_provenance": _metadata_string_values(
                    raw_item,
                    "query_provenance",
                ),
                "collection_passes": _metadata_string_values(
                    raw_item,
                    "collection_passes",
                ),
                "outcome": outcome,
                **({"exclusion_reason": reason} if reason else {}),
                "classification": (
                    {
                        "relevant": id(classified_item) in relevant_ids,
                        "stage": classified_item.stage,
                        "event_type": classified_item.event_type,
                        "deal_status": classified_item.deal_status,
                        "geography": classified_item.geography,
                        "story_role": classified_item.story_role,
                        "score": classified_item.score,
                    }
                    if classified_item is not None
                    else None
                ),
            }
        )

    eligible_ids = {
        history_event_id(cluster) for cluster in telegram_delivery_clusters
    }
    history_ids = (
        set(history_candidate_ids) if history_candidate_ids is not None else None
    )
    selected_ids = set(display_event_ids or [])
    quality_review_ids = set(quality_gate_result.quarantined_event_ids)
    quality_public_ids = set(quality_gate_result.public_event_ids)
    quality_candidate_ids = selected_ids.union(quality_review_ids)
    selection_exclusions = {
        str(row["event_id"]): row
        for row in source_statuses.get("selection", {}).get("excluded_events", [])
        if row.get("event_id")
    }
    event_rows: list[dict[str, object]] = []
    event_outcome_counts: dict[str, int] = {}
    for cluster in delivery_clusters:
        event_id = history_event_id(cluster)
        policy_reason = (policy_exclusions or {}).get(id(cluster))
        eligible = event_id in eligible_ids and not policy_reason
        if not eligible:
            outcome = "telegram_policy_excluded"
        elif history_ids is None:
            outcome = (
                "quality_review"
                if event_id in quality_review_ids
                else "selected_for_delivery"
                if event_id in selected_ids
                else "section_or_total_policy_excluded"
                if event_id in quality_public_ids
                else "telegram_eligible_no_history_filter"
            )
        elif event_id not in history_ids:
            outcome = "history_unchanged"
        elif event_id in quality_review_ids:
            outcome = "quality_review"
        elif event_id not in selected_ids:
            outcome = "section_or_total_policy_excluded"
        else:
            outcome = "selected_for_delivery"
        selection = selection_exclusions.get(event_id, {}) if eligible else {}
        selection_reason = str(selection.get("reason") or "")
        exclusion_reason = policy_reason or selection.get("policy_reason") or selection_reason
        if outcome == "section_or_total_policy_excluded" and selection_reason not in {"", "section_cap", "total_cap", "overseas_cap"}:
            outcome = selection_reason
        event_outcome_counts[outcome] = event_outcome_counts.get(outcome, 0) + 1
        event_rows.append(
            {
                "event_id": event_id,
                "title": cluster.representative.item.title,
                "article_count": len(cluster.items),
                "telegram_eligible": eligible,
                "history_status": (
                    "not_evaluated" if not eligible or history_ids is None
                    else "candidate" if event_id in history_ids else "unchanged"
                ),
                "outcome": outcome,
                **({"exclusion_reason": exclusion_reason} if exclusion_reason else {}),
            }
        )

    history_candidate_count = (
        len(history_candidate_ids) if history_candidate_ids is not None else None
    )
    history_unchanged_count = (
        len(eligible_ids - set(history_candidate_ids))
        if history_candidate_ids is not None
        else None
    )
    selected_count = len(display_event_ids) if display_event_ids is not None else None
    section_policy_excluded_count = (
        event_outcome_counts.get("section_or_total_policy_excluded", 0)
        if display_event_ids is not None else None
    )
    merge_diagnostics = canonical_merge_diagnostics or {
        "input_count": len(recent_items),
        "output_count": len(classified_items),
        "duplicates_collapsed": 0,
        "duplicate_group_count": 0,
        "duplicate_groups": [],
    }
    return {
        "schema_version": 1,
        "mode": mode,
        "collection_started_at": collection_started_at.isoformat(),
        "collection_cutoff_at": collection_cutoff_at.isoformat(),
        "generated_at": generated_at.isoformat(),
        "lookback_hours": since_hours,
        "counts": {
            "raw_collected": len(raw_items),
            "raw_articles": sum(
                item.origin != "system_error" for item in raw_items
            ),
            "system_errors": sum(
                item.origin == "system_error" for item in raw_items
            ),
            "recent_after_time_filter": len(recent_items),
            "governance_analysis_recovered": sum(
                item.metadata.get("lookback_recovery")
                == "governance_analysis"
                for item in recent_items
            ),
            "outside_lookback": len(raw_items) - len(recent_items),
            "standard_outside_lookback": len(raw_items)
            - len(recent_items)
            + sum(
                item.metadata.get("lookback_recovery")
                == "governance_analysis"
                for item in recent_items
            ),
            "classified": len(classified_items),
            "classification_input_canonical_items": int(
                merge_diagnostics.get("output_count", len(classified_items))
            ),
            "preclassification_canonical_url_duplicates_collapsed": int(
                merge_diagnostics.get("duplicates_collapsed", 0)
            ),
            "relevance_passed": len(relevant_items),
            "relevance_excluded": len(classified_items) - len(relevant_items),
            "canonical_relevant": len(canonical_items),
            "canonical_url_duplicates_collapsed": int(
                preflight_diagnostics.get(
                    "canonical_url_duplicates_collapsed",
                    0,
                )
            ),
            "delivery_events": len(delivery_clusters),
            "telegram_eligible_events": len(telegram_delivery_clusters),
            "telegram_policy_excluded": (
                len(delivery_clusters) - len(telegram_delivery_clusters)
            ),
            "history_candidates": history_candidate_count,
            "history_unchanged": history_unchanged_count,
            "delivery_selected": selected_count,
            "quality_gate_candidates": (
                len(quality_gate_result.public_event_ids)
                + len(quality_gate_result.review_entries)
            ),
            "quality_review": len(quality_gate_result.review_entries),
            "quality_gate_public": len(quality_gate_result.public_event_ids),
            "quality_gate_semantic_duplicate_groups": len(
                quality_gate_result.duplicate_groups
            ),
            "section_or_total_policy_excluded": section_policy_excluded_count,
            "post_quality_visibility_excluded": sum(
                event_outcome_counts.get(reason, 0)
                for reason in ("no_visible_material_delta", "low_value_dart_correction", "publication_eligibility", "editorial_hold")
            ),
        },
        "item_outcome_counts": item_outcome_counts,
        "event_outcome_counts": event_outcome_counts,
        "source_statuses": source_statuses,
        "canonical_url_duplicate_groups": preflight_diagnostics.get(
            "canonical_url_duplicate_groups",
            [],
        ),
        "preclassification_canonical_url_duplicate_groups": (
            merge_diagnostics.get("duplicate_groups", [])
        ),
        "items": item_rows,
        "events": event_rows,
        "quality_review": [
            entry.to_dict() for entry in quality_gate_result.review_entries
        ],
        "quality_gate_duplicate_groups": quality_gate_result.duplicate_groups,
        "event_model_v2_shadow": {
            "artifact": (
                "event_model_v2_shadow.json"
                if event_model_v2_shadow.get("artifact_written")
                else None
            ),
            "status": event_model_v2_shadow.get("status", "error"),
            "coverage_status": event_model_v2_shadow.get(
                "coverage_status",
                "unavailable",
            ),
            "counts": event_model_v2_shadow.get("counts", {}),
        },
    }


def _is_recent_item(item: NewsItem, cutoff: datetime) -> bool:
    # A provider timestamp is the authoritative publication time.  Some
    # publishers keep an older drafting date in an otherwise current article
    # URL (for example The Bell's ``key=YYYYMMDD...`` values).  Letting that
    # URL date override a valid timestamp silently drops newly published
    # stories from the lookback window.
    if item.published_at is not None:
        return item.published_at >= cutoff
    if item.origin == "direct_source" and item.published_at is None:
        return False

    # URL dates are only a fallback for sources that did not supply a usable
    # publication timestamp.
    url_date = _date_from_article_url(item.url)
    if url_date is not None and url_date < cutoff.astimezone(KST).date():
        return False
    return True


def _is_governance_analysis_recovery_item(
    item: NewsItem,
    recovery_cutoff: datetime,
) -> bool:
    """Recover only specialist governance analysis delayed by search indexing."""

    if (
        item.origin == "system_error"
        or item.published_at is None
        or item.published_at < recovery_cutoff
    ):
        return False
    queries = _metadata_string_values(item, "query_provenance")
    if not any(
        any(
            term in query.lower()
            for term in ("승계", "지배구조", "계열분리", "독립경영")
        )
        for query in queries
    ):
        return False
    return is_material_governance_analysis(
        item.title,
        item.raw_snippet,
        source=item.source,
        url=item.url,
    )


def _date_from_article_url(url: str) -> date | None:
    return safe_article_url_date(url)


def _select_top_items(
    items: list,
    top_count: int,
    *,
    clusters: list[IssueCluster] | None = None,
) -> list:
    if top_count <= 0:
        return []
    ranked_clusters = sorted(
        coalesce_history_event_clusters(clusters if clusters is not None else items),
        key=_top_cluster_sort_key,
        reverse=True,
    )
    candidates = [cluster for cluster in ranked_clusters
                  if _is_top_item_candidate(_cluster_primary_item(cluster))]
    selected: list[IssueCluster] = []
    section_counts: dict[str, int] = {}
    domestic_count = 0
    while candidates and len(selected) < min(5, top_count):
        def priority(cluster: IssueCluster) -> tuple:
            base = _top_cluster_sort_key(cluster)
            section = public_cluster_section(cluster)
            domestic = public_cluster_geography(cluster) == "domestic"
            # Small editorial bonuses break close importance scores. They do
            # not force a weak item into the overview just to fill a section.
            diversity = 12 if section not in section_counts else -6 * section_counts[section]
            domestic_bonus = 10 if domestic and domestic_count < 3 else 0
            return (base[0] + diversity + domestic_bonus, *base[1:])
        chosen = max(candidates, key=priority)
        candidates.remove(chosen)
        selected.append(chosen)
        section = public_cluster_section(chosen)
        section_counts[section] = section_counts.get(section, 0) + 1
        domestic_count += public_cluster_geography(chosen) == "domestic"
    return [_cluster_primary_item(cluster) for cluster in selected]


def _is_top_item_candidate(item) -> bool:
    event_type = effective_event_type(item)
    story_role = effective_story_role(item)
    if item.deal_status == "rumor":
        return False
    if item.item.origin == "dart":
        parties = explicit_transaction_company_keys(item)
        return len(parties) >= 2 and not re.search(r"기재정정|첨부정정", item.item.title)
    if event_type == EVENT_MNA:
        return story_role in {"transaction", "status_update"} and _has_core_headline_materiality(item)
    title = item.item.title
    if event_type in {"minority_equity", "startup_funding"}:
        return bool(re.search(r"지분\s*투자|투자\s*유치|시리즈|프리\s*A", title, re.I)) and not bool(re.search(r"추진|검토|목표|모집|투자쇼", title))
    if event_type == "ipo":
        return bool(re.search(r"상장.{0,12}(?:신청|승인|완료)|상장예비심사", title))
    if event_type == "governance":
        return bool(re.search(r"지분.{0,12}(?:증여|상속)|계열\s*분리|경영권\s*분쟁|주주제안|법.{0,10}(?:통과|공포|시행)", title))
    return False


def _has_core_headline_materiality(item) -> bool:
    """Require an explicit milestone or material scale for the core shortlist.

    The core section is allowed to contain fewer than three cards. A generic
    strategy or synergy update stays in the full domestic section unless the
    current headline states a concrete process milestone or a large deal size.
    """

    title = item.item.title.lower()
    if is_fund_closing_context(item.item.title):
        return False
    # Search headlines can describe the buyer as the target's "new owner"
    # while the trusted article summary carries the explicit preferred-bidder
    # milestone.  The classifier only emits this tag after excluding
    # tentative wording such as "선정 유력", so it is safe to use for the
    # domestic core without forcing every generic ongoing deal into it.
    if "우선협상대상자 선정" in item.tags:
        return True
    milestone_terms = (
        "계약 체결",
        "본계약",
        "인수 계약",
        "매각 계약",
        "합병 계약",
        "주식양수도 계약",
        "거래 종결",
        "인수 완료",
        "매각 완료",
        "합병 완료",
        "인수 결정",
        "매각 결정",
        "합병 결정",
        "합병 결의",
        "우선협상대상자",
        "우협",
        "본입찰",
        "예비입찰",
        "공개매각",
        "공개 매각",
        "공개매수",
        "실사 착수",
        "실사 돌입",
        "매각 추진",
        "인수 추진",
        "투자설명서 발송",
        "IM 발송",
        "티저레터 발송",
        "매각 검토",
        "인수 검토",
        "매각 무산",
        "인수 무산",
        "협상 결렬",
        "거래 철회",
        "매각 철회",
    )
    if any(term in title for term in milestone_terms):
        return True
    if (
        is_named_business_transfer_transaction(item.item.title)
        and re.search(
            r"(?:올해|내년|연내|연말|상반기|하반기).{0,48}"
            r"(?:사업부|사업부문|특수사업부|영업부문|사업).{0,24}"
            r"(?:인수|양수|매각|양도)",
            title,
        )
    ):
        # Keep the pipeline shortlist gate aligned with the renderer's core
        # policy.  A named operating-unit transfer with a current dated
        # timetable is concrete even when the headline omits the word 추진.
        return True
    # A signed or completed transaction is independently material.  The broad
    # confirmed stage alone is not enough for live articles: analytical pieces
    # can inherit it merely by discussing an already-confirmed acquisition.
    if item.deal_status in {
        "signed",
        "completed",
        "failed",
    }:
        return True
    if (
        item.stage == "확정 딜/공시"
        and (
            item.item.origin not in {"naver_news", "direct"}
            or item.item.published_at is None
        )
    ):
        return True
    has_transaction_action = any(
        term in title for term in ("인수", "매각", "합병", "공개매수", "경영권")
    )
    return (
        has_transaction_action
        and not has_non_transaction_amount_context(item.item.title)
        and _transaction_materiality_won(item.item.title) >= 100_000_000_000
    )


def _merge_same_company_merger_dart_clusters(
    clusters: list[IssueCluster],
) -> tuple[list[IssueCluster], int]:
    """Attach a DART-only merger card to one unambiguous news card.

    This narrow bridge covers cases where the news classifier calls a SPAC
    merger an IPO event while the filing classifier calls the same legal
    action an M&A event.  It deliberately requires an exact shared company,
    explicit merger language on both sides, and exactly one news-side match.
    """

    merged = list(clusters)
    merged_count = 0
    dart_clusters = [
        cluster
        for cluster in list(merged)
        if cluster.items
        and all(item.item.origin == "dart" for item in cluster.items)
        and _cluster_has_merger_signal(cluster, filing=True)
    ]
    for dart_cluster in dart_clusters:
        if dart_cluster not in merged:
            continue
        candidates = [
            cluster
            for cluster in merged
            if cluster is not dart_cluster
            and any(item.item.origin != "dart" for item in cluster.items)
            and _cluster_has_merger_signal(cluster, filing=False)
            and _cluster_explicit_merger_news_company_keys(cluster).intersection(
                _cluster_company_keys(dart_cluster)
            )
            and _clusters_have_compatible_counterparties(
                dart_cluster,
                cluster,
            )
            and _clusters_share_delivery_day(dart_cluster, cluster)
        ]
        if len(candidates) != 1:
            continue
        news_cluster = candidates[0]
        members = list(news_cluster.items)
        known = {id(item) for item in members}
        members.extend(
            item for item in dart_cluster.items if id(item) not in known
        )
        combined = IssueCluster(
            key=news_cluster.key,
            representative=news_cluster.representative,
            items=members,
        )
        combined.representative = _cluster_primary_item(combined)
        target_index = merged.index(news_cluster)
        merged[target_index] = combined
        merged.remove(dart_cluster)
        merged_count += 1
    return merged, merged_count


def _merge_same_company_equity_dart_clusters(
    clusters: list[IssueCluster],
) -> tuple[list[IssueCluster], int]:
    """Attach an equity acquisition/disposal filing to one matching news card.

    OpenDART occasionally exposes only the issuer and an individual counterparty
    while news names the actual target. We therefore bridge on the exact issuer,
    compatible direction and publication day, but only when there is exactly
    one possible news cluster. Ambiguous same-issuer filings stay separate.
    """

    merged = list(clusters)
    merged_count = 0
    dart_clusters = [
        cluster
        for cluster in list(merged)
        if cluster.items
        and all(item.item.origin == "dart" for item in cluster.items)
        and _dart_equity_action(cluster)
    ]
    for dart_cluster in dart_clusters:
        if dart_cluster not in merged:
            continue
        action = _dart_equity_action(dart_cluster)
        issuer_keys = _dart_cluster_issuer_keys(dart_cluster)
        if not action or not issuer_keys:
            continue
        candidates = [
            cluster
            for cluster in merged
            if cluster is not dart_cluster
            and any(item.item.origin != "dart" for item in cluster.items)
            and (action in _news_equity_actions(cluster)
                 or (action == "purchase" and _filing_confirms_stake_investment(dart_cluster, cluster)
                     and not any(other is not dart_cluster and _dart_equity_action(other) == "purchase"
                                 and _filing_confirms_stake_investment(other, cluster) for other in dart_clusters)))
            and issuer_keys.intersection(_cluster_company_keys(cluster))
            and _clusters_share_delivery_day(dart_cluster, cluster)
            and _equity_bridge_evidence_matches(
                dart_cluster,
                cluster,
                issuer_keys,
            )
        ]
        if not candidates:
            candidates = _cross_role_equity_bridge_candidates(
                dart_cluster,
                merged,
            )
        if len(candidates) != 1:
            continue
        news_cluster = candidates[0]
        members = list(news_cluster.items)
        known = {id(item) for item in members}
        for item in dart_cluster.items:
            item.item.metadata["supporting_delivery_evidence"] = True
        members.extend(
            item for item in dart_cluster.items if id(item) not in known
        )
        combined = IssueCluster(
            key=news_cluster.key,
            representative=news_cluster.representative,
            items=members,
        )
        combined.representative = _cluster_primary_item(combined)
        target_index = merged.index(news_cluster)
        merged[target_index] = combined
        merged.remove(dart_cluster)
        merged_count += 1
    return merged, merged_count


def _cross_role_equity_bridge_candidates(
    dart_cluster: IssueCluster,
    clusters: list[IssueCluster],
) -> list[IssueCluster]:
    """Match a seller filing to buyer-led acquisition news by exact target.

    A disposal filing is keyed by ``seller + target`` while acquisition news
    is normally keyed by ``buyer + target``.  The two therefore cannot meet
    through the issuer bridge above.  This fallback is deliberately strict:
    the filing must expose a structured target, the news must describe a
    confirmed acquisition and name one buyer/target pair in the headline.
    Target-only matching is confined to the same KST day and one unique
    candidate.  Strong counterparty/amount evidence may cross the adjacent
    midnight boundary within 36 hours and can disambiguate otherwise identical
    target candidates; target-only ambiguity is never guessed.
    """

    if _dart_equity_action(dart_cluster) != "sale":
        return []

    explicit_targets = _dart_explicit_target_keys(dart_cluster)
    if not explicit_targets:
        return []

    base_candidates: list[tuple[IssueCluster, str, str]] = []
    for cluster in clusters:
        if cluster is dart_cluster or not any(
            item.item.origin != "dart" for item in cluster.items
        ):
            continue
        if not _clusters_within_cross_role_window(dart_cluster, cluster):
            continue
        pairs = _news_confirmed_acquisition_pairs(cluster)
        matching_pairs = {
            pair for pair in pairs if pair[1] in explicit_targets
        }
        if len(matching_pairs) != 1:
            continue
        buyer, target = next(iter(matching_pairs))
        base_candidates.append((cluster, buyer, target))

    strong_candidates = [
        cluster
        for cluster, buyer, target in base_candidates
        if _cross_role_equity_extra_evidence_matches(
            dart_cluster,
            cluster,
            buyer,
            target,
        )
    ]
    if len(strong_candidates) == 1:
        return strong_candidates
    if strong_candidates:
        return []
    same_day_candidates = [
        cluster
        for cluster, _buyer, _target in base_candidates
        if _clusters_share_strict_delivery_day(dart_cluster, cluster)
    ]
    if len(same_day_candidates) == 1:
        return same_day_candidates
    return []


def _news_confirmed_acquisition_pairs(
    cluster: IssueCluster,
) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for item in cluster.items:
        if (
            item.item.origin == "dart"
            or effective_event_type(item) != EVENT_MNA
            or item.deal_status not in {"signed", "announced", "completed"}
        ):
            continue
        title = re.sub(
            r"^\s*(?:\[[^\]]+\]\s*)+",
            "",
            item.item.title,
        ).strip()
        match = re.match(
            r"^(?P<buyer>[^,，]{2,60})[,，]\s*"
            r"(?P<target>.+?)\s+"
            r"(?:경영권\s+|지분\s+|주식\s+)?"
            r"(?:인수|취득|양수|매입)(?:\s|본계약|계약|완료|확정|결정|…|\.\.\.|$)",
            title,
            flags=re.IGNORECASE,
        )
        if not match:
            continue
        explicit_companies = explicit_transaction_company_keys(item)
        buyer_keys = _company_keys_in_text(
            explicit_companies,
            match.group("buyer"),
        )
        target_keys = _company_keys_in_text(
            explicit_companies,
            match.group("target"),
        )
        if len(buyer_keys) != 1 or len(target_keys) != 1:
            continue
        buyer = next(iter(buyer_keys))
        target = next(iter(target_keys))
        if buyer != target:
            pairs.add((buyer, target))
    return pairs


def _company_keys_in_text(
    company_keys: set[str],
    text: str,
) -> set[str]:
    compact_text = re.sub(r"[^0-9a-z가-힣]", "", text.lower())
    return {
        company
        for company in company_keys
        if len(company) >= 2
        and re.sub(r"[^0-9a-z가-힣]", "", company.lower()) in compact_text
    }


def _cross_role_equity_extra_evidence_matches(
    dart_cluster: IssueCluster,
    news_cluster: IssueCluster,
    buyer: str,
    target: str,
) -> bool:
    if buyer in _dart_buyer_or_counterparty_keys(dart_cluster):
        return True

    dart_amounts = _dart_structured_transaction_amounts(dart_cluster)
    news_amounts = _news_target_transaction_amounts(news_cluster, target)
    return any(
        abs(dart_amount - news_amount)
        / max(dart_amount, news_amount)
        <= 0.05
        for dart_amount in dart_amounts
        for news_amount in news_amounts
    )


def _dart_buyer_or_counterparty_keys(cluster: IssueCluster) -> set[str]:
    values: set[str] = set()
    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        metadata = item.item.metadata
        candidates: list[object] = [
            metadata.get("buyer"),
            metadata.get("counterparty"),
            metadata.get("transferee"),
            metadata.get("acquirer"),
        ]
        roles = metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            for role in ("buyer", "counterparty", "transferee", "acquirer"):
                role_values = roles.get(role)
                if isinstance(role_values, list):
                    candidates.extend(role_values)
                elif role_values:
                    candidates.append(role_values)
        for candidate in candidates:
            canonical = canonical_company_name(str(candidate or ""))
            if canonical and len(canonical) >= 2:
                values.add(canonical)
    return values


def _news_target_transaction_amounts(
    cluster: IssueCluster,
    target: str,
) -> set[float]:
    values: set[float] = set()
    compact_target = re.sub(r"[^0-9a-z가-힣]", "", target.lower())
    for item in cluster.items:
        if item.item.origin == "dart":
            continue
        fragments = [item.item.title]
        fragments.extend(
            fragment.strip()
            for fragment in re.split(r"[.!?\n]", item.item.raw_snippet or "")
            if fragment.strip()
        )
        for fragment in fragments:
            compact_fragment = re.sub(
                r"[^0-9a-z가-힣]",
                "",
                fragment.lower(),
            )
            if compact_target not in compact_fragment or not any(
                term in compact_fragment
                for term in ("인수", "취득", "양수", "매입")
            ):
                continue
            amount = _transaction_materiality_won(fragment)
            if amount > 0:
                values.add(amount)
    return values


def _clusters_share_strict_delivery_day(
    first: IssueCluster,
    second: IssueCluster,
) -> bool:
    first_dates = {
        item.item.published_at.astimezone(KST).date()
        for item in first.items
        if item.item.published_at is not None
    }
    second_dates = {
        item.item.published_at.astimezone(KST).date()
        for item in second.items
        if item.item.published_at is not None
    }
    return bool(first_dates and second_dates and first_dates.intersection(second_dates))


def _clusters_within_cross_role_window(
    first: IssueCluster,
    second: IssueCluster,
    *,
    max_hours: int = 36,
) -> bool:
    first_times = [
        item.item.published_at
        for item in first.items
        if item.item.published_at is not None
    ]
    second_times = [
        item.item.published_at
        for item in second.items
        if item.item.published_at is not None
    ]
    return any(
        abs((left - right).total_seconds()) <= max_hours * 60 * 60
        and abs(
            (
                left.astimezone(KST).date()
                - right.astimezone(KST).date()
            ).days
        )
        <= 1
        for left in first_times
        for right in second_times
    )


def _dart_equity_action(cluster: IssueCluster) -> str:
    compact = " ".join(_compact_item_text(item) for item in cluster.items)
    if any(
        term in compact
        for term in (
            "타법인주식및출자증권처분결정",
            "타법인주식및출자증권양도결정",
            "주식양도결정",
        )
    ):
        return "sale"
    if any(
        term in compact
        for term in (
            "타법인주식및출자증권취득결정",
            "타법인주식및출자증권양수결정",
            "주식양수결정",
        )
    ):
        return "purchase"
    return ""


def _filing_confirms_stake_investment(filing: IssueCluster, news: IssueCluster) -> bool:
    # "지분 투자" alone also describes plans. Only attach a filing to
    # completed investment coverage with the same directional pair and day.
    dates = {row.item.published_at.astimezone(KST).date() for row in filing.items if row.item.published_at}
    issuers, targets = _dart_cluster_issuer_keys(filing), _dart_explicit_target_keys(filing)
    if len(issuers) != 1 or len(targets) != 1 or issuers == targets:
        return False
    filing_amounts = _dart_structured_transaction_amounts(filing)
    for row in news.items:
        title = row.item.title
        if (row.item.origin == "dart" or not row.item.published_at or row.item.published_at.astimezone(KST).date() not in dates
            or not re.search(r"지분\s*투자", title) or re.search(r"추진|검토|예정|계획", title)
            or not re.search(r"주주\s*(?:등극|올라)|(?:지분|주식).{0,12}(?:확보|취득|인수\s*완료)", title)):
            continue
        roles = row.item.metadata.get("transaction_party_roles") or {}
        if not isinstance(roles, dict):
            continue
        amount = _transaction_materiality_won(title)
        if amount and filing_amounts and not any(abs(value - amount) <= value * 0.01 for value in filing_amounts):
            continue

        def names(role: str) -> set[str]:
            values = roles.get(role) or []
            if not isinstance(values, (tuple, list)):
                return set()
            return {canonical_company_name(v) for v in values if isinstance(v, str) and v in title}

        if names("buyer") == issuers and names("target") == targets:
            return True
    return False


def _news_equity_actions(cluster: IssueCluster) -> set[str]:
    actions: set[str] = set()
    for item in cluster.items:
        if item.item.origin == "dart":
            continue
        title = re.sub(r"\s+", "", item.item.title.lower())
        if re.search(
            r"(?:지분|주식|경영권).{0,18}(?:매각|양도|처분)",
            title,
        ):
            actions.add("sale")
        if re.search(
            r"(?:지분|주식|경영권).{0,18}(?:인수|취득|양수|매입)",
            title,
        ):
            actions.add("purchase")
    if _news_explicit_equity_buyer_keys(cluster):
        # ``A가 지분을 B에 매각`` is seller-led wording for B's purchase.
        # Retain both directions so B's acquisition filing can attach to the
        # same news card when B is stated explicitly in the headline.
        actions.add("purchase")
    return actions


def _news_explicit_equity_buyer_keys(cluster: IssueCluster) -> set[str]:
    buyers: set[str] = set()
    for item in cluster.items:
        if item.item.origin == "dart":
            continue
        for match in re.finditer(
            r"(?P<buyer>[가-힣A-Za-z0-9&.㈜-]{2,40})(?:에|에게)\s*"
            r"(?:지분|주식|경영권)?\s*(?:매각|양도|처분)",
            item.item.title,
            flags=re.IGNORECASE,
        ):
            buyer = canonical_company_name(match.group("buyer"))
            if buyer and len(buyer) >= 3:
                buyers.add(buyer)
    return buyers


def _dart_cluster_issuer_keys(cluster: IssueCluster) -> set[str]:
    issuers: set[str] = set()
    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        title_issuer = re.split(r"\s+-\s+", item.item.title, maxsplit=1)[0]
        candidates = [
            title_issuer,
            item.item.metadata.get("corp_name"),
            item.item.metadata.get("issuer"),
        ]
        for candidate in candidates:
            canonical = canonical_company_name(str(candidate or ""))
            if canonical and len(canonical) >= 3:
                issuers.add(canonical)
    return issuers


def _clusters_have_compatible_counterparties(
    dart_cluster: IssueCluster,
    news_cluster: IssueCluster,
) -> bool:
    issuer_keys = _dart_cluster_issuer_keys(dart_cluster)
    dart_counterparties = _cluster_company_keys(dart_cluster) - issuer_keys
    news_counterparties = _cluster_company_keys(news_cluster) - issuer_keys
    if (
        dart_counterparties
        and news_counterparties
        and dart_counterparties.intersection(news_counterparties)
    ):
        return True
    # A SPAC can have only one active merger target. A same-day, unambiguous
    # company-merger filing is therefore a safe supporting bridge even when
    # the filing list omits its target. Non-SPAC issuers must name a matching
    # counterparty on both sides.
    return (
        not dart_counterparties
        and any("스팩" in issuer or "spac" in issuer for issuer in issuer_keys)
    )


def _news_headline_sale_subject_keys(news_cluster: IssueCluster) -> tuple[set[str], set[str]]:
    """Companies named by news headlines, and those whose own control is for sale."""
    named: set[str] = set()
    for_sale: set[str] = set()
    for item in news_cluster.items:
        if item.item.origin == "dart":
            continue
        candidates = item.item.metadata.get("company_candidates_by_source")
        title_names = {
            canonical_company_name(str(value))
            for value in (candidates.get("title", []) if isinstance(candidates, dict) else [])
        } - {""}
        named.update(title_names)
        if re.search(r"매각|매물|판다|팔아|팔기|새\s*주인|인수전|인수\s*후보", item.item.title):
            for_sale.update(title_names)
    return named, for_sale


def _equity_bridge_evidence_matches(
    dart_cluster: IssueCluster,
    news_cluster: IssueCluster,
    issuer_keys: set[str],
) -> bool:
    explicit_targets = _dart_explicit_target_keys(dart_cluster)
    headline_named, headline_for_sale = _news_headline_sale_subject_keys(news_cluster)
    if (explicit_targets and issuer_keys.intersection(headline_for_sale)
            and not explicit_targets.intersection(headline_named)):
        # 11/25: coverage of 다올투자증권's own sale mentioned, as background,
        # its purchase of more 다올저축은행 shares. The company being sold buying
        # another company is a different transaction, not this card's filing.
        return False
    if issuer_keys.intersection(
        _news_explicit_equity_buyer_keys(news_cluster)
    ):
        return True
    dart_counterparties = _cluster_company_keys(dart_cluster) - issuer_keys
    news_counterparties = _cluster_company_keys(news_cluster) - issuer_keys
    explicit_targets = _dart_explicit_target_keys(dart_cluster)
    if explicit_targets:
        # A disclosed target is stronger than an equal headline amount.
        # Never let amount coincidence merge target X with target Y.
        return bool(explicit_targets.intersection(news_counterparties))
    if dart_counterparties.intersection(news_counterparties):
        return True

    dart_amounts = _dart_structured_transaction_amounts(dart_cluster)
    news_amounts = {
        amount
        for item in news_cluster.items
        if item.item.origin != "dart"
        if (amount := _transaction_materiality_won(item.item.title)) > 0
    }
    return any(
        abs(dart_amount - news_amount)
        / max(dart_amount, news_amount)
        <= 0.05
        for dart_amount in dart_amounts
        for news_amount in news_amounts
    )


def _dart_explicit_target_keys(cluster: IssueCluster) -> set[str]:
    targets: set[str] = set()
    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        metadata = item.item.metadata
        candidates: list[object] = [
            metadata.get("target"),
            metadata.get("target_company"),
        ]
        material_fields = metadata.get("transaction_material_fields")
        if isinstance(material_fields, dict):
            candidates.append(material_fields.get("target"))
        roles = metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            role_targets = roles.get("target")
            if isinstance(role_targets, list):
                candidates.extend(role_targets)
            elif role_targets:
                candidates.append(role_targets)
        for candidate in candidates:
            canonical = canonical_company_name(str(candidate or ""))
            if canonical and len(canonical) >= 2:
                targets.add(canonical)
    return targets


def _dart_structured_transaction_amounts(
    cluster: IssueCluster,
) -> set[float]:
    values: set[float] = set()
    for item in cluster.items:
        if item.item.origin != "dart":
            continue
        metadata = item.item.metadata
        is_correction = bool(metadata.get("dart_is_correction"))
        # In correction filings the top-level value can come from the
        # ``정정 전`` column.  Use only structured ``정정 후`` material fields
        # for a target-less news/DART amount bridge.
        candidates = (
            []
            if is_correction
            else [metadata.get("transaction_value")]
        )
        material_fields = metadata.get("transaction_material_fields")
        if isinstance(material_fields, dict):
            candidates.extend(
                material_fields.get(field)
                for field in (
                    "transaction_amount",
                    "transaction_value",
                    "disposal_amount",
                    "acquisition_amount",
                )
            )
        for candidate in candidates:
            normalized = re.sub(r"[^0-9.]", "", str(candidate or ""))
            if not normalized:
                continue
            try:
                amount = float(normalized)
            except ValueError:
                continue
            if amount > 0:
                values.add(amount)
    return values


def _clusters_share_delivery_day(
    first: IssueCluster,
    second: IssueCluster,
) -> bool:
    first_dates = {
        item.item.published_at.astimezone(KST).date()
        for item in first.items
        if item.item.published_at is not None
    }
    second_dates = {
        item.item.published_at.astimezone(KST).date()
        for item in second.items
        if item.item.published_at is not None
    }
    if not first_dates or not second_dates:
        return not first_dates and not second_dates
    return any(
        abs((left - right).days) <= 1
        for left in first_dates
        for right in second_dates
    )


def _cluster_has_merger_signal(
    cluster: IssueCluster,
    *,
    filing: bool,
) -> bool:
    if filing:
        return any(
            "회사합병결정" in _compact_item_text(item)
            or (
                "합병결정" in _compact_item_text(item)
                and "합병등종료보고서" not in _compact_item_text(item)
            )
            for item in cluster.items
        )
    return any(
        item.item.origin != "dart"
        and _news_item_has_explicit_merger_signal(item)
        for item in cluster.items
    )


def _compact_item_text(item) -> str:
    return re.sub(
        r"\s+",
        "",
        f"{item.item.title} {item.item.raw_snippet}".lower(),
    )


def _news_item_has_explicit_merger_signal(item) -> bool:
    title = re.sub(r"\s+", "", item.item.title.lower())
    transaction_type = str(
        item.item.metadata.get("transaction_type") or ""
    ).strip().lower()
    return "합병" in title or transaction_type == "merger"


def _cluster_explicit_merger_news_company_keys(
    cluster: IssueCluster,
) -> set[str]:
    values: set[str] = set()
    for item in cluster.items:
        if (
            item.item.origin == "dart"
            or not _news_item_has_explicit_merger_signal(item)
        ):
            continue
        values.update(explicit_transaction_company_keys(item))
    return {
        value
        for value in values
        if value not in {"spac", "스팩"} and len(value) >= 3
    }


def _cluster_company_keys(cluster: IssueCluster) -> set[str]:
    values: set[str] = set()
    for item in cluster.items:
        debug = issue_debug(item)
        candidates = list(debug.get("canonical_entities", []))
        metadata_companies = item.item.metadata.get("companies", [])
        if isinstance(metadata_companies, list):
            candidates.extend(metadata_companies)
        for candidate in candidates:
            canonical = canonical_company_name(str(candidate))
            if (
                canonical
                and canonical not in {"spac", "스팩"}
                and len(canonical) >= 3
            ):
                values.add(canonical)
    return values


def _cluster_primary_item(cluster: IssueCluster):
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
    if cluster.representative in candidates:
        return cluster.representative
    return max(candidates, key=_cluster_item_sort_key)


def _cluster_item_sort_key(item):
    return representative_sort_key(item)


def _top_cluster_sort_key(cluster: IssueCluster) -> tuple[int, int, int, int, datetime]:
    primary = _cluster_primary_item(cluster)
    # Core ranking must be based on facts asserted by a current headline.
    # Search snippets frequently recap an older price or a different comparison
    # deal, which previously let stale/background amounts promote a weak card
    # into the domestic core.
    texts = [item.item.title for item in cluster.items]
    materiality = max((_transaction_materiality_won(text) for text in texts), default=0)
    materiality_points = _materiality_points(materiality)
    confirmed = any(
        item.stage == "확정 딜/공시"
        and effective_story_role(item) in {"transaction", "status_update"}
        for item in cluster.items
    )
    max_entities = max((len(issue_debug(item)["canonical_entities"]) for item in cluster.items), default=0)
    party_points = 14 if max_entities >= 2 else 6 if max_entities == 1 else 0
    news_sources = {
        item.item.source.strip().lower()
        for item in cluster.items
        if item.item.origin != "dart" and item.item.source.strip()
    }
    evidence_points = min(12, max(0, len(news_sources) - 1) * 3)
    if any(item.item.origin == "dart" for item in cluster.items):
        evidence_points += 8
    quality_points = min(14, max(0, representative_quality(primary)) // 7)
    editorial_score = (
        (30 if confirmed else 0)
        + materiality_points
        + party_points
        + evidence_points
        + quality_points
        + min(10, max(item.score for item in cluster.items) // 10)
    )
    published = primary.item.published_at or datetime.min.replace(tzinfo=timezone.utc)
    return editorial_score, materiality_points, party_points, representative_quality(primary), published


def _transaction_materiality_won(text: str) -> float:
    normalized = text.lower()
    amounts = [
        (amount.start, amount.end, float(amount.eok) * 100_000_000)
        for amount in iter_korean_won_amounts(text)
    ]
    for unit, multiplier in (("억", 100_000_000), ("만", 10_000)):
        for match in re.finditer(rf"(?<!\d)(\d[\d,]*(?:\.\d+)?)\s*{unit}\s*달러", normalized):
            amounts.append((match.start(), match.end(), float(match.group(1).replace(",", "")) * multiplier * 1_400))
    amounts.sort()
    values = []
    for index, (start, end, value) in enumerate(amounts):
        left = amounts[index - 1][1] if index else 0
        right = amounts[index + 1][0] if index + 1 < len(amounts) else len(text)
        before = re.split(r"[,;·…!?]", normalized[left:start])[-1][-24:]
        after = re.split(r"[,;·…!?]", normalized[end:right])[0][:24]
        if (_is_non_deal_materiality_amount(before, after)
                or financing_or_valuation_role(text, start, end) in NON_CONSIDERATION_ROLES):
            continue
        values.append(value)
    return max(values, default=0.0)


def _is_non_deal_materiality_amount(before: str, after: str) -> bool:
    """Do not rank capex, operating metrics, or deposits as deal value."""
    asset = r"(?:공장|설비|시설|팹|생산라인|데이터센터)"
    action = r"(?:투자|증설|건설|신설|증축)"
    if re.search(rf"{asset}.{{0,10}}{action}.{{0,6}}$", before) or re.search(
        rf"^\s*(?:규모(?:의)?\s*)?{asset}.{{0,10}}{action}", after
    ):
        return True
    metric = r"(?:매출액?|영업이익|영업손실|순이익|순손실|시가총액|계약금|잔금|위약금|인수금융|차입금|수주액|부채)"
    return bool(
        re.search(rf"{metric}\s*(?:규모|금액|총|약|은|는|이|가|의)?\s*$", before)
        or re.search(rf"^\s*(?:규모(?:의)?\s*)?{metric}", after)
    )


def _materiality_points(value_won: float) -> int:
    if value_won >= 1_000_000_000_000:
        return 36
    if value_won >= 500_000_000_000:
        return 30
    if value_won >= 100_000_000_000:
        return 24
    if value_won >= 50_000_000_000:
        return 18
    if value_won >= 10_000_000_000:
        return 12
    if value_won > 0:
        return 6
    return 0


def _safe_error_message(exc: Exception) -> str:
    message = str(exc)
    sensitive_names = (
        "TOKEN",
        "SECRET",
        "API_KEY",
        "PASSWORD",
        "CLIENT_ID",
    )
    for name, value in os.environ.items():
        if not value or len(value) < 4:
            continue
        if any(marker in name.upper() for marker in sensitive_names):
            message = message.replace(value, "***")
    message = re.sub(
        r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;]+",
        r"\1***",
        message,
    )
    message = re.sub(
        r"(?i)((?:client[_-]?secret|client[_-]?id|api[_-]?key|token|password)"
        r"\s*[:=]\s*)[^\s,;&]+",
        r"\1***",
        message,
    )
    return message
