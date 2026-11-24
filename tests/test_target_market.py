from datetime import date
import unittest

from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import (
    TELEGRAM_MA_CROSS_BORDER_SECTION, TELEGRAM_MA_DOMESTIC_SECTION, TELEGRAM_MA_GLOBAL_SECTION, TELEGRAM_MA_SECTION,
    _cluster_transaction_parties, _telegram_cluster_related_companies, public_cluster_section,
)
from newsclipper.target_market import prepare_target_markets, target_market_label


AS_OF = date(2026, 11, 23)


def cluster(title, snippet="", *, key="fixture", event="mna", **metadata):
    item = NewsItem(title, "https://news.example.com/business/123", "fixture",
                    raw_snippet=snippet, metadata=metadata)
    row = ClassifiedItem(item, "매각 추진", "기타", "medium", 6, "",
                         event_type=event, story_role="transaction")
    return IssueCluster(key, row, [row])


def assess(group, when=AS_OF):
    prepare_target_markets([group], when)
    return group.representative.item.metadata["_publication_target_market"]


class TargetMarketTest(unittest.TestCase):
    def test_target_decides_market_and_korean_participant_marks_overseas_deal(self):
        # The acquired business decides domestic vs overseas. A Korean buyer of
        # an overseas target is shown in the Korea-linked section right after
        # domestic deals; it never makes a foreign target "domestic".
        for buyer, target, section in [("KR", "JP", TELEGRAM_MA_CROSS_BORDER_SECTION),
                                       ("US", "JP", TELEGRAM_MA_GLOBAL_SECTION),
                                       ("US", "KR", TELEGRAM_MA_DOMESTIC_SECTION),
                                       ("KR", "", TELEGRAM_MA_SECTION)]:
            with self.subTest(buyer=buyer, target=target):
                group = cluster("투자자, 대상기업 지분 인수", buyer_country=buyer, target_country=target)
                self.assertEqual(assess(group)["country"], target)
                self.assertEqual(public_cluster_section(group), section)

    def test_asset_location_not_owner_or_purchaser_location(self):
        group = cluster("국내회사, 美 셰일가스 생산자산 인수", buyer_country="KR", seller_country="KR")
        result = assess(group)
        self.assertEqual(result["country"], "US")
        self.assertEqual(result["evidence"][0]["basis"], "located_asset")
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_CROSS_BORDER_SECTION)

    def test_named_target_not_parent_customer_or_second_clause(self):
        for title in ("지스케일러, 새회사 인수", "투자회사, 지스케일러 일본 자회사 매입",
                      "새회사 인수…미국 지스케일러 인수 때와 다른 점은",
                      "매각 절차, 일본 기업이 인수", "한국 고객사, 미공개 업체 인수"):
            self.assertEqual(assess(cluster(title))["market"], "unknown", title)
        self.assertEqual(assess(cluster("투자회사, 지스케일러 인수"))["country"], "US")
        self.assertEqual(assess(cluster("투자회사, 지스케일러 인수"), date(2025, 1, 1))["country"], "")

    def test_mismatched_asset_snippet_and_conflicting_targets_abstain(self):
        snippet = "강원도 춘천 소재 골프장 더플레이어스CC 인수 당시와 비교된다."
        self.assertEqual(assess(cluster("펀드, 다른골프장 인수", snippet))["country"], "")
        self.assertEqual(assess(cluster("펀드, 더플레이어스CC 인수", snippet))["country"], "KR")
        self.assertEqual(assess(cluster("투자회사, 지스케일러 인수", target_country="JP"))["reason"],
                         "conflicting_target_countries")

    def test_conversion_uses_dossier_parties_not_instrument_words(self):
        key = "event:leg:conversion|sk하이닉스|키옥시아|14.1%"
        group = cluster("SK하이닉스, 일본 키옥시아 전환사채 주식 전환", "간접 지분과 CB를 보유했다.",
                        event="minority_equity", key=key, _transaction_leg=key,
                        transaction_party_roles={"investor": ["SK하이닉스"], "target": ["키옥시아"]})
        result = assess(group)
        self.assertEqual(target_market_label(result), "대상 지역: 일본 · 한국 연계")
        self.assertEqual(_telegram_cluster_related_companies(group), [])
        self.assertEqual(_cluster_transaction_parties(group), ["SK하이닉스", "키옥시아"])
        self.assertNotEqual(public_cluster_section(group), TELEGRAM_MA_GLOBAL_SECTION)
        # A real investor absent from the headline must survive even if its
        # name starts with the two letters used for a convertible bond.
        group.representative.item.metadata["transaction_party_roles"]["investor"] = ["CBRE"]
        self.assertEqual(_telegram_cluster_related_companies(group), ["CBRE"])

    def test_foreign_market_without_country_and_no_domestic_foreign_tiebreak(self):
        group = cluster("국내투자자, 해외 스타트업 블루솔 인수")
        result = assess(group)
        self.assertEqual(target_market_label(result), "대상 지역: 해외 (국가 확인 중)")
        # "국내투자자" is a Korean participant in an overseas-target deal.
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_CROSS_BORDER_SECTION)
        foreign = cluster("투자회사, 해외 스타트업 블루솔 인수")
        assess(foreign)
        self.assertEqual(public_cluster_section(foreign), TELEGRAM_MA_GLOBAL_SECTION)
        group.representative.item.metadata["target_country"] = "KR"
        self.assertEqual(assess(group)["market"], "unknown")
        group = cluster("인수자, 카디프생명 '작지만 필요' 인수전 촉각")
        self.assertEqual(assess(group)["country"], "KR")
