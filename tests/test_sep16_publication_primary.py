from __future__ import annotations

import html
import json
import unittest
from datetime import datetime

from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    TELEGRAM_MA_DOMESTIC_SECTION,
    TELEGRAM_MA_GLOBAL_SECTION,
    filter_telegram_delivery_clusters,
    public_cluster_section,
    render_json,
    render_telegram,
    select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import EVENT_MNA, EVENT_REVIEW, EVENT_STARTUP_FUNDING, GEO_FOREIGN
from tests.test_aug05_editorial_redesign import _clusters, _manual
from tests.test_sep16_amount_roles import saved_cluster


class September16PublicationPrimaryTest(unittest.TestCase):
    def test_reviewed_source_changes_headline_and_link_without_demoting_verified_deal(self):
        cluster = saved_cluster()
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(public_cluster_section(cluster), TELEGRAM_MA_DOMESTIC_SECTION)

        briefing = Briefing(
            datetime.fromisoformat("2026-09-16T08:10:00+09:00"),
            list(cluster.items), [], delivery_clusters=[cluster], display_event_ids=[event_id],
        )
        telegram = render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        source = next(item for item in cluster.items if item.item.url == "https://dealsite.co.kr/articles/169084")
        self.assertIn(f"<b>[{html.escape(TELEGRAM_MA_DOMESTIC_SECTION)}]</b>", telegram)
        self.assertIn(f"<b>{html.escape(source.item.title)}</b>", telegram)
        self.assertIn(f'<a href="{source.item.url}">원문 열기 ↗</a>', telegram)
        self.assertNotIn("[확인 필요]", telegram)
        card = payload["delivery_cards"][0]
        self.assertEqual(card["public_section"], TELEGRAM_MA_DOMESTIC_SECTION)
        self.assertEqual(card["event_type"], EVENT_MNA)
        articles = {row["article_id"]: row for row in payload["articles"]}
        displayed_source = articles[card["representative_article_id"]]
        classification_source = articles[card["classification_article_id"]]
        self.assertEqual(displayed_source["url"], source.item.url)
        self.assertEqual(displayed_source["event_type"], EVENT_REVIEW)
        self.assertNotEqual(card["representative_article_id"], card["classification_article_id"])
        for field in ("stage", "event_type", "deal_status", "control_effect", "investor_type", "story_role", "sector"):
            self.assertEqual(card[field], classification_source[field], field)
            self.assertEqual(payload["events"][0][field], card[field], field)
        self.assertEqual(set(briefing.delivered_event_facts), {event_id})
        self.assertFalse(any(fact.startswith("price:") for fact in briefing.delivered_event_facts[event_id]))

    def test_reviewed_deal_keeps_ma_priority_against_forty_higher_scored_startups(self):
        cluster = saved_cluster()
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id])
        startups = []
        for index in range(100, 140):
            item = _manual(f"기업{index}, 10억원 투자 유치", index=index, event_type=EVENT_STARTUP_FUNDING)
            item.score = 10000 + index
            startups.append(item)
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(
            [cluster, *_clusters(startups)], selection_diagnostics=diagnostics,
        )
        self.assertEqual(len(selected), 40)
        self.assertEqual(selected[0], event_id)
        self.assertEqual(diagnostics["selected_by_section"][TELEGRAM_MA_DOMESTIC_SECTION], 1)
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"total_cap": 1})

    def test_reviewed_source_cannot_bypass_foreign_transaction_amount_eligibility(self):
        transaction = _manual("기업201, 500억원에 해외 기업 인수", index=201,
                              event_type=EVENT_MNA, geography=GEO_FOREIGN)
        source = _manual("기업201, 해외 기업 인수로 사업 확대", index=202,
                        event_type=EVENT_REVIEW, geography=GEO_FOREIGN)
        for item in (transaction, source):
            item.item.metadata["_publication_primary_url"] = source.item.url
        cluster = IssueCluster("foreign-source-review", transaction, [transaction, source])
        self.assertEqual(public_cluster_section(cluster), TELEGRAM_MA_GLOBAL_SECTION)
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])


if __name__ == "__main__":
    unittest.main()
