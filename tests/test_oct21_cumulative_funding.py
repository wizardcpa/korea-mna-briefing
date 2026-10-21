from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _funding_material_amount_discriminators, evaluate_event_history,
    history_event_id, material_event_facts, record_sent_events,
)
from newsclipper.issues import cluster_items, funding_amount_review
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import _telegram_title_facts, render_telegram, select_telegram_delivery_event_ids


NOW = datetime.fromisoformat("2026-10-21T08:10:00+09:00")


class October21CumulativeFundingTests(unittest.TestCase):
    def classify(self, title, index=0):
        return classify_item(NewsItem(title, f"https://news.example/funding/{index}", "fixture", NOW), load_queries())

    def test_current_and_cumulative_amounts_in_same_headline_are_distinct(self):
        for title in (
            "가람랩, 650억원 프리IPO 투자 유치…누적 투자금 1,078억원 돌파",
            "가람랩, 650억원 프리IPO 투자 유치…누적 투자 유치액은 1,078억원",
            "가람랩, 누적 투자금 1,078억원…이번 프리IPO에서 650억원 투자 유치",
            "가람랩, 650억원 프리IPO 투자 유치…1,078억원의 누적 투자금 확보",
        ):
            with self.subTest(title=title):
                self.assertEqual(_funding_material_amount_discriminators(title), {"amount:krw:650억"})

    def test_foreign_current_amount_is_preserved_without_cumulative_total(self):
        title = "가람랩, 시리즈B 2000만달러 투자 유치…누적 투자금 5000만달러"
        self.assertEqual(_funding_material_amount_discriminators(title), {"amount:usd:2000만"})

    def test_real_current_amount_conflict_is_not_disguised_as_cumulative(self):
        first = self.classify("가람랩, 650억원 프리IPO 투자 유치", 1)
        second = self.classify("가람랩, 700억원 프리IPO 투자 유치", 2)
        self.assertEqual(_funding_material_amount_discriminators(first.item.title), {"amount:krw:650억"})
        self.assertEqual(_funding_material_amount_discriminators(second.item.title), {"amount:krw:700억"})
        cluster = cluster_items([first, second])[0]
        review = funding_amount_review(cluster)
        self.assertIn("round_total:krw", review["conflicting_roles"])
        self.assertTrue(review["suppress_amount"])

    def test_cumulative_only_is_not_a_new_raise_amount(self):
        self.assertEqual(_funding_material_amount_discriminators("가람랩, 누적 투자금 1078억원 돌파"), set())
        # '누적' describes the customer count, not the named current raise.
        self.assertEqual(_funding_material_amount_discriminators("가람랩, 누적 고객 10만명…650억원 프리IPO 투자 유치"),
                         {"amount:krw:650억"})

    def test_new_round_and_changed_current_amount_remain_material(self):
        first = self.classify("가람랩, 시리즈A 650억원 투자 유치…누적 투자금 1078억원", 1)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([first], ledger, as_of=NOW)
            briefing = Briefing(NOW, [first], [], display_event_ids=display, event_statuses=statuses, event_facts=facts)
            render_telegram(briefing)
            record_sent_events(briefing, ledger, recorded_at=NOW)
            later = self.classify("가람랩, 시리즈B 700억원 투자 유치…누적 투자금 1778억원", 2)
            next_display, next_status, next_facts = evaluate_event_history([later], ledger, as_of=NOW + timedelta(days=1))
            self.assertEqual(set(next_status.values()), {"new"})
            self.assertIn("amount:krw:700억", next_facts[next_display[0]])
            changed = self.classify("가람랩, 시리즈A 투자유치액 700억원으로 증액…누적 투자금 1128억원", 3)
            changed_display, changed_status, changed_facts = evaluate_event_history([changed], ledger, as_of=NOW + timedelta(days=1))
            self.assertEqual(set(changed_status.values()), {"updated"})
            self.assertIn("amount:krw:700억", changed_facts[changed_display[0]])

    def test_actual_full_observations_publish_once_and_new_urls_do_not_resend(self):
        data = json.loads((Path(__file__).parent / "fixtures/oct21_current_and_cumulative_funding.json").read_text(encoding="utf-8"))
        raw = [NewsItem(row["title"], row["url"], row["source"], datetime.fromisoformat(row["published_at"]),
                       row["raw_snippet"], row["origin"], metadata=deepcopy(row.get("metadata", {}))) for row in data["items"]]
        self.assertEqual(len({row.url for row in raw}), 6)
        merged, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(row, load_queries()) for row in merged]
        relevant = [row for row in classified if is_relevant(row.item, row)]
        preflight = run_daily_preflight(relevant)
        self.assertEqual(len(preflight.clusters), 1)
        event = history_event_id(preflight.clusters[0])
        self.assertEqual(material_event_facts(preflight.clusters[0]), {"round:pre-ipo", "amount:krw:650억"})
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            deltas = {}
            display, statuses, facts = evaluate_event_history(preflight.items, ledger, as_of=NOW,
                clusters=preflight.clusters, fact_deltas=deltas)
            gate = run_pre_send_quality_gate(preflight.clusters, selected_event_ids=display, event_facts=facts, as_of=NOW)
            self.assertEqual(gate.public_event_ids, [event], [row.to_dict() for row in gate.review_entries])
            selected = select_telegram_delivery_event_ids(preflight.clusters, display_event_ids=gate.public_event_ids,
                event_statuses=statuses, event_fact_deltas=deltas)
            self.assertEqual(selected, [event])
            briefing = Briefing(NOW, preflight.items, [], delivery_clusters=preflight.clusters,
                display_event_ids=selected, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            output = render_telegram(briefing)
            self.assertIn("650", output)
            self.assertNotIn("확인 필요", output)
            record_sent_events(briefing, ledger, recorded_at=NOW)
            recorded = json.loads(ledger.read_text(encoding="utf-8"))["events"][event]
            self.assertIn("amount:krw:650억", recorded["facts"], output)
            self.assertNotIn("amount:krw:1078억", recorded["facts"])
            again = deepcopy(preflight)
            for index, row in enumerate(again.items):
                row.item.url = f"https://different.example/reprint/{index}"
                row.item.published_at = NOW + timedelta(days=1)
                for key in ("canonical_article_url", "canonical_source_urls", "naver_link"):
                    row.item.metadata.pop(key, None)
            repeated, repeated_status, _ = evaluate_event_history(again.items, ledger, as_of=NOW + timedelta(days=1),
                clusters=again.clusters)
            self.assertEqual(repeated, [])
            self.assertEqual(repeated_status[event], "unchanged")

    def test_actual_cumulative_headline_alone_records_current_amount_and_does_not_resend(self):
        data = json.loads((Path(__file__).parent / "fixtures/oct21_current_and_cumulative_funding.json").read_text(encoding="utf-8"))
        row = next(row for row in data["items"] if "874480" in row["url"])
        item = classify_item(NewsItem(row["title"], row["url"], row["source"], NOW,
            row["raw_snippet"], row["origin"], metadata=deepcopy(row.get("metadata", {}))), load_queries())
        self.assertIn("누적 투자금 1,078억", item.item.title)
        self.assertEqual(_telegram_title_facts(item, item.item.title), {"round:pre-ipo", "amount:krw:650억"})
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([item], ledger, as_of=NOW)
            briefing = Briefing(NOW, [item], [], display_event_ids=display, event_statuses=statuses, event_facts=facts)
            output = render_telegram(briefing)
            self.assertIn("650", output)
            record_sent_events(briefing, ledger, recorded_at=NOW)
            recorded = json.loads(ledger.read_text(encoding="utf-8"))["events"][display[0]]
            self.assertIn("amount:krw:650억", recorded["facts"])
            self.assertNotIn("amount:krw:1078억", recorded["facts"])
            again = deepcopy(item)
            again.item.url = "https://different.example/current-funding"
            again.item.published_at = NOW + timedelta(days=1)
            repeated, repeated_status, _ = evaluate_event_history([again], ledger, as_of=NOW + timedelta(days=1))
            self.assertEqual(repeated, [])
            self.assertEqual(repeated_status[display[0]], "unchanged")

    def test_visible_title_does_not_inherit_hidden_current_or_cumulative_amounts(self):
        item = self.classify("가람랩, 프리IPO 투자 유치…누적 투자금 1,078억원", 7)
        item.item.raw_snippet = "이번 프리IPO 투자액은 650억원이다. 다음 투자유치 목표는 800억원이다."
        item.item.metadata["transaction_value"] = "650억원"
        visible = _telegram_title_facts(item, item.item.title)
        self.assertFalse(any(fact.startswith(("amount:", "funding-target:")) for fact in visible), visible)


if __name__ == "__main__":
    unittest.main()
