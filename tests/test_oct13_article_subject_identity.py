from __future__ import annotations

import copy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    clean_company_candidate, headline_control_sale_parties,
    headline_equity_parties, headline_sale_process_target,
)
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


class October13ArticleSubjectIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        fixture = Path(__file__).parent / 'fixtures/oct13_article_subjects_raw.json'
        raw = []
        for row in json.loads(fixture.read_text(encoding='utf-8'))['items']:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        cls.canonical, _ = _coalesce_recent_canonical_items(raw)

    def original(self, url_part):
        item = next(item for item in self.canonical if url_part in item.url)
        return classify_item(copy.deepcopy(item), self.queries)

    def different_subject(self, original, old, new):
        article = original.item
        return classify_item(NewsItem(
            article.title.replace(old, new),
            'https://example.test/different-subject/' + new,
            'example.test', article.published_at,
            article.raw_snippet.replace(old, new), article.origin,
        ), self.queries)

    def assert_separate_subjects(self, original, other, expected_ids):
        for rows in ([original, other], [other, original]):
            clusters = cluster_items(rows)
            self.assertEqual(len(clusters), 2)
            self.assertEqual({history_event_id(cluster) for cluster in clusters}, expected_ids)
            self.assertTrue(all(len(cluster.items) == 1 for cluster in clusters))

    def test_homeplus_split_sale_uses_named_target_not_method(self):
        original = self.original('666206')
        other = self.different_subject(original, '홈플러스', '가람마트')
        for item, target in ((original, '홈플러스'), (other, '가람마트')):
            self.assertEqual(item.item.metadata['transaction_party_roles'], {'target': [target]})
            self.assertIn(target, item.item.metadata['companies'])
            self.assertNotIn('분리', item.item.metadata['companies'])
        self.assert_separate_subjects(original, other, {
            'event:ownership-transfer:홈플러스', 'event:ownership-transfer:가람마트',
        })
        self.assertEqual(headline_sale_process_target(
            '가람마트 매출 부진에 누리마트 분리 매각 가능성'), '')

    def test_numbered_postposed_company_is_control_sale_target_not_buyer(self):
        original = self.original('675464')
        other = self.different_subject(original, '블루엠텍', '누리팜')
        for item, target in ((original, '블루엠텍'), (other, '누리팜')):
            self.assertEqual(item.item.metadata['transaction_party_roles'], {
                'buyer': ['산은인베'], 'target': [target],
            })
        self.assert_separate_subjects(original, other, {
            'event:deal:블루엠텍|산은인베|acquisition',
            'event:deal:누리팜|산은인베|acquisition',
        })
        for title in (
            '[딜 인사이드] 산은인베에 경영권 매각 자문…몸값 평가 I 블루엠텍①',
            '[딜 인사이드] 산은인베에 경영권 매각…몸값 낮췄다 I 투자전략',
        ):
            self.assertIsNone(headline_control_sale_parties(title))

    def test_bracketed_split_subject_outranks_snippet_connector(self):
        original = self.original('49512')
        other = self.different_subject(original, '한화', '누리홀딩스')
        for item, subject in ((original, '한화'), (other, '누리홀딩스')):
            self.assertEqual(item.event_type, 'governance')
            self.assertEqual(item.story_role, 'analysis')
            self.assertEqual(item.item.metadata['companies'], [subject])
            self.assertFalse(item.item.metadata.get('transaction_party_roles'))
        self.assert_separate_subjects(original, other, {
            'event:governance-analysis:한화:2026-10-12',
            'event:governance-analysis:누리홀딩스:2026-10-12',
        })
        self.assertEqual(clean_company_candidate('다만'), '')
        self.assertEqual(clean_company_candidate('다만테크'), '다만테크')
        self.assertEqual(clean_company_candidate('분리테크'), '분리테크')

    def test_equipment_descriptor_does_not_hide_minority_stake_target(self):
        original = self.original('202610121452563720103659')
        other = self.different_subject(original, '아센디아', '누리장비')
        for item, target in ((original, '아센디아'), (other, '누리장비')):
            self.assertEqual(item.event_type, 'minority_equity')
            self.assertEqual(item.item.metadata['transaction_party_roles'], {
                'buyer': ['프런티어PE'], 'target': [target],
            })
            self.assertEqual(set(item.item.metadata['companies']), {'프런티어PE', target})
        self.assert_separate_subjects(original, other, {
            'event:deal:아센디아|프런티어pe|strategic-stake',
            'event:deal:누리장비|프런티어pe|strategic-stake',
        })
        self.assertIsNone(headline_equity_parties(
            '프런티어PE, 반도체 장비사 소수지분 인수 종결'))


if __name__ == '__main__':
    unittest.main()
