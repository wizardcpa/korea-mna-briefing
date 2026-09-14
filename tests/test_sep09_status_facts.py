from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _capital_market_status_facts,
    _invalidated_sent_facts_for_entry,
    _material_additions,
    _policy_status_facts,
    evaluate_event_history,
    event_url_hash,
    history_event_id,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import IssueCluster, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _governance_status_label,
    _startup_investment_label,
    _telegram_material_update_extra,
    render_telegram,
)


AS_OF = datetime(2026, 9, 9, 8, 10, tzinfo=timezone(timedelta(hours=9)))
POLLUTED_SENT_AT = "2026-09-09T08:11:33.682232+09:00"
POLLUTED_STATUS_CASES = (
    (
        "event:capital-market:무신사:ipo",
        "ipo",
        "https://economist.co.kr/article/view/ecn202609080027",
        "‘IPO 대어’ 무신사, 상장 예비심사 청구…내년 상반기 코스피 입성 목...",
        "무신사, 코스피 상장 완료…거래 개시",
        "status:ipo-listed",
        {"status:ipo-applied", "control:control_transfer"},
    ),
    (
        "event:article:c82de82a00df5e4868f8d8bd",
        "governance",
        "https://www.khan.co.kr/article/202609081535011",
        "‘문턱’ 낮추자 ‘문틀’ 좁힌 대기업…2차 상법 개정 시행 앞 ‘이사...",
        "2차 상법 개정 오늘 시행됐다",
        "policy-status:effective",
        set(),
    ),
)


def _polluted_entry(url: str, false_fact: str, other_facts: set[str]) -> dict:
    return {
        "first_seen": POLLUTED_SENT_AT,
        "last_seen": POLLUTED_SENT_AT,
        "last_sent": POLLUTED_SENT_AT,
        "facts": sorted(other_facts | {false_fact}),
        "observed_facts": sorted(other_facts | {false_fact}),
        "observed_url_hashes": [event_url_hash(url)],
        "facts_schema_version": 4,
    }


def _item(title: str, *, kind: str = "ipo", suffix: str = "primary") -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/sep09/{suffix}",
            source="example.com",
            published_at=AS_OF,
            origin="naver_news",
            metadata={"companies": ["무신사"]} if kind == "ipo" else {},
        ),
        stage="VC/스타트업 투자" if kind == "ipo" else "지배구조/승계",
        sector="기타",
        confidence="높음",
        score=90,
        summary=title,
        event_type=kind,
        deal_status="process",
        geography="domestic",
        story_role="transaction" if kind == "ipo" else "regulatory",
    )


