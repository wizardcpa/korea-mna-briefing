"""Regression cases from the final 2026-12-22 and 12-23 delivery artifacts."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from newsclipper.delivery_audit import delivery_pair_audit
from newsclipper.models import Briefing
from newsclipper.morning_review import KST, MorningReview, _final_check
from newsclipper.pipeline import run_pipeline


class FinalDeliveryAuditTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "briefing.json"
        fixture = Path(__file__).parent / "fixtures" / "dec23_transaction_pairs.json"
        self.cases = json.loads(fixture.read_text(encoding="utf-8"))

    def test_dec23_all_pairs_with_conflicting_stages_and_no_options(self):
        cards = self.cases["2026-12-23"]["cards"]
        rows = [dict(c, id=c["delivery_id"]) for c in cards]
        rows[0]["protected"] = True  # The audit includes protected and restored cards.
        original = {"cards": rows[:2], "held": rows[2:]}
        final = {"cards": [dict(c, id=i) for i, c in enumerate(rows, 1)], "options": []}
        check = _final_check(original, final, {"flags": []})
        self.assertEqual(check["duplicate_pairs"], [[2, 3], [2, 5], [3, 5]])
        self.assertEqual(check["duplicate_flags"], [])  # Separate GPT diagnostics.

    def test_dec22_cross_section_pair_still_warns_on_review_fallback(self):
        cards = self.cases["2026-12-22"]["cards"]
        self.path.write_text(json.dumps({"delivery_cards": cards}))
        now = datetime(2026, 12, 22, 8, 34, tzinfo=KST)
        draft = Briefing(now, [], [], display_event_ids=[c["event_id"] for c in cards])
        review = MorningReview(now.date(), "1", "1", self.root)
        with patch("newsclipper.morning_review._now", return_value=now):
            result = review.review(draft, {"json": self.path})
        self.assertIs(result, draft)
        self.assertEqual(result.source_statuses["morning_review"]["decision"], "fallback")
        self.assertEqual(result.source_statuses["delivery_pair_audit"], {
            "cards": 2, "duplicate_pairs": [[1, 2]],
            "flags": [{"id": 1, "reason": "duplicate"}, {"id": 2, "reason": "duplicate"}],
        })
        self.assertEqual(json.loads(self.path.read_text())["delivery_cards"], cards)

    def test_changed_price_and_stage_warn_but_other_targets_and_reversed_roles_do_not(self):
        cards = [{"title": title} for title in (
            "한빛그룹, 청운전자 1100억원 인수 계약 체결", "한빛그룹, 별빛화학 인수",
            "인수 시장 동향", "주요 공시", "청운전자, 한빛그룹 인수", "한빛그룹, 청운전자 1200억원 인수 종결",
        )]
        self.path.write_text(json.dumps({"delivery_cards": cards}))
        self.assertEqual(delivery_pair_audit(self.path)["duplicate_pairs"], [[1, 6]])

    def test_without_review_audit_error_is_redacted_and_output_survives(self):
        with patch("newsclipper.delivery_audit.duplicate_card_pairs", side_effect=RuntimeError("private")):
            _, outputs = run_pipeline(mode="sample", out_dir=self.root)
        queue = json.loads(outputs["review_queue"].read_text())
        self.assertEqual(queue["delivery_pair_audit"], {"error": "RuntimeError"})
        self.assertTrue(outputs["telegram"].read_text().strip())
