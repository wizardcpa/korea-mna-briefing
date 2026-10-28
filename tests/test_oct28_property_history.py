from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.models import NewsItem


class PropertyAcquisitionHistoryTests(unittest.TestCase):
    def item(self, title, snippet=''):
        return classify_item(NewsItem(title, 'https://example.com/property', 'fixture',
            datetime.fromisoformat('2026-10-28T08:10:00+09:00'), raw_snippet=snippet), load_queries())

    def test_current_acquisition_does_not_inherit_past_auction_or_conflict_review(self):
        item = self.item('한빛리츠, 안양물류센터 2700억원에 인수',
                         '계열 내 거래에 따른 이해상충 우려를 줄이기 위해 공개경쟁입찰을 진행했다. '
                         '한빛리츠는 우선협상대상자로 선정됐다. 거래가 마무리되면 자산을 편입한다.')
        facts = material_event_facts([item])
        self.assertNotIn('status:preferred-bidder', facts)
        self.assertNotIn('status:shareholder-reaction', facts)
        self.assertNotIn('status:completed', facts)
        self.assertIn('price:2700억원', facts)

    def test_current_preferred_bidder_and_real_shareholder_letter_are_preserved(self):
        bidder = self.item('한빛리츠, 안양물류센터 인수 우선협상대상자 선정')
        self.assertIn('status:preferred-bidder', material_event_facts([bidder]))
        reaction = self.item('행동주의 가온펀드, 푸른식품에 공개서한…배당 확대·이해상충 해소 요구',
                             '가온펀드는 푸른식품 이사회에 배당 확대와 이해상충 해소를 요구하는 공개서한을 보냈다.')
        self.assertIn('status:shareholder-reaction', material_event_facts([reaction]))


if __name__ == '__main__':
    unittest.main()
