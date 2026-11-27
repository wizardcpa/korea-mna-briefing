import unittest
from dataclasses import replace
from datetime import datetime

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import project_stake_parties
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets


NOW = datetime.fromisoformat("2026-11-27T08:12:00+09:00")
PUBLISHED = datetime.fromisoformat("2026-11-26T17:12:00+09:00")


class November27TargetEvidenceTest(unittest.TestCase):
    def cluster(self, title, snippet):
        item = NewsItem(title, "https://news.example.com/article", "news.example.com", PUBLISHED,
                        snippet, "naver_news", {})
        queries = load_queries()
        enrich_unknown_geographies([classify_item(item, queries)], as_of=NOW, allow_network=False)
        classified = classify_item(item, queries)
        clusters = run_daily_preflight([classified]).clusters
        prepare_target_markets(clusters, NOW.date())
        recheck_publication_target_markets(clusters, [classified], as_of=NOW, allow_network=False)
        cluster, = clusters
        return cluster, item.metadata["_publication_target_market"]

    def test_project_shareholder_is_the_seller_and_filing_confirms_local_issuer(self):
        title = "현대건설, 통영 해상풍력 RWE 지분 134억 인수…새 투자자 물색"
        snippet = "현대건설이 경남 통영 해상풍력 발전사업에 참여한 독일계 합작 파트너의 보유 지분을 전량 인수한다."
        cluster, market = self.cluster(title, snippet)
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        event_id = history_event_id(cluster)
        gate = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id], as_of=NOW)
        self.assertEqual(gate.public_event_ids, [event_id])
        self.assertNotIn("rwe", cluster.key.lower())
        self.assertEqual(cluster.representative.item.metadata["transaction_party_roles"],
                         {"buyer": ["현대건설"], "target": ["통영 해상풍력"], "seller": ["RWE"]})
        self.assertTrue(any(row["target"] == "통영미래해상풍력" and row["country"] == "KR"
                            and row["source_url"].endswith("20261126000699") for row in market["evidence"]))
        self.assertIsNone(project_stake_parties(title, "현대건설이 RWE 본사의 지분을 인수한다."))
        copied = replace(cluster.representative.item, raw_snippet="현대건설이 RWE 본사의 지분을 인수한다.")
        self.assertFalse(any(row["role"] == "target" for row in validated_geography_parties(copied)))
        unrelated, other = self.cluster(title.replace("RWE", "다른회사"), snippet)
        self.assertFalse(any(row.get("target") == "통영미래해상풍력" for row in other["evidence"]))
        gate = run_pre_send_quality_gate([unrelated], selected_event_ids=[history_event_id(unrelated)], as_of=NOW)
        self.assertFalse(gate.public_event_ids)

    def test_property_location_requires_a_named_store_in_the_report(self):
        title = "한화갤러리아, 대전 타임월드 매각 무산…롯데와 협상 결렬"
        _, confirmed = self.cluster(title, "1997년 백화점으로 개점한 타임월드점은 운영을 이어간다.")
        self.assertEqual(confirmed["country"], "KR")
        _, ambiguous = self.cluster(title, "신규 매장 검토 등 여러 사안을 논의 중이다.")
        self.assertFalse(any(row["basis"] == "located_asset" for row in ambiguous["evidence"]))

    def test_foreign_mergers_do_not_bypass_foreign_publication_policy(self):
        for title, snippet in [
            ("도쿄가스, 니지오 흡수합병…2027년 4월 1일 효력", "도쿄가스가 100% 자회사 니지오 합동회사를 흡수합병한다."),
            ("교리쓰전기, 전자기연공업 흡수합병 계약 체결", "교리쓰전기 측의 간이합병과 전자기연공업 측의 약식합병으로 진행한다."),
        ]:
            with self.subTest(title=title):
                cluster, market = self.cluster(title, snippet)
                self.assertEqual(market["country"], "JP")
                self.assertTrue(market["foreign_only"])
                self.assertFalse(filter_telegram_delivery_clusters([cluster]))

    def test_korean_manager_does_not_locate_the_golf_issuer(self):
        cluster, market = self.cluster("VIG파트너스, '흑자전환 눈앞' 마제스티골프 매각 착수",
            "국내 사모펀드 운용사 VIG파트너스가 프리미엄 골프클럽 업체 마제스티골프 매각에 착수했다.")
        self.assertEqual(public_cluster_section(cluster), "M&A · 지역 확인 중")
        self.assertTrue(market["korea_link"])
        self.assertEqual(market["country"], "")
