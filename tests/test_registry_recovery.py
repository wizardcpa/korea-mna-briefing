"""Registry outages must not suppress independent evidence from another service."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from newsclipper.models import NewsItem
from newsclipper.official_geography import KST, OfficialCountryLookup, save_listed_directory
from tests.test_official_geography import documents, response


class RegistryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.day = datetime.now(KST).date()
        self.item = NewsItem("새별, Altura GmbH 인수", "https://news.example/story", "news",
                             raw_snippet="주식회사 새별이 인수한다.")
        self.clock = 100.
        patcher = patch("newsclipper.official_geography.time.monotonic", side_effect=lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        key = patch.dict("os.environ", {"DART_API_KEY": "fixture-private-token"})
        key.start()
        self.addCleanup(key.stop)

    def lookup(self, **kwargs):
        return OfficialCountryLookup({}, self.day, True, self.clock + 8, 2, **kwargs)

    def test_timed_out_bulk_directory_leaves_real_opportunity_for_gleif(self):
        lookup = self.lookup()
        attempts = []

        def read(url, deadline, limit, timeout):
            if "corpCode.xml" in url:
                attempts.append("bulk")
                self.clock = deadline
                raise TimeoutError(url)
            attempts.append("gleif")
            self.assertGreater(deadline, self.clock)
            return json.dumps(documents(response())).encode()

        with patch("newsclipper.official_geography._read", side_effect=read):
            self.assertIsNone(lookup.resolve(self.item, "새별"))
            # Local article validation can consume wall time between service requests.
            self.clock += 8
            self.assertEqual(lookup.resolve(self.item, "Altura GmbH")["country"], "LU")
        self.assertEqual(attempts, ["bulk", "bulk", "gleif"])
        service = lookup.stats["services"]["dart_directory"]
        self.assertEqual((service["requests"], service["retries"], service["errors"]), (2, 1, 1))
        self.assertEqual(service["error_types"], {"timeout": 2})
        self.assertNotIn("fixture-private-token", json.dumps(lookup.stats))

    def test_daily_company_budget_and_request_limit_are_independent(self):
        lookup = self.lookup(max_requests=4)
        def read(url, deadline, limit, timeout):
            if "gleif" in url:
                raise TimeoutError
            return json.dumps({"status": "000", "corp_code": "00123456",
                               "corp_name": "새별", "adres": "서울특별시 중구 세종대로 1"}).encode()
        dart = NewsItem("새별 - 보고서", "https://dart.example/1", "DART",
                        origin="dart", metadata={"corp_code": "00123456"})
        with patch("newsclipper.official_geography._read", side_effect=read):
            self.assertIsNone(lookup.resolve(self.item, "Altura GmbH"))
            self.assertIsNone(lookup.resolve(self.item, "Other GmbH"))
            self.assertEqual(lookup.resolve(dart, "새별")["registry_id"], "00123456")
        self.assertEqual(lookup.stats["services"]["gleif"]["budget_skipped"], 1)
        self.assertEqual(lookup.stats["services"]["dart_company"]["requests"], 1)

    def test_dart_retryable_status_recovers_but_permanent_failure_does_not_retry(self):
        valid = json.dumps({"status": "000", "corp_code": "00123456",
                            "corp_name": "새별", "adres": "서울특별시 중구 세종대로 1"}).encode()
        item = NewsItem("새별 - 보고서", "https://dart.example/1", "DART",
                        origin="dart", metadata={"corp_code": "00123456"})
        for first, retry, label in (
            (b'{"status":"800","message":"fixture-private-token"}', True, "dart_status_800"),
            (HTTPError("secret-url", 503, "fixture-private-token", {}, None), True, "http_503"),
            (b'{"status":"020","message":"fixture-private-token"}', False, "dart_status_020"),
            (b'{"status":"010"}', False, "dart_status_010"),
            (HTTPError("secret-url", 403, "fixture-private-token", {}, None), False, "http_403"),
            (HTTPError("secret-url", 429, "wait", {"Retry-After": "300"}, None), False, "http_429"),
            (b"<sensitive>fixture-private-token</sensitive>", False, "invalid_response"),
        ):
            with self.subTest(label=label):
                lookup = self.lookup()
                with patch("newsclipper.official_geography._read", side_effect=[first, valid]) as reads:
                    self.assertEqual(bool(lookup.resolve(item, "새별")), retry)
                service = lookup.stats["services"]["dart_company"]
                self.assertEqual(reads.call_count, 1 + int(retry))
                self.assertEqual(service["error_types"], {label: 1})
                self.assertEqual(service["errors"], int(not retry))
                self.assertNotIn("fixture-private-token", repr(lookup.stats))

    def test_unlisted_exact_legal_name_uses_prefetched_codes_with_fresh_overview(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "listed.json"
            save_listed_directory(path, {"기타": [["00002345", "123456"]]}, self.day,
                                  all_names={"기타": {"00002345"}, "새별": {"00123456"}, "동명이인": {"11111111", "22222222"}})
            lookup = self.lookup(listed_directory_path=path)
            overview = dict(status="000", corp_code="00123456", corp_name="새별", adres="서울특별시 중구 세종대로 1")
            with patch("newsclipper.official_geography._read", return_value=json.dumps(overview).encode()) as fetch:
                self.assertEqual(lookup.resolve(self.item, "새별")["country"], "KR")
                self.assertIsNone(lookup.resolve(self.item, "주식회사 동명이인"))
                self.assertEqual(fetch.call_count, 1)
                self.assertIn("company.json", fetch.call_args.args[0])
