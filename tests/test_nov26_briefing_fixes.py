"""November 26 briefing fixes, replayed from the production collection input."""
import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate, strip_legal_form

NOW = datetime.fromisoformat("2026-11-26T08:12:00+09:00")
ROWS = json.loads((Path(__file__).parent / "fixtures/nov26_briefing_items.json").read_text(encoding="utf-8"))["groups"]


class November26BriefingFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        cls.saved = {}

    def clusters(self, group):
        if group not in self.saved:
            raw = [NewsItem(**{**copy.deepcopy(row), "published_at": datetime.fromisoformat(row["published_at"])})
                   for row in ROWS[group]]
            canonical, _ = _coalesce_recent_canonical_items(raw)
            rows = [classify_item(item, self.config) for item in canonical]
            self.saved[group] = run_daily_preflight([row for row in rows if is_relevant(row.item, row)]).clusters
        return copy.deepcopy(self.saved[group])

    def gate(self, clusters):
        return run_pre_send_quality_gate(clusters, selected_event_ids=[history_event_id(c) for c in clusters], as_of=NOW)

    def held(self, result, event_id):
        return [entry.reason_codes for entry in result.review_entries if entry.event_id == event_id]

    def test_filing_parties_in_legal_presentation_are_valid(self):
        self.assertEqual(strip_legal_form("재단법인 아산사회복지재단"), "아산사회복지재단")
        self.assertEqual(strip_legal_form("SK이노베이션(주) (SK Innovation Co., Ltd.)"), "SK이노베이션")
        self.assertEqual(strip_legal_form("SK아이이테크놀로지(주)(SK ie technology Co., Ltd.)"), "SK아이이테크놀로지")
        # A filing's seller written as a foundation does not hold the deal.
        clusters = self.clusters("greenfood")
        filing = next(c for c in clusters if any(item.item.origin == "dart" for item in c.items))
        result = self.gate(clusters)
        self.assertNotIn(["dart_schema_party"], self.held(result, history_event_id(filing)))
        self.assertIn(history_event_id(filing), result.public_event_ids)
        # Nor does a merger party written with its English name.
        clusters = self.clusters("skiet")
        merger = next(c for c in clusters if any(item.item.origin == "dart" and "합병" in item.item.title
                                                 for item in c.items))
        result = self.gate(clusters)
        self.assertFalse(any("dart_schema_party" in codes for codes in self.held(result, history_event_id(merger))))


if __name__ == "__main__":
    unittest.main()
