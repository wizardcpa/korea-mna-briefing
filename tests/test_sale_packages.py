import unittest
from datetime import datetime, timedelta

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import (
    _html_card, _markdown_item, _telegram_cluster_lines, _telegram_delivered_facts, public_cluster_section,
)
from newsclipper.sale_packages import fold_sale_packages
from newsclipper.target_market import prepare_target_markets

DAY = datetime.fromisoformat("2026-12-10T16:00:00+09:00")


def news(site, title, snippet):
    return NewsItem(title, "https://" + site + "/sale", site, DAY, snippet)


def filing(issuer="한화갤러리아", target="에프지코리아"):
    return NewsItem(issuer + " - 타법인주식및출자증권처분결정",
                    "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261210800564", "OpenDART", DAY,
                    origin="dart", metadata={
                        "transaction_type": "sale", "dart_detail_status": "ok",
                        "transaction_party_roles": {"target": [target]},
                        "transaction_material_fields": {"target": target, "closing_date": "2026-12-30",
                                                        "transaction_amount": "35,000,117,400", "holding_ratio": "12.87"},
                    })


def operator_sources():
    return [
        filing(),
        news("thebell.co.kr", "H&Q, 파이브가이즈 91% 인수 합의…523억 투입",
             "H&Q가 파이브가이즈 국내 운영사 에프지코리아 지분 91%를 확보하는 거래구조에 합의했다. "
             "구주 매입과 신주 인수에 총 523억원가량을 투입한다."),
        news("newsis.com", "한화갤러리아, 파이브가이즈 경영권 H&Q에 매각…지분 일부 유지",
             "에프지코리아는 주식매매계약 체결과 동시에 신주인수계약도 체결했다. "
             "전환우선주 99만주를 172억9000만원에 발행해 거래가 종결되면 지분율은 H&Q 91.00%, 한화갤러리아 9.00%로 조정된다."),
        news("financialpost.co.kr", "지분가치 575억원…한화갤러리아, 에프지코리아 구주 매각·신주 발행 병행", ""),
    ]


def division_sources():
    return [
        news("sedaily.com", "IMM PE, 코오롱 소재 사업부 인수…SPA 체결",
             "IMM PE는 이날 코오롱인더스트리와 디스플레이 코팅액·반도체 패키지 소재 사업부를 "
             "인수하기 위한 주식매매계약(SPA)을 체결했다."),
        news("hankyung.com", "코오롱인더, 디스플레이·반도체 소재 사업부 IMM PE에 2208억에 매각",
             "이번 거래는 영업양도와 혜주법인 지분 매각으로 진행된다. "
             "지난해 다른 회사의 지분을 4000억원에 인수했다."),
        news("m-i.kr", "코오롱인더, IMM PE에 2208억 규모 전자재료 사업 매각",
             "매각 대상은 국내 사업부문과 중국 혜주법인 지분 전량이다."),
    ]


def fold(items):
    rows = [classify_item(item, load_queries()) for item in items]
    return fold_sale_packages([IssueCluster(row.item.url, row, [row]) for row in rows])


class SalePackagesTests(unittest.TestCase):
    def test_operator_sale_keeps_secondary_primary_and_valuation_separate(self):
        cluster, = fold(operator_sources())
        prepare_target_markets([cluster], DAY.date())
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:에프지코리아")
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        text = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        for label in ("경영권 인수 합의", "구주 약 350억 원", "신주 172.9억 원", "총투자 약 523억 원",
                      "거래 후 지분율 91%", "종결 예정일 2026.12.30", "20261210800564"):
            self.assertIn(label, text)
        self.assertNotIn("575억", text)
        for output in ("\n".join(_markdown_item(cluster.representative)), _html_card(cluster.representative)):
            self.assertIn("신주 172.9억 원", output)
            self.assertIn("에프지코리아 경영권 인수 합의", output)
        for facts in (material_event_facts(cluster), _telegram_delivered_facts(cluster)):
            self.assertEqual({f for f in facts if f.startswith("price:")}, {"price:523억원"})
            self.assertNotIn("status:completed", facts)

    def test_operator_proof_needs_same_observation_and_agreed_buyer(self):
        items = operator_sources()
        items[1].title = "H&Q, ‘파이브가이즈’ 운영사 지분 91.0% 인수 결정"
        items[1].raw_snippet = items[1].raw_snippet.replace("구주 매입과 신주 인수에 총", "구주·신주 매입에 총 약")
        self.assertEqual(len(fold(items)), 1)
        items = operator_sources()
        items[1].raw_snippet = items[1].raw_snippet.replace("구주", "| 다른 회사의 구주")
        self.assertEqual(len(fold(items)), len(items))
        items = operator_sources()
        items.append(news("third.kr", "한화갤러리아, 파이브가이즈 경영권 새회사에 매각", ""))
        self.assertEqual(len(fold(items)), len(items))

    def test_unrelated_party_conflict_or_stale_terms_do_not_form_package(self):
        for field, value in (("wrong_target", "별도법인"), ("new_amount", "272억"), ("old", None), ("revision", None)):
            with self.subTest(field):
                items = operator_sources()
                if field == "wrong_target":
                    items[0] = filing(target=value)
                if field == "new_amount":
                    items[2].raw_snippet = items[2].raw_snippet.replace("172억", value)
                if field == "old":
                    items[2].published_at -= timedelta(days=7)
                if field == "revision":
                    items[0].metadata["dart_is_correction"] = True
                self.assertEqual(len(fold(items)), len(items))

    def test_division_price_uses_bound_headlines_and_shared_disposal_scope(self):
        cluster, = fold(division_sources())
        self.assertIn("전체 매각 규모 2,208억 원", "\n".join(_telegram_cluster_lines(cluster, 1, True)))
        self.assertEqual({v for v in material_event_facts(cluster) if v.startswith("price:")}, {"price:2208억원"})
        for old, new in (("혜주법인", "별도법인"), ("2208억", "3208억"), ("IMM PE", "대안 PE")):
            items = division_sources()
            items[-1].raw_snippet = items[-1].raw_snippet.replace(old, new)
            items[-1].title = items[-1].title.replace(old, new)
            self.assertEqual(len(fold(items)), 3)

    def test_different_issuers_acquiring_identical_stakes_survive(self):
        items = [filing(seller, "여천NCC") for seller in ("한화솔루션", "DL케미칼")]
        for item in items:
            item.metadata["transaction_type"] = "acquisition"
            item.title = item.title.replace("처분", "취득")
        self.assertEqual(len(fold(items)), 2)
