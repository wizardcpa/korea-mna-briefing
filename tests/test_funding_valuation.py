from datetime import datetime, timedelta
import json
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.funding_valuation import valuation_pair
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json, render_telegram


DAY = datetime.fromisoformat("2026-12-18T07:02:00+09:00")
REPORT = "CJ포디플렉스 몸값 4800억..투자유치로 드러난 오너가 지분가치는"
RAISE = "[더벨]CJ 4D플렉스, 1750억 투자 유치…특수상영관 확장 속도"
EVIDENCE = "신주 발행가를 적용한 증자 전 주식가치는 4800억원이다."


class FundingValuationTest(TestCase):
    def pair(self, report=REPORT, raise_title=RAISE, evidence=EVIDENCE, hours=21):
        queries = load_queries()
        return [classify_item(NewsItem(title, f"https://source{i}.example/raise", f"source{i}.example",
                                      DAY - timedelta(hours=offset), snippet, "naver_news"), queries)
                for i, (title, snippet, offset) in enumerate((
                    (report, "기존 주주의 보유지분 가치와 신주 발행가를 살펴본다.", hours),
                    (raise_title, evidence, 0),
                ))]

    def test_cross_midnight_valuation_is_support_for_raise(self):
        rows = self.pair()
        for order in (rows, rows[::-1]):
            cluster, = run_daily_preflight(order).clusters
            self.assertEqual(cluster.key, "event:funding:cj4d플렉스:amount:krw:1750억")
            briefing = Briefing(DAY, rows, [], delivery_clusters=[cluster], display_event_ids=[cluster.key])
            message = render_telegram(briefing)
            card, = json.loads(render_json(briefing))["delivery_cards"]
            self.assertIn("1750억 투자 유치", message)
            self.assertIn("증자 전 기업가치 4,800억 원", message)
            self.assertNotIn("관련 회사", message)
            self.assertNotIn("드러난", message)
            self.assertEqual({s["url"] for s in card["source_links"]}, {r.item.url for r in rows})
            self.assertEqual(briefing.delivered_event_facts[cluster.key], ["amount:krw:1750억"])

    def test_alternate_brands_need_independent_valuation_evidence(self):
        report = "AB쓰리디랩스 기업가치 300억…투자 유치로 지분 재편"
        raise_title = "AB 3D랩스, 120억 투자 유치"
        evidence = "투자 전 기업가치 300억원으로 평가됐다."
        self.assertTrue(valuation_pair(report, "", raise_title, evidence))
        for snippet in ("매출 300억원", "투자 후 기업가치 300억", "투자 전 기업가치 310억", ""):
            self.assertFalse(valuation_pair(report, "", raise_title, snippet))
        self.assertFalse(valuation_pair(report, "", raise_title.replace("AB", "DB"), evidence))
        self.assertFalse(valuation_pair(report, "이번 라운드에는 가온벤처스가 참여했다.",
                                        raise_title, evidence + " 이번 라운드에는 새봄벤처스가 참여했다."))

    def test_do_not_bridge_distinct_rounds_or_distant_reports(self):
        for rows in (self.pair(hours=25), self.pair(evidence="증자 전 주식가치 4500억"),
                     self.pair(report=REPORT.replace("투자유치", "시리즈A 투자유치"),
                               raise_title=RAISE.replace("투자 유치", "시리즈B 투자 유치"))):
            self.assertEqual(len(run_daily_preflight(rows).clusters), 2)
