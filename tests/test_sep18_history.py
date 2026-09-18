"""History regressions from saved observations, with no operational writes."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _material_additions, _policy_status_facts, evaluate_event_history,
    history_event_id, material_event_facts,
)
from newsclipper.issues import IssueCluster, cluster_items, funding_amount_review
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


AS_OF = datetime.fromisoformat("2026-09-18T08:10:00+09:00")
NEXT_DAY = AS_OF + timedelta(days=1)


class September18HistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads((Path(__file__).parent / "fixtures/sep18_history_raw.json").read_text(encoding="utf-8"))
        cls.queries = load_queries()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name) / "events.json"
        self.receipts = Path(self.temp.name) / "receipts"
        self.write_ledger({})

    def write_ledger(self, events):
        self.ledger.write_text(json.dumps({"version": 1, "events": events}, ensure_ascii=False), encoding="utf-8")

    def add_receipt(self, receipt):
        path = self.receipts / receipt["briefing_date"] / "receipt.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")

    def article(self, title, snippet="", *, index=0, when=AS_OF):
        return classify_item(NewsItem(title, f"https://example.com/sep18/{index}", "example.com", when, snippet, "naver_news"), self.queries)

    def saved(self, fragment):
        rows = [deepcopy(row) for row in self.fixture["items"] if fragment in row["url"]]
        self.assertTrue(rows, fragment)
        for row in rows:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
        merged, _ = _coalesce_recent_canonical_items([NewsItem(**row) for row in rows])
        self.assertEqual(len(merged), 1)
        return classify_item(merged[0], self.queries)

    def evaluate(self, items, *, when=AS_OF, clusters=None):
        before = self.ledger.read_bytes()
        deltas = {}
        result = evaluate_event_history(items, self.ledger, as_of=when, clusters=clusters,
                                        receipt_dir=self.receipts, fact_deltas=deltas)
        self.assertEqual(self.ledger.read_bytes(), before)
        return (*result, deltas)

    def test_saved_committee_passage_is_new_since_actual_september2_intro(self):
        self.write_ledger(self.fixture["history_before"])
        item = self.saved("20260917181908292")
        event_id = history_event_id(cluster_items([item])[0])
        display, status, facts, deltas = self.evaluate([item])
        self.assertIn(event_id, display)
        self.assertEqual(status[event_id], "updated")
        self.assertIn("policy-status:committee-passed", deltas[event_id])
        self.assertNotIn("status:tender-offer", facts[event_id])
        self.assertNotIn("control:control_transfer", facts[event_id])

    def test_legal_phases_advance_without_replaying_lower_phases(self):
        titles = [
            ("의무공개매수제 도입 초읽기", "reported"),
            ("의무공개매수 자본시장법 개정안 발의", "proposal"),
            ("의무공개매수 정무위 소위 통과", "subcommittee-passed"),
            ("정무위, 의무공개매수 법안 통과", "committee-passed"),
            ("의무공개매수 자본시장법 개정안 국회 본회의 통과", "passed"),
            ("의무공개매수 자본시장법 개정안 공포", "promulgated"),
            ("의무공개매수 자본시장법 시행", "effective"),
        ]
        previous = set()
        for title, step in titles:
            facts = _policy_status_facts(title)
            self.assertEqual(facts, {"policy-status:" + step}, title)
            self.assertTrue(_material_additions(facts, previous), title)
            if previous:
                self.assertFalse(_material_additions(previous, facts), title)
            previous = facts
        for suffix in ("예정", "검토", "하면", "될 경우", "하지 않았다", "가능성"):
            self.assertNotIn("policy-status:committee-passed", _policy_status_facts("의무공개매수 정무위 통과 " + suffix))

    def test_new_url_same_committee_news_is_unchanged_but_plenary_is_new(self):
        first = self.saved("20260917181908292")
        event_id = history_event_id(cluster_items([first])[0])
        self.write_ledger({event_id: {"first_seen": AS_OF.isoformat(), "last_seen": AS_OF.isoformat(),
                                    "last_sent": AS_OF.isoformat(), "facts": ["policy-status:committee-passed"]}})
        repeat = self.article("의무공개매수 도입 자본시장법, 정무위원회 통과", when=NEXT_DAY)
        self.assertEqual(self.evaluate([repeat], when=NEXT_DAY)[0], [])
        plenary = self.article("의무공개매수 자본시장법 개정안 본회의 통과", index=1, when=NEXT_DAY)
        self.assertIn(event_id, self.evaluate([plenary], when=NEXT_DAY)[0])

    def test_saved_conditional_sale_contracts_are_not_signed(self):
        for fragment in ("20260917516671", "20260917500273", "2471684"):
            item = self.saved(fragment)
            self.assertNotIn("status:contract", material_event_facts([item]), item.item.raw_snippet)
        for suffix in ("체결되면", "체결될 경우", "체결 예정이다", "체결할 수 있다", "체결 여부는 미정이다"):
            item = self.article("홈플러스, 대형마트 사업 매각 착수", "홈플러스 매각 계약이 " + suffix + ". 회생계획안을 다시 작성한다.")
            self.assertNotIn("status:contract", material_event_facts([item]), suffix)
        signed = self.article("홈플러스 매각 본계약 체결", "홈플러스는 대형마트 매각 계약을 체결했다. 거래는 내년 종결할 예정이다.")
        self.assertIn("status:contract", material_event_facts([signed]))

    def test_saved_capex_cannot_add_price_or_old_spa_to_the_acquisition(self):
        item = self.saved("350363")
        self.assertEqual(material_event_facts([item]), {"status:observed"})
        current = self.article("두산, SK실트론 인수 기업결합 심사 돌입")
        self.assertNotIn("price:9700억원", material_event_facts([current, item]))
        self.assertNotIn("status:contract", material_event_facts([current, item]))
        genuine = self.article("두산, 누리소재 지분 100%를 9700억원에 인수 계약 체결")
        self.assertIn("price:9700억원", material_event_facts([genuine]))

    def test_actual_tender_failure_and_strategy_assessment_are_distinct(self):
        gabia = self.saved("111776")
        ssangbangwool = self.saved("jung-un-ho-ssangbangwool")
        self.assertIn("status:failed", material_event_facts([gabia]))
        self.assertNotIn("status:failed", material_event_facts([ssangbangwool]))
        for title in ("가비아 공개매수 실패 우려", "가비아 공개매수 실패 가능성", "쌍방울 인수 후 사업 다각화 전략 실패"):
            self.assertNotIn("status:failed", material_event_facts([self.article(title)]), title)

    def test_round_target_is_not_completed_funding_amount(self):
        current = self.saved("202609161421030840104474")
        facts = material_event_facts([current])
        self.assertIn("funding-target:krw:1000억", facts)
        self.assertNotIn("amount:krw:1000억", facts)
        self.assertIn("status:funding-process", facts)
        completed = self.article("사이오닉에이아이, 시리즈B 1000억원 투자 유치 완료")
        additions = _material_additions(material_event_facts([completed]), facts)
        self.assertIn("amount:krw:1000억", additions)

    def test_mixed_completed_and_target_funding_does_not_invent_a_received_total(self):
        item = self.article("알파, 시리즈B 100억 유치 후 500억원 추가 투자유치 목표")
        review = funding_amount_review([item])
        self.assertTrue(review["suppress_amount"])
        self.assertEqual({claim["role"] for claim in review["claims"]}, {"round_total", "round_target"})
        self.assertFalse(any(fact.startswith(("amount:", "funding-target:")) for fact in material_event_facts([item])))

    def test_uncertain_enforcement_repeat_is_flagged_only_with_verified_prior_delivery(self):
        self.write_ledger(self.fixture["history_after"])
        # The saved 09/18 article had not yet been delivered at 08:10.
        events = deepcopy(self.fixture["history_after"])
        events.pop("event:article:f6fd1dabc8e328f718777fad", None)
        self.write_ledger(events)
        self.add_receipt(self.fixture["prior_delivery_receipt"])
        item = self.saved("575857")
        display, statuses, _, _ = self.evaluate([item])
        self.assertTrue(display)
        self.assertEqual(set(statuses.values()), {"new"})
        self.assertTrue(item.item.metadata.get("_history_duplicate_review", {}).get("prior_delivery_verified"))
        for title, snippet in (
            ("금감원, 미공개정보 이용 불공정거래 4건 검찰 고발", ""),
            ("금융당국, 미공개정보 이용 불공정거래 5건 검찰 고발", ""),
            ("금융당국, 미공개정보 이용 불공정거래 4건 검찰 고발", "금융당국은 17일 4건을 검찰 고발했다."),
            ("금융당국, 미공개정보 이용 불공정거래 4건 검찰 고발", "금융당국은 8월 16일 4건을 검찰 고발했다."),
            ("금융당국, 미공개정보 이용 불공정거래 4건 검찰 고발", "금융당국은 2025년 9월 16일 4건을 검찰 고발했다."),
            ("검찰, 미공개정보 이용 불공정거래 4건 기소", ""),
        ):
            negative = self.article(title, snippet, when=datetime.fromisoformat("2026-09-17T10:00:00+09:00"))
            self.evaluate([negative])
            self.assertNotIn("_history_duplicate_review", negative.item.metadata, title)
        late = self.article("금융당국, 미공개정보 이용 불공정거래 4건 검찰 고발", when=AS_OF)
        self.evaluate([late])
        self.assertNotIn("_history_duplicate_review", late.item.metadata)
        corrupt = deepcopy(self.fixture["prior_delivery_receipt"])
        for message in corrupt["delivery"]["messages"]:
            message["sha256"] = "wrong"
        self.add_receipt(corrupt)
        item = self.saved("575857")
        self.evaluate([item])
        self.assertNotIn("_history_duplicate_review", item.item.metadata)

    def test_actual_sent_sources_do_not_resend_just_because_identity_is_corrected(self):
        self.write_ledger(self.fixture["history_after"])
        self.add_receipt(self.fixture["delivery_receipt"])
        self.add_receipt(self.fixture["prior_delivery_receipt"])
        for fragment in ("2471684", "261872", "2026091713434429599", "20260917143831", "128579", "575857", "20260917900571", "20260917900593", "111776", "articles/176098"):
            item = self.saved(fragment)
            with self.subTest(fragment=fragment):
                self.assertFalse(self.evaluate([item], when=NEXT_DAY)[0])

    def test_missed_failure_fact_requires_verified_receipt_for_the_exact_source(self):
        events = deepcopy(self.fixture["history_after"])
        # A receipt can establish the visible failure even when an older
        # ledger did not retain the current URL/title fingerprint.
        events["event:ownership-transfer:맥쿼리측"]["observed_fingerprints"] = []
        self.write_ledger(events)
        item = self.saved("111776")
        self.assertTrue(self.evaluate([item], when=NEXT_DAY)[0])
        self.add_receipt(self.fixture["delivery_receipt"])
        self.assertFalse(self.evaluate([item], when=NEXT_DAY)[0])
        corrupt = deepcopy(self.fixture["delivery_receipt"])
        for message in corrupt["delivery"]["messages"]:
            message["sha256"] = "invalid"
        self.add_receipt(corrupt)
        self.assertTrue(self.evaluate([item], when=NEXT_DAY)[0])
        self.add_receipt(self.fixture["delivery_receipt"])
        other = self.article("맥쿼리, 누리데이터 공개매수 실패", when=NEXT_DAY)
        display, status, _, _ = self.evaluate([other], when=NEXT_DAY)
        self.assertTrue(display)
        self.assertEqual(set(status.values()), {"new"})

    def test_grounded_editorial_subject_does_not_create_a_descriptive_counterparty(self):
        actual = self.saved("articles/176098")
        self.assertEqual((actual.event_type, actual.story_role), ("governance", "analysis"))
        self.assertEqual(material_event_facts([actual]), {"status:observed"})
        for adjective in ("수상한", "논란의", "의문의", "불투명한"):
            item = self.article(f"[세종메디칼 미스터리] {adjective} 경영권 매각, 한몸처럼 움직인 세력들",
                                "세종메디칼 경영권 매각의 경과를 분석한다.")
            facts = material_event_facts([item])
            self.assertFalse(any(fact.startswith("party:") for fact in facts), adjective)
            self.assertNotIn("stage:ongoing", facts)
            self.assertNotIn("control:control_transfer", facts)
        # The series badge itself must not erase a genuinely named buyer or
        # the independent control-transfer and process facts.
        for prefix in ("", "[세종메디칼 미스터리] "):
            named_buyer = self.article(prefix + "누리파트너스, 세종메디칼 경영권 인수 추진",
                                       "누리파트너스가 세종메디칼 경영권 인수를 추진한다.")
            facts = material_event_facts([named_buyer])
            self.assertIn("party:누리파트너스", facts)
            self.assertTrue({"condition:control-transfer", "control:control_transfer", "stage:ongoing"}.issubset(facts))

    def test_correcting_actual_delivered_retrospective_does_not_resend_it(self):
        # Actual September 18 delivery recorded the adjective as the target.
        # Retain that immutable evidence; the same URL/title is already read.
        path = Path(__file__).parent / "fixtures/sep18_followup_delivered_history.json"
        self.write_ledger(json.loads(path.read_text(encoding="utf-8"))["events"])
        self.add_receipt(self.fixture["delivery_receipt"])
        item = self.saved("articles/176098")
        display, _, facts, _ = self.evaluate([item], when=NEXT_DAY)
        self.assertEqual(display, [])
        self.assertTrue(all("stage:ongoing" not in values and "party:수상한" not in values for values in facts.values()))

    def test_entity_and_filing_corrections_do_not_repeat_actual_delivered_articles(self):
        fixtures = Path(__file__).parent / "fixtures"
        saved_history = json.loads((fixtures / "sep18_followup_delivered_history.json").read_text(encoding="utf-8"))
        self.write_ledger(saved_history["events"])
        self.add_receipt(self.fixture["delivery_receipt"])
        for fixture_name, marker in (("sep18_entity_followup_raw.json", "KB국민은행"),
                                     ("sep18_entity_followup_raw.json", "인핸스"),
                                     ("sep18_filing_followup_raw.json", "")):
            with self.subTest(marker=marker or "separated filings"):
                rows = json.loads((fixtures / fixture_name).read_text(encoding="utf-8"))["items"]
                raw = []
                for row in rows:
                    if marker not in row["title"]:
                        continue
                    row["published_at"] = datetime.fromisoformat(row["published_at"])
                    raw.append(NewsItem(**row))
                self.assertTrue(raw)
                canonical, _ = _coalesce_recent_canonical_items(raw)
                items = [classify_item(item, self.queries) for item in canonical]
                self.assertEqual(self.evaluate(items, when=NEXT_DAY)[0], [])

    def test_split_filing_compatibility_needs_actual_link_and_unchanged_document(self):
        self.write_ledger(self.fixture["history_after"])
        item = self.saved("20260917900593")
        # Old observed detail alone cannot turn an unshown document into sent facts.
        self.assertTrue(self.evaluate([item], when=NEXT_DAY)[0])
        receipt = deepcopy(self.fixture["delivery_receipt"])
        for message in receipt["delivery"]["messages"]:
            message["text"] = message["text"].replace(item.item.url, "https://example.com/unrelated")
            message["sha256"] = hashlib.sha256(message["text"].encode("utf-8")).hexdigest()
        self.add_receipt(receipt)
        self.assertTrue(self.evaluate([item], when=NEXT_DAY)[0])
        self.add_receipt(self.fixture["delivery_receipt"])
        self.assertFalse(self.evaluate([item], when=NEXT_DAY)[0])
        changed = deepcopy(item)
        changed.item.title = "모티브링크 - [기재정정]타법인주식및출자증권취득결정"
        changed.item.url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260919900001"
        changed.item.metadata["receipt_no"] = "20260919900001"
        changed.item.metadata["dart_is_correction"] = True
        changed.item.metadata["transaction_value"] = "9,000,000,000"
        changed.item.metadata["transaction_material_fields"]["transaction_amount"] = "9,000,000,000"
        self.assertTrue(self.evaluate([changed], when=NEXT_DAY)[0])

    def test_bidder_withdrawal_identity_does_not_borrow_another_buyers_sent_event(self):
        item = self.article("네이버, 배달의민족 인수 철회", "네이버는 배달의민족 인수전에서 빠지기로 결정했다.")
        event_id = history_event_id(cluster_items([item])[0])
        self.assertEqual(event_id, "event:bidder-withdrawal:네이버|우아한형제들:acquisition")
        self.write_ledger({"event:alias:우버딜리버리히어로|acquisition": {
            "first_seen": (AS_OF - timedelta(days=1)).isoformat(),
            "last_sent": (AS_OF - timedelta(days=1)).isoformat(),
            "facts": ["status:failed"],
        }})
        display, status, _, _ = self.evaluate([item])
        self.assertIn(event_id, display)
        self.assertEqual(status[event_id], "new")


if __name__ == "__main__":
    unittest.main()
