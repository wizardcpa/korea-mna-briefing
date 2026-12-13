"""Reviewed changes of a legal company name, used as dated identity evidence."""
from __future__ import annotations

import json
import re
import unicodedata
from copy import deepcopy
from datetime import date, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from newsclipper.dedupe import canonical_article_url_key
from newsclipper.models import NewsItem
from newsclipper.sources.title_recovery import _thebell_observation_key


_REGISTRY = Path(__file__).resolve().parents[1] / "config" / "company-name-history.json"
_KST = timezone(timedelta(hours=9))
_MAX_AGE_DAYS = 90


def _text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _name(value: str) -> str:
    return re.sub(r"^(?:주식회사|\(주\))\s*|\s*(?:주식회사|\(주\))$", "", _text(value)).strip()


def business_number(value: object) -> str:
    """Return digits of a checksum-valid Korean business number."""
    if not isinstance(value, str) or not re.fullmatch(r"(?:\d{10}|\d{3}-\d{2}-\d{5})", value.strip(), re.ASCII):
        return ""
    digits = value.strip().replace("-", "")
    if digits == "0000000000":
        return ""
    total = sum(int(d) * w for d, w in zip(digits, (1, 3, 7, 1, 3, 7, 1, 3, 5)))
    return digits if (total + int(digits[8]) * 5 // 10 + int(digits[-1])) % 10 == 0 else ""


@lru_cache(maxsize=1)
def _rows() -> tuple[dict, ...]:
    return tuple(json.loads(_REGISTRY.read_text(encoding="utf-8"))["entities"])


def _names(row: dict) -> set[str]:
    return {_name(x) for x in (row["current_name"], *row["former_names"])}


def _source_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        return parsed.netloc if parsed.scheme == "https" and parsed.hostname == parsed.netloc else ""
    except ValueError:
        return ""


def _consistent(row: dict) -> bool:
    identities = row["number_sources"]
    names = _names(row)
    number = business_number(row["business_number"])
    if (not number or row["country"] != "KR" or "Republic of Korea" not in row["evidence_text"]
            or row["current_name"] not in row["evidence_text"]
            or not identities or not re.fullmatch(r"[0-9]{13}", identities[0]["corporation_number"])
            or not row["former_names"] or len(names) != len(row["former_names"]) + 1
            or {_name(s["name"]) for s in identities} != names
            or {business_number(s["business_number"]) for s in identities} != {number}
            or len({s["corporation_number"] for s in identities}) != 1):
        return False
    sources = [s["source_url"] for s in identities] + [
        row["source_url"], row["rename_source"]["source_url"], row["company_source"]["source_url"],
    ]
    hosts = {_source_host(url) for url in sources}
    if "" in hosts or len(hosts) != len(sources):
        return False
    quote = _text(row["rename_source"]["evidence_text"])
    return all(name and name in quote for name in names)


def reviewed_identity(name: str, day: date) -> dict | None:
    """Return a unique, independently corroborated profile as known on this date."""
    if not isinstance(name, str) or not name.strip():
        return None
    name = _name(name)
    matches = [r for r in _rows() if name in _names(r)]
    if len(matches) != 1:
        return None
    row = matches[0]
    if not 0 <= (day - date.fromisoformat(row["checked_on"])).days <= _MAX_AGE_DAYS or not _consistent(row):
        return None
    if any(r is not row and business_number(r["business_number"]) == row["business_number"] for r in _rows()):
        return None
    return deepcopy(row)


def _same_report(row: dict, item: NewsItem) -> bool:
    """A verified name-change source can support another edition of that article."""
    reference = row["rename_source"]
    if (not item.published_at or item.published_at.astimezone(_KST).date() < date.fromisoformat(reference["published_on"])
            or not _source_host(item.url)):
        return False
    source = reference["source_url"]
    observation = _thebell_observation_key(source)
    if observation:
        return observation == _thebell_observation_key(item.url)
    return canonical_article_url_key(item.url) == canonical_article_url_key(source)


def identity_for_item(bound_name: str, item: NewsItem, day: date) -> dict | None:
    """Verify that a named transaction subject is the legal entity in this profile."""
    profile = reviewed_identity(bound_name, day)
    if not profile or (item.published_at and item.published_at.astimezone(_KST).date() > day):
        return None
    from newsclipper.geography_evidence import _location_evidence, _names_a_subsidiary

    names = _names(profile)
    name = re.escape(_name(bound_name))
    boundary = r"(?=$|[^가-힣a-z0-9]|(?:은|는|이|가|을|를|와|과|의|으로|로)(?=$|[^가-힣a-z0-9]))"
    fields = (_text(item.title), _text(item.raw_snippet))
    if not any(re.search(rf"(?<![가-힣a-z0-9]){name}{boundary}", field) for field in fields):
        return None
    if any(_names_a_subsidiary(n, item.title) for n in names):
        return None
    if any(code != profile["country"] for n in names for text in fields for code, _ in _location_evidence(text, n)):
        return None
    new = re.escape(_name(profile["current_name"]))
    former = "(?:" + "|".join(re.escape(_name(n)) for n in profile["former_names"]) + ")"
    former_qualifier = rf"(?<!\w){new}(?:은|는)?\s*[(,]?\s*(?:옛|구|舊|종전\s*사명)\s*"
    former_declaration = (
        former_qualifier + former + r"(?=$|[)\s.,]|으로|이다|였다)"
        + rf"|(?<!\w){former}(?:은|는|이|가|에서)?\s+{new}(?:으)?로\s+사명을?\s*변경(?:했다|하였다)"
    )
    industry = "(?:" + "|".join(re.escape(_text(c)).replace(r"\ ", r"\s*") for c in profile["industry_cues"]) + ")"
    linked_industry = (
        rf"{industry}\s*(?:전문\s*)?(?:제조사|제조업체|전문기업|업체)\s+{name}{boundary}"
        rf"|(?<!\w){name}(?:은|는)\s+{industry}(?:(?:와|과)\s*{industry})?"
        r"(?:을|를)\s*(?:설계·)?(?:제작|제조|생산)(?:하는|한다)"
    )
    supported = _same_report(profile, item)
    for field in fields:
        for clause in re.split(r"[.!?…⋯|]", field):
            if not any(n in clause for n in names):
                continue
            if re.search(former_qualifier, clause) and not re.search(former_declaration, clause):
                return None
            number = re.search(rf"(?<!\w){name}(?:은|는|의)?\s*[(,]?\s*사업자(?:등록)?번호(?:는|가)?\s*[:：]?\s*([0-9-]+)", clause)
            if number:
                if business_number(number[1]) != profile["business_number"]:
                    return None
                supported = True
            related = re.search(former_declaration, clause) or re.search(linked_industry, clause)
            if related:
                if re.search(r"아니|아닌|아님|않|오보|정정|동명이|별개", clause[related.start():related.end() + 30]):
                    return None
                supported = True
    return profile if supported else None
