from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    index: int,
    origin: str = "naver_news",
    metadata: dict | None = None,
):
    item = NewsItem(
        title=title,
        url=f"https://example.com/july28-{index}",
        source="OpenDART" if origin == "dart" else "example.com",
        published_at=datetime(2026, 7, 28, 0, tzinfo=KST)
        + timedelta(minutes=index),
        raw_snippet=title,
        origin=origin,
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


class July28EventIdentityTest(unittest.TestCase):
    def test_sale_process_is_target_centered_and_preferred_bidder_wins(self) -> None:
        preferred = _classified(
            "이음PE, 의료용 영상장비社 디앤티 인수 우선협상대상자 선정",
            index=1,
        )
        shortlist = _classified(
            "디앤티 인수전에 제네시스PE도 참전…빠르면 이달 내 숏리스트 선정",
            index=2,
        )
        # Raw article score must not let an earlier process step replace the
        # newly selected preferred bidder.
        preferred.score = 1
        shortlist.score = 999

        clusters = cluster_items([shortlist, preferred])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:디앤티",
        )
        self.assertIs(clusters[0].representative, preferred)
        self.assertIn("status:preferred-bidder", material_event_facts(clusters[0]))

    def test_sk_siltron_title_variants_are_one_sale_process(self) -> None:
        items = [
            _classified(
                "두산에 SK실트론 지분 매각…7개월 협상, 이르면 31일 결론",
                index=3,
            ),
            _classified(
                "SK실트론 매각, 이번엔 결론 날까",
                index=4,
            ),
        ]

        self.assertTrue(all(item.event_type == "mna" for item in items))
        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:sk실트론",
        )

    def test_sk_oceanplant_opposition_is_one_non_failed_update(self) -> None:
        titles = [
            '고성군 "SK오션플랜트의 미래가 고성의 미래…매각 철회하라"',
            "고성군, 지역 대표기업 SK오션플랜트 매각 철회 재차 촉구",
            "고성군, SK오션플랜트 '사모펀드 매각' 제동…기회발전특구 취소 불사",
            "하학열 고성군수 “SK오션플랜트 사모펀드 매각 강행시 특구 취소”",
        ]
        clusters = cluster_items(
            [
                _classified(title, index=10 + index)
                for index, title in enumerate(titles)
            ]
        )

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 4)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:sk오션플랜트",
        )
        facts = material_event_facts(clusters[0])
        self.assertNotIn("status:failed", facts)
        self.assertNotIn("party:고성군", facts)

    def test_payward_and_kraken_parent_names_share_magic_labs_event(self) -> None:
        items = [
            _classified(
                "페이워드, 매직랩스 지갑사업 인수…6000만 지갑 확보",
                index=20,
            ),
            _classified(
                "크라켄 모회사, 매직 지갑 인수…6000만 지갑 옮긴다",
                index=21,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:deal:매직랩스|페이워드|acquisition",
        )

    def test_hankook_group_rental_review_headlines_are_one_event(self) -> None:
        items = [
            _classified(
                "실탄 두둑한 한국타이어, 롯데렌탈·SK렌터카 인수 추진",
                index=22,
            ),
            _classified(
                "한국앤컴퍼니, 롯데렌탈 품나…인수 검토 '착수'",
                index=23,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:한국앤컴퍼니렌터카검토|acquisition",
        )

    def test_spac_merger_news_and_dart_filing_are_one_visible_card(self) -> None:
        dart = _classified(
            "한화플러스제5호스팩 - 주요사항보고서(회사합병결정)",
            index=24,
            origin="dart",
        )
        news = _classified(
            "한화플러스제5호스팩, SPAC 합병 예비심사 청구로 거래정지",
            index=25,
        )

        result = run_daily_preflight([dart, news])

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)
        self.assertIs(result.clusters[0].representative, news)
        self.assertEqual(
            history_event_id(result.clusters[0]),
            "event:capital-market:한화플러스제5호스팩:spac-merger",
        )
        self.assertEqual(
            result.diagnostics["taxonomy_conflict_cards_withheld"],
            0,
        )

    def test_target_centering_does_not_merge_different_targets(self) -> None:
        alpha = _classified(
            "삼성, 알파 인수 추진",
            index=30,
            metadata={"companies": ["삼성", "알파"]},
        )
        beta = _classified(
            "삼성, 베타 인수 추진",
            index=31,
            metadata={"companies": ["삼성", "베타"]},
        )

        clusters = cluster_items([alpha, beta])

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {
                history_event_id(cluster)
                for cluster in clusters
            },
            {
                "event:ownership-transfer:알파",
                "event:ownership-transfer:베타",
            },
        )

    def test_target_centering_does_not_merge_distinct_signed_deals(self) -> None:
        first = _classified(
            "오로라, 알파 인수 계약 체결",
            index=32,
            metadata={
                "companies": ["오로라", "알파"],
                "transaction_parties": ["오로라", "알파"],
                "transaction_party_roles": {
                    "buyer": ["오로라"],
                    "target": ["알파"],
                },
                "transaction_type": "acquisition",
            },
        )
        second = _classified(
            "제니스, 알파 인수 계약 체결",
            index=33,
            metadata={
                "companies": ["제니스", "알파"],
                "transaction_parties": ["제니스", "알파"],
                "transaction_party_roles": {
                    "buyer": ["제니스"],
                    "target": ["알파"],
                },
                "transaction_type": "acquisition",
            },
        )

        clusters = cluster_items([first, second])

        self.assertEqual(len(clusters), 2)
        self.assertNotEqual(
            history_event_id(clusters[0]),
            history_event_id(clusters[1]),
        )

    def test_two_spac_issuers_do_not_merge(self) -> None:
        first = _classified(
            "한화플러스제5호스팩, SPAC 합병 예비심사 청구",
            index=34,
        )
        second = _classified(
            "미래에셋제10호스팩, SPAC 합병 예비심사 청구",
            index=35,
        )

        clusters = cluster_items([first, second])

        self.assertEqual(len(clusters), 2)


if __name__ == "__main__":
    unittest.main()
