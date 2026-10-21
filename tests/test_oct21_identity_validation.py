import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    business_unit_transaction_evidence,
    governance_succession_evidence,
    headline_primary_transaction_clause,
    headline_primary_transaction_target,
    is_plausible_transaction_entity,
    parent_absorption_parties,
)
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_key, transaction_scope_conflict
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight


def saved_oct21_items(card_term):
    fixture = json.loads((Path(__file__).parent / 'fixtures/oct21_identity_observations.json').read_text(encoding='utf-8'))
    urls = {url for card in fixture['actual_cards'] if card_term in card['title'] for url in card['urls']}
    observations = []
    for source in fixture['observations']:
        if source['url'] not in urls:
            continue
        row = dict(source)
        row['published_at'] = datetime.fromisoformat(row['published_at']) if row.get('published_at') else None
        observations.append(NewsItem(**row))
    items, _ = _coalesce_recent_canonical_items(observations)
    for item in items:
        item.title = fixture['restored_titles'].get(item.url, item.title)
    return [classify_item(item, load_queries()) for item in items]


class Oct21IdentityValidationTests(unittest.TestCase):
    def article(self, title, snippet='', index=0):
        return classify_item(NewsItem(
            title=title, raw_snippet=snippet, url=f'https://example.com/oct21/{index}',
            source='example.com', origin='naver_news',
            published_at=datetime.fromisoformat('2026-10-20T12:00:00+09:00'),
        ), load_queries())

    def test_mixed_target_scope_is_consistent_across_new_word_orders(self):
        titles = (
            '다우키움·CJ 컨소시엄, 중앙일보 인수 우협 선정…JTBC 매각 공고는 11월로 연기',
            '중앙일보 우협대상자 다우키움 선정... JTBC 매각은 11월로 연기',
            '중앙일보는 다우키움 우선협상 속도... JTBC는 매각 공고 11월로 연기',
            '다우키움·CJ, 중앙일보 인수 우선협상대상자 선정…신세계도 동참',
            '신세계, CJ와 중앙일보 인수 공식화···JTBC 매각은 내달로 연기',
            "중앙일보 인수전 '범삼성가' 세 결집…신세계, CJ 우협 팀에 지분 참전",
        )
        items = [self.article(t, index=i) for i, t in enumerate(titles)]
        for item in items:
            self.assertEqual(headline_primary_transaction_target(item.item.title), '중앙일보')
            self.assertEqual(item.item.metadata['transaction_party_roles']['target'], ['중앙일보'])
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), 'event:ownership-transfer:중앙일보')
        standalone = self.article('JTBC는 매각 공고 다음 달로 연기', index=9)
        self.assertEqual(headline_primary_transaction_target(standalone.item.title), 'JTBC')
        self.assertEqual(len(cluster_items([*items, standalone])), 2)

    def test_new_company_names_and_independent_sale_are_not_merged(self):
        primary = self.article('새봄그룹·푸른투자, 한빛출판 인수 우협대상자 선정…달빛방송은 매각 공고 연기', index=1)
        related = self.article('한빛출판은 새봄그룹 우선협상 속도... 달빛방송 매각은 내달로', index=2)
        independent = self.article('달빛방송은 매각 공고 연기', index=3)
        self.assertEqual(headline_primary_transaction_target(primary.item.title), '한빛출판')
        self.assertEqual(len(cluster_items([primary, related])), 1)
        self.assertEqual(len(cluster_items([primary, related, independent])), 2)
        ordinary = '새봄그룹, 한빛출판 인수…콘텐츠 사업 강화'
        self.assertEqual(headline_primary_transaction_clause(ordinary), ordinary)
        # A bidder's negotiation team is not the company being acquired.
        bidder_team = "한빛출판 인수전 '투자 연합' 결집…새봄그룹, 푸른투자 우협 팀에 참여"
        self.assertEqual(headline_primary_transaction_target(bidder_team), '한빛출판')

    def test_person_led_headline_recovers_only_the_named_traded_company(self):
        title = "'이병철이 세운 중앙일보' 손자 이재현·외손녀 정유경 인수 나섰다"
        snippet = '앞서 중앙일보 매각 주관사인 삼일회계법인은 다우키움·CJ 컨소시엄을 우선협상대상자로 선정했다.'
        item = self.article(title, snippet)
        self.assertEqual(headline_primary_transaction_target(title, snippet), '중앙일보')
        self.assertNotIn('정유경', item.item.metadata['companies'])
        self.assertEqual(history_event_id(cluster_items([item])[0]), 'event:ownership-transfer:중앙일보')
        self.assertFalse(is_plausible_transaction_entity('박민수', title='외손자 박민수 인수 나섰다'))
        self.assertEqual(headline_primary_transaction_target('외손자 박민수 인수 나섰다', '다른 사례로 새봄출판 매각 주관사를 선정했다.'), '')
        # A separately evidenced personal stake buyer remains a valid actor.
        self.assertTrue(is_plausible_transaction_entity('김동선', title='김동선 한화M&S 사장, 지분 19% 공개매수'))

    def test_succession_company_and_recipient_are_separate_roles(self):
        snippet = '푸른기술은 창업주 박민수 회장이 이도윤 대표를 양자로 입양하고 주식 10%를 증여했다고 밝혔다.'
        named = self.article('박민수 푸른기술 회장, 이도윤 대표 양자 입양 후 지분 승계', snippet, 1)
        anonymous = self.article('푸른기술 창업주, 전문경영인 양자 입양···지분 10% 증여, 승계 본격화', snippet, 2)
        self.assertEqual(named.item.metadata['companies'], ['푸른기술'])
        self.assertEqual(anonymous.item.metadata['companies'], ['푸른기술'])
        evidence = governance_succession_evidence(named.item.title, snippet)
        self.assertEqual(evidence['company'], '푸른기술')
        self.assertEqual(evidence['recipient'], '이도윤')
        self.assertEqual(len(cluster_items([named, anonymous])), 1)
        other = self.article('박민수 푸른기술 회장, 최서준 대표에 지분 5% 증여…양자 승계', '푸른기술은 최서준 대표에 주식 5%를 증여했다.', 3)
        self.assertTrue(transaction_scope_conflict(named, other))
        self.assertEqual(len(cluster_items([named, other])), 2)
        another_donor = self.article('김서현 푸른기술 회장, 이도윤 대표에 지분 5% 증여…양자 승계',
                                     '푸른기술 김서현 회장이 이도윤 대표에게 주식 5%를 증여했다.', 4)
        separated = run_daily_preflight([named, another_donor]).clusters
        self.assertEqual(len(separated), 2)
        self.assertEqual(len({history_event_id(c) for c in separated}), 2)

    def test_unpunctuated_priced_unit_transfer_ignores_union_prose(self):
        title = '현대로템 방산 수직계열화 완성 현대위아 특수사업 3584억 인수'
        snippet = '현대위아 특수사업부는 K2 전차를 생산한다. 현대위아 노조는 특수사업부 매각을 반대해 왔다.'
        evidence = business_unit_transaction_evidence(title, snippet)
        self.assertEqual((evidence['seller'], evidence['buyer']), ('현대위아', '현대로템'))
        first = self.article(title, snippet, 1)
        second = self.article('현대로템, 현대위아 특수사업부 3584억원에 인수', snippet, 2)
        self.assertEqual(len(cluster_items([first, second])), 1)
        other = self.article('현대로템 철도 경쟁력 강화 현대위아 철도사업부 3584억 인수', index=3)
        self.assertTrue(transaction_scope_conflict(first, other))
        self.assertEqual(len(cluster_items([first, second, other])), 2)

    def test_parent_absorption_binds_only_own_parent(self):
        self.assertEqual(parent_absorption_parties('마뗑킴, 모회사 하고하우스 흡수합병…상장 추진'), ('마뗑킴', '하고하우스'))
        for title in ('푸른기술, 경쟁사 모회사 새봄홀딩스 흡수합병', '푸른기술, 모회사 새봄홀딩스 흡수합병…SPAC 역합병', '푸른기술, 모회사 새봄홀딩스 흡수합병…신규 인수 후 합병'):
            self.assertIsNone(parent_absorption_parties(title))

    def test_actual_ceragem_all_43_sources_including_held_are_one_succession(self):
        items = saved_oct21_items('세라젬')
        self.assertEqual(len(items), 43)
        result = run_daily_preflight(items)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 43)
        self.assertEqual(history_event_id(result.clusters[0]), 'event:governance:세라젬:succession:이환성|이경수')

    def test_actual_central_deal_and_standalone_jtbc_keep_distinct_targets(self):
        items = saved_oct21_items('중앙일보')
        result = run_daily_preflight(items)
        by_id = {history_event_id(c):c for c in result.clusters}
        self.assertIn('event:ownership-transfer:중앙일보', by_id)
        central = by_id['event:ownership-transfer:중앙일보']
        for needle in ('105064','322926','189558','754180','202610201442016782923c501012'):
            self.assertTrue(any(needle in i.item.url for i in central.items), needle)
        for other in result.clusters:
            if other is central:
                continue
            self.assertNotIn('중앙일보', headline_primary_transaction_clause(other.representative.item.title).split('…')[0])
        self.assertTrue(any('신세계' in i.item.title for i in central.items))


if __name__ == '__main__':
    unittest.main()
