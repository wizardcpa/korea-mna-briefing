from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.delivery_receipt import write_telegram_delivery_receipt
from newsclipper.event_history import evaluate_event_history, history_event_id, record_sent_events, load_event_ledger
from newsclipper.issues import IssueCluster, canonical_company_name
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import (
    AcquisitionPresentationBundle, _holding_filing_evidence, _presentation_groups,
    render_json, render_telegram,
)
from newsclipper.senders.telegram import prepare_telegram_messages
from tests.test_nov11_editorial import AS_OF, saved_items, briefing_for


def holding_case():
    fixture = Path(__file__).parent / "fixtures" / "nov11_holding_filing_raw.json"
    rows = json.loads(fixture.read_text(encoding="utf-8-sig"))["items"]
    items = []
    for row in rows:
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        items.append(classify_item(NewsItem(**row), load_queries()))
    parent_item = next(item for item in saved_items() if "104394" in item.item.url)
    investor = next(item for item in saved_items() if "2026111013293735763" in item.item.url)
    # These news URLs belong to the archived final Canopius event. Preserve
    # that already-established cluster boundary when testing display links.
    parent = IssueCluster("parent", parent_item, [parent_item, *[item for item in items if item.item.origin != "dart"]])
    filing_item = next(item for item in items if item.item.origin == "dart")
    filing = IssueCluster("filing", filing_item, [filing_item])
    return parent, IssueCluster("investor", investor, [investor]), filing


