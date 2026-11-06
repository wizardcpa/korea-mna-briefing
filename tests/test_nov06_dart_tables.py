"""Real OpenDART TE/TU cells must survive the production document parser."""
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.issues import cluster_items, select_event_representative
from newsclipper.event_history import history_event_id
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import _invalid_identity_subjects, run_pre_send_quality_gate
from newsclipper.renderers import render_telegram
from newsclipper.sources.dart import DartClient, dart_event_family_keys


FIXTURES = Path(__file__).parent / "fixtures" / "nov06_dart"


def detail(name, issuer, report):
    return extract_dart_transaction_detail(
        (FIXTURES / (name + ".xml")).read_text(encoding="utf-8"),
        corp_name=issuer, report_name=report,
    )


class November6DartTableTests(unittest.TestCase):
    def test_xml_values_restore_recipient_amount_shares_and_date(self):
        parsed = detail("seo_corrected", "서앤파트너스", "타법인주식및출자증권취득결정")
        self.assertEqual(parsed["transaction_party_roles"]["target"], ["에임드바이오"])
        self.assertEqual(parsed["transaction_value"], "2,658,004,943")
        fields = parsed["transaction_material_fields"]
        self.assertEqual(fields["share_count"], "127,637")
        self.assertEqual(fields["holding_ratio"], "0.20")
        self.assertEqual(fields["closing_date"], "2026.11.10")

    def test_business_transfer_counterparties_and_million_won_unit(self):
        seller = detail("ls_metal", "엘에스메탈", "특수관계인에대한영업양도")
        buyer = detail("ls_global", "엘에스글로벌인코퍼레이티드", "특수관계인으로부터영업양수")
        for parsed in (seller, buyer):
            with self.subTest(parsed=parsed["transaction_type"]):
                self.assertEqual(parsed["transaction_party_roles"], {
                    "buyer": ["엘에스글로벌인코퍼레이티드"], "seller": ["엘에스메탈"],
                })
                self.assertEqual(parsed["transaction_value"], "150400000000")
                self.assertEqual(parsed["transaction_material_fields"]["closing_date"], "2027.01.01")
                self.assertIn("동관", parsed["transaction_material_fields"]["business_scope"])

    def test_stock_disposal_counterparty_is_buyer(self):
        parsed = detail("kam_sale", "한국첨단소재", "주요사항보고서(타법인주식및출자증권양도결정)")
        self.assertEqual(parsed["transaction_party_roles"], {
            "target": ["루센트투자조합"], "buyer": ["비트맥스"], "seller": ["한국첨단소재"],
        })
        self.assertEqual(parsed["transaction_value"], "21,556,587,285")

    def test_exchange_legs_keep_distinct_targets_and_exact_amounts(self):
        underlying = detail("bitmax_buy", "비트맥스", "주요사항보고서(타법인주식및출자증권양수결정)")
        consideration = detail("kam_buy", "한국첨단소재", "타법인주식및출자증권취득결정")
        self.assertEqual(underlying["transaction_party_roles"]["target"], ["루센트투자조합"])
        self.assertEqual(consideration["transaction_party_roles"]["target"], ["비트맥스"])
        self.assertEqual(underlying["transaction_value"], "21,556,587,285")
        self.assertEqual(consideration["transaction_value"], "21,556,586,880")

    def test_header_only_numeric_fields_are_not_values(self):
        doc = """<TABLE><TR><TD>취득후 소유주식수 및 지분비율</TD>
        <TD>소유주식수(주)</TD><TE></TE></TR><TR><TD>취득금액</TD>
        <TE>확인 필요</TE></TR></TABLE>"""
        parsed = extract_dart_transaction_detail(doc, corp_name="한빛", report_name="타법인주식취득결정")
        self.assertNotIn("transaction_value", parsed)
        self.assertNotIn("share_count", parsed["transaction_material_fields"])

    def test_field_unit_overrides_prior_table_unit(self):
        doc = """<TABLE><TR><TD>(단위 : 백만원)</TD></TR></TABLE>
        <TABLE><TR><TD>취득금액(원)</TD><TE>150,400</TE></TR></TABLE>"""
        parsed = extract_dart_transaction_detail(doc, corp_name="한빛", report_name="타법인주식취득결정")
        self.assertEqual(parsed["transaction_value"], "150,400")

    def test_internal_merger_requires_named_ownership_proof(self):
        parsed = detail("skgas_merger", "SK가스", "합병등종료보고서(합병)")
        self.assertEqual(set(parsed["transaction_parties"]), {"SK가스", "에스케이어드밴스드"})
        self.assertTrue(parsed["internal_reorganization"])
        source = (FIXTURES / "skgas_merger.xml").read_text(encoding="utf-8")
        parsed = extract_dart_transaction_detail(source.replace("지분 100%", "지분 30%"),
                    corp_name="SK가스", report_name="합병등종료보고서(합병)")
        self.assertNotIn("internal_reorganization", parsed)

    def test_public_html_and_official_xml_yield_same_deal(self):
        import re
        xml = (FIXTURES / "seo_corrected.xml").read_text(encoding="utf-8")
        html = re.sub(r"<(\/?)T[EU]\b", r"<\1TD", xml, flags=re.I)
        parse = lambda document: extract_dart_transaction_detail(
            document, corp_name="서앤파트너스", report_name="타법인주식및출자증권취득결정")
        self.assertEqual(parse(xml), parse(html))

    def test_client_uses_official_xml_through_normal_entry_point(self):
        document = (FIXTURES / "seo_corrected.xml").read_text(encoding="utf-8")
        row = dict(corp_name="서앤파트너스", corp_code="01454776", rcept_no="20261105000539",
                   report_nm="[기재정정]타법인주식및출자증권취득결정", rcept_dt="20261105")
        client = DartClient(api_key="fixture")
        with patch.object(client, "_fetch_rows", return_value=[row]), patch(
            "newsclipper.dart_details._fetch_official_document", return_value=document
        ), patch("newsclipper.dart_details._fetch_public_document", side_effect=AssertionError("no fallback")):
            result = client.fetch(date(2026, 11, 5), date(2026, 11, 5), ["타법인주식"])
        self.assertEqual(result[0].metadata["transaction_party_roles"]["target"], ["에임드바이오"])
        self.assertEqual(result[0].metadata["dart_detail_status"], "ok")

    def test_issuer_only_document_is_not_reported_as_enriched(self):
        client = DartClient(api_key="fixture")
        row = dict(corp_name="한빛", corp_code="00000001", rcept_no="20261105000001",
                   report_nm="타법인주식및출자증권취득결정", rcept_dt="20261105")
        with patch.object(client, "_fetch_rows", return_value=[row]), patch(
            "newsclipper.dart_details._fetch_official_document", return_value="<TABLE><TR><TD>발행회사</TD></TR></TABLE>"
        ):
            result = client.fetch(date(2026, 11, 5), date(2026, 11, 5), ["타법인주식"])
        self.assertEqual(result[0].metadata["dart_detail_status"], "unavailable")


