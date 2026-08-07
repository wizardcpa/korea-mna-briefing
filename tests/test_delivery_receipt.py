from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from newsclipper.delivery_receipt import write_telegram_delivery_receipt
from newsclipper.senders.telegram import (
    prepare_telegram_messages,
    visible_utf16_length,
)


class DeliveryReceiptTest(unittest.TestCase):
    def test_receipt_contains_exact_payloads_without_chat_secrets(self) -> None:
        source_text = "M&amp;A 브리핑\n\n<b>[국내 M&A]</b>\n1. 테스트"
        messages = prepare_telegram_messages(source_text)
        sent_at = datetime(2026, 8, 8, 8, 3, tzinfo=timezone.utc)
        responses = [
            {
                "ok": True,
                "result": {
                    "message_id": 314,
                    "date": int(sent_at.timestamp()),
                    "chat": {"id": -1001234567890},
                },
            }
        ]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt_path = root / "2026-08-08" / "12345.json"
            latest_path = root / "latest.json"
            receipt = write_telegram_delivery_receipt(
                receipt_path,
                source_text=source_text,
                sent_messages=messages,
                responses=responses,
                briefing_date="2026-08-08",
                generated_at=sent_at,
                event_ids=["event:deal:test|acquisition"],
                delivered_event_facts={
                    "event:deal:test|acquisition": ["stage:confirmed"]
                },
                latest_path=latest_path,
                receipt_reference=(
                    ".delivery-receipts/2026-08-08/12345.json"
                ),
                run_context={
                    "repository": "wizardcpa/korea-mna-briefing",
                    "run_id": "12345",
                    "workflow": "Daily Korean M&A Briefing",
                    "event": "workflow_dispatch",
                    "source_sha": "abc123",
                    "destination": "@mna_news_daily",
                    "run_url": "https://github.com/example/actions/runs/12345",
                },
            )

            stored = json.loads(receipt_path.read_text(encoding="utf-8"))
            latest = json.loads(latest_path.read_text(encoding="utf-8"))

        self.assertEqual(stored, receipt)
        self.assertEqual(stored["status"], "delivered")
        self.assertEqual(stored["delivery"]["message_count"], 1)
        self.assertEqual(
            stored["delivery"]["messages"][0]["text"],
            source_text,
        )
        self.assertEqual(
            stored["delivery"]["messages"][0]["telegram_message_id"],
            314,
        )
        self.assertEqual(stored["destination"], "@mna_news_daily")
        self.assertEqual(
            stored["artifact"]["name"],
            "ma-briefing-12345",
        )
        self.assertEqual(
            latest["receipt_path"],
            ".delivery-receipts/2026-08-08/12345.json",
        )
        self.assertEqual(
            latest["receipt_sha256"],
            hashlib.sha256(
                (json.dumps(stored, ensure_ascii=False, indent=2) + "\n").encode(
                    "utf-8"
                )
            ).hexdigest(),
        )
        serialized = json.dumps(stored, ensure_ascii=False)
        self.assertNotIn("-1001234567890", serialized)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", serialized)

    def test_multipart_receipt_matches_sender_payloads(self) -> None:
        source_text = "line\n" * 2000
        messages = prepare_telegram_messages(source_text)
        self.assertGreater(len(messages), 1)
        responses = [
            {
                "ok": True,
                "result": {
                    "message_id": 400 + index,
                    "date": 1786150800 + index,
                },
            }
            for index in range(len(messages))
        ]

        with tempfile.TemporaryDirectory() as directory:
            receipt_path = Path(directory) / "receipt.json"
            receipt = write_telegram_delivery_receipt(
                receipt_path,
                source_text=source_text,
                sent_messages=messages,
                responses=responses,
                briefing_date="2026-08-08",
                generated_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
            )

        stored_messages = receipt["delivery"]["messages"]
        self.assertEqual(
            [row["text"] for row in stored_messages],
            messages,
        )
        self.assertEqual(
            receipt["delivery"]["message_id_capture"],
            "captured",
        )
        self.assertTrue(
            all(visible_utf16_length(row["text"]) <= 3800 for row in stored_messages)
        )
        self.assertTrue(messages[0].startswith(f"[1/{len(messages)}]\n"))

    def test_response_count_mismatch_does_not_write_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            receipt_path = Path(directory) / "receipt.json"
            with self.assertRaisesRegex(ValueError, "one API response"):
                write_telegram_delivery_receipt(
                    receipt_path,
                    source_text="test",
                    sent_messages=["test"],
                    responses=[],
                    briefing_date="2026-08-08",
                    generated_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
                )
            self.assertFalse(receipt_path.exists())

    def test_unsuccessful_response_does_not_write_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            receipt_path = Path(directory) / "receipt.json"
            with self.assertRaisesRegex(ValueError, "successful API response"):
                write_telegram_delivery_receipt(
                    receipt_path,
                    source_text="test",
                    sent_messages=["test"],
                    responses=[{"ok": False}],
                    briefing_date="2026-08-08",
                    generated_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
                )
            self.assertFalse(receipt_path.exists())

    def test_empty_delivery_does_not_write_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            receipt_path = Path(directory) / "receipt.json"
            with self.assertRaisesRegex(ValueError, "at least one"):
                write_telegram_delivery_receipt(
                    receipt_path,
                    source_text="",
                    sent_messages=[],
                    responses=[],
                    briefing_date="2026-08-08",
                    generated_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
                )
            self.assertFalse(receipt_path.exists())


if __name__ == "__main__":
    unittest.main()
