"""December 9 identity fixes. Headlines are from the 12/09 collection."""
import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _matching_previous_entries, history_event_id
from newsclipper.identity_hygiene import clean_event_identity, clean_identity_name, strip_trailing_particle
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 12, 9, 7, tzinfo=KST)
NOW = datetime(2026, 12, 9, 8, 12, tzinfo=KST)


def sent(day: str, *facts: str) -> dict:
    stamp = f"2026-12-{day}T08:16:20+09:00"
    return {"facts": list(facts), "first_seen": stamp, "last_seen": stamp, "last_sent": stamp}


class IdentityGrammarTest(unittest.TestCase):
    def test_particles_follow_korean_grammar(self):
        for raw, name in [("한투와", "한투"), ("jtbc는", "jtbc"), ("mbk가", "mbk"), ("hll중앙도", "hll중앙"),
                          ("신한은행도", "신한은행"), ("현대로템에", "현대로템"), ("업스테이지가", "업스테이지"),
                          ("넥스세라는", "넥스세라"), ("효제는", "효제"),
                          # A particle that does not fit the last syllable is part of the name.
                          ("11번가", "11번가"), ("롯데제과", "롯데제과"), ("카카오페이", "카카오페이"), ("이도", "이도")]:
            with self.subTest(raw=raw):
                self.assertEqual(strip_trailing_particle(raw), name)

    def test_time_phrases_and_sale_verbs_are_not_names(self):
        for phrase in ("달간", "두달새", "달만", "석달새", "3개월간", "2년째"):
            with self.subTest(phrase=phrase):
                self.assertEqual(clean_identity_name(phrase), "")
        self.assertEqual(clean_identity_name("테일러메이드매각", alias=True), "테일러메이드")
        self.assertEqual(clean_identity_name("테일러메이드매각"), "테일러메이드매각")

    def test_event_ids_are_cleaned_or_fall_back(self):
        self.assertEqual(clean_event_identity("event:ownership-transfer:jtbc는"), "event:ownership-transfer:jtbc")
        self.assertEqual(clean_event_identity("event:funding:업스테이지가:amount:krw:600억"),
                         "event:funding:업스테이지:amount:krw:600억")
        self.assertEqual(clean_event_identity("event:funding:두달새:amount:krw:50억"), "")
        # The sale suffix of alias IDs is the scheme of long-running stories.
        alias = "event:alias:롯데손보매각|롯데카드매각|acquisition"
        self.assertEqual(clean_event_identity(alias), alias)
        self.assertEqual(clean_event_identity("event:alias:mbk가|acquisition"), "event:alias:mbk|acquisition")
        self.assertIsNone(clean_event_identity("event:deal:로아홀딩스그룹|폴라리스우노|acquisition"))
        self.assertIsNone(clean_event_identity("event:article:4730331bf2f6e873da40ee8d"))


class SameDaySaleCardsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", index=0):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(minutes=index), snippet, "naver_news"), self.queries)

    def test_negotiation_counterparty_is_not_the_company_for_sale(self):
        rows = [self.row("한투와 매각 협상 결렬된 KDB생명, 기업은행이 인수 검토…자본확충 비용 부담은")]
        self.assertEqual([history_event_id(cluster) for cluster in run_daily_preflight(rows).clusters],
                         ["event:ownership-transfer:kdb생명"])

    def test_one_company_sale_is_one_card(self):
        rows = [
            self.row("IBK기업은행, KDB생명 인수 검토…5000억 투입해도 지급여력 105%", index=0),
            self.row("기업은행, KDB생명 인수 검토…비은행 경쟁력 강화 일환", index=1),
            self.row("기업은행, KDB생명 인수 검토 착수...비은행 포트폴리오 강화 차원", index=2),
            self.row("산업은행, 기업은행과 KDB생명 매각 협상설 놓고 \"다양한 대안 모색 중\"", index=3),
            self.row("한투와 매각 협상 결렬된 KDB생명, 기업은행이 인수 검토…자본확충 비용 부담은", index=4),
        ]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual(len(clusters), 1, [history_event_id(cluster) for cluster in clusters])
        self.assertEqual(len(clusters[0].items), 5)

    def test_group_and_subsidiary_buyer_reports_of_one_completion_are_one_card(self):
        rows = [
            self.row("루멘스바이오스, 폴라리스우노 인수 완료…소재사업 확대",
                     "온성준 로아홀딩스그룹 회장은 \"루멘스바이오스의 폴라리스우노 인수와 우노머티리얼즈로의 출범이 "
                     "완료됐다\"고 말했다.", index=0),
            self.row("로아홀딩스그룹, 572억 원 규모 폴라리스우노 인수 완료… 화학소재까지 그룹 제조 밸류체인 완성",
                     "로아홀딩스그룹 계열사 루멘스바이오스가 코스닥 상장 소재 기업 폴라리스우노의 경영권 인수를 위한 "
                     "잔금 지급 등 모든 거래 절차를 완료했다고 8일 밝혔다.", index=1),
        ]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual(len(clusters), 1, [history_event_id(cluster) for cluster in clusters])

    def test_competing_buyers_without_a_link_keep_their_cards(self):
        rows = [
            self.row("가온산업, 폴라리스우노 인수 완료", "가온산업이 폴라리스우노 지분 30%를 인수했다.", index=0),
            self.row("나래전자, 폴라리스우노 인수 완료", "나래전자가 폴라리스우노 지분 20%를 인수했다.", index=1),
        ]
        self.assertEqual(len(run_daily_preflight(rows).clusters), 2)


