from datetime import datetime
import unittest

from newsclipper.acquisition_approval import pending_acquisition
from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.config import load_queries
from newsclipper.event_history import _material_additions, history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import _cluster_to_dict, render_telegram


class AcquisitionApprovalTest(unittest.TestCase):
    def setUp(self):
        self.time = datetime.fromisoformat("2026-12-17T15:30:00+09:00")
        self.meta = {
            "transaction_type": "acquisition",
            "dart_is_correction": True,
            "dart_detail_status": "ok",
            "transaction_parties": ["새봄은행", "다온캐피탈"],
            "transaction_party_roles": {"target": ["다온캐피탈"]},
            "transaction_material_fields": {
                "target": "다온캐피탈", "closing_date": "2026-12-22", "holding_ratio": "100",
            },
            "dart_correction_reason": "금융당국 승인에 따른 취득예정일자 확정",
            "dart_correction_changes": [
                {"item": "취득예정일자", "before": "-", "after": "2026-12-22"},
            ],
        }

    def cluster(self, extra="새봄은행, 다온캐피탈 인수 확정…금융당국 승인"):
        queries = load_queries()
        articles = [
            NewsItem("새봄은행, 다온캐피탈 인수 완료", "https://example.org/closed", "wire", self.time),
            NewsItem(extra, "https://example.org/approved", "wire", self.time),
            NewsItem("새봄은행 - [기재정정]타법인주식및출자증권취득결정(자율공시)",
                     "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261217999999", "DART",
                     self.time, origin="dart", metadata=self.meta),
        ]
        rows = [classify_item(item, queries) for item in articles]
        return IssueCluster("event:deal:다온캐피탈|새봄은행|acquisition", rows[0], rows)

    def test_preclosing_report_cannot_override_approval_and_future_transfer(self):
        cluster = self.cluster()
        event = history_event_id(cluster)
        facts = material_event_facts(cluster)
        self.assertIn("status:regulatory-approved", facts)
        self.assertNotIn("status:completed", facts)
        briefing = Briefing(
            generated_at=self.time, items=cluster.items, top_items=[], delivery_clusters=[cluster],
            display_event_ids=[event], event_facts={event: sorted(facts)},
        )
        text = render_telegram(briefing)
        self.assertIn("새봄은행, 다온캐피탈 인수 승인…2026-12-22 주식 취득 예정", text)
        self.assertIn("https://example.org/approved", text)
        self.assertIn("dart.fss.or.kr", text)
        self.assertNotIn("인수 완료", text)
        self.assertNotIn("거래 종결", text)
        self.assertIn("status:regulatory-approved", briefing.delivered_event_facts[event])
        self.assertNotIn("status:completed", briefing.delivered_event_facts[event])
        card = _cluster_to_dict(cluster, briefing=briefing)
        self.assertEqual(card["deal_status"], "announced")
        self.assertEqual(card["transaction_parties"], ["새봄은행", "다온캐피탈"])
        self.assertIn("approved_pending_transfer", card["title_presentation"]["changes"])
        self.assertEqual(cluster.representative.item.title, "새봄은행, 다온캐피탈 인수 완료")

    def test_later_closing_is_real_news(self):
        cluster = self.cluster()
        cluster.representative.item.published_at = datetime.fromisoformat("2026-12-22T09:00:00+09:00")
        self.assertIsNone(pending_acquisition(cluster.items))
        closed = material_event_facts(cluster)
        self.assertIn("status:completed", closed)
        self.assertIn("status:completed", _material_additions(closed, {"status:regulatory-approved"}))

    def test_another_target_tranche_or_uncertain_approval_is_not_bound(self):
        for headline in ("새봄은행, 별빛캐피탈 인수", "새봄은행, 다온캐피탈 2차 인수",
                         "새봄은행, 다온캐피탈서비스 인수", "새봄은행, 다온캐피탈 추가 지분 인수"):
            with self.subTest(headline=headline):
                self.assertIsNone(pending_acquisition(self.cluster(headline).items))
        cluster = self.cluster()
        meta = cluster.items[-1].item.metadata
        meta["dart_correction_reason"] = "금융당국 승인 신청에 따른 취득예정일자 확정"
        self.assertIsNone(pending_acquisition(cluster.items))
        meta["dart_correction_reason"] = "금융당국 승인에 따른 취득예정일자 확정"
        meta["transaction_material_fields"]["closing_date"] = "2027-01-12"
        self.assertIsNone(pending_acquisition(cluster.items))

    def test_temporal_finance_categories_are_not_companies(self):
        for phrase in ("내년 캐피탈", "올해 캐피털", "내달 저축은행"):
            self.assertEqual(clean_company_candidate(phrase), "")
        self.assertEqual(clean_company_candidate("다온캐피탈"), "다온캐피탈")
