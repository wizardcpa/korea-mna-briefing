from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.models import Briefing
from newsclipper.renderers import _telegram_item_lines, render_telegram
from newsclipper.senders.telegram import prepare_telegram_messages, visible_utf16_length, MAX_MESSAGE_LENGTH
from tests.test_aug05_editorial_redesign import _manual, _clusters


class September16PresentationTest(unittest.TestCase):
    def test_plain_bold_headline_and_separate_source_link_are_escaped(self):
        item = _manual('기업1, <신사업> 인수 & 합병', index=1, event_type='mna')
        item.item.url = 'https://example.com/article?a=1&b=2'
        lines = _telegram_item_lines(item, idx=1, include_stage=False)
        self.assertEqual(lines[0], '1. <b>기업1, &lt;신사업&gt; 인수 &amp; 합병</b>')
        self.assertIn('<a href="https://example.com/article?a=1&amp;b=2">원문 열기 ↗</a>', lines)
        self.assertNotIn('<a', lines[0])
        self.assertEqual(''.join(lines).count('href='), 1)

    def test_unsafe_url_leaves_readable_headline_without_clickable_link(self):
        item = _manual('기업1, 신규사업 인수', index=1, event_type='mna')
        item.item.url = 'javascript:alert(1)'
        rendered = '\n'.join(_telegram_item_lines(item, idx=1, include_stage=False))
        self.assertIn('<b>기업1, 신규사업 인수</b>', rendered)
        self.assertNotIn('href=', rendered)
        self.assertNotIn('원문 열기', rendered)

    def test_long_briefing_splits_without_separating_headline_and_source(self):
        items = [_manual(f'기업{index}, 대상기업 인수 추진 ' + '확인된 거래 내용 ' * 12,
                         index=index, event_type='mna') for index in range(1, 41)]
        briefing = Briefing(datetime.now(timezone.utc), items, [], delivery_clusters=_clusters(items))
        text = render_telegram(briefing)
        chunks = prepare_telegram_messages(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(visible_utf16_length(chunk) <= MAX_MESSAGE_LENGTH for chunk in chunks))
        for item in items:
            with self.subTest(title=item.item.title):
                matches = [chunk for chunk in chunks if f'href="{item.item.url}"' in chunk]
                self.assertEqual(len(matches), 1)
                self.assertIn(f'<b>{item.item.title.strip()}</b>', matches[0])


if __name__ == '__main__':
    unittest.main()
