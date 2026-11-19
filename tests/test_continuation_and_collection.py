from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.geography_evidence import enrich_unknown_geographies
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _fetch_naver_pass, _collection_lookback_cutoff, collect_live_items, KST
from newsclipper.renderers import render_telegram, select_telegram_delivery_event_ids
from newsclipper.senders import telegram
from newsclipper.taxonomy import verified_transaction_geography
from tests.test_aug05_editorial_redesign import AS_OF, _manual, _clusters


class ContinuationTests(unittest.TestCase):
    def test_domestic_overflow_and_governance_survive_pagination(self):
        items = [_manual(f"기업{i}, 독립기업 경영권 인수 계약 체결", index=i, event_type="mna")
                 for i in range(1, 44)]
        items.append(_manual("기업50, 최대주주 지분 변경 결정", index=50, event_type="governance",
                             story_role="status_update"))
        clusters = _clusters(items)
        ids = select_telegram_delivery_event_ids(clusters)
        self.assertEqual(len(set(ids)), len(items))
        preview = render_telegram(Briefing(AS_OF, items, [], delivery_clusters=clusters, display_event_ids=ids))
        with patch.object(telegram, "MAX_MESSAGE_LENGTH", 540):
            pages = telegram.prepare_telegram_messages(preview)
        self.assertGreaterEqual(len(pages), 3)
        for index, page in enumerate(pages, 1):
            self.assertTrue(page.startswith(f"[{index}/{len(pages)}]"))
            self.assertLessEqual(telegram.visible_utf16_length(page), 540)
            self.assertTrue(telegram._html_is_balanced(page))
        for item in items:
            self.assertEqual(sum(page.count(f'href="{item.item.url}"') for page in pages), 1)

    def test_merger_geography_needs_two_independently_verified_entities(self):
        now = datetime(2026, 11, 19, 8, tzinfo=KST)
        for title, domestic in [
            ("샘표·샘표식품, 합병 앞두고 주주간담회", True),
            ("샘표식품·샘표 합병 앞두고 주주간담회", True),
            ("샘표·미확인법인 합병 앞두고 주주간담회", False),
            ("샘표·샘표식품 해외 자회사 합병 앞두고 주주간담회", False),
            ("샘표·샘표식품 합병 법인 지분 인수…해외 투자자 참여", False),
            ("샘표·샘표식품 합병 자문 계약 따낸 외국계 증권사", False),
        ]:
            row = classify_item(NewsItem(title, "https://example.com/1", "example", now), load_queries())
            enrich_unknown_geographies([row], as_of=now, allow_network=False)
            self.assertEqual(verified_transaction_geography(row.item) == "domestic", domestic, title)
            self.assertFalse(row.item.metadata.get("transaction_party_roles", {}).get("buyer"))

    def test_past_sale_police_appearance_is_not_a_new_deal(self):
        row = classify_item(NewsItem("YTN 지분, 유진그룹 매각 부당 개입 의혹…피의자로 경찰 출석",
                                     "https://example.com/2", "example"), load_queries())
        self.assertEqual(row.event_type, "governance")


class CollectionDepthTests(unittest.TestCase):
    now = datetime(2026, 11, 19, tzinfo=timezone.utc)
    cutoff = now - timedelta(hours=24)

    def news(self, i, day=None):
        return NewsItem(f"뉴스 {i}", f"https://example.com/a/{i}", "example",
                        day or self.now, origin="naver_news")

    def fetch(self, client, mode="shadow"):
        return _fetch_naver_pass(client, ["기업 인수"], max_per_query=100, pass_name="initial",
                                 lower_bound=self.cutoff, pagination_mode=mode)

    def test_shadow_vs_live_count_only_new_in_window_articles(self):
        for mode, expected in (("live", 101), ("shadow", 100), ("off", 100)):
            client = Mock()
            client.fetch.side_effect = [[self.news(i) for i in range(100)],
                                        [self.news(99), self.news(111), self.news(111),
                                         self.news(112, self.cutoff - timedelta(seconds=1))]]
            rows, status = self.fetch(client, mode)
            self.assertEqual(len(rows), expected)
            self.assertEqual(status["pagination"]["extra_unique"], int(mode != "off"))
            if mode != "off":
                self.assertEqual(client.fetch.call_args.kwargs["start"], 101)
        client = Mock()
        client.fetch.return_value = [self.news(i) for i in range(99)] + [self.news(99, self.cutoff - timedelta(seconds=1))]
        self.assertEqual(self.fetch(client)[1]["pagination"]["requests"], 0)

    def test_tail_error_keeps_first_page_and_retry_is_bounded(self):
        unavailable = HTTPError("https://example.com", 503, "", {}, None)
        for mode, expected in (("live", "partial_failure"), ("shadow", "ok")):
            client = Mock()
            client.fetch.side_effect = [[self.news(i) for i in range(100)], unavailable]
            rows, status = self.fetch(client, mode)
            self.assertEqual((len(rows), status["status"]), (100, expected))
            self.assertEqual(len(status["pagination"]["failures"]), 1)
        client = Mock()
        client.fetch.side_effect = unavailable
        with patch("newsclipper.pipeline.time.sleep"):
            rows, status = self.fetch(client)
        self.assertEqual((status["status"], status["retry_count"], client.fetch.call_count), ("failed", 1, 2))
        self.assertEqual([row.origin for row in rows], ["system_error"])

    def test_shadow_subtracts_articles_found_by_catchup_before_reporting_gaps(self):
        naver = Mock(configured=True)
        now = datetime.now(timezone.utc)
        naver.fetch.side_effect = [[self.news(i, now) for i in range(100)],
                                   [self.news(101, now), self.news(102, now)], [self.news(102, now)]]
        statuses = {}
        with patch.dict("os.environ", {"NAVER_PAGINATION_MODE": "shadow", "NAVER_CATCHUP_NOT_BEFORE_KST": ""}), \
             patch("newsclipper.pipeline.NaverNewsClient", return_value=naver), \
             patch("newsclipper.pipeline.DartClient", return_value=Mock(configured=False)):
            rows = collect_live_items({"naver_queries": ["인수"], "naver_catchup_queries": ["인수 계약"]},
                                      source_statuses=statuses)
        audit = statuses["naver"]["passes"]["initial"]["pagination"]
        self.assertEqual((audit["extra_unique"], audit["missing_from_all_sources"]), (2, 1))
        self.assertEqual([r["url"] for r in audit["missing_examples"]], [self.news(101).url])
        self.assertNotIn(self.news(101).url, [r.url for r in rows])

    def test_dart_uses_kst_calendar_day_of_actual_lookback(self):
        now = datetime(2026, 11, 23, 8, 10, tzinfo=KST)
        dart = Mock(configured=True)
        dart.fetch.return_value = []
        with patch("newsclipper.pipeline.datetime", wraps=datetime) as clock, \
             patch("newsclipper.pipeline.NaverNewsClient", return_value=Mock(configured=False)), \
             patch("newsclipper.pipeline.DartClient", return_value=dart):
            clock.now.side_effect = lambda tz: now.astimezone(tz)
            collect_live_items({}, since_hours=84)
        self.assertEqual(dart.fetch.call_args.args[:2], (_collection_lookback_cutoff(now, 84).date(), now.date()))
