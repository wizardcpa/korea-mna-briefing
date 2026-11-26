"""A decided change to a sale schedule is a status change; difficulty alone is not.

Headlines and snippets are from the 11/09 archive: the 홈플러스 sale dropped
its October deadline for letters of intent, which several reports state only
beneath a "매각 난항" headline.
"""
from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _has_transaction_process_delay, history_event_id, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight

CUTOFF = datetime.fromisoformat("2026-11-09T08:11:00+09:00")
DELAYED = "status:process-delayed"


class ScheduleChangeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet, index=0):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      CUTOFF - timedelta(hours=index + 1), snippet, "naver_news", {}), self.queries)

    def facts(self, title, snippet, index=0):
        return material_event_facts([self.row(title, snippet, index)])

    def test_dropped_deadline_beneath_a_difficulty_headline_is_a_delay(self):
        self.assertIn(DELAYED, self.facts(
            "홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항",
            "당초 홈플러스와 매각 주관사인 삼일회계법인은 지난달까지 인수의향서를 접수할 예정이었으나, 최근 접수 "
            "기한을 정하지 않고 잠재적 인수 후보와 협의를 이어가는 방식으로 변경했다. 최근 인수에 관심을 보인 업체가..."))
        self.assertIn(DELAYED, self.facts(
            "월급도 밀리고 매대도 '텅텅'…홈플러스, 악순환에 매각 난항",
            "당초 홈플러스와 매각 주관사 삼일회계법인은 지난달까지를 마감 시한으로 두고 인수 의향서를 받으려 했지만, "
            "앞으로 별도의 기한을 정해두지 않고 잠재적 인수 후보와의 접촉을 이어가기로 했습니다."))

    def test_rolling_acceptance_headline_is_a_delay(self):
        self.assertIn(DELAYED, self.facts(
            "홈플러스, 매각 일정 안갯속…상시 접수 전환 추진",
            "홈플러스는 인수의향서를 상시 접수하는 방식으로 매각을 이어간다."))

    def test_difficulty_without_a_decided_change_is_not_a_delay(self):
        self.assertNotIn(DELAYED, self.facts(
            "월급 밀리고 매대까지 텅텅…홈플러스, 자금난에 회생 '안갯속'",
            "홈플러스는 인수합병(M&A)을 통해 운영 자금을 확보하고 회생채권과 공익채권을 변제한다는 방침이다. "
            "다만 매각 일정은 불투명하다."))
        self.assertNotIn(DELAYED, self.facts(
            "\"월급도 납품 대금도 못 준다\"…홈플러스, 자금난에 매각까지 안갯속",
            "대형마트 부문 인수·합병(M&A)마저 뚜렷한 진전을 보이지 않으면서 점포 운영과 고용 유지에도 타격이 갈 수 "
            "있다는 우려가 나온다."))
        # A plan or a past year is not today's change.
        self.assertNotIn(DELAYED, self.facts(
            "홈플러스, 매각 협상 난항",
            "홈플러스는 인수의향서 접수 기한을 정하지 않는 방식도 검토하고 있다."))
        self.assertNotIn(DELAYED, self.facts(
            "홈플러스, 매각 협상 난항",
            "홈플러스는 2025년 본입찰 일정을 연기했다가 매각이 무산된 바 있다."))
        # Another company's schedule in the snippet does not move this deal.
        self.assertNotIn(DELAYED, self.facts(
            "홈플러스, 매각 협상 난항",
            "한편 다른 유통사는 인수의향서 접수 기한을 정하지 않고 협의를 이어가기로 했다."))

    def test_reports_of_the_same_schedule_change_are_one_card(self):
        rows = [
            self.row("홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항",
                     "당초 홈플러스와 매각 주관사인 삼일회계법인은 지난달까지 인수의향서를 접수할 예정이었으나, 최근 "
                     "접수 기한을 정하지 않고 잠재적 인수 후보와 협의를 이어가는 방식으로 변경했다.", 0),
            # "변제하기 위해" is prose, not the owner of the hypermarket unit.
            self.row("월급 밀리고 매대는 '텅텅'…홈플러스, 자금 악순환에 매각도 난항",
                     "홈플러스는 자금난을 풀고 회생·공익채권을 변제하기 위해 대형마트 사업부 매각을 추진하고 있지만, "
                     "인수·합병(M&A) 협상에도 뚜렷한 진전이 없는 상태입니다.", 1),
            # No shared headline word, but the same status change.
            self.row("[단독] 홈플러스 M&A 장기화…인수 제안 상시 접수 추진",
                     "홈플러스가 인수 제안을 상시 접수하는 방식으로 매각을 이어간다.", 2),
        ]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual([history_event_id(cluster) for cluster in clusters], ["event:ownership-transfer:홈플러스"])
        self.assertIn(DELAYED, material_event_facts(clusters[0]))

    def test_company_sale_and_snippet_only_unit_are_one_card(self):
        # The second copy names "대형마트 사업부" only in its snippet; it is
        # the same 홈플러스 sale, not a separate unit sale.
        rows = [
            self.row("홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항",
                     "당초 홈플러스와 매각 주관사인 삼일회계법인은 지난달까지 인수의향서를 접수할 예정이었으나, 최근 "
                     "접수 기한을 정하지 않고 잠재적 인수 후보와 협의를 이어가는 방식으로 변경했다.", 0),
            self.row("홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항",
                     "대형마트 사업부 매각도 지연되면서 자금 확보에 어려움을 겪는 모습이다. 8일 업계에 따르면 홈플러스는 "
                     "지난 8월분 직원 급여의 50%를 아직 지급하지 못한 것으로 파악됐다.", 1),
        ]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual([history_event_id(cluster) for cluster in clusters], ["event:ownership-transfer:홈플러스"])

    def test_verbs_in_a_list_of_troubles_are_not_the_company_sold(self):
        rows = [self.row("홈플러스, 재개장 100일…매출 줄고 월급 밀리고 매각도 지연",
                         "홈플러스와 매각 주관사인 삼일회계법인은 당초 지난 10월까지 인수의향서를 접수할 계획이었으나 현재는 "
                         "별도의 마감 기한을 두지 않고 잠재적 인수자들과 협의를 이어가는 방식으로 방향을 전환했다.")]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual([history_event_id(cluster) for cluster in clusters], ["event:ownership-transfer:홈플러스"])

    def test_procedure_milestone_delay_needs_no_sale_word(self):
        self.assertTrue(_has_transaction_process_delay("홈플러스 본입찰 일정 내년으로 연기"))
        self.assertFalse(_has_transaction_process_delay("VC 펀드 출자사업 상시 접수 전환"))
        self.assertFalse(_has_transaction_process_delay("인수금융 대출 만기 연장"))


if __name__ == "__main__":
    unittest.main()
