"""Raw Oct08 collection regressions for the restored publication policy."""
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight, _reconcile_internal_stake_transfers
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section


class October08ActualPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        data = json.loads((Path(__file__).parent/'fixtures/oct08_policy_actual_raw.json').read_text(encoding='utf8'))
        start = datetime.fromisoformat(data['collection_started_at'])
        raw = []
        for row in data['items']:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            if row['published_at'] >= start - timedelta(hours=data['lookback_hours']):
                raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(item, cls.queries) for item in canonical]
        cls.result = run_daily_preflight([item for item in classified if is_relevant(item.item, item)])

    def test_bgf_named_internal_transfer_is_one_eligible_reorganization(self):
        clusters = [c for c in self.result.clusters if any('reconciled_internal_transfer' in i.item.metadata for i in c.items)]
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertGreater(len(cluster.items), 30)
        self.assertEqual(public_cluster_section(cluster), '기업재편')
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        urls = {item.item.url for item in cluster.items}
        self.assertTrue(any('20261007900577' in url for url in urls))
        self.assertTrue(any('20261007800550' in url for url in urls))
        # The issuer-only disposal and separate treasury offer have no target
        # evidence to identify them as this parent/KNW share transfer.
        self.assertFalse(any('20261007000464' in url or '20261008000001' in url for url in urls))

    def test_shinsegae_investment_is_one_equity_card_distinct_from_completed_acquirer(self):
        investment = [c for c in self.result.clusters if any('763025' in i.item.url for i in c.items)]
        self.assertEqual(len(investment), 1)
        urls = {i.item.url for i in investment[0].items}
        self.assertTrue(any('100754' in url for url in urls))
        self.assertTrue(any('2026100709212425824' in url for url in urls))
        self.assertEqual(public_cluster_section(investment[0]), '지분투자')
        self.assertTrue(all(i.control_effect == 'unknown' for i in investment[0].items))
        acquisition = [c for c in self.result.clusters if any('2633417' in i.item.url for i in c.items)]
        self.assertEqual(len(acquisition), 1)
        self.assertEqual(len(acquisition[0].items), 3)
        self.assertEqual(public_cluster_section(acquisition[0]), '해외 주요 M&A')
        self.assertFalse(urls.intersection(i.item.url for i in acquisition[0].items))
        self.assertEqual(filter_telegram_delivery_clusters(acquisition), acquisition)

    def test_past_or_different_target_transfer_does_not_overwrite_current_deal(self):
        def article(title, snippet):
            return classify_item(NewsItem(title,'https://example.test/'+str(len(title)),'example.test',datetime.fromisoformat('2026-10-08T07:00:00+09:00'),snippet),self.queries)
        historical = article('BGF, 누리제약 지분 인수 계약 체결',
            '2023년 BGF는 자회사 BGF에코머티리얼즈가 보유한 계열사 KNW 지분 전량을 직접 인수했다. 이번에는 누리제약 경영권을 인수하는 계약을 체결했다.')
        self.assertEqual(_reconcile_internal_stake_transfers([historical]), [])
        anchor = article('BGF, KNW 지분 인수로 지배구조 단순화',
            'BGF는 자회사 BGF에코머티리얼즈가 보유한 계열사 KNW 지분 전량을 직접 인수한다.')
        other = article('BGF, 누리제약 지분 인수 계약 체결',
            'BGF가 누리제약 경영권을 인수했다. BGF에코머티리얼즈의 KNW 지분 이전도 추진한다.')
        changes = _reconcile_internal_stake_transfers([anchor, other])
        self.assertEqual([row['title'] for row in changes], [anchor.item.title])
        self.assertNotIn('reconciled_internal_transfer', other.item.metadata)


if __name__ == '__main__':
    unittest.main()
