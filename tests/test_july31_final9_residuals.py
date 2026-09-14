from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster, sort_event_items_for_representative
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _transaction_status_label, render_telegram
from newsclipper.taxonomy import (
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_NON_DEAL,
    GEO_DOMESTIC,
    GEO_INBOUND,
    STATUS_ANNOUNCED,
    STATUS_PROCESS,
    STATUS_REVIEW,
)


def _news(title: str, snippet: str = "") -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/{abs(hash(title))}",
        source="example.com",
        published_at=None,
        raw_snippet=snippet,
        origin="naver_news",
        metadata={},
    )


class July31Final9ResidualsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_preferred_bidder_designation_deadline_extension_is_not_selection(
        self,
    ) -> None:
        classified = classify_item(
            _news(
                "SK오션플랜트, 매각 우선협상대상자 지정기간 "
                "8월 말까지로 다시 연장"
            ),
            self.queries,
        )

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.sector, "에너지/인프라")
        self.assertIn("우협 선정기한 연장", classified.tags)
        self.assertNotIn("우선협상대상자", classified.tags)
        self.assertNotIn(
            "status:preferred-bidder",
            material_event_facts([classified]),
        )
        self.assertEqual(
            _transaction_status_label(classified),
            "우협 선정기한 연장",
        )

    def test_uncertain_oceanplant_contract_is_one_ongoing_sale_event(self) -> None:
        deadline_extension = classify_item(
            _news(
                "SK오션플랜트, 매각 우선협상대상자 지정기간 "
                "8월 말까지로 다시 연장"
            ),
            self.queries,
        )
        contract_uncertain = classify_item(
            _news(
                "SK오션플랜트 매각 협상 또 연장…"
                "본계약 체결 '안갯속'"
            ),
            self.queries,
        )

        self.assertEqual(contract_uncertain.stage, "진행 중 딜/매각설")
        self.assertEqual(contract_uncertain.deal_status, STATUS_PROCESS)
        self.assertEqual(
            _transaction_status_label(contract_uncertain),
            "협상 연장",
        )
        self.assertNotIn(
            "status:contract",
            material_event_facts([contract_uncertain]),
        )

        preflight = run_daily_preflight(
            [deadline_extension, contract_uncertain]
        )
        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(len(preflight.clusters[0].items), 2)
        self.assertEqual(
            history_event_id(preflight.clusters[0]),
            "event:ownership-transfer:sk오션플랜트",
        )
        self.assertEqual(
            preflight.diagnostics["title_stage_conflicts"],
            [],
        )
        telegram = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, 23, tzinfo=timezone.utc),
                items=[deadline_extension, contract_uncertain],
                top_items=[],
                delivery_clusters=preflight.clusters,
            )
        )
        self.assertNotIn("\n- 계약 체결", telegram)
        self.assertEqual(telegram.count("SK오션플랜트"), 1)

    def test_acquisition_preparation_is_not_a_confirmed_core_deal(self) -> None:
        graphy = classify_item(
            _news("'600억 장전' 그래피…레이 인수 채비 마쳤다"),
            self.queries,
        )
        preflight = run_daily_preflight([graphy])

        self.assertEqual(graphy.stage, "진행 중 딜/매각설")
        self.assertEqual(graphy.deal_status, STATUS_PROCESS)
        self.assertEqual(_transaction_status_label(graphy), "인수 준비")
        self.assertNotIn("price:600억원", material_event_facts([graphy]))
        self.assertEqual(
            _select_top_items(
                [graphy],
                3,
                clusters=preflight.clusters,
            ),
            [],
        )

    def test_succession_training_course_is_non_deal_noise(self) -> None:
        item = _news(
            "한국가업승계협회, '기업·가업승계지도사' "
            "8월 20일 개강…승계·M&A 실무"
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_signed_sale_headline_outranks_old_negotiation_snippet(self) -> None:
        classified = classify_item(
            _news(
                "SK, 두산과 SK실트론 2조3천억 규모 지분매각 계약 체결",
                "앞서 매각 협상을 진행해 우선협상대상자를 정했다.",
            ),
            self.queries,
        )

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertEqual(_transaction_status_label(classified), "계약 체결")
        self.assertEqual(
            run_daily_preflight([classified]).diagnostics["title_stage_conflicts"],
            [],
        )

    def test_gabia_tender_offer_headline_outranks_stake_snippet(self) -> None:
        classified = classify_item(
            _news(
                "가비아, 독립 특별위원회 설치…"
                "맥쿼리 공개매수 공정성 검토 착수",
                "맥쿼리는 가비아 지분 50%를 인수하는 방안을 추진했다.",
            ),
            self.queries,
        )

        self.assertEqual(_transaction_status_label(classified), "공개매수")
        rendered = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, 23, tzinfo=timezone.utc),
                items=[classified],
                top_items=[],
            )
        )
        self.assertIn("공개매수 공정성", rendered)
        self.assertNotIn("\n- 공개매수", rendered)
        self.assertIn("가비아, 독립 특별위원회 설치", rendered)
        self.assertNotIn("\n- 지분 인수", rendered)

    def test_trusted_snippet_still_supplies_status_without_title_milestone(
        self,
    ) -> None:
        classified = classify_item(
            _news(
                "한빛테크, 거래 관련 후속 설명",
                "한빛테크는 새움산업 지분 30%를 인수했다.",
            ),
            self.queries,
        )
        classified = replace(
            classified,
            stage="확정 딜/공시",
            deal_status=STATUS_ANNOUNCED,
            event_type="mna",
        )

        self.assertEqual(_transaction_status_label(classified), "지분 인수")

    def test_announced_siltron_article_becomes_cluster_representative(self) -> None:
        generic = classify_item(
            NewsItem(
                title=(
                    "두산, 2조3000억에 '반도체 웨이퍼 톱3' "
                    "실트론 인수"
                ),
                url="https://example.com/siltron-generic",
                source="yna.co.kr",
                published_at=datetime(2026, 7, 31, 9, 1, tzinfo=timezone.utc),
                raw_snippet="",
                origin="naver_news",
                metadata={},
            ),
            self.queries,
        )
        generic = replace(
            generic,
            stage="진행 중 딜/매각설",
            deal_status=STATUS_PROCESS,
            score=99,
        )
        announced = classify_item(
            NewsItem(
                title=(
                    "두산, SK실트론 지분 70.6% 2조3000억원에 인수"
                    "…반도체 소재 사업 강화"
                ),
                url="https://example.com/siltron-announced",
                source="example.com",
                published_at=datetime(2026, 7, 31, 9, 0, tzinfo=timezone.utc),
                raw_snippet="",
                origin="naver_news",
                metadata={},
            ),
            self.queries,
        )
        self.assertEqual(announced.deal_status, STATUS_ANNOUNCED)

        members = sort_event_items_for_representative([generic, announced])
        cluster = IssueCluster(
            key="alias:sk실트론매각|acquisition",
            representative=members[0],
            items=members,
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 31, 23, tzinfo=timezone.utc),
            items=[generic, announced],
            top_items=[],
            delivery_clusters=[cluster],
        )

        self.assertIs(cluster.representative, announced)
        telegram = render_telegram(briefing)
        self.assertIn(
            "두산, SK실트론 지분 70.6% 2조3000억원에 인수",
            telegram,
        )
        self.assertNotIn("\n- 우선협상", telegram)
        self.assertNotIn("[확정]", telegram)

    def test_korea_linked_deals_have_correct_direction(self) -> None:
        cases = (
            (
                "[단독] 버킷스튜디오, 경영권 매각 재추진… "
                "美 모기지론 금융사가 인수",
                GEO_INBOUND,
            ),
            (
                "우버, 배민 인수 절차 착수…공정위 기업결합 심사 본격화",
                GEO_INBOUND,
            ),
            (
                "‘율곡 인수전 승기’ VIG파트너스, "
                "인수금융 주선사로 KB국민은행 선정",
                GEO_DOMESTIC,
            ),
        )

        for title, expected in cases:
            with self.subTest(title=title):
                classified = classify_item(_news(title), self.queries)
                self.assertEqual(classified.geography, expected)

    def test_non_operating_asset_sale_is_not_mna(self) -> None:
        classified = classify_item(
            _news("만호제강, 비영업자산 매각 추진 관련 미확정 입장 밝혀"),
            self.queries,
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(classified.item, classified))

    def test_named_retail_site_sale_is_not_mna_without_business_transfer(
        self,
    ) -> None:
        classified = classify_item(
            _news(
                '"5800억 대출 급한 불 껐다"…'
                "이지스, 홈플러스 영등포점 매각 완료"
            ),
            self.queries,
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(classified.item, classified))

        company_sale = classify_item(
            _news("원매자, 홈플러스 익스프레스 법인 인수 계약 체결"),
            self.queries,
        )
        self.assertEqual(company_sale.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(company_sale.item, company_sale))

    def test_control_deal_keeps_same_event_residual_minority_followup(
        self,
    ) -> None:
        signed = replace(
            classify_item(
                _news("두산, SK실트론 지분 70.6% 인수 계약 체결"),
                self.queries,
            ),
            event_type=EVENT_MNA,
            control_effect=CONTROL_TRANSFER,
        )
        residual = replace(
            classify_item(
                _news(
                    "두산, 최태원의 SK실트론 지분 29.4% "
                    "인수 원해…가치 9천억대"
                ),
                self.queries,
            ),
            event_type=EVENT_MINORITY_EQUITY,
            control_effect=CONTROL_NON_CONTROL,
        )

        preflight = run_daily_preflight([signed, residual])

        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(
            preflight.diagnostics["taxonomy_conflict_clusters_withheld"],
            [],
        )
        self.assertEqual(
            preflight.diagnostics["taxonomy_conflicts"],
            [],
        )
        facts = material_event_facts(preflight.clusters[0])
        self.assertIn("control:control_transfer", facts)
        self.assertNotIn("control:non_control", facts)

    def test_adviser_intent_article_is_review_not_bidder_entry(self) -> None:
        classified = classify_item(
            _news(
                "[KDB생명 매각] 외부 자문단 꾸린 삼성생명…"
                "인수전 '속내'에 쏠린 시선"
            ),
            self.queries,
        )

        self.assertEqual(classified.deal_status, STATUS_REVIEW)
        self.assertEqual(_transaction_status_label(classified), "매각 검토")

    def test_obvious_sentence_fragments_are_not_company_names(self) -> None:
        values = (
            "체결했다",
            "5곳이",
            "수차례",
            "예상",
            "금융사가",
            "이미",
            "일정",
            "비영업자산",
            "선임일",
        )

        for value in values:
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), "")


if __name__ == "__main__":
    unittest.main()