class November11HoldingFilingTest(unittest.TestCase):
    def test_exact_raw_relation_issuer_shares_and_date_attach_filing_without_merging_ids(self):
        parent, investor, filing = holding_case()
        before = [history_event_id(cluster) for cluster in (parent, investor, filing)]
        evidence = _holding_filing_evidence(parent, filing)
        self.assertEqual(evidence["share_count"], 405316526)
        self.assertEqual(evidence["closing_date"], "2027-03-31")
        for key in ("relation_sources", "issuer_sources", "share_sources", "date_sources"):
            self.assertTrue(evidence[key])
        groups = _presentation_groups([parent, investor, filing])
        self.assertEqual(len(groups), 1)
        self.assertIsInstance(groups[0], AcquisitionPresentationBundle)
        self.assertEqual(len(groups[0].clusters), 3)
        self.assertEqual(before, [history_event_id(cluster) for cluster in (parent, investor, filing)])
        self.assertNotEqual(canonical_company_name(evidence["holding_company"]), canonical_company_name("캐노피우스"))
        briefing = briefing_for([parent, investor, filing])
        text = render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["delivery_card_count"], 1)
        self.assertEqual(payload["delivery_event_count"], 3)
        self.assertEqual(set(payload["delivery_cards"][0]["event_ids"]), set(before))
        self.assertEqual(text.count("20261110800003"), 1)
        self.assertNotIn("[주요 공시]", text)
        self.assertIn("포튜나 탑코 유한회사 주식 취득 · 캐노피우스 지주회사", text)
        self.assertIn("공동투자:", text)
        self.assertNotIn("2,264", text)
        self.assertNotIn("2조2647", text)
        self.assertNotIn("거래 종결\n", text)
        self.assertEqual(briefing.delivered_event_facts[before[2]], ["filing:share-acquisition"])
        with tempfile.TemporaryDirectory() as directory:
            messages = prepare_telegram_messages(text)
            receipt = write_telegram_delivery_receipt(
                Path(directory) / "receipt.json", source_text=text, sent_messages=messages,
                responses=[{"ok": True} for _ in messages], briefing_date="2026-11-11", generated_at=AS_OF,
                event_ids=briefing.display_event_ids, delivered_event_facts=briefing.delivered_event_facts,
            )
            self.assertEqual(receipt["briefing"]["card_count"], 1)
            self.assertEqual(receipt["briefing"]["event_count"], 3)
            self.assertEqual(receipt["briefing"]["event_ids"], before)
            self.assertEqual(receipt["source_message"]["sha256"], hashlib.sha256(text.encode()).hexdigest())
            ledger = Path(directory) / "events.json"
            record_sent_events(briefing, ledger, recorded_at=AS_OF)
            self.assertEqual(load_event_ledger(ledger)["events"][before[2]]["facts"], ["filing:share-acquisition"])
            deltas = {}
            display, statuses, facts = evaluate_event_history(
                briefing.items, ledger, as_of=AS_OF + timedelta(minutes=1), clusters=briefing.delivery_clusters,
                fact_deltas=deltas,
            )
            repeated = Briefing(AS_OF + timedelta(minutes=1), briefing.items, [], delivery_clusters=briefing.delivery_clusters,
                display_event_ids=display, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            self.assertNotIn("20261110800003", render_telegram(repeated))

    def test_shared_issuer_different_holding_target_does_not_attach(self):
        parent, _investor, filing = holding_case()
        filing.representative.item.metadata["transaction_material_fields"]["target"] = "다른 탑코 유한회사(Other Topco Limited)"
        self.assertEqual(_holding_filing_evidence(parent, filing), {})

    def test_correction_or_withdrawal_is_not_hidden_as_routine_support(self):
        for marker in ("[기재정정]", "[취득 철회]"):
            with self.subTest(marker=marker):
                parent, _investor, filing = holding_case()
                filing.representative.item.title = marker + filing.representative.item.title
                self.assertEqual(_holding_filing_evidence(parent, filing), {})

    def test_conflicting_share_count_or_closing_date_does_not_attach(self):
        for field, value in (("share_count", "405,316,525"), ("closing_date", "2027-04-01")):
            with self.subTest(field=field):
                parent, _investor, filing = holding_case()
                filing.representative.item.metadata["transaction_material_fields"][field] = value
                self.assertEqual(_holding_filing_evidence(parent, filing), {})

    def test_missing_each_mandatory_proof_keeps_separate_filing_card(self):
        for url_fragment in ("BZYTN", "67402", "2026111000117"):
            with self.subTest(missing=url_fragment):
                parent, investor, filing = holding_case()
                parent.items[:] = [item for item in parent.items if url_fragment not in item.item.url]
                self.assertEqual(_holding_filing_evidence(parent, filing), {})
                self.assertEqual(len(_presentation_groups([parent, investor, filing])), 2)

    def test_wrong_issuer_stale_article_and_ambiguous_filings_do_not_attach(self):
        parent, _investor, filing = holding_case()
        filing.representative.item.title = "다른보험 - 타법인주식및출자증권취득결정"
        self.assertEqual(_holding_filing_evidence(parent, filing), {})
        parent, investor, filing = holding_case()
        for item in parent.items:
            item.item.published_at -= timedelta(days=10)
        self.assertEqual(_holding_filing_evidence(parent, filing), {})
        parent, investor, filing = holding_case()
        ambiguous = copy.deepcopy(filing)
        ambiguous.representative.item.url += "&separate=1"
        self.assertEqual(len(_presentation_groups([parent, investor, filing, ambiguous])), 3)

    def test_historical_relationship_adviser_role_and_conflicting_news_shares_do_not_attach(self):
        parent, _investor, filing = holding_case()
        for item in parent.items:
            if "BZYTN" in item.item.url:
                item.item.raw_snippet = item.item.raw_snippet.replace("10일 삼성화재는", "지난해 삼성화재는")
            if "2026111016033543296" in item.item.url:
                item.item.raw_snippet = "지난해 " + item.item.raw_snippet
        self.assertEqual(_holding_filing_evidence(parent, filing), {})
        parent, _investor, filing = holding_case()
        issuer_article = next(item for item in parent.items if "2026111000117" in item.item.url)
        issuer_article.item.raw_snippet = "삼성화재해상보험은 캐노피우스 인수 자문만 맡았다."
        self.assertEqual(_holding_filing_evidence(parent, filing), {})
        parent, _investor, filing = holding_case()
        conflicting = copy.deepcopy(next(item for item in parent.items if "BZYTN" in item.item.url))
        conflicting.item.raw_snippet = conflicting.item.raw_snippet.replace("4억531만6526", "4억531만6525")
        parent.items.append(conflicting)
        self.assertEqual(_holding_filing_evidence(parent, filing), {})

    def test_partial_selection_never_imports_unselected_parent_or_filing(self):
        parent, investor, filing = holding_case()
        groups = _presentation_groups([parent, investor])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].holding_filings, [])
        self.assertEqual(len(_presentation_groups([investor, filing])), 2)
        self.assertIs(_presentation_groups([filing])[0], filing)


if __name__ == "__main__":
    unittest.main()
