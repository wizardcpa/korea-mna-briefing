"""A DART correction's old amount must not masquerade as its current value."""
import unittest

from newsclipper.dart_details import (
    _extract_transaction_material_fields,
    _extract_transaction_value,
    extract_dart_transaction_detail,
)


class September18DartValueFollowupTests(unittest.TestCase):
    def values(self, rows):
        return (
            _extract_transaction_value(rows),
            _extract_transaction_material_fields(rows, parties=[], role_values={}).get("transaction_amount", ""),
        )

    def test_both_amount_fields_use_the_corrected_value(self):
        rows = [["항목", "정정 전", "정정 후"], ["양수금액", "100원", "200원"]]
        self.assertEqual(self.values(rows), ("200원", "200원"))

    def test_blank_deleted_and_absent_after_values_never_revive_before_amount(self):
        for value in ("", " ", "-", "—", "삭제", "기재 삭제", "항목삭제", "공란", "해당사항 없음"):
            with self.subTest(value=value):
                rows = [["항목", "정정 전", "정정 후", "정정 사유"],
                        ["취득금액", "100원", value, "이전 100원 기재 삭제"]]
                self.assertEqual(self.values(rows), ("", ""))
        self.assertEqual(self.values([["항목", "정정 전", "정정 후"], ["양수금액", "100원"]]), ("", ""))

    def test_after_column_can_precede_before_column(self):
        rows = [["항목", "정정 후 내용", "정정 전 내용"], ["거래금액", "300원", "100원"]]
        self.assertEqual(self.values(rows), ("300원", "300원"))

    def test_table_boundary_resets_only_the_column_scope(self):
        rows = [["항목", "정정 전", "정정 후"], ["합병기일", "2026-09-01", "2026-10-01"],
                [], ["취득금액", "400원", "주석 999원"]]
        self.assertEqual(self.values(rows), ("400원", "400원"))
        # A later ordinary table may provide an explicit current value; its
        # second cell must not be read as a correction reason/after column.
        rows = [["항목", "정정 전", "정정 후"], ["양수금액", "100원", ""],
                [], ["취득금액", "400원", "주석 999원"]]
        self.assertEqual(self.values(rows), ("400원", "400원"))

    def test_normal_table_amounts_and_zero_are_preserved(self):
        for value in ("2,706,163,546,103", "600,000,000,000", "0원", "1,200.50 USD"):
            self.assertEqual(self.values([["2. 양수내역", "양수금액(원)(A)", value]]), (value, value))

    def test_amount_correction_agrees_in_full_document_extraction(self):
        doc = """<TABLE><TR><TD>항목</TD><TD>정정 전</TD><TD>정정 후</TD></TR>
        <TR><TD>양수금액</TD><TD>100원</TD><TD>200원</TD></TR></TABLE>"""
        detail = extract_dart_transaction_detail(doc, corp_name="한빛산업",
            report_name="[기재정정]타법인주식및출자증권취득결정")
        self.assertEqual(detail["transaction_value"], "200원")
        self.assertEqual(detail["transaction_material_fields"]["transaction_amount"], "200원")

    def test_deleted_amount_stays_absent_in_full_document_extraction(self):
        doc = """<TABLE><TR><TD>항목</TD><TD>정정 전</TD><TD>정정 후</TD></TR>
        <TR><TD>양수금액</TD><TD>100원</TD><TD>삭제</TD></TR></TABLE>"""
        detail = extract_dart_transaction_detail(doc, corp_name="한빛산업",
            report_name="[기재정정]타법인주식및출자증권취득결정")
        self.assertNotIn("transaction_value", detail)
        self.assertNotIn("transaction_amount", detail.get("transaction_material_fields", {}))

    def test_empty_html_after_cell_cannot_shift_numeric_reason_into_amount(self):
        doc = """<TABLE><TR><TD>항목</TD><TD>정정 전</TD><TD>정정 후</TD><TD>정정 사유</TD></TR>
        <TR><TD>양수금액</TD><TD>100원</TD><TD></TD><TD>100원 오류</TD></TR></TABLE>"""
        detail = extract_dart_transaction_detail(doc, corp_name="한빛산업",
            report_name="[기재정정]타법인주식및출자증권취득결정")
        self.assertNotIn("transaction_value", detail)
        self.assertNotIn("transaction_amount", detail.get("transaction_material_fields", {}))

    def test_empty_html_before_cell_preserves_corrected_column_position(self):
        doc = """<TABLE><TR><TD>항목</TD><TD>정정 전</TD><TD>정정 후</TD><TD>정정 사유</TD></TR>
        <TR><TD>양수금액</TD><TD></TD><TD>200원</TD><TD>누락 항목 추가</TD></TR></TABLE>"""
        detail = extract_dart_transaction_detail(doc, corp_name="한빛산업",
            report_name="[기재정정]타법인주식및출자증권취득결정")
        self.assertEqual(detail["transaction_value"], "200원")
        self.assertEqual(detail["transaction_material_fields"]["transaction_amount"], "200원")


if __name__ == "__main__":
    unittest.main()
