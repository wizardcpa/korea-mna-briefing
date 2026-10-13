from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from newsclipper.cli import _resolve_output_dir, _resolve_since_hours
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _date_from_article_url, run_pipeline
from newsclipper.renderers import display_section, render_telegram


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        from unittest.mock import patch
        # Live collection is stubbed below; country enrichment must not contact
        # publishers from these unit tests either.
        fetch = patch("newsclipper.geography_evidence._fetch_article", side_effect=OSError("offline test"))
        fetch.start()
        self.addCleanup(fetch.stop)

    def test_sample_pipeline_outputs_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            briefing, outputs = run_pipeline(mode="sample", out_dir=Path(tmp))
            self.assertGreaterEqual(len(briefing.items), 4)
            self.assertEqual(briefing.top_items, [])
            self.assertTrue(any("companies" in item.item.metadata for item in briefing.items))
            for path in outputs.values():
                self.assertTrue(path.exists())
                self.assertGreater(path.stat().st_size, 0)

    def test_telegram_output_includes_links_for_section_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, outputs = run_pipeline(mode="sample", out_dir=Path(tmp))
            text = outputs["telegram"].read_text(encoding="utf-8")
            self.assertIn("https://example.com/consumer-1", text)
            self.assertNotIn("언론 보도", text)
            self.assertIn('<a href="', text)
            self.assertNotIn("출처 example.com", text)
            self.assertNotIn("[전체 목록]", text)
            self.assertNotIn("briefing.html", text)
            self.assertNotIn("[확인 필요]", text)

    def test_human_outputs_hide_confidence_but_json_keeps_internal_quality_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, outputs = run_pipeline(mode="sample", out_dir=Path(tmp))

            for output_name in ["markdown", "html", "telegram"]:
                text = outputs[output_name].read_text(encoding="utf-8")
                self.assertNotIn("신뢰도", text)
                self.assertNotIn("신뢰도: 확인 필요", text)

            payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
            self.assertTrue(payload["items"])
            self.assertIn("confidence", payload["items"][0])
            self.assertIn("score", payload["items"][0])
            self.assertIn("needs_review", payload["items"][0])

    def test_spac_merger_is_not_regulatory_just_because_of_review_word(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            briefing, _ = run_pipeline(mode="sample", out_dir=Path(tmp))
            target = next(item for item in briefing.items if "스토리캔버스" in item.item.title)
            self.assertEqual(target.stage, "VC/스타트업 투자")

    def test_general_contract_is_not_confirmed_deal(self) -> None:
        item = NewsItem(
            title="미래에셋증권, 싱가포르 증권사와 외국인 통합계좌 계약 체결",
            url="https://example.com/not-ma",
            source="example.com",
            raw_snippet="일반 계좌 서비스 계약 체결 건이다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertNotEqual(classified.stage, "확정 딜/공시")

    def test_failed_deal_is_separate_from_confirmed_deal(self) -> None:
        item = NewsItem(
            title="'매각 불발' 핀텔, 벌점 부담 여전",
            url="https://example.com/failed",
            source="example.com",
            raw_snippet="공시 이후 매각 불발에 따른 후속 영향이 이어지고 있다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertEqual(classified.stage, "딜 무산/후속")
        self.assertLess(classified.score, 65)

    def test_supporting_dart_financial_report_is_not_relevant_even_if_it_mentions_merger(self) -> None:
        queries = load_queries()
        supporting = NewsItem(
            title="로젠 - [첨부정정]분기연결검토보고서(합병 관련)",
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260715000001",
            source="OpenDART",
            raw_snippet="분기연결검토보고서 합병 관련 첨부정정",
            origin="dart",
        )
        substantive = NewsItem(
            title="로젠 - [기재정정]증권신고서(합병)",
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260715000002",
            source="OpenDART",
            raw_snippet="증권신고서 합병",
            origin="dart",
        )

        supporting_classified = classify_item(supporting, queries)
        substantive_classified = classify_item(substantive, queries)

        self.assertFalse(is_relevant(supporting, supporting_classified))
        self.assertTrue(is_relevant(substantive, substantive_classified))

    def test_company_extractor_avoids_long_non_company_phrases(self) -> None:
        item = NewsItem(
            title="고려아연 거버넌스 최상위 수준, 영풍은 운영 논란",
            url="https://example.com/governance",
            source="example.com",
            raw_snippet="공개매수 이후 거버넌스 평가에 대한 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertNotIn("고려아연 거버넌스 최상위 수준", classified.item.metadata.get("companies", []))
        self.assertIn("영풍", classified.item.metadata.get("companies", []))

    def test_obvious_non_ma_noise_is_not_relevant(self) -> None:
        queries = load_queries()
        examples = [
            (
                "컬리 '6월 원더컬리' 열고 최대 63% 할인, 오는 15일까지",
                "컬리가 할인 행사를 진행한다.",
            ),
            (
                "[특징주] 동원개발, 부산도시공사와 2315억 수주 계약에도 약세",
                "수주 계약에도 주가가 약세다.",
            ),
            (
                "재생에너지 허가권 확대 … 통합특별시 에너지 자치 초읽기",
                "재생에너지 허가권 관련 정책 기사다.",
            ),
            (
                "'대왕고래' 부활하나…BP와 손잡고 에너지 안보 재도전",
                "동해 심해가스전 공동 개발 우선협상대상자 선정 기사다.",
            ),
            (
                "구다이글로벌, 구창근 공동대표 선임…상장 준비 속 체제 정비",
                "대표 선임과 상장 준비 관련 기사다.",
            ),
            (
                "이강일 의원, 신용한 충북도지사 인수위원장 맡아",
                "충북도지사 인수위원장 인선 기사다.",
            ),
            (
                "[주요공시] HD현대중공업, 태성, 씨케이솔루션, 미래산업, SK스퀘어",
                "여러 상장사의 장 마감 후 주요공시를 한꺼번에 정리한 기사다.",
            ),
            (
                "[가보니] 맥주 칸에 채워진 보리차…홈플러스도, 익스프레스도 매대 텅",
                "홈플러스 매대 상황과 영업 현장을 둘러본 기사다.",
            ),
            (
                "카카오 준신위 'AI 윤리'로 신뢰 회복 '승부수'",
                "AI 윤리 원칙과 준법 감시 관련 기사다.",
            ),
            (
                "IMA는 달리는데 CEO는 아직…NH투자증권 '투톱' 인선 지연, 왜?",
                "CEO 인선 지연과 조직 운영 관련 기사다.",
            ),
            (
                "가업승계 세제, 혜택보다 무거운 사후관리 부담",
                "가업승계 세제와 사후관리 부담을 설명하는 정책 기사다.",
            ),
            (
                "일본 주총 덮친 행동주의…올해 주주제안 139건",
                "일본 주총과 행동주의 흐름을 다룬 해외 일반 기사다.",
            ),
            (
                "[산업 뉴스브리핑] LG전자, 챗GPT 전용 앱 출시…제품 검색부터 구매까지",
                "LG전자가 챗GPT 전용 앱을 출시했다.",
            ),
        ]
        for title, snippet in examples:
            item = NewsItem(
                title=title,
                url="https://example.com/noise",
                source="example.com",
                raw_snippet=snippet,
                origin="naver_news",
            )
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), title)

    def test_ipo_and_spac_news_stay_relevant(self) -> None:
        queries = load_queries()
        examples = [
            (
                "국내 AI 스타트업 코어AI, 코스닥 상장예비심사 청구",
                "국내 AI 스타트업 코어AI가 IPO를 위한 상장예비심사를 청구했다.",
            ),
            (
                "한빛로보틱스, 하나스팩과 스팩합병 예비심사 통과",
                "스팩 합병을 통한 코스닥 상장 절차가 진행 중이다.",
            ),
        ]
        for title, snippet in examples:
            item = NewsItem(
                title=title,
                url="https://example.com/ipo",
                source="example.com",
                raw_snippet=snippet,
                origin="naver_news",
            )
            classified = classify_item(item, queries)
            self.assertEqual(classified.stage, "VC/스타트업 투자", title)
            self.assertTrue(is_relevant(item, classified), title)

        vague_item = NewsItem(
            title="토종 핀테크 스타트업 페이링크, 공모주 IPO 절차 착수",
            url="https://example.com/ipo-vague",
            source="example.com",
            raw_snippet="국내 핀테크 스타트업 페이링크가 기업공개 절차를 시작했다.",
            origin="naver_news",
        )
        vague_classified = classify_item(vague_item, queries)
        self.assertFalse(is_relevant(vague_item, vague_classified))

    def test_governance_and_succession_get_separate_section(self) -> None:
        item = NewsItem(
            title="후계자보다 성장판 먼저 만들었다…김호연이 설계한 빙그레 미래",
            url="https://example.com/governance",
            source="example.com",
            raw_snippet="오너 승계와 경영전략 관련 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())
        self.assertEqual(classified.stage, "지배구조/승계")
        self.assertTrue(is_relevant(item, classified))

    def test_full_stake_sale_stays_in_ma_section(self) -> None:
        examples = [
            "청호나이스, 칼라일에 지분 전량 매각…1조원대 본계약 체결",
            "칼라일, 청호나이스 1조원에 품었다…오너 일가 지분 전량 인수",
            "PEF 칼라일, 청호나이스 인수계약 체결",
        ]
        for title in examples:
            item = NewsItem(
                title=title,
                url="https://example.com/sale",
                source="example.com",
                raw_snippet="청호나이스 지분 거래 본계약이 체결됐다.",
                origin="naver_news",
            )
            classified = classify_item(item, load_queries())
            self.assertEqual(classified.stage, "확정 딜/공시", title)
            self.assertTrue(is_relevant(item, classified), title)

    def test_archive_output_dir_uses_daily_folder(self) -> None:
        path = _resolve_output_dir("output", "archive")
        self.assertEqual(path.parent.name, "archive")
        self.assertRegex(path.name, r"^\d{4}-\d{2}-\d{2}$")

    def test_auto_since_hours_uses_weekend_rollup_on_monday(self) -> None:
        kst = timezone(timedelta(hours=9))
        monday = datetime(2026, 6, 8, 9, 0, tzinfo=kst)
        tuesday = datetime(2026, 6, 9, 9, 0, tzinfo=kst)
        self.assertEqual(_resolve_since_hours("auto", monday), 72)
        self.assertEqual(_resolve_since_hours("auto", tuesday), 24)

    def test_telegram_clusters_similar_news(self) -> None:
        queries = load_queries()
        items = [
            NewsItem(
                title="KDB생명 매각 본입찰…한투·태광에 생보 3곳까지 참전",
                url="https://example.com/kdb-1",
                source="example.com",
                raw_snippet="KDB생명 매각 본입찰에 복수 원매자가 참여했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="KDB생명 인수전 달아오른다…한투·태광 참전",
                url="https://example.com/kdb-2",
                source="example2.com",
                raw_snippet="KDB생명 인수전이 본격화되며 보험업계 관심이 커지고 있다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in items]
        briefing = Briefing(generated_at=datetime(2026, 6, 8, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        self.assertIn("추가 보도", text)
        self.assertNotIn("후속: example2.com", text)
        self.assertIn("https://example.com/kdb-1", text)
        self.assertIn("https://example.com/kdb-2", text)

    def test_telegram_does_not_cluster_unrelated_due_diligence_news(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="H&Q, 이달 파이브가이즈 본실사 착수…9부 능선 넘었다",
                url="https://example.com/five-guys",
                source="etoday.co.kr",
                raw_snippet="H&Q가 파이브가이즈 거래 본실사에 착수했다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="한투지주 등, KDB생명 실사 돌입…매각 가를 변수는 추가 자본확충",
                url="https://example.com/kdb",
                source="raonnews.com",
                raw_snippet="KDB생명 매각 실사가 진행 중이다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 11, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("파이브가이즈", text)
        self.assertIn("KDB생명", text)
        self.assertNotIn("유사 보도", text)

    def test_top_issue_removes_all_same_issue_from_sections(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="KDB생명 매각 본입찰…한투·태광에 생보 3곳까지 참전",
                url="https://example.com/kdb-1",
                source="example.com",
                raw_snippet="KDB생명 매각 본입찰에 복수 원매자가 참여했다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="한투지주 등, KDB생명 실사 돌입…매각 가를 변수는 추가 자본확충",
                url="https://example.com/kdb-2",
                source="raonnews.com",
                raw_snippet="KDB생명 매각 실사가 진행 중이다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="H&Q, 이달 파이브가이즈 본실사 착수…9부 능선 넘었다",
                url="https://example.com/five-guys",
                source="etoday.co.kr",
                raw_snippet="H&Q가 파이브가이즈 거래 본실사에 착수했다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 11, 9, tzinfo=timezone.utc), items=classified, top_items=[classified[0]])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        section_text = text.split("<b>[국내 M&amp;A]</b>", 1)[1]
        self.assertIn("파이브가이즈", section_text)
        self.assertIn("KDB생명", section_text)

    def test_starbucks_japan_sale_clusters_as_cross_border_not_startup(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="스타벅스, 日 법인 지분 매각 검토… 中 이어 亞 시장 판짜기 대수술",
                url="https://g-enews.com/starbucks-1",
                source="g-enews.com",
                raw_snippet="스타벅스가 일본 법인 지분 매각과 IPO 가능성을 검토하고 있다.",
                origin="naver_news",
            ),
            NewsItem(
                title="日스타벅스 4.8조에 팔리나...中법인 매각 2개월만에 추가 매각 검토",
                url="https://sedaily.com/starbucks-2",
                source="sedaily.com",
                raw_snippet="일본 스타벅스 법인 매각 검토 소식이 전해졌다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        self.assertTrue(all(item.stage == "진행 중 딜/매각설" for item in classified))
        briefing = Briefing(generated_at=datetime(2026, 6, 11, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("<b>[해외 주요 M&amp;A]</b>", text)
        self.assertNotIn("- 해외 |", text)
        self.assertIn("유사 보도 1건", text)
        self.assertNotIn("<b>[스타트업·IPO]</b>", text)

    def test_samsung_element_max_shareholder_articles_do_not_overclaim_no_control(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="삼성전자, 美 엘리먼트 1대 주주 올라…메드테크 상용화 가속",
                url="https://example.com/samsung-1",
                source="donga.com",
                raw_snippet="삼성전자가 엘리먼트 바이오사이언스에 지분 투자해 1대 주주에 올랐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="삼성, 맞춤형 의료사업 키운다 … 美유전자 분석기업 최대주주로",
                url="https://example.com/samsung-2",
                source="mk.co.kr",
                raw_snippet="삼성이 미국 유전자 분석기업 엘리먼트의 최대주주가 됐다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        self.assertTrue(all(item.stage == "전략적 투자" for item in classified))
        self.assertTrue(all(item.control_effect != "non_control" for item in classified))
        self.assertTrue(all(not is_relevant(item.item, item) for item in classified))

    def test_samsung_dna_analysis_articles_cluster_without_company_name(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="삼성, 美 DNA 분석 업체 최대주주로...'멀티오믹스'에 베팅",
                url="https://example.com/samsung-dna",
                source="thebigdata.co.kr",
                raw_snippet="삼성전자가 DNA 분석 업체 투자를 확대했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="삼성전자, 유전체 분석장비 기업 투자 확대",
                url="https://example.com/samsung-genome",
                source="betanews.net",
                raw_snippet="삼성전자가 정밀의료 시장 공략을 위해 추가 투자를 집행했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 12, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 1건", text)
        self.assertEqual(text.count("https://example.com/samsung-"), 2)

    def test_legacy_top_items_appear_once_in_section_lists(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="청호나이스, 칼라일에 지분 전량 매각…1조원대 본계약 체결",
                url="https://example.com/top",
                source="example.com",
                raw_snippet="청호나이스 지분 전량 매각 본계약이 체결됐다.",
                origin="naver_news",
            ),
            NewsItem(
                title="KDB생명 매각 본입찰에 원매자 3곳 참여",
                url="https://example.com/section",
                source="example.com",
                raw_snippet="KDB생명 매각 본입찰에 복수 원매자가 참여했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 8, 9, tzinfo=timezone.utc), items=classified, top_items=[classified[0]])
        text = render_telegram(briefing)
        self.assertEqual(text.count("청호나이스, 칼라일에 지분 전량 매각"), 1)
        self.assertEqual(text.count('href="https://example.com/top"'), 1)
        self.assertIn("KDB생명 매각 본입찰", text)

    def test_cross_border_deals_use_korea_linked_ma_section(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="칼라일, 청호나이스 1조원에 품었다…오너 일가 지분 전량 인수",
                url="https://example.com/carlyle",
                source="example.com",
                raw_snippet="글로벌 사모펀드 칼라일이 청호나이스 지분 전량을 인수하는 계약을 체결했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="DB손보, 美 포테그라 인수 완료",
                url="https://example.com/db",
                source="example.com",
                raw_snippet="DB손해보험이 미국 보험사 포테그라 인수를 완료했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 8, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("<b>[한국 연계 M&amp;A]</b>", text)
        self.assertIn("포테그라", text)
        self.assertTrue(any(item.geography in {"inbound", "outbound", "cross_border"} for item in classified))
        self.assertNotIn("- 크로스보더 |", text)
        self.assertNotIn("<b>[확정 딜/공시]</b>", text)

    def test_overseas_ipo_is_not_startup_vc_briefing_item(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="스페이스X IPO 임박…국내 증권·운용사 수혜 경쟁",
            url="https://example.com/spacex",
            source="example.com",
            raw_snippet="미국 스페이스X IPO를 앞두고 국내 증권·운용사와 투자업계 관심이 커지고 있다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertFalse(is_relevant(item, classified))

    def test_overseas_ai_startup_valuation_news_is_not_relevant(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="베이조스의 프로메테우스, 기업가치 63조원…AI 엔지니어 개발중",
            url="https://example.com/prometheus",
            source="example.com",
            raw_snippet="해외 AI 스타트업 프로메테우스의 기업가치 평가를 다룬 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertFalse(is_relevant(item, classified))

    def test_ad_market_commentary_is_not_strategic_investment(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title='[SMSA] "단순한 광고 아닌 전략적 투자", 글로벌 자본은 왜 F1에 열광하는가',
            url="https://example.com/f1-ad",
            source="isplus.com",
            raw_snippet="글로벌 스포츠 광고시장과 미디어 가치에 대한 해설 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertFalse(is_relevant(item, classified))

    def test_entertainment_story_noise_is_not_governance_news(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="신입사원 강회장, 후계자 승계 둘러싼 갈등 폭발",
            url="https://example.com/drama",
            source="example.com",
            raw_snippet="드라마 줄거리와 다음 회차 예고를 소개하는 기사다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertFalse(is_relevant(item, classified))

    def test_entertainment_company_sale_stays_relevant(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="콘텐츠 제작사 한빛스튜디오, 경영권 매각 추진",
            url="https://example.com/studio-sale",
            source="example.com",
            raw_snippet="드라마 제작사 한빛스튜디오의 경영권 매각 절차가 진행 중이다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_strategic_minority_investment_stays_visible(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="삼성전자, 美 엘리먼트 바이오사이언스社 1대 주주 지위 확보",
            url="https://news.samsung.com/kr/element",
            source="news.samsung.com",
            raw_snippet="전략적 투자자로 참여해 1대 주주 지위를 확보했다. 시리즈 E 투자에 참여해 추가 지분 투자를 집행했다. 경영권 변동은 없을 전망이다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertEqual(classified.stage, "전략적 투자")
        self.assertTrue(is_relevant(item, classified))
        briefing = Briefing(generated_at=datetime(2026, 6, 10, 9, tzinfo=timezone.utc), items=[classified], top_items=[])
        text = render_telegram(briefing)
        self.assertIn("<b>[지분투자]</b>", text)
        self.assertIn("1대 주주 지위 확보", text)
        self.assertNotIn("비경영권", text)

    def test_domestic_pre_ipo_without_global_fund_stays_startup_section(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="범한메카텍, 1600억원 프리IPO 성공…국내 대표 에너지기업 도약",
            url="https://example.com/preipo",
            source="example.com",
            raw_snippet="국내 기업 범한메카텍이 프리IPO 투자유치를 완료했다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        briefing = Briefing(generated_at=datetime(2026, 6, 8, 9, tzinfo=timezone.utc), items=[classified], top_items=[])
        text = render_telegram(briefing)
        self.assertIn("<b>[스타트업·IPO]</b>", text)
        self.assertNotIn("<b>[한국 연계 크로스보더]</b>", text)
        self.assertNotIn("<b>[해외 주요 딜]</b>", text)

    def test_cross_border_background_in_snippet_does_not_move_section(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="[더벨]더에이치벤처, VC 도전장…CPA 출신 전만준 대표 이끈다",
            url="https://example.com/vc",
            source="example.com",
            raw_snippet="대표는 베트남 소재 기업의 인수합병과 한국 기업의 베트남 신규 진출을 자문한 이력이 있다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        briefing = Briefing(generated_at=datetime(2026, 6, 8, 9, tzinfo=timezone.utc), items=[classified], top_items=[])
        text = render_telegram(briefing)
        self.assertNotIn("<b>[한국 연계 크로스보더]</b>", text)
        self.assertNotIn("<b>[해외 주요 딜]</b>", text)

    def test_generic_succession_editorials_are_not_relevant(self) -> None:
        queries = load_queries()
        item = NewsItem(
            title="[사설] 중소기업 승계, '가업' 넘어 '기업'으로 가야한다",
            url="https://example.com/editorial",
            source="example.com",
            raw_snippet="일본 사례와 승계 제도 개선 필요성을 다룬 사설이다.",
            origin="naver_news",
        )
        classified = classify_item(item, queries)
        self.assertFalse(is_relevant(item, classified))

    def test_unrelated_governance_articles_are_not_clustered_by_generic_succession_terms(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="빙그레, 오너 2세 중심 지배구조 개편 속도",
                url="https://example.com/binggrae",
                source="example.com",
                raw_snippet="빙그레 경영권 승계와 지배구조 개편 흐름을 다뤘다.",
                origin="naver_news",
            ),
            NewsItem(
                title="퍼시스그룹, 일룸홀딩스 중심 승계 구도 주목",
                url="https://example.com/fursys",
                source="example2.com",
                raw_snippet="퍼시스그룹 지배구조와 오너 2세 승계 구도를 분석했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 8, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertNotIn("유사 보도", text)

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

    def test_top_items_do_not_get_dominated_by_regulatory_news(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="공정위, A사 B사 기업결합 조건부 승인",
                url="https://example.com/reg-1",
                source="example.com",
                raw_snippet="공정위가 A사와 B사의 기업결합을 조건부 승인했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="공정위, C사 D사 인수 기업결합 심사 착수",
                url="https://example.com/reg-2",
                source="example.com",
                raw_snippet="공정위가 C사의 D사 인수 관련 기업결합 심사에 착수했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한빛산업, 한빛로지스 지분 전량 인수 계약 체결",
                url="https://example.com/deal",
                source="example.com",
                raw_snippet="한빛산업이 한빛로지스 지분 전량 인수 계약을 체결했다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="삼성전자, 美 엘리먼트 바이오사이언스社 1대 주주 지위 확보",
                url="https://example.com/strategic",
                source="example.com",
                raw_snippet="전략적 투자자로 참여해 시리즈 E 추가 지분 투자를 집행했다. 경영권 변동은 없을 전망이다.",
                origin="naver_news",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            from unittest.mock import patch

            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, _ = run_pipeline(mode="live", out_dir=Path(tmp), since_hours=24)
        self.assertEqual(briefing.top_items, [])
        self.assertIn(
            "한빛산업, 한빛로지스 지분 전량 인수 계약 체결",
            [item.item.title for item in briefing.items],
        )

    def test_top_items_are_all_transactions_when_three_deals_exist(self) -> None:
        news = [
            NewsItem(
                title="세진산업, 미래로지스 매각 예비입찰 실시",
                url="https://example.com/deal-a",
                source="example.com",
                raw_snippet="세진산업이 미래로지스 매각 예비입찰을 진행한다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="한빛그룹, 온누리테크 지분 전량 인수 계약 체결",
                url="https://example.com/deal-b",
                source="example.com",
                raw_snippet="한빛그룹이 온누리테크 지분 전량을 인수한다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="동해PE, 새봄식품 매각 본입찰 실시",
                url="https://example.com/deal-c",
                source="example.com",
                raw_snippet="새봄식품 매각 본입찰에 동해PE가 참여했다.",
                origin="naver_news",
                metadata={"geography": "domestic"},
            ),
            NewsItem(
                title="대명전자, 로봇 스타트업에 전략적 지분 투자",
                url="https://example.com/strategic-extra",
                source="example.com",
                raw_snippet="경영권 변동 없는 소수지분 투자다.",
                origin="naver_news",
            ),
            NewsItem(
                title="새싹AI, 시리즈A 100억원 투자 유치",
                url="https://example.com/vc-extra",
                source="example.com",
                raw_snippet="국내 스타트업 새싹AI가 벤처캐피탈로부터 시리즈A 투자를 유치했다.",
                origin="naver_news",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            from unittest.mock import patch

            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, _ = run_pipeline(mode="live", out_dir=Path(tmp), since_hours=24)

        self.assertEqual(briefing.top_items, [])
        self.assertEqual(sum(display_section(item).startswith("M&A · ") for item in briefing.items), 3)
        self.assertTrue(any(item.event_type == "startup_funding" for item in briefing.items))

    def test_deal_regulation_and_governance_use_separate_public_sections(self) -> None:
        queries = load_queries()
        items = [
            NewsItem(
                title="공정위, 한빛산업-미래로지스 기업결합 심사 착수",
                url="https://example.com/regulatory",
                source="example.com",
                raw_snippet="공정위가 양사의 기업결합 심사를 시작했다.",
                origin="naver_news",
                metadata={
                    "companies": ["한빛산업", "미래로지스"],
                    "geography": "domestic",
                },
            ),
            NewsItem(
                title="빙그레, 오너 2세에 지분 10% 증여…승계 구도 재편",
                url="https://example.com/governance",
                source="example.com",
                raw_snippet="빙그레 최대주주가 오너 2세에게 지분 10%를 증여했다.",
                origin="naver_news",
                metadata={"companies": ["빙그레"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in items]
        briefing = Briefing(generated_at=datetime(2026, 7, 20, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertEqual(text.count("<b>[지배구조·상속·승계]</b>"), 1)
        self.assertEqual(text.count("<b>[국내 M&amp;A]</b>"), 1)
        self.assertNotIn("<b>[공정위/규제]</b>", text)
        self.assertNotIn("<b>[지배구조/승계]</b>", text)
        self.assertIn('기업결합 심사 착수', text)
        self.assertIn('지분 10% 증여', text)

    def test_regulatory_governance_section_keeps_all_current_actions(self) -> None:
        queries = load_queries()
        actions = [
            ("가온그룹", "장남 김가온", 5),
            ("나래그룹", "차녀 이나래", 7),
            ("다온그룹", "조카 박다온", 3),
            ("라온그룹", "장녀 최라온", 9),
            ("마루그룹", "차남 정마루", 4),
        ]
        items = [
            NewsItem(
                title=f"{company}, {heir}에 지분 {ratio}% 증여",
                url=f"https://example.com/governance-{index}",
                source="example.com",
                raw_snippet=(
                    f"{company} 최대주주가 {heir}에게 지분 {ratio}%를 증여했다."
                ),
                origin="naver_news",
                metadata={"companies": [company]},
            )
            for index, (company, heir, ratio) in enumerate(actions, 1)
        ]
        classified = [classify_item(item, queries) for item in items]
        briefing = Briefing(generated_at=datetime(2026, 7, 20, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertEqual(text.count("https://example.com/governance-"), 5)
        self.assertNotIn("추가 3건", text)

    def test_deal_specific_regulatory_news_is_attached_to_ma_transaction(self) -> None:
        queries = load_queries()
        items = [
            NewsItem(
                title="한빛산업, 미래로지스 지분 전량 인수 계약 체결",
                url="https://example.com/deal-main",
                source="example.com",
                raw_snippet="한빛산업이 미래로지스 지분 전량을 인수한다.",
                origin="naver_news",
                metadata={
                    "companies": ["한빛산업", "미래로지스"],
                    "geography": "domestic",
                },
            ),
            NewsItem(
                title="공정위, 한빛산업의 미래로지스 인수 기업결합 승인",
                url="https://example.com/deal-regulatory",
                source="example2.com",
                raw_snippet="공정위가 한빛산업과 미래로지스의 기업결합을 승인했다.",
                origin="naver_news",
                metadata={"companies": ["한빛산업", "미래로지스"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in items]
        briefing = Briefing(generated_at=datetime(2026, 7, 20, 8, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)

        self.assertEqual(len(cluster_items(classified)), 1)
        self.assertIn("<b>[국내 M&amp;A]</b>", text)
        self.assertNotIn("<b>[지배구조·상속·승계]</b>", text)
        self.assertIn("유사 보도 1건", text)

    def test_generic_mandatory_tender_offer_policy_is_not_a_deal_item(self) -> None:
        item = NewsItem(
            title="의무공개매수제 도입, 자본시장법 개정 필요",
            url="https://example.com/policy",
            source="example.com",
            raw_snippet="일반적인 제도 도입 방향과 입법 과제를 설명했다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertFalse(is_relevant(item, classified))

    def test_article_url_uses_earliest_embedded_publication_date(self) -> None:
        url = "https://example.com/news/2026/07/20/2026070302161916551?ud=20260703120000"

        self.assertEqual(_date_from_article_url(url), date(2026, 7, 3))

    def test_funding_clusters_use_investee_not_mentioned_financial_group(self) -> None:
        queries = load_queries()
        items = [
            NewsItem(
                title="홀리데이로보틱스, 100억원 시리즈A 투자 유치",
                url="https://example.com/holiday",
                source="example.com",
                raw_snippet="한국투자파트너스가 투자자로 참여했다.",
                origin="naver_news",
            ),
            NewsItem(
                title="새싹바이오, 50억원 시리즈A 투자 유치",
                url="https://example.com/sprout",
                source="example.com",
                raw_snippet="한국투자파트너스가 투자자로 참여했다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in items]

        self.assertEqual(len(cluster_items(classified)), 2)

    def test_startup_support_program_is_not_reported_as_completed_funding(self) -> None:
        item = NewsItem(
            title="경기도, 스타트업 투자유치 지원 프로그램 확대",
            url="https://example.com/support",
            source="example.com",
            raw_snippet="유망기업 육성과 투자유치 역량 강화를 위한 업무협약을 체결했다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertFalse(is_relevant(item, classified))

    def test_boston_dynamics_existing_holder_articles_are_one_strategic_issue(self) -> None:
        queries = load_queries()
        items = [
            NewsItem(
                title="정의선, 보스턴다이나믹스에 2000억원 추가 투자",
                url="https://example.com/boston-a",
                source="example.com",
                raw_snippet="현대차그룹 기존 주주의 지분 확대를 위한 추가 투자다.",
                origin="naver_news",
            ),
            NewsItem(
                title="현대차그룹, 보스턴다이나믹스 지분 확대",
                url="https://example.com/boston-b",
                source="example2.com",
                raw_snippet="유상증자 참여를 통해 추가 투자를 집행한다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in items]

        self.assertEqual({item.stage for item in classified}, {"전략적 투자"})
        self.assertEqual(len(cluster_items(classified)), 1)

    def test_primary_dart_transaction_filing_beats_supporting_opinion(self) -> None:
        queries = load_queries()
        items = [
            NewsItem(
                title="가비아 - 공개매수에대한의견표명서",
                url="https://dart.fss.or.kr/opinion",
                source="OpenDART",
                raw_snippet="가비아 공개매수 관련 의견표명서다.",
                origin="dart",
                metadata={"companies": ["가비아"]},
            ),
            NewsItem(
                title="가비아 - 공개매수신고서",
                url="https://dart.fss.or.kr/report",
                source="OpenDART",
                raw_snippet="가비아 공개매수 거래의 본 신고서다.",
                origin="dart",
                metadata={"companies": ["가비아"]},
            ),
        ]
        classified = [classify_item(item, queries) for item in items]
        clusters = cluster_items(classified)

        self.assertEqual(len(clusters), 1)
        self.assertIn("공개매수신고서", clusters[0].representative.item.title)

    def test_telegram_hides_successful_dart_collection_status(self) -> None:
        briefing = Briefing(
            generated_at=datetime(2026, 6, 11, 9, tzinfo=timezone.utc),
            items=[],
            top_items=[],
            source_statuses={"dart": {"status": "ok", "count": 0}},
        )
        text = render_telegram(briefing)
        self.assertNotIn("DART:", text)

    def test_telegram_displays_dart_failure_reason(self) -> None:
        briefing = Briefing(
            generated_at=datetime(2026, 6, 12, 9, tzinfo=timezone.utc),
            items=[],
            top_items=[],
            source_statuses={"dart": {"status": "failed", "error": "OpenDART 010: 등록되지 않은 키입니다."}},
        )
        text = render_telegram(briefing)
        self.assertIn("DART: 조회 실패 / OpenDART 010: 등록되지 않은 키입니다.", text)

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
            from unittest.mock import patch

            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, _ = run_pipeline(mode="live", out_dir=Path(tmp), since_hours=24)

        top_titles = [item.item.title for item in briefing.top_items]
        self.assertNotIn("다른테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)", top_titles)
        text = render_telegram(briefing)
        dart_heading = "<b>[주요 공시]</b>"
        self.assertIn(dart_heading, text)
        self.assertGreater(text.find(dart_heading), text.find("한빛산업, 한빛로지스 매각 추진"))

    def test_ssg_dotcom_fi_stake_articles_cluster_together(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="이마트-신세계, ‘SSG닷컴’ 재무적 투자자 지분 전량 인수",
                url="https://example.com/ssg-1",
                source="donga.com",
                raw_snippet="신세계그룹이 SSG닷컴 FI 지분을 전량 인수한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="신세계그룹, SSG닷컴 FI 지분 전량 인수…이커머스 전략 재편 속도",
                url="https://example.com/ssg-2",
                source="dt.co.kr",
                raw_snippet="신세계그룹과 이마트가 SSG닷컴 재무적 투자자 지분을 사들인다.",
                origin="naver_news",
            ),
            NewsItem(
                title="신세계그룹, 사모펀드 보유 SSG닷컴 지분 전량 인수",
                url="https://example.com/ssg-3",
                source="donga.com",
                raw_snippet="사모펀드가 보유한 SSG닷컴 지분 전량 인수 건이다.",
                origin="naver_news",
            ),
            NewsItem(
                title="신세계·이마트, SSG닷컴 FI 지분 전량 인수…경영 효율화",
                url="https://example.com/ssg-4",
                source="inews24.com",
                raw_snippet="SSG닷컴 FI 지분 전량 인수를 통한 지배력 강화 목적이다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]
        briefing = Briefing(generated_at=datetime(2026, 6, 12, 9, tzinfo=timezone.utc), items=classified, top_items=[])
        text = render_telegram(briefing)
        self.assertIn("유사 보도 3건", text)
        self.assertEqual(text.count("https://example.com/ssg-"), 2)

    def test_minority_investment_taxonomy_splits_strategic_and_vc(self) -> None:
        queries = load_queries()
        examples = [
            (
                NewsItem(
                    title="유한양행, 프로젠에 추가 투자…이전상장 힘 싣는다",
                    url="https://example.com/strategic",
                    source="example.com",
                    raw_snippet="유한양행이 프로젠에 전략적 투자자로 참여해 추가 지분 투자를 집행했다.",
                    origin="naver_news",
                ),
                "전략적 투자",
            ),
            (
                NewsItem(
                    title="삼성벤처투자, 한빛AI 시리즈A 참여",
                    url="https://example.com/cvc",
                    source="example.com",
                    raw_snippet="CVC인 삼성벤처투자가 국내 AI 스타트업 한빛AI의 시리즈A 투자에 참여했다.",
                    origin="naver_news",
                ),
                "VC/스타트업 투자",
            ),
            (
                NewsItem(
                    title="트웰브랩스, 시리즈B 1500억원 투자 유치",
                    url="https://example.com/vc",
                    source="example.com",
                    raw_snippet="국내 AI 스타트업 트웰브랩스가 VC들로부터 시리즈B 투자를 유치했다.",
                    origin="naver_news",
                ),
                "VC/스타트업 투자",
            ),
        ]

        for item, expected_stage in examples:
            classified = classify_item(item, queries)
            self.assertEqual(classified.stage, expected_stage, item.title)
            self.assertTrue(is_relevant(item, classified), item.title)

    def test_startup_and_governance_commentary_noise_is_excluded(self) -> None:
        queries = load_queries()
        noise_items = [
            NewsItem(
                title="중국 기술기업 IPO 뒤엔 보험자금…AI·반도체 투자 확대",
                url="https://example.com/china-ipo",
                source="example.com",
                raw_snippet="중국 보험자금의 기술주 투자 확대를 다룬 해외 시장 해설 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="창업자는 사업만 해라…스타트업 생존 전략",
                url="https://example.com/founder",
                source="example.com",
                raw_snippet="투자유치나 IPO가 아닌 창업자 조언성 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="고려대, 초기창업패키지 주관기관 평가 최우수 기관 선정",
                url="https://example.com/startup-support",
                source="example.com",
                raw_snippet="창업지원 사업 평가 결과를 소개하는 기사다.",
                origin="naver_news",
            ),
            NewsItem(
                title="절세가인, 비상장주식 증여와 가업승계 골든타임",
                url="https://example.com/tax",
                source="example.com",
                raw_snippet="일반 절세 칼럼으로 특정 회사의 경영권 변동은 없다.",
                origin="naver_news",
            ),
        ]

        for item in noise_items:
            classified = classify_item(item, queries)
            self.assertFalse(is_relevant(item, classified), item.title)

    def test_denial_and_control_transfer_are_not_strategic_investment(self) -> None:
        queries = load_queries()
        denial = NewsItem(
            title='젠큐릭스 "매각 추진 없다"…시장 루머 부인',
            url="https://example.com/genecurix",
            source="example.com",
            raw_snippet="회사 측은 매각 추진 보도는 사실무근이라고 밝혔다.",
            origin="naver_news",
        )
        transfer = NewsItem(
            title="베노티앤알, 최대주주 변경 수반 주식양수도 계약 체결",
            url="https://example.com/benotnr-news",
            source="example.com",
            raw_snippet="최대주주변경을수반하는주식양수도계약체결 공시 관련 보도다.",
            origin="naver_news",
        )

        denial_classified = classify_item(denial, queries)
        transfer_classified = classify_item(transfer, queries)

        self.assertEqual(denial_classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(denial_classified.deal_status, "failed")
        self.assertTrue(is_relevant(denial, denial_classified))
        self.assertEqual(transfer_classified.stage, "확정 딜/공시")
        self.assertNotEqual(transfer_classified.stage, "전략적 투자")


if __name__ == "__main__":
    unittest.main()
