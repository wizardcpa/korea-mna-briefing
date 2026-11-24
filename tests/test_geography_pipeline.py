"""Real saved observations must acquire country evidence before selection."""
import json
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.cli import main
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import run_pipeline


AS_OF = datetime.fromisoformat("2026-10-13T08:10:00+09:00")
FIXTURE = Path(__file__).parent / "fixtures" / "oct13_geography_history_raw.json"


class SnapshotClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return AS_OF.astimezone(tz)


class GeographyPipelineTest(unittest.TestCase):
    def test_sample_enriches_before_selection_and_preserves_collector_input(self):
        rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["items"]
        items = [NewsItem(**{**deepcopy(row), "published_at": datetime.fromisoformat(row["published_at"])})
                 for row in rows]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "geography.json"
            cache.write_text("sample must not read or write this", encoding="utf-8")
            with (
                patch("newsclipper.pipeline.sample_items", return_value=items),
                patch("newsclipper.pipeline.datetime", SnapshotClock),
                patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("No network in replay")),
            ):
                briefing, outputs = run_pipeline(
                    "sample", root / "preview", event_ledger_path=root / "events.json",
                    geography_cache_path=cache,
                )
            payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
            cards = payload["delivery_cards"]
            self.assertEqual(len(cards), 2)
            self.assertEqual({c["event_id"] for c in cards}, {
                "event:ownership-transfer:완미족발", "event:ownership-transfer:유심사",
            })
            self.assertTrue(all(c["public_geography"] == "korea_related" for c in cards), cards)
            text = outputs["telegram"].read_text(encoding="utf-8")
            # Both verified targets are Korean even though a counterparty is
            # unresolved. Keep the older direction for selection, not display.
            self.assertEqual({(c["public_section"], c["target_market"]["country"]) for c in cards},
                             {("국내 M&A", "KR")})
            self.assertIn("[국내 M&amp;A]", text)
            # The domestic section already states the target market; the
            # card keeps the evidence in JSON without repeating it in text.
            self.assertEqual(text.count("대상 지역: 한국"), 0)
            self.assertNotIn("[한국 연계 M&amp;A]", text)
            self.assertNotIn("지역 미확정", text)
            original = json.loads(outputs["collection_input"].read_text(encoding="utf-8"))["items"]
            self.assertEqual(original, rows)
            self.assertIn("geography_enrichment", briefing.source_statuses)
            self.assertFalse((root / "events.json").exists())
            self.assertEqual(cache.read_text(encoding="utf-8"), "sample must not read or write this")

    def test_cli_cache_is_opt_in_and_only_used_in_live_mode(self):
        for mode, option, expected in (
            ("sample", "cache.json", None), ("live", "", None),
            ("live", "cache.json", Path("cache.json")),
        ):
            with (
                self.subTest(mode=mode, option=option),
                patch("sys.argv", ["newsclipper", "--mode", mode, "--geography-cache", option]),
                patch("newsclipper.cli.load_dotenv"),
                patch("newsclipper.cli._has_live_source_credentials", return_value=True),
                patch("newsclipper.cli.run_pipeline", return_value=(Briefing(AS_OF, [], []), {})) as run,
                patch("builtins.print"),
            ):
                self.assertEqual(main(), 0)
                self.assertEqual(run.call_args.kwargs["geography_cache_path"], expected)


if __name__ == "__main__":
    unittest.main()
