from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import (
    GOVERNANCE_STAGE,
    classify_item,
    is_relevant,
)
from newsclipper.company_extractor import extract_companies
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    CONTROL_BUSINESS_TRANSFER,
    CONTROL_NON_CONTROL,
    EVENT_GOVERNANCE,
    EVENT_MNA,
    EVENT_MINORITY_EQUITY,
    EVENT_NON_DEAL,
    GEO_DOMESTIC,
    GEO_CROSS_BORDER,
    GEO_OUTBOUND,
    STATUS_PROCESS,
)


def _news(title: str, snippet: str = "", *, suffix: str) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/aug12-{suffix}",
        source="example.com",
        published_at=datetime(2026, 8, 12, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin="naver_news",
        metadata={},
    )


class August12CoverageQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classify(self, title: str, snippet: str = "", *, suffix: str):
        item = _news(title, snippet, suffix=suffix)
        return item, classify_item(item, self.queries)

    def test_cardif_contract_imminent_is_domestic_unconfirmed_process(self) -> None:
        item, classified = self._classify(
            "한국투자금융지주, '카디프생명' 품는다",
            "한국투자금융지주는 카디프생명 인수를 위한 SPA 체결을 앞두고 있다.",
            suffix="cardif-process",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertNotEqual(classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(
            item.metadata.get("transaction_party_roles"),
            {
                "buyer": ["한국투자금융지주"],
                "target": ["카디프생명"],
            },
        )

    def test_cardif_denial_never_becomes_a_signed_or_confirmed_deal(self) -> None:
        item, classified = self._classify(
            "한국투자금융지주, 카디프생명 인수 SPA 체결 앞둔 것은 사실 아니다",
            "회사 측은 SPA 체결을 앞둔 것은 사실이 아니라고 밝혔다.",
            suffix="cardif-denial",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertNotEqual(classified.stage, "확정 딜/공시")
        self.assertNotIn(classified.deal_status, {"signed", "completed"})
        self.assertIn("부인", classified.tags)
        self.assertTrue(is_relevant(item, classified))

    def test_norang_sale_launch_keeps_target_and_drops_adviser(self) -> None:
        item, classified = self._classify(
            "노랑통닭 재매각 시동…BDA파트너스 주관사 선정",
            "노랑푸드는 매각 주관사로 BDA파트너스를 선정했다.",
            suffix="norang-sale",
        )

        companies = extract_companies(item)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, STATUS_PROCESS)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))
        self.assertIn("노랑통닭", companies)
        self.assertIn("노랑푸드", companies)
        self.assertNotIn("BDA파트너스", companies)
        self.assertEqual(
            item.metadata.get("transaction_party_roles"),
            {"seller": ["노랑푸드"], "target": ["노랑통닭"]},
        )

    def test_hline_carveout_is_domestic_business_transfer(self) -> None:
        item, classified = self._classify(
            "'8300억 빅딜' 에이치라인해운, SW해운에 석탄 수송 사업부 넘긴다",
            "에이치라인해운이 SW해운에 석탄 수송 사업부를 8291억원에 양도한다.",
            suffix="hline-carveout",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.control_effect, CONTROL_BUSINESS_TRANSFER)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertEqual(classified.sector, "부동산/물류")
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(
            item.metadata.get("transaction_party_roles"),
            {
                "seller": ["에이치라인해운"],
                "buyer": ["SW해운"],
                "target": ["석탄 수송 사업부"],
            },
        )
        self.assertEqual(
            set(extract_companies(item)),
            {"에이치라인해운", "SW해운"},
        )

    def test_hanwha_austal_usa_is_crossborder_even_without_country_metadata(self) -> None:
        for index, title in enumerate(
            (
                "한화 ‘오스탈 USA’ 1.7조원에 인수 추진…美함정시장 정조준",
                "한화, 1조7천억 규모 '오스탈USA' 인수 추진. 美 방산 직접 진출",
            ),
            1,
        ):
            with self.subTest(title=title):
                item, classified = self._classify(
                    title,
                    "한화가 미국 조선사 오스탈 USA 인수를 추진한다.",
                    suffix=f"austal-{index}",
                )
                self.assertIn(
                    classified.geography,
                    {GEO_CROSS_BORDER, GEO_OUTBOUND},
                )
                self.assertTrue(is_relevant(item, classified))

    def test_openai_employee_secondary_sale_is_not_mna(self) -> None:
        item, classified = self._classify(
            "오픈AI, IPO 본격 시동…70억달러 규모 지분 매각 완료",
            "전·현직 임직원이 보유 구주를 투자자에게 매각한 세컨더리 거래다.",
            suffix="openai-secondary",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

        title_only, title_only_classified = self._classify(
            "오픈AI, IPO 본격 시동…70억달러 규모 지분 매각 완료",
            suffix="openai-secondary-title-only",
        )
        self.assertEqual(title_only_classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(title_only, title_only_classified))

    def test_ipo_context_does_not_hide_named_stake_or_control_sale(self) -> None:
        for title, snippet, suffix in (
            (
                "상장사 카카오, 자회사 카카오모빌리티 지분 매각 계약",
                "MBK가 60%를 인수해 최대주주로 변경된다.",
                "ipo-control-sale",
            ),
            (
                "카카오모빌리티, IPO 앞두고 LG전자에 지분 매각 계약",
                "LG전자가 지분 20%를 인수해 2대주주가 된다.",
                "ipo-named-minority",
            ),
        ):
            with self.subTest(title=title):
                item, classified = self._classify(title, snippet, suffix=suffix)
                self.assertNotEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertTrue(is_relevant(item, classified))

    def test_multi_deal_insurance_market_overview_is_not_a_transaction(self) -> None:
        item, classified = self._classify(
            "보험사 M&A 판 커졌다…KDB·예별·롯데 '결국 자본 싸움'",
            "KDB생명·예별손보·롯데손보 등 여러 매각 후보와 원매자를 묶어 분석했다.",
            suffix="insurance-overview",
        )

        self.assertEqual(classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(item, classified))

    def test_posco_prs_sale_is_non_control_capital_restructuring(self) -> None:
        item, classified = self._classify(
            "포스코그룹, 포스코인터내셔널·포스코DX 지분 일부 PRS 매각",
            "각사 지분 약 50%와 최대주주 지위를 유지하는 자본재조정이다.",
            suffix="posco-prs",
        )

        self.assertEqual(classified.stage, GOVERNANCE_STAGE)
        self.assertEqual(classified.event_type, EVENT_GOVERNANCE)
        self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(item, classified))
        self.assertNotIn("상장사", extract_companies(item))
        self.assertNotIn("PRS", extract_companies(item))

    def test_prs_control_loss_or_uncertainty_is_not_forced_non_control(self) -> None:
        for snippet, suffix in (
            ("최대주주 지위 유지 여부가 불투명하다.", "prs-uncertain"),
            ("매각 후 최대주주 지위를 유지하지 못한다.", "prs-loss"),
            ("과거에는 지배력을 유지했지만 이번에는 경영권이 이전된다.", "prs-transfer"),
        ):
            with self.subTest(snippet=snippet):
                _, classified = self._classify(
                    "포스코그룹, 계열사 지분 일부 PRS 매각",
                    snippet,
                    suffix=suffix,
                )
                self.assertNotEqual(
                    classified.control_effect,
                    CONTROL_NON_CONTROL,
                )

    def test_trademark_only_purchase_is_not_mna_but_business_transfer_is(self) -> None:
        trademark, trademark_classified = self._classify(
            "페트리코, 커피베이 상표권 인수",
            "커피베이 상표권만 양수했다.",
            suffix="coffeebay-trademark",
        )
        business, business_classified = self._classify(
            "페트리코, 커피베이 브랜드 사업 포괄양수도 계약 체결",
            "커피베이 가맹사업과 영업권을 포괄 양수한다.",
            suffix="coffeebay-business",
        )

        self.assertEqual(trademark_classified.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(trademark, trademark_classified))
        self.assertEqual(business_classified.event_type, EVENT_MNA)
        self.assertEqual(
            business_classified.control_effect,
            CONTROL_BUSINESS_TRANSFER,
        )
        self.assertTrue(is_relevant(business, business_classified))

        company, company_classified = self._classify(
            "페트리코, 커피베이 인수…상표권도 확보",
            "커피베이 법인과 가맹사업 전체를 인수했다.",
            suffix="coffeebay-company",
        )
        self.assertNotEqual(company_classified.event_type, EVENT_NON_DEAL)
        self.assertTrue(is_relevant(company, company_classified))

    def test_historical_capstec_snippet_does_not_pollute_current_cns_sale(self) -> None:
        item, classified = self._classify(
            "C&S자산관리 매각 본격화…원매자 물색",
            "과거 제네시스PE가 캡스텍 인수 우선협상대상자로 선정됐다.",
            suffix="cns-current-sale",
        )

        companies = extract_companies(item)
        self.assertTrue(is_relevant(item, classified))
        self.assertIn("C&S자산관리", companies)
        self.assertNotIn("제네시스PE", companies)
        self.assertNotIn("캡스텍", companies)

    def test_ipo_framing_does_not_hide_named_stake_or_control_sale(self) -> None:
        control, control_classified = self._classify(
            "상장사 카카오, 자회사 카카오모빌리티 지분 매각 계약",
            "MBK가 60%를 인수해 최대주주가 된다.",
            suffix="ipo-control-sale",
        )
        minority, minority_classified = self._classify(
            "카카오모빌리티, IPO 앞두고 LG전자에 지분 20% 매각 계약",
            "LG전자는 전략적 투자자로 참여해 2대주주가 된다.",
            suffix="ipo-minority-sale",
        )

        self.assertEqual(control_classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(control, control_classified))
        self.assertIn(
            minority_classified.event_type,
            {EVENT_MNA, EVENT_MINORITY_EQUITY},
        )
        self.assertTrue(is_relevant(minority, minority_classified))

    def test_ip_rights_do_not_hide_a_company_or_comprehensive_business_purchase(self) -> None:
        company, company_classified = self._classify(
            "페트리코, 커피베이 인수…상표권도 확보",
            "커피베이 법인과 가맹사업 전체를 인수했다.",
            suffix="coffeebay-company",
        )
        business, business_classified = self._classify(
            "페트리코, 커피베이 상표권 포함 자산 일체 인수",
            "가맹점 계약과 운영 조직 등 사업 자산 일체를 양수했다.",
            suffix="coffeebay-assets",
        )

        for item, classified in (
            (company, company_classified),
            (business, business_classified),
        ):
            self.assertEqual(classified.event_type, EVENT_MNA)
            self.assertTrue(is_relevant(item, classified))

    def test_prs_retained_control_does_not_accept_negation_or_historical_context(self) -> None:
        cases = (
            (
                "포스코홀딩스, 포스코DX 지분 PRS 매각…경영권 유지 여부 불투명",
                "매각 후 경영권 변동 가능성이 제기됐다.",
                "uncertain",
            ),
            (
                "포스코홀딩스, 포스코DX 지분 PRS 매각…최대주주 지위 유지 못한다",
                "매각 후 최대주주가 변경된다.",
                "negated",
            ),
            (
                "포스코홀딩스, 포스코DX 지분 PRS 매각",
                "과거 거래에서는 최대주주 지위를 유지했다. 이번 매각 후 경영권은 MBK로 넘어간다.",
                "historical",
            ),
        )

        for title, snippet, suffix in cases:
            _item, classified = self._classify(
                title,
                snippet,
                suffix=f"prs-{suffix}",
            )
            self.assertFalse(
                classified.event_type == EVENT_GOVERNANCE
                and classified.control_effect == CONTROL_NON_CONTROL,
                msg=suffix,
            )

    def test_cardif_pre_signing_synonyms_remain_unconfirmed_processes(self) -> None:
        titles = (
            "한국투자금융지주, BNP파리바카디프생명 인수 협상 막바지",
            "한국투자금융지주, 카디프생명 인수 SPA 체결 임박",
            "한국투자금융지주, 카디프생명 인수 본계약 앞둬",
        )
        for index, title in enumerate(titles):
            item, classified = self._classify(
                title,
                "양측은 거래 조건을 협상 중이며 계약은 아직 체결되지 않았다.",
                suffix=f"cardif-presign-{index}",
            )
            self.assertEqual(classified.event_type, EVENT_MNA)
            self.assertEqual(classified.deal_status, STATUS_PROCESS)
            self.assertNotEqual(classified.stage, "확정 딜/공시")
            self.assertTrue(is_relevant(item, classified))

    def test_phumneunda_partnership_is_not_an_acquisition(self) -> None:
        item, classified = self._classify(
            "신한금융, 카디프생명 품는다…공동 마케팅 협약",
            "양사는 지분 인수나 경영권 거래는 없다고 밝혔다.",
            suffix="phumneunda-partnership",
        )

        self.assertNotEqual(classified.event_type, EVENT_MNA)
        self.assertFalse(is_relevant(item, classified))

    def test_phumneunda_non_company_target_is_not_an_acquisition(self) -> None:
        for index, target in enumerate(
            ("AI", "인공지능 기술", "플랫폼", "서비스", "콘텐츠")
        ):
            item, classified = self._classify(
                f"삼성전자, {target} 품는다…스마트폰 혁신",
                f"신제품에 {target}을 적용한다.",
                suffix=f"phumneunda-non-company-{index}",
            )
            self.assertNotEqual(classified.event_type, EVENT_MNA)
            self.assertFalse(is_relevant(item, classified))

    def test_coffeebay_ip_headline_with_comprehensive_business_scope_is_mna(self) -> None:
        item, classified = self._classify(
            "페트리코, 커피베이 상표권 인수",
            "커피베이 가맹사업과 영업권, 운영 조직을 포괄 양수했다.",
            suffix="coffeebay-ip-comprehensive-business",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(
            item.metadata.get("transaction_party_roles"),
            {"buyer": ["페트리코"], "target": ["커피베이"]},
        )
        self.assertIn("커피베이", extract_companies(item))
        self.assertNotIn("상표권", extract_companies(item))

    def test_insurance_roundup_with_concrete_preferred_bidder_is_kept(self) -> None:
        item, classified = self._classify(
            "보험사 M&A 판 커졌다…KDB·예별·롯데, 하나금융 우협 선정",
            "KDB생명 매각 우선협상대상자로 하나금융이 선정됐다.",
            suffix="insurance-preferred-bidder",
        )

        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item, classified))

    def test_property_and_seized_asset_resale_launches_are_not_mna(self) -> None:
        titles = (
            "롯데건설, 미분양 아파트 재매각 시동",
            "신한은행, 압류 아파트 재매각 시동",
        )
        for index, title in enumerate(titles):
            item, classified = self._classify(
                title,
                "법원 경매가 유찰돼 자산을 다시 매각한다.",
                suffix=f"asset-resale-{index}",
            )
            self.assertNotEqual(classified.event_type, EVENT_MNA)
            self.assertFalse(is_relevant(item, classified))


if __name__ == "__main__":
    unittest.main()
