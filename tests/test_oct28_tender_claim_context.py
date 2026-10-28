import unittest

from newsclipper.taxonomy import tender_offer_claim_context


class October28TenderClaimContextTests(unittest.TestCase):
    def test_current_warning_claim_and_target_denial_are_distinct(self):
        cases = (
            ("JYP 인수하겠다는데 연매출 66억…수상한 공개매수 발표 [시그널]", "warning"),
            ('日 투자그룹, JYP엔터 공개매수 추진에…금감원 "거래 예의주시"', "warning"),
            ('JYP Ent, 일본계 자본 공개매수설 해명…"지분 인수 제안 없어"', "denied"),
            ('한빛, 공개매수설에 "인수 제안을 받은 사실 없다"', "denied"),
            ('누리그룹 "한빛 인수하겠다"…공개매수 주장', "claim"),
        )
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(tender_offer_claim_context(title), expected)

    def test_actual_offer_rejection_and_background_warning_are_not_denials(self):
        for title in (
            "누리그룹, 한빛 공개매수 신고서 제출",
            "한빛, 누리그룹 인수 제안 거절…다른 공개매수 검토",
            "누리그룹, 한빛 공개매수 완료…주식 51% 확보",
            "누리그룹, 한빛 공개매수 완료…허위설 일축",
            "누리그룹, 한빛 공개매수 신고서 제출…금감원 예의주시",
            "한빛, 지난해 제안 없었지만 오늘 공개매수 신고서 접수",
            "한빛, 지분 인수 제안 없어",
        ):
            with self.subTest(title=title):
                self.assertEqual(tender_offer_claim_context(title, "앞서 금감원은 공개매수 허위 공시에 경고했다."), "")


if __name__ == "__main__":
    unittest.main()
