"""Synthetic funding provenance cases; real receipts are tested separately.

The historical snippets below are invented regression inputs, not recovered
collector output from October 8. The receipt projection test uses the separately
provenanced delivery fixture and preserves its exact title and primary URL.
"""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history, event_url_hash, history_event_id,
    material_event_facts, record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem


class October8FundingHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.as_of = datetime.fromisoformat("2026-10-08T08:10:00+09:00")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ledger = self.root / ".state" / "events.json"
        self.ledger.parent.mkdir()
        self.receipts = self.root / ".delivery-receipts"
        self.receipt = self.receipts / "2026-10-07" / "receipt.json"
        self.receipt.parent.mkdir(parents=True)

    def article(self, title, snippet=""):
        return classify_item(NewsItem(
            title, "https://current.example/funding", "current.example",
            self.as_of - timedelta(hours=1), snippet, "news_search",
        ), self.queries)

    def seed(self, *, subject="루미노랩", title=None, sent_at=None, valid=True):
        sent_at = sent_at or self.as_of - timedelta(days=1)
        title = title or f"{subject}, 성장벤처스로부터 브리지 투자 유치"
        url = "https://previous.example/funding"
        text = f'1. <b>{title}</b>\n<a href="{url}">원문 열기 ↗</a>'
        self.ledger.write_text(json.dumps({"version": 1, "events": {
            "event:funding:" + subject: {
                "facts": ["status:observed"], "observed_facts": ["status:observed"],
                "facts_schema_version": 4, "last_sent": sent_at.isoformat(),
                "first_seen": sent_at.isoformat(), "last_seen": sent_at.isoformat(),
                "observed_url_hashes": [event_url_hash(url)],
            },
        }}, ensure_ascii=False), encoding="utf-8")
        self.receipt.write_text(json.dumps({
            "status": "delivered", "channel": "telegram", "sent_at": sent_at.isoformat(),
            "delivery": {"messages": [{"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest() if valid else "invalid"}]},
        }, ensure_ascii=False), encoding="utf-8")

    def evaluate(self, article):
        before = self.ledger.read_bytes(), self.receipt.read_bytes()
        result = evaluate_event_history([article], self.ledger, as_of=self.as_of)
        self.assertEqual(before, (self.ledger.read_bytes(), self.receipt.read_bytes()))
        return result

    def test_bridge_headline_excludes_historical_round_and_amount(self):
        item = self.article("루미노랩, 브릿지 투자 유치", "루미노랩은 지난해 시리즈 A 70억원 투자를 유치했다.")
        cluster = cluster_items([item])[0]
        self.assertEqual(history_event_id(cluster), "event:funding:루미노랩:round:bridge")
        self.assertEqual(material_event_facts(cluster), {"round:bridge"})

    def test_unlabelled_current_funding_does_not_inherit_old_round(self):
        item = self.article("루미노랩, 투자 유치", "루미노랩은 지난해 시리즈 A 70억원 투자를 유치했다.")
        cluster = cluster_items([item])[0]
        self.assertEqual(history_event_id(cluster), "event:funding:루미노랩")
        self.assertEqual(material_event_facts(cluster), {"status:observed"})

    def test_different_body_round_cannot_supply_current_bridge_amount(self):
        # A year-only historical reference need not contain "지난해". The
        # explicit different round still cannot own today's bridge amount.
        item = self.article("루미노랩, 브릿지 투자 유치", "루미노랩은 2024년 시리즈 A 70억원 투자를 유치했다.")
        self.assertEqual(material_event_facts([item]), {"round:bridge"})

    def test_explicit_current_recipient_snippet_remains_useful(self):
        item = self.article("루미노랩, 투자 유치", "루미노랩은 시리즈 B 100억원 투자를 유치했다.")
        self.assertEqual(material_event_facts([item]), {"round:series-b", "amount:krw:100억"})

    def test_investor_name_is_not_a_bridge_round(self):
        item = self.article("루미노랩, 스톤브릿지로부터 투자 유치")
        self.assertNotIn("round:bridge", material_event_facts([item]))

    def test_generic_prior_id_uses_verified_matching_round_without_mutation(self):
        self.seed()
        item = self.article("루미노랩, 브릿지 투자 유치")
        display, statuses, facts = self.evaluate(item)
        self.assertEqual(display, [])
        self.assertEqual(statuses, {"event:funding:루미노랩:round:bridge": "unchanged"})
        briefing = Briefing(generated_at=self.as_of, items=[item], top_items=[],
                            display_event_ids=display, event_statuses=statuses, event_facts=facts)
        original = json.loads(self.ledger.read_text(encoding="utf-8"))["events"]["event:funding:루미노랩"]
        record_sent_events(briefing, self.ledger, recorded_at=self.as_of)
        recorded = json.loads(self.ledger.read_text(encoding="utf-8"))["events"]
        self.assertEqual(recorded["event:funding:루미노랩"], original)
        self.assertEqual(recorded["event:funding:루미노랩:round:bridge"]["last_sent"], original["last_sent"])

    def test_different_later_round_is_new(self):
        self.seed()
        display, statuses, _ = self.evaluate(self.article("루미노랩, 시리즈 B 200억원 투자 유치"))
        self.assertEqual(display, ["event:funding:루미노랩:round:series-b"])
        self.assertEqual(set(statuses.values()), {"new"})

    def test_new_amount_in_same_round_is_a_material_update(self):
        self.seed()
        display, statuses, facts = self.evaluate(self.article("루미노랩, 브리지 50억원 투자 유치"))
        self.assertEqual(set(statuses.values()), {"updated"})
        self.assertIn("amount:krw:50억", facts[display[0]])

    def test_generic_history_cannot_lend_another_rounds_amount_to_bridge(self):
        self.seed(sent_at=self.as_of - timedelta(days=2))
        second_url = "https://previous.example/series-b"
        text = ('1. <b>루미노랩, 시리즈 B 100억원 투자 유치</b>\n'
                f'<a href="{second_url}">원문 열기 ↗</a>')
        second_receipt = self.receipt.with_name("series-b.json")
        second_receipt.write_text(json.dumps({
            "status": "delivered", "channel": "telegram",
            "sent_at": (self.as_of - timedelta(days=1)).isoformat(),
            "delivery": {"messages": [{"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}]},
        }, ensure_ascii=False))
        ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
        entry = ledger["events"]["event:funding:루미노랩"]
        entry["observed_url_hashes"].append(event_url_hash(second_url))
        entry["facts"].append("amount:krw:100억")
        entry["last_sent"] = entry["last_seen"] = (self.as_of - timedelta(days=1)).isoformat()
        self.ledger.write_text(json.dumps(ledger, ensure_ascii=False))
        for url in ("https://current.example/bridge", "https://previous.example/funding"):
            with self.subTest(url=url):
                item = self.article("루미노랩, 브리지 100억원 투자 유치")
                item.item.url = url
                display, statuses, facts = self.evaluate(item)
                self.assertEqual(display, ["event:funding:루미노랩:round:bridge"])
                self.assertEqual(set(statuses.values()), {"new"})
                self.assertIn("amount:krw:100억", facts[display[0]])

    def test_invalid_receipt_cannot_supply_sent_round(self):
        self.seed(valid=False)
        display, statuses, _ = self.evaluate(self.article("루미노랩, 브리지 투자 유치"))
        self.assertTrue(display)
        self.assertEqual(set(statuses.values()), {"new"})

    def test_other_recipient_receipt_does_not_repair_generic_id(self):
        self.seed(title="다른스타트업, 브리지 투자 유치")
        _, statuses, _ = self.evaluate(self.article("루미노랩, 브리지 투자 유치"))
        self.assertEqual(set(statuses.values()), {"new"})

    def test_older_generic_round_does_not_hide_a_later_raise(self):
        self.seed(sent_at=self.as_of - timedelta(days=14))
        _, statuses, _ = self.evaluate(self.article("루미노랩, 브리지 투자 유치"))
        self.assertEqual(set(statuses.values()), {"new"})

    def test_real_receipt_projection_recovers_bridge_without_fabricated_snippet(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/oct08_editorial_history.json").read_text(encoding="utf-8"))
        prior = deepcopy(fixture["prior_events"])
        self.ledger.write_text(json.dumps({"version": 1, "events": prior}, ensure_ascii=False))
        self.receipt.write_text(json.dumps(fixture["prior_receipt"], ensure_ascii=False))
        rows = [row for row in fixture["items"] if "빅크" in row["title"]]
        self.assertTrue(rows)
        items = [classify_item(NewsItem(**row), self.queries) for row in rows]
        before = self.ledger.read_bytes(), self.receipt.read_bytes()
        display, statuses, _ = evaluate_event_history(items, self.ledger, as_of=self.as_of)
        self.assertEqual(display, [])
        self.assertEqual(statuses, {"event:funding:빅크:round:bridge": "unchanged"})
        self.assertEqual(before, (self.ledger.read_bytes(), self.receipt.read_bytes()))


if __name__ == "__main__":
    unittest.main()
