import unittest

from newsclipper.company_extractor import ownership_statistics_evidence


class OwnershipStatisticsEvidenceTest(unittest.TestCase):
    def test_ranking_and_population_are_report_evidence(self):
        evidence = ownership_statistics_evidence(
            "대기업 오너일가 222명 지분변동…이재용 회장, 주식 5조원 취득 '1위'",
            "기업데이터연구소 CEO스코어 조사다. 지난 22일까지의 공시와 연내 공개매수 예정 물량도 포함했다.",
        )
        self.assertEqual(evidence, {
            "topic": "owner-shareholdings", "leader": "이재용",
            "population": "222", "organisation": "CEO스코어", "as_of": "22일",
        })

    def test_missing_report_dimensions_are_not_invented(self):
        evidence = ownership_statistics_evidence(
            "이재용, 올해 주식 5조원 순취득…대기업 오너 일가 1위",
            "예정된 증여·매매 계획과 공개매수 수량도 포함했다.",
        )
        self.assertEqual(evidence, {
            "topic": "owner-shareholdings", "leader": "이재용", "period": "올해",
        })

    def test_specific_succession_and_individual_trades_are_not_surveys(self):
        for title in (
            "김동선, 한화M&S 지분 공개매수…오너일가 승계 가속",
            "오너일가 지분 변동…이재용 회장 증여 완료",
            "이재용, 삼성물산 지분 취득…최대주주로",
            "기관, 올해 주식 순취득 1위…외국인 순위 역전",
        ):
            with self.subTest(title=title):
                self.assertEqual(ownership_statistics_evidence(title), {})


if __name__ == "__main__":
    unittest.main()
