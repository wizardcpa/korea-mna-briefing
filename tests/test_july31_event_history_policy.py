from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.amounts import (
    canonical_korean_won_amount,
    parse_korean_won_amount,
)
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    load_event_ledger,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import _transaction_amount, render_telegram
from newsclipper.sources.dart import dart_event_family_keys


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 7, 31, 8, tzinfo=KST)


def _item(
    title: str,
    url: str,
    *,
    raw_snippet: str | None = None,
    origin: str = "naver_news",
    metadata: dict[str, object] | None = None,
    control_effect: str = "unknown",
    deal_status: str = "process",
    stage: str = "진행 중 딜/매각설",
    event_type: str = "mna",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source="OpenDART" if origin == "dart" else "example.com",
            published_at=AS_OF,
            raw_snippet=raw_snippet if raw_snippet is not None else title,
            origin=origin,
            metadata=metadata or {},
        ),
        stage=stage,
        sector="기타",
        confidence="높음",
        score=90,
        summary=title,
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        geography="domestic",
        story_role="transaction",
    )


def _briefing(
    items: list[ClassifiedItem],
    display: list[str],
    statuses: dict[str, str],
    facts: dict[str, list[str]],
    *,
    delivered_facts: dict[str, list[str]] | None = None,
) -> Briefing:
    return Briefing(
        generated_at=AS_OF,
        items=items,
        top_items=[],
        display_event_ids=display,
        event_statuses=statuses,
        event_facts=facts,
        delivered_event_facts=delivered_facts,
    )


