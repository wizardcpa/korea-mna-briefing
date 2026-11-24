"""A live deal reported as "인수 타진" keeps the identity of the same deal reported as "추진"."""
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, record_sent_events
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_telegram


DAY1 = datetime.fromisoformat("2026-11-24T08:11:00+09:00")


class LiveInquiryIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet, url, when):
        return classify_item(NewsItem(title, url, url.split("/")[2], when, snippet, "news_search"), self.queries)

    def test_present_tense_inquiry_is_not_a_historical_disclosure(self):
        for title in ("한빛중공업, 누리조선 인수 타진…승인 변수", "한빛중공업, 누리조선 인수 타진"):
            with self.subTest(title=title):
                self.assertEqual(acquisition_inquiry_evidence(title, "한빛중공업이 누리조선 인수를 타진하고 있다."), {})
        # A report that places the approach in the past is still a disclosure.
        self.assertEqual(acquisition_inquiry_evidence("한빛중공업, 한때 누리조선 인수 타진")["role"], "disclosure")

    def test_same_day_wording_does_not_replace_the_target_identity(self):
        rows = [
            self.article(title, snippet, f"https://pub{index}.example/news/{index}", DAY1 - timedelta(hours=1))
            for index, (title, snippet) in enumerate([
                ("한빛중공업, 누리조선 인수 타진…승인 변수", "한빛중공업이 누리조선 인수를 타진하고 있다."),
                ("한빛중공업, 누리조선 인수 추진…승인 변수", "한빛중공업이 누리조선 인수를 추진하고 있다."),
            ])
        ]
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:누리조선")

    def test_next_day_inquiry_wording_is_not_resent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ledger = root / ".briefing-state" / "events.json"
            ledger.parent.mkdir()
            ledger.write_text(json.dumps({"version": 1, "events": {}}), encoding="utf-8")
            receipts = root / ".delivery-receipts"
            day1 = [self.article("한빛중공업, 누리조선 인수 추진…승인 변수", "한빛중공업이 누리조선 인수를 추진하고 있다.",
                                 "https://a.example/1", DAY1 - timedelta(hours=2))]
            ids, statuses, facts = evaluate_event_history(day1, ledger, as_of=DAY1, receipt_dir=receipts)
            briefing = Briefing(DAY1, day1, [], delivery_clusters=cluster_items(day1), display_event_ids=ids,
                                event_statuses=statuses, event_facts=facts)
            message = render_telegram(briefing)
            record_sent_events(briefing, ledger, recorded_at=DAY1)
            receipt = receipts / "2026-11-24" / "simulation.json"
            receipt.parent.mkdir(parents=True)
            receipt.write_text(json.dumps({
                "status": "delivered", "channel": "telegram", "sent_at": DAY1.isoformat(),
                "delivery": {"messages": [{"text": message, "sha256": hashlib.sha256(message.encode()).hexdigest()}]},
            }), encoding="utf-8")
            day2 = DAY1 + timedelta(days=1)
            for title in ("한빛중공업, 누리조선 인수 타진…승인 변수", "한빛중공업, 누리조선 인수 모색"):
                with self.subTest(title=title):
                    later = self.article(title, "한빛중공업이 누리조선 인수를 타진하고 있다.",
                                         "https://c.example/" + str(len(title)), day2 - timedelta(hours=1))
                    _, statuses, _ = evaluate_event_history([later], ledger, as_of=day2, receipt_dir=receipts)
                    self.assertEqual(statuses, {"event:ownership-transfer:누리조선": "unchanged"})


if __name__ == "__main__":
    unittest.main()
