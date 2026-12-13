import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster, abandoned_ipo_buyout_target, issue_key
from newsclipper.models import NewsItem
from newsclipper.quality_gate import _transaction_amount_role_review
from newsclipper.renderers import _telegram_delivered_facts


class AbandonedIPOBuyoutTest(unittest.TestCase):
    title = "SK에코플랜트 IPO 포기, SK㈜ 완전 자회사화 추진"
    snippet = ("SK㈜는 응모 주식을 매입한 뒤 현금을 교부하는 포괄적 주식교환 등을 거쳐 "
               "SK에코플랜트 지분 100%를 확보할 계획이다. "
               "SK에코플랜트는 2022년 상장 전 투자유치(프리IPO)를 통해 자금을 확보했다.")

    def row(self, title, body):
        news = NewsItem(title, "https://news.example/purchase", "paper", datetime(2026, 11, 5, tzinfo=timezone.utc),
                        body, "news_search")
        return classify_item(news, load_queries())

    def test_past_financing_is_not_the_buyout_identity_or_current_round(self):
        row = self.row(self.title, self.snippet)
        self.assertEqual(row.event_type, "mna")
        self.assertEqual(issue_key(row), "event:ownership-transfer:sk에코플랜트")
        cluster = IssueCluster(issue_key(row), row, [row])
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:sk에코플랜트")
        facts = material_event_facts(cluster)
        self.assertNotIn("round:pre-ipo", facts)
        self.assertNotIn("status:completed", facts)
        self.assertIn("condition:ipo-withdrawal-full-buyout", facts & _telegram_delivered_facts(cluster))

    def test_price_free_headline_requires_corroborated_bidder_target_and_rounding(self):
        source = self.row(self.title, self.snippet)
        cap = self.row("SK, SK에코플랜트 주식 공개매수…최대 1조4462억원 투입", "")
        cap.item.url += "/cap"
        for bidder, target, amount, valid in (
            ("SK", "SK에코플랜트", "1.4", True),
            ("경쟁사", "SK에코플랜트", "1.4", False),
            ("SK", "다른기업", "1.4", False),
            ("SK", "SK에코플랜트", "1.2", False),
        ):
            with self.subTest(bidder=bidder, target=target, amount=amount):
                coarse = self.row(f"[더벨]{bidder}㈜, {target} IPO 접는다…{amount}조 공개매수", "")
                coarse.item.url += "/coarse"
                cluster = IssueCluster(issue_key(source), source, [coarse, source, cap])
                result = _transaction_amount_role_review(cluster, [f"price:{amount}조원", "price:1.4462조원"])
                self.assertEqual(result.get("reason") == "rounded_tender_budget", valid)
                if valid:
                    self.assertEqual(result["selected_amount_free_url"], source.item.url)
                    self.assertTrue(result["suppress_amount"])

    def test_past_preipo_is_not_the_target_of_a_current_tender_offer(self):
        title = "[더벨]SK㈜, 에코플랜트 IPO 접는다…1.4조 공개매수"
        body = ("1조4000억원을 투입해 추가 지분 확보에 나선다. 4년 전 1조원 규모의 상장 전 "
                "투자유치(프리IPO)를 통해 추진했던 SK에코플랜트 상장 전략을 전면 철회한 것이다.")
        row = self.row(title, body)
        self.assertFalse(issue_key(row).startswith("funding:"))
        facts = material_event_facts([row])
        self.assertIn("status:tender-offer", facts)
        self.assertFalse({"round:pre-ipo", "funding-target:krw:1조", "status:funding-process"} & facts)

    def test_buyer_target_and_current_full_buyout_must_all_be_supported(self):
        for body in (
            self.snippet.replace("SK㈜는", "다른회사는"), self.snippet.replace("SK에코플랜트 지분", "다른자회사 지분"),
            self.snippet.replace("100%", "30%"), self.snippet.replace("확보할 계획이다", "확보할 계획은 없다"),
            self.snippet.replace("확보할 계획이다", "확보할 경우를 가정했다"),
        ):
            with self.subTest(body=body):
                self.assertEqual(abandoned_ipo_buyout_target(self.title, body), "")
        financing = self.row("누리물산, 100억원 프리IPO 투자 유치", "누리물산이 신규 기관투자자로부터 투자를 유치했다.")
        self.assertEqual(history_event_id(IssueCluster(issue_key(financing), financing, [financing])),
                         "event:funding:누리물산:round:pre-ipo")
