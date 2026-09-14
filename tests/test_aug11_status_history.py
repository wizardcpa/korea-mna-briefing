from __future__ import annotations

import tempfile
import unittest
from html import escape
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _material_additions,
    evaluate_event_history,
    history_event_id,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import render_telegram


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 11, 8, tzinfo=KST)


def _manual_item(title: str, suffix: str = "kdb-life") -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/{suffix}",
            source="example.com",
            published_at=AS_OF,
            raw_snippet=title,
            origin="naver_news",
            metadata={
                "companies": ["KDB생명"],
                "transaction_parties": ["KDB생명"],
            },
        ),
        stage="진행 중 딜/매각설",
        sector="금융/핀테크",
        confidence="높음",
        score=90,
        summary=title,
        event_type="mna",
        deal_status="process",
        control_effect="control_transfer",
        geography="domestic",
        story_role="transaction",
    )


class August11StatusHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classify(self, title: str, suffix: str) -> ClassifiedItem:
        return classify_item(
            NewsItem(
                title=title,
                url=f"https://example.com/{suffix}",
                source="example.com",
                published_at=AS_OF,
                raw_snippet=title,
                origin="naver_news",
                metadata={},
            ),
            self.queries,
        )

    def test_no_final_decision_is_unconfirmed_not_failed(self) -> None:
        classified = self._classify(
            "SK하이닉스, 충칭 공장 매각 다각도 검토…확정된 바 없다",
            "sk-hynix-unconfirmed",
        )

        facts = material_event_facts([classified])
        briefing = Briefing(
            generated_at=AS_OF,
            items=[classified],
            top_items=[],
        )
        rendered = render_telegram(briefing)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(classified.deal_status, "failed")
        self.assertTrue(is_relevant(classified.item, classified))
        self.assertIn("status:unconfirmed", facts)
        self.assertNotIn("status:failed", facts)
        self.assertIn(escape(classified.item.title, quote=False), rendered)
        self.assertNotIn("\n- 무산·철회", rendered)

    def test_explicit_rumor_denial_is_distinct_from_cancellation(self) -> None:
        classified = self._classify(
            'SK하이닉스, 충칭 공장 "매각 추진 없다"…시장 루머 부인',
            "sk-hynix-denial",
        )

        facts = material_event_facts([classified])
        rendered = render_telegram(
            Briefing(generated_at=AS_OF, items=[classified], top_items=[])
        )

        self.assertNotEqual(classified.deal_status, "failed")
        self.assertIn("status:denied", facts)
        self.assertNotIn("status:failed", facts)
        self.assertIn(escape(classified.item.title, quote=False), rendered)

    def test_unconfirmed_company_response_outranks_initial_sale_review(self) -> None:
        initial_report = self._classify(
            "SK하이닉스, 中 충칭공장 지분 매각 저울질…최대 4조원대",
            "sk-hynix-initial-report",
        )
        company_response = self._classify(
            'SK하이닉스, 충칭공장 매각설에 "확정된 사항 없다"',
            "sk-hynix-company-response",
        )

        clusters = cluster_items([initial_report, company_response])
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertIn("확정된 사항 없다", cluster.representative.item.title)

        rendered = render_telegram(
            Briefing(
                generated_at=AS_OF,
                items=[initial_report, company_response],
                top_items=[],
                delivery_clusters=[cluster],
            )
        )

        self.assertIn(escape(company_response.item.title, quote=False), rendered)
        self.assertIn("유사 보도 1건", rendered)

    def test_explicit_withdrawal_decision_remains_failed(self) -> None:
        classified = self._classify(
            "SK하이닉스, 충칭 공장 매각 철회 결정",
            "sk-hynix-cancelled",
        )

        facts = material_event_facts([classified])

        self.assertEqual(classified.stage, "딜 무산/후속")
        self.assertEqual(classified.deal_status, "failed")
        self.assertIn("status:failed", facts)
        self.assertNotIn("status:unconfirmed", facts)
        self.assertNotIn("status:denied", facts)

    def test_backward_bid_stage_does_not_create_an_update(self) -> None:
        additions = _material_additions(
            {"stage:ongoing", "status:preliminary-bid"},
            {"stage:ongoing", "status:binding-bid"},
        )

        self.assertEqual(additions, set())

    def test_backward_bid_article_is_unchanged_in_the_ledger(self) -> None:
        binding_bid = _manual_item(
            "KDB생명 매각 본입찰 돌입",
            "kdb-binding-bid",
        )
        preliminary_recap = _manual_item(
            "KDB생명 매각 예비입찰 후보 재조명",
            "kdb-preliminary-recap",
        )
        event_id = history_event_id(cluster_items([binding_bid])[0])
        self.assertEqual(
            event_id,
            history_event_id(cluster_items([preliminary_recap])[0]),
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [binding_bid],
                ledger,
                as_of=AS_OF,
            )
            first = Briefing(
                generated_at=AS_OF,
                items=[binding_bid],
                top_items=[],
                display_event_ids=display,
                event_statuses=statuses,
                event_facts=facts,
                delivered_event_facts=facts,
            )
            record_sent_events(first, ledger, recorded_at=AS_OF)
            deltas: dict[str, list[str]] = {}
            next_display, next_statuses, _ = evaluate_event_history(
                [preliminary_recap],
                ledger,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=deltas,
            )

        self.assertEqual(next_display, [])
        self.assertEqual(next_statuses[event_id], "unchanged")
        self.assertEqual(deltas[event_id], [])

    def test_update_without_visible_delta_is_suppressed(self) -> None:
        item = _manual_item("KDB생명 매각 추진")
        cluster = cluster_items([item])[0]
        event_id = history_event_id(cluster)
        briefing = Briefing(
            generated_at=AS_OF,
            items=[item],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: ["condition:hidden-parser-only"]},
        )

        rendered = render_telegram(briefing)

        self.assertIn("오늘 신규·중요 업데이트 없음", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)

    def test_hidden_supporting_snippet_does_not_justify_update_badge(self) -> None:
        primary = _manual_item("KDB생명 매각 추진", "kdb-primary")
        supporting = _manual_item("KDB생명 매각 관련 후속 보도", "kdb-supporting")
        supporting.item.raw_snippet = (
            "KDB생명 매각 과정에서 최대주주 변경 조건을 검토했다."
        )
        event_id = history_event_id(cluster_items([primary])[0])
        cluster = IssueCluster(
            key=event_id,
            representative=primary,
            items=[primary, supporting],
        )
        briefing = Briefing(
            generated_at=AS_OF,
            items=[primary, supporting],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: ["condition:control-transfer"]},
        )

        rendered = render_telegram(briefing)

        self.assertIn("오늘 신규·중요 업데이트 없음", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)

    def test_update_with_visible_bid_delta_is_rendered(self) -> None:
        item = _manual_item("KDB생명 매각 본입찰 돌입")
        cluster = cluster_items([item])[0]
        event_id = history_event_id(cluster)
        briefing = Briefing(
            generated_at=AS_OF,
            items=[item],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: ["status:binding-bid"]},
        )

        rendered = render_telegram(briefing)

        self.assertIn("KDB생명 매각 본입찰 돌입", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)
        self.assertIn("status:binding-bid", briefing.delivered_event_facts[event_id])


if __name__ == "__main__":
    unittest.main()
