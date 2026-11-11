"""Nov. 11 retained observations, actual prior receipts and guarded counterexamples."""
import copy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    acquisition_participation_evidence, clean_company_candidate,
    evidence_transaction_target, explicit_funding_recipient, funding_operator_evidence,
    headline_primary_transaction_clause, headline_primary_transaction_target,
)
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id, material_event_facts
from newsclipper.issues import canonical_company_name, cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


NOW = datetime.fromisoformat('2026-11-11T08:12:00+09:00')
FUNDING = 'event:funding:하이템포왈츠:round:pre-a'
CENTRAL = 'event:ownership-transfer:중앙일보'
PARTICIPATION = 'event:deal:캐노피우스|한국투자공사|strategic-stake'


class November11IdentityEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        cls.fixture = json.loads((Path(__file__).parent / 'fixtures/nov11_identity_observations.json').read_text(encoding='utf-8'))
        raw = []
        for row in copy.deepcopy(cls.fixture['items']):
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        cls.actual_items = [classify_item(row, cls.config) for row in canonical]

    def actual(self, fragment):
        return copy.deepcopy(next(item for item in self.actual_items if fragment in item.item.url))

    def article(self, title, snippet='', *, day=NOW, suffix=''):
        return classify_item(NewsItem(title, 'https://synthetic.test/' + hashlib.sha256((title + suffix).encode()).hexdigest()[:16],
                                     'synthetic', day, snippet, 'news_search'), self.config)

    def actual_history(self, directory, *, valid=True):
        root = Path(directory)
        ledger = root / 'events.json'
        ledger.write_text(json.dumps({'version': 1, 'events': self.fixture['prior_events']}, ensure_ascii=False), encoding='utf-8')
        receipts = root / 'receipts'
        for record in copy.deepcopy(self.fixture['receipts']):
            path = receipts / record['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            if not valid:
                for message in record['payload']['delivery']['messages']:
                    message['sha256'] = 'invalid'
            path.write_text(json.dumps(record['payload'], ensure_ascii=False), encoding='utf-8')
        return ledger, receipts

    def test_actual_investor_variants_share_one_minority_event_and_keep_parent_role(self):
        items = [self.actual('362227'), self.actual('2026111013293735763')]
        self.assertEqual(canonical_company_name('KIC'), canonical_company_name('한국투자공사'))
        self.assertNotEqual(canonical_company_name('KIC'), canonical_company_name('한국투자금융지주'))
        for item in items:
            evidence = acquisition_participation_evidence(item.item.title, item.item.raw_snippet)
            self.assertEqual((evidence['target'], evidence['lead_buyer'], evidence['stake_percent']), ('캐노피우스', '삼성화재', 7.0))
            self.assertEqual((item.event_type, item.control_effect), ('minority_equity', 'non_control'))
            self.assertEqual(item.item.metadata['transaction_party_roles']['target'], ['캐노피우스'])
            self.assertEqual(history_event_id(cluster_items([item])[0]), PARTICIPATION)
        self.assertEqual([(history_event_id(c), len(c.items)) for c in cluster_items(items)], [(PARTICIPATION, 2)])
        self.assertEqual([(history_event_id(c), len(c.items)) for c in cluster_items(items[::-1])], [(PARTICIPATION, 2)])
        parent = self.article('삼성화재, 캐노피우스 경영권 인수 계약 체결', '삼성화재가 캐노피우스 지분 60%를 인수한다.')
        clusters = cluster_items(items + [parent])
        self.assertEqual(len(clusters), 2, 'Investor contribution must retain its own legal role, even if rendering bundles it.')

    def test_participant_identity_requires_own_stake_target_and_other_lead(self):
        title = '새봄, 한빛과 英보험사 공동인수'
        snippet = '새봄은 한빛이 주도하는 푸른보험 지분 인수 거래에 공동투자자로 참여한다. 새봄은 푸른보험 지분 약 7%를 확보할 예정이다.'
        self.assertEqual(acquisition_participation_evidence(title, snippet)['target'], '푸른보험')
        for body in (snippet.replace('7%', '60%'), snippet.replace('새봄은 푸른보험 지분 약 7%', '한빛은 푸른보험 지분 약 7%'),
                     '새봄과 한빛이 푸른보험을 공동인수하고 공동지배한다.',
                     snippet + ' 새봄은 푸른보험 지분 60%를 확보한다고 밝혔다.',
                     snippet + ' 새봄은 푸른보험 경영권 확보를 확정했다.'):
            self.assertFalse(acquisition_participation_evidence(title, body), body)
        other = self.article(title.replace('英보험사', '다른보험사'), snippet.replace('푸른보험', '누리보험'))
        current = self.article(title, snippet)
        self.assertEqual(len(cluster_items([current, other])), 2)

    def test_actual_brand_funding_uses_legal_recipient_and_actual_nov10_sent_baseline(self):
        current = self.actual('298135')
        relation = funding_operator_evidence(current.item.title, current.item.raw_snippet)
        self.assertEqual((relation['brand'], relation['operator']), ('모토몬트', '하이템포왈츠'))
        self.assertEqual(explicit_funding_recipient(current.item.title, current.item.raw_snippet), '하이템포왈츠')
        cluster = cluster_items([current])[0]
        self.assertEqual(history_event_id(cluster), FUNDING)
        self.assertEqual(material_event_facts(cluster), {'round:pre-a', 'amount:krw:12억'})
        with tempfile.TemporaryDirectory() as directory:
            ledger, receipts = self.actual_history(directory)
            before = ledger.read_bytes()
            display, statuses, _ = evaluate_event_history([current], ledger, as_of=NOW, receipt_dir=receipts)
            self.assertEqual(display, [])
            self.assertEqual(statuses[FUNDING], 'unchanged')
            self.assertEqual(ledger.read_bytes(), before)
            later = self.article('모토몬트, 시리즈A 30억 투자 유치', '브랜드 모토몬트 운영사 하이템포왈츠가 시리즈A 30억원 투자를 유치했다.')
            self.assertTrue(evaluate_event_history([later], ledger, as_of=NOW, receipt_dir=receipts)[0])

    def test_brand_relation_is_observation_scoped_not_global_alias(self):
        title = '모토몬트, 프리A 12억 투자 유치'
        for body in ('지난해 브랜드 모토몬트 운영사 하이템포왈츠가 12억원 투자를 유치했다.',
                     '브랜드 모토몬트 운영사 하이템포왈츠가 독립 법인으로 분사한 모토몬트에 투자했다.',
                     '브랜드 모토몬트 운영사 하이템포왈츠가 투자를 지원했다.'):
            self.assertFalse(funding_operator_evidence(title, body), body)
        self.assertNotEqual(canonical_company_name('모토몬트'), canonical_company_name('하이템포왈츠'))
        different = self.article(title, '브랜드 모토몬트 운영사 새봄코스메틱이 12억원 투자를 유치했다.')
        self.assertEqual(history_event_id(cluster_items([different])[0]), 'event:funding:새봄코스메틱:round:pre-a')

    def test_verified_brand_receipt_can_bridge_legal_name_without_swallowing_new_round(self):
        current = self.actual('298135')
        sent_title = '모토몬트, 프리A 12억 투자 유치'
        sent_at = NOW - timedelta(days=1)
        url = 'https://prior.example/brand-story'
        for valid in (True, False):
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                ledger = root / 'events.json'
                ledger.write_text(json.dumps({'version': 1, 'events': {'event:funding:모토몬트:round:pre-a': {
                    'facts': ['amount:krw:12억', 'round:pre-a'], 'observed_facts': ['amount:krw:12억', 'round:pre-a'],
                    'facts_schema_version': 4, 'last_sent': sent_at.isoformat(), 'last_seen': sent_at.isoformat(),
                    'observed_url_hashes': [event_url_hash(url)]}}}, ensure_ascii=False), encoding='utf-8')
                text = f'1. <b>{sent_title}</b>\n<a href="{url}">원문 열기 ↗</a>'
                receipt = {'status': 'delivered', 'channel': 'telegram', 'sent_at': sent_at.isoformat(), 'delivery': {'messages': [
                    {'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest() if valid else 'invalid'}]}}
                receipts = root / 'receipts' / sent_at.date().isoformat()
                receipts.mkdir(parents=True)
                (receipts / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False), encoding='utf-8')
                display, _, _ = evaluate_event_history([current], ledger, as_of=NOW, receipt_dir=receipts.parent)
                self.assertEqual(bool(display), not valid)
                tranche = self.article('모토몬트, 프리A 2차 12억 투자 유치', '브랜드 모토몬트 운영사 하이템포왈츠가 프리A 2차로 12억원 투자를 유치했다.')
                self.assertTrue(evaluate_event_history([tranche], ledger, as_of=NOW, receipt_dir=receipts.parent)[0])

    def test_actual_mixed_central_headline_reuses_nov9_contract_without_jtbc_notice(self):
        current = self.actual('no=62048')
        self.assertEqual(headline_primary_transaction_clause(current.item.title), '중앙, 다우·CJ 컨소와 신주인수계약 체결')
        self.assertEqual(headline_primary_transaction_target(current.item.title, current.item.raw_snippet), '중앙일보')
        facts = material_event_facts([current])
        self.assertEqual(facts, {'stage:confirmed', 'status:contract'})
        with tempfile.TemporaryDirectory() as directory:
            ledger, receipts = self.actual_history(directory)
            before = ledger.read_bytes()
            display, statuses, _ = evaluate_event_history([current], ledger, as_of=NOW, receipt_dir=receipts)
            self.assertEqual(display, [])
            self.assertEqual(statuses[CENTRAL], 'unchanged')
            self.assertEqual(ledger.read_bytes(), before)
            closing = self.article('중앙일보, 다우·CJ컨소시엄 인수 거래 종결', '오늘 중앙일보 인수 거래가 종결됐다.')
            self.assertTrue(evaluate_event_history([closing], ledger, as_of=NOW, receipt_dir=receipts)[0])
            new_buyer = self.article('중앙일보, 한빛·누리 컨소와 신주인수계약 체결', '중앙일보는 새로운 컨소시엄과 계약했다.')
            self.assertTrue(evaluate_event_history([new_buyer], ledger, as_of=NOW, receipt_dir=receipts)[0])
        with tempfile.TemporaryDirectory() as directory:
            ledger, receipts = self.actual_history(directory, valid=False)
            self.assertTrue(evaluate_event_history([current], ledger, as_of=NOW, receipt_dir=receipts)[0])

    def test_generic_risk_word_is_not_company_but_brand_substring_is_preserved(self):
        for word in ('위기', '위기에', '위기로', '위기는', '위기까지', '위험에', '우려로', '난항을', '불확실성이'):
            self.assertEqual(clean_company_candidate(word), '', word)
        for name in ('위기테크', '위기이노베이션', '위험관리연구소'):
            self.assertEqual(clean_company_candidate(name), name)

    def test_actual_homeplus_source_uses_sale_subject_not_inflected_risk_word(self):
        raw = [copy.deepcopy(row) for row in self.fixture['items'] if '303305' in row['url']]
        self.assertEqual(len(raw), 3, 'Keep every retained raw query observation, including truncated titles.')
        raw_items = []
        for row in raw:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw_items.append(NewsItem(**row))
        for item in copy.deepcopy(raw_items):
            classified = classify_item(item, self.config)
            self.assertNotIn('위기에', classified.item.metadata.get('companies', []))
        # One query excerpt is truncated before the adviser role. Use the
        # same canonical-URL coalescing as production, retaining the two
        # full role clauses instead of inventing evidence for that excerpt.
        canonical, _ = _coalesce_recent_canonical_items(raw_items)
        self.assertEqual(len(canonical), 1)
        rows = [classify_item(item, self.config) for item in canonical]
        restored = copy.deepcopy(rows[0])
        restored.item.title = '현금 대신 보증금 털어 납품대금 막은 홈플러스…공급 중단 위기에 매각도 표류'
        rows.append(classify_item(restored.item, self.config))
        for item in rows:
            self.assertEqual(evidence_transaction_target(item.item.title, item.item.raw_snippet), '홈플러스')
            self.assertEqual(item.item.metadata['companies'], ['홈플러스'])
            self.assertEqual(item.item.metadata['transaction_party_roles'], {'target': ['홈플러스']})
            self.assertEqual(history_event_id(cluster_items([item])[0]), 'event:ownership-transfer:홈플러스')
        self.assertEqual(len(cluster_items(rows)), 1)
        title, snippet = rows[-1].item.title, rows[-1].item.raw_snippet
        self.assertEqual(evidence_transaction_target(title, snippet.replace('홈플러스와', '다른회사와')), '')
        self.assertEqual(evidence_transaction_target(title, snippet.replace('홈플러스와 매각', '지난해 홈플러스와 매각')), '')
        self.assertEqual(evidence_transaction_target(title.replace('매각도', '자회사 매각도'), snippet), '')


if __name__ == '__main__':
    unittest.main()
