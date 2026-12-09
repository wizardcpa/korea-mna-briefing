"""12/09 noise and display fixes. Headlines are from the 12/09 collection."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from newsclipper import renderers
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dart_details import (
    acquisition_relationship,
    extract_dart_transaction_detail,
    is_affiliate_capital_injection,
)
from newsclipper.event_semantics import is_funding_program_cumulative_result
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.property_assets import is_property_asset_headline
from newsclipper.taxonomy import is_material_legal_reform_event, is_non_deal_transaction_content

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 12, 9, 7, tzinfo=KST)


class AgencyTotalTest(unittest.TestCase):
    def test_supported_start_up_groups_are_programme_totals(self):
        for title in ("UNIST가 키운 스타트업 15곳, 두달 새 50억원 투자유치",
                      "UNIST 지원 스타트업 15곳, 두 달간 50억원 투자 유치",
                      "UNIST 지원 부울경 스타트업 15곳, 두 달 새 50억 원 투자 유치",
                      "UNIST 지원 스타트업, 두달새 50억 투자 유치",
                      "[과기원NOW] UNIST 지원 스타트업 15곳, 두 달만 50억 투자 유치 外"):
            with self.subTest(title=title):
                self.assertTrue(is_funding_program_cumulative_result(title))

    def test_one_company_round_is_kept(self):
        for title in ("업스테이지가 품은 다음, 600억 투자유치…AI 검색 고도화 집중",
                      "뤼튼, 벤처캐피털 3곳서 100억 투자유치",
                      "토스, 기관 5곳으로부터 300억 투자 유치",
                      "지원기업 (주)오너브, 62억 투자유치",
                      "A사, 시리즈B 120억 투자유치"):
            with self.subTest(title=title):
                self.assertFalse(is_funding_program_cumulative_result(title))


class NonDealStoryTest(unittest.TestCase):
    def test_vessels_and_unnamed_assets_are_not_companies(self):
        self.assertTrue(is_property_asset_headline("옹진군 옛 병원선 매각 또 무산…낙찰자 잔금 미납 반복"))
        self.assertTrue(is_property_asset_headline("대동, 비상경영 체제 돌입…희망퇴직·자산 매각 추진"))
        self.assertFalse(is_property_asset_headline("국내 1위 농기계 전문기업 대동, 경영권 매각 추진"))
        self.assertFalse(is_property_asset_headline("SK, 비핵심 자산 매각…SK실트론 매각 추진"))
        self.assertFalse(is_property_asset_headline("한국자산신탁 매각 추진"))

    def test_insurance_book_of_the_commercial_act_is_not_corporate_law(self):
        self.assertFalse(is_material_legal_reform_event("김의겸 상법 개정안 법사위 의결…재난 아동 보험 특례 본회의 심의 남아"))
        self.assertFalse(is_material_legal_reform_event("상법 개정안 법사위 통과… 재난 희생 아동도 단체생명보험 보상받는다"))
        self.assertTrue(is_material_legal_reform_event("상법 개정안 법사위 통과…이사 충실의무 주주로 확대"))

    def test_arranger_and_funding_outlook_stories(self):
        self.assertTrue(is_non_deal_transaction_content("우리투자증권, 한화생명 애큐온 인수 5030억원 주선…임종룡 비은행 승부수"))
        self.assertTrue(is_non_deal_transaction_content("[Company Watch] 웍스아웃, 패션업황 변수에 투자유치 '장기전'"))
        for title in ("한화생명, 애큐온 인수 완료", "토스, 300억 투자 유치", "웍스아웃, 시리즈C 투자유치 난항…100억 목표"):
            with self.subTest(title=title):
                self.assertFalse(is_non_deal_transaction_content(title))


class DisplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, index=0):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(minutes=index), "", "naver_news"), self.queries)

    def test_update_and_corner_markers_are_removed(self):
        for raw, shown in (("[2보] 삼성전자, 미국 데이터센터 냉각업체 모덱서스 19조원에 인수",
                            "삼성전자, 미국 데이터센터 냉각업체 모덱서스 19조원에 인수"),
                           ("[종목 브리핑] 티에스시, 경영권 매각 추진", "티에스시, 경영권 매각 추진"),
                           ("[Company Watch] 웍스아웃, 투자유치", "웍스아웃, 투자유치"),
                           ("[과기원NOW] UNIST 지원 스타트업", "UNIST 지원 스타트업"),
                           ("[2026 국감] 산은, KDB생명 매각", "[2026 국감] 산은, KDB생명 매각")):
            with self.subTest(raw=raw):
                self.assertEqual(renderers._telegram_display_title(raw, source_url="https://news.example/a"), shown)

    def test_related_companies_drop_quantities_labels_and_committees(self):
        cluster = IssueCluster(key="k", representative=self.row("삼성전자, 모덱서스 인수"), items=[])
        candidates = ["최대", "금액", "매출 등", "채권 잔액", "자본시장대전환위", "자대위", "기타수익거래", "SK일렉링크"]
        with patch.object(renderers, "_telegram_cluster_related_company_candidates", return_value=candidates):
            self.assertEqual(renderers._telegram_cluster_related_companies(cluster), ["SK일렉링크"])

    def test_confirmed_deal_does_not_print_an_earlier_stage_report_as_follow_up(self):
        primary = self.row("삼성전자, 미국 데이터센터 냉각업체 모덱서스 19조원에 인수")
        earlier = self.row("삼성전자, 美 데이터센터 냉각업체 모덱서스 인수 추진…20조원 규모", 1)
        self.assertIsNone(renderers._telegram_material_update_extra(primary, [earlier], {"price:20조원"}))
        pending = self.row("삼성전자, 美 데이터센터 냉각업체 모덱서스 인수 추진", 2)
        later = self.row("삼성전자, 美 데이터센터 냉각업체 모덱서스 19조원에 인수", 3)
        self.assertIs(renderers._telegram_material_update_extra(pending, [later], {"price:19조원"}), later)
        self.assertFalse(renderers._SPECULATIVE_STAGE_RE.search("한화, 애큐온 인수 협상 타결"))



def table(rows):
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>" for cells in rows) + "</table>"


class AffiliateCapitalInjectionTest(unittest.TestCase):
    # Rows as printed in the 12/01 filings (rcpNo 20261130601141, 20261130901055)
    # and the 12/03 퀀텀레일 filing (rcpNo 20261202900595).
    SUNTECH = [["1. 발행회사", "회사명(국적)", "(주)위드피에스(대한민국)", "대표이사", "이선휴"],
               ["", "자본금(원)", "1,824,750,000", "회사와 관계", "종속회사"],
               ["2. 취득내역", "취득주식수(주)", "154,700"], ["", "취득금액(원)", "3,000,097,100"],
               ["3. 취득후 소유주식수 및 지분비율", "소유주식수(주)", "494,450"], ["", "지분비율(%)", "95.15"],
               ["4. 취득방법", "현금취득(주주배정 유상증자 참여)"],
               ["5. 취득목적", "종속회사의 재무구조 개선을 통한 성장 도모"], ["6. 취득예정일자", "2026-12-09"]]

    def test_new_shares_of_a_controlled_company_are_not_a_transaction(self):
        self.assertEqual(acquisition_relationship(self.SUNTECH),
                         {"relation": "종속회사", "method": "현금취득(주주배정 유상증자 참여)"})
        for relation, method, expected in (
                ("종속회사", "현금취득(주주배정 유상증자 참여)", True),
                ("주요 종속회사", "대여금 출자전환", True),
                ("계열회사", "현금출자(신규 설립)", True),
                ("-", "전환사채의 전환권행사에 의한 취득", False),
                ("종속회사", "현금취득(구주 매수)", False),
                ("관계회사", "제3자배정 유상증자 참여", False)):
            with self.subTest(relation=relation, method=method):
                self.assertIs(is_affiliate_capital_injection({"relation": relation, "method": method}), expected)
        detail = extract_dart_transaction_detail(table(self.SUNTECH), corp_name="썬테크",
                                                 report_name="타법인주식및출자증권취득결정")
        self.assertTrue(detail["dart_affiliate_capital_injection"])
        self.assertTrue(detail["non_mna_corporate_action"])
        self.assertNotIn("relation", detail.get("transaction_material_fields", {}))
        filing = classify_item(NewsItem("썬테크 - 타법인주식및출자증권취득결정", "https://dart.fss.or.kr/x", "OpenDART",
                                        DAY, "", "dart", detail), load_queries())
        self.assertFalse(is_relevant(filing.item, filing))


if __name__ == "__main__":
    unittest.main()
