import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


class October08InvestmentRolesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        rows = json.loads((Path(__file__).parent/'fixtures/oct08_investment_roles_raw.json').read_text(encoding='utf8'))['items']
        raw=[]
        for row in rows:
            row['published_at']=datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        items,_=_coalesce_recent_canonical_items(raw)
        cls.saved=[classify_item(item,cls.queries) for item in items]

    def test_actual_contribution_is_investment_without_inventing_control(self):
        items=[c for c in self.saved if any(key in c.item.url for key in ('763025','100754','2026100709212425824'))]
        self.assertEqual(len(items),3)
        for item in items:
            self.assertEqual(item.event_type,'minority_equity')
            self.assertEqual(item.control_effect,'unknown')
            self.assertTrue(is_relevant(item.item,item))

    def test_investment_strategy_analysis_is_not_another_acquisition(self):
        item=next(c for c in self.saved if '0003818134' in c.item.url)
        self.assertEqual(item.event_type,'non_deal')
        self.assertFalse(is_relevant(item.item,item))

    def test_actual_bidder_and_joint_control_are_not_relabelled_as_minor_investors(self):
        for title,snippet in (
            ('가람그룹, 누리제약 인수전에 1조원 투자', '가람그룹이 단독 인수자로 경영권을 확보한다.'),
            ('가람그룹, 누리제약 공동 인수에 1조원 투자', '누리제약 경영권을 공동으로 인수한다.'),
            ('가람그룹, 누리제약 인수전에 참여', '인수의향서를 제출했다.'),
        ):
            item=classify_item(NewsItem(title,'https://example.com/a','example',raw_snippet=snippet),self.queries)
            self.assertNotEqual(item.event_type,'minority_equity')


if __name__=='__main__':
    unittest.main()
