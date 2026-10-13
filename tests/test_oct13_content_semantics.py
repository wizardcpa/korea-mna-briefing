from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_semantics import is_self_tender_offer, is_owner_stake_tender_offer
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


class October13ContentSemanticsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        rows = json.loads((Path(__file__).parent / 'fixtures/oct13_content_raw.json').read_text(encoding='utf-8'))['items']
        raw = []
        for row in rows:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        cls.saved = [classify_item(item, cls.queries) for item in canonical]

    def article(self, title, snippet=''):
        item = NewsItem(title, 'https://example.com/article', 'example.com', raw_snippet=snippet, origin='naver_news')
        return classify_item(item, self.queries)

    def test_actual_ubs_rating_withdrawal_never_becomes_failed_deal(self):
        item = next(c for c in self.saved if 'UBS' in c.item.title)
        self.assertEqual((item.event_type, item.story_role, item.deal_status, item.control_effect),
                         ('non_deal', 'analysis', 'unknown', 'unknown'))
        self.assertFalse(is_relevant(item.item, item))
        full = self.article("[삼성바이오로직스, 폴리펩타이드 인수] UBS, 인수·피인수 양사 '매수' 철회…목표주가 동반 하향")
        self.assertEqual(full.deal_status, 'unknown')
        self.assertEqual(full.event_type, 'non_deal')

    def test_real_contract_failure_is_preserved_even_with_rating_background(self):
        for title in ('가람그룹, 누리제약 인수 계약 철회', '가람그룹, 누리제약 인수 완료…목표주가 상향 기대'):
            item = self.article(title, 'UBS가 매수 의견을 철회하고 목표주가를 하향했다.')
            self.assertEqual(item.event_type, 'mna')
            self.assertEqual(item.deal_status, 'failed' if '철회' in title else 'completed')

    def test_broker_price_labels_are_consistent_and_past_or_other_deals_do_not_bypass_filter(self):
        for label in ('목표주가', '목표가', '적정주가', '적정가'):
            title = f'다올證 "삼성SDI, SDC 지분 매각 효과…{label} 상향"'
            for snippet in (
                '지난해 삼성디스플레이 지분 매각을 완료했다.',
                '동원그룹이 HMM 인수 주관사를 선정했다.',
                'SDC 매각 가능성을 기업가치에 반영했다.',
            ):
                self.assertEqual(self.article(title, snippet).event_type, 'non_deal')

    def test_actual_seminar_cumulative_program_and_fundraising_are_not_deals(self):
        matched = [c for c in self.saved if any(x in c.item.title for x in ('이숲,', '청년창업', '소뱅,', '소프트뱅크,'))]
        self.assertEqual(len(matched), 4)
        for item in matched:
            with self.subTest(title=item.item.title):
                self.assertEqual(item.event_type, 'non_deal')
                self.assertEqual(item.deal_status, 'unknown')
                self.assertFalse(is_relevant(item.item, item))

    def test_employee_briefing_on_named_sale_is_not_a_promotional_seminar(self):
        rows = json.loads((Path(__file__).parent/'fixtures/sep15_collector_subset.json').read_text(encoding='utf8'))['items']
        row = next(row for row in rows if '0003789034' in row.get('url',''))
        row['published_at'] = datetime.fromisoformat(row['published_at'])
        item = classify_item(NewsItem(**row), self.queries)
        self.assertEqual(item.event_type, 'mna')
        self.assertTrue(is_relevant(item.item, item))

    def test_current_company_raise_is_not_lost_to_program_or_fund_background(self):
        for title, snippet in (
            ('가람AI, 데모데이에서 100억원 시리즈A 투자 유치', '창업 프로그램 참가기업 가람AI가 이번 투자를 유치했다.'),
            ('가람AI, 새봄펀드로부터 100억원 투자 유치', '새봄펀드는 기업 인수를 위한 신규 펀드 조성을 추진했다.'),
            ('가람AI, 이번 시리즈B 100억원 투자유치…누적 투자유치 200억원', '10년간 성장한 국내 스타트업이다.'),
            ('가람AI, 매각 세미나에서 누리기업 인수계약 체결', '경영권을 인수하는 계약을 체결했다.'),
        ):
            with self.subTest(title=title):
                item = self.article(title, snippet)
                self.assertNotEqual(item.event_type, 'non_deal')

    def test_fund_raising_keeps_a_named_current_deal_but_not_old_portfolio_history(self):
        named = self.article("VIG파트너스, 5호펀드 7000억 클로징…율곡 인수에 투입",
                             '조성 자금을 율곡 인수전 주관사 협의를 거쳐 경영권 인수에 투입한다.')
        self.assertEqual(named.event_type, 'mna')
        self.assertNotEqual(named.deal_status, 'completed')
        for title, snippet in (
            ('새봄파트너스, 1조원 블라인드펀드 결성', '2020년 누리제약 인수에 자금을 투입했다.'),
            ('새봄파트너스, 1조원 펀드 클로징…해외기업 인수에 투입', '해외 유망 기업을 물색한다.'),
            ('새봄파트너스, 1조원 펀드 클로징', '과거 율곡 인수에 투입한 펀드는 높은 성과를 냈다.'),
        ):
            self.assertEqual(self.article(title, snippet).event_type, 'non_deal')

    def test_raw_skyai_without_buyback_target_is_held_without_invented_roles(self):
        item = next(c for c in self.saved if '스카이AI' in c.item.title)
        self.assertEqual((item.event_type, item.deal_status, item.control_effect), ('review', 'review', 'unknown'))
        self.assertFalse(is_relevant(item.item, item))

    def test_explicit_self_tender_is_capital_action_not_external_takeover(self):
        title = '스카이AI, 포워드 인수 제안 거절하고 자사주 공개매수 추진'
        item = self.article(title, '스카이AI는 자사 보통주와 워런트를 최대 95% 재매입할 예정이다.')
        self.assertTrue(is_self_tender_offer(title, item.item.raw_snippet))
        self.assertEqual((item.event_type, item.deal_status, item.control_effect), ('governance', 'process', 'non_control'))
        external = self.article('가람그룹, 누리기업 경영권 인수 위한 공개매수 추진', '가람그룹은 자사주를 소각했다.')
        self.assertFalse(is_self_tender_offer(external.item.title, external.item.raw_snippet))
        self.assertEqual(external.event_type, 'mna')

    def test_six_actual_owner_tender_headlines_have_one_governance_meaning(self):
        items = [c for c in self.saved if '김동선' in c.item.title]
        self.assertEqual(len(items), 6)
        for item in items:
            with self.subTest(title=item.item.title):
                self.assertEqual((item.event_type, item.story_role, item.deal_status, item.control_effect),
                                 ('governance', 'status_update', 'process', 'unknown'))
                self.assertFalse(is_self_tender_offer(item.item.title, item.item.raw_snippet))
                self.assertTrue(is_relevant(item.item, item))

    def test_person_role_does_not_turn_external_takeover_into_owner_stake(self):
        for title, snippet in (
            ('김지훈 가람그룹 회장, 누리제약 공개매수로 경영권 인수', '회장은 개인 자금으로 지분 70%를 인수한다.'),
            ('가람그룹, 2000억원 공개매수…책임경영 강화', '김지훈 회장은 개인 자금을 출자했다.'),
            ('김지훈, 가람그룹 지분 19% 공개매수…경영권 분쟁', '김지훈 회장이 개인 자금을 투입한다.'),
        ):
            with self.subTest(title=title):
                self.assertFalse(is_owner_stake_tender_offer(title, snippet))

    def test_owner_tender_real_outcomes_and_hypotheticals_are_distinct(self):
        for outcome, status in [('완료', 'completed'), ('실패', 'failed'), ('완료 예정', 'process'), ('실패 우려', 'process')]:
            item = self.article('김지훈 가람그룹 사장, 지분 19% 공개매수 ' + outcome,
                                '개인 자금으로 지분 확대에 나섰다.')
            self.assertEqual(item.event_type, 'governance')
            self.assertEqual(item.deal_status, status)

    def test_stock_reaction_does_not_inherit_unrelated_merger_and_business_transfer(self):
        item = self.article('김동선 공개매수 첫날 … 주가 24% 치솟은 한화M&S',
                            '김동선 사장은 회사 합병, 분할, 중요자산 영업양도 계획이 없다고 밝혔다.')
        self.assertEqual(item.event_type, 'non_deal')
        self.assertEqual(item.control_effect, 'unknown')
        self.assertFalse(is_relevant(item.item, item))

    def test_actual_unconfirmed_stake_disposal_is_not_announced_control_transfer(self):
        item = next(c for c in self.saved if '스캐터랩' in c.item.title)
        self.assertEqual(item.event_type, 'mna')
        self.assertEqual((item.deal_status, item.control_effect), ('review', 'unknown'))
        self.assertNotEqual(item.stage, '확정 딜/공시')
        self.assertTrue(is_relevant(item.item, item))
        for title in ('가람그룹, 누리제약 인수 계약 체결…최종 가격은 확정된 것 없어',
                      '가람그룹, 누리제약 인수 완료…후속 합병은 정해진 것 없어'):
            classified = self.article(title)
            self.assertEqual(classified.event_type, 'mna')
            self.assertIn(classified.deal_status, {'signed', 'completed'})

    def test_actual_technology_and_label_disputes_do_not_replay_background_deals(self):
        items = [c for c in self.saved if '1513275' in c.item.url or '17917846201805321002' in c.item.url]
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertEqual((item.event_type, item.deal_status), ('non_deal', 'unknown'))
            self.assertFalse(is_relevant(item.item, item))
        for title, snippet in (
            ('가람그룹, 기술 탈취 의혹 속 누리제약 인수 계약 체결', ''),
            ('가람엔터, 레이블 갈등 끝에 자회사 지분 매각 결정', ''),
            ('가람엔터, 레이블과 갈등 수면 위', '회사는 이날 누리음악 지분 매각 계약을 체결했다.'),
        ):
            self.assertNotEqual(self.article(title, snippet).event_type, 'non_deal')

    def test_verified_foreign_issuer_is_not_unknown_and_english_names_are_not_nationalities(self):
        items = [c for c in self.saved if c.item.url.endswith(('421525', '421523'))]
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertEqual(item.geography, 'foreign')
        linked = self.article('삼성전자, TROOPS 경영권 인수 계약 체결')
        self.assertEqual(linked.geography, 'outbound')
        unknown = self.article('ZENTRA, VELORA 조건부 인수 계약')
        self.assertEqual(unknown.geography, 'unknown')

    def test_actual_minority_acquisition_closing_is_completed_but_future_close_is_not(self):
        item = next(c for c in self.saved if '202610121452563720103659' in c.item.url)
        self.assertEqual((item.event_type,item.deal_status,item.control_effect),
                         ('minority_equity','completed','non_control'))
        for suffix in ('종결 예정', '종결 앞둬', '종결 계획'):
            pending = self.article('프런티어PE, 아센디아 소수지분 인수 ' + suffix)
            self.assertNotEqual(pending.deal_status,'completed')

    def test_actual_subsidiary_stake_increase_does_not_inherit_parent_sale_control(self):
        item = next(c for c in self.saved if '20261012500586' in c.item.url)
        self.assertEqual((item.event_type,item.control_effect,item.deal_status),
                         ('minority_equity','unknown','announced'))
        self.assertTrue(is_relevant(item.item,item))
        completed = self.article(
            '가람그룹, 누리제약 지분 추가 인수 종결',
            '가람그룹은 자회사 누리제약 지분을 추가 취득했다.',
        )
        self.assertEqual(completed.deal_status, 'completed')
        for title, snippet in (
            ('가람그룹, 누리제약 지분 추가 인수…경영권 인수 계약 체결', '가람그룹은 자회사 누리제약 지분을 추가 취득했다.'),
            ('가람그룹, 새봄제약 경영권 인수 계약 체결', '자회사 누리제약 지분을 추가 확보했다.'),
            ('가람그룹, 새봄제약 지분 70% 인수', '과거 자회사 누리제약 지분을 추가 취득했다.'),
        ):
            current=self.article(title,snippet)
            self.assertEqual(current.event_type,'mna')
            self.assertEqual(current.control_effect,'control_transfer')


if __name__ == '__main__':
    unittest.main()
