from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import (
    canonical_company_name,
    cluster_items,
    issue_key,
)
from newsclipper.models import NewsItem
from newsclipper.renderers import _transaction_amount
from newsclipper.taxonomy import (
    EVENT_MINORITY_EQUITY,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    GEO_INBOUND,
    STATUS_COMPLETED,
)


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    index: int,
    raw_snippet: str | None = None,
    origin: str = "naver_news",
    metadata: dict | None = None,
):
    return classify_item(
        NewsItem(
            title=title,
            url=f"https://example.com/july29-{index}",
            source="OpenDART" if origin == "dart" else "example.com",
            published_at=datetime(2026, 7, 29, 8, tzinfo=KST)
            + timedelta(minutes=index),
            raw_snippet=raw_snippet if raw_snippet is not None else title,
            origin=origin,
            metadata=dict(metadata or {}),
        ),
        load_queries(),
    )


class July29RegressionTest(unittest.TestCase):
    def test_numeric_and_prose_fragments_are_not_company_identities(self) -> None:
        for value in (
            "7개월",
            "9000억원대",
            "대규모",
            "분할",
            "채권",
            "민간",
            "지방금융",
        ):
            with self.subTest(value=value):
                self.assertEqual(canonical_company_name(value), "")

    def test_sk_siltron_same_day_variants_are_one_event(self) -> None:
        items = [
            _classified(
                "최소 5조원대 초대형 M&A 기로...SK실트론 7개월 매각협상 어떤 결과 나...",
                index=1,
            ),
            _classified(
                "SK실트론 매각 협상 장기전 끝?…이번 주 결론 나올까",
                index=2,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:sk실트론매각|acquisition",
        )

    def test_cj_starch_sale_variants_are_one_event(self) -> None:
        items = [
            _classified(
                'CJ제일제당, 전분당 사업 매각 추진..."미래 혁신 차원"',
                index=3,
            ),
            _classified(
                "CJ제일제당, 전분당 사업부 분할 매각 추진…“여러 옵션 검토 중”",
                index=4,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:cj제일제당전분당매각|acquisition",
        )

    def test_toss_payments_merger_variants_are_one_event(self) -> None:
        items = [
            _classified(
                '토스, 자회사 토스페이먼츠 흡수합병…"경영 효율성 증대"',
                index=5,
            ),
            _classified(
                "토스, 토스페이먼츠 흡수합병 추진…11월 30일 완료 예정",
                index=6,
            ),
            _classified(
                "비바리퍼블리카 - 주요사항보고서(회사합병결정)",
                index=60,
                origin="dart",
                metadata={"companies": ["비바리퍼블리카"]},
            ),
        ]
        items[-1].item.url = (
            "https://dart.fss.or.kr/dsaf001/main.do?"
            "rcpNo=20260728000491"
        )

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 3)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:토스토스페이먼츠합병|merger",
        )

    def test_bnk_jb_opposition_and_board_outcome_share_one_event(self) -> None:
        items = [
            _classified(
                "지방금융, 상반기 실적 뒷걸음...BNK·JB 합병 무산 속 경쟁력 고심",
                index=7,
            ),
            _classified(
                "“행동주의 펀드, BNK·JB 합병 시도 중단해야”",
                index=8,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:bnkjb합병|merger",
        )

    def test_fifa_subsidiary_stake_sale_is_one_event_across_taxonomies(self) -> None:
        items = [
            _classified(
                "“FIFA, 월드컵 운영 자회사 설립 후 지분 매각 추진…UEFA 반발”",
                index=9,
            ),
            _classified(
                '"FIFA, 월드컵 운영 자회사 세워 민간에 지분 매각 추진"',
                index=10,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            {item.event_type for item in clusters[0].items},
            {EVENT_MINORITY_EQUITY},
        )
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:fifa월드컵자회사|strategic-stake",
        )

    def test_doosan_tower_headline_is_not_k_twin_tower_background(self) -> None:
        item = _classified(
            "이지스자산운용, 동대문 두산타워 9000억원대 인수...1년 만에 다시 품었...",
            index=11,
            raw_snippet=(
                "이지스자산운용은 앞서 케이트윈타워 인수에도 참여했다. "
                "이번에는 두산타워 거래를 마쳤다."
            ),
        )

        self.assertEqual(issue_key(item), "alias:이지스두산타워|acquisition")

    def test_two_sides_of_same_dart_merger_share_one_event(self) -> None:
        rftech = _classified(
            "알에프텍 - [기재정정]주요사항보고서(회사합병결정)",
            index=12,
            origin="dart",
            metadata={
                "companies": ["알에프텍", "에코볼트"],
                "transaction_parties": ["알에프텍", "에코볼트"],
                "transaction_party_roles": {
                    "buyer": ["알에프텍"],
                    "target": ["에코볼트"],
                },
                "transaction_type": "merger",
            },
        )
        ecovolt = _classified(
            "에코볼트 - [기재정정]주요사항보고서(회사합병결정)",
            index=13,
            origin="dart",
            metadata={
                "companies": ["에코볼트", "알에프텍"],
                "transaction_parties": ["에코볼트", "알에프텍"],
                "transaction_party_roles": {
                    "buyer": ["알에프텍"],
                    "target": ["에코볼트"],
                },
                "transaction_type": "merger",
            },
        )

        clusters = cluster_items([rftech, ecovolt])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:알에프텍에코볼트합병|merger",
        )

    def test_non_deal_headlines_are_filtered_before_delivery(self) -> None:
        cases = [
            (
                'NH투자증권, 5,000억 무보증사채 발행… "SK하이닉스 대규모 인수"',
                None,
            ),
            (
                "현대차그룹, 미국 생산공장 현장 실사",
                "신규 공장 후보지를 점검했다. 과거 기업 인수도 검토했다.",
            ),
            ("엘앤에프, 테슬라 공급계약 축소·자사주 매각 논란", None),
            ("경과원, 바이오 스타트업 투자유치 실전 지원", None),
            (
                "경기도·경과원, ‘G-Bio 펀딩 랩’ 첫 가동…"
                "바이오 스타트업 투자 유치",
                None,
            ),
            ("글로벌 제약바이오 M&A 바람", None),
            ("햄버거 1조 vs 치킨 1000억…'M&A 체급' 다른 이유", None),
        ]

        for index, (title, snippet) in enumerate(cases, start=20):
            with self.subTest(title=title):
                classified = _classified(
                    title,
                    index=index,
                    raw_snippet=snippet,
                )
                self.assertFalse(is_relevant(classified.item, classified))

    def test_real_due_diligence_and_funding_remain_relevant(self) -> None:
        cases = [
            "알파PE, 베타테크 경영권 인수 위한 본실사 착수",
            "바이오 스타트업 뉴코, 100억원 시리즈A 투자 유치",
        ]

        for index, title in enumerate(cases, start=30):
            with self.subTest(title=title):
                classified = _classified(title, index=index)
                self.assertTrue(is_relevant(classified.item, classified))

    def test_today_named_parties_resolve_geography(self) -> None:
        cases = [
            ("CJ제일제당, 전분당 사업 매각 추진", GEO_DOMESTIC),
            ("KDB생명 매각 추진", GEO_DOMESTIC),
            (
                "FIFA, 월드컵 운영 자회사 설립 후 지분 매각 추진",
                GEO_FOREIGN,
            ),
            (
                "네이버, 엔비디아서 1조4700억원 투자 유치",
                GEO_INBOUND,
            ),
        ]

        for index, (title, geography) in enumerate(cases, start=40):
            with self.subTest(title=title):
                self.assertEqual(
                    _classified(title, index=index).geography,
                    geography,
                )

    def test_mature_company_corporate_funding_is_not_startup_funding(self) -> None:
        classified = _classified(
            "네이버, 엔비디아서 1조4700억원 투자 유치",
            index=45,
        )

        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertTrue(is_relevant(classified.item, classified))

    def test_process_headline_does_not_inherit_old_contract_from_snippet(self) -> None:
        classified = _classified(
            "SK오션플랜트 매각 협상 이어져…우선협상대상자 선정 절차",
            index=50,
            raw_snippet=(
                "매각 협상이 진행 중이다. 지난해 다른 거래에서는 "
                "본계약을 체결한 바 있다."
            ),
        )

        self.assertNotIn("status:contract", material_event_facts([classified]))

    def test_doosan_tower_plain_past_tense_is_completed(self) -> None:
        classified = _classified(
            "이지스자산운용, 동대문 두산타워 9000억원대 인수..."
            "1년 만에 다시 품었...",
            index=51,
        )

        self.assertEqual(classified.deal_status, STATUS_COMPLETED)
        self.assertEqual(_transaction_amount(classified), "9,000억 원")

    def test_amount_prefers_current_title_and_ignores_stale_snippet(self) -> None:
        current = _classified(
            "네이버, 엔비디아서 1조4700억원 투자 유치",
            index=52,
        )
        approximate = _classified(
            "최소 5조원대 초대형 M&A 기로..."
            "SK실트론 7개월 매각협상",
            index=54,
        )
        stale = _classified(
            "SNT에너지, 신사업 인수 검토",
            index=53,
            raw_snippet=(
                "과거 현대위아를 3400억원에 인수한 사례가 거론됐다."
            ),
        )

        self.assertEqual(_transaction_amount(current), "투자액 1조 4,700억 원")
        self.assertEqual(_transaction_amount(approximate), "5조 원")
        self.assertEqual(_transaction_amount(stale), "")


if __name__ == "__main__":
    unittest.main()
