"""Current transactions, operating contracts, and market coverage in the Dec 7 input."""
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import EVENT_MARKET_INSIGHT, EVENT_MNA, EVENT_NON_DEAL, EVENT_STARTUP_FUNDING


class TransactionScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classify(self, title, snippet="", origin="naver_news"):
        item = NewsItem(title, "https://example.org/news", "국내뉴스", datetime.fromisoformat("2026-12-07T07:10:00+09:00"), snippet, origin)
        return classify_item(item, self.queries)

    def test_work_performed_under_contract_is_not_a_company_acquisition(self):
        for title, snippet in [
            ("한화시스템, 국방과학연구소와 초소형 SAR 군집위성 개발 본계약 체결", "사업 우선협상대상자 선정 이후 후속 협상을 거쳐 본계약을 맺었다."),
            ("한화시스템, 초소형 군집위성 개발한다", "군집위성 개발 사업의 우선협상대상자로 선정됐다."),
            ("한빛테크, 철도 운영사와 전산시스템 구축 계약 체결", "지난달 사업의 우선협상대상자로 선정됐다."),
        ]:
            with self.subTest(title=title):
                row = self.classify(title, snippet)
                self.assertEqual(row.event_type, EVENT_NON_DEAL)
                reasons = {}
                self.assertFalse(is_relevant(row.item, row, exclusion_reasons=reasons))
                self.assertEqual(reasons[id(row)], "operating_contract")
        current = self.classify("한화시스템, 위성개발업체 한빛테크 경영권 인수 계약 체결…위성 개발 계약도 확보")
        self.assertEqual(current.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(current.item, current))

    def test_cohort_metrics_and_company_financing(self):
        aggregate = "울산창조경제혁신센터, 스마트해운물류 스타트업 33개사 육성…매출 218억원·투자유치 18억원"
        row = self.classify(aggregate, "VentureSquare 직접 수집 스타트업/VC 후보", "direct_source")
        self.assertEqual(row.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(row.item, row))
        reversed_metrics = self.classify("기업진흥원, 17개 팀 지원…투자유치 합계 12억 원·신규 고용 7명")
        self.assertEqual(reversed_metrics.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(reversed_metrics.item, reversed_metrics))
        recipient = self.classify("센터 보육기업 모빌웨이, 8억 투자 유치", aggregate)
        self.assertEqual(recipient.event_type, EVENT_STARTUP_FUNDING)
        self.assertTrue(is_relevant(recipient.item, recipient))

    def test_acquisition_anniversary_and_new_deal(self):
        background = "'프린팅 매각·하만 인수' 10년…삼성 DX, B2B 체질 전환 가속"
        row = self.classify(background, "2025년 유럽 공조업체 플랙트그룹을 인수한 데 이어 신사업을 확대했다.")
        self.assertEqual(row.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(row.item, row))
        current = self.classify("삼성전자, 냉각업체 모덱서스 인수 계약 체결…하만 인수 10년 만에 B2B 체질 전환")
        self.assertEqual(current.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(current.item, current))

    def test_post_acquisition_results_need_a_current_transaction_to_be_a_deal(self):
        title = "DB손보, 2.3조 포테그라 인수 후 첫 성적표"
        lead = "인수는 지난 5월 완료됐지만 올해 상반기 연결손익에는 포테그라의 실적이 포함되지 않았다."
        row = self.classify(title, lead)
        self.assertEqual(row.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(row.item, row))
        dated_quarter = self.classify("한빛, 누리 인수 후 첫 분기 실적…3분기 영업이익 급증", "분기 연결손익을 발표했다.")
        self.assertEqual(dated_quarter.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(dated_quarter.item, dated_quarter))
        new_contract = self.classify(title, lead + " DB손보는 이날 포테그라 잔여 지분을 인수하는 후속 계약을 체결했다.")
        self.assertTrue(is_relevant(new_contract.item, new_contract))
        self.assertEqual(new_contract.event_type, EVENT_MNA)
        for update in ("포테그라 잔여 지분 20% 추가 인수", "포테그라 인수가격을 조정"):
            with self.subTest(update=update):
                current = self.classify(title + "…" + update, lead + " DB손보는 이날 " + update + "했다고 밝혔다.")
                self.assertNotEqual(current.event_type, EVENT_NON_DEAL)
                self.assertTrue(is_relevant(current.item, current))

    def test_multiple_target_outlook_and_real_schedule_change(self):
        row = self.classify("맘스터치·케이조선·BKR…올해 ‘빅 딜’ 해 넘길까 [M&A복덕방]", "국내 인수·합병 시장의 대형 딜을 돌아봤다. 맘스터치는 본입찰이 12월로 밀렸다.")
        self.assertEqual(row.event_type, EVENT_MARKET_INSIGHT)
        self.assertEqual(row.stage, "시장 해설")
        self.assertEqual(row.deal_status, "unknown")
        self.assertTrue(is_relevant(row.item, row))
        current = self.classify("맘스터치 본입찰 12월로 연기…국내 업체 인수 참여", "맘스터치 매각 측은 국내 인수 후보의 참여로 본입찰을 12월로 연기했다.")
        self.assertEqual(current.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(current.item, current))
