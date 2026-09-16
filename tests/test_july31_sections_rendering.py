from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import (
    IssueCluster,
    cluster_items,
    entity_identity_context,
    issue_debug,
)
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.preflight import coalesce_history_event_clusters
from newsclipper.renderers import (
    _telegram_cluster_lines,
    render_json,
    render_telegram,
    select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_IPO,
    EVENT_MNA,
    EVENT_STARTUP_FUNDING,
    GEO_DOMESTIC,
    ROLE_POLICY,
    ROLE_REGULATORY,
    ROLE_TRANSACTION,
)


def _classified(
    title: str,
    *,
    index: int,
    event_type: str,
    stage: str,
    raw_snippet: str = "",
    story_role: str = ROLE_TRANSACTION,
    companies: list[str] | None = None,
    deal_status: str = "process",
    origin: str = "naver_news",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/july31/sections/{index}",
            source="example.com",
            published_at=datetime(2026, 7, 31, index % 23, tzinfo=timezone.utc),
            raw_snippet=raw_snippet,
            origin=origin,
            metadata={"companies": companies or [f"회사{index}"]},
        ),
        stage=stage,
        sector="기타",
        confidence="높음",
        score=80,
        summary=title,
        event_type=event_type,
        deal_status=deal_status,
        control_effect=(
            "control_transfer"
            if event_type == EVENT_MNA
            else "unknown"
        ),
        geography=GEO_DOMESTIC,
        story_role=story_role,
    )


