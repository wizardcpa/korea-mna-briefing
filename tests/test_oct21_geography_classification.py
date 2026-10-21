from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.renderers import public_cluster_section
from newsclipper.taxonomy import (
    _has_foreign_party_context, infer_editorial_taxonomy,
    is_bidder_operating_outlook, is_bond_issuance_with_deal_background,
    is_municipal_facility_investment, is_funding_support_content,
)


class October21GeographyClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.raw = json.loads((Path(__file__).parent / "fixtures/oct21_geography_observations.json").read_text(encoding="utf8"))

    def actual(self, key):
        rows = []
        for row in deepcopy(self.raw["items"]):
            if key not in row["url"]:
                continue
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            rows.append(NewsItem(**row))
        rows, _ = _coalesce_recent_canonical_items(rows)
        self.assertTrue(rows)
        return [classify_item(row, self.queries) for row in rows]

    def test_actual_bidder_growth_story_is_not_a_foreign_transaction(self):
        for row in self.actual("751719"):
            self.assertEqual((row.event_type, row.story_role), ("non_deal", "analysis"))
            self.assertNotEqual(row.geography, "foreign")
            self.assertFalse(is_relevant(row.item, row))

    def test_foreign_operations_outlook_is_separate_from_foreign_target(self):
        for text in (
            "한빛, 누리일보 인수전 부담 완화…해외 법인 성장 기대감",
            "한빛, 누리일보 인수전 부담 완화…미국 자회사 매출 증가",
            "한빛, 누리일보 인수전 부담 완화…일본 법인 실적 회복",
        ):
            self.assertFalse(_has_foreign_party_context(text), text)
        for text in (
            "한빛, 해외 법인 인수 계약 체결",
            "한빛, 미국 자회사 매각 추진",
            "한빛, 해외 법인 성장세 속 매각 추진",
            "미국 기업, 누리일보 인수…해외 법인 성장 기대감",
        ):
            self.assertTrue(_has_foreign_party_context(text), text)
        self.assertFalse(is_bidder_operating_outlook("한빛, 누리일보 인수 계약 체결…해외 법인 성장 기대"))

    def test_actual_named_parent_absorption_is_internal_reorganization(self):
        for row in self.actual("38162"):
            self.assertEqual(row.event_type, "mna")
            self.assertEqual(row.control_effect, "internal_reorganization")
            cluster = IssueCluster("reverse-merger", row, [row])
            self.assertEqual(public_cluster_section(cluster), "기업재편")
            self.assertTrue(is_relevant(row.item, row))

    def test_parent_relationship_does_not_reclassify_unrelated_merger(self):
        for title in (
            "누리패션, 경쟁사 한빛 모회사 흡수합병",
            "누리패션, 한빛 인수 후 모회사 흡수합병 검토",
            "누리패션, 한빛스팩과 합병…모회사 지분 100% 보유",
        ):
            row = NewsItem(title, "https://news.example/unrelated", "fixture")
            self.assertNotEqual(infer_editorial_taxonomy(row, "진행 중 딜/매각설").control_effect,
                                "internal_reorganization", title)

    def test_actual_capex_keeps_separate_acquisition_for_review(self):
        for row in self.actual("2026102000389"):
            self.assertEqual(row.event_type, "review")
            self.assertFalse(is_relevant(row.item, row))
            review = row.item.metadata["editorial_review"]
            self.assertEqual(review["reason_codes"], ["municipal_capex_not_funding", "secondary_acquisition_requires_review"])
            self.assertEqual(review["source_url"], row.item.url)
            self.assertIn("달산", review["evidence_text"])
            self.assertIn("인수·합병", review["evidence_text"])
            self.assertEqual(review["headline"], row.item.title)

    def test_actual_support_program_aggregate_is_not_current_round(self):
        for row in self.actual("20261021014004"):
            self.assertEqual((row.event_type, row.story_role), ("non_deal", "service"))
            self.assertFalse(is_relevant(row.item, row))

    def test_actual_bond_issue_does_not_reissue_old_acquisition(self):
        for row in self.actual("202610201148051110141825007d_18"):
            self.assertEqual((row.event_type, row.story_role), ("non_deal", "analysis"))
            self.assertFalse(is_relevant(row.item, row))

    def test_current_funding_and_named_acquisition_financing_are_not_suppressed(self):
        title = "누리식품, 시리즈A 30억원 투자유치…제2공장 건립"
        snippet = "누리식품은 한빛벤처스로부터 투자를 유치했다. 창업 지원 프로그램 출신 기업이다."
        self.assertFalse(is_municipal_facility_investment(title, snippet))
        self.assertFalse(is_funding_support_content(title, snippet))
        row = classify_item(NewsItem(title, "https://news.example/round", "fixture", raw_snippet=snippet), self.queries)
        self.assertEqual(row.event_type, "startup_funding")
        self.assertTrue(is_relevant(row.item, row))
        self.assertFalse(is_funding_support_content(
            "누리테크, 30억원 투자유치…성장지원 프로그램 출신",
            "지원하는 스타트업 47개 중 24개 회사가 375억원의 투자를 유치했다.",
        ))
        for title in (
            "한빛, 회사채 1500억 발행…누리테크 인수 자금 확보",
            "한빛, 공모채 1500억…누리테크 인수 재원 조달",
            "한빛, 공모채 1500억…누리테크 인수 계약 체결",
        ):
            self.assertFalse(is_bond_issuance_with_deal_background(title), title)


if __name__ == "__main__":
    unittest.main()
