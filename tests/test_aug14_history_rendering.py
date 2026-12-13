from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tests.test_aug05_editorial_redesign import _add_independent_coverage

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    LEGACY_EVENT_IDS_BY_CURRENT_ID,
    evaluate_event_history,
    history_event_id,
    material_event_facts,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _transaction_amount,
    filter_telegram_delivery_clusters,
    render_telegram,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 14, 8, 10, tzinfo=KST)


def _item(
    title: str,
    *,
    index: int,
    snippet: str | None = None,
    origin: str = "naver_news",
    metadata: dict | None = None,
    event_type: str = "mna",
    deal_status: str = "process",
    stage: str = "진행 중 딜/매각설",
    geography: str = "domestic",
    story_role: str = "transaction",
    control_effect: str = "unknown",
    sector: str = "기타",
    tags: list[str] | None = None,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/aug14-history-{index}",
            source="OpenDART" if origin == "dart" else "example.com",
            published_at=AS_OF + timedelta(minutes=index),
            raw_snippet=title if snippet is None else snippet,
            origin=origin,
            metadata=dict(metadata or {}),
        ),
        stage=stage,
        sector=sector,
        confidence="높음",
        score=100 - index,
        summary=title,
        tags=list(tags or []),
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        geography=geography,
        story_role=story_role,
    )


def _briefing(clusters: list[IssueCluster], *, top_items=None) -> Briefing:
    items = [item for cluster in clusters for item in cluster.items]
    return Briefing(
        generated_at=AS_OF.astimezone(timezone.utc),
        items=items,
        top_items=list(top_items or []),
        delivery_clusters=clusters,
    )


