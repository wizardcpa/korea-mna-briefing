from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from newsclipper.issues import IssueCluster, cluster_event_id, cluster_items
from newsclipper.models import Briefing, ClassifiedItem


LEDGER_VERSION = 1
KST = timezone(timedelta(hours=9))
EVENT_REUSE_AFTER = timedelta(days=120)
LEADING_COUNTERPARTY_RE = re.compile(
    r"^\s*(?:\[[^\]]+\]\s*)?(?P<party>[가-힣A-Za-z0-9&.㈜ ]{2,40})\s*[,，]"
)


class EventLedgerError(RuntimeError):
    """Raised when the persisted event ledger cannot be trusted."""


def evaluate_event_history(
    items: list[ClassifiedItem],
    ledger_path: str | Path,
    *,
    as_of: datetime | None = None,
) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """Classify current transaction events as new, updated, or unchanged.

    Article titles, URLs, sources, and article counts are deliberately excluded
    from the material comparison.  A new publisher repeating an existing fact
    must not make yesterday's transaction look new again.
    """

    current_time = _as_kst(as_of or datetime.now(timezone.utc))
    ledger = load_event_ledger(ledger_path)
    previous_events = ledger.get("events", {})
    if not isinstance(previous_events, dict):
        raise EventLedgerError("Event ledger 'events' must be an object.")

    event_order: list[str] = []
    current_facts: dict[str, set[str]] = {}
    current_items: dict[str, list[ClassifiedItem]] = {}
    for cluster in cluster_items(items):
        event_id = history_event_id(cluster)
        if event_id not in current_facts:
            event_order.append(event_id)
            current_facts[event_id] = set()
            current_items[event_id] = []
        current_facts[event_id].update(material_event_facts(cluster))
        current_items[event_id].extend(cluster.items)

    statuses: dict[str, str] = {}
    display_event_ids: list[str] = []
    serialized_facts: dict[str, list[str]] = {}
    for event_id in event_order:
        facts = sorted(current_facts[event_id])
        serialized_facts[event_id] = facts
        previous = previous_events.get(event_id)
        if not isinstance(previous, dict) or not _entry_is_recent(previous, current_time):
            status = "new"
        else:
            previous_facts = {
                str(value)
                for value in previous.get("facts", [])
                if str(value).strip()
            }
            if previous.get("seed_incomplete") is True:
                seed_hashes = {
                    str(value)
                    for value in previous.get("seed_url_hashes", [])
                    if str(value).strip()
                }
                for item in current_items[event_id]:
                    if event_url_hash(item.item.url) in seed_hashes:
                        previous_facts.update(material_event_facts([item]))
            if _is_new_generation(set(facts), previous_facts):
                status = "new"
            else:
                status = "updated" if _has_material_addition(set(facts), previous_facts) else "unchanged"
        statuses[event_id] = status
        if status != "unchanged":
            display_event_ids.append(event_id)

    return display_event_ids, statuses, serialized_facts


def material_event_facts(cluster: IssueCluster | list[ClassifiedItem]) -> set[str]:
    items = cluster.items if isinstance(cluster, IssueCluster) else list(cluster)
    facts: set[str] = set()
    event_id = cluster_event_id(items)
    ownership_subject = (
        event_id.removeprefix("event:ownership-transfer:")
        if event_id.startswith("event:ownership-transfer:")
        else ""
    )
    for classified in items:
        item = classified.item
        text = _normalize_material_text(f"{item.title} {item.raw_snippet}")
        facts.update(_status_facts(text))
        facts.update(_round_facts(text))
        facts.update(_price_facts(text))
        if item.origin == "dart":
            filing = _dart_filing_family(text)
            if filing:
                facts.add(f"filing:{filing}")
        if ownership_subject:
            counterparty = _leading_counterparty(item.title, ownership_subject)
            if counterparty:
                facts.add(f"party:{counterparty}")

    # A sparse article can still carry a meaningful stage transition.  Ignore
    # governance/regulatory section labels here because the explicit title
    # signals above are safer and do not churn on classifier-only differences.
    if any(item.stage == "딜 무산/후속" for item in items):
        facts.add("status:failed")
    if any(item.stage == "확정 딜/공시" for item in items):
        facts.add("stage:confirmed")
    elif any(item.stage == "진행 중 딜/매각설" for item in items):
        facts.add("stage:ongoing")

    return facts or {"status:observed"}


def history_event_id(cluster: IssueCluster) -> str:
    """Return a conservative cross-day identity.

    Only ownership-transfer IDs with an explicit transaction subject are
    trusted semantically across different URLs.  Noisy fallback keys such as
    ``funding:삼성`` are reduced to the representative article URL (or title),
    so an ambiguous match fails open and is shown rather than silently hidden.
    """

    semantic_id = cluster_event_id(cluster)
    if semantic_id.startswith("event:ownership-transfer:"):
        return semantic_id
    representative = cluster.representative
    url = _normalize_event_url(representative.item.url)
    if url:
        anchor = "url:" + url
    else:
        title = _normalize_material_text(representative.item.title)
        anchor = "title:" + title
    return "event:article:" + hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:24]


