import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import _price_facts, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.tender_terms import review_tender_terms
from newsclipper.renderers import _card_amount_candidates, _telegram_delivered_facts, _telegram_supplement_entries, _transaction_amount


class StageAndAmountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", *, origin="naver_news", metadata=None):
        item = NewsItem(title, f"https://example.com/{title}", "test",
                        datetime(2026, 12, 3, tzinfo=timezone.utc), snippet, origin, metadata or {})
        return classify_item(item, self.queries)

    def test_merge_of_search_snippets_does_not_close_a_pending_deal(self):
        row = self.row("두나무 김형년 부회장 사의…기업결합, 지배구조 규제에 직면",
                       "주식교환 세 차례 연기…공정위 심사 1년 넘겨 | "
                       "주식매수청구권 1조2000억원…거래 종결 변수 | 주식교환 완료 후 1년 이내에")
        self.assertNotIn("status:completed", material_event_facts([row]))
        closed = self.row("한빛그룹, 누리화학 인수 완료", "거래 종결 변수였던 심사도 통과했다.")
        self.assertIn("status:completed", material_event_facts([closed]))

    def test_historical_bid_and_a_distinct_current_selection(self):
        old = "경남은행 인수 우선협상대상자로 선정되자, 도는 2014년 1월 약정을 해지했다."
        review = self.row("BNK금융, 부산·경남은행 통합 검토…경남은행 인수 때 잃었던 도금고 지킬까", old)
        self.assertNotIn("status:preferred-bidder", material_event_facts([review]))
        selected = self.row("경남은행 인수 우선협상대상자 선정", old + " 이번에는 한빛금융을 우선협상대상자로 선정했다.")
        self.assertIn("status:preferred-bidder", material_event_facts([selected]))

    def test_nonbinding_and_book_values_do_not_become_price_or_followup(self):
        cases = ["매각가 2조원대에 자금력 관건", "희망 매각가 2000억원…협의 중",
                 "인수 협상자에 한빛그룹…인수가 5000억원대 거론",
                 "인수 희망 가격은 약 9000억원", "장부가 350억인 사옥도 매각 추진"]
        for snippet in cases:
            with self.subTest(snippet=snippet):
                row = self.row("한빛그룹, 누리화학 경영권 매각 추진", snippet)
                self.assertFalse(_card_amount_candidates(snippet, headline=False))
                self.assertFalse(_transaction_amount(row))
                self.assertFalse(any(f.startswith("price:") for f in material_event_facts([row])))
        self.assertEqual(_price_facts("인수 희망가 100억원, 실제 매각가는 120억원으로 계약 체결"),
                         {"price:120억원"})

    def test_tender_question_is_not_failure(self):
        pending = self.row("메타바이오메드 공개매수 실패하나…지분경쟁 조짐에 ‘상한가’")
        self.assertNotIn("status:failed", material_event_facts([pending]))
        failed = self.row("메타바이오메드 공개매수 실패…응모 부족으로 인수 무산")
        self.assertIn("status:failed", material_event_facts([failed]))

    def test_separate_unit_and_cap_require_the_same_bidder_and_filing(self):
        filing = self.row("메타바이오메드 - 공개매수신고서", origin="dart",
                          metadata={"transaction_party_roles": {"target": ["메타바이오메드"]}})
        unit = self.row("지투지바이오, 메타바이오메드 공개매수로 경영권 확보 추진", "매수 가격은 주당 4500원")
        cap = self.row("지투지바이오, 메타바이오메드 M&A 추진", "최대 489억원을 투입해 지분 40%를 공개매수")
        facts = ["price:4500원", "price:489억원"]
        response = self.row("[단독] 오석송 메타바이오메드 대표 대응 논의", "공개매수 대응책을 검토한다.")
        cluster = IssueCluster("tender", unit, [filing, unit, cap, response])
        result = review_tender_terms(cluster.items, facts)
        self.assertTrue(result["suppress_amount"])
        self.assertEqual(result["selected_amount_free_url"], unit.item.url)
        self.assertNotIn("verified_tender_terms", result)
        document = """
            <table>
            <tr><td>공개매수자</td><td>ㆍ성명 : 주식회사 지투지바이오 ■ 회사</td></tr>
            <tr><td>공개매수 대상회사명</td><td>주식회사 메타바이오메드</td></tr>
            <tr><td>매수 예정 수량(비율)</td><td>최소 7,064,576주 최대 10,868,578주</td></tr>
            <tr><td>매수 가격</td><td>주당 4,500원</td></tr>
            <tr><td>공개매수대금(A)</td><td>현금</td><td>최대 48,908,601,000원</td></tr>
            </table>
        """
        def detail(html):
            return extract_dart_transaction_detail(html, corp_name="메타바이오메드", report_name="공개매수신고서")

        self.assertNotIn("dart_tender_terms", detail(document.replace("10,868,578", "10,868,580")))
        filing.item.metadata["dart_tender_terms"] = detail(document)["dart_tender_terms"]
        terms = review_tender_terms(cluster.items, facts)["verified_tender_terms"]
        self.assertEqual(terms["maximum_consideration_krw"], 48_908_601_000)
        self.assertEqual(terms["maximum_shares"], 10_868_578)
        self.assertEqual(set(terms["facts"]), {"condition:tender-unit-krw:4500", "condition:tender-cap-eok:489",
                                              "filing:tender-offer-report"})
        unit.item.metadata.update(_publication_tender_terms=terms, _publication_amount="omit",
                                  _publication_primary_url=unit.item.url)
        self.assertEqual(_telegram_supplement_entries(unit)[0][0], "공개매수 신고 · 주당 4,500원 · 매수대금 최대 약 489억 원")
        self.assertTrue(set(terms["facts"]) <= _telegram_delivered_facts(cluster))
        self.assertFalse(any(fact.startswith("price:") for fact in _telegram_delivered_facts(cluster)))
        self.assertIsNone(review_tender_terms(cluster.items, [*facts, "price:550억원"]))
        cap.item.title = "한빛그룹, 메타바이오메드 M&A 추진"
        self.assertIsNone(review_tender_terms(cluster.items, facts))
