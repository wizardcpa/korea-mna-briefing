from __future__ import annotations

from datetime import datetime, timezone
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate, _curated_current_transaction_geographies


class September17ResourceCoverageTest(unittest.TestCase):
    def article(self, snippet):
        item = NewsItem('포스코인터, 美 셰일가스 자산 인수…7500억원 투입으로 천연가스 밸류...',
                        'https://biz.heraldcorp.com/article/10875803?ref=naver', 'biz.heraldcorp.com',
                        datetime(2026, 9, 16, 6, 44, tzinfo=timezone.utc), snippet, 'naver_news')
        return classify_item(item, load_queries())

    def test_saved_metadata_can_recover_evidenced_foreign_asset(self):
        row = self.article('16일 업계에 따르면 포스코인터내셔널은 14일 미국 에너지 탐사·생산 기업인 '
                           '코드에너지의 자회사가 보유한 셰일가스 자산을 100% 인수하는 내용의 본계약을 체결했다. '
                           '해당 자산은 펜실베니아주 마르셀루스 분지에 있는 비운영 자산이다.')
        # Saved collector input predates the asset-role extractor. Validation
        # must use current article evidence, not require freshly fetched data.
        for key in ('asset', 'target_country', 'transaction_party_roles'):
            row.item.metadata.pop(key, None)
        clusters = cluster_items([row])
        ids = [history_event_id(c) for c in clusters]
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=ids,
                                       as_of=datetime(2026, 9, 17, tzinfo=timezone.utc))
        self.assertEqual(gate.public_event_ids, ids, gate.review_entries)

    def test_different_buyers_contract_cannot_establish_foreign_asset_evidence(self):
        row = self.article('포스코인터는 구체적인 인수 대상을 공개하지 않았다. 한편 다른기업은 '
                           '에버그린의 자회사가 보유한 셰일가스 자산을 인수하는 본계약을 체결했다. '
                           '이 자산은 애팔래치안 분지에 있다.')
        cluster = cluster_items([row])[0]
        self.assertNotIn('foreign', _curated_current_transaction_geographies(cluster))


if __name__ == '__main__':
    unittest.main()
