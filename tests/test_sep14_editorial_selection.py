from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from newsclipper.event_history import history_event_id
from newsclipper.models import Briefing
from newsclipper.pipeline import _select_top_items
from newsclipper.renderers import (
    CORE_SECTION_TITLE,
    TELEGRAM_MA_DOMESTIC_SECTION,
    _telegram_visible_item_facts,
    _transaction_amount,
    render_json,
    render_html,
    public_cluster_geography,
    render_telegram,
    select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import EVENT_MNA, EVENT_STARTUP_FUNDING, GEO_UNKNOWN
from tests.test_aug05_editorial_redesign import _clusters, _manual


class September14EditorialSelectionTest(unittest.TestCase):
    def test_domestic_capacity_is_not_fourteen_and_overflow_survives_final_id_filter(self):
        items = [_manual(f"기업{index}, 국내 인수", index=index, event_type=EVENT_MNA)
                 for index in range(1, 44)]
        clusters = _clusters(items)
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)
        self.assertEqual(len(selected), 40)
        self.assertEqual(diagnostics["omitted_by_section"], {TELEGRAM_MA_DOMESTIC_SECTION: 3})
        briefing = Briefing(datetime.now(timezone.utc), items, [], delivery_clusters=clusters,
                            display_event_ids=selected, source_statuses={"selection": diagnostics})
        rendered = render_telegram(briefing)
        self.assertIn("추가 3건", rendered)
        self.assertEqual(json.loads(render_json(briefing))["delivery_card_count"], 40)

    def test_highlights_cover_qualified_sections_and_do_not_double_count_cards(self):
        items = [_manual(f"기업{index}, 대상기업 인수 계약 체결", index=index, event_type=EVENT_MNA)
                 for index in range(1, 5)]
        items.append(_manual("기업5, 시리즈 A 100억원 투자 유치", index=5, event_type=EVENT_STARTUP_FUNDING))
        clusters = _clusters(items)
        top = _select_top_items(items, 5, clusters=clusters)
        self.assertEqual(len(top), 5)
        self.assertIn(items[-1], top)
        selected = select_telegram_delivery_event_ids(clusters, top_items=top)
        briefing = Briefing(datetime.now(timezone.utc), items, top, delivery_clusters=clusters,
                            display_event_ids=selected)
        rendered = render_telegram(briefing)
        self.assertNotIn(CORE_SECTION_TITLE, rendered)
        self.assertIn("[국내 M&amp;A]", rendered)
        for item in items:
            self.assertEqual(rendered.count(f'href="{item.item.url}"'), 1)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["delivery_card_count"], 5)
        self.assertTrue(all(card["public_section"] != CORE_SECTION_TITLE for card in payload["delivery_cards"]))
        self.assertEqual(len(briefing.delivered_event_facts), 5)

    def test_unknown_geography_and_rumor_title_survive_without_generated_prefix(self):
        item = _manual("기업1, 4100억 인수 설…경영권 누가 쥐나", index=1, event_type=EVENT_MNA, geography=GEO_UNKNOWN)
        item.deal_status = "rumor"
        clusters = _clusters([item])
        selected = select_telegram_delivery_event_ids(clusters)
        self.assertEqual(selected, [history_event_id(clusters[0])])
        briefing = Briefing(datetime.now(timezone.utc), [item], [], delivery_clusters=clusters, display_event_ids=selected)
        rendered = render_telegram(briefing)
        self.assertIn("인수 설", rendered)
        self.assertNotRegex(rendered, r"\d+\. \[(?:확정|진행|업데이트|소수지분)")
        self.assertIn('1. <b>', rendered)
        self.assertIn(f'<a href="{item.item.url}">원문 열기 ↗</a>', rendered)
        self.assertEqual(_transaction_amount(item), "")

    def test_deposit_is_not_promoted_as_total_or_delivered_price(self):
        item = _manual("기업1, 경영권 매각 추진", index=1, event_type=EVENT_MNA)
        item.item.raw_snippet = "매각 대금 115억원 중 계약금 10억원을 지급했고 잔금 105억원은 남아 있다."
        self.assertEqual(_transaction_amount(item), "거래액 115억 원")
        facts = _telegram_visible_item_facts(item)
        self.assertNotIn("price:10억원", facts)
        self.assertNotIn("price:105억원", facts)
        item.item.raw_snippet = "경영권 매각 계약금 10억원을 지급했다."
        self.assertEqual(_transaction_amount(item), "")

    def test_omitted_geography_field_is_not_reintroduced_by_html(self):
        item = _manual("기업1, 사업부 인수 계약 체결", index=1, event_type=EVENT_MNA, geography="inbound")
        item.item.metadata["_publication_geography"] = "unknown"
        cluster = _clusters([item])[0]
        self.assertEqual(public_cluster_geography(cluster), "unknown")
        self.assertEqual(item.geography, "inbound")
        briefing = Briefing(datetime.now(timezone.utc), [item], [], delivery_clusters=[cluster])
        self.assertNotIn("인바운드", render_html(briefing))

    def test_hidden_non_control_and_generic_phase_are_not_delivered_facts(self):
        item = _manual("기업1, 사업부 매각 관련 논의", index=1, event_type=EVENT_MNA)
        item.control_effect = "non_control"
        item.stage = "확정 딜/공시"
        facts = _telegram_visible_item_facts(item)
        self.assertNotIn("control:non_control", facts)
        self.assertNotIn("stage:confirmed", facts)


if __name__ == "__main__":
    unittest.main()
