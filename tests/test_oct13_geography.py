from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import public_cluster_geography, public_cluster_section


class October13GeographyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries=load_queries()
        cls.as_of=datetime.fromisoformat('2026-10-13T08:10:00+09:00')

    def fixture_clusters(self, name, url_piece=''):
        rows=json.loads((Path(__file__).parent/'fixtures'/name).read_text(encoding='utf-8'))['items']
        raw=[]
        for row in rows:
            if url_piece and url_piece not in row['url']:continue
            row['published_at']=datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical,_=_coalesce_recent_canonical_items(raw)
        classified=[classify_item(row,self.queries) for row in canonical]
        return run_daily_preflight([row for row in classified if is_relevant(row.item,row)]).clusters

    def check_gate(self, cluster):
        key=history_event_id(cluster)
        return run_pre_send_quality_gate([cluster],selected_event_ids=[key],
            event_facts={key:sorted(material_event_facts(cluster))},as_of=self.as_of)

    def test_actual_premier_target_is_verified_korean_entity(self):
        clusters=self.fixture_clusters('oct13_recovered_deals_raw.json','20100565')
        self.assertEqual(len(clusters),1)
        gate=self.check_gate(clusters[0])
        self.assertEqual(gate.field_reviews,[])
        self.assertEqual(public_cluster_geography(clusters[0]),'domestic')
        self.assertEqual(public_cluster_section(clusters[0]),'국내 M&A')

    def test_actual_gi_headline_country_survives_public_geography_gate(self):
        clusters=self.fixture_clusters('oct13_gi_raw.json')
        self.assertEqual(len(clusters),1)
        gate=self.check_gate(clusters[0])
        self.assertFalse(any(entry['field']=='geography' for entry in gate.field_reviews))
        self.assertEqual(public_cluster_geography(clusters[0]),'outbound')
        self.assertEqual(public_cluster_section(clusters[0]),'한국 연계 M&A')

    def test_country_in_market_or_unrelated_customer_is_not_target_nationality(self):
        for title,snippet in (
            ('한화투자증권, 누리금융 인수 계약…일본 시장 진출', ''),
            ('한화투자증권, 누리금융 인수 계약', '일본 GI캐피털은 기존 고객사다.'),
        ):
            with self.subTest(title=title):
                item=classify_item(NewsItem(title,'https://example.test/negative','example.test',self.as_of,snippet),self.queries)
                item.geography='outbound'
                cluster=cluster_items([item])[0]
                gate=self.check_gate(cluster)
                self.assertTrue(any('crossborder_transaction_evidence_missing' in entry['reason_codes'] for entry in gate.field_reviews))
                self.assertEqual(public_cluster_geography(cluster),'unknown')

    def test_bare_premier_and_unverified_hangul_names_are_not_korean_evidence(self):
        for title in ('프리미어, 누리모션 인수 계약 체결','가람인베스트, 누리모션 인수 계약 체결'):
            item=classify_item(NewsItem(title,'https://example.test/unknown','example.test',self.as_of),self.queries)
            self.assertEqual(item.geography,'unknown')


if __name__=='__main__':unittest.main()
