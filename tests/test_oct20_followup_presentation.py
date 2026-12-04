import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.issues import IssueCluster
from newsclipper.renderers import (
    _telegram_cluster_lines,
    _telegram_delivered_facts,
    _telegram_material_update_extra,
    _telegram_visible_item_facts,
)


class October20FollowupPresentationTests(unittest.TestCase):
    def article(self, title, slug):
        return classify_item(
            NewsItem(title, f"https://news.example/{slug}", "fixture"),
            load_queries(),
        )

    def test_visible_bid_offer_is_not_repeated_as_an_important_followup(self):
        primary = self.article(
            "중앙일보 새 주인에 '다우키움·CJ 컨소시엄'…"
            "5,000억 원대 제시해 우선협상대상자 낙점",
            "main",
        )
        duplicate = self.article(
            "중앙일보 인수 협상자에 다우키움·CJ…인수가 5000억원대",
            "duplicate",
        )
        self.assertIn("price:5000억원", _telegram_visible_item_facts(primary))
        self.assertIsNone(_telegram_material_update_extra(
            primary, [duplicate], {"price:5000억원", "status:preferred-bidder"},
        ))

        changed = self.article(
            "중앙일보 인수가 5500억원으로 상향…다우키움·CJ 협상",
            "changed",
        )
        self.assertIs(_telegram_material_update_extra(
            primary, [changed], {"price:5500억원"},
        ), changed)

        previous = self.article("중앙일보 본입찰에 6곳 참여", "earlier")
        self.assertIsNone(_telegram_material_update_extra(
            primary, [previous], {"status:binding-bid"},
        ))

    def test_operating_metric_in_a_bidder_headline_is_not_a_price(self):
        item = self.article(
            "한빛전자 우선협상대상자 낙점…매출 5000억원 제시한 성장 목표",
            "revenue",
        )
        self.assertNotIn("price:5000억원", _telegram_visible_item_facts(item))

    def test_price_already_in_cluster_metadata_is_not_a_followup(self):
        primary = self.article(
            "중앙일보 인수 우선협상대상자에 다우키움·CJ 컨소시엄", "main",
        )
        extra = self.article(
            "중앙일보 인수 협상자에 다우키움·CJ…인수가 5000억원대", "price",
        )
        primary.item.metadata["_publication_primary_url"] = primary.item.url
        cluster = IssueCluster("fixture", primary, [primary, extra])
        delta = {"price:5000억원", "status:preferred-bidder"}
        card = "\n".join(_telegram_cluster_lines(cluster, 1, True, "updated", delta))
        self.assertIn("5,000억", card)
        self.assertIn("원대", card)
        self.assertNotIn("중요 후속", card)
        self.assertIn("price:5000억원", _telegram_delivered_facts(cluster, delta))


if __name__ == "__main__":
    unittest.main()
