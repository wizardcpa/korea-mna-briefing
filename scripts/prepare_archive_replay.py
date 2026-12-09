"""Collect the last delivered mornings and the ledger before the first one.

Only this preparation step needs GitHub read access. The simulation runs in
a separate process with no delivery credentials or access to live sources.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import subprocess


def delivered_days(receipts, count, *, reviewed=None):
    """The most recent delivered mornings, oldest first.

    With `reviewed`, the newest morning is always kept (the holdout) and every
    other morning must have a reviewed reference in that folder. A window of
    plain calendar days would hold only unreviewed mornings a few days after
    references stop being added, and then nothing could fail.
    """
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
            if reviewed is None or not days or (reviewed / f"{folder.name}.json").is_file():
                days.append(first)
        if len(days) == count:
            return days[::-1]
    raise ValueError(f"Only {len(days)} of {count} required delivery days available")


def pre_delivery_ledger(root, receipt):
    sha = receipt["workflow_run"]["source_sha"]
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Missing pre-delivery commit")
    return subprocess.check_output(["git", "show", f"{sha}:.briefing-state/events-v1.json"], cwd=root)


def prepare(output, repository, *, shard=None, shards=1, days=21):
    root = Path(__file__).resolve().parents[1]
    # Single mornings are compared with reviewed references; the ordered
    # sequence needs consecutive mornings.
    reviewed = root / "tests" / "fixtures" / "approved_briefings" if shard is not None else None
    days = delivered_days(root / ".delivery-receipts", days, reviewed=reviewed)
    # The newest morning is the holdout: a fix written against earlier
    # mornings has not been tuned to it, so its change against the actual
    # dispatch is the closest offline view of the next live send.
    holdout = days[-1]["briefing_date"]
    if shard is not None:
        if not 0 <= shard < shards:
            raise ValueError("Invalid snapshot shard")
        days = days[shard::shards]
        if not days:
            raise ValueError("Empty snapshot shard")
    output.mkdir(parents=True, exist_ok=False)
    if shard is None:
        (output / "baseline.json").write_bytes(pre_delivery_ledger(root, days[0]))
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
        entry = {"input": str(source.resolve()), "briefing": str(briefing.resolve())}
        if shard is not None:
            ledger = destination / "pre-send-ledger.json"
            ledger.write_bytes(pre_delivery_ledger(root, receipt))
            entry.update(date=day, ledger=str(ledger.resolve()), holdout=day == holdout)
        entries.append(entry)
    (output / "manifest.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--shard", type=int, help="Prepare individual mornings with their real pre-send ledgers.")
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--days", type=int, default=21,
                        help="Mornings to check: the newest plus the most recent reviewed ones (with --shard).")
    args = parser.parse_args()
    prepare(args.out, args.repo, shard=args.shard, shards=args.shards, days=args.days)
