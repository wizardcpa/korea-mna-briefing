from __future__ import annotations

import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    EVENT_MNA,
    EVENT_NON_DEAL,
    GEO_DOMESTIC,
    GEO_UNKNOWN,
    ROLE_ANALYSIS,
    ROLE_TRANSACTION,
    STATUS_PROCESS,
)


def _classified(
    title: str,
    *,
    snippet: str = "",
    source: str = "example.co.kr",
    origin: str = "naver_news",
):
    item = NewsItem(
        title=title,
        url=f"https://{source}/news/sep01",
        source=source,
        raw_snippet=snippet,
        origin=origin,
    )
    classified = classify_item(item, load_queries())
    return item, classified


class September01EditorialRecallTest(unittest.TestCase):
    def test_new_owner_cash_strategy_series_is_post_deal_analysis(self) -> None:
        item, classified = _classified(
            "[새주인 맞은 애경산업] 1000억대 현금 곳간 보유, 성장 마중물 촉각",
            snippet=(
                "태광산업과 애경그룹이 앞서 주식양수도 계약을 체결했다. "
                "이번 기사는 유휴자산과 현금 활용 전략을 분석했다."
            ),
            source="dealsite.co.kr",
        )

        self.assertEqual(classified.story_role, ROLE_ANALYSIS)
        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_new_owner_series_keeps_a_new_explicit_contract(self) -> None:
        item, classified = _classified(
            "[새주인 맞은 애경산업] 태광PE, 애경산업 재매각 본계약 체결",
            snippet="태광PE가 애경산업 재매각 본계약을 체결했다.",
            source="dealsite.co.kr",
        )

        self.assertEqual(classified.story_role, ROLE_TRANSACTION)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_broker_research_does_not_become_governance_news(self) -> None:
        item, classified = _classified(
            "대신證 “롯데렌탈, 최대주주 변경과 렌터카 시장 경쟁력 강화…점유율 확대”",
            snippet=(
                "대신증권은 기존 최대주주 변경 효과를 반영해 투자의견 매수와 "
                "목표주가를 유지했다."
            ),
            source="biz.chosun.com",
        )

        self.assertEqual(classified.story_role, ROLE_ANALYSIS)
        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_broker_research_ignores_historical_milestone_in_snippet(self) -> None:
        item, classified = _classified(
            "대신證 “롯데렌탈, 최대주주 변경 뒤 점유율·실적 개선 전망”",
            snippet=(
                "롯데렌탈은 과거 최대주주 변경을 위한 주식양수도 본계약을 "
                "체결했다. 이번 보고서는 목표주가와 실적을 전망했다."
            ),
            source="biz.chosun.com",
        )

        self.assertEqual(classified.story_role, ROLE_ANALYSIS)
        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_broker_headline_keeps_a_new_explicit_deal_milestone(self) -> None:
        item, classified = _classified(
            "대신證 “한빛산업, 베타테크 인수 본계약 체결”",
            snippet="한빛산업이 이날 베타테크 인수 본계약을 체결했다고 밝혔다.",
            source="biz.chosun.com",
        )

        self.assertEqual(classified.story_role, ROLE_TRANSACTION)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_direct_source_named_sale_launch_remains_relevant(self) -> None:
        item, classified = _classified(
            "글로벌 러브콜 받는 'K-뷰티'…하이네이처 매각 절차 착수",
            snippet="하이네이처가 매각 주관사를 선정하고 티저레터를 발송했다.",
            source="thebell.co.kr",
            origin="direct_source",
        )

        self.assertEqual(classified.story_role, ROLE_TRANSACTION)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertTrue(is_relevant(item, classified))

    def test_direct_source_purchase_option_exercise_remains_relevant(self) -> None:
        item, classified = _classified(
            "F&F, 테일러메이드 우선매수권 행사…인수 추진",
            snippet="F&F가 테일러메이드 지분 인수를 위한 우선매수권을 행사했다.",
            source="thebell.co.kr",
            origin="direct_source",
        )

        self.assertEqual(classified.story_role, ROLE_TRANSACTION)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertTrue(is_relevant(item, classified))

    def test_contract_term_extension_is_process_not_newly_signed(self) -> None:
        item, classified = _classified(
            'KBI, 상상인저축은행 인수 계약기간 연장…"재협의할 것"',
            snippet="주식매매계약 기한을 연장하고 거래 조건을 다시 협의한다.",
            source="news.einfomax.co.kr",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_korean_medical_foundation_sale_with_locality_is_domestic(self) -> None:
        item, classified = _classified(
            "신규진입 막힌 '수도권 의료법인' 매물로…능곡의료재단 새 주인 찾기",
            snippet="경기도 시흥 소재 능곡의료재단의 회생 M&A 매각 절차가 진행 중이다.",
            source="thebell.co.kr",
            origin="direct_source",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))

    def test_medical_foundation_sale_without_korean_locality_stays_unknown(self) -> None:
        _item, classified = _classified(
            "신규진입 막힌 의료법인 매물로…오로라의료재단 새 주인 찾기",
            snippet="오로라의료재단의 매각 절차를 추진한다.",
            source="thebell.co.kr",
            origin="direct_source",
        )

        self.assertEqual(classified.geography, GEO_UNKNOWN)

    def test_verified_korean_issuer_sale_launch_is_domestic(self) -> None:
        item, classified = _classified(
            "항공 부품업체 아인스스카이 경영권 매각 추진",
            snippet="아인스스카이가 경영권 매각을 위한 자문사 선정에 착수했다.",
            source="biz.chosun.com",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))

    def test_updated_issuer_story_that_drops_sale_for_ipo_is_not_a_deal(self) -> None:
        item, classified = _classified(
            "항공 부품업체 아인스스카이, 경영권 매각 검토 접고 상장 추진",
            snippet="아인스스카이는 경영권 매각 검토를 중단하고 IPO를 추진한다.",
            source="biz.chosun.com",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))


if __name__ == "__main__":
    unittest.main()
