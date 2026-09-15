from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.repair_event_ledger import PLAN_SCHEMA, apply_correction_plan


class LedgerCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ledger = self.root / "ledger.json"
        self.plan = self.root / "plan.json"
        self.receipt = self.root / "receipt.json"
        self.receipt.write_text('{"actual_send":"immutable"}', encoding="utf-8")
        self.entry = {
            "first_seen": "2026-09-14T08:10:00+09:00",
            "last_seen": "2026-09-15T08:10:00+09:00",
            "last_sent": "2026-09-15T08:10:00+09:00",
            "facts": ["status:failed"], "observed_facts": ["status:failed"],
        }
        self.payload = {"version": 1, "events": {"old": self.entry, "unrelated": deepcopy(self.entry)}}
        self.ledger.write_text(json.dumps(self.payload), encoding="utf-8")
        corrected = {**self.entry, "facts": ["stage:ongoing"], "observed_facts": ["stage:ongoing"]}
        self.spec = {
            "schema": PLAN_SCHEMA, "correction_id": "test-reviewed-source",
            "evidence": [{"path": "receipt.json", "sha256": hashlib.sha256(self.receipt.read_bytes()).hexdigest()}],
            "changes": [
                {"event_id": "old", "before": self.entry, "after": None, "reason": "Wrong target identity"},
                {"event_id": "new", "before": None, "after": corrected, "reason": "Same source, corrected target and assertion"},
            ],
        }
        self.write_plan()

    def write_plan(self):
        self.plan.write_text(json.dumps(self.spec), encoding="utf-8")

    def run_plan(self, apply=False):
        return apply_correction_plan(self.ledger, self.plan, evidence_root=self.root, apply=apply)

    def test_dry_run_then_atomic_idempotent_apply_preserves_unrelated_and_receipt(self):
        before = self.ledger.read_bytes()
        receipt = self.receipt.read_bytes()
        self.assertFalse(self.run_plan()["applied"])
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertTrue(self.run_plan(True)["applied"])
        result = json.loads(self.ledger.read_text())
        self.assertNotIn("old", result["events"])
        self.assertEqual(result["events"]["unrelated"], self.payload["events"]["unrelated"])
        self.assertEqual(result["events"]["new"]["last_sent"], self.entry["last_sent"])
        once = self.ledger.read_bytes()
        self.assertTrue(self.run_plan(True)["already_applied"])
        self.assertEqual(self.ledger.read_bytes(), once)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_new_observation_on_affected_entry_aborts_all_changes(self):
        self.payload["events"]["old"]["facts"].append("status:contract")
        self.ledger.write_text(json.dumps(self.payload), encoding="utf-8")
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "changed since review"):
            self.run_plan(True)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_changed_source_evidence_aborts(self):
        self.receipt.write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.run_plan(True)

    def test_cannot_invent_new_delivery_timestamp(self):
        self.spec["changes"][1]["after"]["last_sent"] = "2026-09-16T08:10:00+09:00"
        self.write_plan()
        with self.assertRaisesRegex(ValueError, "invent"):
            self.run_plan(True)

    def test_partial_application_or_unexpected_target_aborts(self):
        self.payload["events"]["new"] = deepcopy(self.entry)
        self.ledger.write_text(json.dumps(self.payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed since review"):
            self.run_plan(True)

    def test_unrelated_new_event_is_preserved(self):
        self.payload["events"]["later"] = deepcopy(self.entry)
        self.ledger.write_text(json.dumps(self.payload), encoding="utf-8")
        self.run_plan(True)
        self.assertIn("later", json.loads(self.ledger.read_text())["events"])


if __name__ == "__main__":
    unittest.main()
