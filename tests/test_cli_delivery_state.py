from __future__ import annotations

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
        telegram.write_text("test briefing", encoding="utf-8")
        briefing = Briefing(
            generated_at=datetime.now(timezone.utc),
            items=[],
            top_items=[],
            display_event_ids=[],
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
        ]
        with (
            patch("sys.argv", argv),
            patch("newsclipper.cli._has_live_source_credentials", return_value=True),
            patch(
                "newsclipper.cli.run_pipeline",
                return_value=(briefing, {"telegram": telegram}),
            ),
            patch(
                "newsclipper.cli.send_telegram_message",
                side_effect=send_side_effect,
                return_value=[{"ok": True}],
            ),
            patch("newsclipper.cli.record_sent_events") as record,
        ):
            if send_side_effect is None:
                self.assertEqual(main(), 0)
            else:
                with self.assertRaises(type(send_side_effect)):
                    main()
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
