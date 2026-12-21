"""Exits by an individual bidder must not close an entire sale."""

from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.deal_background import deal_background_reason
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import bidder_withdrawal_event_key
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts


class BidderContextTest(TestCase):
    date = datetime.fromisoformat("2026-12-21T07:01:00+09:00")
    queries = load_queries()

    def article(self, title, body="", number=1):
        return classify_item(NewsItem(title, f"https://news.example/{number}", "뉴스", self.date,
                                      body, "naver_news"), self.queries)

    def test_decimal_price_postposed_bidder_and_waiver_bind_to_same_event(self):
        titles = ["패션 상장사 F&F, '3.8조 몸값' 테일러메이드 인수 포기",
                  "F&F, 몸값 3.8조 ‘테일러메이드’ 인수 안 한다",
                  "현금 실리 택한 F&F, 테일러메이드 인수 접었다",
                  "테일러메이드 인수 포기한 F&F, 투자금 회수 … 우선매수권 불행사",
                  "F&F, 테일러메이드 인수 포기…5537억 투자금 회수",
                  "F&F, 테일러메이드 인수 포기…1조 규모 투자차익 거둘 듯",
                  "F&F, 테일러메이드 인수하지 않기로…우선매수권 미행사"]
        rows = [self.article(title, number=i) for i, title in enumerate(titles)]
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual(history_event_id(cluster), "event:bidder-withdrawal:f&f|테일러메이드:acquisition")
        self.assertEqual(material_event_facts(cluster), {"status:failed"})
        message = "\n".join(_telegram_cluster_lines(cluster, 1, False, "new", set()))
        self.assertIn("우선매수권", message)
        self.assertNotIn("무산·철회", message)
        self.assertFalse(any(x.startswith("price:") for x in _telegram_delivered_facts(cluster, set())))

    def test_separate_proposals_and_unrelated_clauses(self):
        a = self.article("네이버, 3.2조원 규모 배민 인수 철회")
        b = self.article("카카오, 3.2조원 규모 배민 인수 철회")
        self.assertTrue(bidder_withdrawal_event_key(a))
        self.assertNotEqual(bidder_withdrawal_event_key(a), bidder_withdrawal_event_key(b))
        for title in ("네이버, 실적 발표. 배민 인수 철회", "네이버, 배민 인수 철회설 부인"):
            self.assertFalse(bidder_withdrawal_event_key(self.article(title)))

    def test_weekly_outlook_cannot_supply_another_targets_tender(self):
        title = "테일러메이드 매각 완주 촉각…유수홀딩스 공개매수 향방 주목"
        body = "이번 주 인수합병 시장의 주요 거래를 알아본다."
        row = self.article(title, body)
        self.assertFalse(is_relevant(row.item, row))
        for current in (title.replace("완주 촉각", "계약 체결"), title.replace("향방 주목", "개시"),
                        "한빛증권 매각 완주 촉각…한빛증권 공개매수 향방 주목"):
            self.assertFalse(deal_background_reason(self.article(current, body).item))
