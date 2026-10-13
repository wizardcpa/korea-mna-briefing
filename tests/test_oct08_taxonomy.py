from __future__ import annotations

import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    CONTROL_INTERNAL_REORGANIZATION,
    EVENT_GOVERNANCE,
    EVENT_MNA,
    EVENT_MINORITY_EQUITY,
    EVENT_NON_DEAL,
    EVENT_STARTUP_FUNDING,
    GEO_FOREIGN,
    GEO_INBOUND,
    GEO_OUTBOUND,
    ROLE_POLICY,
    ROLE_SERVICE,
    STATUS_SIGNED,
    infer_control_effect,
)

class October08TaxonomyTest(unittest.TestCase):
    """Receipt titles plus synthetic counterexamples, not a raw-feed replay."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def classify(self, title: str, snippet: str = "", *, url: str = "https://example.com/article"):
        item = NewsItem(
            title=title,
            url=url,
            source="example.com",
            raw_snippet=snippet,
            origin="naver_news",
        )
        return classify_item(item, self.queries)

    def test_internal_ownership_actions_are_marked_separately(self) -> None:
        titles = (
            "[알테오젠 자회사 흡수합병 셈법] 외부 주주 37% 변수…주매청 30...",
            "MBK, 홈플러스 지분 2조5000억원 어치 전량 소각…매각 본격화",
            "BGF, 계열사 지분 정리…‘4→3단계’로 지배구조 단순화",
            "새봄홀딩스, 자회사 흡수합병 결정",
            "알파PE, 베타마트 주식 전량 소각…회생절차 진행",
        )
        for title in titles:
            with self.subTest(title=title):
                classified = self.classify(title)
                self.assertEqual(classified.control_effect, CONTROL_INTERNAL_REORGANIZATION)

    def test_external_subsidiary_sale_stays_an_acquisition(self) -> None:
        for title in (
            "한화, 물류 자회사 경영권 외부 매각 본계약 체결",
            "삼성전자, 베타테크 경영권 인수 완료…자회사 통합 추진",
            "현대차, 알파모빌리티 지분 전량 인수 계약 체결",
        ):
            with self.subTest(title=title):
                classified = self.classify(title)
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertNotEqual(classified.control_effect, CONTROL_INTERNAL_REORGANIZATION)
                self.assertTrue(is_relevant(classified.item, classified))

    def test_another_company_subsidiary_merger_is_not_internal(self) -> None:
        for title in (
            "한빛산업, 경쟁사 대성산업 자회사 흡수합병",
            "삼성전자, 미국 알파그룹 자회사와 합병 추진",
            "한빛산업, 대성산업의 자회사 흡수합병",
        ):
            with self.subTest(title=title):
                classified = self.classify(title)
                self.assertNotEqual(classified.control_effect, CONTROL_INTERNAL_REORGANIZATION)
        for title in (
            "한빛산업, 자회사 흡수합병",
            "한빛산업, 물류 자회사 흡수합병",
        ):
            with self.subTest(title=title):
                classified = self.classify(title)
                self.assertEqual(classified.control_effect, CONTROL_INTERNAL_REORGANIZATION)

    def test_subsidiary_object_is_not_mistaken_for_a_different_parent(self) -> None:
        detail = (
            "홀딩스와 합병하는 작업에 속도를 내고 있다. "
            "가람홀딩스가 누리홈쇼핑을 100% 자회사로 편입한 데 이어 "
            "투자부문을 분할해 홀딩스와 합병하는 작업을 추진한다."
        )
        self.assertEqual(infer_control_effect(detail), CONTROL_INTERNAL_REORGANIZATION)

    def test_generic_reform_overview_cannot_inherit_background_mna(self) -> None:
        title = "법원 제동에 업계 반발까지…제동 걸리는 자본시장 구조개혁"
        for snippet in (
            "",
            "골프존홀딩스 공개매수에 법원이 제동을 걸었다.",
            "삼성전자가 베타테크 경영권 인수 본계약을 체결했다.",
        ):
            with self.subTest(snippet=snippet):
                classified = self.classify(title, snippet)
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertEqual(classified.story_role, ROLE_POLICY)
                self.assertFalse(is_relevant(classified.item, classified))

    def test_specific_legal_and_transaction_milestones_are_preserved(self) -> None:
        reform = self.classify("상법 개정안 국회 본회의 통과…이사 충실의무 확대")
        self.assertEqual(reform.event_type, EVENT_GOVERNANCE)
        self.assertTrue(is_relevant(reform.item, reform))
        deal = self.classify("공정위, 삼성전자 베타테크 인수 승인")
        self.assertEqual(deal.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(deal.item, deal))

    def test_funding_events_do_not_inherit_attendee_rounds(self) -> None:
        for title in (
            '"부산 기업 투자유치·스케일업"…오늘 부기테크 투자쇼',
            "스타트업 투자유치 돕는 데모데이 개최",
            "서울시, 스케일업 투자박람회 오늘 개막",
        ):
            with self.subTest(title=title):
                classified = self.classify(
                    title,
                    "참가 기업은 지난해 시리즈 B 투자 유치를 완료했다.",
                )
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertEqual(classified.story_role, ROLE_SERVICE)
                self.assertFalse(is_relevant(classified.item, classified))

    def test_real_raise_at_demo_day_is_preserved(self) -> None:
        classified = self.classify(
            "알파AI, 데모데이서 100억원 시리즈A 투자 유치",
            "국내 AI 스타트업 알파AI가 한국투자파트너스로부터 투자를 받았다.",
        )
        self.assertEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertTrue(is_relevant(classified.item, classified))

    def test_foreign_desk_overrides_translated_won_funding_amount(self) -> None:
        for title in (
            '딥시크, 목표치 2배 20조원 투자유치 전망…"기업가치 100조"',
            "넥스트로보틱스, 1000억원 시리즈 B 투자 유치",
        ):
            with self.subTest(title=title):
                classified = self.classify(
                    title,
                    url="https://www.news1.kr/world/asia-australia/6312983",
                )
                self.assertEqual(classified.event_type, EVENT_STARTUP_FUNDING)
                self.assertEqual(classified.geography, GEO_FOREIGN)
                self.assertFalse(is_relevant(classified.item, classified))

    def test_domestic_new_company_funding_is_not_lost(self) -> None:
        classified = self.classify(
            "알파AI, 100억원 시리즈A 투자 유치",
            "국내 AI 스타트업 알파AI가 한국투자파트너스로부터 투자를 받았다.",
        )
        self.assertEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertTrue(is_relevant(classified.item, classified))

    def test_real_korean_party_remains_relevant_on_foreign_desk(self) -> None:
        for title, geography in (
            ("삼성전자, 미국 베타테크 경영권 인수 계약 체결", GEO_OUTBOUND),
            ("미국 알파그룹, 한국 베타테크 경영권 인수 계약 체결", GEO_INBOUND),
        ):
            with self.subTest(title=title):
                classified = self.classify(title, url="https://example.com/world/123")
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.geography, geography)
                self.assertTrue(is_relevant(classified.item, classified))

    def test_bridge_funding_does_not_need_background_series_to_be_recognized(self) -> None:
        classified = self.classify("빅크, 브릿지 투자 유치…글로벌 엔터테인먼트 OS 구축")
        self.assertEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertTrue(is_relevant(classified.item, classified))


    def test_korean_financing_participant_does_not_inherit_bidder_control(self) -> None:
        classified = self.classify(
            "신세계그룹, 10억 달러 투입…파라마운트사 '워너브라더스 인수' 참여",
            "파라마운트는 워너브라더스 경영권 인수를 완료했다.",
        )
        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertEqual(classified.control_effect, "unknown")
        self.assertEqual(classified.geography, GEO_OUTBOUND)
        self.assertTrue(is_relevant(classified.item, classified))

    def test_financial_participation_does_not_replace_actual_joint_acquisition(self) -> None:
        classified = self.classify("신세계·알파그룹, 10억 달러 출자…워너브라더스 공동 인수")
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(classified.item, classified))

    def test_amount_and_bid_participation_do_not_imply_minority_investment(self) -> None:
        cases = (
            (
                "한화그룹, 1조원 투입…대우조선 인수전 참여",
                "한화그룹은 대우조선 경영권 인수를 위한 예비입찰서를 제출했다.",
            ),
            (
                "삼성전자 2조원 투자…미국 베타테크 인수 참여",
                "삼성전자는 베타테크 지분 100%를 인수하기로 했다.",
            ),
        )
        for title, snippet in cases:
            with self.subTest(title=title):
                classified = self.classify(title, snippet)
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.control_effect, "control_transfer")
                self.assertTrue(is_relevant(classified.item, classified))

    def test_current_subject_control_evidence_overrides_financing_title_shape(self) -> None:
        classified = self.classify(
            "신세계그룹, 10억 달러 투입…파라마운트사 '워너브라더스 인수' 참여",
            "신세계그룹은 워너브라더스 지분 100%를 인수하기로 했다.",
        )
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.control_effect, "control_transfer")
        self.assertTrue(is_relevant(classified.item, classified))

    def test_generic_contributor_requires_another_bidder_or_explicit_role(self) -> None:
        for title in (
            "신세계그룹, 10억 달러 출자…알파그룹의 베타테크 인수에 참여",
            "신세계그룹, 10억 달러 출자…재무적 투자자로 베타테크 인수에 참여",
        ):
            with self.subTest(title=title):
                classified = self.classify(title)
                self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
                self.assertEqual(classified.control_effect, "unknown")

    def test_current_contract_wins_over_earlier_preferred_bidder_in_snippet(self) -> None:
        for verb in ("맺어", "맺었다", "체결"):
            with self.subTest(verb=verb):
                classified = self.classify(
                    f"예금보험공사 OK금융과 '예별손해보험' 주식 매매계약 {verb}, 매각 마무...",
                    "OK금융이 우선협상대상자로 선정됐다.",
                )
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.deal_status, STATUS_SIGNED)
                self.assertEqual(classified.stage, "확정 딜/공시")
                self.assertNotIn("우선협상대상자 선정", classified.tags)

    def test_prospective_contract_is_not_signed(self) -> None:
        classified = self.classify("예보, 예별손보 주식 매매계약 맺을 예정")
        self.assertNotEqual(classified.deal_status, STATUS_SIGNED)


if __name__ == "__main__":
    unittest.main()
