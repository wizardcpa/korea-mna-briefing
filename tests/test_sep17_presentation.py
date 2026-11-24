from __future__ import annotations

import unittest
from unittest.mock import patch

from newsclipper.renderers import _telegram_display_title, _telegram_item_lines, _telegram_cluster_lines
from newsclipper.sources.title_recovery import recover_article_titles
from newsclipper.issues import IssueCluster
from newsclipper.item_quality import representative_quality
from tests.test_title_recovery import article, page, FULL, DSK_URL
from tests.test_aug05_editorial_redesign import _manual


class September17PresentationTest(unittest.TestCase):
    def test_likely_public_article_precedes_unrelated_specialist_deal_headline(self):
        excluded = article('인수 열풍 분석…시장에서 주목할 새로운 변화...', DSK_URL + 'feature/')
        selected = article(url='https://www.dailian.co.kr/news/view/1691058')
        with patch('newsclipper.sources.title_recovery._fetch_page', return_value=(
            page(article_url=selected.url), selected.url, 400,
        )) as fetch:
            result = recover_article_titles([excluded, selected], max_fetches=1, priority_urls={selected.url})
        self.assertEqual(fetch.call_args.args[0], selected.url)
        self.assertEqual(selected.title, FULL)
        self.assertEqual(result['priority_articles'], 1)
        self.assertTrue(excluded.title.endswith('...'))

    def test_brand_suffix_removed_but_substantive_subtitle_preserved(self):
        self.assertEqual(_telegram_display_title('홈플러스 재매각…사업부·부동산 투트랙 | 서울경제'),
                         '홈플러스 재매각…사업부·부동산 투트랙')
        self.assertEqual(_telegram_display_title('홈플러스 매각 | 남은 쟁점과 인수 조건'),
                         '홈플러스 매각 | 남은 쟁점과 인수 조건')

    def test_generic_asset_words_are_not_related_companies(self):
        item = _manual('홈플러스 경영권 매각 재추진', index=1, event_type='mna')
        text = '\n'.join(_telegram_item_lines(item, idx=1, include_stage=False,
                      related_companies=['부동산', '분리', 'MBK파트너스']))
        self.assertIn('관련 회사: MBK파트너스', text)
        self.assertNotIn('부동산', text)
        self.assertNotIn('분리', text)

    def test_industry_labels_are_not_related_parties_but_qualified_names_remain(self):
        item = _manual('EY한영, 투이컨설팅 인수', index=1, event_type='mna')
        text = '\n'.join(_telegram_item_lines(item, idx=1, include_stage=False,
                      related_companies=['금융', 'IT', 'JB금융']))
        self.assertIn('관련 회사: JB금융', text)
        self.assertNotIn('관련 회사: 금융', text)
        self.assertNotIn('IT', text)

    def test_similar_coverage_keeps_count_with_one_additional_link(self):
        items = [_manual('가비아 공개매수 추진', index=i, event_type='mna') for i in range(1, 6)]
        cluster = IssueCluster(key='gabia', representative=items[0], items=items)
        text = '\n'.join(_telegram_cluster_lines(cluster, idx=1, include_stage=False))
        self.assertIn('유사 보도 4건', text)
        self.assertEqual(text.count('>추가 보도</a>'), 1)
        self.assertNotIn('기사 1', text)

    def test_direct_deal_title_precedes_stock_price_reaction(self):
        direct = _manual('카카오게임즈, 미투온 경영권 980억원에 인수', index=1, event_type='mna')
        reaction = _manual('미투온 3840원 상한가…카카오게임즈, 980억원에 경영권 인수', index=2, event_type='mna')
        self.assertGreater(representative_quality(direct), representative_quality(reaction))


if __name__ == '__main__':
    unittest.main()
