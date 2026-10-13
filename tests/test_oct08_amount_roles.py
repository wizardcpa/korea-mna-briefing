"""Capital cancellation amounts must not become acquisition consideration."""
import unittest
import json
from datetime import datetime
from pathlib import Path

from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _price_facts, material_event_facts
from newsclipper.event_semantics import amount_is_share_cancellation, has_non_transaction_amount_context
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.renderers import _headline_transaction_values, _transaction_amount


class October8AmountRoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://example.com/oct08/amount", "example.com",
                                     raw_snippet=snippet), self.queries)

    def test_actual_homeplus_cancelled_shares_are_not_a_sale_price(self):
        title = "MBK, 홈플러스 지분 2조5000억원 어치 전량 소각…매각 본격화"
        self.assertTrue(has_non_transaction_amount_context(title))
        self.assertEqual(_price_facts(title), set())
        self.assertFalse(any(fact.startswith("price:") for fact in material_event_facts([self.article(title)])))
        self.assertEqual(_transaction_amount(self.article(title)), "")
        self.assertEqual(_headline_transaction_values(title), (0, 0))

    def test_cancellation_variants_bind_only_the_amount_they_describe(self):
        titles = (
            "'2.5조 규모 주식' 전량 소각한 MBK…홈플러스 매각 속도",
            "홈플러스 주식 소각 규모는 2조5000억원…매각 준비",
            "홈플러스, 감자 규모 2조5000억원 확정…매각 추진",
        )
        for title in titles:
            with self.subTest(title=title):
                amount = next(iter_korean_won_amounts(title))
                self.assertTrue(amount_is_share_cancellation(title, amount.start, amount.end))
                self.assertNotIn("price:2.5조원", _price_facts(title))

    def test_explicit_sale_consideration_is_preserved(self):
        title = "홈플러스 경영권 매각 대금 2조5000억원"
        self.assertFalse(has_non_transaction_amount_context(title))
        self.assertIn("price:2.5조원", _price_facts(title))
        self.assertIn("2조", _transaction_amount(self.article(title)))

    def test_mixed_price_and_cancellation_do_not_share_amount_roles(self):
        for title in (
            "네온홀딩스, 미래소재 2조원에 인수…100억원 자사주 전량 소각",
            "네온홀딩스, 100억원 주식 소각 후 미래소재 2조원에 인수",
            "네온홀딩스, 자사주 소각액 100억원…미래소재 인수 대금 2조원",
        ):
            with self.subTest(title=title):
                self.assertEqual(_price_facts(title), {"price:2조원"})
                self.assertNotIn("100", _transaction_amount(self.article(title)))

    def test_foreign_cancellation_is_not_a_major_deal_price(self):
        title = "美 네온홀딩스, 자사주 20억달러 소각…미래소재 인수 추진"
        self.assertEqual(_price_facts(title), set())
        self.assertEqual(_headline_transaction_values(title), (0, 0))

    def test_company_name_containing_incineration_is_not_cancellation(self):
        title = "네온홀딩스, 소각로솔루션 200억원에 인수"
        amount = next(iter_korean_won_amounts(title))
        self.assertFalse(amount_is_share_cancellation(title, amount.start, amount.end))
        self.assertIn("price:200억원", _price_facts(title))

    def test_actual_cancellation_query_variants_do_not_leak_a_price_fact(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/oct08_cancellation_raw.json').read_text(encoding='utf-8'))['items']
        raw = []
        for row in rows:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        items = [classify_item(item, self.queries) for item in canonical]
        for item in items:
            with self.subTest(url=item.item.url):
                self.assertFalse(any(f.startswith('price:') for f in material_event_facts([item])))
        self.assertFalse(any(f.startswith('price:') for f in material_event_facts(items)))

    def test_lost_equity_value_is_separate_from_current_consideration(self):
        cases = (
            '2.5조 지분 사라진 홈플러스...새 주인 찾기는?',
            '인수에 투입한 2조5000억원 상당의 보통주 지분과 주주로서의 권리를 모두 잃었다.',
        )
        for text in cases:
            with self.subTest(text=text):
                amount = next(iter_korean_won_amounts(text))
                self.assertTrue(amount_is_share_cancellation(text, amount.start, amount.end))
                self.assertNotIn('price:2.5조원', _price_facts(text))
        for text in (
            '가람기업 2조원에 인수…기존 주주 100억원 지분 사라졌다',
            '100억원 지분 소멸 후 가람기업 인수 대금 2조원',
        ):
            self.assertEqual(_price_facts(text), {'price:2조원'})


if __name__ == "__main__":
    unittest.main()
