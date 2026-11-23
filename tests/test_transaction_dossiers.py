from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.transaction_dossiers import displayed_disposal_prices, partition_transactions


class TransactionDossierTests(unittest.TestCase):
    config = load_queries()
    start = datetime.fromisoformat("2026-11-20T11:00:00+09:00")

    def row(self, tag, title, lead="", *, days=0, origin="news_search", metadata=None):
        return classify_item(NewsItem(title, "https://example.org/" + tag, tag, self.start + timedelta(days=days),
                                      lead, origin=origin, metadata=metadata or {}), self.config)

    def test_owned_stake_is_not_the_seller_and_other_sellers_never_bridge(self):
        def stake(tag, seller):
            return self.row(tag, "매수회사, 테스트기업 지분 전량 인수",
                            seller + "가 보유한 테스트기업 지분 전량을 매수한다.")
        a, b, c, d = (stake(tag, seller) for tag, seller in (("a", "가나다"), ("b", "가나다"),
                                                              ("c", "라마바"), ("d", "라마바")))
        ambiguous = self.row("x", "매수회사, 테스트기업 단독 경영")
        for rows in ([a,b,c,d,ambiguous], [d,c,ambiguous,b,a]):
            rest, groups = partition_transactions(rows)
            self.assertEqual(rest, [ambiguous])
            self.assertEqual({(leg.target, leg.scope): {r.item.source for r in members} for leg,members in groups},
                             {("테스트기업","가나다"): {"a","b"}, ("테스트기업","라마바"): {"c","d"}})

    def test_disposal_requires_one_corroborating_filing_and_respects_share_count(self):
        def filing(tag, shares):
            return self.row(tag, "발행회사 - 타법인주식및출자증권처분결정", origin="dart", metadata={
                "dart_detail_status":"ok", "receipt_no":"20261120000001", "transaction_party_roles":{"target":["대상기업"]},
                "transaction_material_fields":{"target":"대상기업","transaction_amount":"10500000000","share_count":shares}})
        f, g = filing("f", "10,000"), filing("g","20,000")
        a = self.row("a", "발행회사, 대상기업 10,000주 매각…105억원")
        b = self.row("b", "발행회사, 대상기업 20,000주 매각…105억원")
        x = self.row("x", "발행회사, 대상기업 지분 105억원 매각")
        y = self.row("y", "발행회사, 대상기업 10,000주 추가 매각")
        z = self.row("z", "발행회사, 대상기업 10,000주 매각…105억원", days=4)
        rest, groups = partition_transactions([x,b,f,z,g,a,y])
        self.assertEqual({v.item.source for v in rest},{"x","y","z"})
        self.assertEqual({tuple(sorted(v.item.source for v in members)) for _,members in groups},
                         {("a","f"),("b","g")})

    def test_romanization_does_not_merge_another_asset_or_reverse_roles(self):
        a = self.row("a","로크웰 오토메이션, 애질록스 인수 계약")
        b = self.row("b","Rockwell Automation, AGILOX 인수 추진")
        c = self.row("c","AGILOX, Rockwell Automation 인수 추진")
        d = self.row("d","로크웰오토메이션, AGILOX 사업부 인수")
        e = self.row("e","로크웰오토메이션, AGILOX 인수 계획 없다")
        rest, groups = partition_transactions([b,c,d,a,e])
        self.assertEqual({r.item.source for r in rest},{"c","d","e"})
        self.assertEqual([(l.actor,l.target,len(v)) for l,v in groups],[("로크웰오토메이션","agilox",2)])

    def test_same_round_same_amount_different_beneficiaries(self):
        def round_(tag, firm):
            return self.row(tag, "기술개발 지원기업 "+firm+", 투자유치",
                            firm+"이 120억원 규모 시리즈A 투자 유치에 성공했다.")
        _, groups = partition_transactions([round_("a","피트인"),round_("b","피트인"),
                                             round_("c","다른기업"),round_("d","다른기업")])
        self.assertEqual({leg.target:len(v) for leg,v in groups},{"피트인":2,"다른기업":2})

    def test_two_merger_filings_need_the_matching_direction_and_target(self):
        def filing(tag, partner):
            return self.row(tag,"매수회사 - 주요사항보고서(회사합병결정)", origin="dart", metadata={
                "dart_detail_status":"ok","receipt_no":"20261120000001",
                "transaction_party_roles":{"merger_party":[partner]},
                "transaction_material_fields":{"target":partner,"effective_date":"2027년 7월 1일","parties":["매수회사",partner]}})
        rows = [filing("a","대상하나"),filing("b","대상둘"),self.row("c","매수회사, 대상하나 흡수합병"),
                self.row("d","매수회사, 대상둘 흡수합병"),self.row("e","대상둘, 매수회사 흡수합병")]
        rest, groups = partition_transactions(rows)
        self.assertEqual([r.item.source for r in rest],["e"])
        self.assertEqual({tuple(sorted(r.item.source for r in members)) for _,members in groups},{("a","c"),("b","d")})

    def test_historical_failure_does_not_override_current_disposal_or_merger(self):
        for title in ('얼라인, 합병 검토 요구 철회 두 달 만에 JB금융 지분 769억원 매각',
                      'HLB, 지난해 무산된 합병 다시 추진'):
            self.assertNotEqual(self.row("x",title).deal_status,"failed")
        self.assertEqual(self.row("k","KDB생명 일곱 번째 매각도 무산").deal_status,"failed")
        disposal = self.row("d","얼라인, 합병 검토 요구 철회 두 달 만에 JB금융 지분 769억원 매각")
        self.assertTrue(is_relevant(disposal.item, disposal))
        self.assertEqual(disposal.event_type, "minority_equity")
        self.assertEqual(disposal.item.metadata["transaction_party_roles"], {"seller":["얼라인"], "target":["JB금융"]})
        group, = run_daily_preflight([disposal]).clusters
        self.assertEqual(history_event_id(group), "event:leg:reported-stake-sale|얼라인|jb금융|769억원")
        self.assertEqual(material_event_facts(group), {"price:769억원"})
        self.assertEqual(displayed_disposal_prices(group, disposal.item.title), {"price:769억원"})

    def test_convertible_shares_are_not_a_buyout_or_an_open_market_purchase(self):
        a = self.row("a","발행회사, 대상회사 CB 주식전환 확정…지분 14.1% 보유")
        b = self.row("b","발행회사, 대상회사 간접 지분 14.1% 확보",
                     "다른회사가 보유한 대상회사 지분 전량을 매각했다.")
        c = self.row("c","발행회사, 대상회사 장내 매수로 지분 14.1% 확보")
        d = self.row("d","발행회사, 대상회사 간접 지분 24.1% 확보")
        rest, groups = partition_transactions([a,b,c,d])
        self.assertEqual({r.item.source for r in rest},{"c","d"})
        leg, members = groups[0]
        self.assertEqual((leg.kind,leg.scope,len(members)),("conversion","14.1%",2))
        self.assertTrue(all(r.control_effect == "unknown" for r in members))

    def test_only_visible_rounded_filing_amount_counts_as_a_delivery_fact(self):
        filing = self.row("f","발행회사 - 타법인주식및출자증권처분결정",origin="dart", metadata={
            "dart_detail_status":"ok","receipt_no":"20261120000001","transaction_party_roles":{"target":["대상기업"]},
            "transaction_material_fields":{"target":"대상기업","transaction_amount":"102570000000","share_count":"6500000"}})
        article = self.row("a","발행회사, 대상기업 지분 1026억 매각…배당 확대")
        group = next(g for g in run_daily_preflight([filing, article]).clusters if g.key.startswith("event:leg:disposal|"))
        self.assertEqual(displayed_disposal_prices(group,article.item.title),{"price:1026억원"})
        for title in ("발행회사, 대상기업 지분 매각", "발행회사, 대상기업 1300억 매각", "1026억원 배당 계획"):
            self.assertFalse(displayed_disposal_prices(group, title))

    def test_unlisted_company_pair_and_target_only_in_named_contract_lead(self):
        a = self.row("a", "나무회사, 구름회사 인수 계약", "나무회사가 구름회사를 인수한다.")
        b = self.row("b", "나무회사, 구름회사 인수 추진", "나무회사는 구름회사를 인수할 예정이다.")
        c = self.row("c", "팔로알토 네트웍스, 약 5조9940억원 AI사 인수 계약 체결",
                     "팔로알토 네트웍스(Palo Alto Networks, $PANW)가 AI 스타트업 Applied Compute와 인수 계약을 맺었다.")
        d = self.row("d", "45억 달러에 어플라이드 컴퓨트 인수 합의한 팔로알토 네트웍스")
        rest, groups = partition_transactions([a,b,c,d])
        self.assertEqual(rest, [])
        self.assertEqual({(l.actor,l.target):len(rows) for l,rows in groups},
                         {("나무회사","구름회사"):2,("팔로알토네트웍스","어플라이드컴퓨트"):2})

    def test_tendering_shareholder_is_not_the_target_of_a_second_buyout(self):
        a = self.row("a","MBK, 와콤 인수 추진", "싱가포르 자회사가 보유한 와콤 지분 전량을 공개매수에 응모한다.")
        b = self.row("b","MBK파트너스, 와콤 인수 추진", "삼성전자가 보유한 와콤 지분 6.32% 전량을 공개매수에 응모한다.")
        rest, groups = partition_transactions([a,b])
        self.assertFalse(rest)
        self.assertEqual([(l.kind,l.target,len(rows)) for l,rows in groups],[("acquisition","와콤",2)])

    def test_matching_reciprocal_filings_different_exchange_ratios_do_not_bridge(self):
        def doc(tag, issuer, target, ratio):
            return self.row(tag, issuer+" - 회사합병결정", origin="dart", metadata={
                "dart_detail_status":"ok", "receipt_no":"20261120000001","transaction_party_roles":{"merger_party":[target]},
                "transaction_material_fields":{"target":target,"parties":[issuer,target],"effective_date":"2027년 6월 30일",
                                             "merger_ratio":"㈜회사하나 : (주)회사둘 = 1.00 : "+ratio}})
        a = doc("a","회사하나","회사둘","0.257")
        b = doc("b","회사둘","회사하나","0.2570")
        changed = doc("x","회사둘","회사하나","0.48")
        news = self.row("n","회사하나, 회사둘 흡수합병")
        rest, groups = partition_transactions([a,b,news])
        self.assertEqual(rest, [])
        self.assertEqual(len(groups[0][1]),3)
        rest, groups = partition_transactions([a,b,changed,news])
        self.assertFalse(groups)
        self.assertCountEqual([r.item.source for r in rest], ["a","b","x","n"])
