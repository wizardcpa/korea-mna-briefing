"""Review-only decisions from the December 24 morning and nearby counterexamples."""
import json
from unittest import TestCase

from newsclipper.review_choices import parse_choices
from newsclipper.review_packet import build_packet

INDUSTRY = "크리에이터 산업, 제작 넘어 사업화로…투자유치 14억원 성과"
FUND = "경과원, 1조5000억 G-펀드 앞세워 투자유치 판 키웠다"
CITY = "대구시, 2000억원 규모 첨단전략산업펀드 연계…지역 기업 투자유치 나선다"
PROMOTIONS = "하나금융, 이호성 부회장 선임···김영호 등 4명 부행장 승진"


class MorningHoldsTest(TestCase):
    def check(self, title, reason, facts=(), *, parties=(), snippet="", quote=None, also="", **fields):
        url = "https://example.org/1"
        first = dict(title=title, event_id="event:1", public_section="스타트업·IPO",
                     event_type="startup_funding", status="new", deal_status="announced",
                     transaction_parties=list(parties), material_facts=list(facts),
                     representative_article_id="1", source_links=[dict(article_id="1", url=url, title=title)])
        first.update(fields)
        if also:
            first["source_links"].append(dict(article_id="2", title=also, url="https://example.org/2"))
        cards = [first, *(dict(title="공시", event_id=f"event:{i}", public_section="주요 공시") for i in (2, 3))]
        when = "2026-12-24T08:15:00+09:00"
        packet = build_packet(dict(delivery_cards=cards, generated_at=when, collection_cutoff_at=when),
                              run_id="51460624790", attempt="1", snippets={url: snippet})
        choice = dict(id=1, reason=reason, quote=quote or title)
        suggested = choice in packet["options"]
        # An editor may suggest holds that were not listed.
        result = {k: packet[k] for k in ("date", "run_id", "attempt", "test", "digest")}
        result.update(schema="ma-review-result-v1", holds=[choice], watch=[], flags=[])
        decisions = parse_choices(json.dumps(result).encode(), packet, cards)
        self.assertEqual(suggested, bool(decisions["holds"]))
        return decisions["holds"]

    def test_review_holds_require_programme_or_routine_personnel_evidence(self):
        self.assertTrue(self.check(INDUSTRY, "non_transaction", ["price:14억원"],
                                   snippet="미디어 스타트업의 발굴·육성부터 투자유치까지 전 주기 지원을 추진했다."))
        self.assertTrue(self.check(FUND, "support_only", ["amount:krw:1.5조"], parties=["경과원"],
                                   snippet="기업공개와 인수합병 등 성장 전략을 논의하도록 지원했다."))
        self.assertTrue(self.check(CITY, "support_only", ["funding-target:krw:2000억", "status:funding-process"],
                                   parties=["대구시"], deal_status="process",
                                   snippet="시리즈 B 이상의 성장 단계에 진입한 기업이 대상이다."))
        self.assertTrue(self.check(PROMOTIONS, "non_transaction", ["status:observed"], parties=["하나금융"],
                                   event_type="governance", deal_status="unknown"))

    def test_amount_must_belong_to_the_named_programme(self):
        for fact in ("amount:krw:150억", "amount:usd:1.5억", "round:series-b", "price:300억원",
                     "filing:share-acquisition", "status:contract", "stake-ratio:23"):
            with self.subTest(fact=fact):
                self.assertFalse(self.check(FUND, "support_only", ["amount:krw:1.5조", fact]))
        self.assertFalse(self.check(FUND, "support_only", parties=["다른기업"]))
        self.assertFalse(self.check(FUND, "support_only", quote="펀드 앞세워"))
        self.assertFalse(self.check(INDUSTRY, "non_transaction", quote="투자유치 14억원 성과"))
        self.assertFalse(self.check(INDUSTRY, "non_transaction", status="updated"))
        self.assertFalse(self.check(CITY, "support_only", deal_status="completed"))

    def test_real_funding_succession_and_disposal_are_preserved(self):
        self.assertFalse(self.check(INDUSTRY, "non_transaction", snippet="다온은 14억 원의 투자를 유치했다."))
        self.assertFalse(self.check(CITY, "support_only", also="새봄, 벤처펀드에서 20억원 투자 유치"))
        self.assertFalse(self.check(FUND + "…새봄, 300억 후속 투자 유치", "support_only"))
        self.assertFalse(self.check("가온산업, 제작 넘어 사업화로…투자유치 14억원 성과", "non_transaction"))
        self.assertFalse(self.check(PROMOTIONS, "non_transaction", event_type="governance",
                                    snippet="최대주주 변경으로 경영권 승계가 시작됐다."))
        self.assertFalse(self.check(PROMOTIONS + "…오너 3세 승계", "non_transaction", event_type="governance"))
        self.assertFalse(self.check("바이오플러스, 자회사 매각해 585억 확보…3년 만에 12.5배 회수",
                                    "retrospective", ["price:585억원"], quote="3년 만에", event_type="mna"))
