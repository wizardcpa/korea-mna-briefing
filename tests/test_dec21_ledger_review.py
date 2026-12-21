import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.repair_event_ledger import apply_correction_plan


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "config/ledger-corrections/2026-12-21-reviewed-transactions.json"


class DecemberComparisonTests(TestCase):
    def test_review_is_repeatable_and_keeps_the_delivery_evidence(self):
        changes = json.loads(PLAN.read_text(encoding="utf-8"))["changes"]
        before = {c["event_id"]: c["before"] for c in changes if c["before"]}
        with TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "copy.json"
            ledger.write_text(json.dumps({"version": 1, "events": before}), encoding="utf-8")
            self.assertTrue(apply_correction_plan(ledger, PLAN, evidence_root=ROOT, apply=True)["applied"])
            self.assertTrue(apply_correction_plan(ledger, PLAN, evidence_root=ROOT)["already_applied"])
            after = json.loads(ledger.read_text(encoding="utf-8"))["events"]
        for key in ("observed_url_hashes", "observed_fingerprints"):
            self.assertEqual({s for row in before.values() for s in row[key]},
                             {s for row in after.values() for s in row[key]})
        self.assertEqual({r["last_sent"] for r in before.values()}, {r["last_sent"] for r in after.values()})
        self.assertEqual(len([k for k in after if "홈쇼핑지주" in k]), 1)
        self.assertIn("event:deal:원익디투아이|티엘아이|merger", after)
        self.assertIn("event:bidder-withdrawal:f&f|테일러메이드:acquisition", after)
        for event_id, incorrect in (
            ("event:alias:테일러메이드매각|acquisition", {"status:failed", "status:tender-offer", "party:유수홀딩스"}),
            ("event:ownership-transfer:램프", {"price:1.6조원"}),
            ("event:ownership-transfer:가스전", {"price:2607억원"}),
            ("event:deal:원익디투아이|티엘아이|merger", {"party:업종"}),
        ):
            entry = after[event_id]
            effective = set(entry["facts"]).difference(entry.get("reviewed_comparison_excluded_facts", []))
            self.assertFalse(incorrect.intersection(effective.union(entry["observed_facts"])))
