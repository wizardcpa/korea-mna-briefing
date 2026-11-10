"""Actual Nov. 10 observations plus explicitly synthetic boundary cases."""
import copy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, explicit_funding_recipient, headline_primary_transaction_target
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id, material_event_facts, record_sent_events, _sale_launch_facts, _capital_market_status_facts
from newsclipper.issues import cluster_items, funding_headline_tranches, issue_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram


class November10IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        cls.as_of = datetime.fromisoformat('2026-11-10T08:11:00+09:00')
        rows = json.loads((Path(__file__).parent / 'fixtures/nov10_identity_observations.json').read_text(encoding='utf-8'))['items']
        cls.observed = []
        for row in rows:
            raw = copy.deepcopy(row)
            raw['published_at'] = datetime.fromisoformat(raw['published_at'])
            cls.observed.append(classify_item(NewsItem(**raw), cls.config))
        cls.jsr_observed = []
        rows = json.loads((Path(__file__).parent / 'fixtures/nov10_jsr_observations.json').read_text(encoding='utf-8'))['items']
        for row in rows:
            raw = copy.deepcopy(row)
            raw['published_at'] = datetime.fromisoformat(raw['published_at'])
            cls.jsr_observed.append(classify_item(NewsItem(**raw), cls.config))

    def article(self, title, snippet='', *, day='2026-11-09', suffix=''):
        return classify_item(NewsItem(title, 'https://synthetic.example/' + hashlib.sha256((title + suffix).encode()).hexdigest()[:12],
            'synthetic', datetime.fromisoformat(day + 'T12:00:00+09:00'), snippet), self.config)

    def actual(self, fragment):
        return copy.deepcopy(next(item for item in self.observed if fragment in item.item.url))

    def test_actual_all_jtbc_and_upstage_observations_have_two_stable_events(self):
        items = copy.deepcopy(self.observed)
        clusters = cluster_items(items)
        expected = {'event:ownership-transfer:jtbc': 37,
                    'event:funding:업스테이지:round:series-c:tranche:2': 2}
        self.assertEqual({history_event_id(c): len(c.items) for c in clusters}, expected)
        self.assertEqual({history_event_id(c): len(c.items) for c in cluster_items(items[::-1])}, expected)
        jtbc = next(c for c in clusters if history_event_id(c).endswith(':jtbc'))
        facts = material_event_facts(jtbc)
        self.assertIn('status:sale-notice-published', facts)
        self.assertFalse({'status:preferred-bidder', 'status:binding-bid'} & facts)
        for item in items:
            self.assertFalse({'공정하게', '유치로', '공개'} & set(item.item.metadata.get('companies', [])))

    def test_quote_recipient_and_received_funds_bind_roles(self):
        item = self.actual('NISX20261109_0003861016')
        self.assertEqual(issue_key(item), 'funding:업스테이지')
        self.assertEqual(explicit_funding_recipient('새봄 "푸른벤처스 투자 유치 예정"…시리즈C 2차'), '새봄')
        self.assertEqual(explicit_funding_recipient('새봄 "엔비디아로부터 투자 유치 예정"'), '새봄')
        self.assertEqual(explicit_funding_recipient('새봄, 새 투자자 합류', '스타트업 새봄이 푸른벤처스로부터 투자를 받는다.'), '새봄')
        self.assertNotEqual(explicit_funding_recipient('푸른벤처스, 투자 확대', '지난해 새봄이 푸른벤처스로부터 투자를 받았다.'), '새봄')

    def test_target_grammar_is_company_agnostic_and_keeps_distinct_targets(self):
        titles = ['새봄, 내년 1월 새 주인 찾는다 "투명하게 매각 진행할 것"',
                  '새봄 결국 새 주인 찾는다…오늘부터 공개 매각',
                  '새봄 신규 자본 유치로 경영권 매각 본격화']
        self.assertEqual({headline_primary_transaction_target(t) for t in titles}, {'새봄'})
        items = [self.article(t) for t in titles] + [self.article('푸른기업, 내년 1월 새 주인 찾는다')]
        self.assertEqual(len(cluster_items(items)), 2)
        self.assertNotEqual(headline_primary_transaction_target('한빛, 새봄 매각 추진'), '한빛')
        for word in ['공정하게', '투명하게', '유치로', '공개', '통한', '밝혔습니다']:
            self.assertEqual(clean_company_candidate(word), '', word)
        for name in ['공개소프트', '투명테크', '유치로직스']:
            self.assertEqual(clean_company_candidate(name), name)

    def test_milestones_separate_plans_execution_and_negation(self):
        planned = self.article('JTBC, 내년 1월 우선협상대상자 선정', '우선협상대상자를 선정할 계획이다.')
        self.assertNotIn('status:preferred-bidder', material_event_facts([planned]))
        selected = self.article('새봄 인수 우선협상대상자 한빛 선정', '한빛을 우선협상대상자로 선정했다.')
        self.assertIn('status:preferred-bidder', material_event_facts([selected]))
        for title in ['JTBC, 내주 매각공고 게시 예정', 'JTBC, 매각공고 게시 취소', 'JTBC, 매각공고안 허가 신청']:
            self.assertNotIn('status:sale-notice-published', material_event_facts([self.article(title)]), title)
        self.assertNotIn('status:sale-notice-published', material_event_facts([self.article('JTBC, 9일 매각공고 게시', day='2026-11-03')]))
        self.assertIn('status:sale-notice-published', material_event_facts([self.article('JTBC, 오늘 매각 공고 게시')]))
        self.assertEqual(_sale_launch_facts('JTBC, 인수의향서 접수 시작'), {'status:loi-opened'})
        self.assertEqual(_sale_launch_facts('JTBC, 내달 인수의향서 접수 시작 예정'), set())
        self.assertEqual(_sale_launch_facts('JTBC, 오늘 매각공고 게시하고 내년 1월 우협대상자 선정 예정'), {'status:sale-notice-published'})
        self.assertEqual(_sale_launch_facts('JTBC, 오늘 매각공고 게시하고 내년 1월 우협 선정'), {'status:sale-notice-published'})
        self.assertEqual(_capital_market_status_facts('새봄, 코스닥 상장예비심사 통과 완료 내년 증시 입성'), {'status:ipo-approved'})
        self.assertNotIn('status:binding-bid', material_event_facts([self.article('JTBC, 경영권 매각 본입찰 내년 1월로')]))

    def test_completed_bidder_selection_survives_other_company_future_schedule(self):
        selected = self.article(
            '가람일보 우선협상대상자 선정…누리TV는 매각 공고 11월로 연기',
            '가람일보 경영권 인수를 위한 우선협상대상자가 선정된 가운데 같은 그룹 계열사인 누리TV의 매각 공고는 당초 예정된 이달에서 다음 달로 늦춰질 전망이다.',
        )
        facts = material_event_facts([selected])
        self.assertIn('status:preferred-bidder', facts)
        self.assertNotIn('status:process-delayed', facts)
        for title in ['새봄, 우선협상대상자로 선정된 것은 아니다',
                      '새봄, 내년 1월 우선협상대상자 선정할 계획',
                      '새봄, 우선협상대상자 선정 예정']:
            self.assertNotIn('status:preferred-bidder', material_event_facts([self.article(title)]), title)

    def test_explicit_financing_installments_do_not_merge_through_generic_article(self):
        one = self.article('새봄, 시리즈C 1차 투자 유치')
        two = self.article('새봄, 시리즈C 2차 투자 유치')
        generic = self.article('새봄, 투자 유치 추진')
        clusters = cluster_items([one, generic, two])
        self.assertEqual(len(clusters), 3)
        ids = {history_event_id(c) for c in clusters}
        self.assertIn('event:funding:새봄:round:series-c:tranche:1', ids)
        self.assertIn('event:funding:새봄:round:series-c:tranche:2', ids)
        self.assertEqual(len(cluster_items([two, generic])), 1)
        self.assertEqual(funding_headline_tranches(self.article('새봄, 2대주주 합류…시리즈C 투자 유치')), set())

    def test_merger_remedy_rule_has_stable_authority_topic_year_and_repeat_history(self):
        left = self.article('공정위, 기업결합 시정조치 감독위원 선임 명문화', '공정위는 기업결합 시정조치 이행 감독에 관한 고시 개정안을 행정예고했다.')
        right = self.article('기업결합 시정조치 이행 감독 강화…공정위 승인 추진', '공정위는 이번 고시 개정으로 감독위원 선임과 보수에 대한 승인 근거를 마련한다.')
        clusters = cluster_items([left, right])
        self.assertEqual(len(clusters), 1)
        event_id = 'event:policy:kftc:2026:merger-remedy-supervision'
        self.assertEqual(history_event_id(clusters[0]), event_id)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            ledger, receipts = self.seed(root, legacy_id=event_id, title=left.item.title,
                facts=tuple(material_event_facts(clusters[0])))
            self.assertEqual(evaluate_event_history([right], ledger, as_of=self.as_of, receipt_dir=receipts)[0], [])
        next_year = self.article(left.item.title, left.item.raw_snippet, day='2027-11-09')
        self.assertNotEqual(history_event_id(cluster_items([next_year])[0]), event_id)
        specific = self.article('공정위, 새봄·한빛 기업결합 시정조치 이행 점검', '공정위가 승인한 두 회사의 기업결합 조건을 점검한다.')
        self.assertNotEqual(history_event_id(cluster_items([specific])[0]), event_id)

    def seed(self, root, *, legacy_id, title, url='https://previous.example/story', facts=('status:observed',), sent_at=None, valid=True):
        sent_at = sent_at or self.as_of - timedelta(hours=1)
        ledger = root / 'events.json'
        ledger.write_text(json.dumps({'version': 1, 'events': {legacy_id: {
            'facts': list(facts), 'observed_facts': list(facts), 'facts_schema_version': 4,
            'first_seen': sent_at.isoformat(), 'last_seen': sent_at.isoformat(), 'last_sent': sent_at.isoformat(),
            'observed_url_hashes': [event_url_hash(url)]}}}, ensure_ascii=False), encoding='utf-8')
        receipt_dir = root / 'receipts'
        dated = receipt_dir / sent_at.strftime('%Y-%m-%d')
        dated.mkdir(parents=True)
        text = f'1. <b>{title}</b>\n<a href="{url}">원문 열기 ↗</a>'
        (dated / 'receipt.json').write_text(json.dumps({'status': 'delivered', 'channel': 'telegram',
            'sent_at': sent_at.isoformat(), 'delivery': {'messages': [{'text': text,
                'sha256': hashlib.sha256(text.encode()).hexdigest() if valid else 'invalid'}]}}, ensure_ascii=False), encoding='utf-8')
        return ledger, receipt_dir

    def test_received_malformed_jtbc_id_blocks_republisher_without_erasing_history(self):
        current = self.article('JTBC, 오늘 매각 공고…새 주인 찾는다')
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            ledger, receipts = self.seed(root, legacy_id='event:ownership-transfer:공개',
                title='JTBC 결국 새 주인 찾는다…오늘부터 공개 매각, 내년 1월 윤곽')
            before = ledger.read_bytes()
            display, statuses, _ = evaluate_event_history([current], ledger, as_of=self.as_of, receipt_dir=receipts)
            self.assertEqual(display, [])
            self.assertEqual(statuses['event:ownership-transfer:jtbc'], 'unchanged')
            self.assertEqual(ledger.read_bytes(), before)

    def test_planned_notice_does_not_hide_actual_new_notice(self):
        current = self.article('JTBC, 오늘 매각 공고 게시')
        with tempfile.TemporaryDirectory() as name:
            ledger, receipts = self.seed(Path(name), legacy_id='event:ownership-transfer:jtbc',
                title='JTBC, 9일 매각공고 게시', facts=('stage:ongoing', 'status:preferred-bidder'),
                sent_at=datetime.fromisoformat('2026-11-04T08:30:00+09:00'))
            display, statuses, facts = evaluate_event_history([current], ledger, as_of=self.as_of, receipt_dir=receipts)
            self.assertEqual(display, ['event:ownership-transfer:jtbc'])
            self.assertEqual(statuses[display[0]], 'updated')
            self.assertIn('status:sale-notice-published', facts[display[0]])

    def test_corrected_funding_role_uses_verified_receipt_and_preserves_new_round(self):
        current = self.actual('NISX20261109_0003861016')
        current.item.url = 'https://newpublisher.example/upstage'
        for valid in [True, False]:
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as name:
                ledger, receipts = self.seed(Path(name), legacy_id='event:funding:엔비디아:round:series-c',
                    title='업스테이지 "엔비디아 투자 유치 예정"…시리즈C 2차 진행', facts=('round:series-c',), valid=valid)
                display, _, _ = evaluate_event_history([current], ledger, as_of=self.as_of, receipt_dir=receipts)
                self.assertEqual(bool(display), not valid)
                different = self.article('업스테이지, 시리즈D 투자 유치')
                self.assertTrue(evaluate_event_history([different], ledger, as_of=self.as_of, receipt_dir=receipts)[0])
                installment = self.article('업스테이지, 시리즈C 3차 투자 유치')
                self.assertTrue(evaluate_event_history([installment], ledger, as_of=self.as_of, receipt_dir=receipts)[0])

    def test_actual_cards_survive_quality_and_render_once(self):
        items = copy.deepcopy(self.observed)
        clusters = cluster_items(items)
        ids = [history_event_id(c) for c in clusters]
        quality = run_pre_send_quality_gate(clusters, selected_event_ids=ids, as_of=self.as_of)
        self.assertFalse(quality.review_entries)
        briefing = Briefing(self.as_of, items, [], delivery_clusters=clusters,
            display_event_ids=ids, event_statuses={key: 'new' for key in ids},
            event_facts={history_event_id(c): sorted(material_event_facts(c)) for c in clusters})
        text = render_telegram(briefing)
        self.assertEqual(text.count('원문 열기'), 2)
        self.assertNotIn('- 우선협상대상자 선정', text)
        self.assertIn('status:sale-notice-published', briefing.delivered_event_facts['event:ownership-transfer:jtbc'])

    def test_actual_jsr_preexisting_price_enrichment_does_not_resend_or_rewrite_sent_facts(self):
        items = copy.deepcopy(self.jsr_observed)
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 8)
        sent = datetime.fromisoformat('2026-11-10T08:15:21+09:00')
        primary = next(item for item in items if 'hankyung.com' in item.item.url)
        event_id = history_event_id(clusters[0])
        with tempfile.TemporaryDirectory() as name:
            ledger, receipts = self.seed(Path(name), legacy_id='event:deal:jsr|미쓰이화학|acquisition',
                title=primary.item.title, url=primary.item.url, sent_at=sent)
            # The production entry observed the announced stage but its sent
            # title exposed no amount. Preserve that distinction exactly.
            payload = json.loads(ledger.read_text(encoding='utf-8'))
            payload['events']['event:deal:jsr|미쓰이화학|acquisition']['observed_facts'] = ['stage:confirmed']
            ledger.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            before = ledger.read_bytes()
            deltas = {}
            display, statuses, facts = evaluate_event_history(items, ledger,
                as_of=sent + timedelta(minutes=10), receipt_dir=receipts, fact_deltas=deltas)
            self.assertEqual(display, [])
            self.assertEqual(statuses[event_id], 'unchanged')
            self.assertEqual(deltas[event_id], [])
            self.assertIn('price:15조원', facts[event_id])  # observation, never claimed as sent
            self.assertEqual(ledger.read_bytes(), before)
            # Exercise only local persistence as if another unrelated card
            # had been delivered. The suppressed JSR card has no renderer
            # evidence, so its newly observed amount must remain unsent.
            record_sent_events(Briefing(sent + timedelta(minutes=10), items, [],
                delivery_clusters=clusters, display_event_ids=display, event_statuses=statuses,
                event_facts=facts, delivered_event_facts={}), ledger, sent + timedelta(minutes=10))
            persisted = json.loads(ledger.read_text(encoding='utf-8'))['events']
            self.assertTrue(any('price:15조원' in entry['observed_facts'] for entry in persisted.values()))
            self.assertFalse(any('price:15조원' in entry['facts'] for entry in persisted.values()))

    def test_price_enrichment_guard_requires_verified_source_time_and_no_revision(self):
        sent = datetime.fromisoformat('2026-11-10T08:15:21+09:00')
        primary = next(item for item in self.jsr_observed if 'hankyung.com' in item.item.url)
        for boundary in ['invalid-receipt', 'missing-primary', 'later-price', 'undated-price',
                         'title-revision', 'snippet-revision', 'existing-different-price']:
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as name:
                items = copy.deepcopy(self.jsr_observed)
                priced = next(item for item in items if 'mt.co.kr' in item.item.url)
                if boundary == 'missing-primary':
                    items = [item for item in items if item.item.url != primary.item.url]
                elif boundary == 'later-price':
                    priced.item.published_at = sent + timedelta(hours=1)
                elif boundary == 'undated-price':
                    priced.item.published_at = None
                elif boundary == 'title-revision':
                    priced.item.title += '…인수대금 상향 조정'
                elif boundary == 'snippet-revision':
                    priced.item.raw_snippet += ' 이번 거래 인수대금을 15조원으로 상향 조정했다.'
                title = '미쓰이화학, JSR 12조원에 인수' if boundary == 'existing-different-price' else primary.item.title
                ledger, receipts = self.seed(Path(name), legacy_id='event:deal:jsr|미쓰이화학|acquisition',
                    title=title, url=primary.item.url, sent_at=sent, valid=boundary != 'invalid-receipt',
                    facts=('stage:confirmed',))
                before = ledger.read_bytes()
                display, _, _ = evaluate_event_history(items, ledger,
                    as_of=sent + timedelta(hours=2), receipt_dir=receipts)
                self.assertIn('event:ownership-transfer:jsr', display)
                self.assertEqual(ledger.read_bytes(), before)

    def test_price_baseline_does_not_absorb_later_completion_or_other_buyer(self):
        sent = datetime.fromisoformat('2026-11-10T08:15:21+09:00')
        primary = next(item for item in self.jsr_observed if 'hankyung.com' in item.item.url)
        with tempfile.TemporaryDirectory() as name:
            ledger, receipts = self.seed(Path(name), legacy_id='event:deal:jsr|미쓰이화학|acquisition',
                title=primary.item.title, url=primary.item.url, sent_at=sent)
            completed = self.article('미쓰이화학, JSR 인수 완료', '미쓰이화학은 JSR 인수를 완료했다.', day='2026-11-11')
            display, _, facts = evaluate_event_history([*copy.deepcopy(self.jsr_observed), completed], ledger,
                as_of=sent + timedelta(days=2), receipt_dir=receipts)
            self.assertIn('event:ownership-transfer:jsr', display)
            self.assertIn('status:completed', facts['event:ownership-transfer:jsr'])
            other = self.article('한빛화학, JSR 15조원에 인수', '한빛화학이 JSR을 인수한다고 발표했다.', day='2026-11-11')
            self.assertTrue(evaluate_event_history([other], ledger,
                as_of=sent + timedelta(days=2), receipt_dir=receipts)[0])


if __name__ == '__main__':
    unittest.main()
