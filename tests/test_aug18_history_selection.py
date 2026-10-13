from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import (
    LEGACY_EVENT_IDS_BY_CURRENT_ID,
    evaluate_event_history,
    history_event_id,
    material_event_facts,
    price_facts_are_currency_equivalent,
)
from newsclipper.issues import IssueCluster, cluster_items, issue_key
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _transaction_amount,
    _transaction_status_label,
    filter_telegram_delivery_clusters,
    render_telegram,
    select_telegram_delivery_event_ids,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 18, 8, 10, tzinfo=KST)


def _classified(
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
    tags: list[str] | None = None,
    source: str | None = None,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/aug18-history-{index}",
            source=source or ("OpenDART" if origin == "dart" else "example.com"),
            published_at=AS_OF + timedelta(minutes=index),
            raw_snippet=title if snippet is None else snippet,
            origin=origin,
            metadata=dict(metadata or {}),
        ),
        stage=stage,
        sector="금융/핀테크",
        confidence="높음",
        score=100 - index,
        summary=title,
        tags=list(tags or []),
        event_type=event_type,
        deal_status=deal_status,
        control_effect="control_transfer" if event_type == "mna" else "unknown",
        geography=geography,
        story_role=story_role,
    )


def _briefing(
    clusters: list[IssueCluster],
    *,
    top_items: list[ClassifiedItem] | None = None,
) -> Briefing:
    return Briefing(
        generated_at=AS_OF.astimezone(timezone.utc),
        items=[item for cluster in clusters for item in cluster.items],
        top_items=list(top_items or []),
        delivery_clusters=clusters,
    )


