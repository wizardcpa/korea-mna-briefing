from __future__ import annotations

import os
import json
import unittest
import urllib.parse
from unittest.mock import MagicMock, patch

from newsclipper.senders.telegram import (
    _split_message,
    _visible_utf16_length,
    send_telegram_message,
)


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
        total = len(chunks)
        self.assertTrue(
            all(
                _visible_utf16_length(f"[{index}/{total}]\n{chunk}") <= 3800
                for index, chunk in enumerate(chunks, 1)
            )
        )

    def test_hidden_link_targets_do_not_force_an_unnecessary_split(self) -> None:
        long_target = "https://example.com/?q=" + ("x" * 1700)
        links = "\n".join(
            f'<a href="{long_target}{index}">기사 {index}</a>'
            for index in range(3)
        )
        text = "오늘의 M&amp;A 브리핑\n2026-07-21 KST\n" + links

        self.assertGreater(len(text), 3800)
        self.assertLess(_visible_utf16_length(text), 3800)
        self.assertEqual(_split_message(text), [text])

    def test_utf16_length_treats_astral_characters_as_two_units(self) -> None:
        self.assertEqual(_visible_utf16_length("A😀B"), 4)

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

    def test_uses_current_link_preview_options(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"ok": true}'
        with patch("urllib.request.urlopen", return_value=response) as urlopen:
            send_telegram_message(
                '<a href="https://example.com">기사</a>',
                token="1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
                chat_id="759999067",
            )

        request = urlopen.call_args.args[0]
        payload = urllib.parse.parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["parse_mode"], ["HTML"])
        self.assertNotIn("disable_web_page_preview", payload)
        self.assertEqual(
            json.loads(payload["link_preview_options"][0]),
            {"is_disabled": True},
        )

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

