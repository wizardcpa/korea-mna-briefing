"""Country evidence from registered entities named by the current transaction."""
from __future__ import annotations

import io
import http.client
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone

from newsclipper.country_codes import ISO_ALPHA2
from newsclipper.models import NewsItem


API_METHOD = "official_registry_api"
TTL_DAYS = 90
GLEIF = "https://api.gleif.org/api/v1/lei-records"
DART = "https://opendart.fss.or.kr/api/"
LEGAL_SUFFIX = re.compile(
    r"\b(?:Inc(?:orporated)?|Corp(?:oration)?|Limited|Ltd|LLC|PLC|GmbH|SARL|S\.A\.|B\.V\.|AG|K\.K\.)\.?$", re.I
)
KR_FORM = r"(?:주식회사|유한회사|유한책임회사|합자회사|합명회사|㈜|\(주\))"
KR_ADDRESS = re.compile(
    r"^(?:\(\d{5}\)\s*)?(?:대한민국\s+)?(?:서울(?:특별시)?|(?:부산|대구|인천|광주|대전|울산)(?:광역시)?|"
    r"세종(?:특별자치시)?|경기(?:도)?|(?:강원|전북|제주)(?:특별자치도|도)?|"
    r"(?:충청|전라|경상)[남북]도|(?:충|전|경)[남북])\s"
)
KST = timezone(timedelta(hours=9))


def _normalized(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).split()).casefold()


def _dart_name(name: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"^(?:주식회사|\(주\))\s*|\s*(?:주식회사|\(주\))$", "", _normalized(name)))


def _lookup_name(item: NewsItem, bound: str) -> str:
    """Require a named legal entity or its explicit same-source expansion."""
    title = f"{item.title} | {item.raw_snippet}"
    token = re.escape(bound)
    if re.search(KR_FORM, bound) or LEGAL_SUFFIX.search(bound):
        return bound
    end = r"(?=$|[^\w]|(?:이|가|은|는|을|를|와|과|의|에서|으로)(?=$|[^\w]))"
    korean = re.search(rf"(?<![\w])({KR_FORM}\s*{token}){end}|(?<![\w])({token}\s*{KR_FORM}){end}", title)
    if korean:
        return korean[1] or korean[2]
    for match in re.finditer(rf"(?<![\w]){token}\s*\(([^|()\n]{{4,100}})\)", title):
        if LEGAL_SUFFIX.search(match[1]):
            return match[1].strip()
    return ""


def _source_url(registry: str, identifier: str) -> str:
    if registry == "gleif":
        return f"{GLEIF}/{identifier}"
    return f"https://dart.fss.or.kr/dsae001/selectPopup.ax?selectKey={identifier}"


def _row(registry: str, identifier: str, legal: str, address: str, country: str, day: date) -> dict:
    return dict(registry=registry, registry_id=identifier, canonical_name=legal, country=country,
                registered_address=address, relationship="exact_legal_entity", checked_at=day.isoformat(),
                source_url=_source_url(registry, identifier), verification_method=API_METHOD,
                evidence_text=f"{legal} | {identifier} | {address} | {country}")


def valid_official_row(row: dict, day: date) -> bool:
    try:
        registered, identifier = row["registry"], row["registry_id"]
        legal, address, country = row["canonical_name"], row["registered_address"], row["country"]
        checked = date.fromisoformat(row["checked_at"])
    except (KeyError, ValueError, TypeError):
        return False
    if not all(isinstance(v, str) and v for v in (registered, identifier, legal, address, country)):
        return False
    if (not 0 <= (day - checked).days <= TTL_DAYS or country not in ISO_ALPHA2
            or row.get("verification_method") != API_METHOD or row.get("relationship") != "exact_legal_entity"
            or row.get("source_url") != _source_url(registered, identifier)
            or row.get("evidence_text") != f"{legal} | {identifier} | {address} | {country}"):
        return False
    if registered == "dart":
        return bool(re.fullmatch(r"\d{8}", identifier) and country == "KR" and KR_ADDRESS.match(address))
    return bool(registered == "gleif" and re.fullmatch(r"[A-Z0-9]{18}\d{2}", identifier)
                and row.get("registry_status") == "ISSUED" and row.get("entity_status") == "ACTIVE"
                and row.get("address_country") == country)


