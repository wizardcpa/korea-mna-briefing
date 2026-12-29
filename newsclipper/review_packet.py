"""Publish only compact, non-executable editorial context for the morning review."""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.business_calendar import KST
from newsclipper.non_transaction import non_transaction_reason
from newsclipper.review_choices import protected_card, review_options
from newsclipper.funding_valuation import valuation_pair
from newsclipper.taxonomy import governance_feature
from newsclipper.quality_gate import location_review_only

_HEADLINE = re.compile(r"(?m)^\s*\d+\.\s+(?:<b>|<a\s+[^>]*>)([^\n\r]+?)(?:</b>|</a>)")
_SAFE_FACT = re.compile(r"(?:status|stage|control|price|amount|round|stake-ratio|filing):[^\s<>/]{1,48}$"
                        r"|condition:regulatory-decision-by:\d{4}-\d\d-\d\d$")


# Only allow public transaction cues, never a span of raw article copy.
_CONTEXT = re.compile(
    r"(?:19|20)\d{2}년|(?:지난|이달|오늘|전날|내년|지난해|작년|재작년|당시|과거|올해)|"
    r"[1-9]\d?년\s*만에|\d{1,2}월\s*\d{1,2}일|\d[\d,.]*\s*(?:조원|억원|억|%|만주)|"
    r"인수\s*효과|성과|결산|회고|분할등기|독립경영|시의회|도의회|노조|성명서|건의안|요구|촉구|반대|"
    r"중단|검토|논의|협상|합의|철회|취소|부인|무산|포기|미확정|연기|추진|선정|승인|"
    r"우선협상대상자|주식매매계약|합병|인수|매각|취득|공개매수|전환우선주|경영권|"
    r"지분|투자|시드|유치|기술이전|계약|체결|해제|완료|종결|공시|상한가|거래량|주가|종가"
)


