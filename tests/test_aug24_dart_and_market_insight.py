from __future__ import annotations

import json
import unittest
import urllib.error
from datetime import date, datetime, timezone
from unittest.mock import Mock, patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.issues import cluster_items, issue_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import collect_live_items
from newsclipper.renderers import (
    MARKET_INSIGHT_SECTION,
    display_section,
    render_telegram,
)
from newsclipper.sources.dart import DartApiError, DartClient
from newsclipper.taxonomy import EVENT_MARKET_INSIGHT, ROLE_ANALYSIS


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def _dart_payload(*, total_page: int = 1) -> dict:
    return {
        "status": "000",
        "total_page": total_page,
        "list": [
            {
                "corp_code": "00123456",
                "corp_name": "한빛산업",
                "report_nm": "최대주주변경을수반하는주식양수도계약체결",
                "rcept_dt": "20260824",
                "rcept_no": "20260824000001",
            }
        ],
    }


def _classified(title: str, *, url: str, metadata: dict | None = None):
    item = NewsItem(
        title=title,
        url=url,
        source="example.co.kr",
        published_at=datetime(2026, 8, 24, 8, tzinfo=timezone.utc),
        origin="naver_news",
        metadata=metadata or {},
    )
    return classify_item(item, load_queries())


class August24DartResilienceTest(unittest.TestCase):
    def test_timeout_is_retried_and_recovered(self) -> None:
        sleep = Mock()
        responses = [
            urllib.error.URLError(TimeoutError("timed out")),
            FakeResponse(_dart_payload()),
        ]
        client = DartClient("key", sleep_fn=sleep)

        with patch("urllib.request.urlopen", side_effect=responses), patch(
            "newsclipper.sources.dart.fetch_dart_transaction_detail",
            return_value={},
        ):
            items = client.fetch(
                date(2026, 8, 24),
                date(2026, 8, 24),
                ["최대주주변경"],
            )

        self.assertEqual(len(items), 1)
        sleep.assert_called_once_with(1.0)
        self.assertEqual(client.last_fetch_status["status"], "ok")
        self.assertEqual(client.last_fetch_status["retry_count"], 1)

    def test_later_page_failure_keeps_completed_pages(self) -> None:
        sleep = Mock()
        timeout = urllib.error.URLError(TimeoutError("timed out"))
        responses = [FakeResponse(_dart_payload(total_page=2)), timeout, timeout, timeout]
        client = DartClient("key", sleep_fn=sleep)

        with patch("urllib.request.urlopen", side_effect=responses), patch(
            "newsclipper.sources.dart.fetch_dart_transaction_detail",
            return_value={},
        ):
            items = client.fetch(
                date(2026, 8, 24),
                date(2026, 8, 24),
                ["최대주주변경"],
            )

        self.assertEqual(len(items), 1)
        self.assertEqual(client.last_fetch_status["status"], "partial_failure")
        self.assertEqual(client.last_fetch_status["pages_fetched"], 1)
        self.assertEqual(client.last_fetch_status["failed_page"], 2)
        self.assertEqual(client.last_fetch_status["retry_count"], 2)
        self.assertNotIn("key", client.last_fetch_status["error"])

    def test_first_page_failure_reports_context_after_three_attempts(self) -> None:
        timeout = urllib.error.URLError(TimeoutError("timed out"))
        client = DartClient("key", sleep_fn=Mock())

        with patch("urllib.request.urlopen", side_effect=[timeout, timeout, timeout]):
            with self.assertRaises(DartApiError) as context:
                client.fetch(
                    date(2026, 8, 24),
                    date(2026, 8, 24),
                    ["합병"],
                )

        self.assertIn("1페이지", str(context.exception))
        self.assertIn("3회", str(context.exception))
        self.assertEqual(client.last_fetch_status["status"], "failed")

    def test_pipeline_and_renderer_expose_partial_collection(self) -> None:
        dart_item = NewsItem(
            title="한빛산업 - 최대주주변경을수반하는주식양수도계약체결",
            url="https://dart.fss.or.kr/example",
            source="OpenDART",
            origin="dart",
        )
        dart = Mock()
        dart.configured = True
        dart.fetch.return_value = [dart_item]
        dart.last_fetch_status = {
            "status": "partial_failure",
            "pages_fetched": 1,
            "total_pages": 2,
            "failed_page": 2,
            "retry_count": 2,
            "error": "OpenDART 공시목록 2페이지 요청이 3회 실패했습니다: timed out",
        }
        naver = Mock()
        naver.configured = False
        statuses: dict[str, dict] = {}

        with patch("newsclipper.pipeline.NaverNewsClient", return_value=naver), patch(
            "newsclipper.pipeline.DartClient",
            return_value=dart,
        ), patch("newsclipper.pipeline.DirectSourceClient"):
            items = collect_live_items(
                {"dart_report_keywords": ["최대주주변경"]},
                {"direct_sources": []},
                source_statuses=statuses,
            )

        self.assertEqual(items, [dart_item])
        self.assertEqual(statuses["dart"]["status"], "partial_failure")
        self.assertEqual(statuses["dart"]["count"], 1)
        briefing = Briefing(
            generated_at=datetime(2026, 8, 24, 8, tzinfo=timezone.utc),
            items=[],
            top_items=[],
            source_statuses=statuses,
        )
        text = render_telegram(briefing)
        self.assertIn(
            "DART: 부분 조회 / M&amp;A 공시 1건 확보 / 2페이지 재시도 후 중단",
            text,
        )


