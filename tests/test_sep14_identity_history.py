from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.company_extractor import attach_companies
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts, record_sent_events
from newsclipper.issues import cluster_items, funding_amount_review
from newsclipper.models import Briefing, ClassifiedItem, NewsItem

AS_OF = datetime(2026, 9, 14, 8, 10, tzinfo=timezone(timedelta(hours=9)))


def article(title: str, index: int = 0, *, kind: str = "mna", role: str = "transaction", days: int = 0) -> ClassifiedItem:
    news = NewsItem(title, f"https://example.com/sep14/{index}", "example.com", AS_OF - timedelta(days=days), title, "naver_news")
    attach_companies(news)
    return ClassifiedItem(news, "VC/스타트업 투자" if kind == "startup_funding" else "전략적 투자" if kind == "minority_equity" else "진행 중 딜/매각설", "기타", "보통", 60, title, event_type=kind, deal_status="process" if kind == "mna" else "announced", story_role=role, geography="domestic")


def ledger(path: Path, events: dict) -> None:
    path.write_text(json.dumps({"version": 1, "events": events}, ensure_ascii=False), encoding="utf-8")


def entry(facts: list[str]) -> dict:
    return {"first_seen": (AS_OF - timedelta(days=4)).isoformat(), "last_seen": (AS_OF - timedelta(days=3)).isoformat(), "last_sent": (AS_OF - timedelta(days=3)).isoformat(), "facts": facts, "facts_schema_version": 4}


