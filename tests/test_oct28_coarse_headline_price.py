import copy
import unittest
from datetime import datetime

from newsclipper.event_history import history_event_id
from newsclipper.models import Briefing
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram
from tests.test_sep16_full_quality import full_cluster


class CoarseHeadlinePriceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = full_cluster('me2on')

    def setUp(self):
        self.cluster = copy.deepcopy(self.original)
        self.coarse = next(item for item in self.cluster.items if '1천억' in item.item.title)
        self.filing = next(item for item in self.cluster.items if item.item.origin == 'dart'
                           and '타법인주식및출자증권취득결정' in item.item.title)

    def review(self):
        event_id = history_event_id(self.cluster)
        return event_id, run_pre_send_quality_gate([self.cluster], selected_event_ids=[event_id])

    def assert_price_held(self):
        _, result = self.review()
        self.assertEqual(result.public_event_ids, [])
        self.assertTrue(any('conflicting_transaction_amounts' in entry.reason_codes for entry in result.review_entries))

    def test_same_article_and_filing_support_select_existing_precise_headline(self):
        event_id, result = self.review()
        self.assertEqual(result.public_event_ids, [event_id], result.review_entries)
        rounding = next(row for row in result.field_reviews if row.get('disposition') == 'prefer_precise_source')
        self.assertEqual(rounding['evidence']['normalized_price_facts'], ['price:980억원'])
        self.assertIn('dart.fss.or.kr', rounding['evidence']['coarse_headline_normalizations'][0]['official_source_url'])
        primary_url = self.coarse.item.metadata['_publication_primary_url']
        primary = next(item for item in self.cluster.items if item.item.url == primary_url)
        self.assertIn('980', primary.item.title)
        self.assertIn('1천억', self.coarse.item.title)  # Original source is preserved.
        briefing = Briefing(datetime.fromisoformat('2026-09-16T08:10:00+09:00'),
            self.cluster.items, [], delivery_clusters=[self.cluster], display_event_ids=[event_id])
        text = render_telegram(briefing)
        self.assertIn('980', text)
        self.assertNotIn('1천억', text)
        self.assertNotIn('price:1000억원', briefing.delivered_event_facts.get(event_id, []))

    def test_precise_competing_1000_and_980_remain_held(self):
        self.coarse.item.title = self.coarse.item.title.replace('1천억', '1000억원')
        self.assert_price_held()

    def test_other_articles_cannot_replace_missing_same_article_body_evidence(self):
        self.coarse.item.raw_snippet = '카카오게임즈는 미투온을 인수한다. 구체적인 거래 조건은 언급하지 않았다.'
        self.assert_price_held()

    def test_another_target_amount_in_same_article_does_not_corroborate_rounding(self):
        self.coarse.item.raw_snippet = '카카오게임즈는 한빛게임 지분을 약 980억원에 인수하기로 결의했다.'
        self.assert_price_held()

    def test_wrong_target_filing_cannot_supply_official_total(self):
        self.filing.item.metadata['transaction_party_roles']['target'] = ['한빛게임']
        self.filing.item.metadata['transaction_material_fields']['target'] = '한빛게임'
        self.assert_price_held()

    def test_competing_exact_official_total_is_not_hidden_by_coarse_news(self):
        conflicting = copy.deepcopy(self.filing)
        conflicting.item.url = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260915909999'
        conflicting.item.metadata['transaction_value'] = '100,000,000,000'
        conflicting.item.metadata['transaction_material_fields']['transaction_amount'] = '100,000,000,000'
        self.cluster.items.append(conflicting)
        self.assert_price_held()


if __name__ == '__main__':
    unittest.main()
