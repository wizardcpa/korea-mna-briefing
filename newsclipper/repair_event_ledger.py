"""Apply a reviewed, receipt-backed correction without recording a new delivery.

Plans contain exact before/after records so unrelated or newer observations can
never be silently overwritten. Receipts remain immutable evidence of what was
actually sent, even when the semantic comparison baseline needs correction.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from typing import Any

from newsclipper.event_history import (
    _validate_ledger_payload,
    _write_json_atomic,
    load_event_ledger,
)

PLAN_SCHEMA = "korea-mna-briefing.ledger-correction.v1"


def apply_correction_plan(
    ledger_path: str | Path,
    plan_path: str | Path,
    *,
    evidence_root: str | Path,
    apply: bool = False,
) -> dict[str, Any]:
    """Validate all preconditions first; dry-run unless explicitly applied."""
    ledger_path = Path(ledger_path)
    plan_path = Path(plan_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA or not plan.get("correction_id"):
        raise ValueError("Unsupported or unnamed ledger correction plan")
    changes = plan.get("changes")
    if not isinstance(changes, list) or not changes:
        raise ValueError("Correction plan needs reviewed entry changes")
    evidence = plan.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("Correction plan needs immutable source evidence")
    root = Path(evidence_root).resolve()
    for source in evidence:
        path = (root / source["path"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Evidence path must stay within the evidence root")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != source.get("sha256"):
            raise ValueError(f"Evidence checksum changed: {source['path']}")
    payload = load_event_ledger(ledger_path)
    events = payload["events"]
    ids = [change.get("event_id") for change in changes]
    if any(not isinstance(value, str) or not value for value in ids) or len(ids) != len(set(ids)):
        raise ValueError("Correction event IDs must be nonempty and unique")
    for change in changes:
        if not change.get("reason") or "before" not in change or "after" not in change:
            raise ValueError("Every correction needs before, after and a reason")
        if change["before"] == change["after"]:
            raise ValueError("Correction contains an unchanged entry")
    already_applied = all(events.get(c["event_id"]) == c["after"] for c in changes)
    if not already_applied:
        mismatches = [c["event_id"] for c in changes if events.get(c["event_id"]) != c["before"]]
        if mismatches:
            raise ValueError("Ledger entries changed since review: " + ", ".join(mismatches))
    result = {
        "correction_id": plan["correction_id"],
        "plan_sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        "changed_event_ids": ids,
        "already_applied": already_applied,
        "applied": False,
    }
    if already_applied:
        return result
    candidate = deepcopy(payload)
    allowed_sent_times = {
        c["before"].get("last_sent") for c in changes if isinstance(c["before"], dict)
    }
    for change in changes:
        after = change["after"]
        if after is None:
            candidate["events"].pop(change["event_id"], None)
        else:
            if not isinstance(after, dict):
                raise ValueError("Replacement ledger entry must be an object")
            if after.get("last_sent") and after["last_sent"] not in allowed_sent_times:
                raise ValueError("A correction cannot invent a delivery timestamp")
            candidate["events"][change["event_id"]] = deepcopy(after)
    # Keep updated_at and all delivery timestamps: this operation is a semantic
    # correction, never a simulated send. The immutable plan carries its audit.
    _validate_ledger_payload(candidate, ledger_path)
    if apply:
        # Refuse a concurrent writer that arrived after our initial validation.
        if load_event_ledger(ledger_path) != payload:
            raise ValueError("Ledger changed while correction was being validated")
        _write_json_atomic(ledger_path, candidate)
        result["applied"] = True
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--evidence-root", default=Path.cwd(), type=Path)
    parser.add_argument("--apply", action="store_true", help="Apply the validated plan atomically")
    args = parser.parse_args()
    print(json.dumps(apply_correction_plan(
        args.ledger, args.plan, evidence_root=args.evidence_root, apply=args.apply,
    ), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
