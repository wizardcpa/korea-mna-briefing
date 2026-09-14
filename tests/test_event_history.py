from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.event_history import (
    EVENT_REUSE_AFTER,
    EventLedgerError,
    event_url_hash,
    evaluate_event_history,
    history_event_id,
    load_event_ledger,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import cluster_event_id, cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    render_telegram,
    select_telegram_delivery_event_ids,
)
from newsclipper.seed_event_ledger import load_briefing_items, seed_event_ledger


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    url: str,
    *,
    stage: str = "진행 중 딜/매각설",
    origin: str = "naver_news",
    source: str = "example.com",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source=source,
            published_at=datetime(2026, 7, 21, 8, tzinfo=KST),
            raw_snippet=title,
            origin=origin,
        ),
        stage=stage,
        sector="IT/플랫폼",
        confidence="높음",
        score=90,
        summary=title,
    )


def _briefing(
    items: list[ClassifiedItem],
    display_event_ids: list[str],
    statuses: dict[str, str],
    facts: dict[str, list[str]],
) -> Briefing:
    return Briefing(
        generated_at=datetime(2026, 7, 21, 8, tzinfo=KST),
        items=items,
        top_items=[],
        display_event_ids=display_event_ids,
        event_statuses=statuses,
        event_facts=facts,
    )


