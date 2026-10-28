from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts, _material_additions
from newsclipper.models import NewsItem


class ScopedOctober28HistoryTests(unittest.TestCase):
    def classify(self, title, snippet=''):
        return classify_item(NewsItem(title, 'https://example.com/current', 'fixture',
            datetime.fromisoformat('2026-10-28T08:10:00+09:00'), raw_snippet=snippet), load_queries())

    def test_ownership_ranking_does_not_create_a_tender_or_purchase_price(self):
        for title in (
            '이재용, 올해 주식 5조원 순취득…대기업 오너 일가 1위',
            '대기업 오너일가 222명 지분변동…이재용 회장, 주식 5조원 취득 1위',
        ):
            item = self.classify(title, '이번 조사는 공개매수 예정 물량도 포함했다. 주식 취득액은 4조9524억원이다.')
            # Even an old/default classifier label cannot override the topic.
            item.stage = '확정 딜/공시'
            item.control_effect = 'control_transfer'
            self.assertEqual(material_event_facts([item]), {'status:ownership-survey'})

    def test_actual_individual_purchase_is_not_discarded_as_a_survey(self):
        item = self.classify('김동선, 한화M&S 지분 19% 공개매수…최대주주로')
        facts = material_event_facts([item])
        self.assertNotIn('status:ownership-survey', facts)
        self.assertIn('status:tender-offer', facts)

    def test_claim_warning_and_denial_do_not_assert_a_confirmed_offer(self):
        pairs = (
            ('JYP 인수하겠다는데 연매출 66억…수상한 공개매수 발표', 'status:tender-claim-warning'),
            ('가람캐피탈, 푸른기업 공개매수 하겠다 주장', 'status:tender-claim'),
            ('푸른기업, 공개매수 발표에 "인수 제안 받은 적 없어"', 'status:tender-claim-denied'),
        )
        for title, expected in pairs:
            with self.subTest(title=title):
                item = self.classify(title, '회사 측은 공개매수 지분 50%를 1조원에 인수 완료했다고 주장했다.')
                item.stage = '확정 딜/공시'
                self.assertEqual(material_event_facts([item]), {expected})

    def test_warning_does_not_erase_a_target_denial_in_same_issue(self):
        warning = self.classify('푸른기업 수상한 공개매수…금감원 투자자 주의')
        denial = self.classify('푸른기업 공개매수 논란 "인수 제안 없어"')
        self.assertEqual(material_event_facts([warning, denial]),
                         {'status:tender-claim-warning', 'status:tender-claim-denied'})

    def test_filed_offer_after_unverified_claim_is_a_material_update(self):
        item = self.classify('가람캐피탈, 푸른기업 공개매수 신고서 제출',
                             '과거 수상한 공개매수라는 우려가 있었다.')
        facts = material_event_facts([item])
        self.assertIn('status:tender-offer', facts)
        self.assertIn('status:tender-offer', _material_additions(facts, {'status:tender-claim-warning'}))
        self.assertEqual(_material_additions({'status:tender-claim-denied'}, {'status:tender-claim-denied'}), set())

    def test_current_diligence_completion_is_not_transaction_closing(self):
        item = self.classify('[컨콜] 한화시스템 "오스탈USA 실사 완료…인수가격 논의 앞둬"')
        facts = material_event_facts([item])
        self.assertIn('status:due-diligence-completed', facts)
        self.assertNotIn('status:completed', facts)
        self.assertIn('status:due-diligence-completed', _material_additions(facts, {'status:preferred-bidder'}))
        self.assertEqual(_material_additions(facts, facts), set())
        for prior in ('status:contract', 'status:completed'):
            self.assertNotIn('status:due-diligence-completed', _material_additions(facts, {prior}))

    def test_diligence_completion_requires_a_current_assertion(self):
        for title in (
            '한빛, 새봄 실사 완료 예정…인수가격 논의 앞둬',
            '한빛, 새봄 실사 완료 안돼…인수가격 논의 못해',
            '한빛, 지난해 새봄 실사 완료…올해 실적 발표',
        ):
            with self.subTest(title=title):
                self.assertNotIn('status:due-diligence-completed', material_event_facts([self.classify(title)]))


if __name__ == '__main__':
    unittest.main()
