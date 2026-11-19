from __future__ import annotations

import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _is_recent_item
from newsclipper.renderers import (
    _dart_cluster_materiality_priority,
    _transaction_status_label,
    filter_telegram_delivery_clusters,
    select_telegram_delivery_event_ids,
)


class Aug20PipelineRenderingTest(unittest.TestCase):
    def test_thebell_draft_date_in_url_does_not_override_publish_time(self) -> None:
        cutoff = datetime(2026, 8, 19, 8, 10, tzinfo=timezone.utc)
        item = NewsItem(
            title="브릭스캐피탈, 알앤이 인수금융 조달",
            url=(
                "https://www.thebell.co.kr/free/content/ArticleView.asp"
                "?key=202608131146141640105230"
            ),
            source="thebell.co.kr",
            published_at=datetime(2026, 8, 19, 8, 12, tzinfo=timezone.utc),
            origin="naver_news",
        )

        self.assertTrue(_is_recent_item(item, cutoff))

    def test_url_date_remains_fallback_when_publish_time_is_missing(self) -> None:
        cutoff = datetime(2026, 8, 19, 8, 10, tzinfo=timezone.utc)
        item = NewsItem(
            title="날짜 없는 오래된 기사",
            url=(
                "https://www.thebell.co.kr/free/content/ArticleView.asp"
                "?key=202608131146141640105230"
            ),
            source="thebell.co.kr",
            published_at=None,
            origin="naver_news",
        )

        self.assertFalse(_is_recent_item(item, cutoff))

    def test_dart_schema_placeholders_never_become_transaction_parties(self) -> None:
        detail = extract_dart_transaction_detail(
            """
            <table>
              <tr><td>합병상대회사</td><td>회사명</td><td>거래대상회사</td></tr>
              <tr><td>대상회사</td><td>회사명</td><td>비고</td></tr>
            </table>
            """,
            corp_name="SJG세종",
            report_name="주요사항보고서(회사합병결정)",
        )

        self.assertEqual(detail["transaction_parties"], ["SJG세종"])
        self.assertNotIn("transaction_party_roles", detail)

    def test_complete_acquisition_filing_outranks_sparse_dart_rows_at_cap(self) -> None:
        as_of = datetime(2026, 8, 20, 8, 10, tzinfo=timezone.utc)

        def filing(
            title: str,
            index: int,
            metadata: dict | None = None,
        ) -> ClassifiedItem:
            return ClassifiedItem(
                item=NewsItem(
                    title=title,
                    url=f"https://dart.fss.or.kr/example/{index}",
                    source="OpenDART",
                    published_at=as_of + timedelta(minutes=index),
                    raw_snippet=title,
                    origin="dart",
                    metadata=dict(metadata or {}),
                ),
                stage="확정 딜/공시",
                sector="기타",
                confidence="높음",
                score=100 - index,
                summary=title,
                tags=[],
                event_type="mna",
                deal_status="announced",
                control_effect="control_transfer",
                geography="domestic",
                story_role="filing",
            )

        sparse = [
            filing(f"절차기업{index} - 기타경영사항", index)
            for index in range(1, 41)
        ]
        material = filing(
            "BGF에코머티리얼즈 - 타법인주식및출자증권취득결정",
            50,
            {
                "transaction_parties": [
                    "BGF에코머티리얼즈",
                    "BGF에코솔루션",
                ],
                "transaction_party_roles": {
                    "buyer": ["BGF에코머티리얼즈"],
                    "target": ["BGF에코솔루션"],
                },
                "transaction_value": "500억원",
                "transaction_material_fields": {
                    "transaction_amount": "500억원",
                    "holding_ratio": "100%",
                    "closing_date": "2026-08-31",
                },
            },
        )
        clusters = [
            IssueCluster(f"sparse-{index}", item, [item])
            for index, item in enumerate(sparse, 1)
        ] + [IssueCluster("bgf-acquisition", material, [material])]
        event_ids = [history_event_id(cluster) for cluster in clusters]

        selected = select_telegram_delivery_event_ids(
            clusters,
            display_event_ids=event_ids,
            event_statuses={event_id: "new" for event_id in event_ids},
            event_fact_deltas={event_id: ["stage:confirmed"] for event_id in event_ids},
        )

        self.assertEqual(len(selected), 40)
        self.assertIn(history_event_id(clusters[-1]), selected)
        with patch("newsclipper.renderers.TELEGRAM_TOTAL_CARD_LIMIT", 0):
            continuation = select_telegram_delivery_event_ids(clusters, display_event_ids=event_ids)
        self.assertEqual(continuation, [history_event_id(clusters[-1])])

    def test_repeated_corrections_do_not_multiply_dart_materiality(self) -> None:
        as_of = datetime(2026, 8, 20, 8, 10, tzinfo=timezone.utc)

        def filing(
            title: str,
            index: int,
            metadata: dict,
        ) -> ClassifiedItem:
            return ClassifiedItem(
                item=NewsItem(
                    title=title,
                    url=f"https://dart.fss.or.kr/repeated/{index}",
                    source="OpenDART",
                    published_at=as_of + timedelta(minutes=index),
                    raw_snippet=title,
                    origin="dart",
                    metadata=metadata,
                ),
                stage="확정 딜/공시",
                sector="기타",
                confidence="높음",
                score=50,
                summary=title,
                tags=[],
                event_type="mna",
                deal_status="announced",
                control_effect="control_transfer",
                geography="domestic",
                story_role="filing",
            )

        complete_item = filing(
            "완결기업 - 타법인주식및출자증권취득결정",
            1,
            {
                "transaction_parties": ["완결기업", "대상기업"],
                "transaction_party_roles": {
                    "buyer": ["완결기업"],
                    "target": ["대상기업"],
                },
                "transaction_value": "500억원",
                "transaction_material_fields": {
                    "transaction_amount": "500억원",
                    "holding_ratio": "100%",
                    "closing_date": "2026-08-31",
                },
            },
        )
        repeated_items = [
            filing(
                "반복기업 - [기재정정]타법인주식처분결정",
                index,
                {
                    "transaction_value": "100억원",
                    "transaction_material_fields": {
                        "transaction_amount": "100억원",
                        "closing_date": "2026-08-31",
                    },
                },
            )
            for index in range(2, 5)
        ]
        complete = IssueCluster("complete", complete_item, [complete_item])
        repeated = IssueCluster(
            "repeated",
            repeated_items[0],
            repeated_items,
        )

        self.assertGreater(
            _dart_cluster_materiality_priority(complete),
            _dart_cluster_materiality_priority(repeated),
        )

    def test_question_form_daegu_failure_is_labeled_as_schedule_delay(self) -> None:
        item = ClassifiedItem(
            item=NewsItem(
                title="대구백화점 지분거래일 또 연기…매각 무산되나",
                url="https://example.com/daegu-delay",
                source="example.com",
                raw_snippet="중도금 납입일을 다시 연기했다.",
                origin="naver_news",
            ),
            stage="딜 무산/후속",
            sector="소비재/유통",
            confidence="보통",
            score=30,
            summary="대구백화점 매각 일정이 연기됐다.",
            tags=[],
            event_type="mna",
            deal_status="failed",
            control_effect="control_transfer",
            geography="domestic",
            story_role="status_update",
        )

        self.assertEqual(_transaction_status_label(item), "거래 일정 연기")

    def test_signed_badge_requires_contract_evidence_in_current_title(self) -> None:
        item = ClassifiedItem(
            item=NewsItem(
                title="수협은행장 임기 막판 증권사 M&A 승부수",
                url="https://example.com/suhyup-profile",
                source="example.com",
                raw_snippet="과거 양해각서 체결 이후 실사를 진행 중이다.",
                origin="naver_news",
            ),
            stage="진행 중 딜/매각설",
            sector="금융/핀테크",
            confidence="보통",
            score=20,
            summary="수협은행의 증권사 인수 추진을 다룬 인물 기사다.",
            tags=[],
            event_type="mna",
            deal_status="signed",
            control_effect="control_transfer",
            geography="domestic",
            story_role="analysis",
        )

        self.assertNotEqual(_transaction_status_label(item), "계약 체결")

    def test_contextless_live_tender_result_is_held_for_review(self) -> None:
        item = ClassifiedItem(
            item=NewsItem(
                title="파인디앤씨 - 공개매수결과보고서",
                url="https://dart.fss.or.kr/example/tender-result",
                source="OpenDART",
                raw_snippet="공개매수결과보고서",
                origin="dart",
                metadata={
                    "corp_code": "00123456",
                    "receipt_no": "20260819000295",
                    "transaction_parties": ["파인디앤씨"],
                },
            ),
            stage="확정 딜/공시",
            sector="기타",
            confidence="보통",
            score=30,
            summary="공개매수 결과 공시",
            tags=["dart"],
            event_type="mna",
            deal_status="announced",
            control_effect="unknown",
            geography="domestic",
            story_role="filing",
        )
        cluster = IssueCluster("contextless-tender", item, [item])

        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

        item.item.metadata.update(
            {
                "transaction_parties": ["파인디앤씨", "새움PE"],
                "transaction_party_roles": {
                    "buyer": ["새움PE"],
                    "target": ["파인디앤씨"],
                },
            }
        )
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])

    def test_small_merger_approval_uses_specific_public_label(self) -> None:
        item = ClassifiedItem(
            item=NewsItem(
                title=(
                    "콜마바이오텍 - 기타경영사항(소규모합병 승인 "
                    "이사회 결의 결과 보고)"
                ),
                url="https://dart.fss.or.kr/example/small-merger",
                source="OpenDART",
                raw_snippet="주주총회를 갈음하는 이사회에서 소규모합병을 승인했다.",
                origin="dart",
            ),
            stage="확정 딜/공시",
            sector="바이오/헬스케어",
            confidence="높음",
            score=50,
            summary="소규모합병 승인",
            tags=["dart"],
            event_type="mna",
            deal_status="announced",
            control_effect="internal_reorganization",
            geography="domestic",
            story_role="filing",
        )

        self.assertEqual(_transaction_status_label(item), "소규모합병 승인")


if __name__ == "__main__":
    unittest.main()
