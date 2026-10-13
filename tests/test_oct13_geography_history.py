"""Country evidence must neither change deal identity nor trigger repeat delivery."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts, record_sent_events
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.issues import canonical_company_name, cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import public_cluster_geography, public_cluster_section


class October13GeographyHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.as_of = datetime.fromisoformat('2026-10-14T08:10:00+09:00')
        cls.fixture = json.loads((Path(__file__).parent / 'fixtures' /
            'oct13_geography_history_raw.json').read_text(encoding='utf-8'))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = self.root / 'events.json'
        self.receipts = self.root / 'receipts'
        self.receipt = self.receipts / '2026-10-13' / 'receipt.json'
        self.receipt.parent.mkdir(parents=True)
        self.ledger.write_text(json.dumps({'version': 1, 'events': self.fixture['prior_events']}, ensure_ascii=False), encoding='utf-8')
        self.receipt.write_text(json.dumps(self.fixture['prior_receipt'], ensure_ascii=False), encoding='utf-8')

    def articles(self, *, new_publisher=False):
        raw = []
        for original in self.fixture['items']:
            row = deepcopy(original)
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(canonical), 2)
        return [classify_item(NewsItem(article.title,
            f'https://new-publisher.example/geo/{index}' if new_publisher else article.url,
            'new-publisher.example' if new_publisher else article.source,
            self.as_of - timedelta(hours=1) if new_publisher else article.published_at,
            article.raw_snippet, article.origin), self.queries)
            for index, article in enumerate(canonical)]

    def enrich(self, items):
        enrich_unknown_geographies(items, as_of=self.as_of, allow_network=False)
        return [classify_item(item.item, self.queries) for item in items]

    def identities(self, items):
        return {history_event_id(cluster): material_event_facts(cluster) for cluster in cluster_items(items)}

    def evaluate(self, items):
        before = self.ledger.read_bytes(), self.receipt.read_bytes()
        result = evaluate_event_history(items, self.ledger, as_of=self.as_of, receipt_dir=self.receipts)
        self.assertEqual(before, (self.ledger.read_bytes(), self.receipt.read_bytes()))
        return result

    def test_actual_brand_country_enrichment_preserves_parties_ids_and_material_facts(self):
        items = self.articles()
        before = self.identities(items)
        roles = [deepcopy(item.item.metadata.get('transaction_party_roles')) for item in items]
        enriched = self.enrich(items)
        self.assertEqual(before, self.identities(enriched))
        self.assertEqual(roles, [item.item.metadata.get('transaction_party_roles') for item in enriched])
        self.assertNotEqual(canonical_company_name('완미족발'), canonical_company_name('파로홀딩스'))
        self.assertNotEqual(canonical_company_name('유심사'), canonical_company_name('가제트코리아'))
        for item in enriched:
            self.assertTrue(any(p['role'] == 'target' and p['country'] == 'KR'
                for p in validated_geography_parties(item.item)))
            self.assertEqual(item.geography, 'korea_related')
        for cluster in cluster_items(enriched):
            key = history_event_id(cluster)
            run_pre_send_quality_gate([cluster], selected_event_ids=[key],
                event_facts={key: sorted(material_event_facts(cluster))}, as_of=self.as_of)
            self.assertEqual(public_cluster_geography(cluster), 'korea_related')
            self.assertEqual(public_cluster_section(cluster), '한국 연계 M&A')

    def test_actual_sent_history_is_identical_before_and_after_enrichment(self):
        for new_publisher in (False, True):
            with self.subTest(new_publisher=new_publisher):
                articles = self.articles(new_publisher=new_publisher)
                before = self.evaluate(articles)
                after = self.evaluate(self.enrich(articles))
                self.assertEqual(before, after)
                self.assertEqual(set(after[1]), {'event:ownership-transfer:완미족발', 'event:ownership-transfer:유심사'})
                if not new_publisher:
                    self.assertEqual(after[0], [])
                    self.assertEqual(set(after[1].values()), {'unchanged'})

    def test_current_code_isolated_history_keeps_new_publisher_unchanged(self):
        # The old operational ledger has thinner sent facts than today's
        # parser. Seed a separate temporary ledger through the current writer
        # to verify geography cannot create another delivery in the new state.
        isolated = self.root / 'current-code-events.json'
        articles = self.articles()
        display, statuses, facts = evaluate_event_history(articles, isolated,
            as_of=self.as_of - timedelta(days=1), receipt_dir=self.root / 'no-receipts')
        briefing = Briefing(generated_at=self.as_of - timedelta(days=1), items=articles,
            top_items=[], display_event_ids=display, event_statuses=statuses, event_facts=facts)
        record_sent_events(briefing, isolated)
        before = isolated.read_bytes()
        for articles in (self.articles(new_publisher=True), self.enrich(self.articles(new_publisher=True))):
            display, statuses, _ = evaluate_event_history(articles, isolated,
                as_of=self.as_of, receipt_dir=self.root / 'no-receipts')
            self.assertEqual(display, [])
            self.assertEqual(set(statuses.values()), {'unchanged'})
        self.assertEqual(before, isolated.read_bytes())

    def test_new_price_survives_country_enrichment(self):
        item = next(item for item in self.articles(new_publisher=True) if '완미족발' in item.item.title)
        item.item.title = '완미족발, 경영권 양수도 계약 체결…기업가치 75억원으로 상향'
        item.item.raw_snippet = '족발 프랜차이즈 완미족발 경영권 양수도 계약의 기업가치를 55억원에서 75억원으로 변경했다.'
        item = classify_item(item.item, self.queries)
        baseline = self.evaluate([item])
        enriched = self.evaluate(self.enrich([item]))
        self.assertEqual(baseline, enriched)
        self.assertEqual(set(enriched[1].values()), {'updated'})

    def synthetic(self, target, snippet=''):
        article = classify_item(NewsItem(f'가람캐피털, {target} 인수 추진',
            'https://publisher.example/current-deal', 'publisher.example',
            self.as_of - timedelta(hours=1), snippet), self.queries)
        article.item.metadata['transaction_party_roles'] = {'buyer': ['가람캐피털'], 'target': [target]}
        article.geography = 'unknown'
        return article

    def test_parent_branch_advisor_and_substring_locations_do_not_transfer(self):
        cases = (
            ('완미족발베트남법인', '완미족발 본사는 서울에 있다. 베트남 법인을 매각한다.'),
            ('누리글로벌코리아', '미국에 본사를 둔 누리글로벌이 한국 자회사를 매각한다.'),
            ('누리제조', '누리제조 서울지사는 강남구에 있다.'),
            ('누리제조', '서울에 본사를 둔 가람자문이 거래 자문을 맡았다.'),
            ('누리', '누리홀딩스 본사는 서울에 있다.'),
        )
        for target, snippet in cases:
            with self.subTest(target=target, snippet=snippet):
                item = self.synthetic(target, snippet)
                enrich_unknown_geographies([item], as_of=self.as_of, allow_network=False)
                self.assertEqual(validated_geography_parties(item.item), [])

    def test_publisher_footer_does_not_supply_a_party_country(self):
        item = self.synthetic('누리제조')
        markup = '<article><p>누리제조 인수 추진.</p></article><footer>누리제조 본사는 서울에 있다.</footer>'
        with patch('newsclipper.geography_evidence._fetch_article', return_value=(markup, item.item.url)):
            enrich_unknown_geographies([item], as_of=self.as_of, allow_network=True)
        self.assertEqual(validated_geography_parties(item.item), [])

    def test_conflicting_countries_and_invalid_evidence_urls_fail_closed(self):
        from newsclipper.taxonomy import verified_transaction_geography
        item = self.synthetic('누리제조', '누리제조 본사는 서울에 있다. 누리제조 본사는 미국에 있다.')
        enrich_unknown_geographies([item], as_of=self.as_of, allow_network=False)
        self.assertEqual(verified_transaction_geography(item.item), 'unknown')
        item = self.synthetic('누리제조', '누리제조 본사는 서울에 있다.')
        enrich_unknown_geographies([item], as_of=self.as_of, allow_network=False)
        self.assertTrue(validated_geography_parties(item.item))
        for source_url in ('file:///tmp/company.html', 'http://127.0.0.1/company',
                           'https://other-publisher.example/company', 'javascript:alert(1)'):
            tampered = deepcopy(item.item)
            for party in tampered.metadata['geography_evidence']['parties']:
                party['source_url'] = source_url
            with self.subTest(source_url=source_url):
                self.assertEqual(validated_geography_parties(tampered), [])


if __name__ == '__main__':
    unittest.main()
