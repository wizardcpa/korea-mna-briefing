from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries, load_sources
from newsclipper.event_history import evaluate_event_history, history_event_id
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
    preflight_diagnostics = dict(preflight.diagnostics)
    preflight_diagnostics["supporting_dart_cards_merged"] = (
        supporting_dart_merges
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
    if event_ledger_path is not None:
        display_event_ids, event_statuses, event_facts = evaluate_event_history(
            relevant,
            event_ledger_path,
            clusters=telegram_delivery_clusters,
            fact_deltas=event_fact_deltas,
        )
        visible = set(display_event_ids)
        top_clusters = [
            cluster
            for cluster in telegram_delivery_clusters
            if history_event_id(cluster) in visible
        ]

    top_count = int(sources.get("output_policy", {}).get("top_items", 3))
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
    return (
        event_type == EVENT_MNA
        and story_role in {"transaction", "status_update"}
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
    texts = [f"{item.item.title} {item.item.raw_snippet}" for item in cluster.items]
    materiality = max((_transaction_materiality_won(text) for text in texts), default=0)
    materiality_points = _materiality_points(materiality)
    confirmed = any(item.stage == "확정 딜/공시" for item in cluster.items)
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
    values: list[float] = []
    for match in re.finditer(r"(?<!\d)(\d+(?:\.\d+)?)\s*조(?:\s*원|원)?", normalized):
        values.append(float(match.group(1)) * 1_000_000_000_000)
    for match in re.finditer(r"(?<!\d)(\d+(?:\.\d+)?)\s*억(?:\s*원|원)?", normalized):
        values.append(float(match.group(1)) * 100_000_000)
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