def _bound_id(item: NewsItem, name: str) -> tuple[str, str]:
    if item.origin == "dart" and _dart_name(item.title.partition(" - ")[0]) == _dart_name(name):
        code = str(item.metadata.get("corp_code") or "")
        if re.fullmatch(r"\d{8}", code):
            return "dart", code
    matched = re.findall(
        rf"(?<!\w){re.escape(name)}\s*\(\s*(?:LEI\s*[:：]?\s*([A-Z0-9]{{18}}\d{{2}})|"
        r"(?:DART|다트)\s*고유번호\s*[:：]?\s*(\d{8}))\s*\)",
        f"{item.title} | {item.raw_snippet}",
    )
    if len(set(matched)) == 1:
        lei, dart = matched[0]
        return ("gleif", lei) if lei else ("dart", dart)
    return "", ""


def official_lookup_candidate(item: NewsItem, name: str) -> bool:
    return bool(_lookup_name(item, name) or _bound_id(item, name)[1])


def _matches(item: NewsItem, name: str, row: dict) -> bool:
    query = _lookup_name(item, name)
    registry, identifier = _bound_id(item, name)
    if identifier and (row["registry"], row["registry_id"]) != (registry, identifier):
        return False
    if row["registry"] == "dart":
        return bool((identifier or (query and re.search(KR_FORM, query))) and _dart_name(query or name) == _dart_name(row["canonical_name"]))
    return _normalized(query) == _normalized(row["canonical_name"]) if query else bool(identifier)


