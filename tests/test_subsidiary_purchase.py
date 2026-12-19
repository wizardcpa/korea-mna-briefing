from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import (
    TELEGRAM_MA_CROSS_BORDER_SECTION, _telegram_delivered_facts, _telegram_exclusion_reason,
    _telegram_cluster_lines, public_cluster_section,
)
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets


NOW = datetime.fromisoformat("2026-12-18T08:13:00+09:00")
URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261217800540"
REPORT = "모바일 사업 자회사인 ‘베로플레이(VeroPlay)’를 통해 스크램블리의 지분 70%를 확보할 예정이다."


def article(snippet, n=1):
    item = NewsItem("엔씨, 이탈리아 플랫폼 기업 스크램블리 인수", f"https://news.example.com/path/{n}",
                    "news", NOW - timedelta(hours=12), raw_snippet="엔씨가 이탈리아 밀라노에 본사를 둔 리워드 플랫폼 기업 스크램블리(Scrambly)를 인수한다. " + snippet)
    return ClassifiedItem(item, "확정 딜/공시", "기타", "medium", 6, "",
                          event_type="mna", story_role="transaction")


def check(issuer="NC", vehicle="Veroplay", url=URL, age=9, snippets=(REPORT,)):
    members = [article(s, n) for n, s in enumerate(snippets)]
    cluster = IssueCluster("test", members[0], members)
    item = NewsItem(issuer + " - 타법인주식및출자증권취득결정", url, "DART", NOW - timedelta(hours=age),
                    origin="dart", metadata={
                        "dart_detail_status": "ok", "transaction_type": "acquisition",
                        "transaction_party_roles": {"target": [vehicle]}, "stock_code": "036570",
                        "dart_acquisition_relationship": {"relation": "계열회사", "method": "현금취득"},
                        "transaction_material_fields": {"holding_ratio": "100", "closing_date": "2027-01-15"},
                    })
    filing = ClassifiedItem(item, "공시", "기타", "high", 6, "", story_role="filing")
    prepare_target_markets([cluster], NOW.date())
    recheck_publication_target_markets([cluster], [*members, filing], as_of=NOW)
    return cluster, members[0].item.metadata["_publication_target_market"]


class SubsidiaryPurchaseTest(TestCase):
    def test_distinct_legs_keep_their_own_actors_and_terms(self):
        cluster, market = check()
        self.assertTrue(market["korea_link"], market)
        self.assertEqual(market["country"], "IT")
        self.assertEqual(market["subsidiary_purchase"]["filing_url"], URL)
        self.assertEqual(public_cluster_section(cluster), TELEGRAM_MA_CROSS_BORDER_SECTION)
        self.assertEqual(_telegram_exclusion_reason(cluster, False), "")
        rendered = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        self.assertIn("Veroplay를 통해 스크램블리 지분 70% 취득 예정", rendered)
        self.assertIn("이탈리아", rendered)
        self.assertIn(URL, rendered)
        self.assertNotIn("100%", rendered)
        self.assertNotIn("2027.01.15", rendered)
        self.assertIn("stake-ratio:70", _telegram_delivered_facts(cluster))

    def test_evidence_must_link_all_three_parties_to_the_current_purchase(self):
        for kwargs in (
            dict(issuer="AB"), dict(vehicle="VeraPlay"), dict(age=60),
            dict(url="https://news.example.com/third-party"),
            dict(snippets=(REPORT.replace("스크램블리", "다른법인"),)),
            dict(snippets=(REPORT.replace("확보할 예정이다", "취득했다"),)),
            dict(snippets=(REPORT, REPORT.replace("70%", "51%"))),
        ):
            with self.subTest(kwargs=kwargs):
                _, market = check(**kwargs)
                self.assertFalse(market["korea_link"])
                self.assertNotIn("subsidiary_purchase", market)
