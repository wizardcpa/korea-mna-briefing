"""12/4: compare verified milestones across changed headlines and filing IDs."""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _reported_merger_completion, _reported_purchase_progress, _stable_material_value_digest,
    evaluate_event_history, event_url_hash, history_event_id, material_event_facts,
)
from newsclipper.models import NewsItem
from newsclipper.issues import IssueCluster
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_title_facts, delivery_cluster_title
from newsclipper.share_exchange import bind_share_exchange_updates


DAY = datetime.fromisoformat("2026-12-04T08:12:00+09:00")
SENT = (DAY - timedelta(days=2)).isoformat()
REPORT = "주요사항보고서(주식교환ㆍ이전결정)"


def news(title, snippet=""):
    return NewsItem(title, "https://example.org/story", "example", DAY, snippet, "naver_news")


def filing(issuer, code, receipt, signed=True):
    change = {"item": "계약서(계획서)", "before": "날인 전 계약서", "after": "날인 후 계약서"}
    return NewsItem(issuer + " - [첨부정정]" + REPORT,
                    "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt, "dart", DAY, REPORT, "dart",
                    {"corp_code": code, "receipt_no": receipt, "dart_is_correction": True,
                     "dart_correction_changes": [change] if signed else []})


class December4HistoryTest(unittest.TestCase):
    def setUp(self):
        self.queries = load_queries()

    def test_printed_short_name_signing_credits_only_the_same_buyer_on_the_same_target(self):
        title = "유진증권, 다올증권 인수 계약···3002억원 규모"
        signing = classify_item(news(title), self.queries)
        self.assertTrue({"party:유진투자증권", "status:contract", "price:3002억원"}
                        <= _telegram_title_facts(signing, title))
        self.assertNotIn("status:contract", _telegram_title_facts(signing, "유진증권, 다올증권 인수 계약 검토"))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            receipt_dir = root / "receipts"
            path = receipt_dir / SENT[:10] / "receipt.json"
            path.parent.mkdir(parents=True)
            url = "https://prior.example/contract"
            key = "event:ownership-transfer:다올투자증권"
            old = {"last_sent": SENT, "last_seen": SENT, "facts": ["price:3002억원", "status:contract", "stage:confirmed"],
                   "observed_url_hashes": [event_url_hash(url)]}
            ledger = root / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": {key: old}}), encoding="utf-8")

            def receipt(headline):
                text = f'1. <b>{headline}</b>\n<a href="{url}">원문 열기 ↗</a>'
                message = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
                record = {"status": "delivered", "channel": "telegram", "sent_at": SENT, "delivery": {"messages": [message]}}
                path.write_text(json.dumps(record), encoding="utf-8")

            def displayed(headline):
                row = classify_item(news(headline), self.queries)
                cluster = IssueCluster("ownership-transfer:다올투자증권", row, [row])
                return evaluate_event_history([row], ledger, as_of=DAY, receipt_dir=receipt_dir, clusters=[cluster])[0]

            repeat = "유진투자증권, 다올 인수 추진"
            receipt(title)
            self.assertEqual(displayed(repeat), [])
            for update in ("한국투자증권, 다올 인수 추진", "유진투자증권, 다올투자증권 인수 재추진",
                           "유진투자증권, 다올투자증권 인수 가격 3500억원으로 인상", "유진투자증권, 다올투자증권 인수 완료"):
                with self.subTest(update=update):
                    self.assertTrue(displayed(update))
            receipt("유진증권, 다른증권 인수 계약···3002억원 규모")
            self.assertEqual(displayed(repeat), [key])

    def schedule(self, month="이달", ending="착수할 예정이다.", same_publisher=False):
        rows = []
        for n in (1, 2):
            article = news(f"홈플러스 매각 {month} 현장 실사",
                           f"매각 주관사인 삼일회계법인은 {month} 중 홈플러스의 사업을 확인하는 현장 실사에 {ending}")
            article.source = f"paper{1 if same_publisher else n}.example"
            article.url = f"https://{article.source}/{n}"
            rows.append(classify_item(article, self.queries))
        return IssueCluster("ownership-transfer:홈플러스", rows[0], rows)

    def test_month_requires_two_reports_of_a_plan_and_is_not_commencement(self):
        cluster = self.schedule()
        fact = "condition:diligence-month:2026-12"
        self.assertIn(fact, material_event_facts(cluster))
        self.assertNotIn("status:due-diligence", material_event_facts(cluster))
        self.assertIn("2026년 12월 현장 실사 예정", delivery_cluster_title(cluster))
        for weak in [self.schedule(ending="착수할 전망이다."), self.schedule(same_publisher=True)]:
            self.assertNotIn(fact, material_event_facts(weak))
        conflicting = self.schedule()
        conflicting.items[1] = self.schedule("내달").items[1]
        self.assertNotIn(fact, material_event_facts(conflicting))
        pending = classify_item(news("홈플러스 매각 현장 실사 착수 예정"), self.queries)
        self.assertNotIn("status:due-diligence", material_event_facts([pending]))

    def test_verified_old_relative_month_blocks_only_the_same_schedule(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            receipt_dir = root / "receipts"
            path = receipt_dir / SENT[:10] / "receipt.json"
            path.parent.mkdir(parents=True)
            url = "https://prior.example/old"
            text = f'1. <b>홈플러스, 이달 중 매각 실사...본계약은 미지수</b>\n<a href="{url}">원문 열기 ↗</a>'
            message = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
            receipt = {"status": "delivered", "channel": "telegram", "sent_at": SENT, "delivery": {"messages": [message]}}
            path.write_text(json.dumps(receipt), encoding="utf-8")
            ledger = root / "events.json"
            old = {"last_sent": SENT, "last_seen": SENT, "facts": ["stage:ongoing"], "observed_url_hashes": [event_url_hash(url)]}
            key = "event:ownership-transfer:홈플러스"
            ledger.write_text(json.dumps({"version": 1, "events": {key: old}}), encoding="utf-8")

            def check(cluster):
                return evaluate_event_history(cluster.items, ledger, as_of=DAY, receipt_dir=receipt_dir, clusters=[cluster])

            self.assertEqual(check(self.schedule())[0], [])
            changed, _, facts = check(self.schedule("내달"))
            self.assertEqual(changed, [key])
            self.assertIn("condition:diligence-month:2027-01", facts[key])
            row = classify_item(news("홈플러스 매각 현장 실사에 착수했다"), self.queries)
            started, _, facts = check(IssueCluster("ownership-transfer:홈플러스", row, [row]))
            self.assertEqual(started, [key])
            self.assertIn("status:due-diligence", facts[key])
            message["sha256"] = "invalid"
            path.write_text(json.dumps(receipt), encoding="utf-8")
            self.assertEqual(check(self.schedule())[0], [key])

    def test_signed_exchange_requires_both_counterparties_and_the_news_report(self):
        story = news("공개매수 이어 주식교환 속도…SK, SK에코플랜트 완전자회사 편입 막바지",
                     "주식교환계약 최종 날인…공개매수로 의결권 지분 98.2% 확보")
        parent = filing("SK", "00181712", "20261203000081")
        target = filing("에스케이에코플랜트", "00131799", "20261203000113")
        admin = filing("에스케이에코플랜트", "00131799", "20261203000182", signed=False)
        bind_share_exchange_updates([story, parent, admin])
        self.assertNotIn("_exchange_update", story.metadata)
        bind_share_exchange_updates([story, parent, target, admin])
        self.assertNotIn("_exchange_update", admin.metadata)
        rows = [classify_item(row, self.queries) for row in (story, parent, target)]
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual(history_event_id(cluster), "event:exchange:signed:00181712|00131799")
        self.assertEqual(material_event_facts(cluster), {"status:exchange-signed"})
        self.assertIn("주식교환 계약서 날인", delivery_cluster_title(cluster))
        self.assertTrue(story.metadata["_exchange_update"]["internal"])
        story.title += "…편입 완료"
        bind_share_exchange_updates([story, parent, target])
        self.assertNotIn("_exchange_update", story.metadata)

    def test_completed_merger_requires_unique_named_decision_and_same_issuer_and_date(self):
        key = "event:deal:바이오인프라|유앤인프라|merger"
        digest = _stable_material_value_digest("2026-11-17", field_label="effective-date")
        common = {"last_sent": SENT, "last_seen": SENT, "observed_facts": ["deal-field:effective-date:" + digest]}
        decision = dict(common, facts=["party:바이오인프라", "filing:merger-decision"],
                        observed_family_keys=["dart:family:01110058:주요사항보고서회사합병결정"])
        completion = dict(common, facts=["party:바이오인프라", "filing:deal-completion", "status:completed"],
                          observed_family_keys=["dart:family:01110058:합병등종료보고서합병"])
        ledger = {key: decision, "event:article:old": completion}
        row = classify_item(news("바이오인프라, 유앤인프라 합병 완료", "11월 17일을 합병기일로 본사에 통합했다."), self.queries)
        self.assertTrue(_reported_merger_completion(key, [row], ledger, DAY))
        row.item.raw_snippet = "11월 18일을 합병기일로 통합했다."
        self.assertFalse(_reported_merger_completion(key, [row], ledger, DAY))
        row.item.raw_snippet = "11월 17일을 합병기일로 통합했다."
        ledger["event:deal:다른기업|바이오인프라|merger"] = decision
        self.assertFalse(_reported_merger_completion(key, [row], ledger, DAY))
        completion["observed_family_keys"] = ["dart:family:02220058:합병등종료보고서합병"]
        self.assertFalse(_reported_merger_completion(key, [row], {key: decision, "event:article:old": completion}, DAY))

    def test_stock_recap_does_not_hide_a_changed_stake_or_closing(self):
        ledger = {"event:deal:브랜드501|에이피알|acquisition": {
            "last_sent": SENT, "last_seen": SENT, "facts": ["status:contract"], "observed_facts": ["stake-ratio:87.3"],
        }}
        row = classify_item(news("에이피알 31만5500원으로 하락…브랜드501 인수 절차 진행",
                                 "증자가 완료되면 에이피알이 확보하는 지분은 87.3%다."), self.queries)
        self.assertTrue(_reported_purchase_progress([row], ledger, DAY))
        row.item.title += "…인수 완료"
        self.assertFalse(_reported_purchase_progress([row], ledger, DAY))
        row.item.title = row.item.title.removesuffix("…인수 완료")
        row.item.raw_snippet = row.item.raw_snippet.replace("87.3", "90")
        self.assertFalse(_reported_purchase_progress([row], ledger, DAY))

    def test_priced_purchase_signing_survives_rendering_and_old_verified_receipts(self):
        title = "에이피알, 약 3900억원에 닥터멜락신 인수 계약…글로벌 뷰티 사업 확대"
        signing = classify_item(news(title), self.queries)
        self.assertIn("status:contract", _telegram_title_facts(signing, title))
        pending = title.replace("인수 계약", "인수 계약 검토")
        self.assertNotIn("status:contract", _telegram_title_facts(signing, pending))
        recap = classify_item(news("에이피알 31만5500원으로 하락…브랜드501 인수 절차 진행",
                                   "증자가 완료되면 에이피알이 확보하는 지분은 87.3%다."), self.queries)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "receipts" / SENT[:10] / "receipt.json"
            path.parent.mkdir(parents=True)
            url = "https://prior.example/signing"
            old = {
                "last_sent": SENT, "last_seen": SENT, "observed_url_hashes": [event_url_hash(url)],
                "facts": ["filing:share-acquisition", "price:3900억원", "stake-ratio:87.3"],
                "observed_facts": ["status:contract", "stake-ratio:87.3"],
            }
            ledger = root / "events.json"
            events = {"event:deal:브랜드501|에이피알|acquisition": old}
            ledger.write_text(json.dumps({"version": 1, "events": events}), encoding="utf-8")
            line = "- 브랜드501 지분 87.3% 취득 예정 · 구주 약 3,200억 원 / 신주 700억 원"
            cases = [
                (title, line, True, False),
                (pending, line, True, True),
                (title.replace("3900", "4100"), line, True, True),
                (title.replace("에이피알", "다른매수자"), line, True, True),
                (title, line.replace("브랜드501", "다른법인"), True, True),
                (title, line.replace("87.3", "90"), True, True),
                (title, "", True, True),
                (title, line, False, True),
            ]
            for headline, terms, valid, keep in cases:
                with self.subTest(headline=headline, terms=terms, valid=valid):
                    text = f'1. <b>{headline}</b>\n{terms}\n<a href="{url}">원문 열기 ↗</a>'
                    digest = hashlib.sha256(text.encode()).hexdigest() if valid else "invalid"
                    receipt = {"status": "delivered", "channel": "telegram", "sent_at": SENT,
                               "delivery": {"messages": [{"text": text, "sha256": digest}]}}
                    path.write_text(json.dumps(receipt), encoding="utf-8")
                    shown, _, _ = evaluate_event_history([recap], ledger, as_of=DAY, receipt_dir=root / "receipts")
                    self.assertEqual(bool(shown), keep)

    def test_same_bank_pair_review_uses_verified_earlier_headline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            receipts = root / "receipts"
            path = receipts / SENT[:10] / "receipt.json"
            path.parent.mkdir(parents=True)
            url = "https://prior.example/report"
            text = f'1. <b>BNK 부산·경남은행 합병 논의 재점화…울산 소외 우려</b>\n<a href="{url}">원문 열기 ↗</a>'
            message = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
            receipt = {"status": "delivered", "channel": "telegram", "sent_at": SENT, "delivery": {"messages": [message]}}
            path.write_text(json.dumps(receipt), encoding="utf-8")
            ledger = root / "events.json"
            old = {"last_sent": SENT, "last_seen": SENT, "facts": ["status:observed"], "observed_url_hashes": [event_url_hash(url)]}
            ledger.write_text(json.dumps({"version": 1, "events": {"event:article:old": old}}), encoding="utf-8")
            for pair, expected in [("부산·경남은행", False), ("부산·광주은행", True)]:
                row = classify_item(news(f"BNK금융, {pair} 통합 검토"), self.queries)
                shown, _, _ = evaluate_event_history([row], ledger, as_of=DAY, receipt_dir=receipts)
                self.assertEqual(bool(shown), expected)