def event_url_hash(url: str) -> str:
    normalized = _normalize_event_url(url)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def load_event_ledger(path: str | Path) -> dict[str, Any]:
    ledger_path = Path(path)
    if not ledger_path.exists():
        return {"version": LEDGER_VERSION, "updated_at": None, "events": {}}
    try:
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EventLedgerError(f"Cannot read event ledger: {ledger_path}") from exc
    if not isinstance(payload, dict) or payload.get("version") != LEDGER_VERSION:
        raise EventLedgerError(
            f"Unsupported event ledger schema in {ledger_path}; expected version {LEDGER_VERSION}."
        )
    if not isinstance(payload.get("events"), dict):
        raise EventLedgerError(f"Event ledger has an invalid events object: {ledger_path}")
    _validate_ledger_payload(payload, ledger_path)
    return payload


def record_sent_events(
    briefing: Briefing,
    ledger_path: str | Path,
    recorded_at: datetime | None = None,
    *,
    seed_url_hashes: dict[str, list[str]] | None = None,
) -> None:
    """Persist event state only after Telegram delivery has succeeded."""

    if briefing.display_event_ids is None:
        return
    timestamp = (recorded_at or datetime.now(timezone.utc)).astimezone(KST).isoformat()
    current_time = datetime.fromisoformat(timestamp)
    payload = load_event_ledger(ledger_path)
    events = payload.setdefault("events", {})
    current_event_ids = set(briefing.event_statuses)
    for event_id in list(events):
        entry = events[event_id]
        if event_id not in current_event_ids and not _entry_is_recent(entry, current_time):
            del events[event_id]
    for event_id, status in briefing.event_statuses.items():
        previous = events.get(event_id)
        if isinstance(previous, dict) and _entry_is_recent(previous, current_time):
            entry = dict(previous)
        else:
            entry = {}
        prior_facts = {
            str(value)
            for value in entry.get("facts", [])
            if str(value).strip()
        }
        if status == "new" and _is_new_generation(
            set(briefing.event_facts.get(event_id, [])),
            prior_facts,
        ):
            entry = {}
            prior_facts = set()
        was_seed_incomplete = entry.get("seed_incomplete") is True
        if status in {"new", "updated"} or was_seed_incomplete:
            # The ledger is a record of facts that were actually delivered,
            # not every fact merely observed by the collector.  Unchanged
            # events only refresh last_seen.
            prior_facts.update(briefing.event_facts.get(event_id, []))
        entry["facts"] = sorted(prior_facts)
        entry["first_seen"] = entry.get("first_seen") or timestamp
        entry["last_seen"] = timestamp
        if status in {"new", "updated"}:
            entry["last_sent"] = timestamp
            entry["last_sent_status"] = status
        if seed_url_hashes is not None and event_id in seed_url_hashes:
            entry["seed_incomplete"] = True
            entry["seed_url_hashes"] = sorted(
                {value for value in seed_url_hashes[event_id] if value}
            )
        elif was_seed_incomplete:
            entry.pop("seed_incomplete", None)
            entry.pop("seed_url_hashes", None)
        events[event_id] = entry

    payload["version"] = LEDGER_VERSION
    payload["updated_at"] = timestamp
    _write_json_atomic(Path(ledger_path), payload)


def _status_facts(text: str) -> set[str]:
    groups = {
        "status:failed": ["무산", "불발", "철회", "취소", "결렬", "중단"],
        "status:completed": ["거래종결", "인수완료", "잔금완납", "대금완납", "클로징"],
        "status:contract": ["주식양수도계약", "본계약", "spa체결", "인수계약체결"],
        "status:tender-offer": ["공개매수"],
        "status:take-private": ["자진상폐", "자진상장폐지", "상장폐지추진"],
        "status:preferred-bidder": ["우선협상대상자", "우협대상자"],
        "status:binding-bid": ["본입찰"],
        "status:preliminary-bid": ["예비입찰"],
        "status:due-diligence": ["실사착수", "본실사", "실사돌입"],
        "status:regulatory-approved": ["기업결합승인", "조건부승인", "인수승인", "합병승인"],
        "status:regulatory-blocked": ["기업결합불허", "승인불허", "심사기각"],
        "status:shareholder-reaction": ["주주서한", "주주가치", "행동주의", "이해상충", "대체인수자"],
    }
    return {
        fact
        for fact, terms in groups.items()
        if any(term in text for term in terms)
    }


def _entry_is_recent(entry: object, as_of: datetime) -> bool:
    if not isinstance(entry, dict):
        return False
    timestamp = entry.get("last_seen") or entry.get("last_sent")
    if not timestamp:
        return False
    seen_at = _parse_ledger_timestamp(timestamp)
    return _as_kst(as_of) - seen_at <= EVENT_REUSE_AFTER


