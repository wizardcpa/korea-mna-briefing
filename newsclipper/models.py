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
    # Additive editorial taxonomy. ``stage`` remains for ledger and saved-JSON
    # compatibility, while these axes keep transaction type, progress, control,
    # investor purpose, geography, and article role from being conflated.
    event_type: str = "unknown"
    deal_status: str = "unknown"
    control_effect: str = "unknown"
    investor_type: str = "unknown"
    geography: str = "unknown"
    story_role: str = "unknown"


@dataclass(slots=True)
class Briefing:
    generated_at: datetime
    items: list[ClassifiedItem]
    top_items: list[ClassifiedItem]
    # Optional collection snapshot time used by public "as of" labels.  Keep
    # ``generated_at`` as the actual artifact creation timestamp for receipt
    # and downstream-schema compatibility.
    collection_cutoff_at: datetime | None = None
    source_statuses: dict[str, Any] = field(default_factory=dict)
    # Final legal-event clusters are computed once during preflight and
    # reused by every renderer.  ``None`` keeps hand-built/test briefings
    # backward compatible and lets renderers derive clusters on demand.
    delivery_clusters: list[Any] | None = None
    # Event-history fields are populated for live runs that use a persistent
    # ledger.  ``None`` means history filtering was not requested (sample and
    # most unit-test runs), while an empty list means every observed event was
    # unchanged and therefore should be suppressed from the Telegram digest.
    display_event_ids: list[str] | None = None
    event_statuses: dict[str, str] = field(default_factory=dict)
    event_facts: dict[str, list[str]] = field(default_factory=dict)
    event_fact_deltas: dict[str, list[str]] = field(default_factory=dict)
    # Populated by the Telegram renderer with only the facts whose primary
    # title, material-update line, or filing label was actually visible.
    # ``None`` keeps non-delivery/seed callers backward compatible.
    delivered_event_facts: dict[str, list[str]] | None = None
    # IPO roundups can carry issuer-level history aliases.  The Telegram
    # renderer records only aliases whose issuer name was actually visible in
    # the rendered card, so a hidden roundup link cannot suppress a later
    # standalone issuer update.
    delivered_event_aliases: dict[str, list[str]] | None = None
    # Cards held by the final fail-closed quality gate.  The public delivery
    # omits these entries, while review_queue.json and collection_audit.json
    # retain the evidence needed for editorial inspection.
    quality_review: list[dict[str, Any]] = field(default_factory=list)
    # Exact locally rendered blocks, keyed before grouping by reader section.
    # Only sanitized visible text may enter the public review exchange.
    telegram_blocks: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def generated_at_kst(self) -> datetime:
        return self.generated_at.astimezone(timezone(timedelta(hours=9)))

    @property
    def collection_cutoff_at_kst(self) -> datetime:
        return (self.collection_cutoff_at or self.generated_at).astimezone(
            timezone(timedelta(hours=9))
        )
