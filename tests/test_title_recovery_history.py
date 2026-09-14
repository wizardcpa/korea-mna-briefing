from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    load_event_ledger,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.sources.title_recovery import recover_article_titles


CLOCK = datetime(2026, 9, 14, 2, tzinfo=timezone.utc)
URL = "https://example.com/article/42"
ORIGINAL = "현대자동차, 한빛로봇 경영권 인수 추진..."
RESTORED = "현대자동차, 한빛로봇 경영권 인수 추진… 본계약 체결"


def article(title=ORIGINAL, url=URL):
    return NewsItem(title, url, "example.com", CLOCK, origin="naver_news")


class TitleRecoveryHistoryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.ledger_path = Path(self.directory.name) / "events.json"
        self.queries = load_queries()

    def record_initial(self, item):
        classified = classify_item(item, self.queries)
        clusters = cluster_items([classified])
        event_id = history_event_id(clusters[0])
        briefing = Briefing(
            CLOCK, [classified], [], delivery_clusters=clusters,
            display_event_ids=[event_id], event_statuses={event_id: "new"},
            event_facts={event_id: sorted(material_event_facts(clusters[0]))},
        )
        self.assertIn(item.title, render_telegram(briefing))
        record_sent_events(briefing, self.ledger_path, recorded_at=CLOCK)

    def evaluate(self, item):
        before = self.ledger_path.read_bytes()
        classified = classify_item(item, self.queries)
        clusters = cluster_items([classified])
        event_id = history_event_id(clusters[0])
        deltas = {}
        ids, statuses, facts = evaluate_event_history(
            [classified], self.ledger_path, as_of=CLOCK + timedelta(hours=1),
            clusters=clusters, fact_deltas=deltas,
        )
        briefing = Briefing(
            CLOCK + timedelta(hours=1), [classified], [],
            delivery_clusters=clusters, display_event_ids=ids,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
        )
        message = render_telegram(briefing)
        self.assertEqual(self.ledger_path.read_bytes(), before)
        return event_id, ids, statuses, deltas, message

    def recovered(self, original=ORIGINAL, restored=RESTORED, url=URL):
        item = article(original, url)
        stats = recover_article_titles(
            [item, article(restored, url)], allow_network=False,
        )
        self.assertEqual(stats["recovered_items"], 1)
        return item

    def assert_unchanged(self, item):
        event_id, ids, statuses, _, message = self.evaluate(item)
        self.assertEqual(ids, [])
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertIn("오늘 신규·중요 업데이트 없음", message)

    def assert_contract_update(self, item):
        event_id, ids, statuses, deltas, message = self.evaluate(item)
        self.assertIn(event_id, ids)
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:contract", deltas[event_id])
        self.assertIn(item.title, message)

    def test_same_observation_restoration_does_not_resend(self):
        self.record_initial(article())
        self.assert_unchanged(self.recovered())

    def test_publisher_title_restoration_does_not_resend(self):
        self.record_initial(article())
        item = article()
        html = f'<html><head><meta property="og:title" content="{RESTORED}"></head></html>'
        with patch(
            "newsclipper.sources.title_recovery._fetch_page",
            return_value=(html, URL, len(html)),
        ):
            recover_article_titles([item])
        self.assertEqual(item.metadata["title_recovery"]["method"], "publisher_page")
        self.assert_unchanged(item)

    def test_failed_recovery_after_restored_delivery_does_not_resend(self):
        self.record_initial(self.recovered())
        entry = next(iter(load_event_ledger(self.ledger_path)["events"].values()))
        self.assertEqual(len(entry["observed_fingerprints"]), 2)
        item = article()
        with patch(
            "newsclipper.sources.title_recovery._fetch_page",
            side_effect=TimeoutError("timeout"),
        ):
            recover_article_titles([item])
        self.assertEqual(item.title, ORIGINAL)
        self.assert_unchanged(item)

    def test_new_source_url_with_contract_remains_update(self):
        self.record_initial(article())
        item = self.recovered(url=URL + "/followup")
        event_id, ids, statuses, _, message = self.evaluate(item)
        self.assertIn(event_id, ids)
        self.assertIn(statuses[event_id], {"new", "updated"})
        self.assertIn(item.title, message)

    def test_changed_collected_original_title_remains_update(self):
        self.record_initial(article())
        self.assert_contract_update(self.recovered(
            original="현대자동차, 한빛로봇 경영권 인수 검토...",
            restored="현대자동차, 한빛로봇 경영권 인수 검토… 본계약 체결",
        ))

    def test_invalid_recovery_provenance_cannot_suppress_update(self):
        self.record_initial(article())
        invalid_values = (
            {"recovered_title": "다른 제목"},
            {"evidence_url": URL + "/unrelated"},
            {"method": "unverified"},
            {"source_field": "snippet"},
            {"source_field": []},
            {"original_title": ORIGINAL.rstrip(".")},
        )
        for invalid in invalid_values:
            with self.subTest(invalid=invalid):
                item = self.recovered()
                item.metadata["title_recovery"].update(invalid)
                self.assert_contract_update(item)


if __name__ == "__main__":
    unittest.main()
