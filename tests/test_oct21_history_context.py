from copy import deepcopy
from datetime import datetime, timedelta
import json
import hashlib
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, record_sent_events, evaluate_event_history, event_url_hash
from newsclipper.geography_evidence import _article_rows, validated_geography_parties
from newsclipper.history_context import collect_verified_contexts, restore_verified_contexts
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import _cluster_editorial_item


class October21HistoryContextTest(unittest.TestCase):
    now = datetime.fromisoformat('2026-10-21T08:10:00+09:00')

    def article(self, title, snippet='', day=0, metadata=None):
        return classify_item(NewsItem(
            title, f'https://example.com/observed/{day}/{len(title)}', 'example.com',
            self.now + timedelta(days=day, hours=-1), snippet, 'naver_news', metadata or {},
        ), load_queries())

    def prior(self):
        item = self.article(
            '한빛전자, 푸른테크 방산사업 3584억원에 인수',
            '한빛전자와 푸른테크는 이번 계열사 간 영업양수도 계약을 체결했다.', -1,
        )
        cluster = cluster_items([item])[0]
        eid = history_event_id(cluster)
        rows = collect_verified_contexts(cluster, eid, self.now - timedelta(days=1))
        self.assertTrue(rows)
        return {eid: {'verified_contexts': rows}}, eid

    def test_day_later_shorter_outlet_keeps_verified_internal_relationship(self):
        events, _ = self.prior()
        current = self.article('한빛전자, 푸른테크 방산사업 3584억원에 인수')
        clusters = cluster_items([current])
        original = current.item.raw_snippet
        restore_verified_contexts(clusters, events, self.now, history_event_id)
        self.assertIn('_history_internal_reorganization', current.item.metadata)
        self.assertEqual(_cluster_editorial_item(clusters[0]).control_effect, 'internal_reorganization')
        self.assertEqual(current.item.raw_snippet, original)

    def test_different_asset_buyer_expired_and_restart_do_not_inherit(self):
        events, _ = self.prior()
        cases = [
            ('한빛전자, 푸른테크 철도사업 3584억원에 인수', self.now),
            ('새봄전자, 푸른테크 방산사업 3584억원에 인수', self.now),
            ('한빛전자, 푸른테크 방산사업 3584억원에 인수', self.now + timedelta(days=31)),
            ('한빛전자, 푸른테크 방산사업 3584억원에 인수 재추진', self.now),
        ]
        for title, at in cases:
            with self.subTest(title=title, at=at):
                item = self.article(title)
                restore_verified_contexts(cluster_items([item]), deepcopy(events), at, history_event_id)
                self.assertNotIn('_history_internal_reorganization', item.item.metadata)

    def test_uncorroborated_stored_label_does_not_supply_relationship(self):
        events, eid = self.prior()
        events[eid]['verified_contexts'][0]['source']['raw_snippet'] = '양사는 외부 매각 거래를 체결했다.'
        item = self.article('한빛전자, 푸른테크 방산사업 3584억원에 인수')
        restore_verified_contexts(cluster_items([item]), events, self.now, history_event_id)
        self.assertNotIn('_history_internal_reorganization', item.item.metadata)

    def test_current_bound_relationship_change_overrides_older_context(self):
        events, _ = self.prior()
        for snippet in (
            '한빛전자와 푸른테크는 계열분리를 마쳐 현재 계열사가 아니다. 이번 영업양수도는 외부 기업 간 거래다.',
            '한빛전자와 푸른테크는 지난해 계열분리를 마쳐 현재 계열사가 아니다.',
        ):
            with self.subTest(snippet=snippet):
                item = self.article('한빛전자, 푸른테크 방산사업 3584억원에 인수', snippet)
                restore_verified_contexts(cluster_items([item]), events, self.now, history_event_id)
                self.assertNotIn('_history_internal_reorganization', item.item.metadata)

    def test_record_and_reload_preserves_context_without_adding_sent_facts(self):
        item = self.article('한빛전자, 푸른테크 방산사업 3584억원에 인수',
                            '한빛전자와 푸른테크는 이번 계열사 간 영업양수도 계약을 체결했다.')
        cluster = cluster_items([item])[0]
        eid = history_event_id(cluster)
        briefing = Briefing(self.now, [item], [], delivery_clusters=[cluster],
                            display_event_ids=[eid], event_statuses={eid: 'new'},
                            event_facts={eid: ['price:3584억원']})
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            record_sent_events(briefing, ledger, recorded_at=self.now)
            recorded = json.loads(ledger.read_text(encoding='utf8'))['events'][eid]
        self.assertTrue(recorded['verified_contexts'])
        self.assertEqual(recorded['facts'], ['price:3584억원'])

    def test_country_evidence_keeps_quote_and_role_across_dates(self):
        metadata = {'transaction_party_roles': {'buyer': ['한빛전자'], 'target': ['푸른테크']}}
        prior = self.article('한빛전자, 푸른테크 인수 계약',
                             '한국에 본사를 둔 한빛전자. 미국에 본사를 둔 푸른테크.',
                             -1, deepcopy(metadata))
        # Attach independently sourced, role-bound country evidence, as live
        # enrichment does. This is not a guessed domestic/foreign label.
        rows = _article_rows(prior.item, prior.item.raw_snippet, 'article_snippet',
                             (self.now - timedelta(days=1)).date())
        self.assertEqual(len(rows), 2)
        prior.item.metadata['geography_evidence'] = {
            'schema_version': 1, 'as_of': (self.now - timedelta(days=1)).date().isoformat(), 'parties': rows,
        }
        cluster = cluster_items([prior])[0]
        eid = history_event_id(cluster)
        contexts = collect_verified_contexts(cluster, eid, self.now - timedelta(days=1))
        current = self.article('한빛전자, 푸른테크 인수 계약', metadata=deepcopy(metadata))
        restore_verified_contexts(cluster_items([current]), {eid: {'verified_contexts': contexts}}, self.now, history_event_id)
        countries = validated_geography_parties(current.item)
        self.assertEqual({(row['name'], row['country']) for row in countries},
                         {('한빛전자', 'KR'), ('푸른테크', 'US')})
        self.assertTrue(all(row['source_url'] == prior.item.url for row in countries))

    def test_named_succession_receipt_bridges_legacy_id_but_not_another_recipient(self):
        old_title = '세라젬 창업주, 이경수 대표에 지분 10% 증여…승계 본격화'
        old_url = 'https://old-publisher.example/succession'
        sent_at = self.now - timedelta(days=1)
        text = f'1. <b>{old_title}</b>\n<a href="{old_url}">원문 열기</a>'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = root / 'events.json'
            ledger.write_text(json.dumps({'version': 1, 'events': {'event:article:legacy': {
                'facts': ['status:observed'], 'last_sent': sent_at.isoformat(),
                'last_seen': sent_at.isoformat(), 'observed_url_hashes': [event_url_hash(old_url)],
            }}}), encoding='utf8')
            receipt_dir = root / 'receipts'
            (receipt_dir / '2026-10-20').mkdir(parents=True)
            (receipt_dir / '2026-10-20/sent.json').write_text(json.dumps({
                'status': 'delivered', 'channel': 'telegram', 'sent_at': sent_at.isoformat(),
                'delivery': {'messages': [{'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest()}]},
            }), encoding='utf8')
            for person, visible in [('이경수', False), ('박민수', True)]:
                item = self.article(f'세라젬 창업주, {person} 대표에 지분 10% 증여…승계 본격화')
                display, statuses, _ = evaluate_event_history([item], ledger, as_of=self.now, receipt_dir=receipt_dir)
                self.assertEqual(bool(display), visible, (person, statuses))


if __name__ == '__main__':
    unittest.main()
