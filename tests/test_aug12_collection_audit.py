from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import (
    _attach_collection_provenance,
    _collection_lookback_cutoff,
    _collection_pass_union,
    _collection_watermark,
    _fetch_direct_pass,
    _fetch_naver_pass,
    _safe_error_message,
    _wait_for_naver_catchup_window,
    collect_live_items,
    run_pipeline,
)
from newsclipper.renderers import render_json, render_telegram


class Aug12CollectionAuditTest(unittest.TestCase):
    def test_direct_partial_pagination_is_visible_in_pass_and_overall_audit(self) -> None:
        article = NewsItem(
            title="더벨 1페이지 검증 기사",
            url="https://www.thebell.co.kr/front/newsview.asp?key=verified",
            source="thebell.co.kr",
            origin="direct",
        )
        direct = Mock()
        direct.fetch.return_value = [article]
        direct.last_fetch_status = {
            "source_type": "thebell_mna",
            "status": "partial_failure",
            "reason": "pagination_stalled",
            "pages_requested": 3,
            "pages_fetched": 2,
            "stalled_page": 2,
            "item_count": 1,
        }
        source_config = {
            "name": "thebell_mna",
            "type": "thebell_mna",
            "url": "https://www.thebell.co.kr/front/newslist.asp?code=0103",
            "max_items": 60,
            "catchup_enabled": False,
        }

        fetched, pass_status = _fetch_direct_pass(
            direct,
            [source_config],
            pass_name="initial",
        )

        self.assertEqual(fetched, [article])
        self.assertEqual(pass_status["status"], "partial_failure")
        self.assertEqual(pass_status["partial_source_count"], 1)
        self.assertEqual(
            pass_status["source_fetch_statuses"]["thebell_mna"]["reason"],
            "pagination_stalled",
        )

        naver = Mock()
        naver.configured = False
        dart = Mock()
        dart.configured = False
        with patch("newsclipper.pipeline.NaverNewsClient", return_value=naver), patch(
            "newsclipper.pipeline.DirectSourceClient", return_value=direct
        ), patch("newsclipper.pipeline.DartClient", return_value=dart):
            statuses: dict[str, dict] = {}
            collect_live_items(
                {"naver_queries": [], "naver_catchup_queries": []},
                {"direct_sources": [source_config]},
                source_statuses=statuses,
            )

        self.assertEqual(statuses["direct"]["status"], "partial_failure")
        self.assertEqual(statuses["direct"]["partial_source_count"], 1)

    def test_collection_lookback_has_twenty_minute_overlap(self) -> None:
        started = datetime(2026, 8, 31, 23, 10, tzinfo=timezone.utc)

        self.assertEqual(
            _collection_lookback_cutoff(started, 24),
            started - timedelta(hours=24, minutes=20),
        )

    def test_collection_watermark_uses_catchup_start_not_pass_completion(self) -> None:
        started = datetime(2026, 8, 11, 23, 10, tzinfo=timezone.utc)
        completed = started + timedelta(seconds=25)
        self.assertEqual(
            _collection_watermark(
                {
                    "naver": {
                        "passes": {
                            "catchup": {
                                "started_at": started.isoformat(),
                                "completed_at": completed.isoformat(),
                            }
                        }
                    }
                },
                fallback=completed,
            ),
            started,
        )

    def test_collection_watermark_uses_earliest_successful_catchup_source(self) -> None:
        fallback = datetime(2026, 8, 31, 23, 12, tzinfo=timezone.utc)
        direct_started = fallback - timedelta(minutes=2)
        naver_started = fallback - timedelta(minutes=1)

        self.assertEqual(
            _collection_watermark(
                {
                    "direct": {
                        "passes": {
                            "catchup": {
                                "status": "partial_failure",
                                "started_at": direct_started.isoformat(),
                            }
                        }
                    },
                    "naver": {
                        "passes": {
                            "catchup": {
                                "status": "ok",
                                "started_at": naver_started.isoformat(),
                            }
                        }
                    },
                },
                fallback=fallback,
            ),
            direct_started,
        )

    def test_collection_watermark_ignores_fully_failed_direct_catchup(self) -> None:
        fallback = datetime(2026, 8, 31, 23, 12, tzinfo=timezone.utc)

        self.assertEqual(
            _collection_watermark(
                {
                    "direct": {
                        "passes": {
                            "catchup": {
                                "status": "failed",
                                "started_at": (fallback - timedelta(minutes=2)).isoformat(),
                            }
                        }
                    }
                },
                fallback=fallback,
            ),
            fallback,
        )

    def test_public_header_uses_collection_cutoff_without_redefining_generated_at(self) -> None:
        generated_at = datetime(2026, 8, 12, 8, 14, tzinfo=timezone(timedelta(hours=9)))
        collection_cutoff_at = datetime(2026, 8, 12, 8, 10, tzinfo=timezone(timedelta(hours=9)))
        briefing = Briefing(
            generated_at=generated_at,
            collection_cutoff_at=collection_cutoff_at,
            items=[],
            top_items=[],
        )

        telegram = render_telegram(briefing)
        payload = json.loads(render_json(briefing))

        self.assertIn("2026.08.12 08:10 기준", telegram)
        self.assertEqual(payload["generated_at"], generated_at.isoformat())
        self.assertEqual(
            payload["collection_cutoff_at"],
            collection_cutoff_at.isoformat(),
        )

    def test_production_catchup_waits_until_0810_kst_boundary(self) -> None:
        kst = timezone(timedelta(hours=9))
        current = [datetime(2026, 8, 12, 8, 9, 20, tzinfo=kst)]
        sleeps: list[float] = []

        def now_fn(tz):
            return current[0].astimezone(tz)

        def sleep_fn(seconds: float) -> None:
            sleeps.append(seconds)
            current[0] += timedelta(seconds=seconds)

        with patch.dict(
            "os.environ",
            {"NAVER_CATCHUP_NOT_BEFORE_KST": "08:10"},
            clear=False,
        ):
            result = _wait_for_naver_catchup_window(
                now_fn=now_fn,
                sleep_fn=sleep_fn,
            )

        self.assertEqual(result["status"], "waited")
        self.assertEqual(result["waited_seconds"], 40.0)
        self.assertEqual(sleeps, [30.0, 10.0])

    def test_collection_error_redacts_credentials_before_audit(self) -> None:
        error = RuntimeError(
            "client_secret=naver-secret token=telegram-secret "
            "Authorization: Bearer bearer-secret"
        )
        with patch.dict(
            "os.environ",
            {
                "NAVER_CLIENT_SECRET": "naver-secret",
                "TELEGRAM_BOT_TOKEN": "telegram-secret",
            },
            clear=False,
        ):
            sanitized = _safe_error_message(error)

        self.assertNotIn("naver-secret", sanitized)
        self.assertNotIn("telegram-secret", sanitized)
        self.assertNotIn("bearer-secret", sanitized)

    def test_late_naver_catchup_collects_0802_article_with_provenance(self) -> None:
        late_article = NewsItem(
            title="노랑통닭 재매각 시동…주관사 선정",
            url="https://example.com/news/late-0802",
            source="example.com",
            published_at=datetime(
                2026,
                8,
                12,
                8,
                2,
                tzinfo=timezone(timedelta(hours=9)),
            ),
            origin="naver_news",
        )
        naver = Mock()
        naver.configured = True

        def fetch(*, query: str, display: int, sort: str) -> list[NewsItem]:
            self.assertEqual(display, 100)
            self.assertEqual(sort, "date")
            if query == "M&A 인수 합병":
                # The 08:02 article did not exist during the initial pass.
                return []
            if query == "매각 주관사":
                return [late_article]
            return []

        naver.fetch.side_effect = fetch
        dart = Mock()
        dart.configured = False

        with patch.dict(
            "os.environ",
            {"NAVER_CATCHUP_NOT_BEFORE_KST": ""},
            clear=False,
        ), patch("newsclipper.pipeline.NaverNewsClient", return_value=naver), patch(
            "newsclipper.pipeline.DirectSourceClient"
        ), patch("newsclipper.pipeline.DartClient", return_value=dart):
            statuses: dict[str, dict] = {}
            items = collect_live_items(
                {
                    "naver_queries": ["M&A 인수 합병"],
                    "naver_catchup_queries": ["매각 주관사"],
                },
                {"direct_sources": []},
                source_statuses=statuses,
            )

        self.assertEqual(items, [late_article])
        self.assertEqual(late_article.metadata["query_provenance"], ["매각 주관사"])
        self.assertEqual(late_article.metadata["collection_passes"], ["catchup"])
        self.assertEqual(statuses["naver"]["passes"]["initial"]["item_count"], 0)
        self.assertEqual(statuses["naver"]["passes"]["catchup"]["item_count"], 1)
        self.assertEqual(
            statuses["naver"]["passes"]["catchup"]["effective_result_limit"],
            100,
        )
        self.assertEqual(
            statuses["naver"]["passes"]["catchup"]["query_item_counts"],
            {"매각 주관사": 1},
        )
        for pass_name in ("initial", "catchup"):
            pass_status = statuses["naver"]["passes"][pass_name]
            self.assertIn("started_at", pass_status)
            self.assertIn("completed_at", pass_status)
            self.assertLessEqual(pass_status["started_at"], pass_status["completed_at"])

    def test_opted_in_direct_source_is_polled_again_at_catchup_boundary(self) -> None:
        late_article = NewsItem(
            title="넥스플렉스 매각 본입찰 마감",
            url="https://www.thebell.co.kr/front/newsview.asp?key=late",
            source="thebell.co.kr",
            origin="direct",
        )
        direct = Mock()
        direct.fetch.side_effect = [[], [late_article]]
        naver = Mock()
        naver.configured = False
        dart = Mock()
        dart.configured = False
        source_config = {
            "name": "thebell_mna",
            "type": "thebell_mna",
            "url": "https://www.thebell.co.kr/front/newslist.asp?code=0103",
            "max_items": 1,
            "catchup_enabled": True,
        }

        with patch.dict(
            "os.environ",
            {"NAVER_CATCHUP_NOT_BEFORE_KST": ""},
            clear=False,
        ), patch("newsclipper.pipeline.NaverNewsClient", return_value=naver), patch(
            "newsclipper.pipeline.DirectSourceClient", return_value=direct
        ), patch("newsclipper.pipeline.DartClient", return_value=dart):
            statuses: dict[str, dict] = {}
            items = collect_live_items(
                {"naver_queries": [], "naver_catchup_queries": []},
                {"direct_sources": [source_config]},
                source_statuses=statuses,
            )

        self.assertEqual(items, [late_article])
        self.assertEqual(direct.fetch.call_count, 2)
        self.assertEqual(
            late_article.metadata["collection_passes"],
            ["direct_catchup"],
        )
        self.assertEqual(statuses["direct"]["status"], "ok")
        self.assertEqual(statuses["direct"]["passes"]["initial"]["item_count"], 0)
        self.assertEqual(statuses["direct"]["passes"]["catchup"]["item_count"], 1)
        self.assertEqual(
            statuses["direct"]["passes"]["catchup"]["source_limits"],
            {"thebell_mna": 1},
        )
        self.assertEqual(
            statuses["direct"]["passes"]["catchup"][
                "sources_reaching_configured_limit"
            ],
            ["thebell_mna"],
        )

    def test_naver_pass_reports_queries_that_fill_the_api_page(self) -> None:
        naver = Mock()
        naver.fetch.return_value = [
            NewsItem(
                title=f"기사 {index}",
                url=f"https://example.co.kr/news/{index}",
                source="example.co.kr",
                origin="naver_news",
            )
            for index in range(100)
        ]

        items, status = _fetch_naver_pass(
            naver,
            ["기업 인수"],
            max_per_query=100,
            pass_name="initial",
        )

        self.assertEqual(len(items), 100)
        self.assertEqual(status["query_item_counts"], {"기업 인수": 100})
        self.assertEqual(
            status["queries_reaching_configured_limit"],
            ["기업 인수"],
        )

    def test_collection_pass_union_orders_portal_and_direct_passes(self) -> None:
        item = NewsItem(
            title="기사",
            url="https://example.com/article",
            source="example.com",
            metadata={
                "collection_passes": [
                    "dart",
                    "direct_catchup",
                    "catchup",
                    "direct_initial",
                    "initial",
                ]
            },
        )

        self.assertEqual(
            _collection_pass_union([item]),
            ["initial", "direct_initial", "catchup", "direct_catchup", "dart"],
        )

    def test_duplicate_article_keeps_all_query_and_pass_provenance(self) -> None:
        initial = NewsItem(
            title="한국투자금융지주, 카디프생명 인수 협상",
            url="https://example.com/article/1?utm_source=naver",
            source="example.com",
            origin="naver_news",
            metadata={
                "query": "기업 인수",
                "query_provenance": ["기업 인수"],
                "collection_passes": ["initial"],
            },
        )
        catchup = NewsItem(
            title=initial.title,
            url="https://example.com/article/1",
            source="example.com",
            origin="naver_news",
            metadata={
                "query": "SPA 체결 인수",
                "query_provenance": ["SPA 체결 인수"],
                "collection_passes": ["catchup"],
            },
        )

        _attach_collection_provenance([initial, catchup])

        expected_queries = ["기업 인수", "SPA 체결 인수"]
        self.assertEqual(initial.metadata["query_provenance"], expected_queries)
        self.assertEqual(catchup.metadata["query_provenance"], expected_queries)
        self.assertEqual(initial.metadata["collection_passes"], ["initial", "catchup"])
        self.assertEqual(catchup.metadata["collection_passes"], ["initial", "catchup"])

    def test_pipeline_writes_machine_readable_collection_audit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            briefing, outputs = run_pipeline("sample", Path(directory))
            payload = json.loads(
                outputs["collection_audit"].read_text(encoding="utf-8")
            )

        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["mode"], "sample")
        self.assertEqual(payload["counts"]["raw_collected"], len(payload["items"]))
        self.assertEqual(
            payload["counts"]["canonical_relevant"],
            len(briefing.items),
        )
        self.assertIn("item_outcome_counts", payload)
        self.assertIn("event_outcome_counts", payload)
        self.assertIn("collection", payload["source_statuses"])
        self.assertLessEqual(
            payload["collection_cutoff_at"],
            payload["generated_at"],
        )


if __name__ == "__main__":
    unittest.main()
