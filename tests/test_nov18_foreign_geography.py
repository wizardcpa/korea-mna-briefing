import json
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties, validated_geography_subjects
from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section
from newsclipper.taxonomy import is_partnership_after_past_bid


AS_OF = datetime.fromisoformat("2026-11-18T08:11:49+09:00")


class November18ForeignGeography(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).parent / "fixtures/nov18_foreign_parties.json"
        cls.items = [
            NewsItem(**{**record, "published_at": datetime.fromisoformat(record["published_at"])})
            for record in json.loads(fixture.read_text(encoding="utf-8"))["items"]
        ]
        cls.queries = load_queries()

    def enrich(self, item):
        classified = classify_item(item, self.queries)
        enrich_unknown_geographies([classified], as_of=AS_OF, allow_network=False)
        return classify_item(item, self.queries)

    def cvc(self):
        return deepcopy(next(item for item in self.items if "IRCA" in item.title))

    def test_archived_articles_follow_selection_after_foreign_country_recovery(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return AS_OF.astimezone(tz)

        with (tempfile.TemporaryDirectory() as directory,
              patch("newsclipper.pipeline.sample_items", return_value=deepcopy(self.items)),
              patch("newsclipper.pipeline.datetime", Clock),
              patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected network"))):
            root = Path(directory)
            _, paths = run_pipeline("sample", root / "preview", event_ledger_path=root / "events.json")
            result = json.loads(paths["json"].read_text(encoding="utf-8"))
            self.assertEqual(result["delivery_cards"], [])
            self.assertEqual(len(result["events"]), 2)
            self.assertTrue(all(event["geography"] == "foreign" for event in result["events"]))
            contract, = [event for event in result["events"] if "IRCA" in event["title"]]
            self.assertEqual(contract["deal_status"], "process")
            self.assertNotIn("status:failed", contract["material_facts"])
            completed, = [event for event in result["events"] if "리버원" in event["title"]]
            self.assertEqual(completed["deal_status"], "completed")
            self.assertFalse(any(fact.startswith("price:") for fact in completed["material_facts"]))

    def test_notified_luxembourg_vehicles_are_deal_scoped_and_revalidated(self):
        item = self.cvc()
        self.assertEqual(self.enrich(item).geography, "foreign")
        proof = validated_geography_parties(item)
        self.assertEqual({(row["role"], row["canonical_name"], row["country"]) for row in proof}, {
            ("buyer", "Ibert Investments SARL", "LU"), ("target", "IRCA Group Luxembourg Midco 4 SARL", "LU"),
        })
        self.assertEqual(validated_geography_subjects(item), [])
        for other in [
            replace(item, title="다른투자, IRCA 인수 추진"),
            replace(item, title=item.title.replace("IRCA", "다른기업")),
            replace(item, raw_snippet=item.raw_snippet.replace("어드벤트", "종전주주")),
            replace(item, raw_snippet="지난해 어드벤트는 IRCA를 팔려던 매도자였다. 새 매도자의 신원은 공개되지 않았다."),
            replace(item, raw_snippet="어드벤트는 IRCA를 팔려던 매도자가 아니라는 입장을 밝혔다."),
            replace(item, published_at=datetime.fromisoformat("2026-05-01T13:00:00+09:00")),
        ]:
            # Even copying all metadata from the original article cannot
            # transfer its specific buyer/target legal vehicles to this one.
            self.assertEqual(validated_geography_parties(other), [])
            self.assertEqual(validated_geography_subjects(other), [])

    def test_an_independent_threshold_qualifying_report_can_still_publish(self):
        item = self.cvc()
        first = self.enrich(item)
        corroboration = replace(item, url="https://anotherpublisher.example/irca", source="anotherpublisher.example",
                                title=item.title.replace("30억유로 육박", "4조원 규모"), metadata={})
        second = self.enrich(corroboration)
        clusters = run_daily_preflight([first, second]).clusters
        self.assertEqual(len(clusters), 1)
        self.assertEqual(filter_telegram_delivery_clusters(clusters), clusters)
        self.assertEqual(public_cluster_section(clusters[0]), "해외 주요 M&A")

    def test_a_renewed_bid_or_a_new_breakup_is_still_a_transaction(self):
        item = next(item for item in self.items if "굿파이어" in item.title)
        self.assertFalse(is_relevant(item, classify_item(deepcopy(item), self.queries)))
        for title, snippet in [
            (item.title + "·지분 인수 재추진", ""),
            (item.title, "양사는 오늘 본계약을 해지했다."),
            ("다온, 누리 인수 계약 체결…평가 기술 협력", ""),
        ]:
            self.assertFalse(is_partnership_after_past_bid(title, snippet))
