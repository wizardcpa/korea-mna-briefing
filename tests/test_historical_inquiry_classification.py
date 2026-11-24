import unittest

from newsclipper.acquisition_inquiry import acquisition_inquiry_evidence
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem


class HistoricalInquiryClassificationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classify(self, title, snippet=""):
        item = NewsItem(title, "https://example.com/report", "example.com", raw_snippet=snippet)
        return classify_item(item, self.queries)

    def test_reported_exploration_is_a_transaction_even_when_no_longer_considered(self):
        for title in [
            "“손정의, 하이닉스 1조달러에 인수 검토”… SK측 “아는바 없다”",
            "손정의, SK하이닉스 1조달러 인수 검토…월가에 자금 조달 타진",
            "손정의 소프트뱅크 회장, 한때 SK하이닉스 1조 달러 인수 검토",
            "손정의, 한때 SK하이닉스 '1조달러 인수' 타진…“현재는 검토 중단”",
            '"SK하이닉스 통째로 삼키려 했다"...손정의가 검토한 \'1조 달러\' 인수설',
        ]:
            with self.subTest(title=title):
                c = self.classify(title)
                self.assertTrue(is_relevant(c.item, c))
                self.assertEqual((c.event_type, c.story_role, c.deal_status), ("mna", "transaction", "review"))
                self.assertEqual(c.item.metadata["transaction_party_roles"], {"buyer": ["손정의"], "target": ["SK하이닉스"]})
                self.assertNotIn("확정", c.stage)
                self.assertNotIn("진행 중인 딜", c.summary)

    def test_governance_analysis_is_eligible_without_creating_a_deal_milestone(self):
        title = "손정의, 한때 SK하이닉스 인수 타진…SK그룹 경영권 방어 시험대"
        snippet = "적대적 인수합병 자본이 우호적인 주주 기반을 확보한다면 분쟁이 벌어질 가능성이 있다."
        c = self.classify(title, snippet)
        self.assertTrue(is_relevant(c.item, c))
        self.assertEqual((c.event_type, c.story_role, c.stage, c.deal_status, c.control_effect),
                         ("market_insight", "analysis", "시장 해설", "unknown", "unknown"))
        self.assertNotIn("SK그룹", c.item.metadata["transaction_parties"])
        self.assertIn("경영권 방어 여건", c.summary)
        self.assertEqual(acquisition_inquiry_evidence(title, snippet)["angle"], "control-defense")

    def test_new_deal_developments_survive_a_reference_to_the_earlier_inquiry(self):
        lead = "다온, 한때 누리테크 인수 타진…"
        for continuation in ["양사 인수계약 체결", "오늘 협상 재개", "공식 인수제안", "인수의향서 제출"]:
            with self.subTest(continuation=continuation):
                self.assertFalse(acquisition_inquiry_evidence(lead + continuation))
        c = self.classify(lead + "양사 인수계약 체결")
        self.assertEqual((c.event_type, c.deal_status), ("mna", "signed"))
        analyzed = lead + "경영권 방어 시험대"
        self.assertFalse(acquisition_inquiry_evidence(analyzed, "이번에 양사가 협상을 재개했다."))
        self.assertEqual(acquisition_inquiry_evidence(analyzed, "양사가 오늘 계약을 체결했는지는 확인되지 않았다.")["role"], "analysis")

    def test_financing_and_regulatory_analysis_need_an_editorial_focus(self):
        lead = "한빛그룹, 한때 보람테크 인수 타진…"
        for continuation, angle in [("자금조달 여건 분석", "acquisition-financing"),
                                    ("규제 심사 쟁점 진단", "regulatory-feasibility")]:
            title = lead + continuation
            proof = acquisition_inquiry_evidence(title)
            self.assertEqual((proof["role"], proof["angle"]), ("analysis", angle))
            c = self.classify(title)
            self.assertEqual((c.event_type, c.deal_status), ("market_insight", "unknown"))
            self.assertIn(proof["subject"], c.summary)
            self.assertFalse(acquisition_inquiry_evidence(title + " · 오늘 양사 인수계약 체결"))
        for continuation in ["월가에 자금조달 문의", "자금조달 여건 분석도…인수 타진 사실 처음 공개",
                             "은행에 자금조달 문의…인수금융 구조 분석", "별도 한울제약 인수의 자금조달 여건 분석"]:
            self.assertEqual(acquisition_inquiry_evidence(lead + continuation)["role"], "disclosure")

    def test_no_generic_speculation_or_stale_parties(self):
        for title in ["다온, 누리테크 인수 타진할까", "다온, 과거 스타트업 인수 검토", "다온, 누리테크 인수 계약 체결"]:
            self.assertFalse(acquisition_inquiry_evidence(title))
        c = self.classify("다온, 한때 누리테크 인수 타진", "별도 회사의 계약이 문제가 됐다.")
        self.assertNotIn("inactive", acquisition_inquiry_evidence(c.item.title, "다른회사는 현재 인수 검토 중단."))
        c.item.title = "한빛, 대웅제약 경영권 인수 계약 체결"
        classify_item(c.item, self.queries)
        self.assertNotIn("다온", c.item.metadata.get("transaction_parties", []))

    def test_questions_that_only_recap_a_bid_do_not_establish_a_price_or_completion(self):
        for title in ["손정의, SK하이닉스 1조弗 인수 왜 멈췄나",
                      "‘SK하이닉스 1조달러 인수’ 손정의의 빅베팅, 왜 멈췄나"]:
            c = self.classify(title, "한국 역시 해외 기업에 의한 인수에 사전 승인을 요구한다.")
            self.assertFalse(is_relevant(c.item, c))
            self.assertEqual(c.deal_status, "unknown")
            self.assertFalse(acquisition_inquiry_evidence(title, "양사가 이날 인수 계약을 체결했다."))
