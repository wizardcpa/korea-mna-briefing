"""Actual conditional-sale coverage must not hide a later confirmed failure."""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


class October13HomeplusConditionalHistoryTest(unittest.TestCase):
    event_id = 'event:alias:홈플러스매각|acquisition'
    conditional_url = 'https://www.slist.kr/news/articleView.html?idxno=772477'

    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.fixture = json.loads((Path(__file__).parent / 'fixtures' /
            'oct13_homeplus_conditional_history.json').read_text(encoding='utf-8'))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = self.root / 'events.json'
        self.receipts = self.root / 'receipts'
        self.receipt = self.receipts / '2026-10-12' / 'receipt.json'
        self.receipt.parent.mkdir(parents=True)
        self.data = deepcopy(self.fixture)
        self.as_of = datetime.fromisoformat('2026-10-13T08:10:00+09:00')

    def save(self):
        self.ledger.write_text(json.dumps({'version': 1, 'events': self.data['prior_events']}, ensure_ascii=False), encoding='utf-8')
        self.receipt.write_text(json.dumps(self.data['prior_receipt'], ensure_ascii=False), encoding='utf-8')

    def evaluate(self, items):
        self.save()
        before = self.ledger.read_bytes(), self.receipt.read_bytes()
        deltas = {}
        result = evaluate_event_history(items, self.ledger, as_of=self.as_of,
            receipt_dir=self.receipts, fact_deltas=deltas)
        self.assertEqual(before, (self.ledger.read_bytes(), self.receipt.read_bytes()))
        return result, deltas

    def failure(self):
        return classify_item(NewsItem('홈플러스 통매각 최종 무산',
            'https://new-publisher.example/homeplus-confirmed-failure', 'new-publisher.example',
            self.as_of - timedelta(hours=1),
            '홈플러스 통매각 절차가 인수 후보의 참여 철회로 최종 무산됐다.', 'naver_news'), self.queries)

    def test_actual_eight_articles_remain_unchanged_without_asserting_failure(self):
        raw = []
        for original in self.fixture['items']:
            row = deepcopy(original)
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(canonical), 8)
        for new_publisher in (False, True):
            with self.subTest(new_publisher=new_publisher):
                self.as_of = datetime.fromisoformat('2026-10-14T08:10:00+09:00' if new_publisher else '2026-10-13T08:10:00+09:00')
                items = [classify_item(NewsItem(
                    article.title,
                    f'https://new-publisher.example/homeplus/{index}' if new_publisher else article.url,
                    'new-publisher.example' if new_publisher else article.source,
                    self.as_of - timedelta(hours=1) if new_publisher else article.published_at,
                    article.raw_snippet, article.origin,
                ), self.queries) for index, article in enumerate(canonical)]
                clusters = cluster_items(items)
                self.assertEqual(len(clusters), 1)
                self.assertNotIn('status:failed', material_event_facts(clusters[0]))
                (display, statuses, _), deltas = self.evaluate(items)
                self.assertEqual(display, [])
                self.assertEqual(statuses, {self.event_id: 'unchanged'})
                self.assertEqual(deltas, {self.event_id: []})

    def test_verified_actual_conditional_receipt_does_not_hide_future_failure(self):
        self.as_of += timedelta(days=1)
        (display, statuses, _), deltas = self.evaluate([self.failure()])
        self.assertEqual(statuses, {self.event_id: 'updated'})
        self.assertEqual(display, [self.event_id])
        self.assertEqual(deltas, {self.event_id: ['status:failed']})

    def test_unverified_unowned_future_or_wrong_batch_cannot_invalidate_sent_fact(self):
        for case in ('digest', 'unowned', 'future', 'wrong_batch', 'undelivered'):
            with self.subTest(case=case):
                self.data = deepcopy(self.fixture)
                payload = self.data['prior_receipt']
                entry = self.data['prior_events'][self.event_id]
                if case == 'digest':
                    for message in payload['delivery']['messages']:
                        message['sha256'] = 'bad'
                elif case == 'unowned':
                    entry['observed_url_hashes'] = []
                elif case == 'future':
                    payload['sent_at'] = (self.as_of + timedelta(hours=1)).isoformat()
                elif case == 'wrong_batch':
                    entry['last_sent'] = '2026-10-11T08:13:35+09:00'
                else:
                    payload['status'] = 'failed'
                (display, statuses, _), _ = self.evaluate([self.failure()])
                self.assertEqual(display, [])
                self.assertEqual(statuses, {self.event_id: 'unchanged'})

    def test_actual_failure_in_same_owned_receipt_vetoes_conditional_correction(self):
        payload = self.data['prior_receipt']
        text = (f'1. <b>홈플러스, 통매각 불발 시 분리매각</b>\n<a href="{self.conditional_url}">원문 열기 ↗</a>\n\n'
            '2. <b>홈플러스 통매각 최종 무산</b>\n<a href="https://old-publisher.example/confirmed">원문 열기 ↗</a>')
        payload['delivery']['messages'] = [{'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest()}]
        self.data['prior_events'][self.event_id]['observed_url_hashes'].append(event_url_hash('https://old-publisher.example/confirmed'))
        (display, statuses, _), _ = self.evaluate([self.failure()])
        self.assertEqual(display, [])
        self.assertEqual(statuses, {self.event_id: 'unchanged'})

    def test_later_real_failed_delivery_remains_an_unchanged_baseline(self):
        original = deepcopy(self.data['prior_receipt'])
        prior_path = self.receipt.parent / 'earlier-receipt.json'
        prior_path.write_text(json.dumps(original, ensure_ascii=False), encoding='utf-8')
        payload = self.data['prior_receipt']
        payload['sent_at'] = '2026-10-12T23:05:00+00:00'
        self.data['prior_events'][self.event_id]['last_sent'] = '2026-10-13T08:05:00+09:00'
        text = f'1. <b>홈플러스 통매각 최종 무산</b>\n<a href="{self.conditional_url}">원문 열기 ↗</a>'
        payload['delivery']['messages'] = [{'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest()}]
        (display, statuses, _), _ = self.evaluate([self.failure()])
        self.assertEqual(display, [])
        self.assertEqual(statuses, {self.event_id: 'unchanged'})


if __name__ == '__main__':
    unittest.main()
