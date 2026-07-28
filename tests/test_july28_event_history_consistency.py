from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.event_history import material_event_facts
from newsclipper.models import ClassifiedItem, NewsItem


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    snippet: str = "",
    stage: str = "진행 중 딜/매각설",
    deal_status: str = "process",
    story_role: str = "transaction",
    published_at: datetime | None = None,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/{abs(hash(title))}",
            source="example.com",
            published_at=published_at
            or datetime(2026, 7, 28, 8, tzinfo=KST),
            raw_snippet=snippet or title,
            origin="naver_news",
        ),
        stage=stage,
        sector="기타",
        confidence="높음",
        score=90,
        summary=title,
        event_type="mna",
        deal_status=deal_status,
        geography="domestic",
        story_role=story_role,
    )


class July28EventHistoryConsistencyTest(unittest.TestCase):
    def test_completed_event_drops_failed_and_process_milestones(self) -> None:
        preferred = _classified(
            "두산타워 매각 우선협상대상자 선정 뒤 협상 결렬 우려",
        )
        completed = _classified(
            "이지스운용, 두산타워 인수 완료",
            snippet="과거 매각 무산 우려를 딛고 잔금 완납",
            stage="확정 딜/공시",
            deal_status="completed",
            story_role="status_update",
        )

        facts = material_event_facts([preferred, completed])

        self.assertIn("status:completed", facts)
        self.assertIn("stage:confirmed", facts)
        self.assertNotIn("status:failed", facts)
        self.assertNotIn("status:preferred-bidder", facts)
        self.assertNotIn("stage:ongoing", facts)

    def test_opposition_demand_does_not_create_failed_status(self) -> None:
        reaction = _classified(
            '고성군 "SK오션플랜트 매각 철회하라"',
            snippet="매각 강행 시 기회발전특구 지정 취소도 불사하겠다고 촉구했다",
            story_role="reaction",
        )

        facts = material_event_facts([reaction])

        self.assertIn("stage:ongoing", facts)
        self.assertNotIn("status:failed", facts)

    def test_actual_termination_remains_failed(self) -> None:
        failed = _classified(
            "매각 본계약 협상 최종 결렬…거래 무산 확정",
            stage="딜 무산/후속",
            deal_status="failed",
            story_role="status_update",
        )

        facts = material_event_facts([failed])

        self.assertIn("status:failed", facts)
        self.assertNotIn("stage:ongoing", facts)

    def test_ongoing_preferred_bidder_remains_material(self) -> None:
        preferred = _classified(
            "이음PE, 디앤티 인수 우선협상대상자 선정",
        )

        facts = material_event_facts([preferred])

        self.assertIn("status:preferred-bidder", facts)
        self.assertIn("stage:ongoing", facts)

    def test_later_failure_overrides_earlier_completion(self) -> None:
        completed = _classified(
            "알파테크 인수 완료",
            stage="확정 딜/공시",
            deal_status="completed",
            published_at=datetime(2026, 7, 1, 8, tzinfo=KST),
        )
        failed = _classified(
            "알파테크 인수계약 해제…거래 취소",
            stage="딜 무산/후속",
            deal_status="failed",
            story_role="status_update",
            published_at=datetime(2026, 7, 28, 8, tzinfo=KST),
        )

        facts = material_event_facts([completed, failed])

        self.assertIn("status:failed", facts)
        self.assertNotIn("status:completed", facts)
        self.assertNotIn("stage:confirmed", facts)

    def test_later_completion_overrides_earlier_failure(self) -> None:
        failed = _classified(
            "과거 알파테크 매각 무산 확정",
            stage="딜 무산/후속",
            deal_status="failed",
            story_role="status_update",
            published_at=datetime(2026, 7, 1, 8, tzinfo=KST),
        )
        completed = _classified(
            "알파테크 인수 완료…잔금 완납",
            stage="확정 딜/공시",
            deal_status="completed",
            story_role="status_update",
            published_at=datetime(2026, 7, 28, 8, tzinfo=KST),
        )

        facts = material_event_facts([failed, completed])

        self.assertIn("status:completed", facts)
        self.assertIn("stage:confirmed", facts)
        self.assertNotIn("status:failed", facts)

    def test_later_current_process_overrides_earlier_failure(self) -> None:
        failed = _classified(
            "A 매각 협상 결렬로 거래 무산 확정",
            stage="딜 무산/후속",
            deal_status="failed",
            story_role="status_update",
            published_at=datetime(2026, 7, 24, 8, tzinfo=KST),
        )
        current_process = _classified(
            "A 매각 추진…새 주인 찾기 나서",
            stage="진행 중 딜/매각설",
            deal_status="process",
            published_at=datetime(2026, 7, 27, 8, tzinfo=KST),
        )

        facts = material_event_facts([failed, current_process])

        self.assertIn("stage:ongoing", facts)
        self.assertNotIn("status:failed", facts)

    def test_later_process_recap_does_not_regress_completed_event(self) -> None:
        completed = _classified(
            "이지스운용, 두산타워 인수 완료",
            stage="확정 딜/공시",
            deal_status="completed",
            published_at=datetime(2026, 7, 28, 8, tzinfo=KST),
        )
        late_recap = _classified(
            "두산타워 매각 우선협상대상자 선정 과정 재조명",
            stage="진행 중 딜/매각설",
            deal_status="process",
            published_at=datetime(2026, 7, 28, 9, tzinfo=KST),
        )

        facts = material_event_facts([completed, late_recap])

        self.assertIn("status:completed", facts)
        self.assertIn("stage:confirmed", facts)
        self.assertNotIn("status:preferred-bidder", facts)
        self.assertNotIn("stage:ongoing", facts)

    def test_explicit_restart_can_follow_terminal_event(self) -> None:
        failed = _classified(
            "알파테크 매각 협상 결렬…거래 무산 확정",
            stage="딜 무산/후속",
            deal_status="failed",
            published_at=datetime(2026, 7, 1, 8, tzinfo=KST),
        )
        restarted = _classified(
            "알파테크 재매각 추진…새 원매자 접촉",
            stage="진행 중 딜/매각설",
            deal_status="process",
            published_at=datetime(2026, 7, 28, 8, tzinfo=KST),
        )

        facts = material_event_facts([failed, restarted])

        self.assertIn("stage:ongoing", facts)
        self.assertNotIn("status:failed", facts)


if __name__ == "__main__":
    unittest.main()
