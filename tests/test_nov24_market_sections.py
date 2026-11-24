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
    def test_acquisition_outcome_reviews_are_commentary(self):
        review, = self.rows(("1587억 쏟아부은 베트남 손보사 인수 2년…DB손보 '외형' 얻고 '내실' 놓쳤다 [베트남 진출기업 해부]", ""))
        self.assertEqual((review.event_type, review.story_role), ("market_insight", "analysis"))
        resale, = self.rows(("한빛, 누리 인수 2년 만에 재매각 추진…실적 부진", ""))
        self.assertEqual((resale.event_type, resale.story_role), ("mna", "transaction"))
        # "인수 2년 만에 성공" can report a deal that took two years and closed today.
        closed, = self.rows(("누리, 한빛 인수 2년 만에 성공", "누리는 2년간 협상을 마치고 오늘 한빛 인수를 완료했다고 밝혔다."))
        self.assertEqual((closed.event_type, closed.story_role), ("mna", "transaction"))
        dated, = self.rows(("누리, 한빛 인수 2년 만에 성공", "누리는 2024년 한빛 인수를 완료했다. 올해 흑자로 돌아섰다."))
        self.assertEqual(dated.story_role, "analysis")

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
        # A brokerage quoting the plan reports it; the subject nearest the
        # target performs it. A reporter alone never becomes the acquirer.
        quoted = (DELISTING[0], "누리증권은 KISCO홀딩스가 한국철강을 완전자회사로 편입한다고 밝혔다.")
        self.assertEqual(target_led_tender_evidence(*quoted)["buyer"], "KISCO홀딩스")
        cluster, = run_daily_preflight(self.rows(TENDER, quoted)).clusters
        self.assertEqual(history_event_id(cluster), "event:deal:kisco홀딩스|한국철강|acquisition")
        self.assertEqual(target_led_tender_evidence(DELISTING[0], "누리증권은 한국철강이 상장폐지를 추진한다고 밝혔다."), {})
        reported = run_daily_preflight(self.rows(TENDER, (DELISTING[0], "누리증권은 한국철강이 상장폐지를 추진한다고 밝혔다."))).clusters
        self.assertNotIn("누리증권", " ".join(history_event_id(group) for group in reported))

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
        # A Korean customer, a Korean market plan or a Korean revenue figure
        # says nothing about who buys; it no longer lifts the overseas cap.
        for snippet in (
            "비바코는 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다. 삼성전자는 다이렉트미드스트림의 고객사다.",
            "비바코는 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다. 국내 시장 진출도 검토한다.",
            "비바코는 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다. 회사의 한국 매출은 300억원이다.",
        ):
            with self.subTest(snippet=snippet):
                cluster, = self.reviewed(("비바코, 다이렉트미드스트림 인수 본계약 체결", snippet))
                self.assertTrue(foreign_only_transaction_text(cluster))
                self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])
        # A Korean party or place in the deal clause itself still counts.
        for snippet in (
            "국내 중견기업 비바코는 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다.",
            "다이렉트미드스트림은 삼성전자에 지분 100%를 4000만달러에 매각한다.",
        ):
            with self.subTest(snippet=snippet):
                cluster, = self.reviewed(("비바코, 다이렉트미드스트림 인수 본계약 체결", snippet))
                self.assertFalse(foreign_only_transaction_text(cluster))

    def test_korean_participants_and_unitless_won_amounts_are_not_foreign_only(self):
        # Replays of 11/20 and 11/23: a Korean group's US subsidiary and a Korean
        # buyer's US asset purchase must keep their unresolved-card treatment.
        for reports in (
            [('동원그룹 "복수 M&A 검토 중…스타키스트 매각은 미확정"',
              "동원그룹이 복수의 인수·합병(M&A)을 검토하고 있지만, HMM 인수 자금 확보와 관련해 거론된 "
              "미국 참치 가공업체 스타키스트 매각에 대해서는 구체적으로 결정된 사항이 없다고 공시했다.")],
            [("포스코인터, 美셰일가스 자산 7400억에 인수 완료…LNG 사업 확대",
              "20일(현지시간) 미국 석유·가스 개발기업 코드에너지는 자회사가 보유한 셰일가스 비운영 지분 전량을 매각했다."),
             ("포스코인터, 美 셰일가스 인수 완료…북미 가스 생산기반 확보",
              "코드에너지는 마셀러스 분지의 비운영 셰일가스 자산을 포스코인터내셔널에 매각하는 거래를 완료했다.")],
        ):
            with self.subTest(title=reports[0][0]):
                cluster, = self.reviewed(*reports)
                self.assertFalse(foreign_only_transaction_text(cluster))
                self.assertEqual(len(filter_telegram_delivery_clusters([cluster])), 1)
        # A won amount written without 원 is still a won amount.
        single, = self.reviewed(("포스코인터, 美셰일가스 자산 7400억에 인수 완료…LNG 사업 확대",
                                 "20일(현지시간) 미국 석유·가스 개발기업 코드에너지는 셰일가스 지분 전량을 매각했다."))
        self.assertFalse(foreign_only_transaction_text(single))


if __name__ == "__main__":
    unittest.main()
