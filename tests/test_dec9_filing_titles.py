"""12/09: share, merger and share-exchange filings were sent under their form names.

None of the 12/09 share filings carried document terms (``filing_terms`` only
reads existing-share purchases, business transfers and call exercises), so
``삼성전자 - 타법인주식및출자증권취득결정`` reached the reader as the bare form
name although the official fields named the target, price and stake.
"""
import unittest

from newsclipper.event_history import filing_headline_facts
from newsclipper.filing_summaries import _display_amount, filing_summary
from newsclipper.models import NewsItem


def filing(title, roles, fields, **extra):
    metadata = {"transaction_party_roles": roles, "transaction_material_fields": fields, **extra}
    return NewsItem(title, "https://dart.fss.or.kr/", "OpenDART", origin="dart", metadata=metadata)


SAMSUNG = ("삼성전자 - 타법인주식및출자증권취득결정", {"target": ["Samsung Electronics America"]},
           {"transaction_amount": "19,019,882,141,651", "holding_ratio": "100",
            "target": "Samsung Electronics America", "parties": ["삼성전자", "Samsung Electronics America"]})
FINGER = ("핑거 - 타법인주식및출자증권취득결정", {"target": ["에프지투자1호"]},
          {"share_count": "121,946", "transaction_amount": "12,194,600,000", "holding_ratio": "100.00",
           "closing_date": "2026-12-10", "target": "에프지투자1호", "parties": ["핑거", "에프지투자1호"]})
SOLID_SALE = ("쏠리드 - 타법인주식및출자증권처분결정", {"target": ["SOLiD GEAR PTE. LTD.(싱가포르)"]},
              {"share_count": "27,900,000", "transaction_amount": "31,585,940,000", "holding_ratio": "100",
               "closing_date": "2026-12-08", "target": "SOLiD GEAR PTE. LTD.(싱가포르)"})
SIGNET = ("SK시그넷 - 주요사항보고서(회사합병결정)",
          {"target": ["금액"], "merger_party": ["SK일렉링크"], "surviving_company": ["SK일렉링크"],
           "dissolving_company": ["SK시그넷"]},
          {"merger_ratio": "SK일렉링크(주) : SK시그넷(주) = 1.0000000 : 0.0000000 (무증자 합병)",
           "effective_date": "2027년 02월 11일", "target": "금액"})
SAJO = ("사조대림 - 합병등종료보고서(합병)", {"merger_party": ["사조대림", "삼아벤처"]},
        {"effective_date": "2026년 12월 01일", "target": "사조대림", "parties": ["사조대림", "삼아벤처"]})
LOTTE_RENTAL = ("롯데렌탈 - 주요사항보고서(주식교환ㆍ이전결정)", None,
                {"ownership_relationship": "최대주주",
                 "exchange_ratio": "렉시콘코리아홀드코㈜ : 롯데렌탈㈜ = 1 : 0.0602281다만 본건 주식교환은 현금교부형 "
                                   "주식교환으로서, … 롯데렌탈㈜의 보통주식 1주당 현금 59,000원을 교부할 예정입니다"})


