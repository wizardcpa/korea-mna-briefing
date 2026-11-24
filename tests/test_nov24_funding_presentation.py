"""One funding round reported with a quoted amount and a listing plan stays one card with its amount."""
from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.issues import funding_amount_review, issue_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _funding_display_title, render_telegram


NOW = datetime.fromisoformat("2026-11-24T08:11:00+09:00")
REPORTS = [
    ("큐어버스,230억원 프리IPO 투자유치 완료..글로벌 투자사 잇단 참여",
     "큐어버스가 230억원 규모의 프리IPO 투자유치를 완료했다고 23일 밝혔다."),
    ("큐어버스, 230억 투자유치···내년 코스닥 상장 추진",
     "연구소기업 큐어버스가 국내외 투자기관으로부터 약 230억원 규모의 프리 IPO를 완료했다고 23일 밝혔다."),
    ("연구소기업 큐어버스 '230억 투자유치'…코스닥 상장 추진",
     "연구소기업인 큐어버스가 약 230억원 규모의 '프리 IPO'를 완료했다고 23일 밝혔다."),
    ("연구소기업 큐어버스, 5000억원 기술이전 이어 230억원 투자유치…내년 상장",
     "연구소기업 큐어버스가 230억원 규모의 상장 전 투자유치(프리 IPO)에 성공했다."),
]


class FundingPresentationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def rows(self, reports):
        return [classify_item(NewsItem(title, f"https://pub{index}.example/news/{index}", f"pub{index}.example",
                                       NOW - timedelta(hours=index + 1), snippet, "news_search"), self.queries)
                for index, (title, snippet) in enumerate(reports)]

    def test_quoted_amount_and_listing_plan_keep_one_round_and_amount(self):
        rows = self.rows(REPORTS)
        self.assertEqual({issue_key(row) for row in rows}, {"funding:큐어버스"})
        cluster, = run_daily_preflight(rows).clusters
        review = funding_amount_review(cluster)
        self.assertFalse(review["suppress_amount"])
        # The licensing value in one headline is not a second funding amount.
        self.assertEqual({f for f in material_event_facts(cluster) if f.startswith("amount:")}, {"amount:krw:230억"})
        self.assertNotIn("round_target", {claim["role"] for claim in review["claims"]})
        text = render_telegram(Briefing(NOW, rows, [], delivery_clusters=[cluster]))
        self.assertIn("230억", text)
        self.assertNotIn("보도별 금액", text)

    def test_amountless_headline_replaces_the_neutral_rewrite(self):
        rows = self.rows([
            ("한빛바이오, 120억 시리즈B 투자유치", "한빛바이오가 120억원 규모의 시리즈B 투자를 유치했다."),
            ("한빛바이오, 150억 시리즈B 투자유치", "한빛바이오가 150억원 규모의 시리즈B 투자를 유치했다."),
            ("[단독] 한빛바이오, 시리즈B 투자유치 완료", "한빛바이오가 시리즈B 투자 유치를 마무리했다."),
        ])
        cluster, = run_daily_preflight(rows).clusters
        self.assertTrue(funding_amount_review(cluster)["suppress_amount"])
        self.assertEqual(_funding_display_title(cluster), "한빛바이오, 시리즈B 투자유치 완료")
        conflicting = run_daily_preflight(rows[:2]).clusters[0]
        self.assertEqual(_funding_display_title(conflicting), "한빛바이오 투자 유치…보도별 금액 엇갈려")


if __name__ == "__main__":
    unittest.main()
