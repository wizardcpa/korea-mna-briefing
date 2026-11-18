from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.corporate_funding_review import bind_corporate_equity_reviews
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.geography_evidence import domestic_open_sale_target, enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_lines, public_cluster_section


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-11-18T08:11:49+09:00")
QUERIES = json.loads((ROOT / "config/queries.json").read_text("utf-8"))


class DomesticCountryRoleTest(unittest.TestCase):
    def setUp(self):
        fixture = ROOT / "tests/fixtures/nov18_domestic_observations.json"
        rows = json.loads(fixture.read_text("utf-8"))["items"]
        items = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}) for row in rows]
        self.items, _ = _coalesce_recent_canonical_items(items)

    def prepare(self, prefix):
        bind_corporate_equity_reviews(self.items)
        item = next(row for row in self.items if prefix in row.title)
        enrich_unknown_geographies([classify_item(item, QUERIES)], as_of=NOW, allow_network=False)
        classified = classify_item(item, QUERIES)
        self.assertTrue(is_relevant(item, classified))
        cluster, = run_daily_preflight([classified]).clusters
        return item, cluster

    def test_brand_operator_proves_location_of_brand_only(self):
        item, cluster = self.prepare("닥터멜락신")
        parties = {(row["role"], row["name"], row["relationship"]) for row in validated_geography_parties(item)}
        self.assertEqual(parties, {("buyer", "에이피알", "exact_legal_entity"), ("target", "닥터멜락신", "brand_operator")})
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:닥터멜락신")
        self.assertEqual(material_event_facts(cluster), {"stage:ongoing"})

    def test_open_target_not_acquirer_and_no_foreign_asset_or_other_known_buyer(self):
        item, cluster = self.prepare("아이엔테라퓨틱스")
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertIn("국내 매물 검토 · 기사상 인수자 미확인", "\n".join(_telegram_cluster_lines(cluster, 1, True)))
        for title in ["아이엔테라퓨틱스, 미국 생산공장 매각 검토", "아이엔테라퓨틱스 경영권 매각 우선협상자에 가나바이오 선정"]:
            additional = deepcopy(item)
            additional.title = title
            self.assertFalse(domestic_open_sale_target([item, additional]))

    def test_contemporaneous_equity_structure_binds_to_review_not_historical_merger(self):
        item, cluster = self.prepare("합병설")
        self.assertIn("신주 발행", item.metadata["corporate_equity_review"]["structure_evidence"])
        self.assertIn("thebell.co.kr", item.metadata["corporate_equity_review"]["source_url"])
        self.assertEqual(item.metadata["transaction_party_roles"], {"target": ["KT클라우드"]})
        self.assertEqual(public_cluster_section(cluster), "지분투자")
        self.assertEqual(history_event_id(cluster), "event:funding:kt클라우드")
        self.assertEqual(material_event_facts(cluster), {"stage:ongoing"})
        message = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        self.assertIn("투자유치 검토", message)
        self.assertIn("재합병설은 지난달 미확정", message)
        for background in ("2682억", "거래 종결", "KKR", "조단위", "크레디트스위스"):
            self.assertNotIn(background, message)

    def test_one_old_merger_disclosure_is_not_a_current_transaction(self):
        review = next(row for row in self.items if "합병설" in row.title)
        source = next(row for row in self.items if "신규 투자유치" in row.title)
        for modification in ("wrong issuer", "wrong clause", "future", "old source", "historic structure", "no support"):
            row, support = deepcopy(review), deepcopy(source)
            if modification == "wrong issuer":
                support.title = support.title.replace("KT클라우드", "다른클라우드")
            elif modification == "wrong clause":
                support.raw_snippet = support.raw_snippet.replace("KT클라우드는", "다른클라우드는")
            elif modification == "future":
                support.published_at = row.published_at + timedelta(hours=1)
            elif modification == "old source":
                support.published_at = row.published_at - timedelta(days=2)
            elif modification == "historic structure":
                support.raw_snippet = support.raw_snippet.replace("최근", "지난해")
            bind_corporate_equity_reviews([row] if modification == "no support" else [row, support])
            with self.subTest(modification=modification):
                self.assertNotIn("corporate_equity_review", row.metadata)
                self.assertFalse(is_relevant(row, classify_item(row, QUERIES)))

    def test_review_must_be_rebuilt_from_current_article_and_structure(self):
        row, _ = self.prepare("합병설")
        # An edited title can remove it from the candidate set altogether.
        changed = deepcopy(row)
        changed.title = "다른회사, 데이터센터 신설 계획 발표"
        bind_corporate_equity_reviews([changed])
        self.assertNotIn("corporate_equity_review", changed.metadata)
        self.assertNotIn("transaction_party_roles", changed.metadata)
        self.assertNotIn("transaction_parties", changed.metadata)

        for invalid in ([], "KT클라우드", {}, {"issuer": "KT클라우드"},
                        {**row.metadata["corporate_equity_review"], "structure_evidence": "매출 확대"},
                        {**row.metadata["corporate_equity_review"], "issuer": "다른회사"}):
            with self.subTest(invalid=invalid):
                direct = deepcopy(row)
                direct.metadata["corporate_equity_review"] = invalid
                classified = classify_item(direct, QUERIES)
                self.assertNotIn("corporate_equity_review", direct.metadata)
                self.assertFalse(is_relevant(direct, classified))

        # Even a valid-looking cached result is ineligible without this run's
        # corroborating source, including when the old primary title still fits.
        bind_corporate_equity_reviews([row])
        self.assertNotIn("corporate_equity_review", row.metadata)
