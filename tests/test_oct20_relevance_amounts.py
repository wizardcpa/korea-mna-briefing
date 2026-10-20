from __future__ import annotations

import json
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from newsclipper.amounts import (
    iter_korean_won_amounts, korean_won_amounts_compatible,
    parse_funding_amount_fact, parse_korean_won_amount,
)
from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _funding_material_amount_discriminators, _material_additions,
    material_event_facts,
)
from newsclipper.event_semantics import (
    has_ambiguous_rejected_bid_and_tender, is_self_tender_offer,
    is_transaction_education_event,
)
from newsclipper.issues import IssueCluster, cluster_items, funding_amount_review
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.sources.title_recovery import complete_headline_prefix, is_truncated_title


class October20RelevanceAmountsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        raw = json.loads((Path(__file__).parent / 'fixtures/oct20_relevance_raw.json').read_text(encoding='utf8'))['items']
        items = []
        for row in raw:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            items.append(NewsItem(**row))
        cls.actual, _ = _coalesce_recent_canonical_items(items)

    def classify(self, title, snippet=''):
        item = NewsItem(title, 'https://example.com/news/one', 'example.com',
                        raw_snippet=snippet, origin='naver_news')
        return classify_item(item, self.queries)

    def test_actual_s1_is_own_share_capital_action(self):
        actual = [x for x in self.actual if any(key in x.url for key in ('120187', '424420'))]
        self.assertEqual(len(actual), 2)
        classified = []
        for item in actual:
            self.assertTrue(is_self_tender_offer(item.title, item.raw_snippet), item.title)
            classified.append(classify_item(item, self.queries))
            self.assertEqual(classified[-1].event_type, 'governance', item.title)
            self.assertTrue(is_relevant(item, classified[-1]), item.title)
        self.assertEqual(len(cluster_items(classified)), 1)

    def test_named_self_tender_remains_relevant_without_generic_governance_words(self):
        for title, snippet in [
            ('네온시큐리티, 7200억원 공개매수…기존 자사주 포함 25% 소각', ''),
            ('가람 7200억 공개매수, 신청 방법은', '가람의 이번 공개매수는 회사가 자기주식을...'),
        ]:
            item = self.classify(title, snippet)
            self.assertEqual(item.event_type, 'governance')
            self.assertTrue(is_relevant(item.item, item), title)
        for title in [
            '공개매수로 자기주식 취득하면 세금은?',
            '자사주 공개매수 세금 전략 세미나 개최',
            '가람회계법인, 자사주 공개매수 세무 세미나 개최',
            '에스원, 자사주 공개매수 세무 세미나 개최',
        ]:
            item = self.classify(title, '상장기업을 대상으로 자기주식 공개매수 및 소각에 관한 세무 실무와 사례를 공유한다.')
            self.assertFalse(is_relevant(item.item, item), title)

    def test_tender_purpose_handles_reverse_order_but_preserves_other_company(self):
        for title, snippet in [
            ('네온시큐리티, 7200억원 공개매수…기존 자사주 포함 25% 소각', ''),
            ('가람, 공개매수로 자기주식 취득 후 전량 소각', ''),
            ('가람, 공개매수 실시', '가람은 당사 발행 보통주를 공개매수할 계획이다.'),
            ('가람 7200억 공개매수, 신청 방법은', '가람의 이번 공개매수는 회사가 자기주식을...'),
        ]:
            with self.subTest(title=title):
                self.assertTrue(is_self_tender_offer(title, snippet))
        for title, snippet in [
            ('가람그룹, 누리기업 공개매수…기존 자사주 소각도 추진', ''),
            ("가람그룹, '누리기업' 공개매수 추진", '누리기업은 자기주식 공개매수를 검토했다.'),
            ('가람그룹, 누리기업 경영권 인수 위한 공개매수 추진', '가람그룹은 자사주를 소각했다.'),
            ('가람그룹, 공개매수 추진…누리기업의 자사주 소각도 관심', ''),
            ('가람 7200억 공개매수, 신청 방법은', '누리기업의 이번 공개매수는 회사가 자기주식을...'),
            ('김지훈 가람그룹 사장, 개인 자금으로 지분 19% 공개매수', ''),
        ]:
            with self.subTest(title=title):
                self.assertFalse(is_self_tender_offer(title, snippet))

    def test_actual_skyai_without_issuer_evidence_is_review_not_takeover(self):
        item = next(x for x in self.actual if '424357' in x.url)
        self.assertTrue(has_ambiguous_rejected_bid_and_tender(item.title, item.raw_snippet))
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.event_type, 'review')
        self.assertFalse(is_relevant(item, classified))
        external = '네온캐피털, 누리기업 주식·워런트 최대 95% 현금 공개매수'
        self.assertFalse(has_ambiguous_rejected_bid_and_tender(external))
        self.assertEqual(self.classify(external).event_type, 'mna')
        explicit = '네온AI, 자사 보통주·워런트 최대 95% 공개매수 추진'
        self.assertTrue(is_self_tender_offer(explicit))

    def test_actual_exchange_event_and_novel_knowledge_event_excluded(self):
        item = next(x for x in self.actual if '281246' in x.url)
        classified = classify_item(item, self.queries)
        self.assertEqual(classified.event_type, 'non_deal')
        self.assertFalse(is_relevant(item, classified))
        for title in [
            '산업협회, 다음달 네트워킹데이 개최…기업 매각 실무 경험 공유',
            '벤처협회, 글로벌 만남의 장 마련…인수 전략과 성공 사례 발표',
            '테크협회, M&A 전략 세미나 개최',
        ]:
            self.assertTrue(is_transaction_education_event(title), title)
        for title in [
            '가람, 상생교류회에서 누리기업 인수계약 체결',
            '가람, 컨퍼런스 개최…누리기업 인수 완료',
            '가람, 글로벌데이 개최…누리기업 인수 공식 발표',
            '가람, 투자설명회에서 30억원 투자 유치 성공',
            '직원설명회도 개최…한화갤러리아타임월드 매각 힘받나',
        ]:
            self.assertFalse(is_transaction_education_event(title), title)

    def test_mixed_headline_secondary_delay_is_not_primary_event_fact(self):
        actual = next(x for x in self.actual if 'AKR20261019150200008' in x.url)
        source_title = actual.title
        primary = classify_item(actual, self.queries)
        facts = material_event_facts([primary])
        self.assertIn('status:preferred-bidder', facts)
        self.assertNotIn('status:process-delayed', facts)
        self.assertEqual(actual.title, source_title)
        for title in [
            '가람일보 우선협상대상자 선정…누리TV는 매각 공고 11월로 연기',
            '가람일보 매각은 속도…누리TV는 매각 공고 다음 달로 연기',
        ]:
            item = self.classify(
                title, '가람일보는 우선협상대상자 선정을 마쳤다. 누리TV는 매각 공고가 연기됐다.',
            )
            self.assertNotIn('status:process-delayed', material_event_facts([item]))
        delayed = self.classify('누리TV 매각 일정 11월로 연기')
        self.assertIn('status:process-delayed', material_event_facts([delayed]))

    def test_compound_amount_has_one_value_in_review_and_history(self):
        for text, expected in [
            ('34억 2000만 원', Decimal('34.2')),
            ('34억2000만원', Decimal('34.2')),
            ('2조 3456억 7000만 원', Decimal('23456.7')),
            ('2.3조원', Decimal('23000')),
        ]:
            with self.subTest(text=text):
                self.assertEqual(parse_korean_won_amount(text), expected)
        self.assertEqual(_funding_material_amount_discriminators(
            '올쏘케어, 34억 2000만 원 규모 프리A 투자를 유치'), {'amount:krw:34.2억'})
        self.assertEqual(_funding_material_amount_discriminators(
            '누리AI, 2000만원 시드 투자유치'), {'amount:krw:2000만'})
        self.assertEqual(_funding_material_amount_discriminators(
            '누리AI, 34.0억원 시드 투자유치'), {'amount:krw:34.0억'})
        self.assertEqual(_funding_material_amount_discriminators(
            '30억쌍 유전체 분석…누리바이오, 451억 투자 유치'), {'amount:krw:451억'})
        self.assertEqual(list(iter_korean_won_amounts('34억 2000만 달러')), [])

    def test_actual_orthocare_not_split_into_34eok_and_2000man(self):
        classified = [classify_item(x, self.queries) for x in self.actual if '올쏘케어' in x.title]
        clusters = cluster_items(classified)
        self.assertEqual(len(clusters), 1)
        review = funding_amount_review(clusters[0])
        self.assertEqual(review['conflicting_roles'], [])
        self.assertFalse(review['suppress_amount'])
        facts = material_event_facts(clusters[0])
        self.assertNotIn('amount:krw:2000만', facts)
        amounts = [parse_funding_amount_fact(f) for f in facts if f.startswith('amount:')]
        self.assertTrue(all(v is not None for v in amounts))
        self.assertTrue(korean_won_amounts_compatible(amounts))

    def test_rounding_requires_written_precision_and_small_spread(self):
        for values in [('34', '34.2'), ('3584', '3600'), ('100', '100'), ('100', '100.9'), ('0.2', '0.2')]:
            self.assertTrue(korean_won_amounts_compatible(map(Decimal, values)), values)
        for values in [('34.0', '34.2'), ('3584', '3585'), ('3400', '3600'), ('100', '102'), ('100.0', '100.9')]:
            self.assertFalse(korean_won_amounts_compatible(map(Decimal, values)), values)

    def test_precision_restating_amount_is_not_cross_day_news_but_revision_is(self):
        previous = {'amount:krw:34억', 'round:pre-a'}
        current = {'amount:krw:34.2억', 'round:pre-a'}
        self.assertEqual(_material_additions(current, previous), set())
        self.assertEqual(_material_additions(current, previous, explicit_price_change=True),
                         {'amount:krw:34.2억'})
        self.assertIn('amount:krw:40억', _material_additions({'amount:krw:40억', 'round:pre-a'}, previous))
        self.assertIn('round:series-a', _material_additions({'amount:krw:34억', 'round:series-a'}, previous))

    def test_clipped_title_fallback_never_completes_missing_words(self):
        lx = next(x.title for x in self.actual if '202429' in x.url)
        self.assertEqual(complete_headline_prefix(lx), 'LX홀딩스, 지분 승계 마침표')
        interview = next(x.title for x in self.actual if '202609094300r' in x.url)
        self.assertTrue(complete_headline_prefix(interview).endswith('이끈다"'))
        self.assertFalse(is_truncated_title(complete_headline_prefix(interview)))
        self.assertTrue(is_truncated_title('LX홀딩스, 지분 승계 마침표⋯후속 계획 검⋯'))
        self.assertEqual(
            complete_headline_prefix('LX홀딩스, 지분 승계 마침표⋯후속 계획 검⋯'),
            'LX홀딩스, 지분 승계 마침표',
        )
        for title, expected in [
            ("스페이스X, AI 코딩 스타트업 '코그니션' 인수 불발...\"협력 논의는 지속...",
             "스페이스X, AI 코딩 스타트업 '코그니션' 인수 불발"),
            ('삼성바이오로직스, 2조7000억 폴리펩타이드 인수 공개매수 나서… 3조원...',
             '삼성바이오로직스, 2조7000억 폴리펩타이드 인수 공개매수 나서'),
            ('태광산업 이탈로 넥스플렉스 인수 자금 공백… MBK, 부산EP에 재출자 가...',
             '태광산업 이탈로 넥스플렉스 인수 자금 공백'),
            ('K스킨부스터 쥬베룩 제조사 바임…2兆 매각 절차 본격화 [시그...',
             'K스킨부스터 쥬베룩 제조사 바임…2兆 매각 절차 본격화'),
        ]:
            self.assertEqual(complete_headline_prefix(title), expected)
        fn_title = "'넷플릭스가 찍은 K-셋톱박스' 매물로…이노피아테크 새 주인 찾는다 [f..."
        self.assertEqual(complete_headline_prefix(fn_title), '')
        self.assertEqual(
            complete_headline_prefix(fn_title, source_url='https://www.fnnews.com/news/202608200929242487'),
            "'넷플릭스가 찍은 K-셋톱박스' 매물로…이노피아테크 새 주인 찾는다",
        )
        for title in [
            '디에스케이 인수 잔금 1년째 못 모아... 윤진파트너스, 계약금 157억 몰...',
            '가람, 누리기업 인수 완료…사실무근이라는 해...',
            '가람, 누리기업 인수계약 체...',
            '가람, 누리기업 인수 계약 체결 [계약 철회 여부...',
            '가람, 누리기업 인수 계약 체결 [인터뷰: 계약 무산...',
            '한빛전자, 푸른테크 인수…제안 거절하고 다른 후보 검토...',
            '한빛전자, 푸른테크 인수…인수 실패로 계획 보류...',
            '한빛전자, 푸른테크 인수…당국 불허로 철수...',
        ]:
            self.assertEqual(complete_headline_prefix(title), '')

    def test_complete_alternative_cannot_erase_current_milestone(self):
        from newsclipper.renderers import _cluster_primary_item, _telegram_cluster_lines

        def article(title, hour, url):
            return ClassifiedItem(
                item=NewsItem(
                    title, url, 'example.com',
                    datetime.fromisoformat(f'2026-10-20T{hour:02d}:00:00+09:00'),
                    origin='naver_news',
                ),
                stage='진행 중 딜/매각설', sector='기타', confidence='높음',
                score=70, summary=title, event_type='mna', deal_status='process',
                control_effect='control_transfer', geography='domestic',
                story_role='transaction',
            )

        preliminary = article('누리기업, 경영권 매각 예비입찰 착수', 6, 'https://example.com/early')
        preferred = article(
            '누리기업, 경영권 매각 우선협상대상자 선정…협상은...',
            7, 'https://example.com/current',
        )
        cluster = IssueCluster('milestone', preferred, [preliminary, preferred])
        self.assertIs(_cluster_primary_item(cluster), preferred)
        lines = _telegram_cluster_lines(cluster, 1, True)
        self.assertIn('우선협상대상자 선정', lines[0])
        self.assertNotIn('예비입찰', lines[0])
        self.assertIn('https://example.com/current', '\n'.join(lines))

        # A newly published recap still reports the earlier phase. If no
        # complete observed current clause exists, keep the current source
        # for the title-quality gate rather than substituting the recap.
        clipped_current = article(
            '누리기업, 경영권 매각 우선협상대상자 선정 후 인수 조건 재조...',
            7, 'https://example.com/current-clipped',
        )
        later_recap = article('누리기업, 경영권 매각 예비입찰 착수', 8, 'https://example.com/later-recap')
        cluster = IssueCluster('milestone', clipped_current, [later_recap, clipped_current])
        self.assertIs(_cluster_primary_item(cluster), clipped_current)


if __name__ == '__main__':
    unittest.main()
