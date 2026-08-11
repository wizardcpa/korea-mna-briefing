from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import material_event_facts
from newsclipper.models import NewsItem
from newsclipper.taxonomy import (
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    EVENT_NON_DEAL,
    infer_control_effect,
)


def _news(title: str, *, snippet: str = "", suffix: str = "edge") -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/{suffix}",
        source="example.com",
        published_at=datetime(2026, 8, 11, tzinfo=timezone.utc),
        raw_snippet=snippet or title,
        origin="naver_news",
        metadata={},
    )


class August11ContentEdgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classify(self, title: str, *, snippet: str = "", suffix: str = "edge"):
        item = _news(title, snippet=snippet, suffix=suffix)
        return item, classify_item(item, self.queries)

    def test_adverse_funding_background_does_not_hide_named_mna_contract(self) -> None:
        item, classified = self._classify(
            "A사, B사 지분 60% 인수 계약 체결",
            snippet="B사는 지난해 500억 투자유치 중 사기 의혹을 받았다.",
            suffix="mna-with-funding-background",
        )

        self.assertEqual(classified.control_effect, CONTROL_TRANSFER)
        self.assertTrue(is_relevant(item, classified))

    def test_short_ray_hint_is_an_entity_token_not_a_substring(self) -> None:
        _item, classified = self._classify(
            "카카오, 디스플레이 사업부 인수",
            suffix="display-target",
        )

        self.assertNotEqual(classified.sector, "바이오/헬스케어")

    def test_funding_recipient_keeps_post_comma_sector_description(self) -> None:
        _item, classified = self._classify(
            "XYZ, AI 기반 의료기기 개발로 30억 투자유치",
            suffix="medical-funding-recipient",
        )

        self.assertEqual(classified.sector, "바이오/헬스케어")

    def test_ratio_only_or_unrelated_subsidiary_does_not_mark_internal_merger(self) -> None:
        ratio_only = extract_dart_transaction_detail(
            "<TABLE><TR><TD>합병비율</TD><TD>1:0</TD></TR></TABLE>",
            corp_name="알파",
            report_name="주요사항보고서(회사합병결정)",
        )
        unrelated = extract_dart_transaction_detail(
            """
            <TABLE>
              <TR><TD>존속회사</TD><TD>회사명</TD><TD>알파</TD></TR>
              <TR><TD>소멸회사</TD><TD>회사명</TD><TD>베타</TD></TR>
              <TR><TD>합병비율</TD><TD>1:0.6</TD></TR>
            </TABLE>
            <P>알파는 감마를 100% 자회사로 보유하고 있습니다.</P>
            """,
            corp_name="알파",
            report_name="주요사항보고서(회사합병결정)",
        )

        self.assertNotIn("internal_reorganization", ratio_only)
        self.assertNotIn("internal_reorganization", unrelated)

    def test_us_dollar_prefix_never_creates_a_won_price(self) -> None:
        title = "웹툰엔터, 1억미달러 들여 게임사 지분 인수"
        item, classified = self._classify(title, suffix="webtoon-us-dollar")

        self.assertEqual(list(iter_korean_won_amounts(title)), [])
        facts = material_event_facts([classified])
        self.assertIn("price:1억달러", facts)
        self.assertNotIn("price:1억원", facts)

    def test_explicit_management_rights_contract_outranks_minority_percentage(self) -> None:
        self.assertEqual(
            infer_control_effect(
                "A, B 지분 49%·경영권 인수 계약 체결…사업 확대 전망"
            ),
            CONTROL_TRANSFER,
        )
        self.assertEqual(
            infer_control_effect(
                "한화, KAI 지분 15.9%로 확대…경영권 인수 위한 사전 작업"
            ),
            CONTROL_NON_CONTROL,
        )

    def test_proceeds_analysis_requires_a_named_transaction_target(self) -> None:
        generic_targets = ("AI 기업", "해외 기업", "자회사")
        for index, target in enumerate(generic_targets):
            with self.subTest(target=target):
                item, classified = self._classify(
                    f"카카오, 자회사 매각대금 2조 어디에 쓸까…{target} 인수 검토",
                    suffix=f"generic-proceeds-{index}",
                )
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

        for index, target in enumerate(("베스핀글로벌", "대성기업")):
            with self.subTest(named_target=target):
                item, classified = self._classify(
                    f"카카오, 자회사 매각대금 2조 어디에 쓸까…{target} 인수 검토",
                    suffix=f"named-proceeds-target-{index}",
                )
                self.assertNotEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertTrue(is_relevant(item, classified))


if __name__ == "__main__":
    unittest.main()
