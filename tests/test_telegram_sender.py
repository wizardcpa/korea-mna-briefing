from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from newsclipper.senders.telegram import _split_message, send_telegram_message


class TelegramSenderTest(unittest.TestCase):
    def test_rejects_bot_id_without_secret(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "1234567890",
            "TELEGRAM_CHAT_ID": "759999067",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, "full token"):
                send_telegram_message("hello")

    def test_splits_long_messages(self) -> None:
        chunks = _split_message("line\n" * 2000)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 3800 for chunk in chunks))

    def test_sends_multiple_chunks(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
            "TELEGRAM_CHAT_ID": "759999067",
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"ok": true}'
        with patch.dict(os.environ, env, clear=True), patch("urllib.request.urlopen", return_value=response) as urlopen:
            send_telegram_message("line\n" * 2000)
        self.assertGreater(urlopen.call_count, 1)

    def test_http_success_with_telegram_error_is_not_treated_as_sent(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
            "TELEGRAM_CHAT_ID": "759999067",
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"ok": false, "description": "Bad Request"}'
        with patch.dict(os.environ, env, clear=True), patch(
            "urllib.request.urlopen",
            return_value=response,
        ):
            with self.assertRaisesRegex(RuntimeError, "Telegram rejected"):
                send_telegram_message("hello")


if __name__ == "__main__":
    unittest.main()

