"""Cross-border deals must survive genuine price and geography checks."""
from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.config import load_queries
from newsclipper.event_history import _price_facts, history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.pipeline import _transaction_materiality_won
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    TELEGRAM_MA_CROSS_BORDER_SECTION, _headline_transaction_values, _telegram_cluster_lines,
    _telegram_delivered_facts, public_cluster_section,
)
from newsclipper.target_market import prepare_target_markets, verified_cross_border_asset

NOW = datetime.fromisoformat("2026-12-24T08:12:00+09:00")


def deal(target, *titles):
    queries = load_queries()
    rows = [classify_item(NewsItem(
        title, f"https://example.org/news/{n}", "example.org", NOW - timedelta(hours=12), "", "naver_news"
    ), queries) for n, title in enumerate(titles)]
    cluster = IssueCluster("event:ownership-transfer:" + target, rows[0], rows)
    prepare_target_markets([cluster], NOW.date())
    return cluster


def public(cluster):
    key = history_event_id(cluster)
    return key in run_pre_send_quality_gate([cluster], selected_event_ids=[key], as_of=NOW).public_event_ids


class CrossBorderRegressionTests(TestCase):
    def test_sale_price_change_and_profit_are_not_competing_considerations(self):
        title = "한화시스템, 美 필리조선소 지분 60% 매각가격 1030억 낮춰 … 579억 투자차익 확보"
        cluster = deal("필리조선소", title)
        self.assertTrue(public(cluster))
        self.assertEqual(public_cluster_section(cluster), TELEGRAM_MA_CROSS_BORDER_SECTION)
        text = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        self.assertIn(title, text)
        self.assertIn("대상 지역: 미국", text)
        self.assertEqual(_headline_transaction_values(title), (0, 0))
        self.assertEqual(_transaction_materiality_won(title), 0)
        for facts in (material_event_facts(cluster), _telegram_delivered_facts(cluster)):
            self.assertIn("condition:price-decrease:1030억원", facts)
            self.assertFalse(any(f.startswith("price:") for f in facts))

    def test_revised_total_and_requested_change_are_distinct(self):
        self.assertEqual(_price_facts("자회사 매각가격 1030억으로 낮춰…579억 투자차익 확보"), {"price:1030억원"})
        for verb, condition in (("인하 요구", set()), ("상향", {"condition:price-increase:70억원"})):
            cluster = deal("새봄물산", f"한빛기업, 새봄물산 인수가격 70억원 {verb}")
            facts = material_event_facts(cluster)
            self.assertEqual({f for f in facts if f.startswith(("price:", "condition:price-"))}, condition)

    def test_bad_foreign_unit_does_not_conflict_with_confirmed_dollar_amount(self):
        title = "포스코인터, 1.2억달러에 인니 가스전 지분 인수 계약"
        full = "포스코인터내셔널, 인니 해상 가스전 인수 계약...2029년 생산 목표"
        bad = "포스코인터, 인니 안다만 해상 가스전 1.2억만불 인수 계약"
        self.assertEqual(_price_facts(bad), set())
        self.assertFalse(clean_company_candidate("1.2억만불"))
        cluster = deal("가스전", title, full, bad, "포스코인터내셔널, 인도네시아 안다만 해상 가스전 3개 광구 인수")
        self.assertTrue(verified_cross_border_asset(cluster))
        self.assertTrue(public(cluster))
        self.assertEqual({f for f in material_event_facts(cluster) if f.startswith("price:")}, {"price:1.2억달러"})
        lines = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        self.assertIn("대상 지역: 인도네시아", lines)
        self.assertNotRegex(lines, r"관련 회사: .*(광구|가스전|만불)")
        self.assertFalse({"party:광구", "party:12억만불"} & _telegram_delivered_facts(cluster))
        # A genuinely different bid is still a reason to withhold the merged card.
        self.assertFalse(public(deal("가스전", title, full, title.replace("1.2억달러", "3억달러"))))

    def test_location_and_verified_actor_must_describe_the_same_transaction(self):
        cluster = deal("가스전", "새봄상사, 인니 해상 가스전 인수 계약", "포스코인터내셔널, 가스전 인수 계약")
        self.assertFalse(verified_cross_border_asset(cluster))
