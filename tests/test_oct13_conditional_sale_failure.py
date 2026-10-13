import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, _has_failed_deal_signal
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.transaction_evidence import failure_is_transaction_outcome


class October13ConditionalSaleFailureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet=''):
        return classify_item(NewsItem(title, 'https://example.test/conditional-sale',
                                      'example.test', raw_snippet=snippet), self.queries)

    def test_actual_eight_homeplus_sources_do_not_assert_a_failed_sale(self):
        payload = json.loads((Path(__file__).parent / 'fixtures/oct13_homeplus_condition_raw.json').read_text(encoding='utf8'))
        raw = []
        for row in payload['items']:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        items = [classify_item(item, self.queries) for item in canonical]
        self.assertEqual(len(items), 8)
        for item in items:
            with self.subTest(url=item.item.url):
                self.assertNotEqual(item.deal_status, 'failed')
                self.assertNotIn('status:failed', material_event_facts([item]))
        self.assertNotIn('status:failed', material_event_facts(items))

    def test_conditional_failure_in_title_or_body_is_not_an_outcome(self):
        for condition in ('불발 땐', '불발 때는', '불발 시', '무산될 경우', '무산의 가능성'):
            sentence = '가람마트 통매각 ' + condition + ' 분리매각을 검토한다'
            with self.subTest(condition=condition):
                self.assertFalse(_has_failed_deal_signal(sentence))
                self.assertFalse(failure_is_transaction_outcome(sentence))
                for title, snippet in ((sentence, ''), ('가람마트 매각 추진', sentence)):
                    item = self.article(title, snippet)
                    self.assertNotEqual(item.deal_status, 'failed')
                    self.assertNotIn('status:failed', material_event_facts([item]))

    def test_asserted_failure_survives_and_is_not_hidden_by_another_condition(self):
        for title in (
            '가람마트 통매각 불발 확정',
            '가람마트 매각 무산됐다',
            '가람마트 통매각 불발 땐 분리매각 검토…그러나 현재 인수 계약 취소 결정',
        ):
            with self.subTest(title=title):
                self.assertTrue(_has_failed_deal_signal(title))
                item = self.article(title)
                self.assertEqual(item.deal_status, 'failed')
                self.assertIn('status:failed', material_event_facts([item]))


if __name__ == '__main__':
    unittest.main()
