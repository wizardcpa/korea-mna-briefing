import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import portfolio_finance_rebuttal_evidence
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import render_json, render_telegram


class PortfolioResponseEditorialTests(unittest.TestCase):
    def actual(self):
        rows = json.loads((Path(__file__).parent / 'fixtures/oct28_portfolio_response_observations.json').read_text(encoding='utf-8'))['items']
        items = [NewsItem(**{**copy.deepcopy(row), 'published_at': datetime.fromisoformat(row['published_at'])}) for row in rows]
        return [classify_item(item, load_queries()) for item in _coalesce_recent_canonical_items(items)[0]]

    def test_current_explanation_of_past_buyout_is_context_without_fresh_deal_facts(self):
        rows = [row for row in self.actual() if portfolio_finance_rebuttal_evidence(row.item.title, row.item.raw_snippet)]
        self.assertEqual(len(rows), 4)
        for row in rows:
            with self.subTest(title=row.item.title):
                self.assertEqual((row.event_type, row.story_role, row.deal_status), ('market_insight', 'analysis', 'unknown'))
                self.assertEqual(row.stage, '시장 해설')
                self.assertTrue(is_relevant(row.item, row))
                self.assertEqual(material_event_facts([row]), {'status:observed'})
        result = run_daily_preflight(rows)
        briefing = Briefing(datetime.fromisoformat('2026-10-28T08:10:00+09:00'), result.items, [], delivery_clusters=result.clusters)
        data = json.loads(render_json(briefing))
        self.assertTrue(data['delivery_cards'])
        self.assertTrue(all(card['public_section'] == '시장 동향·업계 해설' for card in data['delivery_cards']))
        visible = render_telegram(briefing)
        self.assertIn('시장 동향·업계 해설', visible)
        for label in ('거래액', '거래 종결', '계약 체결', '중요 후속'):
            self.assertNotIn(label, visible)

    def test_real_current_deal_or_regulator_action_is_not_downgraded_by_old_finance_background(self):
        snippet = '공개매수 완료 후 실제 실행된 차입금은 1조원이라고 설명했다.'
        for index, title in enumerate((
            '하늘PE, 새빛소재 인수 계약 체결',
            '하늘PE, 새빛소재 인수 완료',
            '하늘PE, 새빛소재 인수 실사 완료',
            '하늘PE, 새빛소재 공개매수 신고서 제출',
            '하늘PE, 새빛소재 논란 반박…공개매수 신고서 제출',
            '하늘PE, 새빛소재 논란 반박…추가 지원 4000억원 집행',
            '금감원, 새빛소재 공개매수 불공정거래 조사 착수 발표',
        )):
            with self.subTest(title=title):
                item = NewsItem(title, f'https://fixture.example/portfolio/{index}', 'fixture', datetime.fromisoformat('2026-10-28T08:00:00+09:00'), snippet, 'naver_news')
                row = classify_item(item, load_queries())
                self.assertFalse(portfolio_finance_rebuttal_evidence(title, snippet))
                self.assertNotEqual(row.event_type, 'market_insight')


if __name__ == '__main__':
    unittest.main()
