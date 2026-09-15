from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _build_collection_audit
from newsclipper.quality_gate import (
    QualityGateResult,
    _validated_parties,
    run_pre_send_quality_gate,
)
from newsclipper.renderers import select_telegram_delivery_event_ids


NOW = datetime(2026, 9, 15, tzinfo=timezone.utc)


def article(title, snippet="", *, companies=None, event_type="mna", score=90):
    return ClassifiedItem(
        item=NewsItem(title, "https://example.com/" + str(abs(hash(title))), "test",
                      published_at=NOW, raw_snippet=snippet,
                      metadata={"transaction_parties": companies or ["위메이드", "네오펄스"]}),
        stage="진행 중 딜/매각설", sector="기타", confidence="high", score=score,
        summary=title, event_type=event_type, deal_status="process",
        geography="domestic", story_role="transaction",
    )


def gate(items, facts, *, event_id="event:deal:네오펄스|위메이드|acquisition"):
    cluster = IssueCluster(key=event_id, representative=items[0], items=items)
    with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
        result = run_pre_send_quality_gate(
            [cluster], selected_event_ids=[event_id], event_facts={event_id: facts}, as_of=NOW,
        )
    return result, cluster


class September15QualityTest(unittest.TestCase):
    def test_wemade_process_survives_component_amount_disagreement(self):
        # Archived 9/15 observations: the 9,200억 deal price and Kingnet's
        # 4,000/4,600억 contribution are different financial roles. We do not
        # decide which reported contribution is correct.
        rows = [
            article('위메이드, 최대주주 변경 절차 순항…"경영권 매각 10월 30일 거래종결"',
                    "네오펄스는 위메이드 지분 39.33%를 9200억원에 인수하기로 계약을 체결했다."),
            article("킹넷, 위메이드 경영권 인수 구조에 4000억 투자", score=80),
            article("中 킹넷, 위메이드 인수에 4600억 출자…'미르 독점권' 걸었다", score=70),
        ]
        result, _ = gate(rows, ["price:4000억원", "price:4600억원", "price:9200억원", "status:contract"])
        self.assertEqual(len(result.public_event_ids), 1)
        self.assertEqual(result.review_entries, [])
        review = next(row for row in result.field_reviews if row["field"] == "amount")
        self.assertEqual(review["disposition"], "omit_amount")
        self.assertEqual(review["evidence"]["distinct_transaction_total_count"], 1)
        self.assertEqual({row["role"] for row in review["evidence"]["claims"]}, {"component", "transaction_total"})
        self.assertTrue(all(row.item.metadata["_publication_amount"] == "omit" for row in rows))

    def test_two_total_prices_still_hold_even_with_financing_component(self):
        result, _ = gate([
            article("위메이드 매각 계약 절차 진행", "매각대금은 9200억원이다."),
            article("네오펄스, 위메이드 인수", "매각대금은 9800억원이다. 킹넷은 4000억원을 출자한다.", score=80),
        ], ["price:9200억원", "price:9800억원", "price:4000억원", "status:contract"])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)

    def test_amount_in_primary_title_is_not_silently_omitted(self):
        result, _ = gate([
            article("위메이드 9200억원 매각 계약 절차 진행", "매각대금은 9200억원이다."),
            article("킹넷, 위메이드 인수에 4000억 출자", score=80),
        ], ["price:9200억원", "price:4000억원"])
        self.assertEqual(result.public_event_ids, [])
        self.assertFalse(any(row.get("disposition") == "omit_amount" for row in result.field_reviews))

    def test_unscoped_disagreement_is_not_mislabelled_as_financing(self):
        result, _ = gate([
            article("위메이드 매각 계약 절차 진행", "매각대금은 9200억원이다."),
            article("네오펄스, 위메이드 인수 논의", "거래 관련 수치는 4600억원이다.", score=80),
        ], ["price:9200억원", "price:4600억원"])
        self.assertEqual(result.public_event_ids, [])

    def test_structural_party_validation_does_not_trust_legacy_identity(self):
        for bad in ("헐값", "저가", "불법", "부양용", "1335만738주로"):
            with self.subTest(bad=bad):
                row = article("감사원, YTN 민영화 매각 감사 결과 발표", companies=["YTN", bad])
                result, _ = gate([row], ["stage:ongoing"], event_id="event:ownership-transfer:" + bad)
                self.assertEqual(result.public_event_ids, [])
                self.assertIn("invalid_identity_subject", result.review_entries[0].reason_codes)

    def test_incidental_predicate_is_removed_without_holding_named_deal(self):
        row = article("새별컴퍼니, 노을연구소 인수 계약 체결",
                      companies=["새별컴퍼니", "노을연구소", "돌아서면서", "밟는다"])
        result, cluster = gate([row], ["status:contract"], event_id="event:deal:새별컴퍼니|노을연구소|acquisition")
        self.assertEqual(len(result.public_event_ids), 1)
        valid, invalid = _validated_parties(cluster)
        self.assertNotIn("돌아서면서", valid)
        self.assertNotIn("밟는다", valid)
        self.assertTrue({"새별컴퍼니", "노을연구소"}.issubset(valid))
        self.assertTrue({"돌아서면서", "밟는다"}.issubset(invalid))
        self.assertTrue(any(row["field"] == "transaction_parties" for row in result.field_reviews))

    def test_digit_initial_company_is_not_a_quantity(self):
        row = article("3S, 새별컴퍼니 인수 계약 체결", companies=["3S", "새별컴퍼니"])
        result, _ = gate([row], ["status:contract"], event_id="event:deal:3s|새별컴퍼니|acquisition")
        self.assertEqual(len(result.public_event_ids), 1)

    def test_audit_separates_unshown_updates_from_actual_section_capacity(self):
        items = [article(name + " 코스닥 상장예심 통과", companies=[name], event_type="ipo")
                 for name in ("햇살테크", "달빛테크", "별빛테크", "노을테크")]
        hidden = article("푸른테크 인수 절차 진행", companies=["푸른테크"])
        items.append(hidden)
        clusters = [IssueCluster(key=str(index), representative=item, items=[item])
                    for index, item in enumerate(items)]
        ids = [history_event_id(cluster) for cluster in clusters]
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(
            clusters, display_event_ids=ids, event_statuses={ids[-1]: "updated"},
            event_fact_deltas={ids[-1]: []}, selection_diagnostics=diagnostics,
        )
        self.assertEqual(len(selected), 3)
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"no_visible_material_delta": 1, "section_cap": 1})
        raw = [item.item for item in items]
        audit = _build_collection_audit(
            mode="sample", since_hours=24, collection_started_at=NOW,
            collection_cutoff_at=NOW, generated_at=NOW, raw_items=raw, recent_items=raw,
            classified_items=items, relevant_items=items, canonical_items=items,
            preflight_diagnostics={}, delivery_clusters=clusters, telegram_delivery_clusters=clusters,
            history_candidate_ids=ids, display_event_ids=selected,
            quality_gate_result=QualityGateResult(public_event_ids=ids, review_entries=[]),
            event_model_v2_shadow={}, source_statuses={"selection": diagnostics},
        )
        self.assertEqual(audit["counts"]["section_or_total_policy_excluded"], 1)
        self.assertEqual(audit["counts"]["post_quality_visibility_excluded"], 1)
        self.assertEqual(audit["event_outcome_counts"]["no_visible_material_delta"], 1)
        self.assertEqual(audit["counts"]["quality_gate_public"],
                         audit["counts"]["delivery_selected"]
                         + audit["counts"]["section_or_total_policy_excluded"]
                         + audit["counts"]["post_quality_visibility_excluded"])


if __name__ == "__main__":
    unittest.main()
