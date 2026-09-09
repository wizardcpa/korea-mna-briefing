from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    EVENT_MARKET_INSIGHT,
    EVENT_MNA,
    GEO_CROSS_BORDER,
    GEO_OUTBOUND,
    STATUS_PROCESS,
)


def classified(title: str, snippet: str = ""):
    item = NewsItem(
        title=title,
        url="https://www.thebell.co.kr/front/newsview.asp?key=202609090001",
        source="thebell.co.kr",
        published_at=datetime(2026, 9, 8, 23, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin="direct_source",
        metadata={"direct_source": "thebell_mna"},
    )
    return classify_item(item, load_queries())


class September09EditorialRecallTest(unittest.TestCase):
    def test_named_current_sale_with_process_evidence_is_relevant(self):
        cases = [
            (
                "'효율화 모색' GS칼텍스 콤파운드 사업부 매각, 남은 변수는",
                "GS칼텍스의 콤파운드 사업 매각이 순항 중이다. "
                "다수 재무적투자자(FI)와 거래 조건을 협상하고 있는 단계다.",
            ),
            (
                "막 오른 카리플렉스 매각…글랜우드·한앤코 등 후보 거론",
                "DL그룹의 카리플렉스 매각 작업이 잠재 인수자를 물색하는 단계로 접어들었다. "
                "글랜우드PE와 한앤컴퍼니가 잠재 인수 후보로 거론된다.",
            ),
            (
                "스틱, 알에프메디컬 매각 포인트 '최소침습 수요 확대'",
                "스틱인베스트먼트가 의료기기 기업 알에프메디컬 매각에 나서면서 "
                "사업 구조가 주목받고 있다.",
            ),
            (
                "서린소재 사업부 매각, 남은 변수는",
                "서린소재 사업부 매각이 진행 중이다. 투자자와 협상하고 있다.",
            ),
        ]
        for title, snippet in cases:
            with self.subTest(title=title):
                item = classified(title, snippet)
                self.assertEqual(item.event_type, EVENT_MNA)
                self.assertEqual(item.deal_status, STATUS_PROCESS)
                self.assertTrue(is_relevant(item.item, item))

    def test_background_or_unrelated_process_cannot_rescue_analysis(self):
        cases = [
            ("서린소재 매각, 남은 변수는", "지난해 서린소재 매각을 추진했다. 지금은 실적을 분석한다."),
            ("서린소재 매각, 남은 변수는", "별빛산업 매각이 순항 중이다."),
            ("서린소재 매각, 남은 변수는", "서린소재는 매각을 추진하지 않는다."),
            ("서린소재 매각, 남은 변수는", "서린소재 매각이 순항 중이라고 볼 수 없다."),
            ("서린소재 매각 후 실적 개선 전망", "서린소재 매각 이후 매출과 영업익이 개선됐다."),
        ]
        for title, snippet in cases:
            with self.subTest(title=title, snippet=snippet):
                item = classified(title, snippet)
                self.assertFalse(is_relevant(item.item, item))

    def test_homeplus_current_restructuring_does_not_inherit_past_failure(self):
        item = classified(
            "[단독] 새 주인 찾는 홈플러스, 법인 분할 추진…M&A 리스크 줄인다",
            "홈플러스는 매각을 위해 법인 분할을 추진한다. "
            "지난해 홈플러스 인수전은 본입찰에 아무도 참여하지 않아 무산됐다.",
        )
        self.assertEqual(item.event_type, EVENT_MNA)
        self.assertEqual(item.deal_status, STATUS_PROCESS)
        self.assertTrue(is_relevant(item.item, item))
        self.assertNotIn("status:failed", material_event_facts([item]))

    def test_current_failure_still_wins(self):
        item = classified(
            "홈플러스 매각 협상 결렬…법인 분할도 중단",
            "홈플러스 매각이 순항 중이었다. 오늘 협상이 결렬됐다.",
        )
        self.assertEqual(item.deal_status, "failed")

    def test_foreign_targets_with_korean_parties_are_not_domestic(self):
        for title, snippet in (
            ("삼성화재, 캐노피우스 품는다... 8조 메가딜 시동", "삼성화재가 캐노피우스 인수를 검토한다."),
            ("막 오른 카리플렉스 매각…글랜우드·한앤코 등 후보 거론", "DL그룹의 카리플렉스 매각 작업이 잠재 인수자를 물색하는 단계로 접어들었다."),
        ):
            with self.subTest(title=title):
                item = classified(title, snippet)
                self.assertIn(item.geography, {GEO_CROSS_BORDER, GEO_OUTBOUND})

    def test_market_rebalancing_without_literal_mna_is_kept_as_analysis(self):
        item = classified(
            "10대 그룹, 2년간 17조 사업 처분…미래 투자보다 리밸런싱 치우쳐 [시그널]",
            "국내 주요 그룹의 사업 재편과 매각 동향을 분석했다.",
        )
        self.assertEqual(item.event_type, EVENT_MARKET_INSIGHT)
        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual(material_event_facts([item]), {"status:observed"})

    def test_unrelated_spending_and_single_company_earnings_are_not_market_insight(self):
        for title in (
            "10대 그룹, 2년간 17조 시설 투자…미래 사업 확대",
            "서린소재, 사업 처분 후 실적 개선 전망",
            "국내 기업 매각 시장 세미나 개최…전망과 과제",
        ):
            with self.subTest(title=title):
                item = classified(title)
                self.assertNotEqual(item.event_type, EVENT_MARKET_INSIGHT)


if __name__ == "__main__":
    unittest.main()
