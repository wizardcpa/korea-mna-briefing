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
    render_html,
    render_json,
    render_markdown,
    render_telegram,
)
from newsclipper.senders.telegram import _split_message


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

        self.assertIn("유사 보도 2건", text)
        self.assertIn("관련 공시: 가비아 - 공개매수신고서", text)
        self.assertIn("추가: 한국경제", text)
        self.assertIn('href="https://news.example.com/alternate"', text)
        self.assertEqual(sum("유사 보도 2건" in line for line in lines), 1)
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
        for index in range(1, 25):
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
        text = "브리핑 머리말\n\n<b>[M&amp;A 거래]</b>\n\n" + "\n\n".join(cards)

        chunks = _split_message(text)

        self.assertGreater(len(chunks), 1)
        total = len(chunks)
        for position, chunk in enumerate(chunks, 1):
            self.assertLessEqual(len(f"[{position}/{total}]\n{chunk}"), 3800)
            self.assertFalse(re.match(r"^\s*https?://", chunk))
            self.assertEqual(chunk.count("<a "), chunk.count("</a>"))
            self.assertEqual(chunk.count("<b>"), chunk.count("</b>"))
        for index in range(1, 25):
            marker = f"CARD-{index:02d}"
            matching_chunks = [chunk for chunk in chunks if marker in chunk]
            self.assertEqual(len(matching_chunks), 1)
            self.assertIn(f"https://example.com/{marker}", matching_chunks[0])


if __name__ == "__main__":
    unittest.main()
