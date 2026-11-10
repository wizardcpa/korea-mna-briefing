from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_title_facts


class NovemberSaleMilestoneRenderingTests(unittest.TestCase):
    def item(self, title, day=9):
        return classify_item(NewsItem(title, 'https://example.com/notice', 'fixture',
            datetime.fromisoformat(f'2026-11-{day:02d}T12:00:00+09:00'), title), load_queries())

    def test_actual_notice_and_future_bidder_do_not_swap(self):
        title = 'JTBC, 오늘 매각 공고…내년 1월 우선협상대상자 선정'
        facts = _telegram_title_facts(self.item(title), title)
        self.assertIn('status:sale-notice-published', facts)
        self.assertNotIn('status:preferred-bidder', facts)

    def test_future_calendar_notice_is_not_current_progress(self):
        title = 'JTBC 본격 매각 절차 돌입…9일 매각공고 게시'
        facts = _telegram_title_facts(self.item(title, 3), title)
        self.assertNotIn('status:sale-notice-published', facts)

    def test_actual_loi_acceptance_is_a_visible_update(self):
        title = 'JTBC, 인수의향서 접수 시작…공개 매각 본격화'
        self.assertIn('status:loi-opened', _telegram_title_facts(self.item(title), title))


if __name__ == '__main__':
    unittest.main()
