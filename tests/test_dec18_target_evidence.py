"""Account for each role before using an article as country evidence."""
from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.issues import IssueCluster
from newsclipper.target_market import _article_trade, prepare_target_markets, recheck_publication_target_markets
from tests.test_listed_issuer_target import article


CUTOFF = datetime.fromisoformat("2026-12-18T08:13:00+09:00")


def story(title, snippet="", index=1):
    row = article(title, cutoff=CUTOFF, url=f"https://reader.example/deal/{index}")
    row.item.raw_snippet = snippet
    return row


def market(rows, evidence=(), cutoff=CUTOFF):
    cluster = IssueCluster("same-deal", rows[0], rows)
    prepare_target_markets([cluster], cutoff.date())
    recheck_publication_target_markets([cluster], [*rows, *evidence], as_of=cutoff)
    return rows[0].item.metadata["_publication_target_market"]


class Dec18TargetEvidenceTests(TestCase):
    def test_shipyard_country_and_exchange_inquiry_are_distinct(self):
        title = "HD현대중공업, 미 서·남부 조선소 인수 검토 관련 조회공시 답변 재공시"
        lead = "HD현대중공업(329180)이 미국 서·남부 조선소 2~3곳 인수 후보로 압축됐다는 보도와 관련한..."
        result = market([story(title, lead)])
        self.assertEqual((result["country"], result["korea_link"]), ("US", True))
        for unrelated in (lead.replace("서·남부", "동부"), lead.replace("HD현대중공업", "다른중공업"),
                          lead.replace("미국", "일본"), lead.replace("인수", "방문")):
            self.assertEqual(market([story(title, unrelated)])["market"], "unknown")
        foreign = market([story("해외기업, 미국 현지 조선소 인수", lead)])
        self.assertEqual((foreign["country"], foreign["korea_link"]), ("US", False))

    def test_absorbed_company_in_same_deal_only(self):
        title = "대한항공, 아시아나항공 흡수 합병에 직원 간 갈등 불거져"
        lead = "국내 2위 항공사인 아시아나항공을 인수하겠다고 나선다."
        proof = story("대한항공 체급을 바꾸다", lead, index=2)
        result = market([story(title)], [proof])
        self.assertEqual(result["country"], "KR")
        self.assertEqual(result["evidence"][0]["source_url"], proof.item.url)
        for other in (story("누리항공 체급을 바꾸다", lead, 2),
                      story("대한항공 체급을 바꾸다", lead.replace("아시아나항공", "다른항공"), 2),
                      story("대한항공 체급을 바꾸다", lead.replace("국내", "국내외"), 2)):
            self.assertEqual(market([story(title)], [other])["market"], "unknown")
        self.assertEqual(market([story("아시아나항공, 대한항공 흡수합병")], [proof])["market"], "unknown")
        proof.item.published_at = CUTOFF + timedelta(minutes=1)
        self.assertEqual(market([story(title)], [proof])["market"], "unknown")

    def test_brand_must_be_the_object_of_the_sale(self):
        title = "닥터엘시아 매각 무산…K뷰티·미용의료 M&A"
        lead = "국내 화장품 브랜드 닥터엘시아의 경영권 매각이 무산됐다."
        self.assertEqual(market([story(title, lead)])["country"], "KR")
        for other in (lead.replace("국내", "국내외"), lead.replace("닥터엘시아", "다른회사"),
                      lead.replace("화장품", "판매"), lead.replace("경영권", "중국 법인 경영권")):
            self.assertEqual(market([story(title, other)])["market"], "unknown")

    def test_verified_profiles_are_not_backdated(self):
        rows = [story("이수페타시스, 제이오 인수 무산 소송 1심 패소"),
                story("제이오, 이수페타시스 매각 무산 소송 1심 승소", index=2)]
        self.assertIsNone(_article_trade(rows[1].item))
        self.assertEqual(market(rows)["review_targets"], ["제이오"])
        denial = story('MBK "롯데카드 매각 불발 아냐···복수 후보와 논의 중"')
        self.assertEqual(_article_trade(denial.item), ("open_sale", "", "롯데카드"))
        for cases, target in ((rows, "제이오"), ([denial], "롯데카드")):
            self.assertEqual(market(cases)["market"], "unknown")
            result = market(cases, cutoff=CUTOFF + timedelta(days=1))
            self.assertEqual(result["country"], "KR")
            self.assertEqual(result["evidence"][0]["target"], target)
