from __future__ import annotations

import html
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_json, render_telegram


def full_cluster(group):
    path = Path(__file__).parent / "fixtures/sep16_full_quality_groups.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["groups"][group]
    for row in rows:
        if row.get("published_at"):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
    canonical, _ = _coalesce_recent_canonical_items([NewsItem(**row) for row in rows])
    classified = [classify_item(row, load_queries()) for row in canonical]
    relevant = [item for item in classified if is_relevant(item.item, item)]
    preflight = run_daily_preflight(relevant)
    target = "미투온" if group == "me2on" else "레오팔레스21"
    matching = [cluster for cluster in preflight.clusters if target in history_event_id(cluster)]
    if len(matching) != 1:
        raise AssertionError([(history_event_id(cluster), len(cluster.items)) for cluster in preflight.clusters])
    return matching[0]


class September16FullQualityTest(unittest.TestCase):
    def test_full_me2on_deal_survives_news_fragment_without_hiding_filing_schema_errors(self):
        cluster = full_cluster("me2on")
        self.assertGreaterEqual(len(cluster.items), 30)
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id], result.review_entries)
        reviews = [row for row in result.field_reviews if row["field"] == "transaction_parties"]
        self.assertEqual(len(reviews), 1)
        self.assertIn("글로벌", reviews[0]["evidence"]["rejected_values"])
        self.assertEqual(reviews[0]["evidence"]["provenance"], "news_extraction")
        filing = next(item for item in cluster.items if item.item.origin == "dart")
        filing.item.metadata["transaction_party_roles"]["target"] = ["직업"]
        held = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)])
        self.assertEqual(held.public_event_ids, [])
        self.assertIn("dart_schema_party", held.review_entries[0].reason_codes)

    def test_full_leopalace_tender_recovers_existing_amount_free_headline(self):
        cluster = full_cluster("leopalace")
        self.assertEqual(len(cluster.items), 7)
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id], result.review_entries)
        review = next(row for row in result.field_reviews if row["field"] == "amount")
        self.assertEqual(review["evidence"]["review_kind"], "tender_price_and_target_scale_qualifier")
        self.assertIn("target_scale_qualifier", {claim["role"] for claim in review["evidence"]["claims"]})
        self.assertNotIn("enterprise_value", {claim["role"] for claim in review["evidence"]["claims"]})
        briefing = Briefing(datetime.fromisoformat("2026-09-16T08:10:00+09:00"), list(cluster.items), [],
                            delivery_clusters=[cluster], display_event_ids=[event_id])
        text = render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["delivery_card_count"], 1)
        self.assertNotIn("2.3조", text)
        self.assertNotIn("3조", text)
        self.assertFalse(any(fact.startswith("price:") for facts in briefing.delivered_event_facts.values() for fact in facts))
        primary_url = review["evidence"]["selected_amount_free_url"]
        primary = next(item for item in cluster.items if item.item.url == primary_url)
        self.assertIn(primary.item.title, html.unescape(text))

    def test_competing_direct_tender_price_is_not_a_target_scale_qualifier(self):
        cluster = full_cluster("leopalace")
        item = next(item for item in cluster.items if "387272" in item.item.url)
        item.item.title = "MBK, 레오팔레스21 3조원에 공개매수 추진"
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)


    def test_target_scale_headline_cannot_hide_competing_direct_price_in_body(self):
        cluster = full_cluster("leopalace")
        item = next(item for item in cluster.items if "387272" in item.item.url)
        item.item.raw_snippet += " 레오팔레스21 공개매수대금 3조원을 투입한다."
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)


    def test_target_scale_without_named_current_tender_evidence_stays_held(self):
        cluster = full_cluster("leopalace")
        item = next(item for item in cluster.items if "387272" in item.item.url)
        item.item.raw_snippet = "MBK는 과거 레오팔레스21 투자 사례를 참고했다. 현재 다른 회사 인수를 검토한다."
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)


if __name__ == "__main__":
    unittest.main()
