"""Retain source-backed deal context without promoting it to a new sent fact."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Callable
import json
from newsclipper import regex as re

from newsclipper.company_extractor import business_unit_transaction_evidence
from newsclipper.geography_evidence import (
    _shared_article_rows, validated_geography_parties,
)
from newsclipper.issues import IssueCluster, canonical_company_name
from newsclipper.models import NewsItem
from newsclipper.taxonomy import is_explicit_internal_business_transfer

CONTEXT_TTL = timedelta(days=30)


def _name(value: Any) -> str:
    return re.sub(r"\s+", "", canonical_company_name(str(value))).casefold()


def _business_scope(item: NewsItem) -> dict[str, Any]:
    evidence = business_unit_transaction_evidence(item.title, item.raw_snippet)
    if not evidence:
        return {}
    scope = {
        "buyer": _name(evidence["buyer"]),
        "seller": _name(evidence["seller"]),
        "assets": sorted({re.sub(r"\s+", "", str(value)).casefold()
                          for value in evidence["asset_aliases"] if str(value).strip()}),
    }
    return scope if scope["buyer"] and scope["seller"] and scope["assets"] else {}


def _same_business(left: dict, right: dict) -> bool:
    return bool(left and right and left["buyer"] == right["buyer"]
                and left["seller"] == right["seller"]
                and set(left["assets"]).intersection(right["assets"]))


def _relationship_changed(item: NewsItem, scope: dict) -> bool:
    changed = r"계열\s*분리|계열사.{0,6}아니|제3자|외부\s*(?:기업|인수자|매각)"
    if re.search(changed, item.title):
        return True
    if not scope:
        return False
    for clause in re.split(r"(?<=[.!?])\s+|[|\r\n]", item.raw_snippet):
        current_denial = re.search(r"(?:현재|지금|이제).{0,16}계열사.{0,6}아니", clause)
        if not re.search(changed, clause) or (
            re.search(r"과거|지난해|작년|다른\s*사례", clause) and not current_denial
        ):
            continue
        compact = re.sub(r"\s+", "", clause).casefold()
        if (all(scope[role] in compact for role in ("buyer", "seller"))
                or re.match(r"\s*(?:양사는|양사가|이번\s*(?:거래|영업양수도)는)", clause)):
            return True
    return False


def _source_item(row: dict) -> NewsItem | None:
    source = row.get("source")
    if not isinstance(source, dict) or any(
        not isinstance(source.get(key), str) for key in ("title", "url", "raw_snippet")
    ) or not isinstance(source.get("metadata", {}), dict):
        return None
    if not source["url"].startswith(("https://", "http://")):
        return None
    return NewsItem(title=source["title"], url=source["url"],
                    raw_snippet=source["raw_snippet"], source="event-history",
                    metadata=deepcopy(source.get("metadata", {})))


def merge_verified_contexts(rows: list[dict]) -> list[dict]:
    """Bound stored context and preserve the original observation clock."""
    unique = {}
    for row in rows:
        if not isinstance(row, dict) or _source_item(row) is None:
            continue
        try:
            datetime.fromisoformat(str(row["observed_at"]))
        except (KeyError, ValueError, TypeError):
            continue
        key = json.dumps(row, sort_keys=True, ensure_ascii=False)
        unique[key] = deepcopy(row)
    return sorted(unique.values(), key=lambda row: row["observed_at"], reverse=True)[:12]


def collect_verified_contexts(cluster: IssueCluster, event_id: str,
                              as_of: datetime) -> list[dict]:
    if event_id.startswith("event:article:"):
        return []
    rows = []
    for classified in cluster.items:
        item = classified.item
        if classified.story_role not in {"transaction", "status_update", "filing", "regulatory"}:
            continue
        internal = bool(_business_scope(item) and
                        is_explicit_internal_business_transfer(item.title, item.raw_snippet))
        countries = validated_geography_parties(item)
        # Copied history is not a fresh observation and must not renew its TTL.
        countries = [row for row in countries
                     if not str(row.get("verification_method", "")).startswith("shared_")]
        if not internal and not countries:
            continue
        observed = item.published_at or as_of
        if observed.tzinfo is None or not timedelta(0) <= as_of - observed <= CONTEXT_TTL:
            continue
        metadata = {key: deepcopy(item.metadata[key]) for key in
                    ("companies", "transaction_party_roles", "geography_evidence")
                    if key in item.metadata}
        if countries:
            metadata["geography_evidence"] = {
                "schema_version": 1, "as_of": as_of.date().isoformat(), "parties": countries,
            }
        else:
            metadata.pop("geography_evidence", None)
        rows.append({
            "event_id": event_id, "observed_at": observed.isoformat(),
            "source": {"title": item.title, "url": item.url,
                       "raw_snippet": item.raw_snippet, "metadata": metadata},
        })
    return merge_verified_contexts(rows)


def restore_verified_contexts(clusters: list[IssueCluster], events: dict,
                              as_of: datetime,
                              event_id_for: Callable[[IssueCluster], str]) -> None:
    """Reuse only exact-deal context whose original evidence still validates.

    An article hash, an alias guessed from a company name, and yesterday's
    unverified geography label are deliberately insufficient evidence.
    """
    for cluster in clusters:
        event_id = event_id_for(cluster)
        for item in cluster.items:
            item.item.metadata.pop("_history_internal_reorganization", None)
        if event_id.startswith("event:article:"):
            continue
        entry = events.get(event_id, {})
        if not isinstance(entry, dict):
            continue
        for row in entry.get("verified_contexts", []):
            if not isinstance(row, dict) or row.get("event_id") != event_id:
                continue
            source = _source_item(row)
            try:
                observed = datetime.fromisoformat(row["observed_at"])
                if observed.tzinfo is None or not timedelta(0) <= as_of - observed <= CONTEXT_TTL:
                    continue
            except (KeyError, ValueError, TypeError):
                continue
            if source is None:
                continue
            geography = source.metadata.get("geography_evidence")
            if isinstance(geography, dict):
                geography["as_of"] = as_of.date().isoformat()
            country_rows = validated_geography_parties(source)
            for country in country_rows:
                country["source_snippet"] = source.raw_snippet
            scope = _business_scope(source)
            internal = scope and is_explicit_internal_business_transfer(source.title, source.raw_snippet)
            for classified in cluster.items:
                current = classified.item
                # A restarted auction or expressly changed relationship requires
                # fresh evidence even if a target-only ID was reused.
                current_scope = _business_scope(current)
                if re.search(r"재매각|재추진|재개", current.title) or _relationship_changed(current, current_scope):
                    continue
                if internal and _same_business(scope, current_scope):
                    current.metadata["_history_internal_reorganization"] = {
                        "event_id": event_id, "buyer": scope["buyer"], "seller": scope["seller"],
                        "assets": scope["assets"], "observed_at": row["observed_at"],
                        "source_url": source.url, "source_title": source.title,
                        "source_snippet": source.raw_snippet,
                    }
                shared = _shared_article_rows(current, country_rows, as_of.date())
                if shared:
                    existing = current.metadata.get("geography_evidence", {})
                    evidence = deepcopy(existing) if isinstance(existing, dict) else {}
                    existing_rows = evidence.get("parties", [])
                    evidence.update(schema_version=1, as_of=as_of.date().isoformat(),
                                    parties=(existing_rows if isinstance(existing_rows, list) else []) + shared)
                    current.metadata["geography_evidence"] = evidence
