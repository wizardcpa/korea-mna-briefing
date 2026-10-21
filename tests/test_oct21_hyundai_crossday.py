"""Visible business-transfer facts survive a genuinely different next-day feed."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import business_unit_transaction_evidence
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts, record_sent_events, _material_additions
from newsclipper.history_context import restore_verified_contexts
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import _cluster_primary_item, _cluster_transaction_amount, _telegram_title_facts, render_telegram, select_telegram_delivery_event_ids

NOW = datetime.fromisoformat("2026-10-20T08:10:00+09:00")
EVENT = "event:ownership-transfer:현대위아방산특수사업부"


class October21HyundaiCrossdayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        fixture = json.loads((Path(__file__).parent / "fixtures/oct21_hyundai_crossday_raw.json").read_text(encoding="utf-8"))
        cls.days = {}
        cls.counts = {}
        for day, data in fixture.items():
            observations = []
            for row in deepcopy(data["observations"]):
                row["published_at"] = datetime.fromisoformat(row["published_at"]) if row.get("published_at") else None
                observations.append(NewsItem(**row))
            canonical, _ = _coalesce_recent_canonical_items(observations)
            for row in canonical:
                row.title = data["restored_titles"].get(row.url, row.title)
            cls.days[day] = [classify_item(row, cls.queries) for row in canonical]
            cls.counts[day] = (len(observations), len(canonical))

    def article(self, title, index=0, snippet=""):
        return classify_item(NewsItem(title, f"https://outlet{index}.test/article", f"outlet{index}.test",
                                     NOW, snippet, "naver_news"), self.queries)

    def test_title_only_roles_survive_intervening_product_clause(self):
        title = "한빛산업, K2 전차 주포까지 생산…푸른테크 방산사업 인수"
        row = self.article(title, snippet="새봄투자가 자문사로 참여했다.")
        row.item.metadata["transaction_party_roles"] = {"buyer": ["숨은회사"], "seller": ["다른회사"]}
        facts = _telegram_title_facts(row, title)
        self.assertTrue({"party:한빛산업", "party:푸른테크"}.issubset(facts), facts)
        self.assertTrue({"party:숨은회사", "party:다른회사", "party:새봄투자"}.isdisjoint(facts))

    def cluster(self, sources):
        return IssueCluster("test", sources[0], sources)

    def test_governance_reaction_does_not_inherit_background_transfer_parties(self):
        title = "한빛산업, 푸른테크 방산사업 인수…주주들 반대 서한"
        self.assertEqual(business_unit_transaction_evidence(title, "")["buyer"], "한빛산업")
        row = replace(self.article(title), event_type="governance", story_role="reaction")
        self.assertTrue({"party:한빛산업", "party:푸른테크"}.isdisjoint(_telegram_title_facts(row, title)))

    def test_same_business_headlines_corroborate_visible_rounded_price(self):
        rows = [self.article("한빛산업, K2 주포 생산…푸른테크 방산사업 인수")]
        rows += [self.article(f"한빛산업, 푸른테크 방산사업 {amount}억원에 인수", i)
                 for i, amount in enumerate((3584, 3584, 3600), 1)]
        self.assertEqual(_cluster_transaction_amount(self.cluster(rows), rows[0]), "거래액 3,584억 원")

    def test_unrelated_business_prices_and_one_outlet_do_not_supply_visible_price(self):
        primary = self.article("한빛산업, K2 주포 생산…푸른테크 방산사업 인수")
        for names in (("푸른테크 철도사업", "푸른테크 철도사업"),
                      ("새봄테크 방산사업", "새봄테크 방산사업")):
            rows = [primary] + [self.article(f"한빛산업, {name} 3584억원에 인수", i) for i, name in enumerate(names, 1)]
            self.assertFalse(_cluster_transaction_amount(self.cluster(rows), primary).startswith("거래액 "))
        support = self.article("한빛산업, 푸른테크 방산사업 3584억원에 인수", 1)
        same_outlet = replace(support, item=replace(support.item, url=support.item.url + "/reprint"))
        self.assertFalse(_cluster_transaction_amount(self.cluster([primary, support, same_outlet]), primary).startswith("거래액 "))

    def test_real_price_conflict_or_revision_is_not_rounded_away(self):
        primary = self.article("한빛산업, K2 주포 생산…푸른테크 방산사업 인수")
        for other_title in ("한빛산업, 푸른테크 방산사업 3853억원에 인수",
                            "한빛산업, 푸른테크 방산사업 인수가 3600억원으로 상향 조정"):
            rows = [primary, self.article("한빛산업, 푸른테크 방산사업 3584억원에 인수", 1), self.article(other_title, 2)]
            self.assertEqual(_cluster_transaction_amount(self.cluster(rows), primary), "")
        self.assertIn("price:3600억원", _material_additions({"price:3600억원"}, {"price:3584억원"}, explicit_price_change=True))
        self.assertIn("status:completed", _material_additions({"status:completed"}, {"price:3584억원", "status:observed"}))

    def test_actual_crossday_feed_records_visible_price_and_repeated_new_urls_stay_silent(self):
        self.assertEqual(self.counts, {"day-01": (120, 37), "day-02": (16, 4)})
        first = run_daily_preflight(deepcopy(self.days["day-01"]))
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": {}}), encoding="utf-8")
            deltas = {}
            display, statuses, facts = evaluate_event_history(first.items, ledger, as_of=NOW,
                clusters=first.clusters, fact_deltas=deltas, receipt_dir=Path(directory) / "none")
            gate = run_pre_send_quality_gate(first.clusters, selected_event_ids=display, event_facts=facts, as_of=NOW)
            selected = select_telegram_delivery_event_ids(first.clusters, display_event_ids=gate.public_event_ids,
                event_statuses=statuses, event_fact_deltas=deltas)
            self.assertEqual(selected, [EVENT])
            briefing = Briefing(NOW, first.items, [], delivery_clusters=first.clusters,
                display_event_ids=selected, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            output = render_telegram(briefing)
            self.assertIn("현대로템, K2 전차 주포까지 생산…현대위아 방산사업 인수", output)
            self.assertIn("거래액 3,584억 원", output)
            visible = briefing.delivered_event_facts[EVENT]
            self.assertTrue({"party:현대로템", "party:현대위아", "price:3584억원"}.issubset(visible), visible)
            self.assertNotIn("price:3583.86억원", visible)
            self.assertFalse(any(fact.startswith("deal-field:") for fact in visible), visible)
            record_sent_events(briefing, ledger, recorded_at=NOW)
            recorded = json.loads(ledger.read_text(encoding="utf-8"))["events"]
            self.assertTrue({"party:현대로템", "price:3584억원"}.issubset(recorded[EVENT]["facts"]))
            following = run_daily_preflight(deepcopy(self.days["day-02"]))
            self.assertEqual([history_event_id(c) for c in following.clusters], [EVENT])
            restore_verified_contexts(following.clusters, recorded, NOW + timedelta(days=1), history_event_id)
            before = ledger.read_bytes()
            for replace_urls in (False, True):
                current = deepcopy(following)
                if replace_urls:
                    for i, row in enumerate(current.items):
                        row.item.url = f"https://another-outlet.test/reprint/{i}"
                        row.item.source = "another-outlet.test"
                        row.item.published_at = NOW + timedelta(days=2)
                        for name in ("canonical_article_url", "canonical_source_urls", "naver_link"):
                            row.item.metadata.pop(name, None)
                next_deltas = {}
                next_display, next_statuses, _ = evaluate_event_history(current.items, ledger,
                    as_of=NOW + timedelta(days=1 + replace_urls), clusters=current.clusters,
                    fact_deltas=next_deltas, receipt_dir=Path(directory) / "none")
                self.assertEqual(next_display, [], next_deltas)
                self.assertEqual(next_statuses[EVENT], "unchanged")
                self.assertEqual(next_deltas[EVENT], [])
            self.assertEqual(ledger.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
