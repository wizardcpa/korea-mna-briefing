"""Date-bounded country evidence from a company's reviewed official address."""
from __future__ import annotations

from hashlib import sha256
import json
import re
from http.client import HTTPException
import unicodedata
from datetime import date
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from newsclipper.models import NewsItem
from newsclipper.official_geography import KST, TTL_DAYS


_REGISTRY = Path(__file__).resolve().parents[1] / "config" / "verified-company-sites.json"
_MAX_PAGE_BYTES = 1024 * 1024


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _legal_name(name: str) -> str:
    return re.sub(r"^(?:주식회사|\(주\))\s*|\s*(?:주식회사|\(주\))$", "", _normalized(name)).strip()


@lru_cache(maxsize=1)
def _profiles() -> tuple[dict, ...]:
    return tuple(json.loads(_REGISTRY.read_text(encoding="utf-8"))["entities"])


def _profile(target: str) -> dict | None:
    name = _legal_name(target)
    matches = [r for r in _profiles() if name in {_legal_name(n) for n in [r["target"], *r["aliases"]]}]
    return matches[0] if len(matches) == 1 else None


@lru_cache(maxsize=64)
def _industry_link(names: tuple[str, ...], cues: tuple[str, ...]) -> re.Pattern:
    names_re = "(?:" + "|".join(re.escape(_normalized(n)) for n in names) + ")"
    cues_re = "(?:" + "|".join(re.escape(_normalized(c)).replace(r"\ ", r"\s*") for c in cues) + ")"
    # A sector attached to the name or its own descriptive predicate. A
    # sector elsewhere in a roundup or owned by another buyer is insufficient.
    description = r"(?:\s*(?:제조|생산|개발|전문|제조사|업체|기업|회사|브랜드|社|사)){0,4}"
    return re.compile(
        rf"(?<![a-z0-9가-힣]){cues_re}(?:\s*\([a-z0-9 ]{{2,40}}\))?{description}\s*['‘“\"]?{names_re}"
        rf"(?=$|[^a-z0-9가-힣]|(?:은|는|이|가|의|을|를|와|과)(?=$|\W))"
        rf"|(?<![a-z0-9가-힣]){names_re}(?:은|는|이|가)?\s*[,，(]?\s*"
        rf"(?:국내\s+|기능성\s+|스마트폰\s+등에\s+쓰이는\s+)?{cues_re}"
        rf"(?:\s*\([a-z]+\))?(?:(?:을|를)\s*(?:제조|생산|개발)(?:한다|하는\s+(?:회사|기업|업체))"
        rf"|{description}(?:이다|다|입니다|로서)?(?=\s*(?:$|[)）,.?!…⋯])))"
    )


def verified_site_evidence(target: str, items: list[NewsItem], day: date, *, renew=None) -> list[dict]:
    row = _profile(target)
    if row is None or day < date.fromisoformat(row["checked_on"]):
        return []
    names = (row["target"], *row["aliases"])
    linked = _industry_link(names, tuple(row["industry_cues"]))
    from newsclipper.geography_evidence import _location_evidence, _names_a_subsidiary

    supported = False
    for item in items:
        if item.published_at and item.published_at.astimezone(KST).date() > day:
            continue
        if any(_names_a_subsidiary(name, item.title) for name in names):
            return []
        for part in (item.title, item.raw_snippet):
            if any(code != row["country"] for name in names for code, _ in _location_evidence(part, name)):
                return []
            for clause in re.split(r"[.!?…⋯|]", _normalized(part)):
                if not (match := linked.search(clause)):
                    continue
                nearby = clause[max(0, match.start() - 20):match.end() + 35]
                if re.search(r"(?:본사|주소|국적|기업|제조사|업체|브랜드).{0,12}(?:아니|아닌|아님|사실무근|미확인)", nearby):
                    continue
                supported = True
    if not supported:
        return []
    checked = date.fromisoformat(row["checked_on"])
    if (day - checked).days > TTL_DAYS:
        checked = renew(row) if renew else None
        if checked is None or not 0 <= (day - checked).days <= TTL_DAYS:
            return []
    return [dict(target=target, country=row["country"], basis="verified_company_site",
                 source_url=row["source_url"], evidence_text=row["evidence_text"], checked_on=checked.isoformat())]


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def reverify_site(target: str, *, allow_network: bool = False, timeout: float = 5) -> bool:
    """Check a reviewed page on demand. Never refresh the country or verification date."""
    row = _profile(target)
    if not allow_network or not row:
        return False
    url = urlsplit(row["source_url"])
    if url.scheme != "https" or not url.hostname or url.netloc != url.hostname or url.fragment:
        return False
    # Only this exact registry URL is reachable. A link or a redirect cannot
    # select another page. Require the literal company and complete address,
    # including the original HQ or corporate address label.
    request = Request(row["source_url"], headers={"User-Agent": "MNA-Briefing/1.0 (official company site verification)"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            if response.headers.get_content_type() != "text/html":
                return False
            body = response.read(_MAX_PAGE_BYTES + 1)
            if len(body) > _MAX_PAGE_BYTES:
                return False
            encoding = response.headers.get_content_charset() or "utf-8"
            parser = _VisibleText()
            parser.feed(body.decode(encoding))
            parser.close()
    except (OSError, HTTPException, UnicodeError, LookupError):
        return False
    text = _normalized(" ".join(parser.parts))
    address = _normalized(row["page_address"])
    if _normalized(row["page_identity"]) not in text or address not in text:
        return False
    following = text.split(address, 1)[1][:40]
    return not re.match(r"(?:은|는|이|가)?\s*(?:(?:본사|회사|사업자|등록)\s*(?:주소)?(?:은|는|이|가)?\s*)?(?:아니|아님|이전했|아닙)", following)

def renew_site(row, day, checks, stats, *, live):
    """Reuse only a confirmation of this exact reviewed company, page and address."""
    digest = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    value = checks.get(digest)
    try:
        stamp = date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        stamp = None
    if stamp and 0 <= (day - stamp).days <= TTL_DAYS:
        return stamp
    # One bounded request at most per run, only for an otherwise matched,
    # expired profile. A change of address needs a new editorial review.
    if not live or stats.get("site_requests"):
        return None
    stats["site_requests"] = 1
    if not reverify_site(row["target"], allow_network=True, timeout=3):
        stats["site_recheck_failed"] = True
        return None
    checks[digest] = day.isoformat()
    return day
