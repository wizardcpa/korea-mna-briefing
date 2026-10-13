import json
from datetime import datetime
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, headline_sale_process_target
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.taxonomy import current_event_evidence_text, current_transaction_clause


class RecoveredDomesticDealsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries=load_queries()
        rows=json.loads((Path(__file__).parent/'fixtures/oct13_recovered_deals_raw.json').read_text(encoding='utf-8'))['items']
        raw=[]
        for row in rows:
            row['published_at']=datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical,_=_coalesce_recent_canonical_items(raw)
        cls.items=[classify_item(item,cls.queries) for item in canonical]

    def test_current_premier_contract_excludes_other_historical_prices(self):
        item=next(c for c in self.items if '20100565' in c.item.url)
        self.assertEqual(item.item.metadata['transaction_party_roles'],{'buyer':['프리미어'],'target':['삼영검사엔지니어링']})
        facts=material_event_facts([item])
        self.assertEqual({f for f in facts if f.startswith('price:')},{'price:1000억원'})
        self.assertIn('status:contract',facts)
        self.assertNotIn('status:completed',facts)

    def test_named_manufacturer_sale_target_is_kept(self):
        item=next(c for c in self.items if '20100569' in c.item.url)
        self.assertEqual(item.item.metadata['transaction_party_roles'],{'target':['바임']})
        self.assertIn('바임',cluster_items([item])[0].key)
        self.assertEqual({f for f in material_event_facts([item]) if f.startswith('price:')},{'price:2조원'})
        self.assertNotIn('인수하며',item.item.metadata['companies'])

    def test_relative_noun_is_not_an_acquirer(self):
        item=next(c for c in self.items if '32114' in c.item.url)
        self.assertNotIn('곳이',item.item.metadata['companies'])
        for value in ('맺었다','인수하며','운용사들','따르면 프리미어는 NH PE'):
            self.assertEqual(clean_company_candidate(value),'')
        for value in ('맺음테크','운용사들테크','인수산업'):
            self.assertEqual(clean_company_candidate(value),value)

    def test_explicit_sale_targets_survive_final_identity_gate(self):
        for url_part,target in (('20100569','바임'),('32114','화일약품')):
            with self.subTest(target=target):
                item=next(c for c in self.items if url_part in c.item.url)
                clusters=cluster_items([item])
                event_id=history_event_id(clusters[0])
                self.assertEqual(event_id,'event:ownership-transfer:'+target)
                result=run_pre_send_quality_gate(clusters,selected_event_ids=[event_id],
                    as_of=datetime.fromisoformat('2026-10-13T08:10:00+09:00'))
                self.assertEqual(result.public_event_ids,[event_id])

    def test_passive_relative_clause_does_not_make_buyer_the_sale_target(self):
        for passive in ('팔리는', '팔리게 된'):
            with self.subTest(passive=passive):
                items=[]
                for index,target in enumerate(('누리기업', '새빛기업')):
                    title=f'가람제약, 750억원에 {passive} {target} 인수 추진'
                    self.assertEqual(headline_sale_process_target(title),'')
                    item=classify_item(NewsItem(title,
                        f'https://example.test/relative-sale/{index}','example.test',
                        datetime.fromisoformat('2026-10-13T08:00:00+09:00'),
                        f'가람제약은 {target} 지분 100% 인수를 검토하고 있다.'),self.queries)
                    self.assertNotIn('가람제약',item.item.metadata.get('transaction_party_roles',{}).get('target',[]))
                    items.append(item)
                clusters=cluster_items(items)
                self.assertEqual(len(clusters),2)
                self.assertEqual({history_event_id(cluster) for cluster in clusters},
                    {'event:ownership-transfer:누리기업','event:ownership-transfer:새빛기업'})

    def test_year_only_history_uses_article_date_and_preserves_current_contrast(self):
        self.assertEqual(current_transaction_clause('가람은 2020년 누리를 200억원에 인수했다.',reference_year=2026),'')
        self.assertEqual(current_transaction_clause('2020년 인수했지만 현재 1000억원에 매각한다.',reference_year=2026),'현재 1000억원에 매각한다.')
        for text in ('2026년 누리를 1000억원에 인수했다.','2020년 설립한 누리를 1000억원에 인수했다.'):
            self.assertEqual(current_transaction_clause(text,reference_year=2026),text)

    def test_real_current_conflicting_prices_are_not_discarded(self):
        item=classify_item(NewsItem('가람기업, 1000억원에 누리기업 인수 계약 체결',
            'https://example.test/deal','example.test',datetime.fromisoformat('2026-10-13T08:00:00+09:00'),
            '현재 가람기업의 누리기업 인수대금은 900억원이다.'),self.queries)
        self.assertEqual({f for f in material_event_facts([item]) if f.startswith('price:')},{'price:1000억원','price:900억원'})

    def test_prior_financial_year_does_not_date_current_acquisition(self):
        for description in ('매출 100억원을 기록한', '영업이익 20억원을 올린', '설립한'):
            text=f'삼성SDS는 2025년 {description} 우정항공 지분 100%를 인수하는 계약을 체결했다.'
            with self.subTest(description=description):
                self.assertEqual(current_transaction_clause(text,reference_year=2026),text)
                item=NewsItem('삼성SDS, 우정항공 인수 추진','https://example.test/contract','example.test',
                    datetime.fromisoformat('2026-10-13T08:00:00+09:00'),text)
                item=classify_item(item,self.queries).item
                self.assertIn('계약을 체결했다',current_event_evidence_text(item))

    def test_current_year_contrast_survives_a_different_historical_deal(self):
        for current in ('올해 10월에는 별빛운송을 500억원에 인수했다.',
                        '2026년 10월 별빛운송 인수 계약을 체결했다.'):
            with self.subTest(current=current):
                text='가람산업은 2023년 누리물류를 200억원에 인수했고 '+current
                self.assertEqual(current_transaction_clause(text,reference_year=2026),current)
        self.assertEqual(current_transaction_clause(
            '가람산업은 2023년 누리물류를 200억원에 인수했고 2024년 별빛운송을 800억원에 인수했다.',
            reference_year=2026),'')
