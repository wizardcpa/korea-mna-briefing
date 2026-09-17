from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
import tempfile

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import resource_asset_transaction
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, evaluate_event_history, material_event_facts
from newsclipper.issues import cluster_items, issue_key, enforcement_cluster_key, cluster_event_id
from newsclipper.taxonomy import is_transaction_enforcement_coverage
from newsclipper.models import NewsItem


class September17IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet='', index=0, metadata=None, origin='naver_news'):
        return classify_item(NewsItem(
            title, f'https://example.org/sep17/{index}', 'example.org',
            datetime(2026, 9, 17, tzinfo=timezone.utc), snippet, origin,
            metadata or {},
        ), self.queries)

    def test_current_homeplus_sale_variants_have_one_identity(self):
        rows = [
            self.article('홈플러스 경영권 매각 재추진, 희망퇴직 등 정상화 방안도 검토', index=0),
            self.article('홈플러스 새 주인 찾기 본격화…이르면 이번주 티저레터 발송',
                         '홈플러스는 67개 매각할 예정이다. 마트사업부 매각을 추진한다.', 1),
            self.article('몸집 줄인 홈플러스 재매각…사업부·부동산 투트랙 승부수',
                         '홈플러스는 부동산을 덜어낸 본체인 대형마트 사업부 매각을 추진한다.', 2),
            self.article('홈플러스 매각 다시 닻 올린다…대형마트·부동산 투트랙',
                         '여기에 마트사업부 매각도 동시에 진행한다.', 3),
        ]
        for order in (rows, list(reversed(rows))):
            clusters = cluster_items(order)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(history_event_id(clusters[0]), 'event:alias:홈플러스매각|acquisition')

    def test_homeplus_independent_property_and_express_sales_stay_separate(self):
        titles = [
            '홈플러스, 경영권 매각 재추진',
            '홈플러스 영등포점 부동산 매각 추진',
            '홈플러스익스프레스, NS홈쇼핑에 매각 완료',
        ]
        rows = [self.article(title, index=i) for i, title in enumerate(titles)]
        self.assertEqual(len(cluster_items(rows)), 3)
        for row in rows[1:]:
            self.assertNotIn('홈플러스매각', issue_key(row))
        buyer = self.article('홈플러스, 새빛물류 인수 우선협상대상자 선정', index=3)
        self.assertNotIn('홈플러스매각', issue_key(buyer))
        self.assertEqual(len(cluster_items([rows[0], buyer])), 2)

    def test_asset_sentence_fragments_do_not_become_company_sale_subjects(self):
        for snippet in [
            '홈플러스는 67개 매각할 예정이다. 마트사업부 매각을 추진한다.',
            '부동산을 덜어낸 본체인 대형마트 사업부 매각을 추진한다.',
            '여기에 마트사업부 매각도 동시에 진행한다.',
        ]:
            row = self.article('홈플러스 새 주인 찾기 본격화', snippet)
            event_id = history_event_id(cluster_items([row])[0])
            self.assertEqual(event_id, 'event:alias:홈플러스매각|acquisition')

    def test_solar_stake_uses_evidenced_project_despite_unit_and_headline_variation(self):
        titles = [
            '네이버, 216㎿ 규모 거린에너지 태양광 사업 지분 투자',
            '네이버, 거린에너지 216MW 태양광에 지분 투자…AI 데이터센터 전력 확보',
            '네이버, 거린에너지와 MOU…진도 216MW 태양광 사업 지분 투자',
            '네이버, 진도그린태양광 프로젝트 일부 지분 인수 추진',
        ]
        rows = [self.article(title, '프로젝트 일부 지분 투자와 장기 PPA를 추진한다.', i)
                for i, title in enumerate(titles)]
        for order in (rows, list(reversed(rows))):
            clusters = cluster_items(order)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(history_event_id(clusters[0]),
                             'event:alias:네이버진도그린태양광|strategic-stake')

    def test_other_project_capacity_buyer_or_ppa_is_not_the_jindo_stake(self):
        original = self.article('네이버, 거린에너지 216MW 태양광에 지분 투자', index=0)
        titles = [
            '네이버, 거린에너지 120MW 태양광에 지분 투자',
            '네이버, 거린에너지 해남 216MW 태양광에 지분 투자',
            '카카오, 거린에너지 216MW 태양광에 지분 투자',
            '네이버, 거린에너지 216MW 태양광 PPA 체결',
            '네이버, 지난해 거린에너지 216MW 태양광 지분 투자 회고',
        ]
        for index, title in enumerate(titles, start=1):
            other = self.article(title, index=index)
            self.assertNotIn('네이버진도그린태양광', issue_key(other))
            self.assertEqual(len(cluster_items([original, other])), 2, title)

    def test_kyobo_merger_legal_and_short_names_match(self):
        short = self.article('교보생명, 라이프플래닛 흡수합병 결정', index=0)
        legal = self.article(
            '교보생명보험 - 주요사항보고서(회사합병결정)', index=1, origin='dart',
            metadata={'corp_name': '교보생명보험', 'transaction_type': 'merger',
                      'transaction_parties': ['교보생명보험', '교보라이프플래닛생명보험'],
                      'transaction_party_roles': {'surviving_company': ['교보생명보험'],
                                                  'dissolving_company': ['교보라이프플래닛생명보험']}})
        clusters = cluster_items([short, legal])
        self.assertEqual(len(clusters), 1)
        self.assertIn('교보라이프플래닛생명', history_event_id(clusters[0]))
        self.assertIn('교보생명', history_event_id(clusters[0]))

    def test_ipo_registration_submission_uses_issuer_identity(self):
        rows = [
            self.article("'지구데이터 인텔리전스' 다비오, 증권신고서 제출…IPO 본격화", index=0),
            self.article('다비오, 증권신고서 제출…기술특례로 코스닥 상장 추진', index=1),
            self.article('다비오, 코스닥 상장예비심사 승인', index=2),
        ]
        self.assertEqual({issue_key(row) for row in rows}, {'capital-market:다비오:ipo'})
        self.assertEqual(len(cluster_items(rows)), 1)
        bond = self.article('다비오, 회사채 증권신고서 제출', index=3)
        self.assertNotEqual(issue_key(bond), 'capital-market:다비오:ipo')

    def test_named_resource_asset_has_stable_owner_and_basin_identity(self):
        title = '포스코인터, 美 셰일가스 자산 인수…7500억원 투입으로 천연가스 밸류체인 강화'
        snippet = ('16일 업계에 따르면 포스코인터내셔널은 14일 미국 에너지 탐사·생산 기업인 '
                   '코드에너지의 자회사가 보유한 셰일가스 자산을 100% 인수하는 내용의 본계약을 체결했다. '
                   '펜실베니아주 마르셀루스 분지에 있는 비운영 자산이다.')
        row = self.article(title, snippet)
        roles = row.item.metadata['transaction_party_roles']
        self.assertEqual(roles['seller_parent'], ['코드에너지'])
        self.assertNotIn('seller', roles)
        self.assertEqual(row.item.metadata['target_country'], 'US')
        event_id = history_event_id(cluster_items([row])[0])
        self.assertEqual(event_id, 'event:ownership-transfer:코드에너지자회사미국마르셀루스분지셰일가스자산')
        other = self.article(title, snippet.replace('마르셀루스', '헤인즈빌'), 1)
        self.assertEqual(len(cluster_items([row, other])), 2)

    def test_resource_asset_requires_current_named_ownership_and_location(self):
        title = '포스코인터, 美 셰일가스 자산 인수'
        snippet = ('포스코인터내셔널은 코드에너지의 자회사가 보유한 셰일가스 자산을 100% 인수하는 내용의 본계약을 체결했다. '
                   '마르셀루스 분지에 위치한다.')
        self.assertTrue(resource_asset_transaction(title, snippet))
        for invalid in [snippet.replace('마르셀루스 분지', '미국'),
                        '지난해 ' + snippet,
                        snippet.replace('코드에너지의 자회사가 보유한', '다양한 기업이 보유한'),
                        snippet.replace('체결했다', '검토 중이다')]:
            self.assertEqual(resource_asset_transaction(title, invalid), {})

    def test_resource_asset_contract_must_name_the_headline_buyer(self):
        title = '포스코인터, 美 셰일가스 자산 인수'
        contract = ('에버그린의 자회사가 보유한 셰일가스 자산을 인수하는 본계약을 체결했다. '
                    '이 자산은 애팔래치안 분지에 있다.')
        for prefix in [
            '포스코인터는 구체적인 인수 대상을 공개하지 않았다. 한편 다른기업은 ',
            '포스코인터는 구체적인 인수 대상을 공개하지 않았고 다른기업은 ',
            '다른기업은 ',
            '',
        ]:
            snippet = prefix + contract
            self.assertEqual(resource_asset_transaction(title, snippet), {})
            row = self.article(title, snippet)
            self.assertNotIn('asset', row.item.metadata)
            self.assertNotIn('target_country', row.item.metadata)
        self.assertTrue(resource_asset_transaction(title, '포스코인터내셔널은 ' + contract))

    def test_resource_asset_rejects_denied_conditional_contract_and_another_asset_location(self):
        title = '포스코인터, 美 셰일가스 자산 인수'
        contract = ('포스코인터내셔널은 코드에너지의 자회사가 보유한 셰일가스 자산을 '
                    '100% 인수하는 내용의 본계약을 체결했다.')
        location = ' 해당 자산은 마르셀루스 분지에 있다.'
        self.assertTrue(resource_asset_transaction(title, contract + location))
        for snippet in [
            contract.replace('체결했다', '체결한 사실이 없다고 밝혔다') + location,
            contract.replace('체결했다', '체결하면 생산량을 늘릴 계획이다') + location,
            contract.replace('체결했다', '체결했다는 보도를 부인했다') + location,
            contract + ' 한편 다른기업이 보유한 자산은 애팔래치안 분지에 있다.',
            contract + ' 인수 조건은 공개하지 않았다. 다른 자산은 애팔래치안 분지에 있다.',
        ]:
            self.assertEqual(resource_asset_transaction(title, snippet), {})
            self.assertNotIn('asset', self.article(title, snippet).item.metadata)

    def test_same_hyundai_reorganization_analysis_merges_but_family_gift_does_not(self):
        payload = json.loads((Path(__file__).parent / 'fixtures/sep17_governance_coverage.json')
                             .read_text(encoding='utf-8'))
        rows = []
        for index, marker in enumerate(['1313914', '144520']):
            observations = [row for row in payload['items'] if marker in row['url']]
            self.assertTrue(observations)
            snippets = ' '.join(dict.fromkeys(row['raw_snippet'] for row in observations))
            rows.append(self.article(observations[0]['title'], snippets, index))
        self.assertEqual({row.event_type for row in rows}, {'governance'})
        self.assertEqual({row.story_role for row in rows}, {'analysis'})
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), 'event:alias:현대홈쇼핑분할합병|governance-analysis')
        gift = self.article('현대지에프홀딩스 오너 2세 지분 증여…승계 지배구조 변화',
                            '장남에게 지분 5%를 증여했다. 올해 증여로 지분율이 10%로 상승했다.', 2)
        dividend = self.article('현대지에프홀딩스, 주당 500원 현금배당 결정',
                                '이사회가 중간배당을 결정했다.', 3)
        self.assertEqual(len(cluster_items([*rows, gift, dividend])), 3)

    def test_repeated_reorganization_analysis_is_suppressed_across_dates_but_milestones_survive(self):
        title = '현대百 지배구조 개편 막바지 최대 변수는'
        snippet = ('요건 충족 기한까지 방미통위 승인과 분할등기, 합병 작업을 마쳐야 한다. '
                   '분할 이후에도 합병을 위한 채권자 이의제출 기간을 보내야 한다.')
        original = self.article(title, snippet, index=0)
        repeated = self.article('현대百 지배구조 개편, 남은 변수는', snippet, index=1)
        repeated.item.published_at += timedelta(days=1)
        cluster = cluster_items([original])[0]
        key = history_event_id(cluster)
        self.assertEqual(history_event_id(cluster_items([repeated])[0]), key)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            ledger.write_text(json.dumps({'version': 1, 'events': {key: {
                'facts': sorted(material_event_facts(cluster)), 'facts_schema_version': 4,
                'first_seen': original.item.published_at.isoformat(),
                'last_seen': original.item.published_at.isoformat(),
                'last_sent': original.item.published_at.isoformat(),
            }}}, ensure_ascii=False), encoding='utf-8')
            display, statuses, _ = evaluate_event_history([repeated], ledger,
                                                          as_of=repeated.item.published_at)
            self.assertEqual(display, [])
            self.assertEqual(statuses[key], 'unchanged')
            for index, milestone in enumerate([
                '현대홈쇼핑, 인적분할 방미통위 승인',
                '현대지에프홀딩스, 현대홈쇼핑 투자부문 흡수합병 완료',
            ], start=2):
                row = self.article(milestone, index=index)
                current_key = history_event_id(cluster_items([row])[0])
                self.assertNotEqual(current_key, key)
                self.assertIn(current_key, evaluate_event_history([row], ledger,
                              as_of=repeated.item.published_at)[0])

    def enforcement_rows(self):
        raw = json.loads((Path(__file__).parent / 'fixtures/sep17_enforcement_raw.json')
                         .read_text(encoding='utf-8'))['items']
        rows = []
        for url in dict.fromkeys(row['url'] for row in raw):
            values = dict(next(row for row in raw if row['url'] == url))
            values['metadata'] = dict(values['metadata'])
            values['published_at'] = datetime.fromisoformat(values['published_at'])
            values['raw_snippet'] = ' '.join(dict.fromkeys(
                row['raw_snippet'] for row in raw if row['url'] == url))
            row = classify_item(NewsItem(**values), self.queries)
            if is_transaction_enforcement_coverage(row.item.title, row.item.raw_snippet):
                rows.append(row)
        return rows

    def test_saved_enforcement_release_is_one_batch_including_next_morning_coverage(self):
        rows = self.enforcement_rows()
        self.assertEqual(len(rows), 16)
        expected = 'enforcement:ssc:2026-09-16:insider-information:meeting-16:cases-4'
        for order in (rows, list(reversed(rows))):
            clusters = cluster_items(order)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(enforcement_cluster_key(clusters[0].items), expected)
            self.assertEqual(cluster_event_id(clusters[0]), expected)
        # Seven independently displayed cards in the first full replay, plus
        # their existing related reports, must also merge without an excluded
        # article acting as a hidden bridge.
        selected_urls = ('AKR202609161777', 'LJ4U7N', '2006439', '64465', '20260917000045',
                         '84857', '2626442', '20260916181806474', '408954',
                         '2026091618144802891', '202609161846335337', '1691348')
        selected = [row for row in rows if any(marker in row.item.url for marker in selected_urls)]
        self.assertEqual(len(selected), 12)
        self.assertEqual(len(cluster_items(selected)), 1)

    def test_enforcement_other_dates_rounds_agencies_and_content_remain_separate(self):
        rows = self.enforcement_rows()
        anchor = next(row for row in rows if '2626442' in row.item.url)
        alternate_cases = [
            (anchor.item.title.replace('4건', '5건'), anchor.item.raw_snippet.replace('4건', '5건'), 0),
            (anchor.item.title, anchor.item.raw_snippet.replace('16일', '17일').replace('제16차', '제17차'), 1),
            (anchor.item.title, anchor.item.raw_snippet.replace('16일', '8월16일'), 0),
            ('금감원, 미공개정보 이용 4건 검찰 고발',
             anchor.item.raw_snippet.replace('증권선물위원회', '금융감독원').replace('증선위', '금감원'), 0),
            ('증선위, 미공개정보 이용 4건 검찰 고발',
             '증권선물위원회는 16일 제16차 정례회의에서 제약사의 임상실패와 신약허가, '
             '제조업체의 실적부진 등 미공개정보 이용 4건을 검찰에 고발했다.', 0),
        ]
        for index, (title, snippet, days) in enumerate(alternate_cases, start=100):
            other = self.article(title, snippet, index)
            other.item.published_at = anchor.item.published_at + timedelta(days=days)
            self.assertEqual(len(cluster_items([anchor, other])), 2, (title, snippet))

    def test_short_enforcement_case_cannot_bridge_two_announcements(self):
        rows = self.enforcement_rows()
        anchor = next(row for row in rows if '2006439' in row.item.url)
        second = self.article(anchor.item.title, anchor.item.raw_snippet.replace('제16차', '제17차'), 100)
        second.item.published_at = anchor.item.published_at
        support = next(row for row in rows if '4435255' in row.item.url)
        # Remove a meeting identifier from a short, ambiguous synopsis. It
        # describes overlapping cases, but cannot choose between two batches.
        support.item.raw_snippet = support.item.raw_snippet.replace('제16차', '')
        self.assertEqual(len(cluster_items([anchor, second, support])), 3)


if __name__ == '__main__':
    unittest.main()
