from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.renderers import _transaction_amount
from newsclipper.taxonomy import (
    CONTROL_NON_CONTROL,
    EVENT_MNA,
    EVENT_MINORITY_EQUITY,
    EVENT_NON_DEAL,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    STATUS_ANNOUNCED,
    STATUS_COMPLETED,
    STATUS_PROCESS,
    STATUS_SIGNED,
)


def _news(title: str, snippet: str = "", *, suffix: str) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/aug18-{suffix}",
        source="example.com",
        published_at=datetime(2026, 8, 18, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin="naver_news",
        metadata={},
    )


class August18SemanticQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classify(self, title: str, snippet: str = "", *, suffix: str):
        item = _news(title, snippet, suffix=suffix)
        return item, classify_item(item, self.queries)

    def test_rotem_hyundai_wia_business_unit_report_is_domestic_process_mna(self) -> None:
        item, classified = self._classify(
            "[단독] 현대로템, 올해 연말까지 ‘현대위아 방산 특수사업부’ 인수[이...",
            suffix="rotem-hyundai-wia",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))
        self.assertIn("현대로템", item.metadata.get("companies", []))
        self.assertIn("현대위아", item.metadata.get("companies", []))

    def test_foreign_named_business_transfers_are_mna_without_completion_overclaim(
        self,
    ) -> None:
        cases = (
            (
                "알리바바, 게임 사업부 15억달러에 매각… \"AI에 화력 집중\"",
                "alibaba-games",
            ),
            (
                "獨 뉴라로보틱스, 보쉬렉스로스 자율이동로봇 사업 인수",
                "neura-bosch-rexroth",
            ),
        )
        for title, suffix in cases:
            with self.subTest(title=title):
                item, classified = self._classify(title, suffix=suffix)
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.deal_status, STATUS_PROCESS)
                self.assertNotIn(
                    classified.deal_status,
                    {STATUS_SIGNED, STATUS_COMPLETED},
                )
                self.assertTrue(is_relevant(item, classified))
                if suffix == "alibaba-games":
                    self.assertEqual(classified.geography, GEO_FOREIGN)
                    self.assertIn("알리바바", item.metadata.get("companies", []))
                    self.assertNotIn("게임", item.metadata.get("companies", []))
                    roles = item.metadata.get("transaction_party_roles", {})
                    self.assertNotIn("알리바바", roles.get("buyer", []))

        # A dollar amount alone must not turn a Korean or Korea-linked
        # business transfer into an all-foreign transaction.
        _, korean = self._classify(
            "삼성전자, 반도체 사업부 15억달러에 매각",
            suffix="korean-dollar-business-sale",
        )
        _, korea_linked = self._classify(
            "알리바바, 한국 게임 사업부 15억달러에 매각",
            suffix="alibaba-korea-linked-sale",
        )
        self.assertNotEqual(korean.geography, GEO_FOREIGN)
        self.assertNotEqual(korea_linked.geography, GEO_FOREIGN)
        for index, title in enumerate(
            (
                "한빛게임즈, 게임 사업부 15억달러에 매각",
                "새빛소프트, 게임 사업부 15억달러에 매각",
            )
        ):
            with self.subTest(title=title):
                _, unregistered_korean = self._classify(
                    title,
                    suffix=f"unregistered-korean-dollar-sale-{index}",
                )
                self.assertNotEqual(
                    unregistered_korean.geography,
                    GEO_FOREIGN,
                )

    def test_negated_or_contrasted_business_actions_are_not_deals(self) -> None:
        cases = (
            "현대차, 로봇 사업 인수 검토 없이 자체 개발",
            "LG, 배터리 사업 매각 대신 투자 확대",
            "삼성전자, 반도체 사업 매각 아닌 경쟁력 강화",
        )
        for index, title in enumerate(cases):
            with self.subTest(title=title):
                item, classified = self._classify(
                    title,
                    suffix=f"negated-business-action-{index}",
                )
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

    def test_negated_takeover_with_concrete_minority_investment_survives(self) -> None:
        item = _news(
            "ABC, DEF 경영권 인수 아닌 지분 20% 전략적 투자",
            suffix="negated-control-positive-minority",
        )
        # The synthetic Latin names carry no nationality. Mark the article as
        # Korea-relevant so this regression isolates the negation/taxonomy
        # decision rather than the separate geography delivery gate.
        item.metadata["korea_relevant"] = True
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertTrue(is_relevant(item, classified))

    def test_business_transfer_direction_views_share_one_event(self) -> None:
        seller_item, seller_view = self._classify(
            "현대위아, 현대로템에 방산 특수사업부 매각",
            suffix="hyundai-wia-seller-view",
        )
        buyer_item, buyer_view = self._classify(
            "현대로템, 현대위아 방산 특수사업부 인수",
            suffix="hyundai-rotem-buyer-view",
        )

        self.assertEqual(
            seller_item.metadata.get("transaction_party_roles"),
            {
                "seller": ["현대위아"],
                "buyer": ["현대로템"],
                "target": ["방산 특수사업부"],
            },
        )
        self.assertEqual(
            buyer_item.metadata.get("transaction_party_roles"),
            # Both directions describe the operating unit, not a purchase of
            # the seller's entire company.
            {"seller": ["현대위아"], "buyer": ["현대로템"], "target": ["방산 특수사업부"]},
        )
        self.assertNotIn("현대로템에", seller_item.metadata.get("companies", []))
        for item, classified in (
            (seller_item, seller_view),
            (buyer_item, buyer_view),
        ):
            self.assertEqual(classified.event_type, EVENT_MNA)
            self.assertEqual(classified.deal_status, STATUS_PROCESS)
            self.assertTrue(is_relevant(item, classified))

        clusters = cluster_items([seller_view, buyer_view])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len({history_event_id(cluster) for cluster in clusters}), 1)
        self.assertEqual(
            history_event_id(cluster_items([seller_view])[0]),
            history_event_id(cluster_items([buyer_view])[0]),
        )

    def test_korean_carbon_kat_merger_is_not_erased_by_third_generation_subtitle(
        self,
    ) -> None:
        item, classified = self._classify(
            "한국카본, KAT '흡수합병'…3세 신사업 힘싣기",
            suffix="korean-carbon-kat",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_ANNOUNCED)
        self.assertTrue(is_relevant(item, classified))
        self.assertIn("한국카본", item.metadata.get("companies", []))
        self.assertIn("KAT", item.metadata.get("companies", []))
        self.assertEqual(
            item.metadata.get("transaction_party_roles"),
            {
                "surviving_company": ["한국카본"],
                "dissolving_company": ["KAT"],
            },
        )

    def test_homeplus_active_sale_deadline_is_process_but_spend_is_not_price(
        self,
    ) -> None:
        item, classified = self._classify(
            "홈플러스에 쏟은 돈 벌써 6조원…“9월 4일까지 매각 총력전”",
            "새 인수자를 찾기 위한 매각 절차와 제출 기한을 다뤘다.",
            suffix="homeplus-sale-deadline",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(_transaction_amount(classified), "")

    def test_stripe_openrouter_media_report_is_not_signed_or_completed(self) -> None:
        item, classified = self._classify(
            "스트라이프, AI 라우팅 스타트업 오픈라우터 70억달러에 인수",
            "외신은 양사가 인수에 합의했다고 보도했지만 회사의 공식 발표는 없다.",
            suffix="stripe-openrouter-report",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertIn(classified.deal_status, {STATUS_PROCESS, STATUS_ANNOUNCED})
        self.assertNotIn(
            classified.deal_status,
            {STATUS_SIGNED, STATUS_COMPLETED},
        )
        self.assertTrue(is_relevant(item, classified))

    def test_insurance_market_result_and_process_commentary_are_not_deals(self) -> None:
        cases = (
            (
                "“한투가 KDB생명 찜, 우리는 어쩌나”…카디프생명·롯데손보 매각 빨라지나",
                "KDB생명 우선협상대상자 선정 이후 카디프생명과 롯데손보의 "
                "매각에도 속도가 붙을지 보험업계가 주목한다.",
                "insurance-knock-on",
            ),
            (
                "이상한 KDB생명 매각법(feat. 산업은행)",
                "산업은행의 매각 방식과 우선협상대상자 선정 배경을 비판적으로 살폈다.",
                "kdb-process-commentary",
            ),
        )
        for title, snippet, suffix in cases:
            with self.subTest(title=title):
                item, classified = self._classify(
                    title,
                    snippet,
                    suffix=suffix,
                )
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

    def test_governance_history_and_generic_succession_feature_are_not_events(
        self,
    ) -> None:
        cases = (
            (
                "[지배구조 톺아보기] 삼성→테스코→MBK... 홈플러스의 29년",
                "홈플러스의 과거 주주 변천과 인수 역사를 되짚었다.",
                "homeplus-history",
            ),
            (
                "\"후계자 없어 폐업 고려\"…中企 사업승계, '제3자' 길 넓힌다",
                "중소기업의 일반적인 사업승계 어려움을 다뤘다. 구체적인 법 개정이나 "
                "특정 회사의 지분·경영권 변동은 없다.",
                "generic-sme-succession",
            ),
        )
        for title, snippet, suffix in cases:
            with self.subTest(title=title):
                item, classified = self._classify(
                    title,
                    snippet,
                    suffix=suffix,
                )
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))


if __name__ == "__main__":
    unittest.main()
