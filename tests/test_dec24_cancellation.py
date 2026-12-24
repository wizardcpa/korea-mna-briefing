"""12/24 watch candidates: a renewed tender and two old transactions."""

import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from newsclipper.amounts import financing_or_valuation_role, iter_korean_won_amounts
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, material_event_facts
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, render_telegram, select_telegram_delivery_event_ids
from newsclipper.target_market import prepare_target_markets
from newsclipper.tender_refiling import bind_renewed_tenders, renewed_tender

CUTOFF = datetime.fromisoformat("2026-12-23T23:12:46+00:00")
KEY = "event:ownership-transfer:에스텍"


def previous():
    return {KEY: {
        "last_sent": "2026-12-16T08:16:21+09:00", "facts_schema_version": 4,
        "facts": ["filing:tender-offer-report", "filing:tender-result", "party:에스텍",
                  "status:tender-offer", "status:tender-result-filed"],
        "observed_family_keys": ["dart:receipt:00306719:20261215000044",
                                 "dart:family:00306719:공개매수결과보고서"],
    }}


def forms():
    pair = []
    for n, form in enumerate(("공개매수신고서", "공개매수설명서"), 1):
        receipt = f"2026122400000{n}"
        pair.append(NewsItem(
            "에스텍 - " + form, "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt, "OpenDART",
            datetime.fromisoformat("2026-12-24T23:59:59+09:00"), form, "dart",
            {"corp_code": "00306719", "receipt_no": receipt, "dart_report_family": form,
             "dart_is_correction": False, "stock_code": "069510", "transaction_type": "take-private",
             "transaction_parties": ["에스텍"], "transaction_party_roles": {"target": ["에스텍"]},
             "non_mna_corporate_action": True, "dart_detail_status": "ok", "companies": ["에스텍"],
             "transaction_material_fields": {"ownership_relationship": "대상회사의 계열회사",
                                             "target": "에스텍", "share_count": "2,500"},
             "dart_event_family_keys": [f"dart:receipt:00306719:{receipt}", f"dart:family:00306719:{form}"]},
        ))
    return pair


class WatchEvidenceTests(unittest.TestCase):
    def test_after_result_new_affiliate_tender_is_one_visible_update(self):
        filings, ledger = forms(), previous()
        bind_renewed_tenders(filings, ledger, CUTOFF)
        rows = [classify_item(item, load_queries()) for item in filings]
        clusters = run_daily_preflight(rows).clusters
        prepare_target_markets(clusters, filings[0].published_at.date())
        selected = filter_telegram_delivery_clusters(clusters)
        self.assertEqual(len(selected), 1)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            path.write_text(json.dumps({"version": 1, "events": ledger}))
            delta = {}
            ids, statuses, facts = evaluate_event_history(
                rows, path, clusters=selected, as_of=CUTOFF, fact_deltas=delta, receipt_dir=Path(tmp) / "receipts")
        self.assertEqual(statuses, {KEY: "updated"})
        self.assertIn("status:tender-offer", delta[KEY])
        gate = run_pre_send_quality_gate(selected, selected_event_ids=ids, event_facts=facts, as_of=CUTOFF)
        final = select_telegram_delivery_event_ids(
            selected, display_event_ids=gate.public_event_ids, event_statuses=statuses, event_fact_deltas=delta)
        self.assertEqual(final, [KEY])
        text = render_telegram(Briefing(CUTOFF, rows, [], delivery_clusters=selected, display_event_ids=final,
                                        event_statuses=statuses, event_facts=facts, event_fact_deltas=delta))
        for filing in filings:
            self.assertEqual(text.count(filing.url), 1)
        self.assertNotRegex(text, "매수 완료|매수 성공|2,500원|2,500주")
        for item in filings:
            item.metadata = json.loads(json.dumps(item.metadata))
        self.assertFalse(renewed_tender(rows))
        ledger[KEY]["observed_family_keys"].append("dart:receipt:00306719:20261224000001")
        bind_renewed_tenders(filings, ledger, CUTOFF + timedelta(days=1))
        self.assertFalse(renewed_tender(rows))

    def test_buyback_correction_wrong_issuer_and_incomplete_proof_stay_excluded(self):
        for change in ({"transaction_party_roles": {"buyer": ["에스텍"], "target": ["에스텍"]}},
                       {"dart_is_correction": True}, {"corp_code": "12345678"},
                       {"transaction_material_fields": {"ownership_relationship": "본인", "target": "에스텍"}},
                       {"dart_detail_status": "error"}, {"receipt_no": "20261224000009"}):
            with self.subTest(change=change):
                pair = forms()
                pair[0].metadata.update(change)
                bind_renewed_tenders(pair, previous(), CUTOFF)
                rows = [classify_item(item, load_queries()) for item in pair]
                self.assertFalse(renewed_tender(rows))
        for items, ledger, day in ((forms()[:1], previous(), CUTOFF), (forms(), {}, CUTOFF),
                                   (forms(), previous(), CUTOFF - timedelta(days=1))):
            bind_renewed_tenders(items, ledger, day)
            self.assertFalse(renewed_tender([classify_item(item, load_queries()) for item in items]))

    def test_market_turnover_and_dry_powder_are_not_transaction_prices(self):
        quote = "이날 305,221주가 거래됐으며 거래대금은 10억 600만원이었다."
        item = NewsItem("디에스케이 3150원, 823억원 경영권 양수도 계약 해제 공시", "https://example.org/a", "news",
                        CUTOFF, "지난달 30일 최대주주 변경을 수반하는 주식 양수도 계약이 해제됐다고 공시했다. " + quote)
        facts = material_event_facts([classify_item(item, load_queries())])
        self.assertEqual({v for v in facts if v.startswith("price:")}, {"price:823억원"})
        self.assertIn("status:failed", facts)
        for text, role in ((quote, "market_turnover"), ("4000억 실탄 고도, 내년 1분기 엘리시아 인수", "acquisition_budget"),
                           ("주식 양수도 거래대금은 823억원이다.", "")):
            value = next(iter_korean_won_amounts(text))
            self.assertEqual(financing_or_valuation_role(text, value.start, value.end), role)
