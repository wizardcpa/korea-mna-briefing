from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from newsclipper import cli, morning_review as mr
from newsclipper.models import Briefing


class MorningReviewTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = datetime(2026, 12, 17, 8, 12, tzinfo=mr.KST)
        self.enterContext(patch.object(mr, "_now", side_effect=lambda: self.now))
        self.enterContext(patch.object(mr, "sleep", side_effect=self.advance))
        self.enterContext(patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
            "GITHUB_RUN_ID": "105", "GITHUB_RUN_ATTEMPT": "1",
        }))
        self.publish = self.enterContext(patch.object(mr, "publish_request"))
        self.read = self.enterContext(patch.object(mr, "read_result", return_value=None))
        self.review = mr.MorningReview.for_workflow(self.root)
        self.draft = Briefing(
            generated_at=self.now, collection_cutoff_at=self.now, items=[], top_items=[],
            display_event_ids=["a", "b", "c"], delivery_clusters=[],
            delivered_event_facts={k: ["stage:confirmed"] for k in "abc"},
            source_statuses={"selection": {"excluded_events": []},
                             "preflight": {"telegram_post_quality_visibility_excluded_count": 0}},
        )
        self.cards = [{"event_id": key, "title": title, "public_section": "국내 M&A"}
                      for key, title in zip("abc", ("한빛 주가 급등", "소재사 합병", "화학사 지분 인수"))]
        self.outputs = self.files(self.root, self.cards)

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)

    def files(self, directory, cards):
        payload = {"generated_at": self.now.isoformat(), "collection_cutoff_at": self.now.isoformat(),
                   "delivery_cards": cards, "events": [{"event_id": "x", "title": "보류 후보"}]}
        outputs = {k: directory / k for k in ("json", "html", "markdown", "telegram")}
        for k, path in outputs.items():
            path.write_text(json.dumps(payload) if k == "json" else "".join(c["event_id"] for c in cards))
        return outputs

    def response(self, path):
        packet = self.publish.call_args.args[0]
        self.assertEqual(path, "results/105-1.json")
        return json.dumps({
            "schema": "ma-review-result-v1",
            **{k: packet[k] for k in ("date", "digest", "run_id", "attempt", "test")},
            "holds": packet["options"], "watch": [4],
        }).encode()

    def render(self, briefing, directory):
        ids = briefing.display_event_ids
        briefing.delivered_event_facts = {k: briefing.delivered_event_facts[k] for k in ids}
        return self.files(directory, [c for c in self.cards if c["event_id"] in ids])

    def test_dispatch_window_and_date_guards(self):
        self.assertIsNotNone(self.review)
        for env in ({"GITHUB_EVENT_NAME": "push"}, {"GITHUB_REF": "refs/heads/dev"}):
            with patch.dict(os.environ, env):
                self.assertIsNone(mr.MorningReview.for_workflow(self.root))
        for minute in (9, 35):
            self.now = self.now.replace(minute=minute)
            self.assertIsNone(mr.MorningReview.for_workflow(self.root))
        self.assertIs(self.review.review(self.draft, self.outputs), self.draft)
        self.publish.assert_not_called()
        self.advance(86400)
        with self.assertRaises(RuntimeError):
            self.review.wait_to_send()

    def test_missing_or_late_result_keeps_existing_draft(self):
        self.assertIs(self.review.review(self.draft, self.outputs), self.draft)
        self.assertEqual(self.now, self.review.review_cutoff)
        self.assertEqual(self.draft.source_statuses["morning_review"]["reason"], "no_result")
        self.now -= timedelta(seconds=1)

        def late(path):
            self.advance(2)
            return self.response(path)

        self.read.side_effect = late
        self.assertIs(self.review.review(self.draft, self.outputs), self.draft)
        self.assertEqual(self.draft.source_statuses["morning_review"]["reason"], "no_result")
        self.assertEqual(self.outputs["telegram"].read_text(), "abc")

    def test_invalid_results_and_exchange_errors_do_not_change_draft(self):
        self.publish.side_effect = RuntimeError("offline")
        self.assertIs(self.review.review(self.draft, self.outputs), self.draft)
        self.assertEqual(self.draft.source_statuses["morning_review"]["reason"], "exchange_failed")
        self.publish.side_effect = None
        self.read.return_value = b'{"test":true}'
        self.assertIs(self.review.review(self.draft, self.outputs), self.draft)
        self.assertEqual(self.draft.source_statuses["morning_review"]["reason"], "invalid_result")
        self.assertEqual(self.outputs["telegram"].read_text(), "abc")

    def test_changed_retained_content_is_rejected(self):
        self.read.side_effect = self.response
        with patch.object(mr, "write_outputs", side_effect=lambda b, d: self.files(d, self.cards[:1])):
            self.assertIs(self.review.review(self.draft, self.outputs), self.draft)
        self.assertEqual(self.draft.source_statuses["morning_review"]["reason"], "render_failed")
        self.assertEqual(self.outputs["telegram"].read_text(), "abc")

    def test_one_send_at_target_time_with_exact_reviewed_receipt_and_events(self):
        def poll(path):
            if self.read.call_count == 1:
                raise RuntimeError("transient")
            return self.response(path)

        def generate(**kwargs):
            return kwargs["morning_review"].review(self.draft, self.outputs), self.outputs

        self.read.side_effect = poll
        receipt = self.root / "receipt.json"
        argv = ["newsclipper", "--mode", "live", "--send-telegram", "--morning-review",
                "--event-ledger", str(self.root / "events.json"), "--delivery-receipt", str(receipt),
                "--delivery-receipt-latest", str(self.root / "latest.json")]
        with (
            patch("sys.argv", argv), patch.object(cli, "non_business_day_reason", return_value=""),
            patch.object(cli, "_has_live_source_credentials", return_value=True),
            patch.object(cli, "run_pipeline", side_effect=generate),
            patch.object(mr, "write_outputs", side_effect=self.render),
            patch.object(cli, "send_telegram_message", return_value=[
                {"ok": True, "result": {"message_id": 101, "date": int(self.review.deadline.timestamp())}}
            ]) as send,
            patch.object(cli, "record_sent_events") as record,
        ):
            self.assertEqual(cli.main(), 0)
        self.assertEqual(self.now, self.review.deadline)
        send.assert_called_once_with("bc")
        record.assert_called_once()
        reviewed = record.call_args.args[0]
        self.assertEqual(reviewed.display_event_ids, ["b", "c"])
        self.assertEqual(reviewed.source_statuses["morning_review"]["watch"][0]["id"], 4)
        self.assertEqual(self.draft.display_event_ids, ["a", "b", "c"])
        self.assertEqual(set(reviewed.delivered_event_facts), {"b", "c"})
        payload = json.loads(receipt.read_text())
        self.assertEqual(payload["briefing"]["event_ids"], ["b", "c"])
        self.assertEqual(payload["delivery"]["messages"][0]["text"], "bc")
        self.assertEqual(payload["briefing"]["delivered_event_facts"], reviewed.delivered_event_facts)

    def test_only_validated_overflow_can_use_a_vacated_slot(self):
        overflow = {"event_id": "x", "title": "보류 후보", "public_section": "국내 M&A"}
        selection = self.draft.source_statuses["selection"]
        selection.update(total_limit=3, excluded_events=[dict(overflow, reason="total_cap")])
        self.draft.source_statuses["preflight"]["telegram_section_policy_excluded_count"] = 1
        target = self.outputs["json"]
        source = json.loads(target.read_text())
        source["source_statuses"] = self.draft.source_statuses
        target.write_text(json.dumps(source))

        def render(briefing, directory):
            ids = briefing.display_event_ids
            briefing.delivered_event_facts = {k: ["stage:confirmed"] for k in ids}
            return self.files(directory, [c for c in self.cards + [overflow] if c["event_id"] in ids])

        self.read.side_effect = self.response
        with patch.object(mr, "write_outputs", side_effect=render):
            result = self.review.review(self.draft, self.outputs)
            self.assertEqual(result.display_event_ids, ["b", "c", "x"])
            self.assertEqual(result.source_statuses["morning_review"]["restored"], [4])
            self.assertEqual(set(result.delivered_event_facts), {"b", "c", "x"})
            self.assertEqual(self.outputs["telegram"].read_text(), "bcx")
            self.assertEqual(result.source_statuses["selection"]["omitted_by_section"], {})
            selection["excluded_events"][0]["reason"] = "publication_eligibility"
            target.write_text(json.dumps(source))
            result = self.review.review(self.draft, self.outputs)
            self.assertEqual(result.display_event_ids, ["b", "c"])
            self.assertEqual(result.source_statuses["morning_review"]["restored"], [])
            self.assertEqual(self.outputs["telegram"].read_text(), "bc")

    def test_unused_capacity_allows_an_approved_watch_even_without_a_hold(self):
        extra = {"event_id": "x", "title": "보류 후보", "public_section": "국내 M&A"}
        self.draft.source_statuses["selection"].update(total_limit=4, excluded_events=[dict(extra, reason="total_cap")])
        self.draft.source_statuses["preflight"]["telegram_section_policy_excluded_count"] = 1
        source = json.loads(self.outputs["json"].read_text())
        source["source_statuses"] = self.draft.source_statuses
        self.outputs["json"].write_text(json.dumps(source))

        def response(path):
            return json.dumps(dict(json.loads(self.response(path)), holds=[])).encode()

        def render(briefing, directory):
            briefing.delivered_event_facts["x"] = ["status:contract"]
            return self.files(directory, self.cards + [extra])

        self.read.side_effect = response
        with patch.object(mr, "write_outputs", side_effect=render):
            result = self.review.review(self.draft, self.outputs)
        self.assertEqual(result.display_event_ids, list("abcx"))
        self.assertEqual(self.outputs["telegram"].read_text(), "abcx")
        self.assertEqual(result.source_statuses["morning_review"]["restored"], [4])
        self.draft.event_statuses["x"] = "unchanged"
        watch = [{"id": 4, "event_id": "x", "restorable": True}]
        self.assertEqual(mr._refill(self.draft, watch, set()), ([], [{"id": 4, "code": "no_new_event"}]))

    def test_conflicting_refill_cannot_cancel_an_independent_hold(self):
        self.draft.source_statuses["selection"].update(total_limit=3, excluded_events=[
            {"event_id": "x", "reason": "total_cap", "public_section": "국내 M&A"}])
        self.draft.source_statuses["preflight"]["telegram_section_policy_excluded_count"] = 1
        source = json.loads(self.outputs["json"].read_text())
        source["source_statuses"] = self.draft.source_statuses
        self.outputs["json"].write_text(json.dumps(source))
        self.read.side_effect = self.response
        # The renderer cannot produce the extra card on its own.
        def merged(briefing, directory):
            if "x" in briefing.display_event_ids:
                briefing.delivered_event_facts["x"] = ["status:contract"]
            return self.render(briefing, directory)

        with patch.object(mr, "write_outputs", side_effect=merged):
            result = self.review.review(self.draft, self.outputs)
        self.assertEqual(self.outputs["telegram"].read_text(), "bc")
        self.assertEqual(result.source_statuses["morning_review"]["watch_unrestored"],
                         [{"id": 4, "code": "render_conflict"}])
        self.assertEqual(result.source_statuses["morning_review"]["restored"], [])

    def test_overseas_watch_requires_both_an_overseas_vacancy_and_local_clearance(self):
        self.draft.delivery_clusters = list("abcxyz")
        selection = self.draft.source_statuses["selection"]
        selection.update(total_limit=3, overseas_limit=1, excluded_events=[
            {"event_id": "x", "reason": "overseas_cap"},
            {"event_id": "y", "reason": "foreign_deal_materiality_unmet"},
            {"event_id": "z", "reason": "total_cap"},
        ])
        self.draft.quality_review = [{"event_id": "z"}]
        watch = [dict(id=i, event_id=v, restorable=True) for i, v in enumerate("yzx", 4)]
        with patch.object(mr, "history_event_id", side_effect=str), \
             patch.object(mr, "_overseas_selection_scope", side_effect=lambda c: c in "ax"):
            restored, skipped = mr._refill(self.draft, watch, {"a"})
            self.assertEqual(restored, [6])
            self.assertEqual(skipped, [{"id": 4, "code": "not_approved_overflow"},
                                       {"id": 5, "code": "quality_review"}])
            self.assertEqual(mr._refill(self.draft, watch[-1:], {"b"}),
                             ([], [{"id": 6, "code": "no_overseas_slot"}]))
            self.assertEqual(mr._refill(self.draft, watch[-1:], set()),
                             ([], [{"id": 6, "code": "no_total_slot"}]))
