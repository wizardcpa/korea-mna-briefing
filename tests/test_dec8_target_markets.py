from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from newsclipper import official_geography as registry
from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.geography_evidence import _location_evidence
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.registry_maintenance import directory_status
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets, target_market_label


CUTOFF = datetime.fromisoformat("2026-12-08T08:13:00+09:00")


def market(title, snippet=""):
    item = NewsItem(title, "https://example.org/current", "news", CUTOFF, snippet, origin="naver_news")
    classified = classify_item(item, load_queries())
    cluster = IssueCluster("test", classified, [classified])
    prepare_target_markets([cluster], CUTOFF.date())
    recheck_publication_target_markets([cluster], [classified], as_of=CUTOFF)
    return item.metadata["_publication_target_market"]


class EvidenceForBoundTargetsTest(TestCase):
    def test_foreign_country_describes_target_not_export_market_or_buyer(self):
        for title in ("세바, 튀르키예 동물백신 기업 '예시제약' 인수", "세바, 터키 제약회사 '예시제약' 인수"):
            result = market(title)
            self.assertEqual((result["country"], result["evidence"][0]["target"]), ("TR", "예시제약"))
            self.assertIn("튀르키예", target_market_label(result))
        for title in ("세바, 튀르키예 수출 기업 '예시제약' 인수", "세바, 튀르키예 수출 업체 예시제약 인수",
                      "튀르키예 세바, 예시제약 인수"):
            self.assertEqual(market(title)["country"], "")

    def test_registry_profiles_locate_issuer_only_in_target_role(self):
        for title, target in (
            ("[종목 브리핑] 이석환, 한익스프레스 지분 39.77% 매각 계약", "한익스프레스"),
            ("유진투자증권, 다올투자증권 경영권 인수 계약", "다올투자증권"),
            ("투자회사, 롯데렌탈 공개매수", "롯데렌탈"),
        ):
            result = market(title)
            self.assertEqual((result["country"], result["evidence"][0]["target"]), ("KR", target))
            self.assertIn("kind.krx.co.kr", result["evidence"][0]["source_url"])
        self.assertEqual(market("다올투자증권, 미국 회사 애스터 인수")["country"], "US")
        self.assertEqual(market("제삼자, 한익스프레스 미국 자회사 애스터 인수")["country"], "")

    def test_letterboxd_registry_distinguishes_target_from_buyer_and_seller(self):
        title = "NYT, 영화 리뷰 플랫폼 레터박스드 4300억원에 인수"
        result = market(title, "미국 인수사는 캐나다 지주회사 타이니로부터 인수키로 했다.")
        self.assertEqual((result["country"], result["foreign_only"]), ("NZ", True))
        self.assertIn("companiesoffice.govt.nz", result["evidence"][0]["source_url"])
        self.assertEqual(list(_location_evidence("어느필름은 2011년 뉴질랜드 오클랜드에서 설립됐다.", "어느필름")), [])

    def test_expired_directory_binds_exact_listed_name_only_through_live_overview(self):
        # 12/08 used an expired directory only when the article printed the
        # stock code. 12/09: the refresh failed again and no Korean party could
        # be looked up. DART codes do not change, and the live overview must
        # still confirm the legal name, the stock code and a Korean head office.
        day = datetime.now(registry.KST).date()
        name = "한빛물류"
        entity = "00123456"
        stock = "014130"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "listed.json"
            self.assertTrue(registry.save_listed_directory(path, {name: [[entity, stock]]}, day - timedelta(days=8)))
            self.assertIsNone(registry.load_listed_directory(path, day))
            self.assertIn("8일 경과", directory_status(path, day)[1])
            headers = {"DART_API_KEY": "test", registry.NO_DOWNLOAD_ENV: str(path)}

            def item(snippet):
                return NewsItem("박민수, 한빛물류 지분 39% 매각", "https://example.org/sale", "news",
                                raw_snippet=snippet)

            def overview(code, legal=name):
                return json.dumps(dict(status="000", corp_name=legal, corp_code=entity, stock_code=code,
                                       adres="경기도 화성시 동탄대로 1")).encode()

            with patch.dict(os.environ, headers), patch.object(registry, "_read") as fetch:
                lookup = registry.OfficialCountryLookup({}, day, True, float("inf"), 1, listed_directory_path=path)
                # A code printed for this exact name must agree with the directory.
                for snippet in ("한빛물류(999999)", "한빛물류(014130)와 한빛물류(999999)"):
                    self.assertIsNone(lookup.resolve_listed(item(snippet), name))
                fetch.assert_not_called()
                for snippet in ("", "다른한빛물류(999999)", "한빛물류(014130) 최대주주가 주식매매계약을 공시했다."):
                    fetch.reset_mock(return_value=True)
                    fetch.return_value = overview(stock)
                    fresh = registry.OfficialCountryLookup({}, day, True, float("inf"), 1, listed_directory_path=path)
                    row = fresh.resolve_listed(item(snippet), name)
                    self.assertEqual((row["stock_code"], row["country"]), (stock, "KR"))
                    self.assertIn("company.json", fetch.call_args.args[0])
                    self.assertEqual(fresh.stats["listed_directory"], "stale_cache")
                # The live overview decides: a changed stock code or legal name fails.
                for response in (overview("999999"), overview(stock, "한빛로지스")):
                    fetch.return_value = response
                    fresh = registry.OfficialCountryLookup({}, day, True, float("inf"), 1, listed_directory_path=path)
                    self.assertIsNone(fresh.resolve_listed(item(""), name))
