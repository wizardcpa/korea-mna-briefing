"""December 2: property asset deals leave the briefing; a listed company's LP
commitment to the PEF that bought a listed target stays in 국내 M&A.
Headlines are from the 11/03-12/02 collections."""
import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.property_assets import dart_property_vehicle_filing, is_property_asset_headline
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 12, 1, 18, tzinfo=KST)


class December2PropertyAssetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", index=0, origin="naver_news", metadata=None):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(hours=index), snippet, origin, metadata or {}), self.queries)

    def test_named_buildings_sites_and_store_branches_are_property(self):
        for title in [
            "신한은행, 퍼시픽타워 6975억원에 인수…별관으로 활용",
            "이지스자산운용, 광화문 케이트윈타워 1조500억원에 인수",
            "스틱얼터너티브, 2700억원에 수서역 '로즈데일빌딩' 인수",
            "경기도, K-컬처밸리 아레나 704억원에 매각 추진…라이브네이션 컨소시엄 우선협상자",
            "금호문화재단, 금호미술관 매각 추진… 13곳 LOI 제출",
            "김동선, 부동산 영토 확장…보령 사옥 인수 추진",
            "신한은행 성수동 합숙소 매각 '난항'...1100억대 딜 무산 기로",
            '롯데百 전주점 매물로…"신규 점포 이전 추진"',
            "인천 낙원아파트, 재정난에 다시 매각 검토",
            # A withdrawn store sale does not make the building purchase a company deal.
            "한화갤러리아, 타임월드 매각 철회·보령빌딩 인수 추진…사업 다각화 모색",
        ]:
            with self.subTest(title=title):
                self.assertTrue(is_property_asset_headline(title))

    def test_companies_stakes_and_businesses_are_not_property(self):
        for title in [
            "홈플러스 인수 제안 1조원대…폐점 점포도 매각 대상 편입 검토",
            "홈플러스 인수 후보 윤곽..부동산 개발사 '더와이즈그룹' 출사표",
            "삼성전자, 美 데이터센터 냉각업체 모딘 인수 협상",
            "GS리테일, 파르나스호텔 지분 매각 추진",
            "더플레이어스도 매각…팩텀PE 춘천 골프장 회수 막바지",
            "[단독] 美시마론 팔고 공장도 매물로… 한화솔루션, 수소탱크 사업 손뗀다",
            "롯데관광개발, 나인앤컴퍼니 인수 PEF에 400억 출자…제주 VIP 유치 총력",
            "현대백화점, 지누스 인수",
            # Data-centre operators carry the asset word in their names.
            "SK텔레콤, 싱가포르 브리지 데이터센터 인수전 참여",
            "정유경, 신세계 '사장급 컨트롤타워' 가동…이석구에 계열분리 중책",
        ]:
            with self.subTest(title=title):
                self.assertFalse(is_property_asset_headline(title))

    def test_reit_unit_filings_are_property(self):
        self.assertTrue(dart_property_vehicle_filing(
            "한국토지신탁 - [기재정정]타법인주식및출자증권취득결정", ["한국토지신탁", "케이원감만1위탁관리부동산투자회사"]))
        self.assertTrue(dart_property_vehicle_filing("이지스밸류플러스리츠 - 타법인주식및출자증권처분결정", []))
        self.assertFalse(dart_property_vehicle_filing(
            "롯데관광개발 - 타법인주식및출자증권취득결정", ["롯데관광개발", "씨씨지아이케이패션사모투자 합자회사"]))

    def test_property_cards_leave_the_briefing(self):
        tower = [self.row("신한은행, 퍼시픽타워 6975억원에 인수…별관으로 활용",
                          "신한은행이 서울 중구 퍼시픽타워를 6975억원에 인수했다. 별관으로 활용할 계획이다.")]
        clusters = run_daily_preflight(tower).clusters
        self.assertTrue(clusters)
        self.assertEqual(filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=True), [])
        reit = self.row("한국토지신탁 - [기재정정]타법인주식및출자증권취득결정", "[기재정정]타법인주식및출자증권취득결정",
                        origin="dart", metadata={"transaction_parties": ["한국토지신탁", "케이원감만1위탁관리부동산투자회사"],
                                                 "dart_report_family": "타법인주식및출자증권취득결정"})
        clusters = run_daily_preflight([reit]).clusters
        self.assertEqual(filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=True), [])

    def test_lp_commitment_to_a_buyout_fund_stays_in_domestic_mna(self):
        rows = [
            self.row("롯데관광개발, 나인앤컴퍼니 인수 PEF에 400억 출자…제주 VIP 유치 총력",
                     "롯데관광개발은 30일 이사회를 열고 코스닥 상장사 나인앤컴퍼니의 경영권 지분을 인수한 사모펀드(PEF)에 "
                     "유한책임사원(LP) 자격으로 400억원을 출자하기로 의결했다고 공시했다."),
            self.row("롯데관광개발, 나인앤컴퍼니 펀드에 400억…제주 VIP 겨냥",
                     "롯데관광개발이 나인앤컴퍼니를 인수한 사모펀드(PEF)에 400억원을 넣는다.", index=1),
        ]
        clusters = filter_telegram_delivery_clusters(run_daily_preflight(rows).clusters,
                                                     retain_unresolved_for_review=True)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(public_cluster_section(clusters[0]), "국내 M&A")


if __name__ == "__main__":
    unittest.main()
