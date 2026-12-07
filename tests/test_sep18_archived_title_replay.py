"""Offline replay must preserve the distinction between collection and recovery."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper.models import NewsItem
from scripts.replay_saved_collection import archived_title_recoveries, replay, restore_archived_titles


class ArchivedTitleReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads((Path(__file__).parent / "fixtures/sep18_archived_title_recovery.json").read_text(encoding="utf-8"))

    def evidence(self, audit=None):
        return archived_title_recoveries(audit or self.saved["audit"], self.saved["collection"], self.saved["briefing"])

    def items(self):
        rows = deepcopy(self.saved["collection"]["items"])
        for row in rows:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
        return [NewsItem(**row) for row in rows]

    def test_saved_publisher_title_is_reused_with_original_evidence(self):
        evidence, review = self.evidence()
        items = self.items()
        original = items[0].title
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            applied = restore_archived_titles(items, evidence, evidence_path="collection_audit.json", evidence_sha256="archive-digest")
        self.assertEqual(review["accepted_recoveries"], 1)
        self.assertEqual(applied, {"publisher_page": len(items)})
        self.assertIn("싼 라이선스 뒤 적자 부담", items[0].title)
        self.assertEqual(items[0].metadata["title_recovery"]["original_title"], original)
        self.assertEqual(items[0].metadata["title_recovery"]["method"], "publisher_page")
        self.assertEqual(items[0].metadata["replay_title_evidence"]["sha256"], "archive-digest")
        self.assertEqual(self.saved["collection"]["items"][0]["title"], original)

    def test_wrong_article_unverified_method_and_bad_prefix_are_rejected(self):
        mutations = (
            ("evidence_url", "https://www.newsworker.co.kr/news/articleView.html?idxno=000001"),
            ("evidence_url", "http://localhost/private"),
            ("method", "model_generated"),
            ("source_field", "article_body_summary"),
            ("source_field", []),
            ("status", "failed"),
            ("original_title", "다른 회사의 다른 거래에 대한 보도..."),
            ("recovered_title", "한국투자금융, 카디프생명 인수 완료"),
        )
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                audit = deepcopy(self.saved["audit"])
                for row in audit["items"]:
                    row["title_recovery"][field] = value
                self.assertFalse(self.evidence(audit)[0])
        audit = deepcopy(self.saved["audit"])
        for row in audit["items"]:
            row.pop("title_recovery")
        self.assertFalse(self.evidence(audit)[0])

    def test_cleaned_publisher_headline_can_restore_only_a_closing_quote(self):
        lead = '다올투자證 "삼성전자, 모덱서스 인수 추진 긍정적…목표가 유지'
        audit = deepcopy(self.saved["audit"])
        row = audit["items"][0]
        audit["items"] = [row]
        recovery = row["title_recovery"]
        recovery["original_title"] = lead + "..."
        for suffix, accepted in (('"', True), ("", False), ("?", False)):
            with self.subTest(suffix=suffix):
                row["title"] = recovery["recovered_title"] = lead + suffix
                self.assertEqual(bool(self.evidence(audit)[0]), accepted)
        row["title"] = recovery["recovered_title"] = lead + '"'
        recovery.update(method="same_url_observation", source_field="title")
        self.assertFalse(self.evidence(audit)[0])

    def test_other_snapshot_and_conflicting_completions_cannot_supply_a_title(self):
        audit = deepcopy(self.saved["audit"])
        audit["generated_at"] = "2026-09-19T08:10:00+09:00"
        with self.assertRaises(ValueError):
            self.evidence(audit)
        audit = deepcopy(self.saved["audit"])
        conflicting = deepcopy(audit["items"][0])
        conflicting["title"] += " 추가 분석"
        conflicting["title_recovery"]["recovered_title"] = conflicting["title"]
        audit["items"].append(conflicting)
        evidence, review = self.evidence(audit)
        self.assertFalse(evidence)
        self.assertEqual(review["conflicting_recoveries"], 1)

    def test_complete_raw_title_and_other_original_observation_are_preserved(self):
        evidence, _ = self.evidence()
        for title in ("한국투자금융, 카디프생명 인수 확정 발표", "[IB탈탈털기] 한국투자금융, 카디프생명 인수 협상..."):
            items = self.items()
            items[0].title = title
            applied = restore_archived_titles(items[:1], evidence, evidence_path="archive", evidence_sha256="digest")
            self.assertFalse(applied)
            self.assertEqual(items[0].title, title)

    def test_pipeline_replay_preserves_raw_snapshot_and_reports_archived_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            values = {"collection_input.json": self.saved["collection"],
                      "collection_audit.json": self.saved["audit"],
                      "briefing.json": self.saved["briefing"],
                      "ledger.json": {"version": 1, "events": {}}}
            for name, value in values.items():
                (root / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            before = {name: (root / name).read_bytes() for name in values}
            with redirect_stdout(io.StringIO()):
                replay(root / "collection_input.json", root / "briefing.json", root / "ledger.json", root / "out")
            self.assertEqual(before, {name: (root / name).read_bytes() for name in values})
            verification = json.loads((root / "out/verification.json").read_text(encoding="utf-8"))
            self.assertTrue(all(verification["checks"].values()))
            self.assertEqual(verification["archived_title_evidence"]["replay_runs"][0]["archived_recovered_items"], 1)
            raw = json.loads((root / "out/preview/collection_input.json").read_text(encoding="utf-8"))
            self.assertEqual([row["title"] for row in raw["items"]], [row["title"] for row in self.saved["collection"]["items"]])
            output = json.loads((root / "out/preview/collection_audit.json").read_text(encoding="utf-8"))
            self.assertIn("싼 라이선스 뒤 적자 부담", output["items"][0]["title"])


if __name__ == "__main__":
    unittest.main()
