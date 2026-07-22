from __future__ import annotations

import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.item_quality import representative_quality
from newsclipper.models import NewsItem


def _item(title: str, snippet: str = "") -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/{abs(hash(title))}",
        source="example.com",
        raw_snippet=snippet,
        origin="naver_news",
    )


def _classified(title: str, snippet: str = ""):
    return classify_item(_item(title, snippet), load_queries())


class July22RelevanceQualityTest(unittest.TestCase):
    def test_sparse_actual_headlines_keep_concrete_deal_updates(self) -> None:
        cases = [
            (
                "'바이오항공유 원료' 그린다, 49억 프리 A2 투자 유치",
                "",
                "VC/스타트업 투자",
            ),
            (
                "GS건설 서초타워 매각 본격화…젠스타메이트·에스원 주관 [시그널]",
                "",
                "진행 중 딜/매각설",
            ),
            (
                "GS건설서초타워 매물로…용적률 최대 800% 개발 가능성",
                "",
                "진행 중 딜/매각설",
            ),
            (
                '美 법원 "반독점법 위반 가능성" 파라마운트·워너 합병 급제동',
                "",
                "딜 무산/후속",
            ),
        ]

        for title, snippet, expected_stage in cases:
            with self.subTest(title=title):
                item = _item(title, snippet)
                classified = classify_item(item, load_queries())
                self.assertEqual(classified.stage, expected_stage)
                self.assertTrue(is_relevant(item, classified))

    def test_succession_fund_control_purchase_is_an_ma_deal(self) -> None:
        item = _item(
            "IBK캐피탈-팍스톤, 기업승계 전문펀드 첫 투자처로 ‘씨엠디기술단’ 낙점",
            "팍스톤이 씨엠디기술단 지분 약 70%를 인수해 경영권을 확보했다.",
        )

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(item, classified))

    def test_market_reactions_and_price_roundups_are_not_new_deals(self) -> None:
        cases = [
            (
                "네비우스, 엔비디아 투자 확대에 프리마켓서 주가 7% 상승",
                "엔비디아가 기존에 보유한 네비우스 지분 가치에 주가가 올랐다.",
            ),
            (
                "[52주] 최고가 3개, 최저가 385개... 지수 혼조세",
                "스팩 종목을 포함한 증시 현황이다.",
            ),
            (
                "세진중공업, 조선업 슈퍼사이클에 '고공행진'",
                "동방선기 스팩 합병 이력과 최근 주가 상승을 분석했다.",
            ),
            (
                "강남 아파트 매물로…희망 가격 30억원",
                "개인 소유 아파트 매매 정보다.",
            ),
            (
                "유명 배우 소장품 매물로…경매 출품",
                "개인 소장품 경매 소식이다.",
            ),
            (
                "美 법원, 지역 노동조합 합병에 급제동",
                "노동조합 조직 통합 관련 판결이다.",
            ),
        ]

        for title, snippet in cases:
            with self.subTest(title=title):
                item = _item(title, snippet)
                self.assertFalse(is_relevant(item, classify_item(item, load_queries())))

    def test_general_policy_and_governance_commentary_is_hidden(self) -> None:
        cases = [
            (
                "가상자산기본법 입법 '오리무중'…올해도 해 넘기나",
                "한 금융회사의 과거 800억원 지분 투자 사례를 배경으로 언급했다.",
            ),
            (
                "[금융지주 지배구조 개편 영향] 금융지주 후계자 양성 자체가 '라인' VS...",
                "금융지주의 후계자 양성 방식을 일반적으로 분석했다.",
            ),
            (
                "[VS 기획] 주차장, 상속 다툼에서 데이터 전쟁으로…땅보다 비싼 것은 데이터",
                "개인의 상속 분쟁과 주차장 데이터 사업을 다룬 기획 기사다.",
            ),
            (
                "“상속세 아끼려 주가 누른다” 이런 꼼수 앞으론 안돼…국회, ‘주가누르기 방지법’",
                "상속세 제도 개선과 법안을 설명하는 일반 정책 기사다.",
            ),
            (
                "[김동선의 뉴한화] 한화갤러리아 부동산 수집, 계열분리 지렛대 포석?",
                "한화 계열분리 가능성을 추정한 분석 기사다.",
            ),
        ]

        for title, snippet in cases:
            with self.subTest(title=title):
                item = _item(title, snippet)
                self.assertFalse(is_relevant(item, classify_item(item, load_queries())))

    def test_ipo_market_commentary_and_targetless_spac_ipo_are_hidden(self) -> None:
        cases = [
            (
                "케이뱅크 한 곳에 그친 코스피 IPO…최대 실적 전망에도 IB는 ‘깜깜’",
                "올해 코스피 IPO 시장과 주관사 업황을 분석했다.",
            ),
            (
                "새 간판 걸고 띄운 스팩…iM증권 IPO 재시동 [이슈 더보기]",
                "합병 대상이 정해지지 않은 스팩 자체 상장 기사다.",
            ),
            (
                "코스닥 상장예비심사 문턱 넘은 3개사 면모",
                "디티에스와 덕산넵코어스 등 여러 회사의 승인 결과를 함께 정리했다.",
            ),
            (
                "대신증권, 중복상장 덕산넵코어스·디티에스 승인에 IPO 병목 해소",
                "복수 기업의 상장예비심사 승인과 주관사 실적을 함께 분석했다.",
            ),
            (
                "새 스팩 IPO…상장 후 우량 기업과 합병 추진",
                "아직 구체적인 합병 대상은 정해지지 않았다.",
            ),
        ]

        for title, snippet in cases:
            with self.subTest(title=title):
                item = _item(title, snippet)
                self.assertFalse(is_relevant(item, classify_item(item, load_queries())))

    def test_concrete_transactions_and_official_ipo_milestones_stay_visible(self) -> None:
        cases = [
            (
                "한빛테크, 데이터웍스 지분 80% 인수 계약 체결",
                "한빛테크가 데이터웍스 경영권 지분을 인수하는 계약을 체결했다.",
            ),
            (
                "한빛테크, 데이터웍스 인수 완료…주가 5% 상승",
                "한빛테크가 데이터웍스 경영권 인수를 완료했다.",
            ),
            (
                "엘앤에프, 씨아이에스케미칼에 전략적 지분 투자 결정",
                "엘앤에프가 씨아이에스케미칼 지분을 취득하는 전략적 투자를 결정했다.",
            ),
            (
                "바드림, 액스벤처스서 5억원 프리A 투자유치",
                "전기이륜차 구독 스타트업 바드림이 국내 VC 투자를 유치했다.",
            ),
            (
                "넥스아이, 코스닥 상장예심 청구…기술특례 IPO 본격화",
                "넥스아이가 한국거래소에 상장예비심사를 청구했다.",
            ),
            (
                "코스닥 상장예심 신청 2곳 접수…전기차 충전업체 에버온 IPO 도전",
                "에버온이 한국거래소에 코스닥 상장예비심사를 신청했다.",
            ),
            (
                "디티에스, 코스닥 상장 예비심사 통과",
                "한국거래소가 디티에스의 코스닥 상장예비심사를 승인했다.",
            ),
            (
                "덕산넵코어스, 코스닥 상장예비심사 통과",
                "한국거래소가 덕산넵코어스의 코스닥 상장예비심사를 승인했다.",
            ),
            (
                "한빛로보틱스, 하나스팩과 상장예심 통과",
                "한빛로보틱스가 하나스팩과 합병을 통한 코스닥 상장을 추진한다.",
            ),
            (
                "신도리코 최대주주, 자녀에게 지분 증여…승계 공식화",
                "신도리코 최대주주가 자녀에게 보유 지분을 증여했다.",
            ),
        ]

        for title, snippet in cases:
            with self.subTest(title=title):
                item = _item(title, snippet)
                self.assertTrue(is_relevant(item, classify_item(item, load_queries())))

    def test_concrete_article_outranks_market_reaction_as_representative(self) -> None:
        concrete = _classified(
            "엔비디아, 네비우스 지분 취득 결정",
            "엔비디아가 네비우스 지분 취득을 결정했다.",
        )
        reaction = _classified(
            "네비우스, 엔비디아 투자 확대에 프리마켓서 주가 7% 상승",
            "엔비디아의 기존 보유 지분을 배경으로 주가가 상승했다.",
        )

        self.assertGreater(representative_quality(concrete), representative_quality(reaction))


if __name__ == "__main__":
    unittest.main()