class July31EventHistoryPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_sk_siltron_amount_variants_share_one_canonical_price_fact(
        self,
    ) -> None:
        titles = [
            "SK, 두산과 SK실트론 2조3천억 규모 지분매각 계약 체결",
            "두산, 2조 3,000억 원에 SK실트론 인수",
            "두산, SK실트론 2.3조에 인수",
            "두산, 23000억원에 SK실트론 인수",
            "두산, SK실트론 지분 70.6% 인수...2조3000억원 규모",
        ]
        items = [
            _item(
                title,
                f"https://example.com/sk-siltron-{index}",
                deal_status="signed",
                stage="확정 딜/공시",
            )
            for index, title in enumerate(titles)
        ]

        price_facts = {
            fact
            for fact in material_event_facts(items)
            if fact.startswith("price:")
        }

        self.assertEqual(price_facts, {"price:2.3조원"})
        self.assertEqual(
            {_transaction_amount(item) for item in items},
            {"2조 3,000억 원"},
        )
        self.assertNotIn("price:23조원", price_facts)

    def test_korean_won_amount_unit_boundaries_do_not_collapse_23jo(self) -> None:
        cases = {
            "9,999억원": "9999억원",
            "10,000억원": "1조원",
            "2조3천억": "2.3조원",
            "23조": "23조원",
        }

        normalized: dict[str, str] = {}
        for raw, expected in cases.items():
            parsed = parse_korean_won_amount(raw)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            normalized[raw] = canonical_korean_won_amount(parsed)
            self.assertEqual(normalized[raw], expected)

        self.assertNotEqual(normalized["2조3천억"], normalized["23조"])

    def test_exchange_roundup_snippet_does_not_replace_standalone_ipo_identity(
        self,
    ) -> None:
        standalone = _item(
            "래블업, 코스닥 상장예비심사 승인",
            "https://example.com/lablup-ipo",
            raw_snippet=(
                "한국거래소는 래블업·엠비디·멜콘 등 3개사의 "
                "상장예비심사 승인 결과를 발표했다."
            ),
            metadata={
                "companies": ["래블업", "엠비디", "멜콘", "한국거래소"],
            },
            event_type="ipo",
            deal_status="announced",
            stage="VC/스타트업 투자",
        )

        cluster = cluster_items([standalone])[0]

        self.assertEqual(
            history_event_id(cluster),
            "event:capital-market:래블업:ipo",
        )

    def test_confirmed_news_stake_increase_is_a_material_update(self) -> None:
        first = classify_item(
            NewsItem(
                title="삼성SDS, 두나무 지분 4% 취득…전략적 투자",
                url="https://example.com/dunamu-stake-4",
                source="example.com",
                published_at=AS_OF,
                raw_snippet="",
                origin="naver_news",
                metadata={},
            ),
            self.queries,
        )
        increased = classify_item(
            NewsItem(
                title="삼성SDS, 두나무 지분 8% 추가 취득…전략적 투자",
                url="https://example.com/dunamu-stake-8",
                source="example.com",
                published_at=AS_OF + timedelta(days=1),
                raw_snippet="",
                origin="naver_news",
                metadata={},
            ),
            self.queries,
        )

        first_cluster = cluster_items([first])[0]
        increased_cluster = cluster_items([increased])[0]
        event_id = history_event_id(first_cluster)
        self.assertEqual(event_id, history_event_id(increased_cluster))
        self.assertIn("stake-ratio:4", material_event_facts(first_cluster))
        self.assertIn("stake-ratio:8", material_event_facts(increased_cluster))

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [first],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([first], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            deltas: dict[str, list[str]] = {}
            next_display, next_statuses, _ = evaluate_event_history(
                [increased],
                ledger,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=deltas,
            )

        self.assertEqual(next_display, [event_id])
        self.assertEqual(next_statuses[event_id], "updated")
        self.assertIn("stake-ratio:8", deltas[event_id])

    def test_tentative_news_stake_ratios_are_not_material_facts(self) -> None:
        cases = (
            ("삼성SDS, 두나무 지분 12% 인수설", "rumor"),
            ("삼성SDS, 두나무 지분 12% 취득 검토", "review"),
            # The taxonomy currently treats this wording as announced; the
            # history layer must still fail closed on the tentative qualifier.
            ("삼성SDS, 두나무 지분 12% 인수 가능성", "announced"),
        )
        for index, (title, expected_status) in enumerate(cases):
            with self.subTest(title=title):
                classified = classify_item(
                    NewsItem(
                        title=title,
                        url=f"https://example.com/tentative-stake-{index}",
                        source="example.com",
                        published_at=AS_OF,
                        raw_snippet="",
                        origin="naver_news",
                        metadata={},
                    ),
                    self.queries,
                )

                self.assertEqual(classified.deal_status, expected_status)
                self.assertFalse(
                    any(
                        fact.startswith("stake-ratio:")
                        for fact in material_event_facts([classified])
                    )
                )

    def test_contract_rumor_does_not_consume_the_later_signing_update(self) -> None:
        metadata = {"companies": ["램프"], "transaction_parties": ["램프"]}
        rumor = _item(
            "램프 매각 본계약설에 고용불안 확산",
            "https://example.com/lamp-rumor",
            metadata=metadata,
            deal_status="rumor",
            control_effect="control_transfer",
        )
        signed = _item(
            "램프 매각 본계약 체결",
            "https://example.com/lamp-signed",
            metadata=metadata,
            deal_status="signed",
            stage="확정 딜/공시",
            control_effect="control_transfer",
        )

        self.assertNotIn("status:contract", material_event_facts([rumor]))
        self.assertIn("status:contract", material_event_facts([signed]))

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [rumor],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([rumor], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            deltas: dict[str, list[str]] = {}
            next_display, next_statuses, _ = evaluate_event_history(
                [signed],
                ledger,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=deltas,
            )

        event_id = history_event_id(cluster_items([signed])[0])
        self.assertEqual(next_display, [event_id])
        self.assertEqual(next_statuses[event_id], "updated")
        self.assertIn("status:contract", deltas[event_id])

    def test_rhetorical_company_prefix_is_not_a_transaction_party(self) -> None:
        item = _item(
            "기로에 선 에넥스, 결국 새 주인 맞나",
            "https://example.com/enex-rhetorical",
            metadata={"companies": ["에넥스"], "transaction_parties": ["에넥스"]},
            deal_status="rumor",
            control_effect="control_transfer",
        )

        facts = material_event_facts([item])

        self.assertFalse(
            any(fact.startswith("party:기로에선") for fact in facts),
            facts,
        )

    def test_classifier_only_control_addition_does_not_resend_cj_followup(self) -> None:
        first = _item(
            "CJ제일제당, 전분당 사업 매각 추진…몸값 3000억원",
            "https://example.com/cj-day-1",
            control_effect="business_transfer",
        )
        followup = [
            _item(
                "CJ제일제당 전분당 사업 매각 추진…몸값 3000억원",
                "https://example.com/cj-day-2",
                control_effect="business_transfer",
            ),
            _item(
                "CJ제일제당, 전분당 매각 속도",
                "https://example.com/cj-day-2-taxonomy",
                control_effect="control_transfer",
            ),
        ]

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [first],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([first], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            display, statuses, _ = evaluate_event_history(
                followup,
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        event_id = history_event_id(cluster_items(followup)[0])
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_comparison_snippet_does_not_add_other_deal_round_price_or_control(self) -> None:
        item = _item(
            "KG캐피탈, 매각 본입찰 돌입",
            "https://example.com/kg-current-sale",
            raw_snippet=(
                "한빛테크는 시리즈B 투자 후 매각가 500억원에 "
                "경영권 인수 계약을 체결했다."
            ),
            metadata={
                "company_candidates_by_source": {
                    "title": ["KG캐피탈"],
                    "snippet": ["한빛테크"],
                },
                "companies": ["KG캐피탈", "한빛테크"],
            },
            control_effect="control_transfer",
        )

        facts = material_event_facts([item])

        self.assertNotIn("round:series-b", facts)
        self.assertNotIn("price:500억원", facts)
        self.assertNotIn("condition:control-transfer", facts)

    def test_background_financial_amounts_are_not_deal_prices(self) -> None:
        cases = [
            _item(
                '"5800억 대출 급한 불 껐다"…'
                "이지스, 홈플러스 영등포점 매각 완료",
                "https://example.com/homeplus-store",
            ),
            _item(
                "가비아, 공개매수에 에스피소프트 보유 지분 가치 "
                "'주목'…평가차익 93억",
                "https://example.com/gabia-valuation-gain",
            ),
            _item(
                "우버, 배민 인수 절차 착수…공정위 기업결합 심사 본격화",
                "https://example.com/uber-baemin-review",
                raw_snippet=(
                    "우버와 배민이 속한 시장의 연간 거래액은 22조원이며 "
                    "관련 과징금은 148억원으로 집계됐다."
                ),
            ),
        ]

        for item in cases:
            with self.subTest(title=item.item.title):
                self.assertFalse(
                    {
                        fact
                        for fact in material_event_facts([item])
                        if fact.startswith("price:")
                    }
                )

    def test_direct_snippet_transaction_price_is_still_material(self) -> None:
        item = _item(
            "새움PE, 가비아 공개매수 추진",
            "https://example.com/gabia-explicit-price",
            raw_snippet=(
                "새움PE는 가비아 주식을 주당 42,000원에 "
                "공개매수한다고 밝혔다."
            ),
        )

        self.assertIn("price:42000원", material_event_facts([item]))

    def test_regulatory_approval_application_is_not_an_approval(self) -> None:
        review = _item(
            "대한항공, 자회사 지분 인수 일정 연기…공정위 심사 지연",
            "https://example.com/koreanair-review",
            raw_snippet=(
                "대한항공은 공정위에 기업결합 승인 신청을 제출했으며 "
                "현재 심사가 진행 중이다."
            ),
            deal_status="regulatory_review",
        )
        approval = _item(
            "공정위, 대한항공의 자회사 인수 기업결합 승인",
            "https://example.com/koreanair-approved",
            deal_status="regulatory_review",
        )

        review_facts = material_event_facts([review])
        approval_facts = material_event_facts([approval])

        self.assertIn("status:regulatory-review", review_facts)
        self.assertNotIn("status:regulatory-approved", review_facts)
        self.assertIn("status:regulatory-approved", approval_facts)

    def test_regulatory_approval_waiting_phrase_remains_under_review(
        self,
    ) -> None:
        waiting = _item(
            "공정위 기업결합 승인을 기다리는 한빛산업",
            "https://example.com/regulatory-approval-waiting",
            deal_status="regulatory_review",
        )

        facts = material_event_facts([waiting])

        self.assertIn("status:regulatory-review", facts)
        self.assertNotIn("status:regulatory-approved", facts)

    def test_same_timestamp_dart_receipt_order_resolves_terminal_state(
        self,
    ) -> None:
        common_metadata = {
            "companies": ["교보15호스팩", "가상기업"],
            "transaction_parties": ["교보15호스팩", "가상기업"],
            "transaction_type": "merger",
        }
        completed = _item(
            "교보15호스팩 - 합병등종료보고서(합병)",
            (
                "https://dart.fss.or.kr/dsaf001/main.do?"
                "rcpNo=20260731000100"
            ),
            origin="dart",
            metadata={
                **common_metadata,
                "receipt_no": "20260731000100",
            },
            deal_status="completed",
            stage="확정 딜/공시",
        )
        failed = _item(
            (
                "교보15호스팩 - "
                "기업인수목적회사관련합병취소ㆍ부인사실발생"
            ),
            (
                "https://dart.fss.or.kr/dsaf001/main.do?"
                "rcpNo=20260731000200"
            ),
            origin="dart",
            metadata={
                **common_metadata,
                "receipt_no": "20260731000200",
            },
            deal_status="failed",
            stage="딜 무산/후속",
        )

        # Put the older completion second so list position cannot accidentally
        # make it look newer than the higher DART receipt number.
        facts = material_event_facts([failed, completed])

        self.assertIn("status:failed", facts)
        self.assertIn("filing:deal-cancellation", facts)
        self.assertNotIn("status:completed", facts)
        self.assertNotIn("stage:confirmed", facts)

    def test_dart_attachment_correction_uses_same_family_without_resending(self) -> None:
        original = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000001",
            transaction_value="100000000000",
            include_parties=True,
        )
        correction = self._dart_merger(
            "[첨부정정]주요사항보고서(회사합병결정)",
            "20260731000011",
            transaction_value="100000000000",
            include_parties=False,
            correction=True,
            original_receipt_no="20260730000001",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [original],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([original], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            display, statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        correction_id = history_event_id(cluster_items([correction])[0])
        self.assertEqual(display, [])
        self.assertEqual(statuses[correction_id], "unchanged")

    def test_dart_correction_with_changed_transaction_value_is_an_update(self) -> None:
        original = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000001",
            transaction_value="100000000000",
            include_parties=True,
        )
        correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000012",
            transaction_value="120000000000",
            include_parties=False,
            correction=True,
            original_receipt_no="20260730000001",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [original],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([original], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            deltas: dict[str, list[str]] = {}
            display, statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=deltas,
            )

        correction_id = history_event_id(cluster_items([correction])[0])
        self.assertEqual(display, [correction_id])
        self.assertEqual(statuses[correction_id], "updated")
        self.assertTrue(
            any(
                fact.startswith("deal-field:transaction-value:")
                for fact in deltas[correction_id]
            )
        )

    def test_dart_correction_with_changed_merger_ratio_is_an_update(self) -> None:
        original = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000001",
            transaction_value="100000000000",
            include_parties=True,
            material_fields={"merger_ratio": "1:0.50"},
        )
        correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000013",
            transaction_value="100000000000",
            include_parties=True,
            correction=True,
            material_fields={"merger_ratio": "1:0.60"},
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [original],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([original], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            deltas: dict[str, list[str]] = {}
            display, statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=deltas,
            )

        correction_id = history_event_id(cluster_items([correction])[0])
        self.assertEqual(display, [correction_id])
        self.assertEqual(statuses[correction_id], "updated")
        self.assertTrue(
            any(
                fact.startswith("deal-field:merger-ratio:")
                for fact in deltas[correction_id]
            )
        )

    def test_dart_correction_only_consumes_two_visible_change_groups(self) -> None:
        correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000014",
            transaction_value="120000000000",
            include_parties=True,
            correction=True,
            original_receipt_no="20260730000001",
            material_fields={
                "merger_ratio": "1:0.60",
                "holding_ratio": "62.5%",
                "effective_date": "2026-09-30",
            },
        )
        cluster = cluster_items([correction])[0]
        event_id = history_event_id(cluster)
        current_facts = material_event_facts(cluster)
        change_facts = {
            fact
            for fact in current_facts
            if fact.startswith(
                (
                    "deal-field:merger-ratio:",
                    "deal-field:transaction-value:",
                    "deal-field:holding-ratio:",
                    "deal-field:effective-date:",
                )
            )
        }
        self.assertEqual(len(change_facts), 4)

        briefing = _briefing(
            [correction],
            [event_id],
            {event_id: "updated"},
            {event_id: sorted(current_facts)},
        )
        briefing.delivery_clusters = [cluster]
        briefing.event_fact_deltas = {
            event_id: sorted(change_facts),
        }

        text = render_telegram(briefing)
        delivered = set(briefing.delivered_event_facts[event_id])
        delivered_changes = delivered.intersection(change_facts)

        self.assertIn("변경: 합병비율 변경 · 거래금액 변경", text)
        self.assertNotIn("지분율 변경", text)
        self.assertNotIn("거래일정 변경", text)
        self.assertEqual(len(delivered_changes), 2)
        self.assertTrue(
            any(
                fact.startswith("deal-field:merger-ratio:")
                for fact in delivered_changes
            )
        )
        self.assertTrue(
            any(
                fact.startswith("deal-field:transaction-value:")
                for fact in delivered_changes
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(
                briefing,
                ledger,
                recorded_at=AS_OF,
            )
            entry = load_event_ledger(ledger)["events"][event_id]
            next_deltas: dict[str, list[str]] = {}
            next_display, next_statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=next_deltas,
            )

        sent_change_facts = set(entry["facts"]).intersection(change_facts)
        observed_change_facts = set(entry["observed_facts"]).intersection(
            change_facts
        )
        self.assertEqual(sent_change_facts, delivered_changes)
        self.assertEqual(observed_change_facts, change_facts)
        self.assertEqual(next_display, [event_id])
        self.assertEqual(next_statuses[event_id], "updated")
        self.assertEqual(
            {
                fact
                for fact in next_deltas[event_id]
                if fact.startswith("deal-field:")
            },
            change_facts.difference(delivered_changes),
        )

    def test_unmapped_dart_change_uses_generic_label_and_is_consumed(self) -> None:
        correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000015",
            transaction_value="120000000000",
            include_parties=True,
            correction=True,
            original_receipt_no="20260730000001",
            material_fields={
                "custom_closing_clause": "선행조건 충족 후 종결",
            },
        )
        cluster = cluster_items([correction])[0]
        event_id = history_event_id(cluster)
        current_facts = material_event_facts(cluster)
        custom_delta = {
            fact
            for fact in current_facts
            if fact.startswith("deal-field:custom-closing-clause:")
        }
        self.assertEqual(len(custom_delta), 1)

        briefing = _briefing(
            [correction],
            [event_id],
            {event_id: "updated"},
            {event_id: sorted(current_facts)},
        )
        briefing.delivery_clusters = [cluster]
        briefing.event_fact_deltas = {
            event_id: sorted(custom_delta),
        }

        text = render_telegram(briefing)
        delivered = set(briefing.delivered_event_facts[event_id])

        self.assertIn("변경: 거래조건 변경", text)
        self.assertTrue(custom_delta.issubset(delivered))

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(
                briefing,
                ledger,
                recorded_at=AS_OF,
            )
            next_display, next_statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        self.assertEqual(next_display, [])
        self.assertEqual(next_statuses[event_id], "unchanged")

    def test_original_receipt_is_the_strongest_dart_family_identity(self) -> None:
        original = dart_event_family_keys(
            report_name="주요사항보고서(회사합병결정)",
            corp_code="00123456",
            receipt_no="20260730000001",
            transaction_parties=["한빛산업", "새움테크"],
        )
        correction = dart_event_family_keys(
            report_name="[기재정정]주요사항보고서(회사합병결정)",
            corp_code="00123456",
            receipt_no="20260731000001",
            original_receipt_no="20260730000001",
            transaction_parties=["한빛산업", "새움테크"],
            is_correction=True,
        )

        self.assertEqual(original[0], correction[0])
        self.assertTrue(original[0].startswith("dart:receipt:"))

    def test_unique_broad_dart_family_does_not_hide_a_new_correction(
        self,
    ) -> None:
        original = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000021",
            transaction_value="100000000000",
            include_parties=True,
        )
        unrelated_correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000022",
            transaction_value="100000000000",
            include_parties=False,
            correction=True,
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [original],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([original], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            display, statuses, _ = evaluate_event_history(
                [unrelated_correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        correction_id = history_event_id(
            cluster_items([unrelated_correction])[0]
        )
        self.assertEqual(display, [correction_id])
        self.assertEqual(statuses[correction_id], "new")

    def test_ambiguous_dart_family_correction_does_not_merge_two_transactions(self) -> None:
        first = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000101",
            transaction_value="100000000000",
            include_parties=True,
            parties=["한빛산업", "새움테크"],
        )
        second = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000102",
            transaction_value="200000000000",
            include_parties=True,
            parties=["한빛산업", "가람테크"],
        )
        correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000103",
            transaction_value="100000000000",
            include_parties=False,
            correction=True,
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            first_display, first_statuses, first_facts = evaluate_event_history(
                [first, second],
                ledger,
                as_of=AS_OF,
            )
            self.assertEqual(len(first_display), 2)
            record_sent_events(
                _briefing(
                    [first, second],
                    first_display,
                    first_statuses,
                    first_facts,
                ),
                ledger,
                recorded_at=AS_OF,
            )
            display, statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        correction_id = history_event_id(cluster_items([correction])[0])
        self.assertEqual(display, [correction_id])
        self.assertEqual(statuses[correction_id], "new")

    def test_dart_formatting_and_party_order_do_not_create_fake_update(self) -> None:
        original = self._dart_merger(
            "주요사항보고서(회사합병결정)",
            "20260730000201",
            transaction_value="153,200,000,000원",
            include_parties=True,
            parties=["한빛산업", "새움테크"],
            material_fields={
                "transaction_amount": "153,200,000,000원",
                "share_count": "1,200,000주",
                "holding_ratio": "4.0%",
                "contract_date": "2026년 5월 28일",
                "parties": ["한빛산업", "새움테크"],
            },
        )
        correction = self._dart_merger(
            "[기재정정]주요사항보고서(회사합병결정)",
            "20260731000202",
            transaction_value="153200000000",
            include_parties=True,
            parties=["새움테크", "한빛산업"],
            correction=True,
            material_fields={
                "transaction_amount": "153200000000",
                "share_count": "1200000",
                "holding_ratio": "4",
                "contract_date": "2026-05-28",
                "parties": ["새움테크", "한빛산업"],
            },
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [original],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([original], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            display, statuses, _ = evaluate_event_history(
                [correction],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        correction_id = history_event_id(cluster_items([correction])[0])
        self.assertEqual(display, [])
        self.assertEqual(statuses[correction_id], "unchanged")

    def test_ipo_roundup_records_every_issuer_alias_for_later_articles(self) -> None:
        roundup = _item(
            "멜콘·래블업·엠비디, 코스닥 상장 예비심사 통과",
            "https://example.com/ipo-roundup",
            metadata={"companies": ["멜콘", "래블업", "엠비디"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )
        lablup = _item(
            "래블업, 코스닥 상장 예비심사 통과",
            "https://example.com/ipo-lablup",
            metadata={"companies": ["래블업"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )
        mbd_next_day = _item(
            "엠비디, 코스닥 상장 예비심사 승인",
            "https://example.com/ipo-mbd",
            metadata={"companies": ["엠비디"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            clusters = cluster_items([roundup, lablup])
            self.assertEqual(len(clusters), 1)
            display, statuses, facts = evaluate_event_history(
                [roundup, lablup],
                ledger,
                as_of=AS_OF,
                clusters=clusters,
            )
            record_sent_events(
                _briefing([roundup, lablup], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            ledger_events = load_event_ledger(ledger)["events"]
            next_display, next_statuses, _ = evaluate_event_history(
                [mbd_next_day],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        mbd_id = history_event_id(cluster_items([mbd_next_day])[0])
        self.assertIn("event:capital-market:엠비디:ipo", ledger_events)
        self.assertEqual(next_display, [])
        self.assertEqual(next_statuses[mbd_id], "unchanged")

    def test_ipo_underwriter_is_not_recorded_as_an_issuer_alias(self) -> None:
        lablup = _item(
            "래블업, 코스닥 상장 예비심사 통과…주관사 미래에셋증권",
            "https://example.com/ipo-lablup-underwriter",
            metadata={"companies": ["래블업", "미래에셋증권"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )
        underwriter_next_day = _item(
            "미래에셋증권, 코스닥 상장 예비심사 승인",
            "https://example.com/ipo-underwriter-next-day",
            metadata={"companies": ["미래에셋증권"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [lablup],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([lablup], display, statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            ledger_events = load_event_ledger(ledger)["events"]
            next_display, next_statuses, _ = evaluate_event_history(
                [underwriter_next_day],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        underwriter_id = history_event_id(
            cluster_items([underwriter_next_day])[0]
        )
        self.assertNotIn(
            "event:capital-market:미래에셋증권:ipo",
            ledger_events,
        )
        self.assertEqual(next_display, [underwriter_id])
        self.assertEqual(next_statuses[underwriter_id], "new")

    def test_hidden_roundup_issuers_are_observed_but_not_marked_sent(
        self,
    ) -> None:
        roundup = _item(
            "멜콘·래블업·엠비디, 코스닥 상장예비심사 승인",
            "https://example.com/ipo-roundup-hidden",
            metadata={"companies": ["멜콘", "래블업", "엠비디"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )
        standalone = _item(
            "래블업, 코스닥 상장예비심사 승인",
            "https://example.com/ipo-lablup-primary",
            metadata={"companies": ["래블업"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )
        cluster = IssueCluster(
            key="lablup-with-roundup",
            representative=standalone,
            items=[standalone, roundup],
        )
        event_id = history_event_id(cluster)
        facts = sorted(material_event_facts(cluster))
        briefing = Briefing(
            generated_at=AS_OF,
            items=[standalone, roundup],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            event_facts={event_id: facts},
        )

        rendered = render_telegram(briefing)

        self.assertIn("래블업, 코스닥 상장예비심사 승인", rendered)
        self.assertNotIn("멜콘", rendered)
        self.assertNotIn("엠비디", rendered)
        self.assertEqual(
            briefing.delivered_event_aliases[event_id],
            ["event:capital-market:래블업:ipo"],
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(
                briefing,
                ledger,
                recorded_at=AS_OF,
            )
            ledger_events = load_event_ledger(ledger)["events"]
            next_item = _item(
                "멜콘, 코스닥 상장예비심사 승인",
                "https://example.com/ipo-melcon-next-day",
                metadata={"companies": ["멜콘"]},
                stage="VC/스타트업 투자",
                deal_status="announced",
                event_type="ipo",
            )
            next_display, next_statuses, _ = evaluate_event_history(
                [next_item],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        melcon_id = "event:capital-market:멜콘:ipo"
        self.assertNotIn(melcon_id, ledger_events)
        self.assertIn(
            melcon_id,
            ledger_events[event_id]["observed_event_aliases"],
        )
        self.assertEqual(next_display, [melcon_id])
        self.assertEqual(next_statuses[melcon_id], "new")

    def test_visible_roundup_issuers_keep_sent_aliases(self) -> None:
        roundup = _item(
            "멜콘·래블업·엠비디, 코스닥 상장예비심사 승인",
            "https://example.com/ipo-roundup-visible",
            metadata={"companies": ["멜콘", "래블업", "엠비디"]},
            stage="VC/스타트업 투자",
            deal_status="announced",
            event_type="ipo",
        )
        cluster = IssueCluster(
            key="visible-roundup",
            representative=roundup,
            items=[roundup],
        )
        event_id = history_event_id(cluster)
        facts = sorted(material_event_facts(cluster))
        briefing = Briefing(
            generated_at=AS_OF,
            items=[roundup],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            event_facts={event_id: facts},
        )

        rendered = render_telegram(briefing)
        self.assertIn("멜콘·래블업·엠비디", rendered)

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            record_sent_events(
                briefing,
                ledger,
                recorded_at=AS_OF,
            )
            ledger_events = load_event_ledger(ledger)["events"]

        expected_aliases = {
            "event:capital-market:멜콘:ipo",
            "event:capital-market:래블업:ipo",
            "event:capital-market:엠비디:ipo",
        }
        self.assertEqual(
            set(briefing.delivered_event_aliases[event_id]),
            expected_aliases,
        )
        self.assertTrue(expected_aliases.issubset(ledger_events))
        for alias_event_id in expected_aliases:
            self.assertIn("last_sent", ledger_events[alias_event_id])

    def test_policy_excluded_event_is_observed_but_not_marked_sent(self) -> None:
        first = _item(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia-policy",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            _display, statuses, facts = evaluate_event_history(
                [first],
                ledger,
                as_of=AS_OF,
            )
            event_id = history_event_id(cluster_items([first])[0])
            record_sent_events(
                _briefing([first], [], statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            entry = load_event_ledger(ledger)["events"][event_id]
            repeat_display, repeat_statuses, _ = evaluate_event_history(
                [first],
                ledger,
                as_of=AS_OF + timedelta(hours=1),
            )

        self.assertNotIn("last_sent", entry)
        self.assertEqual(entry["facts"], [])
        self.assertTrue(entry["observed_facts"])
        self.assertEqual(entry["delivery_disposition"], "ignored_by_policy")
        self.assertEqual(repeat_display, [])
        self.assertEqual(repeat_statuses[event_id], "unchanged")

    def test_material_change_after_policy_exclusion_is_eligible_again(self) -> None:
        first = _item(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia-policy",
        )
        changed = _item(
            "가비아 주식 공개매수 본계약 체결",
            "https://example.com/gabia-contract",
            stage="확정 딜/공시",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            _display, statuses, facts = evaluate_event_history(
                [first],
                ledger,
                as_of=AS_OF,
            )
            record_sent_events(
                _briefing([first], [], statuses, facts),
                ledger,
                recorded_at=AS_OF,
            )
            display, statuses, _ = evaluate_event_history(
                [changed],
                ledger,
                as_of=AS_OF + timedelta(days=1),
            )

        event_id = history_event_id(cluster_items([changed])[0])
        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")

    def test_renderer_omission_does_not_mark_display_candidate_sent(self) -> None:
        first = _item(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia-renderer",
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                [first],
                ledger,
                as_of=AS_OF,
            )
            event_id = history_event_id(cluster_items([first])[0])
            record_sent_events(
                _briefing(
                    [first],
                    display,
                    statuses,
                    facts,
                    delivered_facts={},
                ),
                ledger,
                recorded_at=AS_OF,
            )
            entry = load_event_ledger(ledger)["events"][event_id]

        self.assertNotIn("last_sent", entry)
        self.assertEqual(entry["delivery_disposition"], "ignored_by_policy")

    def _dart_merger(
        self,
        report_name: str,
        receipt_no: str,
        *,
        transaction_value: str,
        include_parties: bool,
        correction: bool = False,
        original_receipt_no: str = "",
        material_fields: dict[str, object] | None = None,
        parties: list[str] | None = None,
    ) -> ClassifiedItem:
        metadata: dict[str, object] = {
            "corp_code": "00123456",
            "receipt_no": receipt_no,
            "transaction_type": "merger",
            "transaction_value": transaction_value,
            "dart_is_correction": correction,
        }
        if original_receipt_no:
            metadata["dart_original_receipt_no"] = original_receipt_no
        if material_fields:
            metadata["transaction_material_fields"] = material_fields
        if include_parties:
            transaction_parties = parties or ["한빛산업", "새움테크"]
            metadata["transaction_parties"] = transaction_parties
            metadata["transaction_party_roles"] = {
                "surviving_company": [transaction_parties[0]],
                "dissolving_company": [transaction_parties[1]],
            }
        return _item(
            f"한빛산업 - {report_name}",
            f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt_no}",
            raw_snippet=report_name,
            origin="dart",
            metadata=metadata,
            control_effect="control_transfer",
            deal_status="completed",
            stage="확정 딜/공시",
        )


if __name__ == "__main__":
    unittest.main()
