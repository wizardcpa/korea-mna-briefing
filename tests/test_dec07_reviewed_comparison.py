"""Actual December 7 deliveries must not mask a later, genuine selection."""
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash
from newsclipper.models import NewsItem
from newsclipper.repair_event_ledger import apply_correction_plan


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "config/ledger-corrections/2026-12-07-reviewed-comparison.json"
KDB = "event:alias:kdb생명|acquisition"
ULSAN = "event:funding:울산창조경제혁신센터:amount:krw:18억"


class ReviewedDecemberComparisonTests(unittest.TestCase):
    def test_actual_facts_preserved_and_future_selection_is_an_update(self):
        changes = json.loads(PLAN.read_text(encoding="utf-8"))["changes"]
        before = {change["event_id"]: change["before"] for change in changes}
        receipt = ROOT / ".delivery-receipts/2026-12-07/47714560641.json"
        displayed = json.loads(receipt.read_text(encoding="utf-8"))["briefing"]["delivered_event_facts"]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps({"version": 1, "events": before}), encoding="utf-8")
            apply_correction_plan(path, PLAN, evidence_root=ROOT, apply=True)
            self.assertTrue(apply_correction_plan(path, PLAN, evidence_root=ROOT)["already_applied"])
            fixed = json.loads(path.read_text(encoding="utf-8"))["events"]
            for event in (KDB, ULSAN):
                self.assertEqual(fixed[event]["facts"], displayed[event])
                self.assertEqual(fixed[event]["last_sent"], before[event]["last_sent"])
                self.assertFalse(set(fixed[event]["observed_facts"]) & set(fixed[event]["reviewed_comparison_excluded_facts"]))
            self.assertEqual(fixed[ULSAN]["reviewed_comparison_excluded_facts"], ["amount:krw:18억"])

            when = datetime.fromisoformat("2026-12-08T08:12:00+09:00")
            row = classify_item(NewsItem(
                "산업은행, KDB생명 매각 우선협상대상자로 IBK기업은행 선정",
                "https://example.org/future-selection", "example", when,
                "산업은행이 오늘 KDB생명의 인수 우선협상대상자로 IBK기업은행을 선정했다고 발표했다.",
            ), load_queries())
            deltas = {}
            display, statuses, _ = evaluate_event_history(
                [row], path, as_of=when, receipt_dir=Path(directory) / "receipts", fact_deltas=deltas,
            )
            self.assertIn(KDB, display)
            self.assertEqual(statuses[KDB], "updated")
            self.assertIn("status:preferred-bidder", deltas[KDB])

    def test_group_repair_preserves_every_delivered_fact_and_exact_source(self):
        identity_plan = ROOT / "config/ledger-corrections/2026-12-07-source-bound-identities.json"
        plan = json.loads(identity_plan.read_text(encoding="utf8"))
        changes = {change["event_id"]: change for change in plan["changes"]}
        originals = {key: change["before"] for key, change in changes.items() if change["before"]}
        receipt = json.loads((ROOT / plan["evidence"][0]["path"]).read_text(encoding="utf8"))
        sent = receipt["briefing"]["delivered_event_facts"]
        groups = {
            "event:deal:besk|sk온|acquisition": ["event:ownership-transfer:" + name for name in ("합작사", "sk온", "합작법인", "베이징차")],
            "event:deal:모덱서스|삼성전자|acquisition": ["event:ownership-transfer:" + name for name in ("모덱서스와", "냉각기업", "모덱서스")],
            "event:deal:빌트브랜즈|허쉬|acquisition": ["event:deal:브랜즈|허쉬|acquisition"],
        }
        with TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": originals}), encoding="utf8")
            apply_correction_plan(ledger, identity_plan, evidence_root=ROOT, apply=True)
            self.assertTrue(apply_correction_plan(ledger, identity_plan, evidence_root=ROOT)["already_applied"])
            after = json.loads(ledger.read_text(encoding="utf8"))["events"]
            self.assertEqual(set(after), set(groups))
            for key, old_ids in groups.items():
                old = [originals[old_id] for old_id in old_ids]
                entry = after[key]
                for old_id in old_ids:
                    reviewed_urls = {event_url_hash(source["url"]) for source in plan["reviewed_sources"][old_id]}
                    self.assertEqual(reviewed_urls, set(originals[old_id]["observed_url_hashes"]))
                    self.assertEqual(set(originals[old_id]["facts"]), set(sent[old_id]))
                for field in ("facts", "observed_url_hashes", "observed_fingerprints"):
                    self.assertEqual(set(entry[field]), set().union(*(record[field] for record in old)))
                self.assertEqual({entry["last_sent"]}, {record["last_sent"] for record in old})
                self.assertFalse(entry.get("reviewed_history_aliases"))
            self.assertEqual(after["event:deal:빌트브랜즈|허쉬|acquisition"], originals["event:deal:브랜즈|허쉬|acquisition"])
            self.assertNotIn("price:80억달러", after["event:deal:모덱서스|삼성전자|acquisition"]["observed_facts"])
