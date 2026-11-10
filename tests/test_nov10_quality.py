import copy
import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem, ClassifiedItem, Briefing
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import (
    _headline_evidence_signature, _validated_parties,
    run_pre_send_quality_gate,
)
from newsclipper.renderers import render_telegram


NOW = datetime.fromisoformat('2026-11-10T08:11:59+09:00')


def article(title, *, snippet='', metadata=None, origin='news_search', event_type='mna', key='one'):
    item = ClassifiedItem(
        item=NewsItem(title, 'https://example.com/' + key, 'fixture',
                      datetime.fromisoformat('2026-11-09T16:00:00+09:00'), snippet,
                      origin, copy.deepcopy(metadata or {})),
        stage='진행 중 딜/매각설', sector='기타', confidence='높음', score=50,
        summary=title, event_type=event_type, deal_status='process',
        geography='domestic', story_role='transaction',
    )
    return IssueCluster(key, item, [item])


class November10QualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = json.loads((Path(__file__).parent / 'fixtures/nov10_quality_observations.json').read_text(encoding='utf-8'))['groups']
        cls.config = load_queries()
        cls.saved = {}

    def actual(self, group):
        if group not in self.saved:
            raw = [NewsItem(**{**copy.deepcopy(row), 'published_at': datetime.fromisoformat(row['published_at'])})
                   for row in self.rows[group]]
            canonical, _ = _coalesce_recent_canonical_items(raw)
            preflight = run_daily_preflight([classify_item(item, self.config) for item in canonical])
            self.saved[group] = copy.deepcopy(preflight.clusters)
        return copy.deepcopy(self.saved[group])

    def gate(self, clusters):
        return run_pre_send_quality_gate(clusters, selected_event_ids=[history_event_id(c) for c in clusters], as_of=NOW)

    def test_actual_filings_keep_verified_target_and_omit_generic_tendering_seller(self):
        clusters = self.actual('filings')
        gate = self.gate(clusters)
        self.assertEqual(len(gate.public_event_ids), 2, gate.review_entries)
        self.assertEqual(gate.review_entries, [])
        review = next(row for row in gate.field_reviews if row['field'] == 'transaction_parties')
        self.assertEqual(review['evidence']['rejected_values'], ['공개매수 응모주주'])
        self.assertEqual(review['evidence']['provenance'], 'filing_counterparty_group')
        fortuna = next(c for c in clusters if '삼성화재' in c.representative.item.title)
        valid, invalid = _validated_parties(fortuna)
        self.assertTrue(any('포튜나' in name for name in valid))
        self.assertEqual(invalid, [])

    def test_schema_label_in_actual_target_still_blocks_filing(self):
        cluster = self.actual('filings')[0]
        meta = cluster.representative.item.metadata
        meta['transaction_party_roles']['target'] = ['직업']
        meta['transaction_material_fields']['target'] = '직업'
        result = self.gate([cluster])
        self.assertFalse(result.public_event_ids)
        self.assertIn('dart_schema_party', result.review_entries[0].reason_codes)

    def test_tendering_shareholder_is_not_accepted_as_target(self):
        cluster = next(c for c in self.actual('filings') if '더블유게임즈' in c.representative.item.title)
        meta = cluster.representative.item.metadata
        meta['transaction_party_roles']['target'] = ['공개매수 응모주주']
        meta['transaction_material_fields']['target'] = '공개매수 응모주주'
        result = self.gate([cluster])
        self.assertFalse(result.public_event_ids)
        self.assertIn('dart_schema_party', result.review_entries[0].reason_codes)

    def test_spaced_legal_name_requires_structured_filing_provenance(self):
        cluster = next(c for c in self.actual('filings') if '삼성화재' in c.representative.item.title)
        cluster.representative.item.origin = 'news_search'
        self.assertIn('포튜나 탑코 유한회사(Fortuna Topco Limited)', _validated_parties(cluster)[1])

    def test_actual_canopius_total_and_contribution_keep_existing_amount_free_title(self):
        clusters = self.actual('canopius')
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(len(cluster.items), 14)
        self.assertIn('price:2.26조원', material_event_facts(cluster))
        self.assertIn('price:3조원', material_event_facts(cluster))
        result = self.gate(clusters)
        self.assertEqual(len(result.public_event_ids), 1, result.review_entries)
        review = next(row['evidence'] for row in result.field_reviews if row['field'] == 'amount')
        selected = next(i for i in cluster.items if i.item.url == review['selected_amount_free_url'])
        self.assertNotIn('조', selected.item.title)
        self.assertIn('캐노피우스', selected.item.title)
        text = render_telegram(Briefing(NOW, cluster.items, [], delivery_clusters=clusters,
                                       display_event_ids=result.public_event_ids))
        self.assertIn(selected.item.title, text)
        self.assertNotIn('3조', text)
        self.assertNotIn('2.26조', text)

    def test_two_current_totals_remain_blocking(self):
        cluster = self.actual('canopius')[0]
        current = copy.deepcopy(cluster.items[0])
        current.item.title = '삼성화재, 캐노피우스 4조원에 인수 계약'
        current.item.raw_snippet = '이번 캐노피우스 인수대금은 4조원이다.'
        current.item.url = 'https://example.com/conflicting-current-consideration'
        cluster.items.append(current)
        result = self.gate([cluster])
        self.assertFalse(result.public_event_ids)
        self.assertIn('conflicting_transaction_amounts', result.review_entries[0].reason_codes)

    def test_final_gate_compares_same_target_despite_split_ids_and_incidental_parties(self):
        titles = ['JTBC, 내년 1월 새 주인 찾는다 "공정하게 매각 진행할 것"',
                  'JTBC 결국 새 주인 찾는다…오늘부터 공개 매각, 내년 1월 윤곽',
                  'JTBC 신규 자본 유치로 경영권 매각 본격화 : 내년 1월이면 새 주인 윤곽 드러난다']
        clusters = [article(title, metadata={'companies':['JTBC', other]},
                            key=f'event:deal:jtbc|{other}|acquisition')
                    for title, other in zip(titles, ['태광', 'CJ', '신세계'])]
        self.assertEqual(len({_headline_evidence_signature(c) for c in clusters}), 1)
        self.assertTrue(_headline_evidence_signature(clusters[0]))
        with patch('newsclipper.quality_gate.history_event_id', side_effect=lambda c: c.key):
            result = run_pre_send_quality_gate(clusters, selected_event_ids=[c.key for c in clusters], as_of=NOW)
        self.assertEqual(len(result.public_event_ids), 1, result.review_entries)
        self.assertEqual(len(result.duplicate_groups), 1)

    def test_asset_and_completion_are_not_sale_process_duplicates(self):
        sale = article('새봄, 내년 1월 새 주인 찾는다')
        other = [article('새봄, 북미 사업 매각 추진'), article('새봄, 유럽 사업 매각 추진'),
                 article('새봄, 경영권 매각 완료')]
        signature = _headline_evidence_signature(sale)
        self.assertTrue(signature)
        self.assertTrue(all(_headline_evidence_signature(c) != signature for c in other))

    def test_distinct_round_and_tranche_keep_separate_funding_signatures(self):
        cases = [article(title, event_type='startup_funding') for title in (
            '새봄, 시리즈A 투자 유치', '새봄, 시리즈B 투자 유치',
            '새봄, 시리즈A 2차 투자 유치')]
        signatures = [_headline_evidence_signature(c) for c in cases]
        self.assertTrue(all(signatures))
        self.assertEqual(len(set(signatures)), 3)

    def test_final_gate_preserves_single_and_double_digit_financing_installments(self):
        from newsclipper.issues import cluster_items
        for installments in [(1, 2), (10, 11)]:
            with self.subTest(installments=installments):
                items = [classify_item(NewsItem(
                    f'새봄, 시리즈C {number}차 투자 유치',
                    f'https://example.com/financing-{number}', 'fixture', NOW,
                    f'새봄은 시리즈C {number}차 투자를 유치했다.'), self.config)
                    for number in installments]
                clusters = cluster_items(items)
                self.assertEqual(len(clusters), 2)
                self.assertEqual(len({_headline_evidence_signature(c) for c in clusters}), 2)
                gate = self.gate(clusters)
                self.assertEqual(len(gate.public_event_ids), 2, gate.review_entries)
                self.assertEqual(gate.duplicate_groups, [])

    def test_secondary_battery_term_is_not_a_financing_installment(self):
        ordinary = article('새봄, 시리즈C 투자 유치', event_type='startup_funding')
        battery = article('새봄, 시리즈C 투자 유치…2차전지 소재 사업 확대',
                          event_type='startup_funding')
        self.assertTrue(_headline_evidence_signature(ordinary))
        self.assertEqual(_headline_evidence_signature(ordinary), _headline_evidence_signature(battery))

    def test_generic_data_center_cannot_be_published_as_a_corporate_target(self):
        title = '구글, 사업 차질 빚은 크루소 AI 데이터센터 인수…170억달러 투자'
        snippet = ('이는 데이터센터 건설을 위한 투자 계획으로, 크루소에 지급한 인수대금은 공개되지 않았다. '
                   '크루소는 오픈AI·오라클의 스타게이트 프로젝트에 참여하는 AI 데이터센터 전문 스타트업으로, '
                   '지난 9월 39억달러를 조달하며...')
        item = classify_item(NewsItem(title,
            'https://www.aitimes.com/news/articleView.html?idxno=217148', 'aitimes.com',
            datetime.fromisoformat('2026-11-09T11:36:00+09:00'), snippet, 'naver_news'), self.config)
        from newsclipper.issues import cluster_items
        cluster = cluster_items([item])[0]
        result = self.gate([cluster])
        self.assertFalse(result.public_event_ids)
        self.assertIn('invalid_identity_subject', result.review_entries[0].reason_codes)
        self.assertEqual(cluster.representative.item.url, item.item.url)
        self.assertNotIn('price:170억달러', material_event_facts(cluster))

    def test_named_data_center_is_not_rejected_as_generic_asset_class(self):
        cluster = article('한빛, 새봄데이터센터 인수 추진',
                          metadata={'companies': ['한빛', '새봄데이터센터']})
        result = self.gate([cluster])
        self.assertEqual(result.review_entries, [])
        self.assertEqual(len(result.public_event_ids), 1)

    def test_actual_general_merger_remedy_reform_is_one_public_policy_card(self):
        clusters = self.actual('policy')
        result = self.gate(clusters)
        self.assertEqual(len(result.public_event_ids), 1,
                         [(r.title, r.reason_codes) for r in result.review_entries])
        chosen = next(c for c in clusters if history_event_id(c) == result.public_event_ids[0])
        self.assertEqual(chosen.representative.event_type, 'governance')
        self.assertEqual(len(clusters), 1)


if __name__ == '__main__':
    unittest.main()
