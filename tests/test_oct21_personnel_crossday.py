from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history, history_event_id, material_event_facts, record_sent_events,
)
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat('2026-10-20T08:10:00+09:00')
CANONICAL = 'event:governance:문학동네:executive-departure:김소영'


class October21PersonnelCrossdayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.fixture = json.loads((ROOT / 'tests/fixtures/oct21_personnel_crossday.json').read_text(encoding='utf-8'))

    def article(self, title, index=0, snippet='푸른출판 대주주는 현재 지분 40% 매각을 추진 중이다.'):
        return classify_item(NewsItem(title, f'https://new-outlet.example/{index}', 'fixture', NOW, snippet), self.queries)

    def actual(self, day, as_of):
        raw = []
        for source in deepcopy(self.fixture['days'][day]):
            source['published_at'] = datetime.fromisoformat(source['published_at'])
            if as_of - timedelta(days=1) <= source['published_at'] <= as_of:
                raw.append(NewsItem(**source))
        merged, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(item, self.queries) for item in merged]
        relevant = [item for item in classified if is_relevant(item.item, item)]
        return run_daily_preflight(relevant)

    def deliver(self, items, ledger, as_of=NOW, clusters=None):
        clusters = clusters or cluster_items(items)
        deltas = {}
        display, statuses, facts = evaluate_event_history(items, ledger, as_of=as_of, clusters=clusters,
            receipt_dir=ledger.parent / 'no-receipts', fact_deltas=deltas)
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=display, event_facts=facts, as_of=as_of)
        selected = select_telegram_delivery_event_ids(clusters, display_event_ids=gate.public_event_ids,
            event_statuses=statuses, event_fact_deltas=deltas)
        briefing = Briefing(as_of, items, [], delivery_clusters=clusters, display_event_ids=selected,
            event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
        output = render_telegram(briefing)
        record_sent_events(briefing, ledger, recorded_at=as_of)
        return briefing, output

    def test_actual_next_day_new_outlet_is_unchanged_after_render_and_record(self):
        first = self.actual('day-01', NOW)
        clusters = [cluster for cluster in first.clusters if history_event_id(cluster) == CANONICAL]
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 5)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            briefing, output = self.deliver(clusters[0].items, ledger, clusters=clusters)
            self.assertEqual(briefing.display_event_ids, [CANONICAL], output)
            self.assertIn('김소영', output)
            next_day = self.actual('day-02', NOW + timedelta(days=1))
            current = [cluster for cluster in next_day.clusters if history_event_id(cluster) == CANONICAL]
            self.assertEqual(len(current), 1)
            self.assertTrue(any('2026102011100124767' in item.item.url for item in current[0].items))
            self.assertFalse({item.item.url for item in clusters[0].items}.intersection(item.item.url for item in current[0].items))
            display, statuses, _ = evaluate_event_history(current[0].items, ledger, clusters=current,
                as_of=NOW + timedelta(days=1), receipt_dir=Path(directory) / 'no-receipts')
            self.assertEqual(display, [])
            self.assertEqual(statuses[CANONICAL], 'unchanged')

    def test_different_named_company_or_executive_and_repeat_departure_stay_separate(self):
        first = self.article('푸른출판 박민수 대표 사임…대주주 지분 매각에 항의', 1)
        baseline = history_event_id(cluster_items([first])[0])
        self.assertEqual(baseline, 'event:governance:푸른출판:executive-departure:박민수')
        for index, title in enumerate((
            '푸른출판 김영수 대표 사임…대주주 지분 매각에 항의',
            '새봄출판 박민수 대표 사임…대주주 지분 매각에 항의',
            '푸른출판 박민수 대표 사임…재취임 후 다시 떠난다',
            '푸른출판 박민수 대표 사임…지난해 사임 당시의 기록',
        ), 2):
            # Distinct personnel are distinct keys. Explicit historical or
            # renewed episodes in the leading event must not share this key.
            if index >= 4:
                title = title.replace('사임…', '사임, ')
            with self.subTest(title=title):
                other = self.article(title, index)
                self.assertNotEqual(history_event_id(cluster_items([other])[0]), baseline)

    def test_named_current_completion_and_withdrawal_remain_material_and_repeat_once(self):
        initial = self.article('푸른출판 박민수 대표 이달 말 사임…대주주 지분 매각에 항의', 1)
        event_id = history_event_id(cluster_items([initial])[0])
        for index, (word, fact) in enumerate((
            ('사임 완료', 'status:executive-departure-completed'),
            ('퇴임 완료', 'status:executive-departure-completed'),
            ('사임 철회', 'status:executive-departure-withdrawn'),
        ), 2):
            with self.subTest(word=word), tempfile.TemporaryDirectory() as directory:
                ledger = Path(directory) / 'events.json'
                self.deliver([initial], ledger)
                current = self.article(f'푸른출판 박민수 대표 {word}…대주주 지분 매각에 항의', index)
                current.item.published_at = NOW + timedelta(days=1)
                self.assertEqual(history_event_id(cluster_items([current])[0]), event_id)
                display, statuses, facts = evaluate_event_history([current], ledger, as_of=NOW + timedelta(days=1))
                self.assertEqual(display, [event_id])
                self.assertEqual(statuses[event_id], 'updated')
                self.assertIn(fact, facts[event_id])
                briefing, _ = self.deliver([current], ledger, NOW + timedelta(days=1))
                self.assertIn(fact, briefing.delivered_event_facts[event_id])
                current.item.url += '/another-outlet'
                again, repeat, _ = evaluate_event_history([current], ledger, as_of=NOW + timedelta(days=2))
                self.assertEqual(again, [])
                self.assertEqual(repeat[event_id], 'unchanged')

    def test_hypothetical_completion_and_hidden_body_outcome_are_not_new_facts(self):
        for title, snippet in (
            ('푸른출판 박민수 대표 사임 완료 예정…대주주 지분 매각에 항의', ''),
            ('푸른출판 박민수 대표 사임 철회 사실무근…대주주 지분 매각에 항의', ''),
            ('푸른출판 박민수 대표 사임 철회 보도 부인…대주주 지분 매각에 항의', ''),
            ('푸른출판 박민수 대표 사임 철회하지 않았다…대주주 지분 매각에 항의', ''),
            ('푸른출판 박민수 대표 사임 완료가 아니다…대주주 지분 매각에 항의', ''),
            ('푸른출판 박민수 대표 사임…대주주 지분 매각에 항의', '다른 회사 김영수 대표는 사임 완료했다.'),
            ('푸른출판 박민수 대표 사임…대주주 지분 매각에 항의', '박 대표는 지난해 다른 회사 대표직에서 사임 철회했다.'),
        ):
            with self.subTest(title=title, snippet=snippet):
                item = self.article(title, snippet=snippet)
                self.assertFalse(any(fact.startswith('status:executive-departure-') for fact in material_event_facts([item])))

    def test_latest_explicit_departure_outcome_wins_by_publication_time(self):
        completed = self.article('푸른출판 박민수 대표 사임 완료…대주주 지분 매각에 항의', 1)
        withdrawn = self.article('푸른출판 박민수 대표 사임 철회…대주주 지분 매각에 항의', 2)
        for newer, older, state in ((withdrawn, completed, 'withdrawn'), (completed, withdrawn, 'completed')):
            newer.item.published_at = NOW + timedelta(hours=1)
            older.item.published_at = NOW
            for items in ([newer, older], [older, newer]):
                with self.subTest(state=state, titles=[item.item.title for item in items]):
                    facts = material_event_facts(items)
                    self.assertEqual({fact for fact in facts if fact.startswith('status:executive-departure-')},
                                     {'status:executive-departure-' + state})
                    with tempfile.TemporaryDirectory() as directory:
                        ledger = Path(directory) / 'events.json'
                        briefing, output = self.deliver(items, ledger, NOW + timedelta(hours=2))
                        self.assertTrue(briefing.delivered_event_facts, output)
                        repeated = deepcopy(newer)
                        repeated.item.url += '/next-day'
                        display, statuses, _ = evaluate_event_history([repeated], ledger,
                            as_of=NOW + timedelta(days=1), receipt_dir=Path(directory) / 'no-receipts')
                        self.assertEqual(display, [])
                        self.assertEqual(set(statuses.values()), {'unchanged'})

    def test_actual_legacy_article_id_is_matched_only_with_verified_delivery_receipt(self):
        item = self.article('문학동네 김소영 대표 이달 말 사임…지분 매각 연관 추측', snippet='문학동네 대주주는 지분 매각을 추진 중이다.')
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            ledger.write_text(json.dumps({'version': 1, 'events': self.fixture['prior_events']}, ensure_ascii=False), encoding='utf-8')
            before = ledger.read_bytes()
            display, statuses, _ = evaluate_event_history([item], ledger, as_of=NOW + timedelta(days=2),
                receipt_dir=ROOT / '.delivery-receipts')
            self.assertEqual(display, [])
            self.assertEqual(statuses[CANONICAL], 'unchanged')
            self.assertEqual(before, ledger.read_bytes())
            without_receipt, _, _ = evaluate_event_history([item], ledger, as_of=NOW + timedelta(days=2),
                receipt_dir=Path(directory) / 'no-receipts')
            self.assertEqual(without_receipt, [CANONICAL])
            separate = self.article('문학동네 김소영 대표 사임, 재취임 후 다시 떠난다…대주주 매각', 8)
            separate_display, _, _ = evaluate_event_history([separate], ledger, as_of=NOW + timedelta(days=2),
                receipt_dir=ROOT / '.delivery-receipts')
            self.assertTrue(separate_display)


if __name__ == '__main__':
    unittest.main()
