from datetime import datetime, timedelta
import hashlib
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import failed_sale_headline_target
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.geography_evidence import enrich_unknown_geographies
from newsclipper.issues import issue_key
from newsclipper.models import NewsItem
from newsclipper.pipeline import _merge_same_company_equity_dart_clusters
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import _validated_parties
from newsclipper.renderers import _telegram_cluster_lines, public_cluster_section
from newsclipper.taxonomy import verified_transaction_geography


class EditorialQualityTests(unittest.TestCase):
    now = datetime.fromisoformat("2026-11-18T16:30:00+09:00")
    config = load_queries()

    def article(self, title, lead="", **kwargs):
        url = "https://news.example/" + hashlib.sha256(title.encode()).hexdigest()[:12]
        return classify_item(NewsItem(title, url, "test", kwargs.pop("day", self.now),
                                      lead, **kwargs), self.config)

    def test_same_seller_tranche_not_other_insurer_or_another_seller(self):
        a = self.article("신한은행, 카디프생명 지분 17년 만에 정리…한투에 매각 추진",
                         "신한은행은 카디프생명 지분 14.99%를 한국투자금융지주에 매각하는 방안을 논의하고 있다.")
        b = self.article("한투지주, 카디프생명으로 방향 트나…신한은행 지분도 인수 검토")
        k = self.article("KDB생명 7번째 매각도 불발…산은·한투금융, 매각 조건 합의 실패")
        f = self.article("2조 쏟고도 매각 불발⋯산업은행 출구전략 안갯속 [표류하는 KDB생명]")
        p = self.article("KDB생명 일곱 번째 매각도 무산…한투, 850억 카디프생명 인수로 선회")
        for rows in ([a, b, k, f, p], [p, f, k, b, a]):
            groups = run_daily_preflight(rows).clusters
            self.assertEqual(len(groups), 2)
            cardif = next(g for g in groups if a in g.items)
            self.assertEqual({v.item.url for v in cardif.items}, {a.item.url, b.item.url})
            self.assertIn("신한은행 보유 카디프생명 14.99%", "\n".join(_telegram_cluster_lines(cardif, 1, True)))
            kdb = next(g for g in groups if k in g.items)
            self.assertFalse({"price:850억원", "price:2조원"} & material_event_facts(kdb))
            self.assertNotEqual(history_event_id(kdb), history_event_id(cardif))
        separate = self.article("한투지주, BNP파리바 보유 카디프생명 지분 인수 협상")
        self.assertNotEqual(issue_key(a), issue_key(separate))
        self.assertEqual(failed_sale_headline_target("테스트생명 3번째 매각도 불발…인수자 협상 종료"), "테스트생명")

    def test_geography_comes_from_bound_buyer_and_target_not_parent_or_short_name(self):
        row = self.article("신한은행, 카디프생명 지분 17년 만에 정리…한투에 매각 추진",
                           "신한은행은 카디프생명 지분 14.99%를 한국투자금융지주에 매각하는 방안을 논의하고 있다. "
                           "최대주주인 프랑스 BNP파리바도 보유 지분을 협상 중이다.")
        stats = enrich_unknown_geographies([row], as_of=self.now + timedelta(days=1), allow_network=False)
        self.assertEqual(stats["requests"], 0)
        self.assertEqual(verified_transaction_geography(row.item), "domestic")
        self.assertEqual(row.item.metadata["transaction_party_roles"]["buyer"], ["한국투자금융지주"])

    def test_named_bank_abbreviations_but_no_guess_from_country_alone(self):
        bank = self.article("카카오뱅크, 몽골 M bank 지분 투자…중앙아시아 진출 본격화")
        short = self.article("카뱅, 몽골 M뱅크 지분 15% 확보")
        other = self.article("카카오뱅크, 몽골 다른은행 지분 투자")
        self.assertEqual(issue_key(bank), issue_key(short))
        self.assertNotEqual(issue_key(bank), issue_key(other))

    def test_market_analysis_and_investor_showcase_are_not_closed_deals(self):
        market = self.article("제네릭 약값 16% 낮아진다…제약업계 '품목 매각·M&A' 재편 압력",
                              "비핵심 품목 매각과 구조조정 압력이 커질 것으로 분석됐다.")
        self.assertTrue(is_relevant(market.item, market))
        cluster, = run_daily_preflight([market]).clusters
        self.assertEqual(public_cluster_section(cluster), "시장 동향·업계 해설")
        mixed = self.article("한투와 보험사 매각 협상…산은 '결렬'·신한은행 '협의 중'")
        self.assertEqual(mixed.event_type, "market_insight")
        stake = self.article("신한은행, 카디프생명 지분 14.99% 매각 추진…한투와 협의")
        clusters = run_daily_preflight([mixed, stake]).clusters
        self.assertEqual(len(clusters), 2)
        self.assertTrue(any(public_cluster_section(g) == "시장 동향·업계 해설" for g in clusters))
        fair = self.article("농식품 스타트업 13개사, 투자유치·판로 확대 위한 성장 경쟁",
                            "투자유치와 시장 진출 가능성을 타진했다.")
        self.assertFalse(is_relevant(fair.item, fair))
        real = self.article("푸드테크 기업 애디드바이옴, 시리즈A 40억원 투자 유치")
        self.assertTrue(is_relevant(real.item, real))

    def test_caveats_and_disputed_financing_are_not_deal_prices(self):
        for title, price in (
            ("샘표·샘표식품 합병 앞두고 주주간담회…600억 초과 시 무산 가능성", "price:600억원"),
            ("KDB생명 매각 발목 잡은 '1조'…산은과 한투 결국 결별", "price:1조원"),
            ("KDB생명 일곱 번째 매각도 불발…1조원 자본확충 이견", "price:1조원"),
            ("매각 무산된 KDB생명…CSM 1조원 돌파에 체질 개선 속도", "price:1조원"),
        ):
            self.assertNotIn(price, material_event_facts([self.article(title)]), title)
        self.assertIn("price:40억원", material_event_facts([self.article("위너스일렉, 헥사로보틱스 지분 40억원에 인수")]))

    def test_only_verified_dart_target_can_use_qualified_legal_name(self):
        for target in ("한국투자증권(주)(Korea Investment & Securities Co.,Ltd.)", "시나몬(대한민국)"):
            for confirmed in (True, False):
                filing = self.article("한국금융지주 - 타법인주식및출자증권취득결정", origin="dart",
                                      metadata={"dart_detail_status": "ok", "receipt_no": "20261118800394",
                                                "transaction_parties": ["한국금융지주", target],
                                                "transaction_party_roles": {"target": [target]},
                                                "transaction_material_fields": {"target": target if confirmed else "다른회사"}})
                group, = run_daily_preflight([filing]).clusters
                self.assertEqual(target in _validated_parties(group)[1], not confirmed)

    def test_investment_news_and_filing_need_same_direction_target_and_day(self):
        news = self.article("위너스일렉, 헥사로보틱스에 40억 지분 투자 ··· 2대 주주 등극")
        for buyer, target, days, expect in (
            ("위너스일렉", "헥사로보틱스", 0, 1), ("위너스일렉", "다른로보틱스", 0, 0),
            ("헥사로보틱스", "위너스일렉", 0, 0), ("위너스일렉", "헥사로보틱스", 1, 0),
        ):
            filing = self.article(buyer + " - 타법인주식및출자증권취득결정", origin="dart",
                                  day=self.now + timedelta(days=days),
                                  metadata={"companies": [buyer, target], "transaction_party_roles": {"target": [target]},
                                            "transaction_parties": [buyer, target], "transaction_type": "acquisition"})
            clusters = [run_daily_preflight([item]).clusters[0] for item in (news, filing)]
            merged, count = _merge_same_company_equity_dart_clusters(clusters)
            self.assertEqual(count, expect, (buyer, target, days))
            if count:
                text = "\n".join(_telegram_cluster_lines(merged[0], 1, True))
                self.assertIn("40억", text)
                self.assertIn(filing.item.url, text)
