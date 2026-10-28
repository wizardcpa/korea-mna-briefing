from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import ownership_statistics_evidence, portfolio_prefixed_acquisition_parties
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json, render_telegram


NOW=datetime.fromisoformat("2026-10-28T08:10:00+09:00")


class AddedReplayDuplicatesTest(unittest.TestCase):
    def actual(self, fragments):
        fixture=json.loads((Path(__file__).parent/'fixtures/oct28_added_replay_observations.json').read_text(encoding='utf-8'))
        raw=[NewsItem(**{**row,'published_at':datetime.fromisoformat(row['published_at'])}) for row in fixture['items']
             if any(fragment in row['url'] for fragment in fragments)]
        return [classify_item(item,load_queries()) for item in _coalesce_recent_canonical_items(raw)[0]]

    def article(self, title, snippet, index):
        return classify_item(NewsItem(title,f'https://fixture.example/{index}','fixture',NOW,snippet,'naver_news'),load_queries())

    def test_actual_six_report_sources_including_new_leader_wording_are_one_survey(self):
        articles=self.actual(('AKR20261027167300003','idxno=2080958','idxno=100060','idxno=1729398','202610280748001','idxno=776895'))
        self.assertEqual(len(articles),6)
        result=run_daily_preflight(articles)
        self.assertEqual(len(result.clusters),1)
        self.assertIn('20261022:222:이재용',history_event_id(result.clusters[0]))
        data=json.loads(render_json(Briefing(NOW,result.items,[],delivery_clusters=result.clusters)))
        self.assertEqual(len(data['delivery_cards']),1)
        self.assertEqual(len(data['delivery_cards'][0]['source_links']),6)

    def test_exact_survey_population_and_cutoff_remain_separate(self):
        title='올해 오너일가 222명 주식 지분변동…5조원 취득한 이재용 1위'
        snippet='이번 조사는 지난 22일까지 각 그룹이 제출한 공시를 기준으로 했다.'
        evidence=ownership_statistics_evidence(title,snippet)
        self.assertEqual((evidence['leader'],evidence['population'],evidence['as_of']),('이재용','222','22일'))
        cases=[self.article(title,snippet,0),self.article(title.replace('222명','223명'),snippet,1),
               self.article(title,snippet.replace('22일까지','21일까지'),2)]
        self.assertEqual(len(cluster_items(cases)),3)

    def test_actual_airline_acquisition_and_diligence_are_one_visible_update(self):
        articles=self.actual(('202610270949534951','idxno=2011031'))
        self.assertEqual(len(articles),2)
        for ordered in (articles,list(reversed(articles))):
            result=run_daily_preflight(deepcopy(ordered))
            self.assertEqual(len(result.clusters),1)
            cluster=result.clusters[0]
            self.assertEqual(history_event_id(cluster),'event:ownership-transfer:에어프레미아')
            self.assertIn('status:due-diligence-completed',material_event_facts(cluster))
            briefing=Briefing(NOW,result.items,[],delivery_clusters=result.clusters)
            data=json.loads(render_json(briefing))
            self.assertEqual(len(data['delivery_cards']),1)
            self.assertEqual(len(data['delivery_cards'][0]['source_links']),2)
            visible=render_telegram(briefing)
            self.assertIn('실사 완료',visible)
            for item in result.items:
                self.assertEqual(item.item.metadata['transaction_party_roles']['target'],['에어프레미아'])
                self.assertNotIn('이스타항공',item.item.metadata['companies'])

    def test_portfolio_prefix_binds_only_explicit_next_buyer_and_target(self):
        title='새빛소재 보유한 하늘PE, 푸른기계도 품는다'
        self.assertEqual(portfolio_prefixed_acquisition_parties(title),('하늘PE','푸른기계'))
        self.assertEqual(portfolio_prefixed_acquisition_parties('새빛소재 인수한 하늘PE, 푸른기계까지 인수 추진'),('하늘PE','푸른기계'))
        for ambiguous in ('새빛소재 보유한 하늘PE, 추가 인수 검토','새빛소재 보유한 하늘PE, 새 회사 물색','하늘PE, 인수 검토'):
            self.assertIsNone(portfolio_prefixed_acquisition_parties(ambiguous),ambiguous)
        first=self.article(title,'과거 하늘PE파트너스가 새빛소재를 인수했다.',20)
        other=self.article('새빛소재 보유한 하늘PE, 푸른항공도 품는다','',21)
        self.assertEqual(first.item.metadata['transaction_party_roles'],{'buyer':['하늘PE'],'target':['푸른기계']})
        self.assertNotIn('하늘PE파트너스',first.item.metadata['companies'])
        self.assertEqual(len(cluster_items([first,other])),2)


if __name__=='__main__':unittest.main()
