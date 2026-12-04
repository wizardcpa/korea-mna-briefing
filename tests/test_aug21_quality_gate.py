from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.issues import IssueCluster
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    load_event_ledger,
    material_event_facts,
    record_sent_events,
)
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import _build_collection_audit, run_pipeline
from newsclipper.quality_gate import (
    QualityGateResult,
    QualityReviewEntry,
    _dual_clock_evidence,
    _party_matches_known_korean_term,
    review_queue_payload,
    run_pre_send_quality_gate,
    safe_article_url_date,
)
from newsclipper.renderers import select_telegram_delivery_event_ids


UTC = timezone.utc


def _classified(
    title: str,
    *,
    url: str,
    raw_snippet: str = "",
    event_type: str = "mna",
    deal_status: str = "process",
    geography: str = "domestic",
    story_role: str = "transaction",
    origin: str = "news_search",
    companies: list[str] | None = None,
    transaction_parties: list[str] | None = None,
    published_at: datetime | None = None,
    metadata: dict[str, object] | None = None,
    control_effect: str = "unknown",
) -> ClassifiedItem:
    metadata = dict(metadata or {})
    if companies is not None:
        metadata["companies"] = companies
    if transaction_parties is not None:
        metadata["transaction_parties"] = transaction_parties
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source="테스트",
            raw_snippet=raw_snippet,
            published_at=published_at or datetime(2026, 8, 21, tzinfo=UTC),
            origin=origin,
            metadata=metadata,
        ),
        stage="진행 중 딜/매각설",
        sector="기타",
        confidence="high",
        score=9,
        summary=title,
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        geography=geography,
        story_role=story_role,
    )


def _cluster(key: str, item: ClassifiedItem) -> IssueCluster:
    return IssueCluster(key=key, representative=item, items=[item])


