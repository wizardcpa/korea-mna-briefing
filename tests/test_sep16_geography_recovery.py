import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate


class GeographyRecoveryTest(unittest.TestCase):
    def test_saved_named_current_deals_do_not_require_inferred_country(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/sep16_identity_raw.json').read_text(encoding='utf-8'))
        for url in ('20260914500260', '202609140937166840103111'):
            with self.subTest(url=url):
                row = deepcopy(next(row for row in rows if url in row['url']))
                row['published_at'] = datetime.fromisoformat(row['published_at'])
                item = classify_item(NewsItem(**row), load_queries())
                cluster = cluster_items([item])[0]
                event_id = history_event_id(cluster)
                result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
                self.assertEqual(result.public_event_ids, [event_id], result.review_entries)
                self.assertEqual(item.item.metadata.get('_publication_geography'), 'unknown')


if __name__ == '__main__':
    unittest.main()
