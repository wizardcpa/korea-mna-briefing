"""Country evidence from registered entities named by the current transaction."""
from __future__ import annotations

import io
import http.client
import json
import os
import re
import ssl
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from newsclipper import name_history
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
# A listed issuer's exact legal name, unique among KRX-listed companies in the
# DART company directory, binds a headline party to that issuer. The registry
# overview must still report a Korean head-office address.
LISTED_BASIS = "dart_listed_exact_name"
LISTED_CODE_BASIS = "dart_listed_article_stock_code"
UNLISTED_BASIS = "dart_unlisted_exact_target"
LISTED_DIRECTORY_TTL_DAYS = 7
# DART corp codes never change, and every directory match is re-read from the
# live company overview (legal name, stock code, head-office address). An older
# snapshot therefore stays a safe index after a failed weekly refresh.
STALE_DIRECTORY_MAX_DAYS = TTL_DAYS
# Set by the daily Actions run: the send path never downloads the bulk
# directory itself (dart-directory-refresh.yml does that weekly).
NO_DOWNLOAD_ENV = "DART_DIRECTORY_NO_DOWNLOAD_PATH"
LISTED_DIRECTORY_MIN_ENTRIES = 500
STOCK_CODE = re.compile(r"[0-9A-Z]{6}")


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
        if row.get("match_basis") in {LISTED_BASIS, LISTED_CODE_BASIS} and not STOCK_CODE.fullmatch(str(row.get("stock_code") or "")):
            return False
        if row.get("match_basis") == UNLISTED_BASIS:
            number = row.get("business_number")
            if (row.get("stock_code") or not isinstance(number, str) or not number
                    or name_history.business_number(number) != number):
                return False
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


def _article_stock_codes(item: NewsItem, name: str) -> set[str]:
    # Only a code attached to this exact issuer's name can identify it.
    pattern = rf"(?<!\w){re.escape(name)}\s*[(（]([0-9]{{6}})[)）]"
    return set(re.findall(pattern, item.title + " | " + item.raw_snippet, re.I))


def _explicitly_unlisted(item: NewsItem, name: str) -> bool:
    descriptor = r"비상장\s*(?:회사|기업|법인|업체|사)"
    token = re.escape(name)
    return bool(re.search(
        rf"{descriptor}\s*(?:인\s*)?['‘“]?{token}(?=\W|$|(?:[은는이가의을를]|이다|다)(?:\W|$))"
        rf"|(?<!\w){token}(?:은|는|이|가)?\s*[(（]?{descriptor}", item.title + " | " + item.raw_snippet,
    ))


@dataclass(frozen=True)
class UnlistedSubject:
    names: tuple[str, ...]
    identity: dict | None = None
    required_number: str = ""

    def matches(self, legal: str, number: str) -> bool:
        return (_dart_name(legal) in {_dart_name(n) for n in self.names}
                and (not self.required_number or self.required_number == number))


def unlisted_subject(item: NewsItem, name: str, day: date) -> UnlistedSubject | None:
    """Restrict the full-directory fallback to an independently supported company target."""
    text = item.title + " | " + item.raw_snippet
    if (item.origin == "dart" or _bound_id(item, name)[1] or LEGAL_SUFFIX.search(_lookup_name(item, name))
            or re.search(r"사업부|자회사|해외법인|해외 법인|영업권|펀드$|공장$|점포$|부동산$", name)
            or re.search(rf"(?<!\w){re.escape(name)}\s*[(（]\s*(?:LEI|DART|다트|[0-9]{{6}})", text, re.I)):
        return None
    profile = name_history.identity_for_item(name, item, day)
    if profile:
        return UnlistedSubject((profile["current_name"], *profile["former_names"]), profile, profile["business_number"])
    # A lone short label, a brand or a parent company is insufficient. The
    # snippet must also explicitly name the subject of an ownership transfer.
    if not re.fullmatch("[가-힣]{4,30}", name) or _lookup_name(item, name):
        return None
    token = rf"(?<!\w){re.escape(name)}"
    if not (re.search(token + r"(?:을|를|의)?(?=\W|$)", item.title)
            and re.search(token + r"(?:의)?\s*(?:(?:경영권|지분(?:\s*[\d.]+%)?)\s*)?(?:재?매각|인수|공개매수)"
                          r"|" + token + r"(?:을|를)\s*인수", item.raw_snippet)):
        return None
    if re.search(r"브랜드|상표권|사업부|자회사|현지법인|사업자(?:등록)?번호|법인등록번호", text):
        return None
    # Subsequent reporting need not repeat the history. Without an independent
    # link, require the exact current name and registered number from DART.
    profile = name_history.reviewed_identity(name, day)
    if profile:
        if name != profile["current_name"] or re.search("옛|사명|동명이|별개|오보", text):
            return None
        return UnlistedSubject((name,), required_number=profile["business_number"])
    return UnlistedSubject((name,))


