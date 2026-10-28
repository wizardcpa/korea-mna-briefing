import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, explicit_funding_recipient
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.renderers import _cluster_transaction_parties

ROOT = Path(__file__).resolve().parents[1]


class FundingPartyScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = json.loads((ROOT/'config/queries.json').read_text(encoding='utf-8'))

    def test_pre_series_round_prefix_cannot_become_recipient_or_erase_sector(self):
        for round_label in ('프리 시리즈B', '프리시리즈B', 'pre-series B'):
            title = f'메디큐스타, {round_label} 투자 유치'
            self.assertEqual(explicit_funding_recipient(title), '메디큐스타')
            item = classify_item(NewsItem(title, 'https://example.com/pre-series', 'example.com',
                raw_snippet='AI 기반 결핵 진단 의료기기'), self.queries)
            self.assertEqual(item.item.metadata['transaction_party_roles']['target'], ['메디큐스타'])
            self.assertEqual(item.sector, '바이오/헬스케어')

    def test_actual_quoted_product_description_is_not_a_transaction_party(self):
        rows = json.loads((ROOT/'tests/fixtures/oct28_identity_observations.json').read_text(encoding='utf-8'))['items']
        row = next(dict(row) for row in rows if '2026102715015953257' in row['url'])
        row['published_at'] = datetime.fromisoformat(row['published_at'])
        item = classify_item(NewsItem(**row), self.queries)
        parties = _cluster_transaction_parties(cluster_items([item])[0])
        self.assertIn('니어랩스', parties)
        self.assertNotIn('맛집', parties)
        self.assertNotIn('여행', parties)
        self.assertNotIn('지도', parties)

    def test_adverbs_actions_and_unnamed_company_roles_are_not_named_parties(self):
        for token in ('물색', '당장', '가족회사'):
            self.assertEqual(clean_company_candidate(token), '')
        for named_party in ('김동선', '한화M&S', '3M', '11번가'):
            self.assertEqual(clean_company_candidate(named_party), named_party)


if __name__ == '__main__':
    unittest.main()
