from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, record_sent_events
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids


NOW = datetime.fromisoformat('2026-10-28T08:10:00+09:00')


class TypedHistoryTests(unittest.TestCase):
    def test_joint_and_survey_cards_survive_a_new_publisher_url_without_resending(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/oct28_identity_observations.json').read_text(encoding='utf-8'))['items']
        for fragments, prefix in (
            (('idxno=215953', 'idxno=213889', 'idxno=92472', 'A202610270145'), 'event:deal:'),
            (('idxno=2080958', 'idxno=100060', 'idxno=1729398', 'idxno=776895'), 'event:report:'),
        ):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as directory:
                items = [classify_item(NewsItem(**{**deepcopy(row), 'published_at': datetime.fromisoformat(row['published_at'])}), load_queries())
                         for row in rows if any(fragment in row['url'] for fragment in fragments)]
                clusters = cluster_items(items)
                self.assertEqual(len(clusters), 1)
                event_id = history_event_id(clusters[0])
                self.assertTrue(event_id.startswith(prefix), event_id)
                ledger = Path(directory) / 'events.json'
                deltas = {}
                display, statuses, facts = evaluate_event_history(items, ledger, as_of=NOW, clusters=clusters, fact_deltas=deltas)
                briefing = Briefing(NOW, items, [], delivery_clusters=clusters, display_event_ids=display,
                                    event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
                self.assertTrue(render_telegram(briefing))
                record_sent_events(briefing, ledger, recorded_at=NOW)
                again = deepcopy(items)
                for index, item in enumerate(again):
                    item.item.url = f'https://new-publisher.example/coverage/{index}'
                    item.item.published_at += timedelta(days=1)
                    for key in ('canonical_article_url', 'canonical_source_urls', 'naver_link'):
                        item.item.metadata.pop(key, None)
                again_clusters = cluster_items(again)
                self.assertEqual([history_event_id(c) for c in again_clusters], [event_id])
                next_deltas = {}
                redisplay, restatus, next_facts = evaluate_event_history(again, ledger, as_of=NOW + timedelta(days=1), clusters=again_clusters, fact_deltas=next_deltas)
                # Undisplayed snippet values remain observations rather than
                # falsely becoming sent facts. Final selection must still
                # suppress a new URL with no new visible information.
                selected = select_telegram_delivery_event_ids(again_clusters, display_event_ids=redisplay,
                    event_statuses=restatus, event_fact_deltas=next_deltas)
                self.assertEqual(selected, [], {'facts': next_facts, 'deltas': next_deltas})
                self.assertNotIn('new', restatus.values())
                if prefix == 'event:deal:':
                    changed = deepcopy(again)
                    for item in changed:
                        item.item.raw_snippet = item.item.raw_snippet.replace('120억', '150억')
                    changed_deltas = {}
                    evaluate_event_history(changed, ledger, as_of=NOW + timedelta(days=1),
                        clusters=cluster_items(changed), fact_deltas=changed_deltas)
                    self.assertIn('price:150억원', changed_deltas[event_id])


if __name__ == '__main__':
    unittest.main()
