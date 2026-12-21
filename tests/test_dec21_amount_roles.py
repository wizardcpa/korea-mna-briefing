"""Price facts must retain ownership scope and exclude other obligations."""
import unittest
from datetime import datetime, timedelta

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _price_facts, history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.pipeline import _transaction_materiality_won
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    _headline_transaction_values, _telegram_cluster_lines, _telegram_delivered_facts, public_cluster_section,
)
from newsclipper.sale_packages import fold_sale_packages, sale_package
from newsclipper.target_market import prepare_target_markets
from newsclipper.transaction_claims import amount_role_claims

DAY = datetime.fromisoformat("2026-12-18T17:00:00+09:00")


def reports():
    target = "다온물류 주식회사(Daon Link Co., Ltd.)"
    return [
        NewsItem("새봄상사 - 타법인주식및출자증권취득결정", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261218800566",
                 "DART", DAY, origin="dart", metadata={
                     "transaction_type": "acquisition", "dart_detail_status": "ok",
                     "receipt_no": "20261218800566", "transaction_parties": ["새봄상사", target],
                     "transaction_party_roles": {"target": [target]},
                     "transaction_material_fields": {"target": target, "share_count": "4,026,250",
                                                     "transaction_amount": "128,034,750,000", "holding_ratio": "100"},
                     "dart_target_nationality": {"target": target, "country": "KR"},
                 }),
        NewsItem("새봄상사, Daon Link 지분 100% 1,280억원에 인수", "https://one.kr/a", "one", DAY),
        NewsItem("한빛홀딩스, Daon Link 지분 768억원에 새봄상사에 매각", "https://two.kr/a", "two", DAY),
        NewsItem("한빛홀딩스, Daon Link 지분 새봄상사에 전량 매각", "https://three.kr/a", "three", DAY,
                 "한빛홀딩스는 18일 새봄상사와 Daon Link 주식 241만5750주(지분율 60%)를 약 768억 원에 매각한다."),
    ]


def resolve(rows):
    queries = load_queries()
    news = [classify_item(row, queries) for row in rows]
    cluster = IssueCluster("event:deal:다온물류|새봄상사|acquisition", news[2], news)
    return fold_sale_packages([cluster])[0]


class AmountRoleTests(unittest.TestCase):
    def test_one_buyer_and_one_of_several_sellers(self):
        cluster = resolve(reports())
        prepare_target_markets([cluster], DAY.date())
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        event = history_event_id(cluster)
        gate = run_pre_send_quality_gate([cluster], selected_event_ids=[event])
        self.assertEqual(gate.public_event_ids, [event])
        text = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        for label in ("새봄상사, Daon Link 지분 100% 인수 결정", "전체 취득금액 약 1,280억 원",
                      "한빛홀딩스 보유 지분 60% 매각대금 약 768억 원", "20261218800566"):
            self.assertIn(label, text)
        for facts in (material_event_facts(cluster), _telegram_delivered_facts(cluster)):
            self.assertEqual({f for f in facts if f.startswith("price:")}, {"price:1280억원"})
            self.assertIn("filing:share-acquisition", facts)
            self.assertNotIn("filing:share-disposal", facts)

    def test_arithmetic_alone_does_not_establish_price_scope(self):
        for old, new in (("241만5750", "241만5751"), ("60%", "65%"), ("768억", "769억"),
                         ("한빛홀딩스", "다른홀딩스"), ("새봄상사", "다른상사"), ("Daon", "Other"),
                         ("주식", "주식 | 다른 자산"), ("매각한다", "대출했다"),
                         ("한빛홀딩스는", "지난해 한빛홀딩스는")):
            with self.subTest(change=new):
                rows = reports()
                rows[3].raw_snippet = rows[3].raw_snippet.replace(old, new)
                self.assertIsNone(sale_package(resolve(rows).items))

    def test_do_not_overwrite_revisions_or_competing_totals(self):
        for case in ("price_change", "stale", "correction", "competing_total", "different_target"):
            with self.subTest(case=case):
                rows = reports()
                if case == "price_change":
                    rows[2].raw_snippet = "인수가를 변경했다."
                elif case == "stale":
                    rows[3].published_at -= timedelta(days=5)
                elif case == "correction":
                    rows[0].metadata["dart_is_correction"] = True
                elif case == "competing_total":
                    rows.append(NewsItem("새봄상사, Daon Link 지분 100% 768억원에 인수",
                                         "https://four.kr/a", "four", DAY))
                else:
                    rows[0].metadata["transaction_material_fields"]["target"] = "다른기업"
                self.assertIsNone(sale_package(resolve(rows).items))

    def test_guarantees_do_not_inflate_coverage_ranking(self):
        title = "도담, 라온 지분 100억원에 인수…별도 1조원 채무보증"
        self.assertEqual(_transaction_materiality_won(title), 100 * 100_000_000)
        self.assertEqual(_headline_transaction_values(title), (100 * 100_000_000, 0))

    def test_only_the_labelled_amount_is_not_a_price(self):
        for headline, role, price in (
            ("현대모비스, 1.6조 매수청구에도 램프 매각 추진", "appraisal_rights", set()),
            ("포스코인터내셔널, 인니 안다만 가스전 지분 인수 추진…2607억 채무보증", "guarantee", set()),
            ("램프 매각가 2조원…주식매수청구권 행사액 1.6조원", "appraisal_rights", {"price:2조원"}),
            ("채무보증 한도 최대 2607억 원…자회사 지분 500억 원에 인수", "guarantee", {"price:500억원"}),
            ("늘봄, 미화 2억달러 지급보증…새빛 지분 100억원에 인수", "guarantee", {"price:100억원"}),
        ):
            with self.subTest(headline=headline):
                self.assertEqual(_price_facts(headline), price)
                self.assertIn(role, [c["role"] for c in amount_role_claims(headline)])