class ShareFilingTitleTest(unittest.TestCase):
    def test_official_fields_name_target_price_and_date(self):
        self.assertEqual(filing_summary(filing(*SAMSUNG))[0],
                         "삼성전자, Samsung Electronics America 주식 약 19조 199억 원에 취득 결정")
        self.assertEqual(filing_summary(filing(*FINGER))[0],
                         "핑거, 에프지투자1호 주식 약 121.9억 원에 취득 결정 · 취득 예정일 2026.12.10")
        # The "회사명(국적)" cell's nationality is not part of the name.
        self.assertEqual(filing_summary(filing(*SOLID_SALE))[0],
                         "쏠리드, SOLiD GEAR PTE. LTD. 주식 약 315.9억 원에 처분 결정 · 처분 예정일 2026.12.08")
        sun = filing("썬테크 - 타법인주식및출자증권취득결정", {"target": ["위드피에스(대한민국)"]},
                     {"transaction_amount": "3,000,097,100", "holding_ratio": "95.15", "closing_date": "2026-12-09",
                      "target": "위드피에스(대한민국)"})
        self.assertEqual(filing_summary(sun)[0], "썬테크, 위드피에스 주식 약 30억 원에 취득 결정 · 취득 예정일 2026.12.09")
        woori = filing("유진증권 - 타법인주식및출자증권취득결정", {"target": ["우리금융지주(Woori Financial Group Inc.)"]},
                       {"transaction_amount": "93,277,260,388", "holding_ratio": "0.41", "closing_date": "2026-12-01",
                        "target": "우리금융지주(Woori Financial Group Inc.)"})
        self.assertEqual(filing_summary(woori)[0], "유진증권, 우리금융지주 주식 약 932.8억 원에 취득 결정 · 취득 예정일 2026.12.01")

    def test_full_stake_is_printed_only_for_an_unrelated_company(self):
        # 12/01 서진시스템 converted a loan into shares of 텍슨, already 100%
        # owned; 12/09 삼성전자 put capital into its US subsidiary. Without the
        # collected relation a 100% row does not mean a buyout.
        title, roles, fields = FINGER
        bought = filing(title, roles, fields, dart_acquisition_relationship={"relation": "-", "method": "현금취득(구주 매수)"})
        self.assertIn("…취득 후 지분율 100%", filing_summary(bought)[0])
        own = filing(title, roles, fields, dart_acquisition_relationship={"relation": "주요 종속회사", "method": "현금출자"})
        self.assertNotIn("지분율", filing_summary(own)[0])

    def test_partial_stake_and_share_count_are_not_printed(self):
        # The ratio row can be the stake before the purchase and the share
        # count can be the issuer's total.
        title, fields, roles = FINGER[0], dict(FINGER[2], holding_ratio="28.56"), FINGER[1]
        summary = filing_summary(filing(title, roles, fields))[0]
        self.assertNotIn("지분율", summary)
        self.assertNotIn("121,946", summary)

    def test_unverified_target_or_amount_keeps_the_form_name(self):
        title, roles, fields = FINGER
        for changed_roles, changed_fields in (
                ({"target": ["에프지투자1호", "핑거"]}, fields),
                ({"target": ["핑거"]}, dict(fields, target="핑거")),
                (roles, dict(fields, transaction_amount="해당사항없음")),
                ({"target": ["금액"]}, dict(fields, target="금액"))):
            self.assertEqual(filing_summary(filing(title, changed_roles, changed_fields))[0], "", changed_roles)

    def test_document_terms_still_take_precedence_and_mismatch_stays_bare(self):
        title, roles, fields = FINGER
        item = filing(title, roles, fields, dart_filing_summary_terms={"won": "999"})
        self.assertEqual(filing_summary(item), ("", {}))

    def test_field_titles_are_display_only(self):
        # A filing delivered under its form name, or inside a news card, must
        # not become an update because its fields are now printed.
        for case in (SAMSUNG, FINGER, SOLID_SALE, SIGNET, SAJO, LOTTE_RENTAL):
            item = filing(*case)
            self.assertTrue(filing_summary(item)[0], case[0])
            self.assertEqual(filing_summary(item)[1], {}, case[0])
            self.assertFalse([fact for fact in filing_headline_facts(item) if fact.startswith("field:")], case[0])


class CombinationFilingTitleTest(unittest.TestCase):
    def test_issuer_absorbed_into_survivor(self):
        self.assertEqual(filing_summary(filing(*SIGNET))[0], "SK시그넷, SK일렉링크에 흡수합병 결정…합병기일 2027.02.11")

    def test_absorbed_merger_requires_ratio_and_roles_to_agree(self):
        title, roles, fields = SIGNET
        self.assertEqual(filing_summary(filing(title, dict(roles, surviving_company=["SK이노베이션"]), fields))[0], "")
        self.assertEqual(filing_summary(filing(title, roles, dict(fields, effective_date="미정")))[0], "")

    def test_completed_merger_report(self):
        self.assertEqual(filing_summary(filing(*SAJO))[0], "사조대림, 삼아벤처 합병 완료 보고…합병기일 2026.12.01")
        title, roles, fields = SAJO
        self.assertEqual(filing_summary(filing(title, {"merger_party": ["사조대림", "삼아벤처", "사조오양"]}, fields))[0], "")

    def test_cash_share_exchange(self):
        self.assertEqual(filing_summary(filing(*LOTTE_RENTAL))[0],
                         "롯데렌탈, 렉시콘코리아홀드코와 주식교환 결정…현금교부형 1주당 59,000원")
        title, roles, fields = LOTTE_RENTAL
        stock = dict(fields, exchange_ratio="솔빛홀딩스㈜ : 롯데렌탈㈜ = 1 : 0.25")
        self.assertEqual(filing_summary(filing(title, roles, stock))[0], "롯데렌탈, 솔빛홀딩스와 주식교환 결정…교환비율 1:0.25")
        reversed_ratio = dict(fields, exchange_ratio="롯데렌탈㈜ : 솔빛홀딩스㈜ = 1 : 0.25")
        self.assertEqual(filing_summary(filing(title, roles, reversed_ratio))[0], "")

    def test_orders_and_corrections_keep_their_own_path(self):
        for title in ("한국철강 - 정정명령부과( 2026.11.27. 제출 주요사항보고서(주식교환ㆍ이전 결정) )",
                      "메디포스트 - [첨부정정]주요사항보고서(회사합병결정)"):
            self.assertEqual(filing_summary(filing(title, None, {"parties": [title.split(" - ")[0]]}))[0], "")


class DisplayAmountTest(unittest.TestCase):
    def test_trillions_are_written_in_jo(self):
        self.assertEqual(_display_amount("19019882141651"), "약 19조 199억 원")
        self.assertEqual(_display_amount("1000000000000"), "1조 원")
        self.assertEqual(_display_amount("1250000000000"), "1조 2,500억 원")
        self.assertEqual(_display_amount("12194600000"), "약 121.9억 원")


if __name__ == "__main__":
    unittest.main()
