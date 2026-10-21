from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts, evaluate_event_history, history_event_id, record_sent_events
from newsclipper.event_semantics import has_rejected_transaction_application, has_invalidated_transaction_ruling, has_cleared_transaction_challenge
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_telegram
from newsclipper.repair_event_ledger import apply_correction_plan


class October21LitigationStatusTests(unittest.TestCase):
    def article(self, title, snippet='', url='https://example.com/current-court-ruling'):
        return classify_item(NewsItem(
            title, url, 'fixture', datetime.fromisoformat('2026-10-21T07:00:00+09:00'),
            snippet, 'naver_news',
        ), load_queries())

    def test_actual_daesun_challenge_dismissal_does_not_fail_or_close_the_sale(self):
        # Exact archived clauses from the nine observations of etoday 2637652:
        # dismissal is current, July signing is historical, payment is pending.
        item = self.article(
            '대선조선 매각 걸림돌 제거…2대주주 가처분 모두 기각',
            '관련 가처분이 모두 기각되면서 대선조선 매각을 둘러싼 법적 불확실성이 상당 부분 해소됐다"며 '
            '"SB선보의 유상증자 대금 납입이 예정대로 이뤄지면 경영권 이전 절차도 사실상 마무리될 것으로 보인다"고 말했다. | '
            'SB선보는 900억원 규모 유상증자를 통해 대선조선 지분 약 90%를 확보할 예정으로, 경영권 이전과 재무구조... | '
            '2대주주 측 감자·신주발행금지 가처분 잇따라 기각 SB선보, 900억원 납입 예정…지분 약 90% 확보 '
            '인수대금 전액 수출입은행 채무 상환…정상화 속도 대선조선의 매각을 둘러싼 법적 걸림돌이... | '
            '앞서 대선조선은 올 7월 SB선보와 인수 계약을 체결한 이후 감자와 유상증자를 통한 경영권 이전을 추진해 왔다.',
            'https://www.etoday.co.kr/news/view/2637652',
        )
        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual(item.stage, '진행 중 딜/매각설')
        self.assertEqual(item.deal_status, 'process')
        facts = material_event_facts([item])
        self.assertNotIn('status:failed', facts)
        self.assertNotIn('status:completed', facts)
        self.assertIn('condition:litigation-cleared', facts)

    def test_cleared_challenge_is_a_material_update_to_an_existing_sale(self):
        item = self.article('대선조선 매각 걸림돌 제거…2대주주 가처분 모두 기각')
        event_id = history_event_id(cluster_items([item])[0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.json'
            path.write_text(json.dumps({'version': 1, 'events': {event_id: {
                'facts': ['stage:ongoing'],
                'last_sent': '2026-10-20T08:10:00+09:00',
                'last_seen': '2026-10-20T08:10:00+09:00',
            }}}), encoding='utf8')
            deltas = {}
            display, statuses, facts = evaluate_event_history(
                [item], path, as_of=item.item.published_at, fact_deltas=deltas,
                receipt_dir=Path(directory) / 'no-receipts',
            )
            self.assertEqual(statuses[event_id], 'updated')
            self.assertIn(event_id, display)
            self.assertIn('condition:litigation-cleared', deltas[event_id])
            briefing = Briefing(
                item.item.published_at, [item], [], delivery_clusters=cluster_items([item]),
                display_event_ids=display, event_statuses=statuses,
                event_facts=facts, event_fact_deltas=deltas,
            )
            text = render_telegram(briefing)
            self.assertIn(item.item.title, text)
            self.assertIn('condition:litigation-cleared', briefing.delivered_event_facts[event_id])
            record_sent_events(briefing, path, recorded_at=item.item.published_at)
            repeat = self.article(item.item.title, url='https://new-outlet.example/same-ruling')
            display, statuses, _ = evaluate_event_history(
                [repeat], path, as_of=repeat.item.published_at,
                receipt_dir=Path(directory) / 'no-receipts',
            )
            self.assertEqual(statuses[event_id], 'unchanged')
            self.assertEqual(display, [])

    def test_historical_or_other_transaction_challenge_does_not_clear_this_deal(self):
        for title, snippet in (
            ('한빛전자 매각 검토', '지난해 다른 거래인 새봄그룹 합병 무효 소송이 기각됐다.'),
            ('한빛전자 매각 검토…새봄그룹 합병 무효 소송 기각', ''),
            ('지난해 한빛전자 합병 무효 소송 기각 당시 쟁점', ''),
            ('한빛전자 매각 금지 가처분 기각 가능성', ''),
            ('한빛전자 매각 금지 가처분 취소 소송 기각', ''),
        ):
            with self.subTest(title=title):
                self.assertFalse(has_cleared_transaction_challenge(title, snippet))

    def test_reviewed_visible_ruling_is_not_resent_after_classifier_correction(self):
        root = Path(__file__).resolve().parents[1]
        plan_path = root / 'config/ledger-corrections/2026-10-21-litigation-comparison.json'
        plan = json.loads(plan_path.read_text(encoding='utf8'))
        payload = {'version': 1, 'events': {
            change['event_id']: change['before'] for change in plan['changes']
        }}
        item = self.article('대선조선 매각 걸림돌 제거…2대주주 가처분 모두 기각',
                            url='https://new-outlet.example/already-delivered-ruling')
        item.item.published_at = datetime.fromisoformat('2026-10-22T07:00:00+09:00')
        event_id = history_event_id(cluster_items([item])[0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.json'
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf8')
            result = apply_correction_plan(path, plan_path, evidence_root=root, apply=True)
            self.assertTrue(result['applied'])
            corrected = json.loads(path.read_text(encoding='utf8'))['events'][event_id]
            for field in ('facts', 'observed_facts', 'first_seen', 'last_seen', 'last_sent'):
                self.assertEqual(corrected.get(field), payload['events'][event_id].get(field))
            self.assertIn('condition:litigation-cleared', corrected['reviewed_comparison_facts'])
            self.assertNotIn('condition:litigation-cleared', corrected['facts'])
            display, statuses, _ = evaluate_event_history(
                [item], path, as_of=item.item.published_at,
                receipt_dir=Path(directory) / 'no-runtime-receipts',
            )
        self.assertEqual(statuses[event_id], 'unchanged')
        self.assertEqual(display, [])

    def test_dismissed_shareholder_challenge_is_not_failed_transaction(self):
        for title in (
            '푸른기술 매각 순항…주주들의 신주발행금지 가처분 기각',
            '법원, 한빛전자 합병 무효 청구 소송 기각',
            '법원, 한빛전자 합병 관련 주주 소송 각하',
            '새봄그룹 인수 가처분 판결 선고…추가 심리 이어져',
        ):
            with self.subTest(title=title):
                item = self.article(title)
                self.assertNotEqual(item.stage, '딜 무산/후속')
                self.assertNotEqual(item.deal_status, 'failed')
                self.assertNotIn('status:failed', material_event_facts([item]))

    def test_rejected_application_for_the_deal_itself_stays_failed(self):
        for title in (
            '법원, 새봄그룹의 한빛전자 인수 신청 기각',
            '공정위, 새봄그룹·한빛전자 기업결합 신고 기각',
            '금융당국, 새봄그룹의 한빛금융 인수 승인 신청 최종 기각',
        ):
            with self.subTest(title=title):
                self.assertTrue(has_rejected_transaction_application(title))
                item = self.article(title)
                self.assertEqual(item.stage, '딜 무산/후속')
                self.assertEqual(item.deal_status, 'failed')
                self.assertIn('status:failed', material_event_facts([item]))

    def test_forecast_denial_and_challenge_to_a_rejection_do_not_assert_failure(self):
        for title in (
            '새봄그룹의 한빛전자 인수 신청 기각 가능성',
            '한빛전자 기업결합 신고 기각 전망',
            '한빛전자 인수 신청 기각은 아니라고 밝혀',
            '한빛전자 인수 신청 기각 결정 취소 소송 제기',
            '한빛전자 주주들, 기업결합 신고 기각 요구',
            '지난해 한빛전자 인수 신청 기각 당시의 쟁점',
        ):
            with self.subTest(title=title):
                self.assertFalse(has_rejected_transaction_application(title))

    def test_actual_contract_failure_after_challenge_dismissal_is_not_hidden(self):
        item = self.article('한빛전자 매각 가처분 기각됐지만 인수 계약 해제 확정')
        self.assertEqual(item.stage, '딜 무산/후속')
        self.assertEqual(item.deal_status, 'failed')

    def test_direct_nullity_ruling_is_distinct_from_dismissed_nullity_lawsuit(self):
        item = self.article('법원, 한빛전자 합병 무효 판결')
        self.assertTrue(has_invalidated_transaction_ruling(item.item.title))
        self.assertEqual(item.deal_status, 'failed')
        self.assertIn('status:failed', material_event_facts([item]))
        for title in ('법원, 한빛전자 합병 무효 소송 기각',
                      '한빛전자 합병 무효 판결 가능성',
                      '법원, 한빛전자 합병 무효 판결 뒤집어'):
            with self.subTest(title=title):
                self.assertFalse(has_invalidated_transaction_ruling(title))


if __name__ == '__main__':
    unittest.main()
