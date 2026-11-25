"""November split-card audit: the labelled acceptance set and the candidate finder."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import audit_split_cards  # noqa: E402

LABELS = json.loads((ROOT / "tests/fixtures/nov_split_card_labels.json").read_text(encoding="utf-8"))


class NovemberSplitCardAuditTest(unittest.TestCase):
    def test_labelled_set_is_complete_and_consistent(self):
        pairs = LABELS["pairs"]
        self.assertEqual(LABELS["cards_replayed"], 405)
        self.assertEqual(len(LABELS["source_runs"]), 15)
        allowed = {"merge", "merge_likely", "commentary", "separate"}
        for pair in pairs:
            with self.subTest(left=pair["left"]["title"], right=pair["right"]["title"]):
                self.assertIn(pair["label"], allowed)
                self.assertTrue(pair["reason"].strip())
                # Every pair that should become one card names its cause.
                self.assertEqual(pair["cause"] is None, pair["label"] == "separate")
        # The known traps stay separate: a failed sale versus the buyer's new
        # target, and a market roundup of two negotiations versus each deal.
        separate = {(p["left"]["title"], p["right"]["title"]) for p in pairs if p["label"] == "separate"}
        self.assertIn(("KDB생명, 일곱 번째 매각도 불발…1조원 증자에 발목", "한투, KDB생명 접고 카디프생명 인수 추진"), separate)

    def test_candidate_finder_flags_shared_parties_and_ignores_unrelated_cards(self):
        cards = [
            ("a", "한투, 카디프생명 인수 추진", ["한투", "카디프생명"], "event:ownership-transfer:카디프생명"),
            ("b", "신한은행, 카디프생명 지분 14.99% 매각 추진…한투와 협의", ["신한은행", "카디프생명", "한투"],
             "event:alias:신한은행카디프생명보유분한투|stake-sale"),
            ("c", "아보메드, 153억원 시리즈D 투자 유치", ["아보메드"], "event:funding:아보메드:round:series-d"),
        ]
        briefing = {
            "generated_at_kst": "2026-11-19T08:11:00+09:00",
            "articles": [{"article_id": key, "companies": parties} for key, _title, parties, _id in cards],
            "delivery_cards": [{"event_id": event_id, "title": title, "public_section": "국내 M&A",
                                "transaction_parties": parties, "related_companies": [],
                                "representative_article_id": key, "article_count": 1}
                               for key, title, parties, event_id in cards],
            "event_history": {"statuses": {}},
        }
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "preview").mkdir()
            (Path(temp) / "preview" / "briefing.json").write_text(json.dumps(briefing, ensure_ascii=False), encoding="utf-8")
            rows = audit_split_cards.audit(Path(temp))
        self.assertEqual([(row["left"]["title"], row["right"]["title"]) for row in rows],
                         [(cards[0][1], cards[1][1])])
        self.assertEqual(rows[0]["rule"], "two_shared_companies")


if __name__ == "__main__":
    unittest.main()
