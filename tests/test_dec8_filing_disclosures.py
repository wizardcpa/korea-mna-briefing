import json
from copy import deepcopy
from pathlib import Path
import unittest

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.filing_parties import normalize_filing_parties
from newsclipper.filing_summaries import filing_summary, filing_terms
from newsclipper.event_history import filing_headline_facts
from newsclipper.models import NewsItem
from scripts.replay_saved_collection import ARCHIVED_FILING_ROWS, restore_archived_filing_terms


def filing(issuer, report, rows):
    doc = "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"
    detail = extract_dart_transaction_detail(doc, corp_name=issuer, report_name=report)
    return NewsItem(issuer + " - " + report, "https://dart.fss.or.kr/", "OpenDART", origin="dart", metadata=detail)


class DecemberDisclosureTest(unittest.TestCase):
    def test_verified_purchase_rows_render_archived_counts_amounts_and_percentages(self):
        forms = json.loads(Path(ARCHIVED_FILING_ROWS).read_text())
        for receipt, phrases in (
                ("20261207000409", ["컴포트랩", "20,000주", "592억 원", "100.00%"]),
                ("20261207900675", ["흥성엔지니어링", "14,061주", "약 77억 원", "33.48%"])):
            record = forms[receipt]
            target = record["matches"]["target"]
            meta = {"corp_code": record["corp_code"], "receipt_no": receipt,
                    "transaction_type": "acquisition", "transaction_party_roles": {"target": [target]},
                    "transaction_material_fields": deepcopy(record["matches"])}
            item = NewsItem(record["issuer"] + " - " + record["report"], record["source"], "OpenDART",
                            origin="dart", metadata=meta)
            self.assertEqual(restore_archived_filing_terms([item], forms, {}, {}), [receipt])
            title, shown = filing_summary(item)
            for phrase in phrases:
                self.assertIn(phrase, title)
            self.assertEqual("transaction_amount" in shown, receipt == "20261207000409")

    def test_live_purchase_requires_both_acquisition_scope_and_resulting_stake(self):
        report = "타법인주식및출자증권취득결정"
        rows = [["발행회사", "회사명", "솔빛전기"], ["취득주식수(주)", "1,000"], ["취득금액(원)", "200,000,000"],
                ["취득후 소유주식수 및 지분비율", "소유주식수(주)", "5,000"], ["지분비율(%)", "25.50"],
                ["취득방법", "전환사채 대용납입"], ["취득예정일자", "2026-11-25"]]
        item = filing("새롬전자", report, rows)
        title, shown = filing_summary(item)
        self.assertIn("솔빛전기 1,000주 2억 원에 취득 결정", title)
        self.assertIn("2026.11.25", title)
        self.assertEqual(shown["share_count"], "1,000")
        for i, row in ((3, ["현재 보유주식", "소유주식수(주)", "1,100"]), (5, ["취득방법", "신설 법인 현금 출자"])):
            changed = deepcopy(rows)
            changed[i] = row
            self.assertFalse(filing_terms(changed, report))

    def test_merger_uses_named_field_and_ratio_without_trading_table_columns(self):
        report = "주요사항보고서(회사합병결정)"
        item = filing("새롬전자", report, [
            ["4. 합병비율", "새롬전자(주) : (주)솔빛전기 = 1 : 0.25"],
            ["8. 합병상대회사", "회사명", "솔빛전기(주) (Solar Co., Ltd.)"],
            ["합병기일", "2027년 02월 01일"], ["사업연도", "거래상대방", "기타수익거래", "기타비용거래"]])
        self.assertNotIn("기타수익거래", item.metadata["transaction_parties"])
        normalize_filing_parties(item)
        self.assertEqual(filing_summary(item)[0], "새롬전자, 솔빛전기 합병 결정…합병기일 2027.02.01")
        item.metadata["transaction_party_roles"]["merger_party"] = ["솔빛기계"]
        self.assertFalse(filing_summary(item)[0])

    def test_correction_must_report_a_completed_purchase_or_a_real_deferral(self):
        item = NewsItem("새롬전자 - [기재정정]타법인주식및출자증권취득결정", "https://dart.fss.or.kr/", "OpenDART",
                        origin="dart", metadata={"transaction_party_roles": {"target": ["솔빛에너지"]},
                            "transaction_material_fields": {"target": "솔빛에너지", "holding_ratio": "28.60",
                                                           "closing_date": "2026-11-07"},
                            "dart_correction_reason": "주식 취득 완료에 따른 최종 취득주식수 등 확정",
                            "dart_correction_changes": [{"item": "기타 투자판단", "before": "취득 예정",
                                                         "after": "주식 취득 완료에 따른 확정 내역입니다."}]})
        self.assertIn("status:completed", filing_headline_facts(item))
        item.metadata["dart_correction_reason"] = "단순 문구 수정"
        self.assertFalse(filing_summary(item)[0])
        item.metadata.update(dart_correction_reason="승인 지연에 따른 일정 변경",
                             dart_correction_changes=[{"item": "취득예정일자", "before": "2026-11-07",
                                                       "after": "추후 확정 예정"}])
        item.metadata["transaction_material_fields"]["closing_date"] = "추후 확정 예정"
        self.assertIn("condition:acquisition-date-deferred:2026.11.07", filing_headline_facts(item))
        item.metadata["dart_correction_changes"][0]["item"] = "옵션 행사 예정일자"
        self.assertFalse(filing_summary(item)[0])
