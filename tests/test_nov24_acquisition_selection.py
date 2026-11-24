from copy import deepcopy
from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import announced_corporate_acquisition_parties
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight


class AcquisitionAgreementSelectionTest(TestCase):
    def test_named_acquisition_with_future_close_reaches_selection(self):
        item = NewsItem(
            title="아트라스콥코, 부산 노바센 인수 합의",
            url="https://www.vegannews.co.kr/news/article.html?no=410057",
            source="vegannews.co.kr", origin="naver_news",
            published_at=datetime.fromisoformat("2026-11-24T00:10:00+09:00"),
            raw_snippet="인수 금액은 공개되지 않았다. 인수가 마무리되면 노바센은 아트라스콥코그룹 진공 기술 사업부의 반도체 챔버 솔루션 사업부에 편입될 예정이다.",
        )
        row = classify_item(deepcopy(item), load_queries())
        self.assertTrue(is_relevant(row.item, row))
        self.assertEqual((row.event_type, row.deal_status), ("mna", "announced"))
        self.assertEqual(row.item.metadata["transaction_party_roles"], {"buyer": ["아트라스콥코"], "target": ["노바센"]})
        cluster, = run_daily_preflight([row]).clusters
        self.assertIn("노바센", history_event_id(cluster))
        facts = material_event_facts(cluster)
        self.assertNotIn("status:completed", facts)
        self.assertFalse(any(f.startswith("price:") for f in facts))

    def test_asserted_agreement_has_named_parties_and_is_current(self):
        self.assertEqual(
            announced_corporate_acquisition_parties("한빛테크, 보람바이오 인수에 합의…4분기 거래 종결 예정"),
            ("한빛테크", "보람바이오"),
        )
        for title in (
            "한빛테크, 보람바이오 인수 합의 여부 검토",
            "한빛테크, 보람바이오 인수 합의 추진…다른 기업 인수 합의",
            "한빛테크, 보람바이오 인수 합의…회사 측 사실무근",
            "한빛테크, 보람바이오 인수 합의설",
            "한빛테크, 보람바이오 인수 합의한 뒤 철회",
            "한빛테크, 회사채 인수 합의",
            "한빛테크, 보람바이오 공장 인수 합의",
        ):
            with self.subTest(title=title):
                self.assertIsNone(announced_corporate_acquisition_parties(title))
