"""A target named by the deal clause can be bound to a KRX-listed issuer in DART."""
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import zipfile

from newsclipper import official_geography as official
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets


def directory(rows):
    body = "".join(
        f"<list><corp_code>{code}</corp_code><corp_name>{name}</corp_name>"
        f"<stock_code>{stock}</stock_code><modify_date>20261120</modify_date></list>"
        for code, name, stock in rows
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", f"<result>{body}</result>")
    return buffer.getvalue()


LISTED = [
    ("00100001", "한빛정밀", "100001"),
    ("00100002", "누리전자", "100002"),
    ("00100003", "누리전자", "100003"),   # Two listed issuers: ambiguous.
    ("00100004", "다온바이오", " "),       # Unlisted: not used for a bare name.
    ("00100005", "해외지주", "900005"),
]
OVERVIEWS = {
    "00100001": dict(corp_name="(주)한빛정밀", adres="서울특별시 영등포구 여의대로 1", stock_code="100001"),
    "00100005": dict(corp_name="해외지주", adres="Cayman Islands, George Town", stock_code="900005"),
}


class FakeDart:
    def __init__(self):
        self.calls = []

    def __call__(self, url, deadline, limit, timeout):
        parts = urlsplit(url)
        self.calls.append(parts.path.rsplit("/", 1)[-1])
        if parts.path.endswith("corpCode.xml"):
            return directory(LISTED)
        code = parse_qs(parts.query)["corp_code"][0]
        return json.dumps(dict(status="000", corp_code=code, **OVERVIEWS[code])).encode()


def article(title, *, cutoff, url="https://reader.example/deal/1"):
    item = NewsItem(title, url, "fixture", published_at=cutoff - timedelta(hours=1), origin="news_search")
    return ClassifiedItem(item, "진행 중", "기타", "medium", 60, "", event_type="mna", story_role="transaction")


class ListedIssuerTargetTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cutoff = datetime.now(official.KST).replace(microsecond=0)
        patcher = patch.dict(os.environ, {"DART_API_KEY": "test-key"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def review(self, title, fake=None, snippet="", **kwargs):
        main = article(title, cutoff=self.cutoff)
        main.item.raw_snippet = snippet
        cluster = IssueCluster("unchanged-id", main, [main])
        prepare_target_markets([cluster], self.cutoff.date())
        with patch("newsclipper.official_geography._read", side_effect=fake or FakeDart()):
            stats = recheck_publication_target_markets([cluster], [main], as_of=self.cutoff, **kwargs)
        return main.item.metadata["_publication_target_market"], stats

    def test_directory_keeps_only_listed_issuers(self):
        _, names = official._dart_directories(directory(LISTED))
        self.assertEqual(names["한빛정밀"], [["00100001", "100001"]])
        self.assertEqual(len(names["누리전자"]), 2)
        self.assertNotIn("다온바이오", names)

    def test_initial_full_lookup_populates_final_listed_cache(self):
        path = self.root / "dart-listed-v1.json"
        fake = FakeDart()
        lookup = official.OfficialCountryLookup({}, self.cutoff.date(), True, float("inf"), 2,
                                                listed_directory_path=path)
        with patch.object(official, "LISTED_DIRECTORY_MIN_ENTRIES", 1), patch.object(official, "_read", fake):
            lookup._fetch_directories()
            self.assertIn("다온바이오", lookup.directory)
            record, stats = self.review("가온펀드, 한빛정밀 인수", fake, allow_network=True,
                                        listed_directory_path=path)
        self.assertEqual(record["country"], "KR")
        self.assertEqual(stats["official_registry"]["listed_directory"], "cache")
        self.assertEqual(fake.calls, ["corpCode.xml", "company.json"])

    def test_exact_unique_listed_target_is_domestic_and_replayable(self):
        cache = self.root / "geography-v1.json"
        listed = self.root / "dart-listed-v1.json"
        # A directory below the minimum size is used for the run but not cached.
        self.review("가온펀드, 한빛정밀 인수", allow_network=True, listed_directory_path=listed)
        self.assertFalse(listed.exists())
        fake = FakeDart()
        with patch.object(official, "LISTED_DIRECTORY_MIN_ENTRIES", 1):
            record, stats = self.review("가온펀드, 한빛정밀 인수", fake, allow_network=True, cache_path=cache,
                                        listed_directory_path=listed)
        self.assertEqual((record["market"], record["country"], record["target_bound"]), ("domestic", "KR", True))
        row = record["evidence"][0]
        self.assertEqual((row["basis"], row["target"]), ("official_registry_api", "한빛정밀"))
        self.assertEqual(fake.calls, ["corpCode.xml", "company.json"])
        self.assertTrue(listed.exists())
        self.assertEqual(stats["official_registry"]["listed_directory"], "fetched")

        # The stored receipt reproduces the result with no network access.
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected request")):
            offline, _ = self.review("가온펀드, 한빛정밀 인수", archived_evidence=stats["retrieved_evidence"])
        self.assertEqual(offline["country"], "KR")

        # A fresh directory file is reused instead of downloading it again.
        again = FakeDart()
        self.review("가온펀드, 한빛정밀 인수", again, allow_network=True, listed_directory_path=listed)
        self.assertEqual(again.calls, ["company.json"])

    def test_ambiguous_unlisted_or_foreign_issuers_stay_unresolved(self):
        for title in ("가온펀드, 누리전자 인수", "가온펀드, 다온바이오 인수", "가온펀드, 해외지주 인수",
                      "가온펀드, 한빛정밀테크 인수"):
            with self.subTest(title=title):
                record, _ = self.review(title, allow_network=True)
                self.assertEqual(record["market"], "unknown")

    def test_stock_code_must_match_registry_overview(self):
        overviews = dict(OVERVIEWS)
        overviews["00100001"] = dict(OVERVIEWS["00100001"], stock_code="999999")
        with patch.dict(OVERVIEWS, overviews):
            record, _ = self.review("가온펀드, 한빛정밀 인수", allow_network=True)
        self.assertEqual(record["market"], "unknown")

    def test_stale_or_malformed_directory_cache_is_ignored(self):
        path = self.root / "dart-listed-v1.json"
        day = self.cutoff.date()
        self.assertTrue(official.save_listed_directory(path, {"한빛정밀": [["00100001", "100001"]]}, day))
        self.assertEqual(official.load_listed_directory(path, day), {"한빛정밀": [["00100001", "100001"]]})
        self.assertIsNone(official.load_listed_directory(path, day + timedelta(days=8)))
        path.write_text(json.dumps({"schema_version": 1, "fetched_on": day.isoformat(),
                                    "names": {"한빛정밀": [["1", "100001"]]}}), encoding="utf-8")
        self.assertIsNone(official.load_listed_directory(path, day))

    def test_listed_buyer_or_seller_links_a_deal_whose_target_is_abroad(self):
        # A target placed in the US says nothing about the buyer: a listed
        # Korean buyer or seller keeps the card out of the foreign-only cap.
        for title, snippet in (
            ("한빛정밀, 다이렉트미드스트림 인수", "한빛정밀은 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다."),
            ("한빛정밀, 미국 다이렉트미드스트림 인수", "한빛정밀은 미국 다이렉트미드스트림 지분 100%를 4000만달러에 인수한다."),
            ("한빛정밀, 미국 다이렉트미드스트림 지분 매각", "한빛정밀은 미국 다이렉트미드스트림 지분 전량을 매각한다."),
        ):
            with self.subTest(title=title):
                record, stats = self.review(title, snippet=snippet, allow_network=True)
                self.assertTrue(record["korea_link"])
                self.assertFalse(record["foreign_only"])
                self.assertEqual(stats["listed_participants"], 1)
                # The stored receipt reproduces the link offline.
                with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected request")):
                    offline, _ = self.review(title, snippet=snippet, archived_evidence=stats["retrieved_evidence"])
                self.assertTrue(offline["korea_link"])
        # A listed company described as a customer is not a participant.
        record, stats = self.review("비바코, 미국 다이렉트미드스트림 인수", allow_network=True,
                                    snippet="비바코는 다이렉트미드스트림을 인수한다. 한빛정밀은 다이렉트미드스트림의 고객사다.")
        self.assertFalse(record["korea_link"])
        self.assertNotIn("listed_participants", stats)

    def test_headline_without_a_target_clause_is_placed_by_its_listed_company(self):
        # 11/25 "케이디켐 합병 임시주총 주주 기준일 27일": the only company named is a
        # listed Korean issuer, so the card is not left in the unresolved section.
        main = article("한빛정밀 합병 임시주총 주주 기준일 27일", cutoff=self.cutoff)
        main.item.metadata["company_candidates_by_source"] = {"title": ["한빛정밀"]}
        cluster = IssueCluster("unchanged-id", main, [main])
        prepare_target_markets([cluster], self.cutoff.date())
        with patch("newsclipper.official_geography._read", side_effect=FakeDart()):
            stats = recheck_publication_target_markets([cluster], [main], as_of=self.cutoff, allow_network=True)
        record = main.item.metadata["_publication_target_market"]
        self.assertEqual((record["market"], record["target_bound"]), ("domestic", False))
        self.assertEqual(record["evidence"][0]["basis"], "listed_headline_party")
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected request")):
            offline = article("한빛정밀 합병 임시주총 주주 기준일 27일", cutoff=self.cutoff)
            offline.item.metadata["company_candidates_by_source"] = {"title": ["한빛정밀"]}
            again = IssueCluster("unchanged-id", offline, [offline])
            prepare_target_markets([again], self.cutoff.date())
            recheck_publication_target_markets([again], [offline], as_of=self.cutoff,
                                               archived_evidence=stats["retrieved_evidence"])
        self.assertEqual(offline.item.metadata["_publication_target_market"]["market"], "domestic")
        # An unnamed overseas target is not placed by the acquirer.
        overseas = article("한빛정밀, 해외 M&A 검토", cutoff=self.cutoff)
        overseas.item.metadata["company_candidates_by_source"] = {"title": ["한빛정밀"]}
        group = IssueCluster("unchanged-id", overseas, [overseas])
        prepare_target_markets([group], self.cutoff.date())
        with patch("newsclipper.official_geography._read", side_effect=FakeDart()):
            recheck_publication_target_markets([group], [overseas], as_of=self.cutoff, allow_network=True)
        self.assertEqual(overseas.item.metadata["_publication_target_market"]["market"], "unknown")

    def test_listed_row_binds_only_the_same_legal_name(self):
        record, stats = self.review("가온펀드, 한빛정밀 인수", allow_network=True)
        row = stats["retrieved_evidence"][0]["record"]
        other = NewsItem("가온펀드, 한빛정밀테크 인수", "https://reader.example/deal/2", "fixture")
        self.assertTrue(official.verified_official_party(other, "한빛정밀", row, self.cutoff.date()))
        self.assertFalse(official.verified_official_party(other, "한빛정밀테크", row, self.cutoff.date()))
        self.assertFalse(official.valid_official_row(dict(row, stock_code=""), self.cutoff.date()))


if __name__ == "__main__":
    unittest.main()
