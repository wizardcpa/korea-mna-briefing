"""A verified sent shareholder demand must survive corrected event identity."""
from copy import deepcopy
from datetime import datetime
import hashlib
import html
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history, history_event_id, material_event_facts,
    _visible_shareholder_demand_facts, record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.repair_event_ledger import apply_correction_plan
from newsclipper.renderers import render_telegram, _is_public_governance_cluster


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "config/ledger-corrections/2026-10-21-orion-shareholder-demand.json"
OWNER = "event:article:cf115dc34ac5fc67b8aaa315"
CANONICAL = "event:governance:오리온:shareholder-demand:fcp"
BOARD_FACT = "condition:shareholder-demand:board-accountability"
AS_OF = datetime.fromisoformat("2026-10-22T08:10:00+09:00")
DELIVERED_TITLE = '행동주의펀드 FCP "오리온 오너일가, 등기이사나 무보수 택일해야"'


class October21ActivismHistoryCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads(PLAN.read_text(encoding="utf8"))
        cls.queries = load_queries()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.ledger = self.root / "events.json"
        self.payload = {"version": 1, "updated_at": "2026-10-21T08:28:46.222188+09:00", "events": {
            change["event_id"]: deepcopy(change["before"])
            for change in self.plan["changes"] if change["before"] is not None
        }}
        self.payload["events"]["unrelated"] = {"facts": ["status:observed"], "last_seen": AS_OF.isoformat()}
        self.write_payload()
        for evidence in self.plan["evidence"]:
            target = self.root / evidence["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / evidence["path"], target)

    def write_payload(self):
        self.ledger.write_text(json.dumps(self.payload, ensure_ascii=False), encoding="utf8")

    def apply_plan(self, apply=True):
        return apply_correction_plan(self.ledger, PLAN, evidence_root=self.root, apply=apply)

    def article(self, title, snippet="", suffix="repeat"):
        return classify_item(NewsItem(title, f"https://new-outlet.example/{suffix}", "new-outlet",
                                       AS_OF, snippet, "naver_news"), self.queries)

    def evaluate(self, item):
        clusters = cluster_items([item])
        event_id = history_event_id(clusters[0])
        deltas = {}
        display, statuses, facts = evaluate_event_history(
            [item], self.ledger, as_of=AS_OF, clusters=clusters, fact_deltas=deltas,
            receipt_dir=self.root / "no-runtime-receipts",
        )
        return event_id, display, statuses, facts, deltas

    def test_receipt_proves_visible_demand_and_repair_preserves_sent_state(self):
        receipt = json.loads((self.root / ".delivery-receipts/2026-10-20/39338807006.json").read_text(encoding="utf8"))
        for evidence in self.plan["evidence"]:
            self.assertEqual(hashlib.sha256((self.root / evidence["path"]).read_bytes()).hexdigest(), evidence["sha256"])
        self.assertEqual(receipt["status"], "delivered")
        self.assertEqual(receipt["briefing"]["delivered_event_facts"][OWNER], self.payload["events"][OWNER]["facts"])
        visible = "\n".join(message["text"] for message in receipt["delivery"]["messages"])
        self.assertIn(f"<b>{DELIVERED_TITLE}</b>", visible)
        self.assertIn('href="https://www.newsworks.co.kr/news/articleView.html?idxno=856911"', visible)
        before = self.ledger.read_bytes()
        self.assertFalse(self.apply_plan(False)["applied"])
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertTrue(self.apply_plan()["applied"])
        result = json.loads(self.ledger.read_text(encoding="utf8"))
        self.assertEqual(result["updated_at"], self.payload["updated_at"])
        self.assertEqual(result["events"]["unrelated"], self.payload["events"]["unrelated"])
        owner = result["events"][OWNER]
        self.assertIn(CANONICAL, owner["reviewed_history_aliases"])
        self.assertEqual(owner["reviewed_comparison_facts"], [BOARD_FACT])
        # Even erroneous old observations remain immutable; they are not the
        # sent or reviewed comparison baseline for the newly parsed demand.
        for field, value in self.payload["events"][OWNER].items():
            self.assertEqual(owner[field], value, field)
        self.assertNotIn(BOARD_FACT, owner["facts"])
        self.assertNotIn("status:failed", owner["reviewed_comparison_facts"])
        after = self.ledger.read_bytes()
        self.assertTrue(self.apply_plan()["already_applied"])
        self.assertEqual(self.ledger.read_bytes(), after)

    def test_same_visible_demand_on_new_urls_is_unchanged(self):
        self.apply_plan()
        before = self.ledger.read_bytes()
        for title in (DELIVERED_TITLE, 'FCP, 오리온에 "오너 일가 등기이사 복귀 또는 무보수" 요구'):
            with self.subTest(title=title):
                item = self.article(title)
                event_id, display, statuses, facts, _ = self.evaluate(item)
                self.assertEqual(event_id, CANONICAL)
                self.assertEqual(statuses[event_id], "unchanged")
                self.assertEqual(display, [])
                self.assertIn(BOARD_FACT, facts[event_id])
                self.assertNotIn("status:failed", facts[event_id])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_another_sender_is_not_suppressed_as_fcp(self):
        self.apply_plan()
        item = self.article('행동주의펀드 얼라인파트너스, 오리온에 "등기이사 복귀 또는 무보수" 요구', suffix="other-sender")
        event_id, display, statuses, _, _ = self.evaluate(item)
        self.assertNotEqual(event_id, CANONICAL)
        self.assertEqual(statuses[event_id], "new")
        self.assertIn(event_id, display)

    def test_new_explicit_dividend_demand_is_a_material_update(self):
        self.apply_plan()
        item = self.article('FCP, 오리온에 배당 확대 요구하는 공개서한 발송', suffix="new-demand")
        event_id, display, statuses, facts, deltas = self.evaluate(item)
        self.assertEqual(event_id, CANONICAL)
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn(event_id, display)
        self.assertIn("condition:shareholder-demand:dividend-increase", deltas[event_id])
        self.assertNotIn("status:failed", facts[event_id])
        clusters = cluster_items([item])
        self.assertTrue(_is_public_governance_cluster(clusters[0]))
        briefing = Briefing(
            AS_OF, [item], [], delivery_clusters=clusters,
            display_event_ids=display, event_statuses=statuses,
            event_facts=facts, event_fact_deltas=deltas,
        )
        rendered = render_telegram(briefing)
        self.assertIn(item.item.title, rendered)
        self.assertIn("condition:shareholder-demand:dividend-increase", briefing.delivered_event_facts[event_id])
        record_sent_events(briefing, self.ledger, recorded_at=AS_OF)
        repeated = self.article(item.item.title, suffix="next-outlet-dividend")
        repeated.item.published_at = datetime.fromisoformat("2026-10-23T07:00:00+09:00")
        display, statuses, _ = evaluate_event_history(
            [repeated], self.ledger, as_of=repeated.item.published_at,
            receipt_dir=self.root / "no-runtime-receipts",
        )
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertEqual(display, [])

    def test_multiple_independent_senders_do_not_get_a_single_public_action(self):
        fixture = json.loads((ROOT / "tests/fixtures/oct21_activism_collision.json").read_text(encoding="utf8"))
        urls = {
            "https://www.bloter.net/news/articleView.html?idxno=676012",
            "https://www.newsworks.co.kr/news/articleView.html?idxno=856911",
        }
        observations = []
        for source in fixture["observations"]:
            if source["url"] in urls:
                row = deepcopy(source)
                row["published_at"] = datetime.fromisoformat(row["published_at"])
                observations.append(NewsItem(**row))
        items, _ = _coalesce_recent_canonical_items(observations)
        for item in items:
            item.title = fixture["restored_titles"].get(item.url, item.title)
        classified = [classify_item(item, self.queries) for item in items]
        self.assertEqual(len(classified), 2)
        clusters = cluster_items(classified)
        ambiguous = next(cluster for cluster in clusters if "676012" in cluster.representative.item.url)
        self.assertNotEqual(history_event_id(ambiguous), CANONICAL)
        self.assertFalse(_is_public_governance_cluster(ambiguous))
        briefing = Briefing(AS_OF, classified, [], delivery_clusters=clusters)
        rendered = render_telegram(briefing)
        self.assertIn(DELIVERED_TITLE, html.unescape(rendered))
        self.assertNotIn("676012", rendered)
        self.assertEqual(set(briefing.delivered_event_facts), {CANONICAL})
        # Exclusion from publication retains the source in the candidate set
        # for the existing publication audit and review path.
        self.assertEqual(len(briefing.items), 2)

    def test_actual_acquisition_withdrawal_is_separate_from_shareholder_request(self):
        self.apply_plan()
        item = self.article('오리온, 중앙일보 인수 추진 철회 확정',
                            '오리온은 이사회에서 중앙일보 인수 절차를 중단하기로 최종 결정했다고 밝혔다.', "actual-withdrawal")
        event_id, display, statuses, facts, _ = self.evaluate(item)
        self.assertNotEqual(event_id, CANONICAL)
        self.assertEqual(statuses[event_id], "new")
        self.assertIn(event_id, display)
        self.assertIn("status:failed", material_event_facts([item]))
        self.assertNotIn(BOARD_FACT, facts[event_id])

    def test_unseen_or_historical_demands_cannot_become_a_visible_baseline(self):
        item = self.article(DELIVERED_TITLE,
                            '과거 중앙일보 인수 실패 사례를 거론했고 지난해 배당 확대를 요구했던 점도 언급했다.')
        facts = material_event_facts([item])
        self.assertIn(BOARD_FACT, facts)
        self.assertNotIn("condition:shareholder-demand:dividend-increase", facts)
        self.assertNotIn("status:failed", facts)
        self.assertNotIn("condition:control-transfer", facts)
        for title in (
            'FCP, 오리온 공개서한…배당 확대 요구는 안 했다',
            'FCP, 오리온 공개서한…지난해 배당 확대 요구했던 이유',
            'FCP, 오리온 배당 확대 요구 검토',
        ):
            with self.subTest(title=title):
                self.assertNotIn("condition:shareholder-demand:dividend-increase", _visible_shareholder_demand_facts(title))

    def test_withdrawal_request_is_not_actual_acquisition_failure(self):
        item = self.article('FCP, 오리온에 중앙일보 인수 중단 요구하는 공개서한', suffix="withdrawal-request")
        facts = material_event_facts([item])
        self.assertIn("condition:shareholder-demand:acquisition-withdrawal:중앙일보", facts)
        self.assertNotIn("status:failed", facts)
        self.assertNotIn("control:control_transfer", facts)

    def test_expected_before_drift_aborts_without_mutation(self):
        self.payload["events"][OWNER]["facts"].append("status:contract")
        self.write_payload()
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "changed since review"):
            self.apply_plan()
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_receipt_checksum_drift_aborts_without_mutation(self):
        evidence = self.root / self.plan["evidence"][0]["path"]
        evidence.write_bytes(evidence.read_bytes() + b"\n")
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.apply_plan()
        self.assertEqual(self.ledger.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
