from __future__ import annotations

import unittest
from unittest.mock import patch

from newsclipper.quality_gate import run_pre_send_quality_gate
from tests.test_aug21_quality_gate import _classified, _cluster


class ResendQualityGuardTest(unittest.TestCase):
    def test_unidentified_mna_outlook_cannot_publish_inferred_failed_status(self):
        # Actual live-preview headline. No failed transaction is named; the
        # search/enrichment stage must not turn an outlook into a failed deal.
        item = _classified(
            "내달 M&A '족쇄' 풀리는 BNK금융…'빈대인 2기' 보험 편입 시험대",
            url="https://news.einfomax.co.kr/news/articleView.html?idxno=4434641",
            deal_status="failed",
            geography="domestic",
            raw_snippet="BNK금융지주가 다음 달부터 금융회사 인수·합병에 다시 나설 수 있다.",
        )
        cluster = _cluster("unidentified-outlook", item)
        event_id = "event:article:unidentified-outlook"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster], selected_event_ids=[event_id],
                event_facts={event_id: ["status:failed"]},
            )
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("article_fallback_transaction_identity", result.review_entries[0].reason_codes)


if __name__ == "__main__":
    unittest.main()
