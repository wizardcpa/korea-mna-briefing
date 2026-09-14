from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.entity_identity import build_entity_reference
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    material_event_facts,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    MA_CROSS_BORDER_SECTION,
    MA_DOMESTIC_SECTION,
    display_cluster_section,
    filter_telegram_delivery_clusters,
    render_telegram,
)
from newsclipper.taxonomy import EVENT_MNA, is_active_samsung_sdi_display_stake_sale


UTC = timezone.utc
AS_OF = datetime(2026, 8, 25, 23, tzinfo=UTC)


def _classified(
    title: str,
    *,
    url: str,
    raw_snippet: str = "",
    origin: str = "naver_news",
    metadata: dict[str, object] | None = None,
) -> ClassifiedItem:
    item = NewsItem(
        title=title,
        url=url,
        source="example.co.kr" if origin != "dart" else "OpenDART",
        raw_snippet=raw_snippet,
        published_at=AS_OF,
        origin=origin,
        metadata=metadata or {},
    )
    return classify_item(item, load_queries())


class August26DomesticRecallTest(unittest.TestCase):
    def test_sk_innovation_skiet_merger_has_stable_identity_and_passes_gate(self) -> None:
        issuer_reference = build_entity_reference(
            name="SK이노베이션",
            role="issuer",
            dart_corp_code="00631518",
        )
        items = [
            _classified(
                "SK이노베이션, SKIET 흡수합병 결정…재무 리스크 해소",
                url="https://example.co.kr/sk-merger-1",
                metadata={"companies": ["SK이노베이션", "SKIET"]},
            ),
            _classified(
                "SK이노, 분리막 자회사 SK아이이테크놀로지 흡수 합병",
                url="https://example.co.kr/sk-merger-2",
                metadata={"companies": ["SK이노", "SK아이이테크놀로지"]},
            ),
            _classified(
                "SK이노베이션 - 주요사항보고서(회사합병결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260825000424",
                raw_snippet="회사합병결정 SK아이이테크놀로지를 흡수합병",
                origin="dart",
                metadata={
                    "corp_code": "00631518",
                    "companies": ["SK이노베이션", "SK아이이테크놀로지"],
                    "transaction_parties": [
                        "SK이노베이션",
                        "SK아이이테크놀로지",
                    ],
                    "entity_refs": [issuer_reference] if issuer_reference else [],
                    "dart_report_family": "merger-decision",
                },
            ),
            _classified(
                "SK아이이테크놀로지 - 주요사항보고서(회사합병결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260825000420",
                origin="dart",
                metadata={
                    "corp_code": "01234567",
                    "companies": ["SK아이이테크놀로지"],
                    "dart_report_family": "merger-decision",
                },
            ),
            _classified(
                "SK아이이테크놀로지 - [기재정정]주요사항보고서(회사합병결정)",
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260901000001",
                origin="dart",
                metadata={
                    "corp_code": "01234567",
                    "companies": ["SK아이이테크놀로지"],
                    "dart_original_receipt_no": "20260825000420",
                    "dart_report_family": "merger-decision",
                },
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(len(cluster.items), 5)
        event_id = history_event_id(cluster)
        self.assertFalse(event_id.startswith("event:article:"))
        self.assertEqual(display_cluster_section(cluster), MA_DOMESTIC_SECTION)
        gate = run_pre_send_quality_gate(
            clusters,
            selected_event_ids=[event_id],
        )
        self.assertEqual(gate.public_event_ids, [event_id])
        self.assertEqual(gate.review_entries, [])

        unrelated = _classified(
            "SK이노베이션 - 주요사항보고서(회사합병결정)",
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261001000001",
            origin="dart",
            metadata={
                "corp_code": "00631518",
                "companies": ["SK이노베이션"],
                "dart_report_family": "merger-decision",
            },
        )
        self.assertNotEqual(
            history_event_id(cluster_items([unrelated])[0]),
            event_id,
        )

    def test_sk_pic_global_background_skiet_merger_does_not_reuse_alias(self) -> None:
        skiet_merger = _classified(
            "SK이노베이션, SKIET 흡수합병 결정…재무 리스크 해소",
            url="https://example.co.kr/sk-merger-current",
            metadata={"companies": ["SK이노베이션", "SKIET"]},
        )
        sk_pic_global = _classified(
            "'매각 막히고 자금 조달 한계'…SK피아이씨글로벌, 모회사 SKC에 합병되나",
            url="https://example.co.kr/sk-pic-global",
            raw_snippet=(
                "SK아이이테크놀로지가 모회사 SK이노베이션에 흡수합병된 "
                "사례와 유사하다는 관측이 나온다."
            ),
            metadata={"companies": ["SK피아이씨글로벌", "SKC"]},
        )

        clusters = cluster_items([skiet_merger, sk_pic_global])

        self.assertEqual(len(clusters), 2)
        skiet_event_id = "event:alias:sk이노베이션skiet합병|merger"
        self.assertIn(skiet_event_id, {history_event_id(cluster) for cluster in clusters})
        sk_pic_cluster = next(
            cluster
            for cluster in clusters
            if any(item.item.url == sk_pic_global.item.url for item in cluster.items)
        )
        self.assertNotEqual(history_event_id(sk_pic_cluster), skiet_event_id)
        self.assertEqual(len(sk_pic_cluster.items), 1)

    def test_dart_backed_merger_is_not_held_only_for_article_fallback(self) -> None:
        article = _classified(
            "한빛산업, 자회사 한빛소재 흡수합병 결정",
            url="https://example.co.kr/hanbit-merger",
            metadata={"companies": ["한빛산업", "한빛소재"]},
        )
        filing = _classified(
            "한빛산업 - 주요사항보고서(회사합병결정)",
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260825009999",
            raw_snippet="회사합병결정 한빛소재 흡수합병",
            origin="dart",
            metadata={
                "corp_code": "00123456",
                "companies": ["한빛산업", "한빛소재"],
                "transaction_parties": ["한빛산업", "한빛소재"],
                "dart_report_family": "merger-decision",
            },
        )
        cluster = IssueCluster(
            key="company:한빛산업|merger",
            representative=article,
            items=[article, filing],
        )
        fallback_id = "event:article:0123456789abcdef01234567"

        with patch(
            "newsclipper.quality_gate.history_event_id",
            return_value=fallback_id,
        ):
            gate = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[fallback_id],
                event_facts={
                    fallback_id: [
                        "filing:merger-decision",
                        "stage:confirmed",
                    ]
                },
            )

        self.assertEqual(gate.public_event_ids, [fallback_id])
        self.assertEqual(gate.review_entries, [])

    def test_lg_household_avon_sale_variants_form_one_crossborder_event(self) -> None:
        items = [
            _classified(
                "LG생건, 1천502억 회사를 84억원에 매각…북미에 무슨 일이",
                url="https://example.co.kr/avon-1",
                raw_snippet="LG생활건강이 에이본 북미사업을 매각했다.",
                metadata={"companies": ["LG생건", "에이본"]},
            ),
            _classified(
                "LG생활건강, 1450억원에 인수한 회사 84억원에 매각",
                url="https://example.co.kr/avon-2",
                raw_snippet="에이본 북미사업 지분 100%를 매각한다.",
                metadata={"companies": ["LG생활건강", "에이본"]},
            ),
            _classified(
                "LG생활건강, 에이본 북미사업 매각…K뷰티에 화력 집중",
                url="https://example.co.kr/avon-3",
                metadata={"companies": ["LG생활건강", "에이본"]},
            ),
        ]

        self.assertTrue(all(item.event_type == EVENT_MNA for item in items))
        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(display_cluster_section(cluster), MA_CROSS_BORDER_SECTION)
        event_id = history_event_id(cluster)
        self.assertFalse(event_id.startswith("event:article:"))
        facts = material_event_facts(cluster)
        self.assertIn("price:84억원", facts)
        self.assertNotIn("price:1450억원", facts)
        self.assertNotIn("price:502억원", facts)
        gate = run_pre_send_quality_gate(
            [cluster],
            selected_event_ids=[event_id],
            event_facts={event_id: sorted(facts)},
        )
        self.assertEqual(gate.public_event_ids, [event_id])
        self.assertEqual(len(filter_telegram_delivery_clusters(clusters)), 1)

    def test_explicit_domestic_sale_and_acquisition_preparation_survive_noise(self) -> None:
        cases = [
            _classified(
                "[르포] 실리·균형 다 챙긴 대호에이엘 주주총회…경영권 매각 본격화하...",
                url="https://example.co.kr/daeho",
                raw_snippet="주주총회 현장과 경영진 인터뷰를 통해 매각 배경을 짚었다.",
            ),
            _classified(
                "롯데손보, 공개매각 전환 초읽기…1조원 몸값 시험대",
                url="https://example.co.kr/lotte",
                raw_snippet="증권업계는 공개매각 전환 가능성과 매각 가격을 분석했다.",
                metadata={"companies": ["롯데손보"]},
            ),
            _classified(
                "HMM 인수 재도전 채비 나서는 동원…업계 반응은 싸늘",
                url="https://example.co.kr/hmm",
                raw_snippet="동원그룹이 HMM 인수 재도전을 준비하고 있다.",
                metadata={"companies": ["HMM", "동원"]},
            ),
        ]

        for item in cases:
            with self.subTest(title=item.item.title):
                self.assertEqual(item.event_type, EVENT_MNA)
                self.assertTrue(is_relevant(item.item, item))
                self.assertEqual(display_cluster_section(cluster_items([item])[0]), MA_DOMESTIC_SECTION)

        lotte_facts = material_event_facts(cluster_items([cases[1]])[0])
        self.assertIn("status:public-sale-preparation", lotte_facts)
        self.assertEqual(
            history_event_id(cluster_items([cases[0]])[0]),
            "event:ownership-transfer:대호에이엘",
        )
        self.assertIn("대호에이엘", cases[0].item.metadata.get("companies", []))
        self.assertNotIn("실리", cases[0].item.metadata.get("companies", []))

    def test_samsung_display_stake_sale_reports_form_one_domestic_card(self) -> None:
        items = [
            _classified(
                "삼성SDI, SDC 지분 매각으로 재무개선 기대",
                url="https://example.co.kr/samsung-display-finomy",
                raw_snippet="삼성SDI가 삼성디스플레이 지분 전량 매각을 추진하고 있다.",
            ),
            _classified(
                "삼성SDI 적정주가 82만원, SDC 지분매각·GM JV 인수 반영-다올투자증권",
                url="https://example.co.kr/samsung-display-press9",
                raw_snippet="삼성SDI가 삼성디스플레이 지분 전량 매각을 추진하고 있다.",
            ),
            _classified(
                '다올證 "삼성SDI, SDC 지분 매각·ESS 생산능력 확대…목표주가 6.5%↑"',
                url="https://example.co.kr/samsung-display-aju",
                raw_snippet="삼성SDI가 삼성디스플레이 지분 전량 매각을 추진하고 있다.",
            ),
            _classified(
                '[모닝 리포트] "SDC 매각에 ESS 성장까지…삼성SDI, 적정가 82만원"',
                url="https://example.co.kr/samsung-display-newspim",
                raw_snippet="삼성SDI가 삼성디스플레이 지분 전량 매각을 추진하고 있다.",
            ),
            _classified(
                '다올證 "삼성SDI, 삼디플 매각으로 4.5조 확보…목표가 6.5%↑"',
                url="https://example.co.kr/samsung-display-1",
                raw_snippet=(
                    "삼성SDI가 보유 중인 삼성디스플레이 지분 전량 매각을 "
                    "추진하고 있다. 매각 주관사를 선정해 원매자와 협상을 진행 중이다."
                ),
            ),
            _classified(
                '"삼성SDI의 디스플레이 지분매각, 배터리 신규투자 의지"-다올',
                url="https://example.co.kr/samsung-display-2",
                raw_snippet="SDC 지분 매각 대금을 신규 투자에 활용할 전망이다.",
            ),
        ]

        relevant_results = [
            (item.item.title, item.stage, item.event_type, item.story_role,
             is_active_samsung_sdi_display_stake_sale(
                 item.item.title,
                 item.item.raw_snippet,
             ),
             is_relevant(item.item, item))
            for item in items[:5]
        ]
        self.assertTrue(
            all(result[-1] for result in relevant_results),
            relevant_results,
        )
        self.assertFalse(is_relevant(items[5].item, items[5]))
        clusters = cluster_items(items[:5])
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(len(cluster.items), 5)
        self.assertEqual(
            history_event_id(cluster),
            "event:alias:삼성sdi삼성디스플레이지분매각|acquisition",
        )
        self.assertEqual(display_cluster_section(cluster), MA_DOMESTIC_SECTION)

        event_id = history_event_id(cluster)
        gate = run_pre_send_quality_gate(
            clusters,
            selected_event_ids=[event_id],
            event_facts={event_id: sorted(material_event_facts(cluster))},
        )
        self.assertEqual(gate.public_event_ids, [event_id])
        rendered = render_telegram(
            Briefing(
                generated_at=AS_OF,
                collection_cutoff_at=AS_OF,
                items=items,
                top_items=[],
                delivery_clusters=clusters,
            )
        )
        self.assertEqual(rendered.count("유사 보도 4건"), 1)
        self.assertIn("samsung-display-1", rendered)
        self.assertNotIn("samsung-display-2", rendered)

    def test_historical_samsung_display_broker_note_is_not_a_fresh_deal(self) -> None:
        item = _classified(
            '대신證 "삼성SDI, 삼성디스플레이 지분 매각 효과…목표주가 상향"',
            url="https://example.co.kr/samsung-display-historical",
            raw_snippet="지난해 삼성디스플레이 지분 매각을 완료해 재무구조가 개선됐다.",
        )

        self.assertFalse(is_relevant(item.item, item))

    def test_target_led_hmm_preparation_is_a_publishable_observation(self) -> None:
        hmm = _classified(
            "HMM 인수 재도전 채비 나서는 동원...업계 반응은 '싸늘'",
            url="https://example.co.kr/hmm-retry",
            raw_snippet="동원그룹이 HMM 인수 재도전을 준비하고 있다.",
        )

        self.assertEqual(hmm.event_type, EVENT_MNA)
        self.assertEqual(hmm.deal_status, "rumor")
        self.assertTrue(is_relevant(hmm.item, hmm))
        cluster = cluster_items([hmm])[0]
        event_id = history_event_id(cluster)
        self.assertEqual(event_id, "event:ownership-transfer:hmm")
        gate = run_pre_send_quality_gate(
            [cluster],
            selected_event_ids=[event_id],
        )
        self.assertEqual(gate.public_event_ids, [event_id])
        self.assertEqual(
            _select_top_items([hmm], 3, clusters=[cluster]),
            [],
        )

        rendered = render_telegram(
            Briefing(
                generated_at=AS_OF,
                collection_cutoff_at=AS_OF,
                items=[hmm],
                top_items=[],
                delivery_clusters=[cluster],
            )
        )
        self.assertIn("HMM 인수", rendered)
        self.assertNotIn("\n- 확정", rendered)

    def test_samsung_alias_keeps_the_aug26_delivery_baseline(self) -> None:
        samsung = _classified(
            '다올證 "삼성SDI, 삼디플 매각으로 4.5조 확보…목표가 6.5%↑"',
            url="https://example.co.kr/samsung-display-baseline",
            raw_snippet=(
                "삼성SDI가 보유 중인 삼성디스플레이 지분 전량 매각을 "
                "추진하고 있다. 매각 주관사를 선정했다."
            ),
        )
        cluster = cluster_items([samsung])[0]
        event_id = history_event_id(cluster)
        self.assertEqual(
            event_id,
            "event:alias:삼성sdi삼성디스플레이지분매각|acquisition",
        )
        ledger = {
            "version": 1,
            "events": {
                "event:ownership-transfer:삼디플": {
                    "facts": ["price:4.5조원", "stage:ongoing"],
                    "observed_facts": ["price:4.5조원", "stage:ongoing"],
                    "facts_schema_version": 4,
                    "first_seen": "2026-08-25T22:00:00+00:00",
                    "last_seen": "2026-08-25T22:00:00+00:00",
                    "last_sent": "2026-08-25T22:00:00+00:00",
                    "last_sent_status": "new",
                    "delivery_disposition": "delivered",
                    "observed_url_hashes": [],
                    "observed_family_keys": [],
                    "observed_fingerprints": [],
                }
            },
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            ledger_path = Path(temp_dir) / "events.json"
            ledger_path.write_text(
                json.dumps(ledger, ensure_ascii=False),
                encoding="utf-8",
            )
            display_ids, statuses, _facts = evaluate_event_history(
                [samsung],
                ledger_path,
                as_of=AS_OF,
                clusters=[cluster],
            )

        self.assertEqual(display_ids, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_daegu_shareholder_meeting_delay_is_a_material_update(self) -> None:
        daegu = _classified(
            "대구백화점 경영권 매각 ‘안갯속’…임시주총 일주일 연기",
            url="https://example.co.kr/daegu-delay",
            raw_snippet="경영권 매각 안건을 다룰 임시주주총회가 일주일 연기됐다.",
        )
        cluster = cluster_items([daegu])[0]
        event_id = history_event_id(cluster)
        self.assertEqual(
            event_id,
            "event:alias:대구백화점매각|acquisition",
        )
        self.assertIn("status:process-delayed", material_event_facts(cluster))

        prior_facts = ["control:control_transfer", "stage:ongoing"]
        ledger = {
            "version": 1,
            "events": {
                event_id: {
                    "facts": prior_facts,
                    "observed_facts": prior_facts,
                    "facts_schema_version": 4,
                    "first_seen": "2026-08-24T08:10:00+09:00",
                    "last_seen": "2026-08-24T08:10:00+09:00",
                    "last_sent": "2026-08-24T08:10:00+09:00",
                    "last_sent_status": "new",
                    "delivery_disposition": "delivered",
                    "observed_url_hashes": [],
                    "observed_family_keys": [],
                    "observed_fingerprints": [],
                }
            },
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            ledger_path = Path(temp_dir) / "events.json"
            ledger_path.write_text(
                json.dumps(ledger, ensure_ascii=False),
                encoding="utf-8",
            )
            deltas: dict[str, list[str]] = {}
            display_ids, statuses, facts = evaluate_event_history(
                [daegu],
                ledger_path,
                as_of=AS_OF,
                clusters=[cluster],
                fact_deltas=deltas,
            )

        self.assertEqual(display_ids, [event_id])
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:process-delayed", deltas[event_id])
        rendered = render_telegram(
            Briefing(
                generated_at=AS_OF,
                collection_cutoff_at=AS_OF,
                items=[daegu],
                top_items=[],
                delivery_clusters=[cluster],
                display_event_ids=display_ids,
                event_statuses=statuses,
                event_facts=facts,
                event_fact_deltas=deltas,
            )
        )
        self.assertIn("임시주총 일주일 연기", rendered)
        self.assertNotIn("\n- 달라진 점:", rendered)

    def test_procurement_and_property_sale_remain_excluded(self) -> None:
        procurement = _classified(
            "폴란드, 현대로템 K2 흑표 28대 추가 인수",
            url="https://example.co.kr/k2",
            raw_snippet="전차 도입 계약으로 누적 208대를 확보한다.",
            metadata={"companies": ["폴란드", "현대로템"]},
        )
        property_sale = _classified(
            "법원, 압류 아파트 공개매각 전환 준비",
            url="https://example.co.kr/apartment",
        )

        procurement_cluster = cluster_items([procurement])[0]
        self.assertNotEqual(procurement.event_type, EVENT_MNA)
        self.assertFalse(is_relevant(procurement.item, procurement))
        self.assertEqual(len(procurement_cluster.items), 1)
        self.assertFalse(is_relevant(property_sale.item, property_sale))


if __name__ == "__main__":
    unittest.main()
