import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import governance_succession_evidence, is_plausible_transaction_entity, qualified_acquisition_parties
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _cluster_transaction_parties, _telegram_cluster_related_companies


def final_context_items(include_surrounding=False):
    fixture = json.loads((Path(__file__).parent / 'fixtures/oct21_succession_final_context.json').read_text(encoding='utf-8'))
    observations = []
    for source in fixture['surrounding_succession_observations'] if include_surrounding else fixture['observations']:
        row = dict(source)
        row['published_at'] = datetime.fromisoformat(row['published_at']) if row.get('published_at') else None
        observations.append(NewsItem(**row))
    items, _ = _coalesce_recent_canonical_items(observations)
    queries = load_queries()
    for item in items:
        item.title = fixture['restored_titles'].get(item.url, item.title)
    return [classify_item(item, queries) for item in items]


class Oct21FinalSuccessionContextTests(unittest.TestCase):
    def article(self, title, snippet, index):
        return classify_item(NewsItem(
            title=title, raw_snippet=snippet, url=f'https://example.com/final-succession/{index}',
            source='example.com', origin='naver_news',
            published_at=datetime.fromisoformat('2026-10-20T12:00:00+09:00'),
        ), load_queries())

    def test_all_actual_named_and_anonymous_sources_share_donor_recipient_identity(self):
        items = final_context_items(include_surrounding=True)
        self.assertEqual(len(items), 104)  # all 132 query observations, not selected cards only
        succession = [item for item in items if is_relevant(item.item, item)]
        self.assertEqual(len(succession), 64)
        fixture = json.loads((Path(__file__).parent / 'fixtures/oct21_succession_final_context.json').read_text(encoding='utf-8'))
        expected_urls = {row['url'] for row in fixture['observations'] if '38162' not in row['url']}
        self.assertEqual({item.item.url for item in succession}, expected_urls)
        clusters = run_daily_preflight(succession).clusters
        self.assertEqual(len(clusters), 1, [(history_event_id(c), len(c.items)) for c in clusters])
        cluster = clusters[0]
        self.assertEqual(history_event_id(cluster), 'event:governance:세라젬:succession:이환성|이경수')
        self.assertEqual(len(cluster.items), 64)
        self.assertEqual(_cluster_transaction_parties(cluster), ['세라젬'])
        self.assertNotIn('파격', _telegram_cluster_related_companies(cluster))

    def test_anonymous_headline_binds_aged_named_roles_from_current_issuer_clause(self):
        title = '친자식도 아닌데…20년 함께한 직원에 경영권 양자승계'
        snippet = '헬스케어 기업 푸른기술의 창업주 박민수(65) 회장이 전문경영인인 이도윤(48) 대표이사를 양자로 입양하고 회사 지분 10%를 증여했다.'
        evidence = governance_succession_evidence(title, snippet)
        self.assertEqual((evidence['company'], evidence['donor'], evidence['recipient']), ('푸른기술', '박민수', '이도윤'))
        past = '과거 다른 사례로 헬스케어 기업 푸른기술의 창업주 박민수 회장이 이도윤 대표를 입양하고 지분을 증여했다.'
        self.assertEqual(governance_succession_evidence(title, past), {})

    def test_preceding_verb_is_not_donor_and_person_title_is_not_issuer(self):
        evidence = governance_succession_evidence('비혈연 승계 택한 푸른기술 창업주…이도윤 대표 양자 입양', '')
        self.assertEqual((evidence['company'], evidence['donor'], evidence['recipient']), ('푸른기술', '', '이도윤'))
        evidence = governance_succession_evidence('신입사원에서 박민수 회장 양자로…푸른기술이 비혈연 승계 택한 이유', '')
        self.assertEqual(evidence['company'], '푸른기술')
        self.assertNotEqual(evidence['donor'], '사원에서')
        self.assertEqual(governance_succession_evidence('직원을 아들로 입양해 승계…가족을 넘어선 실험', ''), {})

    def test_same_issuer_distinct_donor_or_recipient_cannot_bridge_through_anonymous_story(self):
        first = self.article('박민수 푸른기술 회장, 이도윤 대표에 지분 증여…양자승계', '', 1)
        second = self.article('김서현 푸른기술 회장, 이도윤 대표에 지분 증여…양자승계', '', 2)
        anonymous = self.article('푸른기술 창업주, 전문경영인을 양자 입양…지분 승계', '', 3)
        clusters = run_daily_preflight([first, second, anonymous]).clusters
        ids = {history_event_id(c) for c in clusters}
        self.assertIn('event:governance:푸른기술:succession:박민수|이도윤', ids)
        self.assertIn('event:governance:푸른기술:succession:김서현|이도윤', ids)
        self.assertEqual(len(clusters), 3)

    def test_actual_parent_merger_has_only_the_two_named_company_parties(self):
        item = next(i for i in final_context_items() if '38162' in i.item.url)
        cluster = run_daily_preflight([item]).clusters[0]
        self.assertEqual(history_event_id(cluster), 'event:deal:마뗑킴|하고하우스|merger')
        self.assertEqual(set(_cluster_transaction_parties(cluster)), {'마뗑킴', '하고하우스'})
        for generic in ('역합병', '흡수합병', '물적분할', '인적분할'):
            self.assertFalse(is_plausible_transaction_entity(generic))
        self.assertTrue(is_plausible_transaction_entity('푸른합병투자'))

    def test_named_acquisition_roles_survive_product_descriptor_and_compound_price(self):
        for title in (
            '머크, 희귀질환 siRNA 치료제 개발사 사일런스 인수',
            '머크, 1조 7,800억 원에 사일런스 인수…siRNA로 혈액암 판도 바꾸나',
        ):
            item = self.article(title, '', 8)
            self.assertEqual(item.item.metadata['transaction_party_roles'], {'buyer': ['머크'], 'target': ['사일런스']})
        self.assertEqual(qualified_acquisition_parties('푸른제약, 희귀질환 치료제 개발사 새봄바이오 인수'), ('푸른제약', '새봄바이오'))
        for title in (
            '푸른제약, 치료제 개발사 새봄바이오의 공장 인수',
            '푸른제약, 1조 원에 창원공장 인수',
            '푸른제약, 치료제 개발사 인수 검토',
        ):
            self.assertIsNone(qualified_acquisition_parties(title))


if __name__ == '__main__':
    unittest.main()
