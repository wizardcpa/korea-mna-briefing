"""Target extraction for company sale outcomes must not invent a transaction party."""
from datetime import datetime
from unittest import TestCase

from newsclipper.models import NewsItem
from newsclipper.target_market import _article_trade


def report(title, text=""):
    return NewsItem(title, "https://news.example.com/deal", "news", raw_snippet=text)


class SaleOutcomeTargetTest(TestCase):
    def test_direct_collection_sale_target_does_not_use_the_next_bidder(self):
        item = NewsItem(
            "항공우주방산단조 매각 또 불발…GSA PE 새 파트너 물색",
            "https://www.thebell.co.kr/front/newsview.asp?code=0103&key=202612081714495640104248",
            "thebell.co.kr", datetime.fromisoformat("2026-12-08T17:25:43+09:00"),
            "항공우주방산단조 매각이 또다시 불발됐다. 올해 상반기 KX그룹 컨소시엄에 이어 하반기 "
            "GSA프라이빗에쿼티(GSA PE)와 공동 인수를 추진해 온 스카이레이크에쿼티파트너스(스카이레이크)도 인수를 포기...",
            "direct_source",
        )
        self.assertEqual(_article_trade(item), ("open_sale", "", "항공우주방산단조"))
        self.assertEqual(item.metadata, {})

    def test_subject_survives_a_change_in_sale_process(self):
        for title in (
            "[시장]한빛산업 매각 무산…새 인수자 물색",
            "‘한빛산업’ 매각 결국 불발",
            "한빛산업, 경영권 매각 계획 철회",
            "한빛산업 경영권 매각 재개",
            "한빛산업 매각 재추진",
            "한빛산업 재매각 착수",
        ):
            self.assertEqual(_article_trade(report(title)), ("open_sale", "", "한빛산업"), title)

    def test_no_parent_target_for_a_different_object_or_conditional_sale(self):
        for title in (
            "한빛산업, 매각 철회",
            "한빛산업 지분 매각 불발",
            "한빛산업 보유주식 매각 철회",
            "한빛산업, 보유주식 매각 철회",
            "한빛산업 자회사 매각 무산",
            "한빛산업, 사업부 매각 불발",
            "한빛산업공장 매각 재개",
            "해외법인 매각 철회",
            "자사주 매각 불발",
            "한빛산업 매각 무산되면 상장 검토",
            "한빛산업 매각 철회설",
            "한빛산업·다온기업 매각 무산",
            "옹진군 옛 병원선 매각 또 무산…낙찰자 잔금 미납 반복",
        ):
            self.assertIsNone(_article_trade(report(title)), title)
        store = report("한빛타운 매각 불발", "새봄백화점의 한빛타운점 매각이 무산됐다.")
        self.assertIsNone(_article_trade(store))
        for asset in ("보유주식 3%", "자회사", "해외사업부", "지분 일부", "5% 지분"):
            lead = f"업계에 따르면 한빛산업의 {asset} 매각이 무산됐다."
            self.assertIsNone(_article_trade(report("한빛산업 매각 또 무산", lead)), lead)
