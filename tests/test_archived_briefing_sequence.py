import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import replay_briefing_sequence as sequence
from scripts.prepare_archive_replay import delivered_days


class ArchivedMorningTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.receipts = self.root / "receipts"
        for day in ("2026-11-30", "2026-12-01", "2026-12-02"):
            folder = self.receipts / day
            folder.mkdir(parents=True)
            for hour in ("08", "10"):
                sequence.write_json(folder / f"{hour}.json", {
                    "briefing_date": day, "channel": "telegram", "status": "delivered",
                    "sent_at": f"{day}T{hour}:15:00+09:00",
                })

    def test_original_delivery_only_and_missing_days_fail(self):
        days = delivered_days(self.receipts, 2)
        self.assertEqual([r["briefing_date"] for r in days], ["2026-12-01", "2026-12-02"])
        self.assertTrue(all("T08:" in r["sent_at"] for r in days))
        with self.assertRaises(ValueError):
            delivered_days(self.receipts, 4)

    def test_sequence_uses_korean_days_and_only_simulated_recent_receipts(self):
        entries = []
        for name, cutoff in (("one", "2026-11-30"), ("two", "2026-12-01")):
            briefing = self.root / name
            sequence.write_json(briefing, {"collection_cutoff_at": cutoff + "T23:12:00+00:00",
                                            "delivery_cards": [], "events": []})
            entries.append({"input": str(briefing), "briefing": str(briefing)})
        manifest = self.root / "manifest.json"
        sequence.write_json(manifest, entries)
        with self.assertRaises(ValueError):
            sequence.replay_dates([{"briefing": Path(row["briefing"])} for row in reversed(entries)])
        seen = []
        def simulate(source, original, ledger, destination, *, receipt_dir, **options):
            seen.append(sorted(p.name for p in receipt_dir.iterdir()))
            if len(seen) == 2:
                self.assertEqual(ledger.read_text(), "simulated history")
                files = list((receipt_dir / "2026-12-01").glob("*.json"))
                self.assertEqual(len(files), 1)
                message = json.loads(files[0].read_text(encoding="utf-8"))["delivery"]["messages"][0]
                self.assertEqual(message["sha256"], hashlib.sha256(message["text"].encode()).hexdigest())
                self.assertEqual(message["text"], "1. 새 제목\n")
            preview = destination / "preview"
            preview.mkdir(parents=True)
            (destination / "simulation-only-ledger.json").write_text("simulated history")
            (preview / "telegram.txt").write_bytes("1. 새 제목\n".encode())
            (preview / "briefing.json").write_bytes(original.read_bytes())
            sequence.write_json(preview / "collection_audit.json", {
                "events": [{"event_id": "x", "title": "보류 기사", "outcome": "held"}],
                "quality_review": [{"event_id": "x", "reason_codes": ["unsupported"]}],
                "items": [{"title": "단순 행사", "outcome": "classifier_irrelevant",
                           "classification": {"stage": "확인 필요"}}],
            })
            return dict(simulated_at="2026-12-01T08:15:00+09:00", input_sha256="", baseline_sha256="",
                        source_item_count=1, card_count=0, section_counts={}, checks={"required": len(seen) > 1})
        out = self.root / "result"
        with patch.object(sequence, "replay", side_effect=simulate):
            with self.assertRaisesRegex(SystemExit, "2026-12-01 required"):
                sequence.run_sequence(manifest, self.root / "baseline", out, self.receipts)
        self.assertEqual(seen, [["2026-11-30"], ["2026-11-30", "2026-12-01"]])
        self.assertEqual(len(list(self.receipts.rglob("*.json"))), 6)
        changes = json.loads((out / "day-01" / "changes.json").read_text(encoding="utf-8"))
        self.assertEqual(changes["excluded_by_reason"]["unsupported"], ["보류 기사"])
        self.assertEqual(changes["excluded_by_reason"]["classifier_irrelevant/확인 필요"], ["단순 행사"])

    def test_removed_card_reason_follows_any_source_even_if_title_changed(self):
        original = self.root / "original.json"
        links = [{"url": "first"}, {"url": "second"}]
        sequence.write_json(original, {"delivery_cards": [{"title": "종전 제목", "source_links": links}]})
        preview = self.root / "preview"
        preview.mkdir()
        sequence.write_json(preview / "briefing.json", {"delivery_cards": [], "events": [{
            "event_id": "x", "title": "새 제목", "status": "observed", "source_links": links[1:],
        }]})
        sequence.write_json(preview / "collection_audit.json", {
            "events": [{"event_id": "x", "title": "새 제목", "outcome": "telegram_policy_excluded",
                        "exclusion_reason": "property_asset"}],
            "items": [{"title": "홍보", "url": "first", "classification": {},
                       "outcome": "classifier_irrelevant", "exclusion_reason": "promotion"}],
        })
        changes = sequence.compare_day(original, self.root)
        missing, = changes["old_cards_without_public_source_match"]
        self.assertEqual(missing["matched_exclusion_reasons"], ["promotion", "property_asset"])
