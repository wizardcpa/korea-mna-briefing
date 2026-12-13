"""Inspect the actual public title before committing the delivery selection."""
import json
import unittest

from newsclipper.models import Briefing
from newsclipper.renderers import render_json, render_telegram, select_telegram_delivery_event_ids
from newsclipper.taxonomy import EVENT_MNA
from tests.test_aug05_editorial_redesign import AS_OF, _clusters, _manual


class FinalDealHeadlinesTest(unittest.TestCase):
    def test_news_editions_do_not_create_two_deliveries_for_different_internal_ids(self):
        headline = '가온금융지주, 새별생명 인수 계약…"생명보험업 진출"'
        items = [_manual(headline + tag, index=i, event_type=EVENT_MNA)
                 for i, tag in enumerate(("(종합)", "(종합2보)"), 1)]
        clusters = _clusters(items)
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)
        self.assertEqual(len(selected), 1)
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"duplicate_display_headline": 1})
        briefing = Briefing(AS_OF, items, [], delivery_clusters=clusters, display_event_ids=selected)
        self.assertEqual(render_telegram(briefing).count("새별생명 인수 계약"), 1)
        self.assertEqual(set(briefing.delivered_event_facts), set(selected))
        self.assertEqual(len(json.loads(render_json(briefing))["delivery_cards"]), 1)

    def test_different_stages_and_separate_filing_templates_survive(self):
        for origin, titles in (
            ("naver_news", ("가온금융지주, 새별생명 인수 추진", "가온금융지주, 새별생명 인수 계약")),
            ("dart", ("가온금융지주 - 주요사항보고서(영업양수결정)",) * 2),
        ):
            items = [_manual(t, index=i, event_type=EVENT_MNA, origin=origin) for i, t in enumerate(titles, 1)]
            self.assertEqual(len(select_telegram_delivery_event_ids(_clusters(items))), 2)
