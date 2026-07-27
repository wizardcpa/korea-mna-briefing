from __future__ import annotations

import argparse
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from newsclipper.event_history import (
    baseline_observed_events,
    evaluate_event_history,
    event_url_hash,
    history_event_id,
    record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem


def load_briefing_items(path: str | Path) -> list[ClassifiedItem]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Briefing JSON must contain an 'items' array.")

    items: list[ClassifiedItem] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Every briefing item must be an object.")
        title = str(row.get("title") or "").strip()
        if not title:
            raise ValueError("Every briefing item must have a title.")
        published_at = _optional_datetime(row.get("published_at"))
        metadata = {
            "companies": _string_list(row.get("companies")),
            "canonical_entities": _string_list(row.get("canonical_entities")),
        }
        summary = str(row.get("summary") or title)
        items.append(
            ClassifiedItem(
                item=NewsItem(
                    title=title,
                    url=str(row.get("url") or ""),
                    source=str(row.get("source") or ""),
                    published_at=published_at,
                    # Generated summaries often contain generic boilerplate
                    # such as "M&A 관련 건" that was not present in the live
                    # source snippet.  Reusing it for identity can turn an
                    # unrelated DART filing into a semantic ownership event.
                    # The seed provenance hashes hydrate exact-URL facts on
                    # the next live observation instead.
                    raw_snippet="",
                    origin=str(row.get("origin") or "news_search"),
                    metadata=metadata,
                ),
                stage=str(row.get("stage") or "확인 필요"),
                sector=str(row.get("sector") or "기타"),
                confidence=str(row.get("confidence") or ""),
                score=int(row.get("score") or 0),
                summary=summary,
                tags=_string_list(row.get("tags")),
                needs_review=bool(row.get("needs_review", False)),
                event_type=str(row.get("event_type") or "unknown"),
                deal_status=str(row.get("deal_status") or "unknown"),
                control_effect=str(row.get("control_effect") or "unknown"),
                investor_type=str(row.get("investor_type") or "unknown"),
                geography=str(row.get("geography") or "unknown"),
                story_role=str(row.get("story_role") or "unknown"),
            )
        )
    return items


def seed_event_ledger(
    briefing_json: str | Path,
    sent_telegram_text: str | Path,
    ledger_path: str | Path,
    recorded_at: datetime,
    *,
    baseline_all_observed: bool = False,
) -> int:
    items = load_briefing_items(briefing_json)
    sent_text = html.unescape(Path(sent_telegram_text).read_text(encoding="utf-8"))
    _validate_artifact_dates(briefing_json, sent_text, recorded_at)
    clusters = cluster_items(items)
    sent_event_ids = {
        history_event_id(cluster)
        for cluster in clusters
        if any(item.item.url and item.item.url in sent_text for item in cluster.items)
    }
    if not sent_event_ids:
        raise ValueError("No briefing item URLs were found in the sent Telegram text.")
    sent_items = [
        item
        for cluster in clusters
        if history_event_id(cluster) in sent_event_ids
        for item in cluster.items
    ]
    sent_url_hashes = {
        history_event_id(cluster): [
            event_url_hash(item.item.url)
            for item in cluster.items
            if item.item.url and item.item.url in sent_text
        ]
        for cluster in clusters
        if history_event_id(cluster) in sent_event_ids
    }
    display_event_ids, statuses, facts = evaluate_event_history(
        sent_items,
        ledger_path,
        as_of=recorded_at,
    )
    briefing = Briefing(
        generated_at=recorded_at,
        items=sent_items,
        top_items=[],
        display_event_ids=display_event_ids,
        event_statuses=statuses,
        event_facts=facts,
    )
    record_sent_events(
        briefing,
        ledger_path,
        recorded_at=recorded_at,
        seed_url_hashes=sent_url_hashes,
    )
    if baseline_all_observed:
        baseline_observed_events(items, ledger_path, observed_at=recorded_at)
    return len(statuses)


def baseline_briefing_events(
    briefing_json: str | Path,
    ledger_path: str | Path,
    observed_at: datetime,
) -> int:
    """Baseline every event in an artifact without marking it delivered."""

    items = load_briefing_items(briefing_json)
    _validate_briefing_date(briefing_json, observed_at)
    return baseline_observed_events(items, ledger_path, observed_at=observed_at)


def _optional_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp must include a timezone: {value!r}")
    return parsed


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]


def _validate_artifact_dates(
    briefing_json: str | Path,
    sent_text: str,
    recorded_at: datetime,
) -> None:
    generated_at = _validate_briefing_date(briefing_json, recorded_at)
    date_text = generated_at.strftime("%Y-%m-%d")
    if date_text not in sent_text:
        raise ValueError("Telegram text and briefing JSON dates do not match.")


def _validate_briefing_date(briefing_json: str | Path, recorded_at: datetime) -> datetime:
    payload = json.loads(Path(briefing_json).read_text(encoding="utf-8"))
    generated_value = payload.get("generated_at_kst") or payload.get("generated_at")
    generated_at = _optional_datetime(generated_value)
    if generated_at is None:
        raise ValueError("Briefing JSON is missing its generated timestamp.")
    if generated_at.date() != recorded_at.astimezone(generated_at.tzinfo).date():
        raise ValueError("Briefing JSON and ledger baseline dates do not match.")
    return generated_at


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Seed cross-day event history from an already-sent briefing JSON."
    )
    parser.add_argument("briefing_json")
    parser.add_argument("sent_telegram_text")
    parser.add_argument("ledger_path")
    parser.add_argument("--recorded-at", required=True)
    parser.add_argument(
        "--baseline-all-observed",
        action="store_true",
        help=(
            "Also baseline every event in the briefing as observed without "
            "marking unsent events as delivered."
        ),
    )
    args = parser.parse_args()

    recorded_at = _optional_datetime(args.recorded_at)
    if recorded_at is None:
        raise ValueError("--recorded-at is required.")
    count = seed_event_ledger(
        args.briefing_json,
        args.sent_telegram_text,
        args.ledger_path,
        recorded_at,
        baseline_all_observed=args.baseline_all_observed,
    )
    if args.baseline_all_observed:
        observed_count = len(
            {
                history_event_id(cluster)
                for cluster in cluster_items(load_briefing_items(args.briefing_json))
            }
        )
        print(
            f"Seeded {count} sent event identities and baselined "
            f"{observed_count} observed identities; no messages were sent."
        )
    else:
        print(f"Seeded {count} event identities; no messages were sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
