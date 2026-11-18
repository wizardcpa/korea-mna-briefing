from copy import deepcopy
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.official_geography import KST, _dart_country, _gleif_country, _lookup_name


TODAY = datetime.now(KST).date()
LEI = "INR2EJN1ERAN0W5ZP974"


def candidate(name, *, title=None, snippet="", geography="unknown", url="https://news.example.com/article/1"):
    item = NewsItem(title or f"국내회사, {name} 인수", url, "fixture", raw_snippet=snippet,
                    metadata={"transaction_party_roles": {"target": [name]}})
    return ClassifiedItem(item, "확인 필요", "기타", "medium", 40, "", geography=geography)


def response(name="Altura GmbH", country="LU", identifier=LEI):
    return {"type": "lei-records", "id": identifier, "attributes": {
        "lei": identifier, "entity": {"legalName": {"name": name}, "status": "ACTIVE",
            "legalAddress": {"country": country, "city": "Luxembourg"},
            "headquartersAddress": {"country": "DE"}},
        "registration": {"status": "ISSUED"}}}


def documents(*rows, total=None):
    return {"data": rows, "meta": {"pagination": {"total": len(rows) if total is None else total}}}


class OfficialGeographyTests(unittest.TestCase):
    def test_gleif_unique_registration_uses_legal_country_and_survives_cross_url_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "countries.json"
            first = candidate("알투라", snippet="알투라(Altura GmbH)의 경영권 인수 계약을 체결했다.")
            answer = json.dumps(documents(response())).encode()
            with patch("newsclipper.official_geography._read", return_value=answer) as fetch:
                stats = enrich_unknown_geographies([first], as_of=TODAY, cache_path=cache, allow_network=True)
            self.assertEqual(stats["official_registry"]["requests"], 1)
            self.assertEqual(stats["requests"], 0)
            self.assertIn("api.gleif.org", fetch.call_args.args[0])
            row, = validated_geography_parties(first.item)
            self.assertEqual((row["country"], row["registry_id"], row["role"]), ("LU", LEI, "target"))
            self.assertEqual(json.loads(cache.read_text(encoding="utf-8"))["entities"]["legal-name:altura gmbh"]["registry_id"], LEI)
            copied = candidate("Altura GmbH", url="https://other.example.com/new-deal")
            with patch("newsclipper.official_geography._read", side_effect=AssertionError("offline")):
                stats = enrich_unknown_geographies([copied], as_of=TODAY + timedelta(days=1), cache_path=cache)
            self.assertEqual(stats["official_registry"]["cache_hits"], 1)
            self.assertEqual(validated_geography_parties(copied.item)[0]["country"], "LU")
            for day in (TODAY - timedelta(days=1), TODAY + timedelta(days=91)):
                other = candidate("Altura GmbH")
                enrich_unknown_geographies([other], as_of=day, cache_path=cache)
                self.assertFalse(validated_geography_parties(other.item))
            # A brand alone, without the source's named legal entity, cannot inherit a previous article's proof.
            other = candidate("알투라")
            enrich_unknown_geographies([other], as_of=TODAY, cache_path=cache)
            self.assertFalse(validated_geography_parties(other.item))

    def test_gleif_rejects_ambiguous_inactive_incomplete_or_wrong_registration(self):
        row = response()
        inactive, lapsed, wrong_country = deepcopy(row), deepcopy(row), deepcopy(row)
        inactive["attributes"]["entity"]["status"] = "INACTIVE"
        lapsed["attributes"]["registration"]["status"] = "LAPSED"
        wrong_country["attributes"]["entity"]["legalAddress"]["country"] = "XX"
        for data in (documents(row, row), documents(row, total=45), documents(inactive),
                     documents(lapsed), documents(wrong_country), documents(response("Altura Holdings GmbH"))):
            self.assertIsNone(_gleif_country("Altura GmbH", data, TODAY), data)
        self.assertIsNone(_gleif_country("", {"data": row}, TODAY, identifier="12345678901234567890"))

    def test_dart_unique_official_name_and_local_address(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("CORPCODE.xml", "<result><list><corp_code>00123456</corp_code><corp_name>새별</corp_name></list></result>")
        overview = {"status": "000", "corp_code": "00123456", "corp_name": "주식회사 새별", "adres": "전라남도 여수시 시청로 1"}
        item = candidate("새별", snippet="주식회사 새별은 양사 간 계약을 공시했다.")
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"DART_API_KEY": "test-key"}), patch(
            "newsclipper.official_geography._read", side_effect=[buf.getvalue(), json.dumps(overview).encode()],
        ) as fetch:
            path = Path(tmp) / "countries.json"
            stats = enrich_unknown_geographies([item], as_of=TODAY, cache_path=path, allow_network=True)
            self.assertNotIn("test-key", path.read_text(encoding="utf8") + str(stats) + repr(item))
            self.assertIn("corpCode.xml", fetch.call_args_list[0].args[0])
            self.assertIn("company.json", fetch.call_args_list[1].args[0])
        row, = validated_geography_parties(item.item)
        self.assertEqual((row["registry"], row["registry_id"], row["country"]), ("dart", "00123456", "KR"))
        self.assertIsNone(_dart_country("가온", "00123456", overview, TODAY))
        self.assertIsNone(_dart_country("새별", "00123456", dict(overview, adres="중국 상하이"), TODAY))
        self.assertFalse(_lookup_name(candidate("새별", snippet="주식회사 새별빛과 협력").item, "새별"))

    def test_qualified_lei_without_transliteration_and_partial_known_geography(self):
        item = candidate("알투라", snippet=f"알투라(LEI: {LEI}) 지분을 취득했다.", geography="korea_related")
        with patch("newsclipper.official_geography._read", return_value=json.dumps({"data": response()}).encode()) as fetch:
            enrich_unknown_geographies([item], as_of=TODAY, allow_network=True)
        self.assertTrue(fetch.call_args.args[0].endswith(LEI))
        row, = validated_geography_parties(item.item)
        self.assertEqual(row["country"], "LU")
        row["source_url"] = "https://example.com/fake"
        item.item.metadata["geography_evidence"]["parties"] = [row]
        self.assertFalse(validated_geography_parties(item.item))

    def test_no_network_on_historical_cutoff_and_failure_leaves_other_evidence_intact(self):
        item = candidate("Altura GmbH")
        with patch("newsclipper.official_geography._read", side_effect=AssertionError("future official proof")), patch(
            "newsclipper.geography_evidence._fetch_article", return_value=("<article></article>", item.item.url)
        ):
            stats = enrich_unknown_geographies([item], as_of=TODAY - timedelta(days=1), allow_network=True)
            self.assertEqual(stats["official_registry"]["requests"], 0)
        with patch("newsclipper.official_geography._read", side_effect=TimeoutError), patch(
            "newsclipper.geography_evidence._fetch_article", return_value=("<article></article>", item.item.url)
        ):
            stats = enrich_unknown_geographies([item], as_of=TODAY, allow_network=True)
            self.assertEqual(stats["official_registry"]["errors"], 1)
            self.assertFalse(validated_geography_parties(item.item))
