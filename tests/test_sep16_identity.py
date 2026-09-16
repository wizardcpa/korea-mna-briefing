from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import unittest

from newsclipper.amounts import iter_foreign_currency_amounts, iter_korean_won_amounts
from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, evidence_transaction_target
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, funding_amount_review, issue_key
from newsclipper.models import NewsItem


class September16IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.raw = json.loads((Path(__file__).parent / 'fixtures/sep16_identity_raw.json').read_text(encoding='utf-8'))

    def saved(self, *url_parts):
        result = []
        for raw in self.raw:
            if any(part in raw['url'] for part in url_parts):
                values = copy.deepcopy(raw)
                values['published_at'] = datetime.fromisoformat(values['published_at'])
                result.append(classify_item(NewsItem(**values), self.queries))
        return result

    def article(self, title, snippet='', index=0):
        return classify_item(NewsItem(title, f'https://example.org/sep16/{index}', 'example.org', datetime(2026, 9, 16, tzinfo=timezone.utc), snippet, 'naver_news'), self.queries)

    def test_saved_euclyd_raise_uses_recipient_including_every_same_url_snippet(self):
        rows = self.saved('4228896', '408318')
        self.assertEqual(len(rows), 3)
        self.assertEqual({issue_key(row) for row in rows}, {'funding:유클리드'})
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), 'event:funding:유클리드:round:series-a')
        dollar_claims = [c['value'] for c in funding_amount_review(clusters[0])['claims'] if c['currency'] == 'usd']
        self.assertTrue(dollar_claims)
        self.assertEqual(set(dollar_claims), {'231000000'})

    def test_unknown_recipient_is_not_replaced_with_known_investor(self):
        for title in ['삼성전자가 찜한 AI 스타트업…시리즈A 투자 유치', '삼성전자, 시리즈A 투자 참여', '삼성전자, 시드 투자 주도']:
            row = self.article(title, '삼성전자가 이번 투자에 참여했다.')
            self.assertNotEqual(issue_key(row), 'funding:삼성전자')

    def test_unknown_named_recipients_and_rounds_stay_separate(self):
        rows = [self.article(f'AI 추론 칩 {name}, 2억3100만달러 시리즈{rnd}', f'AI 스타트업 {name}(BRAND)가 투자를 유치했다.', i) for i, (name, rnd) in enumerate([('네온칩스', 'A'), ('오로라칩스', 'A'), ('네온칩스', 'B')])]
        self.assertEqual(len(cluster_items(rows)), 3)

    def test_saved_mbk_generic_and_named_headlines_merge(self):
        rows = self.saved('387272', '20091116?ref=naver')
        self.assertEqual(len(rows), 3)
        self.assertEqual(len(cluster_items(rows)), 1)
        self.assertEqual(history_event_id(cluster_items(rows)[0]), 'event:ownership-transfer:레오팔레스21')

    def test_saved_stack_named_targets_merge_unnamed_target_is_not_invented(self):
        named = self.saved('408277', '408360')
        self.assertEqual(len(cluster_items(named)), 1)
        self.assertEqual(history_event_id(cluster_items(named)[0]), 'event:ownership-transfer:다이렉트불리언')
        unnamed = self.saved('408444')[0]
        self.assertTrue(history_event_id(cluster_items([unnamed])[0]).startswith('event:article:'))

    def test_same_buyer_different_targets_not_merged(self):
        rows = [self.article('MBK, 日 기업 쇼핑…임대주택업체 인수 나서', f'히카리통신 등과 {target} 공개매수…비상장화 추진', i) for i, target in enumerate(['레오팔레스21', '네온하우징'])]
        self.assertEqual(len(cluster_items(rows)), 2)

    def test_historical_or_ambiguous_snippet_does_not_fill_generic_target(self):
        title = 'MBK, 임대주택업체 인수 추진'
        for snippet in ['지난해 레오팔레스21 공개매수', '레오팔레스21 공개매수 및 네온하우징 공개매수']:
            self.assertEqual(evidence_transaction_target(title, snippet), '')
        self.assertEqual(evidence_transaction_target('MBK, 네온하우징 인수 추진', '레오팔레스21 공개매수'), '')

    def test_category_and_predicate_fragments_are_not_entities(self):
        for name in ['딜러', '거래업체', '임대주택업체', '오르자', '확보해', '털고', '검증된']:
            self.assertEqual(clean_company_candidate(name), '')
        self.assertEqual(clean_company_candidate('미래에셋증권'), '미래에셋증권')
        self.assertEqual(clean_company_candidate('Direct Bullion'), 'Direct Bullion')

    def test_quoted_equity_target_outweighs_snippet_commentary(self):
        row = self.article("카카오게임즈, 캐주얼 게임사 '미투온' 지분 39.6% 980억에 인수", '이번 인수는 사업성과 수익성이 검증된 인수합병 전략을 실행한 첫 행보다.')
        self.assertEqual(row.item.metadata['transaction_party_roles']['target'], ['미투온'])
        self.assertTrue(issue_key(row).startswith('deal:미투온|카카오게임즈|'))

    def test_predicate_adjacent_to_action_does_not_replace_named_company(self):
        cases = [
            ('그래피, 491억에 레이 품었다…지분 26% 확보해 경영권 인수', '레이'),
            ('도시바, 키옥시아 주가 오르자 지분 일부 매각…3.6조 원 확보', '키옥시아'),
        ]
        for title, target in cases:
            row = self.article(title)
            self.assertEqual(row.item.metadata['transaction_party_roles']['target'], [target])
        row = self.article('[어바웃 G] 클리오 오너 2세 홍명하, 증여세 털고 지분 확대')
        self.assertEqual(history_event_id(cluster_items([row])[0]), 'event:governance:클리오:succession:홍명하')

    def test_compound_foreign_amount_is_one_complete_value(self):
        for text in ['2억3100만달러', '2억 3100만 달러', '2.31억 달러']:
            amounts = list(iter_foreign_currency_amounts(text))
            self.assertEqual(len(amounts), 1)
            self.assertEqual(amounts[0].value, Decimal(231000000))
            self.assertEqual(list(iter_korean_won_amounts(text)), [])
        self.assertEqual(list(iter_foreign_currency_amounts('1200만 파운드'))[0].currency, 'gbp')

    def test_saved_current_subsidiary_sale_can_recover_target(self):
        rows = self.saved('202609140937166840103111')
        self.assertEqual(len(rows), 1)
        self.assertEqual(history_event_id(cluster_items(rows)[0]), 'event:ownership-transfer:kt나스미디어')

    def test_saved_bilateral_negotiation_has_both_parties(self):
        row = self.saved('20260914500260')[0]
        self.assertIn('상상인', row.item.metadata['companies'])
        self.assertIn('KBI', row.item.metadata['companies'])
        self.assertEqual(issue_key(row), 'deal:kbi|상상인|acquisition')
        actual = self.article('상상인-KBI 인수 협상 최종 결렬…매각 무산됐다')
        self.assertIn('failed-deal', issue_key(actual))

    def test_saved_quoted_seed_round_uses_same_recipient(self):
        rows = self.saved('940536', '2026091517070005745', '2026091509312712849')
        self.assertEqual(len(rows), 3)
        self.assertEqual({issue_key(row) for row in rows}, {'funding:코로로직'})
        self.assertEqual(len(cluster_items(rows)), 1)
        self.assertEqual(history_event_id(cluster_items(rows)[0]), 'event:funding:코로로직:round:seed')
        other = self.article("AI 스타트업 네온바이오 '시드 투자' 유치", index=1)
        later = self.article("AI 스타트업 코로로직 '시리즈A 투자' 유치", index=2)
        self.assertEqual(len(cluster_items([*rows, other, later])), 3)

    def test_saved_ipo_abbreviation_resolves_to_evidenced_legal_name(self):
        short = self.saved('47665')[0]
        legal = self.article('영광와이케이엠씨, 코스닥 상장예비심사 승인', index=1)
        self.assertEqual(issue_key(short), issue_key(legal))
        self.assertEqual(history_event_id(cluster_items([short, legal])[0]), 'event:capital-market:영광와이케이엠씨:ipo')
        other = self.article('영광테크, 코스닥 상장예비심사 승인', index=2)
        self.assertEqual(len(cluster_items([short, legal, other])), 2)

    def test_named_target_survives_remaining_or_second_tranche_modifier(self):
        for modifier in ['잔여 지분', '나머지 주식', '2차 지분', '최종 주식을']:
            row = self.article(f'그래피, 레이 {modifier} 인수 완료…전체 거래 종결')
            self.assertEqual(row.item.metadata['transaction_party_roles'], {'buyer': ['그래피'], 'target': ['레이']})
            self.assertIn('레이', row.item.metadata['companies'])
            self.assertFalse(history_event_id(cluster_items([row])[0]).startswith('event:article:'))
            # Entity recovery does not override the independently inferred
            # minority/control taxonomy or force a prior acquisition alias.
            self.assertEqual(row.event_type, 'minority_equity')
        other = self.article('그래피, 네온바이오 잔여 지분 인수 완료…전체 거래 종결', index=1)
        self.assertEqual(len(cluster_items([row, other])), 2)

    def test_remaining_tranche_parser_does_not_capture_financing_prose(self):
        row = self.article('그래피, 잔여 인수 대금 마련 위해 차입 추진')
        self.assertNotIn('target', row.item.metadata.get('transaction_party_roles', {}))


if __name__ == '__main__':
    unittest.main()