class November6CorrectionRepresentativeTests(unittest.TestCase):
    def filing(self, receipt, correction=False):
        parsed = detail("seo_corrected", "서앤파트너스", "타법인주식및출자증권취득결정")
        report = ("[기재정정]" if correction else "") + "타법인주식및출자증권취득결정"
        parsed.update(receipt_no=receipt, corp_code="01454776", dart_is_correction=correction,
                      dart_report_family="타법인주식및출자증권취득결정")
        parsed["dart_event_family_keys"] = dart_event_family_keys(
            report_name=report, corp_code="01454776", receipt_no=receipt,
            transaction_parties=parsed["transaction_parties"], is_correction=correction)
        news = NewsItem(title="서앤파트너스 - " + report,
                        url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt,
                        source="OpenDART", origin="dart", raw_snippet=report,
                        published_at=datetime(2026, 11, 5, 14, 59, 59, tzinfo=timezone.utc), metadata=parsed)
        return ClassifiedItem(news, "확정 딜/공시", "기타", "high", 30 if correction else 80, "", story_role="filing")

    def test_same_lot_prefers_latest_corrected_filing(self):
        original = self.filing("20261105000481")
        first = self.filing("20261105000533", True)
        latest = self.filing("20261105000539", True)
        for rows in ([original, first, latest], [latest, original, first]):
            self.assertIs(select_event_representative(rows), latest)
            clusters = cluster_items(rows)
            self.assertEqual(len(clusters), 1)
            self.assertIs(clusters[0].representative, latest)

    def test_different_target_or_lot_does_not_override_original(self):
        original = self.filing("20261105000481")
        for field, value in (("target", "다른회사"), ("share_count", "500"), ("closing_date", "2027.01.01")):
            correction = self.filing("20261105000539", True)
            correction.item.metadata["transaction_material_fields"][field] = value
            with self.subTest(field=field):
                self.assertIs(select_event_representative([original, correction]), original)

    def test_correction_cannot_replace_news_representative(self):
        correction = self.filing("20261105000539", True)
        news = deepcopy(correction)
        news.item.origin = "news_search"
        news.item.title = "서앤파트너스, 에임드바이오 주식 현물분배"
        self.assertIs(select_event_representative([correction, news]), news)


