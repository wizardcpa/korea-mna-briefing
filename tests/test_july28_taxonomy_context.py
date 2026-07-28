from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import FAILED_DEAL_STAGE, classify_item, is_relevant
from newsclipper.company_extractor import extract_companies
from newsclipper.config import load_queries
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.taxonomy import (
    EVENT_IPO,
    EVENT_MNA,
    EVENT_NON_DEAL,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    GEO_INBOUND,
    GEO_OUTBOUND,
    ROLE_REACTION,
    STATUS_FAILED,
    STATUS_PROCESS,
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

        self.assertIn("[매각 반대]", text)
        self.assertNotIn("[무산·철회]", text)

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
        ]
        for index, (title, snippet, geography) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, suffix=f"geo-{index}")
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.geography, geography)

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
