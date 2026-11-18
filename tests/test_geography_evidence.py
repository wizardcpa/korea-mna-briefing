from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.geography_evidence import (
    _article_text, _valid_registry_row, enrich_unknown_geographies, transaction_asset_location, validated_geography_parties,
)
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.taxonomy import verified_transaction_geography

AS_OF = datetime(2026, 10, 13, 8, 10, tzinfo=timezone.utc)


def candidate(name="새회사", *, snippet="", geography="unknown", role="target", url="https://news.example.com/article/123"):
    return ClassifiedItem(
        item=NewsItem(title=f"거래회사, {name} 인수 추진", url=url, source="fixture", raw_snippet=snippet,
                      metadata={"transaction_party_roles": {role: [name]}}),
        stage="매각 추진", sector="기타", confidence="medium", score=5, summary="", geography=geography,
    )


class GeographyEvidenceTest(unittest.TestCase):
    def test_facility_location_and_buyer_domicile_remain_separate(self):
        row = candidate("핀란드 배터리 공장")
        row.item.title = "가제트코리아, 핀란드 배터리 공장 인수 계약"
        enrich_unknown_geographies([row], as_of=AS_OF)
        self.assertEqual(transaction_asset_location(row.item)["country"], "FI")
        self.assertEqual([(p["role"], p["country"]) for p in validated_geography_parties(row.item)],
                         [("buyer", "KR")])
        self.assertEqual(verified_transaction_geography(row.item), "outbound")
        row.item.title = "가제트코리아, 핀란드 배터리 공장 건설사 인수"
        self.assertFalse(transaction_asset_location(row.item))

    def test_foreign_facility_for_sale_does_not_identify_a_future_buyer(self):
        row = candidate("이탈리아 생산시설")
        row.item.title = "가제트코리아, 이탈리아 생산시설 매각 검토"
        enrich_unknown_geographies([row], as_of=AS_OF)
        self.assertEqual(verified_transaction_geography(row.item), "korea_related")
        self.assertEqual(transaction_asset_location(row.item)["country"], "IT")
        row.item.title = "다른회사, 이탈리아 생산시설 매각 검토"
        self.assertEqual(verified_transaction_geography(row.item), "unknown")

    def test_registered_country_codes_are_independent_of_news_location_vocabulary(self):
        row = dict(name="새회사", canonical_name="새회사", relationship="exact_legal_entity",
                   source_url="https://company.example.com/investors", official_domains=["company.example.com"],
                   checked_at=AS_OF.date().isoformat(), verification_method="official_page",
                   evidence_text="Registered office on the company's legal information page.")
        for country in ("LU", "IT", "FI", "UY", "TW"):
            self.assertTrue(_valid_registry_row(dict(row, country=country), AS_OF.date()), country)
        for country in ("ZZ", "EU", "UK", "USA", "", None):
            self.assertFalse(_valid_registry_row(dict(row, country=country), AS_OF.date()), country)

    def test_registered_brand_operator_does_not_change_entity_or_roles(self):
        items = [candidate("완미족발"), candidate("유심사")]
        before = [copy.deepcopy(row.item.metadata) for row in items]
        result = enrich_unknown_geographies(items, as_of=AS_OF)
        self.assertEqual(result["enriched"], 2)
        self.assertEqual(result["requests"], 0)
        for row, old, operator in zip(items, before, ["파로홀딩스", "가제트코리아"]):
            evidence = validated_geography_parties(row.item)
            self.assertEqual(len(evidence), 1)
            self.assertEqual(evidence[0]["country"], "KR")
            self.assertEqual(evidence[0]["canonical_name"], operator)
            self.assertEqual(evidence[0]["relationship"], "brand_operator")
            self.assertEqual(row.item.metadata["transaction_party_roles"], old["transaction_party_roles"])
            self.assertEqual(row.geography, "unknown")

    def test_no_parent_country_inheritance_or_nonparty_mentions(self):
        items = [candidate("완미족발 베트남법인", snippet="완미족발의 운영사 파로홀딩스는 서울에 있다."),
                 candidate("가제트코리아 싱가포르법인"),
                 candidate("새회사", snippet="자문사 가제트코리아는 서울에 본사를 두고 있다.")]
        enrich_unknown_geographies(items, as_of=AS_OF)
        self.assertTrue(all(not validated_geography_parties(row.item) for row in items))

    def test_current_snippet_requires_named_party_headquarters(self):
        item = candidate(snippet="서울에 본사를 둔 새회사는 정밀부품을 생산한다.")
        enrich_unknown_geographies([item], as_of=AS_OF)
        self.assertEqual(validated_geography_parties(item.item)[0]["country"], "KR")

    def test_foreign_subsidiary_phrase_not_parent_evidence(self):
        item = candidate("새회사", snippet="서울에 본사를 둔 새회사 베트남법인이 거래에 참여했다.")
        enrich_unknown_geographies([item], as_of=AS_OF)
        self.assertEqual(validated_geography_parties(item.item), [])

    def test_future_registry_does_not_affect_old_replay(self):
        item = candidate("유심사")
        enrich_unknown_geographies([item], as_of=datetime(2026, 10, 12, tzinfo=timezone.utc))
        self.assertEqual(validated_geography_parties(item.item), [])

    def test_known_geography_untouched_and_network_disabled(self):
        known = candidate("유심사", geography="foreign")
        unknown = candidate()
        with patch("newsclipper.geography_evidence._fetch_article") as fetch:
            result = enrich_unknown_geographies([known, unknown], as_of=AS_OF)
        fetch.assert_not_called()
        self.assertEqual(result["enriched"], 0)
        self.assertNotIn("geography_evidence", known.item.metadata)

    def test_body_excludes_publisher_footer_advisor_and_other_article(self):
        url = "https://news.example.com/article/123"
        markup = ('<article><p>인수가 추진됐다.</p><aside>서울에 본사를 둔 새회사</aside>'
                  '<footer>새회사 본사는 서울에 있다.</footer></article>'
                  '<footer>서울에 본사를 둔 새회사</footer>')
        self.assertNotIn("서울", _article_text(markup, url))
        self.assertEqual(_article_text('<link rel="canonical" href="/article/999"><article>서울에 본사를 둔 새회사</article>', url), "")
        advisor = candidate(snippet="미국에 본사를 둔 자문회사가 새회사 매각을 자문한다.")
        enrich_unknown_geographies([advisor], as_of=AS_OF)
        self.assertEqual(validated_geography_parties(advisor.item), [])

    def test_live_body_evidence_cached_offline_with_party_and_ttl_checks(self):
        item = candidate()
        markup = '<article><p>미국에 본사를 둔 새회사는 반도체 회사다.</p></article>'
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "geography.json"
            with patch("newsclipper.geography_evidence._fetch_article", return_value=(markup, item.item.url)) as fetch:
                result = enrich_unknown_geographies([item], as_of=AS_OF, allow_network=True, cache_path=cache)
            fetch.assert_called_once()
            self.assertEqual(result["requests"], 1)
            self.assertEqual(validated_geography_parties(item.item)[0]["country"], "US")
            replay = candidate()
            result = enrich_unknown_geographies([replay], as_of=AS_OF, cache_path=cache)
            self.assertEqual(result["cache_hits"], 1)
            self.assertEqual(validated_geography_parties(replay.item)[0]["country"], "US")
            wrong_party = candidate("다른회사")
            expired = candidate()
            enrich_unknown_geographies([wrong_party], as_of=AS_OF, cache_path=cache)
            enrich_unknown_geographies([expired], as_of=datetime(2026, 11, 14, tzinfo=timezone.utc), cache_path=cache)
            self.assertEqual(validated_geography_parties(wrong_party.item), [])
            self.assertEqual(validated_geography_parties(expired.item), [])

    def test_default_cache_none_performs_no_file_write_and_failures_keep_unknown(self):
        with patch("newsclipper.geography_evidence._fetch_article", side_effect=TimeoutError), patch.object(Path, "write_text") as write:
            item = candidate()
            result = enrich_unknown_geographies([item], as_of=AS_OF, allow_network=True)
        write.assert_not_called()
        self.assertEqual(result["fetch_failures"], 1)
        self.assertNotIn("geography_evidence", item.item.metadata)

    def test_bounds_and_same_url_observation_reuse(self):
        items = [candidate(url=f"https://news.example.com/article/{i}") for i in range(12)]
        with patch("newsclipper.geography_evidence._fetch_article", return_value=("<article>nothing</article>", items[0].item.url)) as fetch:
            result = enrich_unknown_geographies(items, as_of=AS_OF, allow_network=True, max_pages=100)
        self.assertEqual(fetch.call_count, 8)
        self.assertEqual(result["budget_skipped"], 4)

    def test_changed_role_or_forged_registry_source_invalidates_evidence(self):
        item = candidate("유심사")
        enrich_unknown_geographies([item], as_of=AS_OF)
        original = copy.deepcopy(item.item.metadata)
        item.item.metadata["transaction_party_roles"] = {"seller": ["유심사"]}
        self.assertEqual(validated_geography_parties(item.item), [])
        item.item.metadata = original
        item.item.metadata["geography_evidence"]["parties"][0]["source_url"] = "https://forged.example.com"
        self.assertEqual(validated_geography_parties(item.item), [])

    def test_conflicting_named_locations_remain_explicit_to_consumers(self):
        item = candidate(snippet="미국에 본사를 둔 새회사는 인수 대상이다. 서울에 본사를 둔 새회사는 매각을 추진한다.")
        enrich_unknown_geographies([item], as_of=AS_OF)
        self.assertEqual({row["country"] for row in validated_geography_parties(item.item)}, {"US", "KR"})

    def test_headline_target_fallback_keeps_unknown_buyer_and_does_not_mutate_identity(self):
        for title, target in [
            ("완미족발, 경영권 양수도 계약 체결…대표 중심 경영 체제 전환", "완미족발"),
            ("E&F PE-J&M, eSIM 브랜드 '유심사' 인수 추진", "유심사"),
        ]:
            with self.subTest(title=title):
                item = candidate(target)
                item.item.title = title
                item.item.metadata = {"companies": [target]}
                enrich_unknown_geographies([item], as_of=AS_OF)
                evidence = validated_geography_parties(item.item)
                self.assertEqual([(row["role"], row["name"]) for row in evidence], [("target", target)])
                self.assertNotIn("transaction_party_roles", item.item.metadata)

    def test_cache_wrong_schema_future_date_and_malformed_rows_are_ignored(self):
        item = candidate(snippet="미국에 본사를 둔 새회사는 인수 대상이다.")
        enrich_unknown_geographies([item], as_of=AS_OF)
        original = copy.deepcopy(item.item.metadata["geography_evidence"])
        for key, value in [("source_url", {}), ("country", ["US"]), ("checked_at", "2027-01-01")]:
            with self.subTest(key=key):
                item.item.metadata["geography_evidence"] = copy.deepcopy(original)
                item.item.metadata["geography_evidence"]["parties"][0][key] = value
                self.assertEqual(validated_geography_parties(item.item), [])

    def test_registry_is_not_reread_for_every_consumer(self):
        item = candidate("유심사")
        enrich_unknown_geographies([item], as_of=AS_OF)
        with patch.object(Path, "read_text", side_effect=AssertionError("unnecessary repeated disk read")):
            for _ in range(10):
                self.assertEqual(len(validated_geography_parties(item.item)), 1)

    def test_shortened_structured_parent_cannot_supply_foreign_subsidiary_country(self):
        item = candidate("가제트코리아")
        item.item.title = "외국기업, 가제트코리아 싱가포르 법인 인수"
        enrich_unknown_geographies([item], as_of=AS_OF)
        self.assertEqual(validated_geography_parties(item.item), [])
        # A parent actually named as the buyer remains a valid separate party.
        parent = candidate("가제트코리아", role="buyer")
        parent.item.title = "가제트코리아, 싱가포르 법인 인수 추진"
        enrich_unknown_geographies([parent], as_of=AS_OF)
        self.assertEqual(validated_geography_parties(parent.item)[0]["country"], "KR")

    def test_negated_corrected_and_uncertain_location_claims_are_not_evidence(self):
        for snippet in [
            "새회사는 한국 기업이 아니라 미국 기업이다.",
            "새회사는 한국 기업이라는 설명은 사실이 아니다.",
            "새회사는 서울에 본사를 두고 있지 않다.",
            "새회사 본사는 서울에 있다는 보도는 오보로 정정됐다.",
            "새회사는 한국 기업으로 추정된다.",
            "새회사는 한국 기업이라는 미확인 정보가 돌았다.",
            "새회사는 서울에 본사를 두고 있는 것으로 보인다.",
            "서울에 본사를 둔 새회사라는 주장은 확인되지 않았다.",
        ]:
            with self.subTest(snippet=snippet):
                item = candidate(snippet=snippet)
                enrich_unknown_geographies([item], as_of=AS_OF)
                self.assertEqual(validated_geography_parties(item.item), [])

    def test_location_assertion_survives_separate_transaction_denial(self):
        item = candidate(snippet="서울에 본사를 둔 새회사는 매각설을 부인했다.")
        enrich_unknown_geographies([item], as_of=AS_OF)
        self.assertEqual(validated_geography_parties(item.item)[0]["country"], "KR")


if __name__ == "__main__":
    unittest.main()
