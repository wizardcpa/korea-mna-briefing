"""Compatibility with the two historical Telegram receipts and later developments."""
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, record_sent_events
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import _cluster_transaction_parties, _telegram_cluster_lines, _telegram_cluster_related_companies, render_telegram


DISCLOSURE = "“손정의, 하이닉스 1조달러에 인수 검토”… SK측 “아는바 없다”"
ANALYSIS = "손정의, 한때 SK하이닉스 인수 타진…SK그룹 경영권 방어 시험대"
DONGA = "https://www.donga.com/news/Economy/article/all/20261122/135068848/2"
ESG = "https://www.esgeconomy.com/news/articleView.html?idxno=17510"
RECEIPTS = Path(__file__).resolve().parents[1] / ".delivery-receipts"


class InquiryHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.receipts = self.root / "receipts"
        self.ledger = self.root / "events.json"
        self.as_of = datetime.fromisoformat("2026-11-25T08:11:00+09:00")

    def seed_actual_delivery(self, *, include_analysis=False):
        # Only the fields used for receipt validation and the primary URL hash
        # are needed from these two original (pre-correction) ledger entries.
        snapshots = [
            ("2026-11-23/45081777002.json", "event:ownership-transfer:하이닉스",
             "2026-11-23T08:16:28.497955+09:00", DONGA, []),
        ]
        if include_analysis:
            snapshots.append(("2026-11-24/45286437259.json", "event:deal:sk그룹|sk하이닉스|acquisition",
                              "2026-11-24T08:16:20.587564+09:00", ESG, ["status:observed"]))
        events = {}
        for path, old_id, sent_at, url, facts in snapshots:
            destination = self.receipts / path
            destination.parent.mkdir(parents=True)
            shutil.copyfile(RECEIPTS / path, destination)
            events[old_id] = {
                "first_seen": sent_at, "last_seen": sent_at, "last_sent": sent_at,
                "facts": facts, "facts_schema_version": 4, "observed_url_hashes": [event_url_hash(url)],
            }
        self.ledger.write_text(json.dumps({"version": 1, "events": events}), encoding="utf-8")

    def article(self, title, snippet="", url="https://another-source.example/followup"):
        return classify_item(NewsItem(title, url, "another-source.example",
                             self.as_of - timedelta(hours=1), snippet, "news_search"), self.queries)

    def evaluate(self, item):
        return evaluate_event_history([item], self.ledger, as_of=self.as_of, receipt_dir=self.receipts)

    def test_disclosed_once_without_interpreting_the_valuation_as_a_price(self):
        item = self.article(DISCLOSURE)
        ids, statuses, facts = self.evaluate(item)
        self.assertEqual(len(ids), 1)
        self.assertEqual(statuses[ids[0]], "new")
        self.assertEqual(facts[ids[0]], ["status:acquisition-inquiry"])
        self.assertIn("인수 가능성 타진", "\n".join(_telegram_cluster_lines(cluster_items([item])[0], 1, True)))

        self.seed_actual_delivery()
        repeat = self.article("손정의, 한때 SK하이닉스 인수 타진")
        self.assertEqual(self.evaluate(repeat)[:2], ([], {ids[0]: "unchanged"}))

    def test_commentary_cites_the_sent_inquiry_and_is_deduplicated_separately(self):
        self.seed_actual_delivery()
        commentary = self.article(ANALYSIS)
        ids, statuses, facts = self.evaluate(commentary)
        self.assertEqual(len(ids), 1)
        self.assertEqual(statuses[ids[0]], "new")
        self.assertEqual(facts[ids[0]], ["status:observed"])
        self.assertIn("inquiry-analysis", ids[0])
        rendered = "\n".join(_telegram_cluster_lines(cluster_items([commentary])[0], 1, True))
        self.assertIn(DONGA, rendered)
        # The earlier report is named by its briefing date and headline.
        self.assertIn("11/23 브리핑: ", rendered)
        self.assertIn("하이닉스 1조달러에 인수 검토", rendered)
        self.assertNotIn("거래 확정", rendered)

    def test_legacy_misclassified_analysis_receipt_suppresses_same_angle_at_new_url(self):
        self.seed_actual_delivery(include_analysis=True)
        self.assertEqual(set(self.evaluate(self.article(ANALYSIS))[1].values()), {"unchanged"})

    def test_corrected_first_day_render_and_ledger_link_next_days_commentary(self):
        self.as_of = datetime.fromisoformat("2026-11-23T08:11:00+09:00")
        first = self.article('"소프트뱅크 손정의, SK하이닉스 1조달러 인수 검토했다 중단"',
                             "손정의 소프트뱅크 회장에 관한 보도다. 손 회장이 SK하이닉스 인수에 관심을 보인 배경을 짚었다.",
                             url="https://newsis.com/first")
        ids, statuses, facts = self.evaluate(first)
        clusters = cluster_items([first])
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=ids, event_facts=facts, as_of=self.as_of)
        self.assertEqual(gate.public_event_ids, ids)
        self.assertEqual(len(ids), 1)
        briefing = Briefing(self.as_of, [first], [], delivery_clusters=clusters, display_event_ids=ids,
                            event_statuses=statuses, event_facts=facts)
        message = render_telegram(briefing)
        self.assertIn("인수 가능성 타진", message)
        record_sent_events(briefing, self.ledger, recorded_at=self.as_of)
        sent = self.receipts / "2026-11-23" / "simulation.json"
        sent.parent.mkdir(parents=True)
        sent.write_text(json.dumps({"status": "delivered", "channel": "telegram", "sent_at": self.as_of.isoformat(),
            "delivery": {"messages": [{"text": message, "sha256": hashlib.sha256(message.encode()).hexdigest()}]}}),
            encoding="utf-8")
        self.as_of += timedelta(days=1)
        repeat = self.article("손정의, 한때 SK하이닉스 인수 타진")
        self.assertEqual(self.evaluate(repeat)[:2], ([], {ids[0]: "unchanged"}))
        analysis = self.article(ANALYSIS)
        selected, _, facts = self.evaluate(analysis)
        self.assertEqual(len(selected), 1)
        clusters = cluster_items([analysis])
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=selected, event_facts=facts, as_of=self.as_of)
        self.assertEqual(gate.public_event_ids, selected)
        self.assertEqual(gate.field_reviews, [])
        self.assertIn(first.item.url, "\n".join(_telegram_cluster_lines(clusters[0], 1, True)))

    def test_new_actor_and_actual_signing_after_an_inquiry_remain_publishable(self):
        self.seed_actual_delivery(include_analysis=True)
        other = self.article("누리금융, 한때 SK하이닉스 인수 타진")
        self.assertEqual(set(self.evaluate(other)[1].values()), {"new"})
        contract = self.article("손정의, SK하이닉스 인수 본계약 체결",
                                "양사는 오늘 SK하이닉스 인수 본계약을 체결했다고 밝혔다.")
        display, statuses, facts = self.evaluate(contract)
        self.assertEqual(len(display), 1)
        self.assertEqual(statuses[display[0]], "updated")
        self.assertIn("status:contract", facts[display[0]])

    def test_opposite_inquiry_does_not_share_history(self):
        first = self.article("누리금융, 한때 다온기술 인수 타진")
        reverse = self.article("다온기술, 한때 누리금융 인수 타진")
        self.assertNotEqual(self.evaluate(first)[0], self.evaluate(reverse)[0])

    def test_verified_person_survives_publication_gate_without_incidental_parties(self):
        article = self.article(DISCLOSURE, "손정의 소프트뱅크 회장이 금융기관들과 인수 자금을 논의했다.")
        article.item.metadata["companies"] = ["손정", "회장이", "금융기관들과", "ARM"]
        cluster, = cluster_items([article])
        selected, _, facts = self.evaluate(article)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=selected, event_facts=facts, as_of=self.as_of)
        self.assertEqual(result.public_event_ids, selected)
        self.assertEqual(result.field_reviews, [])
        self.assertEqual(_cluster_transaction_parties(cluster), ["손정의", "SK하이닉스"])
        self.assertEqual(_telegram_cluster_related_companies(cluster), [])
