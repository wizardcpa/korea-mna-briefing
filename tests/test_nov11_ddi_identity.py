"""Whole retained Nov. 10 tender cohort, including formerly separate cards."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import current_subsidiary_tender_evidence
from newsclipper.config import load_queries
from newsclipper.entity_identity import EntityRegistry, bilingual_legal_name
from newsclipper.event_history import evaluate_event_history, history_event_id, record_sent_events
from newsclipper.issues import cluster_items, entity_identity_context, canonical_company_name
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json, render_telegram
from tests.test_nov11_editorial import briefing_for


NOW = datetime.fromisoformat("2026-11-11T08:12:00+09:00")
EVENT = "event:deal:더블다운인터액티브|더블유게임즈|acquisition"
LEGAL_TARGET = "더블다운인터액티브(DoubleDown Interactive Co., Ltd.)"


class November11DdiIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        rows = json.loads((Path(__file__).parent / "fixtures/nov11_ddi_all_observations.json").read_text(encoding="utf-8"))["items"]
        raw = []
        for row in rows:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        cls.current = [classify_item(row, cls.queries) for row in canonical if row.published_at.date().isoformat() == "2026-11-10"]
        cls.old = [classify_item(row, cls.queries) for row in canonical if row.published_at.date().isoformat() != "2026-11-10"]

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://synthetic.test/" + hashlib.sha256((title + snippet).encode()).hexdigest()[:16],
            "synthetic", NOW, snippet, "news_search"), self.queries)

    def test_all_raw_current_news_and_filing_share_one_event_in_either_order(self):
        self.assertEqual(len(self.current), 10)
        self.assertEqual(sum(row.item.origin != "dart" for row in self.current), 9)
        sources = {row.item.source for row in self.current}
        self.assertTrue({"view.asiae.co.kr", "cstimes.com", "newsis.com", "widedaily.com"}.issubset(sources))
        for original in (self.current, self.current[::-1]):
            rows = copy.deepcopy(original)
            for row in rows:
                if row.item.origin == "dart":
                    continue
                proof = current_subsidiary_tender_evidence(row.item.title, row.item.raw_snippet)
                self.assertEqual((proof["buyer"], proof["target"]), ("더블유게임즈", "더블다운인터액티브"))
                self.assertEqual(row.item.metadata["transaction_party_roles"], {"buyer": ["더블유게임즈"], "target": ["더블다운인터액티브"]})
            clusters = run_daily_preflight(rows).clusters
            self.assertEqual([(history_event_id(c), len(c.items)) for c in clusters], [(EVENT, 10)])
            self.assertNotIn("완전", {str(p) for row in rows for p in row.item.metadata.get("companies", [])})

    def test_actual_short_name_uses_its_own_story_and_old_commentary_is_not_current_offer(self):
        self.assertEqual(len(self.old), 1)
        self.assertEqual(self.old[0].item.published_at.date().isoformat(), "2026-10-12")
        self.assertEqual(current_subsidiary_tender_evidence(self.old[0].item.title, self.old[0].item.raw_snippet), {})
        for row in self.current:
            if "thepowernews" in row.item.url or "widedaily" in row.item.url:
                proof = current_subsidiary_tender_evidence(row.item.title, row.item.raw_snippet)
                self.assertEqual(proof["headline_target"], "더블다운")
                self.assertEqual(proof["target"], "더블다운인터액티브")
        # No persistent prefix alias is installed for later, unrelated deals.
        self.assertNotEqual(canonical_company_name("더블다운"), canonical_company_name("더블다운인터액티브"))

    def test_bilingual_legal_target_is_source_scoped_and_conflicting_scope_fails_closed(self):
        registry = EntityRegistry({}).with_bilingual_legal_names([LEGAL_TARGET])
        self.assertEqual(registry.canonical_name(LEGAL_TARGET), "더블다운인터액티브")
        self.assertEqual(registry.canonical_name("DoubleDown Interactive Co., Ltd."), "더블다운인터액티브")
        self.assertIsNone(EntityRegistry({}).resolve(LEGAL_TARGET))
        for raw in ("더블다운인터액티브(DoubleDown Interactive Japan Co., Ltd.)",
                    "더블다운인터액티브(DoubleDown Interactive Holdings Co., Ltd.)",
                    "더블다운인터액티브(다른회사)"):
            self.assertIsNone(bilingual_legal_name(raw), raw)
        conflict = EntityRegistry({}).with_bilingual_legal_names([LEGAL_TARGET, "더블다운인터액티브(Other Entity Co., Ltd.)"])
        self.assertIsNone(conflict.resolve(LEGAL_TARGET))
        filing = copy.deepcopy(next(row for row in self.current if row.item.origin == "dart"))
        for mode in ("unverified", "wrong-role", "news-metadata"):
            row = copy.deepcopy(filing)
            if mode == "unverified":
                row.item.metadata["dart_detail_status"] = "failed"
            elif mode == "wrong-role":
                row.item.metadata["transaction_party_roles"]["target"] = ["다른회사"]
            else:
                row.item.origin = "news_search"
            with entity_identity_context([row], inherit_active=False):
                self.assertNotEqual(canonical_company_name(LEGAL_TARGET), "더블다운인터액티브", mode)

    def test_anonymous_or_differently_scoped_subsidiary_does_not_borrow_another_target(self):
        title = "한빛게임즈, 美 자회사 완전 인수 추진"
        for snippet in ("다른게임즈가 자회사 새빛게임의 잔여 지분을 공개매수한다.",
                        "한빛게임즈는 지난해 자회사 새빛게임의 잔여 지분을 공개매수했다.", "잔여 지분을 모두 공개매수한다."):
            self.assertEqual(current_subsidiary_tender_evidence(title, snippet), {})
        conflict = "한빛게임즈, 美 자회사 새빛게임 잔여 지분 공개매수"
        body = "한빛게임즈가 일본 자회사 새빛게임재팬의 잔여 지분을 공개매수한다."
        self.assertEqual(current_subsidiary_tender_evidence(conflict, body), {})
        different = "한빛게임즈가 자회사 누리게임의 잔여 지분을 공개매수한다."
        self.assertEqual(current_subsidiary_tender_evidence(conflict, different), {})

    def test_different_buyers_and_targets_remain_separate_current_offers(self):
        rows = [self.article("한빛게임즈, 자회사 새빛게임 잔여 지분 공개매수"),
                self.article("한빛게임즈, 자회사 누리게임 잔여 지분 공개매수"),
                self.article("다른게임즈, 자회사 새빛게임 잔여 지분 공개매수")]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 3)
        self.assertEqual(len({history_event_id(c) for c in clusters}), 3)

    def test_one_visible_card_and_same_input_history_does_not_resend(self):
        # Rendering identity test; publication amount/geo gates are tested by
        # their owning modules and the final whole-input replay.
        clusters = run_daily_preflight(copy.deepcopy(self.current)).clusters
        briefing = briefing_for(clusters)
        render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        self.assertEqual(payload["delivery_card_count"], 1)
        self.assertEqual(payload["delivery_event_count"], 1)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(briefing, ledger, recorded_at=NOW)
            before = ledger.read_bytes()
            delta = {}
            displayed, statuses, facts = evaluate_event_history(briefing.items, ledger, as_of=NOW + timedelta(minutes=1), clusters=clusters, fact_deltas=delta)
            repeated = Briefing(NOW + timedelta(minutes=1), briefing.items, [], delivery_clusters=clusters,
                display_event_ids=displayed, event_statuses=statuses, event_facts=facts, event_fact_deltas=delta)
            # Hidden structured fields may enter the internal review delta;
            # they cannot become a card without a visible material update.
            self.assertIn("오늘 신규·중요 업데이트 없음", render_telegram(repeated))
            self.assertEqual(json.loads(render_json(repeated))["delivery_card_count"], 0)
            self.assertEqual(ledger.read_bytes(), before)
            sent = json.loads(before)["events"][EVENT]["facts"]
            self.assertFalse(any(fact.startswith("deal-field:") for fact in sent))


if __name__ == "__main__":
    unittest.main()
