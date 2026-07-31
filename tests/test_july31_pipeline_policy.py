from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import (
    _merge_same_company_equity_dart_clusters,
    _merge_same_company_merger_dart_clusters,
    _select_top_items,
    _transaction_materiality_won,
)
from newsclipper.taxonomy import (
    EVENT_MNA,
    GEO_DOMESTIC,
    ROLE_TRANSACTION,
)


def _domestic_deal(
    title: str,
    *,
    index: int,
    snippet: str = "",
    control_effect: str = "control_transfer",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/july31/{index}",
            source="example.com",
            published_at=datetime(2026, 7, 31, index, tzinfo=timezone.utc),
            raw_snippet=snippet,
            origin="naver_news",
            metadata={"companies": [f"인수자{index}", f"대상{index}"]},
        ),
        stage="진행 중 딜/매각설",
        sector="기타",
        confidence="높음",
        score=80,
        summary=title,
        event_type=EVENT_MNA,
        deal_status="process",
        control_effect=control_effect,
        geography=GEO_DOMESTIC,
        story_role=ROLE_TRANSACTION,
    )


def _equity_filing(
    *,
    issuer: str,
    target: str,
    index: int,
    buyer: str = "",
) -> ClassifiedItem:
    roles: dict[str, list[str]] = {"target": [target]}
    if buyer:
        roles["buyer"] = [buyer]
    return ClassifiedItem(
        item=NewsItem(
            title=f"{issuer} - 타법인주식및출자증권처분결정",
            url=f"https://dart.fss.or.kr/cross-role/{index}",
            source="OpenDART",
            published_at=datetime(
                2026,
                7,
                31,
                14,
                59,
                tzinfo=timezone.utc,
            ),
            raw_snippet="",
            origin="dart",
            metadata={
                "companies": [issuer, target],
                "transaction_parties": [issuer, target],
                "transaction_party_roles": roles,
                "transaction_material_fields": {"target": target},
            },
        ),
        stage="확정 딜/공시",
        sector="기타",
        confidence="높음",
        score=100,
        summary="공시",
        event_type="review",
        deal_status="announced",
        control_effect="unknown",
        geography=GEO_DOMESTIC,
        story_role="filing",
    )


