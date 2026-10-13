from __future__ import annotations

import json
import unittest
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import (
    _merge_same_company_equity_dart_clusters,
    _merge_same_company_merger_dart_clusters,
    _select_top_items,
)
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import _telegram_public_section, filter_telegram_delivery_clusters
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_MNA,
    EVENT_NON_DEAL,
    EVENT_STARTUP_FUNDING,
)


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "aug21_delivery_golden.json"
EXPECTED_EVENT_TYPES = {
    "governance": EVENT_GOVERNANCE,
    "mna": EVENT_MNA,
    "non_deal": EVENT_NON_DEAL,
    "startup_funding": EVENT_STARTUP_FUNDING,
}
EXPECTED_GROUP_EVENT_IDS = {
    "mandatory_tender_offer_bill_20260821": (
        "event:alias:자본시장법개정:의무공개매수|legal-reform"
    ),
    "hyundai_engineering_ev_charging_merger": (
        "event:deal:한국전기차충전서비스|현대엔지니어링|merger"
    ),
    "daesan_1_combination_approval": (
        "event:regulatory-asset:롯데hd현대|대산1호:combination"
    ),
    "capital_markets_merger_fair_value_20260821": (
        "event:alias:자본시장법개정:합병비율|legal-reform"
    ),
    "alpha_ai_acquisition_withdrawal": (
        "event:dart-withdrawal:알파ai|receipt-20260820900473:acquisition"
    ),
    "sk_stoa_buyer_search": (
        "event:alias:sk스토아매각|acquisition"
    ),
}


