import unittest

from scripts.replay_saved_collection import editorial_checks


class TelegramCardReplayChecks(unittest.TestCase):
    def test_amount_and_prior_reference_must_appear_on_matching_card(self):
        url = "https://example.org/article?corp=a&day=7"
        card = {
            "event_id": "acquisition",
            "title": "거래",
            "representative_article_id": "today",
            "source_links": [{"url": url, "article_id": "today"}],
        }
        group = {
            "name": "거래", "match_source_urls": ["corp=a"], "card_count": 1,
            "card_message_patterns": [r"12/4브리핑", r"10억"],
            "card_message_forbidden_patterns": [r"211억"],
        }
        messages = (
            '<b>[국내 M&amp;A]</b>\n1. <b>거래</b> · 10억 원\n'
            '<a href="https://example.org/article?corp=a&amp;day=7">원문 열기 ↗</a>\n\n'
            '2. <b>다른 거래</b> · 211억 원\n'
            '<a href="https://example.org/other">원문 열기 ↗</a>\n'
            '- 12/4 브리핑: <a href="https://example.org/old">이전 거래 ↗</a>'
        )
        checks = editorial_checks({"groups": [group]}, [card], [], {}, {}, {}, telegram=messages)
        self.assertTrue(checks["거래:card_message_patterns:10억"])
        self.assertTrue(checks["거래:card_message_forbidden_patterns:211억"])
        self.assertFalse(checks["거래:card_message_patterns:12/4브리핑"])


if __name__ == "__main__":
    unittest.main()
