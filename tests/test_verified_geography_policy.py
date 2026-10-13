"""Consumer policy at the verified evidence boundary; resolver tests check provenance."""
from contextlib import ExitStack
from datetime import datetime, timezone
import html
import unittest
from unittest.mock import patch

from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.quality_gate import _has_explicit_foreign_currency_price_context, run_pre_send_quality_gate
from newsclipper.renderers import (
    public_cluster_geography, public_cluster_section, render_telegram,
    filter_telegram_delivery_clusters, display_cluster_section, _item_to_dict,
)
from newsclipper.taxonomy import effective_geography, infer_geography


NOW = datetime(2026, 10, 13, tzinfo=timezone.utc)


def party(role, country, name=None):
    name = name or {"buyer": "가람산업", "target": "누리소재", "seller": "다온홀딩스"}[role]
    return {"role": role, "name": name, "canonical_name": name, "country": country,
            "source_url": "https://official.example/company", "checked_at": "2026-10-13",
            "relationship": "exact_legal_entity"}


def cluster(parties, *, metadata=None):
    payload = {"schema_version": 1, "as_of": "2026-10-13", "parties": parties}
    md = {"geography_evidence": payload, "companies": ["가람산업", "누리소재"],
          "transaction_party_roles": {"buyer": ["가람산업"], "target": ["누리소재"]}}
    md.update(metadata or {})
    title = "가람산업, 누리소재 인수 계약 체결"
    item = ClassifiedItem(NewsItem(title, "https://news.example/deal", "news.example", NOW,
                                  title, metadata=md),
                          "확정 딜/공시", "제조/산업재", "높음", 80, title,
                          event_type="mna", deal_status="signed", control_effect="control_transfer",
                          geography="unknown", story_role="transaction")
    return IssueCluster("deal:가람산업|누리소재|acquisition", item, [item])


class VerifiedGeographyPolicyTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # Only the resolver boundary is substituted. These tests exercise the
        # geography, quality, rendering and unchanged identity/facts consumers.
        def accepted(item):
            return item.metadata.get("geography_evidence", {}).get("parties", [])
        for module in ("taxonomy", "quality_gate", "renderers"):
            self.stack.enter_context(patch(f"newsclipper.{module}.validated_geography_parties", side_effect=accepted))

    def test_single_verified_korean_role_is_related_without_direction(self):
        for role in ("buyer", "seller", "target"):
            with self.subTest(role=role):
                c = cluster([party(role, "KR")], metadata={"geography": "unknown"})
                self.assertEqual(infer_geography(c.representative.item), "korea_related")
                self.assertEqual(public_cluster_geography(c), "korea_related")
                self.assertEqual(public_cluster_section(c), "한국 연계 M&A")

    def test_bilateral_country_evidence_preserves_exact_direction(self):
        for buyer, target, expected in (
            ("KR", "KR", "domestic"), ("KR", "US", "outbound"),
            ("US", "KR", "inbound"), ("US", "SG", "foreign"),
        ):
            with self.subTest(buyer=buyer, target=target):
                c = cluster([party("buyer", buyer), party("target", target)])
                self.assertEqual(infer_geography(c.representative.item), expected)

    def test_foreign_target_alone_does_not_establish_foreign_only_deal(self):
        c = cluster([party("target", "SG")])
        self.assertEqual(infer_geography(c.representative.item), "unknown")

    def test_korean_seller_of_foreign_subsidiary_is_related_never_domestic(self):
        c = cluster([party("buyer", "US"), party("target", "SG"), party("seller", "KR")])
        self.assertEqual(infer_geography(c.representative.item), "korea_related")
        self.assertEqual(public_cluster_section(c), "한국 연계 M&A")

    def test_conflicting_legal_entity_countries_remain_unknown(self):
        c = cluster([party("target", "KR"), party("target", "SG")])
        self.assertEqual(infer_geography(c.representative.item), "unknown")
        key = history_event_id(c)
        review = run_pre_send_quality_gate([c], selected_event_ids=[key], as_of=NOW)
        self.assertTrue(any(x["field"] == "geography" for x in review.field_reviews))
        self.assertEqual(public_cluster_geography(c), "unknown")

    def test_conflicting_existing_role_country_cannot_be_overwritten(self):
        c = cluster([party("target", "KR")], metadata={"target_country": "SG"})
        self.assertEqual(infer_geography(c.representative.item), "unknown")

    def test_unverified_cobuyer_prevents_domestic_or_direction_claim(self):
        c = cluster([party("buyer", "KR"), party("target", "KR")], metadata={
            "transaction_party_roles": {"buyer": ["가람산업", "오로라펀드"], "target": ["누리소재"]},
        })
        self.assertEqual(infer_geography(c.representative.item), "korea_related")

    def test_single_legacy_country_or_label_cannot_create_new_related_status(self):
        for md in ({"target_country": "KR"}, {"geography": "korea_related"}):
            c = cluster([], metadata=md)
            self.assertEqual(infer_geography(c.representative.item), "unknown")
        c.representative.geography = "korea_related"
        self.assertEqual(effective_geography(c.representative), "unknown")

    def test_related_card_survives_quality_without_claiming_crossborder(self):
        c = cluster([party("target", "KR")])
        key = history_event_id(c)
        facts = material_event_facts(c)
        result = run_pre_send_quality_gate([c], selected_event_ids=[key], as_of=NOW)
        self.assertEqual(result.public_event_ids, [key], result.review_entries)
        self.assertFalse(any(x["field"] == "geography" for x in result.field_reviews))
        self.assertEqual(filter_telegram_delivery_clusters([c]), [c])
        self.assertEqual(display_cluster_section(c), "M&A · 한국 연계")
        text = html.unescape(render_telegram(Briefing(NOW, c.items, [], delivery_clusters=[c])))
        self.assertIn("[한국 연계 M&A]", text)
        for inaccurate in ("인바운드", "아웃바운드", "크로스보더", "[국내 M&A]"):
            self.assertNotIn(inaccurate, text)
        self.assertEqual(history_event_id(c), key)
        self.assertEqual(material_event_facts(c), facts)

    def test_verified_bilateral_crossborder_survives_quality_without_allowlist(self):
        c = cluster([party("buyer", "KR"), party("target", "US")])
        key = history_event_id(c)
        result = run_pre_send_quality_gate([c], selected_event_ids=[key], as_of=NOW)
        self.assertEqual(result.public_event_ids, [key], result.review_entries)
        self.assertFalse(any(x["field"] == "geography" for x in result.field_reviews))
        self.assertEqual(public_cluster_section(c), "한국 연계 M&A")

    def test_korean_connection_does_not_enable_foreign_currency_tolerance(self):
        c = cluster([party("target", "KR")])
        c.representative.item.raw_snippet += " 투자자는 10억달러 펀드도 운용한다."
        self.assertFalse(_has_explicit_foreign_currency_price_context([c]))

    def test_json_keeps_only_validated_country_evidence(self):
        accepted = party("target", "KR")
        rejected = party("buyer", "US")
        c = cluster([accepted, rejected])
        with patch("newsclipper.renderers.validated_geography_parties", return_value=[accepted]):
            payload = _item_to_dict(c.representative)["geography_evidence"]
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["as_of"], "2026-10-13")
        self.assertEqual(payload["parties"], [accepted])
        self.assertIsNot(payload["parties"][0], accepted)
        with patch("newsclipper.renderers.validated_geography_parties", return_value=[]):
            self.assertNotIn("geography_evidence", _item_to_dict(c.representative))


if __name__ == "__main__":
    unittest.main()
