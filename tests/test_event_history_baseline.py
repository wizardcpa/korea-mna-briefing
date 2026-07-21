from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.event_history import (
    EventLedgerError,
    baseline_observed_events,
    event_url_hash,
    evaluate_event_history,
    history_event_id,
    load_event_ledger,
    record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.seed_event_ledger import load_briefing_items, seed_event_ledger


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    url: str,
    *,
    companies: list[str],
    stage: str = "VC/스타트업 투자",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source="example.com",
            published_at=datetime(2026, 7, 21, 8, tzinfo=KST),
            raw_snippet=title,
            origin="naver_news",
            metadata={"companies": companies, "canonical_entities": companies},
        ),
        stage=stage,
        sector="기타",
        confidence="높음",
        score=90,
        summary=title,
    )


def _row(item: ClassifiedItem) -> dict[str, object]:
    return {
        "title": item.item.title,
        "summary": item.summary,
        "url": item.item.url,
        "source": item.item.source,
        "published_at": item.item.published_at.isoformat() if item.item.published_at else None,
        "origin": item.item.origin,
        "companies": item.item.metadata.get("companies", []),
        "canonical_entities": item.item.metadata.get("canonical_entities", []),
        "stage": item.stage,
        "sector": item.sector,
        "confidence": item.confidence,
        "score": item.score,
    }


def _legacy_article_id(url: str) -> str:
    anchor = "url:" + url
    return "event:article:" + hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:24]


def _briefing(
    items: list[ClassifiedItem],
    generated_at: datetime,
    display_event_ids: list[str],
    statuses: dict[str, str],
    facts: dict[str, list[str]],
) -> Briefing:
    return Briefing(
        generated_at=generated_at,
        items=items,
        top_items=[],
        display_event_ids=display_event_ids,
        event_statuses=statuses,
        event_facts=facts,
    )


