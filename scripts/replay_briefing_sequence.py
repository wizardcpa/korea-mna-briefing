"""Replay different archived days in order using simulation-only delivery history.

The manifest is a JSON array of {input, briefing, expectations?}. Paths are
relative to the manifest, or absolute. No network or message delivery occurs.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit_transaction_replay import compare, sources
from scripts.replay_saved_collection import REPO, code_snapshot, digest, replay, state_snapshot, write_json

from newsclipper.pipeline import KST


def read(path):
    return path.read_text(encoding="utf-8")


def replay_dates(entries):
    dates = []
    for entry in entries:
        cutoff = datetime.fromisoformat(json.loads(read(entry["briefing"]))["collection_cutoff_at"])
        if cutoff.tzinfo is None:
            raise ValueError("Archive cutoff must include a timezone")
        day = cutoff.astimezone(KST).date().isoformat()
        if dates and day <= dates[-1]:
            raise ValueError("Archive days must be distinct and chronological")
        dates.append(day)
    return dates


def carry_visible_titles(destination, day, report, receipts):
    # Some history checks compare the actual visible title/URL in addition to
    # ledger facts. Supply that evidence only inside the temporary simulation.
    message = destination / "preview" / "telegram.txt"
    folder = receipts / day
    folder.mkdir()
    write_json(folder / "simulation-only.json", {
        "provenance": "offline_simulation_only", "status": "delivered", "channel": "telegram",
        "sent_at": report["simulated_at"],
        # Older replay reports contain extracted card facts but no record of
        # what Telegram showed. Preserve their text-only receipt.
        **({"briefing": report["receipt_briefing"]} if "receipt_briefing" in report else {}),
        "delivery": {"messages": [{"text": message.read_bytes().decode("utf-8"), "sha256": digest(message)}]},
    })


def compare_day(original, destination):
    preview = destination / "preview"
    before = json.loads(read(original))
    after = json.loads(read(preview / "briefing.json"))
    result = compare(before, after)
    audit = json.loads(read(preview / "collection_audit.json"))
    reasons = {row["event_id"]: row["reason_codes"] for row in audit.get("quality_review", [])}
    excluded = defaultdict(list)
    by_event = {}
    by_url = defaultdict(set)
    for event in audit["events"]:
        if event["outcome"] == "selected_for_delivery":
            continue
        codes = reasons.get(event["event_id"]) or [event.get("exclusion_reason") or event["outcome"]]
        by_event[event["event_id"]] = codes
        for reason in codes:
            excluded[reason].append(event["title"])
    for event in after["events"]:
        for url in sources(event):
            by_url[url].update(by_event.get(event["event_id"], []))
    for item in audit["items"]:
        if item["outcome"] == "classifier_irrelevant":
            stage = item["classification"].get("stage") or "미상"
            reason = item.get("exclusion_reason") or f"classifier_irrelevant/{stage}"
            excluded[reason].append(item["title"])
            if item.get("url"):
                by_url[item["url"]].add(reason)
    for row in result["old_cards_without_public_source_match"]:
        row["matched_exclusion_reasons"] = sorted({
            reason for url in row.pop("source_urls") for reason in by_url[url]
        })
    result["excluded_by_reason"] = {key: list(dict.fromkeys(titles)) for key, titles in excluded.items()}
    write_json(destination / "changes.json", result)
    return result


def run_sequence(manifest_path: Path, ledger: Path, output: Path, receipts: Path | None):
    manifest_path = manifest_path.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, list) or len(manifest) < 2:
        raise ValueError("A cross-day replay requires at least two archived inputs")
    output = output.resolve()
    entries = []
    for entry in manifest:
        resolved = {key: (manifest_path.parent / entry[key]).resolve()
                    for key in ("input", "briefing", "expectations") if entry.get(key)}
        if not all(key in resolved for key in ("input", "briefing")):
            raise ValueError("Each day requires raw input and original briefing paths")
        if any(path.is_relative_to(output) for path in resolved.values()):
            raise ValueError("Sequence output must not contain source inputs")
        entries.append(resolved)
    protected = [REPO / name for name in (".delivery-receipts", ".briefing-state", ".sent-markers")]
    if receipts is not None:
        protected.append(receipts.resolve())
    if any(output.is_relative_to(directory) for directory in protected):
        raise ValueError("Use a separate directory for simulated history")
    before_source, before_state = code_snapshot(), state_snapshot()
    output.mkdir(parents=True, exist_ok=True)
    previous = ledger.resolve()
    results = []
    dates = replay_dates(entries)
    if receipts is not None and not receipts.is_dir():
        raise ValueError("Receipt directory does not exist")
    with TemporaryDirectory(prefix="offline-history-") as scratch:
        history = Path(scratch)
        if receipts is not None:
            for folder in receipts.iterdir():
                if folder.is_dir() and folder.name < dates[0]:
                    shutil.copytree(folder, history / folder.name)
        for index, (day, entry) in enumerate(zip(dates, entries), 1):
            destination = output / f"day-{index:02d}"
            fixture = REPO / "tests" / "fixtures" / "briefing_replay" / f"{day}.json"
            expectations = entry.get("expectations", fixture if fixture.exists() else None)
            print(f"Replaying {day} ({index}/{len(entries)})", flush=True)
            report = replay(entry["input"], entry["briefing"], previous, destination,
                            repeat=index == len(entries), expectations=expectations, receipt_dir=history,
                            collect_failures=True)
            changes = compare_day(entry["briefing"], destination)
            results.append({"date": day, "original_card_count": changes["before"], **{
                key: report[key] for key in ("input_sha256", "baseline_sha256", "source_item_count",
                                             "card_count", "section_counts", "checks")}})
            previous = destination / "simulation-only-ledger.json"
            carry_visible_titles(destination, day, report, history)
            write_json(output / "progress.json", results)
            print(f"Compared {day}: {changes['before']} originally, {changes['after']} in replay", flush=True)
            if os.environ.get("GITHUB_ACTIONS") == "true":
                failed = [key for key, passed in report["checks"].items() if not passed]
                level = "error" if failed else "notice"
                print(f"::{level} title={day}::Cards {changes['before']} -> {changes['after']}. Failed checks {failed}", flush=True)
    result = {"mode": "sequential_saved_days_simulated_history", "days": results,
              "operational_state_unchanged": state_snapshot() == before_state,
              "source_unchanged": code_snapshot() == before_source}
    write_json(output / "sequence-verification.json", result)
    if not result["operational_state_unchanged"] or not result["source_unchanged"]:
        raise SystemExit("Source or operational state changed during sequence verification")
    failures = [f"{row['date']} {name}" for row in results for name, passed in row["checks"].items() if not passed]
    if failures:
        raise SystemExit("Replay checks failed: " + ", ".join(failures))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--receipts", type=Path)
    args = parser.parse_args()
    run_sequence(args.manifest, args.ledger, args.out, args.receipts)
