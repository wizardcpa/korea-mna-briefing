import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history
from newsclipper.models import NewsItem
from newsclipper.repair_event_ledger import apply_correction_plan


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "config/ledger-corrections/2026-12-18-reviewed-transactions.json"
MASTERN = "event:deal:마스턴캐피탈|카카오뱅크|acquisition"
CJ = "event:funding:cj4d플렉스:amount:krw:1750억"


class ReviewedComparisons(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ledger = Path(temp.name) / "events.json"
        changes = json.loads(PLAN.read_text(encoding="utf-8"))["changes"]
        self.before = {c["event_id"]: c["before"] for c in changes if c["before"]}
        self.ledger.write_text(json.dumps({"version": 1, "events": self.before}), encoding="utf-8")
        apply_correction_plan(self.ledger, PLAN, evidence_root=ROOT, apply=True)
        self.current = json.loads(self.ledger.read_text(encoding="utf-8"))["events"]

    def test_repair_is_idempotent_and_preserves_receipt_evidence(self):
        self.assertTrue(apply_correction_plan(self.ledger, PLAN, evidence_root=ROOT)["already_applied"])
        self.assertEqual(set(self.current[CJ]["facts"]), {"amount:krw:1750억", "status:observed"})
        for key in ("observed_url_hashes", "observed_fingerprints"):
            self.assertEqual({v for row in self.before.values() for v in row[key]},
                             {v for row in self.current.values() for v in row[key]})
        for key, wrong in ((MASTERN, ["status:completed"]),
                           ("event:alias:대한항공아시아나합병|regulatory", ["party:흡수", "status:failed"]),
                           ("event:alias:예별손보매각|acquisition", ["status:failed"])):
            entry = self.current[key]
            self.assertEqual(entry["facts"], self.before[key]["facts"])
            self.assertEqual(entry["reviewed_comparison_excluded_facts"], wrong)
            self.assertTrue(set(wrong).isdisjoint(entry["observed_facts"]))
        self.assertEqual(self.current["event:deal:레인보우로보틱스|삼성전자|acquisition"]["observed_facts"], [])

    def test_real_acquisition_closing_after_approval_is_deliverable(self):
        now = datetime.fromisoformat("2026-12-22T10:00:00+09:00")
        item = NewsItem("카카오뱅크, 마스턴캐피탈 지분 100% 인수 완료", "https://example.org/closed",
                        "news", now, "카카오뱅크가 22일 마스턴캐피탈 인수 대금 241억원을 납입해 거래를 종결했다.", "naver_news")
        delta = {}
        ids, _, _ = evaluate_event_history([classify_item(item, load_queries())], self.ledger, as_of=now,
                                           receipt_dir=self.ledger.parent / "empty", fact_deltas=delta)
        self.assertEqual(ids, [MASTERN])
        self.assertIn("status:completed", delta[MASTERN])
