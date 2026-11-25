"""Split-card stage 2: one deal reported from several angles is one card.

Headlines and snippets are from the November archives labelled in
tests/fixtures/nov_split_card_labels.json.
"""
from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.taxonomy import EVENT_MNA, effective_event_type

CUTOFF = datetime.fromisoformat("2026-11-25T08:11:00+09:00")


class SplitCardStage2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def item(self, title, snippet="", *, index=0, origin="naver_news"):
        return classify_item(NewsItem(title, f"https://pub{index}.example/news/{index}", f"pub{index}.example",
                                      CUTOFF - timedelta(hours=index + 1), snippet, origin, {}), self.queries)

    def clusters(self, rows):
        items = [self.item(title, snippet, index=index) for index, (title, snippet) in enumerate(rows)]
        self.assertTrue(all(is_relevant(item.item, item) for item in items),
                        [item.item.title for item in items if not is_relevant(item.item, item)])
        return run_daily_preflight(items).clusters

    def assertOneCard(self, rows):
        clusters = self.clusters(rows)
        self.assertEqual(len(clusters), 1, [(history_event_id(cluster), [item.item.title for item in cluster.items])
                                            for cluster in clusters])
        return clusters[0]

    def test_personal_control_sale_and_issuer_sale_reports_are_one_card(self):
        cluster = self.assertOneCard([
            ("이병철 다올금융그룹 회장, 다올투자증권 지분 매각 추진",
             "이병철 다올금융그룹 회장이 다올투자증권 경영권 지분 매각을 추진하고 있는 것으로 알려졌다. 24일 투자은행(IB) "
             "업계에 따르면 이 회장 측은 최근 복수의 잠재 원매자를 대상으로 다올투자증권 인수 의사를..."),
            ("이병철 회장, 다올투자증권 경영권 지분 매각 추진",
             "99% 대상…DB손보·유진그룹 등 인수 후보 거론 이병철 다올금융그룹 회장이 다올투자증권 지분 매각에... "
             "삼일PwC가 매각 자문을 맡아 관련 업무를 지원하고 있는 것으로 전해진다."),
            ("[단독] 다올투자증권 M&A 매물로…이병철 회장 지분 매각 추진",
             "국내 30위권(자기자본 기준) 증권사인 다올투자증권이 인수합병(M&A) 시장에 매물로 나왔다. 24일 투자은행(IB) "
             "업계에 따르면 이병철 다올금융그룹 회장 측은 최근 잠재 원매자와 접촉해 다올투자증권 인수 의사를..."),
            ("다올투자증권 경영권 매각 추진설",
             "이병철 다올금융그룹 회장이 다올투자증권 경영권 매각을 추진하는 것으로 알려졌다. 24일 금융투자업계에 따르면 "
             "이 회장 측은 최근 잠재적 인수 후보들과 접촉해 인수 의사를 타진한 것으로 전해졌다."),
        ])
        # Before stage 2 the holder's sale went out as a governance card
        # beside the M&A card of the same sale.
        self.assertEqual(effective_event_type(cluster.representative), EVENT_MNA)

    def test_buyer_and_seller_reports_of_one_sale_are_one_card(self):
        self.assertOneCard([
            ("[Invest]이음PE, 의료용 디스플레이 업체 디앤티 인수 본계약 체결",
             "지난 7월 27일 우선협상대상자로 선정된 지 약 3개월 만에 본계약 체결까지 마무리한 것이다."),
            ("이음PE, 디앤티 인수 본계약…하일랜드·동아에스티 동반 엑시트",
             "사모펀드(PEF) 운용사 이음프라이빗에쿼티(이음PE)가 의료용 디스플레이 제조사 디앤티 인수를 위한 "
             "주식매매계약(SPA)을 체결했다."),
            ("동아에스티, 디앤티 지분 전량 매각…2년 만에 투자금 4배 회수",
             "투자차익 299억 기대…투자수익 실현·재무 유동성 확보 목적 동아에스티가 투자 2년여 만에 "
             "디앤티홀딩컴퍼니 지분을 전량 매각한다."),
        ])

    def test_seller_stake_price_never_joins_the_whole_deal_price(self):
        # 동아에스티's 399억원 is its own stake, 5000억원 the whole company.
        # Joined, the card reads as two prices for one deal and is withheld,
        # so the two cards stay apart.
        clusters = self.clusters([
            ("이음PE, 의료용 디스플레이社 디앤티 5000억에 인수…SPA 체결",
             "지난 7월 이음PE가 우선협상대상자로 선정된 지 넉 달만이다. 거래금액은 약 5000억원 수준으로 거론된다."),
            ("이음PE, 디앤티 인수 본계약…하일랜드·동아에스티 동반 엑시트",
             "사모펀드(PEF) 운용사 이음프라이빗에쿼티(이음PE)가 의료용 디스플레이 제조사 디앤티 인수를 위한 "
             "주식매매계약(SPA)을 체결했다."),
            ("동아에스티, 디앤티 지분 전량 매각…2년 만에 투자금 4배 회수",
             "투자차익 299억 기대…투자수익 실현·재무 유동성 확보 목적 동아에스티가 투자 2년여 만에 "
             "디앤티홀딩컴퍼니 지분을 전량 매각한다."),
            ("동아에스티, 디앤티 투자 지분 399억 매각…원금 4배 회수",
             "지난 7월 이음프라이빗에쿼티가 디앤티 인수 우선협상대상자로 선정됐다. 동아에스티는 이번 지분 처분의 "
             "목적으로 투자수익 실현을 들었다."),
        ])
        self.assertEqual(len(clusters), 2, [[item.item.title for item in cluster.items] for cluster in clusters])

    def test_same_deal_commentary_and_digest_fold_into_the_deal_card(self):
        stake = "카카오뱅크는 몽골 디지털은행 'M bank'의 지분 15%를 확보해 2대 주주에 오른다고 18일 밝혔다."
        deal = [
            ("카카오뱅크, 몽골 M bank 지분 투자…중앙아시아 진출 본격화", stake),
            ("카카오뱅크, 몽골 M뱅크 지분 15% 확보…2대 주주 오른다", stake),
        ]
        cluster = self.assertOneCard(deal + [
            ("카카오뱅크, '지분 투자'로 해외 진출…몽골서도 '리스크 분산'",
             "해외시장에 대한 이해와 사업 경험이 제한적인 상황에서 직접 인수에 따른 잠재 위험을 줄이면서 "
             "현지 기업의 사업 기반과 카카오뱅크의 디지털 금융 기술을 결합하는 방식이다."),
            ("[더밸류 브리핑] 오늘의 카카오뱅크 소식...몽골 지분 투자·금융 AI 논문...",
             "◆ 몽골 엠뱅크 지분 15% 확보 2대 주주…중앙아시아 진출 본격화 카카오뱅크가 몽골 디지털 은행 "
             "엠뱅크에 전략적 지분 투자를 진행해 지분 15%를 확보했다."),
        ])
        self.assertFalse(history_event_id(cluster).startswith("event:article:"))
        # Another bank's report on the same country is not folded in.
        other = self.clusters(deal + [("토스뱅크, 몽골 디지털은행 지분 투자 검토", "토스뱅크가 몽골 진출을 검토한다.")])
        self.assertEqual(len(other), 2)

    def test_report_that_names_only_the_buyer_joins_the_named_target_card(self):
        rows = [
            ("삼성전자, 美 데이터센터 냉각기업 모딘 인수 추진",
             "특히 지난달 자동차 사업 부문을 분할하면서 데이터센터 냉각 솔루션에 사업 역량을 집중하고 있다. 냉각... "
             "인수·합병(M&A)도 활발해지고 있다."),
            ("\"삼성전자, 美 데이터센터 냉각업체 모딘 인수 추진\"",
             "모딘은 지난달 자동차 사업을 분할하고 열관리 사업에 집중하는 구조로 전환했다. 블룸버그 인텔리전스의... "
             "블룸버그는 AI 시장 성장에 따른 데이터센터 수요를 확보하기 위해 관련 기업들의 투자와 인수·합병(M&A)이 "
             "늘고..."),
            ("블룸버그 “삼성전자 美 데이터센터 냉각전문기업 인수 추진”",
             "특히 지난달 자동차 사업 부문을 분할하면서 데이터센터 냉각 솔루션에 집중하는 순수 열관리 기업으로... "
             "AI 데이터센터 시장을 겨냥한 기업들의 투자 확대와 인수·합병(M&A)이 활발해지고 있다고 분석했다."),
        ]
        self.assertOneCard(rows)
        # A different buyer of a cooling business stays its own card.
        clusters = self.clusters(rows + [(
            "플래스크, 동명기계 인수로 냉각설비 사업 진출…AI 데이터센터 수요 대응",
            "플래스크는 6일 동명기계 보통주 3만8000주를 약 85억원에 취득하는 주식양수도계약을 체결했다고 밝혔다. "
            "인수 대상은 동명기계 지분 100%이며 대금은 전액 현금으로 지급한다.")])
        self.assertEqual(len(clusters), 2)

    def test_target_less_reports_of_one_actor_are_one_card(self):
        rows = [
            ("삼성생명 \"해외 운용사·보험사 인수 검토…내년 초 주주환원 발표\"",
             "삼성생명은 지난 2021년 영국 부동산 자산운용사 세빌스 인베스트 매니지먼트 지분 25%를 인수한 이후 지난 "
             "2023년에는 프랑스의 인프라 투자 전문 운용사 메리디암의 보통주 20%를 취득했다."),
            ("[컨콜] 삼성생명 \"해외 이익 비중 20% 목표…美·亞 M&A 검토\"",
             "삼성생명이 해외 보험사와 자산운용사 M&A를 통해 글로벌... 사모대출 운용사인 헤이핀 캐피털 "
             "매니지먼트(Hayfin Capital Management)의 지분 3.96%를 인수했다."),
            ("삼성생명 \"해외 M&A 검토…이익 비중 20%까지\"",
             "삼성생명은 인수·합병(M&A)을 통한 아시아와 미국 시장 진출로 중장기 해외 비중을 세전이익의 20%까지 "
             "확대할 목표다."),
            ("삼성생명, 해외 운용사·보험사 M&A 검토…“미래 성장동력 확보”",
             "이완삼 삼성생명 CFO는 12일 열린 3분기 실적 발표 컨퍼런스콜에서 “현재 미국 등 선진시장을 중심으로 "
             "대체 자산운용사 지분을 추가로 인수하는 방안을 검토하고 있다”며"),
        ]
        cluster = self.assertOneCard(rows[:1] + rows[2:])
        # The report whose own parties resolve to 삼성생명 leads the card; the
        # others read 영국 운용사 or 헤이핀 as parties and would be withheld.
        self.assertEqual(cluster.representative.item.title, rows[3][0])
        # The conference-call report the classifier reads as cross-border
        # stays apart: joined, the card would be cross-border with no foreign
        # party and be withheld.
        self.assertEqual(len(self.clusters(rows)), 2)
        # A different kind of deal by the same company stays separate.
        clusters = self.clusters(rows[:1] + rows[2:] + [(
            "삼성생명, 대형 GA 지분 투자 '만지작'... 생보업계 '제판분리' 판도 요동",
            "GA 소속 비전속 설계사 인프라가 확대되면서, 영업 채널 다변화를 위한 다각도의 포석을 검토하기 시작했다. "
            "업계에서는 삼성생명이 주로 포괄양수도...")])
        self.assertEqual(len(clusters), 2)


if __name__ == "__main__":
    unittest.main()
