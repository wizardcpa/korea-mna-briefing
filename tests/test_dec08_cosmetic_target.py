from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import public_cluster_section
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets


DAY = datetime.fromisoformat("2026-12-08T08:11:11+09:00")
COMPANY_PAGE = "http://www.jespon.co.kr/html/sub0101.php"


def publish(title, snippet):
    item = NewsItem(title, "https://www.thebell.co.kr/front/newsview.asp?code=0103&key=202612071006384640106829",
                    "thebell.co.kr", datetime.fromisoformat("2026-12-07T10:27:15+09:00"),
                    raw_snippet=snippet, origin="direct_source")
    row = classify_item(item, load_queries())
    (cluster,) = run_daily_preflight([row]).clusters
    prepare_target_markets([cluster], DAY.date())
    recheck_publication_target_markets([cluster], [row], as_of=DAY)
    return public_cluster_section(cluster), item.metadata["_publication_target_market"]


class CosmeticManufacturerMarketTest(TestCase):
    def test_product_customers_do_not_determine_the_manufacturers_market(self):
        section, review = publish("어센트PE, '로레알 퍼프' 제스폰 인수 추진",
            "사모투자펀드(PEF) 운용사 어센트프라이빗에쿼티(이하 어센트PE)가 화장품 부자재 업체 "
            "제스폰의 경영권 인수(바이아웃)를 추진한다.")
        self.assertEqual((section, review["country"]), ("국내 M&A", "KR"))
        self.assertTrue(any(row["source_url"] == COMPANY_PAGE and row["target"] == "㈜제스폰"
                            for row in review["evidence"]))

        for title in ("어센트PE, 가온뷰티 인수 추진", "제스폰, 가온뷰티 인수 추진"):
            with self.subTest(title=title):
                _, other = publish(title, "매각 대상인 가온뷰티는 제스폰과 퍼프 공급계약을 체결한 업체다.")
                self.assertEqual(other["country"], "")
                self.assertFalse(any(row["source_url"] == COMPANY_PAGE for row in other["evidence"]))
