import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import headline_primary_transaction_target
from newsclipper.event_history import material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts
from newsclipper.taxonomy import is_current_property_acquisition_announcement, tender_offer_claim_context


ROOT = Path(__file__).resolve().parents[1]


class October28CurrentHeadlineSemanticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads((ROOT / 'config/queries.json').read_text(encoding='utf-8'))
        cls.rows = json.loads((ROOT / 'tests/fixtures/oct28_identity_observations.json').read_text(encoding='utf-8'))['items']

    def article(self, fragment):
        row = copy.deepcopy(next(row for row in self.rows if fragment in row['url']))
        row['published_at'] = datetime.fromisoformat(row['published_at'])
        return classify_item(NewsItem(**row), self.config)

    def synthetic(self, title, snippet=''):
        return classify_item(NewsItem(title, 'https://example.com/current-headline', 'fixture',
            datetime.fromisoformat('2026-10-28T07:00:00+09:00'), snippet, 'naver_news'), self.config)

    def test_actual_preannouncement_is_a_claim_not_an_achieved_offer(self):
        item = self.article('idxno=2120538')
        self.assertEqual(tender_offer_claim_context(item.item.title, item.item.raw_snippet), 'claim')
        self.assertEqual(item.deal_status, 'review')
        self.assertNotEqual(item.stage, '확정 딜/공시')
        facts = material_event_facts([item])
        self.assertIn('status:tender-claim', facts)
        self.assertFalse({'stage:confirmed', 'status:tender-offer', 'status:contract'}.intersection(facts), facts)

    def test_disputed_target_prefix_is_not_a_buyers_unrelated_dispute(self):
        self.assertEqual(headline_primary_transaction_target('한빛, 경영권 분쟁 번지나…누리그룹 공개매수 예고'), '한빛')
        self.assertNotEqual(headline_primary_transaction_target('누리그룹, 한빛 경영권 분쟁에 참전…한빛 공개매수 예고'), '누리그룹')

    def test_actual_target_denial_without_tender_word_is_current_response(self):
        response = self.article('2026102621555924693')
        self.assertEqual(tender_offer_claim_context(response.item.title), 'denied')
        self.assertEqual(response.deal_status, 'denied')
        self.assertEqual(material_event_facts([response]), {'status:tender-claim-denied'})

    def test_preannouncement_representative_keeps_the_real_target_response_visible(self):
        primary = self.article('idxno=2120538')
        warning = self.article('sedaily.com/article/20106722')
        response = self.article('2026102621555924693')
        cluster = IssueCluster('actual-jyp-claim', primary, [primary, warning, response])
        text = '\n'.join(_telegram_cluster_lines(cluster, 1, False))
        self.assertIn('해명·주의', text)
        self.assertIn('제안받은 바 없다', text)
        self.assertIn(response.item.url, text)
        delivered = _telegram_delivered_facts(cluster)
        self.assertTrue({'status:tender-claim', 'status:tender-claim-denied'}.issubset(delivered), delivered)
        self.assertFalse({'stage:confirmed', 'status:tender-offer', 'status:contract'}.intersection(delivered), delivered)

    def test_filed_contractual_and_completed_offers_keep_real_milestones(self):
        for title in (
            '누리그룹, 한빛 공개매수 신고서 제출…금감원 예의주시',
            '누리그룹, 한빛 인수 계약 체결…잔여지분 공개매수 예고',
            '누리그룹, 한빛 공개매수 완료…지난해 예고 현실로',
        ):
            with self.subTest(title=title):
                self.assertEqual(tender_offer_claim_context(title, '과거 다른 기업은 인수 제안을 받은 사실이 없다고 밝혔다.'), '')

    def test_named_property_announcement_does_not_regress_to_background_bidding(self):
        # Actual repeated search observation for fntimes ud=20261027145959943b372994c95_18.
        title = '코람코라이프인프라리츠, 안양물류센터 2700억원에 인수'
        snippet = ('(JLL)을 매각 주관사로 선정하고 공개 경쟁 입찰을 진행했다. 국내외 원매자 5곳이 참여했으며, '
            '코람코라이프인프라리츠·삼성증권 컨소시엄이 우선협상대상자로 선정됐다. 김철규 코람코라이프인프라리츠 총괄운용역...')
        item = self.synthetic(title, snippet)
        self.assertTrue(is_current_property_acquisition_announcement(title))
        self.assertEqual(item.deal_status, 'announced')
        self.assertNotIn('우선협상대상자 선정', item.tags)
        text = '\n'.join(_telegram_cluster_lines(IssueCluster('actual-property', item, [item]), 1, False))
        self.assertNotIn('우선협상대상자 선정', text)
        self.assertNotIn('거래 종결', text)

    def test_current_property_bidding_and_uncertainty_still_win(self):
        for title in (
            '새봄리츠, 안양물류센터 인수 추진',
            '새봄리츠, 안양물류센터 인수…우선협상대상자 선정',
            '새봄리츠, 안양물류센터 인수 검토',
            '새봄리츠, 신규 물류센터 인수',
        ):
            with self.subTest(title=title):
                self.assertFalse(is_current_property_acquisition_announcement(title))
        current = self.synthetic('새봄리츠, 안양물류센터 인수…우선협상대상자 선정')
        self.assertEqual(current.deal_status, 'process')
        self.assertIn('우선협상대상자 선정', current.tags)


if __name__ == '__main__':
    unittest.main()
