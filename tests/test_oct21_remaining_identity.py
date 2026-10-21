import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    clean_company_candidate, headline_primary_transaction_target,
    is_plausible_transaction_entity,
)
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import (
    _canonical_entity_set, _entity_variant_occurs, _normalize,
    entity_identity_context,
)
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight


class October21RemainingIdentityTests(unittest.TestCase):
    def article(self, title, snippet='', index=0):
        return classify_item(NewsItem(
            title, f'https://example.com/remaining/{index}', 'fixture',
            datetime.fromisoformat('2026-10-21T07:00:00+09:00'), snippet, 'naver_news',
        ), load_queries())

    def actual(self, term):
        fixture = json.loads((Path(__file__).parent / 'fixtures/oct21_remaining_identity.json').read_text(encoding='utf8'))
        row = next(dict(x) for x in fixture['articles'] if term in x['title'])
        row['published_at'] = datetime.fromisoformat(row['published_at'])
        return classify_item(NewsItem(**row), load_queries())

    def test_han_character_alias_requires_its_source_spelling(self):
        for alias, false_text, true_text in (
            ('수협銀', '카스카디아CC 인수 협상', '수협銀, 새봄증권 인수 협상'),
            ('우리銀', '우리 협상은 진행 중', '우리銀이 새봄증권 인수를 추진한다'),
            ('푸른社', '푸른 바다의 협상', '푸른社의 지분 매각'),
        ):
            self.assertFalse(_entity_variant_occurs(alias, raw_text=false_text, normalized_text=_normalize(false_text)))
            self.assertTrue(_entity_variant_occurs(alias, raw_text=true_text, normalized_text=_normalize(true_text)))

    def test_actual_cascadia_uses_the_named_target_not_a_phantom_bank(self):
        actual = self.actual('카스카디아')
        self.assertEqual(headline_primary_transaction_target(actual.item.title), '카스카디아CC')
        with entity_identity_context([actual]):
            self.assertNotIn('수협은행', _canonical_entity_set(actual))
        result = run_daily_preflight([actual])
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(history_event_id(result.clusters[0]), 'event:ownership-transfer:카스카디아cc')

    def test_negotiations_for_other_assets_and_real_bank_deals_stay_separate(self):
        actual = self.actual('카스카디아')
        other = self.article('한투금융, 새봄CC 인수 협상…운영 방침 변수', index=1)
        bank = self.article('수협銀, 푸른증권 인수 협상…가격 조율', index=2)
        with entity_identity_context([bank]):
            self.assertIn('수협은행', _canonical_entity_set(bank))
        clusters = run_daily_preflight([actual, other, bank]).clusters
        self.assertEqual(len(clusters), 3)
        self.assertEqual(len({history_event_id(c) for c in clusters}), 3)

    def test_industry_noun_cannot_become_a_company(self):
        for name in ('언론', '언론사', '매체'):
            self.assertEqual(clean_company_candidate(name), '')
            self.assertFalse(is_plausible_transaction_entity(name, title=f'{name} 인수전에 가려진 본업 투자'))
        self.assertTrue(is_plausible_transaction_entity('푸른언론', title='새봄그룹, 푸른언론 인수 협상'))
        actual = self.actual('언론 인수전에')
        with entity_identity_context([actual]):
            self.assertNotIn('언론', _canonical_entity_set(actual))
        for cluster in run_daily_preflight([actual]).clusters:
            self.assertNotEqual(history_event_id(cluster), 'event:ownership-transfer:언론')

    def test_process_target_does_not_flatten_named_assets_or_split_english_names(self):
        assets = [self.article(f'새봄홀딩스 {place} 건물 매각 추진', index=i)
                  for i, place in enumerate(('대전', '광주'))]
        for item in assets:
            self.assertEqual(headline_primary_transaction_target(item.item.title), '')
        clusters = run_daily_preflight(assets).clusters
        self.assertEqual(len(clusters), 2)
        self.assertEqual(len({history_event_id(c) for c in clusters}), 2)
        self.assertEqual(headline_primary_transaction_target(
            '새봄그룹, 기술기업 Green Horizon 인수 추진'), 'Green Horizon')
        self.assertNotEqual(headline_primary_transaction_target(
            '새봄그룹, Green Horizon 인수 추진'), 'Horizon')


if __name__ == '__main__':
    unittest.main()