class August14HistoryRenderingTest(unittest.TestCase):
    def test_delivery_comparison_only_discounts_related_names_from_supplement(self) -> None:
        from newsclipper import renderers

        row = _item("정동, 동해 경영권 인수 계약 체결", index=11)
        cluster = IssueCluster("sale", row, [row])
        display = {"title_override": None, "related_companies": ["아람투자"]}
        with patch.object(renderers, "_telegram_cluster_presentation_kwargs", return_value=display) as presentation:
            complete, for_followup = renderers._telegram_primary_fact_sets(cluster, row)
        self.assertEqual(presentation.call_count, 1)
        self.assertIn("status:contract", for_followup)
        self.assertEqual(complete - for_followup, {"party:아람투자"})
        self.assertIn("title_override", display)

    def test_current_preferred_bidder_overrides_historical_failure(self) -> None:
        misleading = _item(
            "'6전7기' KDB생명 새주인에 한투금융, 17조 장기자금 엔진 단다",
            index=1,
            snippet="과거 여섯 차례 매각이 무산됐다.",
            deal_status="failed",
            stage="딜 무산/후속",
            sector="금융/핀테크",
        )
        preferred = _item(
            "한국투자금융지주, KDB생명 인수 우선협상대상자 선정",
            index=2,
            sector="금융/핀테크",
        )
        cluster = IssueCluster("kdb", misleading, [misleading, preferred])

        facts = material_event_facts(cluster)
        rendered = render_telegram(_briefing([cluster], top_items=[misleading]))

        self.assertIn("status:preferred-bidder", facts)
        self.assertNotIn("status:failed", facts)
        self.assertIn(preferred.item.title, rendered)
        self.assertNotIn("무산·철회", rendered)
        self.assertNotIn("17조 원", rendered)

    def test_restarted_sale_drops_old_contract_and_renders_current_milestone(self) -> None:
        signed = _item(
            "알파, 베타 매각 본계약 체결",
            index=3,
            deal_status="signed",
            stage="확정 딜/공시",
        )
        failed = _item(
            "알파, 베타 매각 계약 취소 결정",
            index=4,
            deal_status="failed",
            stage="딜 무산/후속",
        )
        restarted = _item(
            "알파, 베타 재매각 우선협상대상자 선정",
            index=5,
            deal_status="process",
            stage="진행 중 딜/매각설",
        )
        cluster = IssueCluster("restart", restarted, [signed, failed, restarted])

        facts = material_event_facts(cluster)
        rendered = render_telegram(_briefing([cluster]))

        self.assertIn("status:process-restart", facts)
        self.assertIn("status:preferred-bidder", facts)
        self.assertNotIn("status:contract", facts)
        self.assertNotIn("status:failed", facts)
        self.assertIn(">알파, 베타 재매각 우선협상대상자 선정</b>", rendered)
        self.assertNotIn("\n- 우선협상대상자 선정", rendered)
        self.assertNotIn("\n- 계약 체결", rendered)

    def test_operating_metrics_never_become_deal_amounts(self) -> None:
        cases = (
            ("한투금융, KDB생명 인수···17조 자산 품는다", "mna"),
            ("2951억원 영업손실 아시아나, 화물 매각·환율 부담", "mna"),
            ("바로팜, 상장예심 승인…7조 거래 플랫폼으로", "ipo"),
            ("베이조스 인수 시나리오면 4명에 5,777억, 리버풀 초호화 영입", "mna"),
        )
        for index, (title, event_type) in enumerate(cases, 10):
            with self.subTest(title=title):
                item = _item(title, index=index, event_type=event_type)
                self.assertEqual(_transaction_amount(item), "")
                self.assertFalse(
                    any(
                        fact.startswith(("price:", "amount:"))
                        for fact in material_event_facts([item])
                    )
                )

        actual_price = _item(
            "에이치라인해운, SW해운에 석탄사업부 8,300억원에 매각",
            index=20,
        )
        self.assertEqual(_transaction_amount(actual_price), "8,300억 원")
        self.assertIn("price:8300억원", material_event_facts([actual_price]))

    def test_mixed_metric_and_deal_price_keeps_only_actual_consideration(self) -> None:
        item = _item(
            "누적 거래액 7조원 규모 플랫폼 A, B가 지분을 1000억원에 인수",
            index=21,
        )

        self.assertEqual(_transaction_amount(item), "1,000억 원")
        facts = material_event_facts([item])
        self.assertIn("price:1000억원", facts)
        self.assertNotIn("price:7조원", facts)

        kdb = _item(
            "한투금융, KDB생명 5000억원에 인수…17조 장기자금 엔진",
            index=22,
        )
        self.assertEqual(_transaction_amount(kdb), "5,000억 원")
        kdb_facts = material_event_facts([kdb])
        self.assertIn("price:5000억원", kdb_facts)
        self.assertNotIn("price:17조원", kdb_facts)

        leading_metric = _item(
            "한투금융, 17조 자산 KDB생명 5000억원에 인수",
            index=23,
        )
        self.assertEqual(_transaction_amount(leading_metric), "5,000억 원")
        self.assertEqual(
            {fact for fact in material_event_facts([leading_metric]) if fact.startswith("price:")},
            {"price:5000억원"},
        )

    def test_internal_control_review_text_is_never_public(self) -> None:
        item = _item(
            "B.Grimm, 유니슨 지분 투자…풍력사업 협력 강화",
            index=30,
            event_type="minority_equity",
            deal_status="announced",
            stage="전략적 투자",
            control_effect="unknown",
        )
        rendered = render_telegram(
            _briefing([IssueCluster("minority", item, [item])])
        )
        self.assertNotIn("지배력 확인 필요", rendered)

    def test_unresolved_transaction_is_retained_beside_korea_linked_deal(self) -> None:
        false_crossborder = _item(
            "글로벌 투자자, 명문 구단 인수",
            index=40,
            geography="cross_border",
            metadata={
                "company_candidates_by_source": {"title": ["글로벌 투자자", "영국 구단"]},
                "transaction_party_roles": {
                    "buyer": ["Global Investor"],
                    "target": ["English Club"],
                },
            },
        )
        real_crossborder = _item(
            "한화, 오스탈USA 인수 추진",
            index=41,
            geography="outbound",
            metadata={
                "company_candidates_by_source": {"title": ["한화", "오스탈USA"]},
                "transaction_party_roles": {
                    "buyer": ["한화"],
                    "target": ["오스탈USA"],
                },
            },
        )
        clusters = [
            IssueCluster("false", false_crossborder, [false_crossborder]),
            IssueCluster("real", real_crossborder, [real_crossborder]),
        ]

        retained = filter_telegram_delivery_clusters(clusters)
        rendered = render_telegram(_briefing(clusters))

        self.assertEqual(retained, clusters)
        # A named foreign place with no Korean party or context applies the
        # overseas threshold even while the deal's country is unresolved.
        overseas = copy.deepcopy(false_crossborder)
        overseas.item.title = overseas.item.raw_snippet = "글로벌 투자자, 영국 구단 인수"
        self.assertEqual(filter_telegram_delivery_clusters([IssueCluster("foreign", overseas, [overseas])]), [])
        self.assertIn("[한국 연계 M&amp;A]", rendered)
        self.assertNotIn("[한국 연계 크로스보더]", rendered)
        self.assertIn("오스탈USA", rendered)
        self.assertIn("명문 구단", rendered)

    def test_procedural_and_counterparty_free_filings_are_suppressed(self) -> None:
        effectiveness = _item(
            "알에프텍 - 효력발생안내(2026.8.4. 제출 증권신고서(합병))",
            index=50,
            origin="dart",
            metadata={"corp_code": "00309831", "transaction_parties": ["알에프텍"]},
            event_type="review",
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        issuer_only = _item(
            "아하 - 주요사항보고서(회사합병결정)",
            index=51,
            origin="dart",
            metadata={"corp_code": "00677334", "transaction_parties": ["아하"]},
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        concrete = _item(
            "한빛산업 - 주요사항보고서(회사합병결정)",
            index=52,
            origin="dart",
            metadata={
                "corp_code": "00123456",
                "transaction_parties": ["한빛산업", "한빛테크"],
                "transaction_party_roles": {
                    "surviving_company": ["한빛산업"],
                    "dissolving_company": ["한빛테크"],
                },
            },
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        clusters = [
            IssueCluster("effective", effectiveness, [effectiveness]),
            IssueCluster("issuer", issuer_only, [issuer_only]),
            IssueCluster("concrete", concrete, [concrete]),
        ]

        retained = filter_telegram_delivery_clusters(clusters)
        rendered = render_telegram(_briefing(clusters))

        self.assertEqual(retained, [clusters[2]])
        self.assertNotIn("효력발생안내", rendered)
        self.assertNotIn("아하 -", rendered)
        self.assertIn("한빛산업", rendered)

    def test_procedural_filing_does_not_hide_material_member_in_same_cluster(self) -> None:
        procedural = _item(
            "한빛산업 - 효력발생안내(증권신고서(합병))",
            index=53,
            origin="dart",
            metadata={"corp_code": "00123456", "transaction_parties": ["한빛산업"]},
            event_type="review",
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        material = _item(
            "한빛산업 - 주요사항보고서(회사합병결정)",
            index=54,
            origin="dart",
            metadata={
                "corp_code": "00123456",
                "transaction_parties": ["한빛산업", "한빛테크"],
                "transaction_party_roles": {
                    "surviving_company": ["한빛산업"],
                    "dissolving_company": ["한빛테크"],
                },
                "transaction_material_fields": {"conditions": "거래조건 변경"},
            },
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        cluster = IssueCluster("mixed", material, [procedural, material])

        retained = filter_telegram_delivery_clusters([cluster])
        rendered = render_telegram(_briefing([cluster]))

        self.assertEqual(retained, [cluster])
        self.assertIn("한빛산업", rendered)

    def test_legacy_top_items_do_not_create_duplicate_overview(self) -> None:
        commentary = _item(
            "보험업계 M&A 판 커졌다…자본 싸움 전망",
            index=60,
        )
        concrete = _item(
            "대구백화점, 경영권 매각 일정 2주 연기",
            index=61,
        )
        clusters = [
            IssueCluster("commentary", commentary, [commentary]),
            IssueCluster("concrete", concrete, [concrete]),
        ]
        rendered = render_telegram(
            _briefing(clusters, top_items=[commentary, concrete])
        )
        core = rendered.split("<b>[국내 M&amp;A]</b>", 1)[0]
        self.assertNotIn("보험업계", core)
        self.assertNotIn("대구백화점", core)
        self.assertNotIn("오늘의 하이라이트", rendered)
        self.assertEqual(rendered.count(concrete.item.title), 1)

    def test_public_labels_distinguish_talks_and_pending_sports_approval(self) -> None:
        anthropic = _item(
            "앤트로픽, AI 스타트업 데카르트 8.5조원 인수 추진",
            index=70,
            geography="foreign",
        )
        talks = _item(
            "앤트로픽, 데카르트 8.5조원 인수 협상",
            index=71,
            geography="foreign",
        )
        lakers = _item(
            "LA 레이커스, 트럼프 사위 일가에 17.7조원 인수…NBA 이사회 승인 대기",
            index=72,
            geography="foreign",
            deal_status="announced",
            stage="확정 딜/공시",
        )
        clusters = [
            _add_independent_coverage(IssueCluster("anthropic", anthropic, [anthropic, talks])),
            _add_independent_coverage(IssueCluster("lakers", lakers, [lakers])),
        ]

        rendered = render_telegram(_briefing(clusters))

        self.assertIn(talks.item.title, rendered)
        self.assertIn(lakers.item.title, rendered)

    def test_sports_pending_label_cannot_override_terminal_outcome(self) -> None:
        pending = _item(
            "LA 레이커스 17.7조원 인수 합의…NBA 이사회 승인 대기",
            index=73,
            geography="foreign",
            deal_status="announced",
            stage="확정 딜/공시",
        )
        outcomes = (
            (
                "LA 레이커스 인수 완료",
                "completed",
                "확정 딜/공시",
                "\n- 거래 종결",
            ),
            (
                "LA 레이커스 인수 무산",
                "failed",
                "딜 무산/후속",
                "\n- 무산·철회",
            ),
        )
        for index, (title, status, stage, expected) in enumerate(outcomes, 74):
            with self.subTest(title=title):
                latest = _item(
                    title,
                    index=index,
                    geography="foreign",
                    deal_status=status,
                    stage=stage,
                )
                cluster = _add_independent_coverage(IssueCluster("lakers-outcome", pending, [pending, latest]))
                rendered = render_telegram(_briefing([cluster]))
                self.assertIn("status:completed" if status == "completed" else "status:failed", material_event_facts(cluster))
                self.assertIn(f">{title}</b>", rendered)
                self.assertNotIn("\n- 인수 합의·승인 대기", rendered)

    def test_failed_negotiation_history_cannot_relabel_latest_decision(self) -> None:
        queries = load_queries()
        items = [
            classify_item(
                NewsItem(
                    title=title,
                    url=f"https://example.com/kdb-confirmed-{index}",
                    source="example.com",
                    published_at=AS_OF + timedelta(minutes=index),
                    raw_snippet=title,
                    origin="naver_news",
                ),
                queries,
            )
            for index, title in enumerate(
                (
                    "KDB생명 인수 협상 결렬…무산",
                    "KDB생명 인수 결정",
                ),
                80,
            )
        ]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        rendered = render_telegram(_briefing(clusters))
        self.assertIn(">KDB생명 인수 결정</b>", rendered)
        self.assertNotIn("\n- 인수 협상", rendered)
        self.assertNotIn("\n- 무산·철회", rendered)

    def test_graphy_legacy_delivery_is_inherited_without_resend(self) -> None:
        self.assertIn(
            "event:funding:그래프:round:series-a",
            LEGACY_EVENT_IDS_BY_CURRENT_ID[
                "event:funding:그래파이:round:series-a"
            ],
        )
        queries = load_queries()
        items = [
            classify_item(
                NewsItem(
                    title=title,
                    url=f"https://example.com/graphy-{index}",
                    source="example.com",
                    published_at=AS_OF,
                    raw_snippet="그래파이가 170억원 시리즈 A 투자를 유치했다.",
                    origin="naver_news",
                ),
                queries,
            )
            for index, title in enumerate(
                (
                    "그래파이, 170억원 시리즈 A 투자 유치",
                    "그래프·벡터·관계형 DB 한 엔진에…그래파이, 170억원 시리즈A",
                ),
                1,
            )
        ]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        current_id = history_event_id(clusters[0])
        self.assertEqual(current_id, "event:funding:그래파이:round:series-a")

        timestamp = (AS_OF - timedelta(hours=1)).isoformat()
        ledger = {
            "version": 1,
            "events": {
                current_id: {
                    "facts": ["amount:krw:170억", "round:series-a"],
                    "observed_facts": ["amount:krw:170억", "round:series-a"],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                },
                "event:funding:그래프:round:series-a": {
                    "facts": ["amount:krw:170억", "round:series-a"],
                    "observed_facts": ["amount:krw:170억", "round:series-a"],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                },
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                items,
                path,
                as_of=AS_OF + timedelta(days=1),
                clusters=clusters,
            )

        self.assertEqual(statuses[current_id], "unchanged")
        self.assertEqual(display, [])

    def test_anthropic_legacy_deliveries_are_inherited_without_resend(self) -> None:
        current_id = "event:alias:앤트로픽데카르트|acquisition"
        self.assertEqual(
            set(LEGACY_EVENT_IDS_BY_CURRENT_ID[current_id]),
            {
                "event:article:592ab98fff1509ee5145649f",
                "event:ownership-transfer:가치로",
            },
        )
        queries = load_queries()
        items = [
            classify_item(
                NewsItem(
                    title=title,
                    url=f"https://example.com/anthropic-{index}",
                    source="example.com",
                    published_at=AS_OF,
                    raw_snippet=title,
                    origin="naver_news",
                ),
                queries,
            )
            for index, title in enumerate(
                (
                    "앤트로픽, AI 스타트업 '데카르트 AI' 8.5조에 인수 추진",
                    "앤트로픽, 데카르트 8.5조원 인수 협상",
                ),
                1,
            )
        ]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), current_id)

        timestamp = (AS_OF - timedelta(days=1)).isoformat()
        ledger = {
            "version": 1,
            "events": {
                "event:article:592ab98fff1509ee5145649f": {
                    "facts": ["price:8.5조원", "stage:ongoing"],
                    "observed_facts": ["price:8.5조원", "stage:ongoing"],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                },
                "event:ownership-transfer:가치로": {
                    "facts": ["party:데카르트", "price:9.9조원", "stage:ongoing"],
                    "observed_facts": [
                        "party:데카르트",
                        "price:9.9조원",
                        "stage:ongoing",
                    ],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                },
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                items,
                path,
                as_of=AS_OF + timedelta(days=1),
                clusters=clusters,
            )

        self.assertEqual(statuses[current_id], "unchanged")
        self.assertEqual(display, [])


if __name__ == "__main__":
    unittest.main()
