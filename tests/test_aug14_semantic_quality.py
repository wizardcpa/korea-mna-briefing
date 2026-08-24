from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import FAILED_DEAL_STAGE, classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    EVENT_MARKET_INSIGHT,
    EVENT_MNA,
    EVENT_MINORITY_EQUITY,
    EVENT_NON_DEAL,
    STATUS_FAILED,
    STATUS_PROCESS,
)


def _news(title: str, snippet: str = "", *, suffix: str) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/aug14-{suffix}",
        source="example.com",
        published_at=datetime(2026, 8, 14, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin="naver_news",
        metadata={},
    )


class August14SemanticQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classify(self, title: str, snippet: str = "", *, suffix: str):
        item = _news(title, snippet, suffix=suffix)
        return item, classify_item(item, self.queries)

    def test_kdb_current_preferred_bidder_beats_historical_failures(self) -> None:
        item, classified = self._classify(
            "'6전7기' KDB생명 새주인에 한투금융, 17조 장기자금 엔진 단다 [fn마켓워치]",
            "KDB생명 매각은 과거 여섯 차례 무산됐다. "
            "산업은행은 한국투자금융지주를 우선협상대상자로 선정했다.",
            suffix="kdb-preferred-bidder",
        )

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertTrue(is_relevant(item, classified))

    def test_actual_post_selection_failure_still_wins(self) -> None:
        item, classified = self._classify(
            "한투금융, KDB생명 우협 지위 반납…매각 무산 확정",
            "우선협상대상자로 선정됐지만 협상이 결렬됐다.",
            suffix="kdb-current-failure",
        )

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.deal_status, STATUS_FAILED)
        self.assertTrue(is_relevant(item, classified))

    def test_tentative_preferred_bidder_wording_is_not_promoted_to_selection(self) -> None:
        _item, classified = self._classify(
            "한투금융, KDB생명 우선협상대상자 선정 유력",
            "시장에서는 우협 선정 가능성이 거론되지만 결정되지 않았다.",
            suffix="kdb-preferred-bidder-rumor",
        )

        self.assertNotIn("우선협상대상자 선정", classified.tags)
        self.assertNotEqual(classified.deal_status, STATUS_PROCESS)

    def test_new_owner_headline_alone_does_not_prove_preferred_bidder_selection(self) -> None:
        for index, title in enumerate(
            (
                "KDB생명 새주인에 한투금융?",
                "KDB생명 새주인에 한투금융 거론",
                "KDB생명 새주인에 한투금융 검토",
            )
        ):
            with self.subTest(title=title):
                _item, classified = self._classify(
                    title,
                    "우선협상대상자 선정 여부는 확인되지 않았다.",
                    suffix=f"new-owner-tentative-{index}",
                )
                self.assertNotIn("우선협상대상자 선정", classified.tags)

    def test_post_sale_earnings_article_is_not_a_new_deal(self) -> None:
        item, classified = self._classify(
            "2951억원 영업손실 아시아나, 화물 매각·환율 부담",
            "아시아나항공은 화물사업 매각 이후 영업실적 부담이 커졌다.",
            suffix="asiana-post-sale-earnings",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_multi_deal_market_roundups_are_market_insights_not_transactions(self) -> None:
        cases = (
            (
                "비은행 사냥 나선 금융권…증권·보험 M&A 잇따라",
                "여러 증권사와 보험사 인수합병 사례를 분석했다.",
            ),
            (
                "버거부터 디저트까지 '새 주인 찾기'…외식업계 M&A 활기",
                "여러 외식기업 매각 사례를 짚었다.",
            ),
            (
                "정수기도 렌터카도 미국 손에…외국계 PEF, 국내 M&A 싹쓸이",
                "외국계 사모펀드의 여러 국내 인수 사례를 분석했다.",
            ),
        )
        for index, (title, snippet) in enumerate(cases):
            with self.subTest(title=title):
                item, classified = self._classify(
                    title,
                    snippet,
                    suffix=f"roundup-{index}",
                )
                self.assertEqual(classified.event_type, EVENT_MARKET_INSIGHT)
                self.assertNotEqual(classified.event_type, EVENT_MNA)

    def test_cooperation_main_clause_does_not_become_kai_acquisition(self) -> None:
        item, classified = self._classify(
            "현대로템, KAI와 장거리 공대공 미사일 개발 협력…'KAI 인수전' 한화 급부상",
            "현대로템과 KAI가 미사일 개발에 협력한다.",
            suffix="kai-cooperation",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_named_kai_acquisition_rumor_remains_useful(self) -> None:
        item, classified = self._classify(
            "한화, KAI 경영권 인수 가능성 관측",
            "시장에서는 한화가 KAI 경영권을 인수할 가능성이 거론된다.",
            suffix="kai-rumor",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_hypothetical_sports_roster_story_is_not_mna(self) -> None:
        item, classified = self._classify(
            "'베이조스 인수 시나리오 완료되면 4명에 5,777억!' 리버풀 초호화 영입",
            "구단 인수를 가정해 영입할 선수 명단과 예산을 전망했다.",
            suffix="liverpool-roster",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_succession_outlook_without_action_is_not_a_governance_event(self) -> None:
        item, classified = self._classify(
            "이차전지 안착·IPO 난제 풀까…'오너 3세' 구동휘 LS MnM 대표 승계 시험대",
            "구체적인 지분 증여나 직책 변경 없이 향후 승계 시나리오를 전망했다.",
            suffix="succession-outlook",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_cb_conversion_is_not_a_new_minority_investment(self) -> None:
        item, classified = self._classify(
            "타임폴리오·베이트리, 넥스트證 CB 조기전환…지분 9.9% 확보",
            "기존에 보유하던 전환사채를 주식으로 조기 전환했다.",
            suffix="cb-conversion",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_new_cb_purchase_followed_by_conversion_remains_an_investment(self) -> None:
        cases = (
            (
                "KB인베스트먼트, 넥스트증권 CB 100억원 인수 후 주식 전환",
                "KB인베스트먼트가 새로 전환사채를 인수해 지분을 확보했다.",
            ),
            (
                "ABC, DEF 전환사채 200억원 매입·전환해 지분 9.9% 확보",
                "ABC가 DEF의 전환사채를 신규 매입한 뒤 주식으로 전환했다.",
            ),
        )
        for index, (title, snippet) in enumerate(cases):
            with self.subTest(title=title):
                item, classified = self._classify(
                    title,
                    snippet,
                    suffix=f"new-cb-investment-{index}",
                )
                self.assertNotEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertTrue(is_relevant(item, classified))

    def test_direct_new_stake_purchase_remains_minority_investment(self) -> None:
        item, classified = self._classify(
            "KB인베스트먼트, 넥스트증권 지분 9.9% 신규 취득",
            "KB인베스트먼트가 신규 투자로 넥스트증권 주식을 취득했다.",
            suffix="direct-stake-purchase",
        )

        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertTrue(is_relevant(item, classified))

    def test_pharmacy_domain_overrides_generic_platform_sector(self) -> None:
        item, classified = self._classify(
            "바로팜, 코스닥 상장예비심사 승인…약국 90% 잡고 7조 거래 플랫폼으로",
            "누적 거래액 7조원의 약국 플랫폼이다.",
            suffix="baropharm-sector",
        )

        self.assertEqual(classified.sector, "바이오/헬스케어")
        self.assertTrue(is_relevant(item, classified))

    def test_fccl_target_signal_classifies_nexflex_as_manufacturing(self) -> None:
        item, classified = self._classify(
            "태광산업, 부산EP와 손잡고 1조 넥스플렉스 인수전",
            "연성동박적층판(FCCL) 제조사 넥스플렉스 인수전이다.",
            suffix="nexflex-sector",
        )

        self.assertEqual(classified.sector, "제조/산업재")
        self.assertTrue(is_relevant(item, classified))


if __name__ == "__main__":
    unittest.main()