class August24MarketInsightTest(unittest.TestCase):
    def test_market_commentary_is_kept_outside_transaction_events(self) -> None:
        roundup = _classified(
            "맘스터치 1조·노랑통닭 2천억 그리고 버거킹까지…M&A 맛집 총출동",
            url="https://example.co.kr/roundup",
            metadata={"companies": ["맘스터치", "노랑통닭", "버거킹"]},
        )
        expert = _classified(
            '박영걸 삼정KPMG 부대표 "반도체 M&A 좁은 문, 소부장으로 뚫어라"',
            url="https://example.co.kr/expert",
            metadata={"companies": ["삼정KPMG"]},
        )
        deal = _classified(
            "맘스터치 매각 본입찰에 원매자 3곳 참여",
            url="https://example.co.kr/deal",
            metadata={"companies": ["맘스터치"]},
        )

        for item in (roundup, expert):
            self.assertEqual(item.event_type, EVENT_MARKET_INSIGHT)
            self.assertEqual(item.story_role, ROLE_ANALYSIS)
            self.assertTrue(is_relevant(item.item, item))
            self.assertEqual(display_section(item), MARKET_INSIGHT_SECTION)
            self.assertTrue(issue_key(item).startswith("url:"))
            self.assertEqual(material_event_facts([item]), {"status:observed"})

        self.assertNotEqual(deal.event_type, EVENT_MARKET_INSIGHT)
        self.assertEqual(len(cluster_items([roundup, deal])), 2)

    def test_market_insights_render_separately_and_are_capped_at_two(self) -> None:
        items = [
            _classified(
                "맘스터치 1조·노랑통닭 2천억 그리고 버거킹까지…M&A 맛집 총출동",
                url="https://example.co.kr/roundup",
                metadata={"companies": ["맘스터치", "노랑통닭", "버거킹"]},
            ),
            _classified(
                '박영걸 삼정KPMG 부대표 "반도체 M&A 좁은 문, 소부장으로 뚫어라"',
                url="https://example.co.kr/expert",
                metadata={"companies": ["삼정KPMG"]},
            ),
            _classified(
                "국내 M&A 시장 침체…올해 거래 규모 감소 전망",
                url="https://example.co.kr/market",
                metadata={"korea_relevant": True},
            ),
        ]
        briefing = Briefing(
            generated_at=datetime(2026, 8, 24, 8, tzinfo=timezone.utc),
            items=items,
            top_items=[],
            source_statuses={"dart": {"status": "ok", "count": 0}},
        )

        text = render_telegram(briefing)

        self.assertIn("[시장 동향·업계 해설]", text)
        self.assertEqual(text.count('href="'), 2)
        self.assertNotIn("\n- 시장 해설", text)
        self.assertNotIn("[확정] 박영걸", text)

    def test_single_deal_analysis_remains_excluded(self) -> None:
        commentary = _classified(
            "잘나가던 신한금융 M&A, 자산신탁만 흔들렸다",
            url="https://example.co.kr/single-deal-analysis",
            metadata={"companies": ["신한금융"]},
        )

        self.assertNotEqual(commentary.event_type, EVENT_MARKET_INSIGHT)
        self.assertFalse(is_relevant(commentary.item, commentary))


if __name__ == "__main__":
    unittest.main()
