"""A reviewed original morning is fixed independently of code under test."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import approved_replay_snapshots as snapshots


CARD = {
    "representative_article_id": "a", "event_id": "generated-id",
    "source_links": [{"article_id": "a", "url": "https://example.org/news?id=1&utm_source=naver"},
                     {"article_id": "b", "url": "https://example.org/news?id=2"}],
    "public_section": "국내 M&A", "stage": "검토", "deal_status": "reported",
    "material_facts": ["status:observed", "price:15억원"],
}
MESSAGE = ('M&amp;A 브리핑\n\n<b>[국내 M&amp;A]</b>\n1. <b>갑, 을 인수 검토</b> · 15억 원\n'
           '<a href="https://example.org/news?id=1&amp;utm_source=naver">원문 열기 ↗</a>\n'
           '- 11/6 브리핑: <a href="https://example.org/old">이전 제목 ↗</a>')
BRIEFING = {"collection_cutoff_at": "2026-11-09T08:13:00+09:00", "delivery_cards": [CARD]}
REPORT = {"input_sha256": "a" * 64, "baseline_sha256": "b" * 64, "checks": {"safe": True}}


class ApprovedSnapshotsTest(unittest.TestCase):
    def snapshot(self):
        return snapshots.snapshot("2026-11-09", REPORT, BRIEFING, MESSAGE)

    def test_source_match_ignores_generated_ids_and_tracking(self):
        old = self.snapshot()
        row = deepcopy(CARD)
        row["event_id"] = "new-id"
        row["source_links"][0]["url"] = "https://www.example.org/news?id=1"
        updated = snapshots.snapshot(old["date"], REPORT, {**BRIEFING, "delivery_cards": [row]}, MESSAGE)
        self.assertEqual(snapshots.compare(old, updated), [])
        self.assertEqual(updated["cards"][0]["references"][0][-1], "https://example.org/old")

    def test_add_drop_split_merge_and_semantics(self):
        old = self.snapshot()
        new = deepcopy(old)
        retained = new["cards"][0]
        split_source = retained.pop("also")[0]
        second = {**retained, "source": split_source}
        new["cards"].append(second)
        self.assertEqual([c["kind"] for c in snapshots.compare(old, new)], ["split"])
        self.assertEqual([c["kind"] for c in snapshots.compare(new, old)], ["merged"])
        second["source"] = "https://example.org/new"
        self.assertEqual([c["kind"] for c in snapshots.compare(old, new)], ["added"])
        new["cards"].pop(0)
        self.assertEqual([c["kind"] for c in snapshots.compare(old, new)], ["missing", "added"])
        new = deepcopy(old)
        new["cards"][0].update(section="지분투자", terms=["price:16억원"], stage="체결", references=[])
        changed, = snapshots.compare(old, new)
        self.assertEqual(set(changed["fields"]), {"section", "terms", "stage", "references"})

    def test_different_pre_send_history_and_missing_public_card_are_rejected(self):
        old = self.snapshot()
        with self.assertRaisesRegex(ValueError, "pre-send"):
            snapshots.compare(old, {**old, "history_sha256": "c" * 64})
        with self.assertRaisesRegex(ValueError, "rendered card"):
            snapshots.snapshot(old["date"], REPORT, BRIEFING, "")

    def test_missing_reference_leaves_proposal_without_self_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "2026-11-09"
            preview = output / "preview"
            preview.mkdir(parents=True)
            (preview / "briefing.json").write_text(json.dumps(BRIEFING))
            (preview / "telegram.txt").write_text(MESSAGE)
            entry = dict(input="raw", briefing=str(preview / "briefing.json"), ledger="original")
            with patch.object(snapshots, "replay", return_value=REPORT) as replay:
                result = snapshots.check_date(output.name, entry, output, root / "receipts", root / "refs")
            self.assertEqual(result["status"], "review_required")
            self.assertEqual(result["compared_to_actual_dispatch"], [])
            replay.assert_called_once()
            self.assertFalse((root / "refs").exists())
            proposal = json.loads((output / "proposed-snapshot.json").read_text())
            with self.assertRaisesRegex(ValueError, "explicit editorial review"):
                snapshots.validate_review(proposal)
