from __future__ import annotations

import argparse
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.business_calendar import lookback_hours, non_business_day_reason

from newsclipper.delivery_receipt import last_delivered_collection_cutoff, write_telegram_delivery_receipt
from newsclipper.env import load_dotenv
from newsclipper.event_history import load_event_ledger, record_sent_events
from newsclipper.pipeline import run_pipeline
from newsclipper.senders.email_sender import send_email_message
from newsclipper.senders.telegram import (
    prepare_telegram_messages,
    send_telegram_message,
)

KST = timezone(timedelta(hours=9))


def main() -> int:
    parser = argparse.ArgumentParser(description="Korean M&A news clipping pipeline")
    parser.add_argument("--mode", choices=["sample", "live"], default="sample")
    parser.add_argument("--out", default="output")
    parser.add_argument("--since-hours", default="auto")
    parser.add_argument("--max-per-query", type=int, default=100)
    parser.add_argument("--archive-root", default="")
    parser.add_argument(
        "--geography-cache",
        default="",
        help="Optional country-evidence cache for live runs, separate from delivery history.",
    )
    parser.add_argument(
        "--event-ledger",
        default=".briefing-state/events-v1.json",
        help="Persistent cross-day event state for live runs; pass an empty value to disable.",
    )
    parser.add_argument(
        "--comparison-event-ledger",
        default="",
        help="Existing read-only history baseline for an authorized resend; successful delivery is still recorded in --event-ledger.",
    )
    parser.add_argument("--send-telegram", action="store_true")
    parser.add_argument("--morning-review", action="store_true",
                        help="Offer the normal morning dispatch for scheduled review and deliver at 08:35 KST.")
    parser.add_argument(
        "--delivery-receipt",
        default="",
        help="Write a JSON receipt after a successful Telegram delivery.",
    )
    parser.add_argument(
        "--delivery-receipt-latest",
        default="",
        help="Write a pointer to the latest successful delivery receipt.",
    )
    parser.add_argument("--send-email", action="store_true")
    parser.add_argument("--send-on-holiday", action="store_true",
                        help="Explicitly allow a manual delivery on a Korean holiday or weekend.")
    args = parser.parse_args()

    if args.mode == "live" and (args.send_telegram or args.send_email) and not args.send_on_holiday:
        reason = non_business_day_reason(datetime.now(KST).date())
        if reason:
            print(f"Delivery skipped: {reason}")
            return 0
    load_dotenv()
    if args.mode == "live" and not _has_live_source_credentials():
        raise RuntimeError("Live mode requires NAVER_CLIENT_ID/NAVER_CLIENT_SECRET or DART_API_KEY.")
    out_dir = _resolve_output_dir(args.out, args.archive_root)
    since_hours = _resolve_since_hours(
        args.since_hours,
        latest_receipt_path=args.delivery_receipt_latest if args.mode == "live" else "",
    )
    event_ledger_path = Path(args.event_ledger) if args.mode == "live" and str(args.event_ledger).strip() else None
    comparison_event_ledger_path = event_ledger_path
    if str(args.comparison_event_ledger).strip():
        if args.mode != "live" or event_ledger_path is None:
            raise ValueError("--comparison-event-ledger requires live mode and an enabled --event-ledger.")
        comparison_event_ledger_path = Path(args.comparison_event_ledger)
        if not comparison_event_ledger_path.is_file():
            raise ValueError("--comparison-event-ledger must name an existing ledger file.")
        if comparison_event_ledger_path.resolve() == event_ledger_path.resolve():
            raise ValueError("--comparison-event-ledger must be separate from the delivery ledger.")
        load_event_ledger(comparison_event_ledger_path)
        # Generation reads the separate baseline, so validate the eventual
        # recording destination before any message can be sent as well.
        load_event_ledger(event_ledger_path)
    morning = None
    if (args.morning_review and args.mode == "live" and args.send_telegram
            and not args.send_on_holiday and not args.comparison_event_ledger
            and args.delivery_receipt_latest and event_ledger_path is not None):
        from newsclipper.morning_review import MorningReview
        morning = MorningReview.for_workflow(Path(args.delivery_receipt_latest).parent)
    briefing, outputs = run_pipeline(
        mode=args.mode,
        out_dir=out_dir,
        since_hours=since_hours,
        max_per_query=args.max_per_query,
        event_ledger_path=comparison_event_ledger_path,
        **({"morning_review": morning} if morning else {}),
        geography_cache_path=Path(args.geography_cache) if args.mode == "live" and args.geography_cache else None,
    )
    print(f"Generated {len(briefing.items)} classified items")
    print(f"Lookback hours: {since_hours}")
    for name, path in outputs.items():
        print(f"{name}: {path}")
    if args.send_telegram:
        text = outputs["telegram"].read_text(encoding="utf-8")
        sent_messages = prepare_telegram_messages(text)
        if morning:
            morning.wait_to_send()
        responses = send_telegram_message(text)
        if args.delivery_receipt:
            delivered_facts = briefing.delivered_event_facts or {}
            delivered_event_ids = (
                briefing.display_event_ids
                if briefing.display_event_ids is not None
                else list(delivered_facts)
            )
            write_telegram_delivery_receipt(
                args.delivery_receipt,
                source_text=text,
                sent_messages=sent_messages,
                responses=responses,
                briefing_date=briefing.generated_at_kst.strftime("%Y-%m-%d"),
                generated_at=briefing.generated_at,
                collection_cutoff_at=briefing.collection_cutoff_at,
                event_ids=delivered_event_ids,
                delivered_event_facts=delivered_facts,
                latest_path=(
                    args.delivery_receipt_latest
                    if args.delivery_receipt_latest
                    else None
                ),
            )
        if event_ledger_path is not None:
            record_sent_events(briefing, event_ledger_path)
        print("telegram: sent")
    if args.send_email:
        subject = f"한국 M&A 브리핑 - {briefing.generated_at_kst.strftime('%Y-%m-%d')}"
        text = outputs["telegram"].read_text(encoding="utf-8")
        html = outputs["html"].read_text(encoding="utf-8")
        send_email_message(subject, text_body=text, html_body=html)
        print("email: sent")
    return 0


def _resolve_output_dir(out: str, archive_root: str) -> Path:
    if not archive_root:
        return Path(out)
    today = datetime.now(KST).strftime("%Y-%m-%d")
    return Path(archive_root) / today


def _resolve_since_hours(
    value: str, now: datetime | None = None, *, latest_receipt_path: str = "",
) -> int:
    normalized = str(value).strip().lower()
    current = now or datetime.now(KST)
    if normalized == "auto":
        hours = lookback_hours(current)
        cutoff = last_delivered_collection_cutoff(latest_receipt_path) if latest_receipt_path else None
        if cutoff is not None:
            recovery_hours = math.ceil((current - cutoff).total_seconds() / 3600)
            hours = max(hours, recovery_hours)
        return hours
    try:
        hours = int(normalized)
    except ValueError as exc:
        raise ValueError("--since-hours must be a positive integer or 'auto'.") from exc
    if hours <= 0:
        raise ValueError("--since-hours must be greater than 0.")
    return hours


def _has_live_source_credentials() -> bool:
    has_naver = bool(os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET"))
    has_dart = bool(os.environ.get("DART_API_KEY"))
    return has_naver or has_dart


if __name__ == "__main__":
    raise SystemExit(main())
