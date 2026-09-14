from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import _telegram_delivered_facts, select_telegram_delivery_event_ids
from newsclipper.event_history import history_event_id


FIXTURE = Path(__file__).parent / "fixtures" / "sep09_editorial_replay.json"


def replay(out_dir: Path):
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    as_of = datetime.fromisoformat(payload["as_of"])
    items = [
        NewsItem(
            title=row["title"],
            url=row["url"],
            source=urlsplit(row["url"]).netloc.removeprefix("www."),
            raw_snippet=row["snippet"],
            origin=row.get("origin", "naver_news"),
            published_at=as_of - timedelta(hours=1),
            metadata={"direct_source": "thebell_mna"} if row.get("origin") == "direct_source" else {},
        )
        for row in payload["articles"]
    ]

    class SnapshotClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return as_of.astimezone(tz)

    with patch("newsclipper.pipeline.sample_items", return_value=items), patch(
        "newsclipper.pipeline.datetime", SnapshotClock
    ):
        return run_pipeline("sample", out_dir, event_ledger_path=out_dir / "isolated-ledger.json")


class September09PipelineReplayTest(unittest.TestCase):
    def test_recovered_news_survives_quality_selection_and_rendering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            briefing, paths = replay(root)
            rendered = paths["telegram"].read_text(encoding="utf-8")
            data = json.loads(paths["json"].read_text(encoding="utf-8"))
            selected_ids = set(select_telegram_delivery_event_ids(
                briefing.delivery_clusters or [],
                top_items=briefing.top_items,
                display_event_ids=briefing.display_event_ids,
                event_statuses=briefing.event_statuses,
                event_fact_deltas=briefing.event_fact_deltas,
            ))
            selected = [card for card in data["delivery_cards"] if card["event_id"] in selected_ids]
            for company in ("GS칼텍스", "카리플렉스", "알에프메디컬", "홈플러스"):
                with self.subTest(company=company):
                    self.assertTrue(any(company in card["title"] for card in selected))
            self.assertIn("시장 동향·업계 해설", rendered)
            self.assertNotIn("\n- 상장 완료", rendered)
            self.assertNotIn("\n- 법령 시행", rendered)
            homeplus = next(card for card in selected if "홈플러스" in card["title"])
            self.assertEqual(homeplus["deal_status"], "process")
            self.assertEqual(sum("미스트랄" in card["title"] for card in selected), 1)
            mistral = next(card for card in selected if "미스트랄" in card["title"])
            self.assertEqual(mistral["article_count"], 4)
            self.assertIn("투자 규모 확인 필요", mistral["title"])
            self.assertIn("\n- 시리즈 D", rendered)
            self.assertNotIn("4.7조", rendered)
            self.assertNotIn("4.3조", rendered)
            self.assertNotIn("6900", rendered)
            self.assertFalse(any(fact.startswith("amount:") for fact in mistral["material_facts"]))
            mistral_cluster = next(cluster for cluster in briefing.delivery_clusters if history_event_id(cluster) == mistral["event_id"])
            self.assertFalse(any(fact.startswith("amount:") for fact in _telegram_delivered_facts(mistral_cluster)))
            review_queue = json.loads((root / "review_queue.json").read_text(encoding="utf-8"))
            amount_reviews = [entry for entry in review_queue["field_reviews"] if entry["field"] == "amount"]
            self.assertEqual(len(amount_reviews), 1)
            claims = amount_reviews[0]["evidence"]["claims"]
            self.assertIn("investor_contribution", {claim["role"] for claim in claims})
            self.assertIn("round_total", {claim["role"] for claim in claims})
            self.assertFalse(any("미스트랄" in row["title"] for row in briefing.quality_review))
            self.assertFalse((root / "isolated-ledger.json").exists())


if __name__ == "__main__":
    unittest.main()
