import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from newsclipper.editorial_updates import corrected_owner_date
from newsclipper.event_history import record_sent_events
from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import dart_correction_line


DAY = datetime.fromisoformat("2026-12-04T08:12:00+09:00")
ROW = {"item": "변경예정 최대주주 -변경 예정일자", "before": "2026-12-03", "after": "2026-12-10"}
FACT = "condition:owner-change-date:2026-12-03>2026-12-10"
LABEL = "최대주주 변경 예정일 2026.12.03→2026.12.10"


class OwnerChangeDateTests(unittest.TestCase):
    def test_only_one_explicit_change_of_calendar_dates_counts(self):
        for rows in (
            [dict(ROW, item="잔금 지급일")],
            [dict(ROW, item="변경 예정일자")],
            [dict(ROW, after="미정")],
            [dict(ROW, before="2026-11-31")],
            [dict(ROW, after="2026년 12월 3일")],
            [ROW, dict(ROW, after="2026-12-17")],
        ):
            with self.subTest(rows=rows):
                self.assertIsNone(corrected_owner_date({"dart_correction_changes": rows}))

    def test_date_remains_visible_with_other_changes_and_normalized_formats(self):
        metadata = {"dart_correction_changes": [
            dict(ROW, item="계약일"), dict(ROW, item="이사회 결의일"),
            dict(ROW, item="최대주주 변경 예정일", before="2026년 12월 3일", after="2026.12.10."),
        ]}
        self.assertEqual(corrected_owner_date(metadata), (LABEL, FACT))
        self.assertIn(LABEL, dart_correction_line(metadata))

    def test_contract_then_date_correction_then_same_change_with_new_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = root / "events.json"

            def preview(day, receipt, change=None):
                report = "최대주주변경을수반하는주식양수도계약체결"
                title = ("[기재정정]" if change else "") + report
                buyer = "커피스미스에프씨 주식회사 외2사"
                item = NewsItem(
                    "육일씨엔에쓰 - " + title, "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt,
                    "OpenDART", day - timedelta(hours=2), title, "dart",
                    {"corp_code": "00843900", "receipt_no": receipt, "dart_report_family": report,
                     "dart_detail_status": "ok", "transaction_type": "control-transfer",
                     "transaction_parties": ["육일씨엔에쓰", buyer], "transaction_party_roles": {"buyer": [buyer]},
                     "dart_is_correction": bool(change), "dart_correction_changes": [change] if change else []},
                )
                with (patch("newsclipper.pipeline.datetime", wraps=datetime) as clock,
                      patch("newsclipper.pipeline.sample_items", return_value=[item])):
                    clock.now.side_effect = lambda tz=None: day.astimezone(tz)
                    briefing, _ = run_pipeline("sample", root / "preview", event_ledger_path=ledger)
                return briefing

            first_day = DAY - timedelta(days=3)
            original = preview(first_day, "20261130901255")
            event, = original.display_event_ids
            record_sent_events(original, ledger, recorded_at=first_day)
            revised = preview(DAY, "20261203900822", ROW)
            self.assertEqual(revised.display_event_ids, [event])
            self.assertIn(LABEL, (root / "preview" / "telegram.txt").read_text(encoding="utf8"))
            self.assertIn(FACT, revised.delivered_event_facts[event])
            record_sent_events(revised, ledger, recorded_at=DAY)
            repeat = preview(DAY + timedelta(days=1), "20261204999998", ROW)
            self.assertEqual(repeat.display_event_ids, [])
            changed = dict(ROW, before=ROW["after"], after="2026-12-17")
            later = preview(DAY + timedelta(days=1), "20261204999999", changed)
            self.assertEqual(later.display_event_ids, [event])
