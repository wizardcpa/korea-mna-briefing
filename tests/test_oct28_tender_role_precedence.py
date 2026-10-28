import unittest
from datetime import datetime

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import extract_companies, headline_primary_transaction_target
from newsclipper.config import load_queries
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem


class TenderRolePrecedenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def item(self, title, snippet='', suffix='one'):
        return NewsItem(title=title, raw_snippet=snippet,
                        url=f'https://example.test/{suffix}', source='test', origin='naver_news',
                        published_at=datetime.fromisoformat('2026-10-28T07:00:00+09:00'))

    def test_target_led_outcomes_keep_bidder_and_distinct_targets(self):
        items = []
        for target in ('대상테크', '다른테크'):
            title = f'{target}, 인수파트너스측 공개매수 실패'
            snippet = f'인수파트너스가 {target} 공개매수를 진행했으나 조건을 충족하지 못했다.'
            item = classify_item(self.item(title, snippet, target), self.queries)
            self.assertEqual(item.item.metadata['transaction_party_roles'],
                             {'buyer': ['인수파트너스'], 'target': [target]})
            self.assertEqual(headline_primary_transaction_target(title, snippet), target)
            self.assertNotIn('인수파트너스측', item.item.metadata['companies'])
            items.append(item)
        self.assertEqual(len(cluster_items(items)), 2)

    def test_buyer_first_tender_preserves_both_roles(self):
        item = classify_item(self.item('인수파트너스, 대상테크 공개매수 추진',
                                       '인수파트너스가 대상테크 공개매수를 진행한다.'), self.queries)
        self.assertEqual(item.item.metadata['transaction_party_roles'],
                         {'buyer': ['인수파트너스'], 'target': ['대상테크']})

    def test_quoted_issuer_with_space_before_comma_uses_particle_evidence(self):
        for title in ("'가비아' , 맥쿼리가 공개매수", '[단독] “가비아”  , 맥쿼리가 공개매수'):
            with self.subTest(title=title):
                self.assertEqual(extract_companies(self.item(title)), ['가비아', '맥쿼리'])

    def test_literal_company_names_are_not_globally_particle_stripped(self):
        for target in ('메가', '카카오페이', '측량솔루션'):
            with self.subTest(target=target):
                self.assertEqual(headline_primary_transaction_target(f'인수파트너스, {target} 공개매수'), target)


if __name__ == '__main__':
    unittest.main()
