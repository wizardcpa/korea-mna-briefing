from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from newsclipper.senders.telegram import visible_utf16_length


RECEIPT_SCHEMA = "korea-mna-briefing.telegram-delivery-receipt.v1"
LATEST_SCHEMA = "korea-mna-briefing.telegram-delivery-latest.v1"


def rendered_telegram_card_count(source_text: str) -> int | None:
    """Count visible cards, not the legal events bundled inside each card.

    Current cards use numbered bold headlines; earlier HTML cards linked the
    numbered headline itself. Supporting links, section headings and repeated
    section numbering never count as extra cards. Unknown legacy prose returns
    None so callers can retain the historical event-count fallback explicitly.
    """
    count = len(re.findall(
        r"(?m)^\s*\d+\.\s+(?:<b>[^\r\n]+</b>(?:\s*·[^\r\n<]*)?|<a\s+[^>]+>[^\r\n]+</a>)\s*$",
        source_text,
    ))
    if count:
        return count
    if re.search(r"(?m)^\s*(?:<b>)?오늘 신규·중요 업데이트 없음(?:</b>)?\s*$", source_text):
        return 0
    return None


def write_telegram_delivery_receipt(
    receipt_path: str | Path,
    *,
    source_text: str,
    sent_messages: Sequence[str],
    responses: Sequence[Mapping[str, Any]],
    briefing_date: str,
    generated_at: datetime,
    collection_cutoff_at: datetime | None = None,
    event_ids: Sequence[str] = (),
    delivered_event_facts: Mapping[str, Sequence[str]] | None = None,
    latest_path: str | Path | None = None,
    receipt_reference: str = "",
    sent_at: datetime | str | None = None,
    provenance: str = "live_telegram_api",
    run_context: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Persist a secret-free receipt containing the exact Telegram payloads."""

    messages = [str(message) for message in sent_messages]
    response_rows = [dict(response) for response in responses]
    if not messages:
        raise ValueError("Telegram receipt requires at least one sent message.")
    if len(messages) != len(response_rows):
        raise ValueError(
            "Telegram receipt requires one API response per sent message."
        )
    if any(response.get("ok") is not True for response in response_rows):
        raise ValueError(
            "Telegram receipt requires a successful API response for every message."
        )

    context = _delivery_run_context(run_context)
    resolved_sent_at = _resolved_sent_at(sent_at, response_rows)
    normalized_event_ids = _unique_strings(event_ids)
    normalized_facts = {
        str(event_id): sorted({str(fact) for fact in facts})
        for event_id, facts in (delivered_event_facts or {}).items()
    }
    for event_id in normalized_facts:
        if event_id not in normalized_event_ids:
            normalized_event_ids.append(event_id)
    visual_card_count = rendered_telegram_card_count(source_text)

    message_rows = [
        _message_receipt_row(index, message, response_rows[index - 1])
        for index, message in enumerate(messages, 1)
    ]
    captured_ids = sum(
        row["telegram_message_id"] is not None
        for row in message_rows
    )
    if captured_ids == len(message_rows) and message_rows:
        message_id_capture = "captured"
    elif captured_ids:
        message_id_capture = "partial"
    else:
        message_id_capture = "unavailable"

    source_sha256 = _sha256_text(source_text)
    run_id = context.get("run_id", "")
    receipt_id_suffix = run_id or (
        resolved_sent_at.strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + source_sha256[:12]
    )
    receipt: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "schema_version": 1,
        "receipt_id": f"telegram:{briefing_date}:{receipt_id_suffix}",
        "status": "delivered",
        "provenance": provenance,
        "channel": "telegram",
        "briefing_date": briefing_date,
        "generated_at": generated_at.isoformat(),
        "sent_at": resolved_sent_at.isoformat(),
        "repository": context.get("repository", ""),
        "workflow_run": _without_empty_values(
            {
                "run_id": run_id,
                "run_attempt": context.get("run_attempt", ""),
                "workflow": context.get("workflow", ""),
                "event": context.get("event", ""),
                "source_sha": context.get("source_sha", ""),
                "ref_name": context.get("ref_name", ""),
                "url": context.get("run_url", ""),
            }
        ),
        "artifact": _artifact_reference(context, briefing_date),
        "source_message": {
            "sha256": source_sha256,
            "utf8_bytes": len(source_text.encode("utf-8")),
            "visible_utf16_length": visible_utf16_length(source_text),
        },
        "briefing": {
            "card_count": visual_card_count if visual_card_count is not None else len(normalized_event_ids),
            "card_count_basis": "rendered_headlines" if visual_card_count is not None else "legacy_event_ids",
            "event_count": len(normalized_event_ids),
            "event_ids": normalized_event_ids,
            "delivered_event_facts": normalized_facts,
        },
        "delivery": {
            "message_count": len(message_rows),
            "message_id_capture": message_id_capture,
            "messages": message_rows,
        },
    }
    destination = context.get("destination", "")
    if collection_cutoff_at is not None:
        receipt["collection_cutoff_at"] = collection_cutoff_at.isoformat()
    if destination.startswith("@"):
        receipt["destination"] = destination

    receipt_bytes = _json_bytes(receipt)
    _atomic_write(Path(receipt_path), receipt_bytes)

    if latest_path is not None:
        reference = receipt_reference or _receipt_reference(Path(receipt_path))
        latest = {
            "schema": LATEST_SCHEMA,
            "schema_version": 1,
            "briefing_date": briefing_date,
            "sent_at": resolved_sent_at.isoformat(),
            "run_id": run_id,
            "receipt_id": receipt["receipt_id"],
            "receipt_path": reference,
            "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        }
        _atomic_write(Path(latest_path), _json_bytes(latest))

    return receipt


def last_delivered_collection_cutoff(latest_path: str | Path) -> datetime | None:
    """Read a verified successful receipt without mistaking send time for coverage.

    Legacy receipts store the coverage watermark in their exact sent header.
    Fall back to that briefing day's start if the old header is unavailable.
    A malformed existing pointer must be repaired instead of silently skipping
    the period it may cover. Missing state is expected on a first installation.
    """
    latest_file = Path(latest_path)
    if not latest_file.is_file():
        return None
    latest = json.loads(latest_file.read_text(encoding="utf-8"))
    receipt_root = latest_file.resolve().parent
    reference = Path(latest["receipt_path"])
    # Writers historically use paths relative to their working directory.
    # Downloaded artifact trees instead resolve the standard receipt-folder
    # prefix relative to this pointer's parent. Support both representations
    # only within the receipt directory, with a single existing match.
    candidates = {(receipt_root.parent / reference).resolve(), reference.resolve()}
    contained = {path for path in candidates if path.is_relative_to(receipt_root)}
    if not contained:
        raise ValueError("Delivery receipt path escapes the receipt directory.")
    existing = [path for path in contained if path.is_file()]
    if len(existing) > 1:
        raise ValueError("Delivery receipt path is ambiguous.")
    if not existing:
        raise FileNotFoundError("Referenced delivery receipt does not exist.")
    receipt_path = existing[0]
    receipt_bytes = receipt_path.read_bytes()
    if hashlib.sha256(receipt_bytes).hexdigest() != latest.get("receipt_sha256"):
        raise ValueError("Latest delivery receipt checksum mismatch.")
    receipt = json.loads(receipt_bytes)
    if (receipt.get("schema") != RECEIPT_SCHEMA
            or receipt.get("status") != "delivered"
            or receipt.get("receipt_id") != latest.get("receipt_id")):
        raise ValueError("Latest delivery receipt is not a matching successful delivery.")
    kst = timezone(timedelta(hours=9))
    if receipt.get("collection_cutoff_at"):
        cutoff = datetime.fromisoformat(receipt["collection_cutoff_at"])
        if cutoff.tzinfo is None:
            raise ValueError("Delivery coverage watermark must include a timezone.")
    else:
        messages = receipt.get("delivery", {}).get("messages", [])
        text = messages[0].get("text", "") if messages else ""
        header = re.search(r"브리핑\s*·\s*(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}) 기준", text)
        cutoff = (
            datetime.strptime(header.group(1), "%Y.%m.%d %H:%M").replace(tzinfo=kst)
            if header else datetime.fromisoformat(receipt["briefing_date"]).replace(tzinfo=kst)
        )
    if cutoff > datetime.fromisoformat(receipt["sent_at"]):
        raise ValueError("Delivery coverage watermark is later than its delivery.")
    return cutoff


def _message_receipt_row(
    sequence: int,
    message: str,
    response: Mapping[str, Any],
) -> dict[str, Any]:
    result = response.get("result")
    if not isinstance(result, Mapping):
        result = {}
    message_id = result.get("message_id")
    telegram_date = result.get("date")
    telegram_sent_at = ""
    if isinstance(telegram_date, (int, float)):
        telegram_sent_at = datetime.fromtimestamp(
            telegram_date,
            tz=timezone.utc,
        ).isoformat()
    return {
        "sequence": sequence,
        "telegram_message_id": (
            int(message_id)
            if isinstance(message_id, (int, float))
            else None
        ),
        "telegram_sent_at": telegram_sent_at or None,
        "sha256": _sha256_text(message),
        "utf8_bytes": len(message.encode("utf-8")),
        "visible_utf16_length": visible_utf16_length(message),
        "text": message,
    }


def _delivery_run_context(
    override: Mapping[str, str] | None,
) -> dict[str, str]:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    values = {
        "repository": repository,
        "run_id": run_id,
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "workflow": os.environ.get("GITHUB_WORKFLOW", ""),
        "event": os.environ.get("GITHUB_EVENT_NAME", ""),
        "source_sha": os.environ.get("GITHUB_SHA", ""),
        "ref_name": os.environ.get("GITHUB_REF_NAME", ""),
        "destination": os.environ.get("TELEGRAM_CHAT_ID", ""),
        "run_url": (
            f"{server_url}/{repository}/actions/runs/{run_id}"
            if repository and run_id
            else ""
        ),
    }
    if override:
        values.update(
            {
                str(key): str(value)
                for key, value in override.items()
                if value is not None
            }
        )
    return values


def _artifact_reference(
    context: Mapping[str, str],
    briefing_date: str,
) -> dict[str, str]:
    run_id = context.get("run_id", "")
    if not run_id:
        return {}
    return {
        "name": f"ma-briefing-{run_id}",
        "telegram_path": f"{briefing_date}/telegram.txt",
        "briefing_json_path": f"{briefing_date}/briefing.json",
    }


def _resolved_sent_at(
    explicit: datetime | str | None,
    responses: Sequence[Mapping[str, Any]],
) -> datetime:
    if isinstance(explicit, datetime):
        return _aware_datetime(explicit)
    if isinstance(explicit, str) and explicit.strip():
        return _aware_datetime(datetime.fromisoformat(explicit.strip()))
    telegram_dates = [
        result.get("date")
        for response in responses
        if isinstance((result := response.get("result")), Mapping)
        and isinstance(result.get("date"), (int, float))
    ]
    if telegram_dates:
        return datetime.fromtimestamp(max(telegram_dates), tz=timezone.utc)
    return datetime.now(timezone.utc)


def _aware_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _unique_strings(values: Sequence[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = str(value).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result


def _without_empty_values(values: Mapping[str, str]) -> dict[str, str]:
    return {key: value for key, value in values.items() if str(value).strip()}


def _receipt_reference(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)
