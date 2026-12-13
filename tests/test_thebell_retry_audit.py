from contextlib import redirect_stdout
import http.client
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from newsclipper import registry_maintenance
from newsclipper.pipeline import _fetch_direct_pass
from newsclipper.sources import direct


class TheBellRetryTests(unittest.TestCase):
    config = {"name": "thebell_mna", "type": "thebell_mna", "page_count": 2,
              "max_items": 60, "url": "https://www.thebell.co.kr/front/newslist.asp?code=0103"}

    def test_catchup_recovers_disconnect_on_same_page_without_duplicate_articles(self):
        def card(key):
            return (f'<dl><a href="/front/newsview.asp?code=0103&amp;key={key}">'
                    f'<dt>인수 기사 {key}</dt></a><dd><span class="date">'
                    '2026-12-11 08:08:00</span></dd></dl>')

        earlier, latest = card("202612110001"), card("202612110002")
        with patch.object(direct, "_fetch_text", side_effect=[
            earlier, http.client.RemoteDisconnected(), latest + earlier
        ]) as fetch, patch.object(direct.clock, "sleep") as sleep:
            items, audit = _fetch_direct_pass(direct.DirectSourceClient(), [self.config], pass_name="catchup")
        self.assertEqual([item.metadata["direct_source_page"] for item in items], [1, 2])
        self.assertEqual(fetch.call_args_list[1].args, fetch.call_args_list[2].args)
        self.assertNotEqual(fetch.call_args_list[0].args, fetch.call_args_list[1].args)
        self.assertEqual(audit["status"], "ok")
        self.assertEqual(audit["source_fetch_statuses"]["thebell_mna"]["retry_count"], 1)
        sleep.assert_called_once()

    def test_two_failures_on_first_page_visible_in_catchup_without_erasing_initial(self):
        client = direct.DirectSourceClient()
        with patch.object(direct, "_fetch_text", side_effect=["", "", http.client.RemoteDisconnected(),
                                                             URLError(TimeoutError("token=private"))]) as fetch, \
                patch.object(direct.clock, "sleep"):
            _, initial = _fetch_direct_pass(client, [self.config], pass_name="initial")
            items, final = _fetch_direct_pass(client, [self.config], pass_name="catchup")
        self.assertEqual(fetch.call_count, 4)
        self.assertEqual(initial["source_fetch_statuses"]["thebell_mna"]["status"], "ok")
        self.assertEqual([item.origin for item in items], ["system_error"])
        status = final["source_fetch_statuses"]["thebell_mna"]
        self.assertEqual((status["status"], status["retry_count"], status["retry_exhausted"]), ("failed", 1, 1))
        self.assertEqual((status["failed_page"], status["pages_fetched"]), (1, 0))
        self.assertNotIn("private", json.dumps(final))
        lines, degraded = registry_maintenance.report_collection_quality(
            {"source_statuses": {"direct": {"passes": {"initial": initial, "catchup": final}}}}, {})
        self.assertTrue(degraded)
        self.assertIn("최종 추가 수집 · 실패 · 페이지 0/2 · 수집 0건 · 재시도 1회 · 재시도 소진 1건", lines[1])

    def test_retry_uses_only_remaining_page_budget(self):
        with patch.object(direct, "_fetch_text", side_effect=[TimeoutError(), "ok"]) as fetch, \
                patch.object(direct.clock, "monotonic", side_effect=[100, 110, 110.5]), \
                patch.object(direct.clock, "sleep") as sleep:
            stats = {}
            self.assertEqual(direct._fetch_thebell_page("url", stats), "ok")
        self.assertEqual(stats, {"retry_count": 1})
        self.assertEqual([call.kwargs["timeout"] for call in fetch.call_args_list], [10, 9.5])
        sleep.assert_called_once_with(0.5)

    def test_slow_drip_or_truncated_body_never_yields_a_partial_listing(self):
        with patch.object(direct.urllib.request, "urlopen") as open_url:
            body = open_url.return_value.__enter__.return_value
            body.read1.return_value = b"<dl>"
            with patch.object(direct.clock, "monotonic", side_effect=[0, 1, 7, 11]):
                with self.assertRaises(TimeoutError):
                    direct._fetch_text("https://example.org/", timeout=10)
            self.assertEqual(body.read1.call_count, 2)
            body.read1.side_effect = [b"<dl>", b""]
            body.length = 30
            with self.assertRaises(http.client.IncompleteRead):
                direct._fetch_text("https://example.org/", timeout=10)

    def test_permanent_failure_or_long_retry_after_does_not_repeat(self):
        for error, stats in [
            (HTTPError("url", 403, "", {}, None), {}),
            (HTTPError("url", 429, "", {"Retry-After": "240"}, None), {"retry_budget_skipped": 1}),
        ]:
            with self.subTest(error=error), patch.object(direct, "_fetch_text", side_effect=error) as fetch, \
                    patch.object(direct.clock, "sleep") as sleep:
                counters = {}
                with self.assertRaises(HTTPError):
                    direct._fetch_thebell_page("url", counters)
                fetch.assert_called_once()
                sleep.assert_not_called()
                self.assertEqual(counters, stats)

    def test_old_first_page_failure_and_visible_quality_counts_reach_actions_summary(self):
        phase = {"official_registry": {"services": {}}}
        audit = {"source_statuses": {"direct": {"passes": {
                    "catchup": {"failures": [{"source": "thebell_mna", "error": "private"}]},
                }}, "geography_enrichment": phase, "target_market_recheck": phase},
                 "quality_review": [{"reason_codes": ["article_fallback_transaction_identity", "invalid_identity_subject"]},
                                    {"reason_codes": ["semantic_duplicate"]}]}
        with TemporaryDirectory() as tmp:
            audit_path, brief_path, summary = (Path(tmp) / name for name in ("collection_audit.json", "briefing.json", "summary"))
            audit_path.write_text(json.dumps(audit))
            brief_path.write_text(json.dumps({"delivery_cards": [{"public_section": "M&A · 지역 확인 중"},
                                                                  {"public_section": "해외 M&A"}]}))
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), \
                    patch("sys.argv", ["maintenance", "--audit", str(audit_path)]), redirect_stdout(io.StringIO()) as out:
                registry_maintenance.main()
            self.assertIn("::warning::더벨 M&A", out.getvalue())
            report = summary.read_text()
            self.assertIn("더벨 최종 추가 수집 · 실패", report)
            self.assertIn("발송 선정 2건 · M&A 대상 지역 확인 중 1건", report)
            self.assertIn("품질 검토 보류 2건 · 거래 식별 사유 포함 1건", report)
            self.assertNotIn("private", report + out.getvalue())
