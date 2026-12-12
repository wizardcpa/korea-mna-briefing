from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.cli import main
from newsclipper.event_history import EventLedgerError, record_sent_events
from newsclipper.models import Briefing


class ResendBaselineTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.current = self.root / "current.json"
        self.baseline = self.root / "baseline.json"
        self.ledger_bytes = json.dumps({"version": 1, "updated_at": None, "events": {}}).encode()
        self.current.write_bytes(self.ledger_bytes)
        self.baseline.write_bytes(self.ledger_bytes)
        self.telegram = self.root / "telegram.txt"
        self.telegram.write_text("M&amp;A 브리핑\n\n수정본", encoding="utf-8")
        self.briefing = Briefing(
            generated_at=datetime.now(timezone.utc), items=[], top_items=[],
            display_event_ids=[], delivered_event_facts={},
        )
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        # Live delivery exits early on weekends and Korean holidays. These tests
        # exercise resend and ledger behavior, not the calendar gate, so the gate
        # is pinned to a business day rather than following the run date.
        self.stack.enter_context(patch("newsclipper.cli.non_business_day_reason", return_value=""))
        self.stack.enter_context(patch("newsclipper.cli.load_dotenv"))
        self.stack.enter_context(patch("newsclipper.cli._has_live_source_credentials", return_value=True))
        self.pipeline = self.stack.enter_context(patch(
            "newsclipper.cli.run_pipeline", return_value=(self.briefing, {"telegram": self.telegram}),
        ))
        self.sender = self.stack.enter_context(patch(
            "newsclipper.cli.send_telegram_message", return_value=[{"ok": True}],
        ))
        self.record = self.stack.enter_context(patch(
            "newsclipper.cli.record_sent_events", wraps=record_sent_events,
        ))
        self.receipt = self.stack.enter_context(patch("newsclipper.cli.write_telegram_delivery_receipt"))

    def invoke(self, *extra, mode="live", event_ledger=None):
        arguments = [
            "newsclipper", "--mode", mode, "--event-ledger",
            str(self.current) if event_ledger is None else event_ledger,
            "--out", str(self.root / "output"), *extra,
        ]
        with patch("sys.argv", arguments):
            return main()

    def test_success_compares_baseline_but_records_current_ledger(self):
        self.assertEqual(self.invoke(
            "--comparison-event-ledger", str(self.baseline), "--send-telegram",
            "--delivery-receipt", str(self.root / "receipt.json"),
        ), 0)
        self.assertEqual(self.pipeline.call_args.kwargs["event_ledger_path"], self.baseline)
        self.sender.assert_called_once()
        self.receipt.assert_called_once()
        self.record.assert_called_once_with(self.briefing, self.current)
        self.assertEqual(self.baseline.read_bytes(), self.ledger_bytes)
        self.assertIsNotNone(json.loads(self.current.read_text())["updated_at"])

    def test_preview_changes_neither_ledger(self):
        self.invoke("--comparison-event-ledger", str(self.baseline))
        self.assertEqual(self.pipeline.call_args.kwargs["event_ledger_path"], self.baseline)
        self.sender.assert_not_called()
        self.record.assert_not_called()
        self.assertEqual(self.baseline.read_bytes(), self.ledger_bytes)
        self.assertEqual(self.current.read_bytes(), self.ledger_bytes)

    def test_failed_send_does_not_record_receipt_or_ledger(self):
        self.sender.side_effect = RuntimeError("Telegram rejected the message")
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            self.invoke(
                "--comparison-event-ledger", str(self.baseline), "--send-telegram",
                "--delivery-receipt", str(self.root / "receipt.json"),
            )
        self.record.assert_not_called()
        self.receipt.assert_not_called()
        self.assertEqual(self.baseline.read_bytes(), self.ledger_bytes)
        self.assertEqual(self.current.read_bytes(), self.ledger_bytes)

    def test_send_timeout_does_not_record_receipt_or_ledger(self):
        self.sender.side_effect = TimeoutError("Delivery outcome unknown")
        with self.assertRaises(TimeoutError):
            self.invoke(
                "--send-telegram", "--delivery-receipt", str(self.root / "receipt.json"),
            )
        self.sender.assert_called_once()
        self.record.assert_not_called()
        self.receipt.assert_not_called()
        self.assertEqual(self.current.read_bytes(), self.ledger_bytes)

    def test_missing_baseline_fails_before_generation_or_send(self):
        with self.assertRaisesRegex(ValueError, "existing ledger"):
            self.invoke("--comparison-event-ledger", str(self.root / "missing.json"), "--send-telegram")
        self.pipeline.assert_not_called()
        self.sender.assert_not_called()
        self.record.assert_not_called()

    def test_invalid_baseline_fails_before_generation_or_send(self):
        self.baseline.write_text('{"version": 999, "events": {}}', encoding="utf-8")
        with self.assertRaises(EventLedgerError):
            self.invoke("--comparison-event-ledger", str(self.baseline), "--send-telegram")
        self.pipeline.assert_not_called()
        self.sender.assert_not_called()

    def test_comparison_requires_live_mode(self):
        with self.assertRaisesRegex(ValueError, "requires live mode"):
            self.invoke("--comparison-event-ledger", str(self.baseline), mode="sample")
        self.pipeline.assert_not_called()

    def test_invalid_recording_ledger_fails_before_generation_or_send(self):
        self.current.write_text("not a valid ledger", encoding="utf-8")
        with self.assertRaises(EventLedgerError):
            self.invoke("--comparison-event-ledger", str(self.baseline), "--send-telegram")
        self.pipeline.assert_not_called()
        self.sender.assert_not_called()
        self.record.assert_not_called()

    def test_comparison_requires_operational_history(self):
        with self.assertRaisesRegex(ValueError, "enabled --event-ledger"):
            self.invoke("--comparison-event-ledger", str(self.baseline), event_ledger="")
        self.pipeline.assert_not_called()

    def test_comparison_cannot_overwrite_itself(self):
        with self.assertRaisesRegex(ValueError, "must be separate"):
            self.invoke("--comparison-event-ledger", str(self.current), "--send-telegram")
        self.pipeline.assert_not_called()
        self.sender.assert_not_called()

    def test_normal_live_invocation_keeps_existing_ledger_behavior(self):
        self.invoke("--send-telegram")
        self.assertEqual(self.pipeline.call_args.kwargs["event_ledger_path"], self.current)
        self.record.assert_called_once_with(self.briefing, self.current)


if __name__ == "__main__":
    unittest.main()
