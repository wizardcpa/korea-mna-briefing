from __future__ import annotations

import json
import unittest
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.sources.dart import DartApiError, DartClient, _parse_dart_date
from newsclipper.sources.direct import (
    DirectSourceClient,
    _parse_page_published_at,
    _parse_thebell_mna,
    _parse_thevc,
    _parse_venturesquare,
    _thebell_listing_page_url,
)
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

    def test_thebell_mna_parser_keeps_only_timestamped_mna_listing_cards(self) -> None:
        html = """
        <nav>
          <a href="/front/newsview.asp?code=0103&amp;key=202608280700000000000001">
            M&amp;A 메뉴 링크
          </a>
          <span class="date">2026-08-28 07:00:00</span>
        </nav>
        <aside class="realtime">
          <a href="/front/newsview.asp?code=0103&amp;key=202608280800000000000002">
            실시간뉴스 사이드바 기사
          </a>
          <span class="date">2026-08-28 08:00:00</span>
        </aside>
        <dl class="article-card">
          <a href="/front/newsview.asp?code=0103&amp;key=202608281047570000000003">
            <dt class="photo"><img src="thumb.jpg" alt="thumbnail"></dt>
            <dt>범양건영·범양디앤씨, 2차 공개매각 '재시동'</dt>
            <dd>두 회사가 보유한 개발사업과 상장 지위를 묶어 새 주인 찾기에 나섰다.</dd>
          </a>
          <dd class="byline"><span class="date">2026-08-28 10:47:57</span></dd>
        </dl>
        <dl class="duplicate-card">
          <a href="https://www.thebell.co.kr/front/newsview.asp?key=202608281047570000000003&amp;code=0103">
            <dt>중복 노출 제목</dt>
            <dd>같은 key가 다른 위치에 다시 노출됐다.</dd>
          </a>
          <dd><span class="date">2026-08-28 10:47:57</span></dd>
        </dl>
        <dl class="other-section-card">
          <a href="/front/newsview.asp?code=0102&amp;key=202608281100000000000004">
            <dt>채권 섹션 기사</dt>
            <dd>M&amp;A 목록 수집 대상이 아니다.</dd>
          </a>
          <dd><span class="date">2026-08-28 11:00:00</span></dd>
        </dl>
        <dl class="missing-exact-time-card">
          <a href="/front/newsview.asp?code=0103&amp;key=202608281200000000000005">
            <dt>시각이 불완전한 기사</dt>
            <dd>날짜만 있어서는 수집하면 안 된다.</dd>
          </a>
          <dd><span class="date">2026-08-28</span></dd>
        </dl>
        """

        items = _parse_thebell_mna(
            html,
            "https://www.thebell.co.kr/front/newslist.asp?code=0103",
            max_items=20,
        )

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(
            item.title,
            "범양건영·범양디앤씨, 2차 공개매각 '재시동'",
        )
        self.assertEqual(
            item.url,
            "https://www.thebell.co.kr/front/newsview.asp?code=0103&key=202608281047570000000003",
        )
        self.assertEqual(item.source, "thebell.co.kr")
        self.assertEqual(
            item.raw_snippet,
            "두 회사가 보유한 개발사업과 상장 지위를 묶어 새 주인 찾기에 나섰다.",
        )
        self.assertEqual(
            item.published_at,
            datetime(
                2026,
                8,
                28,
                10,
                47,
                57,
                tzinfo=timezone(timedelta(hours=9)),
            ),
        )
        self.assertEqual(
            item.metadata,
            {
                "direct_source": "thebell_mna",
                "original_published_at": "2026-08-28T10:47:57+09:00",
                "publication_clock_source": "thebell_mna_listing",
            },
        )

    def test_thebell_mna_parser_fails_closed_on_ambiguous_block(self) -> None:
        html = """
        <dl>
          <a href="/front/newsview.asp?code=0103&amp;key=202608281300000000000001">
            <dt>첫 번째 기사</dt><dd>첫 번째 공개 요약</dd>
          </a>
          <a href="/front/newsview.asp?code=0103&amp;key=202608281300000000000002">
            <dt>두 번째 기사</dt><dd>두 번째 공개 요약</dd>
          </a>
          <dd><span class="date">2026-08-28 13:00:00</span></dd>
        </dl>
        <dl>
          <a href="/front/newsview.asp?code=0103&amp;key=not-a-publisher-key">
            <dt>올바르지 않은 key</dt><dd>공개 요약</dd>
          </a>
          <dd><span class="date">2026-08-28 13:10:00</span></dd>
        </dl>
        """

        items = _parse_thebell_mna(
            html,
            "https://www.thebell.co.kr/front/newslist.asp?code=0103",
        )

        self.assertEqual(items, [])

    def test_thebell_mna_direct_client_dispatches_and_honors_limit(self) -> None:
        html = """
        <dl>
          <a href="/front/newsview.asp?code=0103&amp;key=202608280900000000000001">
            <dt>첫 번째 M&amp;A 기사</dt><dd>첫 번째 공개 요약</dd>
          </a>
          <dd><span class="date">2026-08-28 09:00:00</span></dd>
        </dl>
        <dl>
          <a href="/front/newsview.asp?code=0103&amp;key=202608281000000000000002">
            <dt>두 번째 M&amp;A 기사</dt><dd>두 번째 공개 요약</dd>
          </a>
          <dd><span class="date">2026-08-28 10:00:00</span></dd>
        </dl>
        """
        config = {
            "url": "https://www.thebell.co.kr/front/newslist.asp?code=0103",
            "type": "thebell_mna",
            "max_items": 1,
        }
        with patch("newsclipper.sources.direct._fetch_text", return_value=html):
            items = DirectSourceClient().fetch(config)

        self.assertEqual([item.title for item in items], ["첫 번째 M&A 기사"])

    def test_thebell_mna_direct_client_fetches_three_pages_and_dedupes(self) -> None:
        def card(key: str, title: str, published_at: str) -> str:
            return f"""
            <dl>
              <a href="/front/newsview.asp?code=0103&amp;key={key}">
                <dt>{title}</dt><dd>{title} 공개 요약</dd>
              </a>
              <dd><span class="date">{published_at}</span></dd>
            </dl>
            """

        pages = {
            1: card("202609010900000000000001", "1페이지 첫 기사", "2026-09-01 09:00:00")
            + card("202609010850000000000002", "페이지 경계 중복", "2026-09-01 08:50:00"),
            2: card("202609010850000000000002", "페이지 경계 중복", "2026-09-01 08:50:00")
            + card("202609010840000000000003", "2페이지 새 기사", "2026-09-01 08:40:00"),
            3: card("202609010830000000000004", "3페이지 첫 기사", "2026-09-01 08:30:00")
            + card("202609010820000000000005", "3페이지 둘째 기사", "2026-09-01 08:20:00"),
        }
        requested_urls: list[str] = []

        def fetch(url: str, *, timeout: float) -> str:
            requested_urls.append(url)
            query = urllib.parse.parse_qs(
                urllib.parse.urlsplit(url).query,
                keep_blank_values=True,
            )
            return pages[int(query["page"][0])]

        config = {
            "url": (
                "https://www.thebell.co.kr/front/newslist.asp?"
                "code=0103&tracking=a%20b"
            ),
            "type": "thebell_mna",
            "max_items": 60,
            "page_count": 3,
            "sdate": "2026-09-01",
            "np": "older/day",
        }
        client = DirectSourceClient()
        with patch("newsclipper.sources.direct._fetch_text", side_effect=fetch):
            items = client.fetch(config)

        self.assertEqual(
            [item.title for item in items],
            [
                "1페이지 첫 기사",
                "페이지 경계 중복",
                "2페이지 새 기사",
                "3페이지 첫 기사",
                "3페이지 둘째 기사",
            ],
        )
        self.assertEqual(len(requested_urls), 3)
        for page, requested_url in enumerate(requested_urls, start=1):
            parsed = urllib.parse.urlsplit(requested_url)
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            self.assertEqual(parsed.hostname, "www.thebell.co.kr")
            self.assertEqual(query["page"], [str(page)])
            self.assertEqual(query["Code"], ["0103"])
            self.assertEqual(query["sdate"], ["2026-09-01"])
            self.assertEqual(query["np"], ["older/day"])
            self.assertEqual(query["tracking"], ["a b"])
        self.assertEqual(
            [item.metadata["direct_source_page"] for item in items],
            [1, 1, 2, 3, 3],
        )
        self.assertEqual(
            client.last_fetch_status,
            {
                "source_type": "thebell_mna",
                "status": "ok",
                "pages_requested": 3,
                "pages_fetched": 3,
                "max_items": 60,
                "item_count": 5,
            },
        )

        limited_config = dict(config, max_items=4)
        limited_client = DirectSourceClient()
        with patch("newsclipper.sources.direct._fetch_text", side_effect=fetch):
            limited_items = limited_client.fetch(limited_config)
        self.assertEqual(
            [item.title for item in limited_items],
            [
                "1페이지 첫 기사",
                "페이지 경계 중복",
                "2페이지 새 기사",
                "3페이지 첫 기사",
            ],
        )
        self.assertEqual(limited_client.last_fetch_status["item_count"], 4)

    def test_thebell_mna_keeps_completed_pages_on_later_page_failure(self) -> None:
        html = """
        <dl>
          <a href="/front/newsview.asp?code=0103&amp;key=202609010900000000000001">
            <dt>검증된 1페이지 기사</dt><dd>공개 요약</dd>
          </a>
          <dd><span class="date">2026-09-01 09:00:00</span></dd>
        </dl>
        """
        config = {
            "url": "https://www.thebell.co.kr/front/newslist.asp?code=0103",
            "type": "thebell_mna",
            "max_items": 60,
            "page_count": 3,
            "sdate": "2026-09-01",
        }
        client = DirectSourceClient()
        with patch(
            "newsclipper.sources.direct._fetch_text",
            side_effect=[html, OSError("page 2 unavailable")],
        ):
            items = client.fetch(config)

        self.assertEqual([item.title for item in items], ["검증된 1페이지 기사"])
        self.assertEqual(client.last_fetch_status["status"], "partial_failure")
        self.assertEqual(client.last_fetch_status["pages_fetched"], 1)
        self.assertEqual(client.last_fetch_status["failed_page"], 2)
        self.assertEqual(client.last_fetch_status["item_count"], 1)
        self.assertEqual(items[0].metadata["direct_fetch_status"], "partial_failure")
        self.assertEqual(items[0].metadata["direct_failed_page"], 2)

        with patch("newsclipper.sources.direct._fetch_text", return_value="<html></html>"):
            client.fetch(
                {
                    "url": "https://thevc.kr/",
                    "type": "thevc",
                    "max_items": 1,
                }
            )
        self.assertEqual(client.last_fetch_status, {})

        first_page_failure = DirectSourceClient()
        with patch(
            "newsclipper.sources.direct._fetch_text",
            side_effect=OSError("page 1 unavailable"),
        ):
            with self.assertRaises(OSError):
                first_page_failure.fetch(config)
        self.assertEqual(first_page_failure.last_fetch_status["status"], "failed")
        self.assertEqual(first_page_failure.last_fetch_status["pages_fetched"], 0)

    def test_thebell_mna_marks_repeated_page_as_pagination_stalled(self) -> None:
        repeated_html = """
        <dl>
          <a href="/front/newsview.asp?code=0103&amp;key=202609010900000000000001">
            <dt>반복된 기사</dt><dd>공개 요약</dd>
          </a>
          <dd><span class="date">2026-09-01 09:00:00</span></dd>
        </dl>
        """
        config = {
            "url": "https://www.thebell.co.kr/front/newslist.asp?code=0103",
            "type": "thebell_mna",
            "max_items": 60,
            "page_count": 3,
            "sdate": "2026-09-01",
        }
        client = DirectSourceClient()
        with patch(
            "newsclipper.sources.direct._fetch_text",
            side_effect=[repeated_html, repeated_html],
        ) as fetch:
            items = client.fetch(config)

        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([item.title for item in items], ["반복된 기사"])
        self.assertEqual(client.last_fetch_status["status"], "partial_failure")
        self.assertEqual(
            client.last_fetch_status["reason"],
            "pagination_stalled",
        )
        self.assertEqual(client.last_fetch_status["stalled_page"], 2)
        self.assertEqual(
            items[0].metadata["direct_pagination_status"],
            "pagination_stalled",
        )

    def test_thebell_listing_page_url_rejects_unsafe_targets(self) -> None:
        with self.assertRaises(ValueError):
            _thebell_listing_page_url(
                "https://example.com/front/newslist.asp?code=0103",
                page=1,
                sdate="2026-09-01",
            )
        with self.assertRaises(ValueError):
            _thebell_listing_page_url(
                "https://www.thebell.co.kr/front/newslist.asp?code=0103",
                page=4,
                sdate="2026-09-01",
            )

    def test_thebell_mna_direct_source_config_is_enabled_for_catchup(self) -> None:
        config_path = Path(__file__).resolve().parents[1] / "config" / "sources.json"
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        source = next(
            row
            for row in payload["direct_sources"]
            if row["name"] == "thebell_mna"
        )

        self.assertEqual(
            source["url"],
            "https://www.thebell.co.kr/front/newslist.asp?code=0103",
        )
        self.assertEqual(source["type"], "thebell_mna")
        self.assertTrue(source["enabled"])
        # The M&A listing can carry more than 20 cards in the collection
        # window.  Truncating before the time filter makes
        # fresh specialist articles look like stale Naver republications and
        # sends otherwise valid events to manual review.
        self.assertGreaterEqual(source["max_items"], 60)
        self.assertEqual(source["page_count"], 3)
        self.assertTrue(source["catchup_enabled"])


if __name__ == "__main__":
    unittest.main()
