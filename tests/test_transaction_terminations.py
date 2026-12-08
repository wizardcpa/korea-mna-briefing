import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import (
    _has_official_transaction_source, _overseas_major_deal_materiality,
    delivery_cluster_title, filter_telegram_delivery_clusters, render_html, render_markdown,
)
from newsclipper.reported_milestones import supporting_transaction_filing
from newsclipper.target_market import assess_target_market
from newsclipper.termination_evidence import bind_termination_evidence, contract_termination, termination_evidence


AT = datetime(2026, 12, 7, 22, 0, tzinfo=timezone.utc)


def article(head, snippet, url, at=AT):
    return classify_item(NewsItem(head, url, url.split("/")[2], at, snippet), load_queries())


def bind(*rows):
    cluster = IssueCluster("test", rows[0], list(rows))
    bind_termination_evidence([cluster], AT)
    return cluster


def merger(subjects="아우라·블루텍", size="30억 달러", *, host="one.example.com", tail="합병 무산"):
    return article(subjects + " " + tail, f"두 회사는 전액 주식교환을 논의했지만 협상을 종료했다. 합병 기업의 시가총액은 {size}로 추정됐다.",
                   f"https://{host}/markets")


class TransactionTerminations(unittest.TestCase):
    def test_synthetic_corroboration_without_registry_keeps_only_the_ended_talks(self):
        with patch("newsclipper.termination_evidence._official_documents", return_value={}):
            c = bind(merger(), merger("블루텍·아우라", "32억 달러", host="other.example.kr"))
            self.assertEqual(material_event_facts(c), {"status:failed"})
            self.assertEqual(history_event_id(c), "event:deal:블루텍|아우라|merger")
            self.assertEqual(delivery_cluster_title(c), "블루텍·아우라, 합병 협상 종료")
            self.assertGreater(_overseas_major_deal_materiality(c), 0)
            self.assertIsNone(supporting_transaction_filing(c))

    def test_scope_and_sources_cannot_promote_an_unverified_statement(self):
        for rows in (
            (merger(), merger(host="two.example.com")),
            (merger(), merger(host="news.naver.com")),
            (merger(tail="합병 무산 가능성"), merger(tail="합병 무산 우려", host="other.example.kr")),
            (merger(), merger("아우라·그린텍", host="other.example.kr")),
        ):
            with self.subTest(titles=[r.item.title for r in rows]):
                self.assertIsNone(termination_evidence(bind(*rows)))

    def test_small_merger_and_background_large_values_do_not_qualify(self):
        x = merger(size="20억 원", tail="10조 원 사업 추진…합병 무산")
        y = merger(size="21억 원", host="other.example.kr")
        c = bind(x, y)
        self.assertIsNotNone(termination_evidence(c))
        self.assertIsNone(_overseas_major_deal_materiality(c))
        unrelated = article("누리·노을 합병 계약 체결", "", "https://third.example.kr/new")
        self.assertIsNone(termination_evidence(bind(x, y, unrelated)))

    def test_sec_termination_attaches_across_publishers_with_time_and_stage_checks(self):
        row = merger("스페이스X·테슬라", host="new-publisher.example")
        c = bind(row)
        self.assertTrue(_has_official_transaction_source(c))
        self.assertEqual(assess_target_market(c, [])["country"], "US")
        self.assertIn("tsla-20261207.htm", supporting_transaction_filing(c)["source_url"])
        for earlier, tail in ((True, "합병 무산"), (False, "합병 협상 재개")):
            row = merger("스페이스X·테슬라", tail=tail)
            if earlier:
                row.item.published_at = AT - timedelta(days=1)
            self.assertIsNone(termination_evidence(bind(row)))

    def test_html_and_markdown_show_only_the_bound_parties_and_legal_stage(self):
        title = "美 브라이트하우스, 41억달러 인수 무산에 주가 20% 급락"
        body = "브라이트하우스는 아쿠아리안캐피털 계열사와 체결했던 인수합병 계약을 해지했다고 공시했다."
        row = article(title, body, "https://paper.example.kr/test")
        cluster = bind(row)
        row.item.metadata["companies"] = ["설명했다", "급락"]
        briefing = Briefing(AT, [row], [], delivery_clusters=[cluster])
        for render in (render_markdown, render_html):
            with self.subTest(render=render.__name__):
                output = render(briefing)
                self.assertIn("인수합병 계약 해지", output)
                self.assertIn("bhf-20261207.htm", output)
                self.assertNotIn("설명했다", output)
                self.assertNotIn("주가 20%", output)

    def test_issuer_confirmed_termination_despite_stock_move_preserves_evidence_gate(self):
        title = "美 알파보험, 41억달러 인수 무산에 주가 20% 급락"
        quote = "알파보험은 누리캐피털과 체결한 인수 계약을 해지했다고 공시했다."
        row = article(title, quote, "https://another.example.kr/news")
        self.assertTrue(is_relevant(row.item, row))
        self.assertEqual((row.event_type, row.deal_status), ("mna", "failed"))
        with patch("newsclipper.termination_evidence._official_documents", return_value={}):
            c = bind(row)
            self.assertFalse(_has_official_transaction_source(c))
            self.assertEqual(termination_evidence(c)["issuer_notice"]["quote"], quote.rstrip("."))
            self.assertEqual(filter_telegram_delivery_clusters([c]), [c])
            row = article(title, quote.replace("공시했다", "업계 관계자는 전했다"), "https://another.example.kr/news")
            self.assertIsNone(termination_evidence(bind(row)))
        for alternate in (title.replace("무산", "무산 우려"), title.replace("무산", "무산 후 1년"), "美 알파보험, 주가 급락"):
            self.assertIsNone(contract_termination(alternate, quote))
        self.assertIsNone(contract_termination(title, "알파보험은 주가 하락 우려를 부인했다."))
        self.assertIsNone(contract_termination(title, "알파보험 주가가 급락했다. 감마은행은 누리캐피털과 체결한 인수 계약을 해지했다고 공시했다."))
