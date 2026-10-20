from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate, safe_article_url_date


class October20PublicationGateTest(unittest.TestCase):
    def test_generated_identity_is_not_evidence_of_a_real_transaction_subject(self):
        # Simulate corrupted upstream metadata. Validation must not accept a
        # nonempty, unique event ID as proof that a company has been identified.
        for title, subject in (
            ("새빛출판 김민준 대표 사임…지분 매각 추진에 반발", "사임"),
            ("새빛출판 김민준 대표 사임…지분 매각 추진에 반발", "김민준"),
            ("테크협회, 교류회 개최…기술이전·기업 매각 전략 공유", "기술이전"),
            ("BlueAI, 주식·워런트 현금 공개매수", "현금"),
        ):
            with self.subTest(subject=subject):
                item = ClassifiedItem(
                    item=NewsItem(
                        title, "https://example.com/current", "test",
                        datetime(2026, 10, 20, tzinfo=timezone.utc),
                        metadata={
                            "companies": [subject],
                            "transaction_parties": [subject],
                            "transaction_party_roles": {"target": [subject]},
                        },
                    ),
                    stage="진행 중 딜/매각설", sector="기타", confidence="보통",
                    score=50, summary=title, needs_review=True,
                    event_type="mna", deal_status="process", geography="unknown",
                    story_role="transaction",
                )
                cluster = IssueCluster(key=subject, representative=item, items=[item])
                event_id = "event:ownership-transfer:" + subject
                with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
                    result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
                self.assertEqual(result.public_event_ids, [])
                self.assertTrue(
                    {"invalid_identity_subject", "invalid_or_generic_party"}.intersection(
                        result.review_entries[0].reason_codes
                    )
                )

    def test_named_target_is_checked_independently_of_legacy_id_format(self):
        row = classify_item(NewsItem(
            "새빛테크, 누리센서 경영권 인수 계약",
            "https://example.com/named-deal", "test",
            datetime(2026, 10, 20, tzinfo=timezone.utc),
            "새빛테크가 누리센서 지분 100%를 인수하는 계약을 체결했다.",
        ), load_queries())
        cluster = IssueCluster(key="old-fallback", representative=row, items=[row])
        event_id = "event:article:old-fallback"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id], result.review_entries)

    def test_publisher_letter_suffix_retains_date_check_without_guessing_other_ids(self):
        self.assertEqual(
            safe_article_url_date("https://www.hankyung.com/article/202609094300r"),
            date(2026, 9, 9),
        )
        self.assertEqual(
            safe_article_url_date("https://www.hankyung.com/article/202610191359i"),
            date(2026, 10, 19),
        )
        self.assertIsNone(
            safe_article_url_date("https://example.com/article/202609094300r")
        )

    def test_generic_product_is_not_a_named_target_for_fallback_recovery(self):
        row = classify_item(NewsItem(
            "새빛금융, 전통 보험 인수…앞날은 험난",
            "https://example.com/insurance-analysis", "test",
            datetime(2026, 10, 20, tzinfo=timezone.utc),
        ), load_queries())
        row.event_type = "mna"
        row.story_role = "transaction"
        row.item.metadata["companies"] = ["새빛금융", "보험", "잔여지분"]
        row.item.metadata["transaction_party_roles"] = {"target": ["보험"]}
        cluster = IssueCluster(key="generic-fallback", representative=row, items=[row])
        event_id = "event:article:generic-fallback"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("article_fallback_transaction_identity", result.review_entries[0].reason_codes)


if __name__ == "__main__":
    unittest.main()
