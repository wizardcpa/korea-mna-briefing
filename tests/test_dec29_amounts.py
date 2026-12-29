"""A consortium's subscription and an individual participant's stake are different amounts."""
from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.event_history import _price_facts, history_event_id, material_event_facts
from newsclipper.filing_summaries import filing_summary
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _presentation_groups, _telegram_cluster_lines, _telegram_delivered_facts, render_telegram,
)
from newsclipper.subsidiary_closing import fold_subsidiary_closings

NOW = datetime.fromisoformat("2026-12-28T17:10:00+09:00")
LEAD = "다우기술·CJ·신세계로 구성된 컨소시엄은 중앙일보를 5200억원 규모의 신주인수계약으로 인수했다."
MAIN = "CJ, 중앙일보 자회사 편입 완료…지분율 36%"
STAKE = "CJ, 중앙일보 자회사 편입…1919억원에 지분 36% 확보"


def group(key, title, snippet="", kind="mna", day=NOW):
    article = NewsItem(title, f"https://news.example/{key}", "뉴스", day, snippet)
    row = ClassifiedItem(article, "확정 딜/공시", "", "높음", 97, "", event_type=kind,
                         story_role="transaction", geography="domestic", deal_status="announced")
    return IssueCluster(key, row, [row])


class ClosingPriceTests(TestCase):
    def test_completed_subsidiary_entry_keeps_both_roles_and_sources(self):
        main = group("main", MAIN, LEAD)
        stake = group("stake", STAKE, kind="minority_equity")
        for pair in ([main, stake], [stake, main]):
            merged, = fold_subsidiary_closings(pair)
            text = "\n".join(_telegram_cluster_lines(merged, 1, True))
            self.assertEqual(merged.representative.deal_status, "completed")
            self.assertEqual(history_event_id(merged), "event:deal:cj|중앙일보|acquisition")
            self.assertIn("CJ 취득금액 1,919억 원 · 컨소시엄 신주인수 총액 5,200억 원", text)
            self.assertNotIn("5,200", text.splitlines()[0])
            self.assertTrue(all(g.representative.item.url in text for g in pair))
            facts = material_event_facts(merged)
            self.assertTrue({"price:1919억원", "status:completed", "stake-ratio:36"} <= facts)
            self.assertNotIn("price:5200억원", facts)
            self.assertEqual(_telegram_delivered_facts(merged), facts)

    def test_wrong_stake_party_date_or_unconfirmed_price_cannot_bind(self):
        anchor = group("main", MAIN, LEAD)
        for extra in [group("a", STAKE.replace("36%", "35%")), group("b", STAKE.replace("CJ", "다우")),
                      group("c", STAKE, day=NOW - timedelta(days=2)), group("d", STAKE + " 예정"),
                      group("e", STAKE.replace("중앙일보", "한빛신문"))]:
            self.assertEqual(fold_subsidiary_closings([anchor, extra]), [anchor, extra])
        self.assertNotIn("5,200", "\n".join(_telegram_cluster_lines(anchor, 1, True)))
        conflict = [anchor, group("one", STAKE), group("two", STAKE.replace("1919", "2000"))]
        self.assertEqual(fold_subsidiary_closings(conflict), conflict)
        unrelated = [group("other", MAIN, LEAD.replace("중앙일보", "한빛신문")), group("stake", STAKE)]
        self.assertEqual(fold_subsidiary_closings(unrelated), unrelated)

    def test_personnel_followup_preserves_separate_delivery_identity(self):
        closing, = fold_subsidiary_closings([group("main", MAIN, LEAD), group("price", STAKE)])
        appointment = group("ceo", "이석준, 중앙일보 대표이사 선임", LEAD, "governance")
        rows = [closing, appointment]
        self.assertEqual(_presentation_groups(rows)[0].clusters, rows)
        draft = Briefing(NOW, [item for c in rows for item in c.items], [], delivery_clusters=rows)
        text = render_telegram(draft)
        self.assertEqual(text.count("대표이사 선임"), 1)
        self.assertIn("후속 인사", text)
        self.assertIn(appointment.representative.item.url, text)
        self.assertEqual(set(draft.delivered_event_facts), set(map(history_event_id, rows)))
        appointment.representative.item.raw_snippet = "이사회는 대표이사를 선임했다."
        self.assertEqual(_presentation_groups(rows), rows)

    def test_balance_is_not_the_price(self):
        self.assertFalse(_price_facts("화일약품 경영권 매각 내년 2월로… 잔금 550억 원 지급 두 차례 연기"))
        self.assertEqual(_price_facts("한빛기업 지분 750억원에 매각…잔금 550억원 지급 연기"), {"price:750억원"})

    def test_disposal_shows_distinct_units_for_equal_amounts(self):
        data = {"target": "피제이이앤에스", "parties": ["피제이메탈", "피제이이앤에스"],
                "transaction_amount": "1,020,000", "share_count": "1,020,000",
                "holding_ratio": "0.00", "closing_date": "2026-12-28"}
        item = NewsItem("피제이메탈 - 타법인주식및출자증권처분결정(자율공시)",
                        "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261228900714", "OpenDART", origin="dart",
                        metadata={"transaction_material_fields": data, "transaction_party_roles": {"target": [data["target"]]},
                                  "transaction_value": "1,020,000", "dart_detail_status": "ok", "receipt_no": "20261228900714"})
        self.assertIn("1,020,000주 처분 결정 · 공시상 처분 총액 1,020,000원", filing_summary(item)[0])
        data.update(share_count="10,000", closing_date="2026.12.16")
        title, _ = filing_summary(item)
        self.assertNotIn("1,020,000주", title)
        self.assertIn("공시상 처분 예정일 2026.12.16", title)
