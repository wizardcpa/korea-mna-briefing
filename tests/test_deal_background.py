import unittest
from dataclasses import replace
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.deal_background import deal_background_reason
from newsclipper.models import NewsItem


DATE = datetime(2026, 12, 14, tzinfo=timezone.utc)


class DealBackgroundTests(unittest.TestCase):
    def setUp(self):
        self.proposal = NewsItem(
            "[칼럼] 해외는 아는데 국내 주주는 모르는 한빛의 매각",
            "https://paper.example.kr/a", "paper.example.kr", DATE,
            "7일 중국 경쟁당국이 공개한 기업결합 심사 자료에 계획이 담겼다. "
            "한빛은 매각 여부를 최종 확정하지 않았고, 해명공시 내용은 의문을 남겼다.",
        )
        self.patent = NewsItem(
            "한빛은 특허 방어, 별빛은 지분 인수…경쟁 속 협력",
            "https://paper.example.kr/b", "paper.example.kr", DATE,
            "특허 유지 판결이 나왔다. 계열사 간 지분 이전이라는 점이 특징이다. "
            "지분 거래의 최종 완료 여부와 판결의 영향은 아직 확인되지 않았다.",
        )

    def test_two_commentaries_are_excluded_under_specific_audit_reasons(self):
        for item, expected in ((self.proposal, "disclosure_commentary_on_prior_proposal"),
                               (self.patent, "patent_news_with_prior_intragroup_transfer")):
            with self.subTest(expected=expected):
                classified = classify_item(item, load_queries())
                reasons = {}
                self.assertFalse(is_relevant(item, classified, exclusion_reasons=reasons))
                self.assertEqual(reasons[id(classified)], expected)

    def test_new_signed_closed_or_approved_milestone_is_preserved(self):
        for item in (self.proposal, self.patent):
            for fact in ("양사가 오늘 주식매매계약을 체결했다.", "오늘 지분 이전을 완료했다.",
                         "공정위가 오늘 기업결합을 최종 승인했다.", "한빛이 매각 계약에 서명했다."):
                with self.subTest(title=item.title, fact=fact):
                    updated = replace(item, raw_snippet=item.raw_snippet + " | " + fact)
                    self.assertFalse(deal_background_reason(updated))

    def test_current_or_undated_disclosure_is_not_a_proven_recap(self):
        for old, new in (("7일", "14일"), ("7일", ""), ("해명공시", "발표 자료")):
            self.assertFalse(deal_background_reason(replace(
                self.proposal, raw_snippet=self.proposal.raw_snippet.replace(old, new))))

    def test_internal_transfer_and_unconfirmed_completion_are_both_required(self):
        for old, new in (("계열사 간 지분 이전", "외부 기업의 지분 취득"), ("아직 확인되지 않았다", "확인했다")):
            self.assertFalse(deal_background_reason(replace(
                self.patent, raw_snippet=self.patent.raw_snippet.replace(old, new))))
        self.assertFalse(deal_background_reason(replace(self.patent, origin="dart")))

    def test_a_target_date_for_signing_is_not_a_signed_contract(self):
        item = replace(self.proposal, raw_snippet=self.proposal.raw_snippet + " SPA 체결을 목표로 한다.")
        self.assertEqual(deal_background_reason(item), "disclosure_commentary_on_prior_proposal")
