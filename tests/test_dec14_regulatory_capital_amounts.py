import unittest

from newsclipper.event_history import _price_facts


class RegulatoryCapitalAmountTests(unittest.TestCase):
    def test_merged_insurer_capital_shortfall_is_not_consideration(self):
        title = "기업은행, KDB생명 인수 검토…합병해도 기본자본 -7000억"
        self.assertEqual(_price_facts(title), set())

    def test_capital_balance_and_signed_price_in_same_article(self):
        for balance in ("마이너스 7659억원", "−7,659억", "6000억원"):
            with self.subTest(balance=balance):
                text = f"기본자본은 {balance}이다. 지분 100% 인수가 1200억원에 계약했다"
                self.assertEqual(_price_facts(text), {"price:1200억원"})

    def test_capital_instrument_can_have_a_purchase_price(self):
        self.assertEqual(_price_facts("기업은행, 신종자본증권 100억원에 인수"), {"price:100억원"})
