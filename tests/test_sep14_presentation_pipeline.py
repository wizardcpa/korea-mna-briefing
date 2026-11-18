from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.models import NewsItem
from newsclipper.pipeline import _transaction_materiality_won, run_pipeline


class PresentationPipelineTest(unittest.TestCase):
    def test_capex_and_operating_metrics_are_not_deal_materiality(self):
        for title in (
            "코스메카코리아, 자회사 흡수합병·2000억 공장 투자에 주가 상승",
            "코스메카코리아, 신공장 건설에 2000억원 투자",
            "기업1, 설비 투자 20억달러…기업2 인수 검토",
            "디에스케이 인수 잔금 지연…계약금 157억 몰취 우려",
            "매출 2조원 기업1, 기업2 인수 추진",
        ):
            with self.subTest(title=title):
                self.assertEqual(_transaction_materiality_won(title), 0)

    def test_actual_deal_amount_survives_bigger_unrelated_capex(self):
        self.assertEqual(
            _transaction_materiality_won("기업1, 기업2 500억원에 인수·2000억원 공장 투자"),
            50_000_000_000,
        )
        self.assertEqual(
            _transaction_materiality_won("기업1, 기업2를 13.5억달러에 인수"),
            13.5 * 100_000_000 * 1_400,
        )

    def test_live_title_recovery_precedes_classification_and_preserves_input(self):
        original = "현대차, 한빛로봇 인수 계약 체..."
        complete = "현대차, 한빛로봇 인수 계약 체결"
        item = NewsItem(original, "https://example.com/article/1", "example.com",
                        datetime.now(timezone.utc), origin="naver_news")

        def recover(items, *, evidence_items, allow_network, priority_urls):
            self.assertTrue(allow_network)
            self.assertEqual([source.title for source in evidence_items], [original])
            self.assertIn(items[0].url, priority_urls)
            self.assertEqual(items[0].title, original)
            items[0].title = complete
            items[0].metadata["title_recovery"] = {
                "status": "recovered", "original_title": original,
                "recovered_title": complete, "source_field": "og:title",
                "evidence_url": items[0].url,
            }
            return {"status": "ok", "recovered": 1}

        with tempfile.TemporaryDirectory() as directory, patch(
            "newsclipper.pipeline.collect_live_items", return_value=[item]
        ), patch("newsclipper.pipeline.recover_article_titles", side_effect=recover), patch(
            "urllib.request.urlopen", side_effect=AssertionError("unexpected network")
        ):
            briefing, paths = run_pipeline("live", Path(directory))
            self.assertEqual(briefing.top_items, [])
            self.assertIn(complete, [entry.item.title for entry in briefing.items])
            snapshot = json.loads(paths["collection_input"].read_text(encoding="utf-8"))
            self.assertEqual(snapshot["items"][0]["title"], original)
            self.assertEqual(briefing.source_statuses["title_recovery"]["recovered"], 1)
            audit = json.loads(paths["collection_audit"].read_text(encoding="utf-8"))
            self.assertEqual(audit["items"][0]["title_recovery"]["original_title"], original)
            self.assertEqual(audit["items"][0]["title_recovery"]["recovered_title"], complete)

    def test_sample_mode_never_fetches_publisher_pages(self):
        with tempfile.TemporaryDirectory() as directory, patch(
            "newsclipper.pipeline.recover_article_titles", return_value={"status": "ok"}
        ) as recover, patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network")):
            briefing, _ = run_pipeline("sample", Path(directory))
            self.assertFalse(recover.call_args.kwargs["allow_network"])
            self.assertEqual(briefing.top_items, [])


if __name__ == "__main__":
    unittest.main()
