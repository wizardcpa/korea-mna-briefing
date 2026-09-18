from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    clean_company_candidate, explicit_funding_investors, named_overseas_subsidiary_parties,
)
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import _telegram_cluster_related_companies, render_telegram


class September18EntityFollowupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.raw = json.loads((Path(__file__).parent / 'fixtures/sep18_entity_followup_raw.json').read_text(encoding='utf-8'))['items']

    def actual(self, marker):
        result = []
        for source in self.raw:
            if marker not in source['title']:
                continue
            row = json.loads(json.dumps(source))
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            result.append(classify_item(NewsItem(**row), self.queries))
        return result

    def article(self, title, snippet='', index=0):
        return classify_item(NewsItem(title, f'https://example.test/{index}', 'example.test',
            datetime(2026, 9, 18, tzinfo=timezone.utc), snippet, 'naver_news', {}), self.queries)

    def test_actual_kb_overseas_legal_entity_is_resolved_and_publishable(self):
        row, = self.actual('KB국민은행')
        self.assertEqual(row.item.metadata['transaction_party_roles'], {
            'buyer': ['KB국민은행'], 'target': ['KB데이터시스템 인도네시아'],
        })
        self.assertNotIn('직접', row.item.metadata['companies'])
        self.assertNotIn('인도네시아', row.item.metadata['companies'])
        cluster, = cluster_items([row])
        event_id = history_event_id(cluster)
        self.assertIn('kb데이터시스템인도네시아', event_id)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id])

    def test_actual_funding_display_preserves_investor_legal_names(self):
        preflight = run_daily_preflight(self.actual('인핸스'))
        cluster, = preflight.clusters
        self.assertEqual(len(cluster.items), 8)
        event_id = history_event_id(cluster)
        self.assertEqual(event_id, 'event:funding:인핸스:round:series-c')
        self.assertEqual(_telegram_cluster_related_companies(cluster), ['포스코기술투자', 'LG CNS'])
        gate = run_pre_send_quality_gate(preflight.clusters, selected_event_ids=[event_id])
        self.assertEqual(gate.public_event_ids, [event_id], gate.review_entries)
        text = render_telegram(Briefing(
            datetime(2026, 9, 18, tzinfo=timezone.utc), preflight.items, [],
            delivery_clusters=preflight.clusters, display_event_ids=gate.public_event_ids,
        ))
        self.assertEqual(text.count('원문 열기'), 1)
        self.assertIn('인핸스', text)
        self.assertIn('관련 회사: 포스코기술투자, LG CNS', text)

    def test_standalone_adverb_is_not_a_company(self):
        self.assertEqual(clean_company_candidate('직접'), '')
        self.assertEqual(clean_company_candidate('직접페이'), '직접페이')

    def test_country_or_unnamed_affiliate_cannot_resolve_a_target(self):
        for title, snippet in (
            ('KB국민은행, 인도네시아 지분 95.1% 인수 추진', '인도네시아 현지 회사 지분을 산다.'),
            ('KB국민은행, KB데이터시스템 인도네시아 지분 95.1% 인수 추진', 'KB데이터시스템 베트남법인도 운영한다.'),
            ('KB국민은행, 현지 인도네시아 지분 95.1% 인수 추진', '현지 인도네시아법인 지분을 매입한다.'),
        ):
            with self.subTest(title=title):
                self.assertIsNone(named_overseas_subsidiary_parties(title, snippet))
        ambiguous = self.article('KB국민은행, 인도네시아 지분 95.1% 인수 추진', '현지 회사 지분을 인수한다.')
        cluster, = cluster_items([ambiguous])
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)])
        self.assertFalse(result.public_event_ids)

    def test_same_parent_overseas_entities_remain_distinct(self):
        rows = [self.article(
            f'KB국민은행, KB데이터시스템 {country} 지분 95.1% 인수 추진',
            f'KB 데이터시스템 {country}법인이 지분 취득 추진을 공시했다.', index=index,
        ) for index, country in enumerate(('인도네시아', '베트남'))]
        ids = {history_event_id(cluster) for cluster in cluster_items(rows)}
        self.assertEqual(len(ids), 2)
        self.assertTrue(any('인도네시아' in key for key in ids))
        self.assertTrue(any('베트남' in key for key in ids))

    def test_old_customer_or_denied_investor_is_not_a_current_investor(self):
        title = '새빛테크, 100억원 시리즈 C 투자 유치'
        for snippet in (
            '지난 시리즈 B 투자에는 포스코기술투자와 LG CNS가 참여했다.',
            'LG CNS는 기존 고객사다. 이번 투자금으로 서비스를 개선한다.',
            '이번 투자에는 포스코기술투자와 LG CNS 등이 참여하지 않았다.',
            '이번 투자에는 포스코기술투자와 LG CNS의 참여 여부가 논의 중이다.',
            '이번 투자에는 포스코기술투자와 LG CNS가 참여할 수 있다.',
            '이번 투자에는 포스코기술투자와 LG CNS가 참여할 예정이다.',
            '이번 투자에는 포스코기술투자와 LG CNS가 참여하지 않을 예정이다.',
            '이번 투자에는 포스코기술투자와 LG CNS가 참여한다는 보도를 부인했다.',
            '이번 투자에는 포스코기술투자와 LG CNS 등이 참여했다고 알려졌지만 사실이 아니었다.',
            '이번 투자에는 포스코기술투자와 LG CNS...',
        ):
            with self.subTest(snippet=snippet):
                self.assertEqual(explicit_funding_investors(title, snippet), [])
                row = self.article(title, snippet)
                self.assertEqual(row.event_type, 'startup_funding')
                cluster, = cluster_items([row])
                self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_group_and_subsidiary_both_explicitly_invested_remain_distinct(self):
        row = self.article('새빛테크, 100억원 시리즈 C 투자 유치',
                           '이번 투자에는 LG, LG CNS 등이 참여했다.')
        cluster, = cluster_items([row])
        self.assertEqual(_telegram_cluster_related_companies(cluster), ['LG', 'LG CNS'])

    def test_complete_current_investor_clause_preserves_legal_names(self):
        for participation in ('참여했다', '참여한다'):
            self.assertEqual(explicit_funding_investors(
                '인핸스, 512억원 시리즈 C 투자 유치',
                f'이번 투자에는 포스코기술투자와 LG CNS가 {participation}.',
            ), ['포스코기술투자', 'LG CNS'])


if __name__ == '__main__':
    unittest.main()
