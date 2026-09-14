from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import FAILED_DEAL_STAGE, classify_item, is_relevant
from newsclipper.company_extractor import extract_companies
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.taxonomy import (
    EVENT_IPO,
    EVENT_MNA,
    EVENT_MINORITY_EQUITY,
    EVENT_NON_DEAL,
    EVENT_STARTUP_FUNDING,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    GEO_INBOUND,
    GEO_OUTBOUND,
    ROLE_REACTION,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PROCESS,
    STATUS_SIGNED,
    is_non_deal_transaction_content,
)


def _news(
    title: str,
    snippet: str = "",
    *,
    suffix: str,
    metadata: dict | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/july28-{suffix}",
        source="example.com",
        raw_snippet=snippet,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )


class July28TaxonomyContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_withdrawal_demands_are_reactions_not_failed_deals(self) -> None:
        cases = [
            (
                '고성군 "SK오션플랜트의 미래가 고성의 미래…매각 철회하라"',
                "SK오션플랜트 매각 절차와 우선협상대상자 협상은 진행 중이다.",
            ),
            (
                "고성군, 지역 대표기업 SK오션플랜트 매각 철회 재차 촉구",
                "고성군이 사모펀드 매각에 반대 입장을 밝혔다.",
            ),
            (
                '하학열 고성군수 “SK오션플랜트 사모펀드 매각 강행시 특구 취소”',
                "인수 우선협상대상자와 매각 협상이 진행 중인 가운데 나온 반응이다.",
            ),
            (
                '고성군, SK오션플랜트 "사모펀드 매각" 제동…기회발전특구 취소 불사',
                "지자체가 매각 철회를 요구했지만 거래 절차는 계속 진행 중이다.",
            ),
        ]
        for index, (title, snippet) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"reaction-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.stage, "진행 중 딜/매각설")
                self.assertEqual(classified.deal_status, STATUS_PROCESS)
                self.assertEqual(classified.story_role, ROLE_REACTION)
                self.assertTrue(is_relevant(item, classified))

    def test_actual_withdrawal_decision_remains_failed(self) -> None:
        item = _news(
            "SK, 오션플랜트 매각 철회 결정",
            "이사회가 매각 절차를 공식 중단하기로 결정했다.",
            suffix="actual-withdrawal",
        )
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.deal_status, STATUS_FAILED)

    def test_current_sale_is_not_failed_by_background_failure_question(self) -> None:
        item = _news(
            (
                "[롯데시티 매각 동상이몽] 호텔롯데, 자산이관 '무게'"
                "…렌탈 매각 무산..."
            ),
            (
                "롯데시티호텔 명동 부동산펀드의 출구 방안을 검토하고 "
                "있으며 과거 롯데렌탈 매각 무산과는 다른 사안이다."
            ),
            suffix="current-sale-background-failure",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_citizen_demand_to_stop_merger_is_reaction_not_failure(self) -> None:
        item = _news(
            '부산 시민단체 "BNK·JB 금융 합병 시도 즉각 중단하라"',
            "시민단체가 양 금융그룹의 합병 시도에 반대했다.",
            suffix="bnk-jb-opposition",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.story_role, ROLE_REACTION)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))

    def test_actual_merger_stop_decision_remains_failed(self) -> None:
        item = _news(
            "BNK·JB, 합병 협상 중단 결정",
            "양사가 이사회 결정에 따라 합병 협상을 종료했다.",
            suffix="bnk-jb-stop-decision",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.deal_status, STATUS_FAILED)

    def test_civic_opposition_truncated_headlines_remain_reactions(self) -> None:
        cases = [
            '"행동주의 펀드, 지역금융 훼손 말라"…시민단체 BNK·JB금융 합병 중단...',
            "부산 시민단체 “지역금융 공공성 훼손”… 행동주의펀드 BNK·JB 합병 제...",
        ]
        for index, title in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, suffix=f"bnk-jb-truncated-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.stage, "진행 중 딜/매각설")
                self.assertEqual(classified.deal_status, STATUS_PROCESS)
                self.assertEqual(classified.story_role, ROLE_REACTION)

    def test_non_transaction_purpose_denial_does_not_fail_acquisition(self) -> None:
        item = _news(
            '대백 경영권 인수 세경인베스트 "부동산 개발 목적 아냐"',
            "세경인베스트가 대구백화점 경영권 인수 후 유통사업 정상화 계획을 밝혔다.",
            suffix="daebaek-purpose",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertNotEqual(classified.deal_status, STATUS_FAILED)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))

    def test_direct_acquisition_denial_is_not_a_cancelled_deal(self) -> None:
        item = _news(
            '알파그룹, 베타테크 거래 보도에 "인수는 아니다"',
            "알파그룹이 인수 보도를 부인했다.",
            suffix="direct-acquisition-denial",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(classified.deal_status, STATUS_FAILED)

    def test_failed_stage_overrides_stale_completion_word(self) -> None:
        item = _news(
            "알파그룹, 베타테크 인수 완료 발표 뒤 계약 취소",
            "양사가 계약을 공식 취소했다.",
            suffix="completion-then-cancel",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.deal_status, STATUS_FAILED)

    def test_current_completion_overrides_historical_failed_background(self) -> None:
        item = _news(
            "A사, 과거 매각 무산 딛고 B사 인수 완료",
            "과거 매각 절차는 불발됐지만 이번 인수 거래는 종결됐다.",
            suffix="historical-failure-current-completion",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertEqual(classified.deal_status, STATUS_COMPLETED)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_historical_failure_completion_exception_does_not_hide_current_failure(self) -> None:
        cases = [
            "A사, 과거 매각 무산 딛고 B사 인수 완료 발표 뒤 계약 취소",
            "A사, 과거 매각 무산 딛고 B사 인수 완료 예정",
        ]
        for index, title in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(
                    title,
                    "거래의 현재 상태를 추가 확인해야 한다.",
                    suffix=f"historical-completion-negative-{index}",
                )
                classified = classify_item(item, self.queries)
                self.assertNotEqual(classified.deal_status, STATUS_COMPLETED)

    def test_withdrawal_demand_renders_as_opposition_not_failure(self) -> None:
        item = _news(
            "고성군, 지역 대표기업 SK오션플랜트 매각 철회 재차 촉구",
            "고성군이 반대 입장을 밝혔지만 매각 절차는 진행 중이다.",
            suffix="reaction-render",
        )
        classified = classify_item(item, self.queries)
        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 28, tzinfo=timezone.utc),
                items=[classified],
                top_items=[],
            )
        )

        self.assertIn("매각 철회 재차 촉구", text)
        self.assertNotEqual(classified.deal_status, "failed")
        self.assertNotIn("\n- 무산·철회", text)

    def test_renderer_uses_classified_process_status_over_background_failure_word(self) -> None:
        item = _news(
            "[롯데시티 매각 동상이몽] 호텔롯데, 자산이관 '무게'…렌탈 매각 무산...",
            "롯데시티호텔의 현재 매각 방안을 검토하며 과거 롯데렌탈 매각 무산을 비교했다.",
            suffix="lotte-city-render-status",
        )
        classified = classify_item(item, self.queries)
        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 28, tzinfo=timezone.utc),
                items=[classified],
                top_items=[],
            )
        )

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertNotIn("[진행 중]", text)
        self.assertIn(classified.item.url, text)
        self.assertNotIn("\n- 무산·철회", text)

    def test_non_ma_keyword_collisions_are_blocked(self) -> None:
        cases = [
            (
                "삼성전자·SK하이닉스, 광주 반도체 부지 실사 착수…800조 프로젝트",
                "광주시가 반도체 공장 후보 부지와 기반시설을 안내했다.",
            ),
            (
                "1조원 ESS 본입찰 눈앞…K-배터리, 9월 본게임서 맞붙는다",
                "전력시장 ESS 사업자 조달 입찰과 공급 물량을 다룬 기사다.",
            ),
            (
                "비싼 제네릭 구할 수도 없는데…양도양수 약가승계 차단 논란",
                "의약품 양도양수 시 보험 약가를 승계하는 제도에 관한 기사다.",
            ),
            (
                "[인사이드 스토리] '현금 부자' 호반그룹의 M&A 역사",
                "호반그룹이 과거 진행한 인수합병 사례를 되짚었다.",
            ),
            (
                "[테크 차이나] 투자하고 인수하고 생태계에 묶는다…중국 빅테크 CVC 진격",
                "중국 빅테크 기업들의 산업 동향과 투자 전략을 분석했다.",
            ),
            (
                "보험사 M&A 4건, 8월 분수령…가격·자금 투입 관심",
                "복수 보험사 매각 사례와 시장 일정을 묶은 종합기사다.",
            ),
            (
                "[보험 인수전 치열] 금융그룹, 매물 보험사 4곳 자산 32조 눈독",
                "여러 보험사 매각 후보와 잠재 원매자를 묶은 종합기사다.",
            ),
            (
                "[공시 Pick] 네이버, 자사주 소각·엔비디아 지분투자 소식에 9%대 급등",
                "지분투자 발표 뒤 주가 움직임을 설명한 시장 반응 기사다.",
            ),
            (
                "LS에코에너지, 호주 라이너스와 600억 규모 CB 상호 인수",
                "양사가 각각 전환사채 300억원어치를 인수하는 채무증권 거래다.",
            ),
        ]
        for index, (title, snippet) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"noise-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

    def test_existing_acquisition_financing_lender_change_is_excluded(self) -> None:
        item = _news(
            "스틱인베스트, '롯데에너지머티리얼즈 인수금융' 대주단 교체",
            "과거 인수에 쓰인 대출의 대주단을 교체하는 리파이낸싱 기사다.",
            suffix="acquisition-financing-lender-change",
        )
        classified = classify_item(item, self.queries)

        self.assertNotIn(classified.stage, {"진행 중 딜/매각설", "확정 딜/공시"})
        self.assertFalse(is_relevant(item, classified))

    def test_amount_fundraising_is_not_confused_with_embedded_insoo_word(self) -> None:
        item = _news(
            "英 크라켄 테크놀로지, 1억7500만달러 투자 유치…무인수상정 생산 확대",
            suffix="kraken-funding",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "VC/스타트업 투자")
        self.assertEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertEqual(classified.geography, GEO_FOREIGN)
        self.assertNotEqual(classified.event_type, EVENT_MNA)

    def test_real_amount_acquisition_remains_mna(self) -> None:
        item = _news(
            "트랜스다임, 프린스앤아이전트 10억6600만달러 인수…방산 부품 넓힌다",
            suffix="transdigm-acquisition",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.geography, GEO_FOREIGN)
        self.assertTrue(is_relevant(item, classified))

    def test_passive_amount_acquisition_remains_mna(self) -> None:
        item = _news(
            "알파홀딩스, 베타테크에 10억달러에 인수됐다",
            "베타테크가 알파홀딩스 인수를 완료했다.",
            suffix="passive-acquisition",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_brokerage_investment_effect_commentary_is_excluded(self) -> None:
        item = _news(
            '네이버, 엔비디아 지분 투자 효과 기대…한국투자증권 "매수" 유지',
            "증권사가 기존 투자 효과를 반영해 목표주가를 유지했다.",
            suffix="naver-brokerage-commentary",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_current_minority_investment_decision_survives_brokerage_filter(self) -> None:
        item = _news(
            "네이버, 엔비디아에 10억달러 지분 투자 결정",
            "네이버가 엔비디아 주식을 취득하는 비경영권 투자다.",
            suffix="naver-current-investment",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertTrue(is_relevant(item, classified))

    def test_amount_stake_investment_survives_trailing_brokerage_commentary(self) -> None:
        item = _news(
            "네이버, 엔비디아에 10억달러 지분 투자…투자 효과 기대·증권가 매수 유지",
            "네이버가 엔비디아 지분에 10억달러를 투자했다.",
            suffix="current-investment-with-brokerage-tail",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertTrue(is_relevant(item, classified))

    def test_relative_past_transaction_without_current_event_is_excluded(self) -> None:
        item = _news(
            "작년 글로벌 방산기업 8조 인수…몸집 키운 알파그룹",
            "지난해 완료된 거래의 성과를 되짚는 기사다.",
            suffix="historical-acquisition",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_historical_context_with_current_relaunch_survives(self) -> None:
        item = _news(
            "지난해 무산된 한빛테크 매각, 새 원매자와 재추진",
            "매도자가 신규 인수후보와 매각 협상을 재개했다.",
            suffix="historical-relaunch",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_historical_context_with_current_sale_decision_survives(self) -> None:
        item = _news(
            "지난해 인수한 알파, 베타에 매각 결정",
            "알파가 베타에 지분 전량을 매각하기로 결정했다.",
            suffix="historical-current-sale",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_completed_acquisition_has_confirmed_completed_state(self) -> None:
        item = _news(
            "이지스운용, 두산타워 인수 완료…9천억원대",
            "1년간 표류했던 거래의 잔금 납입을 마쳤다.",
            suffix="doosan-tower-complete",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertEqual(classified.deal_status, STATUS_COMPLETED)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.geography, GEO_DOMESTIC)

    def test_acquisition_review_is_not_completed(self) -> None:
        item = _news(
            "이지스운용, 두산타워 인수 검토",
            "거래 조건을 검토하고 있다.",
            suffix="doosan-tower-review",
        )
        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.deal_status, STATUS_COMPLETED)

    def test_generic_roundup_governance_trend_and_peripheral_stories_are_excluded(self) -> None:
        cases = [
            (
                "[A 증시어택] 유망 테크·바이오 강소기업 코스닥 출격...8월 공모주",
                "8월 공모시장에 나서는 여러 기업과 일정을 모아 소개했다.",
            ),
            (
                "제약업계, 사업형 지주사 전환 가속…지배구조 재편 본격화",
                "제약업계 전반의 지배구조 변화 추세를 분석했다.",
            ),
            (
                "병원 가족회사 시대 저문다…간납사 지배구조 대수술",
                "병원 간납사 업계의 지배구조 변화 흐름을 다룬 기사다.",
            ),
            (
                "맘스터치 태국 운영 종료…매각 앞두고 해외 확장 전략 '삐걱'",
                "국내 본사 매각설을 배경으로 태국 매장 운영 종료를 다뤘다.",
            ),
            (
                "경과원, 바이오스타트업 투자유치 밀착 지원...'G-Bio Funding Lab' 첫 가동",
                "투자유치 지원 프로그램을 처음 가동했다.",
            ),
            (
                "한화證, 스팩 합병 도전…주관 실적 확대",
                "특정 합병 대상 없이 증권사의 주관 실적을 분석했다.",
            ),
            (
                "'병원 가족회사' 시대 저문다…간납사 지배구조 대수술",
                "병원 간납사 업계의 일반적인 지배구조 변화를 분석했다.",
            ),
            (
                "[기획] '노스페이스' 영원무역, 세무조사에 사모펀드 압박까지…오너 리...",
                "구체적인 거래 없이 회사의 여러 위험 요인을 종합했다.",
            ),
            (
                "배당도 매각도 어렵다⋯ 승계 ‘진퇴양난’ [오너 저축은행의 덫]",
                "특정 거래 없이 저축은행 업계의 승계 어려움을 분석했다.",
            ),
            (
                "강남구, 허위 본점·휴면법인 인수 등 법인 세무조사로 155억원 추징",
                "법인 인수 거래가 아니라 지방세 회피 수법과 추징 결과를 설명했다.",
            ),
            (
                "[롯데시티 매각 동상이몽] 호텔롯데, 자산이관 '무게'…렌탈 매각 무산 학습효과",
                "과거 롯데렌탈 매각 무산을 배경으로 내부 전략을 분석했다.",
            ),
        ]
        for index, (title, snippet) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"generic-noise-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

    def test_specific_ipo_and_concrete_restructuring_survive_generic_filters(self) -> None:
        cases = [
            _news(
                "코어테크, 코스닥 상장예비심사 신청",
                "국내 기술기업 코어테크가 상장예비심사를 신청했다.",
                suffix="specific-ipo",
            ),
            _news(
                "한빛제약, 최대주주 변경 수반 주식양수도계약 체결…지주회사 전환",
                "이사회가 지주회사 전환과 경영권 양수도 계약을 확정했다.",
                suffix="concrete-restructuring",
            ),
            _news(
                "한빛제약, 업계 최초 사업형 지주사 전환…지배구조 재편 본격화",
                "한빛제약이 사업형 지주사 체제로 전환한다고 발표했다.",
                suffix="named-governance-transition",
            ),
            _news(
                "맘스터치, 태국 법인 지분 전량 매각",
                "맘스터치가 태국 법인 보유 지분 전량을 매각했다.",
                suffix="concrete-overseas-sale",
            ),
        ]
        for item in cases:
            with self.subTest(title=item.title):
                classified = classify_item(item, self.queries)
                self.assertNotEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertTrue(is_relevant(item, classified))

    def test_policy_opinion_and_general_governance_code_are_excluded(self) -> None:
        cases = [
            _news(
                '"저축은행 승계, 세제 지원과 진입 규제 함께 풀어야" [오너 저축은행의 덫]',
                "개별 회사의 승계 결정이 아니라 제도 개선 의견을 다룬 기사다.",
                suffix="succession-policy-opinion",
            ),
            _news(
                "일본, 기업지배구조 코드(CGC) 5년 만에 대폭 개정…AI·IP 중심",
                "일본의 일반 상장기업 규범 개정 내용을 소개했다.",
                suffix="foreign-governance-code",
            ),
        ]
        for item in cases:
            with self.subTest(title=item.title):
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

    def test_analysis_wording_does_not_erase_concrete_transaction_facts(self) -> None:
        cases = [
            _news(
                '네이버, 카카오 지분 20%를 300억원에 취득…증권사 "매수" 유지',
                "경영권 변동은 없는 소수지분 취득이다.",
                suffix="brokerage-with-current-fact",
            ),
            _news(
                "제약업계, 한빛제약-새봄제약 300억원 주식양수도계약 체결…지배구조 재편 본격화",
                "양사가 현재 거래 계약을 체결했다.",
                suffix="industry-with-current-fact",
            ),
        ]
        for item in cases:
            with self.subTest(title=item.title):
                classified = classify_item(item, self.queries)
                self.assertNotEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertTrue(is_relevant(item, classified))

    def test_current_acquisition_outranks_fundraising_background(self) -> None:
        item = _news(
            "네이버, 스타트업 알파랩 인수…100억원 투자 유치 이력도 주목",
            "알파랩은 과거 시리즈A 투자 유치를 마쳤다.",
            suffix="acquisition-before-funding-background",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertNotEqual(classified.stage, "VC/스타트업 투자")
        self.assertTrue(is_relevant(item, classified))

    def test_tentative_control_acquisition_is_not_marked_confirmed(self) -> None:
        for index, wording in enumerate(
            (
                "유력",
                "가시화",
                "가능해져",
                "눈앞",
                "하나",
                "기대",
                "시사",
                "물망",
            ),
            1,
        ):
            with self.subTest(wording=wording):
                item = _news(
                    f"한빛그룹, 미래테크 경영권 인수 {wording}",
                    "양측이 거래 가능성을 논의 중이다.",
                    suffix=f"tentative-control-{index}",
                )
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.stage, "진행 중 딜/매각설")
                self.assertIn(classified.deal_status, {"process", "rumor"})

    def test_tentative_modifier_overrides_milestone_wording(self) -> None:
        titles = [
            "한빛그룹, 미래테크 경영권 인수 계약 검토",
            "한빛그룹, 미래테크 경영권 인수 계약 체결 예정",
            "한빛그룹, 미래테크 경영권 인수 결정 예정",
        ]
        for index, title in enumerate(titles, 1):
            with self.subTest(title=title):
                item = _news(
                    title,
                    "양측이 거래 조건을 논의하고 있다.",
                    suffix=f"tentative-milestone-{index}",
                )
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.stage, "진행 중 딜/매각설")
                self.assertNotEqual(classified.deal_status, STATUS_COMPLETED)
                self.assertNotEqual(classified.deal_status, STATUS_SIGNED)
                text = render_telegram(
                    Briefing(
                        generated_at=datetime(
                            2026,
                            7,
                            28,
                            tzinfo=timezone.utc,
                        ),
                        items=[classified],
                        top_items=[],
                    )
                )
                self.assertNotIn("\n- 계약 체결", text)

    def test_generic_series_label_does_not_hide_an_actual_failed_deal(self) -> None:
        cases = [
            "[매각 현장] 씨엔컴퍼니 매각 무산…",
            "[인수 분석] 디엠테크 인수 철회 여파?",
        ]
        for index, title in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, suffix=f"generic-series-failure-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
                self.assertEqual(classified.deal_status, STATUS_FAILED)

    def test_completed_deal_outranks_background_opposition(self) -> None:
        titles = [
            "노조 반대에도 한빛산업 매각 완료",
            "한빛산업 매각 완료에도 노조 반대",
            "한빛산업 매각 완료…노조는 철회 촉구",
        ]
        for index, title in enumerate(titles, 1):
            with self.subTest(title=title):
                item = _news(
                    title,
                    "반대 의견이 있었지만 잔금 납입과 거래 종결을 마쳤다.",
                    suffix=f"opposition-and-completion-{index}",
                )
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.stage, "확정 딜/공시")
                self.assertEqual(classified.deal_status, STATUS_COMPLETED)
                self.assertNotEqual(classified.story_role, ROLE_REACTION)
                self.assertTrue(is_relevant(item, classified))

    def test_planned_completion_remains_ongoing_despite_opposition(self) -> None:
        titles = [
            "한빛산업 매각 완료 가능성…노조 반대",
            "한빛산업 인수 완료 예정에 지역사회 반발",
        ]
        for index, title in enumerate(titles, 1):
            with self.subTest(title=title):
                item = _news(
                    title,
                    "거래는 아직 종결되지 않았다.",
                    suffix=f"planned-completion-{index}",
                )
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.stage, "진행 중 딜/매각설")
                self.assertNotEqual(classified.deal_status, STATUS_COMPLETED)

    def test_historical_context_does_not_erase_current_process_milestone(self) -> None:
        titles = [
            "지난해 알파테크 인수 검토한 베타그룹, 오늘 본입찰 참여",
            "작년 감마산업 매각 무산 후 델타PE, 우선협상대상자 선정",
        ]
        for title in titles:
            with self.subTest(title=title):
                self.assertFalse(is_non_deal_transaction_content(title))

    def test_real_company_due_diligence_and_sale_bid_survive(self) -> None:
        cases = [
            (
                "한투지주, KDB생명 인수 실사 착수",
                "KDB생명 경영권 매각을 위한 인수 실사에 착수했다.",
            ),
            (
                "동해PE, 새봄식품 매각 본입찰 참여",
                "새봄식품 경영권 매각 본입찰에 원매자가 참여했다.",
            ),
        ]
        for index, (title, snippet) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"real-deal-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertTrue(is_relevant(item, classified))

    def test_geography_uses_transaction_parties_before_background_context(self) -> None:
        cases = [
            (
                "이음PE, 의료용 디스플레이 업체 디앤티 인수 우선협상대상자 선정",
                "국내 의료기기 업체 디앤티의 경영권 매각 절차다.",
                GEO_DOMESTIC,
            ),
            (
                "디앤티 인수전에 제네시스PE도 참전…빠르면 이달 내 숏리스트 선정",
                "디앤티 경영권 인수 후보를 추리는 국내 거래다.",
                GEO_DOMESTIC,
            ),
            (
                "실탄 두둑한 한국타이어, 롯데렌탈·SK렌터카 인수 추진",
                "매도 측 어피니티의 해외 투자 사례도 함께 소개했다.",
                GEO_DOMESTIC,
            ),
            (
                "한국앤컴퍼니, 롯데렌탈 품나…인수 검토 착수",
                "글로벌 사모펀드가 보유한 국내 렌터카 회사다.",
                GEO_DOMESTIC,
            ),
            (
                "재매각 나선 롯데렌탈, TPG 이어 한국타이어도 새주인 후보로 급부상",
                "",
                GEO_DOMESTIC,
            ),
            (
                "소프트뱅크, 유럽 로봇 스타트업 그라비스 인수 검토",
                "현대자동차그룹의 과거 미국 로봇 거래도 비교 사례로 언급됐다.",
                GEO_FOREIGN,
            ),
            (
                "페이워드, 매직랩스 지갑사업 인수",
                "크라켄 모회사가 매직랩스의 지갑사업을 인수한다.",
                GEO_FOREIGN,
            ),
            (
                "네이버, 美 엔비디아에서 10억달러 지분투자 유치",
                "엔비디아가 네이버 신주를 취득하는 소수지분 투자다.",
                GEO_INBOUND,
            ),
            (
                "엔비디아, 네이버에 10억달러 지분 투자",
                "미국 엔비디아가 한국 네이버 신주를 취득한다.",
                GEO_INBOUND,
            ),
            (
                "네이버, 미국 AI 스타트업 알파랩 인수 추진",
                "한국 네이버가 미국 법인 지분을 인수하는 거래다.",
                GEO_OUTBOUND,
            ),
            (
                "[단독] 순천향병원 30년 간접납품사 동하메디칼, 매물로",
                "",
                GEO_DOMESTIC,
            ),
            (
                "대선조선 인수 눈앞 SB선보, 연내 협상",
                "",
                GEO_DOMESTIC,
            ),
            (
                "화승인더스트리, 최대주주 변경 수반 주식양수도계약 체결",
                "",
                GEO_DOMESTIC,
            ),
            (
                "에이엔피, 상폐 위기서 돌연 매각 철회",
                "",
                GEO_DOMESTIC,
            ),
            (
                "대백 경영권 인수 세경인베스트, 정상화 계획 발표",
                "",
                GEO_DOMESTIC,
            ),
            (
                "엘맥스, 기업가치 50억 달러 목표로 IPO·매각 검토",
                "",
                GEO_FOREIGN,
            ),
            (
                "SBI 품은 B2C2 매각 협상…크립토 유동성 시장 재편",
                "",
                GEO_FOREIGN,
            ),
            (
                "트랜스다임, 10억6600만달러 인수…방산 부품 넓힌다",
                "",
                GEO_FOREIGN,
            ),
            (
                "KKR, DCC에너지 77억달러 인수…인프라 M&A 달궜다",
                "",
                GEO_FOREIGN,
            ),
            (
                "최대백화점, 美 알파리테일에 10억달러에 인수됐다",
                "",
                GEO_FOREIGN,
            ),
            (
                "'전 NBA 구단주' 마크 큐번 주도한 사모펀드도 애슬레틱스 지분 투자",
                "",
                GEO_FOREIGN,
            ),
            (
                "제노헬릭스,45억원 규모 시리즈B 투자유치…화장품-의료기 사업 가속",
                "",
                GEO_DOMESTIC,
            ),
            (
                "로바이, 한투AC서 시드 투자 유치…AI 로봇 제어 기술 고도화",
                "",
                GEO_DOMESTIC,
            ),
            (
                "호반 맹공에 배수진 친 한진…한진칼 경영권 분쟁 '시계제로'",
                "",
                GEO_DOMESTIC,
            ),
            (
                "한국투자액셀러레이터, 미국 스타트업 로바이AI에 지분 투자",
                "",
                GEO_OUTBOUND,
            ),
            (
                "한진칼, 미국 델타항공에 지분 매각",
                "",
                GEO_INBOUND,
            ),
            (
                "아르젠엑스, 포르테 22억달러에 인수",
                "",
                GEO_FOREIGN,
            ),
        ]
        for index, (title, snippet, geography) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"geo-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.geography, geography)

    def test_dart_foreign_acquisition_target_overrides_domestic_issuer_default(self) -> None:
        cases = [
            (
                "에이텀",
                "[기재정정]타법인주식및출자증권취득결정",
                "ATUM VINA CO.,LTD (베트남)",
                GEO_OUTBOUND,
            ),
            (
                "엠아이텍",
                "타법인주식및출자증권취득결정(자율공시)",
                "PREDISURGE SAS (프랑스)",
                GEO_OUTBOUND,
            ),
            (
                "한빛산업",
                "타법인주식및출자증권취득결정",
                "미래테크 주식회사",
                GEO_DOMESTIC,
            ),
        ]
        for index, (issuer, report, target, geography) in enumerate(cases, 1):
            with self.subTest(target=target):
                detail = extract_dart_transaction_detail(
                    (
                        "<TABLE><TR><TD>1. 발행회사</TD>"
                        f"<TD>회사명</TD><TD>{target}</TD></TR></TABLE>"
                    ),
                    corp_name=issuer,
                    report_name=report,
                )
                item = NewsItem(
                    title=f"{issuer} - {report}",
                    url=f"https://dart.fss.or.kr/example-{index}",
                    source="OpenDART",
                    raw_snippet=report,
                    origin="dart",
                    metadata=detail,
                )
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.geography, geography)

        seller_only = NewsItem(
            title="한빛산업 - 타법인주식및출자증권취득결정",
            url="https://dart.fss.or.kr/foreign-seller-only",
            source="OpenDART",
            raw_snippet="타법인주식및출자증권취득결정",
            origin="dart",
            metadata={
                "transaction_type": "acquisition",
                "transaction_parties": [
                    "한빛산업",
                    "Global Seller SAS (프랑스)",
                ],
                "transaction_party_roles": {
                    "seller": ["Global Seller SAS (프랑스)"],
                },
            },
        )
        self.assertEqual(
            classify_item(seller_only, self.queries).geography,
            GEO_DOMESTIC,
        )

    def test_ipo_geography_does_not_inherit_deal_direction(self) -> None:
        domestic = _news(
            "코스피 IPO 물꼬…SFC, 상장 예비심사 신청",
            "미국 투자자와 해외 매출도 소개한 국내 소재기업의 IPO 기사다.",
            suffix="ipo-domestic",
        )
        overseas_listing = _news(
            "한국 핀테크기업 페이봄, 미국 나스닥 상장 신청",
            "해외 투자자가 참여할 기업공개 절차다.",
            suffix="ipo-overseas-listing",
        )

        domestic_classified = classify_item(domestic, self.queries)
        overseas_classified = classify_item(overseas_listing, self.queries)

        self.assertEqual(domestic_classified.event_type, EVENT_IPO)
        self.assertEqual(domestic_classified.geography, GEO_DOMESTIC)
        self.assertEqual(overseas_classified.event_type, EVENT_IPO)
        self.assertNotIn(
            overseas_classified.geography,
            {GEO_INBOUND, GEO_OUTBOUND},
        )

    def test_structured_country_metadata_still_has_highest_priority(self) -> None:
        item = _news(
            "소프트뱅크, 한국 기업 인수 검토",
            suffix="metadata",
            metadata={"buyer_country": "JP", "target_country": "KR"},
        )
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.geography, GEO_INBOUND)

    def test_sentence_fragments_are_not_extracted_as_related_companies(self) -> None:
        cases = [
            (
                "한화생명, M&A·해외실적·준비금 개편 삼박자",
                "바이칼인베스트먼트도 참여했으나 캐피탈, "
                "바이칼인베스트먼트가 과거 입찰에 참여했다.",
                ("참여했으나",),
            ),
            (
                "배당도 매각도 어렵다…승계 진퇴양난",
                "현금으로 내야 하지만 저축은행은 불가능하다. "
                "앞서 금융당국도 저축은행 업계를 점검했다.",
                ("현금으로", "불가능하다", "금융당국도"),
            ),
        ]
        for index, (title, snippet, fragments) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"company-fragment-{index}")
                companies = extract_companies(item)
                for company in companies:
                    self.assertFalse(
                        any(fragment in company for fragment in fragments),
                        companies,
                    )


if __name__ == "__main__":
    unittest.main()
