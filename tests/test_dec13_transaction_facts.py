"""Transaction context and cross-day comparisons from the December 9-11 briefings."""
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _material_additions,
    _normalize_material_text,
    _price_facts,
    _signed_foreign_contract_recap,
    _status_facts,
    material_event_facts,
)
from newsclipper.issues import IssueCluster, issue_key
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_related_companies, _telegram_exclusion_reason, _telegram_title_facts
from newsclipper.taxonomy import is_incidental_governance_content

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
            "IBK기업은행, KDB생명 인수 검토…5000억 투입해도 지급여력 105%",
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

    def test_failed_talks_with_an_earlier_bidder_do_not_terminate_current_review(self):
        review = self.row("한투와 매각 협상 결렬된 KDB생명, 기업은행이 인수 검토…자본확충 비용 부담은",
                          "산은은 지난 8월 13일 한국투자금융지주를 우선협상대상자로 선정했다.")
        capital = self.row("IBK기업은행, KDB생명 인수 검토…5000억 투입해도 지급여력 105%")
        self.assertEqual(review.deal_status, "review")
        self.assertNotIn("failed-deal", issue_key(review))
        self.assertNotIn("한투와", issue_key(review))
        self.assertEqual(material_event_facts([review, capital]), {"stage:ongoing"})
        self.assertNotIn("status:failed", _telegram_title_facts(review, review.item.title))
        failed = self.row("한빛증권과 매각 협상 결렬된 누리생명, 미래은행이 인수 검토 중단")
        self.assertIn("status:failed", material_event_facts([failed]))

    def test_share_overhang_analysis_and_cost_cutting_are_not_new_deals(self):
        outlook = self.row("로봇 사업 키우는 네오오토… 지배구조 개편 기대 속 오버행 부담",
                           "회사는 포괄적 주식 교환 계획이 주총을 통과한 이후 해당 결정에 반대하는 주주들에는 "
                           "주식매수청구권을... 한편 회사 측은 지배구조 개편 이후 네오오토의 상장폐지를 "
                           "추진하거나 두 회사간 합병할 계획은 없다고...")
        self.assertFalse(is_relevant(outlook.item, outlook))
        self.assertFalse(is_incidental_governance_content(
            "한빛, 주식교환 승인…지배구조 개편 기대 속 오버행 부담"))
        cost_cutting = self.row("대동, 비상경영 체제 돌입…희망퇴직·자산 매각 추진",
                                "투자은행 업계에 따르면 최근 대동의 경영권이 매물로 나온 것으로 전해졌다.")
        cluster, = run_daily_preflight([cost_cutting]).clusters
        self.assertEqual(_telegram_exclusion_reason(cluster, False), "property_asset")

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
                     "모덱서스 주주총회의 합병 승인과 각국 규제 당국의 기업결합 심사를 거쳐 내년 3분기 중 인수 절차를 마무리할 계획이다.",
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

    def test_comparison_and_buyer_abbreviation_do_not_become_related_parties(self):
        lead = self.row("삼성전자, 美 모덱서스 19조원에 인수…역대 최대 M&A")
        rows = [
            lead,
            self.row("삼전, 모덱서스 19조원 인수…데이터센터 냉각 시장 집중",
                     "삼성전자는 모덱서스 지분 100%를 인수한다."),
            self.row("삼성전자, 美 모덱서스 19조 인수... 하만의 1.8배 규모"),
            self.row("하만 인수 10년 만에 최대 빅딜…삼성의 냉각 사업"),
            self.row("삼성전자, 美 공조기업 인수…신성장 사업 확대"),
        ]
        self.assertEqual(_telegram_cluster_related_companies(IssueCluster("ownership-transfer:모덱서스", lead, rows)), [])
        seller = self.row("삼성전자, 美 모덱서스 인수…한빛증권 지분 매각", "한빛증권은 모덱서스 지분을 매각했다.")
        cluster = IssueCluster("ownership-transfer:모덱서스", lead, rows + [seller])
        self.assertEqual(_telegram_cluster_related_companies(cluster), ["한빛증권"])

    def test_signed_foreign_coverage_keeps_real_changes(self):
        prior = {"last_sent": DAY.isoformat(), "facts": ["status:contract", "party:삼성전자", "price:19조원"],
                 "observed_facts": ["stake-ratio:100", "party:삼전"]}
        current = {"party:삼성", "party:삼전", "party:삼성전자", "price:19조원", "price:19.2조원",
                   "price:145억달러", "status:contract", "stake-ratio:100"}
        lead = self.row("삼성전자, 모덱서스 지분 100% 인수", "모덱서스 지분 100%를 144억6000만 달러(약 19조200억원)에 현금 취득한다.")
        recap = _signed_foreign_contract_recap(current, prior, [lead])
        # Distinct search hits from one URL are joined before classification.
        historic = self.row("삼성전자 DX, 19조 들여 모덱서스 인수한 이유는",
                            "모덱서스의 매출액은... | 삼성전자는 작년 5월 영국 사모펀드 트라이튼으로부터 "
                            "플랙트그룹 지분 100%를 15억유로(약 2조4천억원)에 인수했다.")
        self.assertEqual(_signed_foreign_contract_recap(current, prior, [lead, historic]), recap)
        self.assertFalse(_signed_foreign_contract_recap(current, prior, [historic]))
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
