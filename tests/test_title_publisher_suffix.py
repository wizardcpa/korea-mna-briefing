"""Publisher site labels from page metadata do not become part of a recovered headline."""
from datetime import datetime
import unittest

from newsclipper.models import NewsItem
from newsclipper.sources.title_recovery import _apply_recovery, strip_publisher_suffix
from scripts.replay_saved_collection import restore_archived_titles


ORIGINAL = '[단독] "같은 4000만달러 투자로 최대 지분율 37.6% 확보"…포스코, 탄자...'
PAGE = '[단독] "같은 4000만달러 투자로 최대 지분율 37.6% 확보"…포스코, 탄자니아 흑연 지배력 대폭 확대 - 더투데이'
CLEAN = '[단독] "같은 4000만달러 투자로 최대 지분율 37.6% 확보"…포스코, 탄자니아 흑연 지배력 대폭 확대'


class PublisherSuffixTest(unittest.TestCase):
    def test_site_labels_and_cms_breadcrumbs_are_removed(self):
        lead = "한빛중공업, 누리조선 경영권 인수 마무리"
        original = lead[:-3] + "..."
        for label in ("더투데이", "뉴스퀘스트", "연합인포맥스", "ㅍㅍㅅㅅ PPSS", "잡포스트(JOBPOST)", "ZDNet korea", "아이뉴스24"):
            with self.subTest(label=label):
                self.assertEqual(strip_publisher_suffix(f"{lead} - {label}", original), lead)
                self.assertEqual(strip_publisher_suffix(f"{lead} | {label}", original), lead)
        self.assertEqual(strip_publisher_suffix(f"{lead} &lt; 산업 &lt; 기업 &lt; 기사본문 - 블로터", original), lead)

    def test_headline_text_is_preserved(self):
        for title, original in (
            ("대한항공 - 아시아나항공 합병 최종 승인", "대한항공 - 아시아나항공 합..."),
            ("한빛중공업 누리조선 인수 마무리 - 영업익 10조", "한빛중공업 누리조선 인수 마무..."),
            ("한빛중공업 누리조선 인수 마무리 - '규제 리스크, 아직 남아'", "한빛중공업 누리조선 인수 마무..."),
        ):
            with self.subTest(title=title):
                self.assertEqual(strip_publisher_suffix(title, original), title)
        # The removed label cannot leave only the truncated original prefix.
        self.assertEqual(strip_publisher_suffix("한빛중공업 누리조선 인수 마무리 - 더투데이", "한빛중공업 누리조선 인수 마무리..."),
                         "한빛중공업 누리조선 인수 마무리 - 더투데이")

    def test_live_and_archived_publisher_page_recoveries_match(self):
        live = NewsItem(ORIGINAL, "https://www.the-today.com/news/articleView.html?idxno=94013", "the-today.com",
                        datetime.fromisoformat("2026-11-24T07:48:00+09:00"))
        _apply_recovery(live, PAGE, "publisher_page", "og:title", live.url)
        self.assertEqual(live.title, CLEAN)
        self.assertEqual(live.metadata["title_recovery"]["recovered_title"], CLEAN)

        archived = NewsItem(ORIGINAL, live.url, "the-today.com", live.published_at)
        recovery = {"status": "recovered", "original_title": ORIGINAL, "recovered_title": PAGE,
                    "method": "publisher_page", "source_field": "og:title", "evidence_url": live.url}
        from newsclipper.dedupe import canonical_article_url_key
        evidence = {(canonical_article_url_key(live.url), ORIGINAL): recovery}
        restore_archived_titles([archived], evidence, evidence_path="audit.json", evidence_sha256="0" * 64)
        self.assertEqual(archived.title, CLEAN)


if __name__ == "__main__":
    unittest.main()
