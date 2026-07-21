from __future__ import annotations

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
    def test_primary_url_is_hidden_behind_escaped_source_label(self) -> None:
        item = _classified(
            "맥쿼리, 가비아 공개매수 추진",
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

        self.assertIn('<a href="https://news.example.com/story?a=1&amp;b=2">', text)
        self.assertIn("출처 연합뉴스 &lt;속보&gt; 원문", text)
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
        self.assertIn("후속: 한국경제", text)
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
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=[item],
            top_items=[],
        )

        text = render_telegram(briefing)

        self.assertIn("관련 가비아", text)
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

        self.assertIn("출처 의심 출처 원문", text)
        self.assertNotIn("javascript:", text)

    def test_known_news_domain_uses_human_readable_source_name(self) -> None:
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

        self.assertIn("출처 연합뉴스 원문", text)
        self.assertNotIn("출처 yna.co.kr 원문", text)

    def test_remaining_july21_domains_use_human_readable_names(self) -> None:
        cases = [
            ("https://sateconomy.co.kr/news/1", "sateconomy.co.kr", "SAT경제"),
            ("https://dailybrief.co.kr/news/1", "dailybrief.co.kr", "데일리브리프"),
            ("https://greened.kr/news/1", "greened.kr", "녹색경제신문"),
            ("https://legaltimes.co.kr/news/1", "legaltimes.co.kr", "리걸타임즈"),
            ("https://kookje.co.kr/news/1", "kookje.co.kr", "국제신문"),
        ]
        items = [
            _classified(f"거래 {index}", url, source)
            for index, (url, source, _label) in enumerate(cases, 1)
        ]
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=items,
            top_items=[],
        )

        text = render_telegram(briefing)

        for _url, _source, label in cases:
            self.assertIn(f"출처 {label} 원문", text)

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

        self.assertIn("[계약 체결] 블랙스톤", text)
        self.assertIn("[무산·철회] 현대운용", text)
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

        self.assertIn("투자액 1,500만 달러", text)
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
        self.assertEqual(_transaction_amount(decimal), "2.7조 원")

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

    def test_splitter_keeps_cards_and_html_links_intact(self) -> None:
        cards = []
        for index in range(1, 46):
            marker = f"CARD-{index:02d}"
            cards.append(
                "\n".join(
                    [
                        f"{index}. [계약 체결] {marker} " + ("긴 제목 " * 18),
                        "- IT/플랫폼 | 1,000억원",
                        f'- <a href="https://example.com/{marker}">출처 매체{index} 원문</a>',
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
                ((word.upper() + " ") * 42).strip(),
                f"https://example.com/{word}?a=1&b=2",
                "Example",
                companies=[f"{word.title()}Corp"],
            )
            for word in words
        ]
        briefing = Briefing(
            generated_at=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            items=items,
            top_items=[],
        )

        text = render_telegram(briefing)
        self.assertIn("<b>[M&amp;A 거래]</b>\n1.", text)

        chunks = _split_message(text)

        self.assertEqual(len(chunks), 2)
        self.assertIn("오늘의 M&amp;A 브리핑 · 2026-07-21 · 계속", chunks[1])
        self.assertIn("<b>[M&amp;A 거래 · 계속]</b>", chunks[1])
        for position, chunk in enumerate(chunks, 1):
            self.assertLessEqual(
                _visible_utf16_length(f"[{position}/{len(chunks)}]\n{chunk}"),
                3800,
            )
            self.assertEqual(chunk.count("<a "), chunk.count("</a>"))
            self.assertEqual(chunk.count("<b>"), chunk.count("</b>"))


if __name__ == "__main__":
    unittest.main()
