"""A delivered bid schedule must not hide the later receipt of actual bids."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _has_closed_preliminary_bid, _material_additions,
    _reconcile_current_event_facts, evaluate_event_history,
    history_event_id, material_event_facts, record_sent_events,
)
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    _telegram_material_update_extra, render_telegram,
    select_telegram_delivery_event_ids,
)


NOW = datetime.fromisoformat("2026-10-20T08:10:00+09:00")
EVENT = "event:ownership-transfer:버거킹"
CLOSED = "status:preliminary-bid-closed"


class October20BidClosureHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.fixture = json.loads((Path(__file__).parent / "fixtures/oct20_burgerking_bid_raw.json").read_text(encoding="utf-8"))
        raw = []
        for row in deepcopy(cls.fixture["items"]):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        cls.classified = [classify_item(item, cls.queries) for item in canonical]

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://new-outlet.test/deal/1", "new-outlet.test",
                                     NOW, snippet, "naver_news"), self.queries)

    def test_actual_sent_receipts_only_established_schedule_and_interested_bidder(self):
        schedule, bidder = self.fixture["receipts"]
        self.assertIn("10월 중순 예비입찰", schedule["visible_card"])
        self.assertIn("status:preliminary-bid", schedule["delivered_event_facts"])
        self.assertIn("메가커피, 버거킹 인수 검토", bidder["visible_card"])
        self.assertEqual(bidder["delivered_event_facts"], ["party:메가커피"])
        self.assertNotIn(CLOSED, self.fixture["prior_events"][EVENT]["facts"])
        self.assertEqual(len(self.fixture["items"]), 9)
        self.assertEqual(len(self.classified), 2)

    def test_completed_named_bidding_generalizes_without_promoting_schedules_or_retrospectives(self):
        for title in (
            "버거킹 예비입찰 마감, 국내외 원매자 복수 참여",
            "푸른테크 예비입찰 접수 마감…복수 원매자 참여",
            "푸른테크 예비입찰이 마감됐다",
            "푸른테크 예비입찰 종료, 실사 착수",
        ):
            with self.subTest(title=title):
                self.assertTrue(_has_closed_preliminary_bid(title, published_at=NOW))
        for title in (
            "예비입찰 마감", "기업 예비입찰 마감", "기업 예비입찰 마감 세미나",
            "푸른테크 예비입찰 마감 예정", "푸른테크 예비입찰 마감 계획",
            "푸른테크 예비입찰 마감 앞두고", "푸른테크 예비입찰 마감 후 실사 예정",
            "푸른테크 예비입찰 마감까지 사흘", "푸른테크 내일 예비입찰 마감",
            "푸른테크 오는 21일 예비입찰 마감", "푸른테크 21일 예비입찰 마감",
            "푸른테크 예비입찰 마감 연기", "푸른테크 예비입찰 마감 취소",
            "푸른테크 예비입찰 마감 실패", "푸른테크 예비입찰 마감 못 했다",
            "푸른테크 예비입찰 마감하지 않았다", "푸른테크 예비입찰 마감 사실무근",
            "푸른테크 예비입찰 마감?", "푸른테크 예비입찰 마감…실은 연기",
            "지난해 푸른테크 예비입찰 마감", "푸른테크 2025년 예비입찰 마감",
            "푸른테크 예비입찰 마감 1주년 기념", "푸른테크 예비입찰 마감 사례 세미나",
            "한빛산업 계약 체결…푸른테크 예비입찰 마감",
        ):
            with self.subTest(title=title):
                self.assertFalse(_has_closed_preliminary_bid(title, published_at=NOW))

    def test_snippet_alone_does_not_promote_old_bidding_into_current_progress(self):
        row = self.article("푸른테크 매각 검토", "지난해 푸른테크 예비입찰 마감, 원매자 세 곳이 참여했다.")
        self.assertNotIn(CLOSED, material_event_facts([row]))

    def test_bidding_closure_is_between_schedule_and_later_milestones(self):
        self.assertEqual(_material_additions({CLOSED}, {"status:preliminary-bid"}), {CLOSED})
        for later in ("status:due-diligence", "status:binding-bid", "status:preferred-bidder", "status:contract", "status:completed"):
            self.assertEqual(_material_additions({CLOSED}, {later}), set(), later)
            self.assertIn(later, _material_additions({later}, {CLOSED}), later)
        for state in ("completed", "failed"):
            facts = _reconcile_current_event_facts({CLOSED, "status:preliminary-bid", "status:" + state}, current_state=state)
            self.assertNotIn(CLOSED, facts)
            self.assertIn("status:" + state, facts)

    def test_later_contract_does_not_label_past_bidding_as_important_followup(self):
        primary = self.article("푸른테크, 한빛산업과 인수 계약 체결")
        previous = self.article("푸른테크 예비입찰 마감, 국내외 원매자 복수 참여")
        self.assertIsNone(_telegram_material_update_extra(primary, [previous], {CLOSED},
            primary_visible_facts={"status:contract"}))

    def test_actual_raw_history_render_record_and_new_url_repeat(self):
        rows = deepcopy(self.classified)
        self.assertTrue(all(is_relevant(row.item, row) for row in rows))
        preflight = run_daily_preflight(rows)
        self.assertEqual(len(preflight.clusters), 1, preflight.diagnostics)
        self.assertEqual(history_event_id(preflight.clusters[0]), EVENT)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": self.fixture["prior_events"]}, ensure_ascii=False), encoding="utf-8")
            before = ledger.read_bytes()
            deltas = {}
            display, statuses, facts = evaluate_event_history(preflight.items, ledger, as_of=NOW,
                clusters=preflight.clusters, fact_deltas=deltas, receipt_dir=Path(directory) / "none")
            self.assertEqual(ledger.read_bytes(), before)
            self.assertEqual(display, [EVENT])
            self.assertEqual(statuses[EVENT], "updated")
            self.assertEqual(set(deltas[EVENT]), {CLOSED})
            self.assertNotIn("party:버거킹예비입찰마감", facts[EVENT])
            self.assertNotIn("status:contract", facts[EVENT])
            self.assertNotIn("status:completed", facts[EVENT])
            gate = run_pre_send_quality_gate(preflight.clusters, selected_event_ids=display,
                event_facts=facts, as_of=NOW)
            self.assertEqual(gate.public_event_ids, [EVENT])
            selected = select_telegram_delivery_event_ids(preflight.clusters, display_event_ids=gate.public_event_ids,
                event_statuses=statuses, event_fact_deltas=deltas)
            self.assertEqual(selected, [EVENT])
            briefing = Briefing(NOW, preflight.items, [], delivery_clusters=preflight.clusters,
                display_event_ids=selected, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            text = render_telegram(briefing)
            self.assertIn("버거킹 예비입찰 마감", text)
            self.assertIn("한국 연계 M&amp;A", text)
            self.assertIn(CLOSED, briefing.delivered_event_facts[EVENT])
            record_sent_events(briefing, ledger, recorded_at=NOW)
            recorded = json.loads(ledger.read_text(encoding="utf-8"))["events"][EVENT]
            self.assertIn(CLOSED, recorded["facts"])
            # Preserve the current statement, changing only publisher/time.
            following = deepcopy(preflight)
            for index, row in enumerate(following.items):
                row.item.url = f"https://another-outlet.test/reprint/{index}"
                row.item.published_at = NOW + timedelta(days=1)
                for key in ("canonical_article_url", "canonical_source_urls", "naver_link"):
                    row.item.metadata.pop(key, None)
            repeated, repeated_status, _ = evaluate_event_history(following.items, ledger,
                as_of=NOW + timedelta(days=1), clusters=following.clusters,
                receipt_dir=Path(directory) / "none")
            self.assertEqual(repeated, [])
            self.assertEqual(repeated_status[EVENT], "unchanged")


if __name__ == "__main__":
    unittest.main()
