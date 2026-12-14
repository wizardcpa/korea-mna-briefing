from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.issues import IssueCluster
from newsclipper.market_subjects import absorption_location, absorption_pair
from newsclipper.target_market import _article_trade, prepare_target_markets, recheck_publication_target_markets
from tests.test_listed_issuer_target import article

NOW = datetime.fromisoformat("2026-12-14T08:14:46+09:00")
DART = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="


def story(title, text=""):
    row = article(title, cutoff=NOW)
    row.item.raw_snippet = text
    return row


def market(rows, filings=()):
    cl = IssueCluster("unchanged", rows[0], rows)
    prepare_target_markets([cl], NOW.date())
    recheck_publication_target_markets([cl], [*rows, *filings], as_of=NOW)
    return rows[0].item.metadata["_publication_target_market"]


def filing(receipt="20261211000560", buyer="케이엑스이노베이션", target="케이엑스엔코"):
    row = article("KX - 주요사항보고서(회사합병결정)", cutoff=NOW, url=DART + receipt)
    row.item.origin = "dart"
    row.item.published_at = datetime.fromisoformat("2026-12-11T23:59:59+09:00")
    row.item.metadata.update(
        receipt_no=receipt, corp_code="00657987", dart_detail_status="ok", transaction_type="merger",
        transaction_party_roles={"merger_party": [target + "(*주1)"]},
        transaction_material_fields={"merger_ratio": f"㈜{buyer} : ㈜{target} 1.0000000 : 0.0000000"},
    )
    return row


class MarketSubjectTests(TestCase):
    def test_location_is_attached_to_the_resource_stake_not_the_rival(self):
        row = story("포스코인터내셔널, 셸 제치고 인니 대형 가스전 지분 20% 품나")
        result = market([row])
        self.assertEqual((result["country"], result["korea_link"]), ("ID", True))
        self.assertEqual(result["evidence"][0]["target"], "인니 대형 가스전")
        for title in ("포스코인터내셔널, 인니 기업 제치고 가스전 지분 20% 품나",
                      "포스코인터내셔널, 인니 대형 가스전 지분 20% 담보로 대출",
                      "포스코인터내셔널, 인니 가스전 지분 20% 투자자 모집"):
            self.assertNotEqual(market([story(title)])["country"], "ID", title)

    def test_brand_operation_identifies_the_company_without_assuming_its_domicile(self):
        row = story("한화갤러리아, 파이브가이즈 경영권 H&Q에 350억원 매각",
                    "한화갤러리아가 파이브가이즈 국내 운영사인 에프지코리아의 경영권을 넘기기로 했다.")
        self.assertEqual(_article_trade(row.item), ("seller", "한화갤러리아", "에프지코리아"))
        self.assertEqual(market([row])["market"], "unknown")
        for snippet in ("H&Q는 국내 기업이다.", "다른회사가 파이브가이즈 국내 운영사인 에프지코리아의 경영권을 매각했다.",
                        "한화갤러리아가 파이브가이즈 국내 운영사인 에프지코리아의 일본 자회사를 매각했다."):
            other = story(row.item.title, snippet)
            self.assertEqual(_article_trade(other.item), ("seller", "한화갤러리아", "파이브가이즈"))
            self.assertEqual(market([other])["market"], "unknown")

    def test_older_archived_filing_must_match_date_pair_corp_and_receipt(self):
        title = "케이엑스이노베이션, 케이엑스엔코 흡수합병"
        actual = filing()
        self.assertEqual(market([story(title)], [actual])["evidence"][0]["source_url"], DART + "20261211000560")
        self.assertEqual(market([story(title)])["market"], "unknown")
        wrong_code = filing()
        wrong_code.item.metadata["corp_code"] = "00000000"
        wrong_day = filing()
        wrong_day.item.published_at += timedelta(days=1)
        wrong_link = filing()
        wrong_link.item.url = DART + "20261211000999"
        for other in (wrong_code, wrong_day, wrong_link, filing(receipt="20261211000777"),
                      filing(buyer="별도법인"), filing(target="별도법인")):
            self.assertEqual(market([story(title)], [other])["market"], "unknown")
        self.assertEqual(market([story("케이엑스엔코, 케이엑스이노베이션 흡수합병")], [actual])["market"], "unknown")

    def test_passive_merger_does_not_look_up_the_survivor_as_the_absorbed_issuer(self):
        row = story("SK시그넷, SK일렉링크에 흡수합병 결정…내년 2월 11일 합병 예정",
                    "SK시그넷이 SK일렉링크에 흡수합병되는 방식의 회사합병을 결정했다고 공시했다.")
        self.assertIsNone(absorption_pair(row.item))
        self.assertIsNone(_article_trade(row.item))
        self.assertNotIn("SK일렉링크에", market([row]).get("review_targets", []))
        direct = story("가온산업, 누리전자를 흡수합병 결정")
        self.assertEqual(absorption_pair(direct.item), ("가온산업", "누리전자"))

    def test_generic_absorbed_company_address_stays_within_its_table_role(self):
        def role(label, name, address, span=2):
            return (f'<table><tr><td rowspan="{span}">{label}</td><td>상호</td><td>㈜{name}</td></tr>'
                    f'<tr><td>소재지</td><td>{address}</td></tr></table>')

        buyer, target = "한빛전자", "새솔소재"
        survivor = role("합병 후 존속법인 (합병법인)", buyer, "서울특별시 중구 세종대로 1")
        for address, span, located in (("부산광역시 중구 중앙대로 10", 2, True),
                                       ("부산광역시 중구 중앙대로 10", 1, False),
                                       ("New York, USA", 2, False)):
            body = survivor + role("합병 후 소멸법인 (피합병법인)", target, address, span)
            detail = extract_dart_transaction_detail(body, corp_name=buyer, report_name="주요사항보고서(회사합병결정)")
            f = filing(receipt="20261211000999", buyer=buyer, target=target)
            if located:
                f.item.metadata["dart_absorbed_company_location"] = detail["dart_absorbed_company_location"]
                proof = absorption_location(f.item, absorption_pair(f.item))
                self.assertEqual((proof["country"], proof["target"]), ("KR", target))
                self.assertIn(address, proof["evidence_text"])
            else:
                self.assertNotIn("dart_absorbed_company_location", detail)
