from datetime import datetime
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import is_bidder_operating_outlook, is_bond_issuance_with_deal_background


class October21RemainingClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classify(self, title, snippet=""):
        return classify_item(NewsItem(
            title,
            "https://www.industrynews.co.kr/news/articleView.html?idxno=87817",
            "industrynews.co.kr", datetime.fromisoformat("2026-10-20T11:30:00+09:00"),
            snippet, "naver_news",
        ), self.queries)

    def test_actual_operating_analysis_does_not_inherit_another_bidders_milestone(self):
        # Actual collection input plus the matching archived publisher title.
        snippet = (
            "20일 투자은행(IB) 업계에 따르면 중앙일보 경영권 매각주관사인 삼일회계법인은 "
            "전날 다우키움그룹과 CJ그룹 컨소시엄을 우선협상대상자로 선정했다. "
            "오리온은 본입찰에 참여했으나 최종 선정에서는 제외됐다. 이번..."
        )
        titles = (
            "언론 인수전에 가려진 오리온의 중심 '두 축'…주주환원 늘리고 본업 투...",
            "언론 인수전에 가려진 오리온의 중심 '두 축'…주주환원 늘리고 본업 투자도 확대 - 인더스트리뉴스",
        )
        for title in titles:
            with self.subTest(title=title):
                row = self.classify(title, snippet)
                self.assertEqual((row.event_type, row.story_role), ("non_deal", "analysis"))
                self.assertFalse(is_relevant(row.item, row))

    def test_new_company_names_follow_the_same_operating_focus_boundary(self):
        title = "인수전에 가려진 푸른식품의 두 축…주주환원과 본업 투자 확대"
        snippet = "한빛미디어 매각 우선협상대상자는 누리컨소시엄으로 선정됐다. 푸른식품은 입찰에서 제외됐다."
        row = self.classify(title, snippet)
        self.assertEqual((row.event_type, row.story_role), ("non_deal", "analysis"))
        self.assertFalse(is_relevant(row.item, row))

    def test_current_named_bids_and_signed_followups_are_retained(self):
        titles = (
            "푸른식품, 한빛미디어 본입찰 참여…본업 성장과 주주환원 확대",
            "오리온, 중앙일보 인수 계약 체결…주주환원 확대",
            "푸른식품, 한빛미디어 인수 우선협상대상자 선정…본업 투자 확대",
            "인수전에 가려진 푸른식품의 본업…한빛미디어 신규 입찰 참여",
        )
        for title in titles:
            with self.subTest(title=title):
                self.assertFalse(is_bidder_operating_outlook(title))
                row = self.classify(title)
                self.assertEqual(row.event_type, "mna")
                self.assertTrue(is_relevant(row.item, row))

    def test_debt_funds_a_current_named_acquisition_but_is_not_itself_equity(self):
        for title in (
            "알파, 회사채 발행해 베타 인수 추진",
            "푸른식품, 공모채 발행으로 한빛유통 경영권 인수 검토",
        ):
            with self.subTest(title=title):
                self.assertFalse(is_bond_issuance_with_deal_background(title))
                row = self.classify(title)
                self.assertEqual(row.event_type, "mna")
                self.assertTrue(is_relevant(row.item, row))
        debt = "알파, 회사채 발행해 전환사채 인수 추진"
        self.assertTrue(is_bond_issuance_with_deal_background(debt))
        row = self.classify(debt)
        self.assertFalse(is_relevant(row.item, row))


if __name__ == "__main__":
    unittest.main()
