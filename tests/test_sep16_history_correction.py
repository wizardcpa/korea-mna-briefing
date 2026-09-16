"""Reviewed comparison exclusions preserve delivery facts and later updates."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.event_history import (
    EventLedgerError, evaluate_event_history, history_event_id, load_event_ledger,
    record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing
from tests import test_sep16_history as history_cases

AS_OF = history_cases.AS_OF


class September16ComparisonCorrectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        history_cases.September16HistoryTest.setUpClass()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name) / "events.json"
        self.helper = history_cases.September16HistoryTest()
        self.owner = "event:deal:그래피|레이|acquisition"
        partial = self.helper.saved("05654726645580448", "1차")
        self.partial = partial
        self.current_id = history_event_id(cluster_items([partial])[0])
        self.original_facts = ["status:completed", "control:control_transfer", "price:491억원", "stage:confirmed", "party:그래피", "condition:control-transfer"]
        self.entry = {
            "facts": self.original_facts,
            "observed_facts": self.original_facts,
            "facts_schema_version": 4,
            "first_seen": AS_OF.isoformat(), "last_seen": AS_OF.isoformat(),
            "last_sent": AS_OF.isoformat(), "last_sent_status": "new",
            "reviewed_history_aliases": [self.current_id],
            "reviewed_comparison_excluded_facts": ["status:completed"],
            "reviewed_comparison_facts": ["stage:ongoing", "status:partial-completed"],
        }
        self.unrelated = {"facts": ["status:completed"], "last_seen": AS_OF.isoformat()}
        self.payload = {"version": 1, "events": {self.owner: self.entry, "unrelated": self.unrelated}}
        self.write()

    def write(self):
        self.ledger.write_text(json.dumps(self.payload, ensure_ascii=False), encoding="utf-8")

    def test_partial_repeat_and_real_full_closing_keep_distinct_semantics(self):
        moment = AS_OF + timedelta(days=1)
        before = self.ledger.read_bytes()
        display, statuses, facts = evaluate_event_history([self.partial], self.ledger, as_of=moment)
        self.assertEqual(statuses[self.current_id], "unchanged")
        self.assertEqual(display, [])
        self.assertEqual(self.ledger.read_bytes(), before)
        briefing = Briefing(moment, [self.partial], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, delivered_event_facts={})
        record_sent_events(briefing, self.ledger, recorded_at=moment)
        entry = load_event_ledger(self.ledger)["events"][self.owner]
        self.assertEqual(set(entry["facts"]), set(self.original_facts))
        self.assertEqual(entry["last_sent"], AS_OF.isoformat())
        self.assertEqual(entry["reviewed_comparison_excluded_facts"], ["status:completed"])

        full = self.helper.article("그래피, 레이 인수 완료…거래 종결", index=99)
        full_id = history_event_id(cluster_items([full])[0])
        deltas = {}
        display, statuses, facts = evaluate_event_history([full], self.ledger, as_of=moment, fact_deltas=deltas)
        self.assertIn(full_id, display)
        self.assertEqual(statuses[full_id], "updated")
        self.assertIn("status:completed", deltas[full_id])
        briefing = Briefing(moment, [full], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts,
            delivered_event_facts={full_id: ["status:completed"]})
        record_sent_events(briefing, self.ledger, recorded_at=moment)
        after = load_event_ledger(self.ledger)["events"]
        self.assertNotIn("reviewed_comparison_excluded_facts", after[self.owner])
        self.assertTrue(set(self.original_facts).issubset(after[self.owner]["facts"]))
        self.assertEqual(after["unrelated"], self.unrelated)
        self.assertEqual(evaluate_event_history([full], self.ledger, as_of=moment)[0], [])

    def test_exclusion_cannot_reference_an_undelivered_fact(self):
        self.entry["reviewed_comparison_excluded_facts"] = ["status:failed"]
        self.write()
        with self.assertRaisesRegex(EventLedgerError, "recorded delivery facts"):
            load_event_ledger(self.ledger)


if __name__ == "__main__":
    unittest.main()
