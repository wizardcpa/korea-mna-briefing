"""Follow-up fixes to the 11/27 briefing, after the Codex changes in #34.

Headlines and snippets are from the 11/27 collection input (run 45909312388).
"""
import copy
import unittest
from datetime import datetime, timedelta

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import additive_particle_subject, named_people
from newsclipper.config import load_queries
from newsclipper.editorial_updates import loi_submission_headline
from newsclipper.event_history import (
    _delivered_report_of_corrected_filing, _delivered_unit_transfer_filing_covers, _headline_bridge_candidate,
    history_event_id,
)
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    _cluster_primary_item, _telegram_cluster_related_companies, _telegram_filing_label, _telegram_supplement_entries,
)
from newsclipper.event_history import material_event_facts
from newsclipper.target_market import _japan_listed_subject, _located_project, foreign_target_signal

DAY = datetime.fromisoformat("2026-11-26T15:00:00+09:00")


class November27FollowupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", index=0, origin="naver_news", metadata=None):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(hours=index), snippet, origin, copy.deepcopy(metadata or {})),
                             self.queries)

    def ids(self, rows):
        return [history_event_id(cluster) for cluster in run_daily_preflight(rows).clusters]

    def test_a_business_transfer_filing_link_reads_as_a_transfer(self):
        filing = self.row("아티스트컴퍼니 - [기재정정]주요사항보고서(영업양도결정)", "", origin="dart")
        self.assertEqual(_telegram_filing_label(filing), "영업 양도")

    # 2. Cross-day identity

    def test_an_additive_particle_is_not_part_of_the_name_sold(self):
        title = "더플레이어스도 매각…팩텀PE 춘천 골프장 회수 막바지"
        snippet = ("사모펀드(PEF) 운용사 팩텀프라이빗에쿼티(PE)가 강원도 춘천 소재 골프장들의 투자금 회수에 속도를 내고 "
                   "있다. 지난해 파가니카CC를 매각한 데 이어 최근 더플레이어스CC의 인수후보도 찾은 것으로 알려졌다.")
        self.assertEqual(additive_particle_subject("더플레이어스도", title, snippet), "더플레이어스CC")
        # 11/23 delivered this sale as event:ownership-transfer:더플레이어스cc.
        self.assertEqual(self.ids([self.row(title, snippet)]), ["event:ownership-transfer:더플레이어스cc"])
        # A body that uses the full form keeps it.
        self.assertEqual(additive_particle_subject("한라도", "한라도 매각 추진", "한라도는 매각을 추진한다."), "한라도")
        # Two different bare forms are ambiguous.
        self.assertEqual(additive_particle_subject("더플레이어스도", title, "더플레이어스CC와 더플레이어스GC"),
                         "더플레이어스도")

    def test_a_buyer_group_head_count_does_not_rename_a_disposal(self):
        metadata = {
            "transaction_party_roles": {"target": ["다보링크"], "buyer": ["멀리건투자조합 외 1인"], "seller": ["테라사이언스"]},
            "transaction_parties": ["테라사이언스", "다보링크", "멀리건투자조합 외 1인"],
            "transaction_type": "sale", "dart_is_correction": True, "dart_detail_status": "ok", "corp_code": "00373021",
            "dart_report_family": "주요사항보고서타법인주식및출자증권양도결정",
        }
        title = "테라사이언스 - [기재정정]주요사항보고서(타법인주식및출자증권양도결정)"
        filing = self.row(title, "[기재정정]주요사항보고서(타법인주식및출자증권양도결정)", origin="dart", metadata=metadata)
        # The same disposal was delivered three times as 다보링크|테라사이언스.
        self.assertEqual(self.ids([filing]), ["event:deal:다보링크|테라사이언스|acquisition"])

    def test_a_correction_filing_names_the_delivered_report_of_its_contract(self):
        filing = "드림인사이트 - [기재정정]최대주주변경을수반하는주식양수도계약체결"
        groups = [{"드림인사이트"}]
        self.assertTrue(_delivered_report_of_corrected_filing(
            "드림인사이트 41.73% 지분 양도 계약…최대주주 변경 예정", groups, [filing]))
        self.assertFalse(_delivered_report_of_corrected_filing("드림인사이트, 신제품 출시", groups, [filing]))
        # Another company's report and an original (uncorrected) filing do not qualify.
        self.assertFalse(_delivered_report_of_corrected_filing(
            "다른회사 41.73% 지분 양도 계약", groups, [filing]))
        self.assertFalse(_delivered_report_of_corrected_filing(
            "드림인사이트 41.73% 지분 양도 계약", groups, ["드림인사이트 - 최대주주변경을수반하는주식양수도계약체결"]))
        metadata = {"transaction_party_roles": {"buyer": ["케이바이오테크1호 신기술사업투자조합 외 1인"],
                                                "seller": ["김기철 외 3인"]},
                    "transaction_type": "control-transfer", "dart_is_correction": True, "corp_code": "01492688",
                    "dart_report_family": "최대주주변경을수반하는주식양수도계약체결"}
        row = self.row(filing, "[기재정정]최대주주변경을수반하는주식양수도계약체결", origin="dart", metadata=metadata)
        cluster = run_daily_preflight([row]).clusters[0]
        self.assertIsNotNone(_headline_bridge_candidate(history_event_id(cluster), cluster.items, {}, {}))

    def test_a_business_transfer_filing_covers_the_unit_sale_payment_report(self):
        filing = "아티스트컴퍼니 - [기재정정]주요사항보고서(영업양도결정)"
        groups = [{"아티스트컴퍼니"}]
        titles = ["정우성 지분 매각→광고 사업부 대금 지급 지연…아티스트컴퍼니, 잇단 잡음"]
        self.assertTrue(_delivered_unit_transfer_filing_covers(filing, groups, titles))
        self.assertFalse(_delivered_unit_transfer_filing_covers(filing, groups, ["아티스트컴퍼니, 신작 공개"]))
        self.assertFalse(_delivered_unit_transfer_filing_covers(filing, [{"다른회사"}], titles))

    def test_a_unit_sale_report_joins_the_same_day_transfer_filing(self):
        filing = self.row("아티스트컴퍼니 - [기재정정]주요사항보고서(영업양도결정)",
                          "[기재정정]주요사항보고서(영업양도결정)", origin="dart", metadata={
                              "transaction_party_roles": {"buyer": ["레인보우8"], "seller": ["아티스트컴퍼니"]},
                              "transaction_parties": ["아티스트컴퍼니", "레인보우8"], "transaction_type": "business-transfer",
                              "dart_is_correction": True, "corp_code": "01234567"})
        report = self.row("정우성 지분 매각→광고 사업부 대금 지급 지연…아티스트컴퍼니, 잇단 잡음",
                          "공동 창업자인 정우성의 사내이사 사임 및 지분 일부 매각에 이어 광고 사업부 매각 대금 지급 "
                          "일정에도 잇따라 차질이 빚어지면서다.", 1)
        clusters = run_daily_preflight([filing, report]).clusters
        joined = [c for c in clusters if len(c.items) == 2]
        self.assertEqual(len(joined), 1, [history_event_id(c) for c in clusters])
        self.assertNotIn("정우성", history_event_id(joined[0]))
        # Another company's unit sale stays apart.
        other = self.row("다른회사 광고 사업부 매각 대금 지급 지연", "다른회사의 광고 사업부 매각 대금이 지연됐다.", 2)
        self.assertEqual(len(run_daily_preflight([filing, other]).clusters), 2)

    def test_an_awards_appearance_of_a_holder_is_not_deal_news(self):
        from newsclipper.classifier import is_relevant
        row = self.row("정우성 지분 매각→특혜 의혹…이정재, 잡음 속 청룡영화상 등장 [셀럽...",
                       "정우성이 사내이사직을 내려놓은데 이어 보유 지분까지 일부 처분한 가운데 이정재는 자신이 최대주주로")
        self.assertFalse(is_relevant(row.item, row))

    # 3. People and public bodies

    def test_people_are_neither_the_company_sold_nor_related_companies(self):
        self.assertEqual(named_people("최대주주인 이정재의 사익 추구 의혹과 공동 창업자인 정우성의 사내이사 사임"), {"정우성"})
        self.assertEqual(named_people("이정재 배우 개인의 이익 추구"), {"이정재"})
        self.assertEqual(named_people("삼성전자는 국내 대표 기업이다. LG전자 배우기"), set())
        title = "정우성 지분 매각→광고 사업부 대금 지급 지연…아티스트컴퍼니, 잇단 잡음"
        snippet = ("최대주주인 이정재의 사익 추구 의혹과 공동 창업자인 정우성의 사내이사 사임 및 지분 일부 매각에 이어 광고 "
                   "사업부 매각 대금 지급 일정에도 잇따라 차질이 빚어지면서다. 이정재 배우 개인의 이익 추구라는 의혹")
        row = self.row(title, snippet)
        self.assertNotIn("정우성", row.item.metadata.get("companies", []))
        cluster = run_daily_preflight([row]).clusters[0]
        self.assertNotIn("정우성", history_event_id(cluster))
        self.assertFalse({"정우성", "이정재"}.intersection(_telegram_cluster_related_companies(cluster)))

    def test_a_province_selling_an_asset_is_not_the_company_sold(self):
        row = self.row("경기도, K-컬처밸리 아레나 704억원에 매각 추진…라이브네이션 컨소시엄 우선협상자",
                       "주관부서 역시 우선협상대상자에게 구조물을 매각하는 것이 타당하다고 판단했다.")
        self.assertEqual(self.ids([row]), ["event:ownership-transfer:k컬처밸리아레나"])

    # 5. Geography

    def test_a_korean_region_locates_a_project_and_a_four_digit_code_a_japanese_issuer(self):
        self.assertEqual(_located_project(
            "현대건설, 통영 해상풍력 RWE 지분 134억 인수…새 투자자 물색",
            "현대건설이 경남 통영 해상풍력 발전사업에 참여한 독일계 합작 파트너의 보유 지분을 전량 인수한다."),
            "통영 해상풍력")
        self.assertEqual(_located_project(
            "현대건설, 통영 해상풍력 RWE 지분 134억 인수", "현대건설이 해상풍력 발전사업 지분을 전량 인수한다."), "")
        snippet = "축전지 사업 운영체계 일원화 추진 도쿄가스(9531)는 26일 100% 자회사 니지오 합동회사를 흡수합병하기로 결정했다."
        self.assertEqual(_japan_listed_subject("도쿄가스, 니지오 흡수합병…2027년 4월 1일 효력", snippet), "도쿄가스")
        # A six-digit Korean code is not a Tokyo listing; a year is not a code.
        self.assertEqual(_japan_listed_subject("케이아이엔엑스, 공개매수", "케이아이엔엑스(093320)는 합동회사"), "")
        cluster = IssueCluster("x", self.row("A사, B사 인수", "A사(2026) 실적 발표"), [])
        cluster.items = [cluster.representative]
        self.assertFalse(foreign_target_signal(cluster))

    # 6. Representative headline

    def test_the_submission_leads_a_card_whose_reader_never_got_it(self):
        rows = [
            self.row('홈플러스 노조 "인수의향서 접수 확인 안 돼"…사측 답변 요구', "", 6),
            self.row("홈플러스 매각에 1곳 인수의향서 제출…인수여력이 관건", "홈플러스 매각 주관사는 인수의향서 1건을 접수했다.", 4),
            self.row("홈플러스, 인수의향서 접수 재확인…노조, M&A 협력키로", "매각주관사를 통해 공식적으로 접수를 재확인했다.", 1),
        ]
        self.assertTrue(loi_submission_headline(rows[1].item.title))
        self.assertFalse(loi_submission_headline(rows[0].item.title))
        self.assertFalse(loi_submission_headline(rows[2].item.title))
        cluster = IssueCluster("event:ownership-transfer:홈플러스", rows[2], rows)
        primary = _cluster_primary_item(cluster)
        self.assertNotIn("재확인", primary.item.title)
        entries = dict(_telegram_supplement_entries(primary, evidence_facts=material_event_facts(cluster),
                                                    related_companies=["노조", "삼일회계법인"]))
        self.assertEqual(entries.get("매각 측 인수의향서 접수 확인"), {"status:loi-receipt-confirmed"})
        # A union is no company in the deal.
        self.assertFalse(any("노조" in label for label in entries))
        # With no submission headline, the confirmation still leads.
        only = IssueCluster("event:ownership-transfer:홈플러스", rows[2], [rows[0], rows[2]])
        self.assertIn("재확인", _cluster_primary_item(only).item.title)


if __name__ == "__main__":
    unittest.main()