class September09StatusFactsTest(unittest.TestCase):
    def test_listing_goals_and_expectations_are_not_achieved(self) -> None:
        for title in (
            "무신사, 내년 상반기 코스피 입성 목표",
            "무신사, 코스피 입성 예정",
            "무신사, 코스피 입성을 추진한다",
            "무신사, 증시 입성 가능성 높아",
            "무신사, 코스피 입성 기대",
            "무신사, 코스닥 입성이 예상된다",
            "무신사, 코스닥 입성을 앞두고 조직 정비",
            "무신사, 상장 완료할 계획",
            "무신사, 거래 개시 D-2",
            "무신사, 내달 매매 개시",
            "무신사, 상장 첫날 주가 상승 기대",
            "무신사, 예상되는 코스피 입성",
            "무신사, 목표로 하는 코스피 입성",
            "무신사, 코스피 입성?",
            "무신사, 코스피 입성을 위해 조직을 정비했다",
        ):
            with self.subTest(title=title):
                self.assertNotIn("status:ipo-listed", _capital_market_status_facts(title))

    def test_negation_does_not_establish_a_listing(self) -> None:
        for title in (
            "무신사, 상장 완료가 아니다",
            "무신사, 코스피 입성하지 않았다",
            "무신사, 코스피 입성 못했다",
            "무신사, 코스닥 입성 실패",
            "무신사, 거래 개시 안 됐다",
            "무신사, 코스피 입성한 것은 아니다",
        ):
            with self.subTest(title=title):
                self.assertNotIn("status:ipo-listed", _capital_market_status_facts(title))

    def test_completed_listing_is_preserved(self) -> None:
        for title in (
            "무신사, 코스피 입성",
            "무신사, 상장 완료",
            "무신사, 이미 상장 완료",
            "무신사, 오늘 거래 개시",
            "무신사, 상장 첫날 주가 상승",
            "무신사, 코스피 입성했다…내년 해외 진출 목표",
            "무신사, 내년 해외 진출 예정. 코스피 입성 완료",
            "무신사, 코스피 입성했으며 내년 해외 진출 목표",
            "무신사, 내년 입성이 목표였지만 오늘 코스피 입성했다",
        ):
            with self.subTest(title=title):
                self.assertIn("status:ipo-listed", _capital_market_status_facts(title))

    def test_application_and_approval_also_require_achieved_milestones(self) -> None:
        for title, fact in (
            ("무신사, 내년 상장 예비심사 청구", "status:ipo-applied"),
            ("무신사, 상장 예비심사 신청 계획", "status:ipo-applied"),
            ("무신사, 상장 예비심사 통과 예상", "status:ipo-approved"),
            ("무신사, 상장 승인 가능성", "status:ipo-approved"),
            ("무신사, 상장 예비심사 승인되지 않았다", "status:ipo-approved"),
            ("무신사, 상장 승인받지 않았다", "status:ipo-approved"),
        ):
            with self.subTest(title=title):
                self.assertNotIn(fact, _capital_market_status_facts(title))

    def test_musinsa_application_survives_future_listing_clause(self) -> None:
        for title in (
            "무신사, 상장 예비심사 청구…내년 상반기 코스피 입성 목표",
            "무신사, 내년 상반기 코스피 입성 목표…상장 예비심사 신청서 제출",
            "무신사, 내년 코스피 입성 목표로 상장 예비심사 신청서 제출",
            "무신사, 상장 예비심사 신청했으며 내년 코스피 입성 목표",
        ):
            with self.subTest(title=title):
                item = _item(title)
                facts = material_event_facts([item])
                self.assertIn("status:ipo-applied", facts)
                self.assertNotIn("status:ipo-listed", facts)
                self.assertEqual(_startup_investment_label(item), "상장예심 신청")

    def test_past_calendar_year_is_not_automatically_a_future_application(self) -> None:
        self.assertIn(
            "status:ipo-applied",
            _capital_market_status_facts("무신사, 2026년 상장 예비심사 신청했다"),
        )

    def test_listing_goal_alone_does_not_invent_an_application(self) -> None:
        item = _item("무신사, 내년 상반기 코스피 입성 목표")
        for facts in (
            _capital_market_status_facts(item.item.title),
            material_event_facts([item]),
        ):
            self.assertTrue(
                facts.isdisjoint({
                    "status:ipo-applied", "status:ipo-approved", "status:ipo-listed",
                    "status:completed",
                }),
                facts,
            )

    def test_application_pending_label_does_not_invent_a_denied_plan(self) -> None:
        pending = _item("무신사, 내년 상장 예비심사 청구")
        denied = _item("무신사, 상장 예비심사 신청 계획이 없다")
        self.assertEqual(_startup_investment_label(pending), "상장예심 예정")
        self.assertEqual(_startup_investment_label(denied), "IPO")

    def test_future_listing_in_snippet_does_not_supply_material_followup(self) -> None:
        primary = _item("무신사, 코스피 상장예비심사 신청서 제출")
        extra = _item(
            "무신사, 상장 예비심사 청구…내년 상반기 코스피 입성 목표",
            suffix="extra",
        )
        extra.item.raw_snippet = "무신사는 내년 코스피 입성을 계획하고 있다."
        self.assertIsNone(
            _telegram_material_update_extra(primary, [extra], {"status:ipo-listed"})
        )
        cluster = IssueCluster(key="capital-market:무신사:ipo", representative=primary, items=[primary, extra])
        event_id = history_event_id(cluster)
        briefing = Briefing(
            generated_at=AS_OF,
            items=[primary, extra],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_fact_deltas={event_id: ["status:ipo-applied", "status:ipo-listed"]},
        )
        rendered = render_telegram(briefing)
        self.assertIn("상장 예비심사 청구…내년 상반기 코스피 입성 목표", rendered)
        self.assertIn("status:ipo-applied", briefing.delivered_event_facts[event_id])
        self.assertNotIn("중요 후속", rendered)
        self.assertNotIn("상장 완료", rendered)
        self.assertNotIn("status:ipo-listed", briefing.delivered_event_facts[event_id])

    def test_actual_listing_can_still_supply_material_followup(self) -> None:
        primary = _item("무신사, 코스피 상장예비심사 신청서 제출")
        extra = _item("무신사, 코스피 입성했다…내년 해외 진출 목표", suffix="listed")
        self.assertIs(
            _telegram_material_update_extra(primary, [extra], {"status:ipo-listed"}),
            extra,
        )
        self.assertEqual(_startup_investment_label(extra), "상장 완료")

    def test_pending_enforcement_has_truthful_nonmaterial_status(self) -> None:
        for title in (
            "2차 상법 개정 시행 앞 이사회 정비",
            "개정 상법 시행 예정",
            "개정 상법 시행을 앞두고 기업 대응",
            "개정 상법 내달 시행",
            "개정 상법 시행 D-2",
            "D-2 개정 상법 시행 준비",
            "개정 자본시장법 시행될 전망",
            "개정 상법 시행 계획 발표",
        ):
            with self.subTest(title=title):
                facts = _policy_status_facts(title)
                self.assertEqual(facts, {"policy-status:effective-pending"})
                self.assertEqual(_governance_status_label(_item(title, kind="governance")), "시행 예정")
                self.assertEqual(_material_additions(facts, {"policy-status:reported"}), set())

    def test_negated_enforcement_is_neither_effective_nor_pending(self) -> None:
        for title in (
            "개정 상법 시행되지 않았다",
            "개정 상법 시행 안 된다",
            "개정 상법 시행이 아니다",
            "개정 상법 시행 취소",
            "개정 상법 시행 계획이 없다",
            "개정 상법 시행 사실이 확인되지 않았다",
            "개정 상법 시행 유예",
        ):
            with self.subTest(title=title):
                self.assertEqual(_policy_status_facts(title), {"policy-status:reported"})
                self.assertEqual(_governance_status_label(_item(title, kind="governance")), "법·제도")

    def test_actual_enforcement_survives_unrelated_future_clause(self) -> None:
        for title in (
            "개정 상법 오늘 시행",
            "개정 상법 이미 시행 중",
            "개정 상법 시행됐다…내년 추가 개정 추진",
            "내년 추가 개정 예정…개정 상법 시행 완료",
            "개정 상법 시행됐으며 내년 개정안 발의 예정",
        ):
            with self.subTest(title=title):
                facts = _policy_status_facts(title)
                self.assertEqual(facts, {"policy-status:effective"})
                self.assertEqual(_governance_status_label(_item(title, kind="governance")), "법령 시행")
                self.assertEqual(_material_additions(facts, {"policy-status:effective-pending"}), facts)

    def test_future_enforcement_does_not_hide_actual_passage(self) -> None:
        for title in (
            "개정 상법 국회 통과…내년 시행 예정",
            "내년 시행 예정…개정 상법 국회 통과",
        ):
            with self.subTest(title=title):
                self.assertEqual(_policy_status_facts(title), {"policy-status:passed"})
        self.assertNotIn("policy-status:passed", _policy_status_facts("상법 개정안 국회 통과 예상"))
        self.assertNotIn("policy-status:promulgated", _policy_status_facts("개정 상법 공포 예정"))

    def test_legal_impact_and_confirmed_decree_behavior_is_preserved(self) -> None:
        for title in (
            "개정 상법 시행 후 배당 실시 기업 86곳에서 127곳으로 48% 늘었다",
            "개정 상법 시행 첫해, 상반기 배당기업 47.7% 증가",
            "개정 상법 시행 후 배당 증가…내년 추가 개정 예정",
        ):
            with self.subTest(title=title):
                self.assertEqual(_policy_status_facts(title), {"policy-status:impact"})
                rendered = render_telegram(Briefing(generated_at=AS_OF, items=[_item(title, kind="governance")], top_items=[]))
                self.assertIn(title, rendered)
        self.assertEqual(_policy_status_facts("자본시장법 시행령 확정"), {"policy-status:confirmed"})
        self.assertNotIn("policy-status:effective", _policy_status_facts("상법 시행령 개정안 검토"))
        self.assertNotIn("policy-status:impact", _policy_status_facts("개정 상법 시행 후 배당 증가 예상"))

    def test_pending_enforcement_renders_without_effective_followup(self) -> None:
        primary = _item("개정 상법 제도 논의", kind="governance")
        pending = _item("2차 상법 개정 시행 앞 이사회 정비", kind="governance", suffix="pending")
        self.assertIsNone(
            _telegram_material_update_extra(primary, [pending], {"policy-status:effective"})
        )
        rendered = render_telegram(Briefing(generated_at=AS_OF, items=[pending], top_items=[]))
        self.assertIn(pending.item.title, rendered)
        self.assertNotIn("\n- 법령 시행", rendered)

    def test_verified_sep09_baselines_invalidate_only_the_false_status(self) -> None:
        for event_id, _kind, url, _old, _actual, false_fact, other_facts in POLLUTED_STATUS_CASES:
            with self.subTest(event_id=event_id):
                entry = _polluted_entry(url, false_fact, other_facts)
                original = copy.deepcopy(entry)
                invalidated = _invalidated_sent_facts_for_entry(event_id, entry)
                self.assertEqual(invalidated, {false_fact})
                self.assertEqual(set(entry["facts"]) - invalidated, other_facts)
                self.assertEqual(entry, original)

    def test_status_invalidation_requires_event_receipt_and_observed_url(self) -> None:
        for event_id, _kind, url, _old, _actual, false_fact, other_facts in POLLUTED_STATUS_CASES:
            entry = _polluted_entry(url, false_fact, other_facts)
            variants = (
                {"last_sent": "2026-09-09T12:00:00+09:00"},
                {"last_sent": "2026-09-10T08:10:00+09:00"},
                {"last_sent": "2026-09-08T08:11:33.682232+09:00"},
                {"last_sent": None},
                {"observed_url_hashes": [event_url_hash("https://example.com/unrelated")]},
                {"observed_url_hashes": []},
                {"observed_url_hashes": None},
                {"observed_url_hashes": [], "seed_url_hashes": [event_url_hash(url)]},
            )
            for overrides in variants:
                with self.subTest(event_id=event_id, overrides=overrides):
                    self.assertEqual(
                        _invalidated_sent_facts_for_entry(event_id, entry | overrides),
                        set(),
                    )
            self.assertEqual(
                _invalidated_sent_facts_for_entry("event:capital-market:다른기업:ipo", entry),
                set(),
            )

    def test_sep09_replay_stays_unchanged_but_later_actual_status_is_deliverable(self) -> None:
        for event_id, kind, url, old_title, actual_title, false_fact, other_facts in POLLUTED_STATUS_CASES:
            with self.subTest(event_id=event_id), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "isolated-ledger.json"
                entry = _polluted_entry(url, false_fact, other_facts)
                path.write_text(
                    json.dumps({"version": 1, "events": {event_id: entry}}),
                    encoding="utf-8",
                )
                original = path.read_bytes()
                repeated = _item(old_title, kind=kind)
                repeated.item.url = url
                self.assertEqual(history_event_id(cluster_items([repeated])[0]), event_id)
                deltas: dict[str, list[str]] = {}
                display, statuses, _ = evaluate_event_history(
                    [repeated], path, as_of=AS_OF + timedelta(hours=1), fact_deltas=deltas,
                )
                self.assertEqual(display, [])
                self.assertEqual(statuses[event_id], "unchanged")
                self.assertEqual(deltas[event_id], [])
                self.assertEqual(path.read_bytes(), original)

                genuine_time = AS_OF + timedelta(hours=4)
                actual = classify_item(
                    NewsItem(
                        title=actual_title,
                        url=url,
                        source="economist.co.kr" if kind == "ipo" else "khan.co.kr",
                        published_at=genuine_time,
                        origin="naver_news",
                    ),
                    load_queries(),
                )
                self.assertEqual(actual.event_type, kind)
                self.assertEqual(history_event_id(cluster_items([actual])[0]), event_id)
                display, statuses, facts = evaluate_event_history(
                    [actual], path, as_of=genuine_time, fact_deltas=deltas,
                )
                self.assertEqual(display, [event_id])
                self.assertEqual(statuses[event_id], "updated")
                self.assertIn(false_fact, deltas[event_id])
                self.assertEqual(path.read_bytes(), original)

                # Exercise bookkeeping only on this temporary ledger; no send.
                briefing = Briefing(
                    generated_at=genuine_time,
                    items=[actual],
                    top_items=[],
                    display_event_ids=display,
                    event_statuses=statuses,
                    event_facts=facts,
                    event_fact_deltas=deltas,
                    delivered_event_facts={event_id: facts[event_id]},
                )
                record_sent_events(briefing, path, recorded_at=genuine_time)
                stored = json.loads(path.read_text(encoding="utf-8"))["events"][event_id]
                self.assertIn(false_fact, stored["facts"])
                self.assertEqual(_invalidated_sent_facts_for_entry(event_id, stored), set())
                later_display, later_statuses, _ = evaluate_event_history(
                    [actual], path, as_of=AS_OF + timedelta(days=1),
                )
                self.assertEqual(later_display, [])
                self.assertEqual(later_statuses[event_id], "unchanged")


if __name__ == "__main__":
    unittest.main()
