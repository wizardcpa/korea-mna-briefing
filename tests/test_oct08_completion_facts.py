"""Closing facts survive title-only extraction without promoting qualifiers."""
from dataclasses import replace
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _material_additions, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_title_facts


class October8CompletionFactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://example.com/closing", "example.com",
            datetime.fromisoformat("2026-10-08T08:00:00+09:00"), snippet), self.queries)

    def test_actual_sale_and_transfer_completion_survives_title_only_extraction(self):
        for title in (
            "예보, OK금융그룹에 예별손보 매각 완료",
            "한빛산업, 미래소재에 사업 양도 완료",
            "한빛산업, 미래소재 사업 양수 완료",
        ):
            with self.subTest(title=title):
                item = self.article(title)
                self.assertIn("status:completed", material_event_facts([item]))
                self.assertIn("status:completed", _telegram_title_facts(item, title))
                self.assertIn("stage:confirmed", _telegram_title_facts(item, title))

    def test_pending_or_negated_sale_and_transfer_are_not_closing_facts(self):
        for action in ("매각", "양도", "양수"):
            for qualifier in ("예정", "가능성", "하지 않았다", "되지 않았다"):
                title = f"한빛산업, 미래소재 {action} 완료 {qualifier}"
                with self.subTest(title=title):
                    item = self.article(title)
                    self.assertNotIn("status:completed", material_event_facts([item]))
                    self.assertNotIn("status:completed", _telegram_title_facts(item, title))

    def test_partial_closing_does_not_become_full_completion(self):
        title = "한빛산업, 미래소재 1차 지분 인수 완료…잔여 지분은 내달 취득 예정"
        item = self.article(title)
        self.assertNotIn("status:completed", material_event_facts([item]))
        self.assertNotIn("status:completed", _telegram_title_facts(item, title))

    def test_next_month_sale_does_not_become_completed_with_legacy_status(self):
        title = "한빛산업, 내달 미래소재 매각 완료"
        item = self.article(title)
        legacy = replace(item, deal_status="unknown", stage="확인 필요")
        self.assertNotIn("status:completed", material_event_facts([legacy]))
        self.assertNotIn("status:completed", _telegram_title_facts(item, title))

    def test_share_purchase_contract_supplies_visible_signing_evidence(self):
        title = "한빛산업, 미래소재 인수가 1500억원으로 변경…주식매매계약 체결"
        item = self.article(title)
        self.assertIn("status:contract", material_event_facts([item]))
        self.assertIn("status:contract", _telegram_title_facts(item, title))

    def test_confirmed_phase_is_implied_by_previously_known_signing(self):
        prior = {"stage:ongoing", "status:contract", "price:1500억원"}
        current = {"stage:confirmed", "status:contract", "price:1500억원"}
        self.assertEqual(_material_additions(current, prior), set())
        self.assertEqual(_material_additions(current | {"status:completed"}, prior), {"status:completed"})
        self.assertIn("status:contract", _material_additions(current, {"stage:ongoing"}))


if __name__ == "__main__":
    unittest.main()
