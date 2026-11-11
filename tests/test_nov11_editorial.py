from __future__ import annotations

import copy
import hashlib
import html
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.delivery_receipt import rendered_telegram_card_count, write_telegram_delivery_receipt
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts, record_sent_events, load_event_ledger
from newsclipper.issues import IssueCluster
from newsclipper.item_quality import is_photo_caption
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import coalesce_history_event_clusters
from newsclipper.senders.telegram import prepare_telegram_messages
from newsclipper.renderers import (
    FilingPresentationBundle, AcquisitionPresentationBundle, _presentation_groups,
    _filing_presentation_groups, _cluster_primary_item,
    _select_related_news_links, render_json, render_telegram, render_html, render_markdown,
)


AS_OF = datetime(2026, 11, 11, 8, 12, tzinfo=timezone(timedelta(hours=9)))


def saved_items():
    payload = json.loads((Path(__file__).parent / "fixtures" / "nov11_editorial_raw.json").read_text(encoding="utf-8-sig"))
    result = []
    for row in payload["items"]:
        row = copy.deepcopy(row)
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        result.append(classify_item(NewsItem(**row), load_queries()))
    return result


def briefing_for(clusters):
    ids = [history_event_id(cluster) for cluster in clusters]
    return Briefing(AS_OF, [item for cluster in clusters for item in cluster.items], [],
        delivery_clusters=clusters, display_event_ids=ids,
        event_statuses={event_id: "new" for event_id in ids},
        event_facts={history_event_id(cluster): sorted(material_event_facts(cluster)) for cluster in clusters})


