from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.package_followups import group_reported_packages
from newsclipper.renderers import _telegram_cluster_lines

DAY = datetime.fromisoformat("2026-12-14T07:30:00+09:00")


def article(n, title, body):
    return NewsItem(title, f"https://publisher{n}.example/{n}", f"publisher{n}.example", DAY,
                    raw_snippet=body, origin="naver_news")


def card(item, key):
    row = classify_item(item, load_queries())
    return IssueCluster(key, row, [row])


def component_sale():
    contract = article(1, "한별 PE, 장비 사업 인수",
        "한별 PE는 전일 누리인더스트리와 전자재료 사업부문의 인수를 위한 사업양수도계약(BTA), "
        "중국 상해법인 지분 100%에 대한 주식매매계약(SPA)을 체결했다. 거래금액은 총 350억원.")
    package = article(2, "누리인더스트리, 디스플레이 및 반도체 소재 사업부문 매각",
        "중국 상해법인 지분 전량을 매각한다.")
    split = article(3, "전자소재 매각…누리인더 재편 속도",
        "전자소재 사업을 한별 PE에 양도한다. 정산 전 국내 영업양도 200억 원과 상해법인 지분 150억원이다.")
    named = article(4, "누리인더, 한별 PE에 전자재료 사업 350억 매각",
        "누리인더스트리는 사업부문 매각을 결정했다.")
    unnamed = article(5, "누리인더스트리, 전자재료 사업 매각", "")
    return [contract, package, split, named, unnamed]


def reported_offer():
    named = article(1, "아라제약, 美 가온파마 인수 추진",
        "13일 경제신문(FT)에 따르면 아라제약은 약 80억달러 규모의 가온파마슈티컬스 인수 계약 체결에 근접했다.")
    short = article(2, "기술 도입사 AB 인수 임박설…별도 기술료",
        "13일(현지시간) 경제신문(FT)에 따르면 AB는 약 80억 달러 규모의 가온 인수 계약 체결에 근접했다.")
    finance = article(3, "업계 동향…AB, 신약 시장에 승부수",
        "아라제약은 인수에 필요한 자금 조달을 검토한다.")
    return named, short, finance


class ReportedPackageTest(TestCase):
    def test_sale_carries_only_total_as_deal_price_and_preserves_source_roles(self):
        evidence = component_sale()
        cards = [card(item, str(i)) for i, item in enumerate(evidence[1:])]
        merged, = group_reported_packages(cards, evidence)
        self.assertEqual(history_event_id(merged), "event:ownership-transfer:누리인더스트리소재사업부")
        self.assertEqual({f for f in material_event_facts(merged) if f.startswith("price:")}, {"price:350억원"})
        text = "\n".join(_telegram_cluster_lines(merged, 1, False))
        self.assertIn("국내 영업양도 200억 원 · 중국 상해법인 지분 150억 원", text)
        self.assertEqual({r.item.url for r in merged.items}, {r.url for r in evidence[1:]})

    def test_same_seller_other_buyer_asset_price_and_mixed_cluster_stay_separate(self):
        for head in ("누리인더스트리, 솔길 PE에 전자재료 사업 350억 매각",
                     "누리인더스트리, 한별 PE에 전자재료 사업 400억 매각",
                     "누리인더스트리, 한별 PE에 자동차 사업 350억 매각",
                     "누리인더스트리, 한별 PE에 전자재료 사업 매각 철회"):
            with self.subTest(head=head):
                evidence = component_sale()
                other = card(article(6, head, ""), "other")
                other.items.append(card(evidence[-1], "similar").representative)
                cards = [card(item, str(i)) for i, item in enumerate(evidence[1:-1])]
                result = group_reported_packages(cards + [other], evidence)
                self.assertEqual(len(result), 2)
                self.assertIn(other, result)

    def test_missing_or_inconsistent_component_evidence_cannot_bind_sale(self):
        for idx, before, after in ((2, "150억원", "160억원"), (1, "상해법인", "광주법인")):
            evidence = component_sale()
            evidence[idx].raw_snippet = evidence[idx].raw_snippet.replace(before, after)
            cards = [card(item, str(i)) for i, item in enumerate(evidence[1:])]
            self.assertEqual(len(group_reported_packages(cards, evidence)), len(cards))

    def test_same_attributed_negotiation_needs_independent_buyer_alias_and_same_terms(self):
        named, short, finance = reported_offer()
        for mismatch in ("", "buyer", "attribution", "amount", "target", "completion", "stale"):
            with self.subTest(mismatch=mismatch):
                named, short, finance = reported_offer()
                if mismatch == "buyer":
                    finance.raw_snippet = finance.raw_snippet.replace("아라제약", "별개제약")
                if mismatch == "attribution":
                    short.raw_snippet = short.raw_snippet.replace("경제신문", "다른신문")
                if mismatch == "amount":
                    short.raw_snippet = short.raw_snippet.replace("80억", "120억")
                if mismatch == "target":
                    short.raw_snippet = short.raw_snippet.replace("가온", "누리")
                if mismatch == "completion":
                    short.title = "AB, 가온 인수 완료"
                if mismatch == "stale":
                    short.published_at -= timedelta(days=7)
                cards = [card(named, "event:ownership-transfer:가온파마"), card(short, "event:article:2")]
                result = group_reported_packages(cards, [named, short, finance])
                self.assertEqual(len(result), 2 if mismatch else 1)
                if not mismatch:
                    self.assertEqual(material_event_facts(result[0]), {"stage:ongoing"})
                    self.assertIn("협상 보도액 약 80억 달러", "\n".join(_telegram_cluster_lines(result[0], 1, False)))
