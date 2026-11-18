"""Actual Nov 18 sources, with previous delivered cards and their ledger owners."""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import scoped_asset_transaction_evidence, subsidiary_sale_rumor_evidence
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.renderers import _telegram_cluster_lines, _telegram_delivered_facts

NOW = datetime.fromisoformat("2026-11-18T08:11:49+09:00")
BANK = "event:report:subsidiary-sale-rumor:인도네시아:kb뱅크"
FREIGHT = "event:asset-sale:와이엘피:화물중개사업:e&fpe"


class Nov18BankAndFreightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads((Path(__file__).parent / "fixtures/nov18_bank_and_freight.json").read_text("utf-8"))
        cls.config = load_queries()
        raw = []
        for row in deepcopy(cls.fixture["items"]):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        cls.items = [classify_item(r, cls.config) for r in canonical]

    def actual(self, url_fragment):
        return deepcopy(next(row for row in self.items if url_fragment in row.item.url))

    def generated(self, title, body):
        return classify_item(NewsItem(title, "https://synthetic.example/" + hashlib.sha256(title.encode()).hexdigest(),
                                      "synthetic", NOW, body, "news_search"), self.config)

    def history(self, root, days):
        events = {}
        for day in self.fixture["actual_history"]:
            if day["day"] not in days:
                continue
            events.update(day["ledger"])
            # Retain only the relevant original cards, signing that reduced
            # test payload under its own digest. Do not reuse the production digest.
            text = "\n\n".join(day["receipt_cards"])
            receipt = {"sent_at": day["sent_at"], "channel": "telegram", "status": "delivered",
                       "delivery": {"messages": [{"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}]}}
            dest = root / "receipts" / ("2026-11-" + day["day"]) / (day["run"] + ".json")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps(receipt, ensure_ascii=False), "utf-8")
        ledger = root / "ledger.json"
        ledger.write_text(json.dumps({"version": 1, "events": events}, ensure_ascii=False), "utf-8")
        return ledger, root / "receipts"

    def test_two_bank_accounts_render_one_response_preserving_new_regulator_statement(self):
        bank, regulator = self.actual("206147"), self.actual("109801")
        for order in ([bank, regulator], [regulator, bank]):
            clusters = cluster_items(order)
            self.assertEqual([history_event_id(c) for c in clusters], [BANK])
            facts = material_event_facts(clusters[0])
            self.assertEqual(facts, {"status:denied", "status:regulator-no-filing"})
            self.assertEqual(_telegram_delivered_facts(clusters[0], facts), facts)
            shown = "\n".join(_telegram_cluster_lines(clusters[0], 1, True, material_fact_delta=facts))
            self.assertIn("계획 없어", shown)
            self.assertIn("공식 보고 없어", shown)
            if "공식 보고 없어" not in shown.splitlines()[0]:
                self.assertIn("- 현지 당국 입장: ", shown)

    def test_legacy_card_is_sufficient_for_denial_only_then_preserves_new_statement(self):
        bank, regulator, freight = self.actual("206147"), self.actual("109801"), self.actual("202611170817519460109055")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger, receipts = self.history(root, ["12"])
            check = lambda rows, date: evaluate_event_history(rows, ledger, as_of=date, receipt_dir=receipts)
            self.assertEqual(check([bank], NOW)[:2], ([], {BANK: "unchanged"}))
            self.assertEqual(check([bank, regulator], NOW)[:2], ([BANK], {BANK: "updated"}))
            ledger, receipts = self.history(root, ["12", "18"])
            before = ledger.read_bytes()
            self.assertEqual(check([bank, regulator, freight], NOW + timedelta(days=1))[:2],
                             ([], {BANK: "unchanged", FREIGHT: "unchanged"}))
            self.assertEqual(ledger.read_bytes(), before)

    def test_rumor_does_not_bind_another_asset_bank_or_new_signed_deal(self):
        row = self.actual("109801")
        self.assertFalse(subsidiary_sale_rumor_evidence(row.item.title.replace("KB국민銀", "다른은행"), row.item.raw_snippet))
        self.assertFalse(subsidiary_sale_rumor_evidence("KB뱅크 인니 채권 매각설에 계획 없어", row.item.raw_snippet))
        for title, snippet in [
            ("국민은행, 인니 새봄뱅크 매각설 부인", "국민은행이 보유한 인도네시아 현지 은행 매각 계획이 없다고 밝혔다."),
            ("새봄금융, 인도네시아 KB뱅크 인수 계약 체결", "새봄금융이 KB뱅크 경영권 인수 계약을 체결했다."),
        ]:
            self.assertEqual(len(cluster_items([row, self.generated(title, snippet)])), 2)

    def test_freight_unit_uses_current_subsidiary_as_legal_seller_and_keeps_parent_separate(self):
        freight = self.actual("202611170817519460109055")
        cluster, = cluster_items([freight])
        self.assertEqual(history_event_id(cluster), FREIGHT)
        self.assertIn("매도자 티맵모빌리티 자회사 와이엘피", "\n".join(_telegram_cluster_lines(cluster, 1, True)))
        self.assertEqual(freight.item.metadata["transaction_party_roles"],
                         {"buyer": ["E&F PE"], "seller": ["와이엘피"], "target": ["화물중개사업"]})
        for title, body in [
            ("골드만삭스, 티맵모빌리티 인수 추진", "골드만삭스가 티맵모빌리티 지분 인수를 추진한다."),
            ("E&F PE, 와이엘피 경영권 인수 계약", "E&F PE가 와이엘피 지분 100% 전량을 인수했다."),
            ("E&F PE, 티맵모빌리티 배차사업 인수 추진", freight.item.raw_snippet.replace("화물중개사업", "배차사업")),
        ]:
            self.assertEqual(len(cluster_items([freight, self.generated(title, body)])), 2)
        for snippet in [freight.item.raw_snippet.replace("티맵모빌리티 자회사", "다른그룹 자회사"),
                        freight.item.raw_snippet.replace("화물중개사업 인수", "택배사업 인수"),
                        freight.item.raw_snippet.replace("국내 사모펀드", "지난해 국내 사모펀드"),
                        freight.item.raw_snippet.replace("E&F PE)가", "다른PE)가")]:
            self.assertFalse(scoped_asset_transaction_evidence(freight.item.title, snippet))
