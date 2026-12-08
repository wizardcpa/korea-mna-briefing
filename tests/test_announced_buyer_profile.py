from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_exclusion_reason
from newsclipper.target_market import (
    _announced_buyer_matches, prepare_target_markets, recheck_publication_target_markets, target_market_label,
)


CUTOFF = datetime.fromisoformat("2026-12-08T08:13:08+09:00")
PUBLISHED = datetime.fromisoformat("2026-12-07T12:56:00+09:00")


def review(title, snippet="", published_at=PUBLISHED):
    item = NewsItem(title, "https://news.example.org/deal/124", "news", published_at, raw_snippet=snippet)
    row = classify_item(item, load_queries())
    cluster = IssueCluster("test", row, [row])
    prepare_target_markets([cluster], CUTOFF.date())
    recheck_publication_target_markets([cluster], [row], as_of=CUTOFF)
    return cluster, item.metadata["_publication_target_market"]


class AnnouncedBuyerProfileTest(TestCase):
    def test_foreign_buyer_and_target_subject_to_usual_materiality_gate(self):
        group, market = review("세바, 튀르키예 동물백신 기업 '돌벳' 인수",
                               "지분 과반을 인수하고 경영권을 확보했다. 세바코리아는 국내 출시를 검토한다.")
        self.assertEqual((market["country"], market["foreign_only"], market["korea_link"]), ("TR", True, False))
        self.assertEqual(target_market_label(market), "대상 지역: 튀르키예")
        self.assertEqual(_telegram_exclusion_reason(group, False), "foreign_deal_materiality_unmet")

    def test_ambiguous_short_name_requires_same_buyer_target_and_dated_release(self):
        for title in ("세바코리아, 돌벳 인수", "다른회사, 돌벳 인수", "세바, 다른회사 인수",
                      "세바, 돌벳 공장 인수", "세바, 돌벳 지분 매각"):
            with self.subTest(title=title):
                _, market = review(title)
                self.assertFalse(market["foreign_only"])
        _, market = review("세바, 돌벳 인수", published_at=datetime.fromisoformat("2026-11-30T15:33:00+09:00"))
        self.assertFalse(market["foreign_only"])

    def test_profile_rejects_undated_or_non_issuer_corroboration(self):
        scope = dict(buyer="인수자", target="거래대상", announced_on="2026-11-10", source_url="https://firm.example/pr")
        record = dict(official_domains=["firm.example"], announced_buyer_aliases=[scope])
        trade = "buyer", "인수자", "거래대상"
        self.assertTrue(_announced_buyer_matches(record, trade, PUBLISHED))
        scope["source_url"] = "https://unrelated.example/firm.example"
        self.assertFalse(_announced_buyer_matches(record, trade, PUBLISHED))
        scope.update(source_url="https://firm.example/pr", announced_on="unknown")
        self.assertFalse(_announced_buyer_matches(record, trade, PUBLISHED))
