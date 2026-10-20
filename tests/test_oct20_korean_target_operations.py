from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.geography_evidence import (
    enrich_unknown_geographies,
    korean_transaction_target_operations,
    validated_geography_parties,
)
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_geography, public_cluster_section, render_telegram
from newsclipper.taxonomy import verified_transaction_geography
from scripts.replay_saved_collection import restore_archived_geographies


class KoreanTargetOperationsTest(unittest.TestCase):
    def item(self, snippet, *, title="새브랜드 매각 추진", target="새브랜드"):
        return NewsItem(
            title, "https://news.example/current-sale", "news.example",
            published_at=datetime.fromisoformat("2026-10-19T12:00:00+09:00"),
            raw_snippet=snippet,
            metadata={"transaction_party_roles": {"target": [target]}},
        )

    def test_current_korean_operation_does_not_claim_legal_or_buyer_country(self):
        item = self.item("매도회사가 한국 새브랜드 매각을 추진하며 국내외 원매자를 접촉하고 있다.")
        rows = korean_transaction_target_operations(item)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["operation_country"], "KR")
        self.assertEqual(rows[0]["source_url"], item.url)
        self.assertIn("한국 새브랜드 매각", rows[0]["evidence_text"])
        self.assertEqual(verified_transaction_geography(item), "korea_related")
        self.assertEqual(validated_geography_parties(item), [])
        self.assertNotIn("buyer_country", item.metadata)
        self.assertNotIn("target_country", item.metadata)
        self.assertEqual(item.metadata["transaction_party_roles"], {"target": ["새브랜드"]})

    def test_operator_description_is_scoped_to_the_korean_business(self):
        item = self.item("한국 새브랜드 운영사 새법인(NCO) 매각에 국내외 복수 원매자가 참여했다.")
        self.assertEqual(verified_transaction_geography(item), "korea_related")
        self.assertEqual(validated_geography_parties(item), [])
        self.assertEqual(item.metadata["transaction_party_roles"], {"target": ["새브랜드"]})

    def test_named_current_target_operating_area_is_korean_scope_not_country(self):
        item = self.item(
            "가람저축은행은 대구·경북·강원을 영업구역으로 둔 소형 저축은행이다.",
            title="누리금융, 가람저축은행 인수 추진", target="가람저축은행",
        )
        self.assertEqual(verified_transaction_geography(item), "korea_related")
        self.assertEqual(korean_transaction_target_operations(item)[0]["verification_method"],
                         "literal_target_operating_area")
        self.assertEqual(validated_geography_parties(item), [])
        self.assertNotIn("buyer_country", item.metadata)
        self.assertNotIn("target_country", item.metadata)

    def test_operating_area_requires_current_named_target_not_interest_or_other_bank(self):
        for snippet in (
            "다른저축은행은 대구·경북·강원을 영업구역으로 둔 소형 저축은행이다.",
            "가람저축은행은 한국 시장 진출을 검토하고 있다.",
            "한국 원매자들이 가람저축은행 인수에 관심을 보이고 있다.",
            "가람저축은행은 과거 대구·경북·강원을 영업구역으로 둔 소형 저축은행이다.",
            "가람저축은행은 대구·경북·강원을 영업구역으로 둔 소형 저축은행이었다.",
            "가람저축은행은 대구·경북·강원을 영업구역으로 둔 소형 저축은행이라는 주장은 사실무근이다.",
            "가람저축은행은 도쿄·오사카를 영업구역으로 둔 소형 저축은행이다.",
            "금융위원회는 가람저축은행 인수를 심사하고 있다.",
        ):
            with self.subTest(snippet=snippet):
                item = self.item(snippet, title="누리금융, 가람저축은행 인수 추진", target="가람저축은행")
                self.assertEqual(korean_transaction_target_operations(item), [])
        parent = self.item(
            "가람저축은행은 대구·경북·강원을 영업구역으로 둔 소형 저축은행이다.",
            title="가람저축은행 미국법인 매각 추진", target="가람저축은행",
        )
        self.assertEqual(korean_transaction_target_operations(parent), [])
        background = self.item(
            "가람저축은행은 대구·경북·강원을 영업구역으로 둔 소형 저축은행이다.",
            title="누리금융, 다른저축은행 인수 추진", target="가람저축은행",
        )
        self.assertEqual(korean_transaction_target_operations(background), [])

    def test_verified_full_countries_and_conflicts_take_precedence_over_operation_scope(self):
        item = self.item(
            "한국 새브랜드 매각을 추진한다. 매수회사는 한국 기업이다. 새브랜드는 한국 기업이다.",
            title="매수회사, 새브랜드 인수",
        )
        item.metadata["transaction_party_roles"] = {"buyer": ["매수회사"], "target": ["새브랜드"]}

        def proof(role, name, country, quote):
            return {
                "role": role, "name": name, "canonical_name": name, "country": country,
                "relationship": "exact_legal_entity", "source_url": item.url,
                "checked_at": "2026-10-20", "verification_method": "article_snippet",
                "evidence_text": quote,
            }

        item.metadata["geography_evidence"] = {
            "schema_version": 1, "as_of": "2026-10-20",
            "parties": [
                proof("buyer", "매수회사", "KR", "매수회사는 한국 기업이다."),
                proof("target", "새브랜드", "KR", "새브랜드는 한국 기업이다."),
            ],
        }
        self.assertTrue(korean_transaction_target_operations(item))
        self.assertEqual(verified_transaction_geography(item), "domestic")
        conflicting = copy.deepcopy(item)
        conflicting.raw_snippet += " 미국에 본사를 둔 새브랜드는 매각을 추진한다."
        conflicting.metadata["geography_evidence"]["parties"].append(
            proof("target", "새브랜드", "US", "미국에 본사를 둔 새브랜드는 매각을 추진한다.")
        )
        self.assertEqual(verified_transaction_geography(conflicting), "unknown")
        conflicting = copy.deepcopy(item)
        conflicting.metadata["target_country"] = "US"
        self.assertEqual(verified_transaction_geography(conflicting), "unknown")

    def test_explicit_headline_direction_precedes_korean_operation_fallback(self):
        for title, expected in (
            ("미국 알파그룹, 한국 베타테크 경영권 인수 계약 체결", "inbound"),
            ("한국 알파그룹, 한국 베타테크 경영권 인수 계약 체결", "domestic"),
        ):
            with self.subTest(title=title):
                item = NewsItem(title, "https://example.com/world/current-deal", "example.com")
                classified = classify_item(item, load_queries())
                self.assertTrue(korean_transaction_target_operations(item))
                self.assertEqual(validated_geography_parties(item), [])
                self.assertEqual(classified.geography, expected)
                self.assertEqual(verified_transaction_geography(item), expected)

    def test_past_comparison_other_target_and_korean_bidder_interest_are_not_scope_evidence(self):
        snippets = (
            "한국 새브랜드 매각 당시와 달리 미국 다른브랜드 매각은 난항이다.",
            "과거 한국 새브랜드 매각 사례를 참고하고 있다.",
            "2016년 한국 새브랜드 매각을 추진했으며 이번에는 별도 사업을 판다.",
            "한국 다른브랜드 매각을 추진하며 새브랜드의 실적을 비교했다.",
            "한국 원매자들이 새브랜드 인수에 관심을 보이고 있다.",
            "한국 매장이 많은 새브랜드 인수에 관심이 쏠린다.",
            "한국 새브랜드 매각이라는 보도는 사실무근이다.",
        )
        for snippet in snippets:
            with self.subTest(snippet=snippet):
                item = self.item(snippet)
                self.assertEqual(korean_transaction_target_operations(item), [])
                self.assertEqual(verified_transaction_geography(item), "")
        other = self.item("한국 새브랜드 매각 당시와 달리 미국 다른브랜드 매각이 진행 중이다.",
                          title="미국 다른브랜드 매각 추진", target="다른브랜드")
        self.assertEqual(korean_transaction_target_operations(other), [])

    def test_overseas_subsidiary_or_current_us_target_never_inherits_korean_parent_scope(self):
        for title, target, snippet in (
            ("새브랜드 미국법인 매각 추진", "새브랜드",
             "한국 새브랜드 매각을 추진한다. 이번 대상은 미국 법인이다."),
            ("새브랜드 미국법인 매각 추진", "새브랜드 미국법인",
             "한국 새브랜드 매각을 추진한다."),
            ("미국 새브랜드 매각 추진", "새브랜드",
             "한국 새브랜드 매각과 별개로 미국 사업을 매각한다."),
            ("새브랜드 매각 추진", "새브랜드",
             "한국 새브랜드의 미국 법인 매각을 추진한다."),
        ):
            with self.subTest(title=title, target=target):
                self.assertEqual(korean_transaction_target_operations(
                    self.item(snippet, title=title, target=target)), [])
        buyer = self.item("한국 새브랜드 매각을 추진한다.")
        buyer.metadata["transaction_party_roles"] = {"buyer": ["새브랜드"]}
        self.assertEqual(korean_transaction_target_operations(buyer), [])

    def test_actual_nine_raw_observations_form_one_korea_related_public_card(self):
        path = Path(__file__).parent / "fixtures/oct20_korean_target_operations.json"
        raw = []
        for row in json.loads(path.read_text(encoding="utf-8")):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        self.assertEqual(len(raw), 9)
        canonical, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(canonical), 2)
        classified = [classify_item(item, load_queries()) for item in canonical]
        scoped = next(item for item in classified if "popcornnews.net" in item.item.url)
        self.assertEqual(scoped.geography, "korea_related")
        self.assertIn("한국 버거킹 매각", korean_transaction_target_operations(scoped.item)[0]["evidence_text"])
        self.assertTrue(any("버거킹 운영사 비케이알(BKR)" in item.item.raw_snippet for item in classified))
        before = copy.deepcopy([item.item.metadata.get("transaction_party_roles") for item in classified])
        result = run_daily_preflight(classified)
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        self.assertEqual(len(cluster.items), 2)
        self.assertEqual(public_cluster_geography(cluster), "korea_related")
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        gate = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)])
        self.assertEqual(gate.public_event_ids, [history_event_id(cluster)])
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertEqual(before, [item.item.metadata.get("transaction_party_roles") for item in classified])
        self.assertFalse(any(item.item.metadata.get("buyer_country") for item in classified))
        self.assertFalse(any(item.item.metadata.get("target_country") for item in classified))

    def test_actual_finda_53_observations_form_one_korea_related_public_card(self):
        path = Path(__file__).parent / "fixtures/oct20_finda_regulatory_raw.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = []
        for row in data["items"]:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        self.assertEqual(len(raw), 53)
        canonical, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(item, load_queries()) for item in canonical]
        supporting = next(item for item in classified if "idxno=87742" in item.item.url)
        self.assertEqual(supporting.geography, "korea_related")
        self.assertIn("대원저축은행은 대구·경북·강원을 영업권으로 둔",
                      korean_transaction_target_operations(supporting.item)[0]["evidence_text"])
        relevant = [item for item in classified if is_relevant(item.item, item)]
        self.assertNotIn(supporting, relevant)
        as_of = datetime.fromisoformat("2026-10-20T08:10:00+09:00")
        stats = enrich_unknown_geographies(relevant, evidence_items=classified, as_of=as_of)
        self.assertEqual(stats["shared_evidence_items"], 3)
        relevant = [classify_item(item.item, load_queries()) for item in relevant]
        self.assertEqual(len(relevant), 3)
        result = run_daily_preflight(relevant)
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        self.assertEqual(public_cluster_geography(cluster), "korea_related")
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        gate = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)])
        self.assertEqual(gate.public_event_ids, [history_event_id(cluster)])
        deltas = {}
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": data["prior_events"]},
                                         ensure_ascii=False), encoding="utf-8")
            display, statuses, facts = evaluate_event_history(relevant, ledger, as_of=as_of,
                                                              clusters=[cluster], fact_deltas=deltas)
        self.assertEqual(display, [history_event_id(cluster)])
        self.assertEqual(statuses[history_event_id(cluster)], "updated")
        briefing = Briefing(
            generated_at=as_of, items=relevant, top_items=relevant,
            delivery_clusters=[cluster], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
        )
        rendered = render_telegram(briefing)
        self.assertIn("[한국 연계 M&amp;A]", rendered)
        self.assertNotIn("지역 확인", rendered)
        self.assertFalse(any(item.item.metadata.get("buyer_country") for item in classified))
        self.assertFalse(any(item.item.metadata.get("target_country") for item in classified))

    def test_shared_operation_proof_requires_same_current_parties_and_source_provenance(self):
        source = self.item(
            "가람저축은행은 대구·경북·강원을 영업권으로 둔 소형 저축은행이다.",
            title="누리금융, 가람저축은행 인수 추진", target="가람저축은행",
        )
        source.url = "https://news.example/area-evidence"
        source.metadata["transaction_party_roles"]["buyer"] = ["누리금융"]
        recipient = self.item("", title=source.title, target="가람저축은행")
        recipient.metadata["transaction_party_roles"]["buyer"] = ["누리금융"]
        source_classified = classify_item(source, load_queries())
        recipient_classified = classify_item(recipient, load_queries())
        day = datetime.fromisoformat("2026-10-20T08:10:00+09:00")
        enrich_unknown_geographies([recipient_classified], evidence_items=[source_classified], as_of=day)
        self.assertEqual(verified_transaction_geography(recipient), "korea_related")
        self.assertEqual(validated_geography_parties(recipient), [])
        archived_country = {
            "role": "buyer", "name": "누리금융", "canonical_name": "누리금융", "country": "US",
            "relationship": "exact_legal_entity", "source_url": recipient.url,
            "checked_at": "2026-10-20", "verification_method": "article_body",
            "evidence_text": "미국에 본사를 둔 누리금융은 가람저축은행을 인수한다.",
        }
        archived = {(canonical_article_url_key(recipient.url), recipient.title): {
            "schema_version": 1, "as_of": "2026-10-20", "parties": [archived_country],
            "operations": copy.deepcopy(recipient.metadata["geography_evidence"]["operations"]),
        }}
        for existing in ("valid", "invalid", "none"):
            with self.subTest(archived_operations=existing):
                current = copy.deepcopy(recipient_classified)
                if existing == "invalid":
                    current.item.metadata["geography_evidence"]["operations"][0]["source_snippet"] = ""
                elif existing == "none":
                    current.item.metadata["geography_evidence"].pop("operations")
                stats = restore_archived_geographies([current], archived, as_of=day,
                                                     evidence_path="audit.json", evidence_sha256="audit")
                self.assertEqual(stats["archived_applied_items"], 1)
                self.assertEqual(len(current.item.metadata["geography_evidence"].get("operations", [])),
                                 1 if existing == "valid" else 0)
        for change in (
            "other_buyer", "other_target", "foreign_subsidiary", "past_source",
            "expired_source", "altered_quote", "missing_quote",
        ):
            with self.subTest(change=change):
                item = copy.deepcopy(recipient)
                row = item.metadata["geography_evidence"]["operations"][0]
                if change == "other_buyer":
                    item.metadata["transaction_party_roles"]["buyer"] = ["다른금융"]
                    item.title = "다른금융, 가람저축은행 인수 추진"
                elif change == "other_target":
                    item.metadata["transaction_party_roles"]["target"] = ["다른저축은행"]
                    item.title = "누리금융, 다른저축은행 인수 추진"
                elif change == "foreign_subsidiary":
                    item.title = "누리금융, 가람저축은행 미국법인 인수 추진"
                elif change == "past_source":
                    row["source_published_at"] = "2025-10-19T12:00:00+09:00"
                elif change == "expired_source":
                    item.metadata["geography_evidence"]["as_of"] = "2026-11-20"
                elif change == "altered_quote":
                    row["evidence_text"] = "다른저축은행은 한국 기업이다."
                elif change == "missing_quote":
                    row["source_snippet"] = ""
                self.assertEqual(korean_transaction_target_operations(item), [])


if __name__ == "__main__":
    unittest.main()
