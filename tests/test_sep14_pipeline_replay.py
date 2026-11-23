from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.event_history import record_sent_events
from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline


FIXTURE = Path(__file__).parent / "fixtures" / "sep14_title_replay.json"


def replay(out_dir: Path, ledger: Path | None = None):
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    as_of = datetime.fromisoformat(payload["as_of"])
    items = [
        NewsItem(
            title=row["title"], url=row["url"], source=row["source"],
            published_at=datetime.fromisoformat(row["published_at"]),
            origin=row["origin"], raw_snippet="",
        )
        for row in payload["articles"]
    ]

    class SnapshotClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return as_of.astimezone(tz)

    with patch("newsclipper.pipeline.sample_items", return_value=items), patch(
        "newsclipper.pipeline.datetime", SnapshotClock
    ), patch("urllib.request.urlopen", side_effect=AssertionError("Replay must not contact a network")):
        return run_pipeline(
            "sample", out_dir, since_hours=72,
            event_ledger_path=ledger or out_dir / "isolated-ledger.json",
        )


class September14PipelineReplayTest(unittest.TestCase):
    def test_recovered_transactions_and_unified_presentation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            briefing, paths = replay(root)
            data = json.loads(paths["json"].read_text(encoding="utf-8"))
            text = paths["telegram"].read_text(encoding="utf-8")
            collected = json.loads(paths["collection_input"].read_text(encoding="utf-8"))
            source = json.loads(FIXTURE.read_text(encoding="utf-8"))
            self.assertEqual(len(collected["items"]), len(source["articles"]))
            self.assertEqual(collected["lookback_hours"], 72)
            self.assertTrue(all(row["raw_snippet"] == "" for row in collected["items"]))
            # Classifier party/country mutations must not pollute replay input.
            self.assertTrue(all(row["metadata"] == {} for row in collected["items"]))
            cards = data["delivery_cards"]
            for name in ("마이리얼트립", "리드엔지니어링", "메디굿파트너스"):
                with self.subTest(name=name):
                    self.assertTrue(any(name in card["title"] for card in cards))
            robot = [card for card in cards if "에이딘로보틱스" in card["title"]]
            self.assertEqual(len(robot), 1)
            self.assertGreaterEqual(robot[0]["article_count"], 3)
            kakao = [card for card in cards if "카카오" in card["title"]]
            self.assertEqual(len(kakao), 1)
            self.assertEqual(len([card for card in cards if "문학동네" in card["title"]]), 1)
            self.assertEqual(len(cards), len({c["event_id"] for c in cards}))
            self.assertEqual(len(cards), data["delivery_card_count"])
            self.assertNotIn("오늘의 하이라이트", text)
            # Title-only input: neither the acquirer's name nor a Korean
            # news source verifies the target's country at this cutoff.
            lead = next(c for c in cards if "리드엔지니어링" in c["title"])
            self.assertEqual((lead["public_section"], lead["target_market"]["reason"]),
                             ("M&A · 지역 확인 중", "target_not_located"))
            self.assertIn("[M&amp;A · 지역 확인 중]", text)
            for old_section in ("국내 M&amp;A 핵심", "한국 연계 크로스보더", "해외 주요 딜"):
                self.assertNotIn(old_section, text)
            self.assertIsNone(re.search(
                r"^\d+\.\s*\[(?:업데이트[·\]]|진행 중|확정|소수지분|투자유치|거래 반대)",
                text, flags=re.MULTILINE,
            ))
            self.assertFalse(any(c["is_top"] for c in cards))
            self.assertEqual(briefing.top_items, [])
            self.assertFalse((root / "isolated-ledger.json").exists())
            self.assertEqual(set(briefing.delivered_event_facts), {c["event_id"] for c in cards})

    def test_same_input_does_not_resend_after_simulated_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = root / "isolated-ledger.json"
            briefing, _ = replay(root / "first", ledger)
            self.assertTrue(briefing.display_event_ids)
            # This models only persistence after a successful delivery.  No
            # sender or operational ledger is used by the replay.
            record_sent_events(briefing, ledger)
            before = ledger.read_bytes()
            second, _ = replay(root / "second", ledger)
            self.assertEqual(second.display_event_ids, [])
            self.assertEqual(ledger.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
