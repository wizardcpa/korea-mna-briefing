from __future__ import annotations

import copy
import json
import re
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser

from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _telegram_cluster_lines,
    _transaction_amount,
    render_html,
    render_json,
    render_markdown,
    render_telegram,
)
from newsclipper.senders.telegram import _split_message, _visible_utf16_length


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _visible_text(value: str) -> str:
    parser = _VisibleTextParser()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts)


def _classified(
    title: str,
    url: str,
    source: str,
    *,
    origin: str = "naver_news",
    companies: list[str] | None = None,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source=source,
            raw_snippet=title,
            origin=origin,
            metadata={"companies": companies or []},
        ),
        stage="진행 중 딜/매각설",
        sector="IT/플랫폼",
        confidence="high",
        score=90,
        summary=title,
    )


class TelegramReadabilityTest(unittest.TestCase):
    def test_header_is_one_compact_line_without_internal_counts(self) -> None:
        item = _classified("가비아 공개매수", "https://example.com/main", "매체")
        briefing = Briefing(
            generated_at=datetime(2026, 7, 22, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)
        visible = _visible_text(text)

        self.assertTrue(visible.startswith("M&A 브리핑 · 2026.07.22 17:00 기준\n"))
        self.assertNotIn("관련 기사", visible)
        self.assertNotIn("고유 이슈", visible)
        self.assertNotIn("전체 이슈", visible)
        self.assertNotIn("신규·업데이트", visible)
        self.assertNotIn("섹터:", visible)
        self.assertNotIn("동일 거래", visible)

    def test_ma_geography_is_presented_in_three_public_sections(self) -> None:
        domestic_unknown = _classified(
            "CJ제일제당, 전분당 사업 매각 추진",
            "https://example.com/cj",
            "연합뉴스",
        )
        foreign_unknown = _classified(
            "FIFA, 200억달러 월드컵 운영 자회사 지분 매각 추진",
            "https://example.com/fifa",
            "연합뉴스",
        )
        known_cross_border = _classified(
            "한국 기업, 미국 자회사 매각",
            "https://example.com/cross-border",
            "연합뉴스",
        )
        for item in (domestic_unknown, foreign_unknown, known_cross_border):
            item.event_type = "mna"
            item.story_role = "transaction"
        known_cross_border.geography = "cross_border"
        supporting_foreign = copy.deepcopy(foreign_unknown)
        supporting_foreign.item.url = "https://second-publisher.test/fifa"
        supporting_foreign.item.source = "Second publisher"
        briefing = Briefing(
            generated_at=datetime(2026, 7, 29, 8, tzinfo=timezone.utc),
            items=[domestic_unknown, foreign_unknown, supporting_foreign, known_cross_border],
            top_items=[],
        )

        text = render_telegram(briefing)

        self.assertEqual(text.count("<b>[국내 M&amp;A]</b>"), 1)
        self.assertEqual(text.count("<b>[한국 연계 M&amp;A]</b>"), 1)
        self.assertEqual(text.count("<b>[해외 주요 M&amp;A]</b>"), 1)
        self.assertNotIn("지역 확인 필요", text)
        self.assertNotIn("해외 거래", text)
        self.assertIn("CJ제일제당", text)
        self.assertIn("미국 자회사", text)
        self.assertIn("FIFA", text)

    def test_primary_title_is_escaped_bold_text_with_separate_source_link(self) -> None:
        item = _classified(
            "맥쿼리 & 가비아, <공개매수> 추진",
            "https://news.example.com/story?a=1&b=2",
            "연합뉴스 <속보>",
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)
        visible = _visible_text(text)

        self.assertIn(
            '1. <b>맥쿼리 &amp; 가비아, &lt;공개매수&gt; 추진</b>',
            text,
        )
        self.assertIn(
            '<a href="https://news.example.com/story?a=1&amp;b=2">'
            "원문 열기 ↗</a>",
            text,
        )
        self.assertNotIn("1. [공개매수]", text)
        self.assertNotIn("언론 보도", visible)
        self.assertNotIn("연합뉴스", visible)
        self.assertNotIn("출처", visible)
        self.assertNotIn("https://news.example.com", visible)

    def test_related_coverage_is_one_compact_line_with_source_links(self) -> None:
        primary = _classified(
            "가비아 공개매수 추진",
            "https://news.example.com/main",
            "연합뉴스",
        )
        alternate = _classified(
            "가비아 공개매수 절차 돌입",
            "https://news.example.com/alternate",
            "한국경제",
        )
        filing = _classified(
            "가비아 - 공개매수신고서",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
            "OpenDART",
            origin="dart",
        )
        cluster = IssueCluster(key="gabia", representative=primary, items=[primary, alternate, filing])

        lines = _telegram_cluster_lines(cluster, idx=1, include_stage=True)
        text = "\n".join(lines)

        self.assertIn("유사 보도 1건", text)
        self.assertIn("관련 공시 1건", text)
        self.assertIn("공시: 공개매수 신고", text)
        self.assertIn("추가 보도", text)
        self.assertNotIn("한국경제", text)
        self.assertIn('href="https://news.example.com/alternate"', text)
        self.assertEqual(sum("유사 보도 1건" in line for line in lines), 1)
        self.assertEqual(sum("관련 공시 1건" in line for line in lines), 1)
        self.assertNotIn("가비아 공개매수 절차 돌입 (한국경제)", text)
        self.assertNotIn("\n  https://", text)
        self.assertNotIn("https://news.example.com", _visible_text(text))

    def test_noisy_related_entities_are_suppressed(self) -> None:
        item = _classified(
            "맥쿼리 공개매수 추진",
            "https://news.example.com/main",
            "연합뉴스",
            companies=["관계자", "금리", "경향", "관련 관계자", "가비아"],
        )
        item.item.metadata["transaction_parties"] = ["맥쿼리", "가비아"]
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)

        self.assertIn("관련 회사: 가비아", text)
        self.assertNotIn("관련 관계자", text)
        self.assertNotIn("관련 금리", text)
        self.assertNotIn("관련 경향", text)

    def test_unsafe_url_is_not_emitted_as_an_anchor(self) -> None:
        item = _classified("가비아 공개매수", "javascript:alert(1)", "의심 출처")
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)
        visible = _visible_text(text)

        self.assertIn("가비아 공개매수", visible)
        self.assertNotIn("언론 보도", visible)
        self.assertNotIn("원문 보기", visible)
        self.assertNotIn("의심 출처", visible)
        self.assertNotIn("<a href=", text)
        self.assertNotIn("javascript:", text)

    def test_known_publisher_name_is_not_rendered(self) -> None:
        item = _classified(
            "가비아 공개매수",
            "https://www.yna.co.kr/view/example",
            "yna.co.kr",
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)
        visible = _visible_text(text)

        self.assertIn(
            '<a href="https://www.yna.co.kr/view/example">원문 열기 ↗</a>',
            text,
        )
        self.assertNotIn("원문 보기", text)
        self.assertNotIn("언론 보도", visible)
        self.assertNotIn("연합뉴스", visible)
        self.assertNotIn("yna.co.kr", visible)

    def test_dart_source_link_preserves_filing_section(self) -> None:
        item = _classified(
            "가비아 - 공개매수신고서",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
            "OpenDART",
            origin="dart",
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)
        visible = _visible_text(text)
        meta_lines = [line for line in visible.splitlines() if line.startswith("- ")]

        self.assertIn(
            '<a href="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1">'
            "원문 열기 ↗</a>",
            text,
        )
        self.assertNotIn("원문 보기", text)
        self.assertFalse(any(line == "- 공시" for line in meta_lines))
        self.assertIn("[주요 공시]", visible)
        self.assertNotIn("OpenDART", visible)

    def test_editorial_badges_do_not_repeat_the_status_badge(self) -> None:
        items = [
            _classified(
                "[Invest]블랙스톤, 퓨트로닉 경영권 인수 계약",
                "https://example.com/invest",
                "인베스트조선",
            ),
            _classified(
                "[단독] 현대운용, 민국저축은행 인수계약금 몰취",
                "https://example.com/exclusive",
                "데일리브리프",
            ),
        ]
        items[0].stage = "확정 딜/공시"
        items[1].stage = "딜 무산/후속"
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=items,
            top_items=[],
        )

        text = render_telegram(briefing)

        self.assertIn('블랙스톤', text)
        self.assertIn('경영권 인수 계약', text)
        self.assertIn('현대운용', text)
        self.assertIn('인수계약금 몰취', text)
        self.assertNotIn("[Invest]", text)
        self.assertNotIn("[단독]", text)
        self.assertNotRegex(text, r"\n{3,}")

    def test_other_only_metadata_line_is_omitted(self) -> None:
        item = _classified("스모트로닉 공시", "https://example.com/filing", "매체")
        item.sector = "기타"
        item.item.metadata["companies"] = []
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)

        self.assertNotIn("\n- 기타\n", text)

    def test_successful_dart_status_is_quiet_but_failure_is_visible(self) -> None:
        item = _classified("가비아 공개매수", "https://example.com/main", "매체")
        successful = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
            source_statuses={"dart": {"status": "ok", "count": 3}},
        )
        failed = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
            source_statuses={"dart": {"status": "failed", "error": "API 오류"}},
        )

        self.assertNotIn("DART: 조회 성공", render_telegram(successful))
        self.assertIn("DART: 조회 실패 / API 오류", render_telegram(failed))

    def test_amount_has_readable_spacing_and_explicit_meaning(self) -> None:
        funding = _classified(
            "AI 스타트업 인피니티, 1500만달러 투자 유치",
            "https://example.com/funding",
            "매체",
        )
        funding.stage = "VC/스타트업 투자"
        funding.sector = "테크/AI/SW"
        valuation = _classified(
            "데이터브릭스, 기업가치 1,880억 달러로 전략적 투자 유치",
            "https://example.com/value",
            "매체",
        )
        valuation.stage = "전략적 투자"
        valuation.sector = "테크/AI/SW"
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[funding, valuation],
            top_items=[],
        )

        text = render_telegram(briefing)

        self.assertIn("1500만달러 투자 유치", text)
        self.assertNotIn("\n- 투자액 1,500만 달러", text)
        self.assertIn("기업가치 1,880억 달러", text)

        mixed = _classified(
            "삼성바이오, 2조7천억에 폴리펩타이드 인수",
            "https://example.com/mixed",
            "파이낸셜뉴스",
        )
        decimal = _classified(
            "삼성바이오, 2.7조에 폴리펩타이드 인수",
            "https://example.com/decimal",
            "연합뉴스",
        )
        mixed.stage = decimal.stage = "확정 딜/공시"

        self.assertEqual(_transaction_amount(mixed), "2조 7,000억 원")
        self.assertEqual(_transaction_amount(decimal), "2조 7,000억 원")

        composite_dollar = _classified(
            "넷플릭스, 인터포지티브 5억8700만 달러에 인수",
            "https://example.com/composite-dollar",
            "매체",
        )
        composite_dollar.stage = "확정 딜/공시"
        self.assertEqual(_transaction_amount(composite_dollar), "5억 8,700만 달러")

    def test_current_title_round_and_ipo_status_outrank_stale_snippet(self) -> None:
        pre_a2 = _classified(
            "그린다, 프리 A2 투자 유치",
            "https://example.com/pre-a2",
            "매체",
        )
        pre_a2.stage = "VC/스타트업 투자"
        pre_a2.item.raw_snippet = "그린다가 과거 시리즈A 투자도 유치했다."
        ipo_pass = _classified(
            "디티에스, 코스닥 상장예심 통과",
            "https://example.com/ipo-pass",
            "매체",
        )
        ipo_pass.stage = "VC/스타트업 투자"

        briefing = Briefing(
            generated_at=datetime(2026, 7, 22, 8, tzinfo=timezone.utc),
            items=[pre_a2, ipo_pass],
            top_items=[],
        )
        text = _visible_text(render_telegram(briefing))

        self.assertIn('그린다', text)
        self.assertIn('프리 A2', text)
        self.assertIn('디티에스', text)
        self.assertIn('상장예심 통과', text)
        self.assertNotIn('- 시리즈 A', text)

    def test_title_specific_deal_status_avoids_overstatement(self) -> None:
        insurance = _classified(
            "한국투자증권, 보험사 인수 밑그림",
            "https://example.com/insurance-plan",
            "매체",
        )
        insurance.stage = "진행 중 딜/매각설"
        insurance.item.raw_snippet = "과거 다른 거래에서 우선협상대상자를 선정했다."
        court_pause = _classified(
            '美 법원 "반독점법 위반 가능성" 파라마운트·워너 합병 급제동',
            "https://example.com/court-pause",
            "매체",
        )
        court_pause.stage = "딜 무산/후속"
        control = _classified(
            "IBK캐피탈-팍스톤, 기업승계 전문펀드 첫 투자처로 씨엠디기술단 낙점",
            "https://example.com/control-fund",
            "매체",
        )
        control.stage = "확정 딜/공시"
        control.item.raw_snippet = "씨엠디기술단 지분 약 70%를 인수했다."

        briefing = Briefing(
            generated_at=datetime(2026, 7, 22, 8, tzinfo=timezone.utc),
            items=[insurance, court_pause, control],
            top_items=[],
        )
        text = _visible_text(render_telegram(briefing))

        self.assertIn('한국투자증권', text)
        self.assertIn('인수 밑그림', text)
        self.assertIn('美 법원', text)
        self.assertIn('합병 급제동', text)
        self.assertIn('IBK캐피탈-팍스톤', text)
        self.assertIn('투자처로', text)
        self.assertNotIn('- 우선협상', text)

    def test_non_telegram_outputs_keep_source_urls(self) -> None:
        url = "https://news.example.com/story?a=1&b=2"
        item = _classified("가비아 공개매수", url, "연합뉴스")
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        self.assertIn(url, render_markdown(briefing))
        self.assertEqual(json.loads(render_json(briefing))["items"][0]["url"], url)
        self.assertIn('href="https://news.example.com/story?a=1&amp;b=2"', render_html(briefing))

    def test_json_separates_articles_events_and_delivery_cards(self) -> None:
        item = _classified(
            "맥쿼리, 가비아 공개매수 추진",
            "https://news.example.com/gabia",
            "연합뉴스",
            companies=["맥쿼리", "가비아"],
        )
        cluster = IssueCluster(key="gabia", representative=item, items=[item])
        briefing = Briefing(
            generated_at=datetime(2026, 7, 24, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[],
        )

        payload = json.loads(render_json(briefing))
        article_ids = {article["article_id"] for article in payload["articles"]}

        self.assertEqual(payload["schema_version"], 2)
        self.assertEqual(payload["items"], payload["articles"])
        self.assertEqual(payload["article_count"], 1)
        self.assertEqual(payload["event_count"], 1)
        self.assertEqual(payload["delivery_card_count"], 0)
        self.assertEqual(payload["delivery_cards"], [])
        self.assertIn(
            payload["events"][0]["representative_article_id"],
            article_ids,
        )
        self.assertTrue(
            set(payload["events"][0]["article_ids"]).issubset(article_ids)
        )

    def test_json_delivery_cards_match_telegram_without_section_cap(self) -> None:
        items = [
            _classified(
                f"매수자{index}, 대상회사{index} 인수 추진",
                f"https://news.example.com/deal-{index}",
                "연합뉴스",
                companies=[f"매수자{index}", f"대상회사{index}"],
            )
            for index in range(20)
        ]
        clusters = [
            IssueCluster(key=f"deal-{index}", representative=item, items=[item])
            for index, item in enumerate(items)
        ]
        briefing = Briefing(
            generated_at=datetime(2026, 7, 24, 8, tzinfo=timezone.utc),
            items=items,
            top_items=[],
            delivery_clusters=clusters,
        )

        payload = json.loads(render_json(briefing))
        telegram = _visible_text(render_telegram(briefing))

        self.assertEqual(payload["eligible_event_count"], 20)
        self.assertEqual(payload["delivery_card_count"], 20)
        self.assertEqual(len(payload["delivery_cards"]), 20)
        self.assertNotIn("분량 제한", telegram)

    def test_splitter_keeps_cards_and_html_links_intact(self) -> None:
        cards = []
        for index in range(1, 46):
            marker = f"CARD-{index:02d}"
            cards.append(
                "\n".join(
                    [
                        f'{index}. <a href="https://example.com/{marker}">'
                        f"[계약 체결] {marker} "
                        + ("긴 제목 " * 18)
                        + "</a>",
                        "- 언론 보도 | IT/플랫폼 | 1,000억원",
                    ]
                )
            )
        text = (
            "오늘의 M&amp;A 브리핑\n"
            "2026-07-21 08:00 KST\n\n"
            "<b>[M&amp;A 거래]</b>\n\n"
            + "\n\n".join(cards)
        )

        chunks = _split_message(text)

        self.assertGreater(len(chunks), 1)
        total = len(chunks)
        for position, chunk in enumerate(chunks, 1):
            self.assertLessEqual(
                _visible_utf16_length(f"[{position}/{total}]\n{chunk}"),
                3800,
            )
            self.assertFalse(re.match(r"^\s*https?://", chunk))
            self.assertEqual(chunk.count("<a "), chunk.count("</a>"))
            self.assertEqual(chunk.count("<b>"), chunk.count("</b>"))
        for chunk in chunks[1:]:
            self.assertIn("오늘의 M&amp;A 브리핑 · 2026-07-21 · 계속", chunk)
            self.assertIn("<b>[M&amp;A 거래 · 계속]</b>", chunk)
        for index in range(1, 46):
            marker = f"CARD-{index:02d}"
            matching_chunks = [chunk for chunk in chunks if marker in chunk]
            self.assertEqual(len(matching_chunks), 1)
            self.assertIn(f"https://example.com/{marker}", matching_chunks[0])

    def test_splitter_keeps_real_renderer_section_context(self) -> None:
        words = [
            "alpha",
            "bravo",
            "charlie",
            "delta",
            "echo",
            "foxtrot",
            "golf",
            "hotel",
            "india",
            "juliet",
            "kilo",
            "lima",
            "mango",
            "november",
            "oscar",
        ]
        items = [
            _classified(
                ((word.upper() + " ") * 55).strip(),
                f"https://example.com/{word}?a=1&b=2",
                "Example",
                companies=[f"{word.title()}Corp"],
            )
            for word in words
        ]
        for item in items[-5:]:
            item.stage = "VC/스타트업 투자"
            item.event_type = "startup_funding"
            item.deal_status = "announced"
            item.geography = "domestic"
            item.story_role = "transaction"
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=items,
            top_items=[],
        )

        text = render_telegram(briefing)
        self.assertIn("<b>[M&amp;A · 지역 확인 중]</b>\n1.", text)

        chunks = _split_message(text)

        self.assertEqual(len(chunks), 2)
        self.assertIn("M&amp;A 브리핑 · 2026.07.21 · 계속", chunks[1])
        self.assertIn("<b>[스타트업·IPO]</b>", chunks[1])
        for position, chunk in enumerate(chunks, 1):
            self.assertLessEqual(
                _visible_utf16_length(f"[{position}/{len(chunks)}]\n{chunk}"),
                3800,
            )
            self.assertEqual(chunk.count("<a "), chunk.count("</a>"))
            self.assertEqual(chunk.count("<b>"), chunk.count("</b>"))


if __name__ == "__main__":
    unittest.main()
