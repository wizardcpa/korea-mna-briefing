from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import (
    _is_ownership_linked_executive_departure, classify_item, is_relevant,
)
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, record_sent_events
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids


class October20PersonnelRelevanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.fixture = json.loads(
            (Path(__file__).parent / "fixtures/oct20_personnel_raw.json").read_text(encoding="utf-8")
        )
        cls.as_of = datetime.fromisoformat(cls.fixture["as_of"])

    def actual(self):
        items = []
        for row in deepcopy(self.fixture["items"]):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            items.append(NewsItem(**row))
        items, _ = _coalesce_recent_canonical_items(items)
        return [classify_item(item, self.queries) for item in items]

    def test_five_actual_sources_are_one_selected_event_and_repeat_zero(self):
        articles = self.actual()
        self.assertEqual(len(self.fixture["items"]), 21)
        self.assertEqual(len(articles), 5)
        self.assertTrue(all(is_relevant(article.item, article) for article in articles),
                        [(article.item.title, is_relevant(article.item, article)) for article in articles])
        clusters = run_daily_preflight(articles).clusters
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 5)
        event_id = history_event_id(clusters[0])
        for fragment in self.fixture["provenance"]["source_url_fragments"]:
            self.assertTrue(any(fragment in article.item.url for article in clusters[0].items))
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=[event_id])
        self.assertEqual(gate.public_event_ids, [event_id])
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / "events.json"
            ledger.write_text(json.dumps(
                {"version": 1, "events": self.fixture["prior_events"]}, ensure_ascii=False,
            ), encoding="utf-8")
            before = ledger.read_bytes()
            deltas = {}
            display, statuses, facts = evaluate_event_history(
                articles, ledger, clusters=clusters, as_of=self.as_of, fact_deltas=deltas,
            )
            self.assertEqual(ledger.read_bytes(), before)
            selected = select_telegram_delivery_event_ids(
                clusters, display_event_ids=display,
                event_statuses=statuses, event_fact_deltas=deltas,
            )
            self.assertEqual(selected, [event_id])
            briefing = Briefing(
                generated_at=self.as_of, items=articles, top_items=articles,
                delivery_clusters=clusters, display_event_ids=selected,
                event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas,
            )
            message = render_telegram(briefing)
            self.assertIn("지배구조·상속·승계", message)
            self.assertIn("유사 보도 4건", message)
            self.assertEqual(len(briefing.delivered_event_facts), 1)
            self.assertNotIn("status:completed", briefing.delivered_event_facts[event_id])
            for completed in ("사임 완료", "퇴임 완료", "거래 종결"):
                self.assertNotIn(completed, message)
            record_sent_events(briefing, ledger, recorded_at=self.as_of)
            repeated, repeat_status, _ = evaluate_event_history(
                articles, ledger, clusters=clusters, as_of=self.as_of + timedelta(minutes=1),
            )
            self.assertEqual(repeated, [])
            self.assertEqual(set(repeat_status.values()), {"unchanged"})

    def test_cause_question_does_not_make_the_departure_hypothetical(self):
        item = NewsItem(
            "푸른출판 박민수 대표 사퇴…대주주 지분 매각에 항의?",
            "https://example.com/current-personnel", "fixture", self.as_of,
            "푸른출판 최대주주는 현재 보유 지분 40% 전량 매각을 추진 중이다.",
        )
        classified = classify_item(item, self.queries)
        self.assertTrue(_is_ownership_linked_executive_departure(item))
        self.assertTrue(is_relevant(item, classified))

    def test_regular_hypothetical_and_historical_personnel_stories_stay_excluded(self):
        current = "푸른출판 대주주는 현재 지분 40% 매각을 추진 중이다."
        for title, snippet in (
            ("푸른출판 박민수 대표 사임…후임 인선 착수", "푸른출판은 신임 대표를 선임할 계획이다."),
            ("푸른출판 박민수 대표 사임 가능성…대주주 지분 매각 추진", current),
            ("푸른출판 박민수 대표 사임하나?…대주주 지분 매각 추진", current),
            ("푸른출판 박민수 대표 사임 사실무근…대주주 지분 매각 추진", current),
            ("푸른출판 박민수 대표 사임 안 한다…대주주 지분 매각 추진", current),
            ("푸른출판 박민수 대표 지난해 사임…대주주 지분 매각 이후", current),
            ("푸른출판 박민수 대표 사임…대주주 지분 매각 항의",
             "푸른출판은 지난해 지분 매각을 추진했으며 당시 박 대표가 사임했다."),
        ):
            with self.subTest(title=title):
                item = NewsItem(title, "https://example.com/personnel-negative", "fixture", self.as_of, snippet)
                classified = classify_item(item, self.queries)
                self.assertFalse(_is_ownership_linked_executive_departure(item))
                self.assertFalse(is_relevant(item, classified))

    def test_conditional_or_demanded_departures_are_not_new_governance_evidence(self):
        titles = [
            "푸른출판 박민수 대표, 지분 매각되면 사임할 수도",
            "푸른출판 박민수 대표 사임 요구…대주주 지분 매각에 반발",
            "푸른출판 박민수 대표 사임을 압박…대주주 지분 매각 논란",
            "푸른출판 박민수 대표 사임 촉구…대주주 지분 매각 논란",
            "푸른출판 박민수 대표 사임 부인…대주주 지분 매각은 추진",
            "푸른출판 박민수 대표 사임설…대주주 지분 매각 추진",
            "푸른출판 박민수 대표 사임설이 확산…대주주 지분 매각 추진",
        ]
        for title in titles:
            with self.subTest(title=title):
                item = NewsItem(
                    title, "https://example.com/departure-claim", "fixture", self.as_of,
                    "푸른출판 대주주는 현재 지분 40% 매각을 추진 중이다.",
                )
                self.assertFalse(_is_ownership_linked_executive_departure(item))


if __name__ == "__main__":
    unittest.main()
