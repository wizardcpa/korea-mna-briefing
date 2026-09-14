from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from newsclipper.event_history import material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    _cluster_material_status_label,
    _transaction_amount,
    _transaction_status_label,
)


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    index: int,
    snippet: str = "",
    event_type: str = "mna",
    deal_status: str = "announced",
    geography: str = "unknown",
    stage: str = "확정 딜/공시",
    origin: str = "naver_news",
    metadata: dict[str, object] | None = None,
    control_effect: str = "control_transfer",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.co.kr/2026/09/01/{index}",
            source="example.co.kr" if origin != "dart" else "OpenDART",
            published_at=datetime(2026, 9, 1, 6, index, tzinfo=KST),
            raw_snippet=snippet,
            origin=origin,
            metadata=dict(metadata or {}),
        ),
        stage=stage,
        sector="기타",
        confidence="높음",
        score=70,
        summary=title,
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        geography=geography,
        story_role="transaction" if origin != "dart" else "filing",
    )


def _cluster(*items: ClassifiedItem) -> IssueCluster:
    return IssueCluster(key="sep01", representative=items[-1], items=list(items))


class September01StatusQualityTest(unittest.TestCase):
    def test_contract_period_extension_outranks_historical_contract(self) -> None:
        historical = _classified(
            "KBI, 상상인저축은행 인수계약 체결",
            index=1,
            deal_status="signed",
            geography="domestic",
            metadata={
                "transaction_parties": ["KBI", "상상인저축은행"],
                "transaction_party_roles": {
                    "buyer": ["KBI"],
                    "target": ["상상인저축은행"],
                },
            },
        )
        current = _classified(
            'KBI, 상상인저축은행 인수 계약기간 연장…"재협의할 것"',
            index=2,
            deal_status="signed",
            geography="domestic",
            metadata={
                "transaction_parties": ["KBI", "상상인저축은행"],
                "transaction_party_roles": {
                    "buyer": ["KBI"],
                    "target": ["상상인저축은행"],
                },
            },
        )
        cluster = _cluster(historical, current)

        facts = material_event_facts(cluster)

        self.assertIn("status:contract", facts)
        self.assertIn("status:process-delayed", facts)
        self.assertEqual(_transaction_status_label(current), "거래 일정 연기")
        self.assertEqual(_cluster_material_status_label(cluster), "거래 일정 연기")

        financing_extension = _classified(
            "SK쉴더스 인수금융 대출 계약기간 연장",
            index=3,
            deal_status="process",
            geography="domestic",
            stage="진행 중 딜/매각설",
        )
        self.assertNotIn(
            "status:process-delayed",
            material_event_facts(_cluster(financing_extension)),
        )

    def test_later_contract_extension_supersedes_earlier_failed_report(self) -> None:
        failed = _classified(
            "KBI, 상상인저축은행 인수 자진 철회…거래 무산",
            index=0,
            deal_status="failed",
            geography="domestic",
            stage="딜 무산/후속",
        )
        extended = _classified(
            'KBI, 상상인저축은행 인수 계약기간 연장…"재협의할 것"',
            index=2,
            deal_status="process",
            geography="domestic",
            stage="진행 중 딜/매각설",
        )
        cluster = _cluster(failed, extended)

        facts = material_event_facts(cluster)

        self.assertIn("status:process-delayed", facts)
        self.assertIn("stage:ongoing", facts)
        self.assertNotIn("status:failed", facts)
        self.assertEqual(_cluster_material_status_label(cluster), "거래 일정 연기")

    def test_rights_offering_amount_is_not_a_second_deal_price(self) -> None:
        item = _classified(
            (
                "삼성바이오로직스, 2조7000억 폴리펩타이드 인수 "
                "공개매수 나서… 3조원..."
            ),
            index=10,
            geography="outbound",
            metadata={
                "transaction_parties": ["삼성바이오로직스", "폴리펩타이드그룹"],
                "transaction_party_roles": {
                    "buyer": ["삼성바이오로직스"],
                    "target": ["폴리펩타이드그룹"],
                },
                "buyer_country": "KR",
                "target_country": "CH",
            },
        )
        cluster = _cluster(item)
        event_id = "event:alias:삼성바이오폴리펩타이드|acquisition"

        facts = material_event_facts(cluster)

        self.assertIn("price:2.7조원", facts)
        self.assertNotIn("price:3조원", facts)
        self.assertEqual(_transaction_amount(item), "2조 7,000억 원")
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
                event_facts={event_id: sorted(facts)},
            )
        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_cash_balance_before_acquisition_is_not_deal_price(self) -> None:
        cash_balance = _classified(
            "현금 1조원 보유한 알파가 베타 인수 추진",
            index=11,
            geography="domestic",
            deal_status="process",
            stage="진행 중 딜/매각설",
        )
        explicit_price = _classified(
            "알파, 1조원에 베타 인수 추진",
            index=12,
            geography="domestic",
            deal_status="process",
            stage="진행 중 딜/매각설",
        )

        self.assertEqual(_transaction_amount(cash_balance), "")
        self.assertEqual(_transaction_amount(explicit_price), "1조 원")

    def test_unknown_minority_equity_requires_verified_korean_link(self) -> None:
        foreign_only = _classified(
            "소니뮤직, 겅호 22.9% 지분 인수",
            index=20,
            event_type="minority_equity",
            geography="unknown",
            metadata={
                "transaction_parties": ["소니뮤직", "겅호"],
                "transaction_party_roles": {
                    "buyer": ["소니뮤직"],
                    "target": ["겅호"],
                },
            },
            control_effect="non_control",
        )
        cluster = _cluster(foreign_only)
        event_id = "event:deal:겅호|소니뮤직|strategic-stake"

        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])

        self.assertEqual(result.public_event_ids, [])
        self.assertIn(
            "unresolved_transaction_geography",
            result.review_entries[0].reason_codes,
        )

        # The same foreign-only transaction must stay out even when an
        # upstream geography classifier confidently labels it as foreign.
        foreign_only.geography = "foreign"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            foreign_result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
            )
        self.assertEqual(foreign_result.public_event_ids, [])
        self.assertIn(
            "foreign_only_minority_equity",
            foreign_result.review_entries[0].reason_codes,
        )

        mixed_foreign_unknown = _cluster(
            _classified(
                "소니뮤직, 겅호 22.9% 지분 인수",
                index=22,
                event_type="minority_equity",
                geography="foreign",
                control_effect="non_control",
            ),
            _classified(
                "겅호 지분 22.9% 소니뮤직에 매각",
                index=23,
                event_type="minority_equity",
                geography="unknown",
                control_effect="non_control",
            ),
        )
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            mixed_result = run_pre_send_quality_gate(
                [mixed_foreign_unknown],
                selected_event_ids=[event_id],
            )
        self.assertEqual(mixed_result.public_event_ids, [])
        self.assertIn(
            "foreign_only_minority_equity",
            mixed_result.review_entries[0].reason_codes,
        )

        korean_linked = _classified(
            "한빛파트너스, 새봄테크 지분 20% 인수",
            index=21,
            event_type="minority_equity",
            geography="unknown",
            metadata={
                "transaction_parties": ["한빛파트너스", "새봄테크"],
                "transaction_party_roles": {
                    "buyer": ["한빛파트너스"],
                    "target": ["새봄테크"],
                },
                "buyer_country": "KR",
                "target_country": "KR",
            },
            control_effect="non_control",
        )
        linked_cluster = _cluster(korean_linked)
        linked_event_id = "event:deal:새봄테크|한빛파트너스|strategic-stake"
        with (
            patch(
                "newsclipper.quality_gate.history_event_id",
                return_value=linked_event_id,
            ),
            patch(
                "newsclipper.quality_gate.effective_geography",
                return_value="unknown",
            ),
        ):
            linked_result = run_pre_send_quality_gate(
                [linked_cluster],
                selected_event_ids=[linked_event_id],
            )

        self.assertEqual(linked_result.public_event_ids, [linked_event_id])
        self.assertEqual(linked_result.review_entries, [])

    def test_authoritative_dart_identity_resolves_unknown_korean_transaction(self) -> None:
        filing = _classified(
            "새봄테크 - 공개매수신고서",
            index=30,
            snippet="한빛산업이 새봄테크 잔여지분 공개매수를 결정했다.",
            geography="unknown",
            origin="dart",
            metadata={
                "corp_code": "00140061",
                "receipt_no": "20260831000008",
                "transaction_parties": ["한빛산업", "새봄테크"],
                "transaction_party_roles": {
                    "buyer": ["한빛산업"],
                    "target": ["새봄테크"],
                },
            },
        )
        cluster = _cluster(filing)
        event_id = "event:deal:새봄테크|한빛산업|take-private"

        with (
            patch("newsclipper.quality_gate.history_event_id", return_value=event_id),
            patch(
                "newsclipper.quality_gate.effective_geography",
                return_value="unknown",
            ),
        ):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_named_unknown_country_mna_is_public_with_geography_review(self) -> None:
        item = _classified(
            "알파PE, 베타테크 경영권 인수 추진",
            index=31,
            deal_status="process",
            stage="진행 중 딜/매각설",
            metadata={
                "transaction_parties": ["알파PE", "베타테크"],
                "transaction_party_roles": {
                    "buyer": ["알파PE"],
                    "target": ["베타테크"],
                },
            },
        )
        cluster = _cluster(item)
        event_id = "event:deal:알파pe|베타테크|acquisition"

        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])
        self.assertEqual(item.geography, "unknown")
        self.assertEqual(result.field_reviews[0]["field"], "geography")
        self.assertEqual(result.field_reviews[0]["disposition"], "omit_geography_label")
        self.assertIn(
            "unresolved_transaction_geography",
            result.field_reviews[0]["reason_codes"],
        )

    def test_missing_subject_is_still_held_despite_optional_country(self) -> None:
        item = _classified(
            "기업 인수 전략 검토",
            index=32,
            deal_status="process",
            stage="진행 중 딜/매각설",
        )
        event_id = "event:article:unresolved-subject"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([_cluster(item)], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("article_fallback_transaction_identity", result.review_entries[0].reason_codes)


if __name__ == "__main__":
    unittest.main()
