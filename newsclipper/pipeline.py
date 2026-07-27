from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries, load_sources
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.issues import IssueCluster, issue_debug, issue_key
from newsclipper.item_quality import representative_quality, representative_sort_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import coalesce_history_event_clusters, run_daily_preflight
from newsclipper.renderers import (
    REGULATORY_GOVERNANCE_SECTION,
    display_section,
    write_outputs,
)
from newsclipper.sample_data import sample_items
from newsclipper.sources.dart import DartClient
from newsclipper.sources.direct import DirectSourceClient
from newsclipper.sources.naver import NaverNewsClient
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_IPO,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_STARTUP_FUNDING,
    ROLE_REGULATORY,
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
    delivery_clusters = preflight.clusters
    source_statuses["preflight"] = preflight.diagnostics

    display_event_ids: list[str] | None = None
    event_statuses: dict[str, str] = {}
    event_facts: dict[str, list[str]] = {}
    event_fact_deltas: dict[str, list[str]] = {}
    top_clusters = delivery_clusters
    if event_ledger_path is not None:
        display_event_ids, event_statuses, event_facts = evaluate_event_history(
            relevant,
            event_ledger_path,
            clusters=delivery_clusters,
            fact_deltas=event_fact_deltas,
        )
        visible = set(display_event_ids)
        top_clusters = [
            cluster
            for cluster in delivery_clusters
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
    candidates = [_cluster_primary_item(cluster) for cluster in ranked_clusters]
    selected = []
    selected_keys: set[str] = set()
    section_caps = {REGULATORY_GOVERNANCE_SECTION: 1}
    section_counts: dict[str, int] = {}
    preferred_event_types = [EVENT_MINORITY_EQUITY, EVENT_STARTUP_FUNDING]

    # The briefing is M&A-first: use every eligible transaction before filling
    # remaining slots with minority investments or startup financing.
    for candidate in candidates:
        if len(selected) >= top_count:
            return selected
        if effective_event_type(candidate) != EVENT_MNA or not _is_top_item_candidate(candidate):
            continue
        candidate_section = display_section(candidate)
        if section_counts.get(candidate_section, 0) >= section_caps.get(
            candidate_section,
            999,
        ):
            continue
        _append_top_item(selected, selected_keys, section_counts, candidate)

    for event_type in preferred_event_types:
        if len(selected) >= top_count:
            return selected
        candidate = _first_available(
            candidates,
            selected_keys,
            event_type=event_type,
            section_counts=section_counts,
            section_caps=section_caps,
        )
        if candidate:
            _append_top_item(selected, selected_keys, section_counts, candidate)

    for item in candidates:
        if len(selected) >= top_count:
            break
        if item.item.origin == "dart":
            continue
        if not _is_top_item_candidate(item):
            continue
        section = display_section(item)
        if _item_key(item) in selected_keys:
            continue
        if section_counts.get(section, 0) >= section_caps.get(section, top_count):
            continue
        _append_top_item(selected, selected_keys, section_counts, item)
    return selected


def _first_available(
    items: list,
    selected_keys: set[str],
    event_type: str,
    section_counts: dict[str, int],
    section_caps: dict[str, int],
):
    for item in items:
        if item.item.origin == "dart":
            continue
        if not _is_top_item_candidate(item):
            continue
        if _item_key(item) in selected_keys:
            continue
        item_section = display_section(item)
        if effective_event_type(item) != event_type:
            continue
        if section_counts.get(item_section, 0) >= section_caps.get(item_section, 999):
            continue
        return item
    return None


def _append_top_item(selected: list, selected_keys: set[str], section_counts: dict[str, int], item) -> None:
    selected.append(item)
    selected_keys.add(_item_key(item))
    section = display_section(item)
    section_counts[section] = section_counts.get(section, 0) + 1


def _is_top_item_candidate(item) -> bool:
    if item.item.origin == "dart":
        return False
    event_type = effective_event_type(item)
    story_role = effective_story_role(item)
    text = f"{item.item.title} {item.item.raw_snippet}".lower()
    title = item.item.title.lower()
    if story_role in {"analysis", "roundup", "policy", "service", "filing"}:
        return False
    if event_type == EVENT_MINORITY_EQUITY:
        return any(term in title for term in ["전략적 투자", "지분 투자", "지분투자", "추가 지분", "소수지분", "1대주주", "1대 주주"])
    if event_type == EVENT_STARTUP_FUNDING:
        return any(term in text for term in ["투자유치", "투자 유치", "시리즈", "series", "프리ipo", "pre-ipo", "시드"])
    if event_type == EVENT_IPO:
        return False
    if story_role == ROLE_REGULATORY or event_type == EVENT_GOVERNANCE:
        decisive_regulatory_terms = ["기업결합 승인", "기업결합 불허", "조건부 승인", "인수 승인", "합병 승인"]
        return item.stage == "공정위/규제" and item.score >= 60 and any(term in title for term in decisive_regulatory_terms)
    return event_type == EVENT_MNA


def _item_key(item) -> str:
    return issue_key(item)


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
