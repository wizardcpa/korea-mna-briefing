"""Independent editorial groups checked from real multi-query collector input."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline

FIXTURE = Path(__file__).parent / "fixtures/sep15_collector_subset.json"


class September15RawPipelineTest(unittest.TestCase):
    def test_repeated_search_snippets_produce_one_card_per_reviewed_event(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        as_of = datetime.fromisoformat(fixture["as_of"])
        items = [NewsItem(
            title=r["title"], url=r["url"], source=r["source"],
            published_at=datetime.fromisoformat(r["published_at"]) if r.get("published_at") else None,
            raw_snippet=r.get("raw_snippet", ""), origin=r.get("origin", "news_search"),
            metadata=deepcopy(r.get("metadata", {})),
        ) for r in fixture["items"]]

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return as_of.astimezone(tz)

        with tempfile.TemporaryDirectory() as directory, patch(
            "newsclipper.pipeline.sample_items", return_value=items
        ), patch("newsclipper.pipeline.datetime", Clock), patch(
            "socket.socket.connect", side_effect=AssertionError("No network in collector replay")
        ), patch(
            "newsclipper.senders.telegram.send_telegram_message", side_effect=AssertionError("No delivery in collector replay")
        ):
            root = Path(directory)
            briefing, paths = run_pipeline("sample", root / "preview", since_hours=fixture["lookback_hours"], event_ledger_path=root / "history.json")
            cards = json.loads(paths["json"].read_text(encoding="utf-8"))["delivery_cards"]
            self.assertFalse((root / "history.json").exists())
            for subject, minimum_articles in (("타임월드", 7), ("YTN", 45), ("SK스토아", 5), ("넥스플렉스", 1)):
                with self.subTest(subject=subject):
                    group = [card for card in cards if subject in card["title"]]
                    self.assertEqual(len(group), 1, [(c["title"], c["event_id"]) for c in group])
                    # Dropping all but one source must not masquerade as a merge.
                    self.assertGreaterEqual(group[0]["article_count"], minimum_articles)
                    if subject in {"YTN", "SK스토아"}:
                        self.assertNotEqual(group[0]["deal_status"], "failed")
                        facts = set(briefing.event_facts[group[0]["event_id"]])
                        self.assertNotIn("status:failed", facts)
                        self.assertNotIn("status:regulatory-approved", facts)
                    if subject == "SK스토아":
                        self.assertNotIn("price:1100억원", facts)
            self.assertFalse(any("집중 코칭" in card["title"] for card in cards))
            self.assertTrue(any("이에스티" in card["title"] for card in cards))


if __name__ == "__main__":
    unittest.main()
