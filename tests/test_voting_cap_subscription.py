import json
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import voting_cap_subscription_evidence
from newsclipper.config import load_queries
from newsclipper.event_history import _confirmed_news_stake_ratio_facts, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts, _telegram_public_section


class VotingCapSubscriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).parent / "fixtures/nov18_geography_observations.json"
        cls.inputs = []
        for row in json.loads(fixture.read_text("utf-8"))["items"]:
            if row['url'] == "https://www.theguru.co.kr/news/article.html?no=109812":
                row["published_at"] = datetime.fromisoformat(row["published_at"])
                cls.inputs.append(NewsItem(**row))
        cls.config = load_queries()

    def test_saved_articles_publish_cap_only_and_bind_actual_subscribers(self):
        self.assertEqual(len({row.raw_snippet for row in self.inputs}), 2)
        for raw in self.inputs:
            with self.subTest(source=raw.source):
                row = classify_item(raw, self.config)
                self.assertEqual(row.item.metadata["transaction_party_roles"],
                                 {"buyer": ["포스코인터내셔널"], "target": ["블랙록마이닝"]})
                self.assertEqual((row.event_type, row.control_effect), ("minority_equity", "unknown"))
                cluster, = cluster_items([row])
                self.assertEqual(_telegram_public_section(cluster), "지분투자")
                self.assertEqual(material_event_facts(cluster), {"condition:voting-cap:49.99"})
                sent = _telegram_delivered_facts(cluster)
                self.assertIn("condition:voting-cap:49.99", sent)
                self.assertFalse(any(f.startswith(("stake-ratio:", "price:", "amount:", "stage:")) for f in sent))
                shown = "\n".join(_telegram_cluster_lines(cluster, 1, True))
                self.assertIn("의결권 한도 19.99%→49.99%", shown)
                self.assertIn("포스코인터내셔널·블랙록마이닝", shown)
                self.assertNotIn("지분 대폭 확대", shown)
                self.assertNotIn("달러", shown)

    def test_cap_does_not_hide_an_independently_asserted_share_purchase_or_control(self):
        raw = self.inputs[0]
        for title, body in [
            (raw.title + "…지분 12%를 취득", raw.raw_snippet),
            (raw.title, raw.raw_snippet + " 해당 계약으로 포스코인터내셔널이 경영권을 확보했다."),
            (raw.title.replace("포스코,", "다른기업,"), raw.raw_snippet),
            (raw.title + "로 변경 검토", raw.raw_snippet),
            (raw.title, "배경인 주식 인수 계약과는 별개다."),
        ]:
            self.assertFalse(voting_cap_subscription_evidence(title, body))
        row = classify_item(raw, self.config)
        material = replace(row, item=replace(raw, title=raw.title + "…지분 12%를 취득"), deal_status="completed")
        self.assertEqual(_confirmed_news_stake_ratio_facts(material), {"stake-ratio:12"})

    def test_saved_inputs_survive_relevance_geography_and_final_delivery_selection(self):
        class SnapshotClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromisoformat("2026-11-18T08:11:49+09:00").astimezone(tz)

        with (tempfile.TemporaryDirectory() as directory,
              patch("newsclipper.pipeline.sample_items", return_value=deepcopy(self.inputs)),
              patch("newsclipper.pipeline.datetime", SnapshotClock),
              patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("offline replay"))):
            root = Path(directory)
            _, outputs = run_pipeline("sample", root / "preview", event_ledger_path=root / "events.json")
            payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
            card, = payload["delivery_cards"]
            self.assertIn("포스코인터내셔널·블랙록마이닝", card["title"])
            self.assertEqual(card["title_presentation"]["source_title"], self.inputs[0].title)
            self.assertIn(card["title"], outputs["telegram"].read_text(encoding="utf-8"))
            self.assertEqual(card["event_id"], "event:deal:블랙록마이닝|포스코인터내셔널|strategic-stake")
            self.assertIn("[지분투자]", outputs["telegram"].read_text(encoding="utf-8"))
            event, = payload["events"]
            self.assertEqual(event["geography"], "outbound")
            self.assertEqual(event["material_facts"], ["condition:voting-cap:49.99"])
