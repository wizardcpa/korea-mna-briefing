from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import re
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts
from newsclipper.geography_evidence import enrich_unknown_geographies
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import (
    _coalesce_recent_canonical_items,
    _merge_same_company_equity_dart_clusters,
    _merge_same_company_merger_dart_clusters,
)
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    public_cluster_section, filter_telegram_delivery_clusters,
    render_telegram, select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import verified_transaction_geography


class October20S1IntegratedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.as_of = datetime.fromisoformat("2026-10-20T08:10:00+09:00")
        cls.data = json.loads((Path(__file__).parent / "fixtures/oct20_s1_integrated_raw.json").read_text(encoding="utf8"))
        cls.skya_data = json.loads((Path(__file__).parent / "fixtures/oct20_skya_self_tender_raw.json").read_text(encoding="utf8"))

    def actual(self, data=None):
        rows = deepcopy((data or self.data)["items"])
        for row in rows:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
        items, _ = _coalesce_recent_canonical_items([NewsItem(**row) for row in rows])
        return [classify_item(item, self.queries) for item in items]

    def test_actual_two_news_two_filings_reach_one_governance_card(self):
        classified = self.actual()
        self.assertEqual(len(classified), 4)
        self.assertEqual(sum(item.item.origin == "dart" for item in classified), 2)
        self.assertTrue(all(is_relevant(item.item, item) for item in classified))
        preflight = run_daily_preflight(classified)
        clusters, _ = _merge_same_company_merger_dart_clusters(preflight.clusters)
        clusters, _ = _merge_same_company_equity_dart_clusters(clusters)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 4)
        eligible = filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=True)
        self.assertEqual(len(eligible), 1)
        event_id = history_event_id(eligible[0])
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": self.data["prior_events"]}, ensure_ascii=False), encoding="utf8")
            before = ledger.read_bytes()
            deltas = {}
            history_ids, statuses, facts = evaluate_event_history(
                preflight.items, ledger, as_of=self.as_of, clusters=eligible, fact_deltas=deltas,
            )
            self.assertEqual(ledger.read_bytes(), before)
        self.assertEqual(history_ids, [event_id])
        quality = run_pre_send_quality_gate(
            eligible, selected_event_ids=history_ids, event_facts=facts, as_of=self.as_of,
        )
        self.assertEqual(quality.public_event_ids, [event_id], [entry.to_dict() for entry in quality.review_entries])
        selected = select_telegram_delivery_event_ids(
            eligible, top_items=[], display_event_ids=quality.public_event_ids,
            event_statuses=statuses, event_fact_deltas=deltas,
        )
        self.assertEqual(selected, [event_id])
        self.assertEqual(public_cluster_section(eligible[0]), "지배구조·상속·승계")
        briefing = Briefing(
            self.as_of, preflight.items, [], delivery_clusters=eligible,
            display_event_ids=selected, event_statuses=statuses, event_facts=facts,
            event_fact_deltas=deltas,
        )
        text = render_telegram(briefing)
        self.assertEqual(len(re.findall(r"^\d+\. <b>", text, re.MULTILINE)), 1, text)
        self.assertIn("<b>[지배구조·상속·승계]</b>", text)
        self.assertIn("에스원, 4500억", text)
        self.assertIn("기존 자사주 포함 최대 23% 소각", text)
        self.assertIn("20261020000003", text)
        self.assertIn("20261020000004", text)
        self.assertNotIn("경영권 이전", text)
        self.assertIn("status:tender-offer", briefing.delivered_event_facts[event_id])

    def test_actual_skya_is_retained_as_candidate_but_has_no_delivery_card(self):
        classified = self.actual(self.skya_data)
        self.assertEqual(len(classified), 2)
        relevant = [item for item in classified if is_relevant(item.item, item)]
        self.assertEqual(len(relevant), 1)
        self.assertTrue(relevant[0].item.url.endswith("/424393"))
        self.assertEqual(relevant[0].event_type, "governance")
        preflight = run_daily_preflight(relevant)
        self.assertEqual(len(preflight.clusters), 1)
        eligible = filter_telegram_delivery_clusters(preflight.clusters, retain_unresolved_for_review=True)
        self.assertEqual(eligible, [])
        self.assertEqual(select_telegram_delivery_event_ids(
            eligible, top_items=[], display_event_ids=[],
        ), [])
        # Publication exclusion must not erase the source or invent a country.
        self.assertEqual(len(preflight.items), 1)
        self.assertEqual(relevant[0].geography, "unknown")
        self.assertEqual(len(classified), 2)

    def test_actual_s1_and_skya_together_only_select_domestic_issuer(self):
        classified = self.actual() + self.actual(self.skya_data)
        relevant = [item for item in classified if is_relevant(item.item, item)]
        preflight = run_daily_preflight(relevant)
        clusters, _ = _merge_same_company_merger_dart_clusters(preflight.clusters)
        clusters, _ = _merge_same_company_equity_dart_clusters(clusters)
        self.assertEqual(len(clusters), 2)
        eligible = filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=True)
        self.assertEqual(len(eligible), 1)
        self.assertEqual(len(eligible[0].items), 4)
        self.assertTrue(all("에스원" in item.item.title for item in eligible[0].items))
        selected = select_telegram_delivery_event_ids(
            eligible, top_items=[], display_event_ids=[history_event_id(cluster) for cluster in eligible],
            event_statuses={history_event_id(cluster): "new" for cluster in eligible},
            event_fact_deltas={history_event_id(cluster): sorted(material_event_facts(cluster)) for cluster in eligible},
        )
        self.assertEqual(selected, [history_event_id(eligible[0])])
        self.assertEqual(len(preflight.items), 5)

    def test_unrelated_dart_issuer_cannot_authorize_skya(self):
        skya = next(item for item in self.actual(self.skya_data) if item.item.url.endswith("/424393"))
        filings = [item for item in self.actual() if item.item.origin == "dart"]
        cluster = IssueCluster("scope-mismatch", skya, [skya, *filings])
        self.assertEqual(
            filter_telegram_delivery_clusters([cluster], retain_unresolved_for_review=True), [],
        )

    def test_verified_korean_issuer_can_pass_without_dart(self):
        item = classify_item(NewsItem(
            "누리금융, 자사주 공개매수 추진…매입 주식 전량 소각",
            "https://news.example.com/issuer-buyback", "news.example.com", self.as_of,
            "누리금융은 한국 기업이다. 누리금융은 자기주식 공개매수 후 전량 소각한다.",
            "naver_news",
        ), self.queries)
        item.item.metadata["transaction_party_roles"] = {"target": ["누리금융"]}
        item.geography = "unknown"
        enrich_unknown_geographies([item], as_of=self.as_of, allow_network=False)
        self.assertEqual(verified_transaction_geography(item.item), "korea_related")
        cluster = IssueCluster("korean-issuer-without-filing", item, [item])
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])

    def test_general_education_does_not_open_governance_gate(self):
        for issuer in ("에스원", "가람회계법인"):
            item = classify_item(NewsItem(
                f"{issuer}, 자사주 공개매수 세무 세미나 개최",
                "https://example.com/seminar", "example.com", self.as_of,
                "상장기업을 대상으로 자기주식 공개매수 및 소각에 관한 세무 실무와 사례를 공유한다.",
                "naver_news",
            ), self.queries)
            self.assertFalse(is_relevant(item.item, item))
            preflight = run_daily_preflight([item])
            self.assertEqual(filter_telegram_delivery_clusters(preflight.clusters), [])
        only_filings = [item for item in self.actual() if item.item.origin == "dart"]
        self.assertEqual(
            filter_telegram_delivery_clusters(run_daily_preflight(only_filings).clusters), [],
        )


if __name__ == "__main__":
    unittest.main()
