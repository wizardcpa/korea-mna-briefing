"""Transaction context and cross-day comparisons from the December 9-10 briefings."""
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _material_additions,
    _normalize_material_text,
    _price_facts,
    _signed_foreign_contract_recap,
    _status_facts,
    material_event_facts,
)
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_title_facts

DAY = datetime.fromisoformat("2026-12-10T07:00:00+09:00")


class TransactionFactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://example.org/report", "보도", DAY,
                                      snippet, "naver_news"), self.queries)

    def test_balance_sheet_figures_are_not_consideration(self):
        for title in (
            "대동, 경영권 매각 카드 꺼냈다…1년 내 만기 8500억",
            "농기계 1위 대동이 어쩌다…1조 빚에 경영권 매각까지 검토",
            "웅진, 렉스필드CC 편입 때 961억 회계이익...2년도 안 돼 매각 추진",
            "지분가치 575억원…한화갤러리아, 에프지코리아 구주 매각·신주 발행 병행",
            "한빛, 영업이익 약 100억원…자회사 매각 결정",
            "누리, 한빛 인수…차입금 1억 달러",
        ):
            with self.subTest(title=title):
                self.assertFalse(_price_facts(title))
                shown = _telegram_title_facts(self.row(title), title)
                self.assertFalse(any(f.startswith("price:") for f in shown))
        self.assertEqual(_price_facts("차입금 100억원인 한빛을 520억원에 인수"), {"price:520억원"})

    def test_tender_demand_is_neither_an_offer_nor_a_denial_of_the_purchase(self):
        title = '자본시장대전환위 "유진의 다올證 100% 인수 요구설, 사실무근"'
        reply = self.row(title)
        conditional = self.row("100% 공개매수 요구하면 무산될 수도... 유진·다올證 M&A 내년 초 윤곽")
        self.assertEqual(material_event_facts([conditional]), {"status:observed"})
        self.assertEqual(material_event_facts([reply, conditional]), {"condition:tender-demand-denied"})
        self.assertEqual(_telegram_title_facts(reply, title), {"condition:tender-demand-denied"})
        announced = self.row("유진투자증권, 다올투자증권 공개매수 개시")
        self.assertIn("status:tender-offer", material_event_facts([reply, announced]))

    def test_future_clearance_and_actual_regulatory_decisions(self):
        for text in ("주주총회의 합병 승인과 각국의 기업결합 심사 등을 거쳐 내년 3분기 중 인수를 마무리할 계획이다.",
                     "각국 기업결합 승인 등 선행조건 충족을 전제로 거래를 완료한다."):
            self.assertFalse({"status:regulatory-approved", "status:regulatory-review"}
                             & _status_facts(_normalize_material_text(text)))
        self.assertIn("status:regulatory-approved", _status_facts("공정위기업결합승인결정"))
        self.assertIn("status:regulatory-review", _status_facts("공정위기업결합심사착수"))

    def test_estimate_before_a_separate_signing_is_not_another_price(self):
        estimate = self.row("삼성전자, 모덱서스 인수 추진…20조원 규모", "인수가 성사되면 역대 최대가 된다.")
        signed = self.row("삼성전자, 모덱서스 19조원에 인수 계약 체결")
        facts = material_event_facts([estimate, signed])
        self.assertIn("price:19조원", facts)
        self.assertNotIn("price:20조원", facts)

    def test_signed_foreign_coverage_keeps_real_changes(self):
        prior = {"last_sent": DAY.isoformat(), "facts": ["status:contract", "party:삼성전자", "price:19조원"],
                 "observed_facts": ["stake-ratio:100", "party:삼전"]}
        current = {"party:삼성", "party:삼전", "party:삼성전자", "price:19조원", "price:19.2조원",
                   "price:145억달러", "status:contract", "stake-ratio:100"}
        lead = self.row("삼성전자, 모덱서스 지분 100% 인수", "모덱서스 지분 100%를 144억6000만 달러(약 19조200억원)에 현금 취득한다.")
        recap = _signed_foreign_contract_recap(current, prior, [lead])
        baseline = set(prior["facts"]) | recap
        self.assertFalse(_material_additions(current, baseline))
        changes = {"status:completed", "status:regulatory-approved", "party:새빛", "stake-ratio:85"}
        self.assertEqual(_material_additions(current | changes, baseline), changes)
        for price in ("price:25조원", "price:19.0881조원"):
            self.assertFalse(_signed_foreign_contract_recap(current | {price}, prior, [lead]))
        revision = self.row(lead.item.title, lead.item.raw_snippet + " 인수가를 상향 조정했다.")
        self.assertFalse(_signed_foreign_contract_recap(current, prior, [revision]))
        self.assertFalse(_signed_foreign_contract_recap(current, prior, [self.row(lead.item.title)]))
        self.assertFalse(_signed_foreign_contract_recap(current - {"party:삼성전자"}, prior, [lead]))
