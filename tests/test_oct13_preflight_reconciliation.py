"""Actual collected owner-tender coverage and guarded taxonomy reconciliation."""
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import _reconcile_owner_tender_taxonomy, run_daily_preflight, _is_named_subunit_acquisition_with_undisclosed_control
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section


NOW = datetime.fromisoformat('2026-10-12T16:00:00+09:00')


class OwnerTenderPreflightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, *, snippet='', date=NOW):
        return classify_item(NewsItem(title, 'https://example.com/' + str(len(title)), 'example.com', date, snippet), self.queries)

    def anchor(self):
        return self.article('김동선 한화M&S 사장, 개인 자금으로 지분 19% 공개매수…책임경영 강화')

    def test_all_actual_hanwha_news_and_filings_form_one_public_governance_card(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/oct13_hanwha_raw.json').read_text(encoding='utf8'))['items']
        raw = []
        for row in rows:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(item, self.queries) for item in canonical]
        relevant = [item for item in classified if is_relevant(item.item, item)]
        result = run_daily_preflight(relevant)
        self.assertEqual(result.diagnostics['taxonomy_conflict_clusters_withheld'], [])
        news_clusters = [cluster for cluster in result.clusters if any(item.item.origin != 'dart' for item in cluster.items)]
        self.assertEqual(len(news_clusters), 1)
        cluster = news_clusters[0]
        self.assertEqual(sum(len(c.items) for c in result.clusters), len(relevant))
        self.assertEqual(sum(item.item.origin == 'dart' for c in result.clusters for item in c.items), 2)
        # Issuer-only filings preserve their own evidence; they must not
        # replace the explicit personal buyer/issuer identity of news.
        self.assertIn('김동선|한화m&s|strategic-stake', cluster.key)
        self.assertEqual(public_cluster_section(cluster), '지배구조·상속·승계')
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        self.assertTrue(result.diagnostics['owner_tender_taxonomy_reconciliations'])
        self.assertTrue(all(item.event_type == 'governance' for item in cluster.items if item.item.origin != 'dart'))

    def test_matching_current_purchase_preserves_progress_and_records_original(self):
        item = self.article('김동선, 한화M&S 지분 19% 공개매수 완료')
        item.event_type = 'mna'
        item.deal_status = 'completed'
        item.control_effect = 'unknown'
        changes = _reconcile_owner_tender_taxonomy([self.anchor(), item])
        self.assertEqual(len(changes), 1)
        self.assertEqual(item.event_type, 'governance')
        self.assertEqual(item.deal_status, 'completed')
        self.assertEqual(changes[0]['previous']['event_type'], 'mna')

    def test_different_party_date_size_and_external_control_do_not_inherit_owner_context(self):
        cases = [
            self.article('김영희, 한화M&S 지분 19% 공개매수'),
            self.article('김동선, 누리제약 지분 19% 공개매수'),
            self.article('김동선, 한화M&S 지분 19% 공개매수', date=NOW - timedelta(days=1)),
            self.article('김동선, 한화M&S 지분 5% 공개매수'),
            self.article('김동선, 한화M&S 지분 19% 공개매수…경영권 분쟁'),
            self.article('김동선, 한화M&S 경영권 인수 위한 공개매수'),
        ]
        for item in cases:
            with self.subTest(title=item.item.title, date=item.item.published_at):
                original = (item.event_type, item.control_effect, item.stage)
                self.assertEqual(_reconcile_owner_tender_taxonomy([self.anchor(), item]), [])
                self.assertEqual((item.event_type, item.control_effect, item.stage), original)

    def test_actual_named_gi_acquisition_survives_without_inventing_control(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/oct13_gi_raw.json').read_text(encoding='utf8'))['items']
        raw = []
        for row in rows:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(item, self.queries) for item in canonical]
        relevant = [item for item in classified if is_relevant(item.item, item)]
        result = run_daily_preflight(relevant)
        self.assertEqual(result.diagnostics['taxonomy_conflict_clusters_withheld'], [])
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        self.assertEqual(public_cluster_section(cluster), '한국 연계 M&A')
        self.assertTrue(all(item.control_effect == 'unknown' for item in cluster.items))
        minority = next(item for item in cluster.items if item.event_type == 'minority_equity')
        for evidence in ('비경영권 소수지분 투자다.', '지분 10%를 취득했다.'):
            with self.subTest(evidence=evidence):
                original = minority.item.title
                minority.item.title = original + ' ' + evidence
                self.assertFalse(_is_named_subunit_acquisition_with_undisclosed_control(cluster))
                minority.item.title = original


if __name__ == '__main__':
    unittest.main()
