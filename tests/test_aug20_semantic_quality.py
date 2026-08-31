from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import FAILED_DEAL_STAGE, classify_item, is_relevant
from newsclipper.company_extractor import clean_company_candidate, extract_companies
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    CONTROL_BUSINESS_TRANSFER,
    CONTROL_NON_CONTROL,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_NON_DEAL,
    EVENT_STARTUP_FUNDING,
    STATUS_FAILED,
    STATUS_PROCESS,
    STATUS_REVIEW,
    STATUS_SIGNED,
)


def _news(
    title: str,
    snippet: str = "",
    *,
    metadata: dict | None = None,
) -> NewsItem:
    defaults = {"geography": "domestic"}
    defaults.update(metadata or {})
    return NewsItem(
        title=title,
        url=f"https://example.com/{abs(hash(title))}",
        source="example.com",
        published_at=datetime(2026, 8, 20, 8, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin="naver_news",
        metadata=defaults,
    )


class Aug20SemanticQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_acquisition_finance_performance_is_not_a_deal(self) -> None:
        item = _news(
            "하나은행, 금리 하락기 IB 실적 '탄탄'…PEF 손잡고 인수금융 독주",
            "하나은행의 인수금융 주선 실적과 시장 경쟁력을 분석했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_acquisition_finance_competition_is_not_a_deal(self) -> None:
        item = _news(
            "SK쉴더스, 2조 원대 '인수금융' 사슬 끊고 에스원 잡을까",
            "SK쉴더스의 인수금융 부담과 에스원과의 보안시장 경쟁을 분석했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_MNA)
        self.assertFalse(is_relevant(item, classified))

    def test_named_active_deal_financing_remains_relevant(self) -> None:
        item = _news(
            "센트로이드, 애큐온 인수를 위한 1000억원 인수금융 조달 추진",
            "센트로이드가 애큐온 인수자금 조달을 추진한다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

        amount_between_signal_and_action = _news(
            "JKL파트너스, 한빛렌탈 인수금융 3000억원 조달 완료",
            "한빛렌탈 인수를 위한 인수금융 조달을 마쳤다.",
        )
        financing_result = classify_item(amount_between_signal_and_action, self.queries)
        self.assertEqual(financing_result.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(amount_between_signal_and_action, financing_result))

    def test_signed_buyer_target_deal_with_financing_remains_relevant(self) -> None:
        item = _news(
            "JKL파트너스, 한빛렌탈 인수 계약 체결…인수금융 3000억원",
            "JKL파트너스가 한빛렌탈 경영권을 인수하는 계약을 체결했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_SIGNED)
        self.assertTrue(is_relevant(item, classified))

    def test_snippet_background_noise_does_not_veto_current_mna_headline(self) -> None:
        snippets = (
            "한빛렌탈은 지난해 주주배정 유상증자를 실시했다.",
            "한빛렌탈 노조가 과거 구조조정에 반대해 파업한 이력이 있다.",
            "한빛렌탈 계열사는 과거 공공기관 수의계약 논란이 있었다.",
        )
        for index, snippet in enumerate(snippets):
            with self.subTest(index=index, snippet=snippet):
                item = _news(
                    "오로라PE, 한빛렌탈 경영권 인수 계약 체결",
                    snippet,
                )

                classified = classify_item(item, self.queries)

                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.deal_status, STATUS_SIGNED)
                self.assertTrue(is_relevant(item, classified))

    def test_title_level_noise_is_still_rejected(self) -> None:
        titles = (
            "한빛렌탈, 500억원 유상증자 결정",
            "한빛렌탈 노조, 임단협 결렬로 파업 돌입",
            "한빛렌탈, 공공기관 공급 수의계약 체결",
        )
        for index, title in enumerate(titles):
            with self.subTest(index=index, title=title):
                item = _news(title, "현재 제목에서 보도한 비M&A 사건이다.")
                classified = classify_item(item, self.queries)
                self.assertFalse(is_relevant(item, classified))

    def test_post_acquisition_capex_is_not_a_new_acquisition(self) -> None:
        item = _news(
            "삼성전자, 플랙트 인수 1년 만에 2400억 투자…AI 데이터센터 냉각시장 공략",
            "지난해 플랙트그룹 인수를 완료한 뒤 생산설비에 2400억원을 투자한다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_new_owner_first_report_card_is_post_deal_analysis(self) -> None:
        item = _news(
            "[새주인 맞은 애경산업] PE·태광 체제 첫 성적표 기대 이하…시총 3000억",
            (
                "태광산업과 티투프라이빗에쿼티는 앞서 애경산업 경영권 지분에 "
                "관한 주식양수도계약을 체결했다. 이번 기사는 이후 실적을 분석한다."
            ),
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_MNA)
        self.assertFalse(is_relevant(item, classified))

    def test_supply_halt_after_historical_acquisition_is_not_failed_deal(self) -> None:
        item = _news(
            "오픈AI, 스페이스X가 600억달러에 인수한 커서에 모델 공급 중단",
            (
                "오픈AI가 커서에 대한 모델 공급을 중단했다. 스페이스X는 앞서 "
                "600억달러에 커서를 인수했다."
            ),
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_MNA)
        self.assertNotEqual(classified.deal_status, STATUS_FAILED)
        self.assertFalse(is_relevant(item, classified))

        actual_deal_halt = _news(
            "스페이스X, 커서 인수 절차 중단…모델 공급도 중단",
            "스페이스X가 커서 인수 절차를 중단했다고 밝혔다.",
        )
        halt_result = classify_item(actual_deal_halt, self.queries)
        self.assertEqual(halt_result.event_type, EVENT_MNA)
        self.assertEqual(halt_result.deal_status, STATUS_FAILED)
        self.assertTrue(is_relevant(actual_deal_halt, halt_result))

    def test_municipality_capex_attraction_is_not_startup_funding(self) -> None:
        item = _news(
            "전남광주특별시, 삼성·플랙트그룹 2천400억원대 투자 유치",
            "지역 데이터센터 냉각설비 증설을 위한 기업 투자를 유치했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_real_startup_round_remains_relevant(self) -> None:
        item = _news(
            "저전력 AI 반도체 iHW, 520억원 시리즈A 투자 유치",
            "국내 AI 반도체 스타트업 iHW가 시리즈A 투자를 유치했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertTrue(is_relevant(item, classified))

    def test_question_style_sale_failure_is_not_terminal(self) -> None:
        item = _news(
            "대구백화점 지분거래일 또 연기…매각 무산되나",
            "중도금 지급일이 연기돼 매각 무산 가능성이 제기됐다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.deal_status, STATUS_REVIEW)
        self.assertTrue(is_relevant(item, classified))

        for index, title in enumerate(
            (
                "대구백화점 매각 무산될 가능성 커져",
                "대구백화점 매각 무산될 위기",
                "대구백화점 매각이 무산될 수 있다",
            )
        ):
            with self.subTest(index=index, title=title):
                tentative = _news(title, "거래 조건 협의가 계속되고 있다.")
                result = classify_item(tentative, self.queries)
                self.assertNotEqual(result.stage, FAILED_DEAL_STAGE)
                self.assertNotEqual(result.deal_status, STATUS_FAILED)

    def test_explicit_sale_failure_remains_failed(self) -> None:
        item = _news(
            "성원에너텍, 경영권 매각 무산",
            "인수 후보와 협상이 결렬돼 경영권 매각이 최종 무산됐다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.deal_status, STATUS_FAILED)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

        mixed = _news(
            "A사 매각 무산될 가능성이 현실화돼 결국 무산됐다",
            "매각 협상이 최종 결렬됐다.",
        )
        mixed_result = classify_item(mixed, self.queries)
        self.assertEqual(mixed_result.stage, FAILED_DEAL_STAGE)
        self.assertEqual(mixed_result.deal_status, STATUS_FAILED)

    def test_executive_profile_does_not_inherit_contract_from_background(self) -> None:
        item = _news(
            "임기 막판 증권사 M&A 승부수…신학기 수협은행장, 11월 연임 시험대",
            "수협은행은 앞서 상상인증권 인수 관련 양해각서를 체결하고 실사를 진행했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.deal_status, STATUS_SIGNED)
        self.assertFalse(is_relevant(item, classified))

    def test_explicit_acquisition_intent_is_preserved_as_review(self) -> None:
        item = _news(
            "수협은행장 '탄탄한 금융사 인수하고 싶다'…자본력 충분",
            "수협은행은 구체적 대상은 정하지 않았지만 금융사 인수 의향을 밝혔다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertIn(classified.deal_status, {STATUS_REVIEW, STATUS_PROCESS})
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_whole_exit_of_disclosed_minority_holding_is_not_control_transfer(self) -> None:
        item = _news(
            "현대차, 7년 만에 美 오로라 지분 전량 매각…자율주행 투자 회수",
            "현대차가 보유하던 오로라 소수지분 0.6%를 모두 매각했다. 경영권과 무관한 투자 회수다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertTrue(is_relevant(item, classified))

    def test_sale_of_largest_shareholder_block_is_not_forced_to_minority(self) -> None:
        item = _news(
            "A사, B사 지분 전량 매각",
            "A사는 B사 최대주주 지분 40% 전량을 C사에 매각한다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertNotEqual(classified.event_type, EVENT_MINORITY_EQUITY)

    def test_named_business_unit_transfer_with_igwan_is_recovered(self) -> None:
        item = _news(
            "현대차그룹 방산 현대로템 일원화…현대위아 특수사업부 연내 이관",
            "현대위아는 특수사업부를 현대로템에 연내 이관한다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.control_effect, CONTROL_BUSINESS_TRANSFER)
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(item.metadata["companies"], ["현대위아", "현대로템"])
        self.assertEqual(
            item.metadata["transaction_party_roles"],
            {
                "seller": ["현대위아"],
                "buyer": ["현대로템"],
                "target": ["특수사업부"],
            },
        )

    def test_explicit_whole_subsidiary_stake_sale_is_recovered(self) -> None:
        item = _news(
            "방림, 자회사 방림네오텍 지분 전량 매각",
            "방림은 보유한 자회사 지분 100%를 제3자에게 매각하기로 했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_court_approved_restructuring_acquisition_is_recovered(self) -> None:
        item = _news(
            "법원, 원마운트 회생계획 인가…리딩자산운용 최종 인수예정자",
            "법원이 회생계획을 인가했고 리딩자산운용이 원마운트 경영권의 최종 인수예정자다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_court_approved_acquisition_wins_over_rights_issue_noise(self) -> None:
        item = NewsItem(
            title="법원, 원마운트 회생계획 인가…리딩자산운용 최종 인수예정자",
            url="https://example.com/onemount-live-shape",
            source="example.com",
            published_at=datetime(2026, 8, 20, 8, tzinfo=timezone.utc),
            raw_snippet=(
                "리딩자산운용이 제3자배정 유상증자로 원마운트 "
                "경영권을 약 1790억원에 인수한다."
            ),
            origin="naver_news",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.geography, "domestic")
        self.assertTrue(is_relevant(item, classified))

    def test_distressed_company_confirmed_sale_failure_remains_relevant(self) -> None:
        item = NewsItem(
            title="성원에너텍, 회생절차로 경영권 매각 무산",
            url="https://example.com/sungwon-live-shape",
            source="example.com",
            published_at=datetime(2026, 8, 20, 8, tzinfo=timezone.utc),
            raw_snippet="경영권 매각 절차가 최종 무산됐다.",
            origin="naver_news",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.deal_status, STATUS_FAILED)
        self.assertEqual(classified.geography, "domestic")
        self.assertTrue(is_relevant(item, classified))

    def test_named_operating_unit_acquisition_is_recovered(self) -> None:
        item = _news(
            "에스에스알, 지란지교에스앤씨 'VADA 사업부' 인수",
            "에스에스알이 VADA 사업부를 인수하는 영업양수도 거래다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.control_effect, CONTROL_BUSINESS_TRANSFER)
        self.assertTrue(is_relevant(item, classified))

    def test_sentence_and_schema_fragments_are_never_companies(self) -> None:
        for value in (
            "돌리",
            "손잡고",
            "체결이나",
            "거래대상회사",
            "비고",
        ):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), "")

        item = _news(
            "하나투어, 다시 돌리는 경영권 매각 시계",
            metadata={
                "companies": ["하나투어", "돌리", "손잡고", "거래대상회사", "비고"],
            },
        )
        self.assertEqual(extract_companies(item), ["하나투어"])

    def test_hanatour_uses_travel_consumer_sector_not_finance(self) -> None:
        item = _news(
            "하나투어, 다시 돌리는 경영권 매각 시계…새 주인 찾기",
            "국내 여행사 하나투어의 경영권 매각 절차를 재개한다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.sector, "소비재/유통")

    def test_single_department_store_branch_sale_is_not_company_ma(self) -> None:
        item = _news(
            "롯데百 미아점, 매각 우선협상대상자 선정",
            "롯데백화점이 미아점 매각 우선협상대상자를 선정했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_operating_business_transfer_is_not_blocked_as_store_asset(self) -> None:
        item = _news(
            "한빛리테일, 베타유통에 편의점 사업부·영업권 포괄 양도",
            "법인 인력과 가맹점 계약을 포함한 영업양수도 거래다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_named_store_operating_business_transfer_is_preserved(self) -> None:
        item = _news(
            "한빛마트 강남점 매각",
            "운영권과 인력, 가맹계약을 포함한 영업양수도 거래다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.control_effect, CONTROL_BUSINESS_TRANSFER)
        self.assertTrue(is_relevant(item, classified))


if __name__ == "__main__":
    unittest.main()
