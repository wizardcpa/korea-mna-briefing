from datetime import datetime, timedelta
import hashlib
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import (
    _telegram_public_section, _telegram_material_update_extra,
    _telegram_cluster_lines, _telegram_delivered_facts,
)
from newsclipper.taxonomy import is_completed_acquisition_diligence


class October28EditorialClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classify(self, title, snippet=""):
        url = "https://example.com/news/20261027/" + hashlib.sha256(title.encode()).hexdigest()[:12]
        return classify_item(NewsItem(title, url,
            "fixture", datetime.fromisoformat("2026-10-27T16:00:00+09:00"), snippet, "naver_news"), self.queries)

    def section(self, row):
        return _telegram_public_section(IssueCluster("fixture", row, [row]))

    def test_past_sale_earnings_effect_is_not_a_current_deal(self):
        snippet = ("앞서 한화시스템은 지난 9월 18일 미국 자회사 HS USA 홀딩스가 보유한 "
            "한화필리조선소 지분 60% 전량을 한화디펜스USA 쉽빌딩에 매각하기로 결정했다. "
            "처분금액은 약 3251억원이며 처분 예정일은 오는 31일이다.")
        for title in (
            '[컨콜] 한화시스템 "3분기 순이익 감소, 필리조선소 지분 매각 영향"',
            "'필리조선소 매각' 한화시스템, 수출 호조에 3분기 영업익 60%↑",
            "푸른산업, 한빛공장 매각 영향에 3분기 순손실 확대",
        ):
            with self.subTest(title=title):
                row = self.classify(title, snippet)
                self.assertEqual((row.event_type, row.story_role), ("non_deal", "analysis"))
                self.assertFalse(is_relevant(row.item, row))

    def test_conference_calls_and_mixed_earnings_titles_keep_current_milestones(self):
        for title in (
            '[컨콜] 한화시스템 "오스탈USA 실사 완료…인수가격 논의 앞둬"',
            "푸른산업, 한빛공장 매각 계약 체결…3분기 순이익 개선 기대",
            "누리그룹, 한빛기업 인수 완료…실적 확대 추진",
        ):
            with self.subTest(title=title):
                row = self.classify(title)
                self.assertEqual(row.event_type, "mna")
                self.assertTrue(is_relevant(row.item, row))

    def test_quantified_remaining_owner_structure_is_governance_analysis(self):
        for title in (
            "[재계] 김동선, 최대주주 돼도···한화호텔 지분 50%는 별도 과제",
            "박민수, 최대주주 됐지만…푸른호텔 지분 45%는 남은 과제",
        ):
            with self.subTest(title=title):
                row = self.classify(title, "호텔은 과거 인수합병에 따른 자금 수요도 관리해야 한다.")
                self.assertEqual((row.event_type, row.story_role, row.deal_status), ("governance", "analysis", "unknown"))
                self.assertTrue(is_relevant(row.item, row))
                self.assertEqual(self.section(row), "지배구조·상속·승계")

    def test_hierarchy_change_has_reorganization_section_without_inventing_common_control(self):
        row = self.classify("이랜드이츠, 리테일 자회사 된다…지배구조 재편 착수",
            "2019년 7월 이랜드파크의 외식 사업 부문이 물적분할해 설립됐다.")
        self.assertEqual(row.event_type, "governance")
        self.assertEqual(row.control_effect, "unknown")
        self.assertTrue(is_relevant(row.item, row))
        self.assertEqual(self.section(row), "기업재편")
        external = self.classify("푸른기업, 누리그룹 자회사 된다…경영권 인수 계약 체결")
        self.assertEqual(external.event_type, "mna")

    def test_case_allocation_is_excluded_but_actual_enforcement_goes_to_legal_section(self):
        row = self.classify("주가조작 칼 빼든 중수청...증선위 고발 8건 일선청에 배당",
            "9월 16일에는 공개매수와 경영권 양수도 정보를 이용한 미공개정보 사건 4건을 의결했다.")
        self.assertEqual(row.event_type, "non_deal")
        self.assertFalse(is_relevant(row.item, row))
        concrete = self.classify("금감원, 한빛 경영권 매각 미공개정보 이용 2명 검찰 고발")
        self.assertTrue(is_relevant(concrete.item, concrete))
        self.assertEqual(self.section(concrete), "법·제도")

    def test_disputed_tender_warning_and_target_response_are_retained_as_unconfirmed(self):
        cases = (
            ("JYP 인수하겠다는데 연매출 66억…수상한 공개매수 발표 [시그널]", "review"),
            ('日 투자그룹, JYP엔터 공개매수 추진에…금감원 "거래 예의주시"', "review"),
            ('JYP Ent, 일본계 자본 공개매수설 해명…"지분 인수 제안 없어"', "denied"),
        )
        for title, status in cases:
            with self.subTest(title=title):
                row = self.classify(title, "이전에 다른 기업의 경영권 인수 계약을 체결한 바 있다.")
                self.assertEqual(row.event_type, "mna")
                self.assertEqual(row.deal_status, status)
                self.assertEqual(row.control_effect, "unknown")
                self.assertTrue(is_relevant(row.item, row))

    def test_ownership_report_methodology_does_not_create_a_tender_transaction(self):
        row = self.classify("대기업 오너일가 222명 지분변동…이재용 회장, 주식 5조원 취득 '1위'",
            "기업분석연구소 리더스인덱스가 올해 오너일가 주식 순취득을 조사했다. 공개매수, 상속, 증여 등 지분변동을 합산했다.")
        self.assertEqual((row.event_type, row.story_role, row.deal_status), ("governance", "analysis", "unknown"))
        self.assertTrue(is_relevant(row.item, row))

    def test_diligence_completion_is_not_prospective_denied_or_a_later_contract(self):
        for title in (
            "한빛 인수 실사 완료 예정", "한빛 인수 실사 완료 사실 아냐",
            "지난달 한빛 인수 실사 완료…실적 개선 기대", "한빛 인수 실사 완료…인수 계약 체결",
            "공장 실사 완료…생산라인 증설 준비",
        ):
            with self.subTest(title=title):
                self.assertFalse(is_completed_acquisition_diligence(title))

    def test_new_tender_card_keeps_same_target_response_without_inventing_a_delta(self):
        primary = self.classify("한빛 인수하겠다는데…수상한 공개매수 발표")
        response = self.classify('한빛, 공개매수설 해명…"인수 제안 없어"')
        unrelated = self.classify('푸른기업, 공개매수설 해명…"인수 제안 없어"')
        self.assertIs(_telegram_material_update_extra(primary, [unrelated, response]), response)
        self.assertIsNone(_telegram_material_update_extra(primary, [unrelated]))
        response.item.published_at -= timedelta(days=10)
        self.assertIsNone(_telegram_material_update_extra(primary, [response]))

    def test_warning_and_response_are_both_visible_and_only_visible_claim_facts_are_recorded(self):
        primary = self.classify("한빛 인수하겠다는데…수상한 공개매수 발표")
        response = self.classify('한빛, 공개매수설 해명…"인수 제안 없어"')
        cluster = IssueCluster("fixture", primary, [primary, response])
        text = "\n".join(_telegram_cluster_lines(cluster, 1, False))
        self.assertIn("해명·주의", text)
        self.assertIn("인수 제안 없어", text)
        self.assertIn("수상한 공개매수", text)
        delivered = _telegram_delivered_facts(cluster)
        self.assertTrue({"status:tender-claim-warning", "status:tender-claim-denied"}.issubset(delivered), delivered)
        self.assertFalse({"status:tender-offer", "stage:confirmed", "status:contract"}.intersection(delivered), delivered)


if __name__ == "__main__":
    unittest.main()
