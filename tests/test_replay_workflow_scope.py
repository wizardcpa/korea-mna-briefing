"""12/09: the archived replay ran 21 mornings in order on every push (1.5-2.5
hours) and was cancelled by each new commit, so it never reported. A pull
request now checks 7 mornings, one per runner: the newest (the holdout,
reported against the actual dispatch) and the 6 most recent mornings with a
reviewed reference, so a lag in references cannot empty the check."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


from scripts import approved_replay_snapshots as snapshots
from scripts import prepare_archive_replay as prepare

ROOT = Path(__file__).resolve().parents[1]


def receipts(root, days):
    for day in days:
        folder = root / day
        folder.mkdir(parents=True)
        (folder / "08.json").write_text(json.dumps({
            "briefing_date": day, "channel": "telegram", "status": "delivered", "sent_at": day + "T08:15:00+09:00",
            "generated_at": day + "T08:00:00+09:00", "workflow_run": {"run_id": 1, "source_sha": "a" * 40}}))


class PrepareScopeTest(unittest.TestCase):
    def test_window_keeps_the_newest_morning_and_recent_reviewed_mornings(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = [f"2026-12-0{n}" for n in range(1, 10)]
            receipts(root / ".delivery-receipts", days)
            # References stop on 12/04, resume on 12/07, and the newest
            # morning (12/09) has none yet.
            reviewed = root / "tests" / "fixtures" / "approved_briefings"
            reviewed.mkdir(parents=True)
            for day in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"):
                (reviewed / f"{day}.json").write_text("{}")
            fetched = []

            def download(args, check):
                day_dir = Path(args[args.index("--dir") + 1])
                day = day_dir.name
                fetched.append(day)
                folder = day_dir / "archive" / day
                folder.mkdir(parents=True)
                for name in ("collection_input.json", "collection_audit.json"):
                    (folder / name).write_text("{}")
                (folder / "briefing.json").write_text(json.dumps({
                    "generated_at": day + "T08:00:00+09:00", "collection_cutoff_at": day + "T07:00:00+09:00"}))

            fake_script = root / "scripts" / "prepare_archive_replay.py"
            with patch.object(prepare, "__file__", str(fake_script)), \
                    patch.object(prepare.subprocess, "run", side_effect=download), \
                    patch.object(prepare.subprocess, "check_output", return_value=b"{}"), \
                    redirect_stdout(io.StringIO()):
                prepare.prepare(root / "out0", "o/r", shard=0, shards=7, days=7)
                prepare.prepare(root / "out6", "o/r", shard=6, shards=7, days=7)
                with self.assertRaises(ValueError):
                    prepare.prepare(root / "out-empty", "o/r", shard=4, shards=7, days=3)
            self.assertEqual(fetched, ["2026-12-01", "2026-12-09"])
            first = json.loads((root / "out0" / "manifest.json").read_text())
            last = json.loads((root / "out6" / "manifest.json").read_text())
            self.assertEqual([(e["date"], e["holdout"]) for e in first], [("2026-12-01", False)])
            self.assertEqual([(e["date"], e["holdout"]) for e in last], [("2026-12-09", True)])
            window = prepare.delivered_days(root / ".delivery-receipts", 7, reviewed=reviewed)
            self.assertEqual([row["briefing_date"][-2:] for row in window], ["01", "02", "03", "04", "07", "08", "09"])
            sequence = prepare.delivered_days(root / ".delivery-receipts", 7)
            self.assertEqual([row["briefing_date"][-2:] for row in sequence], ["03", "04", "05", "06", "07", "08", "09"])


class SnapshotOutcomeTest(unittest.TestCase):
    def run_main(self, results):
        with TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps([{"date": day, "holdout": day == "2026-12-09"} for day in results]))
            summary = Path(tmp) / "summary.md"
            argv = ["x", "--manifest", str(manifest), "--receipts", tmp, "--out", tmp]
            outcome = lambda day, *args: dict({"date": day, "changes": None, "runtime_failures": []}, **results[day])
            with patch("sys.argv", argv), patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(summary)}), \
                    patch.object(snapshots, "check_date", side_effect=outcome), redirect_stdout(io.StringIO()):
                try:
                    snapshots.main()
                    error = None
                except SystemExit as exc:
                    error = str(exc)
            return error, summary.read_text()

    def test_holdout_without_reference_is_reported_not_failed(self):
        error, summary = self.run_main({
            "2026-12-08": {"status": "matched", "changes": []},
            "2026-12-09": {"status": "review_required", "compared_to_actual_dispatch": [{"kind": "added"}] * 3}})
        self.assertIsNone(error)
        self.assertIn("|2026-12-09|review_required (홀드아웃·실제 발송 대비)|3|", summary)

    def test_changed_reference_and_runtime_failures_still_fail(self):
        error, _ = self.run_main({
            "2026-12-08": {"status": "changed", "changes": [{"kind": "retitled"}]},
            "2026-12-09": {"status": "review_required", "runtime_failures": ["cards_rendered"]}})
        self.assertIn("2026-12-08", error)
        self.assertIn("2026-12-09", error)


class WorkflowScopeTest(unittest.TestCase):
    def test_pull_request_runs_seven_single_mornings_and_sequence_only_on_request(self):
        flow = (ROOT / ".github/workflows/briefing-replay.yml").read_text()
        self.assertIn("  workflow_dispatch:", flow)
        self.assertIn("REPLAY_DAYS: ${{ inputs.days || '7' }}", flow)
        sequence = flow[flow.index("  archived-mornings:"):flow.index("  approved-mornings:")]
        self.assertIn("if: github.event_name == 'workflow_dispatch' && inputs.sequence", sequence)
        self.assertIn("--days \"$REPLAY_DAYS\"", sequence)
        single = flow[flow.index("  approved-mornings:"):]
        self.assertIn("shard: [0, 1, 2, 3, 4, 5, 6]", single)
        self.assertIn("--shard ${{ matrix.shard }} --shards 7 --days \"$REPLAY_DAYS\"", single)


if __name__ == "__main__":
    unittest.main()
