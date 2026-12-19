from datetime import datetime
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.config import load_queries
from newsclipper.deal_background import deal_background_reason
from newsclipper.event_history import material_event_facts
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.taxonomy import current_event_evidence_text, merger_closing_clause


DATE = datetime.fromisoformat("2026-12-18T07:02:00+09:00")


def article(title, snippet=""):
    return NewsItem(title, "https://paper.example.kr/a", "paper.example.kr", DATE, snippet)


class TransactionScopeTests(unittest.TestCase):
    def test_failed_prior_bid_is_not_current_merger_failure(self):
        item = article("아시아나 6년 M&A 마침표…'단일 FSC' 시대로",
                       "합병기일인 16일 마지막 운항을 끝으로 대한항공에 흡수된다. "
                       "2024년 대한항공이 아시아나항공을 자회사로 편입했다. | "
                       "2020년 9월 금호산업은 계약 해제를 통보했다. 첫 번째 딜은 무산됐다.")
        classified = classify_item(item, load_queries())
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(classified.deal_status, "completed")
        self.assertNotIn("무산", current_event_evidence_text(item))
        facts = material_event_facts([classified])
        self.assertIn("status:completed", facts)
        self.assertNotIn("status:failed", facts)
        briefing = Briefing(DATE, [classified], [])
        text = render_telegram(briefing)
        self.assertIn("거래 종결", text)
        self.assertNotIn("무산·철회", text)
        self.assertFalse(clean_company_candidate("흡수"))
        self.assertEqual(clean_company_candidate("흡수산업"), "흡수산업")

    def test_operating_day_and_parties_must_match(self):
        title = "한빛항공 3년 M&A 마침표"
        snippet = "한빛항공은 합병기일인 16일 새빛항공에 흡수된다."
        self.assertTrue(merger_closing_clause(article(title, snippet)))
        for headline, body in ((title + " 전망", snippet), (title + "…계약 해제", snippet),
                               (title, snippet.replace("16일", "26일")), (title, snippet.replace("16일", "11월 16일")),
                               (title, snippet.replace("한빛", "다른")), (title, snippet.replace("16일", "오는 16일"))):
            with self.subTest(headline=headline, body=body):
                self.assertFalse(merger_closing_clause(article(headline, body)))

    def test_survey_and_trading_crime_have_no_new_deal(self):
        for item, expected in (
                (article("사업 영토 넓히는 금융그룹…금융사 M&A 활발",
                         "한빛생명 매각 협상이 결렬됐다. 별빛은행은 늘봄보험 인수 계약을 체결했다."),
                 "industry_deal_survey"),
                (article("로봇업체 인수 정보로 24억…대기업 전 직원 등 12명 기소",
                         "인수 정보를 듣고 주식을 사들인 뒤 공시 직후 전량을 팔았다."),
                 "insider_trading_prosecution")):
            classified = classify_item(item, load_queries())
            reasons = {}
            self.assertFalse(is_relevant(item, classified, exclusion_reasons=reasons))
            self.assertEqual(reasons[id(classified)], expected)

    def test_single_compound_term_preserves_market_analysis(self):
        for term in ("인수합병", "인수 합병", "인수·합병", "인수 및 합병"):
            with self.subTest(term=term):
                row = article("금융권 비은행 확장…증권·보험 M&A 잇따라",
                              f"금융권의 {term} 사례를 분석했다.")
                self.assertFalse(deal_background_reason(row))

    def test_fresh_headline_action_survives_context(self):
        for title in ("금융사 M&A 활발…한빛은행, 늘봄보험 인수 계약 체결",
                      "인수 정보로 기소된 전 대표…한빛, 은하물류 인수 완료",
                      "검찰, 시장 질서 교란 사범 4명 기소", "한빛, 은하물류 매각 협상 결렬"):
            self.assertFalse(deal_background_reason(article(title, "과거 인수와 매각 협상이 결렬됐다.")))

    def test_opinion_on_tender_practice_has_no_new_transaction_facts(self):
        from newsclipper.taxonomy import is_tender_practice_commentary
        title = '거버넌스포럼 "새봄투자·다온캐피탈, 공개매수 모범"'
        snippet = "국내 거버넌스포럼은 소액주주 보호와 의무공개매수 도입 필요성을 강조했다."
        item = article(title, snippet)
        classified = classify_item(item, load_queries())
        self.assertEqual(classified.event_type, "market_insight")
        self.assertEqual(material_event_facts([classified]), {"status:observed"})
        for suffix in ("…공개매수가 상향", "…공개매수 기간 연장", "…매수 결과 공개"):
            self.assertFalse(is_tender_practice_commentary(title + suffix, snippet))

    def test_stacked_publisher_tags_keep_substantive_headline(self):
        from newsclipper.renderers import _telegram_display_title
        self.assertEqual(_telegram_display_title("[더벨][Company Watch] 한빛 합병 마침표"),
                         "한빛 합병 마침표")
        self.assertEqual(_telegram_display_title("[더벨][새봄 IPO] 예심 신청"), "[새봄 IPO] 예심 신청")
