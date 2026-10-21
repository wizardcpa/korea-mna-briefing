from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import public_cluster_geography, public_cluster_section
from newsclipper.taxonomy import verified_transaction_geography


AS_OF = datetime.fromisoformat("2026-10-21T08:10:00+09:00")
PUBLISHED = datetime.fromisoformat("2026-10-20T18:08:00+09:00")


def article(index, snippet="", *, buyer="가람제약", target="누리바이오"):
    return ClassifiedItem(
        NewsItem(f"{buyer}, {target} 인수 계약", f"https://news.example.com/{index}", "fixture",
                 PUBLISHED, snippet, "naver_news",
                 metadata={"transaction_party_roles": {"buyer": [buyer], "target": [target]}}),
        stage="확정 딜/공시", sector="기타", confidence="medium", score=40, summary="",
        event_type="mna", geography="unknown", story_role="transaction",
    )


class October21GeographyObservationSharingTests(unittest.TestCase):
    def test_filtered_current_observation_supplies_exact_party_countries(self):
        target = article("candidate")
        source = article("observation", "독일 가람제약이 영국 런던에 본사를 둔 RNA 치료제 전문 생명공학기업 누리바이오를 인수한다.")
        with patch("newsclipper.geography_evidence._fetch_article") as fetch:
            stats = enrich_unknown_geographies([target], evidence_items=[source], as_of=AS_OF, allow_network=False)
        fetch.assert_not_called()
        rows = validated_geography_parties(target.item)
        self.assertEqual({(r["role"], r["name"], r["country"]) for r in rows},
                         {("buyer", "가람제약", "DE"), ("target", "누리바이오", "GB")})
        self.assertTrue(all(r["source_url"] == source.item.url for r in rows))
        self.assertTrue(all(r["source_published_at"] == PUBLISHED.isoformat() for r in rows))
        self.assertEqual(verified_transaction_geography(target.item), "foreign")
        self.assertEqual(stats["shared_evidence_items"], 1)

    def test_market_travel_past_comparison_and_uncertain_country_do_not_supply_evidence(self):
        for snippet in (
            "가람제약은 독일 시장 성장을 전망했다. 누리바이오는 영국 시장 진출을 계획한다.",
            "독일 여행을 마친 가람제약 대표가 누리바이오 인수 계획을 밝혔다.",
            "지난해 독일 가람제약이 영국 기업 누리바이오를 인수한 사례와 비교했다.",
            "과거 독일 가람제약이 영국 기업 누리바이오를 인수했다.",
            "독일 가람제약이라는 설명은 사실이 아니며 누리바이오는 국적이 확인되지 않았다.",
            "독일 다른제약이 영국 런던에 본사를 둔 바이오기업 다른바이오를 인수했다.",
        ):
            with self.subTest(snippet=snippet):
                target, source = article("candidate"), article("source", snippet)
                enrich_unknown_geographies([target], evidence_items=[source], as_of=AS_OF)
                self.assertEqual(validated_geography_parties(target.item), [])

    def test_other_deal_old_or_future_observations_and_subsidiary_are_not_shared(self):
        snippet = "독일 가람제약이 영국 런던에 본사를 둔 바이오기업 누리바이오를 인수한다."
        source = article("source", snippet)
        for change in ("other_buyer", "other_target", "previous_day", "old", "future", "subsidiary", "headline_background"):
            with self.subTest(change=change):
                target, observation = article("candidate"), copy.deepcopy(source)
                if change == "other_buyer":
                    target = article("candidate", buyer="다른제약")
                elif change == "other_target":
                    target = article("candidate", target="다른바이오")
                elif change in {"previous_day", "old", "future"}:
                    observation.item.published_at = datetime.fromisoformat({
                        "previous_day": "2026-10-19T18:08:00+09:00", "old": "2026-09-20T18:08:00+09:00",
                        "future": "2026-10-22T18:08:00+09:00",
                    }[change])
                elif change == "subsidiary":
                    target = article("candidate", buyer="가람제약 베트남법인")
                else:
                    observation.item.title = "가람제약, 다른바이오 인수…누리바이오 과거 사례 비교"
                enrich_unknown_geographies([target], evidence_items=[observation], as_of=AS_OF)
                self.assertEqual(validated_geography_parties(target.item), [])

    def test_changing_current_roles_invalidates_shared_provenance(self):
        target = article("candidate")
        source = article("source", "독일 가람제약이 영국 런던에 본사를 둔 바이오기업 누리바이오를 인수한다.")
        enrich_unknown_geographies([target], evidence_items=[source], as_of=AS_OF)
        target.item.metadata["transaction_party_roles"]["buyer"] = ["다른제약"]
        self.assertEqual(validated_geography_parties(target.item), [])

    def test_actual_merck_observation_recovers_buyer_and_target_countries(self):
        raw = json.loads((Path(__file__).parent / "fixtures/oct21_merck_geography.json").read_text(encoding="utf-8"))
        observations = []
        pipeline_items = []
        for row in raw:
            item = NewsItem(row["title"], row["url"], row["source"], datetime.fromisoformat(row["published_at"]),
                            row["raw_snippet"], row["origin"], metadata=copy.deepcopy(row.get("metadata", {})))
            pipeline_items.append(copy.deepcopy(item))
            observations.append(classify_item(item, load_queries()))
        candidate = next(row for row in observations if "idxno=35393" in row.item.url)
        source = next(row for row in observations if "독일 머크가" in row.item.raw_snippet)
        self.assertEqual(candidate.item.metadata.get("transaction_party_roles"), {"buyer": ["머크"], "target": ["사일런스"]})
        self.assertEqual(source.item.metadata.get("transaction_party_roles"), {"buyer": ["머크"], "target": ["사일런스"]})
        enrich_unknown_geographies([candidate], evidence_items=observations, as_of=AS_OF)
        rows = validated_geography_parties(candidate.item)
        self.assertEqual({(r["role"], r["country"]) for r in rows}, {("buyer", "DE"), ("target", "GB")})
        self.assertTrue(all("idxno=258773" in r["source_url"] for r in rows))
        self.assertEqual(verified_transaction_geography(candidate.item), "foreign")

        # Match production's canonical merge, relevance, enrichment and
        # reclassification order; don't merely attach proof to a hand-made row.
        merged, _ = _coalesce_recent_canonical_items(pipeline_items)
        classified = [classify_item(item, load_queries()) for item in merged]
        candidates = [row for row in classified if is_relevant(row.item, row)]
        enrich_unknown_geographies(candidates, evidence_items=classified, as_of=AS_OF)
        candidates = [classify_item(row.item, load_queries()) for row in candidates]
        self.assertEqual(len(candidates), 2)
        self.assertEqual({row.geography for row in candidates}, {"foreign"})
        clusters = run_daily_preflight(candidates).clusters
        self.assertEqual(len(clusters), 1)
        self.assertEqual(public_cluster_geography(clusters[0]), "foreign")
        self.assertEqual(public_cluster_section(clusters[0]), "해외 주요 M&A")


if __name__ == "__main__":
    unittest.main()
