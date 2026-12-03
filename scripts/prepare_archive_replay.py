"""Collect the last 21 delivered mornings and the ledger before the first one.

Only this preparation step needs GitHub read access. The simulation runs in
a separate process with no delivery credentials or access to live sources.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import subprocess


def delivered_days(receipts, count):
    days = []
    for folder in sorted(receipts.glob("????-??-??"), reverse=True):
        candidates = []
        for path in folder.glob("*.json"):
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("status") == "delivered" and row.get("channel") == "telegram":
                candidates.append(row)
        if candidates:
            # Include the original morning even if a corrected resend followed.
            first = min(candidates, key=lambda row: row["sent_at"])
            if first["briefing_date"] != date.fromisoformat(folder.name).isoformat():
                raise ValueError(f"Receipt date mismatch in {folder}")
            days.append(first)
        if len(days) == count:
            return days[::-1]
    raise ValueError(f"Only {len(days)} of {count} required delivery days available")


def prepare(output, repository):
    root = Path(__file__).resolve().parents[1]
    days = delivered_days(root / ".delivery-receipts", 21)
    output.mkdir(parents=True, exist_ok=False)
    sha = days[0]["workflow_run"]["source_sha"]
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Missing pre-delivery commit")
    ledger = subprocess.check_output(
        ["git", "show", f"{sha}:.briefing-state/events-v1.json"], cwd=root)
    (output / "baseline.json").write_bytes(ledger)
    entries = []
    for receipt in days:
        day = receipt["briefing_date"]
        run = str(int(receipt["workflow_run"]["run_id"]))
        destination = output / day
        print(f"Collecting {day} from run {run}", flush=True)
        subprocess.run(["gh", "run", "download", run, "--repo", repository, "--name",
                        f"ma-briefing-{run}", "--dir", str(destination)], check=True)
        folder = destination / "archive" / day
        briefing = folder / "briefing.json"
        source = folder / "collection_input.json"
        if not source.is_file() or not (folder / "collection_audit.json").is_file():
            raise ValueError(f"Incomplete collection archive for {day}")
        saved = json.loads(briefing.read_text(encoding="utf-8"))
        # Early receipts recorded generation time only.
        if saved["generated_at"] != receipt["generated_at"] or (
                receipt.get("collection_cutoff_at") and saved["collection_cutoff_at"] != receipt["collection_cutoff_at"]):
            raise ValueError(f"Archive and delivery times differ for {day}")
        entries.append({"input": str(source.resolve()), "briefing": str(briefing.resolve())})
    (output / "manifest.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()
    prepare(args.out, args.repo)
