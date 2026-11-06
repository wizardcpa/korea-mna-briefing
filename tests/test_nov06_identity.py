import copy
import hashlib
import json
import unittest
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, explicit_funding_recipient, headline_primary_transaction_target, largest_shareholder_change_parties, personal_share_disposal_parties
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id, material_event_facts, record_sent_events
from newsclipper.issues import cluster_items, funding_amount_review, issue_key
from newsclipper.models import NewsItem, Briefing
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids, _telegram_title_facts


class NovemberIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        cls.rows = json.loads((Path(__file__).parent / 'fixtures/nov06_identity_observations.json').read_text(encoding='utf-8'))
        cls.cache = {}

    def article(self, fragment):
        row = next(row for row in self.rows if fragment in row['url'])
        if row['url'] not in self.cache:
            raw = copy.deepcopy(row)
            raw['published_at'] = datetime.fromisoformat(raw['published_at'])
            self.cache[row['url']] = classify_item(NewsItem(**raw), self.config)
        return copy.deepcopy(self.cache[row['url']])

    def synthetic(self, title, snippet=''):
        return classify_item(NewsItem(title, 'https://example.com/'+str(hash(title)), 'fixture',
            datetime.fromisoformat('2026-11-06T07:00:00+09:00'), snippet), self.config)

    def assert_one_event(self, fragments):
        items = [self.article(fragment) for fragment in fragments]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1, [issue_key(item) for item in items])
        self.assertEqual(history_event_id(clusters[0]), history_event_id(cluster_items(items[::-1])[0]))
        self.assertFalse(history_event_id(clusters[0]).startswith('event:article:'))
        return clusters[0]

    def test_jtbc_sale_process_keeps_one_issuer(self):
        cluster = self.assert_one_event(('AKR20261103115030FE8', '12194543', '2026110318234868560'))
        self.assertIn('jtbc', history_event_id(cluster))
        self.assertNotIn('status:preferred-bidder', material_event_facts(cluster.items))

    def test_store_sale_additive_particle_does_not_split_asset(self):
        self.assert_one_event(('202611031818424495', '2026110335531'))

    def test_different_stores_and_buyer_led_sale_keep_targets(self):
        items = [self.synthetic('롯데백화점 전주점도 매물로', '롯데쇼핑은 전주점 매각을 추진한다.'),
                 self.synthetic('롯데백화점 광주점도 매물로', '롯데쇼핑은 광주점 매각을 추진한다.'),
                 self.synthetic('한빛, 새봄 매각 추진')]
        self.assertEqual(len(cluster_items(items)), 3)
        self.assertNotIn('ownership-transfer:한빛', issue_key(items[-1]))

    def test_recipient_does_not_become_round_prefix(self):
        self.assert_one_event(('9004111222625857', 'idxno=216949'))
        self.assertEqual(explicit_funding_recipient('새봄, 푸른기업의 10억 프리 시리즈A 투자 유치 주도'), '')
        self.assertEqual(explicit_funding_recipient("에이아이비즈, 시리즈 A 투자 유치로 'AI 제조 에이전트' 강화",
            '전문기업 에이아이비즈(대표 하승재)가 최근 시리즈A 투자를 유치했다고 밝혔다.'), '에이아이비즈')

    def test_target_first_owner_result_matches_buyer_first(self):
        cluster = self.assert_one_event(('idxno=124467', '1793891110691382276'))
        self.assertIn('김동선', history_event_id(cluster))
        self.assertIn('한화m&s', history_event_id(cluster))

    def test_all_collected_hanwha_results_survive_normal_canonical_entry_point(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov06_hanwha_collection.json').read_text(encoding='utf-8'))
        raw = [NewsItem(**{**row, 'published_at': datetime.fromisoformat(row['published_at'])}) for row in rows]
        canonical, _ = _coalesce_recent_canonical_items(raw)
        classified = [classify_item(item, self.config) for item in canonical]
        result = run_daily_preflight(classified)
        self.assertEqual(len(result.clusters), 1, [issue_key(item) for item in classified])
        cluster = result.clusters[0]
        self.assertEqual(len(cluster.items), 10)
        self.assertEqual(history_event_id(cluster), 'event:deal:김동선|한화m&s|strategic-stake')
        for item in classified:
            self.assertNotIn('억원', item.item.metadata.get('companies', []))

    def test_indirect_owner_result_needs_current_named_tender_filing(self):
        title = "[분석] 김동선, 한화M&S 지휘봉…지분 33% 확보 '거버넌스 강화'"
        lead = '한화M&S는 김동선 사장의 주식 공개매수 결과를 반영해, 5일 최대주주 변경에 관한 사항을 공시했다.'
        self.assertEqual(largest_shareholder_change_parties(title, lead), ('김동선', '한화M&S'))
        for invalid in ('지난해 ' + lead, lead.replace('김동선', '김동관'),
                        lead.replace('한화M&S는', '한화에너지는'),
                        lead.replace('변경에 관한 사항을 공시했다', '변경 예정이라고 밝혔다')):
            self.assertIsNone(largest_shareholder_change_parties(title, invalid))

    def test_already_delivered_owner_result_survives_new_identity_and_full_cohort(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov06_hanwha_collection.json').read_text(encoding='utf-8'))
        canonical, _ = _coalesce_recent_canonical_items([
            NewsItem(**{**row, 'published_at': datetime.fromisoformat(row['published_at'])}) for row in rows
        ])
        items = [classify_item(item, self.config) for item in canonical]
        original = next(item for item in items if 'idxno=124467' in item.item.url)
        sent_at = datetime.fromisoformat('2026-11-06T08:37:39+09:00')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = root / 'events.json'
            old_entry = {'last_sent': sent_at.isoformat(), 'last_seen': sent_at.isoformat(),
                'first_seen': sent_at.isoformat(), 'facts_schema_version': 4,
                'facts': ['control:control_transfer', 'status:observed'],
                'observed_facts': ['control:control_transfer', 'stake-ratio:32.99', 'status:tender-offer'],
                'observed_url_hashes': [event_url_hash(original.item.url)]}
            ledger.write_text(json.dumps({'version': 1, 'events': {
                'event:deal:김동선|한화m&s|acquisition': old_entry}}), encoding='utf-8')
            receipts = root / 'receipts'
            receipt_path = receipts / '2026-11-06' / 'sent.json'
            receipt_path.parent.mkdir(parents=True)
            message = f'1. <b>{original.item.title}</b>\n<a href="{original.item.url}">원문 열기 ↗</a>'
            receipt = {'status': 'delivered', 'channel': 'telegram', 'sent_at': sent_at.isoformat(),
                'delivery': {'messages': [{'text': message, 'sha256': hashlib.sha256(message.encode()).hexdigest()}]}}
            receipt_path.write_text(json.dumps(receipt), encoding='utf-8')
            before = ledger.read_bytes()
            result = run_daily_preflight(items)
            evaluate = lambda candidates: evaluate_event_history(candidates, ledger,
                as_of=sent_at+timedelta(hours=2), receipt_dir=receipts)
            self.assertEqual(evaluate(result.items)[0], [])
            self.assertEqual(ledger.read_bytes(), before)
            for title, published in [
                ('김동선, 한화M&S 최대주주 등극…지분 40% 확보', sent_at-timedelta(hours=1)),
                ('김동선, 2000억원 공개매수 마무리…한화M&S 최대주주 올라', sent_at+timedelta(minutes=1)),
                ('김동선, 한화M&S 최대주주 등극…공개매수 가격 2000억원으로 인상', sent_at-timedelta(hours=1)),
                ('김동선, 한화M&S 최대주주 등극…지분 33% 추가 취득', sent_at-timedelta(hours=1)),
            ]:
                with self.subTest(title=title):
                    changed = self.synthetic(title, '김동선 사장이 한화M&S 주식을 공개매수했다.')
                    changed.item.published_at = published
                    self.assertTrue(evaluate(items + [changed])[0])
            receipt['delivery']['messages'][0]['sha256'] = 'invalid'
            receipt_path.write_text(json.dumps(receipt), encoding='utf-8')
            self.assertTrue(evaluate(items)[0])

    def test_personal_sale_binds_holder_to_issuer_without_employer_guess(self):
        title = '최태원 SK그룹 회장, 9440억원 규모 지분 매각 완료'
        snippet = '이에 따라 최 회장의 SK 지분율은 17.76%에서 15.49%로 낮아졌다.'
        self.assertEqual(personal_share_disposal_parties(title, snippet), ('최태원', 'SK'))
        self.assertIsNone(personal_share_disposal_parties(title, '최 회장은 지분을 매각했다.'))
        self.assertIsNone(personal_share_disposal_parties(title, snippet.replace('최 회장', '김 회장')))
        self.assertIsNone(personal_share_disposal_parties('최태원 회장, SK 경영권 지분 매각'))
        self.assertIsNone(personal_share_disposal_parties('한빛, SK 지분 매각'))
        combined = '장동현 SK 부회장 경영 일선서 퇴진…최태원, SK㈜ 지분 9440억 매각'
        self.assertIsNone(personal_share_disposal_parties(combined))
        self.assertEqual(personal_share_disposal_parties(combined, require_person_evidence=False), ('최태원', 'SK'))

    def test_personal_sale_keys_keep_different_holders_and_issuers_separate(self):
        titles = ['최태원 회장, SK 지분 9440억원 매각 완료',
                  '김철수 회장, SK 지분 9440억원 매각 완료',
                  '최태원 회장, LG 지분 9440억원 매각 완료']
        items = [self.synthetic(title) for title in titles]
        self.assertEqual(len(cluster_items(items)), 3)
        self.assertEqual(issue_key(items[0]), 'deal:sk|최태원|strategic-stake')
        wrong_evidence = self.synthetic('한빛, SK 지분 매각')
        wrong_evidence.item.metadata['personal_share_disposal_evidence'] = {
            'holder': '최태원', 'issuer': 'SK', 'corroborated_by': ['https://example.com/proof'],
        }
        self.assertNotEqual(issue_key(wrong_evidence), 'deal:sk|최태원|strategic-stake')

    def test_countermove_word_is_not_a_related_company(self):
        self.assertEqual(clean_company_candidate('맞불'), '')
        item = self.synthetic('호반건설, 한진칼 최대주주 됐다…대한항공 맞불',
                              '호반그룹은 최대주주 변경 사항을 공시했다.')
        self.assertNotIn('맞불', item.item.metadata.get('companies', []))

    def actual_identity_gaps(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov06_actual_identity_gaps.json').read_text(encoding='utf-8'))
        return [classify_item(NewsItem(**{**row, 'published_at': datetime.fromisoformat(row['published_at'])}), self.config) for row in rows]

    def test_anonymous_disposal_joins_all_named_actual_observations(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov06_owner_sale_observations.json').read_text(encoding='utf-8'))['items']
        raw = [NewsItem(**{**row, 'published_at': datetime.fromisoformat(row['published_at'])}) for row in rows]
        anonymous = next(item for item in self.actual_identity_gaps() if '20261105580552' in item.item.url)
        canonical, _ = _coalesce_recent_canonical_items(raw + [anonymous.item])
        result = run_daily_preflight([classify_item(item, self.config) for item in canonical])
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 33)
        self.assertEqual(history_event_id(result.clusters[0]), 'event:deal:sk|최태원|strategic-stake')
        self.assertIn(anonymous.item.url, {item.item.url for item in result.clusters[0].items})

    def test_anonymous_surname_requires_unique_holder_same_issuer_and_day(self):
        anonymous = next(item for item in self.actual_identity_gaps() if '20261105580552' in item.item.url)
        title, snippet = anonymous.item.title, anonymous.item.raw_snippet
        self.assertIsNone(personal_share_disposal_parties(title, snippet))
        self.assertEqual(personal_share_disposal_parties(title, snippet,
            holder_candidates=(('최태원', 'SK'), ('최창원', 'LG'))), ('최태원', 'SK'))
        self.assertIsNone(personal_share_disposal_parties(title, snippet,
            holder_candidates=(('최태원', 'SK'), ('최창원', 'SK'))))
        self.assertIsNone(personal_share_disposal_parties(title, snippet,
            holder_candidates=(('김철수', 'SK'), ('최태원', 'LG'))))
        for candidates in ([], [('최태원', -1)], [('최태원', 0), ('최창원', 0)]):
            with self.subTest(candidates=candidates):
                rows = [copy.deepcopy(anonymous)]
                for holder, day_offset in candidates:
                    item = self.synthetic(f'{holder} 회장, SK 주식 9440억원 매각 완료')
                    item.item.published_at = anonymous.item.published_at + timedelta(days=day_offset)
                    rows.append(item)
                result = run_daily_preflight(rows)
                self.assertNotIn('personal_share_disposal_evidence', rows[0].item.metadata)
                self.assertTrue(any(len(cluster.items) == 1 and cluster.items[0].item.url == anonymous.item.url for cluster in result.clusters))

    def test_actual_hanjin_result_target_never_becomes_meeting_or_rival_group(self):
        items = [item for item in self.actual_identity_gaps() if '한진칼' in item.item.title]
        result = run_daily_preflight(items)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 11)
        self.assertEqual(history_event_id(result.clusters[0]), 'event:deal:한진칼|호반|strategic-stake')
        rival = self.synthetic('조원태, 한진칼 최대주주 등극…지분 22% 확보')
        self.assertNotEqual(history_event_id(cluster_items(items + [rival])[0]), 'event:deal:주총|호반|strategic-stake')
        gap = self.synthetic('대한항공 최대주주 0.11%P 승부')
        self.assertGreater(len(cluster_items(items + [gap])), 1)

    def test_owner_result_price_excludes_rival_but_preserves_separate_purchase(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/nov06_owner_price_scope_observations.json').read_text(encoding='utf-8'))
        items = [classify_item(NewsItem(**{**row, 'published_at': datetime.fromisoformat(row['published_at'])}), self.config) for row in rows]
        owner = next(item for item in items if item.item.title.startswith('호반,'))
        rival = next(item for item in items if item.item.title.startswith('조원태,'))
        self.assertNotIn('price:370억원', material_event_facts([owner]))
        self.assertIn('price:370억원', material_event_facts([rival]))
        own_price = self.synthetic('호반, 한진칼 최대주주 등극…호반 370억원 추가 지분 인수',
                                   '호반의 추가 주식 매입 대금은 370억원이다.')
        self.assertIn('price:370억원', material_event_facts([own_price]))
        kim = self.synthetic('김동선, 1838억원 공개매수 마무리…한화M&S 최대주주 올라')
        self.assertIn('price:1838억원', material_event_facts([kim]))
        owner.item.raw_snippet += ' 조원태의 인수대금은 370억원이다.'
        self.assertNotIn('price:370억원', material_event_facts([owner]))
        full = [item for item in self.actual_identity_gaps() if '한진칼' in item.item.title]
        facts = material_event_facts(run_daily_preflight(full).clusters[0])
        self.assertNotIn('price:370억원', facts)
        # The source explicitly says Hoban itself filed the combination on
        # Nov2; this is not the rival purchase's price or regulatory action.
        self.assertIn('status:regulatory-review', facts)

    def test_owner_result_changed_stake_selects_visible_source_and_records_only_shown_fact(self):
        items = [item for item in self.actual_identity_gaps() if '한진칼' in item.item.title]
        result = run_daily_preflight(items)
        event_id = 'event:deal:한진칼|호반|strategic-stake'
        now = datetime.fromisoformat('2026-11-06T08:10:00+09:00')
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            ledger.write_text(json.dumps({'version': 1, 'events': {event_id: {
                'facts': ['party:호반', 'status:tender-offer', 'stake-ratio:20.15'],
                'facts_schema_version': 4, 'last_sent': '2026-09-28T08:30:00+09:00',
                'last_seen': '2026-09-28T08:30:00+09:00'}}}), encoding='utf-8')
            deltas = {}
            ids, statuses, facts = evaluate_event_history(result.items, ledger, as_of=now,
                clusters=result.clusters, fact_deltas=deltas, receipt_dir=Path(directory)/'receipts')
            self.assertIn('stake-ratio:20.69', deltas[event_id])
            gate = run_pre_send_quality_gate(result.clusters, selected_event_ids=ids, event_facts=facts, as_of=now)
            selected = select_telegram_delivery_event_ids(result.clusters, display_event_ids=gate.public_event_ids,
                event_statuses=statuses, event_fact_deltas=deltas)
            self.assertEqual(selected, [event_id])
            briefing = Briefing(now, result.items, [], delivery_clusters=result.clusters,
                display_event_ids=selected, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            text = render_telegram(briefing)
            self.assertEqual(text.count('원문 열기'), 1)
            self.assertIn('지분 20.69% 확보', text)
            self.assertIn('https://sateconomy.co.kr/news/view/1065593967907762', text)
            self.assertNotIn('관련 회사: 4년간', text)
            self.assertIn('stake-ratio:20.69', briefing.delivered_event_facts[event_id])
            record_sent_events(briefing, ledger, recorded_at=now)
            after_ids, after_statuses, _ = evaluate_event_history(result.items, ledger,
                as_of=now+timedelta(hours=1), clusters=result.clusters, receipt_dir=Path(directory)/'receipts')
            self.assertEqual(after_ids, [])
            self.assertEqual(after_statuses[event_id], 'unchanged')

    def test_owner_result_visible_ratio_excludes_gap_other_holder_and_future(self):
        for title in ('호반, 한진칼 최대주주로…조원태 측과 0.11%p 격차',
                      '호반, 한진칼 최대주주 됐다…조원태 지분 21.07% 확보 예정',
                      '호반, 한진칼 최대주주 됐다…조원태 지분 21.07% 확보',
                      '호반, 한진칼 최대주주 됐다…지분 21.07% 확보 예정'):
            item = self.synthetic(title, '호반이 한진칼 지분 20.69%를 확보했다.')
            self.assertFalse(any(fact.startswith('stake-ratio:') for fact in _telegram_title_facts(item, title)), title)
        item = self.synthetic('호반, 한진칼 최대주주 됐다…지분 20.69% 확보')
        self.assertIn('stake-ratio:20.69', _telegram_title_facts(item, item.item.title))
        for duration in ('4년간', '3개월째', '5일동안'):
            self.assertEqual(clean_company_candidate(duration), '')

    def test_owner_result_without_visible_stake_still_fails_closed(self):
        items = [item for item in self.actual_identity_gaps() if '한진칼' in item.item.title and '20.69' not in item.item.title]
        cluster = run_daily_preflight(items).clusters[0]
        event_id = history_event_id(cluster)
        self.assertEqual(select_telegram_delivery_event_ids([cluster], display_event_ids=[event_id],
            event_statuses={event_id:'updated'}, event_fact_deltas={event_id:['stake-ratio:20.69']}), [])

    def test_passive_sale_to_generic_buyer_keeps_named_target(self):
        title = '시지트로닉스, 화장품사에 매각…공시 빠진 2차 증자 변수'
        item = self.synthetic(title, '시지트로닉스 경영권 지분을 화장품 업체가 인수한다.')
        self.assertEqual(headline_primary_transaction_target(title), '시지트로닉스')
        self.assertEqual(history_event_id(cluster_items([item])[0]), 'event:ownership-transfer:시지트로닉스')
        other = self.synthetic('새봄, 화장품사에 매각…2차 증자')
        self.assertEqual(len(cluster_items([item, other])), 2)

    def test_confirmed_owner_result_not_hypothesis_or_unrelated_owner(self):
        self.assertIsNone(largest_shareholder_change_parties('김동선, 한화M&S 최대주주 돼도 별도 과제'))
        one = self.synthetic('한빛 최대주주 김철수 사장으로 변경…지분 32.99% 확보')
        two = self.synthetic('새봄 최대주주 김철수 사장으로 변경…지분 32.99% 확보')
        other = self.synthetic('한빛 최대주주 박영수 사장으로 변경…지분 33% 확보')
        self.assertEqual(len(cluster_items([one, two, other])), 3)

    def test_hanjin_group_and_short_owner_names_match(self):
        self.assert_one_event(('6447916', 'idxno=641959', '1065593967907762'))

    def test_each_owner_result_repost_alone_is_unchanged_next_day(self):
        for fragments in (('idxno=124467', '1793891110691382276'),
                          ('6447916', 'idxno=641959', '1065593967907762')):
            cluster = self.assert_one_event(fragments)
            sent_at = max(item.item.published_at for item in cluster.items)
            with tempfile.TemporaryDirectory() as directory:
                ledger = Path(directory) / 'events.json'
                ledger.write_text(json.dumps({'version': 1, 'events': {history_event_id(cluster): {
                    'facts': sorted(material_event_facts(cluster)), 'facts_schema_version': 4,
                    'first_seen': sent_at.isoformat(), 'last_seen': sent_at.isoformat(), 'last_sent': sent_at.isoformat(),
                }}}), encoding='utf-8')
                for fragment in fragments:
                    original = self.article(fragment).item
                    repeated = classify_item(NewsItem(original.title, 'https://another.example/'+fragment,
                        'fixture', sent_at + timedelta(days=1), original.raw_snippet), self.config)
                    display, statuses, _ = evaluate_event_history([repeated], ledger, as_of=sent_at + timedelta(days=1, hours=1))
                    self.assertFalse(display, (fragment, statuses))
                    self.assertEqual(set(statuses.values()), {'unchanged'})

    def test_non_entities_are_not_transaction_parties(self):
        for value in ('본격', '변경', '무증자', '프리', '회생법원에', '공개경쟁입찰로', '억원', '화장품사'):
            self.assertEqual(clean_company_candidate(value), '')
        for value in ('프리뉴', '프리드라이프', '본아이에프'):
            self.assertEqual(clean_company_candidate(value), value)
        self.assertEqual(clean_company_candidate('SK주식'), 'SK')

    def test_multiword_targets_keep_the_distinguishing_name(self):
        for title, target in (
            ('팔로알토 네트웍스, 클러치 시큐리티 인수 추진', '클러치 시큐리티'),
            ('캐딜락 F1팀 지분 매각 추진…FSG 협상', '캐딜락 F1팀'),
            ('하늘 F1팀 지분 매각 추진…새봄 협상', '하늘 F1팀'),
        ):
            self.assertEqual(headline_primary_transaction_target(title), target)
        self.assertEqual(explicit_funding_recipient('가상자산 보험사 소터 인슈어, 시리즈B 2차 투자 마쳐'), '소터 인슈어')

    def test_ipo_withdrawal_does_not_cancel_current_buyout(self):
        item = self.synthetic('SK㈜, SK에코플랜트 지분 100% 품는다… IPO 전격 철회',
            'SK는 공개매수 종료 후 주식교환 절차를 거쳐 지분 100%를 최종 확보할 방침이다.')
        facts = material_event_facts([item])
        self.assertNotIn('status:failed', facts)
        self.assertNotIn('status:completed', facts)

    def test_unset_sale_price_outweighs_headline_estimate(self):
        items = [self.article(fragment) for fragment in ('idxno=88958', 'idxno=325287')]
        facts = material_event_facts(items)
        self.assertFalse(any(fact.startswith('price:') for fact in facts), facts)
        signed = self.synthetic('글랜우드PE, 카리플렉스 1.7조원 인수 계약 체결',
            '글랜우드PE는 카리플렉스 주식매매계약을 체결했다.')
        signed.item.published_at = max(item.item.published_at for item in items) + timedelta(days=1)
        self.assertIn('price:1.7조원', material_event_facts(items + [signed]))

    def test_past_unpriced_deal_does_not_erase_current_signed_price(self):
        item = self.synthetic('푸른기업, 새봄 500억원 인수 계약 체결',
            '푸른기업은 새봄 주식매매계약을 체결했다. 지난해 다른 거래의 매각 가격은 확정되지 않았다.')
        self.assertIn('price:500억원', material_event_facts([item]))

    def test_same_total_paraphrase_keeps_funding_amount(self):
        first = self.article('A2026110317450003111')
        second = self.synthetic('무빈, 100억원 시리즈 A 투자 유치', '무빈은 시리즈A 투자 라운드에서 100억원을 확보했다고 밝혔다.')
        third = self.synthetic('무빈, 100억원 시리즈 A 투자 유치…새 투자자 합류', '무빈은 100억원의 투자를 확보했다.')
        third.item.published_at = second.item.published_at = first.item.published_at + timedelta(hours=1)
        cluster = cluster_items([first, second, third])[0]
        self.assertEqual(len(cluster.items), 3)
        self.assertFalse(funding_amount_review(cluster)['suppress_amount'])
        self.assertIn('amount:krw:100억', material_event_facts(cluster.items))

    def test_different_total_or_investor_contribution_stays_reviewed(self):
        for snippet in ('무빈은 120억원의 투자를 확보했다.', '무빈의 개별 투자금은 100억원이다.'):
            first = self.article('A2026110317450003111')
            other = self.synthetic('무빈, 시리즈 A 투자 유치', snippet)
            other.item.published_at = first.item.published_at
            self.assertTrue(funding_amount_review([first, other])['suppress_amount'])


if __name__ == '__main__':
    unittest.main()
