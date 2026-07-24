from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import FAILED_DEAL_STAGE, classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.item_quality import representative_quality
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram


def _item(title: str, snippet: str, suffix: str) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/july24-{suffix}",
        source="example.com",
        raw_snippet=snippet,
        origin="naver_news",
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
        self.assertTrue(is_relevant(vague_title_with_concrete_body, body_classified))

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

    def test_current_denial_is_not_classified_as_sale_progress(self) -> None:
        item = _item(
            '신한금융 "1조 인수설·자금 투입 금시초문"…부인 속 롯데손보 인수론',
            "JKL파트너스는 롯데손보 매각 추진 중이지만 신한금융은 인수설을 공식 부인했다.",
            "deal-denial",
        )
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertNotEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))

    def test_sale_review_denial_in_same_headline_is_a_denial(self) -> None:
        item = _item(
            "A사, B사업부 매각 검토 사실무근",
            "A사는 해당 매각을 검토한 바 없다고 밝혔다.",
            "sale-review-denial",
        )
        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)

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

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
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

        self.assertIn("[정정 공시]", text)
        self.assertIn("[보완 요구]", text)
        self.assertIn("[매각 검토]", text)
        self.assertIn("[인수설 부인]", text)
        self.assertIn("[소송 판결]", text)


if __name__ == "__main__":
    unittest.main()
