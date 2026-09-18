"""Current assertions, conditional plans and background are different events."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.transaction_evidence import (
    confirmed_contract_clauses, failure_is_transaction_outcome,
    headline_is_operational_investment, is_bidder_withdrawal,
)


class September18ClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        rows = json.loads((Path(__file__).parent / "fixtures/sep18_classification_raw.json").read_text(encoding="utf-8"))["items"]
        items = []
        for row in rows:
            row = deepcopy(row)
            row["published_at"] = datetime.fromisoformat(row["published_at"]) if row.get("published_at") else None
            items.append(NewsItem(**row))
        cls.saved = _coalesce_recent_canonical_items(items)[0]

    def article(self, title, snippet="", origin="news_search"):
        return classify_item(NewsItem(title, "https://example.com/deal", "Example", raw_snippet=snippet, origin=origin), self.config)

    def saved_article(self, fragment):
        matches = [x for x in self.saved if fragment in x.url]
        self.assertEqual(len(matches), 1, fragment)
        return classify_item(deepcopy(matches[0]), self.config)

    def test_actual_central_bank_sales_are_not_ma(self):
        for fragment in ("4435498", "409777"):
            with self.subTest(fragment=fragment):
                c = self.saved_article(fragment)
                self.assertFalse(is_relevant(c.item, c))
                self.assertNotEqual(c.event_type, "mna")

    def test_business_transfer_launch_is_not_a_signed_contract(self):
        for fragment in ("2471684", "169222"):
            with self.subTest(fragment=fragment):
                c = self.saved_article(fragment)
                self.assertEqual(c.deal_status, "process")
                self.assertTrue(is_relevant(c.item, c))

    def test_recovered_bundle_title_remains_a_sale_process(self):
        raw = json.loads((Path(__file__).parent / "fixtures/sep18_identity_raw.json").read_text(encoding="utf-8"))["items"]
        rows = []
        for row in raw:
            if "613635" not in row["url"]:
                continue
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            rows.append(NewsItem(**row))
        self.assertTrue(rows)
        item = _coalesce_recent_canonical_items(rows)[0][0]
        item.title = "\ufeff홈플러스, 67개 대형마트·본사·온라인 '통매각'… 19개 폐점점포 부동산도 처분 - 메디컬투데이"
        c = classify_item(item, self.config)
        self.assertTrue(is_relevant(item, c))
        self.assertEqual(c.event_type, "mna")
        self.assertEqual(c.deal_status, "process")
        self.assertFalse(confirmed_contract_clauses(item.title, item.raw_snippet))
        # A title-only bundle must not depend on which snippet a portal chose.
        c = self.article(item.title)
        self.assertTrue(is_relevant(c.item, c))
        self.assertEqual(c.deal_status, "process")
        for title in ("홈플러스, 대형마트 19개 점포 부동산 통매각", "홈플러스, 폐점 점포·본사 사옥 통매각"):
            c = self.article(title)
            self.assertFalse(is_relevant(c.item, c), title)

    def test_operating_capex_cannot_be_acquisition_representative(self):
        c = self.saved_article("350363")
        self.assertFalse(is_relevant(c.item, c))
        self.assertEqual(c.event_type, "non_deal")

    def test_strategy_failure_is_not_cancelled_share_transfer(self):
        c = self.saved_article("jung-un-ho")
        self.assertNotEqual(c.deal_status, "failed")
        self.assertFalse(failure_is_transaction_outcome(c.item.title, c.item.raw_snippet))

    def test_failed_tender_result_is_failure(self):
        c = self.saved_article("111776")
        self.assertTrue(is_relevant(c.item, c))
        self.assertEqual(c.deal_status, "failed")

    def test_tender_offer_committee_milestone_is_governance(self):
        c = self.article("의무공개매수 정무위 소위 통과…공개매수 대상 ‘50%+1주’")
        self.assertEqual(c.event_type, "governance")
        self.assertTrue(is_relevant(c.item, c))
        self.assertNotEqual(c.deal_status, "signed")

    def test_infrastructure_bank_fundraising_is_not_startup(self):
        c = self.saved_article("202609171503266480108968")
        self.assertNotEqual(c.event_type, "startup_funding")
        self.assertFalse(is_relevant(c.item, c))

    def test_program_selection_does_not_reannounce_seed_round(self):
        c = self.saved_article("340818")
        self.assertFalse(is_relevant(c.item, c))
        self.assertNotEqual(c.event_type, "startup_funding")

    def test_bidder_withdrawals_keep_current_event_type(self):
        for item in self.saved:
            if "네이버" not in item.title or not any(t in item.title for t in ("배민", "우아한형제들")):
                continue
            if not is_bidder_withdrawal(item.title):
                continue
            with self.subTest(title=item.title):
                c = classify_item(deepcopy(item), self.config)
                self.assertEqual(c.event_type, "mna")
                self.assertEqual(c.deal_status, "failed")
                self.assertTrue(is_relevant(c.item, c))

    def test_bidder_abandonment_wording_and_modality(self):
        for title in ("네이버, 배달의민족 지분 인수 없던 일로…경영환경 변화", "네이버, 배민 인수 검토했다가 접었다", "네이버, 배민 인수 의향 철회"):
            with self.subTest(title=title):
                c = self.article(title, "네이버는 과거 지분 19.9% 참여를 검토했다. 우버는 내년 인수를 완료할 예정이다.")
                self.assertEqual(c.event_type, "mna")
                self.assertEqual(c.deal_status, "failed")
                self.assertTrue(failure_is_transaction_outcome(title))
        for title in ("네이버, 배민 인수 철회하지 않는다", "네이버, 배민 인수 철회설 부인", "노조, 네이버에 배민 인수 철회 요구", "네이버, 배민 인수 철회 가능성"):
            self.assertFalse(failure_is_transaction_outcome(title), title)

    def test_fundraising_target_word_order_preserves_process(self):
        for title in ("알파, 시리즈B 투자유치 목표 500억원", "알파, 시리즈B 500억원 투자 유치에 나선다", "알파, 시리즈B 500억원 투자 유치 속도낸다"):
            c = self.article(title, "한국 스타트업 알파의 투자 라운드다.")
            self.assertEqual(c.event_type, "startup_funding", title)
            self.assertEqual(c.deal_status, "process", title)

    def test_signed_business_transfer_and_filings_remain(self):
        for title, snippet, origin in (
            ("알파, 베타 영업양수도 계약 체결", "알파가 베타 사업부를 인수하는 영업양수도 계약을 체결했다.", "news_search"),
            ("알파 - 주요사항보고서(영업양수결정)", "", "dart"),
            ("알파, 베타 인수 완료", "인수자금 마련을 위해 회사채를 발행했다.", "news_search"),
        ):
            with self.subTest(title=title):
                c = self.article(title, snippet, origin)
                self.assertEqual(c.event_type, "mna")
                self.assertTrue(is_relevant(c.item, c))

    def test_company_deal_is_not_excluded_for_bond_financing(self):
        for title in ("알파, 베타 인수 계약…회사채 발행으로 자금 조달", "알파, 회사채 발행해 베타 인수 추진"):
            c = self.article(title)
            self.assertTrue(is_relevant(c.item, c), title)

    def test_new_funding_alongside_tips_is_retained(self):
        for title in ("알파, 20억원 시드 투자 유치·팁스 선정", "알파, 프리팁스 선정 이어 20억원 투자 유치"):
            c = self.article(title, "한국 스타트업 알파가 베타벤처스로부터 20억원을 투자받았다.")
            self.assertEqual(c.event_type, "startup_funding", title)
            self.assertTrue(is_relevant(c.item, c), title)

    def test_data_center_startup_raise_is_distinct_from_project_debt(self):
        c = self.article("데이터센터 스타트업 알파, 100억원 시리즈 A 투자 유치", "알파는 한국 스타트업으로 베타벤처스로부터 투자받았다.")
        self.assertEqual(c.event_type, "startup_funding")
        self.assertTrue(is_relevant(c.item, c))

    def test_current_contract_clauses_require_an_assertion(self):
        positives = ("알파, 베타 인수 계약 체결", "알파가 베타 인수 계약을 체결했다. 거래 종결은 내년 예정이다.", "알파가 베타 인수 본계약을 체결했고 내년 인수를 완료할 예정이다.", "알파가 베타 인수 계약을 체결했고 승인되지 않으면 해제된다.", "알파가 베타 인수 계약을 체결했다. 감마는 델타 인수 계약을 체결하지 않았다.", "과거 협상이 무산됐지만 이번에 알파가 베타 인수 계약을 체결했다.")
        negatives = ("매각 계약이 체결되면 회생계획안을 제출한다", "매각 계약이 체결될 경우 매각대금을 반영한다", "알파, 베타 인수 계약 체결 예정", "알파가 지난 7월 베타 인수 계약을 체결했다", "알파가 베타 인수 계약을 체결한 사실이 없다", "알파, 베타 인수 계약 체결 여부 검토")
        for text in positives:
            self.assertTrue(confirmed_contract_clauses(text), text)
        for text in negatives:
            self.assertFalse(confirmed_contract_clauses(text), text)

    def test_failure_claims_separate_risk_and_assessment(self):
        for text in ("알파의 베타 공개매수 실패…매수 수량 0주", "알파, 베타 인수 계약 취소", "알파, 베타 인수 추진 철회"):
            self.assertTrue(failure_is_transaction_outcome(text), text)
        for text in ("알파의 베타 인수 실패 우려", "알파의 베타 인수 실패하면 주가 하락", "알파 인수자금 조달 실패", "베타를 통한 사업 다각화가 무산된 셈이다", "알파가 지난해 베타 인수에 실패했다", "베타 인수 철회 요구"):
            self.assertFalse(failure_is_transaction_outcome(text), text)

    def test_approval_revocation_and_deposit_loss_require_final_outcomes(self):
        for text in ("방미통위, YTN 최대주주 변경 승인 취소 결정", "알파, 베타 인수 계약금 반환 불가 결정"):
            self.assertTrue(failure_is_transaction_outcome(text), text)
        for text in ("대구백화점 지분거래일 또 연기…매각 무산되나", "성원에너텍 매각 무산될 수 있다", "YTN 최대주주 변경 승인 취소 요구", "YTN 최대주주 변경 승인 취소 예정", "YTN 최대주주 변경 승인 취소설 부인", "알파, 베타 인수 계약금 반환 불가 여부 검토"):
            self.assertFalse(failure_is_transaction_outcome(text), text)

    def test_factory_acquisition_is_not_own_capex(self):
        for title in ("알파, 베타 공장 1000억원에 인수", "알파, 공장에 1000억 투자…베타 인수 계약 체결"):
            self.assertFalse(headline_is_operational_investment(title), title)


if __name__ == "__main__":
    unittest.main()
