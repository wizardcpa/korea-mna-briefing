from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.quality_gate import _is_invalid_party, run_pre_send_quality_gate


class September18QualityGateTest(unittest.TestCase):
    def test_actual_withdrawal_is_not_quarantined_by_incidental_extraction_noise(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/sep18_identity_raw.json').read_text(encoding='utf-8'))
        rows = []
        for raw in fixture['items']:
            if '네이버' not in raw['title']:
                continue
            raw['published_at'] = datetime.fromisoformat(raw['published_at'])
            rows.append(classify_item(NewsItem(**raw), load_queries()))
        rows[0].item.metadata['companies'] = list(rows[0].item.metadata.get('companies', [])) + ['시장', '하면서']
        clusters = cluster_items(rows)
        ids = [history_event_id(c) for c in clusters]
        result = run_pre_send_quality_gate(clusters, selected_event_ids=ids)
        self.assertEqual(len(result.public_event_ids), 1, result.review_entries)
        self.assertIn('bidder-withdrawal:네이버|우아한형제들', result.public_event_ids[0])
        text = render_telegram(Briefing(datetime.now(timezone.utc), rows, [], delivery_clusters=clusters))
        self.assertNotIn('관련 회사:', text)
        self.assertNotIn('단독, 우버', text)

    def test_generic_property_prose_cannot_pass_as_transaction_subject(self):
        for value in ("본사", "19개점", "직접", "국채", "홈플러스인가이후대형마트사업부문"):
            with self.subTest(value=value):
                self.assertTrue(_is_invalid_party(value))
        for value in ("모티브링크", "MOTILINK INDIA PRIVATE", "DNM AUTOPOWER PRIVATE", "범한산업"):
            with self.subTest(value=value):
                self.assertFalse(_is_invalid_party(value))

    def test_ambiguous_prior_enforcement_is_review_not_silent_merge(self):
        row = classify_item(NewsItem(
            "미공개정보 악용에 칼 빼든 금융당국…불공정거래 4건 검찰 고발",
            "https://example.com/current-enforcement", "example.com",
            datetime(2026, 9, 18, tzinfo=timezone.utc),
            "재무적 투자자가 양수도 계약 정보를 이용한 거래가 적발됐다.", "naver_news"), load_queries())
        marker = {
            "candidate_event_ids": ["event:enforcement:ssc:2026-09-16:insider-information:meeting-16:cases-4"],
            "matched_evidence": ["same_explicit_case_count:4", "same_misconduct_category:insider-information",
                                 "same_action:criminal-referral", "published_within_48h"],
            "missing_evidence": ["meeting_or_action_date", "specific_case_identity"],
            "prior_delivery_verified": True,
        }
        row.item.metadata['_history_duplicate_review'] = marker
        clusters = cluster_items([row])
        ids = [history_event_id(c) for c in clusters]
        result = run_pre_send_quality_gate(clusters, selected_event_ids=ids)
        self.assertEqual(result.public_event_ids, [])
        self.assertIn('uncertain_prior_enforcement_duplicate', result.review_entries[0].reason_codes)
        self.assertEqual(result.review_entries[0].evidence['prior_duplicate_review'], [marker])
        self.assertIsNone(result.review_entries[0].duplicate_of)


if __name__ == '__main__':
    unittest.main()
