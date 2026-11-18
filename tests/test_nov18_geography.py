from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section
from newsclipper.sources.title_recovery import recover_article_titles


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-11-18T08:11:49+09:00")
QUERIES = json.loads((ROOT / "config/queries.json").read_text(encoding="utf-8"))


class November18GeographyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = ROOT / "tests/fixtures/nov18_geography_observations.json"
        rows = json.loads(fixture.read_text(encoding="utf-8"))["items"]
        cls.raw = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}) for row in rows]
        observed = deepcopy(cls.raw)
        recent = [item for item in observed if item.published_at >= NOW - timedelta(hours=24)]
        recover_article_titles(recent, evidence_items=observed, allow_network=False)
        cls.observations, _ = _coalesce_recent_canonical_items(recent)

    def prepare(self, text):
        items = [deepcopy(item) for item in self.observations if text in item.title]
        self.assertTrue(items)
        enrich_unknown_geographies([classify_item(item, QUERIES) for item in items], as_of=NOW, allow_network=False)
        classified = [classify_item(item, QUERIES) for item in items]
        clusters = run_daily_preflight(classified).clusters
        self.assertEqual(len(clusters), 1)
        return classified, clusters[0]

    def assert_public(self, cluster, section):
        self.assertEqual(public_cluster_section(cluster), section)
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        event_id = history_event_id(cluster)
        self.assertIn(event_id, run_pre_send_quality_gate([cluster], selected_event_ids=[event_id], as_of=NOW).public_event_ids)

    def test_two_reports_of_hivelab_deal_share_one_outbound_card(self):
        rows, cluster = self.prepare("하이브랩")
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row.geography, "outbound")
            self.assertEqual({(p["role"], p["country"]) for p in validated_geography_parties(row.item)},
                             {("buyer", "KR"), ("target", "JP")})
        self.assert_public(cluster, "한국 연계 M&A")

    def test_in_window_syndication_uses_exact_original_only_for_title(self):
        rows, cluster = self.prepare("인빅터스")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertTrue(row.item.title.endswith("인수 완료"))
        self.assertIn("/free/", row.item.url)
        self.assertEqual(row.item.published_at.isoformat(), "2026-11-17T08:12:00+09:00")
        self.assertEqual(row.item.metadata["title_recovery"]["method"], "publisher_article_key")
        self.assertEqual(row.deal_status, "completed")
        self.assertEqual({(p["role"], p["name"]) for p in validated_geography_parties(row.item)},
                         {("buyer", "인빅터스프라이빗에쿼티아시아")})
        self.assertFalse(history_event_id(cluster).startswith("event:article:"))
        self.assert_public(cluster, "한국 연계 M&A")

    def test_title_recovery_rejects_other_article_domain_and_incompatible_title(self):
        clipped = next(item for item in self.raw if "인빅터스" in item.title and "/free/" in item.url)
        source = next(item for item in self.raw if "인빅터스" in item.title and "/front/" in item.url)
        for url, title, date in (
            (source.url[:-1] + "3", source.title, source.published_at),
            (source.url.replace("www.thebell.co.kr", "example.com"), source.title, source.published_at),
            (source.url, "다른 거래의 인수 완료", source.published_at),
            (source.url, source.title, clipped.published_at + timedelta(minutes=1)),
            (source.url, source.title, None),
        ):
            with self.subTest(url=url, title=title, date=date):
                item, other = deepcopy(clipped), deepcopy(source)
                other.url, other.title, other.published_at = url, title, date
                recover_article_titles([item], evidence_items=[other], allow_network=False)
                self.assertEqual(item.title, clipped.title)

    def test_onward_verified_foreign_deal_stays_under_existing_publication_rules(self):
        rows, cluster = self.prepare("온워드홀딩스")
        self.assertEqual(rows[0].geography, "foreign")
        self.assertEqual({(p["role"], p["country"]) for p in validated_geography_parties(rows[0].item)},
                         {("buyer", "JP"), ("target", "JP")})
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_counsel_health_spaced_name_binds_overseas_target_and_amount_policy(self):
        rows, cluster = self.prepare("오우라")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].geography, "foreign")
        self.assertEqual({(p["role"], p["name"]) for p in validated_geography_parties(rows[0].item)},
                         {("buyer", "오우라"), ("target", "카운슬 헬스")})
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_sale_review_uses_target_own_country_without_guessing_bidder(self):
        rows, cluster = self.prepare("아이엔테라퓨틱스")
        self.assertEqual({(p["role"], p["country"]) for p in validated_geography_parties(rows[0].item)},
                         {("target", "KR")})
        self.assert_public(cluster, "한국 연계 M&A")

    def test_bank_sale_rumor_proves_korean_seller_only(self):
        rows, cluster = self.prepare("인니")
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row.geography, "korea_related")
            self.assertEqual({(p["role"], p["name"]) for p in validated_geography_parties(row.item)},
                             {("seller", "KB국민은행")})
        self.assert_public(cluster, "한국 연계 M&A")

    def test_foreign_fund_opposition_uses_investee_for_governance_geography(self):
        rows, cluster = self.prepare("AVI")
        self.assertEqual((rows[0].event_type, rows[0].geography), ("governance", "domestic"))
        self.assertEqual(history_event_id(cluster), "event:governance:다우기술:shareholder-demand:avi")
        self.assertEqual(material_event_facts(cluster), {"status:shareholder-reaction"})
        self.assertEqual(public_cluster_section(cluster), "지배구조·상속·승계")

    def test_archived_complete_avi_title_reaches_enrichment_and_publication(self):
        item = deepcopy(next(item for item in self.observations if "AVI" in item.title))
        # Publisher og:title captured in the actual 11/18 title-recovery audit.
        item.title = '英 운용사 AVI, 다우기술의 중앙일보 인수 공개 반대…"주주가치 중대 훼손"'
        item.url = "https://magazine.hankyung.com/business/article/202611171853b"
        preliminary = classify_item(item, QUERIES)
        self.assertTrue(is_relevant(item, preliminary))
        self.assertEqual((preliminary.stage, preliminary.geography), ("지배구조/승계", "unknown"))
        enrich_unknown_geographies([preliminary], evidence_items=[preliminary], as_of=NOW, allow_network=False)
        final = classify_item(item, QUERIES)
        self.assertTrue(is_relevant(item, final))
        self.assertEqual((final.event_type, final.geography), ("governance", "domestic"))
        clusters = run_daily_preflight([final]).clusters
        self.assertEqual(len(clusters), 1)
        self.assert_public(clusters[0], "지배구조·상속·승계")

    def test_share_issuer_and_investor_locate_subscription_not_mine_site(self):
        rows, _ = self.prepare("탄자니아")
        self.assertEqual(rows[0].geography, "outbound")
        self.assertEqual({(p["role"], p["name"], p["country"]) for p in validated_geography_parties(rows[0].item)},
                         {("buyer", "포스코인터내셔널", "KR"), ("target", "블랙록마이닝", "AU")})
