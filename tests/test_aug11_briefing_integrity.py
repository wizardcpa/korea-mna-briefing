from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.taxonomy import (
    CONTROL_BUSINESS_TRANSFER,
    CONTROL_INTERNAL_REORGANIZATION,
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    EVENT_MINORITY_EQUITY,
    EVENT_NON_DEAL,
    GEO_CROSS_BORDER,
    GEO_DOMESTIC,
    GEO_INBOUND,
    ROLE_ANALYSIS,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 11, 8, tzinfo=KST)


def _news(
    title: str,
    *,
    snippet: str = "",
    suffix: str,
    origin: str = "naver_news",
    metadata: dict | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/{suffix}",
        source="example.com" if origin != "dart" else "OpenDART",
        published_at=AS_OF,
        raw_snippet=snippet or title,
        origin=origin,
        metadata=dict(metadata or {}),
    )


class August11BriefingIntegrityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classify(self, item: NewsItem):
        return classify_item(item, self.queries)

    def test_sale_proceeds_usage_analysis_is_not_a_new_deal(self) -> None:
        item = _news(
            "AI 인프라 투자 않겠다는 카카오…자회사 매각대금 2조원 어디에 쓸까",
            suffix="kakao-proceeds",
        )

        classified = self._classify(item)

        self.assertEqual(classified.story_role, ROLE_ANALYSIS)
        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_failed_fundraising_story_is_not_a_completed_startup_round(self) -> None:
        item = _news(
            "500억 투자유치 중 사기 의혹…대표·CFO도 떠났다",
            suffix="fraud-fundraising",
        )

        classified = self._classify(item)

        self.assertFalse(is_relevant(item, classified))

    def test_sector_uses_target_or_funding_recipient_evidence(self) -> None:
        cases = (
            (
                "그래피, 레이 최대주주 오른다…492억원에 지분 26%·경영권 인수",
                "금융투자업계에 따르면 거래가 체결됐다.",
                "바이오/헬스케어",
            ),
            (
                "‘K-치킨’ 본촌, 태국 마이너그룹에 매각…SPA 체결",
                "VIG파트너스가 외식 브랜드를 매각했다.",
                "소비재/유통",
            ),
            (
                "'경량화 태양광' 솔라스틱, 스톤브릿지·기업은행서 30억 투자유치",
                "기업은행이 투자에 참여했다.",
                "에너지/인프라",
            ),
        )
        for index, (title, snippet, expected) in enumerate(cases):
            with self.subTest(title=title):
                classified = self._classify(
                    _news(
                        title,
                        snippet=snippet,
                        suffix=f"sector-{index}",
                    )
                )
                self.assertEqual(classified.sector, expected)

    def test_foreign_transaction_party_prevents_domestic_label(self) -> None:
        cases = (
            (
                _news(
                    "‘K-치킨’ 본촌, 태국 마이너그룹에 매각…SPA 체결",
                    snippet="VIG파트너스가 태국 마이너그룹과 SPA를 체결했다.",
                    suffix="bonchon-minor",
                ),
                {GEO_INBOUND, GEO_CROSS_BORDER},
            ),
            (
                _news(
                    "현대모비스, 램프사업 매각 본계약 또 연기…노사갈등 변수",
                    snippet="현대모비스는 프랑스 OPmobility와 램프사업 매각을 협상 중이다.",
                    suffix="mobis-opmobility",
                ),
                {GEO_CROSS_BORDER},
            ),
        )
        for item, expected in cases:
            with self.subTest(title=item.title):
                classified = self._classify(item)
                self.assertIn(classified.geography, expected)
                self.assertNotEqual(classified.geography, GEO_DOMESTIC)
                self.assertTrue(is_relevant(item, classified))

    def test_kai_minority_stake_outranks_speculative_control_language(self) -> None:
        titles = (
            '한화, KAI 지분 15.9%로 확대…"경영권 인수 위한 사전 작업 착착"',
            "한화그룹, KAI 지분 15% 돌파…공정위 기업결합심사 신청",
            "KAI 지분 15.89% 확보한 한화…우주·항공 시너지 가속",
            "한화시스템, KAI 주식 5천억 매수 완료…한화 지분 15% 초과·기업결합 심사",
        )
        classified_items = [
            self._classify(_news(title, suffix=f"kai-stake-{index}"))
            for index, title in enumerate(titles)
        ]

        for classified in classified_items:
            with self.subTest(title=classified.item.title):
                self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
                self.assertIn(
                    classified.event_type,
                    {EVENT_MINORITY_EQUITY, "mna"},
                )
                self.assertTrue(is_relevant(classified.item, classified))

        result = run_daily_preflight(classified_items)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(
            history_event_id(result.clusters[0]),
            "event:deal:kai|한화그룹|strategic-stake",
        )

    def test_asset_transfer_filing_is_not_a_business_or_control_transfer(self) -> None:
        item = _news(
            "HRS - 합병등종료보고서(자산양수도)",
            snippet="평택시 토지 및 건물 양도 거래가 종료됐다.",
            suffix="hrs-asset",
            origin="dart",
            metadata={"transaction_type": "asset-transfer", "companies": ["HRS"]},
        )

        classified = self._classify(item)

        self.assertNotIn(
            classified.control_effect,
            {CONTROL_TRANSFER, CONTROL_BUSINESS_TRANSFER},
        )

    def test_structured_dart_evidence_marks_full_subsidiary_merger_internal(self) -> None:
        document = """
        <TABLE>
          <TR><TD>존속회사</TD><TD>회사명</TD><TD>금호석유화학</TD></TR>
          <TR><TD>소멸회사</TD><TD>회사명</TD><TD>금호개발상사</TD></TR>
          <TR><TD>합병비율</TD><TD>1:0</TD></TR>
        </TABLE>
        <P>금호석유화학은 금호개발상사의 발행주식 총수를 소유하고 있습니다.</P>
        """
        detail = extract_dart_transaction_detail(
            document,
            corp_name="금호석유화학",
            report_name="주요사항보고서(회사합병결정)",
        )
        item = _news(
            "금호석유화학 - 주요사항보고서(회사합병결정)",
            suffix="kumho-internal-merger",
            origin="dart",
            metadata=detail,
        )

        classified = self._classify(item)

        self.assertTrue(detail["internal_reorganization"])
        self.assertEqual(
            classified.control_effect,
            CONTROL_INTERNAL_REORGANIZATION,
        )

    def test_foreign_currency_price_is_not_mislabeled_as_won(self) -> None:
        title = "웹툰엔터, 1억달러 들여 게임사 지분 인수"
        item = _news(title, suffix="webtoon-usd")
        classified = self._classify(item)

        self.assertEqual(list(iter_korean_won_amounts(title)), [])
        facts = material_event_facts([classified])
        self.assertIn("price:1억달러", facts)
        self.assertNotIn("price:1억원", facts)

    def test_chongqing_factory_articles_form_one_delivery_card(self) -> None:
        titles = (
            "SK하이닉스, 中 충칭공장 지분 매각 저울질…최대 4조원대",
            'SK하이닉스, 충칭공장 매각설에 "확정된 사항 없다"',
            "거래소, SK하이닉스 ‘충칭공장 지분매각설’ 조회공시 요구",
        )
        items = [
            self._classify(_news(title, suffix=f"chongqing-{index}"))
            for index, title in enumerate(titles)
        ]

        result = run_daily_preflight(items)

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(
            history_event_id(result.clusters[0]),
            "event:ownership-transfer:충칭공장",
        )

    def test_graphy_ray_news_and_filings_form_one_delivery_card(self) -> None:
        items = [
            self._classify(
                _news(
                    "그래피, 레이 최대주주 오른다…492억원에 지분 26%·경영권 인수",
                    suffix="graphy-ray-news",
                )
            ),
            self._classify(
                _news(
                    "[속보] 레이, 최대주주 그래피로 변경 예정…491억원 규모 주식양수도",
                    suffix="ray-graphy-news",
                )
            ),
            self._classify(
                _news(
                    "그래피 - 주요사항보고서(타법인주식및출자증권양수결정)",
                    suffix="graphy-ray-dart",
                    origin="dart",
                    metadata={
                        "transaction_type": "acquisition",
                        "transaction_parties": ["그래피", "레이"],
                        "companies": ["그래피", "레이"],
                        "transaction_party_roles": {"target": ["레이"]},
                    },
                )
            ),
        ]

        result = run_daily_preflight(items)

        self.assertEqual(
            len(result.clusters),
            1,
            [
                (
                    history_event_id(cluster),
                    [member.item.title for member in cluster.items],
                )
                for cluster in result.clusters
            ],
        )
        self.assertEqual(len(result.clusters[0].items), 3)


if __name__ == "__main__":
    unittest.main()
