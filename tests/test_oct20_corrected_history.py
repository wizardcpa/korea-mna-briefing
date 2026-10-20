from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem


class October20CorrectedHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.fixture = json.loads((Path(__file__).parent / 'fixtures/oct20_corrected_history.json').read_text(encoding='utf8'))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = self.root / 'events.json'
        self.receipts = self.root / 'receipts'
        self.receipt = self.receipts / '2026-10-20' / 'receipt.json'
        self.receipt.parent.mkdir(parents=True)
        self.as_of = datetime.fromisoformat('2026-10-21T08:10:00+09:00')
        self.data = deepcopy(self.fixture)

    def article(self, title, snippet=''):
        return classify_item(NewsItem(
            title, 'https://new-publisher.example/another-outlet/article',
            'new-publisher.example', self.as_of - timedelta(hours=1),
            snippet, 'naver_news',
        ), self.queries)

    def evaluate(self, item):
        self.ledger.write_text(json.dumps({'version':1, 'events':self.data['prior_events']}, ensure_ascii=False), encoding='utf8')
        self.receipt.write_text(json.dumps(self.data['prior_receipt'], ensure_ascii=False), encoding='utf8')
        before = self.ledger.read_bytes(), self.receipt.read_bytes()
        deltas = {}
        result = evaluate_event_history([item], self.ledger, as_of=self.as_of,
                                        receipt_dir=self.receipts, fact_deltas=deltas)
        self.assertEqual(before, (self.ledger.read_bytes(), self.receipt.read_bytes()))
        return result, deltas

    def test_actual_false_resignation_ids_do_not_resend_same_executive_on_new_url(self):
        for title in [
            '문학동네 김소영 공동대표 사임…지분 매각 추진 배경',
            '문학동네 김소영 대표 사임…대주주 매각에 항의',
        ]:
            with self.subTest(title=title):
                item = self.article(title)
                self.assertEqual(item.event_type, 'governance')
                (display, statuses, _), deltas = self.evaluate(item)
                self.assertEqual(display, [], (statuses, deltas))
                self.assertEqual(set(statuses.values()), {'unchanged'})

    def test_different_executive_and_actual_company_sale_remain_new(self):
        for title in [
            '문학동네 김지영 공동대표 사임…지분 매각 추진 배경',
            '가람그룹, 문학동네 경영권 인수 계약 체결',
        ]:
            with self.subTest(title=title):
                (display, statuses, _), deltas = self.evaluate(self.article(title))
                self.assertTrue(display, (statuses, deltas))

    def test_self_tender_semantic_correction_is_not_new_but_completion_is(self):
        for title in [
            '에스원, 4500억원 자사주 공개매수 추진…기존 자사주 포함 23% 소각',
            '에스원 4500억 공개매수…기존 자사주 포함 23% 소각',
        ]:
            same = self.article(title)
            (display, statuses, _), deltas = self.evaluate(same)
            self.assertEqual(display, [], (statuses, deltas))
        other = self.article('누리기업 4500억 공개매수…기존 자사주 포함 23% 소각')
        (display, statuses, _), deltas = self.evaluate(other)
        self.assertTrue(display, (statuses, deltas))
        completed = self.article('에스원, 4500억원 자사주 공개매수 완료…기존 자사주 포함 23% 소각')
        (display, statuses, _), deltas = self.evaluate(completed)
        self.assertTrue(display, (statuses, deltas))
        self.assertTrue(any('status:completed' in facts for facts in deltas.values()), deltas)

    def test_same_unit_restatement_is_unchanged_but_other_unit_same_pair_is_new(self):
        same = self.article('현대로템, 현대위아 방산사업 3584억원에 인수',
                            '현대로템이 현대위아 방산사업을 인수하는 계약을 체결했다.')
        (display, statuses, _), deltas = self.evaluate(same)
        self.assertEqual(display, [], (statuses, deltas))
        other = self.article('현대로템, 현대위아 철도사업 3584억원에 인수',
                             '현대로템이 현대위아 철도사업을 인수하는 계약을 체결했다.')
        (display, statuses, _), deltas = self.evaluate(other)
        self.assertTrue(display, (statuses, deltas))

    def test_unverified_receipt_cannot_supply_corrected_history(self):
        item = self.article('문학동네 김소영 공동대표 사임…지분 매각 추진 배경')
        for case in ('digest', 'unowned', 'wrong_batch', 'future', 'failed'):
            with self.subTest(case=case):
                self.data = deepcopy(self.fixture)
                payload = self.data['prior_receipt']
                if case == 'digest':
                    for message in payload['delivery']['messages']:
                        message['sha256'] = 'bad'
                elif case == 'unowned':
                    self.data['prior_events'] = {}
                elif case == 'wrong_batch':
                    for event in self.data['prior_events'].values():
                        event['last_sent'] = '2026-10-19T08:17:18+09:00'
                elif case == 'future':
                    payload['sent_at'] = (self.as_of + timedelta(hours=1)).isoformat()
                else:
                    payload['status'] = 'failed'
                (display, statuses, _), deltas = self.evaluate(item)
                self.assertTrue(display, (statuses, deltas))


if __name__ == '__main__':
    unittest.main()
