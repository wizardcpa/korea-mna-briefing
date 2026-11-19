from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    load_event_ledger,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.renderers import (
    _telegram_public_section,
    render_json,
    render_telegram,
    select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_IPO,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_STARTUP_FUNDING,
    GEO_CROSS_BORDER,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    ROLE_FILING,
    ROLE_STATUS_UPDATE,
    ROLE_TRANSACTION,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 5, 8, tzinfo=KST)


def _classified(
    title: str,
    *,
    index: int,
    snippet: str | None = None,
    metadata: dict | None = None,
) -> ClassifiedItem:
    item = NewsItem(
        title=title,
        url=f"https://example.com/aug05-{index}",
        source="example.com",
        published_at=AS_OF + timedelta(minutes=index),
        raw_snippet=title if snippet is None else snippet,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


def _manual(
    title: str,
    *,
    index: int,
    event_type: str,
    geography: str = GEO_DOMESTIC,
    story_role: str = ROLE_TRANSACTION,
    origin: str = "naver_news",
) -> ClassifiedItem:
    company = f"기업{index}"
    stage = {
        EVENT_MNA: "진행 중 딜/매각설",
        EVENT_MINORITY_EQUITY: "전략적 투자",
        EVENT_STARTUP_FUNDING: "VC/스타트업 투자",
        EVENT_IPO: "VC/스타트업 투자",
        EVENT_GOVERNANCE: "지배구조/승계",
    }.get(event_type, "확인 필요")
    if origin == "dart":
        stage = "확정 딜/공시"
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/manual-{index}",
            source="example.com",
            published_at=AS_OF + timedelta(minutes=index),
            raw_snippet=title,
            origin=origin,
            metadata={"companies": [company]},
        ),
        stage=stage,
        sector="기타",
        confidence="보통",
        score=100 + index,
        summary=title,
        event_type=event_type,
        deal_status="announced",
        control_effect="unknown",
        investor_type="unknown",
        geography=geography,
        story_role=story_role,
    )


def _clusters(items: list[ClassifiedItem]) -> list[IssueCluster]:
    return [
        IssueCluster(key=f"manual-{index}", representative=item, items=[item])
        for index, item in enumerate(items)
    ]


def _add_independent_coverage(cluster: IssueCluster) -> IssueCluster:
    """A second publisher covers the same transaction, not another search hit."""
    corroborating = copy.deepcopy(cluster.representative)
    corroborating.item.url = corroborating.item.url.replace("example.com", "second-publisher.test")
    corroborating.item.source = "second-publisher.test"
    cluster.items.append(corroborating)
    return cluster


