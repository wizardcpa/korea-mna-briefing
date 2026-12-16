"""Publish only compact, non-executable editorial context for the morning review."""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime
from pathlib import Path

from newsclipper.business_calendar import KST

_HEADLINE = re.compile(r"(?m)^\s*\d+\.\s+(?:<b>|<a\s+[^>]*>)([^\n\r]+?)(?:</b>|</a>)")
_SAFE_FACT = re.compile(r"(?:status|stage|control|price|amount|round|stake-ratio|filing):[^\s<>/]{1,48}$")


def _encode(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def packet_digest(packet: dict) -> str:
    return hashlib.sha256(_encode({k: v for k, v in packet.items() if k != "digest"})).hexdigest()


def _label(text: str, limit: int = 150) -> str:
    # No article URLs, Telegram links, or raw receipt markup on the exchange branch.
    plain = re.sub(r"<[^>]+>", "", html.unescape(text))
    plain = re.sub(r"(?:https?://|www\.)\S+", "", plain, flags=re.I)
    return " ".join(plain.split())[:limit]


def _kst(timestamp: str) -> datetime:
    when = datetime.fromisoformat(timestamp)
    if when.tzinfo is None:
        raise ValueError("Expected an offset-aware briefing timestamp")
    return when.astimezone(KST)


def _previous(directory: Path | None, today: str) -> list[dict]:
    result = []
    if directory is None or not directory.is_dir():
        return result
    for day in sorted(directory.glob("????-??-??"), reverse=True):
        if day.name >= today or not day.is_dir():
            continue
        latest = None
        for path in sorted(day.glob("*.json")):
            try:
                receipt = json.loads(path.read_text(encoding="utf-8"))
                if receipt["status"] != "delivered" or receipt["briefing_date"] != day.name:
                    continue
                sent = _kst(receipt["sent_at"])
                if sent.date().isoformat() >= today or (latest and sent <= latest[0]):
                    continue
                titles = [_label(match, 90) for message in receipt["delivery"]["messages"]
                          for match in _HEADLINE.findall(message["text"])]
                latest = (sent, titles[:40])
            except (OSError, KeyError, TypeError, ValueError):
                continue
        if latest:
            result.append({"date": day.name, "titles": latest[1]})
            if len(result) == 3:
                break
    return result


def _card(card: dict, number: int, snippets: dict[str, str]) -> dict:
    title = _label(card["title"])
    sources = dict.fromkeys(_label(link["title"]) for link in card.get("source_links", []))
    primary = card.get("representative_article_id")
    excerpt = next((snippets.get(link["url"]) for link in card.get("source_links", [])
                    if primary and link.get("article_id") == primary and link.get("url")), None)
    return {
        **({"snippet": _label(excerpt, 180)} if excerpt else {}),
        "id": number, "event_id": card["event_id"], "title": title,
        "section": card["public_section"], "status": card.get("status", "unknown"),
        "deal_status": card.get("deal_status", "unknown"),
        "parties": [_label(name, 48) for name in card.get("transaction_parties", [])[:5]],
        "facts": [f for f in card.get("material_facts", []) if _SAFE_FACT.fullmatch(f)][:6],
        "evidence": [t for t in sources if t and t != title][:3],
    }


def build_packet(briefing_json: dict, *, run_id: str, attempt: str,
                 prior_receipts: Path | None = None, test: bool = False,
                 snippets: dict[str, str] | None = None) -> dict:
    """Bind the review to one run attempt. Held IDs never overlap delivery IDs."""
    if not all(re.fullmatch(r"[0-9]{1,20}", v) for v in (run_id, attempt)):
        raise ValueError("Invalid workflow run or attempt")
    day = _kst(briefing_json.get("generated_at_kst") or briefing_json["generated_at"]).date().isoformat()
    cutoff = _kst(briefing_json.get("collection_cutoff_at_kst") or briefing_json["collection_cutoff_at"])
    cards = [_card(card, n, snippets or {}) for n, card in enumerate(briefing_json["delivery_cards"], 1)]
    visible = {c["event_id"] for c in cards}
    if len(visible) != len(cards):
        raise ValueError("Duplicate delivery identity")
    held = [{"title": _label(e["title"], 100), "section": e.get("public_section", ""),
             "sources": e.get("article_count", 1)}
            for e in briefing_json.get("events", []) if e["event_id"] not in visible]
    held.sort(key=lambda e: e["sources"], reverse=True)
    for n, row in enumerate(held, len(cards) + 1):
        row["id"] = n
    packet = {
        "schema": "ma-review-v1", "date": day, "run_id": run_id, "attempt": attempt,
        "result_path": f"results/{run_id}-{attempt}.json", "test": test,
        "cutoff": cutoff.isoformat(), "cards": cards, "held": held[:50],
        "prior": _previous(prior_receipts, day),
    }
    # Preserve every actionable ID. Trim optional context first on very busy days.
    if len(_encode(packet)) > 59_000:
        packet["held"] = held[:15]
        for card in cards:
            card["evidence"] = card["evidence"][:1]
    if len(_encode(packet)) > 59_000:
        packet["prior"] = packet["prior"][:1]
    packet["digest"] = packet_digest(packet)
    return packet
