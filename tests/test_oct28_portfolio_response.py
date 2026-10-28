from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.company_extractor import attach_companies, portfolio_finance_rebuttal_evidence
from newsclipper.event_history import _validated_portfolio_response_aliases, evaluate_event_history, history_event_id, material_event_facts, record_sent_events
from newsclipper.issues import cluster_items, verified_typed_event_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json, render_telegram, select_telegram_delivery_event_ids


NOW = datetime.fromisoformat('2026-10-28T08:10:00+09:00')


class PortfolioResponseEvidenceTest(unittest.TestCase):
    def actual(self):
        raw=json.loads((Path(__file__).parent/'fixtures/oct28_portfolio_response_observations.json').read_text(encoding='utf-8'))['items']
        return _coalesce_recent_canonical_items([NewsItem(**{**row,'published_at':datetime.fromisoformat(row['published_at'])}) for row in raw])[0]

    def test_actual_response_has_named_subjects_and_same_explicit_finance_claim(self):
        count=0
        for item in self.actual():
            proof=portfolio_finance_rebuttal_evidence(item.title,item.raw_snippet)
            if 'kyeonggi' in item.url:
                self.assertFalse(proof)
                continue
            count+=1
            self.assertTrue(proof,item.title)
            self.assertEqual(proof['claim_signature'],'past-acquisition-actual-borrowing:10000억원')
            self.assertTrue(proof['targets'])
            attach_companies(item)
            self.assertTrue(set(proof['targets']).issubset(item.metadata['companies']))
            self.assertEqual(item.metadata['transaction_party_roles'],{})
            if 'lawissue.co.kr' in item.url:
                # This full title was recovered from the archived article in
                # the saved preview, rather than inferred from the cut feed.
                recovered = portfolio_finance_rebuttal_evidence(
                    'MBK파트너스, 오스템임플란트 고용·차입 논란 반박…홈플러스에 4000억원 지원 주장',
                    item.raw_snippet)
                self.assertEqual(recovered['claim_signature'], proof['claim_signature'])
                self.assertEqual(set(recovered['targets']), {'오스템임플란트', '홈플러스'})
        self.assertEqual(count,7)

    def test_new_deal_or_new_financing_execution_is_not_a_past_response(self):
        snippet='공개매수 완료 후 실제 실행된 차입금은 1조원이라고 설명했다.'
        for title in (
            '하늘PE, 새빛소재 인수 완료…차입금 1조원',
            '하늘PE, 새빛소재 논란 반박…추가 지원 4000억원 집행',
            '하늘PE, 새빛소재 논란 반박…실사 완료',
            '하늘PE, 새빛소재 논란 반박…인수 계약 체결',
            '하늘PE, 새빛소재 논란 반박…공개매수 신고서 제출',
            '하늘PE, 새빛소재 논란 반박…금감원 조사 착수',
            '하늘PE, 새빛소재 논란 반박…검찰 고발',
        ):
            self.assertFalse(portfolio_finance_rebuttal_evidence(title,snippet),title)
        self.assertFalse(portfolio_finance_rebuttal_evidence('하늘PE, 새빛소재 논란 반박','새빛소재 인수를 검토한다.'))
        self.assertFalse(portfolio_finance_rebuttal_evidence('하늘PE, 새빛소재 논란 반박',snippet+' 실제 차입금은 2조원이라고 밝혔다.'))

    def test_only_explicit_response_publication_date_is_attached(self):
        title='하늘PE, 새빛소재 논란 반박'
        detail='공개매수 완료 후 실제 실행된 차입금은 1조원이라고 설명했다.'
        self.assertNotIn('statement_date',portfolio_finance_rebuttal_evidence(title,detail))
        self.assertEqual(portfolio_finance_rebuttal_evidence(title,'10월 27일 발표한 해명자료에서 '+detail)['statement_date'],'10월27일')

    def classified(self):
        return [classify_item(item, load_queries()) for item in self.actual()]

    def test_actual_seven_responses_form_one_commentary_separate_from_option_dispute(self):
        for source in (self.classified(), list(reversed(self.classified()))):
            preflight = run_daily_preflight(source)
            self.assertEqual(len(preflight.clusters), 2)
            response = next(c for c in preflight.clusters if len(c.items) == 7)
            dispute = next(c for c in preflight.clusters if len(c.items) == 1)
            self.assertIn('kyeonggi.com', dispute.representative.item.url)
            self.assertTrue(all(item.event_type == 'market_insight' for item in response.items))
            self.assertEqual(set(material_event_facts(response.items)), {'status:observed'})
            self.assertTrue(verified_typed_event_key(response).startswith('report:portfolio-response:'))
            briefing = Briefing(NOW, preflight.items, [], delivery_clusters=preflight.clusters)
            data = json.loads(render_json(briefing))
            card = next(event for event in data['events'] if len(event['source_links']) == 7)
            self.assertNotEqual(card['event_id'], history_event_id(dispute))
            output = render_telegram(briefing)
            self.assertIn('시장 동향', output)
            self.assertNotIn('- 거래액', output)
            self.assertNotIn('- 공개매수', output)

    def test_exact_source_variants_are_unchanged_next_day_even_as_single_new_urls(self):
        items = [item for item in self.classified() if 'kyeonggi' not in item.item.url]
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            deltas = {}
            display, statuses, facts = evaluate_event_history(items, ledger, as_of=NOW, clusters=clusters, fact_deltas=deltas)
            briefing = Briefing(NOW, items, [], delivery_clusters=clusters, display_event_ids=display,
                                event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            render_telegram(briefing)
            record_sent_events(briefing, ledger, recorded_at=NOW)
            before = ledger.read_bytes()
            saved = json.loads(before)['events']
            saved_id = history_event_id(clusters[0])
            for corrupt in ('target', 'future-date'):
                altered = deepcopy(saved[saved_id])
                row = altered['portfolio_response_sources'][0]
                if corrupt == 'target':
                    row['title'] = row['title'].replace('오스템임플란트', '새빛기계').replace('오스템', '새빛기계')
                else:
                    row['published_at'] = (NOW+timedelta(days=2)).isoformat()
                self.assertEqual(_validated_portfolio_response_aliases(saved_id, altered, NOW+timedelta(days=1)), set())
            for members in ([item] for item in items):
                again = deepcopy(members)
                again[0].item.url = 'https://new-publisher.example/reposted'
                again[0].item.published_at += timedelta(days=1)
                again[0].item.metadata = {}
                repeated_clusters = cluster_items(again)
                repeated_deltas = {}
                redisplay, restatus, _ = evaluate_event_history(again, ledger, as_of=NOW+timedelta(days=1),
                    clusters=repeated_clusters, fact_deltas=repeated_deltas)
                selected = select_telegram_delivery_event_ids(repeated_clusters, display_event_ids=redisplay,
                    event_statuses=restatus, event_fact_deltas=repeated_deltas)
                self.assertEqual(selected, [], (again[0].item.title, restatus))
                self.assertNotIn('new', restatus.values())
            self.assertEqual(ledger.read_bytes(), before)
            for replacement in ('amount', 'target', 'statement-date'):
                changed = deepcopy(items[:1])
                changed[0].item.url = 'https://new-publisher.example/changed-' + replacement
                changed[0].item.published_at += timedelta(days=1)
                changed[0].item.metadata = {}
                if replacement == 'amount':
                    changed[0].item.raw_snippet = changed[0].item.raw_snippet.replace('차입금은 1조원', '차입금은 2조원').replace('차입금 1조원', '차입금 2조원')
                    self.assertIn('2조원', changed[0].item.raw_snippet)
                elif replacement == 'target':
                    changed[0].item.title = changed[0].item.title.replace('오스템임플란트', '새빛기계').replace('오스템', '새빛기계')
                else:
                    changed[0].item.raw_snippet = '10월 28일 발표한 해명자료에서 ' + changed[0].item.raw_snippet
                changed_clusters = cluster_items(changed)
                _, status, _ = evaluate_event_history(changed, ledger, as_of=NOW+timedelta(days=1), clusters=changed_clusters)
                self.assertIn('new', status.values(), replacement)

    def test_named_subjects_claims_and_statement_dates_bound_reconciliation(self):
        snippet = '공개매수 완료 후 실제 실행된 차입금은 1조원이라고 설명했다.'
        def item(title, detail=snippet):
            return classify_item(NewsItem(title, 'https://fixture.example/' + title + detail, 'fixture', NOW, detail), load_queries())
        common = '하늘PE, 새빛소재·푸른상사 부실화 주장 반박'
        first = item(common)
        different_target = item('하늘PE, 노을기계·푸른상사 부실화 주장 반박')
        different_claim = item(common, snippet.replace('1조원', '2조원'))
        self.assertEqual(len(cluster_items([first, different_target, different_claim])), 3)
        dated = [item(common, f'10월 {day}일 발표한 해명자료에서 ' + snippet) for day in (26, 27)]
        self.assertEqual(len(cluster_items(dated)), 2)
        # An ambiguous short name cannot connect two distinct target pairs.
        ambiguous = [item('하늘PE, ' + subjects + ' 부실화 주장 반박') for subjects in
                     ('새빛·푸른상사', '새빛소재·푸른상사', '새빛기계·푸른상사')]
        self.assertEqual(len(cluster_items(ambiguous)), 3)

    def test_saved_canonical_response_cannot_forge_typed_history(self):
        item = self.classified()[0]
        item.item.title = '하늘PE, 새빛소재 인수 계약 체결'
        item.item.metadata['canonical_portfolio_response'] = {
            'speaker': 'mbk', 'as_of': 'undated', 'subjects': ['오스템임플란트'],
            'claim_signature': 'past-acquisition-actual-borrowing:10000억원'}
        self.assertFalse(verified_typed_event_key([item]).startswith('report:portfolio-response:'))


if __name__=='__main__':unittest.main()
