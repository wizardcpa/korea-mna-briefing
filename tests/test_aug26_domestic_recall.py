from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.entity_identity import build_entity_reference
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    MA_CROSS_BORDER_SECTION,
    MA_DOMESTIC_SECTION,
    display_cluster_section,
    filter_telegram_delivery_clusters,
)
from newsclipper.taxonomy import EVENT_MNA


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
                metadata={"companies": ["대호에이엘"]},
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
