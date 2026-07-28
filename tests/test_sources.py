from __future__ import annotations

import json
import unittest
from datetime import date
from datetime import timezone
from unittest.mock import patch

from newsclipper.sources.dart import DartApiError, DartClient, _parse_dart_date
from newsclipper.sources.direct import _parse_page_published_at, _parse_thevc, _parse_venturesquare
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
        self.assertEqual(parsed.hour, 23)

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
                {
                    "corp_name": "한빛산업",
                    "report_nm": "최대주주변경을수반하는주식양수도계약체결",
                    "rcept_dt": "20260611",
                    "rcept_no": "20260611900004",
                },
                {
                    "corp_name": "한솔홀딩스",
                    "report_nm": "[첨부정정]주요사항보고서(타법인주식및출자증권양수결정)(자회사의 주요경영사항)",
                    "rcept_dt": "20260611",
                    "rcept_no": "20260611800841",
                },
                {
                    "corp_name": "에코볼트",
                    "report_nm": "주권매매거래정지해제              (감자 및 액면분할 주권 변경상장)",
                    "rcept_dt": "20260611",
                    "rcept_no": "20260611900739",
                },
            ]
        }
        include = ["타법인 주식", "최대주주변경을수반하는주식양수도계약체결", "합병", "영업양수", "영업양도", "공개매수"]
        exclude = ["자기주식취득신탁", "최대주주등소유주식변동", "자회사의 주요경영사항", "주권매매거래정지", "액면분할"]
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            items = __import__("newsclipper.sources.dart", fromlist=["DartClient"]).DartClient("key").fetch(
                date(2026, 6, 8),
                date(2026, 6, 8),
                include,
                exclude,
            )
        self.assertEqual(
            [item.title for item in items],
            [
                "세진테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)",
                "한빛산업 - 최대주주변경을수반하는주식양수도계약체결",
            ],
        )

    def test_dart_client_keeps_merger_filing_but_excludes_supporting_financial_report(self) -> None:
        payload = {
            "list": [
                {
                    "corp_name": "로젠",
                    "report_nm": "[첨부정정]분기연결검토보고서(합병 관련)",
                    "rcept_dt": "20260715",
                    "rcept_no": "20260715000001",
                },
                {
                    "corp_name": "로젠",
                    "report_nm": "[기재정정]증권신고서(합병)",
                    "rcept_dt": "20260715",
                    "rcept_no": "20260715000002",
                },
            ]
        }
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            items = DartClient("key").fetch(
                date(2026, 7, 15),
                date(2026, 7, 15),
                ["합병"],
            )

        self.assertEqual(
            [item.title for item in items],
            ["로젠 - [기재정정]증권신고서(합병)"],
        )

    def test_dart_client_records_official_issuer_identity(self) -> None:
        payload = {
            "list": [
                {
                    "corp_code": "00123456",
                    "corp_name": "한빛테크",
                    "stock_code": "123456",
                    "report_nm": "최대주주변경을수반하는주식양수도계약체결",
                    "rcept_dt": "20260728",
                    "rcept_no": "20260728000001",
                }
            ]
        }
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)), patch(
            "newsclipper.sources.dart.fetch_dart_transaction_detail",
            return_value={},
        ):
            items = DartClient("key").fetch(
                date(2026, 7, 28),
                date(2026, 7, 28),
                ["최대주주변경"],
            )

        self.assertEqual(items[0].metadata["corp_code"], "00123456")
        self.assertEqual(items[0].metadata["stock_code"], "123456")
        self.assertEqual(
            items[0].metadata["entity_refs"],
            [
                {
                    "entity_id": "dart:00123456",
                    "name": "한빛테크",
                    "kind": "company",
                    "role": "issuer",
                    "identifiers": {
                        "dart_corp_code": "00123456",
                        "stock_code": "123456",
                    },
                }
            ],
        )

    def test_dart_no_data_status_is_successful_zero_results(self) -> None:
        payload = {"status": "013", "message": "조회된 데이타가 없습니다."}
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            items = DartClient("key").fetch(date(2026, 6, 12), date(2026, 6, 12), ["합병"], [])

        self.assertEqual(items, [])

    def test_dart_error_status_raises_readable_error(self) -> None:
        payload = {"status": "010", "message": "등록되지 않은 키입니다."}
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            with self.assertRaises(DartApiError) as context:
                DartClient("key").fetch(date(2026, 6, 12), date(2026, 6, 12), ["합병"], [])

        self.assertIn("OpenDART 010", str(context.exception))
        self.assertIn("등록되지 않은 키", str(context.exception))

    def test_thevc_parser_builds_startup_investment_items(self) -> None:
        html = """
        <section>
          <p>2026-06-09 보도자료</p>
          <p>더뮤즈엔터테인먼트 연예매니지먼트</p>
          <p>투자대상분야</p><p>엔터테인먼트</p>
          <p>투자단계</p><p>Series A</p>
          <p>투자금액</p><p>로그인 필요</p>
          <p>투자자</p><p>케이넷투자파트너스 +1</p>
          <p>프로필 확인</p>
          <p>2026-06-09 보도자료</p>
          <p>왓타임 되는시간</p>
          <p>투자단계</p><p>M&A</p>
          <p>투자자</p><p>코드잇</p>
        </section>
        """
        items = _parse_thevc(html, "https://thevc.kr/", max_items=10)
        self.assertEqual(items[0].title, "더뮤즈엔터테인먼트 연예매니지먼트, Series A 투자유치")
        self.assertEqual(items[0].source, "thevc.kr")
        self.assertEqual(items[0].origin, "direct_source")
        self.assertEqual(items[1].title, "왓타임 되는시간, 코드잇과 스타트업 M&A")

    def test_venturesquare_parser_filters_for_investment_candidates(self) -> None:
        html = """
        <a href="/news/1">코드잇, 왓타임 품고 AI 채용 플랫폼 구축 나선다</a>
        <a href="/news/2">미국 진출 노리는 헬스케어 스타트업 모집</a>
        <a href="/news/3">블랜디렙, 시리즈B 투자유치 마무리</a>
        """
        items = _parse_venturesquare(html, "https://www.venturesquare.net/", max_items=10)
        self.assertEqual([item.title for item in items], ["코드잇, 왓타임 품고 AI 채용 플랫폼 구축 나선다", "블랜디렙, 시리즈B 투자유치 마무리"])

    def test_direct_article_published_time_parser(self) -> None:
        html = '<meta property="article:published_time" content="2026-07-13T09:30:00+09:00">'
        published = _parse_page_published_at(html)
        self.assertIsNotNone(published)
        self.assertEqual(published.isoformat(), "2026-07-13T09:30:00+09:00")


if __name__ == "__main__":
    unittest.main()
