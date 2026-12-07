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

    def test_source_match_reports_id_drift_but_ignores_tracking(self):
        old = self.snapshot()
        row = deepcopy(CARD)
        row["event_id"] = "new-id"
        row["source_links"][0]["url"] = "https://www.example.org/news?id=1"
        updated = snapshots.snapshot(old["date"], REPORT, {**BRIEFING, "delivery_cards": [row]}, MESSAGE)
        changed, = snapshots.compare(old, updated)
        self.assertEqual(changed["kind"], "changed")
        self.assertEqual(set(changed["fields"]), {"event_id"})
        updated["cards"][0]["event_id"] = old["cards"][0]["event_id"]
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
        change, added = snapshots.compare(old, new)
        self.assertEqual(added["kind"], "added")
        self.assertEqual(set(change["fields"]), {"source_membership"})
        new["cards"].pop(0)
        self.assertEqual([c["kind"] for c in snapshots.compare(old, new)], ["missing", "added"])
        new = deepcopy(old)
        new["cards"][0].update(section="지분투자", terms=["price:16억원"], stage="체결", references=[])
        changed, = snapshots.compare(old, new)
        self.assertEqual(set(changed["fields"]), {"section", "terms", "stage", "references"})

    def test_visible_additional_link_can_change_within_unchanged_source_membership(self):
        baseline = self.snapshot()
        message = MESSAGE.replace("↗</a>\n-", '↗</a> · 유사 보도 1건 | <a href="https://example.org/news?id=2">추가 보도</a>\n-')
        projected = snapshots.snapshot(baseline["date"], REPORT, BRIEFING, message)
        diff, = snapshots.compare(baseline, projected)
        self.assertEqual(diff["fields"], {"additional_link": {"before": None, "after": "https://example.org/news?id=2"}})

    def test_different_pre_send_history_and_missing_public_card_are_rejected(self):
        old = self.snapshot()
        with self.assertRaisesRegex(ValueError, "pre-send"):
            snapshots.compare(old, {**old, "history_sha256": "c" * 64})
        with self.assertRaisesRegex(ValueError, "rendered card"):
            snapshots.snapshot(old["date"], REPORT, BRIEFING, "")

    def test_known_error_is_reported_and_its_removal_is_allowed(self):
        current = self.snapshot()
        card, = current["cards"]
        issue = {"kind": "false_positive", "source": card["source"],
                 "observed_card": card, "reason": "An operating contract"}
        reference = {**current, "cards": [], "known_issues": [issue]}
        changes, issues = snapshots.review_differences(reference, current)
        self.assertEqual((changes, issues[0]["status"]), ([], "still_present"))
        changes, issues = snapshots.review_differences(reference, {**current, "cards": []})
        self.assertEqual((changes, issues[0]["status"]), ([], "removed"))
        required = {**reference, "known_issues": [{**issue, "resolution_required": True}]}
        changes, issues = snapshots.review_differences(required, current)
        self.assertEqual(([c["kind"] for c in changes], issues[0]["status"]), (["known_issue_recurred"], "recurred"))
        self.assertEqual(snapshots.review_differences(required, {**current, "cards": []})[0], [])
        altered = deepcopy(current)
        altered["cards"][0]["terms"] = ["price:22억원"]
        self.assertTrue(snapshots.review_differences(reference, altered)[0])

    def test_known_omission_can_be_restored_only_with_reviewed_facts(self):
        current = self.snapshot()
        card, = current["cards"]
        issue = {"kind": "missing", "source": card["source"], "reason": "Explicit bid",
                 "expected_card": card}
        reference = {**current, "cards": [], "known_issues": [issue]}
        changes, issues = snapshots.review_differences(reference, current)
        self.assertEqual((changes, issues[0]["status"]), ([], "restored"))
        altered = deepcopy(current)
        altered["cards"][0]["section"] = "해외 주요 M&A"
        self.assertTrue(snapshots.review_differences(reference, altered)[0])

    def test_correcting_documented_claim_keeps_other_fields_under_review(self):
        control = self.snapshot()
        sent = control["cards"][0]
        reference = {**control, "known_issues": [{
            "kind": "incorrect_claim", "source": sent["source"], "reason": "The bid is active",
            "accepted_corrections": [{"stage": "진행", "terms": ["price:15억원"]}],
        }]}
        corrected = deepcopy(control)
        corrected["cards"][0].update(stage="진행", terms=["price:15억원"])
        differences, known = snapshots.review_differences(reference, corrected)
        self.assertEqual((differences, known[0]["status"]), ([], "corrected"))
        corrected["cards"][0]["event_id"] = "other-transaction"
        self.assertEqual(set(snapshots.review_differences(reference, corrected)[0][0]["fields"]), {"event_id"})

    def test_documented_duplicate_can_consolidate_without_exempting_new_sources(self):
        control = self.snapshot()
        first = control["cards"][0]
        second = {**first, "source": "https://example.org/duplicate", "also": []}
        issue = {"kind": "duplicate", "source": second["source"], "reason": "Two reports of the same bid",
                 "observed_card": second, "same_deal_source": first["source"]}
        reference = {**control, "known_issues": [issue]}
        merged = deepcopy(control)
        merged["cards"][0]["also"].append(second["source"])
        differences, known = snapshots.review_differences(reference, merged)
        self.assertEqual((differences, known[0]["status"]), ([], "combined"))
        merged["cards"][0]["also"].append("https://example.org/unrelated")
        self.assertTrue(snapshots.review_differences(reference, merged)[0])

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
