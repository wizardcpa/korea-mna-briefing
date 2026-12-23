from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _material_additions, material_event_facts
from newsclipper.event_semantics import acquisition_payment_completed, current_combination_approval
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import _cluster_primary_item, _telegram_visible_item_facts, render_telegram


class CombinationApprovalTest(TestCase):
    time = datetime.fromisoformat("2026-12-23T08:12:00+09:00")

    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classify(self, title, snippet="", index=0):
        return classify_item(NewsItem(
            title, f"https://example.org/approval/{index}", "wire", self.time,
            origin="naver_news", raw_snippet=snippet,
        ), self.queries)

    def test_ruling_overrides_historical_bids_and_future_payment(self):
        history = ("앞서 다우·CJ 컨소시엄은 10월 19일 우선협상대상자로 선정된 뒤 "
                   "11월 5일 5200억원 규모의 신주인수계약을 체결했다. 23일 대금 납입 예정이다.")
        for title, snippet in (
            ("공정위, 다우·CJ컨소시엄의 중앙일보 인수 최종 승인", history),
            ("공정거래위원회, 다우·CJ컨소시엄의 중앙일보 경영권 인수 승인",
             "22일 공정위는 기업결합 심사를 마치고 이를 승인했다. " + history),
            ("다우·CJ, 중앙일보 인수 눈앞", "22일 공정위는 중앙일보 기업결합을 승인했다. " + history),
            ("다우키움·CJ, 중앙일보 인수 공정위 심사 통과…연내 워크아웃 마무리", history),
        ):
            with self.subTest(title=title):
                row = self.classify(title, snippet)
                self.assertEqual((row.stage, row.deal_status), ("기업결합 승인", "regulatory_approved"))
                facts = material_event_facts([row])
                self.assertIn("status:regulatory-approved", facts)
                self.assertFalse(facts & {"status:completed", "status:preferred-bidder", "status:contract",
                                          "status:regulatory-review", "party:공정거래위원회", "party:공정위"})
                self.assertIn("status:regulatory-approved", _telegram_visible_item_facts(row))
                text = render_telegram(Briefing(self.time, [row], []))
                self.assertIn("기업결합 승인", text)
                self.assertNotRegex(text, r"우선협상대상자|거래 종결|계약 체결")

    def test_complete_ruling_report_precedes_a_truncated_rumor(self):
        rumor = self.classify("다우·CJ컨소시엄, 중앙일보 경영권 인수 눈앞…공정위 기업결합 심사 ...")
        ruling = self.classify("공정위, 다우-CJ 컨소시엄의 중앙일보 인수 승인", index=1)
        for items in ([rumor, ruling], [ruling, rumor]):
            cluster = IssueCluster("event:ownership-transfer:중앙일보", rumor, items)
            self.assertEqual(_cluster_primary_item(cluster).item.url, ruling.item.url)

    def test_pending_opinion_vote_and_background_do_not_establish_a_ruling(self):
        for predicate in ("신청", "예정", "요청", "가능성", "결정 전망", "보류", "대기", "을 기다려", "철회"):
            title = "공정위, 새봄의 가온 인수 승인 " + predicate
            with self.subTest(title=title):
                self.assertFalse(current_combination_approval(title))
                self.assertNotIn("status:regulatory-approved", material_event_facts([self.classify(title)]))
        for title, snippet in (
            ("새봄·가온 주총 합병안 승인", "공정위도 기업결합을 승인했다."),
            ("새봄, 가온 인수 검토", "앞서 공정위는 기업결합을 승인했다."),
            ("새봄, 가온 인수 추진", "새봄은 인수를 검토했다. 공정위는 과거 기업결합을 승인했다."),
            ("새봄, 가온 인수 완료", "공정위가 기업결합을 승인했다."),
            ("새봄·가온 기업결합 심사 통과…주식교환 완료", "양사는 거래 종결을 발표했다."),
            ("새봄, 가온 인수 계약 체결", "공정위 승인을 받으면 거래가 종결된다."),
        ):
            with self.subTest(title=title):
                self.assertFalse(current_combination_approval(title, snippet))

    def test_confirmed_payment_is_new_after_approval_only(self):
        prior = {"stage:confirmed", "status:regulatory-approved"}
        for title, lead in (
            ("루멘스바이오스, 폴라리스우노 인수 잔금 납입 완료", "잔금 지급 등 관련 거래 절차를 완료했다."),
            ("새봄, 가온 인수대금 납입 완료", ""),
            ("새봄, 가온 인수대금 5200억원 납입했다", ""),
            ("새봄, 가온 인수 완료", "새봄은 23일 인수대금을 전액 납입했다. 22일 공정위가 기업결합을 승인했다."),
        ):
            with self.subTest(title=title):
                row = self.classify(title, lead)
                facts = material_event_facts([row])
                self.assertEqual(row.deal_status, "completed")
                self.assertIn("status:completed", _material_additions(facts, prior))
                self.assertIn("status:completed", _telegram_visible_item_facts(row))
                self.assertNotIn("status:completed", _material_additions(facts, prior | facts))
        for phrase in ("납입 예정", "납입 완료 목표", "일부 납입 완료", "납입 실패", "납입 완료할 계획"):
            self.assertFalse(acquisition_payment_completed("새봄, 가온 인수대금 " + phrase))
