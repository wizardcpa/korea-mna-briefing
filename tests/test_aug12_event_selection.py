from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.company_extractor import attach_companies
from newsclipper.event_history import (
    LEGACY_EVENT_IDS_BY_CURRENT_ID,
    history_event_id,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _cluster_primary_item,
    _cluster_sector,
    display_cluster_section,
    select_telegram_delivery_event_ids,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 12, 8, tzinfo=KST)


def _item(
    title: str,
    *,
    index: int,
    companies: list[str],
    deal_status: str = "process",
    geography: str = "domestic",
    sector: str = "기타",
    stage: str = "진행 중 딜/매각설",
    story_role: str = "transaction",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/aug12-{index}",
            source="example.com",
            published_at=AS_OF + timedelta(minutes=index),
            raw_snippet=title,
            origin="naver_news",
            metadata={"companies": companies},
        ),
        stage=stage,
        sector=sector,
        confidence="보통",
        score=40 + index,
        summary=title,
        event_type="mna",
        deal_status=deal_status,
        control_effect="control_transfer",
        geography=geography,
        story_role=story_role,
    )


def _extracted_item(
    title: str,
    snippet: str,
    *,
    index: int,
    control_effect: str = "control_transfer",
) -> ClassifiedItem:
    news = NewsItem(
        title=title,
        url=f"https://example.com/aug12-extracted-{index}",
        source="example.com",
        published_at=AS_OF + timedelta(minutes=index),
        raw_snippet=snippet,
        origin="naver_news",
        metadata={},
    )
    attach_companies(news)
    return ClassifiedItem(
        item=news,
        stage="진행 중 딜/매각설",
        sector="부동산/물류",
        confidence="보통",
        score=80 + index,
        summary=title,
        event_type="mna",
        deal_status="process",
        control_effect=control_effect,
        geography="domestic",
        story_role="transaction",
    )