class July31SectionsRenderingTest(unittest.TestCase):
    def test_spac_cancellation_filing_outranks_merger_correction(self) -> None:
        correction = _classified(
            "교보15호스팩 - [기재정정]주요사항보고서(회사합병결정)",
            index=70,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["교보15호스팩"],
            deal_status="announced",
            origin="dart",
        )
        cancellation = _classified(
            "교보15호스팩 - 기업인수목적회사관련합병취소ㆍ부인사실발생",
            index=71,
            event_type=EVENT_MNA,
            stage="딜 무산/후속",
            companies=["교보15호스팩"],
            deal_status="failed",
            origin="dart",
        )

        clusters = cluster_items([correction, cancellation])

        self.assertEqual(len(clusters), 1)
        self.assertIs(clusters[0].representative, cancellation)
        facts = material_event_facts(clusters[0])
        self.assertIn("status:failed", facts)
        self.assertIn("filing:deal-cancellation", facts)

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[correction, cancellation],
                top_items=[],
                delivery_clusters=clusters,
            )
        )
        self.assertIn(
            '교보15호스팩 - 기업인수목적회사관련합병취소ㆍ부인사실발생',
            text,
        )
        self.assertNotIn('- 무산·철회', text)
        self.assertIn("공시: 합병 결정", text)

    def test_public_sale_is_not_rehabilitation_sale_without_court_context(self) -> None:
        item = _classified(
            "롯데손해보험, 단독협상 결렬 뒤 공개매각 전환",
            index=1,
            event_type=EVENT_MNA,
            stage="진행 중 딜/매각설",
            companies=["롯데손해보험"],
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn('공개매각 전환', text)
        self.assertNotIn('- 공개매각 전환', text)
        self.assertNotIn('- 회생매각', text)

    def test_trusted_snippet_court_context_marks_rehabilitation_sale(
        self,
    ) -> None:
        item = _classified(
            "아이앤나, 공개매각 절차 개시",
            index=2,
            event_type=EVENT_MNA,
            stage="진행 중 딜/매각설",
            raw_snippet=(
                "아이앤나 회생계획에 따라 법원이 공개매각 절차를 주도한다."
            ),
            companies=["아이앤나"],
        )
        item.item.metadata["company_candidates_by_source"] = {
            "title": ["아이앤나"],
            "structured": [],
            "snippet": ["아이앤나"],
        }

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn(item.item.title, text)
        self.assertNotIn('- 회생매각', text)

    def test_internal_merger_uses_reorganization_label(self) -> None:
        item = _classified(
            "신한자산신탁, 100% 자회사 신한리츠운용 흡수합병",
            index=5,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["신한자산신탁", "신한리츠운용"],
            deal_status="announced",
        )
        item.control_effect = "internal_reorganization"

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn(item.item.title, text)
        self.assertNotIn('- 그룹 내부 합병', text)
        self.assertNotIn("경영권 이전", text)

    def test_internal_integration_uses_reorganization_label(self) -> None:
        item = _classified(
            "신한금융, 부동산 계열사 통합 결정",
            index=6,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["신한금융"],
            deal_status="announced",
        )
        item.control_effect = "internal_reorganization"

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn(item.item.title, text)
        self.assertNotIn('- 그룹 내부 재편', text)

    def test_news_source_and_other_sector_are_omitted_but_link_remains(self) -> None:
        item = _classified(
            "가비아 공개매수 추진",
            index=7,
            event_type=EVENT_MNA,
            stage="진행 중 딜/매각설",
            companies=["가비아"],
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertNotIn("언론 보도", text)
        self.assertNotIn("기타", text)
        self.assertIn('<a href="https://example.com/july31/sections/7">원문 열기 ↗</a>', text)

    def test_single_dart_correction_names_the_changed_field(self) -> None:
        item = _classified(
            "한빛산업 - [기재정정]주요사항보고서(회사합병결정)",
            index=8,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["한빛산업"],
            deal_status="announced",
            origin="dart",
        )
        cluster = IssueCluster(
            key="dart-correction",
            representative=item,
            items=[item],
        )

        text = "\n".join(
            _telegram_cluster_lines(
                cluster,
                idx=1,
                include_stage=True,
                history_status="updated",
                material_fact_delta={
                    "deal-field:merger-ratio:1234567890abcdef",
                    "deal-field:effective-date:fedcba0987654321",
                },
            )
        )

        self.assertIn(item.item.title, text)
        self.assertNotIn('합병비율 변경', text)
        self.assertNotIn("변경:", text)
        self.assertNotIn("[업데이트·정정 공시]", text)

    def test_funding_label_ignores_background_ipo_and_preserves_pre_rounds(self) -> None:
        funding = _classified(
            "씨이케이, 105억원 투자 유치",
            index=2,
            event_type=EVENT_STARTUP_FUNDING,
            stage="VC/스타트업 투자",
            raw_snippet="향후 IPO를 추진할 계획이다",
            companies=["씨이케이"],
        )
        pre_a = _classified(
            "다시물결, 프리시리즈A 투자 유치",
            index=3,
            event_type=EVENT_STARTUP_FUNDING,
            stage="VC/스타트업 투자",
            companies=["다시물결"],
        )
        pre_b = _classified(
            "메디큐스타, 프리 시리즈B 투자 유치",
            index=4,
            event_type=EVENT_STARTUP_FUNDING,
            stage="VC/스타트업 투자",
            companies=["메디큐스타"],
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[funding, pre_a, pre_b],
                top_items=[],
            )
        )

        self.assertIn('씨이케이', text)
        self.assertIn('다시물결', text)
        self.assertIn('프리시리즈A 투자 유치', text)
        self.assertIn('메디큐스타', text)
        self.assertIn('프리 시리즈B 투자 유치', text)
        self.assertNotIn("[IPO] 씨이케이", text)

    def test_live_history_keeps_all_section_candidates_and_json_matches_telegram(self) -> None:
        items = [
            _classified(
                f"기업{index}, 최대주주 지분 변경 결정",
                index=10 + index,
                event_type=EVENT_GOVERNANCE,
                stage="지배구조/승계",
                story_role=ROLE_POLICY,
                companies=[f"기업{index}"],
            )
            for index in range(7)
        ]
        clusters = [
            IssueCluster(
                key=f"governance-{index}",
                representative=item,
                items=[item],
            )
            for index, item in enumerate(items)
        ]
        candidate_ids = [history_event_id(cluster) for cluster in clusters]

        selected_ids = select_telegram_delivery_event_ids(
            clusters,
            display_event_ids=candidate_ids,
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
            items=items,
            top_items=[],
            delivery_clusters=clusters,
            display_event_ids=selected_ids,
            event_statuses={
                event_id: "new" for event_id in candidate_ids
            },
        )
        payload = json.loads(render_json(briefing))
        text = render_telegram(briefing)

        self.assertEqual(len(selected_ids), 7)
        self.assertTrue(set(selected_ids).issubset(candidate_ids))
        self.assertEqual(payload["delivery_card_count"], 7)
        self.assertEqual(
            {
                card["event_id"]
                for card in payload["delivery_cards"]
            },
            set(selected_ids),
        )
        self.assertEqual(sum(text.count(item.item.title) for item in items), 7)

    def test_unrelated_short_dart_name_cannot_mutate_delivery_event_id(
        self,
    ) -> None:
        filing = _classified(
            "SK디앤디 - [기재정정]타법인주식및출자증권취득결정",
            index=90,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["SK디앤디"],
            origin="dart",
        )
        unrelated = _classified(
            "SK - 주요사항보고서",
            index=91,
            event_type=EVENT_GOVERNANCE,
            stage="지배구조/승계",
            companies=["SK"],
            story_role=ROLE_POLICY,
            origin="dart",
        )
        unrelated.item.metadata["entity_refs"] = [
            {
                "entity_id": "dart:00181712",
                "name": "SK",
                "kind": "company",
                "role": "issuer",
            }
        ]
        discovery = _classified(
            "SK디스커버리 - [기재정정]타법인주식및출자증권처분결정",
            index=92,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=[
                "SK디스커버리",
                "에스케이이터닉스㈜ (SK eternix Co., Ltd.)",
            ],
            origin="dart",
        )
        discovery.item.metadata.update(
            {
                "entity_refs": [
                    {
                        "entity_id": "dart:00131832",
                        "name": "SK디스커버리",
                        "kind": "company",
                        "role": "issuer",
                    }
                ],
                "transaction_parties": [
                    "SK디스커버리",
                    "에스케이이터닉스㈜ (SK eternix Co., Ltd.)",
                ],
                "transaction_party_roles": {
                    "target": [
                        "에스케이이터닉스㈜ (SK eternix Co., Ltd.)",
                    ]
                },
            }
        )
        siltron_news = _classified(
            "SK, 두산과 SK실트론 2조3천억 규모 지분매각 계약 체결",
            index=93,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["SK", "두산", "SK실트론"],
            deal_status="signed",
        )
        cluster = IssueCluster(
            key="sk-dnd-filing",
            representative=filing,
            items=[filing],
        )
        event_id = history_event_id(cluster)

        with entity_identity_context([filing, unrelated, discovery]):
            self.assertEqual(history_event_id(cluster), event_id)
            self.assertEqual(
                issue_debug(filing)["canonical_entities"],
                ["sk디앤디"],
            )
            self.assertIn("sk", issue_debug(unrelated)["canonical_entities"])
            self.assertNotIn(
                "sk",
                issue_debug(discovery)["canonical_entities"],
            )

        self.assertEqual(len(cluster_items([unrelated, discovery])), 2)
        mixed_clusters = cluster_items([unrelated, discovery, siltron_news])
        discovery_cluster = next(
            candidate
            for candidate in mixed_clusters
            if discovery in candidate.items
        )
        self.assertNotIn(siltron_news, discovery_cluster.items)

        briefing = Briefing(
            generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
            items=[filing, unrelated, discovery],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            # This regression is about entity-context stability, not the
            # low-value correction gate.  Give the synthetic correction the
            # reader-visible delta that a live retained correction requires.
            event_fact_deltas={
                event_id: ["deal-field:transaction-amount:fixture"]
            },
        )
        payload = json.loads(render_json(briefing))

        self.assertEqual(payload["eligible_event_ids"], [event_id])
        self.assertEqual(
            [card["event_id"] for card in payload["delivery_cards"]],
            [event_id],
        )

    def test_multi_issuer_ipo_result_merges_standalone_issuer_article(self) -> None:
        roundup = _classified(
            "멜콘·래블업·엠비디, 코스닥 상장 예비심사 통과",
            index=30,
            event_type=EVENT_IPO,
            stage="VC/스타트업 투자",
            companies=["멜콘", "래블업", "엠비디"],
        )
        standalone = _classified(
            "래블업, 코스닥 상장 예비심사 통과",
            index=31,
            event_type=EVENT_IPO,
            stage="VC/스타트업 투자",
            companies=["래블업"],
        )

        clusters = cluster_items([roundup, standalone])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)

    def test_hanwha_succession_articles_form_one_theme_cluster(self) -> None:
        items = [
            _classified(
                "김동관 한화 후계자 공고화…지분 확대에 수석부회장 승진",
                index=40,
                event_type=EVENT_GOVERNANCE,
                stage="지배구조/승계",
                story_role=ROLE_POLICY,
                companies=["한화그룹"],
            ),
            _classified(
                "한화그룹, 3형제 분업체제 굳히기…승계 가속",
                index=41,
                event_type=EVENT_GOVERNANCE,
                stage="지배구조/승계",
                story_role=ROLE_POLICY,
                companies=["한화그룹"],
            ),
            _classified(
                "[김동선 독립경영②] 한화그룹 25년 전부터 승계 플랜 추진",
                index=42,
                event_type=EVENT_GOVERNANCE,
                stage="지배구조/승계",
                story_role=ROLE_POLICY,
                companies=["한화그룹"],
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 3)

    def test_review_status_does_not_inherit_old_preferred_bidder_label(
        self,
    ) -> None:
        item = _classified(
            "'5조' SK실트론 매각 혹은 철회?…오늘 이사회서 윤곽 나오나",
            index=50,
            event_type=EVENT_MNA,
            stage="진행 중 딜/매각설",
            raw_snippet="과거 한앤컴퍼니가 우선협상대상자로 선정됐다.",
            companies=["SK실트론"],
            deal_status="review",
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[item],
            )
        )

        self.assertIn(item.item.title, text)
        self.assertNotIn('- 매각 검토', text)
        self.assertNotIn('- 우선협상', text)
        self.assertNotIn('- 무산·철회', text)

    def test_acquisition_strategy_update_uses_process_label(self) -> None:
        item = _classified(
            "에스디바이오, 아스타 인수 전략 유지…사업 시너지 기대",
            index=51,
            event_type=EVENT_MNA,
            stage="진행 중 딜/매각설",
            companies=["에스디바이오", "아스타"],
            deal_status="announced",
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn(item.item.title, text)
        self.assertNotIn('- 인수 추진', text)

    def test_generic_share_gift_does_not_overstate_succession(self) -> None:
        item = _classified(
            "오브젠, 주식 증여로 책임경영 강화…본격 성장체제 전환",
            index=52,
            event_type=EVENT_GOVERNANCE,
            stage="지배구조/승계",
            story_role=ROLE_POLICY,
            companies=["오브젠"],
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn('주식 증여', text)
        self.assertNotIn('- 지분 변동', text)
        self.assertNotIn('- 승계', text)

    def test_family_share_gift_keeps_succession_label(self) -> None:
        item = _classified(
            "창업주, 장남에게 지분 증여…승계 공식화",
            index=53,
            event_type=EVENT_GOVERNANCE,
            stage="지배구조/승계",
            story_role=ROLE_POLICY,
            companies=["가상기업"],
        )

        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertIn('승계 공식화', text)
        self.assertNotIn('- 승계', text)

    def test_latest_restart_or_completion_outranks_prior_cancellation(self) -> None:
        failed = _classified(
            "가비아 주식 공개매수 계약 취소",
            index=54,
            event_type=EVENT_MNA,
            stage="딜 무산/후속",
            companies=["가비아", "새움PE"],
            deal_status="failed",
        )
        failed.item.published_at = datetime(
            2026, 7, 30, 3, tzinfo=timezone.utc
        )

        later_items = [
            (
                "가비아 주식 공개매수 인수 재추진",
                "process",
                "- 공개매수",
            ),
            (
                "가비아 주식 공개매수 인수 완료",
                "completed",
                "- 거래 종결",
            ),
        ]
        for offset, (title, deal_status, expected_label) in enumerate(
            later_items,
            1,
        ):
            current = _classified(
                title,
                index=54 + offset,
                event_type=EVENT_MNA,
                stage=(
                    "확정 딜/공시"
                    if deal_status == "completed"
                    else "진행 중 딜/매각설"
                ),
                companies=["가비아", "새움PE"],
                deal_status=deal_status,
            )
            current.item.published_at = datetime(
                2026, 7, 31, 3 + offset, tzinfo=timezone.utc
            )

            clusters = cluster_items([failed, current])
            with self.subTest(title=title):
                self.assertEqual(len(clusters), 1)
                self.assertIs(clusters[0].representative, current)
                text = render_telegram(
                    Briefing(
                        generated_at=datetime(
                            2026, 7, 31, tzinfo=timezone.utc
                        ),
                        items=[failed, current],
                        top_items=[],
                        delivery_clusters=clusters,
                    )
                )
                self.assertIn(title, text)
                self.assertNotIn(expected_label, text)
                self.assertNotIn(
                    '- 무산·철회',
                    text,
                )

    def test_history_coalesce_and_delivery_keep_latest_lifecycle(self) -> None:
        failed = _classified(
            "가비아 주식 공개매수 인수계약 취소",
            index=59,
            event_type=EVENT_MNA,
            stage="딜 무산/후속",
            companies=["가비아", "새움PE"],
            deal_status="failed",
        )
        failed.item.published_at = datetime(
            2026, 7, 30, 3, tzinfo=timezone.utc
        )
        completed = _classified(
            "가비아 주식 공개매수 인수 완료",
            index=60,
            event_type=EVENT_MNA,
            stage="확정 딜/공시",
            companies=["가비아", "새움PE"],
            deal_status="completed",
        )
        completed.item.published_at = datetime(
            2026, 7, 31, 3, tzinfo=timezone.utc
        )
        clusters = [
            IssueCluster(key="failed", representative=failed, items=[failed]),
            IssueCluster(
                key="completed",
                representative=completed,
                items=[completed],
            ),
        ]

        coalesced = coalesce_history_event_clusters(clusters)

        self.assertEqual(len(coalesced), 1)
        self.assertIs(coalesced[0].representative, completed)
        event_id = history_event_id(coalesced[0])
        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[failed, completed],
                top_items=[],
                delivery_clusters=coalesced,
                display_event_ids=[event_id],
                event_statuses={event_id: "updated"},
                event_facts={
                    event_id: sorted(material_event_facts(coalesced[0]))
                },
                event_fact_deltas={event_id: ["status:completed"]},
            )
        )

        self.assertIn(
            '가비아 주식 공개매수 인수 완료',
            text,
        )
        self.assertIn('인수 완료', text)
        self.assertNotIn('- 거래 종결', text)
        self.assertNotIn(
            '- 무산·철회',
            text,
        )

    def test_short_form_combination_approval_is_not_labeled_as_review(
        self,
    ) -> None:
        approved = _classified(
            "공정위, 코레일·SR 결합 승인",
            index=57,
            event_type=EVENT_MNA,
            stage="공정위/규제",
            story_role=ROLE_REGULATORY,
            companies=["코레일", "SR"],
            deal_status="regulatory_review",
        )
        requested = _classified(
            "코레일·SR 결합 승인 신청",
            index=58,
            event_type=EVENT_MNA,
            stage="공정위/규제",
            story_role=ROLE_REGULATORY,
            companies=["코레일", "SR"],
            deal_status="regulatory_review",
        )

        approved_text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[approved],
                top_items=[],
            )
        )
        requested_text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
                items=[requested],
                top_items=[],
            )
        )

        self.assertIn('결합 승인', approved_text)
        self.assertNotIn('- 기업결합 승인', approved_text)
        self.assertIn('결합 승인 신청', requested_text)
        self.assertNotIn('- 기업결합 심사', requested_text)
        self.assertNotIn('- 기업결합 승인', requested_text)


if __name__ == "__main__":
    unittest.main()
