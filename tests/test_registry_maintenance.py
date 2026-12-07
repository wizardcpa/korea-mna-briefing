from datetime import date, timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

from newsclipper import official_geography as registry
from newsclipper import registry_maintenance as maintenance
from newsclipper.geography_evidence import load_country_cache


class RegistryMaintenanceTests(unittest.TestCase):
    day = date(2026, 12, 7)

    def test_prefetch_retries_transient_error_and_reuses_valid_weekly_directory(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("CORPCODE.xml", (
                "<result><list><corp_name>예시</corp_name><corp_code>00000001</corp_code>"
                "<stock_code>100001</stock_code></list></result>"
            ))
        with tempfile.TemporaryDirectory() as tmp, patch.object(registry, "LISTED_DIRECTORY_MIN_ENTRIES", 1):
            path = Path(tmp) / "directory.json"
            with patch.object(registry, "_read", side_effect=[TimeoutError("key=private"), data.getvalue()]) as fetch, patch.object(maintenance.time, "sleep"):
                success, message = maintenance.prepare_directory(path, self.day, "private")
                self.assertTrue(success)
                self.assertIn("요청 2회", message)
                self.assertNotIn("private", message)
                self.assertEqual(json.loads(path.read_text(encoding="utf8"))["all_names"], {"예시": ["00000001"]})
                self.assertTrue(maintenance.prepare_directory(path, self.day + timedelta(days=7), "")[0])
                self.assertEqual(fetch.call_count, 2)
            saved = path.read_bytes()
            with patch.object(registry, "_read", side_effect=HTTPError("https://example.org/?key=private", 403, "", {}, None)) as fetch:
                success, message = maintenance.prepare_directory(path, self.day + timedelta(days=8), "private")
                self.assertFalse(success)
                self.assertIn("403", message)
                self.assertNotIn("private", message)
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(path.read_bytes(), saved)
            self.assertIsNone(registry.load_listed_directory(path, self.day + timedelta(days=8)))

    def test_summary_separates_failed_and_skipped_lookups_without_urls(self):
        audit = {"source_statuses": {"geography_enrichment": {"official_registry": {"services": {}}},
                                    "target_market_recheck": {"official_registry": {"services": {
                                        "dart_company": {"requests": 2, "errors": 1, "budget_skipped": 5,
                                                         "retries": 1, "error_types": {"timeout": 2, "https://example.org/?key=private": 1}},
                                        "gleif": {"requests": 1, "cache_hits": 2},
                                    }}}}}
        lines, warning = maintenance.report_registry(audit)
        self.assertTrue(warning)
        text = "\n".join(lines)
        self.assertIn("DART 기업개황 · 요청 2 · 캐시 0 · 재시도 1 · 오류 1 (timeout 2) · 예산 초과 5", text)
        self.assertIn("GLEIF · 요청 1 · 캐시 2", text)
        self.assertNotIn("private", text)

    def test_country_cache_rejects_wrong_version_bad_entities_and_misbound_sources(self):
        key = "news.example.org/article"
        row = dict(source_url="https://news.example.org/article", checked_at=self.day.isoformat(),
                   role="target", name="Aster", canonical_name="Aster", country="GB", evidence_text="London",
                   verification_method="article_body", relationship="exact_legal_entity")
        article = dict(schema_version=1, as_of=self.day.isoformat(), parties=[row])
        data = dict(schema_version=1, articles={key: article, "other.example.org/article": article},
                    entities={"listed-name:broken": {"country": "KR"}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "countries.json"
            path.write_text(json.dumps(data), encoding="utf8")
            self.assertEqual(load_country_cache(path, self.day), ({key: article}, {}))
            self.assertEqual(load_country_cache(path, self.day + timedelta(days=31)), ({}, {}))
            path.write_text(json.dumps(dict(data, schema_version=True)), encoding="utf8")
            self.assertEqual(load_country_cache(path, self.day), ({}, {}))


if __name__ == "__main__":
    unittest.main()
