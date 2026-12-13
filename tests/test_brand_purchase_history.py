"""Compare a brand-led purchase to a verified prior operator signing."""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _operator_purchase_evidence, evaluate_event_history, event_url_hash
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem


class BrandPurchaseHistoryTest(unittest.TestCase):
    day = datetime.fromisoformat("2026-11-30T08:12:00+09:00")
    brand_event = "event:ownership-transfer:닥터멜락신"
    legal_event = "event:deal:브랜드501|에이피알|acquisition"
    contract = "에이피알, 약 3900억원에 닥터멜락신 인수 계약…글로벌 뷰티 사업 확대"
    repeat = "에이피알, ‘닥터멜락신’ 운영사 3900억원에 인수"
    snippet = "거래가 완료되면 에이피알은 브랜드501의 최대주주로 올라서 경영권을 확보하게 된다."

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = Path(temporary.name) / "events.json"
        self.receipts = Path(temporary.name) / "receipts"

    def prior(self, title, event_id, facts):
        sent = (self.day - timedelta(days=3)).isoformat()
        url = "https://old.example/story"
        text = f'1. <b>{title}</b>\n<a href="{url}">원문 열기 ↗</a>'
        msg = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
        receipt = {"status": "delivered", "channel": "telegram", "sent_at": sent, "delivery": {"messages": [msg]}}
        file = self.receipts / sent[:10] / "receipt.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(receipt), encoding="utf-8")
        legacy = {"last_sent": sent, "last_seen": sent, "facts": facts, "observed_url_hashes": [event_url_hash(url)]}
        self.ledger.write_text(json.dumps({"version": 1, "events": {event_id: legacy}}), encoding="utf-8")

    def row(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://new.example/story", "new.example",
                                      self.day, snippet, "naver_news"), load_queries())

    def visible(self, title, snippet=""):
        return evaluate_event_history([self.row(title, snippet)], self.ledger,
                                      as_of=self.day, receipt_dir=self.receipts)[0]

    def test_buyer_already_named_in_review(self):
        self.prior("'K-뷰티 대장주' 에이피알, 더마 브랜드 '닥터멜락신' 인수 검토",
                   self.brand_event, ["stage:ongoing"])
        self.assertFalse(self.visible("에이피알, '닥터멜락신' 인수 검토…메디큐브와 차별화는 과제"))
        self.assertTrue(self.visible("아모레퍼시픽, '닥터멜락신' 인수 검토"))
        self.assertTrue(self.visible(self.contract))

    def test_verified_operator_signing_does_not_hide_closing_or_changed_terms(self):
        self.prior(self.contract, self.legal_event, ["price:3900억원", "status:observed"])
        # Pin the six-article cluster's archived ID so the closing and
        # conflict controls exercise comparison under that *same* ID.
        with patch("newsclipper.event_history.history_event_id", return_value=self.brand_event):
            self.assertFalse(self.visible(self.repeat, self.snippet))
            self.assertFalse(self.visible(self.repeat, "닥터멜락신 운영사인 브랜드501의 지분을 취득한다."))
            self.assertTrue(self.visible(self.repeat + " 완료", "에이피알은 브랜드501의 최대주주가 됐다. 인수를 완료했다."))
            self.assertTrue(self.visible(self.repeat.replace("3900", "4200"), self.snippet))
            self.assertTrue(self.visible(self.repeat, self.snippet.replace("브랜드501", "코스메카")))
            self.assertTrue(self.visible(self.repeat, "운영 법인 미확인"))
            self.assertTrue(self.visible(self.repeat.replace("운영사", "상표권"), self.snippet))

    def test_single_article_without_a_deal_id_requires_all_four_anchors(self):
        self.prior(self.contract, self.legal_event, ["price:3900억원", "status:observed"])
        shown, statuses, _ = evaluate_event_history(
            [self.row(self.repeat, self.snippet)], self.ledger, as_of=self.day, receipt_dir=self.receipts,
        )
        self.assertEqual(shown, [])
        self.assertTrue(next(iter(statuses)).startswith("event:article:"))
        self.assertEqual(list(statuses.values()), ["unchanged"])
        self.assertFalse(self.visible(self.repeat, "닥터멜락신 운영사인 브랜드501의 지분을 취득한다."))
        for title, snippet in [
            (self.repeat, ""),
            (self.repeat, self.snippet.replace("브랜드501", "코스메카")),
            (self.repeat.replace("에이피알", "아모레퍼시픽"), self.snippet.replace("에이피알", "아모레퍼시픽")),
            (self.repeat.replace("닥터멜락신", "메디큐브"), self.snippet),
            (self.repeat.replace("3900", "4100"), self.snippet),
            (self.repeat, self.snippet + " 닥터멜락신 운영사인 코스메카의 지분도 취득한다."),
            (self.repeat, "운영사 변경 이후 " + self.snippet),
        ]:
            with self.subTest(title=title, snippet=snippet):
                self.assertTrue(self.visible(title, snippet))

    def test_operator_may_be_named_in_headline_but_conflicts_are_not_assumed(self):
        title = "에이피알, 닥터멜락신 운영사 브랜드501 3900억원에 인수"
        self.assertEqual(_operator_purchase_evidence(self.brand_event, [self.row(title)]),
                         ("에이피알", "닥터멜락신", "브랜드501", "price:3900억원"))
        conflict = self.row(self.repeat, "닥터멜락신 운영사인 코스메카의 지분을 취득한다.")
        self.assertIsNone(_operator_purchase_evidence(self.brand_event, [self.row(title), conflict]))

    def test_brand_price_headline_with_contract_in_sent_status_line(self):
        # The other 11/27 headline naming the contract belonged to a
        # different URL. Only this shorter one owned the legal deal ID.
        prior = "에이피알, 스킨케어 브랜드 '닥터멜락신' 3900억에 인수"
        rows = [
            self.row(self.repeat, self.snippet),
            self.row("에이피알, 닥터멜락신 운영사 3900억원에 인수…K뷰티 영토 확장"),
            self.row("에이피알, 3900억원에 닥터멜락신 인수…글로벌 뷰티 사업 확대",
                     "에이피알은 닥터멜락신 운영사인 브랜드501의 지분 87.3%를 약 3900억원에 인수하는 계약을 체결했다."),
            self.row("[뷰티브리핑] 에이피알, '닥터멜락신' 인수 외"),
            self.row("에이피알, 닥터멜락신 인수…브랜드 M&A 이어져"),
            self.row("'브랜드501 매각 조력자' 클로저나인티, 에이피알과 인연 눈길"),
        ]
        for index, row in enumerate(rows):
            row.item.url += str(index)
        cluster = IssueCluster(self.brand_event, rows[0], rows)
        facts = ["price:3900억원", "stage:confirmed", "status:contract"]
        with patch("newsclipper.event_history.history_event_id", return_value=self.brand_event):
            for title, sent, expected in [
                (prior, facts, False),
                (prior, facts[:-1], True),
                (prior + " 검토", facts, True),
                (prior.replace("닥터멜락신", "메디큐브"), facts, True),
            ]:
                with self.subTest(title=title, sent=sent):
                    self.prior(title, self.legal_event, sent)
                    # The 11/23 review was filed under the brand itself.
                    ledger = json.loads(self.ledger.read_text())
                    earlier = (self.day - timedelta(days=7)).isoformat()
                    ledger["events"][self.brand_event] = {
                        "last_seen": earlier, "last_sent": earlier,
                        "facts": ["party:에이피알", "status:observed"],
                    }
                    self.ledger.write_text(json.dumps(ledger))
                    shown, _, _ = evaluate_event_history(
                        rows, self.ledger, clusters=[cluster], as_of=self.day, receipt_dir=self.receipts,
                    )
                    self.assertEqual(bool(shown), expected)
            self.prior(prior, self.legal_event, facts)
            self.assertTrue(self.visible(self.repeat + " 완료", "에이피알은 브랜드501의 최대주주가 됐다. 인수를 완료했다."))
            self.assertTrue(self.visible(self.repeat.replace("3900", "4100"), self.snippet))

    def test_other_brand_of_same_company_or_unsigned_report_cannot_supply_contract(self):
        for title in [self.contract.replace("닥터멜락신", "메디큐브"), self.contract.replace("계약", "검토")]:
            with self.subTest(title=title), patch("newsclipper.event_history.history_event_id", return_value=self.brand_event):
                self.prior(title, self.legal_event, ["price:3900억원"])
                self.assertTrue(self.visible(self.repeat, self.snippet))
