from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate


def transaction(title, companies, *, geography="unknown", snippet=""):
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url="https://example.com/" + companies[0],
            source="test",
            published_at=datetime(2026, 9, 14, tzinfo=timezone.utc),
            raw_snippet=snippet,
            metadata={"companies": companies, "transaction_parties": companies},
        ),
        stage="진행 중 딜/매각설",
        sector="기타",
        confidence="보통",
        score=50,
        summary=title,
        needs_review=True,
        event_type="mna",
        deal_status="process",
        geography=geography,
        story_role="transaction",
    )


class September14GeographyPolicyTest(unittest.TestCase):
    def test_named_transactions_survive_missing_country_without_inventing_country(self):
        # Actual September 14 headlines/companies; missing search snippets are
        # deliberately not reconstructed.  This tests the post-classification
        # policy boundary, not an exact replay of the original collection.
        cases = [
            ("마이리얼트립, 크리에이트립 인수 추진… 인바운드 여행 사업 확장",
             ["마이리얼트립", "크리에이트립"]),
            ("아이엘, 리드엔지니어링 128억원에 인수…SiC 반도체 장비 사업 진출",
             ["아이엘", "리드엔지니어링"]),
            ("메디굿파트너스 인수전 3파전 압축 '마지막 승자는?'",
             ["메디굿파트너스"]),
            ("메드팩토 매각 장기전…‘백토서팁·MP010’ 반전 카드 될까",
             ["메드팩토"]),
        ]
        for title, companies in cases:
            with self.subTest(title=title):
                item = transaction(title, companies)
                clusters = cluster_items([item])
                ids = [history_event_id(c) for c in clusters]
                result = run_pre_send_quality_gate(clusters, selected_event_ids=ids)
                self.assertEqual(result.public_event_ids, ids)
                self.assertEqual(result.review_entries, [])
                self.assertEqual(item.geography, "unknown")
                self.assertEqual(result.field_reviews[0]["field"], "geography")
                self.assertEqual(result.field_reviews[0]["disposition"], "omit_geography_label")

    def test_country_uncertainty_does_not_release_unresolved_event_identity(self):
        item = transaction("정체불명 업체 인수 추진", ["정체불명"])
        cluster = IssueCluster(key="fallback", representative=item, items=[item])
        event_id = "event:article:unresolved"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("article_fallback_transaction_identity", result.review_entries[0].reason_codes)

    def test_background_companies_do_not_supply_a_missing_headline_subject(self):
        item = transaction(
            "M&A 시장, 기업 인수 전략은",
            ["오리온테크", "루마솔루션"],
            snippet="과거 오리온테크와 루마솔루션 사례를 다룬 일반 칼럼이다.",
        )
        cluster = IssueCluster(key="commentary", representative=item, items=[item])
        event_id = "event:deal:오리온테크|루마솔루션|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])

    def test_geo_relaxation_keeps_conflicting_transaction_prices_held(self):
        item = transaction("아이엘, 리드엔지니어링 인수 계약", ["아이엘", "리드엔지니어링"])
        clusters = cluster_items([item])
        ids = [history_event_id(c) for c in clusters]
        result = run_pre_send_quality_gate(
            clusters, selected_event_ids=ids,
            event_facts={ids[0]: ["price:100억원", "price:200억원"]},
        )
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)

    def test_unnamed_founder_is_not_a_resolved_transaction_subject(self):
        item = transaction("창립자 지분 41.5% 매각 추진", ["창립자"])
        cluster = IssueCluster(key="founder", representative=item, items=[item])
        event_id = "event:ownership-transfer:창립자"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertEqual(result.field_reviews, [])

    def test_buyer_name_does_not_resolve_an_unspecified_acquisition_target(self):
        for title in (
            "네온홀딩스, 새 기업 인수 추진",
            "네온홀딩스, 미래 성장 위해 기업 인수 검토",
        ):
            with self.subTest(title=title):
                item = transaction(title, ["네온홀딩스"])
                cluster = IssueCluster(key="buyer-only", representative=item, items=[item])
                event_id = "event:ownership-transfer:네온홀딩스"
                with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
                    result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
                self.assertEqual(result.public_event_ids, [])
                self.assertEqual(result.field_reviews, [])
        seller = transaction("네온홀딩스, 경영권 매각 추진", ["네온홀딩스"])
        clusters = cluster_items([seller])
        ids = [history_event_id(c) for c in clusters]
        self.assertEqual(run_pre_send_quality_gate(clusters, selected_event_ids=ids).public_event_ids, ids)


if __name__ == "__main__":
    unittest.main()
