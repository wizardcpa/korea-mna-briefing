from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import re
import tempfile
import unittest
from unittest.mock import patch

from newsclipper import regex
from newsclipper.cli import _resolve_since_hours
from newsclipper.delivery_receipt import last_delivered_collection_cutoff, write_telegram_delivery_receipt
from newsclipper.event_history import _price_facts, material_event_facts
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from scripts.replay_saved_collection import prior_sent_facts

KST = timezone(timedelta(hours=9))


class DeliveryRecoveryTests(unittest.TestCase):
    def write_receipt(self, directory, *, legacy=False):
        root = Path(directory) / '.delivery-receipts'
        cutoff = datetime(2026, 11, 4, 8, 10, tzinfo=KST)
        sent = cutoff + timedelta(minutes=27)
        text = 'M&amp;A 브리핑 · 2026.11.04 08:10 기준\n테스트'
        write_telegram_delivery_receipt(
            root / '2026-11-04' / 'test.json', source_text=text,
            sent_messages=[text], responses=[{'ok': True, 'result': {'date': int(sent.timestamp())}}],
            briefing_date='2026-11-04', generated_at=sent,
            collection_cutoff_at=None if legacy else cutoff,
            latest_path=root / 'latest.json',
            receipt_reference='.delivery-receipts/2026-11-04/test.json',
        )
        return root / 'latest.json', cutoff

    def test_auto_covers_failed_day_from_verified_collection_cutoff(self):
        with tempfile.TemporaryDirectory() as directory:
            latest, cutoff = self.write_receipt(directory)
            now = datetime(2026, 11, 6, 8, 12, tzinfo=KST)
            self.assertEqual(last_delivered_collection_cutoff(latest), cutoff)
            self.assertEqual(_resolve_since_hours('auto', now, latest_receipt_path=str(latest)), 49)
            self.assertEqual(_resolve_since_hours('24', now, latest_receipt_path=str(latest)), 24)

    def test_legacy_receipt_uses_sent_header_not_27_minutes_later_send_time(self):
        with tempfile.TemporaryDirectory() as directory:
            latest, cutoff = self.write_receipt(directory, legacy=True)
            self.assertEqual(last_delivered_collection_cutoff(latest), cutoff)

    def test_tampered_receipt_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            latest, _ = self.write_receipt(directory)
            receipt = latest.parent / '2026-11-04' / 'test.json'
            receipt.write_bytes(receipt.read_bytes() + b' ')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                last_delivered_collection_cutoff(latest)

    def test_first_install_keeps_calendar_lookback(self):
        with tempfile.TemporaryDirectory() as directory:
            monday = datetime(2026, 11, 9, 8, 10, tzinfo=KST)
            self.assertEqual(_resolve_since_hours('auto', monday, latest_receipt_path=str(Path(directory) / 'missing.json')), 72)

    def test_default_writer_reference_roundtrips_for_nested_custom_directory(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            root = Path(directory) / 'receipts'
            cutoff = datetime(2026, 11, 4, 8, 10, tzinfo=KST)
            sent = cutoff + timedelta(minutes=3)
            text = 'M&A 브리핑 · 2026.11.04 08:10 기준'
            write_telegram_delivery_receipt(
                root / '2026-11-04' / 'test.json', source_text=text,
                sent_messages=[text], responses=[{'ok': True, 'result': {'date': int(sent.timestamp())}}],
                briefing_date='2026-11-04', generated_at=sent, collection_cutoff_at=cutoff,
                latest_path=root / 'latest.json',
            )
            self.assertEqual(last_delivered_collection_cutoff(root / 'latest.json'), cutoff)

    def test_absolute_reference_inside_receipt_directory_is_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            latest, cutoff = self.write_receipt(directory)
            pointer = json.loads(latest.read_text(encoding='utf-8'))
            pointer['receipt_path'] = str((latest.parent / '2026-11-04' / 'test.json').resolve())
            latest.write_text(json.dumps(pointer), encoding='utf-8')
            self.assertEqual(last_delivered_collection_cutoff(latest), cutoff)

    def test_absolute_and_relative_references_cannot_escape_receipt_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            latest, _ = self.write_receipt(directory)
            pointer = json.loads(latest.read_text(encoding='utf-8'))
            outside = Path(directory) / 'outside.json'
            outside.write_bytes((latest.parent / '2026-11-04' / 'test.json').read_bytes())
            for reference in (str(outside.resolve()), 'outside.json'):
                with self.subTest(reference=reference):
                    pointer['receipt_path'] = reference
                    latest.write_text(json.dumps(pointer), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'escapes'):
                        last_delivered_collection_cutoff(latest)

    def test_ambiguous_existing_references_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            latest, _ = self.write_receipt(directory)
            duplicate = latest.parent / '.delivery-receipts' / '2026-11-04' / 'test.json'
            duplicate.parent.mkdir(parents=True)
            duplicate.write_bytes((latest.parent / '2026-11-04' / 'test.json').read_bytes())
            # The relative reference resolves to two existing in-root files
            # if the command's working directory is the receipt directory.
            with patch('os.getcwd', return_value=str(latest.parent)):
                with self.assertRaisesRegex(ValueError, 'ambiguous'):
                    last_delivered_collection_cutoff(latest)


class RegexRuntimeTests(unittest.TestCase):
    def test_cached_patterns_preserve_matching_and_replacement(self):
        examples = [(r'(주당)\s*(\d+)원', '신주 주당 2624원', 0),
                    (r'(?P<company>한화m&s)', '김동선 한화M&S 최대주주', re.I),
                    (rb'([A-Z]+)', b'ABC def', 0)]
        for pattern, text, flags in examples:
            with self.subTest(pattern=pattern):
                self.assertEqual(regex.search(pattern, text, flags).groupdict(), re.search(pattern, text, flags).groupdict())
                self.assertEqual(regex.findall(pattern, text, flags), re.findall(pattern, text, flags))
                self.assertEqual(regex.split(pattern, text, flags=flags), re.split(pattern, text, flags=flags))
                replacement = b'X' if isinstance(text, bytes) else 'X'
                self.assertEqual(regex.sub(pattern, replacement, text, flags=flags), re.sub(pattern, replacement, text, flags=flags))

    def test_large_rule_set_does_not_recompile_on_next_article(self):
        regex.compile.cache_clear()
        expressions = [rf'기업{index}[가-힣]+' for index in range(1000)]
        first = [regex.compile(value) for value in expressions]
        for expression, compiled in zip(expressions, first):
            self.assertIs(regex.compile(expression), compiled)
        self.assertEqual(regex.compile.cache_info().misses, 1000)


class AcquisitionAmountTests(unittest.TestCase):
    def test_personal_liquidity_total_does_not_become_component_prices(self):
        item = NewsItem(title='최태원 회장, SK 주식 9440억원 매각 완료',
            raw_snippet='최태원 회장은 SK 주식 5440억원을 매각하고 나머지 4000억원은 PRS 계약을 맺었다.',
            url='https://example.com/owner-sale', source='example.com', origin='naver_news',
            published_at=datetime(2026, 11, 5, 18, tzinfo=KST))
        canonical, _ = _coalesce_recent_canonical_items([item])
        facts = material_event_facts([classify_item(canonical[0], load_queries())])
        self.assertIn('price:9440억원', facts)
        self.assertIn('status:completed', facts)
        self.assertNotIn('price:5440억원', facts)
        self.assertNotIn('price:4000억원', facts)

    def test_replay_recognizes_only_explicit_legacy_sent_facts(self):
        current = 'event:alias:dl그룹카리플렉스|acquisition'
        original = 'event:deal:dl그룹|카리플렉스|acquisition'
        events = {
            original: {'facts': ['stage:ongoing'], 'observed_facts': ['price:1.8조원']},
            'event:deal:dl그룹|다른회사|acquisition': {'facts': ['price:2조원']},
        }
        self.assertEqual(prior_sent_facts(events, current, current, set()), {'stage:ongoing'})
        self.assertEqual(prior_sent_facts(events, 'new', 'new', set()), set())

    def test_aggregate_acquisition_price_survives_new_share_unit_price(self):
        text = '신주 76만2195주를 주당 2624원(20억원)에 발행한다. 구주와 신주를 합친 인수 대금은 약 40억원이다.'
        facts = _price_facts(text, explicit_only=True)
        self.assertIn('price:40억원', facts)
        self.assertNotIn('price:2624원', facts)

    def test_tender_unit_price_remains_a_material_term(self):
        self.assertIn('price:53000원', _price_facts('가비아 공개매수가 주당 53000원으로 인상'))

    def test_scoped_canonical_article_keeps_adjacent_total_only(self):
        title = "시지트로닉스, 화장품사에 매각…공시 빠진 2차 증자 '변수'"
        linked = '케이앤인터내셔널은 시지트로닉스가 발행하는 신주 76만2195주를 주당 2624원(20억원)에 제3자배정 방식으로 인수한다.'
        total = '구주와 신주를 합친 인수 대금은 약 40억원이다.'
        for snippet, expected in [
            (linked + ' ' + total, True),
            (linked + ' | ' + total, False),
            (linked + ' 다른 기업의 거래도 소개했다. ' + total, False),
            (linked.replace('시지트로닉스', '다른반도체') + ' ' + total, False),
            (linked + ' 구주와 신주를 합친 인수 대금은 약 40억원으로 추정된다.', False),
        ]:
            with self.subTest(snippet=snippet):
                item = NewsItem(title=title, raw_snippet=snippet, url='https://dealsite.co.kr/articles/172069',
                                source='dealsite.co.kr', origin='naver_news',
                                published_at=datetime(2026, 11, 6, 8, 2, tzinfo=KST))
                canonical, _ = _coalesce_recent_canonical_items([item])
                facts = material_event_facts([classify_item(canonical[0], load_queries())])
                self.assertEqual('price:40억원' in facts, expected)
                self.assertNotIn('price:2624원', facts)


if __name__ == '__main__':
    unittest.main()
