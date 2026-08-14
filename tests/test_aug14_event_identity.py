from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.company_extractor import attach_companies
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_key
from newsclipper.models import ClassifiedItem, NewsItem


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 14, 8, 10, tzinfo=KST)


def _classified(
    title: str,
    *,
    index: int,
    stage: str = "진행 중 딜/매각설",
    event_type: str = "mna",
    control_effect: str = "control_transfer",
    companies: list[str] | None = None,
    snippet: str | None = None,
) -> ClassifiedItem:
    metadata = {"companies": companies} if companies is not None else {}
    news = NewsItem(
        title=title,
        url=f"https://example.com/aug14-identity-{index}",
        source="example.com",
        published_at=AS_OF + timedelta(minutes=index),
        raw_snippet=snippet or title,
        origin="naver_news",
        metadata=metadata,
    )
    attach_companies(news)
    return ClassifiedItem(
        item=news,
        stage=stage,
        sector="테크/AI/SW",
        confidence="높음",
        score=80 + index,
        summary=title,
        event_type=event_type,
        deal_status="process",
        control_effect=control_effect,
        geography="global",
        story_role="transaction",
    )


class August14EventIdentityTest(unittest.TestCase):
    def test_known_crossborder_deals_receive_structured_party_roles(self) -> None:
        austal = _classified(
            "한화, 오스탈 USA 1.7조원에 인수 추진",
            index=0,
        )
        rental = _classified(
            "롯데, TPG와 1조3105억원 규모 롯데렌탈 매각 본계약 체결",
            index=10,
        )

        self.assertEqual(
            austal.item.metadata.get("transaction_party_roles"),
            {"buyer": ["한화"], "target": ["오스탈USA"]},
        )
        self.assertEqual(
            rental.item.metadata.get("transaction_party_roles"),
            {
                "buyer": ["TPG"],
                "target": ["롯데렌탈"],
                "seller": ["롯데"],
            },
        )

    def test_passive_target_title_keeps_bilateral_deal_identity(self) -> None:
        buyer_led = _classified(
            "블랙스톤, 퓨트로닉 인수 확정",
            index=20,
            companies=["블랙스톤", "퓨트로닉"],
        )
        target_led = _classified(
            "퓨트로닉, 블랙스톤에 인수 완료",
            index=21,
            companies=["퓨트로닉", "블랙스톤"],
        )

        buyer_id = history_event_id(cluster_items([buyer_led])[0])
        target_id = history_event_id(cluster_items([target_led])[0])

        self.assertEqual(
            buyer_id,
            "event:deal:블랙스톤|퓨트로닉|acquisition",
        )
        self.assertEqual(target_id, buyer_id)

    def test_product_led_graphy_title_extracts_investee_and_merges_round(self) -> None:
        standard = _classified(
            "그래파이, 170억원 시리즈 A 투자 유치",
            index=1,
            stage="VC/스타트업 투자",
            event_type="funding",
            control_effect="non_control",
        )
        product_led = _classified(
            "그래프·벡터·관계형 DB 한 엔진에…그래파이, 170억원 시리즈A",
            index=2,
            stage="VC/스타트업 투자",
            event_type="funding",
            control_effect="non_control",
        )

        self.assertEqual(product_led.item.metadata.get("companies"), ["그래파이"])
        self.assertEqual(issue_key(standard), "funding:그래파이")
        self.assertEqual(issue_key(product_led), "funding:그래파이")

        clusters = cluster_items([standard, product_led])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:funding:그래파이:round:series-a",
        )

    def test_anthropic_decart_name_variants_form_one_acquisition_event(self) -> None:
        items = [
            _classified(
                "앤트로픽, AI 스타트업 '데카르트 AI' 8.5조에 인수 추진",
                index=11,
            ),
            _classified(
                "Anthropic, Decart AI 인수 협상",
                index=12,
            ),
            _classified(
                "앤트로픽, 디카트 인수 추진",
                index=13,
            ),
            _classified(
                "데카르트, 최대 9.9조원 가치로 매각 협상",
                index=14,
            ),
        ]

        self.assertEqual(
            items[0].item.metadata.get("transaction_party_roles"),
            {"buyer": ["앤트로픽"], "target": ["데카르트"]},
        )
        self.assertTrue(
            all(
                issue_key(item) == "alias:앤트로픽데카르트|acquisition"
                for item in items
            )
        )

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 4)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:앤트로픽데카르트|acquisition",
        )

    def test_decart_word_without_transaction_does_not_get_deal_alias(self) -> None:
        commentary = _classified(
            "데카르트 철학으로 살펴본 인공지능의 미래",
            index=15,
            event_type="non_deal",
            control_effect="none",
        )

        self.assertNotIn("앤트로픽데카르트", issue_key(commentary))

    def test_decart_as_buyer_or_parent_seller_does_not_join_anthropic_event(self) -> None:
        decart_as_buyer = _classified(
            "데카르트, 로봇 스타트업 알파 인수 추진",
            index=16,
        )
        decart_selling_subsidiary = _classified(
            "데카르트, 자회사 베타 매각 추진",
            index=17,
        )

        self.assertNotIn("앤트로픽데카르트", issue_key(decart_as_buyer))
        self.assertNotIn(
            "앤트로픽데카르트",
            issue_key(decart_selling_subsidiary),
        )
        self.assertEqual(
            len(cluster_items([decart_as_buyer, decart_selling_subsidiary])),
            2,
        )

    def test_decart_target_grammar_without_named_buyer_joins_sale_event(self) -> None:
        target_led_sale = _classified(
            "데카르트, 최대 9.9조원 가치로 매각 협상",
            index=18,
        )
        object_led_acquisition = _classified(
            "데카르트를 인수 협상 중인 글로벌 AI 기업",
            index=19,
        )

        for item in (target_led_sale, object_led_acquisition):
            self.assertEqual(
                issue_key(item),
                "alias:앤트로픽데카르트|acquisition",
            )

    def test_kdb_passive_target_variants_use_sale_alias(self) -> None:
        items = [
            _classified(
                "'6전7기' KDB생명 새주인에 한투금융, 17조 장기자금 엔진 단다",
                index=21,
            ),
            _classified(
                "한투금융, KDB생명 인수…17조 자산 품고 종합금융그룹 도약",
                index=22,
            ),
            _classified(
                "한국투자금융지주 품에 안긴 KDB생명",
                index=23,
                companies=["한국금융지주", "KDB생명보험"],
            ),
        ]

        self.assertTrue(
            all(issue_key(item) == "alias:kdb생명|acquisition" for item in items)
        )
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:kdb생명|acquisition",
        )

    def test_kdb_as_buyer_and_comparison_snippet_do_not_reuse_sale_alias(self) -> None:
        outbound = _classified(
            "KDB생명, 베트남 보험사 품는다",
            index=24,
            companies=["KDB생명", "베트남보험"],
        )
        unrelated = _classified(
            "알파생명, 베타캐피탈 인수 추진",
            index=25,
            companies=["알파생명", "베타캐피탈"],
            snippet="KDB생명은 한국투자금융지주 품에 안긴 사례로 언급됐다.",
        )

        self.assertNotIn("alias:kdb생명", issue_key(outbound))
        self.assertNotIn("alias:kdb생명", issue_key(unrelated))
        self.assertEqual(len(cluster_items([outbound, unrelated])), 2)

    def test_player_recruitment_scenario_cannot_become_club_deal_identity(self) -> None:
        roster_story = _classified(
            "'베이조스 인수 시나리오 완료되면 4명에 5,777억!' 리버풀 초호화 영입",
            index=31,
            companies=["베이조스", "리버풀"],
            control_effect="non_control",
        )
        real_ownership_rumor = _classified(
            "베이조스, 리버풀 지분 30% 인수 추진",
            index=32,
            companies=["베이조스", "리버풀"],
            control_effect="non_control",
        )

        self.assertTrue(issue_key(roster_story).startswith("url:"))
        self.assertNotEqual(issue_key(roster_story), issue_key(real_ownership_rumor))
        self.assertTrue(
            history_event_id(cluster_items([roster_story])[0]).startswith(
                "event:article:"
            )
        )


if __name__ == "__main__":
    unittest.main()