def _matches(item: NewsItem, name: str, row: dict, day: date) -> bool:
    query = _lookup_name(item, name)
    registry, identifier = _bound_id(item, name)
    if identifier and (row["registry"], row["registry_id"]) != (registry, identifier):
        return False
    if row["registry"] == "dart":
        if row.get("match_basis") == UNLISTED_BASIS:
            subject = unlisted_subject(item, name, day)
            return bool(subject and subject.matches(row["canonical_name"], row["business_number"]))
        if row.get("match_basis") in {LISTED_BASIS, LISTED_CODE_BASIS}:
            if _explicitly_unlisted(item, name):
                return False
            codes = _article_stock_codes(item, name)
            if codes or row["match_basis"] == LISTED_CODE_BASIS:
                return codes == {row.get("stock_code")} and _dart_name(name) == _dart_name(row["canonical_name"])
        if not identifier and not (query and re.search(KR_FORM, query)) and row.get("match_basis") == LISTED_BASIS:
            # Produced only for a name unique among listed issuers; the bound
            # party must still be that exact legal name.
            return _dart_name(name) == _dart_name(row["canonical_name"])
        return bool((identifier or (query and re.search(KR_FORM, query))) and _dart_name(query or name) == _dart_name(row["canonical_name"]))
    return _normalized(query) == _normalized(row["canonical_name"]) if query else bool(identifier)


def verified_official_party(item: NewsItem, name: str, row: dict, day: date) -> bool:
    return valid_official_row(row, day) and _matches(item, name, row, day)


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


class DartRegistryStatus(ValueError):
    """Only OpenDART's three-digit code is safe to retain, never its message."""

    def __init__(self, status: str):
        self.status = status if re.fullmatch(r"[0-9]{3}", status) else "unknown"
        super().__init__(self.status)


def registry_error_type(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return f"http_{error.code}" if isinstance(error.code, int) and 100 <= error.code <= 599 else "http_error"
    if isinstance(error, urllib.error.URLError):
        if isinstance(error.reason, Exception):
            return registry_error_type(error.reason)
        return "network"
    if isinstance(error, ssl.SSLCertVerificationError):
        return "tls_verification"
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, DartRegistryStatus):
        return "dart_status_" + error.status
    if isinstance(error, (OSError, http.client.HTTPException)):
        return "network"
    return "invalid_response"


def transient_registry_error(error: Exception) -> bool:
    # A throttling/maintenance response may require a delay longer than this pass.
    # Defer to the next run rather than retrying ahead of the server's instruction.
    if isinstance(error, urllib.error.HTTPError) and (error.headers or {}).get("Retry-After", "0").strip() != "0":
        return False
    return registry_error_type(error) in {
        "timeout", "network", "http_408", "http_425", "http_429", "http_500",
        "http_502", "http_503", "http_504", "dart_status_800",
    }


class _RegistryUnavailable(Exception):
    """Request failed or exhausted its provider budget; diagnostics are already recorded."""


def _company_overview(payload: bytes) -> dict:
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("Invalid DART company response")
    status = str(data.get("status", ""))
    if status not in {"000", "013", "014"}:
        raise DartRegistryStatus(status)
    return data


def _dart_directories(payload: bytes) -> tuple[dict[str, set[str]], dict[str, list[list[str]]]]:
    """Index all names and listed names in one pass over the same DART archive."""
    # On API errors this endpoint returns a small XML status instead of a ZIP.
    if payload.lstrip().startswith(b"<") and len(payload) <= 65_536:
        raise DartRegistryStatus(ET.fromstring(payload).findtext("status") or "")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        member = archive.getinfo("CORPCODE.xml")
        if member.file_size > 80_000_000:
            raise ValueError("Oversized DART directory")
        directory: dict[str, set[str]] = {}
        listed: dict[str, list[list[str]]] = {}
        with archive.open(member) as source:
            for _, row in ET.iterparse(source, events=("end",)):
                if row.tag == "list":
                    code = (row.findtext("corp_code") or "").strip()
                    stock = (row.findtext("stock_code") or "").strip()
                    name = _dart_name(row.findtext("corp_name") or "")
                    if name and re.fullmatch(r"\d{8}", code):
                        directory.setdefault(name, set()).add(code)
                        if STOCK_CODE.fullmatch(stock) and [code, stock] not in listed.setdefault(name, []):
                            listed[name].append([code, stock])
                    row.clear()
    return directory, listed