class September14IdentityHistoryTest(unittest.TestCase):
    def funding_rows(self) -> list[ClassifiedItem]:
        return [
            article("HD현대로보틱스, 스타트업 ‘에이딘로보틱스’에 130억 원 지분 투자", 1, kind="minority_equity"),
            article("HD현대로보틱스, 에이딘로보틱스 지분 투자...조선·중공업 특화 로봇손...", 2, kind="minority_equity"),
            article("에이딘로보틱스, HD현대로보틱스·삼성벤처투자서 160억원 투자 유치", 3, kind="startup_funding"),
        ]

    def test_unlabelled_raise_and_contribution_are_one_event_with_two_amount_roles(self):
        rows = self.funding_rows()
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), "event:funding:에이딘로보틱스:amount:krw:160억")
        self.assertEqual({x for x in material_event_facts(clusters[0]) if x.startswith("amount:")}, {"amount:krw:160억"})
        claims = funding_amount_review(clusters[0])["claims"]
        self.assertTrue(any(x["role"] == "investor_contribution" and x["value"] == "13000000000" for x in claims))
        self.assertTrue(any(x["role"] == "round_total" and x["value"] == "16000000000" for x in claims))

    def test_other_targets_secondary_shares_and_distant_contributions_stay_separate(self):
        base = self.funding_rows()[-1]
        for title, days in [
            ("HD현대로보틱스, 네온로보틱스에 130억 원 지분 투자", 0),
            ("HD현대로보틱스, 에이딘로보틱스 기존 주주 구주 지분 인수", 0),
            ("HD현대로보틱스, 에이딘로보틱스에 130억 원 지분 투자", 5),
            ("HD현대로보틱스, 에이딘로보틱스에 추가 지분 투자", 0),
        ]:
            with self.subTest(title=title, days=days):
                self.assertEqual(len(cluster_items([base, article(title, 4, kind="minority_equity", days=days)])), 2)

    def test_competing_named_rounds_do_not_absorb_unlabelled_contribution(self):
        rows = [article("에이딘로보틱스, HD현대로보틱스서 100억 시리즈 A 투자 유치", 1, kind="startup_funding"), article("에이딘로보틱스, HD현대로보틱스서 160억 시리즈 B 투자 유치", 2, kind="startup_funding"), self.funding_rows()[0]]
        self.assertEqual(len(cluster_items(rows)), 3)

    def test_share_quantity_and_stake_sale_use_issuer_not_seller(self):
        rows = [article("신동빈, 롯데쇼핑 20만3천주 추가 매도…지분 매각 사실상 마무리", 1), article("신동빈 회장, 233억 규모 롯데쇼핑 지분 매각…지분율 9.81→9.09%", 2)]
        self.assertEqual(len(cluster_items(rows)), 1)
        self.assertEqual(history_event_id(cluster_items(rows)[0]), "event:ownership-transfer:롯데쇼핑")

    def test_new_owner_and_founder_stake_headlines_identify_same_sale_target(self):
        rows = [article(title, i) for i, title in enumerate([
            "한국 최대 단행본 출판사 '문학동네' 매각 추진…최대주주 지분 매물로",
            "문학동네 새 주인 찾는다…창립자 지분 41.5% 매각 추진",
            "새 주인 찾는 문학동네 … 콘텐츠 4社 인수전",
            "새 주인 찾는 문학동네…출판업계 '지각 변동' 촉각",
        ])]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), "event:ownership-transfer:문학동네")
        self.assertNotIn("창립자", rows[1].item.metadata["companies"])
        other = article("다른출판사 새 주인 찾는다…창립자 지분 41.5% 매각 추진", 3)
        self.assertEqual(len(cluster_items(rows + [other])), 2)

    def test_additional_disposal_amount_remains_an_update(self):
        row = article("신동빈 회장, 233억 규모 롯데쇼핑 지분 매각…지분율 9.81→9.09%", 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            ledger(path, {"event:ownership-transfer:롯데쇼핑": entry(["party:신동빈", "price:423억원", "stage:ongoing"])})
            delta = {}
            _display, statuses, _facts = evaluate_event_history([row], path, as_of=AS_OF, fact_deltas=delta)
            current_id = "event:deal:롯데쇼핑|신동빈|strategic-stake"
            self.assertEqual(statuses[current_id], "updated")
            self.assertEqual(delta[current_id], ["price:233억원"])

    def test_personal_disposal_legacy_issuer_needs_same_named_holder(self):
        row = article("신동빈 회장, 233억 규모 롯데쇼핑 지분 매각…지분율 9.81→9.09%", 2)
        current_id = "event:deal:롯데쇼핑|신동빈|strategic-stake"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            for holder, expected in [("신동빈", "unchanged"), ("다른주주", "new")]:
                ledger(path, {"event:ownership-transfer:롯데쇼핑": entry(["party:"+holder, "price:233억원", "stage:ongoing"])})
                self.assertEqual(evaluate_event_history([row], path, as_of=AS_OF)[1][current_id], expected)
            row.item.title = row.item.title.replace("233억", "300억")
            ledger(path, {"event:ownership-transfer:롯데쇼핑": entry(["party:신동빈", "price:233억원", "stage:ongoing"])})
            deltas = {}
            self.assertEqual(evaluate_event_history([row], path, as_of=AS_OF, fact_deltas=deltas)[1][current_id], "updated")
            self.assertIn("price:300억원", deltas[current_id])

    def test_speculative_price_is_not_a_confirmed_transaction_term(self):
        rumor = article("SK오션플랜트, 4100억 인수 설…경영권 누가 쥐나")
        rumor.deal_status = "rumor"
        self.assertFalse(any(fact.startswith("price:") for fact in material_event_facts([rumor])))
        signed = article("SK오션플랜트, 4100억 매각 본계약 체결")
        signed.deal_status = "signed"
        self.assertTrue(any(fact.startswith("price:") for fact in material_event_facts([signed])))

    def test_descriptive_target_lead_and_generic_stage_do_not_create_update(self):
        row = article("50년 주방가구 에넥스, 상폐 위기 속 경영권 매각·유증도 불확실")
        row.control_effect = "control_transfer"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            ledger(path, {"event:ownership-transfer:에넥스": entry(["control:control_transfer"])})
            display, statuses, facts = evaluate_event_history([row], path, as_of=AS_OF)
            self.assertFalse(display)
            self.assertEqual(statuses["event:ownership-transfer:에넥스"], "unchanged")
            self.assertFalse(any(f.startswith("party:") for f in facts["event:ownership-transfer:에넥스"]))

    def test_restarted_shipyard_uses_existing_target_history(self):
        rows = [article("케이조선, '스토킹호스 방식' 재매각 추진", 1), article("유암코·KHI, 케이조선 '스토킹호스 방식' 재매각 추진", 2)]
        rows[1].item.raw_snippet = "태광산업의 과거 케이조선 인수 무산 이후 재매각을 추진한다."
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            ledger(path, {"event:ownership-transfer:케이조선": entry(["stage:ongoing", "status:process-restart"]), "event:alias:태광산업케이조선|failed-deal": entry(["stage:ongoing"])})
            clusters = cluster_items(rows)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(history_event_id(clusters[0]), "event:ownership-transfer:케이조선")
            self.assertFalse(evaluate_event_history(rows, path, as_of=AS_OF)[0])

    def test_old_alias_failure_cannot_resurrect_after_delivered_target_restart(self):
        restarted = article("케이조선, 스토킹호스 방식 재매각 추진", 1)
        target_id = "event:ownership-transfer:케이조선"
        old_failure = entry(["stage:ongoing", "status:failed"])
        old_failure["last_sent"] = (AS_OF - timedelta(days=15)).isoformat()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            # The first actual restart must still be new against a failed sale.
            events = {"event:alias:태광산업케이조선|failed-deal": old_failure}
            ledger(path, events)
            self.assertEqual(evaluate_event_history([restarted], path, as_of=AS_OF)[1][target_id], "new")
            events[target_id] = entry(["stage:ongoing", "status:process-restart"])
            ledger(path, events)
            before = path.read_bytes()
            self.assertFalse(evaluate_event_history([restarted], path, as_of=AS_OF)[0])
            self.assertEqual(path.read_bytes(), before)
            failed_again = article("케이조선 재매각 무산", 2)
            failed_again.stage = "딜 무산/후속"
            failed_again.deal_status = "failed"
            self.assertEqual(evaluate_event_history([failed_again], path, as_of=AS_OF)[1][target_id], "updated")

    def test_union_merger_reactions_group_despite_spacing_and_lead_changes(self):
        titles = ["카카오 노조, 소액주주에 합병 반대 동참 촉구", "카카오노조, 인적분할 반대 행동 본격화…소규모합병 반대 촉구", "카카오 노조, 소액주주와 손잡나…소규모합병 반대 동참을", "카카오 인적분할에 노조 반발..소규모합병 반대 운동 돌입"]
        rows = [article(title, i, role="reaction") for i, title in enumerate(titles)]
        self.assertEqual(len(cluster_items(rows)), 1)
        rows.append(article("네이버 노조, 소액주주에 합병 반대 동참 촉구", 9, role="reaction"))
        self.assertEqual(len(cluster_items(rows)), 2)

    def test_explicit_different_merger_partners_do_not_merge(self):
        rows = [article("카카오 노조, 알파기업과 합병 반대", 1, role="reaction"), article("카카오 노조, 베타기업과 합병 반대", 2, role="reaction")]
        self.assertEqual(len(cluster_items(rows)), 2)

    def test_quoted_acquisition_and_described_sale_targets_have_semantic_ids(self):
        for title, target in [("[단독] 회생 들어간 다원시스, 매각 추진…주관사는 EY한영", "다원시스"), ("메디굿파트너스 인수전 3파전 압축 마지막 승자는", "메디굿파트너스"), ("마이리얼트립, 인바운드 여행 플랫폼 '크리에이트립' 인수", "크리에이트립")]:
            with self.subTest(title=title):
                row = article(title)
                self.assertIn(target, row.item.metadata["companies"])
                self.assertFalse(history_event_id(cluster_items([row])[0]).startswith("event:article:"))

    def test_same_delivered_article_survives_identity_parser_change_without_resend(self):
        rows = self.funding_rows()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            # Model the previously delivered split investor card, including
            # provenance recorded by the real receipt writer.
            with patch("newsclipper.event_history.history_event_id", return_value="event:article:legacy-investor"):
                display, statuses, facts = evaluate_event_history([rows[0]], path, as_of=AS_OF)
                briefing = Briefing(AS_OF, [rows[0]], [], display_event_ids=display, event_statuses=statuses, event_facts=facts)
                record_sent_events(briefing, path, recorded_at=AS_OF)
            self.assertFalse(evaluate_event_history([rows[0]], path, as_of=AS_OF + timedelta(days=1))[0])


if __name__ == "__main__":
    unittest.main()
