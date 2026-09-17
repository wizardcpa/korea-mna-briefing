from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.issues import cluster_items, issue_debug
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _is_recent_item, run_pipeline
from newsclipper.renderers import display_section, render_json, render_telegram
from newsclipper.sources.dart import DartClient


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
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="대한항공·아시아나 기업결합 승인…공정위 조건 달았다",
                url="https://example.com/reg-b",
                source="example2.com",
                raw_snippet="대한항공과 아시아나항공의 기업결합 승인 소식이다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="공정위, 한빛산업의 푸드링크 인수 기업결합 심사 착수",
                url="https://example.com/reg-c",
                source="example3.com",
                raw_snippet="다른 인수 건에 대한 기업결합 심사 착수 기사다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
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
        self.assertEqual(text.count("https://example.com/nd-"), 2)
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

    def test_governance_articles_for_different_companies_are_not_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="높아지는 현대차그룹 기업가치, 지배구조 개편으로 이어질까",
                url="https://example.com/hyundai-governance",
                source="press9.kr",
                raw_snippet="현대차그룹 주가와 보스턴다이나믹스, 지배구조 개편 가능성을 다뤘다.",
                origin="naver_news",
            ),
            NewsItem(
                title="이 대통령 '주가조작 아닌가' 지적에…인탑스 오너2세 사퇴",
                url="https://example.com/intops-resign-a",
                source="hankyung.com",
                raw_snippet="인탑스 오너 2세가 사퇴했다는 지배구조 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="'주가조작 아닌가' 이 대통령 한마디에…오너 2세 물러난 회사",
                url="https://example.com/intops-resign-b",
                source="hankyung.com",
                raw_snippet="인탑스 오너 2세가 물러났다는 같은 내용의 후속 보도다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertFalse(
            any(
                {"https://example.com/hyundai-governance", "https://example.com/intops-resign-a"}.issubset(urls)
                for urls in cluster_url_sets
            )
        )
        self.assertTrue(
            any(
                {"https://example.com/intops-resign-a", "https://example.com/intops-resign-b"}.issubset(urls)
                for urls in cluster_url_sets
            )
        )

    def test_owner_family_articles_for_different_companies_are_not_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="순이익 줄어도 배당 늘린 DB손해보험, 김남호 오너 일가 수혜 주목",
                url="https://example.com/db-governance",
                source="bizhankook.com",
                raw_snippet="DB손해보험 배당과 최대주주 일가 수혜를 다룬 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[보이지 않는 지배구조 ①] 넥사다이내믹스, 순이익 2억 더스타파트너에",
                url="https://example.com/nexa-governance",
                source="upkoreanews.kr",
                raw_snippet="넥사다이내믹스 지배구조와 더스타파트너 관련 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertFalse(
            any(
                {"https://example.com/db-governance", "https://example.com/nexa-governance"}.issubset(urls)
                for urls in cluster_url_sets
            )
        )

    def test_taekwang_k_shipbuilding_failed_deal_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="태광산업, 단독 입찰한 케이조선 인수 무산…본업 적자에 문어발 M&A 행보",
                url="https://example.com/taekwang-kship-1",
                source="fieldnews.kr",
                raw_snippet="태광산업의 케이조선 인수 무산과 매각 절차 후속 영향을 다룬 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="태광산업, 케이조선 인수 무산…M&A 확장 전략 첫 제동",
                url="https://example.com/taekwang-kship-2",
                source="news2day.co.kr",
                raw_snippet="태광산업과 케이조선 인수 무산 관련 후속 보도다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 24, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/taekwang-kship-"), 2)

    def test_fcp_esone_shareholder_campaign_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="[단독] '행동주의' FCP, 에스원에 주주가치 제고 요구",
                url="https://example.com/fcp-esone-1",
                source="hankyung.com",
                raw_snippet="FCP가 에스원에 주주가치 제고를 요구했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="행동주의 펀드 FCP, 에스원 대상 캠페인 개시…저평가 해결해야",
                url="https://example.com/fcp-esone-2",
                source="sedaily.com",
                raw_snippet="FCP가 에스원을 대상으로 주주 캠페인을 시작했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        self.assertTrue(all(is_relevant(item.item, item) for item in classified))
        briefing = Briefing(generated_at=datetime(2026, 6, 24, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/fcp-esone-"), 2)

    def test_json_output_includes_issue_diagnostics(self) -> None:
        item = classify_item(
            NewsItem(
                title="태광산업, 케이조선 인수 무산…M&A 확장 전략 첫 제동",
                url="https://example.com/taekwang-kship",
                source="news2day.co.kr",
                raw_snippet="태광산업과 케이조선 인수 무산 관련 후속 보도다.",
                origin="naver_news",
            ),
            load_queries(),
        )
        briefing = Briefing(generated_at=datetime(2026, 6, 24, 8, tzinfo=timezone.utc), items=[item], top_items=[])
        payload = json.loads(render_json(briefing))

        self.assertEqual(payload["items"][0]["issue_key"], "alias:태광산업케이조선|failed-deal")
        self.assertEqual(payload["items"][0]["issue_action"], "failed-deal")
        self.assertIn("태광산업케이조선", payload["items"][0]["issue_aliases"])

    def test_curacle_maptics_memento_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="큐라클·맵틱스 파트너사 美 메멘토 메디신, 9,300만 달러 투자 유치",
                url="https://example.com/curacle-1",
                source="biotimes.co.kr",
                raw_snippet="큐라클과 맵틱스 파트너사 메멘토 메디신이 시리즈A 투자유치를 완료했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="큐라클 파트너사 美 메멘토, 9300만달러 A투자 유치 완료",
                url="https://example.com/curacle-2",
                source="mt.co.kr",
                raw_snippet="큐라클 파트너사 메멘토 메디신이 9300만달러 규모 투자 유치를 완료했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="큐라클·맵틱스 '파트너사, 망막질환 치료제 투자유치'",
                url="https://example.com/curacle-3",
                source="widedaily.com",
                raw_snippet="큐라클과 맵틱스 파트너사가 MMT-205 치료제 투자유치를 진행했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="큐라클, 메멘토 메디신에 'MMT-205' 독점 권리 이전",
                url="https://example.com/curacle-4",
                source="hitnews.co.kr",
                raw_snippet="큐라클이 메멘토 메디신에 MMT-205 독점 권리를 이전했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 19, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 3건", text)
        self.assertEqual(text.count("https://example.com/curacle-"), 2)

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
        self.assertEqual(text.count("바임 매각 주관사"), 1)
        self.assertIn("추가 보도", text)
        self.assertNotIn("인베스트조선", text)

    def test_nexxus_onestore_stake_acquisition_clusters_without_claiming_control(self) -> None:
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
        self.assertEqual(display_section(classified[0]), "지분투자")
        self.assertEqual(display_section(classified[1]), "지분투자")
        briefing = Briefing(generated_at=datetime(2026, 6, 19, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("<b>[지분투자]</b>", text)
        self.assertIn('지분투자', text)
        self.assertNotIn("지배력 확인 필요", text)
        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/onestore-"), 2)
        self.assertNotIn("<b>[해외·크로스보더 M&amp;A]</b>", text)

    def test_canonical_deal_key_clusters_acquisition_title_variants(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="NS홈쇼핑, 홈플러스 익스프레스 인수 완료…신설법인 정식 출범",
                url="https://example.com/ns-homeplus-1",
                source="example.com",
                raw_snippet="NS홈쇼핑이 홈플러스 익스프레스 인수를 완료하고 신설법인을 출범했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="홈플 익스프레스, 하림그룹 새 식구로…NS홈쇼핑 인수 완료",
                url="https://example.com/ns-homeplus-2",
                source="example2.com",
                raw_snippet="홈플러스 익스프레스 운영 법인이 NS홈쇼핑에 인수됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="NS홈쇼핑, 홈플러스 익스프레스 품었다…인수 거래 마침표",
                url="https://example.com/ns-homeplus-3",
                source="example3.com",
                raw_snippet="NS홈쇼핑이 홈플러스 익스프레스 인수 거래를 종결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="'잔금 완납' NS홈쇼핑, 홈플러스 익스프레스 품었다",
                url="https://example.com/ns-homeplus-4",
                source="example4.com",
                raw_snippet="NS홈쇼핑이 홈플러스 익스프레스 인수대금 완납 후 거래를 마무리했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 23, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 3건", text)
        self.assertNotIn("관련 공시", text)
        self.assertEqual(text.count("https://example.com/ns-homeplus-"), 2)

    def test_gunsan_shipyard_sale_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="9년 만에 '새 주인' 맞은 군산조선소, 지역 방송들 일제히 '우려'",
                url="https://example.com/gunsan-1",
                source="jbsori.com",
                raw_snippet="HD현대중공업이 군산조선소를 제이오션중공업에 매각하는 본계약을 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="'군산조선소' 새 주인 맞았다…제이오션중공업, HD현대중공업과 본계약 체결",
                url="https://example.com/gunsan-2",
                source="m-i.kr",
                raw_snippet="제이오션중공업이 HD현대중공업과 군산조선소 인수 본계약을 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="군산조선소 새 주인 찾았다…제이오션중공업, HD현대중공업과 본계약 체결",
                url="https://example.com/gunsan-3",
                source="job-post.co.kr",
                raw_snippet="에코프라임마린퍼시픽 계열 제이오션중공업의 군산조선소 인수 거래다.",
                origin="naver_news",
            ),
            NewsItem(
                title="제이오션중공업, 군산조선소 새 주인 된다…HD현대중공업과 7800억 계약",
                url="https://example.com/gunsan-4",
                source="finomy.com",
                raw_snippet="제이오션중공업이 군산조선소 인수를 위한 본계약을 체결하고 운영에 착수한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="HD현대重, '군산조선소' 7800억원에 매각…제이오션重 새 주인으로",
                url="https://example.com/gunsan-5",
                source="ddaily.co.kr",
                raw_snippet="HD현대중공업이 군산조선소를 제이오션중공업에 매각했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 29, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 4건", text)
        self.assertEqual(text.count("https://example.com/gunsan-"), 2)

    def test_lotte_nonlife_sale_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="신한·한투, 롯데손보 인수전…예별손보·KDB생명도 주인찾기",
                url="https://example.com/lotte-nonlife-1",
                source="yna.co.kr",
                raw_snippet="롯데손보 공개매각에 신한금융과 한국투자금융지주가 후보군으로 거론됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[롯데손보 M&A] '인수 없다'던 신한금융, 롯데손보 다시 들여다보는 배경",
                url="https://example.com/lotte-nonlife-2",
                source="dealsite.co.kr",
                raw_snippet="JKL파트너스가 매각을 추진하는 롯데손보 인수전 관련 보도다.",
                origin="naver_news",
            ),
            NewsItem(
                title="롯데손보 인수전 재점화…한투·신한 등 후보군으로 꼽혀",
                url="https://example.com/lotte-nonlife-3",
                source="dailypop.kr",
                raw_snippet="롯데손보 매각 원매자로 신한금융과 한투금융 등이 거론된다.",
                origin="naver_news",
            ),
            NewsItem(
                title="몸값 낮추니 인수 후보군 속속 등장… 보험사 M&A 활기",
                url="https://example.com/lotte-nonlife-4",
                source="biz.chosun.com",
                raw_snippet="롯데손보 예비입찰 이후 신한금융과 한국투자금융지주가 인수 후보군으로 부상했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="진옥동 회장, M&A 첫 성과 낼까…신한금융, 롯데손보 인수 저울질",
                url="https://example.com/lotte-nonlife-5",
                source="joongangenews.com",
                raw_snippet="롯데손보 매각과 JKL파트너스의 희망 가격을 다룬 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        keys = {str(issue_debug(item)["key"]) for item in classified}
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertEqual(keys, {"alias:롯데손보매각|acquisition"})
        self.assertTrue(any({item.url for item in news}.issubset(urls) for urls in cluster_url_sets))

    def test_golfzon_holdings_tender_offer_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="골프존홀딩스 최대주주 상장폐지 목적으로 공개매수 추진",
                url="https://example.com/golfzon-1",
                source="businesspost.co.kr",
                raw_snippet="에스제이투자홀딩스가 골프존홀딩스 보통주 공개매수를 추진한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="원앤파트너스, 골프존홀딩스 지분 공개매수 추진…소수주주 보호 차원",
                url="https://example.com/golfzon-2",
                source="zdnet.co.kr",
                raw_snippet="원앤파트너스가 골프존홀딩스 잔여 지분 공개매수에 나섰다.",
                origin="naver_news",
            ),
            NewsItem(
                title="골프존홀딩스, 자진 상장폐지 추진…1037억원 공개매수",
                url="https://example.com/golfzon-3",
                source="mt.co.kr",
                raw_snippet="골프존홀딩스 최대주주가 자진 상폐를 위한 공개매수를 진행한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="골프존 창업주, 골프존홀딩스 1000억원 공개매수...자진상폐 추진",
                url="https://example.com/golfzon-4",
                source="daily.hankooki.com",
                raw_snippet="골프존홀딩스 자진상장폐지 목적 공개매수 관련 보도다.",
                origin="naver_news",
            ),
            NewsItem(
                title="골프존홀딩스 - 공개매수신고서",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
                source="OpenDART",
                raw_snippet="골프존홀딩스 공개매수 신고서 공시다.",
                origin="dart",
                metadata={"companies": ["골프존홀딩스"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        keys = {str(issue_debug(item)["key"]) for item in classified}
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertEqual(keys, {"alias:골프존홀딩스공개매수|take-private"})
        self.assertTrue(any({item.url for item in news}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(all(item.stage == "확정 딜/공시" for item in classified))

    def test_top_cluster_extra_article_does_not_reappear_in_sections(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="[단독] IMM, 코오롱 반도체 소재 부문 품는다",
                url="https://example.com/imm-kolon-1",
                source="hankyung.com",
                raw_snippet="IMM PE가 코오롱인더스트리 반도체 소재 사업부 인수 우선협상대상자로 선정됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="IMM PE, 코오롱인더스트리 반도체 소재 사업부 품는다…우협 선정",
                url="https://example.com/imm-kolon-2",
                source="etoday.co.kr",
                raw_snippet="IMM PE가 코오롱인더스트리 반도체 소재 사업부 매각 우선협상대상자로 선정됐다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 1, 8, tzinfo=timezone.utc), items=classified, top_items=[classified[0]])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/imm-kolon-2"), 1)
        self.assertNotIn("<b>[진행 중 딜/매각설]</b>", text)

    def test_yebyeol_sale_articles_do_not_reappear_after_top_cluster(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="[예별손보 M&A] 본입찰 4파전 흥행에도 '신중론' 확산",
                url="https://example.com/yebyeol-1",
                source="dealsite.co.kr",
                raw_snippet="예별손해보험 매각 본입찰에 흥국화재와 한투 등 4곳이 참여했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한투·흥국 등 4파전…달아오른 예별손보 인수전",
                url="https://example.com/yebyeol-2",
                source="sentv.co.kr",
                raw_snippet="예별손보 인수전 본입찰에 후보 4곳이 참여했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="예별손보 새 주인 윤곽 나오나…매각 본입찰 4곳 참여",
                url="https://example.com/yebyeol-3",
                source="biztribune.co.kr",
                raw_snippet="예별손해보험 새 주인 찾기 매각 본입찰 결과가 압축됐다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 2, 8, tzinfo=timezone.utc), items=classified, top_items=[classified[0]])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 2건", text)
        self.assertEqual(text.count("https://example.com/yebyeol-"), 2)
        self.assertNotIn("<b>[진행 중 딜/매각설]</b>", text)
        self.assertNotIn("<b>[딜 무산/후속]</b>", text)

    def test_twelvelabs_funding_variants_cluster_across_sections(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="영상 이해 AI 트웰브랩스, 1억달러 추가 투자 유치...AWS와 동맹도 확장",
                url="https://example.com/twelvelabs-1",
                source="digitaltoday.co.kr",
                raw_snippet="트웰브랩스가 추가 투자 유치와 AWS 협력을 발표했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="트웰브랩스, 영상 초지능 개발 본격화..시리즈B 1500억원 유치",
                url="https://example.com/twelvelabs-2",
                source="kpenews.com",
                raw_snippet="AI 스타트업 트웰브랩스가 시리즈B 투자를 유치했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 2, 8, tzinfo=timezone.utc), items=classified, top_items=[classified[0]])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/twelvelabs-"), 2)
        self.assertIn("<b>[스타트업·IPO]</b>", text)
        self.assertNotIn("<b>[오늘의 하이라이트]</b>", text)
        self.assertNotIn("<b>[IPO·자본시장]</b>", text)

    def test_lotte_rental_tpg_articles_cluster_across_sections(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="[Invest]TPG, 롯데렌탈 인수 본격화…기업결합·소액주주 과제",
                url="https://example.com/lotte-rental-1",
                source="investchosun.com",
                raw_snippet="TPG가 롯데렌탈 인수를 위해 기업결합 절차를 준비한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="롯데렌탈 품는 TPG…롯데, 렌터카 사업 매각 초읽기",
                url="https://example.com/lotte-rental-2",
                source="industrynews.co.kr",
                raw_snippet="롯데그룹이 롯데렌탈 지분을 TPG에 매각하는 거래다.",
                origin="naver_news",
            ),
            NewsItem(
                title="롯데렌탈 최대주주, TPG와 지분매각 논의했으나 확정된 것 없다",
                url="https://example.com/lotte-rental-3",
                source="einfomax.co.kr",
                raw_snippet="롯데렌탈 최대주주가 TPG와 지분 매각을 논의했다고 공시했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 2, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 2건", text)
        self.assertEqual(text.count("https://example.com/lotte-rental-"), 2)
        self.assertEqual(text.count("<b>[M&amp;A·기업재편]</b>"), 1)
        self.assertNotIn("<b>[경영권·규제 업데이트]</b>", text)

    def test_dart_stock_split_is_not_similar_to_share_acquisition(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="한울앤제주 - 주요사항보고서(타법인주식및출자증권양수결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260701000661",
                source="OpenDART",
                raw_snippet="한울앤제주 타법인주식 및 출자증권 양수 결정 공시다.",
                origin="dart",
                metadata={"companies": ["한울앤제주"]},
            ),
            NewsItem(
                title="한울앤제주 - 주식분할결정",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260701900721",
                source="OpenDART",
                raw_snippet="한울앤제주 주식분할 결정 공시다.",
                origin="dart",
                metadata={"companies": ["한울앤제주"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 2, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertNotIn("유사 보도", text)
        self.assertIn("타법인주식및출자증권양수결정", text)
        self.assertIn("주식분할결정", text)

    def test_startup_event_and_league_table_without_actual_deal_are_not_relevant(self) -> None:
        queries = load_queries()
        noise_items = [
            NewsItem(
                title="[KMF2026] 촉각까지 구현한 XR…비햅틱스, 게임 넘어 산업현장으로",
                url="https://example.com/kmf",
                source="newspim.com",
                raw_snippet="중소벤처기업부 행사 현장에서 스타트업 기술을 소개했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[2026 상반기 리그테이블] NH투자증권, IPO 주관 1위 수성",
                url="https://example.com/league-table",
                source="thevaluenews.co.kr",
                raw_snippet="상반기 IPO 주관사 순위를 정리한 기사다.",
                origin="naver_news",
            ),
        ]

        for item in noise_items:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified))

    def test_wemade_news_and_dart_are_single_confirmed_cluster(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="위메이드, 中 자본 품으로···박관호 의장, 보유 지분 전량 매각",
                url="https://example.com/wemade-1",
                source="seoulfn.com",
                raw_snippet="박관호 의장이 위메이드 보유 지분 전량을 네오펄스에 매각하는 계약을 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="위메이드 최대주주 바뀐다…박관호 지분 39.33% 네오펄스로",
                url="https://example.com/wemade-2",
                source="dailian.co.kr",
                raw_snippet="네오펄스가 박관호 의장 지분을 인수해 위메이드 최대주주가 된다.",
                origin="naver_news",
            ),
            NewsItem(
                title="박관호 위메이드 의장, 지분 전량 매각…경영권 이전 절차",
                url="https://example.com/wemade-3",
                source="newstomato.com",
                raw_snippet="위메이드 경영권 이전을 수반하는 지분 전량 매각 거래다.",
                origin="naver_news",
            ),
            NewsItem(
                title="위메이드 - 최대주주변경을수반하는주식양수도계약체결",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260630900888",
                source="OpenDART",
                raw_snippet="위메이드 최대주주변경을 수반하는 주식양수도 계약 체결 공시다.",
                origin="dart",
                metadata={"companies": ["위메이드", "네오펄스"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 1, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 2건", text)
        self.assertIn("관련 공시 1건", text)
        self.assertNotIn("<b>[비경영권 지분투자]</b>", text)
        self.assertNotIn("<b>[공시 확인 필요]</b>", text)
        self.assertEqual(text.count("wemade-"), 2)
        self.assertIn("dart.fss.or.kr", text)

    def test_hanwha_acuon_articles_cluster_across_sections(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="한화생명, 애큐온캐피탈 인수 우선협상자 선정",
                url="https://example.com/acuon-1",
                source="it.chosun.com",
                raw_snippet="한화생명이 애큐온캐피탈 인수 우선협상대상자로 선정됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한화생명, 애큐온캐피탈·저축은행 인수 우선협상자 선정",
                url="https://example.com/acuon-2",
                source="news.mtn.co.kr",
                raw_snippet="EQT파트너스가 보유한 애큐온캐피탈과 저축은행 인수전에서 한화생명이 우협에 선정됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="애큐온 품는 한화생명… 김동원 '종합금융' 꿈꾼다",
                url="https://example.com/acuon-3",
                source="asiatoday.co.kr",
                raw_snippet="한화생명의 애큐온캐피탈 인수 추진 관련 보도다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[애큐온캐피탈 M&A] 캐피탈 마지막 퍼즐 맞춘 한화생명…애큐온 품고 종합금융",
                url="https://example.com/acuon-4",
                source="dealsite.co.kr",
                raw_snippet="한화생명이 애큐온캐피탈 인수를 통해 금융 포트폴리오를 확장한다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 1, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("유사 보도 3건", text)
        self.assertEqual(text.count("https://example.com/acuon-"), 2)
        self.assertEqual(text.count("<b>[M&amp;A·기업재편]</b>"), 1)
        self.assertNotIn("<b>[해외·크로스보더 M&amp;A]</b>", text)

    def test_funding_and_strategic_investment_variants_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="해양사이버보안 전문기업 싸이터, 시리즈A 52억 투자 유치",
                url="https://example.com/cyter-1",
                source="klnews.co.kr",
                raw_snippet="싸이터가 시리즈A 52억원 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="해양 사이버보안 시장 정조준…싸이터, 52억원 시리즈A 투자 유치",
                url="https://example.com/cyter-2",
                source="venturesquare.net",
                raw_snippet="해양 사이버보안 스타트업 싸이터의 시리즈A 투자유치 소식이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="씨아이에스케미칼, 엘앤에프 전략적 투자 유치 성공",
                url="https://example.com/cis-1",
                source="amenews.kr",
                raw_snippet="씨아이에스케미칼이 엘앤에프로부터 전략적 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="씨아이에스케미칼-엘앤에프 전략적 투자 유치…배터리 공급망 혁신",
                url="https://example.com/cis-2",
                source="etnews.com",
                raw_snippet="엘앤에프가 씨아이에스케미칼에 전략적 투자자로 참여했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 1, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertEqual(text.count("유사 보도 1건"), 2)
        self.assertNotIn("관련 공시", text)
        self.assertEqual(text.count("https://example.com/cyter-"), 2)
        self.assertEqual(text.count("https://example.com/cis-"), 2)

    def test_canonical_deal_key_requires_transaction_signal(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="NS홈쇼핑, 홈플러스 익스프레스 인수 완료",
                url="https://example.com/ns-homeplus-deal",
                source="example.com",
                raw_snippet="NS홈쇼핑이 홈플러스 익스프레스 인수를 완료했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="NS홈쇼핑, 홈플러스 익스프레스 협력사 지원 확대",
                url="https://example.com/ns-homeplus-support",
                source="example2.com",
                raw_snippet="NS홈쇼핑과 홈플러스 익스프레스 협력사 지원 프로그램에 대한 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertFalse(
            any(
                {"https://example.com/ns-homeplus-deal", "https://example.com/ns-homeplus-support"}.issubset(urls)
                for urls in cluster_url_sets
            )
        )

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
                title="다른테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
                source="OpenDART",
                raw_snippet="다른테크가 별도 법인의 지분 양수 결정을 공시했다.",
                origin="dart",
                metadata={"companies": ["다른테크", "별도법인"]},
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, _ = run_pipeline(mode="live", out_dir=Path(tmp), since_hours=24)

        top_titles = [item.item.title for item in briefing.top_items]
        self.assertNotIn("다른테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)", top_titles)
        text = render_telegram(briefing)
        dart_heading = "<b>[주요 공시]</b>"
        self.assertIn(dart_heading, text)
        self.assertGreater(text.find(dart_heading), text.find("한빛산업, 한빛로지스 매각 추진"))

    def test_july_3_non_deal_noise_items_are_not_relevant(self) -> None:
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

    def test_ta_cgbio_articles_cluster_and_do_not_duplicate_top_items(self) -> None:
        news = [
            NewsItem(
                title="TA어소시에이츠, 시지바이오 인수 우선협상대상자 선정 [시그널]",
                url="https://example.com/cgbio-1",
                source="sedaily.com",
                raw_snippet="TA어소시에이츠가 시지바이오 인수 우선협상대상자로 선정됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="美 바이오젠 키운 TA어소, 시지바이오 새 주인으로",
                url="https://example.com/cgbio-2",
                source="hankyung.com",
                raw_snippet="TA어소시에이츠가 시지바이오 인수전에서 우선협상대상자로 선정됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="피앤씨랩스 인수 완료…MJM인베·영케미칼 거래 종결",
                url="https://example.com/pnc",
                source="thebell.co.kr",
                raw_snippet="MJM인베스트먼트와 영케미칼이 피앤씨랩스 인수를 완료했다.",
                origin="naver_news",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, _ = run_pipeline(mode="live", out_dir=Path(tmp), since_hours=24)

        top_titles = [item.item.title for item in briefing.top_items]
        self.assertEqual(top_titles, [])
        text = render_telegram(briefing)
        self.assertNotIn("<b>[오늘의 하이라이트]</b>", text)
        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/cgbio-"), 2)

    def test_july_7_non_deal_items_are_excluded(self) -> None:
        queries = load_queries()
        noise_items = [
            NewsItem(
                title="롯데건설, 1.3조 '성수4지구' 품었다…대우건설에 '한남2' 설욕",
                url="https://example.com/lotte-construction",
                source="example.com",
                raw_snippet="도시정비사업 시공권을 따낸 건설 수주 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[안희철의 M&A 나침반] 벤처투자 표준계약서 의미와 적용 방법",
                url="https://example.com/contract-column",
                source="example.com",
                raw_snippet="벤처투자 표준계약서 해설 칼럼이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="위성에 'AI 두뇌' 심는다…우주 데이터 병목 푸는 K-스타트업",
                url="https://example.com/startup-profile",
                source="example.com",
                raw_snippet="우주 스타트업의 기술 개발과 시장 진출을 소개했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="조동현 라인게임즈 대표, 카카오게임즈 합류…게임사업 재정비",
                url="https://example.com/personnel",
                source="example.com",
                raw_snippet="게임사 대표 합류 인사 기사다.",
                origin="naver_news",
            ),
        ]

        for item in noise_items:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), item.title)

    def test_naver_dunamu_delay_is_regulatory_not_confirmed(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="두나무 품는 네이버, 또 미뤘다…연말로 밀린 이유는?",
                url="https://example.com/nd-delay-1",
                source="kizmom.hankyung.com",
                raw_snippet="네이버와 두나무 합병 일정이 공정위 기업결합 심사 때문에 연기됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[더벨][네이버 두나무 빅딜] 합병 또 연기…공정위 심사 변수",
                url="https://example.com/nd-delay-2",
                source="thebell.co.kr",
                raw_snippet="네이버파이낸셜과 두나무 합병 관련 공정위 심사가 이어지고 있다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        self.assertEqual({item.stage for item in classified}, {"공정위/규제"})
        briefing = Briefing(generated_at=datetime(2026, 7, 7, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("<b>[M&amp;A·기업재편]</b>", text)
        self.assertNotIn("<b>[지배구조·승계·제도]</b>", text)
        self.assertIn('공정위 심사 변수', text)
        self.assertNotIn('- 기업결합 심사', text)
        self.assertNotIn("<b>[확정 딜/공시]</b>", text)
        self.assertIn("유사 보도 1건", text)

    def test_ma_transaction_section_prioritizes_concrete_confirmed_milestones(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="한빛테크, 알파솔루션 매각 추진",
                url="https://example.com/sale",
                source="example.com",
                raw_snippet="한빛테크가 알파솔루션 매각을 추진한다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="피앤씨랩스 인수 완료…거래 종결",
                url="https://example.com/done",
                source="example.com",
                raw_snippet="MJM인베스트먼트가 피앤씨랩스 인수를 완료했다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="한빛AI, 시리즈A 100억 투자 유치",
                url="https://example.com/vc",
                source="example.com",
                raw_snippet="국내 AI 스타트업 한빛AI가 시리즈A 투자를 유치했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 7, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        ma_heading = "<b>[M&amp;A·기업재편]</b>"
        startup_heading = "<b>[스타트업·IPO]</b>"
        self.assertEqual(text.count(ma_heading), 1)
        self.assertLess(text.find("피앤씨랩스 인수 완료"), text.find("한빛테크, 알파솔루션 매각 추진"))
        self.assertIn(startup_heading, text)
        self.assertLess(text.find(ma_heading), text.find(startup_heading))

    def test_dart_follow_up_filings_for_same_deal_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="대한항공 - [기재정정]증권신고서(합병)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070001",
                source="OpenDART",
                raw_snippet="대한항공 합병 관련 정정신고서 제출 요구 공시다.",
                origin="dart",
                metadata={"companies": ["대한항공"]},
            ),
            NewsItem(
                title="아시아나항공 - 정정명령부과(회사합병 결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070002",
                source="OpenDART",
                raw_snippet="아시아나항공 회사합병 결정 관련 정정명령 부과 공시다.",
                origin="dart",
                metadata={"companies": ["아시아나항공"]},
            ),
            NewsItem(
                title="네이버파이낸셜 - 주식교환ㆍ이전결정",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070003",
                source="OpenDART",
                raw_snippet="네이버파이낸셜과 두나무 주식교환 이전 결정 공시다.",
                origin="dart",
                metadata={"companies": ["네이버파이낸셜"]},
            ),
            NewsItem(
                title="두나무 - 주요사항보고서(주식교환ㆍ이전결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070004",
                source="OpenDART",
                raw_snippet="두나무와 네이버파이낸셜 주식교환 이전 결정 공시다.",
                origin="dart",
                metadata={"companies": ["두나무"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertTrue(any({"https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070001", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070002"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070003", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=202607070004"}.issubset(urls) for urls in cluster_url_sets))

    def test_wert_intelligence_series_b_articles_are_clustered(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="워트인텔리전스, 165억 시리즈B 투자 유치",
                url="https://example.com/wert-1",
                source="hansbiz.co.kr",
                raw_snippet="워트인텔리전스가 165억원 규모 시리즈B 투자유치를 마쳤다.",
                origin="naver_news",
            ),
            NewsItem(
                title="특허전문 AI 개발한 워트인텔리전스, 165억 원 투자 유치",
                url="https://example.com/wert-2",
                source="hankookilbo.com",
                raw_snippet="특허 AI 기업 워트인텔리전스가 시리즈B 라운드에서 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="AI 기반 특허 검색·분석·컨설팅…워트, 165억 시리즈B 투자유치",
                url="https://example.com/wert-3",
                source="mt.co.kr",
                raw_snippet="워트인텔리전스가 알바트로스인베스트먼트 등이 참여한 시리즈B 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="워트인텔리전스, 알토스벤처스서 165억 투자 유치",
                url="https://example.com/wert-4",
                source="edaily.co.kr",
                raw_snippet="알토스벤처스가 워트인텔리전스 시리즈B 라운드에 참여했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="워트인텔리전스, 알토스벤처스서 165억 시리즈B…특허 특화 LLM 보유",
                url="https://example.com/wert-5",
                source="platum.kr",
                raw_snippet="특허 특화 LLM을 보유한 워트인텔리전스의 시리즈B 투자유치 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertTrue(any({item.url for item in news}.issubset(urls) for urls in cluster_url_sets))

    def test_july_9_investment_and_governance_variants_cluster(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="카이버스, SB파트너스 투자 유치…AI 콘텐츠 사업 강화",
                url="https://example.com/kyvers-1",
                source="nbntv.co.kr",
                raw_snippet="카이버스가 SB파트너스로부터 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="카이버스, SB파트너스서 프리A 투자 유치",
                url="https://example.com/kyvers-2",
                source="it.chosun.com",
                raw_snippet="카이버스가 SB파트너스에서 프리A 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="비엔엠컴퍼니, 데일리북스 지분 투자...웹툰·웹소설 시장 진출 가속화",
                url="https://example.com/bnm-1",
                source="thepowernews.co.kr",
                raw_snippet="비엔엠컴퍼니가 데일리북스에 전략적 지분 투자를 진행했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="비엔엠컴퍼니, 콘텐츠 출판사 데일리북스에 전략적 지분 투자 진행",
                url="https://example.com/bnm-2",
                source="sisunnews.co.kr",
                raw_snippet="데일리북스에 대한 비엔엠컴퍼니의 전략적 투자 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="신동국 회장 지분 35% 확보…한미약품 오너일가 형제 엇갈린 선택",
                url="https://example.com/hanmi-20260709-1",
                source="bloter.net",
                raw_snippet="한미약품그룹 경영권 분쟁에서 신동국 회장의 지분 확대가 변수로 떠올랐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한미약품그룹 경영권 분쟁 새 국면…신동국, 한미 지분 추가 매수",
                url="https://example.com/hanmi-20260709-2",
                source="ajunews.com",
                raw_snippet="신동국 회장이 한미사이언스 지분을 추가 매수했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한미약품그룹에 다시 부는 경영권 분쟁 바람...차남은 어머니와 누이 편",
                url="https://example.com/hanmi-20260709-3",
                source="livebiz.today",
                raw_snippet="임종훈 차남과 신동국 회장 지분 구도가 한미 경영권 분쟁에 영향을 준다.",
                origin="naver_news",
            ),
            NewsItem(
                title="신동국, 한미사이언스 지분 35%로 확대…경영권 분쟁 새 국면",
                url="https://example.com/hanmi-20260709-4",
                source="newspim.com",
                raw_snippet="신동국 회장이 한미사이언스 지분 35%를 확보했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertTrue(any({"https://example.com/kyvers-1", "https://example.com/kyvers-2"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/bnm-1", "https://example.com/bnm-2"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({url for url in [item.url for item in news if "hanmi" in item.url]}.issubset(urls) for urls in cluster_url_sets))

    def test_naver_dunamu_regulatory_cluster_does_not_absorb_unrelated_naver_financial_news(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="금융권은 코인 품는데…‘네이버·두나무 빅딜’ 또 제동",
                url="https://example.com/naver-dunamu",
                source="ddaily.co.kr",
                raw_snippet="네이버파이낸셜과 두나무 합병이 공정위 기업결합 심사로 지연됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[Invest]HD현대로보·네이버파이낸셜, 상장 전략 재정비…가이드라인 세분화",
                url="https://example.com/naver-financial-ipo",
                source="investchosun.com",
                raw_snippet="네이버파이낸셜의 상장 전략과 HD현대로보 상장 계획을 다룬 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]
        briefing = Briefing(generated_at=datetime(2026, 7, 9, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertNotIn("유사 보도 1건", text)
        self.assertFalse(any({"https://example.com/naver-dunamu", "https://example.com/naver-financial-ipo"}.issubset(urls) for urls in cluster_url_sets))

    def test_nhn_merger_news_and_dart_cluster_as_confirmed_deal(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="NHN, NHN인베스트먼트 흡수합병…지배구조 효율화",
                url="https://example.com/nhn-news",
                source="newspim.com",
                raw_snippet="NHN이 NHN인베스트먼트를 흡수합병한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="NHN - 주요사항보고서(회사합병결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260708000501",
                source="OpenDART",
                raw_snippet="NHN이 NHN인베스트먼트 흡수합병을 결정했다.",
                origin="dart",
                metadata={"companies": ["NHN"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        self.assertEqual(classified[0].stage, "확정 딜/공시")
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertTrue(any({"https://example.com/nhn-news", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260708000501"}.issubset(urls) for urls in cluster_url_sets))

    def test_board_change_without_new_stake_is_not_strategic_investment(self) -> None:
        item = NewsItem(
            title="[더벨][Board Change] 스틱운용·한투PE 대표, 울산GPS·SK엠유 이사회 합류",
            url="https://example.com/board-change",
            source="thebell.co.kr",
            raw_snippet="소수지분 투자자가 이사회에 합류한 보드 변화 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertFalse(is_relevant(item, classified))

    def test_july_10_non_deal_commentary_and_project_win_are_excluded(self) -> None:
        queries = load_queries()
        noise_items = [
            NewsItem(
                title="웨이버스, 전기안전공사 품었다…GeoAI 사업 본궤도",
                url="https://example.com/wavus-project",
                source="news2day.co.kr",
                raw_snippet="웨이버스가 전기안전공사 프로젝트 사업자로 선정됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[김의석의 단상] 공개매수·가상자산·재정준칙, 여당의 3대 입법 과제",
                url="https://example.com/policy-column",
                source="fntimes.com",
                raw_snippet="공개매수와 가상자산 제도 개선을 다룬 칼럼이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[법률상식] M&A 분쟁…'승패는 거래 구조 설계에서 갈린다'",
                url="https://example.com/legal-basics",
                source="lec.co.kr",
                raw_snippet="M&A 분쟁과 계약 구조를 일반적으로 설명하는 법률상식 글이다.",
                origin="naver_news",
            ),
        ]
        for item in noise_items:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), item.title)

    def test_july_10_korbit_acquisition_and_regulatory_articles_cluster_once(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="[금융 HOT 뉴스] 미래에셋그룹, 코빗 인수 완료…가상자산 거래 인프라 확대",
                url="https://example.com/korbit-complete-1",
                source="bizwnews.com",
                raw_snippet="미래에셋그룹이 코빗 인수를 완료했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="코빗 인수 완료한 미래에셋, 디지털자산 사업 본격화",
                url="https://example.com/korbit-complete-2",
                source="shinailbo.co.kr",
                raw_snippet="미래에셋의 코빗 인수와 디지털자산 사업을 다룬 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="공정위, 미래에셋 코빗 인수 승인…전통금융·가상자산 대융합 첫발",
                url="https://example.com/korbit-regulatory",
                source="segyebiz.com",
                raw_snippet="공정위가 미래에셋컨설팅의 코빗 기업결합을 승인했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="미래에셋 ‘코빗’ 인수 승인…‘금가분리’ 깬 공정위",
                url="https://example.com/korbit-approval",
                source="khan.co.kr",
                raw_snippet="미래에셋의 코빗 인수 승인과 금융권 가상자산 진출을 다룬 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertEqual({issue_debug(item)["key"] for item in classified}, {"alias:미래에셋코빗|acquisition"})
        self.assertTrue(any({item.url for item in news}.issubset(urls) for urls in cluster_url_sets))

    def test_july_10_nh_choice_and_startup_funding_variants_cluster(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="NH투자증권, 인도 초이스증권 전략적 투자...글로벌 사업 거점 확대",
                url="https://example.com/nh-choice-1",
                source="pinpointnews.co.kr",
                raw_snippet="NH투자증권이 인도 초이스증권에 전략적 지분 투자를 했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="NH투증, 인도 증권사 지분 투자",
                url="https://example.com/nh-choice-2",
                source="fnnews.com",
                raw_snippet="NH투자증권이 인도 Choice 증권사 지분에 투자했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="스펙트라인텔, 카카오벤처스 시드 투자 유치",
                url="https://example.com/spectra-1",
                source="datanet.co.kr",
                raw_snippet="스펙트라인텔이 카카오벤처스로부터 시드 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="스펙트라인텔, 카카오벤처스서 시드 투자 유치",
                url="https://example.com/spectra-2",
                source="edaily.co.kr",
                raw_snippet="스펙트라인텔의 시드 투자 유치 소식이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="‘급여 선지급’ 리프트, 시드 투자 유치…베트남 금융 사각지대 깬다",
                url="https://example.com/lift-1",
                source="dt.co.kr",
                raw_snippet="리프트가 존스앤로켓 등으로부터 시드 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="월급날 전에도 급여 즉시 인출…리프트 베트남, 시드투자 유치",
                url="https://example.com/lift-2",
                source="mt.co.kr",
                raw_snippet="리프트 베트남의 시드 투자 유치 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        clusters = cluster_items(classified)
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in clusters]

        self.assertTrue(any({"https://example.com/nh-choice-1", "https://example.com/nh-choice-2"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/spectra-1", "https://example.com/spectra-2"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/lift-1", "https://example.com/lift-2"}.issubset(urls) for urls in cluster_url_sets))

    def test_governance_fuzzy_cluster_does_not_merge_different_companies(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="니어스랩, 지배구조 리스크⋯자금조달 우려",
                url="https://example.com/nearthlab",
                source="inews24.com",
                raw_snippet="니어스랩의 지분율과 한국거래소 심사 리스크를 다룬 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="경영권 분쟁 재점화?...신동국 지분 확대에 한미약품그룹 또 술렁",
                url="https://example.com/hanmi",
                source="ebn.co.kr",
                raw_snippet="한미약품그룹에서 신동국 회장의 지분 확대와 경영권 분쟁 가능성이 부각됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="거래재개냐 지배구조 개편이냐…엔지켐 주총 앞두고 내홍 격화",
                url="https://example.com/engichem",
                source="ebn.co.kr",
                raw_snippet="엔지켐생명과학의 주총과 지배구조 개편 논란을 다룬 기사다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertFalse(any({"https://example.com/nearthlab", "https://example.com/hanmi"}.issubset(urls) for urls in cluster_url_sets))
        self.assertFalse(any({"https://example.com/nearthlab", "https://example.com/engichem"}.issubset(urls) for urls in cluster_url_sets))

    def test_july_14_kolon_sale_is_one_ongoing_issue(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="코오롱인더, 기능·이미지 소재 매각 추진…IMM PE와 MOU",
                url="https://example.com/kolon-1",
                source="srtimes.kr",
                raw_snippet="코오롱인더스트리가 IMM PE와 소재 사업 매각을 위한 양해각서를 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="코오롱인더, IMM PE에 디스플레이·PCB 소재 사업 매각 추진",
                url="https://example.com/kolon-2",
                source="g-enews.com",
                raw_snippet="코오롱인더스트리는 다른 계열사 흡수합병 이후 IMM PE와 매각 MOU를 맺었다.",
                origin="naver_news",
            ),
            NewsItem(
                title="IMM PE, 코오롱인더 반도체 소재 부문 품는다…MOU 체결",
                url="https://example.com/kolon-3",
                source="etoday.co.kr",
                raw_snippet="IMM PE와 코오롱인더스트리가 반도체 소재 부문 매각 협상을 시작했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        clusters = cluster_items(classified)
        briefing = Briefing(
            generated_at=datetime(2026, 7, 14, 8, tzinfo=timezone.utc),
            items=classified,
            top_items=classified,
        )
        text = render_telegram(briefing)

        self.assertTrue(all(item.stage == "진행 중 딜/매각설" for item in classified))
        self.assertEqual(len(clusters), 1)
        self.assertEqual(text.count("유사 보도 2건"), 1)
        self.assertIn("M&amp;A 브리핑 · 2026.07.14 17:00 기준", text)
        self.assertNotIn("관련 기사", text)
        self.assertNotIn("<b>[진행 중 딜/매각설]</b>", text)

    def test_july_14_startup_funding_rounds_cluster_by_company(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="스카이인텔리전스, 추가 투자 유치…피지컬 AI 사업 속도",
                url="https://example.com/sky-1",
                source="epnc.co.kr",
                raw_snippet="스카이인텔리전스가 오라클-벡터 지역혁신벤처펀드에서 후속 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="피지컬 AI 데이터 기업가치 1,000억…스카이인텔리전스, 추가 투자 유치",
                url="https://example.com/sky-2",
                source="venturesquare.net",
                raw_snippet="스카이인텔리전스가 벤처펀드의 추가 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="AI 다음은 데이터…스카이인텔리전스, 몸값 1000억으로 후속 투자 유치",
                url="https://example.com/sky-3",
                source="fnnews.com",
                raw_snippet="위업기술투자 등 벤처투자사가 스카이인텔리전스 후속 투자에 참여했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="아크젠바이오, 100억 규모 시리즈A 투자 유치",
                url="https://example.com/arcgen-1",
                source="docdocdoc.co.kr",
                raw_snippet="아크젠바이오가 시리즈A 100억원 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="아크젠바이오, 시리즈A 100억원 투자 유치…면역항암제 개발",
                url="https://example.com/arcgen-2",
                source="kpanews.co.kr",
                raw_snippet="아크젠바이오가 시리즈A 투자금 100억원을 확보했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="'클래식 K뷰티' 모크레스, 프리A 투자유치…해외 공략 본격",
                url="https://example.com/fraun-1",
                source="mt.co.kr",
                raw_snippet="모크레스 운영사 프라운이 프리A 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="K-뷰티 스타트업 프라운, Pre-A 투자 유치…모크레스 키운다",
                url="https://example.com/fraun-2",
                source="cstimes.com",
                raw_snippet="프라운이 모크레스 사업 확대를 위한 프리A 투자를 유치했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        clusters = cluster_items(classified)
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in clusters]

        self.assertTrue(all(item.stage == "VC/스타트업 투자" for item in classified))
        self.assertTrue(all(item.sector != "스타트업/VC" for item in classified))
        self.assertTrue(any({"https://example.com/sky-1", "https://example.com/sky-2", "https://example.com/sky-3"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/arcgen-1", "https://example.com/arcgen-2"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/fraun-1", "https://example.com/fraun-2"}.issubset(urls) for urls in cluster_url_sets))

    def test_july_14_non_deal_articles_are_excluded(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="GS글로벌, BYD 상용차 사업 조직 재편…전기버스 재도전 통할까",
                url="https://example.com/byd-reorg",
                source="ebn.co.kr",
                raw_snippet="GS글로벌이 판매 조직을 재편하고 BYD코리아 사업을 확대한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="'상장 삼수생' 레메디, 상장 첫날 공모가 상회",
                url="https://example.com/remedi-ipo",
                source="wowtv.co.kr",
                raw_snippet="레메디 주가와 공모주 보호예수 물량을 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title='노동부 "호남 반도체, 교섭 대상 아냐"…삼성전자 노조 주장 반박',
                url="https://example.com/labor",
                source="4th.kr",
                raw_snippet="노동부가 삼성전자 노조의 교섭 대상 주장과 투자 계획을 반박했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="상속받은 빌딩, 가족 갈등의 씨앗 되는 이유",
                url="https://example.com/inheritance-building",
                source="hankyung.com",
                raw_snippet="개인의 상속 부동산 관리와 가족 갈등을 설명하는 자산관리 칼럼이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="지분 투자 하나금융부터 글로벌 동맹 신한·KB까지…가상자산 판 커진다",
                url="https://example.com/investment-roundup",
                source="ceoscoredaily.com",
                raw_snippet="금융지주의 가상자산 시장 진출과 투자 동향을 비교한 해설 기사다.",
                origin="naver_news",
            ),
        ]

        for item in news:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), item.title)

    def test_july_14_regulatory_and_governance_articles_do_not_cross_company_merge(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="JP모간 조솔로 체제 2년, 꾸준한 강자 자리매김",
                url="https://example.com/jpmorgan",
                source="thebell.co.kr",
                raw_snippet="외국계 IB의 기업결합 자문과 네이버-두나무 거래 사례를 다룬 인터뷰다.",
                origin="naver_news",
            ),
            NewsItem(
                title="네이버-두나무 합병 분수령…대주주 적격성 심사",
                url="https://example.com/naver-dunamu",
                source="ceoscoredaily.com",
                raw_snippet="네이버와 두나무 기업결합 및 금융당국 심사를 다룬 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="체시스 오너 지배구조의 모든 길은 MSHC로 통한다",
                url="https://example.com/chesis",
                source="bizwatch.co.kr",
                raw_snippet="체시스 오너 일가의 지분과 지배구조를 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="직급이냐 지분이냐…복잡한 자매 승계 셈법",
                url="https://example.com/sister-succession",
                source="dt.co.kr",
                raw_snippet="다른 기업 오너가의 자매 승계와 지분 구도를 다뤘다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        relevant = [item for item in classified if is_relevant(item.item, item)]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(relevant)]

        self.assertFalse(is_relevant(news[0], classified[0]))
        self.assertFalse(any({"https://example.com/jpmorgan", "https://example.com/naver-dunamu"}.issubset(urls) for urls in cluster_url_sets))
        self.assertFalse(any({"https://example.com/chesis", "https://example.com/sister-succession"}.issubset(urls) for urls in cluster_url_sets))

    def test_july_14_yebyeol_preferred_bidder_is_still_ongoing(self) -> None:
        item = NewsItem(
            title="예별손보 우선협상대상자에 OK금융 선정…연내 매각 속도",
            url="https://example.com/yebyeol-ok",
            source="thepublic.kr",
            raw_snippet="예금보험공사가 OK금융을 예별손보 매각 우선협상대상자로 선정했다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_july_14_valid_publish_time_wins_over_old_url_date(self) -> None:
        cutoff = datetime(2026, 7, 11, 0, tzinfo=timezone.utc)
        stale = NewsItem(
            title="패밀리오피스 종착점은 승계",
            url="https://magazine.hankyung.com/money/article/202606185388c",
            source="magazine.hankyung.com",
            published_at=datetime(2026, 7, 13, 0, tzinfo=timezone.utc),
            origin="naver_news",
        )
        undated_direct = NewsItem(
            title="스타트업 투자유치",
            url="https://www.venturesquare.net/1098169/",
            source="venturesquare.net",
            published_at=None,
            origin="direct_source",
        )

        self.assertTrue(_is_recent_item(stale, cutoff))
        self.assertFalse(_is_recent_item(undated_direct, cutoff))

    def test_july_14_cluster_prefers_straight_wire_report_over_question_headline(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="MBK, 넥스플렉스 매각 본입찰 연기…홈플러스 회생 폐지와 관련?",
                url="https://example.com/sensational",
                source="newsfc.co.kr",
                raw_snippet="MBK가 넥스플렉스 매각 본입찰 일정을 연기했다.",
                origin="naver_news",
                metadata={"companies": ["MBK", "넥스플렉스"]},
            ),
            NewsItem(
                title='넥스플렉스 매각 본입찰 연기…MBK "정상 진행, 홈플러스 무관"',
                url="https://example.com/wire",
                source="yna.co.kr",
                raw_snippet="MBK는 넥스플렉스 매각 절차가 정상 진행 중이라고 밝혔다.",
                origin="naver_news",
                metadata={"companies": ["MBK", "넥스플렉스"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        clusters = cluster_items(classified)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].representative.item.source, "yna.co.kr")

    def test_july_14_followup_and_existing_holder_articles_are_not_new_deals(self) -> None:
        queries = load_queries()
        followups = [
            NewsItem(
                title="한화생명, 애큐온 인수로 몸집 키우는데…주주환원은 흐릿",
                url="https://example.com/acuon-followup",
                source="1conomynews.co.kr",
                raw_snippet="한화생명의 애큐온캐피탈 인수 이후 재무와 주주환원 과제를 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="홈플러스, 일반 파산 아닌 견련파산 밟나…알짜 점포 향방은",
                url="https://example.com/homeplus-followup",
                source="biz.chosun.com",
                raw_snippet="홈플러스 매각과 영업양수 가능성이 줄어든 가운데 회생 절차를 분석했다.",
                origin="naver_news",
            ),
        ]
        classified_followups = [classify_item(item, queries) for item in followups]
        for classified in classified_followups:
            self.assertFalse(is_relevant(classified.item, classified), classified.item.title)

        bistos = NewsItem(
            title="비스토스 살리기 나선 씨유메디칼…자금조달 대신 주가 방어 총력전",
            url="https://example.com/bistos",
            source="edaily.co.kr",
            raw_snippet="씨유메디칼의 과거 지분 인수 이후 비스토스 주가 방어 전략을 다뤘다.",
            origin="naver_news",
        )
        classified_bistos = classify_item(bistos, queries)
        self.assertFalse(is_relevant(bistos, classified_bistos))

        humasis = NewsItem(
            title="휴마시스, 최대주주 인콘 지분 확대…자사주 소각",
            url="https://example.com/humasis",
            source="kbsm.net",
            raw_snippet="기존 최대주주 인콘이 장내 매수로 휴마시스 지분을 확대했다.",
            origin="naver_news",
        )
        classified_humasis = classify_item(humasis, queries)
        self.assertEqual(classified_humasis.stage, "지배구조/승계")
        self.assertTrue(is_relevant(humasis, classified_humasis))

    def test_july_15_non_ma_capital_market_and_strategy_articles_are_excluded(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="법무법인 세종, SK하이닉스 ADR 상장 법률자문 수행",
                url="https://example.com/sk-adr",
                source="lawissue.co.kr",
                raw_snippet="세종은 ADR 상장 거래를 자문했으며 다수의 M&A와 공시 자문 경험을 보유했다.",
                origin="naver_news",
            ),
            NewsItem(
                title='"주가조작 처벌, 투자자 피해 총액 반영해야"',
                url="https://example.com/market-abuse",
                source="seoulfn.com",
                raw_snippet="불공정거래와 부당이득 산정, 기업결합 제도에 관한 토론회다.",
                origin="naver_news",
            ),
            NewsItem(
                title='AI 영토 확장 이면의 병목…"진짜 가치는 전기 권리"',
                url="https://example.com/ai-power",
                source="g-enews.com",
                raw_snippet="데이터센터 M&A와 투자 시장을 배경으로 전력 인프라 가치를 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="테보젠 바이오, 매출 겨냥 M&A·AI 총공세",
                url="https://example.com/tevogen-strategy",
                source="tokenpost.kr",
                raw_snippet="구체적인 인수 대상 없이 향후 M&A 전략과 사업 계획을 소개했다.",
                origin="naver_news",
            ),
        ]

        for item in news:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), item.title)

    def test_july_15_distress_news_requires_an_active_sale_process(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="운영자금 바닥난 홈플러스, 대형마트 임시 휴업",
                url="https://example.com/homeplus-shutdown",
                source="sportsseoul.com",
                raw_snippet="과거 매각과 영업양수도 논의 이후 운영자금과 임금 문제가 커졌다.",
                origin="naver_news",
            ),
            NewsItem(
                title="파산 유력 홈플러스…임금·협력사 납품대금 처리는",
                url="https://example.com/homeplus-bankruptcy",
                source="viva100.com",
                raw_snippet="홈플러스 매각 가능성과 파산관재인 절차를 설명했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="중앙미디어그룹, 기업회생 자문사 삼정KPMG 선정",
                url="https://example.com/joongang-restructuring",
                source="biz.chosun.com",
                raw_snippet="기업회생 가능성과 재무구조를 검토하는 자문 절차다.",
                origin="naver_news",
            ),
            NewsItem(
                title="아이앤나, 기업회생 신청 후 공개 M&A 추진",
                url="https://example.com/iandna-sale",
                source="biz.chosun.com",
                raw_snippet="아이앤나가 회생계획 인가 전 공개매각 절차와 인수자 모집을 시작했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]

        self.assertFalse(is_relevant(news[0], classified[0]))
        self.assertFalse(is_relevant(news[1], classified[1]))
        self.assertFalse(is_relevant(news[2], classified[2]))
        self.assertTrue(is_relevant(news[3], classified[3]))
        self.assertEqual(classified[3].stage, "진행 중 딜/매각설")

    def test_july_15_event_keys_merge_status_source_and_title_variants(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="롯데렌탈, 텍사스퍼시픽그룹 인수 추진으로 성장 시너지 기대",
                url="https://example.com/lotte-tpg-analysis",
                source="tokenpost.kr",
                raw_snippet="TPG의 롯데렌탈 인수 절차와 향후 시너지를 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="롯데렌탈 매각가 낮춘 롯데그룹…TPG 거래 마무리 속도",
                url="https://example.com/lotte-tpg-process",
                source="fieldnews.kr",
                raw_snippet="텍사스퍼시픽그룹과 롯데렌탈 매각 협상이 진행 중이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[불붙는 KAI 인수전] 한화·현대차·LIG 3사 러브콜",
                url="https://example.com/kai-1",
                source="ajunews.com",
                raw_snippet="한국항공우주산업 KAI 인수전 후보군을 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="[불붙는 KAI 인수전] 비싸진 몸값에 분할 매각안 부상",
                url="https://example.com/kai-2",
                source="ajunews.com",
                raw_snippet="KAI 매각과 인수 후보, 거래 구조를 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="알루텍, 케이피티유 공개매수 추진",
                url="https://example.com/kptu-news",
                source="sedaily.com",
                raw_snippet="알루텍이 케이피티유 잔여 지분 공개매수에 나섰다.",
                origin="naver_news",
            ),
            NewsItem(
                title="케이피티유 - 공개매수신고서",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260715000001",
                source="OpenDART",
                raw_snippet="공개매수신고서",
                origin="dart",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        cluster_url_sets = [{item.item.url for item in cluster.items} for cluster in cluster_items(classified)]

        self.assertTrue(any({"https://example.com/lotte-tpg-analysis", "https://example.com/lotte-tpg-process"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/kai-1", "https://example.com/kai-2"}.issubset(urls) for urls in cluster_url_sets))
        self.assertTrue(any({"https://example.com/kptu-news", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260715000001"}.issubset(urls) for urls in cluster_url_sets))

    def test_july_15_vc_section_requires_real_korean_funding(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="獨 방산 스타트업 헬싱, 18억달러 규모 투자유치",
                url="https://example.com/helsing",
                source="hankyung.com",
                raw_snippet="독일 방산 스타트업 헬싱이 해외 투자자로부터 신규 투자를 유치했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="김 시장, 현안 해결·투자 유치 광폭 행보",
                url="https://example.com/mayor",
                source="ujeil.com",
                raw_snippet="울산시장이 기업과 시내버스 현안을 논의했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한국산 HBM 없이도 中 스타트업, 14나노 AI칩 공개",
                url="https://example.com/china-chip",
                source="newsis.com",
                raw_snippet="중국 스타트업이 신제품과 기술을 공개했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="알고릭스, 카카오벤처스서 프리시드 투자 유치",
                url="https://example.com/algorix",
                source="edaily.co.kr",
                raw_snippet="국내 AI 스타트업 알고릭스가 카카오벤처스의 프리시드 투자를 유치했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]

        self.assertFalse(is_relevant(news[0], classified[0]))
        self.assertFalse(is_relevant(news[1], classified[1]))
        self.assertFalse(is_relevant(news[2], classified[2]))
        self.assertTrue(is_relevant(news[3], classified[3]))
        self.assertEqual(classified[3].stage, "VC/스타트업 투자")

    def test_july_15_telegram_uses_one_ma_transaction_section_with_inline_status(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="디앤티 다시 M&A 시장 나왔다…20일 예비입찰",
                url="https://example.com/dnt",
                source="dealsite.co.kr",
                raw_snippet="디앤티 매각 예비입찰을 진행한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="알루텍, 케이피티유 공개매수 추진",
                url="https://example.com/kptu",
                source="sedaily.com",
                raw_snippet="알루텍이 케이피티유 지분 공개매수에 나섰다.",
                origin="naver_news",
            ),
            NewsItem(
                title="롯데렌탈, TPG 인수 추진",
                url="https://example.com/lotte",
                source="thebell.co.kr",
                raw_snippet="글로벌 사모펀드 TPG가 국내 롯데렌탈 인수를 추진한다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 15, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertEqual(text.count("<b>[M&amp;A·기업재편]</b>"), 1)
        self.assertEqual(text.count("<b>[M&amp;A·기업재편]</b>"), 1)
        self.assertNotIn("<b>[진행 중 딜/매각설]</b>", text)
        self.assertNotIn("<b>[확정 딜/공시]</b>", text)
        self.assertIn("예비입찰", text)
        self.assertIn("롯데렌탈, TPG 인수 추진", text)

    def test_july_15_naver_dunamu_investment_is_not_automatically_regulatory(self) -> None:
        item = NewsItem(
            title="두나무 품는 네이버, 美 스테이블코인 결제사에도 베팅",
            url="https://example.com/naver-us-investment",
            source="newsis.com",
            raw_snippet="네이버가 두나무 편입과 별개로 미국 결제사에 전략적 지분 투자를 단행했다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertNotEqual(classified.stage, "공정위/규제")

    def test_july_15_acquisition_financing_stays_with_ma_transaction(self) -> None:
        item = NewsItem(
            title="센트로이드, 애큐온 인수 절반 책임진다…5000억 조달 추진",
            url="https://example.com/acuon-financing",
            source="sedaily.com",
            raw_snippet="센트로이드가 애큐온 인수자금 조달과 인수금융 구성을 추진한다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(display_section(classified), "M&A · 국내 거래")
        self.assertTrue(is_relevant(item, classified))

    def test_july_15_market_level_investment_commentary_is_not_strategic_investment(self) -> None:
        item = NewsItem(
            title="AI 창업 쏟아지는데…투자금 87%는 초대형 기업이 꿀꺽",
            url="https://example.com/ai-funding-market",
            source="newsroad.co.kr",
            raw_snippet="피치북 통계를 바탕으로 글로벌 투자 시장의 자금 흐름과 전략적 투자 동향을 분석했다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertFalse(is_relevant(item, classified))

    def test_july_15_news_cluster_absorbs_related_dart_filing(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="알루텍, 케이피티유 공개매수 추진",
                url="https://example.com/kptu-story",
                source="sedaily.com",
                raw_snippet="알루텍이 케이피티유 잔여 지분 공개매수에 나섰다.",
                origin="naver_news",
            ),
            NewsItem(
                title="케이피티유 - 공개매수신고서",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260715000001",
                source="OpenDART",
                raw_snippet="공개매수신고서",
                origin="dart",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 7, 15, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertIn("<b>[M&amp;A·기업재편]</b>", text)
        self.assertIn("관련 공시 1건", text)
        self.assertIn("공시: 공개매수 신고", text)
        self.assertNotIn("<b>[공시 확인 필요]</b>", text)

    def test_july_15_target_company_drives_sector_classification(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="KAI 인수전, 한화·현대차·LIG 후보 부상",
                url="https://example.com/kai-sector",
                source="ajunews.com",
                raw_snippet="한국항공우주산업 매각과 방위산업 재편을 분석했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="알루텍, 케이피티유 공개매수 추진",
                url="https://example.com/kptu-sector",
                source="sedaily.com",
                raw_snippet="금융투자업계는 공개매수 가격과 거래 조건을 분석했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]

        self.assertEqual({item.sector for item in classified}, {"제조/산업재"})


if __name__ == "__main__":
    unittest.main()
