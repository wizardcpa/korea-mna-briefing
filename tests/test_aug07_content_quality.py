from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import extract_companies
from newsclipper.config import load_queries
from newsclipper.event_history import (
    LEGACY_EVENT_IDS_BY_CURRENT_ID,
    LEGACY_SENT_FACTS_BY_CURRENT_ID,
    history_event_id,
    material_event_facts,
)
from newsclipper.event_semantics import has_non_transaction_amount_context
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _merge_same_company_equity_dart_clusters
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _transaction_status_label
from newsclipper.taxonomy import (
    CONTROL_BUSINESS_TRANSFER,
    EVENT_GOVERNANCE,
    EVENT_MNA,
    EVENT_STARTUP_FUNDING,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 7, 8, tzinfo=KST)


def _classified(
    title: str,
    *,
    index: int,
    snippet: str | None = None,
    metadata: dict | None = None,
    origin: str = "naver_news",
) -> ClassifiedItem:
    item = NewsItem(
        title=title,
        url=f"https://example.com/aug07-{index}",
        source="example.com" if origin != "dart" else "OpenDART",
        published_at=AS_OF + timedelta(minutes=index),
        raw_snippet=title if snippet is None else snippet,
        origin=origin,
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


class August07ContentQualityTest(unittest.TestCase):
    def test_suhyup_sangsangin_acquisition_survives_governance_wording(self) -> None:
        titles = [
            "수협은행, 상상인증권 인수 추진",
            "Sh수협은행, 상상인증권 인수 추진...인수가 2000억 거론",
            "수협은행, 상상인증권 2000억 안팎 인수 추진...가격·당국 승인 변수",
            "수협銀, 상상인증권 인수 추진",
            "Sh수협은행, 상상인증권 인수설 '솔솔'...금융지주사 전환 '시동'",
        ]
        items = [
            _classified(title, index=index)
            for index, title in enumerate(titles, start=1)
        ]

        self.assertTrue(all(item.event_type == EVENT_MNA for item in items))
        result = run_daily_preflight(items)

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), len(items))
        self.assertEqual(
            history_event_id(result.clusters[0]),
            "event:alias:수협상상인증권|acquisition",
        )
        self.assertEqual(result.diagnostics["taxonomy_conflict_cards_withheld"], 0)
        self.assertNotIn("안팎", extract_companies(items[2].item))
        self.assertIn("상상인증권", extract_companies(items[2].item))

    def test_preflight_uses_dominant_transaction_type_only_for_strong_majority(self) -> None:
        items = [
            _classified(
                f"수협은행, 상상인증권 인수 추진...협의 {index}",
                index=20 + index,
            )
            for index in range(5)
        ]
        items[-1].event_type = EVENT_GOVERNANCE
        dominant = run_daily_preflight(items)

        self.assertEqual(len(dominant.clusters), 1)
        self.assertEqual(dominant.diagnostics["taxonomy_conflict_cards_withheld"], 0)

        balanced = items[:2]
        balanced[1].event_type = EVENT_GOVERNANCE
        guarded = run_daily_preflight(balanced)
        self.assertEqual(guarded.clusters, [])
        self.assertEqual(guarded.diagnostics["taxonomy_conflict_cards_withheld"], 1)

    def test_easyjet_country_markers_resolve_to_one_event(self) -> None:
        titles = [
            "美 아폴로, 영국 저가항공 이지젯 10.9조원에 인수",
            "美아폴로, 10조9000억원에 이지젯 인수 합의...상장폐지 추진",
            "英 LCC 이지젯, 美 아폴로에 매각...11조원 거래 성사",
        ]
        items = [
            _classified(title, index=40 + index)
            for index, title in enumerate(titles)
        ]

        for item in items:
            companies = extract_companies(item.item)
            self.assertIn("아폴로", companies)
            self.assertIn("이지젯", companies)
            self.assertEqual(item.sector, "부동산/물류")

        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:아폴로이지젯|acquisition",
        )

    def test_ownerb_funding_is_not_split_by_owner_substring(self) -> None:
        titles = [
            "한국한의약진흥원 지원기업 (주)오너브, CES 혁신상 이어 62억원 투자 유치",
            "한국한의약진흥원 지원 오너브, 62억규모 시리즈A 투자 유치",
            "AI가 바꾼 한약 조제...오너브, 62억 투자 유치로 한의약 신시장 개척",
            "한의약 AI 자동화 기업, 62억 투자 유치...디지털 한의약 경쟁력 입증",
        ]
        items = [
            _classified(title, index=60 + index)
            for index, title in enumerate(titles)
        ]

        self.assertTrue(
            all(item.event_type == EVENT_STARTUP_FUNDING for item in items)
        )
        self.assertTrue(all(item.stage == "VC/스타트업 투자" for item in items))
        result = run_daily_preflight(items)

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), len(items))
        self.assertEqual(
            history_event_id(result.clusters[0]),
            "event:funding:오너브:round:series-a",
        )
        self.assertTrue(all(item.sector == "바이오/헬스케어" for item in items))

        profile = _classified(
            "AI로 한약 제조 시간 300분에서 5분...오너브, 한의약 자동화 시대",
            index=69,
        )
        self.assertNotEqual(profile.event_type, EVENT_GOVERNANCE)
        self.assertFalse(is_relevant(profile.item, profile))

    def test_subjectless_funding_does_not_bridge_two_named_companies(self) -> None:
        items = [
            _classified(
                "한의약 AI 자동화 기업, 62억 투자 유치...시장 확대",
                index=75,
            ),
            _classified(
                "오너브, 한의약 자동화 기술로 62억 투자 유치",
                index=76,
            ),
            _classified(
                "메디봇, 한의약 자동화 기술로 62억 투자 유치",
                index=77,
            ),
        ]

        result = run_daily_preflight(items)

        self.assertEqual(len(result.clusters), 3)
        self.assertEqual(
            result.diagnostics["fallback_duplicate_cards_coalesced"],
            0,
        )

    def test_aug07_corrected_ids_reuse_operating_ledger_ids(self) -> None:
        cases = {
            "event:alias:롯데카드매각|acquisition": {
                "event:ownership-transfer:롯데카드",
                "event:ownership-transfer:연내",
            },
            "event:alias:공차매각|acquisition": {
                "event:ownership-transfer:공차",
                "event:ownership-transfer:ta어소시에이츠",
            },
            "event:alias:아폴로이지젯|acquisition": {
                "event:ownership-transfer:아폴로",
                "event:article:02d5c71f81aa98d1252c2e4a",
            },
            "event:funding:오너브:round:series-a": {
                "event:article:fc4613ac9cd5386660b5e0cb",
                "event:article:aa11c12ff3824e53a4e9d2d2",
                "event:funding:조제오너브:amount:krw:62억",
            },
        }
        for current_id, expected_legacy_ids in cases.items():
            with self.subTest(current_id=current_id):
                self.assertTrue(
                    expected_legacy_ids.issubset(
                        set(LEGACY_EVENT_IDS_BY_CURRENT_ID[current_id])
                    )
                )

        self.assertEqual(
            set(
                LEGACY_SENT_FACTS_BY_CURRENT_ID[
                    "event:funding:오너브:round:series-a"
                ]
            ),
            {"amount:krw:62억", "round:series-a"},
        )

    def test_lotte_card_and_gongcha_use_stable_transaction_aliases(self) -> None:
        lotte = _classified(
            "제재 불확실성 걷어낸 롯데카드 M&A, 연내 매각 '속도전'",
            index=80,
        )
        gongcha = [
            _classified(
                "베인캐피털, 공차 9000억원에 인수...TA어소시에이츠 7년 만에 투자 회수",
                index=81,
            ),
            _classified(
                "베인캐피탈, 밀크티 프랜차이즈 공차 9000억에 인수",
                index=82,
            ),
        ]

        self.assertEqual(
            history_event_id(cluster_items([lotte])[0]),
            "event:alias:롯데카드매각|acquisition",
        )
        self.assertNotIn("연내", extract_companies(lotte.item))
        self.assertIn("롯데카드", extract_companies(lotte.item))
        self.assertEqual(len(cluster_items(gongcha)), 1)
        self.assertEqual(
            history_event_id(cluster_items(gongcha)[0]),
            "event:alias:공차매각|acquisition",
        )
        self.assertTrue(all(item.sector == "소비재/유통" for item in gongcha))

    def test_sk_siltron_financing_and_divorce_scenarios_are_not_updates(self) -> None:
        financing = _classified(
            "[SK실트론 품은 두산] 인수금융 이자 1000억...버팀목은 현금창출력",
            index=90,
        )
        divorce = _classified(
            "최태원 9440억 이혼자금 마련 어떻게...SK실트론 매각·지분 담보 시나리오",
            index=91,
        )

        self.assertFalse(is_relevant(financing.item, financing))
        self.assertFalse(is_relevant(divorce.item, divorce))
        self.assertTrue(has_non_transaction_amount_context(divorce.item.title))
        self.assertNotIn(
            "price:9440억원",
            material_event_facts(cluster_items([divorce])[0]),
        )

        actual_deal = _classified(
            "두산, SK실트론 2조3000억원에 인수 본계약 체결",
            index=92,
        )
        self.assertTrue(is_relevant(actual_deal.item, actual_deal))
        self.assertIn(
            "price:2.3조원",
            material_event_facts(cluster_items([actual_deal])[0]),
        )

    def test_editorial_series_without_current_transaction_is_excluded(self) -> None:
        recap = _classified(
            "[전기차는 달리는데, 충전은 멈췄다] ③ 1위 제조사도 손을 뗐다...생태계 위기",
            index=100,
            snippet="SK시그넷 공개매수와 자진 상장폐지 이후 시장을 분석했다.",
            metadata={"companies": ["SK시그넷"]},
        )
        milestone = _classified(
            "[전기차 충전 재편] SK, SK시그넷 공개매수 결정",
            index=101,
        )

        self.assertFalse(is_relevant(recap.item, recap))
        self.assertTrue(is_relevant(milestone.item, milestone))

    def test_news_status_label_does_not_inherit_snippet_only_bid_stage(self) -> None:
        item = _classified(
            "롯데손보 매각 '안갯속'...1조원대 거래도 쉽지 않을 듯",
            index=110,
            snippet=(
                "롯데손보 공개매각 전망을 다뤘다. 비교 대상인 KDB생명은 "
                "내일 본입찰을 진행한다."
            ),
            metadata={"companies": ["롯데손보", "KDB생명"]},
        )

        self.assertEqual(_transaction_status_label(item), "진행 중")

    def test_sector_hints_follow_transaction_subject_not_financing_words(self) -> None:
        cases = [
            (
                "대양금속, 최대주주 지분 4.80% 크라우드웍스에 매각...공동경영",
                "제조/산업재",
            ),
            ("오너브, 한의약 자동화 기술로 62억 투자 유치", "바이오/헬스케어"),
            ("美 아폴로, 영국 저가항공 이지젯 10.9조원에 인수", "부동산/물류"),
            ("베인캐피탈, 밀크티 프랜차이즈 공차 9000억에 인수", "소비재/유통"),
        ]
        for index, (title, expected_sector) in enumerate(cases, start=120):
            with self.subTest(title=title):
                self.assertEqual(
                    _classified(title, index=index).sector,
                    expected_sector,
                )

    def test_buyer_dart_filing_merges_with_unique_seller_led_news(self) -> None:
        news = _classified(
            "대양금속, 최대주주 지분 4.80% 크라우드웍스에 매각...공동경영",
            index=130,
            snippet="",
        )
        filing = _classified(
            "크라우드웍스 - 주요사항보고서(타법인주식및출자증권양수결정)",
            index=131,
            origin="dart",
            metadata={"corp_name": "크라우드웍스"},
        )
        clusters = [
            IssueCluster(key="news", representative=news, items=[news]),
            IssueCluster(key="filing", representative=filing, items=[filing]),
        ]

        merged, count = _merge_same_company_equity_dart_clusters(clusters)

        self.assertEqual(count, 1)
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merged[0].items), 2)
        self.assertIs(merged[0].representative, news)
        self.assertTrue(filing.item.metadata.get("supporting_delivery_evidence"))

    def test_buyer_dart_filing_stays_separate_when_two_news_deals_match(self) -> None:
        first = _classified(
            "대양금속, 보유 지분 크라우드웍스에 매각",
            index=140,
        )
        second = _classified(
            "한빛테크, 보유 지분 크라우드웍스에 매각",
            index=141,
        )
        filing = _classified(
            "크라우드웍스 - 주요사항보고서(타법인주식및출자증권양수결정)",
            index=142,
            origin="dart",
            metadata={"corp_name": "크라우드웍스"},
        )
        clusters = [
            IssueCluster(key="first", representative=first, items=[first]),
            IssueCluster(key="second", representative=second, items=[second]),
            IssueCluster(key="filing", representative=filing, items=[filing]),
        ]

        merged, count = _merge_same_company_equity_dart_clusters(clusters)

        self.assertEqual(count, 0)
        self.assertEqual(len(merged), 3)

    def test_business_transfer_filing_has_specific_control_and_label(self) -> None:
        acquisition = _classified(
            "에스트래픽 - 주요사항보고서(영업양수결정)",
            index=150,
            origin="dart",
        )
        disposal = _classified(
            "한빛산업 - 주요사항보고서(영업양도결정)",
            index=151,
            origin="dart",
        )

        self.assertEqual(acquisition.control_effect, CONTROL_BUSINESS_TRANSFER)
        self.assertEqual(disposal.control_effect, CONTROL_BUSINESS_TRANSFER)
        self.assertEqual(_transaction_status_label(acquisition), "사업 양수")
        self.assertEqual(_transaction_status_label(disposal), "사업 양도")


if __name__ == "__main__":
    unittest.main()
