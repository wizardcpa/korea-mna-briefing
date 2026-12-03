"""Exercise legislation through final selection, rendering and simulated history."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from newsclipper.editorial_updates import supervision_topic
from newsclipper.event_history import bear_hug_stage, record_sent_events
from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline


DAY = datetime.fromisoformat("2026-12-03T08:12:00+09:00")
COMMENT = "베어허그법, 정작 ‘대주주 지분 매각’은 비켜가나"
PASSAGE = "베어허그법, 국회 본회의 통과"
EVENT = "event:policy:supervision:bear-hug-rule"


class BearHugHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        self.ledger = self.output / "events.json"
        self.ledger.write_text('{"version":1,"events":{}}', encoding="utf-8")

    def run_day(self, day, *stories):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return day.astimezone(tz)

        items = [
            NewsItem(title, f"https://publisher.example/{day.date()}/{i}", "publisher.example",
                     day - timedelta(hours=i + 1), snippet, "naver_news")
            for i, (title, snippet) in enumerate(stories)
        ]
        with (
            patch("newsclipper.pipeline.sample_items", return_value=items),
            patch("newsclipper.pipeline.datetime", Clock),
            patch("newsclipper.event_history.datetime", Clock),
        ):
            briefing, paths = run_pipeline("sample", self.output / "preview", since_hours=24,
                                          event_ledger_path=self.ledger)
            record_sent_events(briefing, self.ledger, recorded_at=day)
        return briefing, paths["telegram"].read_text(encoding="utf-8")

    def test_monday_keeps_commentary_suppressed_but_passage_survives(self):
        first, _ = self.run_day(DAY, (COMMENT, ""))
        self.assertEqual(first.display_event_ids, [EVENT])
        repeat, _ = self.run_day(DAY + timedelta(days=4), (COMMENT, ""))
        self.assertEqual(repeat.display_event_ids, [])
        update, text = self.run_day(DAY + timedelta(days=5), (COMMENT, ""), (PASSAGE, ""))
        self.assertEqual(update.display_event_ids, [EVENT])
        self.assertEqual(update.event_statuses[EVENT], "updated")
        self.assertIn("본회의 통과", text)
        self.assertIn("policy-status:passed", update.delivered_event_facts[EVENT])

    def test_other_bill_cannot_supply_passage_and_explicit_lead_update_is_visible_once(self):
        self.run_day(DAY, (COMMENT, ""))
        mixed, _ = self.run_day(DAY + timedelta(days=1), (
            "국회 본회의 통과한 상법…한국형 베어허그법은 논의 중",
            "상법이 본회의를 통과했고 한국형 베어허그법은 아직 발의되지 않았다.",
        ))
        self.assertEqual(mixed.display_event_ids, [])
        story = ("베어허그법, 대주주 지분 매각 영향은", "국회는 오늘 한국형 베어허그법을 본회의에서 최종 의결했다.")
        update, text = self.run_day(DAY + timedelta(days=2), story)
        self.assertIn("베어허그법 국회 본회의 통과", text)
        self.assertIn("policy-status:passed", update.delivered_event_facts[EVENT])
        again, _ = self.run_day(DAY + timedelta(days=3), story)
        self.assertEqual(again.display_event_ids, [])

    def test_legacy_keys_block_only_previously_reported_stages(self):
        for old_id, facts in [
            ("event:ownership-transfer:베어허그법", ["status:observed"]),
            (EVENT + ":2026-W49", ["policy-status:proposal"]),
        ]:
            with self.subTest(old_id=old_id):
                entry = {"last_seen": DAY.isoformat(), "last_sent": DAY.isoformat(), "facts": facts}
                self.ledger.write_text(json.dumps({"version": 1, "events": {old_id: entry}}), encoding="utf-8")
                repeat, _ = self.run_day(DAY + timedelta(days=4), (COMMENT, ""))
                self.assertEqual(repeat.display_event_ids, [])
                advanced, _ = self.run_day(DAY + timedelta(days=5), (PASSAGE, ""))
                self.assertEqual(advanced.display_event_ids, [EVENT])

    def test_distinct_numbered_bills_do_not_share_status(self):
        one = "베어허그법 개정안(의안번호 2201234) 발의"
        two = "베어허그법 개정안(의안번호 2205678) 국회 본회의 통과"
        briefing, _ = self.run_day(DAY, (one, two), (two, ""))
        self.assertEqual(set(briefing.display_event_ids), {EVENT + ":2201234", EVENT + ":2205678"})
        self.assertEqual(briefing.event_facts[EVENT + ":2201234"], ["policy-status:proposal"])
        self.assertEqual(briefing.event_facts[EVENT + ":2205678"], ["policy-status:passed"])

    def test_question_or_takeover_metaphor_cannot_establish_passage(self):
        item = NewsItem("베어허그법, 국회 본회의 통과할까", "https://example.org/a", "example.org", DAY,
                        "다른 법안이 본회의에서 의결됐다.", "naver_news")
        self.assertEqual(bear_hug_stage(item), "policy-status:reported")
        self.assertFalse(supervision_topic("인수 제안으로 곰의 포옹에 나선 해외 사모펀드"))
