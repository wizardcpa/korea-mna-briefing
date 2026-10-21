import unittest
from datetime import datetime

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.models import NewsItem
from newsclipper.transaction_evidence import confirmed_contract_clauses, current_transaction_claims


class October21ConfirmedContractContextTests(unittest.TestCase):
    def test_forward_business_purpose_does_not_erase_an_explicitly_confirmed_signing(self):
        for ending in ('체결한 것으로 확인됐다.', '체결한 사실이 확인되었다.', '체결한 것으로 알려졌다.'):
            text = '향후 해외시장 확대를 위해 한빛산업은 푸른테크 인수 계약을 ' + ending
            with self.subTest(ending=ending):
                self.assertTrue(confirmed_contract_clauses(text))
        classified = classify_item(NewsItem(
            title='한빛산업, 푸른테크 인수로 해외 시장 공략',
            raw_snippet='향후 해외시장 확대를 위해 한빛산업은 푸른테크 인수 계약을 체결한 것으로 확인됐다.',
            url='https://example.com/confirmed-purpose', source='fixture', origin='naver_news',
            published_at=datetime.fromisoformat('2026-10-21T07:00:00+09:00'),
        ), load_queries())
        self.assertIn('status:contract', material_event_facts([classified]))

    def test_planned_signing_and_later_confirmation_remain_prospective(self):
        for text in (
            '향후 조건부 신주인수계약을 체결한 뒤 거래를 종결할 예정이다.',
            '향후 인수 계약을 체결하기로 했다.',
            '향후 인수 계약을 체결하고...',
            '향후 인수 계약을 체결한 것으로 확인할 예정이다.',
            '앞으로 인수 계약을 체결한 사실이 알려질 예정이다.',
        ):
            with self.subTest(text=text):
                self.assertFalse(confirmed_contract_clauses(text))
                self.assertEqual(current_transaction_claims(text)[0].modality, 'prospective')

    def test_past_or_denied_confirmation_is_not_a_current_signing(self):
        for text in (
            '지난해 향후 해외시장 확대를 위해 인수 계약을 체결한 것으로 확인됐다.',
            '향후 해외시장 확대를 위해 인수 계약을 체결한 것으로 알려졌으나 사실무근이라고 부인했다.',
            '향후 해외시장 확대를 위해 인수 계약을 체결한 사실이 확인되지 않았다.',
        ):
            with self.subTest(text=text):
                self.assertFalse(confirmed_contract_clauses(text))


if __name__ == '__main__':
    unittest.main()
