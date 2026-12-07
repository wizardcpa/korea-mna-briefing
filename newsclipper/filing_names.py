"""Company-approved display names, anchored to full party names and DART codes."""
import json
import re
from functools import lru_cache
from pathlib import Path

from newsclipper.models import NewsItem


def _name_key(value: str) -> str:
    value = re.sub(r"^(?:주식회사|㈜|\(주\))\s*|\s*(?:주식회사|㈜|\(주\))$", "", value.strip())
    return re.sub(r"\s+", "", value).casefold()


@lru_cache(maxsize=1)
def _exact_names() -> dict:
    config = Path(__file__).resolve().parents[1] / "config" / "filing-display-names.json"
    names = {}
    for company in json.loads(config.read_text(encoding="utf-8"))["companies"]:
        for name in (company["legal_name"], company["display_name"], *company["aliases"]):
            key = _name_key(name)
            if key in names and names[key] != company:
                raise ValueError(f"Conflicting disclosure identity for {name}")
            names[key] = company
    return names


def disclosure_names(item: NewsItem) -> list[dict]:
    """Resolve only the issuer or identified parties. An inconsistent supplied ID blocks a match."""
    meta = item.metadata
    roles = meta.get("transaction_party_roles") or {}
    refs = meta.get("entity_refs") or ()
    if item.origin != "dart" and not refs and not roles:
        return []
    candidates = []
    if item.origin == "dart":
        candidates.append(("issuer", item.title.partition(" - ")[0], meta.get("corp_code")))
    for ref in refs if isinstance(refs, list) else ():
        if not isinstance(ref, dict):
            continue
        entity_id = str(ref.get("entity_id") or "")
        role, name = ref.get("role") or "party", ref.get("name")
        if entity_id.startswith("dart:"):
            candidates.append((role, name, entity_id.removeprefix("dart:")))
        identifiers = ref.get("identifiers")
        if isinstance(identifiers, dict) and (code := identifiers.get("dart_corp_code")):
            candidates.append((role, name, code))
    for role, values in roles.items() if isinstance(roles, dict) else ():
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            candidates.extend((role, value, None) for value in values)
    if item.origin == "dart":
        fields = meta.get("transaction_material_fields")
        if isinstance(fields, dict):
            candidates.append(("target", fields.get("target"), None))
        parties = meta.get("transaction_parties")
        for value in parties if isinstance(parties, list) else ():
            candidates.append(("party", value, None))
    companies = _exact_names()
    bound, conflicts = {}, set()
    for role, raw, code in candidates:
        if not isinstance(raw, str) or not (company := companies.get(_name_key(raw))):
            continue
        expected = company["corp_code"]
        if code and str(code) != expected:
            conflicts.add(expected)
        else:
            bound.setdefault((expected, raw), (role, raw, company))
    return [{"role": role, "source_name": raw, "corp_code": code, "display_name": company["display_name"]}
            for (code, _), (role, raw, company) in bound.items() if code not in conflicts]


def identity_alias_groups(item: NewsItem):
    for row in disclosure_names(item):
        company = _exact_names()[_name_key(row["source_name"])]
        forms = (company["legal_name"], company["display_name"], *company["aliases"], row["source_name"])
        yield ("dart:" + company["corp_code"], company.get("history_name", company["legal_name"]), forms)


_NAME_START = r"(?<![가-힣A-Za-z0-9])"
_NAME_END = (r"(?=(?:주식회사|㈜|\(주\))?(?:에서|으로|에게|과|와|은|는|이|가|을|를|의|에)?"
             r"(?:[^가-힣A-Za-z0-9]|$))")


def has_display_name(text: str, name: str) -> bool:
    return bool(re.search(_NAME_START + re.escape(name) + _NAME_END, text))


def filing_display_text(item: NewsItem, text: str) -> str:
    """Substitute whole, identified company names in generated copy only."""
    if not text:
        return text
    rows = disclosure_names(item)
    if not rows:
        return text
    names = {}
    for row in rows:
        company = _exact_names()[_name_key(row["source_name"])]
        for value in (row["source_name"], company["legal_name"], company["display_name"], *company["aliases"]):
            names[value] = company["display_name"]
    # A reviewed parent name can prefix another legal entity's name. Allow
    # a following Korean particle or legal suffix only at an actual boundary.
    pattern = "|".join(re.escape(value) for value in sorted(names, key=len, reverse=True))
    return re.sub(_NAME_START + "(?:" + pattern + ")" + _NAME_END,
                  lambda m: names[m[0]], text)
