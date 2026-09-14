from __future__ import annotations

import unittest
from html import escape
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import render_telegram


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 11, 8, tzinfo=KST)


def _dart_merger(
    *,
    custom_field: bool,
    visible_amount: bool = False,
) -> ClassifiedItem:
    metadata: dict[str, object] = {
        "corp_code": "00123456",
        "receipt_no": "20260811000001",
        "transaction_type": "merger",
        "transaction_value": "100000000000",
        "transaction_parties": ["한빛산업", "새움테크"],
        "transaction_party_roles": {
            "surviving_company": ["한빛산업"],
            "dissolving_company": ["새움테크"],
        },
    }
    if custom_field:
        metadata["transaction_material_fields"] = {
            "custom_hidden_clause": "내부 구조화 값",
        }
    title = "한빛산업 - 주요사항보고서(회사합병결정)"
    if visible_amount:
        title += " 거래금액 1,000억원"
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=(
                "https://dart.fss.or.kr/dsaf001/main.do?"
                "rcpNo=20260811000001"
            ),
            source="OpenDART",
            published_at=AS_OF,
            raw_snippet="주요사항보고서(회사합병결정)",
            origin="dart",
            metadata=metadata,
        ),
        stage="확정 딜/공시",
        sector="제조/산업재",
        confidence="높음",
        score=90,
        summary="한빛산업 회사합병결정 공시",
        event_type="mna",
        deal_status="announced",
        control_effect="control_transfer",
        geography="domestic",
        story_role="filing",
    )


class August11StatusEdgeTest(unittest.TestCase):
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

    def test_cancellation_rumor_denials_are_not_failed(self) -> None:
        titles = (
            "SK하이닉스, 충칭 공장 매각 계약 취소설 부인",
            "SK하이닉스, 충칭 공장 매각 계약 취소설은 사실무근",
        )
        for index, title in enumerate(titles):
            with self.subTest(title=title):
                classified = self._classify(title, f"cancel-denial-{index}")
                facts = material_event_facts([classified])
                rendered = render_telegram(
                    Briefing(
                        generated_at=AS_OF,
                        items=[classified],
                        top_items=[],
                    )
                )

                self.assertEqual(classified.stage, "진행 중 딜/매각설")
                self.assertNotEqual(classified.deal_status, "failed")
                self.assertTrue(is_relevant(classified.item, classified))
                self.assertNotIn("status:failed", facts)
                self.assertIn(escape(title, quote=False), rendered)
                self.assertNotIn("\n- 무산·철회", rendered)

    def test_actual_contract_cancellation_decision_remains_failed(self) -> None:
        classified = self._classify(
            "SK하이닉스, 충칭 공장 매각 계약 취소 결정",
            "actual-contract-cancellation",
        )

        self.assertEqual(classified.stage, "딜 무산/후속")
        self.assertEqual(classified.deal_status, "failed")
        self.assertIn("status:failed", material_event_facts([classified]))

    def test_independent_cancellation_after_denial_remains_failed(self) -> None:
        classified = self._classify(
            (
                "SK하이닉스, 충칭 공장 매각 계약 취소설은 부인했지만 "
                "계약 취소 결정"
            ),
            "denial-then-cancellation",
        )

        self.assertEqual(classified.stage, "딜 무산/후속")
        self.assertIn("status:failed", material_event_facts([classified]))

    def test_hidden_non_correction_dart_field_suppresses_empty_update(self) -> None:
        item = _dart_merger(custom_field=True)
        cluster = cluster_items([item])[0]
        event_id = history_event_id(cluster)
        custom_delta = next(
            fact
            for fact in material_event_facts(cluster)
            if fact.startswith("deal-field:custom-hidden-clause:")
        )
        briefing = Briefing(
            generated_at=AS_OF,
            items=[item],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: [custom_delta]},
        )

        rendered = render_telegram(briefing)

        self.assertIn("오늘 신규·중요 업데이트 없음", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)

    def test_visible_dart_transaction_value_still_renders_update(self) -> None:
        item = _dart_merger(custom_field=False, visible_amount=True)
        cluster = cluster_items([item])[0]
        event_id = history_event_id(cluster)
        value_delta = next(
            fact
            for fact in material_event_facts(cluster)
            if fact.startswith("deal-field:transaction-value:")
        )
        briefing = Briefing(
            generated_at=AS_OF,
            items=[item],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: [value_delta]},
        )

        rendered = render_telegram(briefing)

        self.assertIn("거래금액 1,000억원", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)
        self.assertNotIn("오늘 신규·중요 업데이트 없음", rendered)
        self.assertIn(value_delta, briefing.delivered_event_facts[event_id])


if __name__ == "__main__":
    unittest.main()
