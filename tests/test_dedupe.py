from __future__ import annotations

import unittest

from newsclipper.dedupe import canonical_article_url_key, dedupe_items
from newsclipper.models import NewsItem


def _item(title: str, url: str) -> NewsItem:
    return NewsItem(title=title, url=url, source="test")


class ArticleUrlDedupeTest(unittest.TestCase):
    def test_tracking_variants_of_one_article_collapse(self) -> None:
        items = [
            _item(
                "첫 번째 제목",
                "https://www.hankyung.com/article/2026072288596?ref=naver&utm_source=news",
            ),
            _item(
                "다른 매체 표기 제목",
                "http://hankyung.com/article/2026072288596?utm_medium=feed",
            ),
        ]

        result = dedupe_items(items)

        self.assertEqual(len(result), 1)

    def test_query_based_article_ids_remain_distinct(self) -> None:
        left = "https://example.com/newspath.asp?newsid=100&utm_source=naver"
        right = "https://example.com/newspath.asp?newsid=200&utm_source=naver"

        self.assertNotEqual(
            canonical_article_url_key(left),
            canonical_article_url_key(right),
        )
        self.assertEqual(len(dedupe_items([_item("A", left), _item("B", right)])), 2)

    def test_fragment_and_www_do_not_create_a_duplicate(self) -> None:
        left = "https://www.example.com/story/123#comments"
        right = "http://example.com/story/123/"

        self.assertEqual(canonical_article_url_key(left), canonical_article_url_key(right))

    def test_default_ports_and_obvious_tracking_keys_are_ignored(self) -> None:
        tracked = (
            "https://www.example.com:443/story/123"
            "?fbclid=x&gclid=y&nclick=z&source=naver&wlog_tag3=feed"
        )
        clean = "http://example.com:80/story/123/"

        self.assertEqual(canonical_article_url_key(tracked), canonical_article_url_key(clean))

    def test_ambiguous_query_values_are_preserved_on_unknown_publishers(self) -> None:
        first = "https://example.com/story?source=article-a&input=left"
        second = "https://example.com/story?source=article-b&input=right"

        self.assertNotEqual(
            canonical_article_url_key(first),
            canonical_article_url_key(second),
        )

    def test_malformed_port_fails_open_instead_of_crashing(self) -> None:
        malformed = "https://example.com:not-a-port/story"

        self.assertEqual(canonical_article_url_key(malformed), malformed)


if __name__ == "__main__":
    unittest.main()
