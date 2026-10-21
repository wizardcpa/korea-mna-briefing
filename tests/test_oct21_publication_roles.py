from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.quality_gate import _has_resolved_transaction_subject
from newsclipper.renderers import _telegram_cluster_related_companies


class October21PublicationRolesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = json.loads((Path(__file__).parent / 'fixtures/oct21_identity_observations.json').read_text(encoding='utf8'))
        needles = ('322926', '303027', 'WU5OP6U7KJERPHLU524INN7MNU',
                   '20261020501140', 'A2026102013550000107', '2120043')
        observations = []
        for source in fixture['observations']:
            if not any(needle in source['url'] for needle in needles):
                continue
            row = deepcopy(source)
            row['published_at'] = datetime.fromisoformat(row['published_at']) if row.get('published_at') else None
            observations.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(observations)
        for item in canonical:
            item.title = fixture['restored_titles'].get(item.url, item.title)
        items = [classify_item(item, load_queries()) for item in canonical]
        cls.central = [item for item in items if '중앙일보' in item.item.title]
        cls.ceragem = [item for item in items if '세라젬' in item.item.title]
        assert len(cls.central) == 2 and len(cls.ceragem) == 4

    def article(self, title, snippet='', index=0):
        return classify_item(NewsItem(
            title, f'https://example.com/publication/{index}', 'fixture',
            datetime.fromisoformat('2026-10-21T07:00:00+09:00'), snippet, 'naver_news',
        ), load_queries())

    def test_actual_person_led_headline_requires_the_target_not_an_owner(self):
        item = next(row for row in self.central if '322926' in row.item.url)
        cluster = IssueCluster('fallback', item, [item])
        invalid = {'validated_parties': ['정유경'], 'target_or_asset': []}
        self.assertFalse(_has_resolved_transaction_subject(cluster, 'event:article:legacy', invalid))
        valid = {'validated_parties': ['중앙일보'], 'target_or_asset': ['중앙일보']}
        self.assertTrue(_has_resolved_transaction_subject(cluster, 'event:article:legacy', valid))

    def test_owner_name_alone_cannot_recover_an_unknown_target(self):
        item = self.article('외손자 박민수 인수 나섰다')
        # Simulate a legacy event whose generated ID/roles already contain the
        # person, so this tests the publication boundary independently.
        item.event_type, item.story_role = 'mna', 'transaction'
        cluster = IssueCluster('person', item, [item])
        evidence = {'validated_parties': ['박민수'], 'target_or_asset': ['박민수']}
        self.assertFalse(_has_resolved_transaction_subject(cluster, 'event:article:person', evidence))

    def test_actual_succession_people_and_verbs_are_not_related_companies(self):
        primary = next(row for row in self.ceragem if 'CEO' in row.item.title)
        items = deepcopy(self.ceragem)
        primary = next(row for row in items if row.item.url == primary.item.url)
        # Publication must also resist old extracted metadata, not just rely on
        # the fresh identity extractor having removed these candidates.
        for row in items:
            row.item.metadata['companies'] = [
                *row.item.metadata.get('companies', []), '입양해', '삼아', '입양', '이환성', '이경수',
            ]
        cluster = IssueCluster('succession', primary, items)
        related = _telegram_cluster_related_companies(cluster)
        self.assertFalse(set(related).intersection({'입양해', '삼아', '입양', '이환성', '이경수'}), related)

    def test_actual_team_phrase_is_removed_but_shinsegae_participation_is_kept(self):
        joined = next(row for row in self.central if '303027' in row.item.url)
        primary = self.article('중앙일보 인수 우선협상대상자에 다우키움·CJ 선정')
        joined.item.metadata.setdefault('companies', []).append('팀에')
        cluster = IssueCluster('central', primary, [primary, joined])
        related = _telegram_cluster_related_companies(cluster)
        self.assertIn('신세계', related)
        self.assertNotIn('팀에', related)

    def test_unseen_succession_names_are_people_and_real_coinvestor_is_company(self):
        title = '푸른기술 창업주, 전문경영인 양자 입양…지분 승계 본격화'
        snippet = '푸른기술은 창업주 박민수 회장이 이도윤 대표를 양자로 입양하고 주식 10%를 증여했다고 밝혔다.'
        first = self.article(title, snippet, 1)
        second = self.article('박민수 푸른기술 회장, 이도윤 대표 양자 입양 후 지분 승계', snippet, 2)
        second.item.metadata['companies'] = ['푸른기술', '박민수', '이도윤']
        related = _telegram_cluster_related_companies(IssueCluster('succession', first, [first, second]))
        self.assertNotIn('박민수', related)
        self.assertNotIn('이도윤', related)

        acquisition = self.article('한빛산업, 푸른테크 인수 추진', index=3)
        investor = self.article('새봄홀딩스, 한빛산업의 푸른테크 인수에 공동 투자', index=4)
        investor.item.metadata['transaction_parties'] = ['새봄홀딩스', '한빛산업', '푸른테크']
        related = _telegram_cluster_related_companies(IssueCluster('acquisition', acquisition, [acquisition, investor]))
        self.assertIn('새봄홀딩스', related)


if __name__ == '__main__':
    unittest.main()
