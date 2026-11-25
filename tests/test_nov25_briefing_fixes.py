"""November 25 placement and filing fixes found in the delivered briefing."""
from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.pipeline import _merge_same_company_equity_dart_clusters
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import public_cluster_section
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets

CUTOFF = datetime.fromisoformat("2026-11-25T08:11:00+09:00")


class November25BriefingFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def item(self, title, snippet="", *, index=0, origin="news_search", metadata=None):
        return classify_item(NewsItem(title, f"https://pub{index}.example/news/{index}", f"pub{index}.example",
                                      CUTOFF - timedelta(hours=index + 1), snippet, origin, dict(metadata or {})),
                             self.queries)

    def reviewed(self, title, snippet):
        rows = [self.item(title, snippet)]
        clusters = run_daily_preflight(rows).clusters
        prepare_target_markets(clusters, CUTOFF.date())
        recheck_publication_target_markets(clusters, rows, as_of=CUTOFF)
        self.assertEqual(len(clusters), 1)
        return clusters[0]

    def test_foreign_buyer_does_not_move_the_business_sold(self):
        # The lamp business of 현대모비스 is sold to a French company; the
        # buyer's nationality is not the business's location.
        cluster = self.reviewed("현대모비스, 램프사업 물적분할 주총 통과..6000억 매각·미래사업 집중 속도",
                                "현대모비스는 램프 사업을 떼어낸 뒤 지분 전량을 넘긴다. 프랑스 부품사 OP모빌리티가 인수한다.")
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        # A foreign place that could be the sold business still withholds it.
        abroad = self.reviewed("현대모비스, 램프사업 매각 추진", "현대모비스는 미국 램프 법인을 매각한다.")
        self.assertNotEqual(public_cluster_section(abroad), "국내 M&A")

    def test_one_purchase_reported_under_group_name_variants_is_one_card(self):
        lead = "코드에너지가 보유한 마셀러스 셰일가스전 지분 전량을 인수했다."
        rows = [
            self.item("포스코그룹, 美 셰일가스전 7400억원에 인수 완료…에너지 사업 확대", lead, index=3),
            self.item("포스코그룹, 美 셰일가스전 인수 완료…북미 생산거점 확보", lead, index=4),
            self.item("포스코인터, 美 셰일가스전 인수 완료⋯LNG 생산거점 확대", lead, index=5),
            self.item("포스코인터, 美 셰일가스전 인수 마무리…세 번째 생산거점", lead, index=6),
            self.item("포스코인터내셔널, 5억5000만달러 투자해 미국 셰일가스전 인수 완료", "", index=7),
        ]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual(len(clusters), 1, [cluster.key for cluster in clusters])
        self.assertTrue(clusters[0].key.startswith("event:leg:remaining-stake|"))
        # Another target of the same group stays a separate card.
        other = self.item("포스코인터내셔널, 호주 가스전 인수 완료", "", index=8)
        self.assertEqual(len(run_daily_preflight(rows + [other]).clusters), 2)

    def test_sold_company_buying_another_company_is_not_its_sale_filing(self):
        news = self.item("이병철 회장, 다올투자증권 경영권 지분 매각 추진",
                         "이병철 다올금융그룹 회장이 다올투자증권 경영권 지분 매각을 추진한다. "
                         "이날 다올투자증권은 이사회에서 다올저축은행 주식을 추가 취득하기로 결정했다.", index=1)
        filing = self.item("다올투자증권 - 타법인주식및출자증권취득결정", index=2, origin="dart",
                           metadata={"corp_name": "다올투자증권", "transaction_type": "acquisition",
                                     "transaction_party_roles": {"target": ["다올저축은행"]}})
        clusters = [IssueCluster("news", news, [news]), IssueCluster("filing", filing, [filing])]
        merged, count = _merge_same_company_equity_dart_clusters(clusters)
        self.assertEqual((count, len(merged)), (0, 2))


if __name__ == "__main__":
    unittest.main()
