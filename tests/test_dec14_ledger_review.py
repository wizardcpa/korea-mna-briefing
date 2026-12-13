"""December 14's sent copy remains auditable while future comparisons are corrected."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history
from newsclipper.models import NewsItem
from newsclipper.repair_event_ledger import apply_correction_plan

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "config/ledger-corrections/2026-12-14-reviewed-transactions.json"


class December14LedgerReviewTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ledger = Path(temp.name) / "history.json"
        changes = json.loads(PLAN.read_text(encoding="utf-8"))["changes"]
        self.before = {r["event_id"]: r["before"] for r in changes if r["before"]}
        self.ledger.write_text(json.dumps({"version": 1, "events": self.before}), encoding="utf-8")
        apply_correction_plan(self.ledger, PLAN, evidence_root=ROOT, apply=True)
        self.rows = json.loads(self.ledger.read_text(encoding="utf-8"))["events"]

    def test_review_is_idempotent_and_separates_two_insurers(self):
        self.assertTrue(apply_correction_plan(self.ledger, PLAN, evidence_root=ROOT)["already_applied"])
        for field in ("observed_url_hashes", "observed_fingerprints", "facts"):
            old = {f for row in self.before.values() for f in row.get(field, [])}
            new = {f for row in self.rows.values() for f in row.get(field, [])}
            self.assertEqual(old, new)
        spa = self.rows["event:deal:카디프생명|한국투자금융지주|acquisition"]
        ibk = self.rows["event:deal:kdb생명|기업은행|merger"]
        self.assertIn("price:850억원", spa["facts"])
        self.assertNotIn("last_sent", ibk)
        self.assertFalse(ibk["facts"])
        self.assertEqual(len(ibk["observed_url_hashes"]), 3)
        self.assertFalse(set(spa["observed_url_hashes"]) & set(ibk["observed_url_hashes"]))
        self.assertTrue(all("카디프" in r["source"]["title"] for r in spa["verified_contexts"]))
        kdb = self.rows["event:alias:kdb생명|acquisition"]
        self.assertIn("price:7000억원", kdb["reviewed_comparison_excluded_facts"])
        self.assertNotIn("price:7000억원", kdb["observed_facts"])
        for key in ("event:ownership-transfer:리듬파마", "event:deal:가스전|포스코인터내셔널|acquisition",
                    "event:article:8cbd946fb045297f7eea6d71"):
            row = self.rows[key]
            self.assertTrue({"stage:confirmed", "status:contract"} <= set(row["reviewed_comparison_excluded_facts"]))
            self.assertNotIn("status:contract", row["observed_facts"])

    def test_real_signing_survives_but_repeat_negotiations_do_not(self):
        cutoff = datetime.fromisoformat("2026-12-15T08:11:00+09:00")
        for title, snippet, signed in (
            ("아스트라제네카, 美 리듬파마 인수 추진", "13일 FT에 따르면 아스트라제네카는 리듬파마 인수 계약 체결에 근접했다.", False),
            ("아스트라제네카, 美 리듬파마 인수 계약 체결", "아스트라제네카는 리듬파마 인수 계약을 체결했다고 15일 발표했다.", True),
            ("포스코인터내셔널, 인니 대형 가스전 지분 20% 인수 계약 체결", "15일 가스전 인수 계약을 체결했다.", True),
        ):
            with self.subTest(title=title):
                row = classify_item(NewsItem(title, "https://example.com/later", "news", cutoff, snippet, "naver_news"),
                                    load_queries())
                delta = {}
                displayed, _, _ = evaluate_event_history([row], self.ledger, as_of=cutoff,
                                                         receipt_dir=self.ledger.parent / "empty", fact_deltas=delta)
                self.assertEqual(bool(displayed), signed)
                if signed:
                    self.assertIn("status:contract", delta[displayed[0]])
