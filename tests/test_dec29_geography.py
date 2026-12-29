"""A future effective date and a short issuer name must not split one merger."""
from datetime import datetime
from unittest import TestCase

from newsclipper.acquisition_inquiry import bank_control_plan
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.market_subjects import absorption_pair
from newsclipper.models import NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    TELEGRAM_MA_DOMESTIC_SECTION, TELEGRAM_MA_GLOBAL_SECTION, _telegram_cluster_lines,
    _telegram_delivered_facts, _telegram_exclusion_reason, public_cluster_section,
)
from newsclipper.target_market import prepare_target_markets, verified_cross_border_asset

NOW = datetime.fromisoformat("2026-12-29T08:12:00+09:00")


def article(title, index=0):
    return NewsItem(title, f"https://example.org/news/{index}", "example.org", NOW, "", "naver_news")


def clusters(*titles):
    queries = load_queries()
    groups = cluster_items([classify_item(article(t, i), queries) for i, t in enumerate(titles)])
    prepare_target_markets(groups, NOW.date())
    return groups


class DecemberGeographyTests(TestCase):
    def test_future_date_and_transaction_scoped_short_name(self):
        group, = clusters(
            "농협경제지주, 내년 1월 1일 농협하나로유통 흡수합병",
            "농협경제지주, 하나로유통 흡수합병…12년 만에 한 조직",
        )
        self.assertEqual(history_event_id(group), "event:deal:농협경제지주|농협하나로유통|merger")
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_DOMESTIC_SECTION)
        self.assertNotIn("status:completed", _telegram_delivered_facts(group))

    def test_merger_direction_survives_date_without_guessing_passive_voice(self):
        for date in ("오는 3월 2일", "2027년 1월 1일자로", "내년 10월 31일"):
            self.assertEqual(absorption_pair(article(f"새봄상사, {date} 하나로유통 흡수합병")),
                             ("새봄상사", "하나로유통"))
            self.assertIsNone(absorption_pair(article(f"새봄상사, {date} 하나로유통에 흡수합병")))

    def test_disclosed_target_domicile(self):
        group, = clusters("우노머티리얼즈, TS트릴리온 경영권 인수 완료")
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_DOMESTIC_SECTION)

    def test_named_korean_party_and_actual_minority_trade_in_either_direction(self):
        for action in ("인수", "매각"):
            group, = clusters(f"한화시스템, 美 필리조선소 지분 2% {action}")
            self.assertTrue(verified_cross_border_asset(group))
            key = history_event_id(group)
            result = run_pre_send_quality_gate([group], selected_event_ids=[key], as_of=NOW)
            self.assertIn(key, result.public_event_ids)
        commentary, = clusters("[THE COMPASS] 한화시스템, 美 필리조선소 지분 정리해도 차입금 부담은 '여전'")
        self.assertFalse(verified_cross_border_asset(commentary))


class OverseasControlBidTests(TestCase):
    named = "미쓰이스미토모FG, 인도 예스은행 과반 인수 검토"
    broad = '"日미쓰이스미토모, 인도 대형은행 인수 방침…약 11조원 이상 투입"'
    lead = "미쓰이스미토모는 예스뱅크를 자회사로 편입할 방침이다. 인수 규모는 기존 출자분을 포함해 총 1조3000억엔 이상이다."

    def pair(self, source="second.net", headline=None):
        rows = [
            NewsItem(headline or self.broad, f"https://{source}/1", source, NOW, self.lead, "naver_news"),
            NewsItem(self.named, "https://first.org/2", "first.org", NOW,
                     "미쓰이스미토모은행 지점 등을 예스은행에 매각하고 그 대가로 신주를 받는 방안도 함께 검토 중이다.",
                     "naver_news"),
        ]
        queries = load_queries()
        group, = cluster_items([classify_item(item, queries) for item in rows])
        prepare_target_markets([group], NOW.date())
        return group

    def test_majority_inquiry_not_branch_sale_or_new_purchase_price(self):
        group = self.pair()
        key = history_event_id(group)
        self.assertIn("미쓰이스미토모fg|예스은행", key)
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_GLOBAL_SECTION)
        self.assertFalse(_telegram_exclusion_reason(group, False))
        result = run_pre_send_quality_gate([group], selected_event_ids=[key], as_of=NOW)
        self.assertIn(key, result.public_event_ids)
        text = "\n".join(_telegram_cluster_lines(group, 1, True))
        self.assertIn(self.named, text)
        self.assertNotIn("11조", text)
        for facts in (material_event_facts(group), _telegram_delivered_facts(group)):
            self.assertEqual(facts, {"status:acquisition-inquiry"})

    def test_size_source_and_named_target_still_required(self):
        self.assertEqual(_telegram_exclusion_reason(self.pair("first.org"), False),
                         "foreign_deal_insufficient_sources")
        self.assertEqual(_telegram_exclusion_reason(self.pair(headline=self.broad.replace("11조", "0.2조")), False),
                         "foreign_deal_materiality_unmet")
        self.assertFalse(bank_control_plan(self.broad, "예스뱅크는 경쟁사다."))
        self.assertFalse(bank_control_plan(self.broad.replace("인도", "중국"), self.lead))
        self.assertFalse(bank_control_plan(self.named.replace("미쓰이스미토모FG", "새봄은행"), ""))
