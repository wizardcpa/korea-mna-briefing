from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import display_section, render_telegram


class BriefingRegressionTest(unittest.TestCase):
    def test_ad_market_commentary_is_not_strategic_investment(self) -> None:
        item = NewsItem(
            title='[SMSA] "단순한 광고 아닌 전략적 투자", 글로벌 자본은 왜 F1에 열광하는가',
            url="https://example.com/f1-ad",
            source="isplus.com",
            raw_snippet="글로벌 스포츠 광고시장과 미디어 가치에 대한 해설 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertFalse(is_relevant(item, classified))

    def test_entertainment_story_noise_is_not_governance_news(self) -> None:
        item = NewsItem(
            title="신입사원 강회장, 후계자 승계 둘러싼 갈등 폭발",
            url="https://example.com/drama",
            source="example.com",
            raw_snippet="드라마 줄거리와 다음 회차 예고를 소개하는 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertFalse(is_relevant(item, classified))

    def test_entertainment_company_sale_stays_relevant(self) -> None:
        item = NewsItem(
            title="콘텐츠 제작사 한빛스튜디오, 경영권 매각 추진",
            url="https://example.com/studio-sale",
            source="example.com",
            raw_snippet="드라마 제작사 한빛스튜디오의 경영권 매각 절차가 진행 중이다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_regulatory_articles_for_same_deal_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="공정위, 대한항공-아시아나 기업결합 조건부 승인",
                url="https://example.com/reg-a",
                source="example.com",
                raw_snippet="공정위가 대한항공과 아시아나항공 기업결합을 조건부 승인했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="대한항공·아시아나 기업결합 승인…공정위 조건 달았다",
                url="https://example.com/reg-b",
                source="example2.com",
                raw_snippet="대한항공과 아시아나항공의 기업결합 승인 소식이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="공정위, 한빛산업의 푸드링크 인수 기업결합 심사 착수",
                url="https://example.com/reg-c",
                source="example3.com",
                raw_snippet="다른 인수 건에 대한 기업결합 심사 착수 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 15, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        self.assertIn("https://example.com/reg-a", text)
        self.assertIn("https://example.com/reg-b", text)
        self.assertIn("https://example.com/reg-c", text)

    def test_naver_dunamu_regulatory_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="네이버-두나무 기업결합, 산업 경계를 다시 긋는다",
                url="https://example.com/nd-1",
                source="econovill.com",
                raw_snippet="공정위가 두나무와 네이버파이낸셜 기업결합 관련 의견을 조회했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="공정위, 증권사에 '두나무-네이버파이낸셜간 합병' 의견 조회 이유는?",
                url="https://example.com/nd-2",
                source="tfmedia.co.kr",
                raw_snippet="공정위가 두나무와 네이버파이낸셜 합병 관련 증권업계 의견을 조회했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="공정위, 증권사들에 두나무-네이버 합병 의견 요청…증권사들 독과점 우려",
                url="https://example.com/nd-3",
                source="news.mtn.co.kr",
                raw_snippet="두나무 네이버 기업결합에 대해 증권업계 의견 요청이 이뤄졌다.",
                origin="naver_news",
            ),
            NewsItem(
                title="두나무-네이버파이낸셜 합병, 시장 독과점 우려 확산…공정위, 증권사",
                url="https://example.com/nd-4",
                source="gokorea.kr",
                raw_snippet="두나무와 네이버파이낸셜 합병에 대한 공정위 의견 조회 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 18, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 3건", text)
        self.assertEqual(text.count("https://example.com/nd-"), 4)
        self.assertNotIn("관련 요청", text)

    def test_governance_articles_for_same_company_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="빙그레, 오너 2세 중심 지배구조 개편 속도",
                url="https://example.com/gov-a",
                source="example.com",
                raw_snippet="빙그레 경영권 승계와 지배구조 개편 흐름을 다뤘다.",
                origin="naver_news",
            ),
            NewsItem(
                title="빙그레 승계 구도 재편…김호연 회장 장남 역할 주목",
                url="https://example.com/gov-b",
                source="example2.com",
                raw_snippet="빙그레 오너가 승계와 지배구조 변화에 대한 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 15, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/gov-"), 2)

    def test_juvelook_vaim_sale_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="스킨부스터 ‘쥬베룩’ 바임 매각 주관사에 골드만삭스[시그널]",
                url="https://example.com/vaim-1",
                source="sedaily.com",
                raw_snippet="프리미어파트너스가 바임 매각 주관사로 골드만삭스를 선정했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[Invest]바임 매각 주관사에 골드만삭스 내정",
                url="https://example.com/vaim-2",
                source="investchosun.com",
                raw_snippet="쥬베룩 제조사 바임 매각 주관사에 골드만삭스가 내정됐다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 17, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/vaim-"), 2)
        self.assertEqual(text.count("바임 매각 주관사"), 2)

    def test_nexxus_onestore_acquisition_clusters_and_stays_domestic(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title='넥써쓰, 원스토어 626억에 지분 인수 계약..."글로벌 게임 허브로 확장"',
                url="https://example.com/onestore-1",
                source="example.com",
                raw_snippet="국내 게임사 넥써쓰가 원스토어 지분 인수 계약을 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="원스토어, 넥써쓰에 지분 매각...글로벌 게임 플랫폼 전략 속도",
                url="https://example.com/onestore-2",
                source="example2.com",
                raw_snippet="넥써쓰와 원스토어의 지분 인수 계약 관련 보도다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        self.assertTrue(all(is_relevant(item.item, item) for item in classified))
        self.assertTrue(all(display_section(item) != "해외 PE/크로스보더" for item in classified))
        briefing = Briefing(generated_at=datetime(2026, 6, 19, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/onestore-"), 2)
        self.assertNotIn("<b>[해외 PE/크로스보더]</b>", text)

    def test_startup_event_without_actual_funding_is_not_relevant(self) -> None:
        item = NewsItem(
            title="서울투자진흥재단, 파리 비바테크서 '서울포워드' 개최",
            url="https://example.com/seoul-forward",
            source="example.com",
            raw_snippet="서울 스타트업의 투자유치 지원과 글로벌 홍보를 위한 행사다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertFalse(is_relevant(item, classified))

    def test_startup_event_with_actual_funding_stays_relevant(self) -> None:
        item = NewsItem(
            title="한빛AI, 비바테크서 시리즈A 투자유치 성공",
            url="https://example.com/startup-funding",
            source="example.com",
            raw_snippet="한빛AI가 비바테크 기간 중 시리즈A 투자를 유치했다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertTrue(is_relevant(item, classified))

    def test_dart_items_are_last_section_and_not_top_items(self) -> None:
        news = [
            NewsItem(
                title="한빛산업, 한빛로지스 매각 추진",
                url="https://example.com/sale-process",
                source="example.com",
                raw_snippet="한빛산업이 한빛로지스 매각을 추진하고 있다.",
                origin="naver_news",
            ),
            NewsItem(
                title="세진테크, 에코모듈 지분 전량 인수 계약 체결",
                url="https://example.com/confirmed",
                source="example.com",
                raw_snippet="세진테크가 에코모듈 지분 전량 인수 계약을 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="세진테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
                source="OpenDART",
                raw_snippet="세진테크가 에코모듈 지분 양수 결정을 공시했다.",
                origin="dart",
                metadata={"companies": ["세진테크", "에코모듈"]},
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, _ = run_pipeline(mode="live", out_dir=Path(tmp), since_hours=24)

        top_titles = [item.item.title for item in briefing.top_items]
        self.assertNotIn("세진테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)", top_titles)
        text = render_telegram(briefing)
        self.assertGreater(text.find("<b>[OpenDART 공시]</b>"), text.find("<b>[확정 딜/공시]</b>"))


if __name__ == "__main__":
    unittest.main()
