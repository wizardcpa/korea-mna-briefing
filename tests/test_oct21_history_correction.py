"""Receipt-backed succession repair, exercised only against temporary ledgers."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import governance_succession_evidence
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.repair_event_ledger import apply_correction_plan


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / 'config/ledger-corrections/2026-10-21-succession-identity.json'
AS_OF = datetime.fromisoformat('2026-10-22T08:10:00+09:00')
OWNER = 'event:article:5298305b7bd230f0b5810555'
REMOVED = 'event:article:84776d8bb154cad8f31f2190'
CANONICAL = 'event:governance:세라젬:succession:이환성|이경수'


class October21HistoryCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads(PLAN.read_text(encoding='utf8'))
        cls.queries = load_queries()
        fixture = json.loads((ROOT / 'tests/fixtures/oct21_identity_observations.json').read_text(encoding='utf8'))
        cls.cards = {card['event_id']: card for card in fixture['actual_cards']}
        # Use the actual primary source of each delivered group. The second
        # report is anonymous; its actors must come from the first source.
        selected = {url for event_id in (OWNER, REMOVED)
                    for url in cls.cards[event_id]['urls']
                    if 'WU5OP6U7KJERPHLU524INN7MNU' in url or '264140' in url}
        observations = []
        for source in fixture['observations']:
            if source['url'] not in selected:
                continue
            row = deepcopy(source)
            row['published_at'] = datetime.fromisoformat(row['published_at']) if row.get('published_at') else None
            observations.append(NewsItem(**row))
        cls.sources, _ = _coalesce_recent_canonical_items(observations)
        for item in cls.sources:
            item.title = fixture['restored_titles'].get(item.url, item.title)
        assert len(cls.sources) == 2

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = self.root / 'events.json'
        self.payload = {'version': 1, 'updated_at': '2026-10-21T08:28:46.222188+09:00', 'events': {
            change['event_id']: deepcopy(change['before'])
            for change in self.plan['changes'] if change['before'] is not None
        }}
        self.payload['events']['unrelated'] = deepcopy(self.payload['events'][OWNER])
        self.write_payload()
        for source in self.plan['evidence']:
            destination = self.root / source['path']
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / source['path'], destination)

    def write_payload(self):
        self.ledger.write_text(json.dumps(self.payload, ensure_ascii=False), encoding='utf8')

    def apply_plan(self, apply=True):
        return apply_correction_plan(self.ledger, PLAN, evidence_root=self.root, apply=apply)

    def evaluate(self, item):
        classified = classify_item(item, self.queries)
        event_id = history_event_id(cluster_items([classified])[0])
        display, statuses, _ = evaluate_event_history(
            [classified], self.ledger, as_of=AS_OF, receipt_dir=self.root / 'no-runtime-receipts',
        )
        return event_id, display, statuses

    def test_actual_receipt_and_sources_bind_both_groups_without_inventing_delivery(self):
        receipt = json.loads((self.root / '.delivery-receipts/2026-10-21/39512099510.json').read_text(encoding='utf8'))
        for source in self.plan['evidence']:
            self.assertEqual(hashlib.sha256((self.root / source['path']).read_bytes()).hexdigest(), source['sha256'])
        for event_id in (OWNER, REMOVED):
            self.assertIn(event_id, receipt['briefing']['event_ids'])
            self.assertEqual(self.payload['events'][event_id]['facts'], receipt['briefing']['delivered_event_facts'][event_id])
        roles = [governance_succession_evidence(source.title, source.raw_snippet) for source in self.sources]
        self.assertEqual({row['company'] for row in roles}, {'세라젬'})
        self.assertEqual({(row['donor'], row['recipient']) for row in roles
                          if row['donor'] and row['recipient']}, {('이환성', '이경수')})
        current = [classify_item(deepcopy(item), self.queries) for item in self.sources]
        clusters = cluster_items(current)
        self.assertEqual([history_event_id(cluster) for cluster in clusters], [CANONICAL])

        before_bytes = self.ledger.read_bytes()
        self.assertFalse(self.apply_plan(False)['applied'])
        self.assertEqual(self.ledger.read_bytes(), before_bytes)
        self.assertTrue(self.apply_plan()['applied'])
        result = json.loads(self.ledger.read_text(encoding='utf8'))
        self.assertEqual(result['updated_at'], self.payload['updated_at'])
        self.assertEqual(result['events']['unrelated'], self.payload['events']['unrelated'])
        self.assertNotIn(REMOVED, result['events'])
        owner = result['events'][OWNER]
        self.assertTrue({REMOVED, CANONICAL}.issubset(owner['reviewed_history_aliases']))
        for field in ('first_seen', 'last_seen', 'last_sent', 'last_sent_status', 'delivery_disposition'):
            self.assertEqual(owner[field], self.payload['events'][OWNER][field])
        self.assertEqual(set(owner['facts']), set().union(*(self.payload['events'][key]['facts'] for key in (OWNER, REMOVED))))
        for field in ('observed_url_hashes', 'observed_fingerprints'):
            self.assertEqual(set(owner[field]), set().union(*(self.payload['events'][key][field] for key in (OWNER, REMOVED))))
        after_bytes = self.ledger.read_bytes()
        self.assertTrue(self.apply_plan()['already_applied'])
        self.assertEqual(self.ledger.read_bytes(), after_bytes)

    def test_actual_same_succession_on_new_urls_is_unchanged(self):
        self.apply_plan()
        before = self.ledger.read_bytes()
        repeated = []
        for index, source in enumerate(self.sources):
            item = deepcopy(source)
            item.url, item.source, item.published_at = f'https://new-outlet.example/succession/{index}', 'new-outlet', AS_OF
            item.metadata = {}
            repeated.append(classify_item(item, self.queries))
        named = next(item for item in repeated
                     if governance_succession_evidence(item.item.title, item.item.raw_snippet)['donor'])
        # The anonymous report acquires actors only from the unique companion
        # source, not from guessing a person from the company name alone.
        for items in ([deepcopy(named)], repeated):
            clusters = cluster_items(items)
            self.assertEqual([history_event_id(cluster) for cluster in clusters], [CANONICAL])
            display, statuses, _ = evaluate_event_history(
                items, self.ledger, as_of=AS_OF, clusters=clusters,
                receipt_dir=self.root / 'no-runtime-receipts',
            )
            self.assertEqual(statuses[CANONICAL], 'unchanged')
            self.assertEqual(display, [])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_different_donor_or_recipient_is_a_new_event(self):
        self.apply_plan()
        for donor, recipient in (('이환성', '박민수'), ('김도윤', '이경수')):
            with self.subTest(donor=donor, recipient=recipient):
                item = NewsItem(
                    f'세라젬 {donor} 회장, {recipient} 대표 양자 입양 후 지분 승계',
                    f'https://new-outlet.example/succession/{donor}/{recipient}', 'new-outlet', AS_OF,
                    f'세라젬은 창업주 {donor} 회장이 {recipient} 대표를 양자로 입양하고 주식 10%를 증여했다고 밝혔다.',
                    'naver_news',
                )
                event_id, display, statuses = self.evaluate(item)
                self.assertNotEqual(event_id, CANONICAL)
                self.assertEqual(statuses[event_id], 'new')
                self.assertIn(event_id, display)

    def test_explicit_non_control_condition_in_governance_is_still_material(self):
        self.apply_plan()
        source = next(item for item in self.sources
                      if governance_succession_evidence(item.title, item.raw_snippet).get('donor'))
        current = deepcopy(source)
        current.url = 'https://new-outlet.example/succession/explicit-condition'
        current.source, current.published_at, current.metadata = 'new-outlet', AS_OF, {}
        current.raw_snippet += ' 이번 지분 증여로 경영권 변동은 없다.'
        classified = classify_item(current, self.queries)
        self.assertEqual(classified.event_type, 'governance')
        facts = material_event_facts([classified])
        self.assertIn('condition:non-control', facts)
        self.assertIn('control:non_control', facts)
        deltas = {}
        display, statuses, _ = evaluate_event_history(
            [classified], self.ledger, as_of=AS_OF, fact_deltas=deltas,
            receipt_dir=self.root / 'no-runtime-receipts',
        )
        self.assertEqual(statuses[CANONICAL], 'updated')
        self.assertIn(CANONICAL, display)
        self.assertIn('condition:non-control', deltas[CANONICAL])

    def test_changed_expected_before_aborts_without_partial_repair(self):
        self.payload['events'][REMOVED]['facts'].append('status:contract')
        self.write_payload()
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, 'changed since review'):
            self.apply_plan()
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_changed_source_checksum_aborts_without_repair(self):
        source = self.root / self.plan['evidence'][0]['path']
        source.write_bytes(source.read_bytes() + b'\n')
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.apply_plan()
        self.assertEqual(self.ledger.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
