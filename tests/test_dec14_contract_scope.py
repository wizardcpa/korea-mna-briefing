"""Regression coverage for multi-owner acquisitions, bidder exits and alternatives."""
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import bidder_withdrawal_event_key
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_related_companies
from newsclipper.transaction_dossiers import partition_transactions


class ContractScopeTests(unittest.TestCase):
    queries = load_queries()
    stamp = datetime.fromisoformat("2026-12-11T17:10:00+09:00")

    def row(self, title, snippet=""):
        return classify_item(NewsItem(title, f"https://example.org/{title}", "뉴스",
                                      self.stamp, snippet, "naver_news"), self.queries)

    def test_exit_grammar_preserves_the_bidder_and_not_the_consortium(self):
        rows = [
            self.row("태광산업, 케이조선 인수 철회…한국카본은 협의 지속"),
            self.row("태광그룹, 케이조선 인수 철회",
                     "태광산업은 최근 케이조선 주주인 유암코에 컨소시엄에서 빠지겠다는 뜻을 전달했다."),
            self.row("케이조선 인수전, 태광산업 철회…한국카본은 협의 계속"),
            *(self.row(f"태광산업, 케이조선 인수{exit_text}") for exit_text in
              (" 포기", "전서 전격 철수", "전 이탈", " 접는다", " 재도전 접었다")),
        ]
        expected = "bidder-withdrawal:태광산업|케이조선:acquisition"
        self.assertEqual({bidder_withdrawal_event_key(row) for row in rows}, {expected})
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual(history_event_id(cluster), "event:" + expected)
        self.assertNotEqual(bidder_withdrawal_event_key(self.row("한국카본, 케이조선 인수 철회")), expected)
        for suffix in ("포기하나?", "포기설 부인", "포기하면", "포기 압박", "포기 요구"):
            self.assertFalse(bidder_withdrawal_event_key(self.row("태광산업, 케이조선 인수 " + suffix)))

    def test_contract_termination_keeps_the_purchase_identity(self):
        for ending in ("계약 해제", "본계약 해지", "주식매매계약 파기"):
            row = self.row(f"태광산업, 케이조선 인수 최종 포기…{ending}")
            self.assertFalse(bidder_withdrawal_event_key(row))
        for ending in ("계약 해제 가능성", "다른 인수자 계약 해제"):
            row = self.row(f"태광산업, 케이조선 인수 최종 포기…{ending}")
            self.assertTrue(bidder_withdrawal_event_key(row))

    def test_whole_purchase_is_not_a_seller_leg_or_a_former_bid(self):
        contract = ("한국투자금융지주는 11일 BNP파리바카디프·신한은행과 BNP파리바카디프생명보험(카디프생명)의 "
                    "지분 100%를 인수하는 주식매매계약(SPA)을 체결했다고 공시했다.")
        rows = [
            self.row('한국투자금융지주, 카디프생명 인수 계약…"생명보험업 진출"(종합2보)', contract),
            self.row("한투, 카디프생명 인수 계약", contract),
            self.row("한투금융지주, 카디프생명 인수 계약", contract),
            self.row("한국투자금융지주, 카디프생명 인수 계약",
                     "앞서 한국투자금융지주는 KDB생명 매각 우선협상대상자로 선정됐다."),
            self.row("KDB생명 접은 한투, 850억원에 카디프생명 지분 100% 인수"),
        ]
        merger = self.row("IBK연금보험·KDB생명 합병설…관건은 자본건전성",
                          "IBK기업은행과 산업은행은 각각 자회사 IBK연금보험과 KDB생명을 합병하는 방안을 검토하고 있다.")
        prior = self.row("KDB생명 7차례 매각 불발…산은, IBK연금보험과 합병 검토")
        for order in (rows, list(reversed(rows))):
            cards = {history_event_id(c): c for c in run_daily_preflight([merger, *order, prior]).clusters}
            purchase = cards["event:deal:카디프생명|한국투자금융지주|acquisition"]
            self.assertEqual(len(purchase.items), len(rows))
            self.assertIn("price:850억원", material_event_facts(purchase))
            self.assertNotIn("status:preferred-bidder", material_event_facts(purchase))
            self.assertFalse(set(_telegram_cluster_related_companies(purchase)) & {"한투", "한투금융지주"})
            review = cards["event:deal:ibk연금보험|kdb생명|merger"]
            self.assertEqual(material_event_facts(review), {"stage:ongoing"})

    def test_unrelated_buyer_partial_stake_and_closing_are_separate(self):
        a = self.row("한빛은행, 새빛생명 인수 계약", "한빛은행은 가람금융과 누리투자가 보유한 새빛생명 지분 100%를 인수하는 주식매매계약을 체결했다.")
        b = self.row("한빛은행, 새빛생명 인수 계약 체결")
        separate = [self.row("한빛은행, 새빛생명 지분 15% 인수"), self.row("한빛은행, 새빛생명 인수 완료"),
                    self.row("산업은행, 새빛생명 인수 계약"), self.row("한빛은행, 새빛생명 인수설 부인"),
                    self.row("한빛은행, 다른새빛생명 인수 계약"),
                    self.row("한빛은행, 미래증권 보유 새빛생명 지분 전량 인수")]
        rest, groups = partition_transactions([a, b, *separate])
        self.assertEqual(rest, separate)
        self.assertEqual([(leg.kind, len(rs)) for leg, rs in groups], [("full-acquisition", 2)])
