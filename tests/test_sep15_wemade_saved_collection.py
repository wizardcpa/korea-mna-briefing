from __future__ import annotations

import json
import re
import tempfile
import unittest
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline


FIXTURE = Path(__file__).parent / "fixtures" / "sep15_wemade_collector.json"


class September15WemadeSavedCollectionTest(unittest.TestCase):
    def test_all_saved_query_observations_preserve_real_update_without_false_closing(self):
        """Exercise raw query variants, historical comparison, gate and final UI together."""

        saved = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["items"]), 261)
        self.assertEqual(len({row["url"] for row in saved["items"]}), 56)
        self.assertTrue(any(row["title"].endswith("...") for row in saved["items"]))
        self.assertTrue(any("10월 30일" in row["title"] for row in saved["items"]))
        self.assertEqual(len(saved["provenance"]["collection_input_sha256"]), 64)
        start, cutoff, generated = (
            datetime.fromisoformat(saved[field])
            for field in ("collection_started_at", "collection_cutoff_at", "generated_at")
        )
        ticks = iter((start, cutoff))

        class CollectionClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return next(ticks, generated).astimezone(tz)

        class HistoryClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return generated.astimezone(tz)

        def samples():
            return [
                NewsItem(
                    title=row["title"], url=row["url"], source=row["source"],
                    published_at=datetime.fromisoformat(row["published_at"])
                    if row.get("published_at") else None,
                    raw_snippet=row.get("raw_snippet", ""),
                    origin=row.get("origin", "news_search"),
                    metadata=deepcopy(row.get("metadata", {})),
                )
                for row in saved["items"]
            ]

        def forbidden(*args, **kwargs):
            raise AssertionError("Saved collection replay attempted network or delivery")

        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder)
            ledger = root / "comparison-ledger.json"
            ledger.write_text(json.dumps(saved["ledger"], ensure_ascii=False), encoding="utf-8")
            ledger_before = ledger.read_bytes()
            stack.enter_context(patch("newsclipper.pipeline.sample_items", side_effect=samples))
            stack.enter_context(patch("newsclipper.pipeline.datetime", CollectionClock))
            stack.enter_context(patch("newsclipper.event_history.datetime", HistoryClock))
            for target in (
                "urllib.request.urlopen", "urllib.request.OpenerDirector.open",
                "socket.socket.connect", "socket.socket.connect_ex",
                "newsclipper.senders.telegram.send_telegram_message",
                "newsclipper.senders.email_sender.send_email_message",
                "newsclipper.delivery_receipt.write_telegram_delivery_receipt",
            ):
                stack.enter_context(patch(target, side_effect=forbidden))
            briefing, _ = run_pipeline(
                "sample", root / "preview", since_hours=saved["lookback_hours"],
                event_ledger_path=ledger,
            )
            self.assertEqual(ledger.read_bytes(), ledger_before)
            audit = json.loads((root / "preview" / "collection_audit.json").read_text(encoding="utf-8"))
            public = json.loads((root / "preview" / "briefing.json").read_text(encoding="utf-8"))
            message = (root / "preview" / "telegram.txt").read_text(encoding="utf-8")
            review = json.loads((root / "preview" / "review_queue.json").read_text(encoding="utf-8"))

        diagnostic = json.dumps({
            "events": audit["events"], "statuses": briefing.event_statuses,
            "deltas": briefing.event_fact_deltas,
            "delivered": briefing.delivered_event_facts,
            "review_reasons": [row["reason_codes"] for row in review["items"]],
        }, ensure_ascii=False)
        self.assertEqual(public["delivery_card_count"], 1, diagnostic)
        self.assertEqual(len(briefing.delivered_event_facts or {}), 1, diagnostic)
        delivered = set().union(*(set(facts) for facts in briefing.delivered_event_facts.values()))
        self.assertNotIn("status:completed", delivered, diagnostic)
        self.assertTrue(all("status:completed" not in facts for facts in briefing.event_facts.values()), diagnostic)
        self.assertNotEqual(public["delivery_cards"][0]["deal_status"], "completed", diagnostic)
        self.assertFalse(any(fact.startswith(("price:", "amount:")) for fact in delivered), diagnostic)
        self.assertFalse(re.search(r"\d[\d,.]*\s*억", message), message)
        self.assertNotIn("거래 완료", message)
        self.assertIn("위메이드", message)
        self.assertIn(public["delivery_cards"][0]["title"], {row["title"] for row in saved["items"]})
        self.assertIn("킹넷", message)
        self.assertIn("party:킹넷", delivered, diagnostic)
        self.assertRegex(message, r"킹넷[^<\n]*(?:합류|참여)")
        self.assertTrue(any(
            row.get("disposition") == "omit_amount"
            and "mixed_transaction_amount_roles" in row.get("reason_codes", [])
            for row in review["field_reviews"]
        ), diagnostic)
        self.assertEqual(review["items"], [], diagnostic)


if __name__ == "__main__":
    unittest.main()
