from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import _material_additions, evaluate_event_history, history_event_id, material_event_facts
from newsclipper.event_semantics import has_regulatory_subcommittee_passage
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.renderers import render_telegram


class October20FindaRegulatoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.data = json.loads((Path(__file__).parent / "fixtures/oct20_finda_regulatory_raw.json").read_text(encoding="utf8"))
        cls.as_of = datetime.fromisoformat("2026-10-20T08:10:00+09:00")

    def actual(self):
        items = []
        for row in deepcopy(self.data["items"]):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            items.append(NewsItem(**row))
        items, _ = _coalesce_recent_canonical_items(items)
        return [classify_item(item, self.queries) for item in items]

    def test_actual_subcommittee_passage_survives_future_board_appointment_noise(self):
        items = self.actual()
        passed = next(item for item in items if "816224" in item.item.url)
        self.assertTrue(is_relevant(passed.item, passed))
        self.assertEqual(passed.event_type, "mna")
        self.assertEqual(passed.deal_status, "regulatory_review")
        facts = material_event_facts([passed])
        self.assertIn("status:regulatory-subcommittee-passed", facts)
        self.assertTrue(facts.isdisjoint({
            "status:regulatory-approved", "status:completed", "status:contract",
        }), facts)
        for item in items:
            if any(key in item.item.url for key in ("395581", "20000340653", "202610191156031890127")):
                self.assertNotIn("status:regulatory-subcommittee-passed", material_event_facts([item]))

    def test_only_actual_transaction_committee_passage_is_a_new_step(self):
        positive = (
            "금융위원회는 지난 17일 안건소위원회에서 누리금융의 가람저축은행 인수를 위한 "
            "대주주 변경 심사 승인안을 통과시켰다. 금융위 최종 의결은 다음 주로 예정돼 있다."
        )
        self.assertTrue(has_regulatory_subcommittee_passage(positive))
        for text in [
            positive.replace("통과시켰다", "통과시킬 예정이다"),
            positive.replace("통과시켰다", "통과시키지 못했다"),
            positive.replace("통과시켰다", "통과했다는 관측이다"),
            positive.replace("지난 17일", "지난 6월"),
            positive.replace("통과시켰다", "통과시켰으나 승인안을 철회했다"),
            "국회 법안소위원회는 인수합병 대주주 변경 규제 법률안을 통과시켰다.",
            "금융위원회는 누리금융의 가람저축은행 인수 대주주 변경 승인안을 다음 주 상정할 예정이다.",
            positive + " 금융위원회는 이날 정례회의에서 최종 승인을 완료했다.",
        ]:
            self.assertFalse(has_regulatory_subcommittee_passage(text), text)

    def test_intermediate_recap_does_not_follow_a_later_completed_milestone(self):
        intermediate = {"status:regulatory-subcommittee-passed"}
        for later in ("status:regulatory-approved", "status:completed"):
            self.assertEqual(_material_additions(intermediate, {later}), set())
            self.assertEqual(_material_additions({later}, intermediate), {later})

    def test_historical_committee_example_cannot_promote_a_seminar_or_anniversary(self):
        snippet = (
            "금융위원회는 2025년 6월 안건소위원회에서 누리금융의 가람저축은행 인수를 위한 "
            "대주주 변경 심사 승인안을 통과시켰다."
        )
        for title in (
            "누리금융, 저축은행 인수 전략 세미나 개최",
            "누리금융, 가람저축은행 인수 1주년…비대면 영업 성과",
        ):
            item = NewsItem(
                title, "https://example.com/retrospective", "example.com",
                self.as_of, snippet, "naver_news",
            )
            classified = classify_item(item, self.queries)
            self.assertFalse(is_relevant(item, classified), title)
            self.assertNotIn("status:regulatory-subcommittee-passed", material_event_facts([classified]))
        self.assertFalse(has_regulatory_subcommittee_passage(snippet, published_at=self.as_of))
        self.assertTrue(has_regulatory_subcommittee_passage(
            snippet, published_at=self.as_of.replace(year=2025, month=6),
        ))
        current = snippet.replace("2025년 6월", "2026년 10월")
        self.assertTrue(has_regulatory_subcommittee_passage(current, published_at=self.as_of))
        self.assertFalse(has_regulatory_subcommittee_passage(
            current, title="누리금융, 저축은행 인수 전략 세미나 개최", published_at=self.as_of,
        ))

    def test_pending_only_articles_still_respect_the_actual_incomplete_seed(self):
        relevant = [
            item for item in self.actual()
            if "816224" not in item.item.url and is_relevant(item.item, item)
        ]
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": self.data["prior_events"]}, ensure_ascii=False), encoding="utf8")
            display, statuses, _ = evaluate_event_history(relevant, ledger, as_of=self.as_of)
        self.assertEqual(display, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})

    def test_actual_raw_update_reuses_seed_identity_and_delivers_only_intermediate_fact(self):
        relevant = [item for item in self.actual() if is_relevant(item.item, item)]
        clusters = cluster_items(relevant)
        self.assertEqual(len(clusters), 1, [history_event_id(c) for c in clusters])
        event_id = "event:deal:대원저축은행|핀다|acquisition"
        self.assertEqual(history_event_id(clusters[0]), event_id)
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": self.data["prior_events"]}, ensure_ascii=False), encoding="utf8")
            before = ledger.read_bytes()
            deltas = {}
            display, statuses, facts = evaluate_event_history(
                relevant, ledger, as_of=self.as_of, clusters=clusters, fact_deltas=deltas,
            )
            self.assertEqual(ledger.read_bytes(), before)
        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:regulatory-subcommittee-passed", deltas[event_id])
        briefing = Briefing(
            generated_at=self.as_of, items=relevant, top_items=relevant,
            delivery_clusters=clusters, display_event_ids=display, event_statuses=statuses,
            event_facts=facts, event_fact_deltas=deltas,
        )
        rendered = render_telegram(briefing)
        self.assertIn("안건소위 통과·최종 승인 대기", rendered)
        for misleading in ("기업결합 승인", "거래 종결", "계약 체결", "금융당국 대주주 변경"):
            self.assertNotIn(misleading, rendered)
        delivered = set(briefing.delivered_event_facts[event_id])
        self.assertIn("status:regulatory-subcommittee-passed", delivered)
        self.assertTrue(delivered.isdisjoint({
            "status:regulatory-approved", "status:completed", "status:contract",
        }), delivered)


if __name__ == "__main__":
    unittest.main()