def _valid_listed_directory(names) -> bool:
    return isinstance(names, dict) and bool(names) and all(
        isinstance(name, str) and name and isinstance(rows, list) and rows and all(
            isinstance(row, list) and len(row) == 2 and isinstance(row[0], str) and isinstance(row[1], str)
            and re.fullmatch(r"[0-9]{8}", row[0]) and STOCK_CODE.fullmatch(row[1]) for row in rows)
        for name, rows in names.items()
    )


def load_directory_snapshot(path: str | Path | None, day: date, *, max_age_days=LISTED_DIRECTORY_TTL_DAYS) -> dict | None:
    """Share one validated disk snapshot across both geography passes."""
    if path is None:
        return None
    try:
        target = Path(path).resolve()
        stat = target.stat()
    except OSError:
        return None
    stored = _read_directory_snapshot(target, stat.st_ino, stat.st_mtime_ns, stat.st_size)
    if stored and 0 <= (day - date.fromisoformat(stored["fetched_on"])).days <= max_age_days:
        return stored
    return None


@lru_cache(maxsize=1)
def _read_directory_snapshot(path: Path, inode: int, mtime_ns: int, size: int) -> dict | None:
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        date.fromisoformat(stored["fetched_on"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    names = stored.get("names") if isinstance(stored, dict) else None
    if (type(stored.get("schema_version")) is not int or stored["schema_version"] != 1
            or not _valid_listed_directory(names)):
        return None
    all_names = stored.get("all_names")
    if not (isinstance(all_names, dict) and all_names and all(
        isinstance(name, str) and name and isinstance(codes, list) and codes
        and all(isinstance(code, str) and re.fullmatch(r"[0-9]{8}", code) for code in codes)
        for name, codes in all_names.items()
    ) and all(code in all_names.get(name, ()) for name, rows in names.items() for code, _ in rows)):
        stored.pop("all_names", None)
    return stored


def load_listed_directory(path: str | Path | None, day: date) -> dict | None:
    snapshot = load_directory_snapshot(path, day)
    return snapshot["names"] if snapshot else None


def save_listed_directory(path: str | Path, names: dict, day: date, *, all_names=None) -> bool:
    target = Path(path)
    temporary = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as handle:
            temporary = Path(handle.name)
            snapshot = dict(schema_version=1, fetched_on=day.isoformat(), names=names)
            if all_names is not None:
                snapshot["all_names"] = {name: sorted(codes) for name, codes in all_names.items()}
            json.dump(snapshot, handle, ensure_ascii=False)
        temporary.replace(target)
        return True
    except OSError:
        return False
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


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

    def __init__(self, cache: dict, day: date, allow_network: bool, deadline: float, timeout: float, *,
                 max_requests: int = 6, listed_directory_path: str | Path | None = None):
        self.cache, self.day = cache, day
        self.live = allow_network and day == datetime.now(KST).date()
        self.timeout = timeout
        self.max_requests = max_requests
        self.dart_key = os.environ.get("DART_API_KEY")
        # Charge network time only to the provider actually queried. Publisher reads
        # and local evidence processing can occur between two registry lookups.
        seconds = max(0., deadline - time.monotonic())
        self.seconds_left = {"dart": seconds / 2, "gleif": seconds / 2 if self.dart_key else seconds}
        self.requests_left = {
            "dart": (max_requests + 1) // 2,
            "gleif": (max_requests + 1) // 2 if self.dart_key else max_requests,
        }
        self.loaded_snapshot = False
        self.directory = None
        self.listed = None
        self.listed_directory_path = listed_directory_path
        self.attempted = set()
        self.unlisted_conflicts = set()
        self.changed = False
        self.stats = dict(requests=0, errors=0, cache_hits=0, unresolved=0, budget_skipped=0, services={})
        for operation in ("dart_directory", "dart_company", "gleif"):
            self.stats["services"][operation] = dict(
                requests=0, retries=0, errors=0, error_types={}, cache_hits=0, budget_skipped=0, elapsed_seconds=0.,
            )

    def _note(self, operation, counter):
        self.stats["services"][operation][counter] += 1
        self.stats[counter] += 1

    def _error(self, operation, exc):
        label = registry_error_type(exc)
        counts = self.stats["services"][operation]["error_types"]
        counts[label] = counts.get(label, 0) + 1
        self.stats["last_error_type"] = type(exc).__name__

    def _fetch(self, operation, url, decode, limit=262144):
        provider = "gleif" if operation == "gleif" else "dart"
        service = self.stats["services"][operation]
        for attempt in range(2):
            if (self.requests_left[provider] <= 0 or self.stats["requests"] >= self.max_requests
                    or self.seconds_left[provider] <= 0):
                self._note(operation, "budget_skipped")
                if attempt:
                    self._note(operation, "errors")
                raise _RegistryUnavailable
            self.requests_left[provider] -= 1
            self._note(operation, "requests")
            if attempt:
                service["retries"] += 1
            started = time.monotonic()
            try:
                deadline = started + self.seconds_left[provider]
                # Bound the whole response, including slowly streaming bodies.
                payload = _read(url, min(deadline, started + self.timeout), limit, self.timeout)
                return decode(payload)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
                    http.client.HTTPException, ET.ParseError, zipfile.BadZipFile) as exc:
                self._error(operation, exc)
                if attempt or not transient_registry_error(exc):
                    self._note(operation, "errors")
                    raise _RegistryUnavailable from None
            finally:
                elapsed = time.monotonic() - started
                self.seconds_left[provider] -= elapsed
                service["elapsed_seconds"] = round(service["elapsed_seconds"] + elapsed, 3)

    def _restore_directory(self):
        if self.loaded_snapshot:
            return
        self.loaded_snapshot = True
        snapshot = load_directory_snapshot(self.listed_directory_path, self.day)
        status = "cache"
        if snapshot is None:
            # 12/08-12/09: the bulk download timed out before both sends and the
            # whole directory was dropped, so no Korean party could be looked up.
            snapshot = load_directory_snapshot(self.listed_directory_path, self.day,
                                               max_age_days=STALE_DIRECTORY_MAX_DAYS)
            status = "stale_cache"
        if snapshot is not None:
            self.listed = snapshot["names"]
            self.directory = snapshot.get("all_names")
            self.stats["listed_directory"] = status
            self.stats["listed_directory_fetched_on"] = snapshot["fetched_on"]
        no_download = os.environ.get(NO_DOWNLOAD_ENV)
        if (self.directory is None and no_download and self.listed_directory_path
                and Path(self.listed_directory_path).resolve() == Path(no_download)):
            # A listed-only snapshot still serves exact listed names; unlisted
            # legal names wait for the weekly refresh.
            self.directory = {}
            self.stats["full_directory"] = "not_downloaded"

    def resolve(self, item: NewsItem, name: str) -> dict | None:
        registry, identifier = _bound_id(item, name)
        query = _lookup_name(item, name)
        if not query and not identifier:
            return None
        korean = registry == "dart" or (not identifier and bool(re.search(KR_FORM, query)))
        key = (f"{registry}:{identifier}" if identifier else "legal-name:" + _normalized(query))
        operation = "dart_company" if korean and self.dart_key else "gleif"
        cached = self.cache.get(key)
        if isinstance(cached, dict) and verified_official_party(item, name, cached, self.day):
            self._note("dart_company" if cached.get("registry") == "dart" else "gleif", "cache_hits")
            return cached
        if not self.live or key in self.attempted:
            return None
        self.attempted.add(key)
        try:
            if korean and self.dart_key:
                code = identifier
                if not code:
                    self._restore_directory()
                    if self.directory is None:
                        self._fetch_directories()
                    codes = self.directory.get(_dart_name(query), set())
                    if len(codes) != 1:
                        self.stats["unresolved"] += 1
                        return None
                    code = next(iter(codes))
                url = DART + "company.json?" + urllib.parse.urlencode({"corp_code": code, "crtfc_key": self.dart_key})
                result = _dart_country(query or name, code, self._fetch(operation, url, _company_overview), self.day)
            elif registry == "dart":
                return None
            elif identifier:
                result = _gleif_country(query, self._fetch(operation, _source_url("gleif", identifier), json.loads),
                                        self.day, identifier=identifier)
            else:
                params = urllib.parse.urlencode({"filter[entity.legalName]": query, "page[size]": "20"})
                result = _gleif_country(query, self._fetch(operation, GLEIF + "?" + params, json.loads), self.day)
        except _RegistryUnavailable:
            return None
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self._error(operation, error)
            self._note(operation, "errors")
            return None
        if result:
            self.cache[key] = result
            self.cache[result["registry"] + ":" + result["registry_id"]] = result
            self.changed = True
        else:
            self.stats["unresolved"] += 1
        return result

    def _fetch_directories(self) -> None:
        # A failed bulk request must not be retried once per article. Keep a
        # previously loaded listed cache usable if the full directory fails.
        self.directory = {}
        url = DART + "corpCode.xml?" + urllib.parse.urlencode({"crtfc_key": self.dart_key})
        self.directory, self.listed = self._fetch("dart_directory", url, _dart_directories, 15_000_000)
        self.loaded_snapshot = True
        self.stats["listed_directory"] = "fetched"
        if self.listed_directory_path and len(self.listed) >= LISTED_DIRECTORY_MIN_ENTRIES:
            if not save_listed_directory(self.listed_directory_path, self.listed, self.day, all_names=self.directory):
                self.stats["listed_directory_write_failed"] = True

    def _listed_directory(self) -> dict:
        self._restore_directory()
        if self.listed is None:
            self.listed = {}
            if self.directory is None:
                self._fetch_directories()
        return self.listed

    def resolve_unlisted(self, item: NewsItem, name: str, subject: UnlistedSubject) -> dict | None:
        """Use only the existing full snapshot, never a second bulk download."""
        names = {_dart_name(n) for n in subject.names}
        self._restore_directory()
        codes = {code for n in names for code in (self.directory or {}).get(n, ())}
        if len(codes) > 1 or any(n in (self.listed or {}) for n in names):
            self.unlisted_conflicts.add(name)
            return None
        if not codes:
            return None
        code = codes.pop()
        key = "unlisted-target:" + code
        cached = self.cache.get(key)
        if (isinstance(cached, dict) and cached.get("registry_id") == code
                and cached.get("match_basis") == UNLISTED_BASIS
                and verified_official_party(item, name, cached, self.day)):
            self._note("dart_company", "cache_hits")
            return cached
        if not self.live or not self.dart_key or key in self.attempted:
            return None
        self.attempted.add(key)
        url = DART + "company.json?" + urllib.parse.urlencode({"corp_code": code, "crtfc_key": self.dart_key})
        try:
            overview = self._fetch("dart_company", url, _company_overview)
        except _RegistryUnavailable:
            return None
        legal = overview.get("corp_name")
        number = name_history.business_number(overview.get("bizr_no"))
        result = None
        registration = str(overview.get("jurir_no") or "").strip().replace("-", "")
        if (isinstance(legal, str) and number and subject.matches(legal, number)
                and (not subject.identity or not registration
                     or registration == subject.identity["number_sources"][0]["corporation_number"])
                and overview.get("corp_cls") == "E" and not str(overview.get("stock_code") or "").strip()):
            result = _dart_country(legal, code, overview, self.day)
        if result:
            result.update(match_basis=UNLISTED_BASIS, business_number=number)
            self.cache[key] = result
            self.changed = True
            return result
        self.stats["unresolved"] += 1
        if overview.get("status") == "000":
            self.unlisted_conflicts.add(name)
        return None

    def resolve_listed(self, item: NewsItem, name: str) -> dict | None:
        """Bind an exact KRX-listed legal name, then confirm a Korean head office in DART."""
        normalized = _dart_name(name)
        if _explicitly_unlisted(item, name) or len(normalized) < 2 or re.fullmatch(r"[\d\W_]+", normalized):
            return None
        operation = "dart_company"
        codes = _article_stock_codes(item, name)
        if len(codes) > 1:
            return None
        name_key = "listed-name:" + normalized
        key = name_key + ":" + next(iter(codes)) if codes else name_key
        cached = self.cache.get(key) or self.cache.get(name_key)
        if isinstance(cached, dict) and verified_official_party(item, name, cached, self.day):
            self._note("dart_company" if cached.get("registry") == "dart" else "gleif", "cache_hits")
            return cached
        if not self.live or not self.dart_key or key in self.attempted:
            return None
        self.attempted.add(key)
        try:
            matches = self._listed_directory().get(normalized, [])
            basis = LISTED_BASIS
            if codes:
                if len(matches) > 1:
                    basis = LISTED_CODE_BASIS
                matches = [pair for pair in matches if pair[1] in codes]
            if len(matches) != 1:
                self.stats["unresolved"] += 1
                return None
            code, stock = matches[0]
            url = DART + "company.json?" + urllib.parse.urlencode({"corp_code": code, "crtfc_key": self.dart_key})
            overview = self._fetch(operation, url, _company_overview)
            result = _dart_country(name, code, overview, self.day)
            if result and str(overview.get("stock_code") or "").strip() == stock:
                result.update(stock_code=stock, match_basis=basis)
            else:
                result = None
        except _RegistryUnavailable:
            return None
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self._error(operation, error)
            self._note(operation, "errors")
            return None
        if not result or not verified_official_party(item, name, result, self.day):
            self.stats["unresolved"] += 1
            return None
        self.cache[name_key if basis == LISTED_BASIS else key] = result
        self.changed = True
        return result