class EventHistoryTest(unittest.TestCase):
    def test_sfc_legacy_english_ipo_id_is_not_resent(self) -> None:
        current = _classified(
            "코스피 IPO 물꼬…SFC, 상장 예비심사 신청",
            "https://example.com/sfc-ipo",
            stage="VC/스타트업 투자",
        )
        current.event_type = "ipo"
        current.story_role = "transaction"
        cluster = cluster_items([current])[0]
        current_id = history_event_id(cluster)
        as_of = datetime(2026, 7, 28, 8, tzinfo=KST)
        payload = {
            "version": 1,
            "updated_at": as_of.isoformat(),
            "events": {
                "event:capital-market:sfc:ipo": {
                    "facts": sorted(material_event_facts(cluster)),
                    "first_seen": as_of.isoformat(),
                    "last_seen": as_of.isoformat(),
                    "last_sent": as_of.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                [current],
                path,
                as_of=as_of + timedelta(days=1),
            )

        self.assertEqual(current_id, "event:capital-market:에스에프씨:ipo")
        self.assertEqual(display, [])
        self.assertEqual(statuses[current_id], "unchanged")

    def test_new_acronym_alias_keeps_legacy_english_delivery_history(self) -> None:
        current = [
            _classified(
                "XYZ, 코스피 상장예비심사 청구",
                "https://example.com/xyz-ipo-english",
                stage="VC/스타트업 투자",
            ),
            _classified(
                "엑스와이제트, 코스피 상장 예비심사 신청",
                "https://example.com/xyz-ipo-korean",
                stage="VC/스타트업 투자",
            ),
        ]
        for item in current:
            item.event_type = "ipo"
            item.story_role = "transaction"
        cluster = cluster_items(current)[0]
        current_id = history_event_id(cluster)
        as_of = datetime(2026, 7, 28, 8, tzinfo=KST)
        payload = {
            "version": 1,
            "updated_at": as_of.isoformat(),
            "events": {
                "event:capital-market:xyz:ipo": {
                    "facts": sorted(material_event_facts(cluster)),
                    "first_seen": as_of.isoformat(),
                    "last_seen": as_of.isoformat(),
                    "last_sent": as_of.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            display, statuses, _facts = evaluate_event_history(
                current,
                path,
                as_of=as_of + timedelta(days=1),
            )

        self.assertEqual(
            current_id,
            "event:capital-market:엑스와이제트:ipo",
        )
        self.assertEqual(display, [])
        self.assertEqual(statuses[current_id], "unchanged")

    def test_exact_article_replay_absorbs_a_corrected_failed_status(self) -> None:
        current = _classified(
            '고성군 "SK오션플랜트 매각 철회하라"',
            "https://example.com/sk-oceanplant-opposition",
        )
        current.event_type = "mna"
        current.deal_status = "process"
        current.geography = "domestic"
        current.story_role = "reaction"
        cluster = cluster_items([current])[0]
        event_id = history_event_id(cluster)
        as_of = datetime(2026, 7, 28, 8, tzinfo=KST)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            record_sent_events(
                _briefing(
                    [current],
                    [event_id],
                    {event_id: "new"},
                    {event_id: ["status:failed"]},
                ),
                path,
                recorded_at=as_of,
            )
            display, statuses, _facts = evaluate_event_history(
                [current],
                path,
                as_of=as_of + timedelta(hours=1),
            )

        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_known_legacy_id_carries_delivery_history_to_corrected_identity(self) -> None:
        current = _classified(
            "[GAM] 템퍼스 AI ① 15억달러에 퍼스날리스 전격 인수",
            "https://example.com/tempus-followup",
            stage="확정 딜/공시",
        )
        cluster = cluster_items([current])[0]
        current_id = history_event_id(cluster)
        as_of = datetime(2026, 7, 22, 8, tzinfo=KST)
        legacy_id = "event:deal:전격|퍼스날리스|acquisition"
        payload = {
            "version": 1,
            "updated_at": as_of.isoformat(),
            "events": {
                legacy_id: {
                    "facts": sorted(material_event_facts(cluster)),
                    "first_seen": as_of.isoformat(),
                    "last_seen": as_of.isoformat(),
                    "last_sent": as_of.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            display, statuses, _facts = evaluate_event_history(
                [current],
                path,
                as_of=as_of + timedelta(days=1),
            )

        self.assertEqual(current_id, "event:alias:템퍼스퍼스날리스|acquisition")
        self.assertEqual(display, [])
        self.assertEqual(statuses[current_id], "unchanged")

    def test_same_transaction_with_a_new_url_is_unchanged(self) -> None:
        first = _classified("가비아 주식 공개매수 추진", "https://example.com/day-1")
        repeated = _classified("가비아 주식 공개매수 추진", "https://another.example/day-2")
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([first], path, as_of=as_of)
            record_sent_events(_briefing([first], display, statuses, facts), path, recorded_at=as_of)

            display, statuses, _ = evaluate_event_history(
                [repeated],
                path,
                as_of=as_of + timedelta(days=1),
            )

        event_id = cluster_event_id([repeated])
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_same_sent_url_survives_event_id_improvement(self) -> None:
        url = "https://example.com/same-article"
        legacy = _classified("한빛산업 거래 관련 공시", url)
        structured = _classified("한빛산업 거래 관련 공시", url)
        structured.item.metadata.update(
            {
                "transaction_type": "acquisition",
                "transaction_parties": ["한빛산업", "새움테크"],
            }
        )
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)
        legacy_id = history_event_id(cluster_items([legacy])[0])
        stable_id = history_event_id(cluster_items([structured])[0])
        self.assertNotEqual(legacy_id, stable_id)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([legacy], path, as_of=as_of)
            record_sent_events(_briefing([legacy], display, statuses, facts), path, recorded_at=as_of)
            first_entry = load_event_ledger(path)["events"][legacy_id]

            display, statuses, facts = evaluate_event_history(
                [structured],
                path,
                as_of=as_of + timedelta(days=1),
            )
            record_sent_events(
                _briefing([structured], display, statuses, facts),
                path,
                recorded_at=as_of + timedelta(days=1),
            )
            stable_entry = load_event_ledger(path)["events"][stable_id]

        self.assertEqual(first_entry["observed_url_hashes"], [event_url_hash(url)])
        self.assertEqual(display, [])
        self.assertEqual(statuses[stable_id], "unchanged")
        self.assertEqual(stable_entry["first_seen"], as_of.isoformat())
        self.assertEqual(stable_entry["last_sent"], as_of.isoformat())
        self.assertEqual(stable_entry["observed_url_hashes"], [event_url_hash(url)])

    def test_same_url_with_a_material_change_remains_an_update(self) -> None:
        url = "https://example.com/updated-article"
        legacy = _classified("한빛산업 거래 관련 공시", url)
        updated = _classified(
            "한빛산업, 새움테크 인수 본계약 체결",
            url,
            stage="확정 딜/공시",
        )
        updated.item.metadata.update(
            {
                "transaction_type": "acquisition",
                "transaction_parties": ["한빛산업", "새움테크"],
            }
        )
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)
        stable_id = history_event_id(cluster_items([updated])[0])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([legacy], path, as_of=as_of)
            record_sent_events(_briefing([legacy], display, statuses, facts), path, recorded_at=as_of)
            display, statuses, facts = evaluate_event_history(
                [updated],
                path,
                as_of=as_of + timedelta(days=1),
            )
            record_sent_events(
                _briefing([updated], display, statuses, facts),
                path,
                recorded_at=as_of + timedelta(days=1),
            )
            stable_entry = load_event_ledger(path)["events"][stable_id]

        self.assertEqual(display, [stable_id])
        self.assertEqual(statuses[stable_id], "updated")
        self.assertEqual(stable_entry["first_seen"], as_of.isoformat())
        self.assertEqual(stable_entry["last_sent"], (as_of + timedelta(days=1)).isoformat())
        self.assertIn("status:contract", stable_entry["facts"])

    def test_material_stage_change_is_an_update(self) -> None:
        tender = _classified("가비아 주식 공개매수 추진", "https://example.com/tender")
        contract = _classified(
            "가비아 - 최대주주변경을수반하는주식양수도계약체결",
            "https://dart.fss.or.kr/contract",
            stage="확정 딜/공시",
            origin="dart",
            source="OpenDART",
        )
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([tender], path, as_of=as_of)
            record_sent_events(_briefing([tender], display, statuses, facts), path, recorded_at=as_of)
            display, statuses, _ = evaluate_event_history(
                [contract],
                path,
                as_of=as_of + timedelta(days=1),
            )

        event_id = cluster_event_id([contract])
        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")

    def test_old_target_identity_is_reusable_for_a_later_transaction(self) -> None:
        current = _classified("가비아 주식 공개매수 추진", "https://example.com/new-process")
        event_id = cluster_event_id([current])
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)
        old_time = as_of - EVENT_REUSE_AFTER - timedelta(days=1)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "updated_at": old_time.isoformat(),
                        "events": {
                            event_id: {
                                "facts": ["status:failed"],
                                "first_seen": old_time.isoformat(),
                                "last_seen": old_time.isoformat(),
                                "last_sent": old_time.isoformat(),
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            display, statuses, facts = evaluate_event_history([current], path, as_of=as_of)
            record_sent_events(_briefing([current], display, statuses, facts), path, recorded_at=as_of)
            saved = load_event_ledger(path)["events"][event_id]

        self.assertEqual(statuses[event_id], "new")
        self.assertEqual(saved["first_seen"], as_of.isoformat())
        self.assertNotIn("status:failed", saved["facts"])

    def test_evaluation_does_not_write_the_ledger(self) -> None:
        item = _classified("가비아 주식 공개매수 추진", "https://example.com/gabia")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            evaluate_event_history([item], path)
            self.assertFalse(path.exists())

    def test_telegram_hides_unchanged_events_and_labels_new_ones(self) -> None:
        old = _classified("가비아 주식 공개매수 추진", "https://example.com/gabia")
        new = _classified("한빛테크 주식 공개매수 추진", "https://example.com/hanbit")
        old_id = cluster_event_id(cluster_items([old])[0])
        new_id = cluster_event_id(cluster_items([new])[0])
        briefing = _briefing(
            [old, new],
            [new_id],
            {old_id: "unchanged", new_id: "new"},
            {old_id: ["status:tender-offer"], new_id: ["status:tender-offer"]},
        )

        text = render_telegram(briefing)

        self.assertNotIn("가비아 주식 공개매수", text)
        self.assertNotIn("https://example.com/gabia", text)
        self.assertIn("한빛테크 주식 공개매수 추진", text)
        self.assertNotIn("\n- 공개매수", text)
        self.assertNotIn("[신규·공개매수]", text)
        self.assertIn("한빛테크 주식 공개매수", text)

    def test_telegram_emits_a_short_no_change_message(self) -> None:
        item = _classified("가비아 주식 공개매수 추진", "https://example.com/gabia")
        event_id = cluster_event_id([item])
        briefing = _briefing(
            [item],
            [],
            {event_id: "unchanged"},
            {event_id: ["status:tender-offer"]},
        )

        text = render_telegram(briefing)

        self.assertIn("오늘 신규·중요 업데이트 없음", text)
        self.assertNotIn("https://example.com/gabia", text)

    def test_ambiguous_funding_articles_fail_open_across_days(self) -> None:
        first = _classified(
            "상반기 IPO 반토막, 삼성·NH투자증권만 체면치레",
            "https://example.com/ipo-market",
            stage="VC/스타트업 투자",
        )
        second = _classified(
            "삼성이 투자한 피노, 美 규제 대비 1조원대 조달 추진",
            "https://example.com/pino-funding",
            stage="VC/스타트업 투자",
        )
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([first], path, as_of=as_of)
            record_sent_events(_briefing([first], display, statuses, facts), path, recorded_at=as_of)
            display, statuses, _ = evaluate_event_history(
                [second],
                path,
                as_of=as_of + timedelta(days=1),
            )

        first_id = history_event_id(cluster_items([first])[0])
        second_id = history_event_id(cluster_items([second])[0])
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(display, [second_id])
        self.assertEqual(statuses[second_id], "new")

    def test_terminal_event_followed_by_active_process_starts_new_generation(self) -> None:
        failed = _classified(
            "가비아 주식 공개매수 무산",
            "https://example.com/failed",
            stage="딜 무산/후속",
        )
        restarted = _classified(
            "새움PE, 가비아 주식 공개매수 추진",
            "https://example.com/restarted",
        )
        as_of = datetime.now(KST) - timedelta(days=31)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([failed], path, as_of=as_of)
            record_sent_events(_briefing([failed], display, statuses, facts), path, recorded_at=as_of)
            display, statuses, facts = evaluate_event_history(
                [restarted],
                path,
                as_of=as_of + timedelta(days=30),
            )
            event_id = cluster_event_id([restarted])
            record_sent_events(
                _briefing([restarted], display, statuses, facts),
                path,
                recorded_at=as_of + timedelta(days=30),
            )
            saved = load_event_ledger(path)["events"][event_id]

        self.assertEqual(statuses[event_id], "new")
        self.assertNotIn("status:failed", saved["facts"])

    def test_new_counterparty_for_active_target_is_not_hidden(self) -> None:
        first = _classified(
            "맥쿼리운용, 가비아 주식 공개매수 추진",
            "https://example.com/macquarie",
        )
        second = _classified(
            "새움PE, 가비아 주식 공개매수 추진",
            "https://example.com/saeum",
        )
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([first], path, as_of=as_of)
            record_sent_events(_briefing([first], display, statuses, facts), path, recorded_at=as_of)
            display, statuses, _ = evaluate_event_history(
                [second],
                path,
                as_of=as_of + timedelta(days=1),
            )

        event_id = cluster_event_id([second])
        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")

    def test_bootstrap_hydrates_same_url_without_false_update(self) -> None:
        sparse = _classified("가비아 주식 공개매수 추진", "https://example.com/gabia?a=1&b=2")
        hydrated = _classified("가비아 주식 공개매수 추진", "https://example.com/gabia?a=1&b=2")
        hydrated.item.raw_snippet = "가비아 공개매수가는 주당 42,000원이다."
        as_of = datetime(2026, 7, 21, 8, tzinfo=KST)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([sparse], path, as_of=as_of)
            event_id = cluster_event_id([sparse])
            record_sent_events(
                _briefing([sparse], display, statuses, facts),
                path,
                recorded_at=as_of,
                seed_url_hashes={event_id: [event_url_hash(sparse.item.url)]},
            )

            display, statuses, facts = evaluate_event_history(
                [hydrated],
                path,
                as_of=as_of + timedelta(days=1),
            )
            record_sent_events(
                _briefing([hydrated], display, statuses, facts),
                path,
                recorded_at=as_of + timedelta(days=1),
            )
            saved = load_event_ledger(path)["events"][event_id]

        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")
        self.assertFalse(saved.get("seed_incomplete", False))
        self.assertTrue(any(fact.startswith("price:") for fact in saved["facts"]))

    def test_live_history_candidates_are_not_truncated_at_legacy_domestic_cap(self) -> None:
        items = [
            _classified(
                f"기업{index:02d} 주식 공개매수 추진",
                f"https://example.com/deal-{index:02d}",
            )
            for index in range(1, 18)
        ]
        clusters = cluster_items(items)
        display = [history_event_id(cluster) for cluster in clusters]
        statuses = {event_id: "new" for event_id in display}
        facts = {event_id: ["status:tender-offer"] for event_id in display}

        selected = select_telegram_delivery_event_ids(
            clusters,
            display_event_ids=display,
        )
        text = render_telegram(
            _briefing(items, selected, statuses, facts)
        )

        self.assertEqual(len(selected), 17)
        self.assertEqual(
            sum(
                f"기업{index:02d} 주식 공개매수 추진" in text
                for index in range(1, 18)
            ),
            17,
        )
        self.assertIn("기업15 주식 공개매수 추진", text)

    def test_load_rejects_malformed_unobserved_entries_before_delivery(self) -> None:
        now = datetime.now(timezone.utc)
        invalid_entries = [
            {"facts": "not-a-list", "last_seen": now.isoformat()},
            {"facts": [], "last_seen": "2026-07-21T08:00:00"},
            {"facts": [], "last_seen": (now + timedelta(days=3)).isoformat()},
        ]
        item = _classified("가비아 주식 공개매수 추진", "https://example.com/gabia")

        for entry in invalid_entries:
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "events.json"
                path.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "updated_at": now.isoformat(),
                            "events": {"unobserved-corrupt-entry": entry},
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(EventLedgerError):
                    evaluate_event_history([item], path)

    def test_seed_uses_only_sent_urls_and_unescapes_html_links(self) -> None:
        recorded_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        shown_url = "https://example.com/gabia?a=1&b=2"
        hidden_url = "https://example.com/hanbit"
        payload = {
            "generated_at": recorded_at.isoformat(),
            "generated_at_kst": recorded_at.isoformat(),
            "items": [
                {
                    "title": "가비아 주식 공개매수 추진",
                    "summary": "가비아 공개매수",
                    "url": shown_url,
                    "source": "example.com",
                    "published_at": recorded_at.isoformat(),
                    "origin": "naver_news",
                    "stage": "진행 중 딜/매각설",
                    "sector": "IT/플랫폼",
                    "confidence": "높음",
                    "score": 90,
                },
                {
                    "title": "한빛테크 주식 공개매수 추진",
                    "summary": "한빛테크 공개매수",
                    "url": hidden_url,
                    "source": "example.com",
                    "published_at": recorded_at.isoformat(),
                    "origin": "naver_news",
                    "stage": "진행 중 딜/매각설",
                    "sector": "IT/플랫폼",
                    "confidence": "높음",
                    "score": 90,
                },
            ],
        }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            json_path = root / "briefing.json"
            telegram_path = root / "telegram.txt"
            ledger_path = root / "events.json"
            json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            telegram_path.write_text(
                f'2026-07-21 KST\n<a href="https://example.com/gabia?a=1&amp;b=2">원문</a>',
                encoding="utf-8",
            )
            count = seed_event_ledger(json_path, telegram_path, ledger_path, recorded_at)
            saved = load_event_ledger(ledger_path)["events"]

        self.assertEqual(count, 1)
        self.assertEqual(list(saved), ["event:ownership-transfer:가비아"])
        self.assertTrue(saved["event:ownership-transfer:가비아"]["seed_incomplete"])

    def test_seed_summary_boilerplate_does_not_create_ownership_identity(self) -> None:
        recorded_at = datetime(2026, 7, 21, 8, 1, tzinfo=KST)
        payload = {
            "generated_at": recorded_at.isoformat(),
            "generated_at_kst": recorded_at.isoformat(),
            "items": [
                {
                    "title": "삼성바이오로직스 - 타법인주식및출자증권양수결정",
                    "summary": "공시 기반으로 확인된 M&A 관련 건입니다.",
                    "url": "https://dart.fss.or.kr/example",
                    "source": "OpenDART",
                    "published_at": recorded_at.isoformat(),
                    "origin": "dart",
                    "companies": ["삼성바이오로직스"],
                    "stage": "확정 딜/공시",
                    "sector": "바이오/헬스케어",
                    "confidence": "높음",
                    "score": 100,
                }
            ],
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "briefing.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            items = load_briefing_items(path)
            event_id = history_event_id(cluster_items(items)[0])

        self.assertTrue(event_id.startswith("event:article:"))


if __name__ == "__main__":
    unittest.main()
