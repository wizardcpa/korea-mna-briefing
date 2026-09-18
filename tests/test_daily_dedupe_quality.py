from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_debug
from newsclipper.models import NewsItem


def _item(
    title: str,
    snippet: str = "",
    *,
    index: int,
    origin: str = "naver_news",
    metadata: dict | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/july24/{index}",
        source="OpenDART" if origin == "dart" else "example.com",
        published_at=datetime(2026, 7, 24, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin=origin,
        metadata=dict(metadata or {}),
    )


def _classified(*args, **kwargs):
    return classify_item(_item(*args, **kwargs), load_queries())


class DailyGlobalDedupeTest(unittest.TestCase):
    def test_kcc_lotte_building_materials_bids_form_one_event(self) -> None:
        items = [
            _classified(
                "KCC글라스, 롯데 건자재 사업부 인수 참전",
                "KCC글라스가 롯데케미칼 건자재사업부 매각 예비입찰에 참여했다.",
                index=1,
            ),
            _classified(
                "롯데케미칼 건자재사업부 인수에 KCC 등 3~4곳 참여[시그널]",
                "롯데케미칼 건자재사업부 인수전 예비입찰에 KCC글라스가 참여했다.",
                index=2,
            ),
        ]

        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:kcc롯데건자재|acquisition",
        )

    def test_sk_signet_core_and_body_cards_form_one_event(self) -> None:
        items = [
            _classified(
                "SK, SK시그넷 공개매수 추진…취득 목적은?",
                index=3,
            ),
            _classified(
                "SK㈜, SK시그넷 상장폐지·매각 결정…소액주주 주식 공개매수",
                index=4,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertEqual(event_id, "event:alias:sksk시그넷|take-private")
        self.assertNotIn("소액주주", event_id)
        self.assertNotIn("공개매수개시일", event_id)

    def test_donga_pharm_news_and_dart_form_one_merger_event(self) -> None:
        parties = ["동아쏘시오홀딩스", "내역", "동아제약"]
        items = [
            _classified(
                "동아쏘시오홀딩스, 동아제약 흡수 합병 결정",
                index=5,
            ),
            _classified(
                "동아쏘시오홀딩스, 동아제약 흡수합병 결정…지주사 체제 전환 가속",
                index=6,
            ),
            _classified(
                "동아쏘시오홀딩스 - 주요사항보고서(회사합병결정)",
                "동아제약을 피합병회사로 하는 흡수합병 결정",
                index=7,
                origin="dart",
                metadata={
                    "transaction_type": "merger",
                    "transaction_parties": parties,
                },
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertEqual(
            event_id,
            "event:deal:동아쏘시오홀딩스|동아제약|merger",
        )
        self.assertNotIn("내역", event_id)
        self.assertNotIn("흡수", event_id)

    def test_dts_ipo_variants_use_the_issuer_not_the_investor(self) -> None:
        items = [
            _classified(
                "SBI인베스트먼트 투자한 디티에스, IPO 본격화",
                index=8,
            ),
            _classified(
                "폐열·수소까지 품은 '디티에스'…SBI인베스트먼트, 투자사 IPO 시동",
                index=9,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertEqual(event_id, "event:capital-market:디티에스:ipo")
        self.assertNotIn("sbi인베스트먼트", event_id)
        self.assertNotIn("폐열", event_id)

    def test_osko_governance_followups_form_one_event(self) -> None:
        items = [
            _classified(
                "김성연, 오스코텍 최대주주로…지배구조 새 변수",
                index=10,
            ),
            _classified(
                "오스코텍, 지분 상속 마무리…창업주 아들 최대주주",
                index=11,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)

    def test_aprilbio_news_and_investor_filing_form_one_funding_event(self) -> None:
        items = [
            _classified(
                "에이프릴바이오, TKG태광·IMM인베스트먼트서 투자 유치 완료",
                index=12,
            ),
            _classified(
                "티케이지휴켐스 - [기재정정]타법인주식및출자증권취득결정",
                "에이프릴바이오 지분 취득 결정",
                index=13,
                origin="dart",
                metadata={
                    "transaction_type": "acquisition",
                    "transaction_parties": ["티케이지휴켐스", "에이프릴바이오"],
                    "transaction_party_roles": {"target": ["에이프릴바이오"]},
                },
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:funding:에이프릴바이오",
        )

    def test_role_words_and_sentence_fragments_are_not_transaction_parties(self) -> None:
        item = _classified(
            "동아쏘시오홀딩스 - 주요사항보고서(회사합병결정)",
            "동아제약과 합병",
            index=14,
            origin="dart",
            metadata={
                "transaction_type": "merger",
                "transaction_parties": [
                    "동아쏘시오홀딩스",
                    "동아제약",
                    "EU",
                    "없이",
                    "매칭부터",
                    "내역",
                    "공개매수개시일",
                    "소액주주",
                ],
            },
        )

        entities = issue_debug(item)["canonical_entities"]

        self.assertEqual(set(entities), {"동아쏘시오홀딩스", "동아제약"})

    def test_distinct_dl_group_asset_sales_remain_separate(self) -> None:
        items = [
            _classified(
                "DL그룹, 카리플렉스 매각 추진",
                index=15,
            ),
            _classified(
                "DL그룹, DL모터스 매각 추진",
                index=16,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {history_event_id(cluster) for cluster in clusters},
            {
                "event:alias:dl그룹카리플렉스|acquisition",
                "event:alias:dl그룹dl모터스|acquisition",
            },
        )

    def test_previous_day_kopti_brism_funding_variants_form_one_event(self) -> None:
        titles = [
            "브리즘 운영사 콥틱, 100억 원 규모 프리 IPO 투자 유치 완료",
            "'브리즘' 운영사 콥틱, 100억원 프리 IPO 유치…상장 준비 탄력",
            "퍼스널 아이웨어 '브리즘' 운영사 콥틱, 100억 원 규모 프리 IPO 투자 유치",
            "하버드도 반한 K-안경혁신 '브리즘', 100억 규모 프리IPO 유치",
        ]
        items = [_classified(title, index=20 + index) for index, title in enumerate(titles)]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:funding:콥틱:round:pre-ipo",
        )

    def test_previous_day_paramount_warner_spelling_variants_form_one_event(self) -> None:
        items = [
            _classified(
                "파라마운트, 워너브러더스 163조 원 인수…EU 조건부 승인",
                index=30,
            ),
            _classified(
                "EU, 파라마운트의 워너브라더스 인수 조건부 승인",
                index=31,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:deal:워너브러더스|파라마운트|acquisition",
        )

    def test_previous_day_sk_stoa_withdrawal_variants_form_one_event(self) -> None:
        items = [
            _classified(
                "라포랩스, SK스토아 인수 승인 신청 취하…새 계약 추진",
                "라포랩스가 SK스토아 인수 승인 신청을 취하하고 새 계약을 추진한다.",
                index=32,
            ),
            _classified(
                'SK스토아 인수 신청 돌연 철회…방미통위 "승인 없이 경영권 행사했는지"',
                "기존 인수 승인 신청 철회와 새 인수 계약 추진에 관한 후속 보도다.",
                index=33,
            ),
        ]

        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:라포랩스sk스토아|acquisition",
        )

    def test_previous_day_artistcompany_news_and_filing_form_one_event(self) -> None:
        items = [
            _classified(
                "아티스트컴퍼니, 영업양수도→주권매매거래 정지",
                index=34,
            ),
            _classified(
                "아티스트컴퍼니 - 주요사항보고서(영업양도결정)",
                index=35,
                origin="dart",
                metadata={"transaction_type": "control-transfer"},
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            clusters[0].key,
            "company:아티스트컴퍼니|control-transfer",
        )

    def test_funding_is_not_merged_with_investee_buying_another_company(self) -> None:
        items = [
            _classified(
                "에이프릴바이오, 300억원 투자 유치 완료",
                index=36,
            ),
            _classified(
                "에이프릴바이오 - 타법인주식및출자증권취득결정",
                "별도회사 뉴바이오 지분 취득",
                index=37,
                origin="dart",
                metadata={
                    "transaction_type": "acquisition",
                    "transaction_parties": ["에이프릴바이오", "뉴바이오"],
                    "transaction_party_roles": {
                        "buyer": ["에이프릴바이오"],
                        "target": ["뉴바이오"],
                    },
                },
            ),
        ]

        self.assertEqual(len(cluster_items(items)), 2)

    def test_same_company_inheritance_and_activism_remain_separate(self) -> None:
        items = [
            _classified(
                "오스코텍, 지분 상속 마무리…창업주 아들 최대주주",
                index=38,
            ),
            _classified(
                "행동주의 펀드, 오스코텍에 주주제안 제출",
                index=39,
                metadata={"companies": ["오스코텍"]},
            ),
        ]

        self.assertEqual(len(cluster_items(items)), 2)

    def test_same_buyer_different_regulatory_deals_remain_separate(self) -> None:
        items = [
            _classified(
                "EU, 삼성의 알파 인수 조건부 승인",
                "삼성과 알파 기업결합을 승인했다.",
                index=40,
                metadata={"companies": ["삼성", "알파"]},
            ),
            _classified(
                "EU, 삼성의 베타 인수 조건부 승인",
                "삼성과 베타 기업결합을 승인했다.",
                index=41,
                metadata={"companies": ["삼성", "베타"]},
            ),
        ]

        self.assertEqual(len(cluster_items(items)), 2)

    def test_new_sk_stoa_bidder_is_not_mapped_to_old_lapolabs_event(self) -> None:
        old_event = _classified(
            "라포랩스, SK스토아 인수 승인 신청 취하",
            index=42,
        )
        new_bidder = _classified(
            "XYZ, SK스토아 인수 승인 신청",
            index=43,
        )

        clusters = cluster_items([old_event, new_bidder])

        self.assertEqual(len(clusters), 2)
        self.assertNotIn(
            "라포랩스sk스토아",
            issue_debug(new_bidder)["aliases"],
        )

    def test_headline_acquisition_beats_funding_language_in_snippet(self) -> None:
        items = [
            _classified(
                "스트라이프, 100억달러 규모에 오픈라우터 인수 추진",
                "스트라이프가 오픈라우터 인수를 추진한다.",
                index=44,
                metadata={"companies": ["스트라이프", "오픈라우터"]},
            ),
            _classified(
                "[AI는 지금] 스트라이프, 오픈라우터 인수 추진…AI 모델 유통시장 판 키운다",
                "오픈라우터는 지난 투자 유치 이후 성장한 AI 기술기업이다.",
                index=45,
                metadata={"companies": ["스트라이프", "오픈라우터"]},
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            {issue_debug(item)["action"] for item in items},
            {"acquisition"},
        )
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:오픈라우터",
        )

    def test_uber_delivery_hero_deal_and_baemin_regulatory_followup_form_one_event(self) -> None:
        items = [
            _classified(
                "우아한형제들, DH 인수한 '우버' 품으로…경쟁 다변화 기로",
                "우버가 딜리버리히어로를 인수하면 배민 운영사 우아한형제들도 함께 편입된다.",
                index=46,
                metadata={"companies": ["우아한형제들", "DH", "우버"]},
            ),
            _classified(
                "우버 22조 배민 인수, 완료는 2027년…공정위 심사 1년 반의 공백",
                "우버의 딜리버리히어로 기업결합 심사가 진행된다.",
                index=47,
                metadata={"companies": ["우버", "배민"]},
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:우버딜리버리히어로|acquisition",
        )

    def test_macquarie_gabia_tender_offer_variants_form_one_event(self) -> None:
        items = [
            _classified(
                '맥쿼리, 가비아 공개매수가 낮다는 지적에 "의미있는 프리미엄"',
                index=48,
                metadata={"companies": ["맥쿼리", "가비아", "미리캐피탈"]},
            ),
            _classified(
                "맥쿼리운용, “주당 4만8000원 가이바 공개매수가 적정”",
                index=49,
                metadata={"companies": ["맥쿼리운용", "가이바", "얼라인파트너스"]},
            ),
            _classified(
                "맥쿼리 \"가비아 4만8000원은 충분한 프리미엄\"…공개매수가격 저평가 주장 반박",
                index=50,
                metadata={"companies": ["개방형", "미리캐피탈"]},
            ),
            _classified(
                "희한한 '롤오버 공개매수'…가비아 대주주의 계획은 성공할 수 있을까",
                "맥쿼리자산운용의 가비아 공개매수 구조를 분석했다.",
                index=51,
                metadata={"companies": ["롤오버", "맥쿼리자산운용"]},
            ),
            _classified(
                "얼라인 “가비아 공개매수, 가격 아닌 절차 문제”…맥쿼리에 재반박",
                index=52,
                metadata={"companies": ["가비아", "맥쿼리자산운용", "얼라인파트너스"]},
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:가비아",
        )
        self.assertTrue(
            all(
                issue_debug(item)["aliases"] == []
                for item in items
            )
        )
        self.assertEqual(
            {issue_debug(item)["action"] for item in items},
            {"acquisition"},
        )

    def test_macquarie_tender_offers_for_different_targets_remain_separate(self) -> None:
        items = [
            _classified(
                "맥쿼리, 알파 공개매수 추진",
                index=53,
                metadata={"companies": ["맥쿼리", "알파"]},
            ),
            _classified(
                "맥쿼리, 베타 공개매수 추진",
                index=54,
                metadata={"companies": ["맥쿼리", "베타"]},
            ),
        ]

        self.assertEqual(len(cluster_items(items)), 2)

    def test_donga_merger_headline_beats_capital_market_language_in_snippet(self) -> None:
        items = [
            _classified(
                "동아쏘시오홀딩스, 100% 자회사 동아제약 흡수 합병 결정",
                "비상장 자회사를 흡수합병해 사업지주회사 체제를 강화한다.",
                index=55,
                metadata={"companies": ["동아쏘시오홀딩스", "동아제약"]},
            ),
            _classified(
                "동아쏘시오홀딩스-동아제약 합병 결정",
                index=56,
                metadata={"companies": ["동아쏘시오홀딩스", "동아제약"]},
            ),
            _classified(
                "동아쏘시오홀딩스, 동아제약 흡수합병…해외진출·신사업 투자 확대",
                index=57,
                metadata={"companies": ["동아쏘시오홀딩스", "동아제약"]},
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            {issue_debug(item)["action"] for item in items},
            {"merger"},
        )
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:deal:동아쏘시오홀딩스|동아제약|merger",
        )

    def test_only_confirmed_dabolink_terra_filings_form_one_event(self) -> None:
        items = [
            _classified(
                "테라사이언스 - [기재정정]타법인주식및출자증권처분결정",
                index=57,
                origin="dart",
                metadata={
                    "transaction_type": "control-transfer",
                    "transaction_parties": ["테라사이언스", "다보링크"],
                    "transaction_party_roles": {"target": ["다보링크"]},
                },
            ),
            _classified(
                "테라사이언스 - [기재정정]주요사항보고서(타법인주식및출자증권양도결정)",
                index=58,
                origin="dart",
                metadata={
                    "transaction_type": "control-transfer",
                    "transaction_parties": ["테라사이언스", "양수도주식수"],
                    "transaction_party_roles": {"target": ["양수도주식수"]},
                },
            ),
            _classified(
                "다보링크 - [기재정정]최대주주변경을수반하는주식양수도계약체결",
                index=59,
                origin="dart",
                metadata={
                    "transaction_type": "control-transfer",
                    "transaction_parties": ["다보링크", "엠피에스인베스트", "테라사이언스"],
                    "transaction_party_roles": {
                        "buyer": ["엠피에스인베스트"],
                        "seller": ["테라사이언스"],
                    },
                },
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 2)
        confirmed = next(cluster for cluster in clusters if items[2] in cluster.items)
        self.assertEqual({item.item.url for item in confirmed.items}, {items[0].item.url, items[2].item.url})
        unproved = next(cluster for cluster in clusters if items[1] in cluster.items)
        self.assertEqual(unproved.items, [items[1]])
        self.assertNotIn(
            "양수도주식수",
            issue_debug(items[1])["canonical_entities"],
        )
        self.assertEqual(
            history_event_id(confirmed),
            "event:deal:다보링크|테라사이언스|acquisition",
        )

    def test_explicit_headline_transaction_beats_future_ipo_plan(self) -> None:
        cases = [
            (
                _classified(
                    "알파, 베타 흡수합병 결정…합병법인 IPO도 추진",
                    index=60,
                    metadata={"companies": ["알파", "베타"]},
                ),
                "merger",
            ),
            (
                _classified(
                    "알파, 베타 인수 완료…내년 IPO 추진",
                    index=61,
                    metadata={"companies": ["알파", "베타"]},
                ),
                "acquisition",
            ),
            (
                _classified(
                    "알파, 100억 투자유치…내년 IPO 추진",
                    index=62,
                    metadata={"companies": ["알파"]},
                ),
                "startup-funding",
            ),
        ]

        for item, expected_action in cases:
            with self.subTest(title=item.item.title):
                self.assertEqual(issue_debug(item)["action"], expected_action)

        self.assertEqual(
            history_event_id(cluster_items([cases[0][0]])[0]),
            "event:deal:베타|알파|merger",
        )
        self.assertEqual(
            history_event_id(cluster_items([cases[1][0]])[0]),
            "event:deal:베타|알파|acquisition",
        )
        self.assertTrue(
            cluster_items([cases[2][0]])[0].key.startswith("funding:알파")
        )

    def test_action_before_target_tender_offers_use_structured_target(self) -> None:
        items = [
            _classified(
                "맥쿼리, 공개매수로 알파 경영권 확보",
                index=63,
                metadata={
                    "companies": ["맥쿼리", "알파"],
                    "transaction_party_roles": {"target": ["알파"]},
                },
            ),
            _classified(
                "맥쿼리, 공개매수로 베타 경영권 확보",
                index=64,
                metadata={
                    "companies": ["맥쿼리", "베타"],
                    "transaction_party_roles": {"target": ["베타"]},
                },
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {history_event_id(cluster) for cluster in clusters},
            {
                "event:ownership-transfer:알파",
                "event:ownership-transfer:베타",
            },
        )

    def test_action_before_target_tender_offer_works_without_roles(self) -> None:
        item = _classified(
            "맥쿼리, 공개매수로 알파 경영권 확보",
            index=65,
            metadata={"companies": ["맥쿼리", "알파"]},
        )

        self.assertEqual(
            history_event_id(cluster_items([item])[0]),
            "event:ownership-transfer:알파",
        )

    def test_current_hyundai_boston_dynamics_acquisition_beats_stake_alias(self) -> None:
        item = _classified(
            "현대차, 보스턴다이나믹스 인수 완료",
            index=66,
            metadata={"companies": ["현대차", "보스턴다이나믹스"]},
        )

        self.assertEqual(issue_debug(item)["action"], "acquisition")
        self.assertEqual(
            history_event_id(cluster_items([item])[0]),
            "event:alias:현대차보스턴다이나믹스|acquisition",
        )

    def test_general_uber_baemin_regulation_is_not_the_dh_acquisition(self) -> None:
        acquisition = _classified(
            "우버 22조 배민 인수, 완료는 2027년…공정위 심사",
            "우버의 딜리버리히어로 기업결합 심사가 진행된다.",
            index=67,
            metadata={"companies": ["우버", "배민"]},
        )
        general_regulation = _classified(
            "우버·배민, 플랫폼 규제 기준 강화…공정위 새 심사 지침",
            "플랫폼 사업자에 공통 적용되는 규제 기준을 설명했다.",
            index=68,
            metadata={"companies": ["우버", "배민"]},
        )

        self.assertIn(
            "우버딜리버리히어로",
            issue_debug(acquisition)["aliases"],
        )
        self.assertNotIn(
            "우버딜리버리히어로",
            issue_debug(general_regulation)["aliases"],
        )
        self.assertEqual(len(cluster_items([acquisition, general_regulation])), 2)


if __name__ == "__main__":
    unittest.main()