class Aug21GoldenReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.rows = list(payload["cards"])
        cls.rows_by_case = {row["case_id"]: row for row in cls.rows}
        cls.queries = load_queries()
        cls.classified_by_case: dict[str, ClassifiedItem] = {}
        for row in cls.rows:
            item = NewsItem(
                title=row["title"],
                url=row["url"],
                source=row["source"],
                published_at=datetime.fromisoformat(row["published_at"]),
                origin=row["origin"],
                metadata=dict(row.get("metadata") or {}),
            )
            cls.classified_by_case[row["case_id"]] = classify_item(
                item,
                cls.queries,
            )

        relevant = [
            cls.classified_by_case[row["case_id"]]
            for row in cls.rows
            if row["expected_disposition"] != "reject"
        ]
        clusters = cluster_items(relevant)
        clusters, _ = _merge_same_company_merger_dart_clusters(clusters)
        clusters, _ = _merge_same_company_equity_dart_clusters(clusters)
        cls.clusters = clusters
        cls.cluster_by_case: dict[str, IssueCluster] = {}
        item_case = {
            id(item): case_id
            for case_id, item in cls.classified_by_case.items()
        }
        for cluster in clusters:
            for item in cluster.items:
                case_id = item_case.get(id(item))
                if case_id:
                    cls.cluster_by_case[case_id] = cluster

        event_facts = {
            history_event_id(cluster): sorted(material_event_facts(cluster))
            for cluster in clusters
        }
        selected_ids = [history_event_id(cluster) for cluster in clusters]
        cls.quality = run_pre_send_quality_gate(
            clusters,
            selected_event_ids=selected_ids,
            event_facts=event_facts,
            as_of=datetime.fromisoformat("2026-08-21T08:10:00+09:00"),
        )

    def test_every_fixture_row_has_actual_provenance(self) -> None:
        for row in self.rows:
            with self.subTest(case_id=row["case_id"]):
                self.assertTrue(row["url"].startswith(("http://", "https://")))
                self.assertNotIn("example.com", row["url"])
                self.assertIn(row["origin"], {"naver_news", "dart"})
                published_at = datetime.fromisoformat(row["published_at"])
                self.assertIsNotNone(published_at.tzinfo)

    def test_every_fixture_row_is_classified_and_relevance_checked(self) -> None:
        for row in self.rows:
            item = self.classified_by_case[row["case_id"]]
            expected_type = EXPECTED_EVENT_TYPES[row["expected_kind"]]
            with self.subTest(case_id=row["case_id"]):
                self.assertEqual(item.event_type, expected_type)
                if row["expected_disposition"] == "reject":
                    self.assertFalse(is_relevant(item.item, item))
                else:
                    self.assertTrue(is_relevant(item.item, item))

    def test_every_semantic_group_clusters_once_with_stable_identity(self) -> None:
        cases_by_group: dict[str, list[str]] = defaultdict(list)
        for row in self.rows:
            if group := row.get("expected_group"):
                cases_by_group[group].append(row["case_id"])

        for group, case_ids in cases_by_group.items():
            clusters = {id(self.cluster_by_case[case_id]) for case_id in case_ids}
            with self.subTest(group=group):
                self.assertEqual(len(clusters), 1)
                cluster = self.cluster_by_case[case_ids[0]]
                self.assertEqual(
                    {case_id for case_id in case_ids},
                    {
                        case_id
                        for case_id in case_ids
                        if self.cluster_by_case[case_id] is cluster
                    },
                )
                if group in EXPECTED_GROUP_EVENT_IDS:
                    self.assertEqual(
                        history_event_id(cluster),
                        EXPECTED_GROUP_EVENT_IDS[group],
                    )

    def test_every_non_rejected_row_reaches_expected_quality_and_section(self) -> None:
        public_ids = set(self.quality.public_event_ids)
        review_by_id = {
            entry.event_id: entry for entry in self.quality.review_entries
        }
        for row in self.rows:
            disposition = row["expected_disposition"]
            if disposition == "reject":
                continue
            cluster = self.cluster_by_case[row["case_id"]]
            event_id = history_event_id(cluster)
            with self.subTest(case_id=row["case_id"]):
                self.assertEqual(
                    _telegram_public_section(cluster),
                    row["expected_section"],
                )
                if row.get("expected_delivery") is False:
                    # Source quality alone cannot bypass current foreign-deal policy.
                    self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])
                if disposition == "review_stale_time_conflict":
                    self.assertNotIn(event_id, public_ids)
                    self.assertIn("stale_dual_clock_conflict", review_by_id[event_id].reason_codes)
                elif disposition == "review_asset_only":
                    self.assertNotIn(event_id, public_ids)
                    self.assertIn(
                        "dart_asset_transfer_without_control_evidence",
                        review_by_id[event_id].reason_codes,
                    )
                else:
                    self.assertIn(event_id, public_ids)
                    self.assertNotIn(event_id, review_by_id)

    def test_valid_hyundai_merger_can_enter_domestic_core(self) -> None:
        public_ids = set(self.quality.public_event_ids)
        public_clusters = [
            cluster
            for cluster in self.clusters
            if history_event_id(cluster) in public_ids
        ]
        top_items = _select_top_items(
            list(self.classified_by_case.values()),
            3,
            clusters=public_clusters,
        )
        top_urls = {item.item.url for item in top_items}
        hyundai_event_id = EXPECTED_GROUP_EVENT_IDS[
            "hyundai_engineering_ev_charging_merger"
        ]
        self.assertTrue(
            any(
                history_event_id(cluster) == hyundai_event_id
                and cluster.representative.item.url in top_urls
                for cluster in public_clusters
            )
        )

    def test_actual_alpha_ai_filings_are_one_failed_dart_event(self) -> None:
        case_ids = (
            "alpha_ai_acquisition_withdrawal_notice",
            "alpha_ai_acquisition_withdrawal_correction",
        )
        cluster = self.cluster_by_case[case_ids[0]]

        self.assertIs(cluster, self.cluster_by_case[case_ids[1]])
        self.assertEqual(len(cluster.items), 2)
        self.assertTrue(
            all(item.stage == "딜 무산/후속" for item in cluster.items)
        )
        self.assertTrue(
            all(item.deal_status == "failed" for item in cluster.items)
        )
        self.assertEqual(
            history_event_id(cluster),
            EXPECTED_GROUP_EVENT_IDS["alpha_ai_acquisition_withdrawal"],
        )
        self.assertFalse(history_event_id(cluster).startswith("event:article:"))

    def test_actual_sk_stoa_buyer_search_is_not_failed_or_core(self) -> None:
        classified = self.classified_by_case["sk_stoa_renewed_buyer_search"]
        cluster = self.cluster_by_case["sk_stoa_renewed_buyer_search"]

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertIn(classified.deal_status, {"process", "rumor"})
        self.assertNotEqual(classified.deal_status, "failed")
        self.assertEqual(
            history_event_id(cluster),
            EXPECTED_GROUP_EVENT_IDS["sk_stoa_buyer_search"],
        )
        self.assertEqual(
            _select_top_items(
                [classified],
                3,
                clusters=[cluster],
            ),
            [],
        )

    def test_same_named_regulatory_asset_with_other_parties_does_not_merge(self) -> None:
        unrelated = [
            NewsItem(
                title=(
                    "공정위, 롯데케미칼·HD현대오일뱅크 '대산 1호' "
                    "기업결합 조건부 승인"
                ),
                url="https://example.test/lotte-hd-daesan",
                source="테스트",
                origin="naver_news",
            ),
            NewsItem(
                title=(
                    "공정위, 한빛산업·미래로지스 '대산 1호' "
                    "기업결합 조건부 승인"
                ),
                url="https://example.test/other-daesan",
                source="테스트",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, self.queries) for item in unrelated]
        clusters = cluster_items(classified)

        self.assertEqual(len(clusters), 2)
        lotte_cluster = next(
            cluster
            for cluster in clusters
            if "롯데케미칼" in cluster.representative.item.title
        )
        other_cluster = next(
            cluster
            for cluster in clusters
            if "한빛산업" in cluster.representative.item.title
        )
        self.assertEqual(
            history_event_id(lotte_cluster),
            "event:regulatory-asset:롯데hd현대|대산1호:combination",
        )
        self.assertNotEqual(
            history_event_id(lotte_cluster),
            history_event_id(other_cluster),
        )


if __name__ == "__main__":
    unittest.main()
