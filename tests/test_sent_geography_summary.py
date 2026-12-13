import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper import registry_maintenance as maintenance


class SentGeographySummaryTests(unittest.TestCase):
    generated_at = "2026-12-10T23:15:37.084329+00:00"
    section = "M&A · 지역 확인 중"

    def card(self, key, *, section=None, **market):
        return {"event_id": key, "public_section": section or self.section,
                "target_market": market, "title": f"카드 {key} 제목",
                "transaction_parties": ["추정 인수자"]}

    def briefing(self, cards):
        return {"generated_at": self.generated_at, "generated_at_kst": "2026-12-11T08:15:37.084329+09:00",
                "delivery_cards": cards}

    def receipt(self, ids):
        return {"status": "delivered", "channel": "telegram", "generated_at": self.generated_at,
                "workflow_run": {"run_id": "123", "run_attempt": "2"}, "briefing": {"event_ids": ids}}

    def test_only_sent_unknown_cards_contribute_reasons_names_and_actions(self):
        cards = [
            self.card("unbound", unresolved_reason="target_unbound"),
            self.card("asset", unresolved_reason="no_target_evidence", review_targets=["A&B"]),
            self.card("conflict", unresolved_reason="conflicting_evidence", review_targets=["A사", "B사"]),
            self.card("known", section="국내 M&A", unresolved_reason="registry_unavailable"),
            self.card("unsent", unresolved_reason="ambiguous_identity", review_targets=["보류된 법인"]),
        ]
        briefing = self.briefing(cards)
        briefing["events"] = [self.card("ineligible", unresolved_reason="ambiguous_identity")]
        lines, _ = maintenance.report_collection_quality({}, briefing, self.receipt(["asset", "unbound", "conflict", "known"]))
        text = "\n".join(lines)
        self.assertIn("실발송 지역 미확인 3건", text)
        self.assertIn("거래 대상 미특정 1건 · 제목 <code>카드 unbound 제목</code>", text)
        self.assertIn("대상 국가 근거 부족 1건 · 대상 <code>A&amp;B</code>", text)
        self.assertIn("대상 국가 근거 상충 1건 · 대상 <code>A사</code> / <code>B사</code>", text)
        self.assertIn("거래 대상 자산의 소재지", text)
        for unshown in ("registry_unavailable", "공식 등록부", "보류된 법인", "ineligible", "추정 인수자"):
            self.assertNotIn(unshown, text)

    def test_legacy_and_unrecognized_metadata_are_not_treated_as_network_failures(self):
        cards = [self.card("a", reason="target_not_located", target_bound=True),
                 self.card("b", reason="target_not_located", target_bound=False),
                 self.card("c", reason="conflicting_target_countries"),
                 self.card("d", unresolved_reason="https://secret.example/"),
                 self.card("e", unresolved_reason="publisher_limit", review_targets=["::warning::foo", "<example>"])]
        lines, _ = maintenance.report_collection_quality({}, self.briefing(cards), self.receipt(list("abcde")))
        text = "\n".join(lines)
        for label in ("세부 사유 기록 없음 1건", "집계표에 없는 사유 1건", "거래 대상 미특정 1건", "대상 국가 근거 상충 1건",
                      "원문 조회 한도 도달 1건 · 대상 <code>&lt;example&gt;</code>"):
            self.assertIn(label, text)
        for hidden in ("secret.example", "::warning::foo", "공식 등록부 조회 불가"):
            self.assertNotIn(hidden, text)

    def test_no_receipt_or_mismatched_send_keeps_selection_count_without_named_diagnostics(self):
        briefing = self.briefing([self.card("1", unresolved_reason="registry_unavailable")])
        valid = self.receipt(["1"])
        for receipt in ({}, dict(valid, status="failed"), dict(valid, channel="other"),
                        dict(valid, generated_at="2026-12-10"), dict(valid, briefing={})):
            with self.subTest(receipt=receipt):
                text = "\n".join(maintenance.report_collection_quality({}, briefing, receipt)[0])
                self.assertIn("M&A 대상 지역 확인 중 1건", text)
                self.assertIn("집계 보류", text)
                self.assertNotIn("공식 등록부 조회 불가", text)
                self.assertNotIn("카드 1 제목", text)

    def test_repeated_reason_counts_all_cards_but_limits_distinct_samples(self):
        cards = [self.card(str(i), unresolved_reason="ambiguous_identity",
                           review_targets=[name]) for i, name in enumerate(["A사", "A사", "B사", "C사"])]
        text = "\n".join(maintenance.report_collection_quality({}, self.briefing(cards), self.receipt(list("0123")))[0])
        self.assertIn("법인 식별 불명확 4건", text)
        self.assertEqual(text.count("<code>A사</code>"), 1)
        self.assertIn("<code>B사</code>", text)
        self.assertNotIn("<code>C사</code>", text)

    def test_current_run_does_not_reuse_receipt_from_an_earlier_attempt(self):
        receipt = self.receipt(["1"])
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2"}):
            with patch.object(maintenance, "Path", side_effect=lambda name: Path(tmp) / name):
                path = Path(tmp) / ".delivery-receipts" / "2026-12-11" / "123.json"
                path.parent.mkdir(parents=True)
                self.assertEqual(maintenance._current_run_receipt(self.briefing([])), {})
                path.write_text(json.dumps(receipt))
                self.assertEqual(maintenance._current_run_receipt(self.briefing([])), receipt)
                with patch.dict(os.environ, {"GITHUB_RUN_ATTEMPT": "3"}):
                    self.assertEqual(maintenance._current_run_receipt(self.briefing([])), {})