def _encode(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def packet_digest(packet: dict) -> str:
    return hashlib.sha256(_encode({k: v for k, v in packet.items() if k != "digest"})).hexdigest()


def _label(text: str, limit: int = 150) -> str:
    # No article URLs, Telegram links, or raw receipt markup on the exchange branch.
    plain = re.sub(r"<[^>]+>", "", html.unescape(text))
    plain = re.sub(r"(?:https?://|www\.)\S+", "", plain, flags=re.I)
    plain = re.sub(r"\S+@\S+|(?<!\d)0\d{1,2}[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)", "", plain)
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


def _primary_url(card: dict) -> str:
    primary = card.get("representative_article_id")
    return next((link["url"] for link in card.get("source_links", [])
                 if primary and link.get("article_id") == primary and link.get("url")), "")


def _link_valuations(cards, sources, snippets, published):
    # Only the local validator sees complete snippets and publication times.
    # The editor can propose a duplicate across spellings using the verified ID.
    rows = []
    for card, source in zip(cards, sources, strict=True):
        key = _primary_url(source)
        stamp = published.get(key)
        if (not card["protected"] and card["event_type"] == "startup_funding"
                and stamp and stamp.tzinfo and key in snippets):
            rows.append((card, stamp, snippets[key]))
    for card, stamp, text in rows:
        matches = [other["id"] for other, when, snippet in rows
                   if other is not card and abs(stamp - when) <= timedelta(hours=24)
                   and valuation_pair(card["title"], text, other["title"], snippet)]
        if len(matches) == 1:
            card["valuation_of"] = matches[0]


def _card(card: dict, number: int, snippets: dict[str, str], names: set[str]) -> dict:
    title = _label(card["title"])
    sources = dict.fromkeys(_label(link["title"]) for link in card.get("source_links", []))
    excerpt = snippets.get(_primary_url(card))
    text = _label(excerpt or "", 400)
    subjects = sorted((n for n in names if n in text), key=lambda n: (text.index(n), -len(n), n))[:8]
    cues = list(dict.fromkeys(_CONTEXT.findall(text)))[:24]
    hints = " · ".join(subjects + cues)[:180]
    row = {
        **({"snippet": hints} if hints else {}),
        "id": number, "event_id": card["event_id"], "title": title,
        "protected": protected_card(card),
        "labels": [_label(t, 100) for t in card.get("display_metadata", [])[:4]],
        "event_type": card.get("event_type", "unknown"),
        "section": card["public_section"], "status": card.get("status", "unknown"),
        "deal_status": card.get("deal_status", "unknown"),
        "parties": [_label(name, 48) for name in card.get("transaction_parties", [])[:5]],
        "facts": [f for f in card.get("material_facts", []) if _SAFE_FACT.fullmatch(f)][:6],
        "evidence": [t for t in sources if t and t != title][:3],
    }
    if non_transaction_reason(title):
        # Preserve the local veto without copying an article onto the public branch.
        row["background_reason"] = non_transaction_reason(title, excerpt or "")
    if feature := governance_feature(title):
        row["governance_focus"] = feature
    return row


def _watch_priority(row):
    # A single report about a Korean buyer/seller can matter more than a
    # syndicated recap. Preserve an actionable shortlist when space is tight.
    active = row["reason"] not in {"observed", "unchanged", "no_visible_material_delta"}
    return (active and row["section"] == "한국 연계 M&A", row["restorable"],
            row.get("recheckable", False), active, row["sources"])


def _watch_headlines(event, title):
    """A recap can be the lead of a cluster containing a fresh timetable or bid."""
    titles = dict.fromkeys(_label(link.get("title", ""), 100) for link in event.get("source_links", []))
    signals = re.compile(r"결론|기일|일정|과반|지분|종결|납입|우선협상|계약|정정|승인|불허")
    return sorted((t for t in titles if t and t != title), key=lambda t: not signals.search(t))[:2]


def _rendered_text(lines: tuple[str, ...]) -> list[str]:
    """Keep the actual headline suffix, amounts and follow-ups; omit navigation."""
    visible = []
    for i, line in enumerate(lines):
        if i and (not line.strip() or "원문 열기" in line):
            continue
        # Remove actual markup before unescaping visible entities. Do not
        # expose a URL, article body, or any HTML attributes on the branch.
        plain = _label(re.sub(r"<[^>]+>", "", line), 350)
        if i == 0:
            plain = re.sub(r"^\d+\.\s+", "", plain)
        if plain:
            visible.append(plain)
    return visible


def build_packet(briefing_json: dict, *, run_id: str, attempt: str, quality_review=(),
                 telegram_blocks: dict[str, tuple[str, ...]] | None = None,
                 prior_receipts: Path | None = None, test: bool = False,
                 snippets: dict[str, str] | None = None,
                 published: dict[str, datetime | None] | None = None) -> dict:
    """Bind the review to one run attempt. Held IDs never overlap delivery IDs."""
    if not all(re.fullmatch(r"[0-9]{1,20}", v) for v in (run_id, attempt)):
        raise ValueError("Invalid workflow run or attempt")
    day = _kst(briefing_json.get("generated_at_kst") or briefing_json["generated_at"]).date().isoformat()
    cutoff = _kst(briefing_json.get("collection_cutoff_at_kst") or briefing_json["collection_cutoff_at"])
    names = {_label(n, 48) for card in briefing_json["delivery_cards"]
             for n in card.get("transaction_parties", [])[:5] if 2 <= len(n) <= 48}
    names.discard("")
    cards = [_card(card, n, snippets or {}, names) for n, card in enumerate(briefing_json["delivery_cards"], 1)]
    if telegram_blocks:
        for card in cards:
            card["rendered"] = _rendered_text(telegram_blocks[card["event_id"]])
    _link_valuations(cards, briefing_json["delivery_cards"], snippets or {}, published or {})
    visible = {c["event_id"] for c in cards}
    visible.update(i for c in briefing_json["delivery_cards"] for i in c.get("event_ids", []))
    if len({c["event_id"] for c in cards}) != len(cards):
        raise ValueError("Duplicate delivery identity")
    selection = briefing_json.get("source_statuses", {}).get("selection", {})
    excluded = {e["event_id"]: e["reason"] for e in selection.get("excluded_events", [])}
    blocks = {entry["event_id"]: entry.get("reason_codes", []) for entry in quality_review}
    held = []
    for e in briefing_json.get("events", []):
        if e["event_id"] in visible:
            continue
        reason = excluded.get(e["event_id"])
        event_id = e["event_id"]
        fresh = e.get("status") not in {"observed", "unchanged"}
        eligible = (fresh and event_id not in blocks and reason in {"total_cap", "overseas_cap"}
                    and not protected_card(e))
        row = {"title": _label(e["title"], 100), "section": e.get("public_section", ""),
               "sources": e.get("article_count", 1), "reason": reason or e.get("status", "unknown"),
               "restorable": eligible, "event_id": event_id}
        if other := _watch_headlines(e, row["title"]):
            row["evidence"] = other
        if event_id in blocks:
            row["checks"] = [s for s in blocks[event_id] if re.fullmatch(r"[a-z_]{1,60}", s)][:3]
            if fresh and location_review_only(blocks[event_id]) and not protected_card(e):
                row["recheckable"] = True
        held.append(row)
    held.sort(key=_watch_priority, reverse=True)
    for n, row in enumerate(held, len(cards) + 1):
        row["id"] = n
    packet = {
        "schema": "ma-review-v1", "date": day, "run_id": run_id, "attempt": attempt,
        "review_scope": "all_cards",
        "result_path": f"results/{run_id}-{attempt}.json", "test": test,
        "cutoff": cutoff.isoformat(), "cards": cards, "held": held[:50],
        "prior": _previous(prior_receipts, day),
    }
    # Preserve every actionable ID. Trim optional context first on very busy days.
    if len(_encode(packet)) > 59_000:
        for row in packet["held"]:
            row.pop("evidence", None)
    if len(_encode(packet)) > 59_000:
        packet["held"] = held[:15]
        for card in cards:
            card["evidence"] = card["evidence"][:1]
    if len(_encode(packet)) > 59_000:
        packet["prior"] = packet["prior"][:1]
    packet["options"] = review_options(packet, briefing_json["delivery_cards"])
    packet["max_holds"] = min(10, len(cards) // 3)
    packet["digest"] = packet_digest(packet)
    return packet
