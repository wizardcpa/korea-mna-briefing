import unittest
from datetime import datetime

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _price_facts, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_title_facts, _transaction_amount


class NovemberCapitalSpendingTests(unittest.TestCase):
    def test_actual_google_budget_is_not_acquisition_consideration(self):
        title = '구글, 사업 차질 빚은 크루소 AI 데이터센터 인수…170억달러 투자'
        snippet = ('이는 데이터센터 건설을 위한 투자 계획으로, 크루소에 지급한 인수대금은 공개되지 않았다. '
                   '크루소는 오픈AI·오라클의 스타게이트 프로젝트에 참여하는 AI 데이터센터 전문 스타트업으로, '
                   '지난 9월 39억달러를 조달하며...')
        item = classify_item(NewsItem(title, 'https://www.aitimes.com/news/articleView.html?idxno=217148',
            'aitimes.com', datetime.fromisoformat('2026-11-09T11:36:00+09:00'), snippet, 'naver_news'), load_queries())
        self.assertNotIn('price:170억달러', material_event_facts([item]))
        self.assertNotIn('price:39억달러', material_event_facts([item]))
        self.assertNotIn('price:170억달러', _telegram_title_facts(item, title))
        self.assertEqual(_transaction_amount(item), '')

    def test_current_deal_price_survives_separate_capital_budget(self):
        for currency in ('억원', '억달러'):
            title = f'한빛, 새봄 50{currency}에 인수…170{currency} 투자'
            facts = _price_facts(title, role_evidence='이는 공장 증설을 위한 투자 계획이다. 인수 계약도 체결했다.')
            self.assertIn(f'price:50{currency}', facts)
            self.assertNotIn(f'price:170{currency}', facts)

    def test_direct_construction_budget_is_scoped_to_its_amount(self):
        facts = _price_facts('한빛, 새봄 100억원에 인수…설비 투자 300억원')
        self.assertIn('price:100억원', facts)
        self.assertNotIn('price:300억원', facts)

    def test_capital_investment_label_does_not_become_a_price_label(self):
        for title, keep, exclude in (
            ('구글, 크루소 50억달러에 인수…데이터센터 건설 투자액 170억달러', 'price:50억달러', 'price:170억달러'),
            ('한빛, 새봄 50억원에 인수…공장 증설 투자금 300억원', 'price:50억원', 'price:300억원'),
        ):
            facts = _price_facts(title)
            self.assertIn(keep, facts)
            self.assertNotIn(exclude, facts)

    def test_explicit_deal_price_is_not_overridden_by_unrelated_capex(self):
        for snippet in ('이는 데이터센터 건설을 위한 투자 계획이다.',
                        '다른기업의 데이터센터 건설 투자 계획은 170억달러다. 인수대금은 미공개다.'):
            self.assertIn('price:170억달러', _price_facts('한빛, 새봄 170억달러에 인수', role_evidence=snippet))

    def test_undisclosed_price_alone_does_not_relabel_an_investment(self):
        self.assertIn('price:170억달러', _price_facts('한빛, 새봄 지분 인수…170억달러 투자',
            role_evidence='다른기업의 인수대금은 공개되지 않았다.'))

    def test_other_company_capex_does_not_override_headline_amount(self):
        self.assertIn('price:170억달러', _price_facts('한빛, 새봄 지분 인수…170억달러 투자',
            role_evidence='다른기업은 데이터센터 건설을 위한 투자 계획을 발표했다.'))

    def test_a_second_amount_does_not_bind_back_to_first(self):
        facts = _price_facts('한빛, 새봄 100억원에 인수…100억원 투자',
            role_evidence='이는 시설 확충을 위한 투자 계획이다.')
        self.assertIn('price:100억원', facts)


if __name__ == '__main__':
    unittest.main()
