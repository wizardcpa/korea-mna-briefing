from datetime import datetime, timezone
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import _card_amount_tag, _telegram_cluster_lines, _telegram_delivered_facts
from newsclipper.transaction_evidence import confirmed_contract_clauses, pending_signing_only


class ProspectiveSigningTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet, day=13):
        value = NewsItem(title, "https://example.kr/" + title, "publisher", datetime(2026, 12, day, tzinfo=timezone.utc),
                         snippet, "news_search")
        return classify_item(value, self.queries)

    def test_report_date_does_not_confirm_a_near_or_scheduled_signing(self):
        for title, snippet in (
            ("아스트라제네카, 美 리듬파마 인수 추진",
             "13일 FT에 따르면 아스트라제네카는 리듬파마 인수 계약 체결에 근접했다."),
            ("포스코인터내셔널, 셸 제치고 인니 대형 가스전 지분 20% 품나",
             "규제기관의 말을 인용해 양측의 인수 계약 체결이 임박했으며 이후 프로젝트 승인 절차가 뒤따른다고 전했다."),
            ("한화갤러리아, 에프지코리아 경영권 H&Q에 매각",
             "11일 업계에 따르면 H&Q는 오는 14일 에프지코리아 경영권 인수를 위한 본계약을 체결한다."),
            ("누리산업, 한빛전자 인수계약 체결에 근접", ""),
        ):
            with self.subTest(title=title):
                row = self.row(title, snippet)
                self.assertTrue(pending_signing_only(title, snippet))
                self.assertFalse(confirmed_contract_clauses(title, snippet))
                cluster = IssueCluster("one", row, [row])
                self.assertNotIn("status:contract", material_event_facts(cluster))
                self.assertNotIn("status:contract", _telegram_delivered_facts(cluster))
                self.assertNotIn("- 계약 체결", "\n".join(_telegram_cluster_lines(cluster, 1, False)))
                if "품나" in title:
                    self.assertEqual(row.stage, "진행 중 딜/매각설")
                    self.assertNotIn("stage:confirmed", material_event_facts(cluster))

    def test_offer_figure_is_labelled_and_does_not_enter_signed_price_history(self):
        a = self.row("아스트라제네카, 美 리듬파마 인수 추진",
                     "13일 FT에 따르면 아스트라제네카는 약 100억달러 규모의 리듬파마 인수 계약 체결에 근접했다. 양사는 개선된 인수 조건을 논의하고 있다.")
        b = self.row("아스트라제네카, 리듬파마 100억달러 인수 협상 진전…조건 상향 논의", "계약 체결 시점은 아직 미정이다.")
        g = IssueCluster("one", a, [a, b])
        self.assertFalse(any(f.startswith("price:") for f in material_event_facts(g) | _telegram_delivered_facts(g)))
        self.assertIn("협상", "\n".join(_telegram_cluster_lines(g, 1, False)))
        self.assertEqual(_card_amount_tag(g, a, ["<b>" + a.item.title + "</b>"]), "협상 보도액 약 100억 달러")
        signed = self.row("아스트라제네카, 리듬파마 110억달러에 인수 계약 체결",
                          "아스트라제네카는 리듬파마 지분 매입을 위한 주식매매계약을 체결했다고 14일 밝혔다.", day=14)
        g = IssueCluster("later", signed, [a, b, signed])
        facts = material_event_facts(g)
        self.assertIn("status:contract", facts)
        self.assertIn("price:110억달러", facts)
        self.assertNotIn("price:100억달러", facts)

    def test_signed_share_sale_is_distinct_from_a_later_closing_or_approval(self):
        for title, snippet in (
            ("셀론텍 지분 510억원에 매각 계약", "11일 셀론텍 지분 전량을 양도하는 주식매매계약(SPA)을 체결했다. 거래 종결은 다음 달 예정이다."),
            ("한국투자금융지주, 카디프생명 인수 계약 체결", "지분 100%를 인수하는 주식매매계약을 체결했다고 11일 밝혔다."),
            ("가온전자, 누리산업 인수 계약 체결", "오는 14일 잔금을 지급하기로 하는 주식매매계약을 체결했다."),
        ):
            with self.subTest(title=title):
                row = self.row(title, snippet)
                self.assertFalse(pending_signing_only(title, snippet))
                self.assertIn("status:contract", material_event_facts([row]))
