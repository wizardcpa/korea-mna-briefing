"""A quoted customer must not turn an overseas purchase into a domestic deal."""
from unittest import TestCase
from unittest.mock import patch

from newsclipper import renderers, target_market
from newsclipper.preflight import run_daily_preflight
from tests.test_dec21_cross_border import NOW, check, story

TITLE = "'한화·현대로템 파트너' 폴란드 PGZ, 동유럽 방산기업 인수 추진"


class PartnerGeographyTest(TestCase):
    def test_foreign_buyer_not_its_korean_partner(self):
        row = story(TITLE, "PGZ가 인수 제안을 검토할 예정이다. 인수 가능성은 폴란드 국내 기업들에...")
        cluster, = run_daily_preflight([row]).clusters
        target_market.prepare_target_markets([cluster], NOW.date())
        with patch.object(target_market, "_listed_headline_parties", return_value=[]) as fallback:
            target_market.recheck_publication_target_markets([cluster], [row], as_of=NOW)
            fallback.assert_not_called()
        self.assertTrue(target_market.foreign_only_transaction_text(cluster))
        self.assertEqual(renderers._cluster_transaction_parties(cluster), ["PGZ"])
        self.assertFalse(renderers._structured_korean_transaction_party_present(cluster))
        self.assertEqual(renderers.filter_telegram_delivery_clusters([cluster]), [])
        row.item.metadata["seller_country"] = "KR"
        self.assertFalse(target_market.foreign_partner_buyer(row.item))

    def test_korean_participant_prevents_foreign_only_filter(self):
        for title, lead in (
            (TITLE, "한화도 PGZ와 공동 인수에 나섰다."),
            (TITLE, "한화가 보유한 방산기업을 PGZ가 인수할 예정이다."),
            (TITLE.replace("PGZ,", "PGZ·한화,"), ""),
            (TITLE.replace("파트너", "인수 파트너"), ""),
        ):
            with self.subTest(title=title, lead=lead):
                row = story(title, lead)
                self.assertFalse(target_market.foreign_partner_buyer(row.item))
                clusters = run_daily_preflight([row]).clusters
                self.assertEqual(len(check(clusters)), 1)
