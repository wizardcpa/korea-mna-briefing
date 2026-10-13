"""Receipt-grounded history checks, not a replay of missing collector input."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem


FIXTURE = Path(__file__).parent / "fixtures/oct08_editorial_history.json"


class October8EditorialHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.queries = load_queries()
        cls.as_of = datetime.fromisoformat(cls.fixture["as_of"])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.ledger = root / "events.json"
        self.ledger.write_text(json.dumps({"version": 1, "events": self.fixture["prior_events"]}, ensure_ascii=False), encoding="utf-8")
        self.receipts = root / "receipts"
        receipt = self.fixture["prior_receipt"]
        self.receipt_path = self.receipts / receipt["briefing_date"] / "receipt.json"
        self.receipt_path.parent.mkdir(parents=True)
        self.receipt_path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")

    def article(self, title, *, index=0, snippet=""):
        return classify_item(NewsItem(title, f"https://new-publisher.example/oct08/{index}",
                                     "new-publisher.example", None, snippet, "news_search"), self.queries)

    def evaluate(self, items):
        before = self.ledger.read_bytes(), self.receipt_path.read_bytes()
        clusters = cluster_items(items)
        deltas = {}
        result = evaluate_event_history(items, self.ledger, as_of=self.as_of,
                                        clusters=clusters, receipt_dir=self.receipts,
                                        fact_deltas=deltas)
        self.assertEqual((self.ledger.read_bytes(), self.receipt_path.read_bytes()), before)
        return clusters, *result, deltas

    def test_both_bucket_headlines_repeat_an_already_delivered_contract(self):
        items = [classify_item(NewsItem(**row), self.queries) for row in self.fixture["items"]
                 if "버킷스튜디오" in row["title"]]
        self.assertEqual(len(items), 2)
        clusters, displayed, statuses, _, _ = self.evaluate(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(displayed, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})

    def test_bigc_bridge_repeat_does_not_become_new_after_round_parser_correction(self):
        items = [classify_item(NewsItem(**row), self.queries) for row in self.fixture["items"]
                 if "빅크" in row["title"]]
        _, displayed, statuses, _, _ = self.evaluate(items)
        self.assertEqual(displayed, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})

    def test_same_target_genuine_completion_remains_a_material_update(self):
        item = self.article("NMSI, 버킷스튜디오 경영권 인수 완료…거래 종결")
        clusters, displayed, statuses, _, deltas = self.evaluate([item])
        event_id = history_event_id(clusters[0])
        self.assertIn(event_id, displayed)
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:completed", deltas[event_id])

    def test_same_investee_new_round_is_not_hidden_by_bridge_history(self):
        item = self.article("빅크, 시리즈 B 200억원 투자 유치", index=1)
        clusters, displayed, _, _, deltas = self.evaluate([item])
        event_id = history_event_id(clusters[0])
        self.assertIn(event_id, displayed)
        self.assertIn("round:series-b", deltas[event_id])
        self.assertIn("amount:krw:200억", deltas[event_id])

    def test_a_different_target_is_not_hidden_by_the_same_buyer(self):
        item = self.article("NMSI, 미래소재 경영권 인수 본계약 체결", index=2)
        clusters, displayed, statuses, _, _ = self.evaluate([item])
        event_id = history_event_id(clusters[0])
        self.assertIn(event_id, displayed)
        self.assertEqual(statuses[event_id], "new")


if __name__ == "__main__":
    unittest.main()
