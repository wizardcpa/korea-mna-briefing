import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, extract_companies, explicit_funding_recipient, headline_primary_transaction_target, joint_acquisition_evidence
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_debug, verified_typed_event_key
from newsclipper.models import NewsItem

ROOT = Path(__file__).resolve().parents[1]


class October28IdentityRolesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads((ROOT / 'config/queries.json').read_text(encoding='utf-8'))
        cls.rows = json.loads((ROOT / 'tests/fixtures/oct28_identity_observations.json').read_text(encoding='utf-8'))['items']
        cls.cache = {}

    def article(self, url_fragment):
        row = next(row for row in self.rows if url_fragment in row['url'])
        if row['url'] not in self.cache:
            item = NewsItem(**{**copy.deepcopy(row), 'published_at': datetime.fromisoformat(row['published_at'])})
            self.cache[row['url']] = classify_item(item, self.config)
        return copy.deepcopy(self.cache[row['url']])

    def synthetic(self, title, snippet=''):
        return classify_item(NewsItem(title, 'https://example.com/'+str(hash(title)), 'example.com',
            datetime.fromisoformat('2026-10-28T07:00:00+09:00'), snippet, 'naver_news'), self.config)

    def test_joint_buyers_and_target_are_stable_across_stage_and_group_representation(self):
        items = [self.article(fragment) for fragment in ('idxno=215953', 'idxno=213889', 'idxno=92472', 'A202610270145')]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertTrue(all(item.item.metadata['transaction_party_roles']['target'] == ['대원저축은행'] for item in items))
        self.assertTrue(all('핀다' in item.item.metadata['transaction_party_roles']['buyer'] for item in items))
        self.assertTrue(all('jb금융그룹핀다' not in issue_debug(item)['canonical_entities'] for item in items))
        self.assertEqual(len({history_event_id(c) for c in cluster_items(list(reversed(items)))}), 1)
        self.assertEqual(history_event_id(clusters[0]), history_event_id(cluster_items(items[::-1])[0]))
        self.assertEqual(verified_typed_event_key(clusters[0]), clusters[0].key)

    def test_joint_buyers_are_not_a_global_parent_subsidiary_alias(self):
        first = self.synthetic('JB금융·핀다, 대원저축은행 공동 인수', 'JB금융그룹 전북은행이 핀다와 함께 대원저축은행을 인수했다.')
        second = self.synthetic('JB금융·핀다, 새봄저축은행 공동 인수', 'JB금융그룹은 핀다와 함께 새봄저축은행을 인수했다.')
        self.assertEqual(len(cluster_items([first, second])), 2)
        self.assertIn('jb금융', second.item.metadata['canonical_joint_acquisition']['buyers'])
        self.assertNotIn('전북은행', second.item.metadata['canonical_joint_acquisition']['buyers'])

    def test_distinct_joint_buyers_and_assets_remain_separate(self):
        items = [self.synthetic(title) for title in (
            '푸른금융·새봄, 다온은행 공동 인수 계약',
            '하늘금융·새봄, 다온은행 공동 인수 계약',
            '푸른금융·새봄, 늘봄은행 공동 인수 계약',
        )]
        self.assertEqual(len(cluster_items(items)), 3)

    def test_numeric_people_counts_are_not_company_names(self):
        for value in ('222명도', '35명은', '19곳도', '222명', '자본', '일본계자본', '오너일가'):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), '')
        for value in ('3M', '11번가', '8퍼센트'):
            self.assertEqual(clean_company_candidate(value), value)

    def test_descriptive_quoted_prefix_does_not_replace_funding_recipient(self):
        item = self.article('2026102715015953257')
        self.assertEqual(explicit_funding_recipient(item.item.title, item.item.raw_snippet), '니어랩스')
        self.assertEqual(item.item.metadata['transaction_party_roles']['target'], ['니어랩스'])
        self.assertIn('니어랩스', extract_companies(item.item))
        self.assertNotEqual(item.item.metadata['transaction_party_roles']['target'], ['경기혁신센터'])

    def test_issuer_response_does_not_acquire_generic_capital(self):
        item = self.article('idxno=16259939')
        self.assertEqual(item.item.metadata['transaction_party_roles']['target'], ['JYP Ent'])
        self.assertNotIn('자본', extract_companies(item.item))

    def test_bid_warning_and_named_issuer_response_keep_the_same_target(self):
        for title in ('한빛 인수하겠다는데…수상한 공개매수 발표',
                      '한빛, 공개매수설 해명…인수 제안 없어'):
            self.assertEqual(headline_primary_transaction_target(title), '한빛')
        self.assertEqual(headline_primary_transaction_target('새봄, 공개매수설 해명…인수 제안 없어'), '새봄')
        self.assertNotEqual(headline_primary_transaction_target('한빛, 새봄 인수 추진'), '한빛')

    def test_contextual_additive_particle_is_not_part_of_sale_target(self):
        item = self.article('1065574874631400')
        self.assertEqual(item.item.metadata['transaction_party_roles']['target'], ['HLL중앙'])
        self.assertNotIn('HLL중앙까지', extract_companies(item.item))

    def test_statistics_share_explicit_report_cutoff_and_not_fake_company(self):
        items = [self.article(fragment) for fragment in ('idxno=2080958', 'idxno=100060', 'idxno=1729398', 'idxno=776895')]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertTrue(clusters[0].key.startswith('report:owner-shareholdings:'))
        self.assertIn('20261022', clusters[0].key)
        self.assertTrue(all(not extract_companies(item.item) for item in items))
        self.assertTrue(all(item.item.metadata['transaction_party_roles'] == {} for item in items))
        self.assertEqual(verified_typed_event_key(clusters[0]), clusters[0].key)

    def test_saved_canonical_metadata_alone_cannot_verify_identity(self):
        item = self.synthetic('한빛, 새 제품 출시')
        item.item.metadata['canonical_joint_acquisition'] = {'target': '대원저축은행', 'buyers': ['전북은행', '핀다']}
        item.item.metadata['canonical_ownership_statistics'] = {'leader': '이재용', 'as_of': '2026-10-22'}
        self.assertEqual(verified_typed_event_key([item]), '')

    def test_different_report_cutoffs_and_population_do_not_merge(self):
        first = self.synthetic('이재용, 올해 주식 순취득…오너일가 222명 중 1위', '조사는 지난 22일까지 공시를 집계했다.')
        second = self.synthetic('이재용, 올해 주식 순취득…오너일가 223명 중 1위', '조사는 지난 27일까지 공시를 집계했다.')
        self.assertEqual(len(cluster_items([first, second])), 2)


if __name__ == '__main__':
    unittest.main()
