"""December 3 briefing fixes. Headlines and DART party names are from the
12/03 collection (run 46992093639)."""
import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dart_details import _clean_company_value
from newsclipper.editorial_updates import supervision_topic
from newsclipper.event_history import _matching_previous_entries, history_event_id
from newsclipper.event_semantics import is_funding_program_cumulative_result
from newsclipper.issues import canonical_company_name
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.property_assets import is_property_asset_headline
from newsclipper.target_market import _korean_group_name

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 12, 2, 18, tzinfo=KST)


class December3BriefingFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", index=0, origin="naver_news", metadata=None):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(hours=index), snippet, origin, metadata or {}), self.queries)

    def test_dart_party_notes_are_not_names(self):
        for raw, name in [("전진건설로봇 주식회사 (대한민국)", "전진건설로봇"), ("한라글로벌해운(주) (예정)", "한라글로벌해운"),
                          ('메타바이오메드(이하 "대상회사")', "메타바이오메드"), ("우리금융지주(대한민국)", "우리금융지주")]:
            with self.subTest(raw=raw):
                self.assertEqual(_clean_company_value(raw), name)
                self.assertEqual(canonical_company_name(raw), name)

    def test_one_bank_merger_debate_is_one_card(self):
        rows = [
            self.row('민주 경남도당 "BNK금융, 경남·부산은행 합병 논의 중단해야"'),
            self.row('민주당 경남도당 "BNK금융, 부산·경남은행 합병 논의 중단해야"', index=1),
            self.row("부산은행·경남은행 합병 논의 테이블에 올렸다", index=2),
            self.row('"경남은행 합병 논의 중단하라" 민주당 경남도당, BNK에 직격탄',
                     "BNK금융이 부산·경남은행 합병 논의를 공식화하자 반발이 나왔다.", index=3),
        ]
        self.assertNotEqual(rows[0].deal_status, "failed")
        self.assertEqual({history_event_id(cluster) for cluster in run_daily_preflight(rows).clusters},
                         {"event:deal:경남은행|부산은행|merger"})

    def test_agency_portfolio_totals_are_not_rounds(self):
        for title in ["김해의생명산업진흥원 보육기업, 올해 투자유치 실적 107억 원", "김해의생명진흥원 산하기업 107억 투자 유치",
                      "'지역 유니콘' 키우는 산업은행…V:Launch 48개사 3823억 투자 유치",
                      "산업은행, 벤처플랫폼 투자유치 3823억…대구·경북까지 확대"]:
            with self.subTest(title=title):
                self.assertTrue(is_funding_program_cumulative_result(title))
        self.assertFalse(is_funding_program_cumulative_result("씨메스로보틱스, 200억원 투자 유치…제조·물류 무인화 시장 공략"))

    def test_hotels_sold_one_by_one_are_property(self):
        self.assertTrue(is_property_asset_headline("[단독] 한앤코, 라한호텔 분리매각 추진…목포·울산·포항 매물로"))

    def test_a_unit_sale_followup_matches_the_sent_deal(self):
        row = self.row("영진약품, 소송·사채 상환에 378억원 지출…KT&G 차입 이어 사업부 매각")
        event_id = history_event_id(run_daily_preflight([row]).clusters[0])
        self.assertEqual(event_id, "event:ownership-transfer:영진약품")
        now = datetime(2026, 12, 3, 8, tzinfo=KST)
        events = {"event:deal:안국약품|영진약품|acquisition": {
            "facts": [], "last_sent": "2026-12-02T08:12:00+09:00", "last_seen": "2026-12-02T08:12:00+09:00"}}
        self.assertTrue(_matching_previous_entries(event_id, set(), set(), False, events, {}, {}, now,
                                                   current_titles=(row.item.title,)))

    def test_takeover_notice_rule_and_payouts_are_not_deals(self):
        for title in ["베어허그법, 정작 ‘대주주 지분 매각’은 비켜가나", "\"지배주주 기업일수록 필요\" vs \"공시악용 우려\"…한국형 베어허그 실효성 공방",
                      "경영권 노리는 '곰의 포옹'…이사회의 역할은 어디까지"]:
            with self.subTest(title=title):
                self.assertEqual(supervision_topic(title), "bear-hug-rule")
        payout = self.row("[종목뷰]SK, 자회사 배당 확대에 주주환원 강화 기대")
        self.assertFalse(is_relevant(payout.item, payout))

    def test_a_completed_raise_is_not_a_target(self):
        from newsclipper.issues import funding_amount_review
        rows = [self.row("다다닥헬스케어, 37억원 규모 프리A 투자 유치…소아 의료기술 개발 확대",
                         "헬스케어 스타트업 다다닥헬스케어가 37억원 규모의 Pre-A 투자 유치를 완료하고 사업 확대에 나선다고 2일 밝혔다.")]
        self.assertFalse(funding_amount_review(run_daily_preflight(rows).clusters[0]).get("suppress_amount"))

    def test_korean_group_names_locate_a_target(self):
        for name, korean in [("현대힘스", True), ("SK플래닛", True), ("KG모빌리티", True), ("KMCT", False), ("Skyline", False)]:
            with self.subTest(name=name):
                self.assertEqual(_korean_group_name(name), korean)


if __name__ == "__main__":
    unittest.main()
