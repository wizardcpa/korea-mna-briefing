from copy import deepcopy
from datetime import datetime
from itertools import permutations
import hashlib
import json
from pathlib import Path
import unittest
import tempfile

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.issues import cluster_items, transaction_scope_conflict
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate


class FilingFollowupEvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.saved = json.loads((Path(__file__).parent / "fixtures/sep18_filing_followup_raw.json").read_text(encoding="utf-8"))["items"]

    def items(self):
        rows = deepcopy(self.saved)
        for row in rows:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
        return [classify_item(NewsItem(**row), self.queries) for row in rows]

    def test_actual_targetless_disposal_cannot_attach_from_one_shared_company(self):
        items = self.items()
        self.assertEqual(len(items), 2)
        self.assertEqual(len(cluster_items(items)), 2)
        preflight = run_daily_preflight(items)
        self.assertEqual(len(preflight.clusters), 2)
        self.assertEqual({item.item.url for cluster in preflight.clusters for item in cluster.items}, {item.item.url for item in items})
        event_ids = [history_event_id(cluster) for cluster in preflight.clusters]
        quality = run_pre_send_quality_gate(preflight.clusters, selected_event_ids=event_ids,
                                           as_of=datetime.fromisoformat("2026-09-18T08:10:00+09:00"))
        self.assertEqual(set(event_ids), set(quality.public_event_ids) | set(quality.quarantined_event_ids))

    def test_explicit_same_target_buyer_and_seller_keep_confirmed_attachment(self):
        items = self.items()
        seller, target = items
        seller.item.metadata.update(
            transaction_type="control-transfer",
            transaction_parties=["테라사이언스", "다보링크", "엠피에스인베스트"],
            transaction_party_roles={"target": ["다보링크"], "buyer": ["엠피에스인베스트"], "seller": ["테라사이언스"]},
            transaction_material_fields={"target": "다보링크", "contract_date": "2024-12-23"},
        )
        target.item.metadata["transaction_material_fields"] = {"target": "다보링크", "contract_date": "2024-12-23"}
        self.assertFalse(transaction_scope_conflict(*items))
        self.assertEqual(len(run_daily_preflight(items).clusters), 1)

    def test_matching_amount_or_correction_schedule_cannot_replace_missing_target(self):
        for schedule in ("2,432,403,995", "정정 전: 2024-12-23 1,000,000원 / 정정 후: 2026-10-22 2,432,403,995원"):
            items = self.items()
            for item in items:
                item.item.metadata["transaction_value"] = schedule
                item.item.metadata["transaction_material_fields"]["transaction_amount"] = schedule
                item.item.metadata["transaction_material_fields"]["contract_date"] = "2026-09-17"
            before = deepcopy([item.item.metadata for item in items])
            self.assertEqual(len(run_daily_preflight(items).clusters), 2)
            self.assertEqual(before, [item.item.metadata for item in items])

    def test_schema_field_name_is_not_a_second_shared_party(self):
        items = self.items()
        for item in items:
            item.item.metadata["transaction_parties"].append("양수도주식수")
        self.assertEqual(len(run_daily_preflight(items).clusters), 2)

    def test_shared_buyer_and_seller_do_not_resolve_an_unnamed_or_different_target(self):
        for target in (None, "한빛기술"):
            with self.subTest(target=target):
                items = self.items()
                seller = items[0]
                seller.item.metadata["transaction_parties"].append("엠피에스인베스트")
                seller.item.metadata["transaction_party_roles"] = {
                    "buyer": ["엠피에스인베스트"], "seller": ["테라사이언스"],
                }
                if target:
                    seller.item.metadata["transaction_party_roles"]["target"] = [target]
                self.assertTrue(transaction_scope_conflict(*items))
                self.assertEqual(len(run_daily_preflight(items).clusters), 2)

    def test_unnamed_same_issuer_filing_does_not_obstruct_confirmed_attachment(self):
        unknown, target = self.items()
        confirmed = deepcopy(unknown)
        confirmed.item.url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260917000999"
        confirmed.item.metadata.update(
            receipt_no="20260917000999",
            transaction_parties=["테라사이언스", "다보링크", "엠피에스인베스트"],
            transaction_party_roles={"target": ["다보링크"], "buyer": ["엠피에스인베스트"], "seller": ["테라사이언스"]},
        )
        for rows in permutations([unknown, confirmed, target]):
            with self.subTest(order=[item.item.url for item in rows]):
                clusters = run_daily_preflight(list(rows)).clusters
                self.assertEqual(len(clusters), 2)
                linked = next(cluster for cluster in clusters if target in cluster.items)
                self.assertEqual({item.item.url for item in linked.items}, {confirmed.item.url, target.item.url})
                separate = next(cluster for cluster in clusters if unknown in cluster.items)
                self.assertEqual(separate.items, [unknown])

    def test_explicit_original_receipt_can_supply_link_but_not_override_different_targets(self):
        items = self.items()
        items[0].item.metadata["dart_original_receipt_no"] = items[1].item.metadata["receipt_no"]
        self.assertEqual(len(cluster_items(items)), 1)
        items[0].item.metadata["transaction_party_roles"] = {"target": ["한빛기술"]}
        items[1].item.metadata["transaction_party_roles"]["target"] = ["다보링크"]
        self.assertTrue(transaction_scope_conflict(*items))
        self.assertEqual(len(cluster_items(items)), 2)

    def test_shared_news_cannot_bridge_an_unproven_pair_of_filings(self):
        items = self.items()
        news = classify_item(NewsItem("테라사이언스, 다보링크 경영권 매각", "https://example.org/news/bridge",
            "example.org", datetime.fromisoformat("2026-09-17T13:00:00+09:00"),
            "테라사이언스는 다보링크 주식을 엠피에스인베스트에 매각한다.", "naver_news"), self.queries)
        for rows in (items + [news], list(reversed(items + [news]))):
            preflight = run_daily_preflight(rows)
            for cluster in preflight.clusters:
                filing_urls = {item.item.url for item in cluster.items if item.item.origin == "dart"}
                self.assertLessEqual(len(filing_urls), 1)
            self.assertEqual({item.item.url for cluster in preflight.clusters for item in cluster.items}, {item.item.url for item in rows})

    def test_governance_scrutiny_keeps_its_identity_beside_a_current_takeover(self):
        def article(title, snippet, index):
            return classify_item(NewsItem(title, f"https://example.org/news/{index}", "example.org",
                datetime.fromisoformat("2026-09-17T13:00:00+09:00"), snippet, "naver_news"), self.queries)
        old = article("[한빛산업 미스터리] 수상한 경영권 매각, 한몸처럼 움직인 세력들", "한빛산업 과거 거래를 재조명했다.", 1)
        repeat = article(old.item.title, "한빛산업 과거 경영권 거래 의혹을 분석했다.", 2)
        current = article("누리파트너스, 한빛산업 경영권 인수 추진", "이번 매각은 과거 거래와 별개다.", 3)
        preflight = run_daily_preflight([old, repeat, current])
        self.assertEqual(len(preflight.clusters), 2)
        self.assertEqual(sorted(len(cluster.items) for cluster in preflight.clusters), [1, 2])
        self.assertEqual(len({history_event_id(cluster) for cluster in preflight.clusters}), 2)
        for cluster in preflight.clusters:
            self.assertEqual(len({item.event_type for item in cluster.items}), 1)

    def test_country_and_unnamed_affiliate_cannot_supply_a_corporate_target(self):
        for target in ("인도네시아", "현지회사", "인도네시아법인", "현지 인도네시아"):
            with self.subTest(target=target):
                item = classify_item(NewsItem(
                    f"KB국민은행, {target} 지분 95.1% 인수 추진",
                    "https://example.org/unresolved-target", "example.org",
                    datetime.fromisoformat("2026-09-18T07:00:00+09:00"),
                    "현지 회사 지분을 인수한다.", "naver_news",
                ), self.queries)
                cluster, = cluster_items([item])
                event_id = history_event_id(cluster)
                gate = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
                self.assertEqual(gate.public_event_ids, [])
                self.assertEqual(gate.quarantined_event_ids, [event_id])

    def test_delivered_filing_compatibility_requires_exact_document_evidence(self):
        fixtures = Path(__file__).parent / "fixtures"
        history = json.loads((fixtures / "sep18_followup_delivered_history.json").read_text(encoding="utf-8"))["events"]
        receipt = json.loads((fixtures / "sep18_history_raw.json").read_text(encoding="utf-8"))["delivery_receipt"]
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": history}), encoding="utf-8")
            before = ledger.read_bytes()
            receipts = Path(folder) / "receipts"
            receipt_path = receipts / "2026-09-18" / "receipt.json"
            receipt_path.parent.mkdir(parents=True)

            def evaluate(items):
                result = evaluate_event_history(items, ledger,
                    as_of=datetime.fromisoformat("2026-09-19T08:10:00+09:00"), receipt_dir=receipts)
                self.assertEqual(ledger.read_bytes(), before)
                return result[0]

            items = self.items()
            self.assertTrue(evaluate(items), "an observation without delivery proof stays eligible")
            corrupt = deepcopy(receipt)
            for message in corrupt["delivery"]["messages"]:
                message["sha256"] = "invalid"
            receipt_path.write_text(json.dumps(corrupt), encoding="utf-8")
            self.assertTrue(evaluate(items))
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            self.assertEqual(evaluate(items), [])

            for change in ("new_receipt", "changed_title", "new_amount", "companion_amount", "new_date"):
                with self.subTest(change=change):
                    seller, changed = self.items()
                    fields = changed.item.metadata["transaction_material_fields"]
                    if change == "new_receipt":
                        changed.item.url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260919900001"
                        changed.item.metadata["receipt_no"] = "20260919900001"
                    elif change == "changed_title":
                        changed.item.title = changed.item.title.replace("[기재정정]", "[첨부정정]")
                    elif change == "new_amount":
                        fields["transaction_amount"] = "9,000,000,000"
                    elif change == "companion_amount":
                        # The aggregate ledger contains this amount, but it
                        # belonged to the other filing, not this document.
                        fields["transaction_amount"] = seller.item.metadata["transaction_material_fields"]["transaction_amount"]
                    else:
                        fields["contract_date"] = "2026-10-23"
                    self.assertTrue(evaluate([changed]))

            unrelated_receipt = deepcopy(receipt)
            for message in unrelated_receipt["delivery"]["messages"]:
                for item in self.items():
                    message["text"] = message["text"].replace(item.item.url, "https://example.org/unrelated")
                message["sha256"] = hashlib.sha256(message["text"].encode("utf-8")).hexdigest()
            receipt_path.write_text(json.dumps(unrelated_receipt), encoding="utf-8")
            self.assertTrue(evaluate(self.items()))


if __name__ == "__main__":
    unittest.main()
