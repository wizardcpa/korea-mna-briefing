from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import FAILED_DEAL_STAGE, classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.item_quality import representative_quality
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram


def _item(
    title: str,
    snippet: str,
    suffix: str,
    *,
    metadata: dict | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/july24-{suffix}",
        source="example.com",
        raw_snippet=snippet,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )


class DailyClassifierQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def assert_noise(self, title: str, snippet: str, suffix: str) -> None:
        item = _item(title, snippet, suffix)
        classified = classify_item(item, self.queries)
        self.assertFalse(is_relevant(item, classified), title)

    def test_transition_committee_debt_story_is_not_an_acquisition(self) -> None:
        self.assert_noise(
            "[집중분석] 공식 채무는 4조9848억, 인수위 계산은 7조…경기도 '빚'의 진실",
            "경기도지사 인수위원회가 도정 채무 규모를 계산한 정책 기사다.",
            "transition",
        )

    def test_ma_matching_and_acquisition_finance_service_partnerships_are_noise(self) -> None:
        examples = [
            (
                "딥서치·넥스트증권, M&A·인수금융 연계 협력",
                "양사는 M&A 매칭과 인수금융 지원 서비스를 위한 업무협약을 맺었다.",
            ),
            (
                "딥서치 ‘리스팅’, 넥스트증권과 M&A·인수금융 협력체계 구축",
                "M&A 플랫폼과 증권사의 지원 서비스 협력체계를 구축했다.",
            ),
            (
                "딥서치·넥스트증권 맞손…M&A 매칭부터 인수금융까지 원스톱 지원",
                "기업 고객을 대상으로 M&A 매칭과 인수금융을 지원한다.",
            ),
            (
                "금융사, 공동 인수금융 지원 서비스 출시",
                "기업 고객을 위한 M&A 공동 인수금융 지원 서비스다.",
            ),
        ]
        for index, (title, snippet) in enumerate(examples):
            with self.subTest(title=title):
                self.assert_noise(title, snippet, f"ma-service-{index}")

    def test_old_acquisition_trial_and_retrospective_are_noise(self) -> None:
        examples = [
            (
                "1심 무죄 김범수, 항소심서 다시 꺼낸 '인수 반대'…시세조종 지시 부인",
                "과거 카카오의 SM엔터테인먼트 인수 과정과 관련된 형사 재판이다.",
            ),
            (
                "15년 전 배민 인수전 되짚기…당시 선택이 남긴 교훈",
                "과거 인수 당시 상황을 회고한 기사로 새로운 거래는 없다.",
            ),
        ]
        for index, (title, snippet) in enumerate(examples):
            with self.subTest(title=title):
                self.assert_noise(title, snippet, f"history-{index}")

    def test_ipo_market_underwriter_and_fund_commentary_are_noise(self) -> None:
        examples = [
            "반도체 쏠림에 IPO도 ‘반토막’…공모시장 냉기",
            "신호철 대표 \"카카오페이증권 IPO 주관사 달성에 집중\"",
            "중복상장 1호 뚫고 소노까지…대신증권, IPO 순위 도약 채비",
            "상반기 IPO 급감…공모주 펀드서 2000억 유출",
            "극심한 IPO 불황…공모주 펀드도 계속 돈 빠진다",
            "상반기 얼어붙었던 IPO 시장, 하반기 반등 시동…연간 공모 4조 전망",
        ]
        for index, title in enumerate(examples):
            with self.subTest(title=title):
                self.assert_noise(
                    title,
                    "IPO 시장과 증권사 주관 실적, 공모주 펀드 자금 흐름을 분석했다.",
                    f"ipo-market-{index}",
                )

    def test_ma_market_statistics_are_noise(self) -> None:
        examples = [
            "상반기 상장사 M&A '한파'…주식매수청구대금 83% 급감",
            "상반기 M&A 주식매수청구대금 75억원…전년 대비 82.9% 감소",
            "올해 상반기 상장법인 M&A 75건…주식매수청구대금 82.9% 급감",
        ]
        for index, title in enumerate(examples):
            with self.subTest(title=title):
                self.assert_noise(
                    title,
                    "한국예탁결제원이 상반기 상장법인 M&A 통계를 집계했다.",
                    f"ma-statistics-{index}",
                )

    def test_hospital_construction_and_operator_selection_are_noise(self) -> None:
        examples = [
            "파주 종합병원 건립 속도…조선대학교 우선협상대상자 선정",
            "파주메디컬클러스터, 조선대 우선협상대상자로 종합병원 건립 본격 추진",
            "파주메디컬클러스터, 조선대 우선협상대상자 선정···2032년 개원 목표",
            "파주메디컬클러스터 종합병원 우선협상대상자에 조선대학교 선정",
            "파주 종합병원 운영기관 우선협상대상자에 조선대 선정",
        ]
        for index, title in enumerate(examples):
            with self.subTest(title=title):
                self.assert_noise(
                    title,
                    "",
                    f"hospital-operator-{index}",
                )

    def test_debt_instruments_are_not_equity_acquisitions_or_tender_offers(self) -> None:
        noise = [
            "한투증권, 현대커머셜 4억 위안 김치본드 절반 인수…위안화 진출",
            "포스코, 국내 기업 최초 외화채 공개매수…3.6억달러 조기상환",
            "A증권, B기업 회사채 1000억원 인수",
            "C운용, 전환사채 공개매수 착수",
            "LS에코에너지, 호주 라이너스와 600억 규모 CB 상호 인수",
        ]
        for index, title in enumerate(noise):
            with self.subTest(title=title):
                self.assert_noise(
                    title,
                    "주식이나 경영권이 아니라 채무증권을 매입하거나 조기상환하는 거래다.",
                    f"debt-instrument-{index}",
                )

        equity_tender = _item(
            "맥쿼리, 가비아 지분 공개매수 착수",
            "맥쿼리가 가비아 보통주를 공개매수해 경영권 지분을 확보할 계획이다.",
            "equity-tender-offer",
        )
        equity_classified = classify_item(equity_tender, self.queries)
        self.assertTrue(is_relevant(equity_tender, equity_classified))
        self.assertEqual(equity_classified.stage, "확정 딜/공시")

        acquisition_financed_with_bonds = _item(
            "A사, 회사채 발행해 B사 인수 추진",
            "회사채 조달 자금으로 B사 경영권 인수를 추진한다.",
            "bond-financed-acquisition",
        )
        financing_classified = classify_item(acquisition_financed_with_bonds, self.queries)
        self.assertTrue(is_relevant(acquisition_financed_with_bonds, financing_classified))

        signed_acquisition_with_bond_financing = _item(
            "A사, B사 인수 계약…자금 마련 위해 회사채 발행",
            "A사가 B사 경영권을 인수하는 계약을 체결하고 회사채로 대금을 조달한다.",
            "signed-acquisition-bond-financing",
        )
        signed_acquisition_classified = classify_item(signed_acquisition_with_bond_financing, self.queries)
        self.assertEqual(signed_acquisition_classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(signed_acquisition_with_bond_financing, signed_acquisition_classified))

        share_and_bond_purchase = _item(
            "A사, B사 주식 인수와 회사채 매입 계약",
            "A사가 B사 주식을 인수하고 별도로 회사채도 매입하는 계약을 맺었다.",
            "share-and-bond-purchase",
        )
        share_and_bond_classified = classify_item(share_and_bond_purchase, self.queries)
        self.assertEqual(share_and_bond_classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(share_and_bond_purchase, share_and_bond_classified))

        creditor_group_bid = _item(
            "채권단, A사 인수 우선협상대상자로 B사 선정",
            "채권단이 A사 경영권 매각 절차의 우선협상대상자를 선정했다.",
            "creditor-group-bid",
        )
        creditor_classified = classify_item(creditor_group_bid, self.queries)
        self.assertTrue(is_relevant(creditor_group_bid, creditor_classified))

    def test_profiles_post_deal_reviews_and_general_tax_analysis_are_noise(self) -> None:
        examples = [
            (
                "[니어스랩 IPO] 상장 이후 경영권 리스크 '우려'...최대주주 지분 14%대 ...",
                "상장 이후 예상되는 최대주주 지분율과 경영권 안정성을 분석했다.",
            ),
            (
                "[스팩 합병 그 후] 카티스, 추정 실적 괴리 확대…반등 언제쯤",
                "과거 스팩 합병 이후 실적과 주가를 되짚은 기사다.",
            ),
            (
                "[Who Is ?] 윤준오 클래시스 대표집행임원",
                "대표의 경력과 과거 회사 인수 및 투자 이력을 소개한 인물 프로필이다.",
            ),
            (
                "[Invest]승계 M&A 키운다는데…공장 보유 중소기업은 '과세'에 매각 주저",
                "기업승계 제도의 세제와 과세 문제를 분석했으며 특정 거래는 없다.",
            ),
        ]
        for index, (title, snippet) in enumerate(examples):
            with self.subTest(title=title):
                self.assert_noise(title, snippet, f"editorial-noise-{index}")

        succession_contract = _item(
            "[Deal] A기업 승계 M&A 계약…세제 활용",
            "A기업의 경영권과 주식을 후계자에게 이전하는 계약을 체결했다.",
            "succession-contract",
        )
        succession_classified = classify_item(succession_contract, self.queries)
        self.assertEqual(succession_classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(succession_contract, succession_classified))

    def test_hospital_acquisition_preferred_bidder_is_retained(self) -> None:
        item = _item(
            "A사, B병원 인수 우선협상대상자 선정",
            "A사가 B병원 운영법인의 경영권을 인수하는 매각 절차다.",
            "hospital-acquisition",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_explicit_headline_transaction_wins_over_background_snippet(self) -> None:
        cases = [
            (
                "스트라이프, 오픈라우터 인수 추진",
                "오픈라우터는 과거 투자 유치 후 IPO를 검토했고 스트라이프도 전략적 투자자였다.",
                "진행 중 딜/매각설",
            ),
            (
                "A사, B사 흡수합병 결정",
                "B사는 과거 투자 유치와 IPO를 준비했다.",
                "확정 딜/공시",
            ),
            (
                "맥쿼리, 가비아 지분 공개매수 착수",
                "가비아는 과거 IPO를 거쳐 상장했고 여러 투자자가 지분 투자를 했다.",
                "확정 딜/공시",
            ),
            (
                "현대차, 보스턴다이나믹스 인수 완료",
                "현대차는 기존 주주로서 보스턴다이나믹스에 추가 투자하고 지분을 확대했다.",
                "확정 딜/공시",
            ),
        ]
        for index, (title, snippet, expected_stage) in enumerate(cases):
            with self.subTest(title=title):
                item = _item(title, snippet, f"headline-priority-{index}")
                classified = classify_item(item, self.queries)
                self.assertTrue(is_relevant(item, classified))
                self.assertEqual(classified.stage, expected_stage)

        existing_holder = _item(
            "정의선, 보스턴다이나믹스에 2000억원 추가 투자",
            "현대차그룹 기존 주주의 지분 확대를 위한 추가 투자다.",
            "boston-existing-holder",
        )
        existing_holder_classified = classify_item(existing_holder, self.queries)
        self.assertEqual(existing_holder_classified.stage, "전략적 투자")
        self.assertTrue(is_relevant(existing_holder, existing_holder_classified))

    def test_specific_cross_border_regulatory_decision_is_retained(self) -> None:
        item = _item(
            "EU, 파라마운트의 워너브라더스 인수 조건부 승인",
            "EU 집행위원회가 파라마운트와 워너브러더스 기업결합을 조건부 승인했다.",
            "paramount-regulatory",
        )
        classified = classify_item(item, self.queries)

        self.assertTrue(is_relevant(item, classified))

    def test_vague_ipo_restart_without_a_new_milestone_is_noise(self) -> None:
        self.assert_noise(
            "SBI인베스트먼트 투자한 디티에스, IPO 본격화",
            "투자사의 성장성과 향후 상장 계획을 소개했지만 새 신청이나 승인은 없다.",
            "ipo-vague",
        )

    def test_concrete_ipo_milestone_is_retained(self) -> None:
        item = _item(
            "디티에스, 코스닥 상장예비심사 통과",
            "한국거래소 상장예비심사를 통과해 IPO 절차를 진행한다.",
            "ipo-milestone",
        )
        classified = classify_item(item, self.queries)
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(classified.stage, "VC/스타트업 투자")

        vague_title_with_concrete_body = _item(
            "SBI인베스트먼트 투자한 디티에스, IPO 본격화",
            "디티에스가 한국거래소 코스닥 상장예비심사를 통과했다.",
            "ipo-milestone-in-body",
        )
        body_classified = classify_item(vague_title_with_concrete_body, self.queries)
        self.assertFalse(is_relevant(vague_title_with_concrete_body, body_classified))

    def test_general_governance_features_are_noise_but_actual_change_is_retained(self) -> None:
        noise = [
            (
                "[기획] 흔들리는 오너십…K-산업 성장동력 갉아먹는 지배구조 리스크",
                "여러 대기업의 지배구조 문제를 포괄적으로 분석했다.",
            ),
            (
                "현대차그룹, 사업부 팔고 지분 늘리고…경쟁력 강화냐, 지배구조 개편이냐",
                "현대차그룹의 여러 과거 조치를 종합한 지배구조 분석 기사다.",
            ),
            (
                "[지주사 전환의 두 방식:체질개선과 요건 충족②]-'HS효성'",
                "두 가지 방식을 비교하는 연재 기사다.",
            ),
        ]
        for index, (title, snippet) in enumerate(noise):
            with self.subTest(title=title):
                self.assert_noise(title, snippet, f"governance-noise-{index}")

        actual = _item(
            "오스코텍, 지분 상속 마무리…창업주 아들 최대주주로",
            "지분 상속이 완료돼 최대주주가 변경됐다.",
            "governance-change",
        )
        actual_classified = classify_item(actual, self.queries)
        self.assertTrue(is_relevant(actual, actual_classified))

    def test_sale_review_wins_over_an_old_failed_process_in_the_snippet(self) -> None:
        item = _item(
            "라포랩스, '산지 직송 식품 플랫폼' 팔도감 매각 '저울질'",
            "과거 매각 협상은 철회됐지만 라포랩스는 현재 팔도감 매각을 검토하고 있다.",
            "sale-review",
        )
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertIn("매각 검토", classified.tags)
        self.assertTrue(is_relevant(item, classified))

    def test_current_denial_remains_an_active_rumor_not_a_failed_deal(self) -> None:
        item = _item(
            '신한금융 "1조 인수설·자금 투입 금시초문"…부인 속 롯데손보 인수론',
            "JKL파트너스는 롯데손보 매각 추진 중이지만 신한금융은 인수설을 공식 부인했다.",
            "deal-denial",
        )
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertTrue(is_relevant(item, classified))

    def test_sale_review_denial_in_same_headline_is_a_denial(self) -> None:
        item = _item(
            "A사, B사업부 매각 검토 사실무근",
            "A사는 해당 매각을 검토한 바 없다고 밝혔다.",
            "sale-review-denial",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)

    def test_current_bid_is_not_overridden_by_old_denial_in_snippet(self) -> None:
        item = _item(
            "신한금융, 롯데손보 인수 본입찰 참여",
            "과거에는 금시초문이라 부인했지만 현재 본입찰에 참여했다.",
            "current-bid-old-denial",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_joint_acquisition_consortium_is_not_service_partnership_noise(self) -> None:
        item = _item(
            "한화·LIG 맞손…두산모트롤 인수 추진",
            "양사는 M&A 공동 인수 컨소시엄을 구성했다.",
            "joint-acquisition",
        )
        classified = classify_item(item, self.queries)

        self.assertTrue(is_relevant(item, classified))

    def test_kcc_lotte_building_materials_bid_is_retained(self) -> None:
        item = _item(
            "KCC글라스, 롯데 건자재 사업부 인수 참전",
            "KCC글라스가 롯데케미칼 건자재사업부 매각 예비입찰에 참여했다.",
            "kcc-lotte-bid",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_standalone_joint_acquisition_headline_is_retained_and_staged(self) -> None:
        item = _item(
            "A사·B사, C사 공동 인수",
            "",
            "standalone-joint-acquisition",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_acquisition_handover_phrase_is_not_a_deal(self) -> None:
        self.assert_noise(
            "A사, 관계사 인수인계 완료",
            "조직 개편에 따른 업무 인수인계를 마쳤다.",
            "handover",
        )

    def test_corporate_post_merger_integration_committee_is_retained(self) -> None:
        item = _item(
            "A사, B사 인수 완료 후 인수위원회 출범…통합 작업 착수",
            "인수 후 통합을 위한 PMI 조직을 꾸렸다.",
            "corporate-integration",
        )
        classified = classify_item(item, self.queries)

        self.assertTrue(is_relevant(item, classified))

    def test_current_merger_lawsuit_outcome_is_retained(self) -> None:
        item = _item(
            "법원, A사 합병 효력 관련 주주들의 무효 청구 소송 1심 기각",
            "",
            "current-merger-lawsuit",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(classified.deal_status, "failed")
        self.assertTrue(is_relevant(item, classified))

    def test_simple_foreign_regulatory_approval_is_retained(self) -> None:
        item = _item(
            "EU, 파라마운트의 워너브러더스 인수 승인",
            "",
            "simple-eu-approval",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "공정위/규제")
        self.assertTrue(is_relevant(item, classified))

    def test_board_approval_is_not_mislabeled_as_regulatory(self) -> None:
        item = _item(
            "A사 이사회, B사 인수 승인",
            "이사회가 인수 계약 체결을 승인했다.",
            "board-approval",
        )
        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.stage, "공정위/규제")

    def test_sale_returning_to_square_one_is_a_failed_deal(self) -> None:
        item = _item(
            "고래 삼키려던 새우의 꼼수…SK스토아 매각 원점으로",
            "인수 심사가 막판 취하되며 거래가 원점으로 돌아갔다.",
            "sale-back-to-square-one",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertTrue(is_relevant(item, classified))

    def test_question_style_acquisition_burden_is_not_confirmed(self) -> None:
        item = _item(
            "신한금융, 롯데손보 인수 1조원 부담 넘을까",
            "롯데손보 인수를 검토할 수 있다는 관측이 나왔다.",
            "acquisition-feasibility",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_owner_tax_bonus_issue_analysis_without_a_deal_is_noise(self) -> None:
        self.assert_noise(
            "동원그룹, 오너일가 세금 덫…무상증자 마법의 부메랑",
            "현재 인수·합병이나 지분 거래 발표 없이 세무 효과를 분석했다.",
            "owner-tax-analysis",
        )

    def test_representative_quality_prefers_concrete_ipo_and_current_denial(self) -> None:
        market = _item(
            "상반기 IPO 급감…공모주 펀드서 2000억 유출",
            "IPO 시장 전반을 분석했다.",
            "quality-market",
        )
        milestone = _item(
            "에이엔에이치스트럭쳐, 상장예비심사 청구",
            "한국거래소에 코스닥 상장예비심사를 청구했다.",
            "quality-milestone",
        )
        rumor = _item(
            "신한금융, 롯데손보 인수 추진",
            "신한금융이 롯데손보 인수를 추진한다는 관측이 나왔다.",
            "quality-rumor",
        )
        denial = _item(
            "신한금융, 롯데손보 인수설 부인…금시초문",
            "신한금융이 인수 계획이 없다고 밝혔다.",
            "quality-denial",
        )
        classified_market = classify_item(market, self.queries)
        classified_milestone = classify_item(milestone, self.queries)
        classified_rumor = classify_item(rumor, self.queries)
        classified_denial = classify_item(denial, self.queries)

        self.assertGreater(
            representative_quality(classified_milestone),
            representative_quality(classified_market),
        )
        self.assertGreater(
            representative_quality(classified_denial),
            representative_quality(classified_rumor),
        )

    def test_corrections_denials_and_sale_reviews_have_precise_labels(self) -> None:
        raw_items = [
            NewsItem(
                title="듀켐바이오 - [첨부정정]주요사항보고서(회사합병결정)",
                url="https://dart.example.com/correction",
                source="OpenDART",
                raw_snippet="회사합병결정 첨부정정",
                origin="dart",
            ),
            NewsItem(
                title="로젠 - 정정신고서제출요구(증권신고서 합병)",
                url="https://dart.example.com/request",
                source="OpenDART",
                raw_snippet="합병 증권신고서 보완 요구",
                origin="dart",
            ),
            _item(
                "라포랩스, 팔도감 매각 저울질",
                "라포랩스가 팔도감 매각을 검토하고 있다.",
                "label-review",
                metadata={"geography": "domestic"},
            ),
            _item(
                "신한금융, 롯데손보 인수설 부인…금시초문",
                "인수 계획이 없다고 밝혔다.",
                "label-denial",
            ),
            _item(
                "법원, A사 합병 효력 관련 주주들의 무효 청구 소송 1심 기각",
                "",
                "label-lawsuit",
                metadata={"geography": "domestic"},
            ),
        ]
        classified = [classify_item(item, self.queries) for item in raw_items]
        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 24, tzinfo=timezone.utc),
                items=classified,
                top_items=[],
            )
        )

        # The original wording carries correction, request, uncertainty and
        # judgment context without duplicating it in generated metadata.
        for item in raw_items:
            self.assertIn(item.title, text)
        self.assertIn("인수설 부인", text)
        self.assertIn("매각 저울질", text)


if __name__ == "__main__":
    unittest.main()
