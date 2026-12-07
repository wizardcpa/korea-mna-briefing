import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.filing_summaries import filing_summary_title
from newsclipper.sources.dart import DartClient
from scripts.replay_saved_collection import ARCHIVED_FILING_ROWS, restore_archived_filing_terms
from newsclipper.event_history import material_event_facts, record_sent_events
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import _card_amount_candidates, _telegram_title_facts, dart_correction_line


def filing(issuer, report, rows):
    document = "<table>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>" for cells in rows
    ) + "</table>"
    detail = extract_dart_transaction_detail(document, corp_name=issuer, report_name=report)
    return NewsItem(f"{issuer} - {report}", "https://example.com/filing", "DART", origin="dart", metadata=detail)


class DisclosurePresentationTests(unittest.TestCase):
    def test_business_sale_reads_subject_counterparty_and_won(self):
        rows = [["1. 양도영업", "자산운용 지원 사업"], ["3. 양도가액 (원)", "500,000,000"],
                ["6. 양수법인(회사와의 관계)", "유한회사 가온서비스(기타)"]]
        item = filing("다온", "영업양도결정", rows)
        self.assertEqual(filing_summary_title(item), "다온, 자산운용 지원 사업 양도 결정…양수인 가온서비스 · 5억 원")
        rows[1][0] = "3. 양도가액 (USD)"
        self.assertFalse(filing_summary_title(filing("다온", "영업양도결정", rows)))

    def test_only_exercised_call_is_reported_as_additional_acquisition(self):
        rows = [["1. 발행회사", "회사명", "다온전기㈜(구.가온전기㈜)"], ["취득금액(원)", "12,550,000,000"],
                ["지분비율(%)", "61.2"], ["13. 기타 투자판단과 관련한 중요사항",
                 "당사가 주식매도청구권(콜옵션)을 행사하여 해당 주식을 추가 취득하는 건입니다."]]
        item = filing("한빛", "타법인주식및출자증권취득결정", rows)
        self.assertEqual(filing_summary_title(item),
                         "한빛, 콜옵션 행사로 다온전기 주식 125.5억 원 추가 취득 결정…취득 후 지분율 61.2%")
        rows[-1][1] = "콜옵션을 행사하여 주식을 추가 취득할 수 있습니다."
        self.assertFalse(filing_summary_title(filing("한빛", "타법인주식및출자증권취득결정", rows)))

    def test_exercise_period_and_joint_venture_extension_from_correction_columns(self):
        meta = {"dart_correction_changes": [
            {"item": "풋옵션계약 등의 체결여부 -계약내용",
             "before": "4) 행사시기 : 거래종결일로부터 4년 경과 후 4. 토지환매권에 관한 사항",
             "after": "4) 행사시기 : 2029-10-01 ~ 2029-12-31 4. 토지 재매매예약에 관한 사항"},
            {"item": "기타 투자판단에 참고할 사항", "before": "-", "after": "5. 합작투자 계약기간: 2029년 12월 31일까지로 연장"}
        ]}
        result = dart_correction_line(meta)
        self.assertIn("풋옵션 행사기간 거래종결일로부터 4년 경과 후→2029.10.01~2029.12.31", result)
        self.assertIn("합작계약 2029.12.31까지 연장", result)
        meta["dart_correction_changes"][0]["after"] = "4. 토지 기간 2029-10-01 ~ 2029-12-31"
        self.assertNotIn("풋옵션 행사기간", dart_correction_line(meta))

    def test_option_timing_mentioned_in_previous_value_is_not_a_changed_closing_date(self):
        rows = [["정정항목", "정정전", "정정후"],
                ["풋옵션계약", "거래종결일로부터 4년 경과 후", "행사시기: 2029-10-01 ~ 2029-12-31"]]
        meta = filing("한빛전기", "[기재정정]타법인주식및출자증권취득결정", rows).metadata
        self.assertNotIn("closing_date", meta.get("transaction_material_fields", {}))

    def test_archived_row_requires_matching_receipt_and_retained_terms(self):
        item = NewsItem("이머니 - 영업양도결정", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204000021",
                        "DART", origin="dart", metadata={
                            "receipt_no": "20261204000021", "corp_code": "00805636",
                            "transaction_material_fields": {"transaction_amount": "1,000,000,000",
                                                            "ownership_relationship": "유한회사 더씨에이팩토리(기타)"}})
        forms = json.loads(ARCHIVED_FILING_ROWS.read_text())
        self.assertFalse(filing_summary_title(item))
        self.assertEqual(restore_archived_filing_terms([item], forms, {}, {}), ["20261204000021"])
        self.assertIn("종목추천 서비스 사업", filing_summary_title(item))
        item.metadata.pop("dart_filing_summary_terms")
        item.metadata["transaction_material_fields"]["ownership_relationship"] = "다른 회사"
        self.assertFalse(restore_archived_filing_terms([item], forms, {}, {}))
        self.assertFalse(filing_summary_title(item))

    def test_live_dart_client_retains_exact_disclosure_rows_without_archive_registry(self):
        doc = ("<table><tr><td>1. 양도영업</td><td>운송 사업</td></tr>"
               "<tr><td>3. 양도가액 (원)</td><td>500,000,000</td></tr>"
               "<tr><td>6. 양수법인(회사와의 관계)</td><td>주식회사 가온(기타)</td></tr></table>")
        row = dict(corp_name="한빛", corp_code="12345678", report_nm="영업양도결정",
                   rcept_no="20261207009999", rcept_dt="20261207")
        client = DartClient("test")
        day = datetime(2026, 12, 7).date()
        with patch.object(client, "_fetch_rows", return_value=[row]), patch(
                "newsclipper.dart_details._fetch_official_document", return_value=doc):
            item, = client.fetch(day, day, ["영업양도"])
        self.assertIn("운송 사업 양도 결정…양수인 가온 · 5억 원", filing_summary_title(item))
        evidence = item.metadata["dart_filing_summary_evidence"]
        self.assertEqual((evidence["kind"], evidence["receipt_no"], evidence["source_url"]),
                         ("collected_document_rows", row["rcept_no"], item.url))
        self.assertIn(["3. 양도가액 (원)", "500,000,000"], evidence["rows"])
        self.assertEqual(len(evidence["document_text_sha256"]), 64)

    def test_profit_abbreviations_are_not_offer_prices(self):
        for label in ("영업익", "순익", "영업손실"):
            with self.subTest(label=label):
                self.assertEqual(_card_amount_candidates(f"제일, ‘{label} 211억’ 가온바이오 인수 나선 까닭", headline=True), [])
        self.assertTrue(_card_amount_candidates("제일, 가온바이오를 211억원에 인수", headline=True))


    def test_malformed_archived_fields_and_nonfinancial_amounts_do_not_render(self):
        sale = filing("다온", "영업양도결정", [])
        for invalid in ([], [1], "없음", 3):
            sale.metadata["transaction_material_fields"] = invalid
            self.assertEqual(filing_summary_title(sale), "")
        for amount in (",", "9" * 4500, ""):
            sale.metadata.update(transaction_material_fields={"transaction_amount": amount},
                                 dart_filing_summary_terms={"kind": "business_sale", "won": amount,
                                                           "buyer": "한빛", "business": "통신 사업"})
            self.assertEqual(filing_summary_title(sale), "")
        sale.metadata.update(transaction_material_fields={"transaction_amount": "500"}, dart_filing_summary_terms=["wrong"])
        self.assertEqual(filing_summary_title(sale), "")
        self.assertEqual(dart_correction_line({"dart_correction_changes": ["unknown", None]}), "")

    def test_only_visible_filing_terms_are_sent(self):
        rows = [["1. 발행회사", "회사명", "다온전기㈜(구.가온전기㈜)"], ["취득금액(원)", "59,178,960,000"],
                ["지분비율(%)", "62.77"], ["취득주식수(주)", "360,000"],
                ["13. 기타 투자판단과 관련한 중요사항", "당사가 콜옵션을 행사하여 주식을 추가 취득하는 건입니다."]]
        item = ClassifiedItem(filing("한빛", "타법인주식및출자증권취득결정", rows), "확정", "", "high", 90, "")
        observed = material_event_facts([item])
        shown = _telegram_title_facts(item, filing_summary_title(item.item))
        self.assertIn("condition:call-option-exercised", shown & observed)
        self.assertIn("filing:share-acquisition", shown & observed)
        self.assertTrue(any(f.startswith("deal-field:holding-ratio:") for f in shown & observed))
        self.assertFalse(any(f.startswith(("deal-field:transaction-amount:", "deal-field:share-count:")) for f in shown))
        self.assertNotIn("condition:call-option-exercised", _telegram_title_facts(item, item.item.title))

    def test_date_correction_repeat_then_revised_exercise_window(self):
        day = datetime.fromisoformat("2026-12-07T08:12:00+09:00")
        relative = "거래종결일로부터 4년 경과 후"
        initial = "2029-10-01 ~ 2029-12-31"
        next_window = "2030-01-01 ~ 2030-03-31"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ledger = root / "events.json"

            def preview(number, before, after):
                date_ = day + timedelta(days=number)
                receipt = str(20261204900207 + number)
                detail = "3. 옵션에 관한 사항 4) 행사시기 : " + after
                report = "타법인주식및출자증권취득결정(자율공시)"
                item = NewsItem("대정화금 - [기재정정]" + report, "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt,
                                "OpenDART", date_ - timedelta(hours=2), report, "dart",
                                {"corp_code": "00250997", "receipt_no": receipt, "dart_report_family": report,
                                 "dart_detail_status": "ok", "transaction_type": "acquisition",
                                 "transaction_parties": ["대정화금", "에스케이케미칼대정"],
                                 "transaction_party_roles": {"target": ["에스케이케미칼대정"]},
                                 "transaction_material_fields": {"target": "에스케이케미칼대정", "closing_date": detail},
                                 "dart_is_correction": True, "dart_correction_changes": [
                                     {"item": "풋옵션계약", "before": "4) 행사시기 : " + before, "after": detail},
                                     {"item": "기타 투자판단", "before": "-", "after": "합작투자 계약기간: 2029년 12월 31일까지로 연장"}]})
                with (patch("newsclipper.pipeline.datetime", wraps=datetime) as clock,
                      patch("newsclipper.pipeline.sample_items", return_value=[item])):
                    clock.now.side_effect = lambda tz=None: date_.astimezone(tz)
                    result, _ = run_pipeline("sample", root / "preview", event_ledger_path=ledger)
                return result

            first = preview(0, relative, initial)
            event, = first.display_event_ids
            self.assertIn("condition:put-option-period:2029.10.01~2029.12.31", first.delivered_event_facts[event])
            self.assertIn("condition:joint-venture-end:2029.12.31", first.delivered_event_facts[event])
            self.assertFalse(any(f.startswith("deal-field:closing-date:") for f in first.event_facts[event]))
            record_sent_events(first, ledger, recorded_at=day)
            self.assertEqual(preview(1, relative, initial).display_event_ids, [])
            revised = preview(2, initial, next_window)
            self.assertEqual(revised.display_event_ids, [event])
            self.assertIn("condition:put-option-period:2030.01.01~2030.03.31", revised.delivered_event_facts[event])
