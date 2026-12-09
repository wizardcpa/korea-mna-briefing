from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

from newsclipper import official_geography as registry
from newsclipper import registry_maintenance as maintenance
from newsclipper.geography_evidence import load_country_cache
from newsclipper.models import NewsItem


class RegistryMaintenanceTests(unittest.TestCase):
    day = date(2026, 12, 7)

    def test_weekly_refresh_retries_transient_error_and_keeps_previous_file_on_failure(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("CORPCODE.xml", (
                "<result><list><corp_name>예시</corp_name><corp_code>00000001</corp_code>"
                "<stock_code>100001</stock_code></list></result>"
            ))
        with tempfile.TemporaryDirectory() as tmp, patch.object(registry, "LISTED_DIRECTORY_MIN_ENTRIES", 1):
            path = Path(tmp) / "directory.json"
            with patch.object(registry, "_read", side_effect=[TimeoutError("key=private"), data.getvalue()]) as fetch, \
                    patch.object(maintenance.time, "sleep") as pause:
                success, message = maintenance.refresh_directory(path, self.day, "private")
                self.assertTrue(success)
                self.assertIn("요청 2회", message)
                self.assertNotIn("private", message)
                self.assertEqual(json.loads(path.read_text(encoding="utf8"))["all_names"], {"예시": ["00000001"]})
                self.assertEqual(fetch.call_count, 2)
                # The weekly job allows minutes per attempt, not the 18 seconds
                # that timed out before the 12/08 and 12/09 sends.
                self.assertGreaterEqual(fetch.call_args.args[3], 120)
                pause.assert_called_once()
            saved = path.read_bytes()
            with patch.object(registry, "_read", side_effect=HTTPError("https://example.org/?key=private", 403, "", {}, None)) as fetch:
                success, message = maintenance.refresh_directory(path, self.day + timedelta(days=8), "private")
                self.assertFalse(success)
                self.assertIn("403", message)
                self.assertNotIn("private", message)
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(path.read_bytes(), saved)
            self.assertIsNone(registry.load_listed_directory(path, self.day + timedelta(days=8)))
            # The daily check reports the older snapshot instead of dropping it.
            fresh, message = maintenance.directory_status(path, self.day + timedelta(days=8))
            self.assertFalse(fresh)
            self.assertIn("2026-12-07 기준 (8일 경과)", message)
            self.assertTrue(maintenance.directory_status(path, self.day + timedelta(days=7))[0])
            self.assertIn("캐시 없음", maintenance.directory_status(Path(tmp) / "missing.json", self.day)[1])

    def test_refresh_command_fails_the_job_so_no_cache_is_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "directory.json"
            summary = Path(tmp) / "summary"
            with patch.dict(os.environ, {"DART_API_KEY": "private", "GITHUB_STEP_SUMMARY": str(summary)}), patch(
                "sys.argv", ["maintenance", "--refresh", str(path)]
            ), patch.object(registry, "_read", side_effect=TimeoutError("key=private")) as reads, patch.object(
                maintenance.time, "sleep"), redirect_stdout(io.StringIO()) as output:
                with self.assertRaises(SystemExit) as stopped:
                    maintenance.main()
            self.assertEqual(stopped.exception.code, 1)
            self.assertGreaterEqual(reads.call_count, 2)
            self.assertFalse(path.exists())
            self.assertIn("갱신 실패 · timeout", summary.read_text())
            self.assertNotIn("private", output.getvalue() + summary.read_text())

    def test_refreshed_directory_is_decoded_once_across_both_lookup_phases(self):
        day = datetime.now(registry.KST).date()
        listed = {f"상장법인{i}": [[f"{i:08d}", f"{i:06d}"]] for i in range(500)}
        full = {name: {pairs[0][0]} for name, pairs in listed.items()}
        full["비상장법인"] = {"00000999"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "directory.json"
            registry.save_listed_directory(path, listed, day)
            with patch.object(registry, "_read", return_value=b"directory") as fetch, patch.object(
                registry, "_dart_directories", return_value=(full, listed)
            ):
                self.assertTrue(maintenance.refresh_directory(path, day, "test")[0])
                fetch.assert_called_once()
            self.assertTrue(maintenance.directory_status(path, day)[0])
            # The early and final passes have separate lookup objects. The on-disk
            # full index is decoded only once across both, even on multiple lookups.
            registry._read_directory_snapshot.cache_clear()
            def overview(url, *_):
                if "corp_code=00000999" in url:
                    code, name, stock = "00000999", "비상장법인", ""
                else:
                    code, name, stock = "00000001", "상장법인1", "000001"
                return json.dumps(dict(corp_code=code, corp_name=name, status="000", stock_code=stock,
                                       adres="서울특별시 중구 세종대로 1")).encode()

            item = NewsItem("주식회사 상장법인1, 주식회사 비상장법인 인수", "https://example.org/1", "news")
            with patch.dict(os.environ, {"DART_API_KEY": "test"}), patch.object(
                Path, "read_text", autospec=True, side_effect=Path.read_text
            ) as read, patch.object(registry, "_read", side_effect=overview) as fetch:
                for _ in range(2):
                    lookup = registry.OfficialCountryLookup({}, day, True, float("inf"), 2, listed_directory_path=path)
                    self.assertEqual(lookup.resolve(item, "비상장법인")["registry_id"], "00000999")
                    self.assertEqual(lookup.resolve_listed(item, "상장법인1")["registry_id"], "00000001")
                    self.assertEqual(lookup.stats["listed_directory"], "cache")
                read.assert_called_once()
                self.assertEqual(fetch.call_count, 4)
                self.assertTrue(all("company.json" in call.args[0] for call in fetch.call_args_list))

    def test_daily_run_never_downloads_and_still_uses_an_older_snapshot(self):
        """12/08-12/09: the in-run download timed out and every Korean party went unresolved."""
        day = datetime.now(registry.KST).date()
        listed = {f"상장법인{i}": [[f"{i:08d}", f"{i:06d}"]] for i in range(500)}
        full = {name: {pairs[0][0]} for name, pairs in listed.items()}
        full["비상장법인"] = {"00000999"}

        def overview(url, *_):
            if "corp_code=00000999" in url:
                code, name, stock = "00000999", "비상장법인", ""
            else:
                code, name, stock = "00000001", "상장법인1", "000001"
            return json.dumps(dict(corp_code=code, corp_name=name, status="000", stock_code=stock,
                                   adres="서울특별시 중구 세종대로 1")).encode()

        item = NewsItem("주식회사 상장법인1, 주식회사 비상장법인 인수", "https://example.org/1", "news")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "directory.json"
            env = Path(tmp) / "github-env"
            summary = Path(tmp) / "summary"
            registry.save_listed_directory(path, listed, day - timedelta(days=14), all_names=full)
            original = path.read_bytes()
            with patch.dict(os.environ, {"DART_API_KEY": "test", "GITHUB_ENV": str(env),
                                         "GITHUB_STEP_SUMMARY": str(summary)}), patch("sys.argv", [
                "maintenance", "--directory", str(path)
            ]), patch.object(registry, "_read") as reads, redirect_stdout(io.StringIO()):
                maintenance.main()
            reads.assert_not_called()
            self.assertEqual(original, path.read_bytes())
            self.assertIn("14일 경과", summary.read_text())
            self.assertEqual(env.read_text().strip(), f"{registry.NO_DOWNLOAD_ENV}={path}")
            with patch.dict(os.environ, {"DART_API_KEY": "test", registry.NO_DOWNLOAD_ENV: str(path)}), patch.object(
                registry, "_read", side_effect=overview
            ) as fetch:
                for _ in range(2):
                    lookup = registry.OfficialCountryLookup({}, day, True, float("inf"), 2, listed_directory_path=path)
                    self.assertEqual(lookup.resolve(item, "비상장법인")["registry_id"], "00000999")
                    self.assertEqual(lookup.resolve_listed(item, "상장법인1")["country"], "KR")
                    self.assertEqual(lookup.stats["listed_directory"], "stale_cache")
                    self.assertEqual(lookup.stats["listed_directory_fetched_on"], (day - timedelta(days=14)).isoformat())
                self.assertEqual(fetch.call_count, 4)
                self.assertTrue(all("company.json" in call.args[0] for call in fetch.call_args_list))
            lines, _ = maintenance.report_registry({"source_statuses": {
                phase: {"official_registry": lookup.stats} for phase in ("geography_enrichment", "target_market_recheck")
            }})
            self.assertIn(f"DART 법인 목록 · 기한 경과 · {(day - timedelta(days=14)).isoformat()} 기준", "\n".join(lines))

            # A listed-only snapshot still serves listed names; an unlisted
            # name waits for the weekly refresh rather than a bulk download.
            registry.save_listed_directory(path, listed, day - timedelta(days=30))
            with patch.dict(os.environ, {"DART_API_KEY": "test", registry.NO_DOWNLOAD_ENV: str(path)}), patch.object(
                registry, "_read", side_effect=overview
            ) as fetch:
                lookup = registry.OfficialCountryLookup({}, day, True, float("inf"), 2, listed_directory_path=path)
                self.assertIsNone(lookup.resolve(item, "비상장법인"))
                self.assertEqual(lookup.resolve_listed(item, "상장법인1")["registry_id"], "00000001")
                self.assertEqual(lookup.stats["full_directory"], "not_downloaded")
                self.assertEqual(fetch.call_count, 1)

            # Beyond the 90-day evidence window the snapshot is not used at all.
            registry.save_listed_directory(path, listed, day - timedelta(days=91), all_names=full)
            with patch.dict(os.environ, {"DART_API_KEY": "test", registry.NO_DOWNLOAD_ENV: str(path)}), patch.object(
                registry, "_read", side_effect=overview
            ) as fetch:
                lookup = registry.OfficialCountryLookup({}, day, True, float("inf"), 2, listed_directory_path=path)
                self.assertIsNone(lookup.resolve(item, "비상장법인"))
                self.assertIsNone(lookup.resolve_listed(item, "상장법인1"))
                fetch.assert_not_called()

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
