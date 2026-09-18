"""Replay different archived days in order using simulation-only delivery history.

The manifest is a JSON array of {input, briefing, expectations?}. Paths are
relative to the manifest, or absolute. No network or message delivery occurs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from replay_saved_collection import code_snapshot, replay, state_snapshot, write_json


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
    before_source, before_state = code_snapshot(), state_snapshot()
    output.mkdir(parents=True, exist_ok=True)
    previous = ledger.resolve()
    results = []
    for index, entry in enumerate(entries, 1):
        destination = output / f"day-{index:02d}"
        replay(entry["input"], entry["briefing"], previous, destination,
               repeat=index == len(entries), expectations=entry.get("expectations"), receipt_dir=receipts)
        report = json.loads((destination / "verification.json").read_text(encoding="utf-8"))
        results.append({key: report[key] for key in (
            "input_sha256", "baseline_sha256", "source_item_count", "card_count", "section_counts", "checks")})
        previous = destination / "simulation-only-ledger.json"
    result = {"mode": "sequential_saved_days_simulated_history", "days": results,
              "operational_state_unchanged": state_snapshot() == before_state,
              "source_unchanged": code_snapshot() == before_source}
    write_json(output / "sequence-verification.json", result)
    if not result["operational_state_unchanged"] or not result["source_unchanged"]:
        raise SystemExit("Source or operational state changed during sequence verification")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--receipts", type=Path)
    args = parser.parse_args()
    run_sequence(args.manifest, args.ledger, args.out, args.receipts)
