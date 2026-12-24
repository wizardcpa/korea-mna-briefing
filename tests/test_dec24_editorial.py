"""Current consideration, discontinued transactions and substantive corrections."""
from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _price_facts, material_event_facts
from newsclipper.filing_summaries import corrected_share_schedule
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_cluster_lines, dart_correction_line

NOW = datetime.fromisoformat("2026-12-24T08:12:00+09:00")


def article(title):
    return classify_item(NewsItem(title, "https://example.org/news", "news", NOW, ""), load_queries())


class ReviewSignalTests(TestCase):
    def test_refund_after_cancellation_is_not_a_signed_purchase(self):
        row = article("SD바이오, 아스타 인수 계약 깨고 240억 돌려달라면서 이사진 교체 요구…왜?")
        self.assertEqual(row.deal_status, "failed")
        self.assertFalse({"price:240억원", "stage:confirmed", "status:contract"} & material_event_facts([row]))
        self.assertEqual(_price_facts("계약금 30억원 반환 요구…다른 자회사 지분 150억원에 매각"), {"price:150억원"})

    def test_assets_managed_and_previous_price_estimates_are_not_consideration(self):
        title = "EA자산운용, 3조 굴리는 메테우스자산운용 인수"
        self.assertNotIn("price:3조원", material_event_facts([article(title)]))
        self.assertEqual(_price_facts("3조 굴리는 한빛자산운용 지분 200억원에 인수"), {"price:200억원"})
        row = article("KCC글라스 '건자재 M&A' 접고 인니·첨단소재 내실 다진다")
        self.assertEqual(row.deal_status, "failed")
        self.assertFalse(_price_facts("시장에서 거론된 예상 매각가는 4000억원"))
        self.assertNotEqual(article("한빛기업, M&A 재개…내실 다진다").deal_status, "failed")

    def test_new_filed_date_takes_precedence_over_approval_recap_for_same_target(self):
        news = article("공정위, 다우-CJ 컨소시엄의 중앙일보 인수 승인")
        filing = NewsItem("사람인 - [기재정정]타법인주식및출자증권취득결정",
                          "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261223900725", "OpenDART", NOW,
                          "", "dart", metadata={
            "dart_is_correction": True, "dart_detail_status": "ok",
            "dart_report_family": "타법인주식및출자증권취득결정",
            "dart_correction_reason": "선행조건 충족에 따른 취득예정일자 변경",
            "dart_correction_changes": [
                {"item": "취득예정일자", "before": "2026-12-23", "after": "2026-12-24"},
                {"item": "기타 투자판단과 관련한 중요사항", "after": "취득예정일자는 선행조건 충족으로 확정"},
            ],
            "transaction_material_fields": {"parties": ["사람인", "중앙일보"], "target": "중앙일보",
                                            "closing_date": "2026-12-24"},
            "transaction_party_roles": {"target": ["중앙일보"]},
        })
        cluster = IssueCluster("test", news, [news, classify_item(filing, load_queries())])
        lines = _telegram_cluster_lines(cluster, 1, True)
        self.assertIn("사람인, 중앙일보 주식 취득 예정일 2026.12.23→2026.12.24로 변경", lines[0])
        self.assertIn(filing.url, " ".join(lines))
        self.assertNotIn("거래 종결", " ".join(lines))
        filing.metadata["transaction_party_roles"]["buyer"] = ["다른법인"]
        self.assertEqual(corrected_share_schedule(filing), ("", {}))

    def test_correction_footnote_is_not_a_change(self):
        metadata = {"dart_correction_changes": [
            {"item": "기타", "before": "(주1) 정정 전", "after": "(주1) 정정 후"},
            {"item": "교환의 효과", "before": "(주1) 정정 전", "after": "(주1) 정정 후"}]}
        self.assertEqual(dart_correction_line(metadata), "")
        metadata["dart_correction_reason"] = "설명 보완"
        self.assertIn("설명 보완", dart_correction_line(metadata))
