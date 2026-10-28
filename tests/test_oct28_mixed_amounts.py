from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.amounts import iter_korean_won_amounts, parse_korean_won_amount
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, record_sent_events
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids, _transaction_amount

NOW = datetime.fromisoformat('2026-10-28T08:10:00+09:00')


class MixedKoreanAmountTests(unittest.TestCase):
    def test_mixed_numerals_are_one_complete_amount(self):
        cases = {
            '2천700억원': '2700', '2천7백억원': '2700', '2천 7백 50억원': '2750',
            '2천억원': '2000', '1천500억원': '1500', '2백50억원': '250',
            '2.7천억원': '2700', '1조 2천700억원': '12700',
            '1조2천7백억3천500만원': '12700.35', '34억2000만원': '34.2',
            '2,700억원': '2700', '0.7억원': '0.7', '1조2천억원': '12000',
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                amounts = list(iter_korean_won_amounts(text))
                self.assertEqual(len(amounts), 1)
                self.assertEqual(amounts[0].raw, text)
                self.assertEqual(amounts[0].eok, Decimal(expected))
                self.assertEqual(parse_korean_won_amount(text), Decimal(expected))

    def test_equivalent_written_forms_do_not_change_the_value(self):
        for thousands in (1, 2, 7, 12):
            for remainder in (0, 5, 50, 300, 750, 999):
                value = thousands * 1000 + remainder
                mixed = f'{thousands}천{remainder if remainder else ""}억원'
                with self.subTest(mixed=mixed):
                    self.assertEqual(parse_korean_won_amount(mixed), Decimal(value))
                    self.assertEqual(parse_korean_won_amount(f'{value:,}억원'), Decimal(value))

    def test_currency_counts_and_malformed_expressions_never_become_partial_won(self):
        for text in (
            '2천700억 달러', '1조 2천700억 달러', '34억 2000만 달러',
            '2천700억명도 조사', '30억쌍 분석', '2천3천억원',
            '2백3천억원', '2천1700억원', '1조 12000억원',
            '1.2.3억원',
        ):
            with self.subTest(text=text):
                self.assertEqual(list(iter_korean_won_amounts(text)), [])
        self.assertEqual(parse_korean_won_amount('거래 2천700억원'), None)
        self.assertEqual([a.eok for a in iter_korean_won_amounts('토지 200억원, 건물 500억원')],
                         [Decimal(200), Decimal(500)])
        self.assertEqual([a.eok for a in iter_korean_won_amounts('경기 이천 700억원 인수')], [Decimal(700)])
        for text in ('인수...2조3000억원 규모', '인수,2조3천억원 규모', '거래…2조 3,000억원'):
            with self.subTest(text=text):
                self.assertEqual([a.eok for a in iter_korean_won_amounts(text)], [Decimal(23000)])

    def test_small_seed_amount_does_not_restart_inside_a_compound(self):
        self.assertEqual([a.eok for a in iter_korean_won_amounts('1천500만원', include_small_amounts=True)], [Decimal('.15')])
        self.assertEqual([a.eok for a in iter_korean_won_amounts('34억2천만원', include_small_amounts=True)], [Decimal('34.2')])

    def test_malformed_price_is_not_rendered_by_the_legacy_fallback(self):
        item = classify_item(NewsItem('한빛캐피탈, 푸른기업 2천1700억원에 인수',
            'https://example.com/invalid', 'fixture', NOW), load_queries())
        self.assertEqual(_transaction_amount(item), '')

    def test_actual_seven_publishers_pass_quality_and_repeat_is_suppressed(self):
        payload = json.loads((Path(__file__).parent / 'fixtures/oct28_mixed_amount_raw.json').read_text(encoding='utf-8'))
        rows = [NewsItem(r['title'], r['url'], r['source'], datetime.fromisoformat(r['published_at']),
                        r['raw_snippet'], r['origin'], metadata=deepcopy(r.get('metadata', {}))) for r in payload['items']]
        self.assertEqual(len({r.url for r in rows}), 7)
        merged, _ = _coalesce_recent_canonical_items(rows)
        preflight = run_daily_preflight([classify_item(row, load_queries()) for row in merged])
        self.assertEqual(len(preflight.clusters), 1)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'events.json'
            deltas = {}
            display, statuses, facts = evaluate_event_history(preflight.items, ledger, as_of=NOW,
                clusters=preflight.clusters, fact_deltas=deltas)
            gate = run_pre_send_quality_gate(preflight.clusters, selected_event_ids=display, event_facts=facts, as_of=NOW)
            self.assertEqual(len(gate.public_event_ids), 1, [e.to_dict() for e in gate.review_entries])
            self.assertNotIn('price:700억원', facts[display[0]])
            selected = select_telegram_delivery_event_ids(preflight.clusters, display_event_ids=gate.public_event_ids,
                event_statuses=statuses, event_fact_deltas=deltas)
            self.assertEqual(len(selected), 1)
            briefing = Briefing(NOW, preflight.items, [], delivery_clusters=preflight.clusters,
                display_event_ids=selected, event_statuses=statuses, event_facts=facts, event_fact_deltas=deltas)
            rendered = render_telegram(briefing)
            self.assertIn('코람코', rendered)
            record_sent_events(briefing, ledger, recorded_at=NOW)
            again = deepcopy(preflight)
            for i, item in enumerate(again.items):
                item.item.url = f'https://other.example/reprint/{i}'
                item.item.published_at = NOW + timedelta(days=1)
                for key in ('canonical_article_url', 'canonical_source_urls', 'naver_link'):
                    item.item.metadata.pop(key, None)
            next_deltas = {}
            redisplay, restatus, next_facts = evaluate_event_history(again.items, ledger,
                as_of=NOW + timedelta(days=1), clusters=again.clusters, fact_deltas=next_deltas)
            selected_again = select_telegram_delivery_event_ids(again.clusters, display_event_ids=redisplay,
                event_statuses=restatus, event_fact_deltas=next_deltas)
            self.assertEqual(selected_again, [], {'facts': next_facts, 'deltas': next_deltas})
            self.assertNotIn('new', restatus.values())


if __name__ == '__main__':
    unittest.main()
