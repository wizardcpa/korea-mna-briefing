from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.sources.dart import DartClient


class July3BriefingRegressionTest(unittest.TestCase):
    def test_non_deal_noise_items_are_not_relevant(self) -> None:
        queries = load_queries()
        noise_items = [
            NewsItem(
                title="디벨로퍼로 진화한 대기업… 역량 총동원 도심 개발 주도",
                url="https://example.com/developer",
                source="fnnews.com",
                raw_snippet="대기업의 부동산 개발사업 역량을 소개하는 트렌드 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[2026 상반기 리그테이블] NH투자증권, 케이뱅크 품고 IPO 1위 탈환",
                url="https://example.com/league",
                source="thevaluenews.co.kr",
                raw_snippet="상반기 IPO 주관사 순위를 정리한 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한화오션, 한국형 차기 구축함 품었다…KDDX 역량 관심",
                url="https://example.com/kddx",
                source="bloter.net",
                raw_snippet="한화오션이 방산 프로젝트 우선협상대상자로 선정된 수주 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="앤트로픽, 삼성전자와 AI칩 생산 협의…파운드리 훈풍",
                url="https://example.com/anthropic",
                source="financialpost.co.kr",
                raw_snippet="AI칩 생산 협력 가능성을 다룬 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="경북도, 벤처·스타트업 투자 지원 강화",
                url="https://example.com/startup-support",
                source="idaegu.co.kr",
                raw_snippet="지자체가 스타트업 지원사업과 투자유치 지원 정책을 강화한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="제주창조경제혁신센터-벤처스퀘어, 제주 스타트업 성장 생태계 함께 만든다",
                url="https://example.com/startup-mou",
                source="venturesquare.net",
                raw_snippet="스타트업 생태계 지원 협약을 맺었다.",
                origin="naver_news",
            ),
        ]

        for item in noise_items:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), item.title)

    def test_iges_ktwin_tower_variants_cluster(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="[단독] 이지스운용, 광화문 '1조 대어' 케이트윈타워 품는다",
                url="https://example.com/ktwin-1",
                source="hankyung.com",
                raw_snippet="이지스운용이 케이트윈타워 매각 본입찰에서 앞섰다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[단독] 이지스자산운용, ‘1조 대어’ 케이트윈타워 품는다",
                url="https://example.com/ktwin-2",
                source="sedaily.com",
                raw_snippet="케이트윈타워 매도자와 인수 협상을 진행 중이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="1조원대 더케이트윈타워 새 주인에 이지스운용",
                url="https://example.com/ktwin-3",
                source="mk.co.kr",
                raw_snippet="더케이트윈타워 새 주인으로 이지스자산운용이 거론된다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 3, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 2건", text)
        self.assertEqual(text.count("https://example.com/ktwin-"), 2)

    def test_related_news_and_dart_share_sale_events_cluster(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title='한미 차남 임종훈 "어머님, 누님과 함께 할 것"',
                url="https://example.com/hanmi-1",
                source="smarttoday.co.kr",
                raw_snippet="임종훈 한미사이언스 지분 매각 후 경영권 분쟁 구도가 바뀌었다.",
                origin="naver_news",
            ),
            NewsItem(
                title='한미 임종훈, "어머니와 누나 뜻 따라가겠다"…제3자에 지분 매각',
                url="https://example.com/hanmi-2",
                source="hankyung.com",
                raw_snippet="임종훈이 한미사이언스 지분을 제3자에 매각했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="광진실업, 최대주주 변경 추진…씨씨홀딩스, 100억원에 지분 20.16% 인수",
                url="https://example.com/gwangjin-news",
                source="cbci.co.kr",
                raw_snippet="씨씨홀딩스가 광진실업 지분을 인수해 최대주주 변경을 추진한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="광진실업 - 최대주주변경을수반하는주식양수도계약체결",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260702900916",
                source="OpenDART",
                raw_snippet="광진실업 최대주주변경을 수반하는 주식양수도계약체결 공시다.",
                origin="dart",
                metadata={"companies": ["광진실업"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 3, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertEqual(text.count("유사 보도 1건"), 1)
        self.assertEqual(text.count("관련 공시 1건"), 1)
        self.assertEqual(text.count("https://example.com/hanmi-"), 2)
        self.assertIn("https://example.com/gwangjin-news", text)
        self.assertIn("dart.fss.or.kr", text)

    def test_dart_fund_prospectus_split_trading_is_excluded(self) -> None:
        rows = [
            {
                "corp_name": "대신자산운용",
                "report_nm": "[기재정정]투자설명서(집합투자증권)(대신국채분할매매&고배당주30목표전환형증권투자신탁[채권])",
                "rcept_dt": "20260702",
                "rcept_no": "20260702000162",
                "corp_code": "001",
            },
            {
                "corp_name": "미코",
                "report_nm": "합병등종료보고서(합병)",
                "rcept_dt": "20260702",
                "rcept_no": "20260702000487",
                "corp_code": "002",
            },
        ]
        with patch.object(DartClient, "_fetch_rows", return_value=rows):
            items = DartClient(api_key="test").fetch(date(2026, 7, 2), date(2026, 7, 2), load_queries()["dart_report_keywords"])

        titles = [item.title for item in items]
        self.assertEqual(len(titles), 1)
        self.assertIn("미코 - 합병등종료보고서(합병)", titles)


if __name__ == "__main__":
    unittest.main()
