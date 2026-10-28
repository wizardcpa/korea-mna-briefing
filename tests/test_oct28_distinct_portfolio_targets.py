from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import (
    _headline_acquisition_commentary_subject, cluster_items, transaction_scope_conflict,
)
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json


NOW = datetime.fromisoformat("2026-10-28T08:10:00+09:00")


def observation(title, *, snippet="", roles=None):
    item = NewsItem(title, "https://fixture.example/" + title, "fixture", NOW, snippet, "naver_news",
        {"companies": ["하늘PE"], **({"transaction_party_roles": roles} if roles else {})})
    return ClassifiedItem(item, "진행 중 딜/매각설", "기타", "보통", 50, title,
        event_type="mna", deal_status="process", geography="domestic", story_role="reaction")


class DistinctPortfolioTargetTests(unittest.TestCase):
    def test_actual_acquisition_rebuttals_do_not_join_sponsors_other_option_dispute(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/oct28_distinct_portfolio_targets.json").read_text(encoding="utf-8"))
        raw = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}) for row in fixture["items"]]
        canonical, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(canonical), 4)
        items = [classify_item(item, load_queries()) for item in canonical]
        for ordered in (items, list(reversed(items))):
            preflight = run_daily_preflight(deepcopy(ordered))
            data = json.loads(render_json(Briefing(NOW, preflight.items, [], delivery_clusters=preflight.clusters)))
            dispute = [event for event in data["events"] if any("kyeonggi.com" in link["url"] for link in event["source_links"])]
            self.assertEqual(len(dispute), 1)
            self.assertEqual(len(dispute[0]["source_links"]), 1)
            owners = [{event["event_id"] for event in data["events"] if any(fragment in link["url"] for link in event["source_links"])}
                      for fragment in ("no=228934", "idxno=876805", "no=115830")]
            self.assertTrue(all(len(owner) == 1 for owner in owners))
            self.assertEqual(owners[0], owners[1])
            self.assertEqual(owners[0], owners[2])
            # The source-backed financing response stays separate from the
            # other option dispute even though both mention the same sponsor.
            self.assertTrue(all(dispute[0]["event_id"] not in owner for owner in owners))

    def test_generic_named_portfolio_boundaries_do_not_infer_missing_target(self):
        first = observation('하늘PE, "새빛소재의 인수 차입금 800억원"')
        second = observation('하늘PE, 푸른기계 논란 반박…"인수 후 고용 증가"')
        unknown = observation("하늘PE, 공개매수 콜옵션 논란 반박", snippet="새빛소재와 푸른기계는 기존 투자 기업이다.")
        self.assertEqual(_headline_acquisition_commentary_subject(first), "새빛소재")
        self.assertEqual(_headline_acquisition_commentary_subject(second), "푸른기계")
        self.assertTrue(transaction_scope_conflict(first, second))
        self.assertTrue(transaction_scope_conflict(first, unknown))
        self.assertTrue(transaction_scope_conflict(second, unknown))
        self.assertNotIn("transaction_party_roles", first.item.metadata)
        self.assertEqual(len(cluster_items([first, unknown, second])), 3)

    def test_same_target_coverage_and_explicit_roles_remain_compatible(self):
        first = observation('하늘PE "새빛소재 차입금 800억원…인수 후 고용 증가"')
        same = observation('하늘PE, 새빛소재 논란 반박…"인수 후 투자 확대"')
        continuation = observation("새빛소재 인수 금융 조건 설명", roles={"buyer": ["하늘PE"], "target": ["새빛소재"]})
        self.assertFalse(transaction_scope_conflict(first, same))
        self.assertFalse(transaction_scope_conflict(first, continuation))

    def test_named_english_target_is_matched_with_normalized_spelling(self):
        first = observation('하늘PE "BrightMaterials 인수 차입금 800억원"')
        same_target = observation("BrightMaterials, 인수금융 조건 설명")
        self.assertEqual(_headline_acquisition_commentary_subject(first), "brightmaterials")
        self.assertFalse(transaction_scope_conflict(first, same_target))

    def test_past_snippet_only_target_and_unrelated_headline_are_not_new_scope(self):
        item = observation("하늘PE, 공개매수 콜옵션 논란", snippet="과거 새빛소재 인수 차입금은 800억원이었다.")
        self.assertEqual(_headline_acquisition_commentary_subject(item), "")
        ordinary = observation("하늘PE, 새빛소재 인수 계약 체결")
        self.assertEqual(_headline_acquisition_commentary_subject(ordinary), "")

    def test_unresolved_unit_owner_spelling_is_not_repaired_by_shared_buyer(self):
        anchored = observation("한빛전자, 푸른테크 특수사업부 인수")
        anchored.item.metadata["business_unit_evidence"] = {
            "seller": "푸른테크", "buyer": "한빛전자", "asset": "특수사업부"}
        uncertain = observation("한빛전자, 푸른태크 특수사업부 인수",
            snippet="푸른테크 특수사업부는 지난해 매각이 거론됐다.")
        same = observation("한빛전자, 푸른테크 특수사업부 인수")
        before = deepcopy(uncertain.item.metadata)
        self.assertTrue(transaction_scope_conflict(anchored, uncertain))
        self.assertFalse(transaction_scope_conflict(anchored, same))
        self.assertEqual(uncertain.item.metadata, before)


if __name__ == "__main__":
    unittest.main()
