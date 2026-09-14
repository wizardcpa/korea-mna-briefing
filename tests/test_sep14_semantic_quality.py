from __future__ import annotations

import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import infer_deal_status, is_tentative_transaction_milestone


class September14SemanticQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def classify(self, title: str, snippet: str = "", **metadata):
        return classify_item(
            NewsItem(
                title=title,
                raw_snippet=snippet,
                source="example.com",
                url="https://example.com/sep14-semantic",
                origin="naver_news",
                metadata=metadata,
            ),
            self.queries,
        )

    def test_spaced_acquisition_rumor_is_not_confirmed_by_price(self) -> None:
        for rumor in ("인수설", "인수 설", "인수  설", "인수\t설"):
            with self.subTest(rumor=rumor):
                title = f"강덕수 경영복귀 나서나 4100억 {rumor}…SK오션플랜트 경영권 누가 쥐..."
                item = self.classify(
                    title,
                    "SK오션플랜트 지분 31%를 보유하고 있다. 이전 인수 계약은 체결됐다.",
                    geography="domestic",
                )
                self.assertEqual(item.stage, "진행 중 딜/매각설")
                self.assertEqual(item.deal_status, "rumor")
                self.assertEqual(item.control_effect, "unknown")
                self.assertTrue(is_relevant(item.item, item))

    def test_rumor_suffix_is_local_and_explicit_contract_stays_signed(self) -> None:
        for action in ("인수", "매각", "합병"):
            with self.subTest(action=action):
                self.assertEqual(infer_deal_status(f"한빛그룹 {action} 설 확산", "확정 딜/공시"), "rumor")
        self.assertFalse(is_tentative_transaction_milestone("한빛그룹 인수 설명회 개최"))
        signed = self.classify("한빛그룹, 미래테크 4100억원 인수 계약 체결")
        self.assertEqual(signed.stage, "확정 딜/공시")
        self.assertEqual(signed.deal_status, "signed")
        completed = self.classify("한빛그룹, 미래테크 4100억원 인수 완료")
        self.assertEqual(completed.deal_status, "completed")

    def test_resolved_old_rumor_does_not_override_current_decision(self) -> None:
        confirmed = self.classify("인수설 현실로…SK하이닉스, 키옥시아 지분 매각 결정")
        self.assertEqual(confirmed.stage, "확정 딜/공시")
        self.assertEqual(confirmed.deal_status, "announced")
        for title in (
            "인수설 현실로?…SK하이닉스, 키옥시아 인수 결정 가능성",
            "인수설 현실로…SK하이닉스, 키옥시아 인수 완료 전망",
        ):
            with self.subTest(title=title):
                self.assertEqual(self.classify(title).deal_status, "rumor")

    def test_target_headline_industry_outranks_financing_and_ai_background(self) -> None:
        cases = (
            ("50년 주방가구 에넥스, 상폐 위기 속 경영권 매각·유증도 불확실", "소비재/유통"),
            ("'효율화 모색' GS칼텍스 콤파운드 사업부 매각, 남은 변수는", "제조/산업재"),
            ("‘군살 뺀 알짜’냐 ‘규모 잃은 마트’냐…홈플러스 M&A의 딜레마", "소비재/유통"),
        )
        for title, expected in cases:
            with self.subTest(title=title):
                item = self.classify(title, "금융투자업계와 은행, 자산운용사가 참여했다. AI 인공지능 플랫폼 업계도 주목했다.")
                self.assertEqual(item.sector, expected)

    def test_advisers_do_not_define_target_sector_and_unknown_stays_unknown(self) -> None:
        title = "크레센도 동아지질 매각 또 중단…주관사 KB 책임론"
        unknown = self.classify(title, "동아지질 매각 주관사 KB증권은 금융시장 상황과 자산운용사의 참여를 논의했다.")
        self.assertEqual(unknown.sector, "기타")
        known = self.classify(title, "동아지질은 토목 전문 건설업체다. 매각 주관사 KB증권은 금융시장 상황을 논의했다.")
        self.assertEqual(known.sector, "제조/산업재")
        financial = self.classify("새빛은행, 한빛보험 인수 계약 체결", "보험 사업을 인수한다.")
        self.assertEqual(financial.sector, "금융/핀테크")

    def test_structured_target_description_outranks_buyer_industry(self) -> None:
        item = self.classify(
            "한빛은행, 주방가구 업체 미래리빙 인수 계약 체결",
            "미래리빙 거래에는 금융기관과 자산운용사가 참여했다.",
            transaction_party_roles={"buyer": ["한빛은행"], "target": ["미래리빙"]},
        )
        self.assertEqual(item.sector, "소비재/유통")

    def test_smart_technology_is_not_a_retail_mart(self) -> None:
        item = self.classify("미래테크, 스마트 플랫폼 개발사 인수 계약 체결")
        self.assertEqual(item.sector, "테크/AI/SW")


if __name__ == "__main__":
    unittest.main()
