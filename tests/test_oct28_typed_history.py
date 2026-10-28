from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _validated_joint_acquisition_aliases, evaluate_event_history, history_event_id, material_event_facts, record_sent_events
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids


NOW = datetime.fromisoformat('2026-10-28T08:10:00+09:00')


class TypedHistoryTests(unittest.TestCase):
    def test_actual_completion_survives_later_progress_and_is_a_material_update(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/oct28_identity_observations.json').read_text(encoding='utf-8'))['items']
        fragments = ('idxno=215953', 'idxno=213889', 'idxno=92472', 'A202610270145')
        items = [classify_item(NewsItem(**{**deepcopy(row), 'published_at': datetime.fromisoformat(row['published_at'])}), load_queries())
                 for row in rows if any(fragment in row['url'] for fragment in fragments)]
        clusters = cluster_items(items)
        event_id = history_event_id(clusters[0])
        late = next(item for item in items if '100ssd.co.kr' in item.item.url)
        self.assertIn('완료됐다고 22일 밝혔다', late.item.raw_snippet)
        prior = classify_item(NewsItem('전북은행·핀다, 대원저축은행 공동 인수 추진',
            'https://fixture.example/prior-joint-acquisition', 'fixture', NOW-timedelta(days=2),
            '전북은행과 핀다가 대원저축은행 공동 인수를 협상 중이다.'), load_queries())
        prior_clusters = cluster_items([prior])
        self.assertEqual(history_event_id(prior_clusters[0]), event_id)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory)/'events.json'
            display, statuses, facts = evaluate_event_history([prior], ledger, as_of=NOW-timedelta(days=1), clusters=prior_clusters)
            briefing = Briefing(NOW-timedelta(days=1), [prior], [], delivery_clusters=prior_clusters,
                display_event_ids=display, event_statuses=statuses, event_facts=facts)
            render_telegram(briefing)
            record_sent_events(briefing, ledger, recorded_at=NOW-timedelta(days=1))
            delta = {}
            display, statuses, facts = evaluate_event_history(items, ledger, as_of=NOW, clusters=clusters, fact_deltas=delta)
            self.assertEqual(statuses[event_id], 'updated')
            self.assertIn('status:completed', delta[event_id])
            self.assertIn('status:completed', facts[event_id])
            self.assertNotIn('stage:ongoing', facts[event_id])
            self.assertIn(event_id, select_telegram_delivery_event_ids(clusters, display_event_ids=display,
                event_statuses=statuses, event_fact_deltas=delta))
            changed = []
            for item in items:
                raw = deepcopy(item.item)
                raw.title = raw.title.replace('대원저축은행', '별빛저축은행')
                raw.raw_snippet = raw.raw_snippet.replace('대원저축은행', '별빛저축은행')
                raw.url += '#different-target'
                raw.metadata = {}
                changed.append(classify_item(raw, load_queries()))
            changed_clusters = cluster_items(changed)
            self.assertNotEqual(history_event_id(changed_clusters[0]), event_id)

    def test_completion_does_not_hide_real_restart_new_bid_or_cancellation(self):
        def classified(title, age, snippet=''):
            return classify_item(NewsItem(title, 'https://fixture.example/' + title, 'fixture',
                NOW-timedelta(hours=age), snippet), load_queries())
        completed = classified('하늘PE, 새빛소재 인수 완료', 3)
        for title in ('하늘PE, 새빛소재 인수 추진', '새빛소재 매각 검토', '새빛소재 매각 협상 중'):
            late = classified(title, 1)
            for ordered in ([completed, late], [late, completed]):
                facts = material_event_facts(ordered)
                self.assertIn('status:completed', facts, title)
                self.assertNotIn('stage:ongoing', facts, title)
        for title in ('새빛소재 재매각 추진…새 원매자 물색', '새빛소재 새 매각 본입찰 실시'):
            facts = material_event_facts([completed, classified(title, 1)])
            self.assertIn('stage:ongoing', facts, title)
            self.assertNotIn('status:completed', facts, title)
        cancelled = classified('하늘PE, 새빛소재 인수 계약 해제 확정', 1)
        facts = material_event_facts([completed, cancelled])
        self.assertIn('status:failed', facts)
        self.assertNotIn('status:completed', facts)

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
                if prefix == 'event:deal:':
                    # The later '인수 추진' headline itself reports completion
                    # in its source snippet; it cannot undo the completed card.
                    self.assertIn('status:completed', material_event_facts(clusters[0]))
                    self.assertNotIn('stage:ongoing', material_event_facts(clusters[0]))
                ledger = Path(directory) / 'events.json'
                deltas = {}
                display, statuses, facts = evaluate_event_history(items, ledger, as_of=NOW, clusters=clusters, fact_deltas=deltas)
                briefing = Briefing(NOW, items, [], delivery_clusters=clusters, display_event_ids=display,
                                    event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
                text = render_telegram(briefing)
                self.assertTrue(text)
                if prefix == 'event:deal:':
                    self.assertIn('인수 완료', text)
                    self.assertIn('status:completed', briefing.delivered_event_facts[event_id])
                record_sent_events(briefing, ledger, recorded_at=NOW)
                if prefix == 'event:deal:':
                    saved = json.loads(ledger.read_text(encoding='utf-8'))['events'][event_id]
                    self.assertEqual(len(saved['joint_acquisition_sources']), 4)
                    poisoned = deepcopy(saved)
                    poisoned['joint_acquisition_sources'][0]['title'] = '하늘PE, 별빛저축은행 인수 완료'
                    self.assertEqual(_validated_joint_acquisition_aliases(event_id, poisoned, NOW+timedelta(days=1)), set())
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
                    for single in again:
                        single_clusters = cluster_items([deepcopy(single)])
                        single_deltas = {}
                        single_display, single_status, _ = evaluate_event_history(
                            [single], ledger, as_of=NOW+timedelta(days=1), clusters=single_clusters,
                            fact_deltas=single_deltas)
                        self.assertEqual(select_telegram_delivery_event_ids(single_clusters,
                            display_event_ids=single_display, event_statuses=single_status,
                            event_fact_deltas=single_deltas), [], (single.item.title, single_status))
                    completed = next(item for item in again if '인수 완료' in item.item.title)
                    for change in ('buyer', 'target', 'restart'):
                        raw = deepcopy(completed.item)
                        raw.url = 'https://new-publisher.example/different-' + change
                        raw.metadata = {}
                        if change == 'buyer':
                            raw.title = raw.title.replace('JB금융', '푸른금융')
                            raw.raw_snippet = raw.raw_snippet.replace('JB금융', '푸른금융')
                        elif change == 'target':
                            raw.title = raw.title.replace('대원저축은행', '별빛저축은행')
                            raw.raw_snippet = raw.raw_snippet.replace('대원저축은행', '별빛저축은행')
                        else:
                            raw.title = 'JB금융·핀다, 대원저축은행 공동 인수 재추진…새 협상 개시'
                            raw.raw_snippet = 'JB금융과 핀다가 대원저축은행 공동 인수를 재추진한다.'
                        changed_item = classify_item(raw, load_queries())
                        changed_clusters = cluster_items([changed_item])
                        change_deltas = {}
                        change_display, change_status, _ = evaluate_event_history([changed_item], ledger,
                            as_of=NOW+timedelta(days=1), clusters=changed_clusters, fact_deltas=change_deltas)
                        self.assertTrue(change_display, (change, change_status, change_deltas))
                        self.assertNotIn('unchanged', change_status.values(), change)
                    changed = deepcopy(again)
                    for item in changed:
                        item.item.raw_snippet = item.item.raw_snippet.replace('120억', '150억')
                    changed_deltas = {}
                    evaluate_event_history(changed, ledger, as_of=NOW + timedelta(days=1),
                        clusters=cluster_items(changed), fact_deltas=changed_deltas)
                    self.assertIn('price:150억원', changed_deltas[event_id])


if __name__ == '__main__':
    unittest.main()