class EventHistoryBaselineTest(unittest.TestCase):
    def test_all_observed_baseline_preserves_sent_and_does_not_mark_hidden_as_sent(self) -> None:
        recorded_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        sent = _classified(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia",
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        hidden = _classified(
            "싸이터, 52억원 규모 시리즈A 투자 유치",
            "https://example.com/cyter",
            companies=["싸이터"],
        )
        payload = {
            "generated_at": recorded_at.isoformat(),
            "generated_at_kst": recorded_at.isoformat(),
            "items": [_row(sent), _row(hidden)],
        }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            briefing_path = root / "briefing.json"
            telegram_path = root / "telegram.txt"
            ledger_path = root / "events.json"
            briefing_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            telegram_path.write_text(
                f'2026-07-21 KST\n<a href="{sent.item.url}">원문</a>',
                encoding="utf-8",
            )

            sent_count = seed_event_ledger(
                briefing_path,
                telegram_path,
                ledger_path,
                recorded_at,
                baseline_all_observed=True,
            )
            items = load_briefing_items(briefing_path)
            display, statuses, _facts = evaluate_event_history(
                items,
                ledger_path,
                as_of=recorded_at,
            )
            saved = load_event_ledger(ledger_path)["events"]

        sent_id = history_event_id(cluster_items([items[0]])[0])
        hidden_id = history_event_id(cluster_items([items[1]])[0])
        self.assertEqual(sent_count, 1)
        self.assertEqual(display, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})
        self.assertIn("last_sent", saved[sent_id])
        self.assertNotIn("last_sent", saved[hidden_id])
        self.assertEqual(saved[sent_id]["last_sent"], recorded_at.isoformat())
        self.assertEqual(saved[hidden_id]["last_seen"], recorded_at.isoformat())
        self.assertEqual(
            saved[hidden_id]["seed_url_hashes"],
            [event_url_hash(hidden.item.url)],
        )
        self.assertEqual(saved[sent_id]["seeded_at"], recorded_at.isoformat())
        self.assertEqual(saved[hidden_id]["seeded_at"], recorded_at.isoformat())
        self.assertEqual(len(saved[sent_id]["seed_fingerprints"]), 1)
        self.assertEqual(len(saved[hidden_id]["seed_fingerprints"]), 1)

    def test_baseline_migrates_legacy_url_ids_and_preserves_latest_delivery(self) -> None:
        first = _classified(
            "정형데이터 AI 모델 개발 넘즈에이아이, 40억원 투자 유치",
            "https://first.example/nums",
            companies=["넘즈에이아이"],
        )
        second = _classified(
            "엔비디아도 노린 정형 데이터AI…넘즈AI, 40억 투자 유치",
            "https://second.example/nums",
            companies=["넘즈AI"],
        )
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        older_sent = observed_at - timedelta(minutes=2)
        newer_sent = observed_at - timedelta(minutes=1)
        first_legacy_id = _legacy_article_id(first.item.url)
        second_legacy_id = _legacy_article_id(second.item.url)
        ledger = {
            "version": 1,
            "updated_at": newer_sent.isoformat(),
            "events": {
                first_legacy_id: {
                    "facts": ["status:observed"],
                    "first_seen": older_sent.isoformat(),
                    "last_seen": older_sent.isoformat(),
                    "last_sent": older_sent.isoformat(),
                    "last_sent_status": "new",
                    "seed_incomplete": True,
                    "seed_url_hashes": [event_url_hash(first.item.url)],
                },
                second_legacy_id: {
                    "facts": ["status:observed"],
                    "first_seen": newer_sent.isoformat(),
                    "last_seen": newer_sent.isoformat(),
                    "last_sent": newer_sent.isoformat(),
                    "last_sent_status": "updated",
                    "seed_incomplete": True,
                    "seed_url_hashes": [event_url_hash(second.item.url)],
                },
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            count = baseline_observed_events([first, second], path, observed_at=observed_at)
            display, statuses, _facts = evaluate_event_history(
                [first, second],
                path,
                as_of=observed_at,
            )
            saved = load_event_ledger(path)["events"]

        first_id = history_event_id(cluster_items([first])[0])
        second_id = history_event_id(cluster_items([second])[0])
        self.assertEqual(first_id, second_id)
        self.assertEqual(first_id, "event:alias:넘즈ai투자|startup-funding")
        self.assertEqual(count, 1)
        self.assertEqual(display, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})
        self.assertEqual(list(saved), [first_id])
        self.assertEqual(saved[first_id]["last_sent"], newer_sent.isoformat())
        self.assertEqual(saved[first_id]["last_sent_status"], "updated")
        self.assertEqual(
            set(saved[first_id]["seed_url_hashes"]),
            {event_url_hash(first.item.url), event_url_hash(second.item.url)},
        )

    def test_baseline_safely_splits_one_legacy_sent_cluster(self) -> None:
        first = _classified(
            "알파로보틱스 투자 확대 전망",
            "https://example.com/alpha-vague",
            companies=["알파로보틱스"],
        )
        second = _classified(
            "베타로보틱스 투자 확대 전망",
            "https://example.com/beta-vague",
            companies=["베타로보틱스"],
        )
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        legacy_id = "event:article:legacy-cluster"
        ledger = {
            "version": 1,
            "updated_at": observed_at.isoformat(),
            "events": {
                legacy_id: {
                    "facts": ["status:observed"],
                    "first_seen": observed_at.isoformat(),
                    "last_seen": observed_at.isoformat(),
                    "last_sent": observed_at.isoformat(),
                    "last_sent_status": "new",
                    "seed_incomplete": True,
                    "seed_url_hashes": [
                        event_url_hash(first.item.url),
                        event_url_hash(second.item.url),
                    ],
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            count = baseline_observed_events([first, second], path, observed_at=observed_at)
            display, statuses, _facts = evaluate_event_history(
                [first, second],
                path,
                as_of=observed_at,
            )
            saved = load_event_ledger(path)["events"]

        first_id = history_event_id(cluster_items([first])[0])
        second_id = history_event_id(cluster_items([second])[0])
        self.assertEqual(count, 2)
        self.assertEqual(display, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})
        self.assertNotIn(legacy_id, saved)
        self.assertEqual(set(saved), {first_id, second_id})
        self.assertEqual(saved[first_id]["last_sent"], observed_at.isoformat())
        self.assertEqual(saved[second_id]["last_sent"], observed_at.isoformat())
        self.assertEqual(saved[first_id]["seed_url_hashes"], [event_url_hash(first.item.url)])
        self.assertEqual(saved[second_id]["seed_url_hashes"], [event_url_hash(second.item.url)])

    def test_immediate_same_url_and_title_hydrates_snippet_then_clears_seed_fields(self) -> None:
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        sparse = _classified(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia",
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        hydrated = _classified(
            sparse.item.title,
            sparse.item.url,
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        hydrated.item.raw_snippet = "가비아 공개매수 가격은 주당 42,000원이다."
        hydrated_at = observed_at + timedelta(hours=1)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            baseline_observed_events([sparse], path, observed_at=observed_at)
            display, statuses, facts = evaluate_event_history(
                [hydrated],
                path,
                as_of=hydrated_at,
            )
            event_id = history_event_id(cluster_items([hydrated])[0])
            record_sent_events(
                _briefing([hydrated], hydrated_at, display, statuses, facts),
                path,
                recorded_at=hydrated_at,
            )
            saved = load_event_ledger(path)["events"][event_id]

        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertTrue(any(value.startswith("price:") for value in saved["facts"]))
        for field in (
            "seed_incomplete",
            "seed_url_hashes",
            "seed_fingerprints",
            "seeded_at",
        ):
            self.assertNotIn(field, saved)

    def test_same_url_title_change_is_a_material_update_during_hydration_window(self) -> None:
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        sparse = _classified(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia",
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        changed = _classified(
            "가비아 공개매수 거래 종결",
            sparse.item.url,
            companies=["가비아"],
            stage="확정 딜/공시",
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            baseline_observed_events([sparse], path, observed_at=observed_at)
            display, statuses, facts = evaluate_event_history(
                [changed],
                path,
                as_of=observed_at + timedelta(hours=1),
            )

        event_id = history_event_id(cluster_items([changed])[0])
        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:completed", facts[event_id])

    def test_material_fact_after_hydration_window_is_an_update(self) -> None:
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        sparse = _classified(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia",
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        later = _classified(
            sparse.item.title,
            sparse.item.url,
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        later.item.raw_snippet = "가비아 공개매수 거래 종결"

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            baseline_observed_events([sparse], path, observed_at=observed_at)
            display, statuses, facts = evaluate_event_history(
                [later],
                path,
                as_of=observed_at + timedelta(hours=37),
            )

        event_id = history_event_id(cluster_items([later])[0])
        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:completed", facts[event_id])

    def test_legacy_seed_without_fingerprint_fails_open_for_material_update(self) -> None:
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        sparse = _classified(
            "가비아 주식 공개매수 추진",
            "https://example.com/gabia",
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        updated = _classified(
            sparse.item.title,
            sparse.item.url,
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )
        updated.item.raw_snippet = "가비아 공개매수 거래 종결"

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            baseline_observed_events([sparse], path, observed_at=observed_at)
            payload = load_event_ledger(path)
            event_id = history_event_id(cluster_items([sparse])[0])
            payload["events"][event_id].pop("seed_fingerprints")
            payload["events"][event_id].pop("seeded_at")
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                [updated],
                path,
                as_of=observed_at + timedelta(hours=1),
            )

        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")

    def test_seed_schema_rejects_invalid_fingerprint_or_timestamp(self) -> None:
        observed_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        invalid_fields = [
            {"seed_fingerprints": "not-a-list", "seeded_at": observed_at.isoformat()},
            {"seed_fingerprints": [], "seeded_at": "2026-07-21T08:01:00"},
        ]

        for invalid in invalid_fields:
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "events.json"
                entry = {
                    "facts": ["status:observed"],
                    "first_seen": observed_at.isoformat(),
                    "last_seen": observed_at.isoformat(),
                    "seed_incomplete": True,
                    "seed_url_hashes": [],
                    **invalid,
                }
                path.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "updated_at": observed_at.isoformat(),
                            "events": {"event:test": entry},
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(EventLedgerError):
                    load_event_ledger(path)

    def test_forfeiture_term_is_recorded_as_failed_deal_fact(self) -> None:
        item = _classified(
            "가비아 공개매수 보증금 몰취",
            "https://example.com/gabia-forfeiture",
            companies=["가비아"],
            stage="진행 중 딜/매각설",
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            _display, _statuses, facts = evaluate_event_history(
                [item],
                path,
                as_of=datetime(2026, 7, 21, 9, tzinfo=KST),
            )

        event_id = history_event_id(cluster_items([item])[0])
        self.assertIn("status:failed", facts[event_id])

    def test_same_funding_round_amount_increase_is_a_material_update(self) -> None:
        first_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        first = _classified(
            "알파로보틱스, 시리즈B 70억원 투자 유치…기업가치 1000억원·매출 50억원",
            "https://first.example/alpha-series-b",
            companies=["알파로보틱스"],
        )
        increased = _classified(
            "알파로보틱스, 시리즈B 투자 유치액 120억원으로 증액",
            "https://second.example/alpha-series-b",
            companies=["알파로보틱스"],
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([first], path, as_of=first_at)
            first_id = history_event_id(cluster_items([first])[0])
            first_facts = set(facts[first_id])
            record_sent_events(
                _briefing([first], first_at, display, statuses, facts),
                path,
                recorded_at=first_at,
            )
            display, statuses, facts = evaluate_event_history(
                [increased],
                path,
                as_of=first_at + timedelta(days=1),
            )

        increased_id = history_event_id(cluster_items([increased])[0])
        self.assertEqual(first_id, increased_id)
        self.assertEqual(display, [increased_id])
        self.assertEqual(statuses[increased_id], "updated")
        self.assertIn("round:series-b", facts[increased_id])
        self.assertIn("amount:krw:120억", facts[increased_id])
        self.assertIn("amount:krw:70억", first_facts)
        self.assertNotIn("amount:krw:1000억", first_facts)
        self.assertNotIn("amount:krw:50억", first_facts)

    def test_valuation_only_raise_uses_company_funding_identity(self) -> None:
        first = _classified(
            "데이터브릭스, 기업가치 1,880억 달러로 전략적 투자 유치 가속",
            "https://first.example/databricks-raise",
            companies=["데이터브릭스"],
        )
        second = _classified(
            "데이터브릭스, 밸류에이션 1,900억 달러…자금조달 추진",
            "https://second.example/databricks-raise",
            companies=["데이터브릭스"],
        )

        first_id = history_event_id(cluster_items([first])[0])
        second_id = history_event_id(cluster_items([second])[0])
        self.assertEqual(first_id, "event:funding:데이터브릭스")
        self.assertEqual(second_id, first_id)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            _display, _statuses, facts = evaluate_event_history(
                [first],
                path,
                as_of=datetime(2026, 7, 21, 8, 1, tzinfo=KST),
            )

        self.assertNotIn("amount:usd:1880억", facts[first_id])

    def test_new_listing_preparation_is_applied_not_listed(self) -> None:
        item = _classified(
            "에버온, 코스닥 신규상장을 위한 상장예비심사 신청",
            "https://example.com/everon-new-listing-review",
            companies=["에버온"],
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            _display, _statuses, facts = evaluate_event_history(
                [item],
                path,
                as_of=datetime(2026, 7, 21, 8, 1, tzinfo=KST),
            )

        event_id = history_event_id(cluster_items([item])[0])
        self.assertIn("status:ipo-applied", facts[event_id])
        self.assertNotIn("status:ipo-listed", facts[event_id])

    def test_everon_alias_surfaces_ipo_application_approval_and_listing(self) -> None:
        first_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        applied = _classified(
            "에버온, 코스닥 상장 예비심사 신청",
            "https://first.example/everon-ipo",
            companies=["에버온"],
        )
        approved = _classified(
            "에버온, 코스닥 상장 예비심사 통과",
            "https://second.example/everon-ipo",
            companies=["에버온"],
        )
        listed = _classified(
            "에버온 IPO, 코스닥 신규상장 거래 개시",
            "https://third.example/everon-ipo",
            companies=["에버온"],
        )

        ids = [history_event_id(cluster_items([item])[0]) for item in [applied, approved, listed]]
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(ids[0], "event:alias:에버온ipo|capital-market")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([applied], path, as_of=first_at)
            record_sent_events(
                _briefing([applied], first_at, display, statuses, facts),
                path,
                recorded_at=first_at,
            )

            approved_at = first_at + timedelta(days=1)
            display, statuses, facts = evaluate_event_history(
                [approved],
                path,
                as_of=approved_at,
            )
            self.assertEqual(display, [ids[0]])
            self.assertEqual(statuses[ids[0]], "updated")
            self.assertIn("status:ipo-approved", facts[ids[0]])
            record_sent_events(
                _briefing([approved], approved_at, display, statuses, facts),
                path,
                recorded_at=approved_at,
            )

            listed_at = first_at + timedelta(days=2)
            display, statuses, facts = evaluate_event_history(
                [listed],
                path,
                as_of=listed_at,
            )

        self.assertEqual(display, [ids[0]])
        self.assertEqual(statuses[ids[0]], "updated")
        self.assertIn("status:ipo-listed", facts[ids[0]])

    def test_strong_deal_and_curated_alias_use_cross_publisher_identity(self) -> None:
        deal_a = _classified(
            "블랙스톤, 퓨트로닉 인수 확정",
            "https://first.example/deal",
            companies=["블랙스톤", "퓨트로닉"],
            stage="확정 딜/공시",
        )
        deal_b = _classified(
            "퓨트로닉, 블랙스톤에 인수 완료",
            "https://second.example/deal",
            companies=["퓨트로닉", "블랙스톤"],
            stage="확정 딜/공시",
        )
        alias_a = _classified(
            "싸이터, 52억원 규모 시리즈A 투자 유치",
            "https://first.example/cyter",
            companies=["싸이터"],
        )
        alias_b = _classified(
            "52억 투자받은 싸이터…시리즈A 마무리",
            "https://second.example/cyter",
            companies=["싸이터"],
        )

        deal_ids = [history_event_id(cluster_items([item])[0]) for item in [deal_a, deal_b]]
        alias_ids = [history_event_id(cluster_items([item])[0]) for item in [alias_a, alias_b]]

        self.assertEqual(deal_ids[0], deal_ids[1])
        self.assertTrue(deal_ids[0].startswith("event:deal:"))
        self.assertEqual(alias_ids[0], alias_ids[1])
        self.assertTrue(alias_ids[0].startswith("event:alias:싸이터시리즈a|"))

    def test_explicit_funding_amount_uses_semantic_identity_but_vague_funding_does_not(self) -> None:
        explicit_a = _classified(
            "알파로보틱스, 70억원 투자 유치",
            "https://first.example/alpha",
            companies=["알파로보틱스"],
        )
        explicit_b = _classified(
            "알파로보틱스 70억 투자유치 완료",
            "https://second.example/alpha",
            companies=["알파로보틱스"],
        )
        vague_a = _classified(
            "알파로보틱스 투자 소식",
            "https://first.example/vague",
            companies=["알파로보틱스"],
        )
        vague_b = _classified(
            "알파로보틱스 투자 확대 전망",
            "https://second.example/vague",
            companies=["알파로보틱스"],
        )

        explicit_ids = [history_event_id(cluster_items([item])[0]) for item in [explicit_a, explicit_b]]
        vague_ids = [history_event_id(cluster_items([item])[0]) for item in [vague_a, vague_b]]

        self.assertEqual(explicit_ids[0], explicit_ids[1])
        self.assertEqual(explicit_ids[0], "event:funding:알파로보틱스:amount:krw:70억")
        self.assertNotEqual(vague_ids[0], vague_ids[1])
        self.assertTrue(all(value.startswith("event:article:") for value in vague_ids))

    def test_ambiguous_company_key_keeps_url_fallback(self) -> None:
        first = _classified(
            "삼성바이오로직스 - 타법인주식및출자증권양수결정",
            "https://dart.example/first",
            companies=["삼성바이오로직스"],
            stage="확정 딜/공시",
        )
        second = _classified(
            "삼성바이오로직스 - 타법인주식및출자증권양수결정",
            "https://dart.example/second",
            companies=["삼성바이오로직스"],
            stage="확정 딜/공시",
        )

        first_id = history_event_id(cluster_items([first])[0])
        second_id = history_event_id(cluster_items([second])[0])

        self.assertNotEqual(first_id, second_id)
        self.assertTrue(first_id.startswith("event:article:"))
        self.assertTrue(second_id.startswith("event:article:"))

    def test_deal_key_with_an_entity_missing_from_the_title_keeps_url_fallback(self) -> None:
        first = _classified(
            "얼라인파트너스의 SM 주주행동주의 사례",
            "https://first.example/activism",
            companies=["얼라인파트너스", "하이브"],
            stage="지배구조/승계",
        )
        second = _classified(
            "얼라인파트너스의 SM 주주행동주의 사례",
            "https://second.example/activism",
            companies=["얼라인파트너스", "하이브"],
            stage="지배구조/승계",
        )

        first_id = history_event_id(cluster_items([first])[0])
        second_id = history_event_id(cluster_items([second])[0])

        self.assertNotEqual(first_id, second_id)
        self.assertTrue(first_id.startswith("event:article:"))
        self.assertTrue(second_id.startswith("event:article:"))


if __name__ == "__main__":
    unittest.main()