class November11EditorialTest(unittest.TestCase):
    def test_saved_photo_captions_yield_to_available_text_and_diverse_extra(self):
        items = [item for item in saved_items() if "yna.co.kr" in item.item.url]
        captions = [item for item in items if is_photo_caption(item)]
        body = next(item for item in items if "/AKR" in item.item.url)
        self.assertEqual(len(captions), 2)
        self.assertTrue(all("사진은 이날" in item.item.raw_snippet for item in captions))
        cluster = IssueCluster("test", captions[0], items)
        self.assertIs(_cluster_primary_item(cluster), body)
        other = copy.deepcopy(body)
        other.item.url = "https://other.test/article"
        other.item.source = "other.test"
        self.assertEqual(_select_related_news_links(body, [*captions, other], 1), [other])
        self.assertEqual(_select_related_news_links(body, captions, 1), [])
        single = IssueCluster("single", captions[0], [captions[0]])
        self.assertIs(_cluster_primary_item(single), captions[0])

    def test_photo_credit_in_body_does_not_turn_real_article_into_caption(self):
        item = next(item for item in saved_items() if "/AKR" in item.item.url)
        item.item.raw_snippet += " 사진은 이날 본사. 사진 제공=네이버."
        self.assertFalse(is_photo_caption(item))

    def test_saved_diligence_completion_is_visible_without_acquisition_completion(self):
        item = next(item for item in saved_items() if "20000345449" in item.item.url)
        cluster = IssueCluster("hanwha", item, [item])
        briefing = briefing_for([cluster])
        text = render_telegram(briefing)
        self.assertIn("실사 완료", text)
        facts = briefing.delivered_event_facts[history_event_id(cluster)]
        self.assertIn("status:due-diligence-completed", facts)
        self.assertNotIn("status:completed", facts)
        self.assertNotIn("거래 종결", text)

    def mergers(self):
        return coalesce_history_event_clusters([item for item in saved_items() if item.item.origin == "dart"])

    def test_saved_three_legal_mergers_display_one_package_and_keep_three_receipts(self):
        clusters = self.mergers()
        self.assertEqual(len(clusters), 3)
        original_ids = {history_event_id(cluster) for cluster in clusters}
        groups = _filing_presentation_groups(clusters)
        self.assertEqual(len(groups), 1)
        self.assertIsInstance(groups[0], FilingPresentationBundle)
        briefing = briefing_for(clusters)
        text = render_telegram(briefing)
        self.assertIn("디아이건설, 계열 3사 합병 결정", text)
        self.assertNotIn("2. <b>", text)
        self.assertIn("2026-12-13", text)
        for receipt in ("20261110000429", "20261110000427", "20261110000423", "20261110000426"):
            self.assertEqual(text.count(receipt), 1)
        self.assertEqual(set(briefing.delivered_event_facts), original_ids)
        self.assertEqual(set(briefing.display_event_ids), original_ids)
        for facts in briefing.delivered_event_facts.values():
            self.assertFalse(any(fact.startswith(("price:", "deal-field:merger-ratio:")) for fact in facts))
            self.assertNotIn("status:completed", facts)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["delivery_card_count"], 1)
        self.assertEqual(payload["delivery_event_count"], 3)
        self.assertEqual(set(payload["delivery_cards"][0]["event_ids"]), original_ids)
        self.assertEqual(len(payload["delivery_cards"][0]["transaction_events"]), 3)
        self.assertEqual(len(payload["events"]), 3)
        for rendered in (render_html(briefing), render_markdown(briefing)):
            self.assertIn("디아이건설, 계열 3사 합병 결정", rendered)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(briefing, ledger, recorded_at=AS_OF)
            stored = load_event_ledger(ledger)["events"]
            for event_id in original_ids:
                self.assertIn(event_id, stored)
                self.assertEqual(set(stored[event_id]["facts"]), set(briefing.delivered_event_facts[event_id]))
            deltas = {}
            display, statuses, facts = evaluate_event_history(
                briefing.items, ledger, as_of=AS_OF + timedelta(minutes=1), clusters=clusters,
                fact_deltas=deltas,
            )
            repeated = Briefing(AS_OF + timedelta(minutes=1), briefing.items, [],
                delivery_clusters=clusters, display_event_ids=display,
                event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            self.assertIn("오늘 신규·중요 업데이트 없음", render_telegram(repeated))
            self.assertEqual(json.loads(render_json(repeated))["delivery_cards"], [])

    def test_same_survivor_without_explicit_parent_package_does_not_bundle(self):
        clusters = self.mergers()
        for cluster in clusters:
            cluster.items[:] = [item for item in cluster.items if "20261110000429" not in item.item.url]
            cluster.representative = cluster.items[0]
        self.assertEqual(len(_filing_presentation_groups(clusters)), 3)

    def test_unparsed_parent_leg_does_not_claim_complete_package(self):
        clusters = self.mergers()
        for cluster in clusters:
            for item in cluster.items:
                if "20261110000429" in item.item.url:
                    item.item.metadata["transaction_material_fields"]["merger_ratio"] += " - 디아이건설 : 추가건설 = 확인 필요"
        self.assertEqual(len(_filing_presentation_groups(clusters)), 3)

    def test_mismatching_effective_date_or_missing_leg_does_not_bundle(self):
        clusters = self.mergers()
        self.assertEqual(len(_filing_presentation_groups(clusters[:2])), 2)
        for cluster in clusters:
            for item in cluster.items:
                if "20261110000423" in item.item.url:
                    item.item.metadata["transaction_material_fields"]["effective_date"] = "2026년 12월 14일"
        self.assertEqual(len(_filing_presentation_groups(clusters)), 3)

    def participation(self):
        return coalesce_history_event_clusters([item for item in saved_items()
            if "104394" in item.item.url or "2026111013293735763" in item.item.url])

    def test_explicit_investor_contribution_is_one_card_with_two_legal_histories(self):
        clusters = self.participation()
        self.assertEqual(len(clusters), 2)
        groups = _presentation_groups(clusters)
        self.assertEqual(len(groups), 1)
        self.assertIsInstance(groups[0], AcquisitionPresentationBundle)
        briefing = briefing_for(clusters)
        text = render_telegram(briefing)
        self.assertNotIn("[지분투자]", text)
        self.assertIn("공동투자:", text)
        self.assertIn("소수지분 투자 참여", text)
        self.assertIn("거래 종결 시 지분 약 7%", text)
        self.assertIn("https://news.mtn.co.kr/article/2026111013293735763", text)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["delivery_card_count"], 1)
        self.assertEqual(payload["delivery_event_count"], 2)
        self.assertEqual(set(payload["delivery_cards"][0]["event_ids"]), set(briefing.display_event_ids))
        investor_id = next(history_event_id(cluster) for cluster in clusters if cluster.representative.event_type == "minority_equity")
        self.assertEqual(briefing.delivered_event_facts[investor_id], ["control:non_control"])
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(briefing, ledger, recorded_at=AS_OF)
            stored = load_event_ledger(ledger)["events"]
            self.assertIn(investor_id, stored)
            self.assertEqual(stored[investor_id]["facts"], ["control:non_control"])
            self.assertNotIn("status:completed", stored[investor_id]["facts"])
            display, _statuses, _facts = evaluate_event_history(
                briefing.items, ledger, as_of=AS_OF + timedelta(minutes=1), clusters=clusters,
            )
            self.assertNotIn(investor_id, display)

    def test_same_target_without_current_lead_buyer_evidence_does_not_bundle(self):
        clusters = self.participation()
        investor = next(cluster for cluster in clusters if cluster.representative.event_type == "minority_equity")
        # Stale metadata may survive reclassification. The renderer must check
        # the actual evidence again instead of linking on common names alone.
        investor.representative.item.raw_snippet = "KIC는 캐노피우스 지분 약 7%를 보유한다. 삼성화재와 협력을 논의했다."
        self.assertEqual(len(_presentation_groups(clusters)), 2)

    def test_wrong_parent_buyer_and_partial_selection_do_not_bundle(self):
        clusters = self.participation()
        self.assertEqual(len(_presentation_groups(clusters[:1])), 1)
        self.assertIsInstance(_presentation_groups(clusters[:1])[0], IssueCluster)
        parent = next(cluster for cluster in clusters if cluster.representative.event_type == "mna")
        parent.representative.item.title = "미래보험, 캐노피우스 경영권 인수 계약"
        self.assertEqual(len(_presentation_groups(clusters)), 2)

    def test_bundle_json_links_and_receipt_counts_match_actual_rendered_payload(self):
        briefing = briefing_for(self.mergers() + self.participation())
        text = render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload['delivery_card_count'], 2)
        self.assertEqual(rendered_telegram_card_count(text), 2)
        self.assertEqual(payload['delivery_event_count'], 5)
        for card in payload['delivery_cards']:
            self.assertIn(html.escape(card['title'], quote=False), text)
            for detail in card['display_metadata']:
                self.assertIn(html.escape(detail, quote=False), text)
            for contribution in card.get('participation', []):
                self.assertIn(html.escape(contribution['label'], quote=False), text)
        shown_urls = {html.unescape(url) for url in re.findall(r'<a href="([^"]+)">', text)}
        audited_urls = {link['url'] for card in payload['delivery_cards'] for link in card['source_links']}
        self.assertTrue(shown_urls.issubset(audited_urls))
        messages = prepare_telegram_messages(text)
        with tempfile.TemporaryDirectory() as directory:
            receipt = write_telegram_delivery_receipt(
                Path(directory) / 'receipt.json', source_text=text, sent_messages=messages,
                responses=[{'ok': True} for _message in messages], briefing_date='2026-11-11',
                generated_at=AS_OF, event_ids=briefing.display_event_ids,
                delivered_event_facts=briefing.delivered_event_facts,
            )
        self.assertEqual(receipt['briefing']['card_count'], 2)
        self.assertEqual(receipt['briefing']['event_count'], 5)
        self.assertEqual(receipt['briefing']['event_ids'], briefing.display_event_ids)
        self.assertEqual(receipt['briefing']['delivered_event_facts'], briefing.delivered_event_facts)
        self.assertEqual(receipt['source_message']['sha256'], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual([row['text'] for row in receipt['delivery']['messages']], messages)
        self.assertEqual([row['sha256'] for row in receipt['delivery']['messages']],
                         [hashlib.sha256(message.encode()).hexdigest() for message in messages])


if __name__ == "__main__":
    unittest.main()