class November6BusinessTransferIntegrationTests(unittest.TestCase):
    def ls_filings(self):
        records = (
            ("ls_metal", "엘에스메탈", "특수관계인에대한영업양도", "20261105000324"),
            ("ls_global", "엘에스글로벌인코퍼레이티드", "특수관계인으로부터영업양수", "20261105000310"),
        )
        items = []
        for fixture, issuer, report, receipt in records:
            metadata = detail(fixture, issuer, report)
            metadata.update(receipt_no=receipt, dart_report_family=report)
            item = NewsItem(issuer + " - " + report,
                            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt,
                            "OpenDART", datetime(2026, 11, 5, 14, 59, 59, tzinfo=timezone.utc),
                            report, "dart", metadata)
            items.append(classify_item(item, load_queries()))
        return items

    def test_both_sides_become_one_card_with_both_original_links(self):
        items = self.ls_filings()
        combined = run_daily_preflight(items).clusters
        self.assertEqual(len(combined), 1)
        self.assertEqual(len(combined[0].items), 2)
        self.assertIn("business-transfer", history_event_id(combined[0]))
        gate = run_pre_send_quality_gate(
            combined, selected_event_ids=[history_event_id(combined[0])],
            as_of=datetime(2026, 11, 6, tzinfo=timezone.utc),
        )
        self.assertEqual(gate.public_event_ids, [history_event_id(combined[0])])
        message = render_telegram(Briefing(
            generated_at=datetime(2026, 11, 6, tzinfo=timezone.utc),
            items=items, top_items=[], delivery_clusters=combined,
            display_event_ids=gate.public_event_ids,
        ))
        self.assertIn("20261105000324", message)
        self.assertIn("20261105000310", message)
        self.assertEqual(message.count("원문 열기"), 1)

    def test_business_subject_quality_validation_requires_source_identity(self):
        items = self.ls_filings()
        cluster = run_daily_preflight(items).clusters[0]
        event_id = history_event_id(cluster)
        self.assertEqual(_invalid_identity_subjects(event_id, cluster=cluster), [])
        for item in cluster.items:
            item.item.metadata["transaction_material_fields"].pop("business_scope")
        self.assertTrue(_invalid_identity_subjects(event_id, cluster=cluster))

    def test_business_subject_quality_validation_still_rejects_invalid_parties(self):
        items = self.ls_filings()
        cluster = run_daily_preflight(items).clusters[0]
        event_id = history_event_id(cluster)
        for item in cluster.items:
            item.item.metadata["transaction_party_roles"]["buyer"] = ["소유주식수"]
        self.assertTrue(_invalid_identity_subjects(event_id, cluster=cluster))

    def test_different_businesses_survive_final_duplicate_gate(self):
        items = self.ls_filings()
        items[1].item.metadata["transaction_material_fields"]["business_scope"] = "자동차 부품 사업 전반"
        clusters = run_daily_preflight(items).clusters
        ids = [history_event_id(cluster) for cluster in clusters]
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=ids,
                                        as_of=datetime(2026, 11, 6, tzinfo=timezone.utc))
        self.assertEqual(set(gate.public_event_ids), set(ids))
        self.assertEqual(len(gate.public_event_ids), 2)

    def test_different_business_amount_or_date_keeps_separate_cards(self):
        for field, value in (("business_scope", "자동차 부품 사업 전반"),
                             ("transaction_amount", "160400000000"),
                             ("closing_date", "2027.02.01")):
            items = self.ls_filings()
            items[1].item.metadata["transaction_material_fields"][field] = value
            with self.subTest(field=field):
                combined = run_daily_preflight(items).clusters
                self.assertEqual(len(combined), 2)
                self.assertEqual(len({history_event_id(group) for group in combined}), 2)
                message = render_telegram(Briefing(
                    datetime(2026, 11, 6, tzinfo=timezone.utc), items, [],
                    delivery_clusters=combined,
                    display_event_ids=[history_event_id(group) for group in combined],
                ))
                self.assertEqual(message.count("원문 열기"), 2)


if __name__ == "__main__":
    unittest.main()
