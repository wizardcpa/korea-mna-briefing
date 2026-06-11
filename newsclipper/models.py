from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


@dataclass(slots=True)
class NewsItem:
    title: str
    url: str
    source: str
    published_at: datetime | None = None
    raw_snippet: str = ""
    origin: str = "news_search"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ClassifiedItem:
    item: NewsItem
    stage: str
    sector: str
    confidence: str
    score: int
    summary: str
    tags: list[str] = field(default_factory=list)
    needs_review: bool = False


@dataclass(slots=True)
class Briefing:
    generated_at: datetime
    items: list[ClassifiedItem]
    top_items: list[ClassifiedItem]
    source_statuses: dict[str, Any] = field(default_factory=dict)

    @property
    def generated_at_kst(self) -> datetime:
        return self.generated_at.astimezone(timezone(timedelta(hours=9)))
