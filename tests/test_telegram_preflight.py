from __future__ import annotations

import io
import json
import os
import textwrap
import unittest
import urllib.error
from contextlib import ExitStack, redirect_stdout
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from newsclipper.senders.telegram import check_telegram_chat_access, send_telegram_message


TOKEN = "123456:fake_test_secret"
CHAT = "@test_channel"
SUCCESS = {"ok": True, "result": {"id": -100123}}


def response(payload):
    mocked = MagicMock()
    mocked.__enter__.return_value = mocked
    mocked.read.return_value = json.dumps(payload).encode("utf-8")
    return mocked


def http_error(code, payload=None):
    return urllib.error.HTTPError(
        f"https://api.telegram.org/bot{TOKEN}/getChat", code, TOKEN, {},
        io.BytesIO(json.dumps(payload or {}).encode("utf-8")),
    )


class TelegramPreflightTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.output = io.StringIO()
        self.stack.enter_context(redirect_stdout(self.output))
        self.stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.urlopen = self.stack.enter_context(patch("urllib.request.urlopen"))
        self.sleep = self.stack.enter_context(patch("newsclipper.senders.telegram.time.sleep"))

    def check(self):
        return check_telegram_chat_access(TOKEN, CHAT)

    def test_success_uses_only_read_only_channel_query(self):
        self.urlopen.return_value = response(SUCCESS)
        self.assertTrue(self.check())
        self.urlopen.assert_called_once_with(
            f"https://api.telegram.org/bot{TOKEN}/getChat?chat_id=%40test_channel", timeout=15,
        )
        self.sleep.assert_not_called()

    def test_uses_environment_credentials(self):
        self.urlopen.return_value = response(SUCCESS)
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": CHAT}):
            self.assertTrue(check_telegram_chat_access())

    def test_missing_or_invalid_credentials_fail_before_network(self):
        for token, chat in ((None, CHAT), (TOKEN, None), ("123456", CHAT)):
            with self.subTest(token=token, chat=chat), self.assertRaises(RuntimeError):
                check_telegram_chat_access(token, chat)
        self.urlopen.assert_not_called()

    def test_today_read_timeout_is_retried_and_recovers(self):
        self.urlopen.side_effect = [TimeoutError("The read operation timed out"), response(SUCCESS)]
        self.assertTrue(self.check())
        self.assertEqual(self.urlopen.call_count, 2)
        self.sleep.assert_called_once_with(2)

    def test_timeout_exhaustion_defers_without_claiming_success(self):
        self.urlopen.side_effect = TimeoutError(TOKEN)
        self.assertFalse(self.check())
        self.assertEqual(self.urlopen.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(2), call(4)])
        text = self.output.getvalue()
        self.assertIn("connectivity is unverified", text)
        self.assertNotIn("check passed", text)
        self.assertNotIn(TOKEN, text)

    def test_success_on_last_attempt_does_not_add_a_final_wait(self):
        self.urlopen.side_effect = [TimeoutError(), http_error(503), response(SUCCESS)]
        self.assertTrue(self.check())
        self.assertEqual(self.urlopen.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(2), call(4)])

    def test_service_unavailability_and_invalid_response_exhaustion_defer(self):
        for failures in ([http_error(503) for _ in range(3)],
                         [response({"ok": False, "error_code": 503}) for _ in range(3)],
                         [response([]) for _ in range(3)]):
            with self.subTest(failure=type(failures[0]).__name__):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = failures
                self.assertFalse(self.check())
                self.assertEqual(self.urlopen.call_count, 3)

    def test_transient_transport_and_response_errors_recover(self):
        bad_encoding = response({})
        bad_encoding.read.return_value = b"\xff"
        invalid_json = response({})
        invalid_json.read.return_value = b"<html>temporary outage</html>"
        read_timeout = response({})
        read_timeout.read.side_effect = TimeoutError(TOKEN)
        failures = [urllib.error.URLError(TOKEN), ConnectionResetError(TOKEN),
                    RemoteDisconnected(TOKEN), IncompleteRead(b"{"),
                    invalid_json, bad_encoding, read_timeout,
                    response([]), response({"ok": True}), response({"ok": "true"})]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = [failure, response(SUCCESS)]
                self.assertTrue(self.check())
                self.assertEqual(self.urlopen.call_count, 2)
        self.assertNotIn(TOKEN, self.output.getvalue())

    def test_transient_http_statuses_recover(self):
        for code in (408, 425, 429, 500, 502, 503, 504):
            with self.subTest(code=code):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = [http_error(code), response(SUCCESS)]
                self.assertTrue(self.check())
                self.assertEqual(self.urlopen.call_count, 2)

    def test_permanent_http_errors_stop_immediately_and_redact_details(self):
        for code in (400, 401, 403, 404):
            with self.subTest(code=code):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = http_error(code, {"description": TOKEN})
                with self.assertRaisesRegex(RuntimeError, f"HTTP {code}") as caught:
                    self.check()
                self.assertNotIn(TOKEN, str(caught.exception))
                self.assertEqual(self.urlopen.call_count, 1)
        self.sleep.assert_not_called()

    def test_http_200_api_errors_preserve_auth_failure(self):
        for code in (400, 401, 403, None, TOKEN):
            with self.subTest(code=code):
                self.urlopen.return_value = response({"ok": False, "error_code": code, "description": TOKEN})
                with self.assertRaisesRegex(RuntimeError, "API error") as caught:
                    self.check()
                self.assertNotIn(TOKEN, str(caught.exception))
        self.sleep.assert_not_called()

    def test_api_transient_failure_recovers_with_retry_after(self):
        self.urlopen.side_effect = [
            response({"ok": False, "error_code": 429, "parameters": {"retry_after": 7}}), response(SUCCESS),
        ]
        self.assertTrue(self.check())
        self.sleep.assert_called_once_with(7)

    def test_http_retry_after_and_long_flood_wait_are_bounded(self):
        self.urlopen.side_effect = [http_error(429, {"parameters": {"retry_after": 6}}), response(SUCCESS)]
        self.assertTrue(self.check())
        self.sleep.assert_called_once_with(6)
        self.sleep.reset_mock()
        self.urlopen.reset_mock()
        self.urlopen.side_effect = http_error(429, {"parameters": {"retry_after": 120}})
        self.assertFalse(self.check())
        self.urlopen.assert_called_once()
        self.sleep.assert_not_called()

    def test_permanent_failure_after_timeout_still_stops(self):
        self.urlopen.side_effect = [TimeoutError(), http_error(403)]
        with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
            self.check()
        self.assertEqual(self.urlopen.call_count, 2)

    def test_send_timeout_is_not_retried_by_read_only_policy(self):
        self.urlopen.side_effect = TimeoutError("Delivery outcome unknown")
        with self.assertRaises(TimeoutError):
            send_telegram_message("test", TOKEN, CHAT)
        self.urlopen.assert_called_once()
        self.assertEqual(self.urlopen.call_args.args[0].get_method(), "POST")
        self.sleep.assert_not_called()

    def test_workflow_uses_checked_helper_and_continues_after_probe_timeout(self):
        # Execute the actual checked-in Python step with fake responses. No
        # credential, collection, send, or workflow dispatch is involved.
        workflow = (Path(__file__).parents[1] / ".github/workflows/daily-briefing.yml").read_text(encoding="utf-8")
        step = workflow.split("      - name: Validate external API access\n", 1)[1].split("\n      - name:", 1)[0]
        script = textwrap.dedent(step.split("python - <<'PY'\n", 1)[1].rsplit("          PY", 1)[0])
        env = {"NAVER_CLIENT_ID": "fake", "NAVER_CLIENT_SECRET": "fake",
               "DART_API_KEY": "fake", "TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": CHAT}
        self.urlopen.side_effect = [response({"items": []}), response({"status": "013"}),
                                   TimeoutError(), TimeoutError(), TimeoutError()]
        with patch.dict(os.environ, env):
            exec(compile(script, "daily-briefing-api-check", "exec"), {})
        self.assertEqual(self.urlopen.call_count, 5)
        self.assertIn("check deferred", self.output.getvalue())
        self.assertNotIn("sendMessage", str(self.urlopen.call_args_list))


if __name__ == "__main__":
    unittest.main()
