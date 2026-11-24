"""November 24 placement: domestic fallbacks, foreign-only gating and one card per tender offer."""
from copy import deepcopy
from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import target_led_tender_evidence
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import issue_key
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _overseas_selection_scope, filter_telegram_delivery_clusters, public_cluster_section
from newsclipper.target_market import (
    foreign_only_transaction_text, prepare_target_markets, recheck_publication_target_markets,
)


CUTOFF = datetime.fromisoformat("2026-11-24T08:11:00+09:00")
TENDER = ("KISCO홀딩스, 한국철강 공개매수 오늘 마감…경영 효율화·주주환원 속도",
          "KISCO홀딩스는 이어 포괄적 주식교환을 통해 한국철강을 완전자회사로 편입할 계획이다.")
DELISTING = ("한국철강 상폐 수순…공개매수가·매수청구가 3300원 차이, 소액주주 셈법 복잡",
             "KISCO홀딩스는 이후 포괄적 주식교환을 통해 한국철강을 완전자회사로 편입하고 내년 3월 상장폐지를 추진할 계획이다.")


class November24MarketSectionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def rows(self, *reports):
        return [classify_item(NewsItem(title, f"https://pub{index}.example/news/{index}", f"pub{index}.example",
                                       CUTOFF - timedelta(hours=index + 1), snippet, "news_search"), self.queries)
                for index, (title, snippet) in enumerate(reports)]

    def reviewed(self, *reports):
        rows = self.rows(*reports)
        clusters = run_daily_preflight(rows).clusters
        prepare_target_markets(clusters, CUTOFF.date())
        recheck_publication_target_markets(clusters, rows, as_of=CUTOFF)
        return clusters

    def test_target_led_delisting_joins_the_parent_tender(self):
        self.assertEqual(target_led_tender_evidence(*DELISTING)["buyer"], "KISCO홀딩스")
        for title, snippet in (
            (DELISTING[0], "한국철강 소액주주들이 반발하고 있다."),
            (DELISTING[0], "소액주주들은 한국철강 상장폐지에 반발하고 있다."),
            (DELISTING[0], "KISCO홀딩스는 지난해 한국철강을 완전자회사로 편입하려 했다."),
            (DELISTING[0], DELISTING[1] + " 누리홀딩스는 한국철강 공개매수에 나설 계획이다."),
            ("한국철강 상폐 철회…공개매수 무산", DELISTING[1]),
        ):
            with self.subTest(title=title, snippet=snippet):
                self.assertEqual(target_led_tender_evidence(title, snippet), {})
        lone, = self.rows((DELISTING[0], ""))
        self.assertNotIn("공개매수가", issue_key(lone))
        cluster, = run_daily_preflight(self.rows(TENDER, DELISTING)).clusters
        self.assertEqual(history_event_id(cluster), "event:deal:kisco홀딩스|한국철강|acquisition")

    def test_unlocated_target_keeps_quality_reviewed_domestic_placement(self):
        cluster, = self.reviewed(("대백, 경영권 매각 무산 후 연이은 법적 분쟁으로 곤혹",
                                  "대구백화점(대백)이 최대주주의 경영권 매각 무산 이후 이어지고 있는 법적 분쟁으로 곤혹을 치르고 있다."))
        market = cluster.representative.item.metadata["_publication_target_market"]
        self.assertEqual((market["market"], market["target_bound"]), ("unknown", False))
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        # A foreign place in the same card withholds the fallback.
        foreign, = self.reviewed(("대백, 경영권 매각 무산 후 연이은 법적 분쟁으로 곤혹",
                                  "대구백화점(대백)이 미국 사모펀드와의 경영권 매각 무산 이후 법적 분쟁을 겪고 있다."))
        self.assertEqual(public_cluster_section(foreign), "M&A · 지역 확인 중")

    def test_named_unresolved_target_still_waits_for_country_evidence(self):
        cluster, = self.reviewed(("한화, 오스탈 인수 추진…주주 승인 변수", "한화그룹이 오스탈 인수를 추진하고 있다."))
        market = cluster.representative.item.metadata["_publication_target_market"]
        self.assertTrue(market["target_bound"])
        self.assertEqual(public_cluster_section(cluster), "M&A · 지역 확인 중")

    def test_foreign_only_text_applies_the_overseas_threshold(self):
        foreign, = self.reviewed(("비바코, 다이렉트미드스트림 인수 본계약 체결",
                                  "비바코(VIVK)는 23일 다이렉트미드스트림 지분 100%를 인수하는 본계약을 체결했다고 발표했다. "
                                  "기본 거래가치는 4000만달러다."))
        self.assertTrue(foreign_only_transaction_text(foreign))
        self.assertTrue(_overseas_selection_scope(foreign))
        self.assertEqual(filter_telegram_delivery_clusters([foreign]), [])
        # A won figure (not a conversion) or Korean market context keeps the
        # card out of the overseas policy until its country is established.
        for snippet in (
            "누리솔루션은 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다. 회사는 코스닥 상장사다.",
            "누리솔루션은 다이렉트미드스트림 지분 100%를 550억원에 인수한다.",
        ):
            with self.subTest(snippet=snippet):
                cluster, = self.reviewed(("누리솔루션, 다이렉트미드스트림 인수 본계약 체결", snippet))
                self.assertFalse(foreign_only_transaction_text(cluster))
        converted, = self.reviewed(("비바코, 다이렉트미드스트림 인수 본계약 체결",
                                    "기본 거래가치는 4000만달러(약 550억원)다."))
        self.assertTrue(foreign_only_transaction_text(converted))


if __name__ == "__main__":
    unittest.main()
