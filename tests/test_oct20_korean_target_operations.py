from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.geography_evidence import (
    korean_transaction_target_operations,
    validated_geography_parties,
)
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_geography, public_cluster_section
from newsclipper.taxonomy import verified_transaction_geography


class KoreanTargetOperationsTest(unittest.TestCase):
    def item(self, snippet, *, title="새브랜드 매각 추진", target="새브랜드"):
        return NewsItem(
            title, "https://news.example/current-sale", "news.example",
            published_at=datetime.fromisoformat("2026-10-19T12:00:00+09:00"),
            raw_snippet=snippet,
            metadata={"transaction_party_roles": {"target": [target]}},
        )

    def test_current_korean_operation_does_not_claim_legal_or_buyer_country(self):
        item = self.item("매도회사가 한국 새브랜드 매각을 추진하며 국내외 원매자를 접촉하고 있다.")
        rows = korean_transaction_target_operations(item)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["operation_country"], "KR")
        self.assertEqual(rows[0]["source_url"], item.url)
        self.assertIn("한국 새브랜드 매각", rows[0]["evidence_text"])
        self.assertEqual(verified_transaction_geography(item), "korea_related")
        self.assertEqual(validated_geography_parties(item), [])
        self.assertNotIn("buyer_country", item.metadata)
        self.assertNotIn("target_country", item.metadata)
        self.assertEqual(item.metadata["transaction_party_roles"], {"target": ["새브랜드"]})

    def test_operator_description_is_scoped_to_the_korean_business(self):
        item = self.item("한국 새브랜드 운영사 새법인(NCO) 매각에 국내외 복수 원매자가 참여했다.")
        self.assertEqual(verified_transaction_geography(item), "korea_related")
        self.assertEqual(validated_geography_parties(item), [])
        self.assertEqual(item.metadata["transaction_party_roles"], {"target": ["새브랜드"]})

    def test_verified_full_countries_and_conflicts_take_precedence_over_operation_scope(self):
        item = self.item(
            "한국 새브랜드 매각을 추진한다. 매수회사는 한국 기업이다. 새브랜드는 한국 기업이다.",
            title="매수회사, 새브랜드 인수",
        )
        item.metadata["transaction_party_roles"] = {"buyer": ["매수회사"], "target": ["새브랜드"]}

        def proof(role, name, country, quote):
            return {
                "role": role, "name": name, "canonical_name": name, "country": country,
                "relationship": "exact_legal_entity", "source_url": item.url,
                "checked_at": "2026-10-20", "verification_method": "article_snippet",
                "evidence_text": quote,
            }

        item.metadata["geography_evidence"] = {
            "schema_version": 1, "as_of": "2026-10-20",
            "parties": [
                proof("buyer", "매수회사", "KR", "매수회사는 한국 기업이다."),
                proof("target", "새브랜드", "KR", "새브랜드는 한국 기업이다."),
            ],
        }
        self.assertTrue(korean_transaction_target_operations(item))
        self.assertEqual(verified_transaction_geography(item), "domestic")
        conflicting = copy.deepcopy(item)
        conflicting.raw_snippet += " 미국에 본사를 둔 새브랜드는 매각을 추진한다."
        conflicting.metadata["geography_evidence"]["parties"].append(
            proof("target", "새브랜드", "US", "미국에 본사를 둔 새브랜드는 매각을 추진한다.")
        )
        self.assertEqual(verified_transaction_geography(conflicting), "unknown")
        conflicting = copy.deepcopy(item)
        conflicting.metadata["target_country"] = "US"
        self.assertEqual(verified_transaction_geography(conflicting), "unknown")

    def test_past_comparison_other_target_and_korean_bidder_interest_are_not_scope_evidence(self):
        snippets = (
            "한국 새브랜드 매각 당시와 달리 미국 다른브랜드 매각은 난항이다.",
            "과거 한국 새브랜드 매각 사례를 참고하고 있다.",
            "2016년 한국 새브랜드 매각을 추진했으며 이번에는 별도 사업을 판다.",
            "한국 다른브랜드 매각을 추진하며 새브랜드의 실적을 비교했다.",
            "한국 원매자들이 새브랜드 인수에 관심을 보이고 있다.",
            "한국 매장이 많은 새브랜드 인수에 관심이 쏠린다.",
            "한국 새브랜드 매각이라는 보도는 사실무근이다.",
        )
        for snippet in snippets:
            with self.subTest(snippet=snippet):
                item = self.item(snippet)
                self.assertEqual(korean_transaction_target_operations(item), [])
                self.assertEqual(verified_transaction_geography(item), "")
        other = self.item("한국 새브랜드 매각 당시와 달리 미국 다른브랜드 매각이 진행 중이다.",
                          title="미국 다른브랜드 매각 추진", target="다른브랜드")
        self.assertEqual(korean_transaction_target_operations(other), [])

    def test_overseas_subsidiary_or_current_us_target_never_inherits_korean_parent_scope(self):
        for title, target, snippet in (
            ("새브랜드 미국법인 매각 추진", "새브랜드",
             "한국 새브랜드 매각을 추진한다. 이번 대상은 미국 법인이다."),
            ("새브랜드 미국법인 매각 추진", "새브랜드 미국법인",
             "한국 새브랜드 매각을 추진한다."),
            ("미국 새브랜드 매각 추진", "새브랜드",
             "한국 새브랜드 매각과 별개로 미국 사업을 매각한다."),
            ("새브랜드 매각 추진", "새브랜드",
             "한국 새브랜드의 미국 법인 매각을 추진한다."),
        ):
            with self.subTest(title=title, target=target):
                self.assertEqual(korean_transaction_target_operations(
                    self.item(snippet, title=title, target=target)), [])
        buyer = self.item("한국 새브랜드 매각을 추진한다.")
        buyer.metadata["transaction_party_roles"] = {"buyer": ["새브랜드"]}
        self.assertEqual(korean_transaction_target_operations(buyer), [])

    def test_actual_nine_raw_observations_form_one_korea_related_public_card(self):
        path = Path(__file__).parent / "fixtures/oct20_korean_target_operations.json"
        raw = []
        for row in json.loads(path.read_text(encoding="utf-8")):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        self.assertEqual(len(raw), 9)
        canonical, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(canonical), 2)
        classified = [classify_item(item, load_queries()) for item in canonical]
        scoped = next(item for item in classified if "popcornnews.net" in item.item.url)
        self.assertEqual(scoped.geography, "korea_related")
        self.assertIn("한국 버거킹 매각", korean_transaction_target_operations(scoped.item)[0]["evidence_text"])
        self.assertTrue(any("버거킹 운영사 비케이알(BKR)" in item.item.raw_snippet for item in classified))
        before = copy.deepcopy([item.item.metadata.get("transaction_party_roles") for item in classified])
        result = run_daily_preflight(classified)
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        self.assertEqual(len(cluster.items), 2)
        self.assertEqual(public_cluster_geography(cluster), "korea_related")
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        gate = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)])
        self.assertEqual(gate.public_event_ids, [history_event_id(cluster)])
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertEqual(before, [item.item.metadata.get("transaction_party_roles") for item in classified])
        self.assertFalse(any(item.item.metadata.get("buyer_country") for item in classified))
        self.assertFalse(any(item.item.metadata.get("target_country") for item in classified))


if __name__ == "__main__":
    unittest.main()
