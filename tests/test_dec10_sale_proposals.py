import unittest
from datetime import datetime
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.identity_hygiene import clean_event_identity
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.proposal_clusters import group_sale_proposals
from newsclipper.renderers import _cluster_primary_item, _cluster_transaction_parties, _telegram_delivered_facts


class SaleProposalTests(unittest.TestCase):
    def setUp(self):
        self.day = datetime.fromisoformat("2026-12-09T18:00:00+09:00")
        self.queries = load_queries()

    def row(self, title, body=""):
        return classify_item(NewsItem(title, "https://example.com/" + str(sum(map(ord, title))), "press",
                                     self.day, body, "news_search"), self.queries)

    def groups(self, *rows):
        return group_sale_proposals([IssueCluster(str(i), r, [r]) for i, r in enumerate(rows)])

    def test_issuer_response_and_control_sale_keep_one_unconfirmed_update(self):
        issuer = self.row('대동, M&A 매물설에 "확정된 바 없다"', '회사 측은 확정된 사항이 없다고 공시했다.')
        process = self.row("'79년 역사' 대동, 경영권 매각 나선다")
        debt = self.row("농기계 1위 대동이 어쩌다…1조 빚에 경영권 매각까지 검토")
        result = run_daily_preflight([issuer, process, debt])
        c, = result.clusters
        self.assertEqual(history_event_id(c), "event:ownership-transfer:대동")
        self.assertIs(_cluster_primary_item(c), issuer)
        self.assertEqual(_cluster_transaction_parties(c), ["대동"])
        self.assertEqual(_telegram_delivered_facts(c), {"status:unconfirmed", "stage:ongoing"})

    def test_domestic_description_and_ticker_must_name_the_same_target(self):
        from newsclipper.target_market import assess_target_market
        issuer = self.row('가나다, M&A 매물설에 "확정된 바 없다"', '가나다(123456)는 미확정이라고 공시했다.')
        process = self.row("가나다, 경영권 매각 추진", "국내 대표 농기계 기업 다라마가 인수를 검토한다.")
        c, = self.groups(issuer, process)
        self.assertFalse(assess_target_market(c, {})["country"])
        process.item.raw_snippet = "국내 대표 농기계 기업 가나다가 경영권 매각을 검토한다."
        self.assertEqual(assess_target_market(c, {})["country"], "KR")

    def test_different_unit_and_new_contract_are_excluded(self):
        issuer = self.row('가나다, M&A 매물설에 "확정된 바 없다"', "확정된 사항이 없다고 공시했다.")
        process = self.row("가나다, 경영권 매각 추진")
        unit = self.row("가나다, 자동차 사업부 매각 추진")
        contract = self.row("가나다, 경영권 매각 계약 체결")
        c = next(c for c in self.groups(issuer, process, unit, contract) if issuer in c.items)
        self.assertCountEqual(c.items, [issuer, process])

    def test_performance_concession_is_not_a_company(self):
        from newsclipper.issues import _headline_ownership_event_id
        row = self.row("[가나다의 민낯] 호실적에도 매각설…성장세 물음표", "가나다의 매각설이 거론된다.")
        self.assertEqual(_headline_ownership_event_id(row), "event:ownership-transfer:가나다")
        row.item.raw_snippet = "다라마의 매각설이 거론된다."
        self.assertIsNone(_headline_ownership_event_id(row))

    def test_named_buyer_does_not_replace_the_sold_company(self):
        from newsclipper.sale_objects import named_share_sale
        title = "대상, 홍보에너지 VIG에 705억 매각…창업일가 지분도 정리"
        row = self.row(title, "VIG파트너스는 홍보에너지 발행주식 전량을 인수했다.")
        cluster = IssueCluster("deal", row, [row])
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:홍보에너지")
        self.assertEqual(_cluster_transaction_parties(cluster), ["대상", "홍보에너지", "VIG"])
        self.assertIsNone(named_share_sale(title, "다른기업 지분 전량을 인수했다."))

    def test_owner_of_named_sale_asset_is_not_the_target(self):
        response = self.row('웅진, 렉스필드CC 매각설에 "검토 중"')
        commentary = self.row("웅진, 렉스필드CC 편입 때 961억 회계이익…2년도 안 돼 매각 추진",
                              "웅진이 라미드그룹을 렉스필드CC 매각 우선협상대상자로 선정했다.")
        c, = self.groups(response, commentary)
        self.assertEqual(history_event_id(c), "event:ownership-transfer:렉스필드cc")
        self.assertEqual(_cluster_primary_item(c), response)
        self.assertIn("status:preferred-bidder", material_event_facts(c))
        self.assertFalse(any(f.startswith("price:") for f in _telegram_delivered_facts(c)))

    def test_alias_requires_same_buyer_and_fraction(self):
        full = 'SK이노베이션이 비톨(Vitol)에 SK인천석유화학 지분 50%를 매각하는 방안을 추진한다. 비톨과 공동경영에 나서는 방식이다.'
        review = '비톨의 SK인천석유화학 지분 인수 건을 기업결합 간이심사 대상으로 지정했다.'
        a = self.row('SK이노베이션, 인천석화 지분 50% 매각 추진', full)
        b = self.row('SK, 인천석유화학 지분 50% 매각', review)
        small = self.row('SK, 인천석유화학 지분 20% 매각', review)
        other = self.row('SK, 인천석유화학 지분 50% 매각…다른 원매자', full.replace('비톨', '브라보'))
        c = next(c for c in self.groups(a, b, small, other) if a in c.items)
        self.assertCountEqual(c.items, [a, b])
        self.assertEqual(set(_cluster_transaction_parties(c)), {"비톨", "SK이노베이션", "SK인천석유화학"})
        self.assertIn("status:regulatory-review", material_event_facts(c))
        self.assertNotIn("status:regulatory-approved", _telegram_delivered_facts(c))

    def test_count_debt_and_predicate_have_no_ownership_identity(self):
        for word in ("7번", "7차례", "차례", "빚에", "나선다"):
            self.assertEqual(clean_event_identity("event:ownership-transfer:" + word), "")
        self.assertEqual(clean_event_identity("event:ownership-transfer:11번가"), "event:ownership-transfer:11번가")
