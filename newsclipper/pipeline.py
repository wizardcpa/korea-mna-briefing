from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries, load_sources
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.event_semantics import (
    has_non_transaction_amount_context,
    is_fund_closing_context,
)
from newsclipper.issues import (
    IssueCluster,
    canonical_company_name,
    explicit_transaction_company_keys,
    issue_debug,
)
from newsclipper.item_quality import representative_quality, representative_sort_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import coalesce_history_event_clusters, run_daily_preflight
from newsclipper.renderers import (
    MA_DOMESTIC_SECTION,
    display_cluster_section,
    filter_telegram_delivery_clusters,
    select_telegram_delivery_event_ids,
    write_outputs,
)
from newsclipper.sample_data import sample_items
from newsclipper.sources.dart import DartClient
from newsclipper.sources.direct import DirectSourceClient
from newsclipper.sources.naver import NaverNewsClient
from newsclipper.taxonomy import (
    EVENT_MNA,
    effective_event_type,
    effective_story_role,
)


KST = timezone(timedelta(hours=9))


def run_pipeline(
    mode: str,
    out_dir: str | Path,
    since_hours: int = 24,
    max_per_query: int = 50,
    event_ledger_path: str | Path | None = None,
) -> tuple[Briefing, dict[str, Path]]:
    queries = load_queries()
    sources = load_sources()
    now = datetime.now(timezone.utc)

    source_statuses: dict[str, dict] = {}
    if mode == "sample":
        raw_items = sample_items()
    elif mode == "live":
        raw_items = collect_live_items(queries, sources, since_hours=since_hours, max_per_query=max_per_query, source_statuses=source_statuses)
    else:
        raise ValueError("mode must be 'sample' or 'live'")

    cutoff = now - timedelta(hours=since_hours)
    recent_items = [item for item in raw_items if _is_recent_item(item, cutoff)]
    # Keep URL variants through classification so preflight can choose the
    # strongest representative instead of silently keeping the first source
    # returned by a collector.
    classified = [classify_item(item, queries) for item in recent_items]
    relevant = [item for item in classified if is_relevant(item.item, item)]
    relevant.sort(key=lambda value: (value.score, value.item.published_at or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    preflight = run_daily_preflight(relevant)
    relevant = preflight.items
    delivery_clusters, supporting_dart_merges = (
        _merge_same_company_merger_dart_clusters(preflight.clusters)
    )
    delivery_clusters, supporting_dart_equity_merges = (
        _merge_same_company_equity_dart_clusters(delivery_clusters)
    )
    preflight_diagnostics = dict(preflight.diagnostics)
    preflight_diagnostics["supporting_dart_cards_merged"] = (
        supporting_dart_merges
    )
    preflight_diagnostics["supporting_dart_equity_cards_merged"] = (
        supporting_dart_equity_merges
    )
    preflight_diagnostics["delivery_card_count"] = len(delivery_clusters)
    telegram_delivery_clusters = filter_telegram_delivery_clusters(
        delivery_clusters
    )
    preflight_diagnostics["telegram_eligible_card_count"] = len(
        telegram_delivery_clusters
    )
    preflight_diagnostics["telegram_policy_excluded_count"] = (
        len(delivery_clusters) - len(telegram_delivery_clusters)
    )
    source_statuses["preflight"] = preflight_diagnostics

    display_event_ids: list[str] | None = None
    event_statuses: dict[str, str] = {}
    event_facts: dict[str, list[str]] = {}
    event_fact_deltas: dict[str, list[str]] = {}
    top_clusters = telegram_delivery_clusters
    top_count = int(sources.get("output_policy", {}).get("top_items", 3))
    if event_ledger_path is not None:
        history_candidate_ids, event_statuses, event_facts = evaluate_event_history(
            relevant,
            event_ledger_path,
            clusters=telegram_delivery_clusters,
            fact_deltas=event_fact_deltas,
        )
        candidate_ids = set(history_candidate_ids)
        candidate_clusters = [
            cluster
            for cluster in telegram_delivery_clusters
            if history_event_id(cluster) in candidate_ids
        ]
        provisional_top_items = _select_top_items(
            relevant,
            top_count,
            clusters=candidate_clusters,
        )
        display_event_ids = select_telegram_delivery_event_ids(
            telegram_delivery_clusters,
            top_items=provisional_top_items,
            display_event_ids=history_candidate_ids,
            event_statuses=event_statuses,
            event_fact_deltas=event_fact_deltas,
        )
        visible = set(display_event_ids)
        top_clusters = [
            cluster
            for cluster in telegram_delivery_clusters
            if history_event_id(cluster) in visible
        ]
        preflight_diagnostics["telegram_history_candidate_count"] = len(
            history_candidate_ids
        )
        preflight_diagnostics["telegram_delivery_selected_count"] = len(
            display_event_ids
        )
        preflight_diagnostics["telegram_section_policy_excluded_count"] = (
            len(history_candidate_ids) - len(display_event_ids)
        )

    briefing = Briefing(
        generated_at=now,
        items=relevant,
        top_items=_select_top_items(
            relevant,
            top_count,
            clusters=top_clusters,
        ),
        source_statuses=source_statuses,
        delivery_clusters=delivery_clusters,
        display_event_ids=display_event_ids,
        event_statuses=event_statuses,
        event_facts=event_facts,
        event_fact_deltas=event_fact_deltas,
    )
    outputs = write_outputs(briefing, Path(out_dir))
    return briefing, outputs


def collect_live_items(
    queries: dict,
    sources: dict | None = None,
    since_hours: int = 24,
    max_per_query: int = 50,
    source_statuses: dict[str, dict] | None = None,
) -> list[NewsItem]:
    items: list[NewsItem] = []
    sources = sources or {}
    naver = NaverNewsClient()
    if naver.configured:
        for query in queries.get("naver_queries", []):
            try:
                items.extend(naver.fetch(query=query, display=max_per_query, sort="date"))
            except Exception as exc:
                items.append(
                    NewsItem(
                        title=f"네이버 뉴스검색 실패: {query}",
                        url="https://developers.naver.com/docs/serviceapi/search/news/news.md",
                        source="system",
                        published_at=datetime.now(timezone.utc),
                        raw_snippet=str(exc),
                        origin="system_error",
                        metadata={"query": query},
                    )
                )

    direct = DirectSourceClient()
    for source_config in sources.get("direct_sources", []):
        if not source_config.get("enabled", True):
            continue
        try:
            items.extend(direct.fetch(source_config))
        except Exception as exc:
            items.append(
                NewsItem(
                    title=f"직접 소스 수집 실패: {source_config.get('label') or source_config.get('name')}",
                    url=str(source_config.get("url") or ""),
                    source="system",
                    published_at=datetime.now(timezone.utc),
                    raw_snippet=str(exc),
                    origin="system_error",
                    metadata={"direct_source": source_config.get("name", "")},
                )
            )

    dart = DartClient()
    if dart.configured:
        today = datetime.now(KST).date()
        start = today - timedelta(days=max(1, since_hours // 24))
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
                source_statuses["dart"] = {
                    "status": "ok",
                    "count": len(dart_items),
                    "detail_attempted": detail_attempted,
                    "detail_enriched": detail_enriched,
                }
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
    return items


def _is_recent_item(item: NewsItem, cutoff: datetime) -> bool:
    if item.published_at is not None and item.published_at < cutoff:
        return False
    if item.origin == "direct_source" and item.published_at is None:
        return False

    url_date = _date_from_article_url(item.url)
    if url_date is not None and url_date < cutoff.astimezone(KST).date():
        return False
    return True


def _date_from_article_url(url: str) -> date | None:
    patterns = [
        r"/(20\d{2})/(\d{2})/(\d{2})(?:/|$)",
        r"/(?:article|view)/(20\d{2})(\d{2})(\d{2})\d*",
        r"[?&](?:key|date|ud)=(20\d{2})(\d{2})(\d{2})\d*",
        r"/(20\d{2})(\d{2})(\d{2})\d{6,}(?:[/?&_.-]|$)",
    ]
    dates: list[date] = []
    for pattern in patterns:
        for match in re.finditer(pattern, url, flags=re.IGNORECASE):
            try:
                dates.append(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
            except ValueError:
                continue
    return min(dates) if dates else None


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
    selected = []
    for cluster in ranked_clusters:
        if len(selected) >= top_count:
            break
        candidate = _cluster_primary_item(cluster)
        if (
            candidate.item.origin == "dart"
            or effective_event_type(candidate) != EVENT_MNA
            or display_cluster_section(cluster) != MA_DOMESTIC_SECTION
            or not _is_top_item_candidate(candidate)
        ):
            continue
        selected.append(candidate)
    return selected


def _is_top_item_candidate(item) -> bool:
    if item.item.origin == "dart":
        return False
    event_type = effective_event_type(item)
    story_role = effective_story_role(item)
    # The core is a decision-useful domestic transaction shortlist, not a
    # second copy of every domestic M&A-related story.  Reactions, regulation,
    # analysis and filings remain in their normal sections unless a concrete
    # transaction/status article exists in the same cluster.
    if item.control_effect in {"non_control", "internal_reorganization"}:
        return False
    if not (
        event_type == EVENT_MNA
        and story_role in {"transaction", "status_update"}
    ):
        return False
    return _has_core_headline_materiality(item)


def _has_core_headline_materiality(item) -> bool:
    """Require an explicit milestone or material scale for the core shortlist.

    The core section is allowed to contain fewer than three cards. A generic
    strategy or synergy update stays in the full domestic section unless the
    current headline states a concrete process milestone or a large deal size.
    """

    title = item.item.title.lower()
    if is_fund_closing_context(item.item.title):
        return False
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
            and action in _news_equity_actions(cluster)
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


def _equity_bridge_evidence_matches(
    dart_cluster: IssueCluster,
    news_cluster: IssueCluster,
    issuer_keys: set[str],
) -> bool:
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
    normalized = text.lower().replace(",", "")
    values = [
        float(amount.eok) * 100_000_000
        for amount in iter_korean_won_amounts(text)
    ]
    for match in re.finditer(r"(?<!\d)(\d+(?:\.\d+)?)\s*억\s*달러", normalized):
        values.append(float(match.group(1)) * 100_000_000 * 1_400)
    for match in re.finditer(r"(?<!\d)(\d+(?:\.\d+)?)\s*만\s*달러", normalized):
        values.append(float(match.group(1)) * 10_000 * 1_400)
    return max(values, default=0.0)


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
    dart_key = os.environ.get("DART_API_KEY")
    if dart_key:
        message = message.replace(dart_key, "***")
    return message
