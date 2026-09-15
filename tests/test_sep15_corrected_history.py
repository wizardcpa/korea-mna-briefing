"""New-publisher repeats against the reviewed September 15 ledger correction."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    EventLedgerError, evaluate_event_history, event_url_hash, history_event_id,
    load_event_ledger, record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import _telegram_title_facts


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / ".briefing-state/corrections/2026-09-15-event-identity.json"
AS_OF = datetime(2026, 9, 16, 8, tzinfo=timezone(timedelta(hours=9)))
SK_ID = "event:alias:라포랩스sk스토아|acquisition"
SK_OWNER = "event:ownership-transfer:sk스토아"
REVIEWED = {"status:contract", "status:process-restart"}
SK_REPEAT = (
    "SK스토아 인수 재신청한 라포랩스…연내 성사될까",
    "기존 신청 과정에서 제기된 의견을 반영해 SK텔레콤과 거래구조를 조정하고 "
    "새로운 주식매매계약(SPA)을 체결했다.",
)


class September15CorrectedHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.plan = json.loads(PLAN.read_text(encoding="utf-8"))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.json"
        # Use only the reviewed after-state; never open an operational ledger
        # for writing and never fabricate receipt timestamps from test results.
        self.payload = {"version": 1, "events": {
            c["event_id"]: deepcopy(c["after"])
            for c in self.plan["changes"] if c["after"] is not None
        }}
        self.write_payload()

    def write_payload(self):
        self.path.write_text(json.dumps(self.payload, ensure_ascii=False), encoding="utf-8")

    def article(self, title, snippet="", index=0):
        return classify_item(NewsItem(
            title, f"https://new-publisher.example/sep16/{index}", "new-publisher.example",
            AS_OF, snippet, "naver_news",
        ), self.queries)

    def evaluate(self, row):
        deltas = {}
        display, statuses, facts = evaluate_event_history(
            [row], self.path, as_of=AS_OF, fact_deltas=deltas,
        )
        event_id = history_event_id(cluster_items([row])[0])
        return event_id, display, statuses, facts, deltas

    def test_new_urls_repeating_reviewed_coverage_are_unchanged(self):
        rows = [
            ("갤러리아타임월드 지분 매각 검토", ""),
            ('감사원 “YTN 통매각, 이동관 부당 개입”… 범여권 “매각 취소를”', ""),
            ("태광산업 이탈로 넥스플렉스 인수 자금 공백… MBK, 부산EP에 재출자 가능성 거론",
             "부산EP가 브릿지론 활용 등 여러 방안을 내부적으로 검토 중이다."),
            SK_REPEAT,
            ("SK그룹 리밸런싱 멈추지 않았다…SK스토아 매각 구조 바꿔 재도전", ""),
            ("적자 지속 라포랩스, SK스토아 인수 재도전…'재무구조 개선'이 관건",
             "기존 계약에서는 SK스토아 지분 100%를 약 1100억원에 인수하는 구조였지만, "
             "이번에는 승인 절차가 완료되면 라포랩스가 최대주주로서 경영권을 확보하고 "
             "SK텔레콤은 일정 지분을 보유한 주주로 남게 된다."),
        ]
        for index, (title, snippet) in enumerate(rows):
            with self.subTest(title=title):
                event_id, display, statuses, _facts, deltas = self.evaluate(self.article(title, snippet, index))
                self.assertEqual(statuses[event_id], "unchanged", deltas)
                self.assertEqual(display, [])

    def test_actual_new_contract_closing_failure_and_price_are_not_suppressed(self):
        cases = [
            ("갤러리아타임월드 매각 본계약 체결", "status:contract"),
            ("넥스플렉스 매각 본계약 체결", "status:contract"),
            ("방미통위, YTN 최대주주 변경 승인 취소 결정", "status:failed"),
            ("라포랩스, SK스토아 인수 완료…거래 종결", "status:completed"),
            ("라포랩스, SK스토아 인수 최종 포기…계약 해제", "status:failed"),
            ("라포랩스, SK스토아 인수가 1500억원으로 변경…주식매매계약 체결", "price:1500억원"),
        ]
        for index, (title, expected) in enumerate(cases):
            with self.subTest(title=title):
                event_id, display, statuses, _facts, deltas = self.evaluate(self.article(title, index=index))
                self.assertEqual(statuses[event_id], "updated", deltas)
                self.assertIn(event_id, display)
                self.assertIn(expected, deltas[event_id])

    def test_reviewed_baseline_survives_observation_without_claiming_delivery(self):
        row = self.article(*SK_REPEAT)
        event_id, display, statuses, facts, deltas = self.evaluate(row)
        before = deepcopy(self.payload["events"][SK_OWNER])
        self.assertTrue(REVIEWED.issubset(before["reviewed_comparison_facts"]))
        self.assertTrue(REVIEWED.isdisjoint(before["facts"]))
        briefing = Briefing(AS_OF, [row], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
            delivered_event_facts={})
        record_sent_events(briefing, self.path, recorded_at=AS_OF)
        entries = load_event_ledger(self.path)["events"]
        self.assertNotIn(SK_ID, entries)
        after = entries[SK_OWNER]
        self.assertEqual(after["facts"], before["facts"])
        self.assertEqual(after["last_sent"], before["last_sent"])
        self.assertEqual(after["reviewed_comparison_facts"], before["reviewed_comparison_facts"])

    def test_new_delivered_delta_does_not_promote_hidden_reviewed_baseline(self):
        row = self.article(*SK_REPEAT)
        event_id = history_event_id(cluster_items([row])[0])
        price = "price:1500억원"
        briefing = Briefing(AS_OF, [row], [], display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_facts={event_id: [*sorted(REVIEWED), price]},
            event_fact_deltas={event_id: [price]},
            delivered_event_facts={event_id: [price]})
        record_sent_events(briefing, self.path, recorded_at=AS_OF)
        entries = load_event_ledger(self.path)["events"]
        self.assertNotIn(SK_ID, entries)
        after = entries[SK_OWNER]
        self.assertIn(price, after["facts"])
        self.assertTrue(REVIEWED.isdisjoint(after["facts"]))
        self.assertTrue(REVIEWED.issubset(after["reviewed_comparison_facts"]))

        # If a subsequent card actually shows a reviewed fact, recording it as
        # delivered is valid; the review baseline must not become an exclusion.
        briefing.delivered_event_facts[event_id].append("status:contract")
        record_sent_events(briefing, self.path, recorded_at=AS_OF)
        after = load_event_ledger(self.path)["events"][SK_OWNER]
        self.assertIn("status:contract", after["facts"])
        self.assertNotIn("status:process-restart", after["facts"])

    def test_nonmaterial_new_control_is_not_a_sent_fact_until_renderer_exposes_it(self):
        # The Sep14 Nexflex audit found this exact shape: control was omitted
        # from material deltas, then current-minus-delta falsely recorded it.
        row = self.article("넥스플렉스 매각, 부산EP 컨소시엄 잔류")
        event_id = history_event_id(cluster_items([row])[0])
        previous = ["stage:ongoing", "party:태광산업", "price:1조원"]
        self.payload["events"][event_id]["facts"] = previous
        self.payload["events"][event_id]["observed_facts"] = ["stage:ongoing"]
        self.write_payload()
        new_party = "party:부산에쿼티파트너스"
        control = "control:control_transfer"
        briefing = Briefing(AS_OF, [row], [], display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_facts={event_id: ["stage:ongoing", new_party, control]},
            event_fact_deltas={event_id: [new_party]},
            delivered_event_facts={event_id: [new_party]})
        record_sent_events(briefing, self.path, recorded_at=AS_OF)
        entry = load_event_ledger(self.path)["events"][event_id]
        self.assertNotIn(control, entry["facts"])
        self.assertIn(control, entry["observed_facts"])
        self.assertTrue(set(previous).issubset(entry["facts"]))
        self.assertIn(new_party, entry["facts"])

        briefing.delivered_event_facts[event_id].append(control)
        record_sent_events(briefing, self.path, recorded_at=AS_OF)
        self.assertIn(control, load_event_ledger(self.path)["events"][event_id]["facts"])

    def test_target_description_is_not_a_visible_counterparty_after_action_stripping(self):
        titles = [
            "[Invest]태광 빠진 넥스플렉스 매각, 새 SI 찾기 전 '브릿지' 카드 부상",
            "태광 빠진 넥스플렉스 인수전, 부산EP 컨소시엄 잔류",
        ]
        for index, title in enumerate(titles):
            with self.subTest(title=title):
                row = self.article(title, index=index)
                # The renderer intentionally clears metadata before reading
                # title evidence; this path must not need curated aliases.
                facts = _telegram_title_facts(row, title)
                self.assertFalse(any(fact.startswith("party:") for fact in facts), facts)
        newcomer = self.article("부산EP, 넥스플렉스 인수전 참여", index=3)
        self.assertIn("party:부산ep", _telegram_title_facts(newcomer, newcomer.item.title))

    def test_url_linked_identity_merge_preserves_reviewed_comparison_only(self):
        row = self.article(*SK_REPEAT)
        entry = self.payload["events"].pop(SK_OWNER)
        entry.pop("reviewed_history_aliases")
        entry["observed_url_hashes"] = [event_url_hash(row.item.url)]
        self.payload["events"]["event:legacy:reviewed-sk-sale"] = entry
        self.write_payload()
        event_id, display, statuses, facts, deltas = self.evaluate(row)
        briefing = Briefing(AS_OF, [row], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
            delivered_event_facts={})
        record_sent_events(briefing, self.path, recorded_at=AS_OF)
        after = load_event_ledger(self.path)["events"][event_id]
        self.assertEqual(after["facts"], entry["facts"])
        self.assertEqual(after["reviewed_comparison_facts"], entry["reviewed_comparison_facts"])

    def test_malformed_review_baseline_is_rejected(self):
        self.payload["events"][SK_OWNER]["reviewed_comparison_facts"] = "status:contract"
        self.write_payload()
        with self.assertRaisesRegex(EventLedgerError, "reviewed_comparison_facts"):
            load_event_ledger(self.path)

    def test_alias_and_target_reports_refresh_one_owner_after_new_delivered_change(self):
        # A real price change first arrives with the bidder-specific alias.
        row = self.article("라포랩스, SK스토아 인수가 1500억원으로 변경…주식매매계약 체결")
        event_id, display, statuses, facts, deltas = self.evaluate(row)
        self.assertEqual(event_id, SK_ID)
        price = "price:1500억원"
        record_sent_events(Briefing(AS_OF, [row], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
            delivered_event_facts={event_id: [price]}), self.path, recorded_at=AS_OF)

        # Both spellings must see that delivery, with no duplicate owner row.
        for index, title in enumerate([
            "라포랩스, SK스토아 인수가 1500억원으로 변경…주식매매계약 체결",
            "SK스토아 매각가 1500억원으로 변경",
        ]):
            with self.subTest(title=title):
                repeated = self.article(title, index=index + 20)
                key, display, statuses, facts, deltas = self.evaluate(repeated)
                self.assertEqual(statuses[key], "unchanged", deltas)
                record_sent_events(Briefing(AS_OF, [repeated], [], display_event_ids=display,
                    event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
                    delivered_event_facts={}), self.path, recorded_at=AS_OF)
                entries = load_event_ledger(self.path)["events"]
                self.assertNotIn(SK_ID, entries)
                self.assertIn(price, entries[SK_OWNER]["facts"])
                self.assertEqual(entries[SK_OWNER]["reviewed_history_aliases"], [SK_ID])

    def test_reviewed_identity_link_does_not_link_different_target_or_asset(self):
        for index, title in enumerate([
            "라포랩스, 네온리테일 인수 재도전",
            "SK스토아 부산 건물 매각 추진",
        ]):
            with self.subTest(title=title):
                event_id, display, statuses, _facts, _deltas = self.evaluate(self.article(title, index=index))
                self.assertNotIn(event_id, {SK_ID, SK_OWNER})
                self.assertEqual(statuses[event_id], "new")
                self.assertIn(event_id, display)

    def test_target_delivery_is_seen_by_alias_and_real_restart_keeps_identity_link(self):
        row = self.article("SK스토아 매각 최종 무산…계약 해제")
        event_id, display, statuses, facts, deltas = self.evaluate(row)
        self.assertEqual(event_id, SK_OWNER)
        self.assertIn("status:failed", deltas[event_id])
        record_sent_events(Briefing(AS_OF, [row], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
            delivered_event_facts={event_id: ["status:failed"]}), self.path, recorded_at=AS_OF)
        alias_repeat = self.article("라포랩스, SK스토아 인수 최종 포기…계약 해제", index=30)
        key, display, statuses, _facts, deltas = self.evaluate(alias_repeat)
        self.assertEqual(key, SK_ID)
        self.assertEqual(statuses[key], "unchanged", deltas)

        # A real subsequent restart is a new lifecycle, not a parser replay.
        restart = self.article(*SK_REPEAT, index=31)
        key, display, statuses, facts, deltas = self.evaluate(restart)
        self.assertEqual(statuses[key], "new", deltas)
        record_sent_events(Briefing(AS_OF, [restart], [], display_event_ids=display,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
            delivered_event_facts={key: ["status:process-restart"]}), self.path, recorded_at=AS_OF)
        entries = load_event_ledger(self.path)["events"]
        self.assertNotIn(SK_ID, entries)
        self.assertEqual(entries[SK_OWNER]["reviewed_history_aliases"], [SK_ID])
        self.assertNotIn("status:failed", entries[SK_OWNER]["facts"])
        self.assertNotIn("reviewed_comparison_facts", entries[SK_OWNER])

    def test_reviewed_alias_with_two_ledger_owners_is_rejected(self):
        self.payload["events"]["event:other-owner"] = deepcopy(self.payload["events"][SK_OWNER])
        self.write_payload()
        with self.assertRaisesRegex(EventLedgerError, "Ambiguous reviewed history alias"):
            self.evaluate(self.article(*SK_REPEAT))

    def test_new_url_linked_parser_id_cannot_clone_or_expand_reviewed_aliases(self):
        row = self.article("네온리테일 매각 검토")
        new_id = history_event_id(cluster_items([row])[0])
        self.payload["events"][SK_OWNER]["observed_url_hashes"] = [event_url_hash(row.item.url)]
        before = deepcopy(self.payload["events"][SK_OWNER])
        self.write_payload()
        # A different parser identity over the same saved article is not
        # sufficient evidence to approve an alias for future unseen articles.
        record_sent_events(Briefing(AS_OF, [row], [], display_event_ids=[],
            event_statuses={new_id: "unchanged"},
            event_facts={new_id: ["stage:ongoing"]},
            delivered_event_facts={}), self.path, recorded_at=AS_OF)
        entries = load_event_ledger(self.path)["events"]
        self.assertNotIn(new_id, entries)
        self.assertEqual(entries[SK_OWNER]["reviewed_history_aliases"], [SK_ID])
        self.assertEqual(entries[SK_OWNER]["facts"], before["facts"])
        self.assertEqual(entries[SK_OWNER]["last_sent"], before["last_sent"])


if __name__ == "__main__":
    unittest.main()
