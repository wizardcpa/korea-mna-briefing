from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import Briefing
from newsclipper.renderers import (
    CORE_SECTION_TITLE, _telegram_item_lines, _telegram_visible_item_facts,
    _telegram_filing_label, _telegram_link_title_facts, _telegram_material_update_extra,
    render_html, render_json, render_markdown, render_telegram,
)
from newsclipper.taxonomy import EVENT_MNA, EVENT_STARTUP_FUNDING
from tests.test_aug05_editorial_redesign import _add_independent_coverage, _classified, _clusters, _manual


class September14CompactCardsTest(unittest.TestCase):
    def item(self, title, *, snippet=None, event_type=EVENT_MNA):
        item = _manual(title, index=1, event_type=event_type)
        if snippet is not None:
            item.item.raw_snippet = snippet
            item.item.metadata["event_evidence_snippet"] = snippet
        item.sector = "금융/핀테크"
        item.control_effect = "control_transfer"
        return item

    def briefing(self, item, *, corroborated=False):
        clusters = _clusters([item])
        if corroborated:
            _add_independent_coverage(clusters[0])
        event_id = history_event_id(clusters[0])
        return Briefing(
            datetime.now(timezone.utc), list(clusters[0].items), [item], delivery_clusters=clusters,
            display_event_ids=[event_id], event_statuses={event_id: "new"},
            event_fact_deltas={event_id: ["party:새로추출된회사", "deal-field:target:opaque"]},
        )

    def test_bold_title_is_once_without_highlights_or_internal_metadata(self):
        item = self.item("기업1, 미래테크 공개매수 추진")
        briefing = self.briefing(item)
        telegram = render_telegram(briefing)
        self.assertEqual(telegram.count(item.item.title), 1)
        self.assertIn(f'<b>{item.item.title}</b>', telegram)
        self.assertIn(f'<a href="{item.item.url}">원문 열기 ↗</a>', telegram)
        for text in (telegram, render_markdown(briefing), render_html(briefing)):
            self.assertNotIn(CORE_SECTION_TITLE, text)
        self.assertNotIn("금융/핀테크", telegram)
        self.assertNotIn("경영권 거래", telegram)
        self.assertNotIn("달라진 점", telegram)
        self.assertNotIn("거래상대방 변경", telegram)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["top_items"], [])
        self.assertFalse(payload["delivery_cards"][0]["is_top"])

    def test_explicit_missing_amount_gets_one_line_and_receipt_fact(self):
        item = _classified("한화, 미래테크 인수 계약 체결", index=1, snippet="매각가 115억원에 합의했다.")
        item.sector = "금융/핀테크"
        item.control_effect = "control_transfer"
        briefing = self.briefing(item)
        telegram = render_telegram(briefing)
        self.assertIn("- 거래액 115억 원", telegram)
        self.assertNotIn("- 계약 체결", telegram)
        self.assertNotIn("10억", telegram)
        facts = next(iter(briefing.delivered_event_facts.values()))
        self.assertIn("price:115억원", facts)
        self.assertNotIn("price:10억원", facts)
        self.assertNotIn("control:control_transfer", facts)
        self.assertEqual(json.loads(render_json(briefing))["delivery_cards"][0]["display_metadata"], ["거래액 115억 원"])

    def test_headline_amount_and_round_are_not_repeated(self):
        item = self.item("기업1, 시리즈 A 100억원 투자 유치", event_type=EVENT_STARTUP_FUNDING)
        text = "\n".join(_telegram_item_lines(item, 1, True))
        self.assertNotIn("\n- ", text)
        self.assertIn("100억원", text)

    def test_unqualified_override_is_not_displayed_or_recorded(self):
        item = self.item("기업1, 미래테크 매각 추진")
        text = "\n".join(_telegram_item_lines(item, 1, True, amount_override="2,000억 원"))
        self.assertNotIn("2,000억", text)
        self.assertFalse(any(fact.startswith("price:") for fact in _telegram_visible_item_facts(item)))

    def test_supported_missing_round_is_useful_but_inferred_stage_is_not(self):
        item = self.item("기업1, 투자 유치", snippet="기업1은 시리즈 A 투자를 유치했다.", event_type=EVENT_STARTUP_FUNDING)
        text = "\n".join(_telegram_item_lines(item, 1, True, stage_label_override="시리즈 A"))
        self.assertIn("- 시리즈 A", text)
        item.item.raw_snippet = "기업1은 투자자와 논의하고 있다."
        item.item.metadata["event_evidence_snippet"] = item.item.raw_snippet
        item.tags = []
        text = "\n".join(_telegram_item_lines(item, 1, True, stage_label_override="계약 체결"))
        self.assertNotIn("계약 체결", text)

    def test_hash_and_party_additions_are_never_changed_values(self):
        item = self.item("기업1 - [기재정정]타법인주식및출자증권취득결정")
        item.item.origin = "dart"
        item.item.metadata["transaction_parties"] = ["기업1", "다른회사"]
        text = "\n".join(_telegram_item_lines(item, 1, True, history_status="updated", material_fact_delta={"party:다른회사", "deal-field:transaction-value:opaque"}))
        self.assertNotIn("변경:", text)
        self.assertNotIn("달라진 점", text)
        self.assertFalse(any(fact.startswith(("deal-field:", "party:다른회사")) for fact in _telegram_visible_item_facts(item)))

    def test_withdrawal_in_supporting_filing_survives_compact_link(self):
        primary = self.item("기업1, 미래테크 인수 추진")
        filing = self.item("기업1 - [기재정정]타법인주식및출자증권취득결정 (철회)")
        filing.item.origin = "dart"
        filing.item.url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260914000001"
        filing.item.metadata["transaction_parties"] = ["기업1", "미래테크"]
        filing.deal_status = "failed"
        label = _telegram_filing_label(filing)
        self.assertIn("철회", label)
        self.assertIn("status:failed", _telegram_link_title_facts(filing))
        self.assertIs(_telegram_material_update_extra(primary, [filing], {"status:failed"}), filing)

    def test_explicit_control_in_title_is_recorded_without_an_extra_label(self):
        item = self.item("기업1, 미래테크 경영권 인수 계약 체결")
        facts = _telegram_visible_item_facts(item)
        self.assertIn("control:control_transfer", facts)
        text = "\n".join(_telegram_item_lines(item, 1, True))
        self.assertNotIn("\n- 경영권", text)

    def test_printed_dart_amount_records_only_matching_structured_value(self):
        from tests.test_aug11_status_edges import _dart_merger

        item = _dart_merger(custom_field=False)
        item.item.raw_snippet = "거래금액 1,000억원"
        facts = _telegram_visible_item_facts(item)
        value_fact = next(fact for fact in material_event_facts([item]) if fact.startswith("deal-field:transaction-value:"))
        self.assertIn(value_fact, facts)
        text = "\n".join(_telegram_item_lines(item, 1, True))
        self.assertIn("거래액 1,000억 원", text)
        item.item.metadata["transaction_value"] = "200000000000"
        self.assertFalse(any(fact.startswith("deal-field:transaction-value:") for fact in _telegram_visible_item_facts(item)))

    def test_balance_payment_narrative_does_not_repeat_delay_label(self):
        item = _classified(
            "디에스케이 인수 잔금 1년째 못 모아... 윤진파트너스, 계약금 157억 몰취 우려",
            index=81,
            snippet="윤진파트너스의 디에스케이 인수 거래 일정이 연기됐다.",
        )
        briefing = self.briefing(item)
        self.assertIn("status:process-delayed", material_event_facts([item]))
        text = render_telegram(briefing)
        self.assertIn("잔금 1년째 못 모아", text)
        self.assertNotIn("- 거래 일정 연기", text)
        self.assertNotIn("status:process-delayed", next(iter(briefing.delivered_event_facts.values())))
        self.assertEqual(json.loads(render_json(briefing))["delivery_cards"][0]["display_metadata"], [])

    def test_acquisition_agreement_title_is_not_relabelled_signed(self):
        item = _classified(
            "로켓랩, 이리듐 80억달러 인수 합의…9월 24일 표결",
            index=82,
            snippet="로켓랩은 이리듐 인수 계약을 체결했다.",
        )
        # A pure overseas deal needs a second publisher to be published.
        briefing = self.briefing(item, corroborated=True)
        self.assertIn("status:contract", material_event_facts([item]))
        text = render_telegram(briefing)
        self.assertIn("인수 합의", text)
        self.assertNotIn("- 계약 체결", text)
        self.assertNotIn("status:contract", next(iter(briefing.delivered_event_facts.values())))
        self.assertEqual(json.loads(render_json(briefing))["delivery_cards"][0]["display_metadata"], [])

    def test_signed_contract_adds_information_to_reapplication_title(self):
        item = _classified(
            "라포랩스, SK스토아 인수 재신청…자금 전액 자기자본",
            index=83,
            snippet="라포랩스는 SK스토아 인수 계약을 재체결했다.",
        )
        briefing = self.briefing(item)
        text = render_telegram(briefing)
        self.assertIn("- 계약 체결", text)
        self.assertIn("status:contract", next(iter(briefing.delivered_event_facts.values())))
        self.assertEqual(json.loads(render_json(briefing))["delivery_cards"][0]["display_metadata"], ["계약 체결"])


if __name__ == "__main__":
    unittest.main()
