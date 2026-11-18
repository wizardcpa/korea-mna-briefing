"""Saved live article-body geography can be reproduced without a network read."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline
from scripts.replay_saved_collection import archived_geography_evidence, replay, restore_archived_geographies


AS_OF = datetime.fromisoformat('2026-10-13T08:10:00+09:00')
URL = 'https://news.example.com/2026/deal/31'
TITLE = '가람캐피털, 누리정밀 인수 계약 체결'
BODY = '<article><p>서울에 본사를 둔 누리정밀은 정밀부품 제조기업이다.</p></article>'


class SnapshotClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return AS_OF.astimezone(tz)


class ArchivedGeographyReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self):
        return NewsItem(TITLE, URL, 'news.example.com', AS_OF - timedelta(hours=1),
            '가람캐피털은 누리정밀의 경영권 인수 계약을 체결했다.', 'naver_news')

    def classified(self):
        item = classify_item(self.article(), self.queries)
        self.assertEqual(item.geography, 'unknown')
        return item

    def saved(self):
        item = self.classified()
        with patch('newsclipper.geography_evidence._fetch_article', return_value=(BODY, URL)):
            enrich_unknown_geographies([item], as_of=AS_OF, allow_network=True)
        self.assertEqual(validated_geography_parties(item.item)[0]['verification_method'], 'article_body')
        # UTC clocks intentionally fall on the previous date; evidence uses KST.
        clock = '2026-10-12T23:10:00+00:00'
        collection = {'collection_started_at': clock}
        briefing = {'generated_at': clock, 'collection_cutoff_at': clock}
        audit = {**collection, **briefing, 'items': [{
            'url': URL, 'title': TITLE,
            'geography_evidence': deepcopy(item.item.metadata['geography_evidence']),
            'geography': 'foreign', 'transaction_party_roles': {'buyer': ['거짓회사']},
        }]}
        return audit, collection, briefing

    def restore(self, audit, collection, briefing, *, item=None):
        evidence, review = archived_geography_evidence(audit, collection, briefing)
        current = item or self.classified()
        before = deepcopy(current.item.metadata.get('transaction_party_roles'))
        stats = restore_archived_geographies([current], evidence, as_of=AS_OF,
            evidence_path='collection_audit.json', evidence_sha256='verified-audit-digest')
        self.assertEqual(current.item.metadata.get('transaction_party_roles'), before)
        return current, review, stats

    def test_saved_body_evidence_validates_against_current_parties_not_saved_answers(self):
        saved = self.saved()
        before = deepcopy(saved)
        current, review, stats = self.restore(*saved)
        self.assertEqual(saved, before)
        self.assertEqual(review['accepted_records'], 1)
        self.assertEqual(stats['archived_applied_records'], 1)
        self.assertEqual(classify_item(current.item, self.queries).geography, 'korea_related')
        self.assertEqual(current.item.metadata['replay_geography_evidence']['sha256'], 'verified-audit-digest')

    def test_all_three_archive_clocks_must_match(self):
        for field in ('collection_started_at', 'collection_cutoff_at', 'generated_at'):
            with self.subTest(field=field):
                audit, collection, briefing = self.saved()
                audit[field] = '2026-10-12T23:11:00+00:00'
                with self.assertRaises(ValueError):
                    archived_geography_evidence(audit, collection, briefing)

    def test_archived_legal_address_can_check_a_preliminary_country_hint_offline(self):
        audit, collection, briefing = self.saved()
        current = self.classified()
        current.geography = "outbound"
        current.item.raw_snippet += " 누리정밀(Nuri Precision Ltd.)"
        party = audit["items"][0]["geography_evidence"]["parties"][0]
        lei = "5493001KJTIIGC8Y1R12"
        party.update(verification_method="official_registry_api", registry="gleif", registry_id=lei,
                     canonical_name="Nuri Precision Ltd.", country="LU", registered_address="Example Street",
                     registry_status="ISSUED", entity_status="ACTIVE", address_country="LU",
                     source_url=f"https://api.gleif.org/api/v1/lei-records/{lei}",
                     evidence_text=f"Nuri Precision Ltd. | {lei} | Example Street | LU")
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected network")):
            _, _, stats = self.restore(audit, collection, briefing, item=current)
        self.assertEqual(stats["archived_applied_items"], 1)
        self.assertEqual(validated_geography_parties(current.item)[0]["country"], "LU")

    def test_date_ttl_source_role_and_article_mismatches_are_rejected(self):
        mutations = (
            ('record', 'checked_at', '2026-10-14'),
            ('record', 'checked_at', '2026-08-01'),
            ('record', 'source_url', 'https://news.example.com/2026/deal/99'),
            ('record', 'source_url', 'http://127.0.0.1/private'),
            ('record', 'role', 'buyer'),
            ('record', 'name', '다른정밀'),
            ('record', 'verification_method', 'archive_classifier_answer'),
            ('evidence', 'as_of', '2026-10-14'),
            ('evidence', 'schema_version', 2),
            ('article', 'url', 'https://news.example.com/2026/deal/99'),
            ('article', 'title', '가람캐피털, 다른정밀 인수 계약 체결'),
        )
        for level, field, value in mutations:
            with self.subTest(level=level, field=field, value=value):
                audit, collection, briefing = self.saved()
                row = audit['items'][0]
                target = row if level == 'article' else row['geography_evidence']
                if level == 'record':
                    target = target['parties'][0]
                target[field] = value
                current, _, stats = self.restore(audit, collection, briefing)
                self.assertEqual(validated_geography_parties(current.item), [])
                self.assertEqual(stats['archived_applied_items'], 0)

    def test_valid_country_conflicts_survive_for_unknown_classification(self):
        audit, collection, briefing = self.saved()
        conflicting = deepcopy(audit['items'][0])
        row = conflicting['geography_evidence']['parties'][0]
        row['country'] = 'JP'
        row['evidence_text'] = '일본에 본사를 둔 누리정밀은 정밀부품 제조기업이다.'
        audit['items'].append(conflicting)
        current, review, stats = self.restore(audit, collection, briefing)
        self.assertEqual(review['conflicting_items'], 1)
        self.assertEqual(stats['archived_applied_items'], 1)
        self.assertEqual(stats['archived_conflicting_items'], 1)
        self.assertEqual({row['country'] for row in validated_geography_parties(current.item)}, {'KR', 'JP'})
        self.assertEqual(classify_item(current.item, self.queries).geography, 'unknown')
        audit['items'].pop()
        current = self.classified()
        current.item.raw_snippet += ' 일본에 본사를 둔 누리정밀은 정밀부품을 만든다.'
        enrich_unknown_geographies([current], as_of=AS_OF, allow_network=False)
        original = deepcopy(current.item.metadata['geography_evidence'])
        current, _, stats = self.restore(audit, collection, briefing, item=current)
        self.assertEqual(stats['archived_conflicting_items'], 1)
        self.assertTrue(all(row in current.item.metadata['geography_evidence']['parties'] for row in original['parties']))
        self.assertEqual({row['country'] for row in validated_geography_parties(current.item)}, {'KR', 'JP'})
        self.assertEqual(classify_item(current.item, self.queries).geography, 'unknown')

    def test_archived_conflict_is_not_hidden_by_current_korean_registry(self):
        audit, collection, briefing = self.saved()
        korea = deepcopy(audit['items'][0]['geography_evidence']['parties'][0])
        korea.update(verification_method='official_page', source_url='https://nuriprecision.example.com/company',
            official_domains=['nuriprecision.example.com'])
        archive_row = audit['items'][0]['geography_evidence']['parties'][0]
        archive_row.update(country='JP', evidence_text='일본에 본사를 둔 누리정밀은 정밀부품 제조기업이다.')
        for additional_korean_row in (False, True):
            with self.subTest(internal_archive_conflict=additional_korean_row):
                current = self.classified()
                candidate = deepcopy(audit)
                if additional_korean_row:
                    duplicate = deepcopy(candidate['items'][0])
                    duplicate['geography_evidence']['parties'][0].update(
                        country='KR', evidence_text='서울에 본사를 둔 누리정밀은 정밀부품 제조기업이다.')
                    candidate['items'].append(duplicate)
                with patch('newsclipper.geography_evidence._load_registry', return_value=[korea]):
                    enrich_unknown_geographies([current], as_of=AS_OF, allow_network=False)
                    self.assertEqual(classify_item(deepcopy(current.item), self.queries).geography, 'korea_related')
                    current, _, stats = self.restore(candidate, collection, briefing, item=current)
                    self.assertEqual(stats['archived_conflicting_items'], 1)
                    self.assertEqual(classify_item(current.item, self.queries).geography, 'unknown')

    def test_invalid_contradiction_does_not_veto_valid_country_evidence(self):
        for field, value in (('checked_at', '2026-08-01'), ('source_url', URL + '/other'), ('role', 'buyer')):
            with self.subTest(field=field):
                audit, collection, briefing = self.saved()
                invalid = deepcopy(audit['items'][0])
                row = invalid['geography_evidence']['parties'][0]
                row.update(country='JP', evidence_text='일본에 본사를 둔 누리정밀은 정밀부품 제조기업이다.')
                row[field] = value
                audit['items'].append(invalid)
                current, _, stats = self.restore(audit, collection, briefing)
                self.assertEqual(stats['archived_conflicting_items'], 0)
                self.assertEqual(stats['archived_rejected_records'], 1)
                self.assertEqual(classify_item(current.item, self.queries).geography, 'korea_related')

    def test_live_body_only_country_replays_offline_after_raw_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = root / 'empty-ledger.json'
            ledger.write_text('{"version": 1, "events": {}}', encoding='utf-8')
            with (
                patch('newsclipper.pipeline.collect_live_items', return_value=[self.article()]),
                patch('newsclipper.pipeline.datetime', SnapshotClock),
                patch('newsclipper.geography_evidence._fetch_article', return_value=(BODY, URL)) as fetch,
                patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('unexpected network')),
            ):
                _, outputs = run_pipeline('live', root / 'live', event_ledger_path=ledger)
            fetch.assert_called_once()
            live = json.loads(outputs['json'].read_text(encoding='utf-8'))
            self.assertEqual(len(live['delivery_cards']), 1)
            self.assertEqual(live['delivery_cards'][0]['public_geography'], 'korea_related')
            protected = [ledger, outputs['json'], outputs['collection_input'], root / 'live/collection_audit.json']
            before = {str(path): path.read_bytes() for path in protected}
            with (
                redirect_stdout(io.StringIO()),
                patch('newsclipper.geography_evidence._fetch_article', side_effect=AssertionError('archive must not fetch')) as offline_fetch,
            ):
                replay(outputs['collection_input'], outputs['json'], ledger, root / 'replay', repeat=True)
            offline_fetch.assert_not_called()
            self.assertEqual(before, {str(path): path.read_bytes() for path in protected})
            raw = json.loads((root / 'replay/preview/collection_input.json').read_text(encoding='utf-8'))
            self.assertNotIn('geography_evidence', raw['items'][0]['metadata'])
            self.assertEqual(raw['items'], json.loads(outputs['collection_input'].read_text(encoding='utf-8'))['items'])
            replayed = json.loads((root / 'replay/preview/briefing.json').read_text(encoding='utf-8'))
            self.assertEqual([(c['event_id'], c['public_geography'], c['public_section']) for c in live['delivery_cards']],
                [(c['event_id'], c['public_geography'], c['public_section']) for c in replayed['delivery_cards']])
            verification = json.loads((root / 'replay/verification.json').read_text(encoding='utf-8'))
            self.assertTrue(all(verification['checks'].values()))
            geography = verification['archived_geography_evidence']
            self.assertEqual(geography['sha256'], hashlib.sha256(protected[-1].read_bytes()).hexdigest())
            self.assertEqual(geography['accepted_records'], 1)
            self.assertEqual(len(geography['replay_runs']), 2)
            self.assertTrue(all(run['requests'] == 0 and run['archived_applied_records'] == 1 for run in geography['replay_runs']))
            self.assertEqual(verification['repeat_cards'], [])


if __name__ == '__main__':
    unittest.main()
