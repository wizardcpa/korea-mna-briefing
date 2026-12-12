from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.cli import main
from newsclipper.models import Briefing


class CliDeliveryStateTest(unittest.TestCase):
    def _run(self, directory: str, send_side_effect: Exception | None):
        root = Path(directory)
        telegram = root / "telegram.txt"
        receipt = root / "receipts" / "receipt.json"
        latest_receipt = root / "receipts" / "latest.json"
        telegram.write_text("test briefing", encoding="utf-8")
        briefing = Briefing(
            generated_at=datetime.now(timezone.utc),
            items=[],
            top_items=[],
            display_event_ids=["event:test"],
            delivered_event_facts={"event:test": ["stage:confirmed"]},
        )
        argv = [
            "newsclipper",
            "--mode",
            "live",
            "--out",
            str(root / "output"),
            "--event-ledger",
            str(root / "events.json"),
            "--send-telegram",
            "--delivery-receipt",
            str(receipt),
            "--delivery-receipt-latest",
            str(latest_receipt),
        ]
        with (
            patch("sys.argv", argv),
            # Live delivery exits early on weekends and Korean holidays. This test
            # covers receipt and ledger state, not the calendar gate, so it pins
            # the gate to a business day instead of depending on the run date.
            patch("newsclipper.cli.non_business_day_reason", return_value=""),
            patch("newsclipper.cli._has_live_source_credentials", return_value=True),
            patch(
                "newsclipper.cli.run_pipeline",
                return_value=(briefing, {"telegram": telegram}),
            ),
            patch(
                "newsclipper.cli.send_telegram_message",
                side_effect=send_side_effect,
                return_value=[
                    {
                        "ok": True,
                        "result": {
                            "message_id": 101,
                            "date": 1786150800,
                        },
                    }
                ],
            ),
            patch("newsclipper.cli.record_sent_events") as record,
        ):
            if send_side_effect is None:
                self.assertEqual(main(), 0)
                self.assertTrue(receipt.exists())
                self.assertTrue(latest_receipt.exists())
                payload = json.loads(receipt.read_text(encoding="utf-8"))
                self.assertEqual(
                    payload["delivery"]["messages"][0]["text"],
                    "test briefing",
                )
                self.assertEqual(
                    payload["briefing"]["event_ids"],
                    ["event:test"],
                )
                self.assertEqual(
                    payload["briefing"]["delivered_event_facts"],
                    {"event:test": ["stage:confirmed"]},
                )
            else:
                with self.assertRaises(type(send_side_effect)):
                    main()
                self.assertFalse(receipt.exists())
                self.assertFalse(latest_receipt.exists())
            return record

    def test_failed_send_does_not_advance_event_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            record = self._run(directory, RuntimeError("send failed"))
        record.assert_not_called()

    def test_successful_send_advances_event_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            record = self._run(directory, None)
        record.assert_called_once()


if __name__ == "__main__":
    unittest.main()
