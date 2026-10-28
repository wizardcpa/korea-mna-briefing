import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.issues import ENTITY_REGISTRY, canonical_company_name, cluster_items, issue_debug
from newsclipper.models import NewsItem
from newsclipper.renderers import _tender_counterstatement_extra


ROOT = Path(__file__).resolve().parents[1]


class JypIssuerAliasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = json.loads((ROOT / 'config/queries.json').read_text(encoding='utf-8'))
        cls.rows = json.loads((ROOT / 'tests/fixtures/oct28_identity_observations.json').read_text(encoding='utf-8'))['items']

    def article(self, fragment):
        row = next(dict(row) for row in self.rows if fragment in row['url'])
        row['published_at'] = datetime.fromisoformat(row['published_at'])
        return classify_item(NewsItem(**row), self.queries)

    def test_exact_official_issuer_and_trading_names_resolve_to_same_entity(self):
        names = ('JYP', 'JYP Ent', 'JYP Ent.', 'JYP Entertainment', 'JYP엔터',
                 'JYP엔터테인먼트', '제이와이피엔터테인먼트', '주식회사 제이와이피엔터테인먼트')
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(canonical_company_name(name), 'jyp')
                self.assertEqual(ENTITY_REGISTRY.resolve(name).entity_id, 'entity:name:jyp')

    def test_other_group_entities_are_not_parent_aliases(self):
        for name in ('JYP퍼블리싱', 'JYP Publishing', 'JYP재팬', 'JYP Japan',
                     'JYP Entertainment Japan', 'JYP파트너스', 'JYP Partners'):
            with self.subTest(name=name):
                self.assertNotEqual(canonical_company_name(name), 'jyp')
                self.assertNotEqual(getattr(ENTITY_REGISTRY.resolve(name), 'entity_id', None), 'entity:name:jyp')

    def test_actual_warning_and_issuer_denial_cluster_and_keep_counterstatement(self):
        warning = self.article('20106722')
        denial = self.article('idxno=16259939')
        clusters = cluster_items([warning, denial])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(canonical_company_name(denial.item.metadata['transaction_party_roles']['target'][0]), 'jyp')
        self.assertIs(_tender_counterstatement_extra(warning, [denial]), denial)

    def test_same_named_buyer_cannot_merge_parent_and_subsidiary_sales(self):
        items = [classify_item(NewsItem(title, 'https://example.com/'+str(i), 'example.com',
            datetime(2026, 10, 28, tzinfo=timezone.utc), '', 'naver_news'), self.queries)
            for i, title in enumerate(('한빛, JYP 인수 계약', '한빛, JYP퍼블리싱 인수 계약',
                                      '한빛, JYP재팬 인수 계약', '한빛, JYP Publishing 인수 계약'))]
        self.assertEqual(len(cluster_items(items)), 4)

    def test_longer_english_subsidiary_name_is_not_scanned_as_parent_alias(self):
        item = classify_item(NewsItem('한빛, JYP Entertainment Japan 인수 계약',
            'https://example.com/japan', 'example.com', datetime(2026, 10, 28, tzinfo=timezone.utc),
            '', 'naver_news'), self.queries)
        self.assertNotIn('jyp', issue_debug(item)['canonical_entities'])


if __name__ == '__main__':
    unittest.main()
