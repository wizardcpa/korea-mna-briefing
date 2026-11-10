from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import announced_corporate_acquisition_parties
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id, material_event_facts
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.issues import cluster_event_id, cluster_items, issue_key
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import display_cluster_section, public_cluster_section, filter_telegram_delivery_clusters
from newsclipper.taxonomy import is_active_named_sale_process, is_merger_remedy_supervision_reform


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-11-10T08:11:00+09:00")
QUERIES = json.loads((ROOT / "config/queries.json").read_text(encoding="utf-8"))
OBSERVATIONS = json.loads((ROOT / "tests/fixtures/nov10_classification_observations.json").read_text(encoding="utf-8"))["items"]


def snapshot_rows(needle):
    result = []
    for raw in deepcopy(OBSERVATIONS):
        if needle not in raw["title"]:
            continue
        raw["published_at"] = datetime.fromisoformat(raw["published_at"])
        result.append(classify_item(NewsItem(**raw), QUERIES))
    return result


def classify(title, snippet="", suffix="current"):
    return classify_item(NewsItem(title, f"https://example.com/{suffix}", "fixture", NOW, snippet, "naver_news"), QUERIES)


class November10ClassificationTest(unittest.TestCase):
    def test_current_named_owner_search_does_not_borrow_another_deal_status(self):
        actual = json.loads((ROOT / "tests/fixtures/oct21_central_full_raw.json").read_text(encoding="utf-8"))
        raw = next(row for row in actual["items"] if row["url"] ==
                   "https://www.jnilbo.com/news/articleView.html?idxno=90000074820")
        item = NewsItem(**{**deepcopy(raw), "published_at": datetime.fromisoformat(raw["published_at"])})
        row = classify_item(item, QUERIES)
        self.assertTrue(is_relevant(row.item, row))
        self.assertEqual((row.event_type, row.stage), ("mna", "진행 중 딜/매각설"))
        self.assertEqual(row.item.metadata["primary_event_title"], "중앙일보 새 주인 찾기 속도")
        self.assertEqual(row.item.metadata["transaction_party_roles"]["target"], ["중앙일보"])
        self.assertTrue(material_event_facts([row]).isdisjoint({
            "status:process-delayed", "status:contract", "status:completed"}))
        for ending in ("찾는다", "찾기 속도", "찾기 본격화", "찾기 착수", "찾기 재개"):
            with self.subTest(ending=ending):
                positive = classify(f"푸른테크 새 주인 {ending}")
                self.assertTrue(is_relevant(positive.item, positive))
                self.assertEqual(positive.stage, "진행 중 딜/매각설")
                self.assertNotEqual(positive.deal_status, "completed")

    def test_owner_search_requires_current_company_process_not_future_or_person(self):
        for title in (
            "푸른테크 새 주인 찾기 속도 낼까", "푸른테크 새 주인 찾기 착수 예정",
            "푸른테크 새 주인 찾기 본격화 계획", "푸른테크 새 주인 찾기 재개 검토",
            "푸른테크 새 주인 찾기 속도…사실무근", "푸른테크 새 주인 찾기 중단",
            "지난해 푸른테크 새 주인 찾기 속도", "새 주인 찾기 속도",
            "홍길동 새 주인 찾기 속도", "홍길동씨 새 주인 찾기 속도",
            "구직자 새 주인 찾기 본격화", "유기동물 새 주인 찾기 속도",
            "아파트 새 주인 찾기 착수", "광교청사 새 주인 찾기 본격화",
        ):
            with self.subTest(title=title):
                row = classify(title)
                self.assertFalse(is_active_named_sale_process(row.item))
                self.assertNotEqual(row.stage, "진행 중 딜/매각설")

    def test_actual_foreign_acquisition_keeps_country_and_price_evidence_together(self):
        raw = json.loads((ROOT / "tests/fixtures/nov10_classification_observations.json").read_text(encoding="utf-8"))["acquisition_observations"]
        items = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}) for row in raw]
        canonical, _ = _coalesce_recent_canonical_items(items)
        self.assertEqual(len(canonical), 8)
        classified = [classify_item(item, QUERIES) for item in canonical]
        self.assertTrue(all(is_relevant(row.item, row) for row in classified))
        self.assertTrue(all(row.deal_status != "completed" for row in classified))
        preflight = run_daily_preflight(classified)
        self.assertEqual(len(preflight.clusters), 1)
        cluster = preflight.clusters[0]
        self.assertEqual(len(cluster.items), 8)
        self.assertEqual(public_cluster_section(cluster), "해외 주요 M&A")
        eligible = filter_telegram_delivery_clusters(preflight.clusters)
        self.assertEqual(len(eligible), 1)
        gate = run_pre_send_quality_gate(eligible, selected_event_ids=[history_event_id(cluster)], as_of=NOW)
        self.assertEqual(gate.public_event_ids, [history_event_id(cluster)])
        self.assertNotIn("status:completed", material_event_facts(cluster))
        self.assertNotIn("price:2000억원", material_event_facts(cluster))

    def test_acquisition_pair_is_current_company_assertion_not_assets_or_plans(self):
        for title in (
            "한빛, 반도체 소재 기업 새빛 인수 발표",
            "한빛 '새빛' 인수, 반도체 업계 재편",
            "美한빛, 소재 기업 새빛 15조에 인수…내년 종결 목표",
        ):
            with self.subTest(title=title):
                self.assertEqual(announced_corporate_acquisition_parties(title), ("한빛", "새빛"))
        for title in (
            "한빛, 새빛 인수 검토", "한빛, 새빛 인수 예정", "한빛, 새빛 인수 발표 철회",
            "한빛, 새빛 인수 후 유상증자", "한빛, 새빛에 인수 완료",
            "한빛, 데이터센터 인수", "한빛, 보증금 인수",
        ):
            with self.subTest(title=title):
                self.assertIsNone(announced_corporate_acquisition_parties(title))
        financing = classify("한빛, 새빛 인수 후 유상증자 추진", "과거 거래 이후 추가 운영자금을 조달한다.")
        self.assertNotEqual(financing.stage, "확정 딜/공시")

    def test_actual_lease_and_public_premises_are_not_corporate_deals(self):
        rows = snapshot_rows("서현진") + snapshot_rows("광교청사")
        self.assertEqual(len(rows), 3)
        for row in rows:
            with self.subTest(title=row.item.title):
                self.assertEqual(row.event_type, "non_deal")
                self.assertFalse(is_relevant(row.item, row))

    def test_business_transfer_with_incidental_deposit_is_preserved(self):
        for title, snippet in (
            ("한빛, 새빛 경영권 인수…임차보증금 채무도 승계", "한빛은 새빛 지분 100%를 인수한다."),
            ("공공기관 새빛, 한빛 사업부 매각 계약 체결", "영업권과 고용계약을 함께 넘기는 사업 양수도다."),
            ("한빛, 전세보증금 보험회사 새빛 지분 100% 인수", "기업 인수 계약을 체결했다."),
        ):
            with self.subTest(title=title):
                row = classify(title, snippet)
                self.assertEqual(row.event_type, "mna")
                self.assertTrue(is_relevant(row.item, row))

    def test_actual_industry_roundup_is_context_not_company_acquisition(self):
        rows = snapshot_rows("포화된 하늘길")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.event_type, "market_insight")
        self.assertEqual(row.story_role, "analysis")
        self.assertTrue(is_relevant(row.item, row))
        cluster = cluster_items([row, deepcopy(row)])[0]
        self.assertEqual(len(cluster.items), 2)
        self.assertTrue(issue_key(row).startswith("url:"))
        self.assertTrue(cluster_event_id(cluster).startswith("url:"))
        self.assertTrue(history_event_id(cluster).startswith("event:article:"))
        concrete = classify("항공업계 재편…한빛항공, 새빛항공 지분 100% 인수 계약 체결")
        self.assertEqual(concrete.event_type, "mna")

    def test_reclassified_industry_commentary_keeps_exact_sent_source_history(self):
        row = snapshot_rows("포화된 하늘길")[0]
        cluster = cluster_items([row])[0]
        current_id = history_event_id(cluster)
        previous_time = NOW - timedelta(hours=1)
        facts = sorted(material_event_facts(cluster))
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": {
                "event:ownership-transfer:항공업계": {
                    "facts": facts, "observed_facts": facts, "facts_schema_version": 4,
                    "first_seen": previous_time.isoformat(), "last_seen": previous_time.isoformat(),
                    "last_sent": previous_time.isoformat(),
                    "observed_url_hashes": [event_url_hash(row.item.url)],
                },
            }}, ensure_ascii=False), encoding="utf-8")
            before = ledger.read_bytes()
            display, statuses, _ = evaluate_event_history(
                [row], ledger, as_of=NOW, clusters=[cluster],
                receipt_dir=Path(directory) / "no-receipts",
            )
            self.assertEqual(display, [])
            self.assertEqual(statuses[current_id], "unchanged")
            self.assertEqual(ledger.read_bytes(), before)
        generic = classify("반도체업계, 통합·인수전 속도…산업 구조 재편", "국내 업계의 통합 흐름을 살펴본다.")
        self.assertEqual(generic.event_type, "market_insight")
        self.assertTrue(history_event_id(cluster_items([generic])[0]).startswith("event:article:"))

    def test_actual_named_subsidiary_merger_is_internal_reorganization(self):
        row = snapshot_rows("씨플랫폼")[0]
        self.assertEqual(row.control_effect, "internal_reorganization")
        self.assertEqual(row.event_type, "mna")
        self.assertTrue(is_relevant(row.item, row))
        self.assertEqual(display_cluster_section(cluster_items([row])[0]), "기업재편")

    def test_external_or_historical_subsidiary_does_not_prove_internal_merger(self):
        title = "한빛, 새빛 흡수합병 결정"
        for snippet in (
            "한빛은 경쟁사 다빛의 자회사 새빛을 흡수합병하기로 했다.",
            "지난해 한빛이 자회사 새빛을 흡수합병했으나 현재 두 회사의 관계는 확인되지 않았다.",
            "한빛이 자회사 새빛을 흡수합병한다는 보도는 사실무근이라고 밝혔다.",
        ):
            with self.subTest(snippet=snippet):
                self.assertNotEqual(classify(title, snippet).control_effect, "internal_reorganization")

    def test_merger_country_roles_use_each_legal_entity_evidence(self):
        row = classify("한빛, 새빛 흡수합병 결정", "한빛은 한국 기업이다. 새빛은 일본 기업이다.")
        with patch("newsclipper.geography_evidence._fetch_article", side_effect=AssertionError("network forbidden")):
            enrich_unknown_geographies([row], as_of=NOW, allow_network=False)
        parties = validated_geography_parties(row.item)
        self.assertEqual({(p["role"], p["name"], p["country"]) for p in parties}, {("buyer", "한빛", "KR"), ("target", "새빛", "JP")})
        self.assertEqual(classify_item(row.item, QUERIES).geography, "outbound")

    def test_actual_filtered_source_country_is_shared_with_same_named_buyer(self):
        rows = snapshot_rows("고도파트너스")
        with patch("newsclipper.geography_evidence._fetch_article", side_effect=AssertionError("network forbidden")):
            stats = enrich_unknown_geographies(rows, evidence_items=rows, as_of=NOW, allow_network=False)
        self.assertGreater(stats["enriched"], 0)
        for row in rows:
            with self.subTest(title=row.item.title):
                evidence = validated_geography_parties(row.item)
                self.assertTrue(any(p["name"] == "고도파트너스" and p["country"] == "KR" for p in evidence))
                self.assertFalse(any(p["name"] == "엘리시아" for p in evidence))
                self.assertEqual(classify_item(row.item, QUERIES).geography, "korea_related")

    def test_country_fact_does_not_transfer_to_different_subsidiary(self):
        source = classify("한빛, 새빛 인수 추진", "한빛은 한국 기업이다. 새빛은 일본 기업이다.", "source")
        other = classify("한빛 미국법인, 새빛 인수 추진", "한빛 미국법인이 인수에 나선다.", "other")
        enrich_unknown_geographies([source, other], evidence_items=[source, other], as_of=NOW, allow_network=False)
        self.assertFalse(any(p["name"] == "한빛 미국법인" and p["country"] == "KR" for p in validated_geography_parties(other.item)))

    def test_general_merger_remedy_reform_is_legal_policy(self):
        for title in (
            "공정위, 기업결합 시정조치 감독 강화…독립성·점검 권한 명문화",
            "공정위, 기업결합 이행감독기구 근거 명문화 행정예고",
            "기업결합 후 시정조치 잘 지키나…이행감독기구 근거 마련",
            "합병 조건 제대로 지키나⋯감독위원 보수도 공정위 승인 추진",
        ):
            with self.subTest(title=title):
                row = classify(title, "공정위는 기업결합 이행감독기구 관련 기준을 행정예고했다.")
                self.assertTrue(is_merger_remedy_supervision_reform(title, row.item.raw_snippet))
                self.assertEqual(row.story_role, "regulatory")
                self.assertEqual(row.event_type, "governance")
                self.assertTrue(is_relevant(row.item, row))
                self.assertEqual(public_cluster_section(cluster_items([row])[0]), "법·제도")
        for title in (
            "공정위, 한빛·새빛 기업결합 시정조치 이행 감독 강화",
            "공정위, 한빛·새빛 기업결합 이행감독 조건 명문화",
        ):
            self.assertFalse(is_merger_remedy_supervision_reform(
                title, "공정위는 이번 고시 개정으로 기업결합 이행감독기구의 근거를 마련했다.",
            ))


if __name__ == "__main__":
    unittest.main()