class Aug21QualityGateTest(unittest.TestCase):
    def test_policy_background_in_snippet_does_not_hold_real_transaction(self) -> None:
        deal = _cluster(
            "real-tender-offer",
            _classified(
                "MBK, 고려아연 지분 공개매수 본계약…경영권 인수 확정",
                url="https://example.com/real-tender-offer",
                raw_snippet="자본시장법 개정 논의 속 공개매수 절차는 계속된다.",
                transaction_parties=["MBK", "고려아연"],
            ),
        )
        event_id = "event:deal:mbk|고려아연|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([deal], selected_event_ids=[event_id])

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

        headline_context = _cluster(
            "real-tender-offer-headline-context",
            _classified(
                "자본시장법 개정 앞두고 MBK, 고려아연 지분 공개매수 본계약 체결",
                url="https://example.com/real-tender-offer-headline-context",
                raw_snippet=(
                    "MBK가 고려아연 경영권 인수를 위한 공개매수 본계약을 체결했다."
                ),
                transaction_parties=["MBK", "고려아연"],
            ),
        )
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [headline_context],
                selected_event_ids=[event_id],
            )
        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_explicit_country_labels_bind_to_structured_crossborder_roles(self) -> None:
        deal = _cluster(
            "new-crossborder",
            _classified(
                "국내기업 새봄테크, 미국 Acme 인수 본계약 체결",
                url="https://example.com/new-crossborder",
                raw_snippet=(
                    "새봄테크가 미국 소프트웨어 기업 Acme 지분 100%를 인수한다."
                ),
                geography="outbound",
                transaction_parties=["새봄테크", "Acme"],
                metadata={
                    "transaction_party_roles": {
                        "buyer": ["새봄테크"],
                        "target": ["Acme"],
                    }
                },
            ),
        )
        event_id = "event:deal:acme|새봄테크|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate([deal], selected_event_ids=[event_id])

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_policy_generic_company_noise_is_audited_but_not_quarantined(self) -> None:
        policy = _cluster(
            "mandatory-tender-policy",
            _classified(
                "박홍배 의원, M&A 시 소액주주 보호 의무공개매수법 대표발의",
                url="https://example.com/mandatory-tender-policy",
                event_type="governance",
                deal_status="unknown",
                geography="domestic",
                story_role="regulatory",
                companies=["박홍배", "M&A"],
            ),
        )
        event_id = "event:alias:자본시장법개정:의무공개매수|legal-reform"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [policy],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_policy_duplicates_collapse_across_sections_and_mna_copy_is_held(self) -> None:
        mna = _cluster(
            "mna-copy",
            _classified(
                "의무공개매수 법안, 일반주주 잔여주식 전부 공개매수",
                url="https://example.com/policy-mna",
                companies=["일반주주", "잔여주식"],
            ),
        )
        governance = _cluster(
            "governance-copy",
            _classified(
                "자본시장법 개정안 의무공개매수제도 국회 논의",
                url="https://example.com/policy-governance",
                event_type="governance",
                deal_status="announced",
                geography="unknown",
                story_role="policy",
                companies=[],
            ),
        )
        ids = {id(mna): "event:mna-copy", id(governance): "event:governance-copy"}
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: ids[id(cluster)],
        ):
            result = run_pre_send_quality_gate(
                [mna, governance],
                selected_event_ids=["event:mna-copy", "event:governance-copy"],
            )

        self.assertEqual(result.public_event_ids, ["event:governance-copy"])
        by_id = {entry.event_id: entry for entry in result.review_entries}
        self.assertIn("policy_in_mna_section", by_id["event:mna-copy"].reason_codes)
        self.assertIn("semantic_duplicate", by_id["event:mna-copy"].reason_codes)
        self.assertEqual(len(result.duplicate_groups), 1)

    def test_valid_named_rumor_is_not_held_merely_for_being_unconfirmed(self) -> None:
        rumor = _cluster(
            "rumor",
            _classified(
                "한빛산업, 새봄테크 인수 검토",
                url="https://example.com/rumor",
                deal_status="rumor",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        with patch(
            "newsclipper.quality_gate.history_event_id",
            return_value="event:deal:새봄테크|한빛산업|acquisition",
        ):
            result = run_pre_send_quality_gate(
                [rumor],
                selected_event_ids=["event:deal:새봄테크|한빛산업|acquisition"],
            )
        self.assertEqual(
            result.public_event_ids,
            ["event:deal:새봄테크|한빛산업|acquisition"],
        )
        self.assertEqual(result.review_entries, [])

    def test_dart_schema_party_and_conflicting_rounds_are_held(self) -> None:
        filing = _cluster(
            "filing",
            _classified(
                "골프존 - 주요사항보고서(타법인주식양수결정)",
                url="https://dart.fss.or.kr/example",
                origin="dart",
                companies=["골프존", "직업"],
                transaction_parties=["직업"],
                story_role="filing",
            ),
        )
        with patch(
            "newsclipper.quality_gate.history_event_id",
            return_value="event:filing:golfzon",
        ):
            result = run_pre_send_quality_gate(
                [filing],
                selected_event_ids=["event:filing:golfzon"],
                event_facts={
                    "event:filing:golfzon": ["round:series-a", "round:series-b"]
                },
            )
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("dart_schema_party", result.review_entries[0].reason_codes)
        self.assertIn("conflicting_rounds", result.review_entries[0].reason_codes)

    def test_dart_asset_transfer_without_control_evidence_is_held(self) -> None:
        asset = _cluster(
            "atlaslink-asset",
            _classified(
                "아틀라스링크 - 합병등종료보고서(자산양수도)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260820000380",
                origin="dart",
                story_role="filing",
                deal_status="completed",
                companies=["아틀라스링크", "로아앤코홀딩스"],
                transaction_parties=["아틀라스링크", "로아앤코홀딩스"],
                metadata={"transaction_type": "asset-transfer"},
            ),
        )
        event_id = "event:deal:로아앤코홀딩스|아틀라스링크|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [asset],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [])
        self.assertIn(
            "dart_asset_transfer_without_control_evidence",
            result.review_entries[0].reason_codes,
        )

    def test_dart_business_transfer_control_evidence_is_not_held_as_asset_only(self) -> None:
        business = _cluster(
            "business-transfer",
            _classified(
                "한빛산업 - 주요사항보고서(영업양수결정)",
                url="https://dart.fss.or.kr/example-business-transfer",
                origin="dart",
                story_role="filing",
                control_effect="business_transfer",
                companies=["한빛산업", "새봄사업부"],
                transaction_parties=["한빛산업", "새봄사업부"],
                metadata={"transaction_type": "asset-transfer"},
            ),
        )
        event_id = "event:deal:새봄사업부|한빛산업|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [business],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_article_fallback_with_explicit_named_sale_subject_can_publish(self) -> None:
        fallback = _cluster(
            "fallback",
            _classified(
                "메디굿파트너스 매각 추진",
                url="https://example.com/fallback",
                companies=["메디굿파트너스"],
            ),
        )
        fallback_id = "event:article:0123456789abcdef01234567"
        with patch(
            "newsclipper.quality_gate.history_event_id",
            return_value=fallback_id,
        ):
            result = run_pre_send_quality_gate(
                [fallback],
                selected_event_ids=[fallback_id],
            )
        # An article-hash ID is a clustering limitation, not evidence that the
        # explicitly named company sale is irrelevant or unidentified.
        self.assertEqual(result.public_event_ids, [fallback_id])
        self.assertEqual(result.review_entries, [])

    def test_background_foreign_customer_does_not_prove_crossborder(self) -> None:
        background = _cluster(
            "innopia",
            _classified(
                "넷플릭스 파트너 이노피아테크 매각 추진",
                url="https://example.com/innopia",
                geography="cross_border",
                transaction_parties=["이노피아테크"],
            ),
        )
        event_id = "event:ownership-transfer:이노피아테크"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [background],
                selected_event_ids=[event_id],
            )
        # The named sale remains useful in the unified M&A section.  The
        # foreign customer is not evidence for its optional geography field.
        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])
        self.assertIn(
            "crossborder_transaction_evidence_missing",
            result.field_reviews[0]["reason_codes"],
        )

    def test_structured_korean_buyer_and_foreign_target_prove_crossborder(self) -> None:
        verified = _cluster(
            "verified-crossborder",
            _classified(
                "한빛산업, 미국 노바테크 인수 검토",
                url="https://example.com/verified-crossborder",
                deal_status="rumor",
                geography="outbound",
                transaction_parties=["한빛산업", "노바테크"],
                metadata={"buyer_country": "KR", "target_country": "US"},
            ),
        )
        event_id = "event:deal:노바테크|한빛산업|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [verified],
                selected_event_ids=[event_id],
            )
        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_short_ascii_korean_aliases_require_token_boundaries(self) -> None:
        for party in ("Musk", "Riskified", "BKG Partners"):
            with self.subTest(party=party):
                self.assertFalse(_party_matches_known_korean_term(party))
        for party in ("SK", "SK하이닉스", "KG모빌리티"):
            with self.subTest(party=party):
                self.assertTrue(_party_matches_known_korean_term(party))

        false_crossborder = _cluster(
            "false-crossborder",
            _classified(
                "Musk, Riskified 인수 검토",
                url="https://example.com/musk-riskified",
                deal_status="rumor",
                geography="outbound",
                transaction_parties=["Musk", "Riskified"],
                metadata={
                    "transaction_party_roles": {
                        "buyer": ["Musk"],
                        "target": ["Riskified"],
                    }
                },
            ),
        )
        event_id = "event:deal:musk|riskified|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [false_crossborder],
                selected_event_ids=[event_id],
            )
        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])
        self.assertIn(
            "crossborder_transaction_evidence_missing",
            result.field_reviews[0]["reason_codes"],
        )

    def test_quality_gate_precedes_caps_so_safe_card_backfills_reviewed_card(self) -> None:
        reviewed = _cluster(
            "reviewed",
            _classified(
                "메디굿파트너스 매각 추진",
                url="https://example.com/high-rank-reviewed",
                companies=["메디굿파트너스", "전부"],
                transaction_parties=["전부"],
            ),
        )
        reviewed.representative.score = 100
        safe_clusters = [
            _cluster(
                f"safe-{index}",
                _classified(
                    f"한빛산업{index}, 새봄테크{index} 인수 검토",
                    url=f"https://example.com/safe-{index}",
                    deal_status="rumor",
                    transaction_parties=[f"한빛산업{index}", f"새봄테크{index}"],
                ),
            )
            for index in range(40)
        ]
        clusters = [reviewed, *safe_clusters]
        candidate_ids = [history_event_id(cluster) for cluster in clusters]

        result = run_pre_send_quality_gate(
            clusters,
            selected_event_ids=candidate_ids,
        )
        selected = select_telegram_delivery_event_ids(
            clusters,
            display_event_ids=result.public_event_ids,
        )

        self.assertEqual(len(result.review_entries), 1)
        self.assertNotIn(candidate_ids[0], selected)
        self.assertEqual(len(selected), 40)
        self.assertIn(candidate_ids[-1], selected)

    def test_new_split_id_is_compared_with_same_run_unchanged_event(self) -> None:
        unchanged = _cluster(
            "event:old",
            _classified(
                "한빛산업, 새봄테크 인수 검토",
                url="https://example.com/old-id",
                deal_status="rumor",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        split_candidate = _cluster(
            "event:new",
            _classified(
                "새봄테크 인수 추진, 한빛산업 참여",
                url="https://example.com/new-id",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: cluster.key,
        ), patch(
            "newsclipper.quality_gate._semantic_signature",
            return_value="deal:새봄테크|한빛산업|acquisition",
        ):
            result = run_pre_send_quality_gate(
                [unchanged, split_candidate],
                # History returns only the new split ID.  The old ID is a
                # same-run unchanged comparison reference, never a delivery
                # candidate.
                selected_event_ids=["event:new"],
            )

        self.assertEqual(result.public_event_ids, [])
        self.assertEqual(
            [entry.event_id for entry in result.review_entries],
            ["event:new"],
        )
        self.assertIn("semantic_duplicate", result.review_entries[0].reason_codes)
        self.assertEqual(result.review_entries[0].duplicate_of, "event:old")
        self.assertEqual(result.duplicate_groups[0]["reference_event_ids"], ["event:old"])

    def test_split_id_with_material_status_update_is_not_suppressed(self) -> None:
        unchanged = _cluster(
            "event:old",
            _classified(
                "한빛산업, 새봄테크 인수 추진",
                url="https://example.com/old-process",
                deal_status="rumor",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        confirmed = _cluster(
            "event:new",
            _classified(
                "한빛산업, 새봄테크 인수 본계약 체결",
                url="https://example.com/new-contract",
                deal_status="signed",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: cluster.key,
        ), patch(
            "newsclipper.quality_gate._semantic_signature",
            return_value="deal:새봄테크|한빛산업|acquisition",
        ):
            result = run_pre_send_quality_gate(
                [unchanged, confirmed],
                selected_event_ids=["event:new"],
                event_facts={
                    "event:old": ["stage:ongoing", "status:rumor"],
                    "event:new": ["stage:confirmed", "status:contract"],
                },
            )

        self.assertEqual(result.public_event_ids, ["event:new"])
        self.assertEqual(result.review_entries, [])
        self.assertEqual(
            result.duplicate_groups[0]["material_update_event_ids"],
            ["event:new"],
        )

    def test_control_transfer_and_acquisition_actions_share_signature(self) -> None:
        acquisition = _cluster(
            "event:acquisition",
            _classified(
                "한빛산업, 새봄테크 인수 확정",
                url="https://example.com/action-acquisition",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        control = _cluster(
            "event:control",
            _classified(
                "한빛산업, 새봄테크 경영권 인수 본계약 체결",
                url="https://example.com/action-control",
                transaction_parties=["한빛산업", "새봄테크"],
                control_effect="control_transfer",
            ),
        )
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: cluster.key,
        ):
            result = run_pre_send_quality_gate(
                [acquisition, control],
                selected_event_ids=["event:acquisition", "event:control"],
            )

        self.assertEqual(len(result.public_event_ids), 1)
        self.assertEqual(len(result.review_entries), 1)
        self.assertIn("semantic_duplicate", result.review_entries[0].reason_codes)

    def test_two_split_ids_for_same_material_update_publish_only_one(self) -> None:
        old = _cluster(
            "event:old",
            _classified(
                "한빛산업, 새봄테크 인수 추진",
                url="https://example.com/duplicate-update-old",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        updates = [
            _cluster(
                f"event:new{index}",
                _classified(
                    "한빛산업, 새봄테크 인수 본계약 체결",
                    url=f"https://example.com/duplicate-update-{index}",
                    deal_status="signed",
                    transaction_parties=["한빛산업", "새봄테크"],
                ),
            )
            for index in (1, 2)
        ]
        facts = {
            "event:old": ["stage:ongoing", "status:rumor"],
            "event:new1": ["stage:confirmed", "status:contract"],
            "event:new2": ["stage:confirmed", "status:contract"],
        }
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: cluster.key,
        ), patch(
            "newsclipper.quality_gate._semantic_signature",
            return_value="deal:새봄테크|한빛산업|acquisition",
        ):
            result = run_pre_send_quality_gate(
                [old, *updates],
                selected_event_ids=["event:new1", "event:new2"],
                event_facts=facts,
            )

        self.assertEqual(len(result.public_event_ids), 1)
        self.assertEqual(len(result.review_entries), 1)
        self.assertIn("semantic_duplicate", result.review_entries[0].reason_codes)

    def test_duplicate_group_fact_conflicts_hold_keeper_and_all_members(self) -> None:
        first = _cluster(
            "event:first",
            _classified(
                "한빛산업, 새봄테크 인수 계약",
                url="https://example.com/conflict-first",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        second = _cluster(
            "event:second",
            _classified(
                "새봄테크 인수 확정, 한빛산업 참여",
                url="https://example.com/conflict-second",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: cluster.key,
        ):
            result = run_pre_send_quality_gate(
                [first, second],
                selected_event_ids=["event:first", "event:second"],
                event_facts={
                    "event:first": [
                        "price:10조원",
                        "round:series-a",
                        "status:completed",
                    ],
                    "event:second": [
                        "price:12조원",
                        "round:series-b",
                        "status:failed",
                    ],
                },
            )

        self.assertEqual(result.public_event_ids, [])
        self.assertEqual(
            {entry.event_id for entry in result.review_entries},
            {"event:first", "event:second"},
        )
        for entry in result.review_entries:
            self.assertIn("conflicting_transaction_amounts", entry.reason_codes)
            self.assertIn("conflicting_rounds", entry.reason_codes)
            self.assertIn("conflicting_current_status", entry.reason_codes)
        self.assertEqual(
            set(result.duplicate_groups[0]["quarantined_event_ids"]),
            {"event:first", "event:second"},
        )

    def test_explicit_transaction_price_change_is_a_publishable_update(self) -> None:
        old = _classified(
            "한빛산업, 미래로지스 100억원에 인수 본계약 체결",
            url="https://example.com/price-old",
            transaction_parties=["한빛산업", "미래로지스"],
        )
        current = _classified(
            "한빛산업, 미래로지스 인수가 120억원으로 변경",
            url="https://example.com/price-current",
            transaction_parties=["한빛산업", "미래로지스"],
        )
        cluster = IssueCluster(
            key="event:price-update",
            representative=current,
            items=[old, current],
        )
        event_id = "event:deal:미래로지스|한빛산업|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
                event_facts={event_id: ["price:100억원", "price:120억원"]},
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_nearby_rounded_won_conversions_do_not_hide_major_foreign_deal(self) -> None:
        deal = _cluster(
            "stripe-openrouter",
            _classified(
                "스트라이프, 오픈라우터 70억달러 인수 합의 보도",
                url="https://example.com/stripe-openrouter",
                geography="foreign",
                transaction_parties=["스트라이프", "오픈라우터"],
            ),
        )
        event_id = "event:deal:스트라이프|오픈라우터|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [deal],
                selected_event_ids=[event_id],
                event_facts={event_id: ["price:10조원", "price:11조원"]},
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_nearby_domestic_won_prices_are_not_assumed_to_be_fx_rounding(self) -> None:
        deal = _cluster(
            "domestic-price-conflict",
            _classified(
                "한빛산업, 미래로지스 인수 본계약 체결",
                url="https://example.com/domestic-price-conflict",
                geography="domestic",
                transaction_parties=["한빛산업", "미래로지스"],
            ),
        )
        event_id = "event:deal:미래로지스|한빛산업|acquisition"
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [deal],
                selected_event_ids=[event_id],
                event_facts={event_id: ["price:1,000억원", "price:1,140억원"]},
            )

        self.assertEqual(result.public_event_ids, [])
        self.assertEqual(len(result.review_entries), 1)
        self.assertIn(
            "conflicting_transaction_amounts",
            result.review_entries[0].reason_codes,
        )

    def test_quality_review_is_not_consumed_as_history_baseline(self) -> None:
        cluster = _cluster(
            "pending-review",
            _classified(
                "한빛산업, 새봄테크 인수 검토",
                url="https://example.com/pending-review",
                deal_status="rumor",
                transaction_parties=["한빛산업", "새봄테크"],
            ),
        )
        event_id = history_event_id(cluster)
        facts = sorted(material_event_facts(cluster))
        generated_at = datetime(2026, 8, 21, 0, 10, tzinfo=UTC)

        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "events.json"
            held = Briefing(
                generated_at=generated_at,
                items=cluster.items,
                top_items=[],
                delivery_clusters=[cluster],
                display_event_ids=[],
                event_statuses={event_id: "new"},
                event_facts={event_id: facts},
                quality_review=[{"event_id": event_id, "reason_codes": ["review"]}],
            )
            record_sent_events(held, ledger_path, recorded_at=generated_at)

            self.assertNotIn(event_id, load_event_ledger(ledger_path)["events"])
            candidates, statuses, _ = evaluate_event_history(
                cluster.items,
                ledger_path,
                as_of=generated_at,
                clusters=[cluster],
            )
            self.assertEqual(candidates, [event_id])
            self.assertEqual(statuses[event_id], "new")

            delivered = Briefing(
                generated_at=generated_at,
                items=cluster.items,
                top_items=[],
                delivery_clusters=[cluster],
                display_event_ids=[event_id],
                event_statuses={event_id: "new"},
                event_facts={event_id: facts},
                delivered_event_facts={event_id: facts},
                # Actual renderer-confirmed delivery wins defensively even if
                # a malformed caller leaves a stale review row behind.
                quality_review=[{"event_id": event_id}],
            )
            record_sent_events(delivered, ledger_path, recorded_at=generated_at)
            candidates, statuses, _ = evaluate_event_history(
                cluster.items,
                ledger_path,
                as_of=generated_at,
                clusters=[cluster],
            )
            self.assertEqual(candidates, [])
            self.assertEqual(statuses[event_id], "unchanged")

            updated_cluster = _cluster(
                "pending-review-update",
                _classified(
                    "한빛산업, 새봄테크 10억원에 인수 계약 체결",
                    url="https://example.com/pending-review-update",
                    deal_status="signed",
                    transaction_parties=["한빛산업", "새봄테크"],
                ),
            )
            self.assertEqual(history_event_id(updated_cluster), event_id)
            updated_facts = sorted(material_event_facts(updated_cluster))
            self.assertIn("price:10억원", updated_facts)
            candidates, statuses, _ = evaluate_event_history(
                updated_cluster.items,
                ledger_path,
                as_of=generated_at,
                clusters=[updated_cluster],
            )
            self.assertEqual(candidates, [event_id])
            self.assertEqual(statuses[event_id], "updated")

            held_update = Briefing(
                generated_at=generated_at,
                items=updated_cluster.items,
                top_items=[],
                delivery_clusters=[updated_cluster],
                display_event_ids=[],
                event_statuses={event_id: "updated"},
                event_facts={event_id: updated_facts},
                quality_review=[{"event_id": event_id}],
            )
            record_sent_events(held_update, ledger_path, recorded_at=generated_at)
            candidates, statuses, _ = evaluate_event_history(
                updated_cluster.items,
                ledger_path,
                as_of=generated_at,
                clusters=[updated_cluster],
            )
            self.assertEqual(candidates, [event_id])
            self.assertEqual(statuses[event_id], "updated")

    def test_pipeline_passes_unchanged_eligible_events_to_quality_comparison(self) -> None:
        observed: dict[str, object] = {}

        def fake_history(items, ledger_path, *, clusters, fact_deltas, as_of):
            event_ids = list(
                dict.fromkeys(history_event_id(cluster) for cluster in clusters)
            )
            observed["eligible_event_ids"] = event_ids
            candidate = event_ids[-1]
            statuses = {event_id: "unchanged" for event_id in event_ids}
            statuses[candidate] = "new"
            facts = {
                event_id: sorted(material_event_facts(cluster))
                for event_id, cluster in zip(event_ids, clusters)
            }
            return [candidate], statuses, facts

        real_gate = run_pre_send_quality_gate

        def gate_spy(clusters, *, selected_event_ids, event_facts, as_of, window_start):
            observed["comparison_cluster_count"] = len(clusters)
            observed["selected_event_ids"] = list(selected_event_ids)
            return real_gate(
                clusters,
                selected_event_ids=selected_event_ids,
                event_facts=event_facts,
                as_of=as_of,
                window_start=window_start,
            )

        with tempfile.TemporaryDirectory() as directory, patch(
            "newsclipper.pipeline.evaluate_event_history",
            side_effect=fake_history,
        ), patch(
            "newsclipper.pipeline.run_pre_send_quality_gate",
            side_effect=gate_spy,
        ):
            briefing, _ = run_pipeline(
                mode="sample",
                out_dir=directory,
                event_ledger_path=Path(directory) / "events.json",
            )

        self.assertGreater(len(observed["eligible_event_ids"]), 1)
        self.assertEqual(len(observed["selected_event_ids"]), 1)
        self.assertEqual(
            observed["comparison_cluster_count"],
            briefing.source_statuses["preflight"]["telegram_eligible_card_count"],
        )

    def test_dual_clock_separates_hard_stale_and_republication_gaps(self) -> None:
        stale = _dual_clock_evidence(
            "https://www.thebell.co.kr/free/content/ArticleView.asp?key=202608051333145880101480",
            datetime(2026, 8, 21, 0, 5, tzinfo=UTC),
        )
        valid = _dual_clock_evidence(
            "https://www.thebell.co.kr/free/content/ArticleView.asp?key=202608131333145880101480",
            datetime(2026, 8, 19, 0, 5, tzinfo=UTC),
        )
        self.assertEqual(stale["gap_days"], 16)
        self.assertEqual(valid["gap_days"], 6)

        stale_item = _cluster(
            "stale",
            _classified(
                "파이브가이즈 매각 실사 막바지",
                url="https://www.thebell.co.kr/free/content/ArticleView.asp?key=202608051333145880101480",
                transaction_parties=["에프지코리아", "H&Q"],
                published_at=datetime(2026, 8, 21, 0, 5, tzinfo=UTC),
            ),
        )
        valid_item = _cluster(
            "valid",
            _classified(
                "브릭 인수 검토",
                url="https://www.thebell.co.kr/free/content/ArticleView.asp?key=202608131333145880101480",
                transaction_parties=["브릭", "인수후보"],
                published_at=datetime(2026, 8, 19, 0, 5, tzinfo=UTC),
            ),
        )
        ids = {id(stale_item): "event:deal:fiveguys", id(valid_item): "event:deal:brick"}
        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: ids[id(cluster)],
        ):
            result = run_pre_send_quality_gate(
                [stale_item, valid_item],
                selected_event_ids=["event:deal:fiveguys", "event:deal:brick"],
            )
        self.assertEqual(result.public_event_ids, [])
        reasons_by_event = {
            entry.event_id: entry.reason_codes
            for entry in result.review_entries
        }
        self.assertEqual(
            reasons_by_event["event:deal:fiveguys"],
            ["stale_dual_clock_conflict"],
        )
        self.assertEqual(
            reasons_by_event["event:deal:brick"],
            ["stale_republication_clock"],
        )

    def test_opaque_article_number_is_not_interpreted_as_a_date(self) -> None:
        self.assertIsNone(safe_article_url_date("https://example.com/article/20080508"))
        self.assertEqual(
            safe_article_url_date("https://example.com/2026/08/21/story"),
            datetime(2026, 8, 21).date(),
        )

    def test_pipeline_writes_review_queue_and_audit_counts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            briefing, outputs = run_pipeline(mode="sample", out_dir=directory)
            self.assertIn("review_queue", outputs)
            review = json.loads(Path(outputs["review_queue"]).read_text(encoding="utf-8"))
            audit = json.loads(Path(outputs["collection_audit"]).read_text(encoding="utf-8"))
        self.assertEqual(review["schema_version"], 1)
        self.assertEqual(review["counts"]["review"], len(briefing.quality_review))
        self.assertEqual(audit["counts"]["quality_review"], len(briefing.quality_review))

    def test_no_ledger_audit_counts_quality_public_cards_excluded_by_caps(self) -> None:
        clusters = [
            _cluster(
                f"audit-{index}",
                _classified(
                    f"한빛산업, 새봄테크{index} 인수 추진",
                    url=f"https://example.com/audit-{index}",
                    transaction_parties=["한빛산업", f"새봄테크{index}"],
                ),
            )
            for index in range(51)
        ]
        event_ids = [f"event:audit:{index}" for index in range(51)]
        event_id_by_cluster = {
            id(cluster): event_id
            for cluster, event_id in zip(clusters, event_ids)
        }
        public_event_ids = event_ids[:48]
        display_event_ids = public_event_ids[:40]
        review_entries = [
            QualityReviewEntry(
                event_id=event_id,
                title=cluster.representative.item.title,
                reason_codes=["test-review"],
                confidence="high",
            )
            for cluster, event_id in zip(clusters[48:], event_ids[48:])
        ]
        classified = [cluster.representative for cluster in clusters]
        raw_items = [item.item for item in classified]
        generated_at = datetime(2026, 8, 21, 0, 0, tzinfo=UTC)

        with patch(
            "newsclipper.pipeline.history_event_id",
            side_effect=lambda cluster: event_id_by_cluster[id(cluster)],
        ):
            audit = _build_collection_audit(
                mode="sample",
                since_hours=24,
                collection_started_at=generated_at,
                collection_cutoff_at=generated_at,
                generated_at=generated_at,
                raw_items=raw_items,
                recent_items=raw_items,
                classified_items=classified,
                relevant_items=classified,
                canonical_items=classified,
                preflight_diagnostics={},
                delivery_clusters=clusters,
                telegram_delivery_clusters=clusters,
                history_candidate_ids=None,
                display_event_ids=display_event_ids,
                quality_gate_result=QualityGateResult(
                    public_event_ids=public_event_ids,
                    review_entries=review_entries,
                ),
                event_model_v2_shadow={
                    "status": "ok",
                    "coverage_status": "complete",
                    "artifact_written": False,
                    "counts": {},
                },
                source_statuses={},
            )

        self.assertEqual(audit["counts"]["quality_gate_candidates"], 51)
        self.assertEqual(audit["counts"]["quality_gate_public"], 48)
        self.assertEqual(audit["counts"]["quality_review"], 3)
        self.assertEqual(audit["counts"]["delivery_selected"], 40)
        self.assertEqual(
            audit["counts"]["section_or_total_policy_excluded"],
            8,
        )
        self.assertEqual(
            audit["event_outcome_counts"]["section_or_total_policy_excluded"],
            8,
        )
        excluded_rows = [
            row
            for row in audit["events"]
            if row["outcome"] == "section_or_total_policy_excluded"
        ]
        self.assertEqual(len(excluded_rows), 8)
        self.assertEqual(
            {row["event_id"] for row in excluded_rows},
            set(public_event_ids[40:]),
        )
        self.assertNotIn(
            "telegram_eligible_no_history_filter",
            audit["event_outcome_counts"],
        )


if __name__ == "__main__":
    unittest.main()
