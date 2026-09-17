"""September 16 source regressions; all ledger writes are temporary."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _material_additions, cluster_event_aliases, evaluate_event_history,
    _has_explicit_transaction_price_revision,
    history_event_id, load_event_ledger, material_event_facts, record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.taxonomy import has_partial_transaction_completion, infer_control_effect

AS_OF = datetime(2026, 9, 16, 8, tzinfo=timezone(timedelta(hours=9)))
FIXTURE = Path(__file__).parent / "fixtures/sep16_history_raw.json"


class September16HistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.raw = json.loads(FIXTURE.read_text(encoding="utf-8"))["items"]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name) / "events.json"

    def article(self, title, snippet="", index=0):
        return classify_item(NewsItem(title, f"https://example.com/sep16/{index}",
            "example.com", AS_OF, snippet, "naver_news"), self.queries)

    def saved(self, url_fragment, snippet_fragment=""):
        row = deepcopy(next(row for row in self.raw if url_fragment in row["url"]
            and snippet_fragment in row["raw_snippet"]))
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        return classify_item(NewsItem(**row), self.queries)

    def seed(self, event_id, facts, observed=None):
        entry = {"facts": facts, "observed_facts": observed or facts,
            "last_seen": (AS_OF - timedelta(days=1)).isoformat(), "facts_schema_version": 4}
        self.ledger.write_text(json.dumps({"version": 1, "events": {event_id: entry}},
            ensure_ascii=False), encoding="utf-8")

    def test_existing_ipo_issuer_receives_visible_roundup_milestone(self):
        roundup = self.saved("1406002")
        row = self.saved("NISX20260915_0003789457")
        issuer_id = history_event_id(cluster_items([row])[0])
        self.seed(issuer_id, [], ["status:ipo-applied"])
        cluster = cluster_items([roundup])[0]
        event_id = history_event_id(cluster)
        facts = material_event_facts(cluster)
        self.assertIn("status:ipo-approved", facts)
        briefing = Briefing(AS_OF, [roundup], [], delivery_clusters=[cluster],
            display_event_ids=[event_id], event_statuses={event_id: "new"},
            event_facts={event_id: sorted(facts)},
            delivered_event_facts={event_id: ["status:ipo-approved"]},
            delivered_event_aliases={event_id: sorted(cluster_event_aliases(cluster))})
        record_sent_events(briefing, self.ledger, recorded_at=AS_OF)
        entries = load_event_ledger(self.ledger)["events"]
        self.assertIn("status:ipo-approved", entries[issuer_id]["facts"])
        display, statuses, _ = evaluate_event_history([row], self.ledger, as_of=AS_OF)
        self.assertEqual(display, [])
        self.assertEqual(statuses[issuer_id], "unchanged")
        listed = self.article("동원파츠, 코스닥 상장 완료…거래 개시", index=1)
        display, statuses, _ = evaluate_event_history([listed], self.ledger, as_of=AS_OF)
        self.assertIn(issuer_id, display)
        self.assertEqual(statuses[issuer_id], "updated")

    def test_hidden_roundup_does_not_promote_issuer_milestone(self):
        roundup = self.saved("1406002")
        issuer_id = "event:capital-market:동원파츠:ipo"
        self.seed(issuer_id, [], ["status:ipo-applied"])
        cluster = cluster_items([roundup])[0]
        event_id = history_event_id(cluster)
        briefing = Briefing(AS_OF, [roundup], [], delivery_clusters=[cluster],
            display_event_ids=[event_id], event_statuses={event_id: "new"},
            event_facts={event_id: ["status:ipo-approved"]},
            delivered_event_facts={event_id: []}, delivered_event_aliases={event_id: []})
        record_sent_events(briefing, self.ledger, recorded_at=AS_OF)
        self.assertEqual(load_event_ledger(self.ledger)["events"][issuer_id]["facts"], [])

    def test_verified_receipt_repairs_comparison_without_mutating_old_ledger(self):
        row = self.saved("NISX20260915_0003789457")
        event_id = history_event_id(cluster_items([row])[0])
        self.seed(event_id, [], ["status:ipo-applied"])
        before = self.ledger.read_bytes()
        receipts = Path(self.temp.name) / "receipts"
        day = receipts / "2026-09-15"
        day.mkdir(parents=True)
        title = self.saved("1406002").item.title
        text = '1. <a href="https://example.com/roundup">' + title + '</a>'
        receipt = {"status": "delivered", "channel": "telegram",
            "sent_at": (AS_OF - timedelta(days=1)).isoformat(),
            "delivery": {"messages": [{"text": text,
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}]}}
        path = day / "verified.json"
        path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
        display, statuses, _ = evaluate_event_history([row], self.ledger, as_of=AS_OF, receipt_dir=receipts)
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertEqual(self.ledger.read_bytes(), before)
        # An observation behind a generic link did not expose an issuer or
        # milestone. A later receipt cannot leak into a historical replay.
        for replacement, sent_at, valid_hash in [
            ('- <a href="https://example.com/roundup">기사 1</a>', AS_OF - timedelta(days=1), True),
            (text, AS_OF + timedelta(seconds=1), True),
            (text, AS_OF - timedelta(days=1), False),
        ]:
            receipt["sent_at"] = sent_at.isoformat()
            receipt["delivery"]["messages"] = [{"text": replacement,
                "sha256": hashlib.sha256(replacement.encode("utf-8")).hexdigest() if valid_hash else "wrong"}]
            path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
            display, _, _ = evaluate_event_history([row], self.ledger, as_of=AS_OF, receipt_dir=receipts)
            self.assertIn(event_id, display)

    def test_actual_september15_receipt_suppresses_repeated_dongwon_approval(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.ledger.write_text(json.dumps({"version": 1, "events": fixture["history_before"]},
            ensure_ascii=False), encoding="utf-8")
        receipts = Path(self.temp.name) / "receipts"
        day = receipts / "2026-09-15"
        day.mkdir(parents=True)
        (day / "34906826810.json").write_text(json.dumps(fixture["delivery_receipt"],
            ensure_ascii=False), encoding="utf-8")
        row = self.saved("NISX20260915_0003789457")
        display, statuses, _ = evaluate_event_history([row], self.ledger,
            as_of=AS_OF, receipt_dir=receipts)
        self.assertEqual(display, [])
        self.assertEqual(statuses["event:capital-market:동원파츠:ipo"], "unchanged")

    def test_seller_name_and_generic_stage_do_not_make_timeworld_an_update(self):
        row = self.saved("747792")
        event_id = history_event_id(cluster_items([row])[0])
        self.seed(event_id, ["status:observed", "status:unconfirmed"])
        facts = material_event_facts([row])
        self.assertNotIn("party:한화갤러리아", facts)
        display, statuses, _ = evaluate_event_history([row], self.ledger, as_of=AS_OF)
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        for title in ["새투자사, 갤러리아타임월드 인수전 참여",
                      "갤러리아타임월드 매각 본계약 체결",
                      "갤러리아타임월드 매각 재추진…입찰 재개"]:
            with self.subTest(title=title):
                new = material_event_facts([self.article(title)])
                self.assertTrue(_material_additions(new, {"status:observed"}), new)

    def test_graphy_partial_completion_preserves_remaining_step(self):
        row = self.saved("05654726645580448", "1차")
        self.assertTrue(has_partial_transaction_completion(row.item))
        self.assertEqual(row.deal_status, "process")
        facts = material_event_facts([row])
        self.assertIn("status:partial-completed", facts)
        self.assertNotIn("status:completed", facts)
        full = self.article("그래피, 레이 잔여 지분 인수 완료…전체 거래 종결",
            row.item.raw_snippet, index=1)
        self.assertFalse(has_partial_transaction_completion(full.item))
        self.assertEqual(full.deal_status, "completed")
        self.assertIn("status:completed", _material_additions(material_event_facts([full]), facts))

    def test_future_tranche_without_completed_step_does_not_invent_completion(self):
        row = self.article("알파, 베타 인수 계약 체결", "알파는 다음 달 1차 거래와 2차 지분 인수를 완료할 예정이다.")
        self.assertFalse(has_partial_transaction_completion(row.item))
        self.assertNotIn("status:partial-completed", material_event_facts([row]))

    def test_explicit_control_outweighs_minority_percentage(self):
        row = self.saved("20260915171533")
        self.assertEqual(row.control_effect, "control_transfer")
        self.assertEqual(row.event_type, "mna")
        for title in ["알파, 베타 지분 39% 인수…경영권 확보 가능성",
                      "알파, 베타 지분 39% 인수…경영권 확보 위한 사전 작업",
                      "알파, 베타 지분 39% 인수…경영권 확보 못했다"]:
            self.assertEqual(infer_control_effect(title), "non_control", title)
        self.assertEqual(infer_control_effect("알파, 베타 지분 39% 인수…최대주주 등극"), "control_transfer")

    def test_pending_negotiations_do_not_become_a_failed_deal(self):
        row = self.saved("20260914500260")
        self.assertEqual(row.stage, "진행 중 딜/매각설")
        self.assertNotEqual(row.deal_status, "failed")
        self.assertNotIn("status:failed", material_event_facts([row]))
        self.assertGreater(row.score, 0)
        failed = self.article("상상인-KBI 인수 협상 최종 결렬…매각 무산됐다")
        self.assertEqual(failed.deal_status, "failed")
        self.assertIn("status:failed", material_event_facts([failed]))

    def test_hypothetical_disposal_is_insight_not_live_deal(self):
        row = self.saved("4434858")
        self.assertEqual(row.event_type, "market_insight")
        self.assertEqual(row.story_role, "analysis")
        self.assertEqual(material_event_facts([row]), {"status:observed"})
        actual = self.article("우리은행, 케이뱅크 지분 매각 결정…기업대출 여력 확보")
        self.assertNotEqual(actual.event_type, "market_insight")

    def test_shareholder_return_analysis_is_not_new_disposal_execution(self):
        row = self.saved("245717", "분석한 결과")
        self.assertEqual(row.event_type, "market_insight")
        self.assertEqual(row.story_role, "analysis")
        self.assertEqual(material_event_facts([row]), {"status:observed"})
        actual = self.article("삼성생명, 삼성전자 지분 매각 완료…주주환원 효과 분석",
            row.item.raw_snippet)
        self.assertNotEqual(actual.event_type, "market_insight")
        self.assertEqual(actual.deal_status, "completed")

    def test_partial_disposal_does_not_promote_conditional_cb_control(self):
        row = self.saved("20091324", "전환될 경우")
        self.assertEqual(row.event_type, "minority_equity")
        self.assertNotEqual(row.control_effect, "control_transfer")
        actual = self.article("알파, 베타 지분 일부 매각…최대주주 변경")
        self.assertEqual(actual.control_effect, "control_transfer")

    def test_coalesced_raw_evidence_preserves_graphy_partial_and_toshiba_disposal(self):
        for fragment in ["05654726645580448", "20091324"]:
            raw = [deepcopy(row) for row in self.raw if fragment in row["url"]]
            for row in raw:
                row["published_at"] = datetime.fromisoformat(row["published_at"])
            merged, _ = _coalesce_recent_canonical_items([NewsItem(**row) for row in raw])
            classified = classify_item(merged[0], self.queries)
            self.assertTrue(is_relevant(classified.item, classified))
            if fragment == "05654726645580448":
                self.assertEqual(classified.deal_status, "process")
                self.assertIn("status:partial-completed", material_event_facts([classified]))
                self.assertNotIn("status:completed", material_event_facts([classified]))
            else:
                self.assertEqual(classified.event_type, "minority_equity")
                self.assertNotEqual(classified.control_effect, "control_transfer")

    def test_cross_currency_alone_does_not_assert_changed_price(self):
        previous = {"price:1600만달러", "stage:ongoing"}
        current = {"price:1200만파운드", "stage:ongoing"}
        self.assertEqual(_material_additions(current, previous), set())
        self.assertIn("price:1800만달러", _material_additions({"price:1800만달러"}, previous))
        self.assertIn("price:1400만파운드", _material_additions(
            {"price:1400만파운드"}, previous, explicit_price_change=True))
        self.assertIn("status:contract", _material_additions(current | {"status:contract"}, previous))
        self.assertIn("price:1800억원", _material_additions(
            {"price:1800억원"}, {"price:1억달러"}, explicit_price_change=True))
        for title in ["알파, 베타 인수가 1400만파운드로 증액",
                      "알파, 베타 변경된 인수가 1800억원 공개"]:
            self.assertTrue(_has_explicit_transaction_price_revision(title), title)
        self.assertFalse(_has_explicit_transaction_price_revision("알파, 베타 인수가 증액 가능성"))


if __name__ == "__main__":
    unittest.main()
