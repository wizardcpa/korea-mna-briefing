from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    clean_company_candidate, editorial_transaction_subject, target_led_tender_parties,
)
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import (
    bidder_withdrawal_event_key, cluster_items, issue_key,
    transaction_scope_conflict,
)
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight


class September18IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        raw = json.loads((Path(__file__).parent / 'fixtures/sep18_identity_raw.json').read_text(encoding='utf-8'))
        cls.rows = []
        for row in raw['items']:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            cls.rows.append(classify_item(NewsItem(**row), cls.queries))

    def actual(self, text):
        return deepcopy([row for row in self.rows if text in row.item.title])

    def article(self, title, snippet='', metadata=None, origin='naver_news', index=0):
        return classify_item(NewsItem(title, f'https://example.test/{index}', 'example.test',
            datetime(2026, 9, 18, tzinfo=timezone.utc), snippet, origin, metadata or {}), self.queries)

    def test_actual_homeplus_five_cards_become_one_sale_process(self):
        rows = self.actual('홈플러스')
        self.assertEqual(len(rows), 21)
        # Verify every source identity, not merely the visible-card count:
        # held or previously delivered sources must have the same owner too.
        self.assertEqual({issue_key(row) for row in rows}, {'alias:홈플러스매각|acquisition'})
        for order in (rows, list(reversed(rows))):
            clusters = cluster_items(order)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(history_event_id(clusters[0]), 'event:alias:홈플러스매각|acquisition')
        preflight = run_daily_preflight(rows)
        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(len(preflight.clusters[0].items), 21)

    def test_property_only_express_sale_and_homeplus_as_buyer_stay_separate(self):
        titles = [
            '홈플러스, 대형마트·온라인 잔존 사업 통매각 착수',
            '홈플러스 영등포점 부동산 매각 추진',
            '홈플러스익스프레스, NS홈쇼핑에 매각 완료',
            '홈플러스, 새빛물류 인수 우선협상대상자 선정',
            '홈플러스, 온라인 사업부만 매각 추진',
        ]
        rows = [self.article(title, index=index) for index, title in enumerate(titles)]
        self.assertEqual(len(cluster_items(rows)), 5)
        for row in rows[1:]:
            self.assertNotIn('홈플러스매각', issue_key(row))
        online_only_after_store_sale = self.article(
            '홈플러스, 67개 점포 매각 뒤 온라인 사업부만 별도 매각 추진', index=6,
        )
        self.assertNotIn('홈플러스매각', issue_key(online_only_after_store_sale))

    def test_company_labels_and_counted_assets_are_not_companies(self):
        for value in ('본사', '대형마트', '19개점', '67개점', '19곳', '자가점포', '나섰고'):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), '')
        for value in ('STX', '범한산업', '11번가'):
            self.assertEqual(clean_company_candidate(value), value)

    def test_actual_oasis_brand_legal_shorthand_funding_is_one_card(self):
        rows = self.actual('오아시스')
        self.assertEqual(len(rows), 3)
        self.assertEqual({issue_key(row) for row in rows}, {'funding:오아시스마켓'})
        self.assertEqual(len(run_daily_preflight(rows).clusters), 1)

    def test_retailer_shorthand_does_not_alias_the_activist_fund(self):
        retailer = self.article('오아시스, 토스서 300억원 투자 유치…커머스 협력',
                                '토스와 신선식품 새벽배송 협력을 추진한다.', index=1)
        fund = self.article('오아시스, 니덱 지분 8% 인수…행동주의 투자', index=2)
        self.assertEqual(issue_key(retailer), 'funding:오아시스마켓')
        self.assertNotIn('오아시스마켓', issue_key(fund))
        self.assertEqual(len(cluster_items([retailer, fund])), 2)

    def test_actual_dart_different_targets_survive_final_fallback(self):
        rows = self.actual('모티브링크')
        self.assertEqual(len(rows), 2)
        self.assertTrue(transaction_scope_conflict(*rows))
        self.assertEqual(len(cluster_items(rows)), 2)
        final = run_daily_preflight(rows)
        self.assertEqual(len(final.clusters), 2)
        targets = [{i.item.metadata['transaction_material_fields']['target'] for i in c.items}
                   for c in final.clusters]
        self.assertTrue(all(len(target) == 1 for target in targets))

    def test_targetless_same_issuer_report_cannot_bridge_two_targets(self):
        rows = self.actual('모티브링크')
        bridge = self.article(rows[0].item.title, metadata={'corp_code':'00367400',
            'receipt_no':'20260917900999', 'companies':['모티브링크']}, origin='dart', index=3)
        for order in (rows + [bridge], [bridge] + list(reversed(rows))):
            final = run_daily_preflight(order)
            for cluster in final.clusters:
                targets = {i.item.metadata.get('transaction_material_fields',{}).get('target') for i in cluster.items}
                targets.discard(None)
                self.assertLessEqual(len(targets), 1)

    def test_same_target_correction_remains_one_event(self):
        row = self.actual('모티브링크')[0]
        correction = deepcopy(row)
        correction.item.url += '&correction=1'
        correction.item.title = correction.item.title.replace(' - ', ' - [기재정정]')
        correction.item.metadata['dart_is_correction'] = True
        correction.item.metadata['dart_original_receipt_no'] = row.item.metadata['receipt_no']
        correction.item.metadata['receipt_no'] = '20260918900001'
        correction.item.metadata['transaction_material_fields']['transaction_amount'] = '9000000000'
        self.assertEqual(len(run_daily_preflight([row, correction]).clusters), 1)

    def test_actual_stx_new_owner_grammar_binds_target_and_buyer(self):
        rows = self.actual('STX 새 주인')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].item.metadata['transaction_party_roles'], {'buyer':['범한산업'], 'target':['STX']})
        self.assertIn('STX', rows[0].item.metadata['companies'])
        self.assertNotIn('나섰고', rows[0].item.metadata['companies'])
        self.assertEqual(history_event_id(cluster_items(rows)[0]), 'event:ownership-transfer:stx')

    def test_actual_target_led_tender_result_names_target_not_bidder_side(self):
        row = self.actual('가비아, 맥쿼리측')[0]
        self.assertEqual(row.item.metadata['transaction_party_roles'], {'buyer':['맥쿼리'], 'target':['가비아']})
        self.assertEqual(history_event_id(cluster_items([row])[0]), 'event:ownership-transfer:가비아')
        self.assertNotIn('맥쿼리측', row.item.metadata['companies'])
        self.assertEqual(clean_company_candidate('측량솔루션'), '측량솔루션')
        other = self.article('가비아, 맥쿼리측 공개매수 실패',
                             '맥쿼리는 다른 회사인 서광 공개매수를 추진했다.')
        self.assertIsNone(target_led_tender_parties(other.item.title, other.item.raw_snippet))
        buyer_first = self.article('맥쿼리, 가비아 공개매수 실패', '맥쿼리가 가비아 공개매수를 진행했다.')
        self.assertEqual(buyer_first.item.metadata['transaction_party_roles'], {'buyer':['맥쿼리'], 'target':['가비아']})

    def test_actual_series_subject_survives_but_adjective_is_not_company(self):
        row = self.actual('세종메디칼 미스터리')[0]
        self.assertEqual(row.item.metadata['transaction_party_roles']['target'], ['세종메디칼'])
        self.assertEqual((row.event_type, row.story_role), ('governance', 'analysis'))
        self.assertEqual(history_event_id(cluster_items([row])[0]), 'event:governance-analysis:세종메디칼:2026-09-17')
        self.assertNotIn('수상한', row.item.metadata['companies'])
        self.assertEqual(clean_company_candidate('수상한고양이'), '수상한고양이')
        for title, snippet in (
            ('[기업 미스터리] 수상한 경영권 매각', '기업의 경영권 매각을 분석했다.'),
            ('[세종메디칼 미스터리] 제넨셀 경영권 매각', '세종메디칼과 제넨셀의 거래다.'),
            ('[세종메디칼 미스터리] 수상한 경영권 매각', '한빛의 거래만 다룬다.'),
        ):
            self.assertEqual(editorial_transaction_subject(title, snippet), '')

    def test_actual_naver_withdrawal_headlines_do_not_join_uber_parent_acquisition(self):
        rows = self.actual('네이버')
        expected = 'bidder-withdrawal:네이버|우아한형제들:acquisition'
        self.assertGreater(len(rows), 30)
        for row in rows:
            with self.subTest(title=row.item.title):
                self.assertEqual(bidder_withdrawal_event_key(row), expected)
        uber = self.article('우버, 딜리버리히어로 인수…배민 기업결합 심사',
                            '네이버는 배민 지분 투자를 철회했다.', index=98)
        clusters = cluster_items(rows + [uber])
        self.assertEqual(len(clusters), 2)
        self.assertTrue(any(c.key == expected for c in clusters))
        final = run_daily_preflight(rows + [uber])
        self.assertEqual(len(final.clusters), 2)

    def test_other_bidder_and_conditional_withdrawal_are_not_same_event(self):
        for title in ('네이버, 배민 인수 철회하면 우버 단독 협상',
                      '네이버, 지난해 배민 인수 철회했던 이유',
                      '네이버, 배민 인수 철회하지 않는다',
                      '네이버, 배민 인수 철회설 부인',
                      '네이버, 배민 인수 철회 요구',
                      '네이버, 배민 인수 철회 가능성'):
            self.assertEqual(bidder_withdrawal_event_key(self.article(title)), '')
        first = self.article('네이버, 배민 인수 철회', index=1)
        second = self.article('카카오, 배민 인수 철회', index=2)
        self.assertNotEqual(bidder_withdrawal_event_key(first), bidder_withdrawal_event_key(second))
        self.assertEqual(len(run_daily_preflight([first, second]).clusters), 2)


if __name__ == '__main__':
    unittest.main()
