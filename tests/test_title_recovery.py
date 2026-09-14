from __future__ import annotations

import io
import time
import unittest
from datetime import datetime, timezone
from email.message import Message
from unittest.mock import Mock, patch

from newsclipper.models import NewsItem
from newsclipper.sources.title_recovery import (
    _SameArticleRedirect,
    _fetch_page,
    recover_article_titles,
)


DSK_URL = "https://biz.chosun.com/stock/market_trend/2026/09/14/RHGX23RJCNGLTMXH7N7XRQAMTY/"
TRUNCATED = "디에스케이 인수 잔금 1년째 못 모아... 윤진파트너스, 계약금 157억 몰..."
FULL = "디에스케이 인수 잔금 1년째 못 모아... 윤진파트너스, 계약금 157억 몰취 우려"


def article(title=TRUNCATED, url=DSK_URL):
    return NewsItem(title=title, url=url, source="biz.chosun.com", origin="naver_news", published_at=datetime(2026, 9, 14, tzinfo=timezone.utc))


def page(title=FULL, field="og:title", article_url=DSK_URL):
    value = f'<title>{title}</title>' if field == "title" else f'<meta property="{field}" content="{title}">'
    return f'<html><head><meta property="og:url" content="{article_url}">{value}</head></html>'


class TitleRecoveryTest(unittest.TestCase):
    def test_single_missing_syllable_is_restored_from_same_article(self):
        item = article("현대차, 한빛로봇 인수 계약 체...")
        observed = article("현대차, 한빛로봇 인수 계약 체결")
        stats = recover_article_titles([item, observed], allow_network=False)
        self.assertEqual(item.title, observed.title)
        self.assertEqual(stats["observation_recovered_items"], 1)

    def test_publisher_og_title_restores_exact_qualification_and_provenance(self):
        item = article()
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(), DSK_URL, 400)) as fetch:
            stats = recover_article_titles([item])
        self.assertEqual(item.title, FULL)
        self.assertTrue(item.title.endswith("몰취 우려"))
        self.assertEqual(item.metadata["title_recovery"], {
            "status": "recovered", "original_title": TRUNCATED,
            "recovered_title": FULL, "method": "publisher_page",
            "source_field": "og:title", "evidence_url": DSK_URL,
        })
        self.assertEqual(stats["publisher_recovered_items"], 1)
        self.assertEqual(stats["bytes_read"], 400)
        fetch.assert_called_once()

    def test_twitter_and_document_title_are_public_evidence_fallbacks(self):
        for field in ("twitter:title", "title"):
            with self.subTest(field=field):
                item = article()
                with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(field=field), DSK_URL, 400)):
                    recover_article_titles([item])
                self.assertEqual(item.title, FULL)
                self.assertEqual(item.metadata["title_recovery"]["source_field"], field)

    def test_complete_same_url_observation_needs_no_network(self):
        item = article()
        observed = article(FULL, DSK_URL + "?utm_source=naver")
        with patch("newsclipper.sources.title_recovery._fetch_page") as fetch:
            stats = recover_article_titles([item, observed], allow_network=False)
        self.assertEqual(item.title, FULL)
        self.assertEqual(stats["observation_recovered_items"], 1)
        self.assertEqual(item.metadata["title_recovery"]["evidence_url"], observed.url)
        self.assertNotIn("title_recovery", observed.metadata)
        fetch.assert_not_called()

    def test_different_article_observation_cannot_supply_title(self):
        item = article()
        with patch("newsclipper.sources.title_recovery._fetch_page") as fetch:
            recover_article_titles([item, article(FULL, DSK_URL + "different/")], allow_network=False)
        self.assertEqual(item.title, TRUNCATED)
        fetch.assert_not_called()

    def test_canonical_query_duplicates_share_one_publisher_fetch(self):
        items = [article(), article(url=DSK_URL + "?utm_medium=original")]
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(), DSK_URL, 400)) as fetch:
            stats = recover_article_titles(items)
        self.assertEqual([item.title for item in items], [FULL, FULL])
        self.assertEqual(stats["requests"], 1)
        fetch.assert_called_once()

    def test_failed_fetch_is_cached_and_keeps_both_articles(self):
        items = [article(), article(url=DSK_URL + "?utm_medium=original")]
        with patch("newsclipper.sources.title_recovery._fetch_page", side_effect=TimeoutError("timeout")) as fetch:
            stats = recover_article_titles(items)
        self.assertEqual([item.title for item in items], [TRUNCATED, TRUNCATED])
        self.assertEqual(stats["fetch_failures"], 1)
        self.assertEqual(stats["failure_types"], {"TimeoutError": 1})
        fetch.assert_called_once()

    def test_unrelated_and_still_truncated_page_titles_are_rejected(self):
        for title in (
            "계약금 157억원 몰취 확정, 다른 회사 인수 계약 파기",
            TRUNCATED,
            TRUNCATED + " - 조선비즈",
            "디에스케이 인수 잔금 1년째 못 모아... 윤진파트너스, 계약금 200억 몰취 우려",
        ):
            with self.subTest(title=title):
                item = article()
                with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(title), DSK_URL, 400)):
                    stats = recover_article_titles([item])
                self.assertEqual(item.title, TRUNCATED)
                self.assertNotIn("title_recovery", item.metadata)
                self.assertEqual(stats["no_acceptable_title"], 1)

    def test_mismatched_canonical_page_is_rejected_even_when_prefix_matches(self):
        item = article()
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(article_url=DSK_URL + "other"), DSK_URL, 400)):
            recover_article_titles([item])
        self.assertEqual(item.title, TRUNCATED)

    def test_complete_titles_with_internal_ellipsis_are_not_fetched(self):
        item = article(FULL)
        with patch("newsclipper.sources.title_recovery._fetch_page") as fetch:
            stats = recover_article_titles([item])
        self.assertEqual(stats["truncated_items"], 0)
        fetch.assert_not_called()

    def test_sample_network_disable_preserves_unresolved_article(self):
        item = article()
        with patch("newsclipper.sources.title_recovery._fetch_page") as fetch:
            stats = recover_article_titles([item], allow_network=False)
        self.assertEqual(stats["network_disabled"], 1)
        self.assertEqual(item.title, TRUNCATED)
        fetch.assert_not_called()

    def test_fetch_budget_prioritizes_specialist_without_reordering_items(self):
        generic = article(url="https://example.com/article/1")
        specialist = article()
        items = [generic, specialist]
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(), DSK_URL, 400)) as fetch:
            stats = recover_article_titles(items, max_fetches=1)
        self.assertIs(items[0], generic)
        self.assertEqual(fetch.call_args.args[0], DSK_URL)
        self.assertEqual(stats["budget_skipped"], 1)
        self.assertEqual(generic.title, TRUNCATED)
        self.assertEqual(specialist.title, FULL)

    def test_elapsed_budget_skips_network_without_losing_article(self):
        item = article()
        with patch("newsclipper.sources.title_recovery._fetch_page") as fetch:
            stats = recover_article_titles([item], total_budget_seconds=0)
        self.assertEqual(stats["budget_skipped"], 1)
        fetch.assert_not_called()

    def test_default_fetch_budget_allows_forty_unique_articles(self):
        items = [article(url=f"https://example.com/article/{index}") for index in range(41)]
        with patch("newsclipper.sources.title_recovery._fetch_page", side_effect=lambda url, **kwargs: ("<html></html>", url, 13)) as fetch:
            stats = recover_article_titles(items)
        self.assertEqual(fetch.call_count, 40)
        self.assertEqual(stats["requests"], 40)
        self.assertEqual(stats["budget_skipped"], 1)

    def test_current_deal_precedes_newer_specialist_feature_under_budget(self):
        feature = article("[인터뷰] 전쟁터에 인간 대신 로봇 투입, 미래를 이야기하는...", DSK_URL + "feature/")
        feature.published_at = datetime(2026, 9, 14, 10, tzinfo=timezone.utc)
        deal = article()
        deal.published_at = datetime(2026, 9, 13, 6, tzinfo=timezone.utc)
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(), DSK_URL, 400)) as fetch:
            stats = recover_article_titles([feature, deal], max_fetches=1)
        self.assertEqual(fetch.call_args.args[0], DSK_URL)
        self.assertEqual(deal.title, FULL)
        self.assertEqual(stats["budget_skipped"], 1)

    def test_non_specialist_transaction_precedes_specialist_general_feature(self):
        feature = article("[전망] 새로운 냉각 풀라인업 구축, 힘 싣는 핵심 성장...", DSK_URL + "feature/")
        deal = article(url="https://example.com/article/1")
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page(article_url=deal.url), deal.url, 400)) as fetch:
            recover_article_titles([feature, deal], max_fetches=1)
        self.assertEqual(fetch.call_args.args[0], deal.url)
        self.assertEqual(deal.title, FULL)

    def test_unsafe_schemes_local_addresses_and_embedded_credentials_are_not_fetched(self):
        for url in ("file:///tmp/page", "http://127.0.0.1/article", "http://localhost/article", "http://[::1]/article", "https://user:secret@example.com/article", "http://[bad"):
            with self.subTest(url=url):
                item = article(url=url)
                with patch("newsclipper.sources.title_recovery._fetch_page") as fetch:
                    stats = recover_article_titles([item])
                self.assertEqual(stats["unsafe_url_skipped"], 1)
                fetch.assert_not_called()

    def test_too_short_prefix_does_not_identify_an_article(self):
        item = article("인수설...")
        with patch("newsclipper.sources.title_recovery._fetch_page", return_value=(page("인수설 현실로, 인수 계약 체결"), DSK_URL, 400)):
            recover_article_titles([item])
        self.assertEqual(item.title, "인수설...")

    def test_fetch_reads_only_bounded_public_html(self):
        payload = page().encode("utf-8") + b"x" * 5000
        response = io.BytesIO(payload)
        response.geturl = lambda: DSK_URL
        response.headers = Message()
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        opener = Mock()
        opener.open.return_value = response
        with patch("newsclipper.sources.title_recovery.urllib.request.build_opener", return_value=opener):
            markup, url, byte_count = _fetch_page(DSK_URL, timeout=1, deadline=time.monotonic() + 3, max_bytes=1000)
        self.assertEqual(byte_count, 1000)
        self.assertEqual(url, DSK_URL)
        self.assertIn(FULL, markup)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertNotIn("Authorization", request.headers)

    def test_cross_article_redirect_is_rejected_before_following(self):
        import urllib.request
        request = urllib.request.Request(DSK_URL)
        with self.assertRaisesRegex(ValueError, "changed the article"):
            _SameArticleRedirect().redirect_request(request, None, 302, "", {}, "http://127.0.0.1/other")

    def test_read_boundary_after_head_can_end_inside_utf8_character(self):
        payload = page().encode("utf-8") + "가".encode("utf-8")[:1]
        response = io.BytesIO(payload)
        response.geturl = lambda: DSK_URL
        response.headers = Message()
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        opener = Mock()
        opener.open.return_value = response
        with patch("newsclipper.sources.title_recovery.urllib.request.build_opener", return_value=opener):
            markup, _, byte_count = _fetch_page(DSK_URL, timeout=1, deadline=time.monotonic() + 3, max_bytes=1000)
        self.assertIn(FULL, markup)
        self.assertEqual(byte_count, len(payload))
        self.assertNotIn("\ufffd", markup)


if __name__ == "__main__":
    unittest.main()
