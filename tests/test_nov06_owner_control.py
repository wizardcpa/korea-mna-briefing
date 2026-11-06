import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.taxonomy import has_current_owner_result_control_denial


class NovemberOwnerControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://example.com/owner", "fixture",
            datetime.fromisoformat("2026-11-06T07:00:00+09:00"), snippet), self.queries)

    def test_actual_eleven_owner_results_do_not_claim_control_transfer(self):
        observations = json.loads((Path(__file__).parent / "fixtures/nov06_actual_identity_gaps.json").read_text(encoding="utf-8"))
        rows = [classify_item(NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}), self.queries)
                for row in observations if "한진칼" in row["title"]]
        self.assertEqual(len(rows), 11)
        result = run_daily_preflight(rows)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 11)
        facts = material_event_facts(result.clusters[0])
        self.assertNotIn("control:control_transfer", facts)
        self.assertNotIn("condition:control-transfer", facts)
        self.assertIn("stake-ratio:20.69", facts)
        self.assertIn("status:regulatory-review", facts)
        self.assertNotIn("price:370억원", facts)

    def test_current_named_owner_purpose_and_bound_denial_are_recognized(self):
        title = "한빛, 새봄 최대주주 등극…지분 20.69% 확보"
        for snippet in (
            "한빛은 새봄 지분 인수 목적을 단순투자로 공시했다.",
            "한빛이 공시한 지분 인수 목적은 단순투자다.",
            "한빛은 이번 새봄 최대주주 변경이 경영권 이전을 의미하는 것은 아니라고 밝혔다.",
        ):
            with self.subTest(snippet=snippet):
                self.assertTrue(has_current_owner_result_control_denial(title, snippet))
                row = self.article(title, snippet)
                self.assertEqual(row.event_type, "governance")
                self.assertEqual(row.control_effect, "non_control")
                self.assertNotIn("control:control_transfer", material_event_facts([row]))

    def test_other_or_historical_party_denial_does_not_apply(self):
        title = "한빛, 새봄 최대주주 등극…지분 20.69% 확보"
        for snippet in (
            "다른회사의 최대주주 변경이 경영권 이전을 의미하는 것은 아니다.",
            "최대주주 변경이 경영권 이전을 의미하는 것은 아니다.",
            "다른투자자는 새봄 지분 인수 목적을 단순투자로 공시했다.",
            "한빛은 다른회사 지분 인수 목적을 단순투자로 공시했다.",
            "지난해 한빛은 새봄 지분 인수 목적을 단순투자로 공시했다.",
            "한빛은 2022년 새봄 지분 인수 목적을 단순투자로 공시했다.",
        ):
            with self.subTest(snippet=snippet):
                self.assertFalse(has_current_owner_result_control_denial(title, snippet))

    def test_explicit_control_and_majority_acquisitions_remain_control_deals(self):
        purpose = "한빛은 새봄 지분 인수 목적을 단순투자로 공시했다."
        for title in (
            "한빛, 새봄 최대주주 등극…경영권 인수 계약 체결",
            "한빛, 새봄 최대주주 등극…지분 51% 인수 완료",
            "한빛, 새봄 최대주주 등극…지분 50.1% 인수 완료",
            "한빛, 새봄 최대주주 등극…지분 100% 인수 완료",
            "한빛, 새봄 지분 50%+1주 인수 완료",
        ):
            with self.subTest(title=title):
                self.assertFalse(has_current_owner_result_control_denial(title, purpose))
                row = self.article(title, purpose)
                self.assertEqual(row.control_effect, "control_transfer")
                self.assertIn("control:control_transfer", material_event_facts([row]))
        other = self.article("다른투자자, 다른회사 경영권 인수 계약 체결", purpose)
        self.assertIn("control:control_transfer", material_event_facts([other]))

    def test_same_owner_current_control_assertion_is_not_erased_by_earlier_purpose(self):
        title = "한빛, 새봄 최대주주 등극"
        snippet = "한빛은 새봄 지분 인수 목적을 단순투자로 공시했다. 한빛은 새봄 경영권을 인수했다."
        self.assertFalse(has_current_owner_result_control_denial(title, snippet))


if __name__ == "__main__":
    unittest.main()
