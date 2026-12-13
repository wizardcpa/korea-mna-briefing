"""The complete directory is an index, never country evidence by itself."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from newsclipper import official_geography as official
from newsclipper.issues import IssueCluster
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from tests.test_listed_issuer_target import article

NOW = datetime.fromisoformat("2026-12-13T08:10:00+09:00")
CODE = "00999991"  # Fixture only. No DART ID is assumed for a reviewed company.
OVERVIEW = dict(status="000", corp_code=CODE, corp_name="(주)한빛소재", adres="경상남도 창원시",
                stock_code=" ", corp_cls="E", bizr_no="123-45-67891")
NEW, OLD = "항공우주방산단조", "한밭중공업"
RENAME = dict(title=NEW + " 매각 또 불발…GSA PE 새 파트너 물색", text=NEW + "는 옛 한밭중공업으로 알려졌다.")


class UnlistedTargetTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "directory.json"
        self.directory({"한빛소재": [CODE]})

    def directory(self, names):
        listed = {"상장샘플": [["00111111", "111111"]]}
        all_names = {"상장샘플": ["00111111"], **names}
        self.assertTrue(official.save_listed_directory(self.path, listed, NOW.date(), all_names=all_names))

    def review(self, title="한빛소재 매각 무산", text="한빛소재 매각이 무산됐다.", *,
               response=None, now=NOW, url="https://example.com/sale", **kwargs):
        main = article(title, cutoff=now, url=url)
        main.item.raw_snippet = text
        cluster = IssueCluster("stable", main, [main])
        prepare_target_markets([cluster], now.date())

        def read(url, *args):
            self.assertTrue(url.startswith(official.DART + "company.json?"))
            self.assertEqual(parse_qs(urlsplit(url).query)["corp_code"], [CODE])
            self.assertIsNotNone(response, "unexpected registry request")
            if isinstance(response, Exception):
                raise response
            return json.dumps(response).encode()

        with (patch.dict("os.environ", {"DART_API_KEY": "test", official.NO_DOWNLOAD_ENV: str(self.path)}),
              patch.object(official, "datetime") as clock, patch.object(official, "_read", side_effect=read),
              patch("newsclipper.target_market._fetch_article", side_effect=TimeoutError)):
            clock.now.return_value = NOW
            stats = recheck_publication_target_markets([cluster], [main], as_of=now,
                                                       allow_network="archived_evidence" not in kwargs,
                                                       listed_directory_path=self.path, **kwargs)
        return main.item.metadata["_publication_target_market"], stats

    def test_unique_full_directory_and_current_overview_are_both_required(self):
        cache = self.path.parent / "cache.json"
        record, stats = self.review(response=OVERVIEW, cache_path=cache)
        self.assertEqual((record["market"], record["country"]), ("domestic", "KR"))
        self.assertEqual(stats["official_registry"]["requests"], 1)
        receipt = stats["retrieved_evidence"]
        self.assertEqual(receipt[0]["record"]["match_basis"], official.UNLISTED_BASIS)
        self.assertEqual(self.review(archived_evidence=receipt)[0], record)
        self.assertEqual(self.review(url="https://paper.example/deal", cache_path=cache)[0]["country"], "KR")
        for snippet in ("", "한빛소재홀딩스 매각이 무산됐다.", "한빛소재 매각이 무산됐다. 해외 자회사 매각 건이다."):
            self.assertEqual(self.review(text=snippet, archived_evidence=receipt, cache_path=cache)[0]["market"],
                             "unknown", snippet)
        self.directory({"한빛소재": [CODE, "00999992"]})
        record, _ = self.review(cache_path=cache, archived_evidence=receipt)
        self.assertEqual(record["unresolved_reason"], "ambiguous_identity")

    def test_no_match_on_conflicting_or_incomplete_company_data(self):
        for change in (dict(corp_name="한빛소재홀딩스"), dict(corp_code="00333333"), dict(stock_code="222222"),
                       dict(corp_cls="Y"), dict(bizr_no="12345"), dict(adres="Singapore"), dict(status="013")):
            with self.subTest(change=change):
                record, _ = self.review(response=dict(OVERVIEW, **change))
                self.assertEqual(record["market"], "unknown")
        for snippet in ("한빛소재 매각이 무산됐다. 미국 기업이다.", "한빛소재(123456) 매각이 무산됐다."):
            self.assertNotEqual(self.review(text=snippet)[0]["country"], "KR")

    def test_unlisted_description_cannot_identify_a_listed_namesake(self):
        listed = {"한빛소재": [["00111111", "111111"]]}
        official.save_listed_directory(self.path, listed, NOW.date(), all_names={"한빛소재": [CODE, "00111111"]})
        record, stats = self.review(text="매각 대상은 비상장사 한빛소재다. 한빛소재 매각이 불발됐다.")
        self.assertEqual((record["market"], stats["official_registry"]["requests"]), ("unknown", 0))

    def test_later_report_without_rename_cues_requires_a_live_exact_match(self):
        self.directory({NEW: [CODE]})
        later = dict(title=NEW + " 매각 재추진", text=NEW + " 매각이 재개됐다.")
        good = dict(OVERVIEW, corp_name=NEW, bizr_no="173-86-01470")
        self.assertEqual(self.review(**later, response=good)[0]["country"], "KR")
        self.assertEqual(self.review(**later, response=dict(OVERVIEW, corp_name=NEW))[0]["market"], "unknown")
        self.assertEqual(self.review(**later, response=TimeoutError())[0]["market"], "unknown")

    def test_renamed_company_requires_one_code_and_the_reviewed_number(self):
        self.directory({OLD: [CODE]})
        overview = dict(OVERVIEW, corp_name="주식회사 " + NEW, bizr_no="173-86-01470")
        record, stats = self.review(**RENAME, response=overview)
        self.assertEqual((record["country"], record["evidence"][0]["basis"]), ("KR", "official_registry_api"))
        self.assertEqual(stats["retrieved_evidence"][0]["record"]["registry_id"], CODE)
        self.assertEqual(self.review(**RENAME, response=OVERVIEW)[0]["market"], "unknown")
        wrong_id = dict(overview, jurir_no="0012345678901")
        self.assertEqual(self.review(**RENAME, response=wrong_id)[0]["market"], "unknown")
        mismatch = dict(overview, bizr_no=OVERVIEW["bizr_no"])
        blocked, stats = self.review(**RENAME, response=mismatch)
        self.assertEqual(blocked["market"], "unknown")
        self.path.unlink()
        self.assertEqual(self.review(**RENAME, archived_evidence=stats["retrieved_evidence"])[0], blocked)
        self.directory({OLD: [CODE], NEW: ["00122222"]})
        self.assertEqual(self.review(**RENAME)[0]["market"], "unknown")

    def test_dated_identity_is_independent_of_network_and_never_backdated(self):
        self.directory({OLD: [CODE]})
        record, stats = self.review(**RENAME, response=TimeoutError())
        self.assertEqual((record["country"], record["evidence"][0]["basis"]), ("KR", "verified_name_history"))
        self.assertEqual(stats["retrieved_evidence"], [])
        self.assertEqual(stats["official_registry"]["requests"], 2)
        past = NOW.replace(day=9)
        record, stats = self.review(**RENAME, now=past)
        self.assertEqual((record["market"], record["review_targets"], record["target_bound"]), ("unknown", [NEW], True))
        self.assertEqual(stats["official_registry"]["requests"], 0)
