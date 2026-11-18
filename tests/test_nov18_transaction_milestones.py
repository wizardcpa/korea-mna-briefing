import unittest
from datetime import datetime

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.event_semantics import completed_spac_milestones, has_confirmed_regulatory_approval, spac_merger_vote_passed
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts, public_cluster_section
from newsclipper.taxonomy import is_underwriting_or_acquisition_support


def classify(title, snippet):
    item = NewsItem(title, "https://example.com/news/123", "news", datetime.fromisoformat("2026-11-17T15:00:00+09:00"), snippet, "naver_news")
    return classify_item(item, load_queries())


class November18TransactionMilestones(unittest.TestCase):
    def test_insurance_capacity_is_not_a_sale_of_an_insurance_company(self):
        row = classify("삼성Re, 데이터센터 보험 판 키운다…2억달러 공동인수 추진",
                       "건설·운영·사이버 등 여러 보험종목에 분산된 위험을 종합적으로 평가하고 인수할 수 있는 체계")
        self.assertFalse(is_relevant(row.item, row))
        self.assertEqual(row.event_type, "non_deal")
        for title in ("가온금융, 데이터센터 전문 보험사 공동인수", "가온, 다온손보 지분 100% 인수",
                      "보험사 가온, 데이터센터 사업부 인수"):
            self.assertFalse(is_underwriting_or_acquisition_support(title, row.item.raw_snippet))

    def test_adviser_program_results_are_not_its_own_acquisition(self):
        row = classify("디유파트너스, 국내 첫 '인수창업' 모델로 인수 성공 사례 2건 배출",
                       "인수 대상 발굴부터 실사, 인수 완료까지 함께했다.")
        self.assertFalse(is_relevant(row.item, row))

    def test_shareholder_approval_survives_delivery_without_old_or_future_milestones(self):
        row = classify("셀트릭스, IBKS제25호스팩과 합병 승인",
                       "셀트릭스는 합병안이 양사 주주총회에서 모두 원안대로 가결됐다고 17일 밝혔다. "
                       "올해 9월 상장예비심사 승인을 받았다. 내년 1월 코스닥에 상장될 예정이다.")
        self.assertTrue(is_relevant(row.item, row))
        cluster, = run_daily_preflight([row]).clusters
        self.assertEqual(public_cluster_section(cluster), "스타트업·IPO")
        facts = material_event_facts(cluster)
        self.assertEqual(facts, {"status:merger-shareholder-approved"})
        self.assertIn("주주총회 합병안 가결", "\n".join(_telegram_cluster_lines(cluster, idx=1, include_stage=True)))
        delivered = _telegram_delivered_facts(cluster)
        self.assertIn("status:merger-shareholder-approved", delivered)
        self.assertFalse(delivered & {"status:regulatory-approved", "status:ipo-approved", "status:ipo-listed", "status:completed"})

    def test_pending_votes_and_other_approving_bodies_remain_distinct(self):
        self.assertFalse(spac_merger_vote_passed("누리, 한빛스팩 합병안 주총 가결 여부 주목"))
        self.assertFalse(spac_merger_vote_passed("누리, 한빛스팩 합병 승인", "지난해 합병안이 주총에서 가결됐다."))
        self.assertFalse(spac_merger_vote_passed("거래소, 누리와 한빛스팩 합병 승인", "주총에서 가결됐다."))
        self.assertTrue(has_confirmed_regulatory_approval("공정위, 누리와 한빛스팩 기업결합 승인"))

    def test_named_spac_approval_closing_and_listing_share_identity_but_advance_separately(self):
        base = "셀트릭스, IBKS제25호스팩과 합병"
        event = "event:capital-market:ibks제25호스팩|셀트릭스:spac-merger"
        for tail, snippet, milestones in (
            (" 승인", "양사 주주총회에서 합병안이 원안대로 가결됐다.", {"status:merger-shareholder-approved"}),
            (" 완료…내년 코스닥 상장 예정", "", {"status:completed"}),
            (" 완료…코스닥 신규 상장", "셀트릭스는 IBKS제25호스팩과 합병을 완료하고 코스닥 시장에 신규 상장했다.",
             {"status:completed", "status:ipo-listed"}),
            (" 후 코스닥 상장 완료", "", {"status:ipo-listed"}),
            (" 완료…코스닥 신규 상장", "셀트릭스는 자문했다. 대성은 코스닥 신규 상장했다.", {"status:completed"}),
        ):
            with self.subTest(tail=tail, snippet=snippet):
                row = classify(base + tail, snippet)
                self.assertTrue(is_relevant(row.item, row))
                cluster, = run_daily_preflight([row]).clusters
                self.assertEqual(history_event_id(cluster), event)
                self.assertEqual(public_cluster_section(cluster), "스타트업·IPO")
                facts = material_event_facts(cluster)
                self.assertEqual({f for f in facts if f.startswith("status:")}, milestones)
                self.assertTrue(milestones.issubset(_telegram_delivered_facts(cluster)))
        other, = run_daily_preflight([classify(base.replace("셀트릭스", "두리테크") + " 완료", "")]).clusters
        self.assertNotEqual(history_event_id(other), event)

    def test_spac_headlines_do_not_borrow_future_old_or_unrelated_listing(self):
        for title, snippet in (
            ("셀트릭스, IBKS제25호스팩과 합병 완료 예정", ""),
            ("셀트릭스, IBKS제25호스팩과 합병 후 코스닥 상장 추진", ""),
            ("셀트릭스, IBKS제25호스팩과 합병 완료…사실무근", ""),
            ("셀트릭스, IBKS제25호스팩과 합병 완료", "셀트릭스는 지난해 IBKS제25호스팩과 합병을 완료했다."),
            ("가온테크, 코스닥 신규 상장", "셀트릭스는 IBKS제25호스팩과 합병을 완료했다."),
        ):
            self.assertIsNone(completed_spac_milestones(title, snippet))
