import unittest
from datetime import datetime

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _stable_material_value_digest, bind_merger_completions, history_event_id, material_event_facts,
)
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import filter_telegram_delivery_clusters


DAY = datetime.fromisoformat("2026-11-18T08:12:00+09:00")
EVENT = "event:deal:바이오인프라|유앤인프라|merger"


def report():
    return NewsItem(
        "바이오인프라 - 합병등종료보고서(합병)",
        "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261117000172",
        "OpenDART", DAY, "합병등종료보고서(합병)", "dart",
        {"corp_code": "01110058", "receipt_no": "20261117000172", "dart_detail_status": "ok",
         "dart_report_family": "합병등종료보고서합병", "transaction_type": "merger",
         "transaction_parties": ["바이오인프라"],
         "transaction_material_fields": {"effective_date": "2026년 11월 17일", "parties": ["바이오인프라"]}},
    )


class MergerCompletionTests(unittest.TestCase):
    def setUp(self):
        digest = _stable_material_value_digest("2026-11-17", field_label="effective-date")
        self.decision = {
            "last_sent": "2026-09-09T08:11:33+09:00",
            "facts": ["filing:merger-decision", "party:바이오인프라", "party:유앤인프라"],
            "observed_facts": ["deal-field:effective-date:" + digest],
            "observed_family_keys": ["dart:family:01110058:주요사항보고서회사합병결정"],
        }

    def test_recovered_completion_is_eligible_under_the_original_pair(self):
        item = report()
        bind_merger_completions([item], {EVENT: self.decision}, DAY)
        clusters = run_daily_preflight([classify_item(item, load_queries())]).clusters
        cluster, = filter_telegram_delivery_clusters(clusters)
        self.assertEqual(item.metadata["merger_decision_event_id"], EVENT)
        self.assertEqual(history_event_id(cluster), EVENT)
        self.assertIn("status:completed", material_event_facts(cluster))

    def test_require_one_delivered_decision_and_one_unambiguous_date(self):
        other = "event:deal:다른회사|바이오인프라|merger"
        for events in (
            {EVENT: dict(self.decision, last_sent=None)},
            {EVENT: dict(self.decision, observed_family_keys=["dart:family:02220058:회사합병결정"])},
            {EVENT: dict(self.decision, observed_facts=["deal-field:effective-date:other"])},
            {EVENT: dict(self.decision, observed_facts=self.decision["observed_facts"] + ["deal-field:effective-date:other"])},
            {EVENT: self.decision, other: dict(self.decision, facts=["filing:merger-decision", "party:바이오인프라", "party:다른회사"])},
        ):
            with self.subTest(events=events):
                item = report()
                bind_merger_completions([item], events, DAY)
                self.assertEqual(item.metadata["transaction_parties"], ["바이오인프라"])

    def test_never_overwrite_a_named_party_or_guess_between_reports(self):
        named = report()
        named.metadata["transaction_parties"].append("다른회사")
        bind_merger_completions([named], {EVENT: self.decision}, DAY)
        self.assertEqual(named.metadata["transaction_parties"], ["바이오인프라", "다른회사"])
        unnamed = report()
        bind_merger_completions([unnamed, named], {EVENT: self.decision}, DAY)
        self.assertEqual(unnamed.metadata["transaction_parties"], ["바이오인프라"])
