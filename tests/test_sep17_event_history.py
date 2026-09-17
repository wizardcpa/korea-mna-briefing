"""September 17 source regressions; operational delivery state stays untouched."""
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
    _capital_market_status_facts, _material_additions,
    evaluate_event_history, history_event_id, material_event_facts,
)
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.taxonomy import is_regulatory_application_withdrawal, is_transaction_enforcement_coverage


AS_OF = datetime(2026, 9, 17, 8, 13, tzinfo=timezone(timedelta(hours=9)))
FIXTURE = Path(__file__).parent / "fixtures/sep17_history_raw.json"


class September17EventHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name) / "events.json"
        self.receipts = Path(self.temp.name) / "receipts"
        self.receipt_path = self.receipts / "2026-09-16/receipt.json"
        self.receipt_path.parent.mkdir(parents=True)
        self.ledger.write_text(json.dumps({"version": 1,
            "events": self.fixture["history_before"]}, ensure_ascii=False), encoding="utf-8")
        self.write_receipt(deepcopy(self.fixture["delivery_receipt"]))

    def write_receipt(self, receipt):
        self.receipt_path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")

    def saved(self, fragment):
        rows = [deepcopy(row) for row in self.fixture["items"] if fragment in row["url"]]
        self.assertTrue(rows, fragment)
        for row in rows:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
        merged, _ = _coalesce_recent_canonical_items([NewsItem(**row) for row in rows])
        self.assertEqual(len(merged), 1)
        return classify_item(merged[0], self.queries)

    def article(self, title, snippet="", index=0):
        return classify_item(NewsItem(title, f"https://example.com/sep17/{index}",
            "example.com", AS_OF, snippet, "naver_news"), self.queries)

    def evaluate(self, articles):
        before = self.ledger.read_bytes()
        deltas = {}
        result = evaluate_event_history(articles, self.ledger, as_of=AS_OF,
            receipt_dir=self.receipts, fact_deltas=deltas)
        self.assertEqual(before, self.ledger.read_bytes())
        return (*result, deltas)

    def test_kyobo_legal_names_and_news_short_names_share_sent_merger(self):
        rows = [self.saved(part) for part in ["100173", "522626", "sentv202609160138"]]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertEqual(event_id, "event:deal:교보라이프플래닛생명|교보생명|merger")
        display, statuses, _, _ = self.evaluate(rows)
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        actual_close = self.article("교보생명, 라이프플래닛 합병 완료…거래 종결")
        display, statuses, _, _ = self.evaluate([actual_close])
        self.assertIn(event_id, display)
        self.assertEqual(statuses[event_id], "updated")

    def test_timeworld_synonymous_response_uses_visible_receipt_evidence(self):
        current = self.saved("815277")
        previous = self.saved("747792")
        self.assertIn("status:unconfirmed", material_event_facts([previous]))
        display, statuses, _, deltas = self.evaluate([current])
        event_id = history_event_id(cluster_items([current])[0])
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertEqual(deltas[event_id], [])

    def test_first_disclaimer_without_verified_prior_delivery_remains_material(self):
        current = self.saved("815277")
        original = deepcopy(self.fixture["delivery_receipt"])
        for kind in ["future", "wrong-hash", "different-url", "hidden-related-title"]:
            receipt = deepcopy(original)
            if kind == "future":
                receipt["sent_at"] = (AS_OF + timedelta(seconds=1)).isoformat()
            else:
                for message in receipt["delivery"]["messages"]:
                    if kind == "wrong-hash":
                        message["sha256"] = "invalid"
                        continue
                    text = message["text"]
                    if kind == "different-url":
                        text = text.replace("http://www.newsprime.co.kr/news/article.html?no=747792", "https://example.com/unrelated")
                    else:
                        text = text.replace('5. <a href="http://www.newsprime.co.kr/news/article.html?no=747792">', '- <a href="http://www.newsprime.co.kr/news/article.html?no=747792">')
                    message["text"] = text
                    message["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
            self.write_receipt(receipt)
            with self.subTest(kind=kind):
                self.assertTrue(self.evaluate([current])[0])

    def test_timeworld_actual_new_steps_remain_eligible(self):
        for title in ["새투자사, 갤러리아타임월드 인수전 참여",
                      "갤러리아타임월드 매각 본계약 체결",
                      "갤러리아타임월드 매각 재추진…입찰 재개"]:
            with self.subTest(title=title):
                self.assertTrue(self.evaluate([self.article(title)])[0])

    def test_kbi_application_withdrawal_is_not_spa_termination(self):
        item = self.saved("638043")
        self.assertEqual(item.deal_status, "process")
        self.assertNotEqual(item.stage, "딜 무산/후속")
        facts = material_event_facts([item])
        self.assertIn("status:regulatory-application-withdrawn", facts)
        self.assertNotIn("status:failed", facts)
        self.assertIn('협의 지속', item.item.title)
        self.assertTrue(is_relevant(item.item, item))

    def test_withdrawn_application_does_not_mask_actual_later_spa_failure(self):
        for title in ["상상인저축은행 승인신청 철회…KBI 인수 계약 해제 확정",
                      "상상인저축은행 승인신청 철회…KBI 인수 계약 해지 확정",
                      "상상인저축은행 매각 최종 무산…KBI 협상 결렬됐다"]:
            with self.subTest(title=title):
                self.assertFalse(is_regulatory_application_withdrawal(title))
                self.assertIn("status:failed", material_event_facts([self.article(title)]))
        title = '상상인저축은행 승인신청 철회…KBI 협상 안갯속'
        terminated = self.article(title, 'KBI그룹은 이번 상상인저축은행 주식매매계약을 해지했다고 16일 밝혔다.')
        self.assertEqual(terminated.deal_status, "failed")
        self.assertIn("status:failed", material_event_facts([terminated]))
        for snippet in [
            'KBI그룹은 주식매매계약 자체가 해지된 것은 아니며 21일까지 협의를 이어간다고 밝혔다.',
            'KBI그룹의 주식매매계약 해지 가능성도 남아 있다.',
            'KBI그룹은 지난해 다른 은행 인수 계약을 해지했다고 밝혔다.',
            '다른그룹은 다른저축은행의 주식매매계약을 해지했다고 밝혔다.',
        ]:
            with self.subTest(snippet=snippet):
                ongoing = self.article(title, snippet)
                self.assertEqual(ongoing.deal_status, "process")
                self.assertNotIn("status:failed", material_event_facts([ongoing]))

    def test_dabio_registration_filing_is_its_own_issuer_milestone(self):
        item = self.saved("02774886645580776")
        event_id = history_event_id(cluster_items([item])[0])
        self.assertEqual(event_id, "event:capital-market:다비오:ipo")
        facts = material_event_facts([item])
        self.assertIn("status:ipo-registration-filed", facts)
        self.assertNotIn("status:ipo-approved", facts)
        self.assertIn("status:ipo-registration-filed", _material_additions(facts, {"status:ipo-approved"}))
        self.assertEqual(_material_additions({"status:ipo-approved"}, facts), set())
        self.assertIn("status:ipo-listed", _material_additions({"status:ipo-listed"}, facts))

    def test_registration_plans_requests_and_non_ipo_filings_are_not_achieved_ipo_steps(self):
        for title in ["다비오, 증권신고서 제출 예정", "다비오, 증권신고서 제출 검토",
                      "다비오, 증권신고서 제출하지 않았다", "다비오, 정정신고서 제출 요구"]:
            with self.subTest(title=title):
                self.assertNotIn("status:ipo-registration-filed", _capital_market_status_facts(title))
        non_ipo = self.article("알파, 유상증자 증권신고서 제출…운영자금 확보")
        self.assertNotIn("status:ipo-registration-filed", material_event_facts([non_ipo]))

    def test_actual_sent_registration_title_suppresses_later_new_url_only_after_delivery(self):
        receipt = deepcopy(self.fixture["subsequent_delivery_receipt"])
        self.write_receipt(receipt)
        repeated = self.article("다비오, 증권신고서 제출…코스닥 IPO 추진", index=50)
        # The Sept. 17 delivery cannot leak into its own earlier replay.
        self.assertTrue(self.evaluate([repeated])[0])
        later = AS_OF + timedelta(days=1)
        before = self.ledger.read_bytes()
        display, statuses, _ = evaluate_event_history([repeated], self.ledger,
            as_of=later, receipt_dir=self.receipts)
        self.assertEqual(display, [])
        self.assertEqual(statuses["event:capital-market:다비오:ipo"], "unchanged")
        self.assertEqual(self.ledger.read_bytes(), before)
        listed = self.article("다비오, 코스닥 상장 완료…거래 개시", index=51)
        self.assertTrue(evaluate_event_history([listed], self.ledger,
            as_of=later, receipt_dir=self.receipts)[0])

    def test_neoauto_correction_request_is_not_a_confirmed_transaction(self):
        item = self.saved("20260916100004")
        facts = material_event_facts([item])
        self.assertIn("status:filing-correction-requested", facts)
        self.assertNotIn("stage:confirmed", facts)
        self.assertNotIn("status:contract", facts)
        self.assertEqual(item.deal_status, "review")
        self.assertTrue(is_relevant(item.item, item))

    def test_graphy_real_full_completion_follows_corrected_partial_completion(self):
        item = self.saved("20260916000724")
        display, statuses, _, deltas = self.evaluate([item])
        event_id = "event:deal:그래피|레이|acquisition"
        self.assertIn(event_id, display)
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:completed", deltas[event_id])

    def test_wontech_distinct_filing_terms_survive_identical_report_titles(self):
        previous, current = self.saved("20260915900482"), self.saved("20260916900255")
        self.assertEqual(previous.item.title, current.item.title)
        before = previous.item.metadata["transaction_material_fields"]
        after = current.item.metadata["transaction_material_fields"]
        for key in ["transaction_amount", "share_count", "holding_ratio", "closing_date"]:
            self.assertNotEqual(before[key], after[key])
        self.assertTrue(self.evaluate([current])[0])

    def test_naver_investment_plan_is_not_a_completed_deal(self):
        for fragment in ["A202609160274", "1691058"]:
            item = self.saved(fragment)
            self.assertNotEqual(item.deal_status, "completed")
            self.assertNotIn("status:completed", material_event_facts([item]))
            self.assertNotIn("status:contract", material_event_facts([item]))

    def test_naver_alias_carries_only_the_actual_delivered_project_provenance(self):
        history = deepcopy(self.fixture["naver_sent_history"])
        self.ledger.write_text(json.dumps({"version": 1, "events": history}, ensure_ascii=False), encoding="utf-8")
        new_url = self.article("네이버, 거린에너지 진도 216MW 태양광 사업 지분 투자", index=75)
        event_id = history_event_id(cluster_items([new_url])[0])
        self.assertEqual(event_id, "event:alias:네이버진도그린태양광|strategic-stake")
        later = AS_OF + timedelta(days=1)
        self.assertEqual(evaluate_event_history([new_url], self.ledger, as_of=later,
            receipt_dir=self.receipts)[0], [])
        for entry in history.values():
            entry["observed_url_hashes"] = []
        self.ledger.write_text(json.dumps({"version": 1, "events": history}, ensure_ascii=False), encoding="utf-8")
        self.assertIn(event_id, evaluate_event_history([new_url], self.ledger,
            as_of=later, receipt_dir=self.receipts)[0])

    def test_actual_regulatory_batch_stores_enforcement_instead_of_background_deals(self):
        raw = json.loads((FIXTURE.parent / "sep17_enforcement_raw.json").read_text(encoding="utf-8"))["items"]
        merged, _ = _coalesce_recent_canonical_items([NewsItem(**{
            **deepcopy(row), "published_at": datetime.fromisoformat(row["published_at"]),
        }) for row in raw])
        rows = [classify_item(item, self.queries) for item in merged]
        rows = [row for row in rows if is_transaction_enforcement_coverage(row.item.title, row.item.raw_snippet)]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertEqual(event_id, "event:enforcement:ssc:2026-09-16:insider-information:meeting-16:cases-4")
        facts = material_event_facts(clusters[0])
        self.assertIn("status:regulatory-enforcement", facts)
        self.assertIn("status:regulatory-criminal-referral", facts)
        self.assertFalse(any(fact.startswith(("price:", "stage:", "party:", "control:")) for fact in facts), facts)
        self.assertFalse(facts.intersection({"status:failed", "status:completed", "status:contract", "status:tender-offer"}), facts)
        self.ledger.write_text(json.dumps({"version": 1, "events": {event_id: {
            "facts": sorted(facts), "observed_facts": sorted(facts), "facts_schema_version": 4,
            "last_seen": AS_OF.isoformat(), "last_sent": AS_OF.isoformat(),
        }}}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.evaluate(rows)[0], [])

    def test_regulatory_proposal_does_not_record_an_executed_enforcement_action(self):
        proposed = self.article("증선위, 미공개정보 이용 혐의 검찰 고발 검토",
            "공개매수와 계약 취소 정보를 이용했다는 의혹을 조사한다.")
        self.assertEqual(material_event_facts([proposed]), {"status:observed"})
        fine = self.article("증선위, 미공개정보 이용 4건 과징금 부과",
            "기업 인수 관련 미공개정보를 이용한 불공정거래를 제재했다.")
        self.assertEqual(material_event_facts([fine]), {"status:regulatory-enforcement", "status:regulatory-fine"})

    def test_delivered_regulatory_title_repairs_only_the_proven_legacy_batch(self):
        raw = json.loads((FIXTURE.parent / "sep17_enforcement_raw.json").read_text(encoding="utf-8"))["items"]
        snippet = " ".join(dict.fromkeys(row["raw_snippet"] for row in raw if "2626442" in row["url"]))
        repeated = self.article("증선위, 미공개정보 이용 4건 검찰 고발…시장 질서 확립", snippet, index=89)
        repeated.item.published_at = AS_OF + timedelta(days=1)
        event_id = history_event_id(cluster_items([repeated])[0])
        self.assertEqual(event_id, "event:enforcement:ssc:2026-09-16:insider-information:meeting-16:cases-4")
        history = deepcopy(self.fixture["enforcement_sent_history"])
        self.ledger.write_text(json.dumps({"version": 1, "events": history}, ensure_ascii=False), encoding="utf-8")
        receipt = deepcopy(self.fixture["subsequent_delivery_receipt"])
        self.write_receipt(receipt)
        before = self.ledger.read_bytes()
        display, statuses, _ = evaluate_event_history([repeated], self.ledger,
            as_of=repeated.item.published_at, receipt_dir=self.receipts)
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertEqual(self.ledger.read_bytes(), before)
        # A different commission meeting must not inherit the old agency ID.
        different = self.article(repeated.item.title, snippet.replace("제16차", "제17차"), index=90)
        different.item.published_at = repeated.item.published_at
        self.assertTrue(evaluate_event_history([different], self.ledger,
            as_of=different.item.published_at, receipt_dir=self.receipts)[0])
        for message in receipt["delivery"]["messages"]:
            message["sha256"] = "invalid"
        self.write_receipt(receipt)
        self.assertTrue(evaluate_event_history([repeated], self.ledger,
            as_of=repeated.item.published_at, receipt_dir=self.receipts)[0])
        self.write_receipt(self.fixture["subsequent_delivery_receipt"])
        history["event:ownership-transfer:증선위"]["observed_url_hashes"] = []
        self.ledger.write_text(json.dumps({"version": 1, "events": history}, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(evaluate_event_history([repeated], self.ledger,
            as_of=repeated.item.published_at, receipt_dir=self.receipts)[0])


if __name__ == "__main__":
    unittest.main()
