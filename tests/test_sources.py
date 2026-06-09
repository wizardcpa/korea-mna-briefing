from __future__ import annotations

import json
import unittest
from datetime import date
from datetime import timezone
from unittest.mock import patch

from newsclipper.sources.dart import _parse_dart_date
from newsclipper.sources.naver import NaverNewsClient


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class SourceTest(unittest.TestCase):
    def test_naver_client_parses_news_items(self) -> None:
        payload = {
            "items": [
                {
                    "title": "<b>한빛산업</b>, 한빛로지스 매각 추진",
                    "originallink": "https://example.com/news/1",
                    "link": "https://n.news.naver.com/mnews/article/1",
                    "description": "한빛산업이 한빛로지스 매각을 검토하고 있다.",
                    "pubDate": "Mon, 08 Jun 2026 09:01:00 +0900",
                }
            ]
        }
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            items = NaverNewsClient("id", "secret").fetch("회사 매각", display=10)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "한빛산업, 한빛로지스 매각 추진")
        self.assertEqual(items[0].source, "example.com")
        self.assertEqual(items[0].metadata["query"], "회사 매각")

    def test_dart_date_is_timezone_aware(self) -> None:
        parsed = _parse_dart_date("20260608")
        self.assertIsNotNone(parsed)
        self.assertIsNotNone(parsed.tzinfo)
        self.assertEqual(parsed.utcoffset().total_seconds(), 9 * 60 * 60)

    def test_dart_client_excludes_non_ma_ownership_noise(self) -> None:
        payload = {
            "list": [
                {
                    "corp_name": "인카금융서비스",
                    "report_nm": "주요사항보고서(자기주식취득신탁계약체결결정)",
                    "rcept_dt": "20260608",
                    "rcept_no": "20260608000243",
                },
                {
                    "corp_name": "크래프톤",
                    "report_nm": "최대주주등소유주식변동신고서",
                    "rcept_dt": "20260608",
                    "rcept_no": "20260608800675",
                },
                {
                    "corp_name": "세진테크",
                    "report_nm": "주요사항보고서(타법인 주식 및 출자증권 양수결정)",
                    "rcept_dt": "20260608",
                    "rcept_no": "20260608000111",
                },
            ]
        }
        include = ["타법인 주식", "합병", "영업양수", "영업양도", "공개매수"]
        exclude = ["자기주식취득신탁", "최대주주등소유주식변동"]
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            items = __import__("newsclipper.sources.dart", fromlist=["DartClient"]).DartClient("key").fetch(
                date(2026, 6, 8),
                date(2026, 6, 8),
                include,
                exclude,
            )
        self.assertEqual([item.title for item in items], ["세진테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)"])


if __name__ == "__main__":
    unittest.main()
