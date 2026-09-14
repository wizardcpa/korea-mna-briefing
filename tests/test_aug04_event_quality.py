from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.renderers import _transaction_amount, render_telegram


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    index: int,
    snippet: str | None = None,
    metadata: dict | None = None,
):
    item = NewsItem(
        title=title,
        url=f"https://example.com/aug04-{index}",
        source="example.com",
        published_at=datetime(2026, 8, 4, 7, tzinfo=KST)
        + timedelta(minutes=index),
        raw_snippet=snippet if snippet is not None else title,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


def _briefing(items):
    return Briefing(
        generated_at=datetime(2026, 8, 3, 23, tzinfo=timezone.utc),
        items=list(items),
        top_items=[],
    )


class August04EventQualityTest(unittest.TestCase):
    def test_korail_sr_approval_variants_form_one_event(self) -> None:
        items = [
            _classified(
                "코레일·SR 기업결합 최종 승인…통합앱 '코레일+'도 출시",
                index=1,
            ),
            _classified(
                "공정위, 코레일-SR 기업결합 승인…KTX 요금 3년간 SRT 수준",
                index=2,
            ),
        ]

        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertTrue(event_id.startswith("event:regulatory:"), event_id)
        self.assertIn("코레일", event_id)
        self.assertIn("sr", event_id)
        self.assertIn("status:regulatory-approved", material_event_facts(clusters[0]))

    def test_tax_reform_articles_group_by_subtopic(self) -> None:
        titles = [
            "[세법개정안] 주가 누르기 꼼수 막는다…상속·증여세 평가 강화",
            "상속·증여세 줄이는 ‘주가 누르기’ 막는다…대상 기업 200여개 추산",
            "주가 눌러 상속세 줄이는 기업에 할증 과세",
            "[세제개편] 가업승계 대수술…'편법 상속' 막고 제3자 승계도 지원",
            "[2026 세제개편]'꼼수 절세' 가업상속공제, 인정기준 10년→30년 강화",
            "[2026 세제개편안] 가업상속공제 최대 1000억…30년 경영·10년 사후관리",
            "[2026 세제개편안] 재계 숙원 상속세율 완화 또 무산",
        ]
        clusters = cluster_items(
            [_classified(title, index=10 + index) for index, title in enumerate(titles)]
        )

        self.assertEqual(len(clusters), 3)
        self.assertEqual(
            {history_event_id(cluster) for cluster in clusters},
            {
                "event:policy:tax-reform:2026:business-succession-deduction",
                "event:policy:tax-reform:2026:inheritance-tax-rate",
                "event:policy:tax-reform:2026:inheritance-valuation",
            },
        )
        self.assertTrue(
            all("policy-status:proposal" in material_event_facts(cluster) for cluster in clusters)
        )

    def test_company_and_successor_identity_merges_succession_followups(self) -> None:
        items = [
            _classified(
                "토니모리, 주가 저점 타고 승계 쾌속…'2세' 배진형 최대주주로",
                index=20,
                metadata={"companies": ["토니모리", "배진형"]},
            ),
            _classified(
                "토니모리 오너家, 지분이동·자금흐름 동시포착…배진형 대표, 지분 확대",
                index=21,
                metadata={"companies": ["토니모리", "배진형"]},
            ),
            _classified(
                "승계 발판 완성한 LX그룹…구형모號, 미래 먹거리 증명 과제로",
                index=22,
                metadata={"companies": ["LX그룹", "구형모"]},
            ),
            _classified(
                "지분 승계 마침표 찍은 LX…구형모, 내부지원 조직 성과 넘어 경영능력",
                index=23,
                metadata={"companies": ["LX", "구형모"]},
            ),
        ]
        clusters = cluster_items(items)

        self.assertEqual(sorted(len(cluster.items) for cluster in clusters), [2, 2])
        event_ids = {history_event_id(cluster) for cluster in clusters}
        self.assertTrue(any("토니모리:succession:배진형" in value for value in event_ids))
        self.assertTrue(any("lx:succession:구형모" in value for value in event_ids))

    def test_fund_closing_is_financing_not_deal_completion_or_price(self) -> None:
        item = _classified(
            "VIG파트너스, 5호펀드 7000억 '우여곡절' 클로징…율곡 인수에 투입",
            index=30,
            snippet=(
                "VIG파트너스가 5호 블라인드펀드를 7000억원 규모로 "
                "결성했다. 율곡 인수전 주관사와 협의를 거쳐 조성 자금이 "
                "경영권 인수에 투입된다."
            ),
            metadata={
                "companies": ["VIG파트너스", "율곡"],
                "geography": "domestic",
            },
        )
        cluster = cluster_items([item])[0]
        facts = material_event_facts(cluster)
        text = render_telegram(_briefing([item]))

        self.assertEqual(item.event_type, "mna", item)
        self.assertEqual(item.geography, "domestic", item)
        self.assertIn("vig파트너스", history_event_id(cluster))
        self.assertIn("율곡", history_event_id(cluster))
        self.assertNotIn("status:completed", facts)
        self.assertFalse(any(fact.startswith("price:") for fact in facts), facts)
        self.assertTrue(any(fact.startswith("fund-size:") for fact in facts), facts)
        self.assertEqual(_transaction_amount(item), "펀드 결성액 7,000억 원")
        self.assertIn("7000억", text)
        self.assertIn("클로징", text)
        self.assertNotIn("\n- 인수 재원 확보", text)
        self.assertNotIn("\n- 거래 종결", text)
        self.assertEqual(_select_top_items([item], 3), [])

    def test_financing_barrier_amount_is_not_price_or_core_materiality(self) -> None:
        item = _classified(
            "퀸잇은 날았는데…라포랩스, SK스토아 인수 향한 1100억 ‘재무 벽’ 넘을까",
            index=40,
        )
        facts = material_event_facts(cluster_items([item])[0])

        self.assertTrue(is_relevant(item.item, item))
        self.assertFalse(any(fact.startswith("price:") for fact in facts), facts)
        self.assertEqual(_transaction_amount(item), "")
        self.assertEqual(_select_top_items([item], 3), [])

    def test_market_interest_is_observation_while_seller_process_is_progress(self) -> None:
        interest = _classified(
            "'매각 7수' KDB생명에 쏠리는 관심…삼성·한화·교보가 주목하는 이유",
            index=50,
            snippet=(
                "KDB생명 인수전을 두고 삼성생명과 한화생명, 교보생명이 "
                "잠재 인수 후보로 거론된다."
            ),
            metadata={"geography": "domestic"},
        )
        sale_process = _classified(
            "롯데카드 매각 다시 속도…인수자 금융지주·카카오뱅크 거론",
            index=51,
            snippet="롯데카드 매각 추진 절차가 다시 속도를 내고 있다.",
            metadata={"geography": "domestic"},
        )
        explicit_bidder_process = _classified(
            "한빛금융, KDB생명 인수 추진…시장 관심이 쏠리는 이유",
            index=52,
            metadata={"geography": "domestic"},
        )

        self.assertEqual(interest.deal_status, "rumor")
        self.assertEqual(sale_process.deal_status, "process")
        self.assertEqual(explicit_bidder_process.deal_status, "process")
        self.assertEqual(interest.event_type, "mna", interest)
        self.assertEqual(sale_process.event_type, "mna", sale_process)
        self.assertIn("관심", render_telegram(_briefing([interest])))
        self.assertIn("매각", render_telegram(_briefing([sale_process])))

    def test_non_event_governance_features_are_excluded(self) -> None:
        titles = [
            "이익 16% 줄었는데 배당 131% 늘린 에스엘…오너 일가에 753억원",
            "[핀포인트] [코메론] 강동헌의 승계 딜레마…주가 낮춰야 유리",
            "[공익과 사익 경계선-②] '학교 돈으로 오너 지켰나'…정석인하학원",
        ]
        items = [
            _classified(title, index=60 + index)
            for index, title in enumerate(titles)
        ]

        self.assertTrue(
            all(not is_relevant(item.item, item) for item in items),
            [(item.item.title, item.stage, item.tags) for item in items],
        )


if __name__ == "__main__":
    unittest.main()
