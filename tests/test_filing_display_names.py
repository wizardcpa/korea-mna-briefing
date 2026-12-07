import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.filing_names import disclosure_names, filing_display_text
from newsclipper.issues import entity_identity_context
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import _telegram_visible_structured_facts


DATE = datetime.fromisoformat("2026-12-07T08:10:00+09:00")
ISSUER = "엘에스일렉트릭"
SUB = "엘에스파워솔루션㈜(구.KOC전기㈜)"


def make_filing(issuer, code, target, report):
    return NewsItem(issuer + " - " + report, "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204800711",
                    "OpenDART", DATE, report, "dart",
                    {"corp_code": code, "receipt_no": "20261204800711", "transaction_type": "acquisition",
                     "transaction_party_roles": {"target": [target]}, "transaction_parties": [issuer, target],
                     "entity_refs": [{"entity_id": "dart:" + code, "name": issuer, "role": "issuer"}],
                     "transaction_material_fields": {"target": target}, "dart_detail_status": "ok"})


def classified(item):
    return ClassifiedItem(item, "확정", "금융", "high", 90, "")


class FilingDisplayNameTests(unittest.TestCase):
    def test_disclosure_summary_in_all_four_outputs_preserves_source_and_receipt_facts(self):
        item = make_filing(ISSUER, "00105855", SUB, "타법인주식및출자증권취득결정")
        item.metadata["dart_filing_summary_terms"] = {"kind": "exercised_call", "won": "59178960000"}
        item.metadata["transaction_material_fields"].update(transaction_amount="59,178,960,000", holding_ratio="62.77",
                                                            share_count="360,000")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            with (patch("newsclipper.pipeline.sample_items", return_value=[item]),
                  patch("newsclipper.pipeline.datetime", wraps=datetime) as clock):
                clock.now.side_effect = lambda tz=None: DATE.astimezone(tz)
                run_pipeline("sample", path)
            data = json.loads((path / "briefing.json").read_text(encoding="utf-8"))
            card, = data["delivery_cards"]
            self.assertIn("LS ELECTRIC, 콜옵션 행사로 LS파워솔루션", card["title"])
            self.assertEqual(card["event_id"], "event:deal:엘에스일렉트릭|엘에스파워솔루션구koc전기|acquisition")
            self.assertEqual(card["title_presentation"]["source_title"], item.title)
            for filename in ("telegram.txt", "briefing.html", "briefing.md"):
                self.assertIn(card["title"], (path / filename).read_text(encoding="utf-8"))
            article, = data["articles"]
            self.assertEqual(article["title"], item.title)
            self.assertIn((SUB, "00413611", "LS파워솔루션"), {(p["source_name"], p["corp_code"], p["display_name"])
                                                           for p in article["company_display_names"]})
            self.assertIn("condition:call-option-exercised", _telegram_visible_structured_facts(classified(item), card["title"]))

    def test_joint_venture_and_parent_keep_separate_official_ids(self):
        item = make_filing("대정화금", "00250997", "에스케이케미칼대정", "타법인주식및출자증권취득결정")
        item.metadata["transaction_party_roles"]["seller"] = ["에스케이케미칼"]
        self.assertEqual(filing_display_text(item, "에스케이케미칼대정의 지분을 에스케이케미칼이 양도"),
                         "SK케미칼대정의 지분을 SK케미칼이 양도")
        self.assertNotIn("party:에스케이케미칼", _telegram_visible_structured_facts(classified(item), "SK케미칼대정의 지분"))
        news = NewsItem("SK케미칼대정의 지분을 매각", "https://example.org/a", "뉴스",
                        metadata={"transaction_party_roles": {"target": ["SK케미칼대정"]}})
        with entity_identity_context([classified(item), classified(news)]) as registry:
            self.assertEqual(registry.entity_id("SK케미칼대정"), "dart:01478378")
            self.assertEqual(registry.entity_id("에스케이케미칼대정"), "dart:01478378")
            self.assertEqual(registry.entity_id("SK케미칼"), "dart:01267170")
            self.assertNotEqual(registry.entity_id("SK케미칼대정신소재"), "dart:01478378")
        self.assertEqual(news.title, "SK케미칼대정의 지분을 매각")

    def test_conflicting_code_unknown_alias_and_news_headlines(self):
        item = make_filing(ISSUER, "00999999", "엘에스파워솔루션신소재", "합병결정")
        self.assertFalse(disclosure_names(item))
        self.assertEqual(filing_display_text(item, item.title), item.title)
        news = NewsItem(ISSUER + " 계열 상장사", "", "뉴스")
        self.assertFalse(disclosure_names(news))
        self.assertEqual(filing_display_text(news, news.title), news.title)

    def test_later_news_reference_with_brand_name_preserves_legacy_target_identity(self):
        item = make_filing(ISSUER, "00105855", SUB, "타법인주식및출자증권취득결정")
        news = NewsItem("LS파워솔루션의 지분", "", "뉴스", metadata={"entity_refs": [
            {"name": "LS파워솔루션", "role": "target", "entity_id": "dart:00413611"}]})
        with entity_identity_context([classified(item), classified(news)]) as registry:
            self.assertEqual(registry.canonical_name("LS파워솔루션"), "엘에스파워솔루션구koc전기")
            self.assertEqual(registry.entity_id(SUB), "dart:00413611")
        self.assertEqual(news.title, "LS파워솔루션의 지분")

    def test_conflicting_reference_in_another_source_cannot_link_a_display_alias(self):
        good = make_filing(ISSUER, "00105855", "다른 법인", "합병결정")
        conflict = make_filing(ISSUER, "00999999", "다른 법인", "합병결정")
        with entity_identity_context([classified(good), classified(conflict)]) as registry:
            self.assertNotEqual(registry.entity_id("LS ELECTRIC"), "dart:00105855")

    def test_basic_filing_without_enrichment_has_readable_issuer(self):
        item = make_filing(ISSUER, "00105855", "솔루션", "합병결정")
        self.assertEqual(filing_display_text(item, item.title), "LS ELECTRIC - 합병결정")
        self.assertEqual(filing_display_text(item, "엘에스일렉트릭솔루션"), "엘에스일렉트릭솔루션")
