import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate, _syndicated_acquisition_amount_review
from newsclipper.quality_gate import _price_facts_are_compatible
from newsclipper.dart_details import is_dart_schema_label_value
from newsclipper.transaction_claims import amount_role_claims


class November11AmountQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov11_amount_observations.json').read_text(encoding='utf-8'))['items']
        raw = [NewsItem(**{**row, 'published_at': datetime.fromisoformat(row['published_at'])}) for row in rows]
        canonical, _ = _coalesce_recent_canonical_items(raw)
        cls.clusters = run_daily_preflight([classify_item(item, load_queries()) for item in canonical]).clusters

    def main_cluster(self):
        return copy.deepcopy(max(self.clusters, key=lambda c: len(c.items)))

    def test_actual_main_transaction_survives_incidental_party_and_role_mixed_amounts(self):
        cluster = self.main_cluster()
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)],
                                          as_of=datetime.fromisoformat('2026-11-11T08:12:19+09:00'))
        self.assertEqual(result.review_entries, [])
        self.assertEqual(len(result.public_event_ids), 1)
        review = next(row['evidence'] for row in result.field_reviews if row['field'] == 'amount')
        self.assertEqual(review['review_kind'], 'syndicated_transaction_total_and_contributions')
        self.assertTrue(review['suppress_amount'])
        selected = next(i for i in cluster.items if i.item.url == review['selected_amount_free_url'])
        self.assertIn('캐노피우스', selected.item.title)
        self.assertIn('계약', selected.item.title)

    def test_conflicting_true_totals_are_not_released(self):
        cluster = self.main_cluster()
        extra = copy.deepcopy(cluster.representative)
        extra.item.title = '삼성화재, 캐노피우스 공동 인수 계약'
        extra.item.raw_snippet = '전체 인수금액은 4조원이다.'
        extra.item.url = 'https://example.org/conflicting-total'
        cluster.items.append(extra)
        facts = sorted(set(material_event_facts(cluster)) | {'price:4조원'})
        self.assertIsNone(_syndicated_acquisition_amount_review(cluster, [f for f in facts if f.startswith('price:')]))

    def test_amount_roles_do_not_cross_another_amount_or_observation(self):
        claims = amount_role_claims('전체 인수금액은 3조원. KIC는 3억달러를 투자한다. | 매출은 5조원이다. 인수대금은 미공개다.')
        self.assertEqual([(c['role'], c['currency']) for c in claims],
                         [('transaction_total', 'krw'), ('contribution', 'usd'), ('operating_metric', 'krw')])
        claims = amount_role_claims('인수금융은 300억원, 기업가치는 800억원. 공장 증설 투자 500억원.')
        self.assertEqual([c['role'] for c in claims], ['financing', 'enterprise_value', 'capital_spending'])

    def test_unexplained_extra_price_keeps_review(self):
        cluster = self.main_cluster()
        facts = sorted(f for f in material_event_facts(cluster) if f.startswith('price:'))
        self.assertIsNone(_syndicated_acquisition_amount_review(cluster, facts + ['price:7000억원']))

    def test_old_or_other_company_contribution_cannot_explain_current_price(self):
        for unrelated in ('지난해 별개 회사 새봄에 대한 출자액은 7억달러다.',
                          '새봄은 7억달러를 출자했다.',
                          '삼성화재는 푸른보험에 7억달러를 투자한다.',
                          '캐노피우스 입찰 경쟁자인 새봄은 삼성화재를 제치기 위해 7억달러를 투자한다.',
                          '삼성화재는 캐노피우스 인수와 함께 서버설비에 7억달러를 투자한다.'):
            cluster = self.main_cluster()
            cluster.representative.item.raw_snippet += ' | ' + unrelated
            facts = sorted(f for f in material_event_facts(cluster) if f.startswith('price:'))
            self.assertIsNone(_syndicated_acquisition_amount_review(cluster, facts + ['price:7억달러']))

    def test_unit_price_and_official_total_have_distinct_dimensions(self):
        cluster = self.main_cluster()
        cluster.items = [copy.deepcopy(cluster.representative)]
        news = cluster.items[0]
        news.item.title = '한빛, 새봄 ADS당 16.25달러 공개매수'
        news.item.raw_snippet = ''
        filing = copy.deepcopy(news)
        filing.item.origin = 'dart'
        filing.item.title = '한빛 - 타법인주식및출자증권취득결정'
        filing.item.metadata = {'dart_detail_status':'ok', 'transaction_material_fields':{
            'target':'새봄', 'transaction_amount':'356,108,188,150'}}
        cluster.items.append(filing)
        self.assertTrue(_price_facts_are_compatible('price:16.25달러','price:3561억원',clusters=[cluster]))
        self.assertTrue(_price_facts_are_compatible('price:16.25달러','price:3560억원',clusters=[cluster]))
        self.assertFalse(_price_facts_are_compatible('price:16.25달러','price:3560.0억원',clusters=[cluster]))
        self.assertFalse(_price_facts_are_compatible('price:16.25달러','price:16.50달러',clusters=[cluster]))
        self.assertFalse(_price_facts_are_compatible('price:16.25달러','price:4000억원',clusters=[cluster]))
        filing.item.title = '누리 - 타법인주식및출자증권취득결정'
        self.assertFalse(_price_facts_are_compatible('price:16.25달러','price:3561억원',clusters=[cluster]))
        filing.item.title = '한빛 - 타법인주식및출자증권취득결정'
        filing.item.metadata['transaction_material_fields']['target'] = '푸른보험'
        self.assertFalse(_price_facts_are_compatible('price:16.25달러','price:3561억원',clusters=[cluster]))
        filing.item.metadata['transaction_material_fields']['target'] = '새봄'
        news.item.title = '한빛, 새봄 16.25달러에 인수'
        self.assertFalse(_price_facts_are_compatible('price:16.25달러','price:3561억원',clusters=[cluster]))

    def test_filing_table_labels_are_not_company_names(self):
        for label in ('공개매수가격 (대상회사)', '금액(원)'):
            self.assertTrue(is_dart_schema_label_value(label))
        for name in ('대상', '대상홀딩스', '에스텍'):
            self.assertFalse(is_dart_schema_label_value(name))

    def test_actual_ads_price_and_filing_total_are_both_valid(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov11_amount_observations.json').read_text(encoding='utf-8'))['unit_price_items']
        raw = [NewsItem(**{**row, 'published_at':datetime.fromisoformat(row['published_at'])}) for row in rows]
        canonical, _ = _coalesce_recent_canonical_items(raw)
        clusters = run_daily_preflight([classify_item(item,load_queries()) for item in canonical]).clusters
        self.assertEqual(len(clusters),1)
        gate = run_pre_send_quality_gate(clusters,selected_event_ids=[history_event_id(c) for c in clusters],
                                        as_of=datetime.fromisoformat('2026-11-11T08:12:19+09:00'))
        self.assertEqual([r.reason_codes for r in gate.review_entries],[])
        self.assertEqual(len(gate.public_event_ids),1)


if __name__ == '__main__':
    unittest.main()