class CrossDayIdentityTest(unittest.TestCase):
    def test_unkeyed_report_joins_the_deal_sent_yesterday(self):
        events = {"event:deal:이석환|한익스프레스|acquisition": sent("08", "party:이석환", "party:한익스프레스")}
        titles = ("한익스프레스 최대주주 '산뜻'으로 변경…배우자 1인 회사에 넘겨",)
        texts = (titles[0] + " 한익스프레스는 지난 7일 이석환 부회장이 보유 지분 대부분을 양도키로 결정했다.",)
        matched = _matching_previous_entries("event:article:f82b0fae3f1de956149cea9c", set(), set(), False, events,
                                             {}, {}, NOW, current_titles=titles, current_texts=texts)
        self.assertEqual(len(matched), 1)
        # Without the seller in the article, a headline about the company is not that deal.
        self.assertFalse(_matching_previous_entries(
            "event:article:f82b0fae3f1de956149cea9c", set(), set(), False, events, {}, {}, NOW,
            current_titles=titles, current_texts=titles))
        # A deal sent more than a week ago is not linked this way.
        old = {"event:deal:이석환|한익스프레스|acquisition": sent("01", "party:이석환")}
        self.assertFalse(_matching_previous_entries(
            "event:article:f82b0fae3f1de956149cea9c", set(), set(), False, old, {}, {}, NOW,
            current_titles=titles, current_texts=texts))

    def test_share_price_story_is_left_to_the_verified_recap_rule(self):
        events = {"event:deal:브랜드501|에이피알|acquisition": sent("08", "price:3900억원")}
        titles = ("에이피알 31만5500원으로 하락…브랜드501 인수 절차 진행",)
        texts = (titles[0] + " 증자가 완료되면 에이피알이 확보하는 지분은 87.3%다. 브랜드501",)
        self.assertFalse(_matching_previous_entries("event:article:ae6f6a2dc82b93f4e2596f4c", set(), set(), False,
                                                    events, {}, {}, NOW, current_titles=titles, current_texts=texts))

    def test_legacy_ids_with_grammar_still_match(self):
        events = {"event:alias:mbk가|acquisition": sent("07", "stage:ongoing"),
                  "event:ownership-transfer:jtbc는": sent("05", "stage:ongoing")}
        self.assertEqual(len(_matching_previous_entries(
            "event:alias:mbk|acquisition", set(), set(), False, events, {}, {}, NOW)), 1)
        self.assertEqual(len(_matching_previous_entries(
            "event:ownership-transfer:jtbc", set(), set(), False, events, {}, {}, NOW)), 1)
        self.assertFalse(_matching_previous_entries(
            "event:ownership-transfer:jtbc골프", set(), set(), False, events, {}, {}, NOW))



class FundingOwnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def event_id(self, title):
        from newsclipper.issues import cluster_items
        item = classify_item(NewsItem(title, "https://pub.example/1", "pub.example", DAY, "", "naver_news"), self.queries)
        return [history_event_id(cluster) for cluster in cluster_items([item])]

    def test_owner_in_a_possessive_clause_is_not_the_company_raising(self):
        # 12/09: "업스테이지가" became the funding identity of 다음's round.
        self.assertTrue(all(value.startswith("event:article:")
                            for value in self.event_id("업스테이지가 품은 다음, 600억 투자유치…AI 검색 고도화 집중")))
        self.assertEqual(self.event_id("삼성이 품은 레인보우로보틱스, 500억 투자 유치"),
                         ["event:funding:레인보우로보틱스:amount:krw:500억"])


if __name__ == "__main__":
    unittest.main()