class August18HistorySelectionTest(unittest.TestCase):
    def test_kdb_explicit_buyer_target_uses_alias_and_inherits_split_id(self) -> None:
        item = _classified(
            "“한투가 KDB생명 찜, 우리는 어쩌나”…카디프생명·롯데손보 매각 빨라지나",
            index=1,
            metadata={
                "companies": ["한국투자금융지주", "KDB생명", "롯데손보"],
                "transaction_parties": ["한국투자금융지주", "KDB생명"],
                "transaction_party_roles": {
                    "buyer": ["한국투자금융지주"],
                    "target": ["KDB생명"],
                },
            },
            tags=["우선협상대상자 선정"],
        )
        cluster = cluster_items([item])[0]
        current_id = history_event_id(cluster)

        self.assertEqual(issue_key(item), "alias:kdb생명|acquisition")
        self.assertEqual(current_id, "event:alias:kdb생명|acquisition")
        legacy_id = "event:deal:kdb생명|한국투자금융지주|acquisition"
        self.assertIn(legacy_id, LEGACY_EVENT_IDS_BY_CURRENT_ID[current_id])

        timestamp = (AS_OF - timedelta(days=1)).isoformat()
        ledger = {
            "version": 1,
            "events": {
                legacy_id: {
                    "facts": ["stage:ongoing", "status:preferred-bidder"],
                    "observed_facts": ["stage:ongoing", "status:preferred-bidder"],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                }
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                [item],
                path,
                as_of=AS_OF,
                clusters=[cluster],
            )

        self.assertEqual(statuses[current_id], "unchanged")
        self.assertEqual(display, [])

    def test_roundup_cannot_write_kdb_preferred_bidder_fact_to_lotte(self) -> None:
        roundup = _classified(
            "신한·한투, 롯데손보 인수전…예별손보·KDB생명도 주인찾기",
            index=2,
            snippet="한국투자금융지주는 KDB생명 우선협상대상자로 선정됐다.",
            metadata={"companies": ["롯데손보", "KDB생명", "한국투자금융지주"]},
            tags=["우선협상대상자 선정"],
            story_role="roundup",
        )
        cluster = cluster_items([roundup])[0]

        self.assertEqual(issue_key(roundup), "alias:롯데손보매각|acquisition")
        self.assertNotIn("status:preferred-bidder", material_event_facts(cluster))

    def test_theme_only_governance_articles_are_blocked(self) -> None:
        succession_theme = _classified(
            '"후계자 없어 폐업 고려"…中企 사업승계, 제3자 길 넓힌다',
            index=3,
            event_type="governance",
            story_role="analysis",
        )
        history = _classified(
            "[지배구조 톺아보기] 삼성→테스코→MBK... 홈플러스의 29년",
            index=4,
            event_type="governance",
            story_role="analysis",
        )
        named_action = _classified(
            "LX 구본준, 38세 장남에 지분 7.85% 증여",
            index=5,
            event_type="governance",
            story_role="status_update",
        )
        law = _classified(
            "상법 개정안, 국회 본회의 통과",
            index=6,
            event_type="governance",
            story_role="regulatory",
        )
        clusters = [
            IssueCluster("succession-theme", succession_theme, [succession_theme]),
            IssueCluster("history", history, [history]),
            IssueCluster("named-action", named_action, [named_action]),
            IssueCluster("law", law, [law]),
        ]

        retained = filter_telegram_delivery_clusters(clusters)

        self.assertEqual(
            {cluster.key for cluster in retained},
            {"named-action", "law"},
        )

    def test_dart_schema_labels_never_become_parties_or_facts(self) -> None:
        document = """
        <table>
          <tr><td>양수인</td><td>회사명</td><td>생년월일또는법인등록번호등</td></tr>
          <tr><td>대상회사</td><td>회사명</td><td>양수도주식수</td></tr>
        </table>
        """
        detail = extract_dart_transaction_detail(
            document,
            corp_name="삼천리자전거",
            report_name="공개매수신고서",
        )
        self.assertEqual(detail["transaction_parties"], ["삼천리자전거"])
        self.assertNotIn("transaction_party_roles", detail)

        filing = _classified(
            "삼천리자전거 - 공개매수신고서",
            index=7,
            origin="dart",
            metadata={
                "transaction_parties": [
                    "삼천리자전거",
                    "생년월일또는법인등록번호등",
                    "양수도주식수",
                ],
                "transaction_party_roles": {
                    "target": ["생년월일또는법인등록번호등", "양수도주식수"]
                },
            },
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        facts = material_event_facts([filing])
        self.assertNotIn("party:생년월일또는법인등록번호등", facts)
        self.assertNotIn("party:양수도주식수", facts)

    def test_non_mna_self_share_tender_is_not_public(self) -> None:
        document = """
        <table>
          <tr><td>공개매수 목적</td><td>주주환원 및 자기주식 소각</td></tr>
          <tr><td>대상주식</td><td>발행회사의 자기주식</td></tr>
        </table>
        """
        detail = extract_dart_transaction_detail(
            document,
            corp_name="삼천리자전거",
            report_name="공개매수신고서",
        )
        self.assertTrue(detail.get("non_mna_corporate_action"))
        filing = _classified(
            "삼천리자전거 - 공개매수신고서",
            index=8,
            origin="dart",
            metadata=detail,
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        cluster = IssueCluster("self-share", filing, [filing])
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_correction_with_only_schema_party_delta_is_suppressed(self) -> None:
        filing = _classified(
            "DH오토넥스 - [기재정정]주요사항보고서(타법인주식및출자증권양도결정)",
            index=9,
            origin="dart",
            metadata={
                "corp_code": "00126089",
                "transaction_parties": ["DH오토넥스", "양수도주식수"],
                "transaction_party_roles": {"target": ["양수도주식수"]},
            },
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        cluster = IssueCluster("bad-correction", filing, [filing])
        event_id = history_event_id(cluster)
        briefing = _briefing([cluster])
        selected_ids = select_telegram_delivery_event_ids(
            [cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: ["party:양수도주식수"]},
        )
        self.assertEqual(selected_ids, [])
        briefing.display_event_ids = selected_ids
        briefing.event_statuses = {event_id: "updated"}
        briefing.event_fact_deltas = {event_id: ["party:양수도주식수"]}

        rendered = render_telegram(briefing)

        self.assertNotIn("DH오토넥스", rendered)

        # A first-seen correction carries generic filing/stage facts and the
        # issuer itself as a party.  None is a reader-visible correction, so
        # the new-event path must be held just like the updated path above.
        selected_new = select_telegram_delivery_event_ids(
            [cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            event_fact_deltas={
                event_id: [
                    "filing:share-disposal",
                    "stage:confirmed",
                    "party:dh오토넥스",
                ]
            },
        )
        self.assertEqual(selected_new, [])

    def test_daegu_postponement_and_hyundai_rotem_core_are_concrete(self) -> None:
        daegu = _classified(
            "대백 매각 일정 미뤄졌다…223억 경영권 거래 성사 분수령",
            index=10,
        )
        self.assertEqual(_transaction_status_label(daegu), "매각 일정 연기")

        rotem = _classified(
            "[단독] 현대로템, 올해 연말까지 ‘현대위아 방산 특수사업부’ 인수",
            index=11,
            metadata={
                "companies": ["현대로템", "현대위아"],
                "transaction_party_roles": {
                    "buyer": ["현대로템"],
                    "target": ["현대위아 방산 특수사업부"],
                },
            },
        )
        cluster = IssueCluster("rotem", rotem, [rotem])
        rendered = render_telegram(_briefing([cluster], top_items=[rotem]))
        core = rendered.split("<b>[국내 M&amp;A]</b>", 1)[0]
        self.assertNotIn("[오늘의 하이라이트]", rendered)
        self.assertNotIn("현대로템", core)
        self.assertEqual(rendered.count("현대로템"), 1)
        self.assertIn("올해 연말까지", rendered)

    def test_currency_conversion_is_not_update_or_important_followup(self) -> None:
        self.assertTrue(
            price_facts_are_currency_equivalent(
                "price:70억달러",
                "price:9.905조원",
            )
        )
        metadata = {
            "companies": ["스트라이프", "오픈라우터"],
            "transaction_party_roles": {
                "buyer": ["스트라이프"],
                "target": ["오픈라우터"],
            },
        }
        current = _classified(
            "스트라이프, 오픈라우터 9조9050억원에 인수",
            index=12,
            metadata=metadata,
            geography="foreign",
            deal_status="announced",
            stage="확정 딜/공시",
        )
        current_cluster = cluster_items([current])[0]
        current_id = history_event_id(current_cluster)
        timestamp = (AS_OF - timedelta(days=1)).isoformat()
        ledger = {
            "version": 1,
            "events": {
                current_id: {
                    "facts": ["price:70억달러", "stage:confirmed"],
                    "observed_facts": ["price:70억달러", "stage:confirmed"],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                }
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                [current],
                path,
                as_of=AS_OF,
                clusters=[current_cluster],
            )
        self.assertEqual(statuses[current_id], "unchanged")
        self.assertEqual(display, [])

        won = _classified(
            "스트라이프, AI 게이트웨이 오픈라우터 9조9050억원에 인수",
            index=13,
            metadata=metadata,
            geography="foreign",
            deal_status="announced",
            stage="확정 딜/공시",
            source="wikitree.co.kr",
        )
        usd = _classified(
            "스트라이프, AI 라우팅 스타트업 오픈라우터 70억달러에 인수",
            index=14,
            metadata=metadata,
            geography="foreign",
            deal_status="announced",
            stage="확정 딜/공시",
            source="tokenpost.kr",
        )
        won.item.url = "https://wikitree.co.kr/aug18-history-13"
        usd.item.url = "https://tokenpost.kr/aug18-history-14"
        cluster = IssueCluster("stripe", usd, [usd, won])
        event_id = history_event_id(cluster)
        briefing = _briefing([cluster])
        briefing.display_event_ids = [event_id]
        briefing.event_statuses = {event_id: "updated"}
        briefing.event_fact_deltas = {
            event_id: ["price:70억달러", "price:9.905조원"]
        }
        rendered = render_telegram(briefing)
        self.assertNotIn("중요 후속", rendered)
        self.assertNotIn("\n- 확정", rendered)
        self.assertIn("오픈라우터 9조9050억원에 인수", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)
        self.assertTrue(any(fact.startswith("price:") for fact in briefing.delivered_event_facts[event_id]))

    def test_homeplus_rescue_amount_is_not_deal_price(self) -> None:
        item = _classified(
            "홈플러스에 쏟은 돈 벌써 6조원…9월4일까지 매각 총력전",
            index=15,
        )
        self.assertEqual(_transaction_amount(item), "")
        self.assertNotIn("price:6조원", material_event_facts([item]))

    def test_homeplus_current_sale_process_has_stable_narrow_alias(self) -> None:
        first = _classified(
            "홈플러스에 쏟은 돈 벌써 6조원…9월4일까지 매각 총력전",
            index=16,
        )
        followup = _classified(
            "홈플러스, 9월4일까지 매각 총력전 계속",
            index=17,
        )
        self.assertEqual(issue_key(first), "alias:홈플러스매각|acquisition")
        self.assertEqual(issue_key(followup), "alias:홈플러스매각|acquisition")
        self.assertEqual(len(cluster_items([first, followup])), 1)

        event_id = history_event_id(cluster_items([first])[0])
        timestamp = (AS_OF - timedelta(days=1)).isoformat()
        baseline_facts = sorted(material_event_facts([first]))
        ledger = {
            "version": 1,
            "events": {
                event_id: {
                    "facts": baseline_facts,
                    "observed_facts": baseline_facts,
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                }
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                [followup],
                path,
                as_of=AS_OF,
                clusters=cluster_items([followup]),
            )
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertEqual(display, [])

        unrelated = (
            "[지배구조 톺아보기] 삼성→테스코→MBK... 홈플러스의 29년",
            "홈플러스 휴업 장기화…운영자금 확보 과제",
            "홈플러스 영등포점 매각 추진",
            "홈플러스익스프레스 매각 본입찰",
            '넥스플렉스 매각 본입찰 연기…MBK "정상 진행, 홈플러스 무관"',
        )
        for offset, title in enumerate(unrelated, start=18):
            with self.subTest(title=title):
                self.assertNotIn(
                    "홈플러스매각",
                    issue_key(_classified(title, index=offset)),
                )

    def test_korean_carbon_kat_inherits_only_actual_collapsed_receipt(self) -> None:
        kat = _classified(
            "한국카본, KAT '흡수합병'…3세 신사업 힘싣기",
            index=22,
            metadata={
                "companies": ["한국카본", "KAT"],
                "transaction_parties": ["한국카본", "한국항공기술케이에이티"],
                "transaction_type": "merger",
                "transaction_party_roles": {
                    "surviving_company": ["한국카본"],
                    "dissolving_company": ["한국항공기술케이에이티"],
                },
            },
            deal_status="announced",
            stage="확정 딜/공시",
        )
        cluster = cluster_items([kat])[0]
        current_id = history_event_id(cluster)
        legacy_id = "event:deal:립스|한국카본|merger"
        self.assertEqual(current_id, "event:deal:kat|한국카본|merger")
        self.assertIn(legacy_id, LEGACY_EVENT_IDS_BY_CURRENT_ID[current_id])

        timestamp = (AS_OF - timedelta(days=1)).isoformat()
        actual_facts = [
            "filing:merger-decision",
            "party:립스",
            "party:한국카본",
            "party:한국항공기술케이에이티",
            "stage:confirmed",
        ]
        compatible_entry = {
            "facts": actual_facts,
            "observed_facts": actual_facts,
            "observed_family_keys": [
                "dart:receipt:00159795:20260814002642",
            ],
            "last_seen": timestamp,
            "last_sent": timestamp,
            "facts_schema_version": 4,
        }

        def evaluate(entry: dict) -> tuple[list[str], dict[str, str]]:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "events.json"
                path.write_text(
                    json.dumps(
                        {"version": 1, "events": {legacy_id: entry}},
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                display, statuses, _facts = evaluate_event_history(
                    [kat],
                    path,
                    as_of=AS_OF,
                    clusters=[cluster],
                )
            return display, statuses

        display, statuses = evaluate(compatible_entry)
        self.assertEqual(statuses[current_id], "unchanged")
        self.assertEqual(display, [])

        incompatible_entry = dict(compatible_entry)
        incompatible_entry["observed_family_keys"] = []
        display, statuses = evaluate(incompatible_entry)
        self.assertEqual(statuses[current_id], "new")
        self.assertEqual(display, [current_id])

    def test_same_issuer_mergers_keep_distinct_dissolving_companies(self) -> None:
        def merger(target: str, index: int) -> ClassifiedItem:
            return _classified(
                "한국카본 - 주요사항보고서(회사합병결정)",
                index=index,
                origin="dart",
                metadata={
                    "corp_code": "00159795",
                    "transaction_type": "merger",
                    "transaction_parties": ["한국카본", target],
                    "transaction_party_roles": {
                        "surviving_company": ["한국카본"],
                        "dissolving_company": [target],
                    },
                },
                deal_status="announced",
                stage="확정 딜/공시",
                story_role="filing",
            )

        clusters = cluster_items(
            [
                merger("한국항공기술케이에이티", 23),
                merger("립스", 24),
            ]
        )
        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {history_event_id(cluster) for cluster in clusters},
            {
                "event:deal:kat|한국카본|merger",
                "event:deal:립스|한국카본|merger",
            },
        )

    def test_business_unit_identity_keeps_owner_asset_and_direction(self) -> None:
        seller = _classified(
            "현대위아, 현대로템에 방산 특수사업부 매각",
            index=25,
            metadata={
                "companies": ["현대위아", "현대로템"],
                "transaction_party_roles": {
                    "seller": ["현대위아"],
                    "buyer": ["현대로템"],
                    "target": ["방산 특수사업부"],
                },
            },
        )
        buyer = _classified(
            "현대로템, 현대위아 방산 특수사업부 인수",
            index=26,
            metadata={
                "companies": ["현대로템", "현대위아"],
                "transaction_party_roles": {
                    "buyer": ["현대로템"],
                    "target": ["현대위아"],
                },
            },
        )
        clusters = cluster_items([seller, buyer])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:현대위아방산특수사업부",
        )

        other_unit = _classified(
            "현대로템, 현대위아 철도 특수사업부 인수",
            index=27,
            metadata={
                "companies": ["현대로템", "현대위아"],
                "transaction_party_roles": {
                    "buyer": ["현대로템"],
                    "target": ["현대위아"],
                },
            },
        )
        other_owner = _classified(
            "현대로템, 한화 방산 특수사업부 인수",
            index=28,
            metadata={
                "companies": ["현대로템", "한화"],
                "transaction_party_roles": {
                    "buyer": ["현대로템"],
                    "target": ["한화"],
                },
            },
        )
        self.assertEqual(len(cluster_items([buyer, other_unit, other_owner])), 3)

    def test_business_unit_identity_allows_amount_between_asset_and_sale(self) -> None:
        games = _classified(
            "알리바바, 게임 사업부 15억달러에 매각",
            index=29,
        )
        cloud = _classified(
            "알리바바, 클라우드 사업부 15억달러에 매각",
            index=30,
        )
        game_cluster = cluster_items([games])[0]
        self.assertEqual(
            history_event_id(game_cluster),
            "event:ownership-transfer:알리바바게임사업부",
        )
        self.assertEqual(len(cluster_items([games, cloud])), 2)


if __name__ == "__main__":
    unittest.main()
