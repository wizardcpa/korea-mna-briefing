import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.event_history import material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts, _cluster_primary_item
from newsclipper.taxonomy import is_transaction_enforcement_coverage, tender_offer_claim_context

ROOT=Path(__file__).resolve().parents[1]


class October28JypCompleteEditorialFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config=json.loads((ROOT/'config/queries.json').read_text(encoding='utf-8'))
        rows=json.loads((ROOT/'tests/fixtures/oct28_jyp_full_observations.json').read_text(encoding='utf-8'))['items']
        items=[]
        for row in rows:
            row=copy.deepcopy(row);row['published_at']=datetime.fromisoformat(row['published_at'])
            items.append(NewsItem(**row))
        cls.merged,cls.coalescing=_coalesce_recent_canonical_items(items)
        cls.classified=[classify_item(item,cls.config) for item in cls.merged]
        cls.relevant=[item for item in cls.classified if is_relevant(item.item,item)]
        cls.preflight=run_daily_preflight(cls.relevant)

    def test_every_actual_eligible_jyp_article_joins_one_claim_event(self):
        self.assertEqual(len(self.merged),32)
        self.assertEqual(len(self.relevant),16)
        self.assertEqual(len(self.preflight.clusters),1)
        self.assertEqual(len(self.preflight.clusters[0].items),16)
        facts=material_event_facts(self.preflight.clusters[0])
        self.assertTrue({'status:tender-claim','status:tender-claim-warning','status:tender-claim-denied'}.issubset(facts),facts)
        self.assertFalse({'stage:confirmed','status:tender-offer','status:contract','status:completed'}.intersection(facts),facts)

    def test_delivery_exposes_warning_and_denial_without_hidden_facts(self):
        self.assertEqual(len(self.preflight.clusters),1)
        cluster=self.preflight.clusters[0]
        text='\n'.join(_telegram_cluster_lines(cluster,1,False))
        self.assertIn('해명·주의',text)
        self.assertTrue('제안받은 바 없다' in text or '인수 제안 없어' in text,text)
        self.assertTrue(any(term in text for term in ('경고','예의주시','수상한','신고서도 없이')),text)
        delivered=_telegram_delivered_facts(cluster)
        self.assertTrue({'status:tender-claim-warning','status:tender-claim-denied'}.issubset(delivered),delivered)
        self.assertFalse({'stage:confirmed','status:tender-offer','status:contract','status:completed'}.intersection(delivered),delivered)
        self.assertNotIn('관련 회사: 투자그룹', text)
        for article in cluster.items:
            self.assertNotIn('투자그룹', article.item.metadata.get('companies', []))

    def test_body_qualified_neutral_representative_uses_an_explicit_source_headline(self):
        original=next(item for item in self.relevant if '4DJGGEHGUVC3' in item.item.url)
        warning=next(item for item in self.relevant if 'sedaily.com/article/20106722' in item.item.url)
        response=next(item for item in self.relevant if 'idxno=16259939' in item.item.url)
        self.assertEqual(tender_offer_claim_context(original.item.title,original.item.raw_snippet),'claim')
        self.assertEqual(tender_offer_claim_context(original.item.title),'')
        cluster=IssueCluster('same-jyp',original,[original,warning,response])
        displayed=_cluster_primary_item(cluster)
        self.assertTrue(tender_offer_claim_context(displayed.item.title))
        self.assertNotEqual(displayed.item.url,original.item.url)
        self.assertFalse({'stage:confirmed','status:tender-offer'}.intersection(_telegram_delivered_facts(cluster)))

    def test_unrelated_denials_and_real_filings_do_not_downgrade_normal_tenders(self):
        title='누리그룹, 한빛 지분 최대 50% 공개매수 추진'
        for snippet in ('푸른기업은 지분 인수 제안을 받은 적이 없다고 밝혔다.',
                        '지난해 한빛은 지분 인수 제안을 받은 적이 없다고 밝혔다.',
                        '한빛은 인수 제안을 받은 적이 없다고 밝혔다. 한빛 공개매수 신고서를 제출했다.'):
            with self.subTest(snippet=snippet):
                self.assertEqual(tender_offer_claim_context(title,snippet),'')
        self.assertEqual(tender_offer_claim_context('누리그룹, 한빛 공개매수 신고서 제출','한빛은 인수 제안을 받은 적이 없다고 밝혔다.'),'')
        self.assertEqual(tender_offer_claim_context('한빛 인수하겠다던 누리, 실체도 불분명','다른기업의 과거 공개매수 계획을 설명했다.'),'')
        self.assertEqual(tender_offer_claim_context('한빛 인수하겠다던 누리, 실체도 불분명','한빛전자 공개매수 계획을 설명했다.'),'')

    def test_conditional_tender_monitoring_does_not_hide_actual_enforcement(self):
        for title in (
            '금감원, 한빛 공개매수 예고 예의주시…불공정거래 의심 시 조사',
            '금감원 한빛 공개매수 예의주시…불공정거래 의심 시 조사착수',
        ):
            with self.subTest(title=title):
                self.assertFalse(is_transaction_enforcement_coverage(title))
        for title in (
            '금감원, 한빛 공개매수 불공정거래 조사 착수 발표',
            '금감원, 한빛 공개매수 불공정거래 혐의 검찰 고발',
            '금감원, 한빛 공개매수 예의주시…불공정거래 의심 시 조사 착수 결정',
        ):
            with self.subTest(title=title):
                self.assertTrue(is_transaction_enforcement_coverage(title))

    def test_generic_investment_group_is_not_a_company_but_named_groups_survive(self):
        for value in ('투자그룹', '투자 그룹', '해외 투자그룹', '일본계투자그룹', '미국계 투자자 그룹'):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), '')
        for value in ('한국투자금융그룹', '더넥스록그룹', 'JB금융그룹', '바른투자그룹'):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), value)


if __name__=='__main__':
    unittest.main()