def verified_official_party(item: NewsItem, name: str, row: dict, day: date) -> bool:
    return valid_official_row(row, day) and _matches(item, name, row)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _read(url: str, deadline: float, max_bytes: int, timeout: float) -> bytes:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    opener = urllib.request.build_opener(_NoRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": "Korea-MNA-Briefing/1.0", "Accept-Encoding": "identity"})
    with opener.open(request, timeout=min(remaining, timeout)) as response:
        payload = bytearray()
        while time.monotonic() < deadline:
            chunk = response.read1(min(65536, max_bytes + 1 - len(payload)))
            if not chunk:
                return bytes(payload)
            payload.extend(chunk)
            if len(payload) > max_bytes:
                raise ValueError("Registry response exceeded size budget")
    raise TimeoutError


def _gleif_country(query: str, data: dict, day: date, *, identifier: str = "") -> dict | None:
    rows = data.get("data")
    if identifier:
        if not isinstance(rows, dict) or rows.get("id") != identifier:
            return None
        rows = [rows]
    elif not isinstance(rows, list) or data.get("meta", {}).get("pagination", {}).get("total") != len(rows):
        return None
    matches = []
    for row in rows:
        attributes = row["attributes"]
        entity = attributes["entity"]
        legal = entity["legalName"]["name"]
        if (identifier and not query) or _normalized(legal) == _normalized(query):
            matches.append((row, attributes, entity, legal))
    if len(matches) != 1:
        return None
    row, attributes, entity, legal = matches[0]
    identifier = row["id"]
    if attributes.get("lei") != identifier or row.get("type") != "lei-records":
        return None
    legal_address = entity["legalAddress"]
    country = legal_address["country"]
    address = " ".join(str(part) for part in [*(legal_address.get("addressLines") or []), legal_address.get("city")] if part)
    result = _row("gleif", identifier, legal, address, country, day)
    result.update(address_country=country, registry_status=attributes["registration"]["status"], entity_status=entity["status"])
    return result if valid_official_row(result, day) else None


def _dart_directory(payload: bytes) -> dict[str, set[str]]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        member = archive.getinfo("CORPCODE.xml")
        if member.file_size > 80_000_000:
            raise ValueError("Oversized DART directory")
        result: dict[str, set[str]] = {}
        with archive.open(member) as source:
            for _, row in ET.iterparse(source, events=("end",)):
                if row.tag == "list":
                    code = row.findtext("corp_code") or ""
                    name = _dart_name(row.findtext("corp_name") or "")
                    if name and re.fullmatch(r"\d{8}", code):
                        result.setdefault(name, set()).add(code)
                    row.clear()
    return result


def _dart_country(query: str, code: str, overview: dict, day: date) -> dict | None:
    if overview.get("status") != "000" or overview.get("corp_code") != code:
        return None
    legal, address = overview.get("corp_name"), overview.get("adres")
    if not isinstance(legal, str) or not isinstance(address, str) or _dart_name(legal) != _dart_name(query):
        return None
    result = _row("dart", code, legal, address.strip(), "KR", day)
    return result if valid_official_row(result, day) else None


class OfficialCountryLookup:
    """One bounded lookup pass. Cache entries can be reused across unrelated article URLs."""

    def __init__(self, cache: dict, day: date, allow_network: bool, deadline: float, timeout: float):
        self.cache, self.day, self.deadline = cache, day, deadline
        self.live = allow_network and day == datetime.now(KST).date()
        self.timeout = timeout
        self.dart_key = os.environ.get("DART_API_KEY")
        self.directory = None
        self.attempted = set()
        self.changed = False
        self.stats = dict(requests=0, errors=0, cache_hits=0, unresolved=0, budget_skipped=0)

    def _fetch(self, url: str, limit: int = 262144) -> bytes:
        if self.stats["requests"] >= 6 or time.monotonic() >= self.deadline:
            self.stats["budget_skipped"] += 1
            raise TimeoutError
        self.stats["requests"] += 1
        return _read(url, self.deadline, limit, self.timeout)

    def resolve(self, item: NewsItem, name: str) -> dict | None:
        registry, identifier = _bound_id(item, name)
        query = _lookup_name(item, name)
        if not query and not identifier:
            return None
        korean = registry == "dart" or (not identifier and bool(re.search(KR_FORM, query)))
        key = (f"{registry}:{identifier}" if identifier else "legal-name:" + _normalized(query))
        cached = self.cache.get(key)
        if isinstance(cached, dict) and verified_official_party(item, name, cached, self.day):
            self.stats["cache_hits"] += 1
            return cached
        if not self.live or key in self.attempted:
            return None
        self.attempted.add(key)
        if self.stats["requests"] >= 6 or time.monotonic() >= self.deadline:
            self.stats["budget_skipped"] += 1
            return None
        try:
            if korean and self.dart_key:
                code = identifier
                if not code:
                    if self.directory is None:
                        self.directory = {}
                        archive = self._fetch(DART + "corpCode.xml?" + urllib.parse.urlencode({"crtfc_key": self.dart_key}), 15_000_000)
                        self.directory = _dart_directory(archive)
                    codes = self.directory.get(_dart_name(query), set())
                    if len(codes) != 1:
                        self.stats["unresolved"] += 1
                        return None
                    code = next(iter(codes))
                data = self._fetch(DART + "company.json?" + urllib.parse.urlencode({"corp_code": code, "crtfc_key": self.dart_key}))
                result = _dart_country(query or name, code, json.loads(data), self.day)
            elif registry == "dart":
                return None
            elif identifier:
                result = _gleif_country(query, json.loads(self._fetch(_source_url("gleif", identifier))),
                                        self.day, identifier=identifier)
            else:
                params = urllib.parse.urlencode({"filter[entity.legalName]": query, "page[size]": "20"})
                result = _gleif_country(query, json.loads(self._fetch(GLEIF + "?" + params)), self.day)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError,
                http.client.HTTPException, ET.ParseError, zipfile.BadZipFile):
            # API messages/exception URLs may contain a DART credential.
            self.stats["errors"] += 1
            return None
        if result:
            self.cache[key] = result
            self.cache[result["registry"] + ":" + result["registry_id"]] = result
            self.changed = True
        else:
            self.stats["unresolved"] += 1
        return result
