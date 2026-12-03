"""A merger vote can be delivered under another pair of participants."""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash
from newsclipper.models import NewsItem


class NamedMergerVotesTest(unittest.TestCase):
    day = datetime.fromisoformat("2026-12-03T08:12:00+09:00")
    title = "한진칼, 진에어·에어부산·에어서울 합병 승인…내년 3월 통합LCC 출범"
    lead = "12월 1일 이사회 의결 국토부·공정위 인가 완료…내년 2월 주총"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ledger = Path(folder.name) / "ledger.json"
        self.receipts = Path(folder.name) / "receipts"
        sent = (self.day - timedelta(days=1)).isoformat()
        url = "https://prior.example/article"
        text = ('1. <b>[종목 브리핑] 한진칼 이사회, 진에어의 에어서울·에어부산 합병 추진 승인</b>\n'
                f'<a href="{url}">원문 열기 ↗</a>')
        message = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
        receipt = {"status": "delivered", "channel": "telegram", "sent_at": sent, "delivery": {"messages": [message]}}
        path = self.receipts / sent[:10] / "receipt.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(receipt), encoding="utf-8")
        legacy = {"last_sent": sent, "last_seen": sent, "facts": ["status:observed"],
                  "observed_facts": ["stage:ongoing"], "observed_url_hashes": [event_url_hash(url)]}
        events = {"event:deal:에어서울|진에어|merger": legacy}
        self.ledger.write_text(json.dumps({"version": 1, "events": events}), encoding="utf-8")

    def evaluate(self, title, snippet=""):
        item = NewsItem(title, "https://today.example/story", "today.example", self.day, snippet, "naver_news")
        return evaluate_event_history([classify_item(item, load_queries())], self.ledger,
                                      as_of=self.day, receipt_dir=self.receipts)

    def test_previous_board_vote_recovered_across_changed_pair_and_stage(self):
        displayed, statuses, facts = self.evaluate(self.title, self.lead)
        self.assertEqual(displayed, [])
        self.assertEqual(list(statuses.values()), ["unchanged"])
        self.assertNotIn("status:regulatory-approved", next(iter(facts.values())))

    def test_other_votes_participants_and_closing_are_still_news(self):
        for title, snippet in [
            (self.title.replace("한진칼,", "한진칼 주총,"), ""),
            (self.title, "주주총회에서 합병안을 가결했다."),
            (self.title.replace("한진칼,", "공정위,"), "공정위가 기업결합을 승인했다."),
            (self.title.replace("에어서울", "제주항공"), self.lead),
            (self.title.replace("한진칼,", "대한항공 이사회,"), ""),
            ("진에어·에어부산·에어서울 합병 완료", ""),
        ]:
            with self.subTest(title=title, snippet=snippet):
                self.assertTrue(self.evaluate(title, snippet)[0])