class August12EventSelectionTest(unittest.TestCase):
    def test_hanwha_austal_articles_form_one_crossborder_industrial_event(self) -> None:
        items = [
            _item(
                "한화 ‘1.7조 베팅’ 오스탈USA 인수 추진… 美핵잠 시장 정조준",
                index=1,
                companies=["오스탈USA"],
                sector="제조/산업재",
            ),
            _item(
                "한화 ‘오스탈 USA’ 1.7조원에 인수 추진… 美함정시장 정조준",
                index=2,
                companies=[],
                sector="테크/AI/SW",
            ),
            _item(
                "한화, 1조7천억 규모 '오스탈USA' 인수 추진. 美 방산 직접 진출",
                index=3,
                companies=["한화", "오스탈USA"],
                geography="cross_border",
            ),
            _item(
                "한화, 오스탈 USA 인수 추진…미국 조선·방산 시장 입지 확대 노린다",
                index=4,
                companies=["한화"],
            ),
            _item(
                "한화, '1조7000억 원 규모' 오스탈 USA 인수 추진…美 핵잠수함 밸류체인",
                index=5,
                companies=["한화"],
                geography="cross_border",
            ),
            _item(
                "한화, 오스탈USA 인수 추진…美군함 건조가능 조선소 확보 나서",
                index=6,
                companies=["한화", "오스탈USA"],
                geography="cross_border",
            ),
            _item(
                "한화, 미 군함 건조하는 '오스탈USA' 인수 추진… 마스가 정점 향한다",
                index=7,
                companies=["한화"],
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(
            history_event_id(cluster),
            "event:alias:한화오스탈usa|acquisition",
        )
        self.assertEqual(
            display_cluster_section(cluster),
            "M&A · 한국 연계 크로스보더",
        )
        self.assertEqual(
            _cluster_sector(cluster, _cluster_primary_item(cluster)),
            "제조/산업재",
        )
        self.assertTrue(
            {
                "event:ownership-transfer:오스탈usa",
                "event:ownership-transfer:한화",
                "event:article:7cba1b7d05b86e5f8c5dfbe5",
            }.issubset(
                set(
                    LEGACY_EVENT_IDS_BY_CURRENT_ID[
                        "event:alias:한화오스탈usa|acquisition"
                    ]
                )
            )
        )

    def test_lotte_rental_restart_merges_but_signed_contract_is_representative(self) -> None:
        signed = _item(
            "롯데, TPG와 '1조 3105억원 규모' 롯데렌탈 매각 본계약 체결",
            index=1,
            companies=["롯데렌탈", "TPG"],
            deal_status="signed",
            geography="inbound",
            stage="확정 딜/공시",
        )
        prior_failure_recap = _item(
            "‘매각 불발’ 석달 만에 새 주인 찾은 롯데렌탈…롯데, 1.3조 확보",
            index=2,
            companies=["롯데", "롯데렌탈"],
            deal_status="failed",
        )
        vague_restart = _item(
            "롯데 '1조3000억' 현금 확보 나선다... 렌터카 1위 매각 재시동",
            index=3,
            companies=["1위"],
            sector="부동산/물류",
        )

        clusters = cluster_items([signed, prior_failure_recap, vague_restart])

        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(
            history_event_id(cluster),
            "event:alias:롯데렌탈tpg|acquisition",
        )
        self.assertIs(cluster.representative, signed)
        self.assertIn(
            "event:ownership-transfer:1위",
            LEGACY_EVENT_IDS_BY_CURRENT_ID[history_event_id(cluster)],
        )

    def test_background_snippet_cannot_hijack_austal_or_lotte_alias(self) -> None:
        unrelated_hanwha = _item(
            "한화, ABC조선 인수 추진",
            index=301,
            companies=["한화", "ABC조선"],
        )
        unrelated_hanwha.item.raw_snippet = "한화는 오스탈 USA 인수도 추진 중이다."
        unrelated_lotte = _item(
            "롯데, 시티호텔 매각 추진",
            index=302,
            companies=["롯데", "시티호텔"],
        )
        unrelated_lotte.item.raw_snippet = "TPG는 기존에 롯데렌탈 인수를 추진했다."

        clusters = cluster_items([unrelated_hanwha, unrelated_lotte])
        event_ids = {history_event_id(cluster) for cluster in clusters}

        self.assertNotIn("event:alias:한화오스탈usa|acquisition", event_ids)
        self.assertNotIn("event:alias:롯데렌탈tpg|acquisition", event_ids)

    def test_norang_brand_owner_and_adviser_led_titles_form_one_target_event(self) -> None:
        items = [
            _extracted_item(
                "노랑통닭 재매각 시동…BDA파트너스 주관사 선정",
                "노랑푸드는 매각 주관사로 BDA파트너스를 선정했다.",
                index=401,
            ),
            _extracted_item(
                "노랑푸드, 노랑통닭 매각 재추진…BDA파트너스 주관",
                "노랑통닭의 새 주인 찾기에 다시 나섰다.",
                index=402,
            ),
            _extracted_item(
                "BDA파트너스, 노랑통닭 재매각 주관사로 선정",
                "매각 대상은 노랑푸드가 운영하는 노랑통닭이다.",
                index=403,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:노랑통닭매각|acquisition",
        )
        for item in items:
            self.assertNotIn("BDA파트너스", item.item.metadata.get("companies", []))
            self.assertIn("노랑통닭", item.item.metadata.get("companies", []))

    def test_norang_adviser_does_not_merge_another_restaurant_sale(self) -> None:
        norang = _extracted_item(
            "노랑통닭 재매각 시동…BDA파트너스 주관사 선정",
            "노랑푸드는 매각 주관사로 BDA파트너스를 선정했다.",
            index=404,
        )
        unrelated = _extracted_item(
            "BDA파트너스, 치킨플러스 매각 주관사로 선정",
            "치킨플러스 매각 절차를 자문한다.",
            index=405,
        )

        clusters = cluster_items([norang, unrelated])

        self.assertEqual(len(clusters), 2)
        self.assertNotIn("BDA파트너스", unrelated.item.metadata.get("companies", []))
        self.assertEqual(
            sum(
                history_event_id(cluster)
                == "event:alias:노랑통닭매각|acquisition"
                for cluster in clusters
            ),
            1,
        )

    def test_hline_direction_and_name_variants_form_one_asset_event(self) -> None:
        items = [
            _extracted_item(
                "'8300억 빅딜' 에이치라인해운, SW해운에 석탄 수송 사업부 넘긴다",
                "에이치라인해운이 SW해운에 석탄 수송 사업부를 8291억원에 양도한다.",
                index=411,
                control_effect="business_transfer",
            ),
            _extracted_item(
                "SW해운, 에이치라인해운 석탄운송사업 8291억원에 인수",
                "에이치라인해운의 석탄 운송 사업을 넘겨받는다.",
                index=412,
                control_effect="business_transfer",
            ),
            _extracted_item(
                "H-Line Shipping, SW Shipping에 석탄전용선 사업부 양도",
                "SW해운이 약 8300억원에 해당 사업을 양수한다.",
                index=413,
                control_effect="business_transfer",
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:에이치라인sw석탄수송사업|acquisition",
        )
        for item in items:
            self.assertEqual(
                item.item.metadata.get("transaction_party_roles"),
                {
                    "seller": ["에이치라인해운"],
                    "buyer": ["SW해운"],
                    "target": ["석탄 수송 사업부"],
                },
            )

    def test_hline_same_parties_different_asset_does_not_overmerge(self) -> None:
        coal = _extracted_item(
            "에이치라인해운, SW해운에 석탄 수송 사업부 매각",
            "석탄 운송 사업을 양도한다.",
            index=414,
            control_effect="business_transfer",
        )
        lng = _extracted_item(
            "에이치라인해운, SW해운에 LNG 운송 사업부 매각",
            "LNG 운송 사업을 양도한다.",
            index=415,
            control_effect="business_transfer",
        )

        clusters = cluster_items([coal, lng])

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            sum(
                history_event_id(cluster)
                == "event:alias:에이치라인sw석탄수송사업|acquisition"
                for cluster in clusters
            ),
            1,
        )

    def test_roundup_does_not_displace_concrete_domestic_deal_at_cap(self) -> None:
        concrete = [
            _item(
                f"기업{i}, 대상기업{i} 인수 본계약 체결",
                index=i,
                companies=[f"기업{i}", f"대상기업{i}"],
                deal_status="signed",
                stage="확정 딜/공시",
            )
            for i in range(1, 41)
        ]
        roundup = _item(
            "보험사 M&A 판 커졌다…KDB·예별·롯데 다음 타자는",
            index=100,
            companies=["보험사시장"],
            deal_status="announced",
            story_role="roundup",
        )
        clusters = [
            IssueCluster(key=f"manual-{i}", representative=item, items=[item])
            for i, item in enumerate([*concrete, roundup])
        ]
        candidate_ids = [history_event_id(cluster) for cluster in clusters]

        selected = set(
            select_telegram_delivery_event_ids(
                clusters,
                display_event_ids=candidate_ids,
            )
        )

        self.assertEqual(len(selected), 40)
        self.assertNotIn(history_event_id(clusters[-1]), selected)

    def test_attachment_correction_without_visible_delta_is_suppressed(self) -> None:
        correction = _item(
            "그래피 - [첨부정정]주요사항보고서(타법인주식및출자증권양수결정)",
            index=200,
            companies=["그래피"],
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        correction.item.origin = "dart"
        cluster = cluster_items([correction])[0]
        event_id = history_event_id(cluster)
        selected = select_telegram_delivery_event_ids(
            [cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            event_fact_deltas={event_id: ["party:그래피", "stage:confirmed"]},
        )

        self.assertEqual(selected, [])

    def test_attachment_correction_does_not_publish_hidden_party_metadata(self) -> None:
        correction = _item(
            "그래피 - [첨부정정]주요사항보고서(타법인주식및출자증권양수결정)",
            index=201,
            companies=["그래피", "레이"],
            deal_status="announced",
            stage="확정 딜/공시",
            story_role="filing",
        )
        correction.item.origin = "dart"
        cluster = cluster_items([correction])[0]
        event_id = history_event_id(cluster)

        selected = select_telegram_delivery_event_ids(
            [cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: ["party:레이"]},
        )

        # An extracted company name alone does not establish a changed
        # counterparty, and this generic filing title does not expose it.
        self.assertEqual(selected, [])


if __name__ == "__main__":
    unittest.main()
