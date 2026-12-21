"""Match the automated and editorial decisions for non-deal coverage."""
from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.non_transaction import non_transaction_reason


class NonTransactionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def check_article(self, title, snippet, reason, expected_type):
        self.assertEqual(non_transaction_reason(title, snippet), reason)
        item = NewsItem(title, "https://news.example/story", "국내뉴스",
                        datetime.fromisoformat("2026-12-20T11:30:00+09:00"), snippet, "naver_news")
        row = classify_item(item, self.queries)
        self.assertEqual(row.event_type, expected_type)
        self.assertEqual(is_relevant(item, row), not reason)

    def test_project_works_awards_and_programme_totals(self):
        for title, snippet, reason in (
            ("현대건설, 파푸아뉴기니 연 600만 톤 LNG 플랜트 본계약 체결",
             "양사는 기본설계를 수행한 뒤 우선협상대상자로 선정됐다.", "non_transaction"),
            ("누리건설, 중앙가스처리시설 EPSCC 본계약 체결", "이날 계약을 맺었다.", "non_transaction"),
            ("예탁결제원 'K-Camp', 지역 스타트업 투자유치 누적 1344억원",
             "프로그램의 누적 투자유치액과 신규 고용인원을 집계했다.", "non_transaction"),
            ("리셀, 에너지 신산업 발전 및 투자유치 활성화 공로로 산업통상부 장관포상",
             "회사는 사업화에 필요한 45억원 규모의 시리즈A 투자유치에 성공했으며 생산설비에 활용할 계획이다.",
             "non_transaction"),
            ("114억 투자 유치부터 공공구매까지…서울형 R&D로 성장하는 혁신기업",
             "이후 114억원의 시리즈A 투자를 유치했으며 기술 도입 실적을 확보했다.", "support_only"),
            ("82억원 투자유치부터 해외진출까지…지역 연구개발 성과 공유한다", "", "support_only"),
        ):
            with self.subTest(title=title):
                self.assertEqual(non_transaction_reason(title), reason)
                self.check_article(title, snippet, reason, "non_deal")

    def test_ownership_and_distinct_funding_survive(self):
        for title, snippet, event in (
            ("한빛, LNG 플랜트 운영사 60% 지분 인수…EPC 본계약 체결",
             "지분 60%를 인수하는 계약을 체결했다.", "mna"),
            ("한빛, 해외 LNG 플랜트 사업 인수 본계약 체결", "사업 인수 계약을 체결했다.", "mna"),
            ("지역 스타트업 가람, 45억 투자 유치…누적 120억원 돌파", "가람은 45억원을 유치했다.", "startup_funding"),
            ("가람, 투자유치 활성화 공로로 장관 표창…45억원 시리즈A 투자 유치",
             "가람은 45억원을 유치했다.", "startup_funding"),
            ("가람, 투자유치 활성화 공로로 장관 표창",
             "가람은 이날 45억원 시리즈A 투자를 유치했다고 발표했다.", "startup_funding"),
            ("가람, 새봄펀드로부터 25억 투자 유치…혁신기업 지원", "새봄펀드가 가람에 투자했다.", "startup_funding"),
        ):
            with self.subTest(title=title):
                self.check_article(title, snippet, "", event)
