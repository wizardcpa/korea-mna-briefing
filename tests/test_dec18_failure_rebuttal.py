"""A correction to a reported failure is distinct from rejecting a sale."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, material_event_facts, record_sent_events
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.transaction_evidence import is_deal_failure_rebuttal

NOW = datetime.fromisoformat("2026-12-18T08:13:00+09:00")
EVENT = "event:alias:롯데카드매각|acquisition"
CLAIM = 'MBK "롯데카드 매각 불발 아냐···복수 후보와 논의 중"'
CORRECTION = "status:failure-rebutted"


def classify(title, suffix, when=NOW):
    return classify_item(NewsItem(title, f"https://example.org/{suffix}", "example", when,
                                  raw_snippet=title, origin="naver_news"), load_queries())


def simulate(rows, path, when):
    clusters = cluster_items(rows)
    delta = {}
    ids, status, facts = evaluate_event_history(
        rows, path, as_of=when, fact_deltas=delta, clusters=clusters,
        receipt_dir=path.parent / "receipts",
    )
    briefing = Briefing(generated_at=when, items=rows, top_items=[], display_event_ids=ids,
                        event_statuses=status, event_facts=facts, event_fact_deltas=delta,
                        delivery_clusters=clusters)
    text = render_telegram(briefing)
    record_sent_events(briefing, path, recorded_at=when)
    return briefing, text


class FailureRebuttalTests(TestCase):
    def test_correction_is_material_after_failure_and_does_not_repeat(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            before = NOW - timedelta(days=2)
            failed = classify("롯데카드 재매각 또 불발…높은 몸값에 엑시트 7년째 난항", 1, before)
            first, _ = simulate([failed], path, before)
            self.assertIn("status:failed", first.delivered_event_facts[EVENT])
            denial = classify(CLAIM, 2)
            alternate = classify('MBK파트너스, "롯데카드 매각 불발 보도는 사실무근" 반박', 3)
            self.assertEqual(denial.deal_status, "process")
            mixed = cluster_items([failed, denial])
            self.assertEqual(len(mixed), 1)
            self.assertEqual(mixed[0].representative.item.title, CLAIM)
            self.assertNotIn("status:failed", material_event_facts(mixed[0]))
            corrected, text = simulate([denial, alternate], path, NOW)
            self.assertEqual(corrected.display_event_ids, [EVENT])
            self.assertEqual(corrected.event_statuses[EVENT], "updated")
            self.assertIn(CORRECTION, corrected.event_fact_deltas[EVENT])
            self.assertIn(CORRECTION, corrected.delivered_event_facts[EVENT])
            self.assertNotIn("status:failed", corrected.event_facts[EVENT])
            self.assertNotIn("무산·철회", text)
            tomorrow = NOW + timedelta(days=1)
            again, _ = simulate([classify("MBK, 롯데카드 매각 무산설 정면 반박", 4, tomorrow)], path, tomorrow)
            self.assertEqual(again.display_event_ids, [])
            recap, _ = simulate([failed], path, tomorrow)
            self.assertEqual(recap.display_event_ids, [])
            outcome = classify("롯데카드 매각 최종 무산 확정", 5, tomorrow)
            final, _ = simulate([outcome], path, tomorrow)
            self.assertIn("status:failed", final.delivered_event_facts[EVENT])
            duplicate, _ = simulate([outcome], path, tomorrow + timedelta(days=1))
            self.assertEqual(duplicate.display_event_ids, [])

    def test_observed_but_hidden_correction_is_not_a_delivered_fact(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            row = classify(CLAIM, 2)
            simulate([row], path, NOW)
            ledger = json.loads(path.read_text())
            # Reproduce the pre-fix state. The original headline fingerprint
            # was recorded by a successful run, but the card was suppressed.
            ledger["events"][EVENT].update(facts=["status:failed"], observed_facts=["status:failed"])
            path.write_text(json.dumps(ledger))
            result, _ = simulate([row], path, NOW + timedelta(minutes=5))
            self.assertIn(CORRECTION, result.delivered_event_facts[EVENT])

    def test_rebuttal_requires_explicit_link_to_failed_transaction(self):
        for title in ("한빛그룹, 새봄 인수 무산 보도 부인", "미래운용, 매각 협상 결렬설에 정면 반박"):
            with self.subTest(title=title):
                self.assertIn(CORRECTION, material_event_facts([classify(title, 1)]))
        for title in ("한빛그룹, 새봄 매각설은 사실무근", "한빛그룹 매각 불발…주가조작설은 부인",
                      "새봄 매각 무산설 부인했지만 결국 계약 해지", "한빛그룹 매각 불발 아니다?",
                      "한빛그룹, 매각 무산설 부인하지 않아",
                      "노조, 한빛그룹 매각 철회 요구", "한빛그룹 매각 무산 위기"):
            with self.subTest(title=title):
                self.assertFalse(is_deal_failure_rebuttal(title))
                self.assertNotIn(CORRECTION, material_event_facts([classify(title, 1)]))
