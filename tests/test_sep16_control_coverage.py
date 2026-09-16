from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import _cluster_primary_event_types, run_daily_preflight
from tests.test_aug05_editorial_redesign import _manual


class ControlCoverageTest(unittest.TestCase):
    def test_saved_control_acquisition_survives_percentage_only_headline(self):
        raw = json.loads((Path(__file__).parent / 'fixtures/sep16_control_coverage.json').read_text(encoding='utf-8'))
        items = []
        for row in raw['items']:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            items.append(classify_item(NewsItem(**row), load_queries()))
        result = run_daily_preflight(items)
        self.assertEqual(result.diagnostics['taxonomy_conflict_cards_withheld'], 0)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), len(items))
        self.assertEqual(_cluster_primary_event_types(result.clusters[0]), {'mna'})

    def test_shared_buyer_cannot_override_different_target_or_noncontrol_claim(self):
        anchor = _manual('매수기업, 대상기업 경영권 인수', index=1, event_type='mna')
        anchor.control_effect = 'control_transfer'
        anchor.item.metadata['transaction_parties'] = ['매수기업', '대상기업']
        for title, target in (
            ('매수기업, 별도기업 지분 20% 취득', '별도기업'),
            ('매수기업, 대상기업 지분 20% 취득…경영권 없이 단순 투자', '대상기업'),
        ):
            with self.subTest(title=title):
                minority = _manual(title, index=2, event_type='minority_equity')
                minority.control_effect = 'non_control'
                minority.item.metadata['transaction_parties'] = ['매수기업', target]
                cluster = IssueCluster(key='test', representative=anchor, items=[anchor, minority])
                self.assertEqual(_cluster_primary_event_types(cluster), {'mna', 'minority_equity'})


if __name__ == '__main__':
    unittest.main()
