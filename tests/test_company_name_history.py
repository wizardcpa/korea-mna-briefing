from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from newsclipper.models import NewsItem
from newsclipper.name_history import _rows, business_number, identity_for_item, reviewed_identity


DAY = date(2026, 12, 13)
NEW = "항공우주방산단조"
OLD = "한밭중공업"
TITLE = "항공우주방산단조 매각 또 불발…GSA PE 새 파트너 물색"
ORIGINAL = "https://www.thebell.co.kr/front/newsview.asp?code=0103&key=202612081714495640104248"
FREE = "https://www.thebell.co.kr/free/content/ArticleView.asp?key=202612081714495640104248"


def article(title=TITLE, body="", url="https://other.example/sale", when="2026-12-08T17:25:43+09:00"):
    return NewsItem(title, url, "publisher", datetime.fromisoformat(when), body)


class CompanyNameHistoryTests(TestCase):
    def test_business_number_checksum_and_format(self):
        self.assertEqual(business_number(" 173-86-01470 "), "1738601470")
        for invalid in ("1738601471", "0000000000", "", "173-8601470", None):
            self.assertEqual(business_number(invalid), "")

    def test_independent_registration_records_join_the_same_legal_company(self):
        for name in (OLD, NEW, "(주) 한밭중공업", "주식회사 항공우주방산단조", "한밭중공업㈜"):
            proof = reviewed_identity(name, DAY)
            self.assertEqual(proof["current_name"], NEW)
            self.assertEqual(proof["former_names"], [OLD])
            self.assertEqual((proof["country"], proof["business_number"], proof["checked_on"]), ("KR", "1738601470", DAY.isoformat()))
            self.assertEqual(len({s["source_url"] for s in proof["number_sources"]}), 2)
            self.assertIn("옛 한밭중공업", proof["rename_source"]["evidence_text"])
            self.assertIn("본사 : 대전", proof["company_source"]["evidence_text"])
            self.assertIn("Republic of Korea", proof["evidence_text"])
        self.assertIsNone(reviewed_identity("한밭중공업홀딩스", DAY))
        self.assertIsNone(reviewed_identity(NEW, DAY - timedelta(days=1)))
        self.assertIsNotNone(reviewed_identity(NEW, DAY + timedelta(days=90)))
        self.assertIsNone(reviewed_identity(NEW, DAY + timedelta(days=91)))
        proof["former_names"].clear()
        self.assertEqual(reviewed_identity(OLD, DAY)["former_names"], [OLD])

    def test_alias_collision_or_conflicting_number_cannot_be_used(self):
        row = deepcopy(_rows()[0])
        for field, val in (("business_number", "173-86-01471"), ("corporation_number", "1943110054000"),
                           ("source_url", row["number_sources"][1]["source_url"])):
            other = deepcopy(row)
            other["number_sources"][0][field] = val
            with self.subTest(field=field), patch("newsclipper.name_history._rows", return_value=(other,)):
                self.assertIsNone(reviewed_identity(OLD, DAY))
        sibling = dict(row, current_name="다른회사", former_names=[OLD])
        with patch("newsclipper.name_history._rows", return_value=(row, sibling)):
            self.assertIsNone(reviewed_identity(OLD, DAY))
            self.assertIsNone(reviewed_identity(NEW, DAY))

    def test_only_the_verified_rename_article_can_supply_its_own_corroboration(self):
        self.assertIsNotNone(identity_for_item(NEW, article(url=ORIGINAL), DAY))
        self.assertIsNotNone(identity_for_item(NEW, article("[더벨]" + TITLE, url=FREE, when="2026-12-10T17:22:00+09:00"), DAY))
        for row in (article(url=ORIGINAL.replace("20261208", "20271208")), article(url=ORIGINAL.replace(".co.kr", ".example")),
                    article(url=ORIGINAL, when="2026-12-07T17:25:43+09:00"), article(title=NEW + " 인수 검토한 GSA PE, 다른 회사 매각"),
                    article(url=ORIGINAL, when="2026-12-14T01:02:03+09:00")):
            self.assertIsNone(identity_for_item(NEW, row, DAY))
        self.assertIsNone(identity_for_item(NEW, article(url=ORIGINAL), DAY - timedelta(days=1)))

    def test_named_former_identity_business_number_or_products_bind_other_articles(self):
        for text in (
            NEW + "는 옛 한밭중공업으로 대형 단조 프레스와 방산용 제조설비를 설계·제작하는 업체다.",
            OLD + "은 항공우주방산단조로 사명을 변경했다.",
            NEW + "의 사업자등록번호는 173-86-01470이다.",
            "대형 단조 프레스 제조사 " + NEW + " 지분을 매각한다.",
            NEW + "는 방산용 제조설비를 설계·제작한다.",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(identity_for_item(NEW, article("인수 검토", text, url="https://paper.example/other"), DAY))
        for row in (
            article("국내 금융사 GSA PE, " + NEW + " 인수"),
            article(NEW + " 인수", OLD + " 인수도 별도로 검토했다."),
            article(NEW + " 인수", "대형 단조 프레스 제조사 새빛이 인수를 추진한다."),
            article(NEW + " 인수", NEW + "는 옛 한밭중공업이 아니다."),
            article(body=NEW + "의 사업자등록번호 123-45-67890", url=ORIGINAL),
            article(body=NEW + "는 옛 다른회사로 알려져 있다.", url=ORIGINAL),
            article(NEW + "의 중국 자회사 매각", NEW + "는 옛 한밭중공업으로 알려졌다."),
        ):
            with self.subTest(title=row.title, snippet=row.raw_snippet):
                self.assertIsNone(identity_for_item(NEW, row, DAY))
