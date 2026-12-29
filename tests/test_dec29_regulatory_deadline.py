"""An authority's dated review outlook is an update, not an approval."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    LEDGER_VERSION, evaluate_event_history, history_event_id, material_event_facts, regulatory_deadline,
)
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.target_market import prepare_target_markets
from newsclipper.renderers import (
    _cluster_transaction_parties,
    _telegram_cluster_lines, _telegram_delivered_facts, select_telegram_delivery_event_ids,
)

DAY = datetime.fromisoformat("2026-12-28T17:00:00+09:00")
TITLE = '주병기 공정위원장 "네이버·두나무 기업결합 30일 이전 결론"'
REVIEW = "status:regulatory-review"
DEADLINE = "condition:regulatory-decision-by:2026-12-30"


def cluster(*titles, when=DAY):
    rows = [classify_item(NewsItem(title, f"https://news.example/{when.day}/{i}", "뉴스", when, ""),
                          load_queries()) for i, title in enumerate(titles)]
    return IssueCluster("alias:네이버두나무|regulatory", rows[0], rows)


class DeadlineTest(TestCase):
    def test_first_announcement_then_reworded_repeat(self):
        first = cluster('유진투자증권 "네이버·두나무 합병 지연.. 불확실성 확대"',
                        "공정위 승인받아도 끝이 아니다, 네이버파이낸셜·두나무 기업결합 가로...",
                        "공정위가 승인해도…네이버·두나무 결합 무산될 수 있는 이유", TITLE)
        key = history_event_id(first)
        self.assertEqual(_cluster_transaction_parties(first), ["네이버", "두나무"])
        text = "\n".join(_telegram_cluster_lines(first, 1, True))
        self.assertIn(TITLE, text)
        facts = _telegram_delivered_facts(first)
        self.assertIn(DEADLINE, facts)
        self.assertIn(REVIEW, material_event_facts(first))
        self.assertFalse({"status:regulatory-approved", "status:failed"} & material_event_facts(first))
        next_day = cluster('공정위 “네이버·두나무 합병 30일까지 발표”', when=DAY + timedelta(days=1))
        self.assertEqual(key, history_event_id(next_day))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ledger.json'
            for batch, previous, expected in [(first, {REVIEW}, [key]), (next_day, facts | {REVIEW}, [])]:
                path.write_text(json.dumps({"version": LEDGER_VERSION, "events": {
                    key: {"facts": sorted(previous), "last_sent": DAY.isoformat()}}}))
                delta = {}
                allowed, statuses, _ = evaluate_event_history(
                    batch.items, path, as_of=DAY + timedelta(days=1), clusters=[batch], fact_deltas=delta)
                self.assertEqual(select_telegram_delivery_event_ids(
                    [batch], display_event_ids=allowed, event_statuses=statuses, event_fact_deltas=delta), expected)

    def test_market_requires_both_verified_legal_entities(self):
        full = TITLE.replace("네이버", "네이버파이낸셜")
        known, unknown = cluster(full), cluster(full.replace("두나무", "다른회사"))
        prepare_target_markets([known, unknown], (DAY + timedelta(days=1)).date())
        located = known.representative.item.metadata["_publication_target_market"]
        self.assertEqual(located["market"], "domestic")
        self.assertEqual({x["target"] for x in located["evidence"]},
                         {"두나무 주식회사", "네이버파이낸셜 주식회사"})
        self.assertEqual(unknown.representative.item.metadata["_publication_target_market"]["market"], "unknown")

    def test_unconfirmed_conflicting_or_superseded_dates(self):
        for titles in [(TITLE.replace('공정위원장', '증권사'),), (TITLE.replace('30일', '27일'),),
                       (TITLE.replace('결론', '결론 전망'),), (TITLE, TITLE.replace('30일', '31일')),
                       (TITLE, '공정위, 네이버·두나무 기업결합 승인')]:
            with self.subTest(titles=titles):
                self.assertIsNone(regulatory_deadline(cluster(*titles).items))
