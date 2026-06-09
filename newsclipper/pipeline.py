from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries, load_sources
from newsclipper.dedupe import dedupe_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import write_outputs
from newsclipper.sample_data import sample_items
from newsclipper.sources.dart import DartClient
from newsclipper.sources.naver import NaverNewsClient


KST = timezone(timedelta(hours=9))


def run_pipeline(mode: str, out_dir: str | Path, since_hours: int = 24, max_per_query: int = 50) -> tuple[Briefing, dict[str, Path]]:
    queries = load_queries()
    sources = load_sources()
    now = datetime.now(timezone.utc)

    if mode == "sample":
        raw_items = sample_items()
    elif mode == "live":
        raw_items = collect_live_items(queries, since_hours=since_hours, max_per_query=max_per_query)
    else:
        raise ValueError("mode must be 'sample' or 'live'")

    cutoff = now - timedelta(hours=since_hours)
    recent_items = [item for item in raw_items if item.published_at is None or item.published_at >= cutoff]
    unique_items = dedupe_items(recent_items)
    classified = [classify_item(item, queries) for item in unique_items]
    relevant = [item for item in classified if is_relevant(item.item, item)]
    relevant.sort(key=lambda value: (value.score, value.item.published_at or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)

    top_count = int(sources.get("output_policy", {}).get("top_items", 3))
    briefing = Briefing(generated_at=now, items=relevant, top_items=relevant[:top_count])
    outputs = write_outputs(briefing, Path(out_dir))
    return briefing, outputs


def collect_live_items(queries: dict, since_hours: int, max_per_query: int) -> list[NewsItem]:
    items: list[NewsItem] = []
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

    dart = DartClient()
    if dart.configured:
        today = datetime.now(KST).date()
        start = today - timedelta(days=max(1, since_hours // 24))
        try:
            items.extend(
                dart.fetch(
                    start,
                    today,
                    queries.get("dart_report_keywords", []),
                    queries.get("dart_exclude_keywords", []),
                )
            )
        except Exception as exc:
            items.append(
                NewsItem(
                    title="OpenDART 공시검색 실패",
                    url="https://opendart.fss.or.kr/",
                    source="system",
                    published_at=datetime.now(timezone.utc),
                    raw_snippet=str(exc),
                    origin="system_error",
                )
            )
    return items