class August05EditorialRedesignTest(unittest.TestCase):
    def test_generic_divestiture_remedy_is_not_a_transaction(self) -> None:
        titles = [
            "반복담합·시장지배력 남용에 매각·영업양도 명령 추진",
            "공정위, 담합 기업에 지분매각 명령…계열사 누락 총수엔 과징금",
        ]
        items = [_classified(title, index=index) for index, title in enumerate(titles)]

        self.assertTrue(
            all(not is_relevant(item.item, item) for item in items),
            [(item.item.title, item.event_type, item.story_role) for item in items],
        )

    def test_live_selection_uses_total_capacity_and_keeps_deals_first(self) -> None:
        items: list[ClassifiedItem] = []
        index = 1
        section_specs = [
            (16, EVENT_MNA, GEO_DOMESTIC, ROLE_TRANSACTION, "국내 인수"),
            (2, EVENT_MNA, GEO_CROSS_BORDER, ROLE_TRANSACTION, "한국 연계 인수"),
            (2, EVENT_MNA, GEO_FOREIGN, ROLE_TRANSACTION, "해외 인수 2조원"),
            (2, EVENT_MINORITY_EQUITY, GEO_DOMESTIC, ROLE_TRANSACTION, "지분 투자"),
            (12, EVENT_STARTUP_FUNDING, GEO_DOMESTIC, ROLE_TRANSACTION, "투자 유치"),
            (13, EVENT_GOVERNANCE, GEO_DOMESTIC, ROLE_STATUS_UPDATE, "최대주주 지분 변경 결정"),
            (5, EVENT_MNA, GEO_DOMESTIC, ROLE_FILING, "합병 결정"),
        ]
        for count, event_type, geography, role, label in section_specs:
            for _ in range(count):
                origin = "dart" if role == ROLE_FILING else "naver_news"
                items.append(
                    _manual(
                        f"기업{index}, {label}",
                        index=index,
                        event_type=event_type,
                        geography=geography,
                        story_role=role,
                        origin=origin,
                    )
                )
                index += 1

        clusters = _clusters(items)
        for cluster in clusters:
            if cluster.representative.geography == GEO_FOREIGN:
                _add_independent_coverage(cluster)
        candidate_ids = [history_event_id(cluster) for cluster in clusters]
        selected_ids = set(
            select_telegram_delivery_event_ids(
                clusters,
                top_items=items[:3],
                display_event_ids=candidate_ids,
            )
        )
        selected_sections = [
            _telegram_public_section(cluster)
            for cluster in clusters
            if history_event_id(cluster) in selected_ids
        ]

        self.assertEqual(selected_ids, set(candidate_ids))
        self.assertEqual(selected_sections.count("국내 M&A"), 16)
        self.assertEqual(selected_sections.count("한국 연계 M&A"), 2)
        self.assertEqual(selected_sections.count("해외 주요 M&A"), 2)
        self.assertEqual(selected_sections.count("스타트업·IPO"), 12)
        self.assertEqual(selected_sections.count("지배구조·상속·승계"), 13)
        self.assertEqual(selected_sections.count("주요 공시"), 5)

    def test_overflow_is_observed_not_sent_and_does_not_repeat(self) -> None:
        items = [
            _manual(
                f"기업{index}, 투자 유치",
                index=index,
                event_type=EVENT_STARTUP_FUNDING,
                story_role=ROLE_TRANSACTION,
            )
            for index in range(1, 46)
        ]
        clusters = _clusters(items)

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            deltas: dict[str, list[str]] = {}
            candidates, statuses, facts = evaluate_event_history(
                items,
                ledger,
                as_of=AS_OF,
                clusters=clusters,
                fact_deltas=deltas,
            )
            selected = select_telegram_delivery_event_ids(
                clusters,
                display_event_ids=candidates,
                event_statuses=statuses,
                event_fact_deltas=deltas,
            )
            briefing = Briefing(
                generated_at=AS_OF.astimezone(timezone.utc),
                items=items,
                top_items=[],
                delivery_clusters=clusters,
                display_event_ids=selected,
                event_statuses=statuses,
                event_facts=facts,
                event_fact_deltas=deltas,
            )
            telegram = render_telegram(briefing)
            payload = json.loads(render_json(briefing))
            self.assertEqual({card["event_id"] for card in payload["delivery_cards"]}, set(selected))
            self.assertEqual(set(briefing.delivered_event_facts), set(selected))
            for cluster in clusters:
                expected = int(history_event_id(cluster) in selected)
                self.assertEqual(telegram.count(f'href="{cluster.representative.item.url}"'), expected)
            record_sent_events(briefing, ledger, recorded_at=AS_OF)
            entries = load_event_ledger(ledger)["events"]
            repeated, repeated_statuses, _ = evaluate_event_history(
                items,
                ledger,
                as_of=AS_OF + timedelta(hours=1),
                clusters=clusters,
            )

        self.assertEqual(len(selected), 40)
        self.assertEqual(
            sum(entry.get("delivery_disposition") == "delivered" for entry in entries.values()),
            40,
        )
        self.assertEqual(
            sum(
                entry.get("delivery_disposition") == "ignored_by_policy"
                for entry in entries.values()
            ),
            5,
        )
        self.assertEqual(repeated, [])
        self.assertTrue(all(status == "unchanged" for status in repeated_statuses.values()))

    def test_dart_correction_requires_material_delta(self) -> None:
        generic = _manual(
            "메타랩스 - [첨부정정]주요사항보고서(회사합병결정)",
            index=80,
            event_type=EVENT_MNA,
            story_role=ROLE_FILING,
            origin="dart",
        )
        material = _manual(
            "에코볼트 - [기재정정]주요사항보고서(회사합병결정)",
            index=81,
            event_type=EVENT_MNA,
            story_role=ROLE_FILING,
            origin="dart",
        )
        clusters = _clusters([generic, material])
        ids = [history_event_id(cluster) for cluster in clusters]
        selected = select_telegram_delivery_event_ids(
            clusters,
            display_event_ids=ids,
            event_fact_deltas={
                ids[0]: ["filing:merger", "stage:confirmed"],
                ids[1]: ["deal-field:merger-ratio:abcdef"],
            },
        )

        self.assertEqual(selected, [ids[1]])

    def test_ready_robust_machine_name_variants_form_one_round(self) -> None:
        items = [
            _classified(
                "굴착기에너지 회수 기술레디로버스트머신, 시리즈B134억 원투자유치",
                index=90,
            ),
            _classified(
                "레디로버스트머신, VC 30여곳 경쟁 끝 시리즈B 134억 유치…누적 229억",
                index=91,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertIn("event:funding:레디로버스트머신", history_event_id(clusters[0]))

    def test_hd_hyundai_succession_followups_form_one_event(self) -> None:
        items = [
            _classified(
                "HD현대 정기선 승계 가속화…지분 10% 육박",
                index=100,
                metadata={"companies": ["HD현대"]},
            ),
            _classified(
                "정기선, 국민연금 제치고 HD현대 2대 주주로…'정공법 승계' 속도",
                index=101,
                metadata={"companies": ["정기선"]},
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:governance:hd현대:succession:정기선",
        )

    def test_future_ipo_and_funding_process_are_not_completed_milestones(self) -> None:
        ipo = _classified(
            "빗썸, 2028년 IPO 추진…내년 상장 예비심사 청구",
            index=110,
        )
        funding = _classified(
            "전기차 충전업체 에바, 투자 유치 추진... 제품군 다변화 목적",
            index=111,
            snippet="전기차 충전 스타트업 에바가 시리즈B 투자 유치를 추진한다.",
        )
        series_a = _classified(
            "'국내 V2X 1위' 아이티텔레콤, 50억 시리즈A 돌입…대형 VC '군침'",
            index=112,
        )

        ipo_facts = material_event_facts(cluster_items([ipo])[0])
        text = render_telegram(
            Briefing(
                generated_at=AS_OF.astimezone(timezone.utc),
                items=[ipo, funding, series_a],
                top_items=[],
            )
        )

        self.assertEqual(ipo.event_type, EVENT_IPO)
        self.assertEqual(ipo.deal_status, "review")
        self.assertNotIn("status:ipo-applied", ipo_facts)
        self.assertEqual(funding.deal_status, "process")
        self.assertEqual(series_a.deal_status, "process")
        self.assertIn("내년 상장 예비심사 청구", text)
        self.assertIn("투자 유치 추진", text)
        self.assertIn("시리즈A 돌입", text)
        self.assertNotIn("\n- 상장예심 신청", text)

    def test_funding_identity_and_amounts_use_investee_and_proceeds(self) -> None:
        furiosa = _classified(
            "NH투자증권, 퓨리오사AI 프리IPO 투자한다",
            index=120,
            metadata={"companies": ["NH투자증권"]},
        )
        innocras = _classified(
            "30억쌍 유전체 분석 기술 통했다…이노크라스, 451억 투자 유치",
            index=121,
            metadata={"companies": ["이노크라스"]},
        )

        furiosa_id = history_event_id(cluster_items([furiosa])[0])
        facts = material_event_facts(cluster_items([innocras])[0])

        self.assertIn("event:funding:퓨리오사ai", furiosa_id)
        self.assertIn("amount:krw:451억", facts)
        self.assertNotIn("amount:krw:30억", facts)
        self.assertFalse(any(fact.startswith("price:") for fact in facts), facts)

    def test_commentary_is_filtered_but_measured_legal_effect_is_kept(self) -> None:
        titles = [
            "빗썸, 2028년 IPO 정조준…복잡한 지배구조 '투명성 시험대'",
            "본느, 3거래일 연속 상한가…최대주주 변경 기대",
            "정부 '저점 승계' 차단…복잡해지는 제약바이오 상속·증여 전략",
            '"80억 투자 유치 후 지분 0원"…군자농원·사모펀드, 무상감자 분쟁',
            "크라시앙, 80억대 지분 인수 이후 지난해 매출 250억원 기록",
        ]
        items = [_classified(title, index=130 + index) for index, title in enumerate(titles)]

        self.assertTrue(
            all(not is_relevant(item.item, item) for item in items),
            [(item.item.title, item.event_type, item.story_role) for item in items],
        )

        measured_effect = _classified(
            "개정 상법 시행 후 배당 실시 기업 86곳에서 127곳으로 48% 늘었다",
            index=139,
        )
        self.assertTrue(is_relevant(measured_effect.item, measured_effect))

    def test_latest_regulatory_review_replaces_stale_approval(self) -> None:
        approved = _classified(
            "공정위, 네이버-두나무 기업결합 승인 결정",
            index=140,
        )
        review = _classified(
            '공정위 "네이버-두나무 심사 지연 아닌 자료 제출 속도 탓"',
            index=141,
        )

        cluster = cluster_items([approved, review])[0]
        facts = material_event_facts(cluster)

        self.assertIn("status:regulatory-review", facts)
        self.assertNotIn("status:regulatory-approved", facts)

    def test_moms_touch_sale_is_presented_as_domestic_target(self) -> None:
        item = _classified(
            "‘1조원 거론’ 맘스터치 매각 속도…씨티증권, 투자설명서 발송",
            index=150,
        )
        facts = material_event_facts(cluster_items([item])[0])
        text = render_telegram(
            Briefing(
                generated_at=AS_OF.astimezone(timezone.utc),
                items=[item],
                top_items=[],
            )
        )

        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual(item.deal_status, "process")
        self.assertEqual(item.geography, GEO_DOMESTIC)
        self.assertEqual(_select_top_items([item], 3), [item])
        self.assertFalse(any(fact.startswith("price:") for fact in facts), facts)
        self.assertIn("[국내 M&amp;A]", text)
        self.assertNotIn("[해외 주요 딜]", text)

    def test_domestic_sale_targets_keep_sale_event_identity(self) -> None:
        items = [
            _classified(
                "이엠앤아이, 경영권 매각 막판...에듀테크 기업 인수 후보",
                index=151,
            ),
            _classified(
                "'헌 옷 수거 플랫폼' 리클, M&A 매물로...VC 회수 난항",
                index=152,
            ),
        ]

        event_ids = [history_event_id(cluster_items([item])[0]) for item in items]

        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        self.assertTrue(all(item.geography == GEO_DOMESTIC for item in items))
        self.assertEqual(
            event_ids,
            [
                "event:ownership-transfer:이엠앤아이",
                "event:ownership-transfer:리클",
            ],
        )

    def test_analytical_tender_offer_lead_is_not_a_new_party_fact(self) -> None:
        item = _classified(
            '[가비아 M&A] 3만3000원에 공개매수한 얼라인, 4만8000원엔 "정보 부족"',
            index=153,
            metadata={"companies": ["가비아", "얼라인"]},
        )

        facts = material_event_facts(cluster_items([item])[0])

        self.assertFalse(
            any(fact.startswith("party:3만3000원에공개매수한") for fact in facts),
            facts,
        )


if __name__ == "__main__":
    unittest.main()
