from datetime import datetime
import json
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json


DAY = datetime.fromisoformat("2026-12-08T08:11:11+09:00")
TITLE = "벤처캐피털이 주목한 ‘나물테크’ 엔티, 31억원 투자 유치"
SNIPPET = ("최근 시리즈A 라운드에서 31억원을 유치하고, 지난달 중소벤처기업부 스케일업 팁스에 최종 선정됐다고 7일 밝혔다. "
           "호반그룹의 기업형 벤처캐피탈(CVC) 플랜에이치벤처스가 투자한 엔티는 이번 선정을 계기로 인공지능...")


def render(title, snippet):
    item = NewsItem(title, "https://www.seoul.co.kr/news/economy/industry/2026/12/07/20261207500189",
                    "seoul.co.kr", DAY, raw_snippet=snippet, origin="naver_news")
    row = classify_item(item, load_queries())
    (cluster,) = run_daily_preflight([row]).clusters
    output = json.loads(render_json(Briefing(DAY, [row], [], delivery_clusters=[cluster],
                                             display_event_ids=[cluster.key])))
    return output["delivery_cards"][0], output["events"][0]


class FundingRoundPartiesTest(TestCase):
    def test_observer_and_past_investment_do_not_supply_round_investors(self):
        for record in render(TITLE, SNIPPET):
            self.assertEqual(record["event_id"], "event:funding:엔티:amount:krw:31억")
            self.assertEqual(record["transaction_parties"], ["엔티"])
            self.assertFalse(record["related_companies"])

    def test_current_named_investor_can_still_be_published(self):
        text = "엔티는 시리즈A 투자를 유치했다. 이번 라운드에는 가온벤처스가 참여했다."
        for record in render(TITLE.replace("벤처캐피털", "벤처캐피탈"), text):
            self.assertEqual(record["transaction_parties"], ["엔티", "가온벤처스"])
