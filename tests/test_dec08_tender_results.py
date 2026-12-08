import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts
from newsclipper.target_market import prepare_target_markets
from newsclipper.tender_results import bind_tender_results, result_terms, tender_result_rows

DAY = datetime.fromisoformat("2026-12-08T08:10:00+09:00")
RECEIPT = "20261207000420"


def filing(form="공개매수결과보고서", receipt=RECEIPT):
    return NewsItem("롯데렌탈 - " + form, f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}", "OpenDART",
                    DAY - timedelta(hours=10), form, "dart", {"corp_code": "00545716", "receipt_no": receipt})


def source(title, snippet, url):
    return NewsItem(title, url, "news", DAY - timedelta(hours=1), snippet, "naver_news")


def result_sources():
    # Captured variants from the same canonical URLs on the Dec 8 morning.
    return [
        source("12월 8일 개장 전 주요 공시",
               "롯데렌탈은 렉시콘코리아홀드코의 공개매수에 보통주 1176만2831주가 응모했고, "
               "응모 물량을 전량 매수했다고 공시했다. 매수예정수량은 1409만7325주...",
               "https://www.seoulfn.com/news/articleView.html?idxno=645184"),
        source("TPG, 롯데렌탈에 2조원 쏟았다…남은 6.43% 어떻게 처리하나",
               "경영권 인수에 1조3105억원, 공개매수에 6940억원이 들었다. 지분율은 93.57%까지 올라갔다. | "
               "다만 빚을 진 쪽은 렉시콘코리아홀드코다.",
               "http://www.newskr.kr/news/articleView.html?idxno=108634"),
        source("[롯데렌탈 M&A] 2조 투입한 TPG, 상장폐지까지 남은 절차는",
               "글로벌 사모펀드(PEF) 운용사 텍사스퍼시픽그룹(TPG)이 롯데렌탈 공개매수를 마치고 지분율을 93.57%까지 끌어올렸다. | "
               "앞서 렉시콘코리아홀드코는 올해 8월 호텔롯데와 부산롯데호텔이 보유한 롯데렌탈 지분 61.17%를 인수하는 주식매매계약(SPA)을 체결했다.",
               "https://www.bloter.net/news/articleView.html?idxno=680658"),
    ]


