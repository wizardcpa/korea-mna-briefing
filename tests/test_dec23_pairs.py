from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from newsclipper.transaction_pairs import same_deal_update, transaction_pair, transaction_pairs


class TransactionPairsTest(TestCase):
    def test_alias_requires_both_named_parties_and_same_consortium(self):
        a = {"title": "공정위, 다우-CJ 컨소시엄의 중앙일보 인수 승인"}
        b = {"title": "CJ·다우키움, 중앙일보 인수 공정위 심사 통과"}
        self.assertTrue(same_deal_update(a, b))
        for first, second in (
            ("다우", "다우키움"), ("다우·한빛", "다우키움·한빛"),
            ("다우·CJ", "다우키움·CJ·라온"),
        ):
            self.assertNotEqual(*transaction_pairs(
                [{"title": f"{buyer}, 중앙일보 인수"} for buyer in (first, second)]
            ))
        self.assertNotEqual(*transaction_pairs(
            [{"title": f"가람그룹, {name} 공개매수 조건 완화"} for name in ("DDI", "더블다운")]
        ))

    def test_unordered_names_and_mixed_evidence_cannot_supply_roles(self):
        card = {"title": "인수 후속 보도", "parties": ["한빛그룹", "청운전자"],
                "event_id": "event:deal:청운전자|한빛그룹|acquisition"}
        self.assertIsNone(transaction_pair(card))
        card["source_links"] = [{"title": "한빛그룹, 청운전자 인수 계약"}]
        self.assertEqual(transaction_pair(card), ("한빛그룹", "청운전자"))
        card["evidence"] = ["청운전자, 한빛그룹 인수 추진"]
        self.assertIsNone(transaction_pair(card))
        card["transaction_party_roles"] = {"buyer": ["한빛그룹"], "target": ["청운전자"]}
        self.assertEqual(transaction_pair(card), ("한빛그룹", "청운전자"))

    def test_shared_amount_normalized_but_distinct_terms_and_milestones_survive(self):
        title = "한빛그룹, 청운전자 지분 55% 1000억원 인수"
        card = {"title": title, "deal_status": "process", "section": "국내 M&A"}
        same = {"title": title.replace("1000억원", "1,000억 원"), "deal_status": "signed",
                "section": "M&A · 지역 확인 중"}
        self.assertTrue(same_deal_update(card, same))
        for change in (
            {"title": title.replace("55%", "65%")}, {"title": title.replace("1000", "1100")},
            {"title": title.replace("억원", "억달러")}, {"title": title + " 완료"},
            {"title": title + " 본계약 체결"}, {"title": title + " 가격 인상"},
            {"title": title + " 공정위 승인"}, {"protected": True},
            {"event_id": "event:leg:remaining-stake|한빛그룹|청운전자|seller"},
            {"material_facts": ["filing:share-acquisition"]}, {"origin": "dart"},
            {"facts": ["condition:closing-target:12-30"]}, {"material_facts": ["round:2"]},
            {"facts": ["price:1100억원"]}, {"facts": ["stake-ratio:58"]},
        ):
            with self.subTest(change=change):
                self.assertFalse(same_deal_update(card, {**same, **change}))

    def test_approval_and_tender_need_same_terms_even_without_an_amount(self):
        approval = "공정위, 한빛그룹의 청운전자 인수 승인"
        tender = "한빛그룹, 청운전자 공개매수 조건 완화"
        self.assertFalse(same_deal_update({"title": tender, "facts": ["price:15000원"]},
                                          {"title": tender, "facts": ["price:17000원"]}))
        for a, b in (
            (approval, approval.replace("승인", "조건부 승인")),
            (approval + "…23일 납입 예정", approval + "…30일 납입 예정"),
            (approval, approval + " 후 인수 완료"), (tender, tender + "…공개매수 연장"),
            (tender, tender + "…거래 종결"), (approval, tender),
        ):
            with self.subTest(a=a, b=b):
                self.assertFalse(same_deal_update({"title": a}, {"title": b}))

    def test_dart_target_country_requires_a_current_matching_filing(self):
        when = datetime.fromisoformat("2026-12-22T08:12:00+09:00")
        issuer = "더블다운인터액티브(DoubleDown Interactive Co., Ltd.)"
        filing_url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261221000238"

        def market(buyer, age=1):
            news = NewsItem("더블유게임즈, 나스닥 상장 자회사 DDI 공개매수 조건 완화",
                            "http://www.hansbiz.co.kr/news/articleView.html?idxno=896890", "news", when)
            filing = NewsItem(f"{buyer} - 타법인주식및출자증권양수결정", filing_url, "dart",
                              when - timedelta(days=age), origin="dart",
                              metadata={"transaction_type": "acquisition", "dart_detail_status": "ok",
                                        "transaction_party_roles": {"buyer": [buyer], "target": [issuer]},
                                        "dart_target_nationality": {"target": issuer, "country": "KR"}})
            rows = [ClassifiedItem(item, "인수", "기타", "high", 7, "", event_type="mna",
                                   story_role="transaction") for item in (news, filing)]
            cluster = IssueCluster("tender", rows[0], rows[:1])
            prepare_target_markets([cluster], when.date())
            recheck_publication_target_markets([cluster], rows, as_of=when)
            return news.metadata["_publication_target_market"]

        result = market("더블유게임즈")
        self.assertEqual(result["country"], "KR")
        self.assertIn({"country": "KR", "basis": "filing_target_nationality", "target": issuer,
                       "source_url": filing_url}, result["evidence"])
        self.assertEqual(market("다른게임즈")["market"], "unknown")
        self.assertEqual(market("더블유게임즈", 4)["market"], "unknown")
