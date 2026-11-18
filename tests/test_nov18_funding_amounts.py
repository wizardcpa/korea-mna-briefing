from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import funding_amount_review
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram


class November18FundingAmountTests(unittest.TestCase):
    now = datetime.fromisoformat("2026-11-18T08:11:49+09:00")

    @classmethod
    def setUpClass(cls):
        records = json.loads((Path(__file__).parent / "fixtures/nov18_funding_evidence.json").read_text(encoding="utf8"))
        items = []
        for record in records['items']:
            record['published_at'] = datetime.fromisoformat(record['published_at'])
            items.append(NewsItem(**record))
        canonical, _ = _coalesce_recent_canonical_items(items)
        classified = [classify_item(x, load_queries()) for x in canonical]
        preflight = run_daily_preflight([r for r in classified if is_relevant(r.item, r)])
        cls.clusters = preflight.clusters
        cls.items = preflight.items

    def test_archived_rounds_keep_only_current_proceeds_in_message_and_history(self):
        facts = {history_event_id(c): material_event_facts(c) for c in self.clusters}
        self.assertEqual(len(facts), 2, list(facts))
        gate = run_pre_send_quality_gate(self.clusters, selected_event_ids=list(facts), event_facts=facts, as_of=self.now)
        self.assertEqual(set(gate.public_event_ids), set(facts), [r.to_dict() for r in gate.review_entries])
        output = Briefing(self.now, self.items, [], delivery_clusters=self.clusters, event_facts=facts,
                          display_event_ids=gate.public_event_ids)
        message = render_telegram(output)
        self.assertNotIn("확인 필요", message)
        for event, amount in (("event:funding:메디인테크:round:series-c", "338"), ("event:funding:숨빗ai:round:series-a", "120")):
            expected = {"amount:krw:" + amount + "억"}
            self.assertIn(amount, message)
            self.assertEqual({f for f in facts[event] if f.startswith(("amount:", "funding-target:"))}, expected)
            self.assertEqual({f for f in output.delivered_event_facts[event] if f.startswith(("amount:", "funding-target:"))}, expected)

    def test_grant_amount_does_not_resolve_competing_private_round_totals(self):
        title = "벤처테크, 시리즈A {}억원 투자 유치"
        rows = [classify_item(NewsItem(title.format(n), f"https://sample.kr/{n}", "fixture", self.now,
            "벤처테크는 정부 지원금 최대 30억원을 확보했다."), load_queries()) for n in (120, 150)]
        self.assertIn("round_total:krw", funding_amount_review(rows)["conflicting_roles"])

    def test_year_alone_does_not_silence_a_conflicting_amount_for_the_same_round(self):
        row = classify_item(NewsItem("벤처테크, 시리즈A 120억 투자 유치", "https://sample.kr/a",
            "fixture", self.now, "벤처테크는 2025년 80억원 규모의 시리즈A 투자를 유치했다."), load_queries())
        self.assertIn("round_total:krw", funding_amount_review([row])["conflicting_roles"])

    def test_unpaid_target_with_same_face_value_still_requires_review(self):
        rows = [classify_item(NewsItem(title, f"https://sample.kr/{n}", "fixture", self.now, snippet),
                              load_queries()) for n, (title, snippet) in enumerate([
            ("벤처테크, 120억 시리즈A 투자 유치", "벤처테크는 120억원의 투자금 납입을 완료할 예정이다."),
            ("벤처테크, 120억 시리즈A 투자유치 추진", ""),
        ])]
        review = funding_amount_review(rows)
        self.assertTrue(review["suppress_amount"], review)
        self.assertNotIn("reported_target_at_paid_total", {c["role"] for c in review["claims"]})
