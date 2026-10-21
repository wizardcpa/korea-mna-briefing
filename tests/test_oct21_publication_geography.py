from datetime import datetime
import unittest

from newsclipper.geography_evidence import enrich_unknown_geographies
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.quality_gate import _geography_reason
from newsclipper.renderers import (
    MA_DOMESTIC_SECTION, _telegram_best_fit_geography,
    public_cluster_geography, public_cluster_section, verified_cluster_geography,
)


AS_OF = datetime.fromisoformat("2026-10-21T08:10:00+09:00")


def article(index, *, country="", geography="unknown", role="transaction"):
    snippet = f"푸른금융은 {country} 기업이다. 한빛전자는 {country} 기업이다." if country else "해외 시장 성장과 경영 전략을 소개했다."
    return ClassifiedItem(
        NewsItem("푸른금융, 한빛전자 인수 계약 체결", f"https://news.example.com/{index}", "fixture", AS_OF,
                 snippet, "naver_news", metadata={"transaction_party_roles": {"buyer": ["푸른금융"], "target": ["한빛전자"]}}),
        stage="확정 딜/공시", sector="기타", confidence="medium", score=50, summary="",
        event_type="mna", geography=geography, story_role=role,
    )


class October21PublicationGeographyTests(unittest.TestCase):
    def test_verified_transaction_overrides_a_foreign_background_guess(self):
        deal = article(1, country="한국")
        enrich_unknown_geographies([deal], as_of=AS_OF, allow_network=False)
        foreign_hint = article(2, geography="foreign")
        cluster = IssueCluster("deal", foreign_hint, [deal, foreign_hint])
        self.assertEqual(verified_cluster_geography(cluster), "domestic")
        self.assertEqual(public_cluster_geography(cluster), "domestic")
        self.assertEqual(_telegram_best_fit_geography(cluster), "domestic")
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        self.assertEqual(_geography_reason(cluster, "event:deal:한빛전자|푸른금융|acquisition",
                         MA_DOMESTIC_SECTION, "한국 기업 거래와 해외 성장 해설", facts=set()), "")
        self.assertEqual(_geography_reason(cluster, "event:deal:한빛전자|푸른금융|acquisition",
                         MA_DOMESTIC_SECTION, "구글과 아마존을 고객으로 확보했다", facts=set()), "")

    def test_conflicting_verified_country_for_same_entity_stays_unknown(self):
        domestic = article(1, country="한국")
        foreign = article(2, country="미국")
        # Enrich independently: neither publisher's assertion silently wins.
        for item in (domestic, foreign):
            enrich_unknown_geographies([item], as_of=AS_OF, allow_network=False)
        cluster = IssueCluster("deal", domestic, [domestic, foreign])
        self.assertEqual(verified_cluster_geography(cluster), "unknown")
        self.assertEqual(public_cluster_geography(cluster), "unknown")
        self.assertEqual(_telegram_best_fit_geography(cluster), "unknown")
        self.assertEqual(_geography_reason(cluster, "event:deal:한빛전자|푸른금융|acquisition",
                         MA_DOMESTIC_SECTION, "", facts=set()), "unresolved_transaction_geography")

    def test_verified_foreign_observer_does_not_supply_deal_country(self):
        domestic = article(1, country="한국")
        observer = article(2, country="미국", role="analysis")
        for item in (domestic, observer):
            enrich_unknown_geographies([item], as_of=AS_OF, allow_network=False)
        cluster = IssueCluster("deal", domestic, [domestic, observer])
        self.assertEqual(public_cluster_geography(cluster), "domestic")

    def test_unverified_majority_does_not_establish_country(self):
        rows = [article(i, geography="domestic") for i in range(5)]
        rows.append(article(6, geography="foreign"))
        cluster = IssueCluster("deal", rows[0], rows)
        self.assertEqual(verified_cluster_geography(cluster), "")
        self.assertEqual(public_cluster_geography(cluster), "unknown")


if __name__ == "__main__":
    unittest.main()
