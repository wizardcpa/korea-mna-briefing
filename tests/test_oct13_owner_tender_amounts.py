import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import NewsItem, Briefing
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import _transaction_amount_role_review, run_pre_send_quality_gate
from newsclipper.renderers import render_json, render_telegram


class OwnerTenderAmountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries=load_queries()
        rows=json.loads((Path(__file__).parent/'fixtures/oct13_hanwha_amount_raw.json').read_text(encoding='utf8'))['items']
        raw=[]
        for row in rows:
            row['published_at']=datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical,_=_coalesce_recent_canonical_items(raw)
        classified=[classify_item(i,cls.queries) for i in canonical]
        preflight=run_daily_preflight([i for i in classified if is_relevant(i.item,i)])
        cls.cluster=next(c for c in preflight.clusters if '김동선|한화m&s|strategic-stake' in c.key)

    def test_actual_disputed_headline_is_preserved_for_review_and_amount_free_offer_survives(self):
        cluster=copy.deepcopy(self.cluster)
        prices=sorted(f for f in material_event_facts(cluster) if f.startswith('price:'))
        review=_transaction_amount_role_review(cluster,prices)
        self.assertTrue(review['suppress_amount'],review)
        self.assertEqual(review['review_kind'],'owner_tender_headline_claim_quarantine')
        self.assertEqual(review['quarantined_amount_claims'][0]['amount_eok'],'1400')
        self.assertEqual(review['quarantined_amount_claims'][0]['current_body_amount_eok'],'1284.8')
        self.assertIn('price_per_share',{r['role'] for r in review['claims']})
        self.assertIn('historical_background',{r['role'] for r in review['claims']})
        event_id=history_event_id(cluster)
        quality=run_pre_send_quality_gate([cluster],selected_event_ids=[event_id])
        self.assertEqual(quality.public_event_ids,[event_id],quality.review_entries)
        briefing=Briefing(datetime.fromisoformat('2026-10-13T08:10:00+09:00'),list(cluster.items),[],delivery_clusters=[cluster],display_event_ids=[event_id])
        text=render_telegram(briefing)
        payload=json.loads(render_json(briefing))
        self.assertEqual(payload['delivery_card_count'],1)
        self.assertIn('공개매수',text)
        for amount in ('1400억','1285억','1284억','8000원'):
            self.assertNotIn(amount,text)
        self.assertFalse(any(f.startswith('price:') for facts in briefing.delivered_event_facts.values() for f in facts))

    def test_two_explicit_current_purchase_totals_stay_held(self):
        cluster=copy.deepcopy(self.cluster)
        other=copy.deepcopy(next(i for i in cluster.items if '135586' in i.item.url))
        other.item.url='https://example.test/competing-current-total'
        other.item.raw_snippet='김동선 한화M&S 사장은 지분 19% 공개매수에 나선다. 주식 매입대금은 1400억원이다. 주당 8000원이다.'
        cluster.items.append(other)
        event_id=history_event_id(cluster)
        quality=run_pre_send_quality_gate([cluster],selected_event_ids=[event_id])
        self.assertEqual(quality.public_event_ids,[])
        self.assertIn('conflicting_transaction_amounts',quality.review_entries[0].reason_codes)

    def test_inconsistent_headline_without_own_explicit_current_body_amount_stays_held(self):
        cluster=copy.deepcopy(self.cluster)
        for item in cluster.items:
            if '135586' in item.item.url:
                item.item.raw_snippet='김동선 한화M&S 사장이 지분 19% 공개매수에 나선다.'
        prices=sorted(f for f in material_event_facts(cluster) if f.startswith('price:'))
        self.assertFalse(_transaction_amount_role_review(cluster,prices)['suppress_amount'])

    def test_different_unit_prices_stay_held(self):
        cluster=copy.deepcopy(self.cluster)
        item=next(i for i in cluster.items if '135586' in i.item.url)
        item.item.raw_snippet+=' 주당 9000원에 공개매수한다.'
        prices=sorted(f for f in material_event_facts(cluster) if f.startswith('price:'))
        self.assertFalse(_transaction_amount_role_review(cluster,prices)['suppress_amount'])

    def test_current_consideration_with_unverified_parties_cannot_be_ignored(self):
        cluster=copy.deepcopy(self.cluster)
        other=copy.deepcopy(cluster.items[0])
        other.item.title='다른 매수인, 공개매수 추진'
        other.item.raw_snippet='주식 매입대금은 1400억원이다.'
        other.item.url='https://example.test/unknown-party-total'
        cluster.items.append(other)
        prices=['price:1285억원','price:1400억원','price:8000원']
        self.assertFalse(_transaction_amount_role_review(cluster,prices)['suppress_amount'])

    def test_other_current_total_without_share_quantity_stays_held(self):
        cluster=copy.deepcopy(self.cluster)
        other=copy.deepcopy(next(i for i in cluster.items if '135586' in i.item.url))
        other.item.title='김동선 한화M&S 사장, 개인 자금 1400억원으로 공개매수'
        other.item.raw_snippet='김동선 한화M&S 사장은 공개매수에 나섰다. 주식 매입대금은 1400억원이다.'
        other.item.url='https://example.test/other-total-no-quantity'
        cluster.items.append(other)
        prices=['price:1285억원','price:1400억원','price:8000원']
        self.assertFalse(_transaction_amount_role_review(cluster,prices)['suppress_amount'])

    def test_unclassified_current_total_wording_is_not_silently_skipped(self):
        for claim in ('총 매입대금은 1400억원', '공개매수 총액은 1400억원',
                      '거래금액은 1400억원', '총 인수대금은 1400억원',
                      '새 조건에 들어가는 돈은 1400억8000만원', '개인 자금 1400억원을 투입한다'):
            with self.subTest(claim=claim):
                cluster=copy.deepcopy(self.cluster)
                other=copy.deepcopy(next(i for i in cluster.items if '135586' in i.item.url))
                other.item.title='김동선 한화M&S 사장, 지분 19% 공개매수 추진'
                other.item.raw_snippet='김동선 한화M&S 사장은 지분 19% 공개매수에 나선다. 이번 공개매수의 '+claim+'이다. 주당 8000원이다.'
                other.item.url='https://example.test/variant-current-consideration'
                cluster.items.append(other)
                prices=['price:1285억원','price:1400억원','price:8000원']
                self.assertFalse(_transaction_amount_role_review(cluster,prices)['suppress_amount'])


if __name__=='__main__':
    unittest.main()
