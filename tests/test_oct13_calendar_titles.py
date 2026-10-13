from datetime import date, datetime
import json
from pathlib import Path
import tempfile
import textwrap
import threading
import unittest
from unittest.mock import patch

from newsclipper import cli
from newsclipper.business_calendar import KST, lookback_hours, non_business_day_reason
from newsclipper.models import NewsItem
from newsclipper.sources.title_recovery import recover_article_titles


class KoreanBusinessCalendarTest(unittest.TestCase):
    def test_public_substitute_and_lunar_holidays(self):
        for day in (date(2026,10,9), date(2026,10,5), date(2026,9,25), date(2026,5,25)):
            with self.subTest(day=day):
                self.assertTrue(non_business_day_reason(day))
        self.assertFalse(non_business_day_reason(date(2026,10,13)))

    def test_holiday_weekend_coverage_and_kst_boundary(self):
        self.assertEqual(lookback_hours(datetime(2026,10,12,8,10,tzinfo=KST)),96)
        self.assertEqual(lookback_hours(datetime(2026,10,6,8,10,tzinfo=KST)),96)
        self.assertEqual(lookback_hours(datetime(2026,10,13,8,10,tzinfo=KST)),24)
        self.assertEqual(lookback_hours(datetime.fromisoformat('2026-10-11T23:10:00+00:00')),96)

    def test_reviewed_special_holiday_and_workday_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'days.json'
            path.write_text(json.dumps({'additional_holidays':{'2026-10-13':'임시휴일'},'working_days':['2026-10-10']}),encoding='utf-8')
            self.assertEqual(non_business_day_reason(date(2026,10,13),override_path=path),'임시휴일')
            self.assertEqual(non_business_day_reason(date(2026,10,10),override_path=path),'')

    def test_live_holiday_send_returns_before_credentials_generation_or_senders(self):
        with patch('sys.argv',['newsclipper','--mode','live','--send-telegram','--send-email']), \
             patch('newsclipper.cli.non_business_day_reason',return_value='한글날'), \
             patch('newsclipper.cli.load_dotenv') as env, \
             patch('newsclipper.cli.run_pipeline') as generate, \
             patch('newsclipper.cli.send_telegram_message') as telegram, \
             patch('newsclipper.cli.send_email_message') as email:
            self.assertEqual(cli.main(),0)
            for call in (env,generate,telegram,email):call.assert_not_called()

    def test_holiday_preview_and_explicit_override_are_allowed(self):
        for flags in ([],['--send-telegram','--send-on-holiday']):
            with self.subTest(flags=flags), \
                 patch('sys.argv',['newsclipper','--mode','live',*flags]), \
                 patch('newsclipper.cli.non_business_day_reason',return_value='한글날'), \
                 patch('newsclipper.cli.load_dotenv',side_effect=RuntimeError('generation reached')):
                with self.assertRaisesRegex(RuntimeError,'generation reached'):
                    cli.main()

    def test_actions_guard_blocks_force_send_on_holiday_but_allows_preview(self):
        workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/daily-briefing.yml').read_text(encoding='utf-8')
        guard=workflow.split('- name: Check daily sent marker',1)[1].split('- name:',1)[0]
        code=textwrap.dedent(guard.split("python - <<'PY'\n",1)[1].rsplit('\n          PY',1)[0])
        for inputs,expected in (({},'false'),({'force_send':'true'},'false'),
                                ({'dry_run':'true'},'true'),({'send_on_holiday':'true'},'true')):
            with self.subTest(inputs=inputs),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                event=root/'event.json'
                event.write_text(json.dumps({'inputs':inputs}),encoding='utf-8')
                output=root/'output.txt'
                with patch.dict('os.environ',{'GITHUB_EVENT_PATH':str(event),'GITHUB_OUTPUT':str(output),
                                               'MARKER_PATH':str(root/'absent-marker'),'GITHUB_EVENT_NAME':'workflow_dispatch'}), \
                     patch('newsclipper.business_calendar.non_business_day_reason',return_value='한글날'):
                    try:exec(compile(code,'workflow-holiday-guard','exec'),{})
                    except SystemExit:pass
                self.assertIn(f'should_send={expected}',output.read_text(encoding='utf-8'))


class ConcurrentTitleRecoveryTest(unittest.TestCase):
    def test_slow_first_publisher_does_not_block_other_candidates(self):
        fast_done=threading.Event()
        def fetch(url,**kwargs):
            if url.endswith('/slow'):
                self.assertTrue(fast_done.wait(2), 'second publisher was blocked by the first')
            else:fast_done.set()
            return '<head><meta property="og:title" content="네온홀딩스, 미래소재 인수 계약 체결"></head>',url,120
        items=[NewsItem('네온홀딩스, 미래소재 인수 계약 체...',f'https://example.com/{key}','example.com') for key in ('slow','fast')]
        with patch('newsclipper.sources.title_recovery._fetch_page',side_effect=fetch):
            result=recover_article_titles(items,max_fetches=2,max_workers=2)
        self.assertEqual(result['recovered_items'],2)
        self.assertEqual(result['requests'],2)
        self.assertEqual([row['status'] for row in result['article_outcomes']],['recovered','recovered'])
        self.assertTrue(all(item.title.endswith('체결') for item in items))
