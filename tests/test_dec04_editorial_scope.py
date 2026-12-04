"""Distinguish contracts from mandates, real estate and unrelated financing."""
import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, material_event_facts
from newsclipper.event_semantics import is_funding_program_cumulative_result
from newsclipper.issues import funding_amount_review
from newsclipper.models import NewsItem
from newsclipper.property_assets import is_property_asset_headline, is_property_only_report
from newsclipper.renderers import _telegram_filing_label
from newsclipper.repair_event_ledger import apply_correction_plan

ROOT = Path(__file__).resolve().parents[1]
DAY = datetime.fromisoformat("2026-12-05T08:00:00+09:00")


class ScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", **kwargs):
        item = NewsItem(title, "https://example.org/" + title, "example.org", DAY, snippet, **kwargs)
        return classify_item(item, self.queries)

    def test_mandate_is_not_a_bid_to_buy_the_manager(self):
        for text in ["미래에셋운용, 서금원 OCIO 우선협상대상자 선정",
                     "한빛운용, 서금원 위탁투자 우선협상대상자 선정"]:
            row = self.row(text)
            reasons = {}
            self.assertFalse(is_relevant(row.item, row, exclusion_reasons=reasons))
            self.assertEqual(reasons[id(row)], "investment_management_mandate")
        row = self.row("한빛운용 경영권 매각 우선협상대상자 선정…OCIO 사업 강화")
        self.assertTrue(is_relevant(row.item, row))

    def test_asset_and_recipient_are_distinct(self):
        self.assertTrue(is_property_asset_headline("한화손보 서소문 사옥 계열 리츠에 815억원 매각 추진"))
        self.assertFalse(is_property_asset_headline("라닉스, 경영권 매각 추진…논현동 사옥도 매각"))
        text = "운용사, 성수동 펀드 721억에 모회사 매각"
        self.assertFalse(is_property_only_report(text))
        self.assertTrue(is_property_only_report(text, "사모부동산펀드의 서울 성수동 자산을 모회사에 넘긴다"))
        self.assertTrue(is_property_only_report("제주 개발 매각 추진", "프로젝트가 매각 협상에 올랐다. 공사가 중단됐다."))
        self.assertFalse(is_property_only_report("제주 시행사 지분 매각 추진", "프로젝트가 매각 협상에 올랐다. 공사가 중단됐다."))

    def test_program_total_but_not_an_identified_member(self):
        lead = "경기 AI 클러스터, 242억 원 이상 투자 유치"
        snippet = "5개 거점과 기업지원센터를 운영한다."
        self.assertTrue(is_funding_program_cumulative_result(lead, snippet))
        self.assertFalse(is_funding_program_cumulative_result("경기 AI 클러스터 입주사 한빛, 24억 투자 유치", snippet))

    def test_roundup_preserves_original_and_separates_guarantee(self):
        title = "로커스, 100억원 투자 유치…스테리, 10억원 규모 보증 지원"
        row = self.row(title, "스테리는 지원 대상으로 선정됐고, 로커스는 100억원 투자를 유치했다.")
        self.assertEqual(row.item.metadata["roundup_source_title"], title)
        self.assertNotIn("스테리", row.item.title + row.item.raw_snippet)
        facts = material_event_facts([row])
        self.assertIn("amount:krw:100억", facts)
        self.assertNotIn("amount:krw:10억", facts)
        self.assertFalse(funding_amount_review([row]).get("suppress_amount"))
        other = self.row("로커스, 150억원 투자 유치")
        review = funding_amount_review([row, other])
        self.assertIn("round_total:krw", review["conflicting_roles"])
        self.assertEqual(review["review_scope"], "event")
        self.assertFalse(review["safe_to_publish_without_amount"])

    def test_same_issuer_guarantee_is_not_a_second_round(self):
        row = self.row("로커스, 100억원 투자 유치…10억원 규모 보증 지원")
        self.assertFalse(funding_amount_review([row]).get("suppress_amount"))
        self.assertNotIn("amount:krw:10억", material_event_facts([row]))

    def test_dispute_is_governance_but_new_contract_stays_a_deal(self):
        dispute = "경영권 분쟁 중 배임 의혹을 제기했다."
        self.assertEqual(self.row("타이드스퀘어 매각 놓고 공방", dispute).event_type, "governance")
        self.assertEqual(self.row("타이드스퀘어 매각 계약 체결…가격 공방", dispute).event_type, "mna")

    def test_merger_departure_is_personnel_evidence_only(self):
        fact = "condition:merger-lead-departure:김형년"
        row = self.row("두나무-네이버파이낸셜, 합병 무산될까…김형년 부회장 사임")
        self.assertIn(fact, material_event_facts([row]))
        for title in ["합병 심사 중 김형년 부회장 사임설 부인",
                      "합병 심사 지연에 김형년 부회장 사퇴 요구",
                      "김형년 부회장 사임…지난해 합병 회고"]:
            self.assertNotIn(fact, material_event_facts([self.row(title)]))

    def test_filing_label_requires_affirmative_current_text(self):
        for after, expected in [
            ("합병계약을 해지하고 이사회 결의를 취소하였음", "합병 결정 취소"),
            ("합병계약을 해지할 경우", "합병 결정"),
            ("해당 사항 없음", "합병 결정"),
        ]:
            changes = [{"item": "합병결정 취소에 관한 사항", "before": "합병계약을 해지하였음", "after": after}]
            row = self.row("한빛스팩 - [기재정정]주요사항보고서(회사합병결정)", origin="dart",
                           metadata={"dart_correction_changes": changes})
            self.assertEqual(_telegram_filing_label(row), expected)

    def test_receipt_backed_correction_preserves_delivery_and_allows_real_closing(self):
        plan_path = ROOT / "config/ledger-corrections/2026-12-04-comparison-evidence.json"
        changes = json.loads(plan_path.read_text(encoding="utf8"))["changes"]
        original = {c["event_id"]: c["before"] for c in changes if c["before"]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps({"version": 1, "events": original}), encoding="utf8")
            apply_correction_plan(path, plan_path, evidence_root=ROOT, apply=True)
            self.assertTrue(apply_correction_plan(path, plan_path, evidence_root=ROOT)["already_applied"])
            fixed = json.loads(path.read_text(encoding="utf8"))["events"]
            self.assertEqual(sorted(v["last_sent"] for v in original.values()), sorted(v["last_sent"] for v in fixed.values()))
            self.assertEqual(fixed["event:ownership-transfer:11번가"]["observed_url_hashes"],
                             original["event:ownership-transfer:11번"]["observed_url_hashes"])
            key = "event:alias:네이버두나무|regulatory"
            self.assertEqual(fixed[key]["facts"], original[key]["facts"])
            self.assertIn("status:completed", fixed[key]["reviewed_comparison_excluded_facts"])
            for name, value in (("상상인증권", "2000억원"), ("라닉스", "350억원")):
                event = "event:ownership-transfer:" + name
                self.assertEqual(fixed[event]["facts"], original[event]["facts"])
                self.assertNotIn("price:" + value, fixed[event]["observed_facts"])
            row = self.row("네이버파이낸셜·두나무 기업결합 심사 통과…주식교환 완료", "양사는 거래 종결을 발표했다.")
            delta = {}
            display, statuses, _ = evaluate_event_history([row], path, as_of=DAY, fact_deltas=delta,
                                                           receipt_dir=Path(directory) / "receipts")
            self.assertTrue(display)
            self.assertEqual(statuses[key], "updated")
            self.assertIn("status:completed", delta[key])
