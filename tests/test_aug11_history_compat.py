from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.event_history import (
    LEGACY_EVENT_IDS_BY_CURRENT_ID,
    LEGACY_SENT_FACTS_BY_CURRENT_ID,
    _material_additions,
    material_event_facts,
)
from newsclipper.models import ClassifiedItem, NewsItem


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 11, 8, tzinfo=KST)


def _process_item(title: str) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url="https://example.com/restarted-bid",
            source="example.com",
            published_at=AS_OF,
            raw_snippet=title,
            origin="naver_news",
            metadata={"companies": ["가상기업"]},
        ),
        stage="진행 중 딜/매각설",
        sector="기타",
        confidence="높음",
        score=90,
        summary=title,
        event_type="mna",
        deal_status="process",
        control_effect="unknown",
        geography="domestic",
        story_role="transaction",
    )


class August11HistoryCompatibilityTest(unittest.TestCase):
    def test_aug11_consolidated_events_inherit_split_delivery_ids(self) -> None:
        expected = {
            "event:deal:kai|한화그룹|strategic-stake": {
                "event:deal:kai|한화|strategic-stake",
            },
            "event:deal:그래피|레이|acquisition": {
                "event:article:f286554e90ed1f42477d68ef",
                "event:deal:그래피|양도주식수|acquisition",
            },
            "event:ownership-transfer:충칭공장": {
                "event:article:847aadf304fd24577e40be1b",
                "event:ownership-transfer:sk하이닉스",
            },
            "event:ownership-transfer:현대모비스램프사업": {
                "event:ownership-transfer:현대모비스",
            },
        }

        for current_id, legacy_ids in expected.items():
            with self.subTest(current_id=current_id):
                self.assertTrue(
                    legacy_ids.issubset(
                        set(LEGACY_EVENT_IDS_BY_CURRENT_ID[current_id])
                    )
                )

        self.assertEqual(
            set(
                LEGACY_SENT_FACTS_BY_CURRENT_ID[
                    "event:deal:kai|한화그룹|strategic-stake"
                ]
            ),
            {"stake-ratio:15.89", "stake-ratio:15.9"},
        )

    def test_explicit_rebid_can_restart_at_preliminary_bid(self) -> None:
        restarted = _process_item("가상기업 매각 재입찰 예비입찰 실시")
        current = material_event_facts([restarted])

        additions = _material_additions(
            current,
            {"stage:ongoing", "status:binding-bid"},
        )

        self.assertIn("status:process-restart", current)
        self.assertIn("status:preliminary-bid", additions)
        self.assertIn("status:process-restart", additions)

    def test_plain_preliminary_bid_recap_still_moves_backward(self) -> None:
        recap = _process_item("가상기업 매각 예비입찰 후보 재조명")
        current = material_event_facts([recap])

        additions = _material_additions(
            current,
            {"stage:ongoing", "status:binding-bid"},
        )

        self.assertNotIn("status:process-restart", current)
        self.assertEqual(additions, set())


if __name__ == "__main__":
    unittest.main()