def _parse_ledger_timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise EventLedgerError(f"Invalid event ledger timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise EventLedgerError(f"Event ledger timestamp must include a timezone: {value!r}")
    return parsed.astimezone(KST)


def _as_kst(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Event history timestamps must include a timezone.")
    return value.astimezone(KST)


def _has_material_addition(current: set[str], previous: set[str]) -> bool:
    additions = current - previous
    if not additions:
        return False

    phase_rank = {"stage:ongoing": 1, "stage:confirmed": 2}
    previous_phase = max((phase_rank.get(value, 0) for value in previous), default=0)
    for fact in additions:
        if fact == "status:observed":
            continue
        if fact.startswith("stage:") and phase_rank.get(fact, 0) <= previous_phase:
            continue
        return True
    return False


def _is_new_generation(current: set[str], previous: set[str]) -> bool:
    terminal = {"status:failed", "status:completed"}
    active = {
        "stage:ongoing",
        "status:tender-offer",
        "status:preliminary-bid",
        "status:binding-bid",
        "status:due-diligence",
    }
    return bool(
        previous.intersection(terminal)
        and current.intersection(active)
        and not current.intersection(terminal)
    )


def _round_facts(text: str) -> set[str]:
    facts: set[str] = set()
    for label, terms in {
        "seed": ["시드", "seed"],
        "pre-a": ["프리a", "prea"],
        "series-a": ["시리즈a", "seriesa"],
        "series-b": ["시리즈b", "seriesb"],
        "series-c": ["시리즈c", "seriesc"],
        "series-d": ["시리즈d", "seriesd"],
        "series-e": ["시리즈e", "seriese"],
        "pre-ipo": ["프리ipo", "preipo"],
    }.items():
        if any(term in text for term in terms):
            facts.add(f"round:{label}")
    return facts


def _price_facts(text: str) -> set[str]:
    facts: set[str] = set()
    patterns = [
        r"(?:공개매수가|매수가|주당)(\d[\d,]*(?:\.\d+)?원)",
        r"(?:거래대금|인수가|매각가)(\d[\d,]*(?:\.\d+)?(?:조원|억원|억|만원|원))",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            facts.add(f"price:{match.group(1).replace(',', '')}")
    return facts


def _dart_filing_family(text: str) -> str:
    families = [
        ("tender-offer-report", ["공개매수신고서"]),
        ("share-transfer-contract", ["최대주주변경을수반하는주식양수도계약체결"]),
        ("merger-decision", ["회사합병결정", "합병결정"]),
        ("share-acquisition", ["타법인주식및출자증권양수", "타법인주식및출자증권취득"]),
        ("share-disposal", ["타법인주식및출자증권양도", "타법인주식및출자증권처분"]),
        ("deal-completion", ["합병등종료보고서", "자산양수도종료보고서"]),
    ]
    for label, terms in families:
        if any(term in text for term in terms):
            return label
    return ""


def _normalize_material_text(value: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]", "", value.lower())


def _leading_counterparty(title: str, ownership_subject: str) -> str:
    match = LEADING_COUNTERPARTY_RE.search(title)
    if not match:
        return ""
    party = _normalize_material_text(match.group("party"))
    if not party or party == ownership_subject:
        return ""
    if party in {"단독", "속보", "뉴스", "공시"} or re.fullmatch(r"\d+(?:조|억|만)?원(?:에)?", party):
        return ""
    return party


def _normalize_event_url(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return text
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path,
            parts.query,
            "",
        )
    )


def _validate_ledger_payload(payload: dict[str, Any], ledger_path: Path) -> None:
    updated_at = payload.get("updated_at")
    if updated_at is not None:
        _reject_implausible_future(_parse_ledger_timestamp(updated_at))
    events = payload["events"]
    for event_id, entry in events.items():
        if not isinstance(event_id, str) or not event_id.strip():
            raise EventLedgerError(f"Event ledger contains an invalid event ID: {ledger_path}")
        if not isinstance(entry, dict):
            raise EventLedgerError(f"Event ledger entry must be an object: {event_id}")
        facts = entry.get("facts", [])
        if not isinstance(facts, list) or any(not isinstance(value, str) for value in facts):
            raise EventLedgerError(f"Event ledger facts must be a string array: {event_id}")
        for field in ("first_seen", "last_seen", "last_sent"):
            value = entry.get(field)
            if value is not None:
                _reject_implausible_future(_parse_ledger_timestamp(value))
        if "seed_incomplete" in entry and not isinstance(entry["seed_incomplete"], bool):
            raise EventLedgerError(f"Event ledger seed_incomplete must be boolean: {event_id}")
        hashes = entry.get("seed_url_hashes", [])
        if not isinstance(hashes, list) or any(not isinstance(value, str) for value in hashes):
            raise EventLedgerError(f"Event ledger seed_url_hashes must be a string array: {event_id}")


def _reject_implausible_future(value: datetime) -> None:
    if value > datetime.now(timezone.utc).astimezone(KST) + timedelta(days=2):
        raise EventLedgerError(f"Event ledger timestamp is implausibly far in the future: {value.isoformat()}")


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
