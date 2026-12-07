import json
import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import _dart_item_family_keys, history_event_id, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import _validated_parties
from newsclipper.renderers import delivery_cluster_title
from scripts.replay_saved_collection import ARCHIVED_EXCHANGES, restore_archived_exchange
from newsclipper.share_exchange import bind_share_exchange_updates


DAY = datetime(2026, 12, 2, 16, tzinfo=timezone.utc)
REPORT = "[기재정정]주요사항보고서(주식교환ㆍ이전결정)"
DOCUMENT = """
<table>
<tr><td>항목</td><td>정정사유</td><td>정정 전</td><td>정정 후</td></tr>
<tr><td>효과</td><td rowspan="3">일정 변경</td><td>종전</td><td>변경</td></tr>
<tr><td>8. 교환ㆍ이전일정 - 교환ㆍ이전일자</td><td>2026년 12월 08일</td><td>2026년 12월 18일</td></tr>
<tr><td>신주의 상장예정일</td><td>2026년 12월 28일</td><td>2027년 01월 08일</td></tr>
</table>
<table>
<tr><td>2. 교환ㆍ이전 대상법인</td><td>가. 회사명</td><td>원스토어 주식회사(One store Co., Ltd.)</td></tr>
<tr><td>9. 교환ㆍ이전 후 완전모회사명</td><td>주식회사 넥써쓰(NEXUS Co., Ltd.)</td></tr>
</table>
"""


def filing(receipt="20261202000305"):
    detail = extract_dart_transaction_detail(DOCUMENT, corp_name="원", report_name=REPORT)
    detail.update(
        receipt_no=receipt, corp_code="01042429", dart_is_correction=True, dart_detail_status="ok",
        entity_refs=[{"entity_id": "dart:01042429", "name": "원", "role": "issuer"}],
    )
    detail["transaction_material_fields"].update(
        ownership_relationship="계열회사", exchange_ratio="(주)넥써쓰 : 원스토어(주) = 1 : 1.6999445",
    )
    return NewsItem("원 - " + REPORT, "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt,
                    "dart", DAY, REPORT, "dart", detail)


def article(title, index=1):
    return NewsItem(title, f"https://news.example/{index}", "news", DAY, "", "naver_news", {})


class ShareExchangeTest(unittest.TestCase):
    def test_counterparty_is_parent_when_issuer_reports_for_its_subsidiary(self):
        document = """
            <table>
            <tr><td>종속회사인</td><td>원스토어(주)</td></tr>
            <tr><td>교환ㆍ이전 대상법인</td><td>회사명</td><td>(주)넥써쓰</td></tr>
            <tr><td>완전모회사명</td><td>(주)넥써쓰</td></tr>
            </table>
        """
        detail = extract_dart_transaction_detail(document, corp_name="원", report_name=REPORT)
        self.assertEqual(detail["transaction_party_roles"], {"buyer": ["넥써쓰"], "target": ["원스토어"]})

    def test_live_table_and_local_rename_do_not_need_a_reviewed_receipt(self):
        report = filing("20261202009999")
        self.assertEqual(report.metadata["transaction_party_roles"], {"buyer": ["넥써쓰"], "target": ["원스토어"]})
        news = article("원(구 넥써쓰), 원스토어 완전자회사 편입 연기…주식교환 18일로 변경")
        bind_share_exchange_updates([report, news])
        self.assertEqual(report.metadata["transaction_party_roles"], {"buyer": ["원"], "target": ["원스토어"]})
        self.assertEqual(news.metadata["_exchange_update"]["listing"], "신주 상장 예정일 2027년 1월 8일")
        self.assertNotIn("dart_original_receipt_no", report.metadata)

    def test_archived_filing_recovers_only_the_verified_receipt_and_links_both_reports(self):
        report = filing()
        report.metadata.update(
            transaction_party_roles={"buyer": ["넥써쓰"], "target": ["원"]},
            dart_correction_changes=[], dart_event_family_keys=["obsolete"],
        )
        items = [
            report,
            article("원(옛 넥써쓰), 원스토어 완전자회사 편입 연기…주식교환 18일로 변경"),
            article("[종목 브리핑] 원, 넥써쓰-원스토어 주식교환일 12월 18일로 변경", 2),
        ]
        bind_share_exchange_updates(items)
        self.assertFalse(report.metadata.get("_exchange_update"))
        source = json.loads(ARCHIVED_EXCHANGES.read_text())[report.metadata["receipt_no"]]
        self.assertTrue(restore_archived_exchange(report, source))
        bind_share_exchange_updates(items)
        bind_share_exchange_updates(items)
        self.assertEqual(len(report.metadata["dart_correction_changes"]), 2)
        queries = load_queries()
        rows = [classify_item(item, queries) for item in items]
        self.assertTrue(all(is_relevant(row.item, row) for row in rows))
        self.assertIn("dart:receipt:01042429:20260929000305", _dart_item_family_keys(rows[0]))
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual(history_event_id(cluster), "event:exchange:20260929000305")
        self.assertEqual(material_event_facts(rows), {"condition:exchange-date:2026-12-18"})
        self.assertEqual(delivery_cluster_title(cluster), "원(옛 넥써쓰), 원스토어 주식교환일 12월 8일→18일로 변경")
        self.assertNotIn("원", _validated_parties(cluster)[1])
        report.metadata["entity_refs"] = []
        self.assertIn("원", _validated_parties(cluster)[1])

    def test_no_fuzzy_link_from_currency_past_deal_or_conflicting_dates(self):
        report = filing()
        other = [
            article("SK플래닛, 원스토어 매각 이끈 CEO 투입…분리매각설"),
            article("가상기업 100억원, 원스토어 주식교환 18일로 변경"),
            article("넥써쓰, 원스토어 주식교환 11월 18일로 변경"),
            article("넥써쓰, 원스토어홀딩스 주식교환 18일로 변경"),
            article("넥써쓰, 원스토어 주식교환 신주 상장일 18일로 변경"),
        ]
        bind_share_exchange_updates([report, *other])
        self.assertTrue(all("_exchange_update" not in item.metadata for item in other))
        report.metadata["dart_correction_changes"].append(
            {"item": "교환일", "before": "2026-12-08", "after": "2026-12-20"}
        )
        bind_share_exchange_updates([report])
        self.assertNotIn("_exchange_update", report.metadata)
