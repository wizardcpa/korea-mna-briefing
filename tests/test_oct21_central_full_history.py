"""All actual central-deal sources must survive relevance and clean history."""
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
    _leading_counterparty, evaluate_event_history,
    history_event_id, material_event_facts, record_sent_events,
)
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids
from newsclipper.transaction_evidence import confirmed_contract_clauses


NOW = datetime.fromisoformat("2026-10-21T08:10:00+09:00")
CENTRAL = "event:ownership-transfer:중앙일보"
NOISE = {"party:범삼성가", "party:범삼성가유통기업들", "party:정유경의신세계",
         "party:중앙일보매각속도전", "party:중앙일보새주인"}


class October21CentralFullHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        path = Path(__file__).parent / "fixtures/oct21_central_full_raw.json"
        cls.fixture = json.loads(path.read_text(encoding="utf-8"))
        raw = []
        for row in deepcopy(cls.fixture["items"]):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        for item in canonical:
            item.title = cls.fixture["restored_titles"].get(item.url, item.title)
        cls.classified = [classify_item(item, cls.queries) for item in canonical]

    def article(self, title, snippet="", index=0):
        return classify_item(NewsItem(title, f"https://new-outlet.test/deal/{index}",
                                     "new-outlet.test", NOW, snippet, "naver_news"), self.queries)

    def test_missing_actual_preferred_negotiation_is_live_without_jtbc_delay(self):
        item = next(row for row in self.classified if "189558" in row.item.url)
        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual((item.event_type, item.stage), ("mna", "진행 중 딜/매각설"))
        self.assertEqual(item.item.metadata["primary_event_title"], "중앙일보는 다우키움 우선협상 속도")
        self.assertEqual(item.item.metadata["transaction_party_roles"]["target"], ["중앙일보"])
        facts = material_event_facts([item])
        self.assertTrue(facts.isdisjoint({"status:process-delayed", "status:contract", "status:completed"}), facts)

    def test_named_negotiation_generalizes_without_promoting_labour_or_recruiting(self):
        positive = self.article("푸른테크는 한빛산업 우선협상 속도")
        self.assertTrue(is_relevant(positive.item, positive))
        self.assertEqual(positive.event_type, "mna")
        for title in ("우선협상 속도", "구직자는 회사 우선협상 속도", "노조는 사용자 우선협상 속도",
                      "한빛산업 노사 임금협상 속도", "푸른테크는 한빛산업 우선협상 속도 낼까",
                      "푸른테크는 한빛산업 우선협상 속도 세미나 개최"):
            with self.subTest(title=title):
                row = self.article(title)
                self.assertFalse(is_relevant(row.item, row), (row.stage, row.event_type))

    def test_descriptive_leads_are_not_new_parties_but_real_newcomers_are(self):
        for title in (
            "범삼성가, 중앙일보 인수 위해 뭉친다…CJ 이어 신세계도 합류",
            "범 삼성가 유통기업들, 중앙일보 인수전 나선다",
            "중앙일보 매각 속도전, JTBC 공고는 11월로",
            "중앙일보 새 주인, 다우키움·CJ 컨소시엄으로 가닥",
            "푸른테크 매각 속도전, 한빛산업 인수 추진",
            "범 한빛가 기업들, 푸른테크 인수전 참여",
        ):
            target = "중앙일보" if "중앙일보" in title else "푸른테크"
            self.assertEqual(_leading_counterparty(title, target), "", title)
        self.assertEqual(_leading_counterparty("정유경의 신세계, 중앙일보 인수전 뛰어들었다", "중앙일보"), "신세계")
        self.assertEqual(_leading_counterparty("박민수 회장의 한빛산업, 푸른테크 인수전 합류", "푸른테크"), "한빛산업")
        self.assertEqual(_leading_counterparty("새봄파트너스, 푸른테크 인수전 합류", "푸른테크"), "새봄파트너스")
        self.assertIn("party:새봄파트너스", material_event_facts([
            self.article("새봄파트너스, 푸른테크 인수전 합류")]))

    def test_actual_merck_named_company_acquisition_is_relevant(self):
        item = next(row for row in self.classified if "258773" in row.item.url)
        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual(item.event_type, "mna")
        self.assertNotEqual(item.deal_status, "completed")
        for title, snippet in (
            ("머크, 사일런스 인수 1주년…연구개발 성과", "머크는 지난해 사일런스 인수 계약을 체결했다."),
            ("중국 머크, 신제품 개발 투자 확대", "국제 인수합병 시장의 성장 추세를 분석한다."),
            ("한빛제약, 희귀질환 치료제 개발사 푸른바이오 인수 사례 세미나", "과거 인수 사례를 교육한다."),
        ):
            with self.subTest(title=title):
                row = self.article(title, snippet)
                self.assertFalse(is_relevant(row.item, row), (row.stage, row.event_type))

    def test_actual_future_signing_snippet_is_not_a_signed_contract(self):
        row = next(item for item in self.classified if "articles/112893" in item.item.url)
        self.assertIn("향후 조건부 신주인수계약을 체결하고", row.item.raw_snippet)
        self.assertNotIn("status:contract", material_event_facts([row]))
        self.assertFalse(confirmed_contract_clauses("향후 조건부 신주인수계약을 체결하고..."))
        for text in (
            "오늘 인수 계약을 체결했고 향후 거래를 종결할 예정이다.",
            "향후 계획 수립 후 어제 인수 계약을 체결했다.",
            "향후 계획을 검토한 뒤 인수 계약을 체결했다.",
        ):
            self.assertTrue(confirmed_contract_clauses(text), text)
        signed = self.article("한빛산업, 푸른테크 인수 계약 체결", "오늘 계약을 체결했고 향후 거래 종결을 준비한다.")
        self.assertIn("status:contract", material_event_facts([signed]))

    def test_current_control_conditions_survive_without_promoting_bidding_background(self):
        base = self.article("한빛산업, 푸른테크 인수 추진")
        base = replace(base, control_effect="control_transfer")
        background = replace(base, item=replace(base.item,
            raw_snippet="푸른테크 경영권 인수를 위한 우선협상대상자로 한빛산업이 선정됐다.", metadata={}))
        background_facts = material_event_facts([background])
        self.assertIn("control:control_transfer", background_facts)
        self.assertNotIn("condition:control-transfer", background_facts)
        for snippet in (
            "한빛산업은 푸른테크 경영권 이전 조건을 새로 확정했다.",
            "한빛산업은 푸른테크 비경영권 투자에서 경영권 인수로 전환했다.",
        ):
            current = replace(base, item=replace(base.item, raw_snippet=snippet, metadata={}))
            self.assertIn("condition:control-transfer", material_event_facts([current]), snippet)
        historical = replace(base, item=replace(base.item,
            raw_snippet="지난해 한빛산업은 푸른테크 경영권 이전 조건을 확정했다.", metadata={}))
        self.assertNotIn("condition:control-transfer", material_event_facts([historical]))
        headline = replace(base, item=replace(base.item, title="한빛산업, 푸른테크 경영권 인수 추진", metadata={}))
        self.assertIn("condition:control-transfer", material_event_facts([headline]))
        for effect, snippet, fact in (
            ("non_control", "한빛산업의 푸른테크 지분 인수에도 경영권 변동은 없다.", "condition:non-control"),
            ("joint_control", "한빛산업과 푸른테크가 공동지배 조건을 확정했다.", "condition:joint-control"),
        ):
            row = replace(base, control_effect=effect, item=replace(base.item, raw_snippet=snippet, metadata={}))
            self.assertIn(fact, material_event_facts([row]))
        dart = replace(background, item=replace(background.item, origin="dart"))
        self.assertIn("condition:control-transfer", material_event_facts([dart]))

    def test_actual_all_121_sources_plus_missing_source_survive_and_record_clean_facts(self):
        central = [deepcopy(row) for row in self.classified if row.item.url in self.fixture["central_source_urls"]]
        self.assertEqual(len(central), 122)
        relevant = [row for row in central if is_relevant(row.item, row)]
        self.assertEqual({row.item.url for row in relevant}, set(self.fixture["central_source_urls"]))
        preflight = run_daily_preflight(relevant)
        self.assertEqual(len(preflight.clusters), 1, preflight.diagnostics)
        self.assertEqual(history_event_id(preflight.clusters[0]), CENTRAL)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": self.fixture["prior_events"]}, ensure_ascii=False), encoding="utf-8")
            prior = ledger.read_bytes()
            deltas = {}
            display, statuses, facts = evaluate_event_history(preflight.items, ledger, as_of=NOW,
                clusters=preflight.clusters, fact_deltas=deltas, receipt_dir=Path(directory) / "no-receipts")
            self.assertEqual(ledger.read_bytes(), prior)
            self.assertEqual(display, [CENTRAL])
            self.assertEqual(statuses[CENTRAL], "updated")
            self.assertIn("party:신세계", deltas[CENTRAL])
            self.assertTrue(NOISE.isdisjoint(facts[CENTRAL]), facts[CENTRAL])
            self.assertNotIn("status:contract", facts[CENTRAL])
            self.assertNotIn("condition:control-transfer", facts[CENTRAL])
            self.assertTrue(NOISE.isdisjoint(deltas[CENTRAL]), deltas[CENTRAL])
            gate = run_pre_send_quality_gate(preflight.clusters, selected_event_ids=display, event_facts=facts, as_of=NOW)
            self.assertEqual(gate.public_event_ids, [CENTRAL], [row.to_dict() for row in gate.review_entries])
            selected = select_telegram_delivery_event_ids(preflight.clusters, display_event_ids=gate.public_event_ids,
                event_statuses=statuses, event_fact_deltas=deltas)
            self.assertEqual(selected, [CENTRAL])
            briefing = Briefing(NOW, preflight.items, [], delivery_clusters=preflight.clusters,
                display_event_ids=selected, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            output = render_telegram(briefing)
            self.assertIn("신세계", output)
            self.assertTrue(NOISE.isdisjoint(briefing.delivered_event_facts[CENTRAL]))
            record_sent_events(briefing, ledger, recorded_at=NOW)
            recorded = json.loads(ledger.read_text(encoding="utf-8"))["events"][CENTRAL]
            self.assertIn("party:신세계", recorded["facts"])
            self.assertTrue(NOISE.isdisjoint(recorded["facts"]))
            # Every title/role is unchanged; copy the already validated
            # cluster with its shared item references and change only outlet
            # URLs/times. Re-running pairwise clustering adds no new identity
            # evidence to this history comparison.
            next_preflight = deepcopy(preflight)
            for index, row in enumerate(next_preflight.items):
                row.item.url = f"https://different-outlet.test/reprint/{index}"
                row.item.published_at = NOW + timedelta(days=1)
                for key in ("canonical_article_url", "canonical_source_urls", "naver_link"):
                    row.item.metadata.pop(key, None)
            second_deltas = {}
            second_display, second_status, second_facts = evaluate_event_history(next_preflight.items, ledger,
                as_of=NOW + timedelta(days=1), clusters=next_preflight.clusters, fact_deltas=second_deltas,
                receipt_dir=Path(directory) / "no-receipts")
            self.assertEqual(second_display, [], {"deltas": second_deltas, "facts": second_facts,
                                                "recorded_facts": recorded["facts"]})
            self.assertEqual(second_status[CENTRAL], "unchanged")


if __name__ == "__main__":
    unittest.main()