class TenderResultTests(unittest.TestCase):
    def test_display_matches_source_roles_and_material_history(self):
        report = filing()
        sources = result_sources()
        bind_tender_results([report, *sources])
        label, facts = result_terms(report)
        self.assertIn("실제 매수 11,762,831주", label)
        self.assertIn("매수대금 약 6,940억 원", label)
        self.assertIn("매수 후 지분율 93.57%", label)
        self.assertNotIn("1조", label)
        for key, row in zip(("shares", "eok", "holding"), sources):
            self.assertEqual(report.metadata["tender_result_evidence"][key]["source"], row.url)
        headline = source("TPG, 공개매수로 롯데렌탈 지분 94% 확보⋯'상장폐지' 청신호", "",
                          "https://www.etoday.co.kr/news/view/2657754")
        rows = [classify_item(x, load_queries()) for x in (headline, report)]
        cluster = IssueCluster("tender", rows[0], rows)
        self.assertTrue(facts <= material_event_facts(cluster))
        self.assertTrue(facts <= _telegram_delivered_facts(cluster, facts))
        self.assertNotIn("status:completed", facts)
        self.assertNotIn("status:take-private", facts)
        text = "\n".join(_telegram_cluster_lines(cluster, 1, True))
        for value in (report.url, sources[0].url, sources[1].url, label):
            self.assertIn(value, text)
        with TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "history.json"
            key = history_event_id(cluster)
            entry = {"last_sent": "2026-11-27T08:10:00+09:00", "facts_schema_version": "4",
                     "facts": ["status:tender-offer", "stage:confirmed", "party:롯데렌탈"]}
            ledger.write_text(json.dumps({"version": 1, "events": {key: entry}}))
            delta = {}
            shown, states, _ = evaluate_event_history(rows, ledger, as_of=DAY, clusters=[cluster],
                                                       receipt_dir=Path(tmp) / "receipts", fact_deltas=delta)
            self.assertIn(key, shown)
            self.assertEqual(states[key], "updated")
            self.assertIn("status:tender-result-filed", delta[key])

    def test_tender_market_binds_target_and_never_assumes_issuer_country(self):
        def market(filing_item):
            row = classify_item(filing_item, load_queries())
            cluster = IssueCluster("test", row, [row])
            prepare_target_markets([cluster], DAY.date())
            return row.item.metadata["_publication_target_market"]
        report = filing()
        self.assertEqual(market(report)["country"], "")
        report = filing()
        bind_tender_results([report, *result_sources()])
        resolved = market(report)
        self.assertEqual(resolved["country"], "KR")
        self.assertEqual(resolved["evidence"][0]["target"], "롯데렌탈")
        self.assertIn("kind.krx.co.kr", resolved["evidence"][0]["source_url"])
        for target, country in [("제삼자", ""), ("레터박스드", "NZ")]:
            report = filing()
            report.metadata.update(dart_detail_status="ok", transaction_party_roles={"buyer": ["롯데렌탈"], "target": [target]})
            self.assertEqual(market(report)["country"], country)

    def test_result_form_only_does_not_establish_success(self):
        for form in ("공개매수신고서", "공개매수에관한의견표명서", "[기재정정]공개매수결과보고서"):
            old = filing(form)
            bind_tender_results([old, *result_sources()])
            self.assertNotIn("status:tender-result-filed", material_event_facts([classify_item(old, load_queries())]))
        bare = filing()
        self.assertEqual(result_terms(bare)[1], {"status:tender-result-filed", "filing:tender-result"})
        bare.metadata["non_mna_corporate_action"] = True
        bind_tender_results([bare, *result_sources()])
        self.assertNotIn("tender_result_evidence", bare.metadata)

    def test_competing_buyer_stale_or_unrelated_result_does_not_supply_figures(self):
        shares, amount, holding = result_sources()
        rival = source(shares.title, shares.raw_snippet.replace("렉시콘코리아홀드코", "한빛투자"), "https://example.org/rival")
        for others in ([shares, rival, holding, amount], [shares, amount, holding, filing(receipt="20261207000011")]):
            report = filing()
            bind_tender_results([report, *others])
            self.assertNotIn("tender_result_evidence", report.metadata)
        shares.published_at -= timedelta(days=5)
        holding.raw_snippet = holding.raw_snippet.replace("롯데렌탈 공개매수", "타기업 공개매수")
        report = filing()
        bind_tender_results([report, shares, holding, amount])
        self.assertNotIn("tender_result_evidence", report.metadata)

    def test_offered_quantities_future_purchases_and_price_of_another_deal(self):
        report = filing()
        shares, amount, holding = result_sources()
        amount.raw_snippet = amount.raw_snippet.replace("93.57%", "24.15%")
        bind_tender_results([report, shares, amount, holding])
        self.assertNotIn("eok", report.metadata["tender_result_evidence"])
        shares.raw_snippet = shares.raw_snippet.replace("전량 매수했다고 공시했다", "전량 매수할 예정이다")
        report = filing()
        bind_tender_results([report, shares, amount, holding])
        self.assertNotIn("shares", report.metadata["tender_result_evidence"])
        self.assertNotIn("status:tender-purchases-completed", result_terms(report)[1])

    def test_live_actual_rows_precede_reported_rounding(self):
        entries = [["실제 매수수량 (주)", "12,000"], ["실제 매수대금 (원)", "600,000,000"],
                   ["공개매수 후 지분율", "93.5%"], ["매수예정수량", "20,000주"], ["공개매수대금(최대)", "1,000,000,000원"]]
        table = "<table>" + "".join("<tr><td>" + "</td><td>".join(cells) + "</td></tr>" for cells in entries) + "</table>"
        report = filing()
        detail = extract_dart_transaction_detail(table, corp_name="롯데렌탈", report_name="공개매수결과보고서")
        report.metadata.update(detail)
        bind_tender_results([report, *result_sources()])
        proof = report.metadata["tender_result_evidence"]
        self.assertEqual(set(proof), {"shares", "won", "holding"})
        self.assertEqual(proof["won"], {"source": report.url, "value": "600000000", "row": entries[1]})
        self.assertNotIn("dart_tender_result_rows", extract_dart_transaction_detail(
            table, corp_name="롯데렌탈", report_name="공개매수신고서"))
        self.assertEqual(tender_result_rows([["매수예정수량", "120주"], ["응모수량", "100주"],
                                            ["실제매수수량(주)", "100"], ["실제매수수량(주)", "120"],
                                            ["공개매수 후 보유비율", "101%"], ["실제 매수대금", "300"], []]), {})
