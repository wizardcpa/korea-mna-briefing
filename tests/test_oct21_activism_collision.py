import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.company_extractor import shareholder_engagement_evidence
from newsclipper.event_history import history_event_id
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight


FIXTURE = Path(__file__).parent / 'fixtures/oct21_activism_collision.json'


def saved_items(urls=None):
    fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
    observations = []
    for source in fixture['observations']:
        if urls is not None and source['url'] not in urls:
            continue
        row = dict(source)
        row['published_at'] = datetime.fromisoformat(row['published_at']) if row.get('published_at') else None
        observations.append(NewsItem(**row))
    items, _ = _coalesce_recent_canonical_items(observations)
    queries = load_queries()
    for item in items:
        item.title = fixture['restored_titles'][item.url]
    return fixture, [classify_item(item, queries) for item in items]


class Oct21ActivismCollisionTests(unittest.TestCase):
    def test_denied_letter_is_not_a_current_shareholder_demand(self):
        snippet = '앞서 가온펀드가 푸른식품에 배당 확대를 요구하는 공개서한을 보냈다는 보도가 나왔다.'
        for title in (
            '가온펀드, 푸른식품 공개서한 발송 부인',
            '가온펀드, 푸른식품 공개서한 발송설 "사실무근"',
            '가온펀드, 푸른식품 공개서한 발송한 사실 없다',
        ):
            with self.subTest(title=title):
                self.assertEqual(shareholder_engagement_evidence(title, snippet), {})
                classified = classify_item(NewsItem(
                    title=title, raw_snippet=snippet,
                    url='https://example.com/letter-denial', source='example.com',
                    origin='naver_news', published_at=datetime.fromisoformat('2026-10-20T12:00:00+09:00'),
                ), load_queries())
                for cluster in run_daily_preflight([classified]).clusters:
                    self.assertNotIn(':shareholder-demand:', history_event_id(cluster))

    def test_public_takeover_proposal_is_not_a_shareholder_demand(self):
        title = '새봄캐피탈, 푸른기술에 공개서한…주당 5만원 인수 제안'
        snippet = '새봄캐피탈은 푸른기술 이사회에 공개서한으로 인수 제안을 전달하고 협상을 요구했다.'
        self.assertEqual(shareholder_engagement_evidence(title, snippet), {})
        self.assertEqual(shareholder_engagement_evidence(
            '지난해 가온펀드, 푸른식품에 배당 확대 공개서한…당시 논란',
            '지난해 가온펀드는 푸른식품 이사회에 공개서한을 보냈다.',
        ), {})

    def test_actual_bridge_does_not_hide_the_current_takeover(self):
        fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        urls = {url for url in fixture['restored_titles'] if any(
            needle in url for needle in ('AKR20261019150200008', '676012', '856911')
        )}
        _, items = saved_items(urls)
        self.assertEqual(len(items), 3)
        result = run_daily_preflight(items)
        central = [c for c in result.clusters if history_event_id(c) == 'event:ownership-transfer:중앙일보']
        self.assertEqual(len(central), 1, result.diagnostics)
        self.assertEqual(len(central[0].items), 1)
        letters = [c for c in result.clusters if any('856911' in i.item.url for i in c.items)]
        self.assertEqual(len(letters), 1)
        self.assertTrue(all(i.event_type == 'governance' for i in letters[0].items))
        # The roundup reports two independently sent letters. It may support
        # an evidenced campaign or remain separate; it must never join the
        # acquisition or bridge the two independent senders.
        self.assertFalse(any('676012' in i.item.url for i in central[0].items))

    def test_actual_complete_context_preserves_takeover_and_one_public_letter(self):
        fixture, items = saved_items()
        self.assertEqual(len(fixture['observations']), 744)
        self.assertEqual(len(items), 91)
        relevant = [i for i in items if is_relevant(i.item, i)]
        self.assertTrue(set(fixture['governance_sources'] + fixture['central_sources']).issubset({i.item.url for i in relevant}))
        # Reports that only combine several independently authored letters
        # may remain withheld; no definite sender's action may disappear.
        for item in items:
            if item not in relevant:
                self.assertTrue(shareholder_engagement_evidence(item.item.title, item.item.raw_snippet).get('ambiguous'))
        result = run_daily_preflight(relevant)
        central = [c for c in result.clusters if history_event_id(c) == 'event:ownership-transfer:중앙일보']
        self.assertEqual(len(central), 1, result.diagnostics)
        self.assertTrue(set(fixture['central_sources']).issubset({i.item.url for i in central[0].items}))
        self.assertTrue(set(fixture['governance_sources']).isdisjoint({i.item.url for i in central[0].items}))
        letters = [c for c in result.clusters if any(i.item.url in fixture['governance_sources'] for i in c.items)]
        self.assertEqual(len(letters), 1)
        self.assertTrue(set(fixture['governance_sources']).issubset({i.item.url for i in letters[0].items}))
        self.assertTrue(all(i.event_type == 'governance' for i in letters[0].items))
        self.assertEqual(result.diagnostics['taxonomy_conflict_cards_withheld'], 0)

    def test_other_sender_and_actual_withdrawal_are_not_bridged(self):
        titles = (
            ('행동주의 가온펀드, 푸른식품에 공개서한…배당 확대 요구',
             '가온펀드는 푸른식품 이사회에 배당 확대를 요구하는 공개서한을 보냈다.'),
            ('행동주의 새봄펀드, 푸른식품에 공개서한…배당 확대 요구',
             '새봄펀드는 푸른식품 이사회에 배당 확대를 요구하는 공개서한을 보냈다.'),
            ('가온펀드·새봄펀드, 푸른식품에 배당 확대 촉구',
             '두 펀드는 푸른식품 이사회에 각각 공개서한을 보냈다.'),
            ('푸른식품, 한빛출판 인수 철회 결정',
             '앞서 가온펀드는 공개서한을 통해 푸른식품의 한빛출판 인수 중단을 요구했다.'),
        )
        items = [classify_item(NewsItem(
            title=title, raw_snippet=snippet, url=f'https://example.com/activism/{n}',
            source='example.com', origin='naver_news',
            published_at=datetime.fromisoformat('2026-10-20T12:00:00+09:00'),
        ), load_queries()) for n, (title, snippet) in enumerate(titles)]
        result = run_daily_preflight(items)
        single_sender_clusters = [next(c for c in result.clusters if any(i.item.url.endswith(f'/{n}') for i in c.items)) for n in (0, 1)]
        self.assertNotEqual(history_event_id(single_sender_clusters[0]), history_event_id(single_sender_clusters[1]))
        self.assertFalse(any(
            {'https://example.com/activism/0', 'https://example.com/activism/1'}.issubset({i.item.url for i in c.items})
            for c in result.clusters
        ))
        withdrawal = next(c for c in result.clusters if any(i.item.url.endswith('/3') for i in c.items))
        self.assertEqual(len(withdrawal.items), 1)
        self.assertEqual(withdrawal.representative.event_type, 'mna')


if __name__ == '__main__':
    unittest.main()
