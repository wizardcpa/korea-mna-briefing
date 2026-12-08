"""Source-confirmed startup rounds and clipped secondary audience metrics."""
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import funding_rounds_in_text
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import delivery_cluster_title


class FundingHeadlineTests(unittest.TestCase):
    now = datetime.fromisoformat("2026-12-08T07:00:00+09:00")
    queries = load_queries()

    def row(self, title, lead, index=0):
        url = f"https://source{index}.example/raise"
        return classify_item(NewsItem(title, url, f"source{index}.example", self.now, lead, "news_search"), self.queries)

    def test_compound_round_and_history(self):
        titles = ["하이어다이버시티, JB인베스트먼트서 시리즈B 브릿지 투자 유치",
                  "하이어다이버시티, JB인베스트먼트 통해 시리즈 B 브리지 투자 유치"]
        lead = "하이어다이버시티가 시리즈 B 브리지 라운드에서 JB인베스트먼트로부터 투자를 유치했다."
        rows = [self.row(title, lead, idx) for idx, title in enumerate(titles)]
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual({f for f in material_event_facts(cluster) if f.startswith("round:")}, {"round:series-b-bridge"})
        self.assertTrue(history_event_id(cluster).endswith(":round:series-b-bridge"))
        self.assertEqual(funding_rounds_in_text("Series C bridge funding"), {"series-c-bridge"})
        self.assertEqual(funding_rounds_in_text("프리 시리즈A 브릿지 8억 투자유치"), {"pre-a-bridge"})
        self.assertEqual(funding_rounds_in_text("시리즈B 투자 이후 별도 브릿지 투자"), {"series-b", "bridge"})

    def test_trailing_metric_clipped_with_matching_funding_lead(self):
        prefix = "AI 브라우저 ‘어사이드’ 80억원 규모 시드 투자 유치"
        title = prefix + "…사용자 25만명 ..."
        lead = "인공지능(AI) 브라우저 스타트업 어사이드가 약 80억원 규모의 시드 투자를 유치했다."
        cluster, = run_daily_preflight([self.row(title, lead)]).clusters
        self.assertEqual(delivery_cluster_title(cluster), prefix)
        self.assertEqual(cluster.representative.item.title, title)
        # The claim, recipient, round and amount must all be corroborated.
        for value in (lead.replace("했다", "할 계획이다"), lead.replace("어사이드", "다른회사"),
                      lead.replace("80억", "20억"), lead.replace("시드", "시리즈A")):
            cluster, = run_daily_preflight([self.row(title, value)]).clusters
            self.assertNotEqual(delivery_cluster_title(cluster), prefix)
        cluster, = run_daily_preflight([self.row(prefix + "…회사 측 부인 ...", lead)]).clusters
        self.assertTrue(delivery_cluster_title(cluster).endswith("..."))
