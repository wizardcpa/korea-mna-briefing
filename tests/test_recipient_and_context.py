from datetime import datetime, timedelta, timezone
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import explicit_funding_recipient
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _receipt_identity_comparison_facts, event_url_hash, history_event_id,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_cluster_related_companies


DAY = datetime(2026, 12, 10, 8, tzinfo=timezone(timedelta(hours=9)))


class RecipientAndContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet="", index=0):
        item = NewsItem(title, f"https://press.example/{index}", "press.example", DAY, snippet, "naver_news")
        return classify_item(item, self.queries)

    def test_round_matches_a_verified_owner_led_headline(self):
        row = self.article("업스테이지 품에 안긴 다음, 600억 투자 유치…AI 검색 강화",
                           "업스테이지가 인수한 포털 다음이 국내 VC로부터 600억 원 투자를 유치했다.")
        key = history_event_id(cluster_items([row])[0])
        self.assertEqual(key, "event:funding:다음:amount:krw:600억")
        prior = DAY - timedelta(days=1)
        old = "event:funding:업스테이지가:amount:krw:600억"
        ledger = {old: {"last_sent": prior.isoformat(), "facts": ["amount:krw:600억"]}}
        url = "https://other.example/sent"

        def comparison(title):
            return _receipt_identity_comparison_facts(
                [(title, url, prior)], {key: [row]}, ledger, {event_url_hash(url): {old}}, as_of=DAY,
            ).get(key, set())

        self.assertEqual(comparison("업스테이지가 품은 다음, 600억 투자유치"), {"amount:krw:600억"})
        self.assertFalse(comparison("업스테이지가 품은 다음, 700억 투자유치"))
        self.assertFalse(comparison("다른회사가 품은 다음, 600억 투자유치"))
        self.assertFalse(explicit_funding_recipient("업스테이지가 품은 다음, 600억 투자유치"))

    def test_investor_group_is_not_recipient(self):
        self.assertEqual(explicit_funding_recipient("시놀, 큐네스티 등서 프리A 투자 유치"), "시놀")

    def test_programme_summary_personnel_and_policy_do_not_create_deals(self):
        for title, snippet in (
            ("SNU 빅스케일업 2기, 343억원 투자유치 '성과'", "지원 프로그램 참여기업의 투자유치를 도왔다."),
            ("안성훈 사장, 스틸코드 매각 무산에도 승진", "신임 대표가 취임했다."),
            ("코인거래소만 지분 강제매각, 헐값 몰수 논란", "국회 공청회에서 지분 제한을 논의했다."),
        ):
            with self.subTest(title=title):
                row = self.article(title, snippet)
                self.assertFalse(is_relevant(row.item, row))
        for title in ("SNU 빅스케일업 2기 스타트업 한빛테크, 30억원 투자유치", "한빛테크, 지분 51% 매각 계약 체결"):
            row = self.article(title, "지원 프로그램 참여기업 한빛테크가 투자를 유치했다.")
            self.assertTrue(is_relevant(row.item, row))

    def test_ripple_effect_and_descriptors_are_not_parties(self):
        primary = self.article('자본시장대전환위 "유진의 다올證 100% 인수 요구설, 사실무근"')
        extra = self.article("다올·유진 M&A 불똥 튄 수협은행…상상인증권 대주주 지분인수 '눈치'", index=1)
        self.assertNotIn("수협은행", _telegram_cluster_related_companies(IssueCluster("k", primary, [primary, extra])))
        recipient = self.article("시놀, 큐네스티 등서 프리A 투자 유치")
        extra = self.article("5060 커뮤니티·소개팅 앱 운영사 시놀, 프리A 투자 유치", index=1)
        self.assertNotIn("커뮤니티", _telegram_cluster_related_companies(IssueCluster("k", recipient, [recipient, extra])))
