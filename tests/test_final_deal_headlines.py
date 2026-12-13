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

    def test_injunction_appeal_cannot_take_the_next_buyers_price(self):
        from newsclipper.renderers import _telegram_cluster_lines, public_cluster_section
        title = "가온회사 인수 실패한 누리투자, 가처분 기각에 즉시항고"
        row = _manual(title, index=1, event_type=EVENT_MNA)
        row.item.raw_snippet = "새 인수자와 지분을 1100억 원에 매각하는 계약을 맺었다."
        cluster = _clusters([row])[0]
        self.assertEqual(public_cluster_section(cluster), "법·제도")
        self.assertNotIn("1,100억", "\n".join(_telegram_cluster_lines(cluster, 1, False)))

    def test_absorption_link_requires_the_same_losing_party_and_dart_address(self):
        from newsclipper.renderers import _telegram_cluster_lines
        from tests.test_dec14_market_subjects import DART, filing, market, story
        row = story("케이엑스이노베이션, 케이엑스엔코 흡수합병")
        cluster = _clusters([row])[0]
        self.assertNotIn("합병 공시", "\n".join(_telegram_cluster_lines(cluster, 1, False)))
        record = market([row], [filing()])
        self.assertIn(DART + "20261211000560", "\n".join(_telegram_cluster_lines(cluster, 1, False)))
        record["evidence"][0]["target"] = "다른회사"
        self.assertNotIn("합병 공시", "\n".join(_telegram_cluster_lines(cluster, 1, False)))