class July31PipelinePolicyTest(unittest.TestCase):
    def test_internal_reorganization_is_not_promoted_to_domestic_core(self) -> None:
        internal_merger = _domestic_deal(
            "신한자산신탁, 100% 자회사 신한리츠운용 흡수합병",
            index=1,
            control_effect="internal_reorganization",
        )
        public_sale = _domestic_deal(
            "롯데손해보험, 단독협상 결렬 뒤 공개매각 전환",
            index=2,
        )

        selected = _select_top_items([internal_merger, public_sale], 3)

        self.assertEqual(selected, [public_sale])

    def test_background_snippet_amount_does_not_promote_core_card(self) -> None:
        contaminated = _domestic_deal(
            "KG그룹, KG캐피탈 매각 타진",
            index=3,
            snippet=(
                "비교 사례인 다른 보험사 거래는 9조원 규모로 알려졌다. "
                "KG캐피탈 매각 가격은 정해지지 않았다."
            ),
        )
        headline_amount = _domestic_deal(
            "국내기업, 대상회사 1조원에 경영권 인수 추진",
            index=4,
        )

        selected = _select_top_items(
            [contaminated, headline_amount],
            1,
        )

        self.assertEqual(selected, [headline_amount])

    def test_core_does_not_fill_slots_with_weak_strategy_updates(self) -> None:
        material_review = _domestic_deal(
            "'5조' SK실트론 매각 혹은 철회?…오늘 이사회서 윤곽",
            index=5,
        )
        material_review.deal_status = "review"
        strategy_update = _domestic_deal(
            "에스디바이오, 아스타 인수 전략 유지…사업 시너지 기대",
            index=6,
        )
        generic_update = _domestic_deal(
            "한빛그룹, 새봄테크 인수 시너지 기대",
            index=7,
        )

        selected = _select_top_items(
            [material_review, strategy_update, generic_update],
            3,
        )

        self.assertEqual(selected, [material_review])

    def test_same_day_equity_disposal_filing_merges_with_one_news_deal(
        self,
    ) -> None:
        news = _domestic_deal(
            "동일스틸럭스, 대선조선 지분 전량 매각…67.7억 회수",
            index=8,
        )
        news.item.metadata["companies"] = ["동일스틸럭스", "대선조선"]
        filing = ClassifiedItem(
            item=NewsItem(
                title="동일스틸럭스 - 타법인주식및출자증권처분결정",
                url="https://dart.fss.or.kr/example",
                source="OpenDART",
                published_at=datetime(2026, 7, 31, 23, 59, tzinfo=timezone.utc),
                raw_snippet="",
                origin="dart",
                metadata={
                    "companies": ["동일스틸럭스", "권민철"],
                    "transaction_parties": ["동일스틸럭스", "권민철"],
                    "transaction_value": "6770000000",
                },
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary="공시",
            event_type="review",
            deal_status="announced",
            control_effect="unknown",
            geography=GEO_DOMESTIC,
            story_role="filing",
        )
        clusters = [
            IssueCluster(key="news", representative=news, items=[news]),
            IssueCluster(key="filing", representative=filing, items=[filing]),
        ]

        merged, count = _merge_same_company_equity_dart_clusters(clusters)

        self.assertEqual(count, 1)
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merged[0].items), 2)
        self.assertIs(merged[0].representative, news)
        self.assertEqual(
            history_event_id(merged[0]),
            "event:deal:대선조선|동일스틸럭스|acquisition",
        )

    def test_seller_filing_merges_with_buyer_led_confirmed_acquisition(
        self,
    ) -> None:
        news = _domestic_deal(
            'SB선보, 대선조선 인수 본계약…"생산 역량 확장 위한 전략적 투자"',
            index=9,
        )
        news.stage = "확정 딜/공시"
        news.deal_status = "signed"
        news.item.metadata["companies"] = ["SB선보", "대선조선"]
        filing = _equity_filing(
            issuer="동일스틸럭스",
            target="대선조선",
            index=1,
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 1)
        self.assertEqual(len(merged), 1)
        self.assertIs(merged[0].representative, news)
        self.assertEqual(len(merged[0].items), 2)
        self.assertTrue(
            filing.item.metadata.get("supporting_delivery_evidence")
        )

    def test_cross_role_bridge_rejects_unconfirmed_acquisition(self) -> None:
        news = _domestic_deal(
            "SB선보, 대선조선 인수 추진",
            index=10,
        )
        news.item.metadata["companies"] = ["SB선보", "대선조선"]
        filing = _equity_filing(
            issuer="동일스틸럭스",
            target="대선조선",
            index=2,
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 2)

    def test_cross_role_bridge_rejects_two_buyers_for_same_target(self) -> None:
        first = _domestic_deal(
            "SB선보, 대선조선 인수 본계약",
            index=11,
        )
        second = _domestic_deal(
            "한국조선, 대선조선 인수 본계약",
            index=12,
        )
        for news, buyer in ((first, "SB선보"), (second, "한국조선")):
            news.stage = "확정 딜/공시"
            news.deal_status = "signed"
            news.item.metadata["companies"] = [buyer, "대선조선"]
        filing = _equity_filing(
            issuer="동일스틸럭스",
            target="대선조선",
            index=3,
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="first", representative=first, items=[first]),
                IssueCluster(
                    key="second",
                    representative=second,
                    items=[second],
                ),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 3)

    def test_cross_role_bridge_uses_buyer_role_to_disambiguate(self) -> None:
        first = _domestic_deal(
            "SB선보, 대선조선 인수 본계약",
            index=13,
        )
        second = _domestic_deal(
            "한국조선, 대선조선 인수 본계약",
            index=14,
        )
        for news, buyer in ((first, "SB선보"), (second, "한국조선")):
            news.stage = "확정 딜/공시"
            news.deal_status = "signed"
            news.item.metadata["companies"] = [buyer, "대선조선"]
        filing = _equity_filing(
            issuer="동일스틸럭스",
            target="대선조선",
            index=4,
            buyer="SB선보",
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="first", representative=first, items=[first]),
                IssueCluster(
                    key="second",
                    representative=second,
                    items=[second],
                ),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 1)
        self.assertEqual(len(merged), 2)
        merged_news = next(
            cluster for cluster in merged if filing in cluster.items
        )
        self.assertIs(merged_news.representative, first)

    def test_cross_role_bridge_requires_same_kst_day(self) -> None:
        news = _domestic_deal(
            "SB선보, 대선조선 인수 본계약",
            index=15,
        )
        news.stage = "확정 딜/공시"
        news.deal_status = "signed"
        news.item.metadata["companies"] = ["SB선보", "대선조선"]
        news.item.published_at = datetime(
            2026,
            7,
            30,
            9,
            tzinfo=timezone.utc,
        )
        filing = _equity_filing(
            issuer="동일스틸럭스",
            target="대선조선",
            index=5,
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 2)

    def test_cross_role_bridge_allows_midnight_boundary_with_buyer_role(
        self,
    ) -> None:
        news = _domestic_deal(
            "SB선보, 대선조선 인수 본계약",
            index=16,
        )
        news.stage = "확정 딜/공시"
        news.deal_status = "signed"
        news.item.metadata["companies"] = ["SB선보", "대선조선"]
        news.item.published_at = datetime(
            2026,
            7,
            31,
            14,
            50,
            tzinfo=timezone.utc,
        )
        filing = _equity_filing(
            issuer="동일스틸럭스",
            target="대선조선",
            index=6,
            buyer="SB선보",
        )
        filing.item.published_at = datetime(
            2026,
            7,
            31,
            15,
            10,
            tzinfo=timezone.utc,
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 1)
        self.assertEqual(len(merged), 1)

    def test_cross_role_bridge_never_applies_to_acquisition_filing(self) -> None:
        news = _domestic_deal(
            "SB선보, 대선조선 인수 본계약",
            index=17,
        )
        news.stage = "확정 딜/공시"
        news.deal_status = "signed"
        news.item.metadata["companies"] = ["SB선보", "대선조선"]
        filing = _equity_filing(
            issuer="한국조선",
            target="대선조선",
            index=7,
        )
        filing.item.title = (
            "한국조선 - 타법인주식및출자증권취득결정"
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 2)

    def test_transaction_materiality_combines_composite_korean_units(
        self,
    ) -> None:
        self.assertEqual(
            _transaction_materiality_won("대선조선을 2조3천억원에 인수"),
            2_300_000_000_000,
        )

    def test_equity_filing_is_not_merged_when_same_issuer_has_two_news_deals(
        self,
    ) -> None:
        first = _domestic_deal(
            "동일스틸럭스, 대선조선 지분 전량 매각",
            index=9,
        )
        second = _domestic_deal(
            "동일스틸럭스, 새봄테크 지분 전량 매각",
            index=10,
        )
        for item, target in ((first, "대선조선"), (second, "새봄테크")):
            item.item.metadata["companies"] = ["동일스틸럭스", target]
        filing = ClassifiedItem(
            item=NewsItem(
                title="동일스틸럭스 - 타법인주식및출자증권처분결정",
                url="https://dart.fss.or.kr/ambiguous",
                source="OpenDART",
                published_at=datetime(2026, 7, 31, 23, 59, tzinfo=timezone.utc),
                raw_snippet="",
                origin="dart",
                metadata={"companies": ["동일스틸럭스"]},
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary="공시",
            event_type="review",
            deal_status="announced",
            control_effect="unknown",
            geography=GEO_DOMESTIC,
            story_role="filing",
        )
        clusters = [
            IssueCluster(key="first", representative=first, items=[first]),
            IssueCluster(key="second", representative=second, items=[second]),
            IssueCluster(key="filing", representative=filing, items=[filing]),
        ]

        merged, count = _merge_same_company_equity_dart_clusters(clusters)

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 3)

    def test_equity_filing_does_not_merge_a_different_target(self) -> None:
        news = _domestic_deal(
            "한빛산업, 대상Y 지분 전량 100억원에 매각",
            index=11,
        )
        news.item.metadata["companies"] = ["한빛산업", "대상Y"]
        filing = ClassifiedItem(
            item=NewsItem(
                title="한빛산업 - 타법인주식및출자증권처분결정",
                url="https://dart.fss.or.kr/target-x",
                source="OpenDART",
                published_at=datetime(2026, 7, 31, 23, 59, tzinfo=timezone.utc),
                raw_snippet="",
                origin="dart",
                metadata={
                    "companies": ["한빛산업", "대상X"],
                    "transaction_value": "10000000000",
                    "transaction_parties": ["한빛산업", "대상X"],
                    "transaction_party_roles": {"target": ["대상X"]},
                },
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary="공시",
            event_type="review",
            deal_status="announced",
            control_effect="unknown",
            geography=GEO_DOMESTIC,
            story_role="filing",
        )

        merged, count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 2)

    def test_equity_correction_bridge_uses_after_amount_only(self) -> None:
        old_amount_news = _domestic_deal(
            "한빛산업, 대상Y 지분 전량 1000억원에 매각",
            index=20,
        )
        new_amount_news = _domestic_deal(
            "한빛산업, 대상Y 지분 전량 1200억원에 매각",
            index=21,
        )
        for news in (old_amount_news, new_amount_news):
            news.item.metadata["companies"] = ["한빛산업", "대상Y"]

        filing = ClassifiedItem(
            item=NewsItem(
                title=(
                    "한빛산업 - [기재정정]"
                    "타법인주식및출자증권처분결정"
                ),
                url="https://dart.fss.or.kr/corrected-amount",
                source="OpenDART",
                published_at=datetime(
                    2026, 7, 31, 23, 59, tzinfo=timezone.utc
                ),
                raw_snippet="",
                origin="dart",
                metadata={
                    "companies": ["한빛산업"],
                    "transaction_value": "100000000000",
                    "dart_is_correction": True,
                    "transaction_material_fields": {
                        "transaction_amount": "120000000000",
                    },
                },
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary="공시",
            event_type="review",
            deal_status="announced",
            control_effect="unknown",
            geography=GEO_DOMESTIC,
            story_role="filing",
        )

        old_merged, old_count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(
                    key="old-news",
                    representative=old_amount_news,
                    items=[old_amount_news],
                ),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )
        new_merged, new_count = _merge_same_company_equity_dart_clusters(
            [
                IssueCluster(
                    key="new-news",
                    representative=new_amount_news,
                    items=[new_amount_news],
                ),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(old_count, 0)
        self.assertEqual(len(old_merged), 2)
        self.assertEqual(new_count, 1)
        self.assertEqual(len(new_merged), 1)

    def test_merger_filing_does_not_merge_a_different_target(self) -> None:
        news = _domestic_deal(
            "한빛스팩, 대상Y 합병 결정",
            index=12,
        )
        news.item.metadata["companies"] = ["한빛스팩", "대상Y"]
        filing = ClassifiedItem(
            item=NewsItem(
                title="한빛스팩 - 주요사항보고서(회사합병결정)",
                url="https://dart.fss.or.kr/merger-target-x",
                source="OpenDART",
                published_at=datetime(2026, 7, 31, 23, 59, tzinfo=timezone.utc),
                raw_snippet="회사합병결정",
                origin="dart",
                metadata={"companies": ["한빛스팩", "대상X"]},
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary="공시",
            event_type=EVENT_MNA,
            deal_status="announced",
            control_effect="control_transfer",
            geography=GEO_DOMESTIC,
            story_role="filing",
        )

        merged, count = _merge_same_company_merger_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 2)

    def test_targetless_merger_filing_is_not_joined_by_issuer_only(
        self,
    ) -> None:
        news = _domestic_deal(
            "한빛산업, 대상Y 합병 결정",
            index=13,
        )
        news.item.metadata["companies"] = ["한빛산업", "대상Y"]
        filing = ClassifiedItem(
            item=NewsItem(
                title="한빛산업 - 주요사항보고서(회사합병결정)",
                url="https://dart.fss.or.kr/targetless-merger",
                source="OpenDART",
                published_at=datetime(2026, 7, 28, 23, 59, tzinfo=timezone.utc),
                raw_snippet="회사합병결정",
                origin="dart",
                metadata={"companies": ["한빛산업"]},
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary="공시",
            event_type=EVENT_MNA,
            deal_status="announced",
            control_effect="control_transfer",
            geography=GEO_DOMESTIC,
            story_role="filing",
        )

        merged, count = _merge_same_company_merger_dart_clusters(
            [
                IssueCluster(key="news", representative=news, items=[news]),
                IssueCluster(
                    key="filing",
                    representative=filing,
                    items=[filing],
                ),
            ]
        )

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 2)


if __name__ == "__main__":
    unittest.main()
