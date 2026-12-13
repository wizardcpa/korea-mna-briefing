"""Conservative, source-backed geography for currently unidentified parties.

This does not infer nationality from a name, investor, parent or publisher. A
brand's operator is evidence about that brand only, never an identity alias.
"""
from __future__ import annotations

import codecs
import html
import json
import tempfile
from newsclipper import regex as re
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import date, datetime
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from newsclipper.dedupe import canonical_article_url_key
from newsclipper.country_codes import ISO_ALPHA2
from newsclipper.company_extractor import (
    project_stake_parties, shareholder_engagement_evidence, subsidiary_sale_rumor_evidence, voting_cap_subscription_evidence,
)
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.official_geography import API_METHOD, KST, OfficialCountryLookup, official_lookup_candidate, valid_official_row, verified_official_party
from newsclipper.sources.title_recovery import _is_public_article_url, _SameArticleRedirect

REGISTRY_PATH = Path(__file__).resolve().parents[1] / "config" / "entity-geography.json"
CACHE_TTL_DAYS = 30
REGISTRY_TTL_DAYS = 365
_ROLES = {"buyer", "seller", "target"}
_GEOGRAPHY_ROLE_EQUIVALENTS = {
    "buyer": "buyer", "seller": "seller", "target": "target",
    # A merger has a survivor and an absorbed entity. These local country
    # roles do not change its persisted legal transaction roles or identity.
    "surviving_company": "buyer", "dissolving_company": "target",
}
_PLACES = {
    "KR": r"대한민국|한국|서울(?:특별시)?|부산(?:광역시)?|인천(?:광역시)?|대전(?:광역시)?|경기도",
    "US": r"미국", "GB": r"영국", "JP": r"일본", "CN": r"중국",
    "SG": r"싱가포르", "DE": r"독일", "FR": r"프랑스", "CA": r"캐나다",
    "AU": r"호주", "IN": r"인도", "ID": r"인도네시아", "VN": r"베트남", "TH": r"태국",
    "IL": r"이스라엘", "BM": r"버뮤다", "IT": r"이탈리아",
    "LU": r"룩셈부르크", "FI": r"핀란드", "TR": r"튀르키예|터키", "NZ": r"뉴질랜드",
}
# "미국 수출 업체" describes where an issuer sells, not where it is based.
_MARKET_ACTIVITY = re.compile(r"수출|수입|진출|고객|납품|판매|현지화|시장\s*(?:공략|진입|점유|진출|겨냥)")
_KOREAN_OPERATING_REGIONS = (
    r"서울(?:특별시)?|부산(?:광역시)?|대구(?:광역시)?|인천(?:광역시)?|"
    r"광주(?:광역시)?|대전(?:광역시)?|울산(?:광역시)?|세종(?:특별자치시)?|"
    r"경기(?:도)?|강원(?:도|특별자치도)?|충북|충남|충청북도|충청남도|"
    r"전북|전남|전라북도|전북특별자치도|전라남도|경북|경남|경상북도|경상남도|"
    r"제주(?:도|특별자치도)?"
)


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _name(value: str) -> str:
    # Preserve overseas subsidiary suffixes and punctuation such as M&S.
    value = re.sub(r"\(\s*주\s*\)|㈜|주식회사", "", str(value))
    return re.sub(r"\s+", "", value).casefold()


def transaction_geography_headline(title: str) -> str:
    """Exclude a downstream customer's market-impact clause from deal parties."""
    parts = re.split(r"…|⋯|\.{3}", title, maxsplit=1)
    if len(parts) != 2:
        return title
    current, impact = parts
    if (re.search(r"인수|매각|합병|공개매수", current)
            and re.search(r"공급망|시장.{0,8}변수|업계.{0,8}영향|고객사.{0,8}영향", impact)
            and not re.search(r"인수|매각|합병|공개매수|투자|지분", impact)):
        return current
    return title


@lru_cache(maxsize=16384)
def _mentioned(name: str, text: str) -> bool:
    escaped = re.escape(_name(name))
    compact = _name(text)
    return bool(re.search(r"(?<![a-z0-9가-힣])" + escaped + r"(?=$|[^a-z0-9가-힣]|[은는이가을를의와과](?:[^a-z0-9가-힣]|$))", compact)) or bool(
        re.search(r"(?<![a-z0-9가-힣])" + re.escape(name) + r"(?=$|[^a-z0-9가-힣]|(?:[은는이가을를의와과]|에게?)(?:\s|$))", text, re.I)
    )


@lru_cache(maxsize=16384)
def _names_a_subsidiary(name: str, title: str) -> bool:
    places = "|".join(_PLACES.values())
    return bool(re.search(
        rf"(?<![a-zA-Z0-9가-힣]){re.escape(name)}(?:의)?\s+"
        rf"(?:(?:{places}|국내|해외|현지|말레이시아|태국|필리핀)\s*)?"
        r"(?:법인|자회사|지사|지점)(?=[은는이가을를의\s,.'’\"”]|$)", title,
    ))


_ASSET_COUNTRIES = "|".join(_PLACES.values())
_LOCATED_ASSET_HEADLINE = re.compile(
    r"^(?:\[[^\]]+\]\s*)*(?P<party>[\w.&-]+(?:\s+PE)?)\s*[,，]\s*"
    rf"(?P<asset>(?P<place>{_ASSET_COUNTRIES})\s+(?:소재\s+)?"
    r"(?:(?:배터리|자동차|반도체|전기차|화학|생산|조립|[A-Z]{2,8})\s*)?"
    r"(?:공장|생산시설|사업부(?:문)?|물류센터|데이터센터))(?:을|를)?\s*"
    r"(?P<action>매각|양도|인수|양수)(?=$|[\s…⋯.,]|계약|완료|추진|검토|결정)"
)


@lru_cache(maxsize=4096)
def _located_asset(title: str) -> tuple[str, str, str, str] | None:
    match = _LOCATED_ASSET_HEADLINE.match(title.strip())
    if not match:
        return None
    country = next(code for code, places in _PLACES.items() if re.fullmatch(places, match["place"]))
    role = "seller" if match["action"] in {"매각", "양도"} else "buyer"
    return match["asset"], country, role, match["party"]


def transaction_asset_location(item: NewsItem) -> dict:
    """Record the location of the asset separately from any company's domicile."""
    observation = _located_asset(item.title)
    if not observation or item.origin == "dart" or not _is_public_article_url(item.url):
        return {}
    asset, country, role, party = observation
    return dict(asset=asset, country=country, party_role=role, party=party, source_url=item.url)


def _bindings(item: NewsItem) -> list[tuple[str, str]]:
    if asset := transaction_asset_location(item):
        # The buyer or seller is a legal entity; the identified facility is not.
        roles = item.metadata.get("transaction_party_roles", {})
        opposite = "seller" if asset["party_role"] == "buyer" else "buyer"
        names = roles.get(opposite, []) if isinstance(roles, dict) else []
        if isinstance(names, str):
            names = [names]
        elif not isinstance(names, list):
            names = []
        return [(asset["party_role"], asset["party"]), *(
            (opposite, name) for name in names if isinstance(name, str)
            and name not in {asset["asset"], asset["party"]} and _mentioned(name, item.title + " " + item.raw_snippet)
        )]
    if shareholder_engagement_evidence(item.title, item.raw_snippet).get("source") == "explicit_public_transaction_opposition":
        return []
    if rumor := subsidiary_sale_rumor_evidence(item.title, item.raw_snippet):
        if rumor["owner"] and rumor["target"]:
            return [("seller", rumor["owner"]), ("target", rumor["target"])]
    roles = item.metadata.get("transaction_party_roles", {})
    if not roles:
        # A joint merger headline identifies both participants, not which
        # company survives. Never invent buyer/target roles from word order.
        pair = re.match(
            r"^(?:\[[^\]]+\]\s*)*([가-힣A-Za-z0-9&.]{2,30})\s*[·ㆍ]\s*"
            r"([가-힣A-Za-z0-9&.]{2,30})\s*[,，]?\s+(?:흡수\s*)?합병"
            r"(?=$|[,，…⋯]|(?:을|를)?\s*(?:앞두|추진|결정|계획|승인|철회|무산|완료|주주간담회))",
            item.title,
        )
        if pair and _name(pair[1]) != _name(pair[2]):
            return [("merger_party", name) for name in pair.groups()]
        brand = re.match(
            r"""^(?:\[[^\]]+\]\s*)*(?:['‘"“][^'’"”]{1,24}['’"”]\s*)?(?P<buyer>[가-힣A-Za-z0-9&]{2,30}),\s*"""
            r"""(?:(?:더마|화장품|의류|뷰티|패션|식품)\s+)?브랜드\s*['‘"“](?P<target>[^'’"”]{2,30})['’"”]\s*인수(?:\s|$|[….])""",
            item.title,
        )
        if brand:
            # Geography of a brand uses its verified operator; the acquired
            # asset and its persisted identity remain the brand itself.
            return [("buyer", brand["buyer"]), ("target", brand["target"])]
        # Some target-led cards intentionally have no buyer. Read explicit
        # headline grammar without changing persisted identity metadata.
        names = item.metadata.get("companies", [])
        names = names if isinstance(names, list) else []
        names = set(name for name in names if isinstance(name, str)) | {row.get("name", "") for row in _load_registry() if isinstance(row, dict)}
        # Registry entries unrelated to this headline cannot supply a role.
        # Avoid compiling several regular expressions for every registered
        # company each time the same source is validated or shared.
        headline = _name(item.title)
        names = {name for name in names if _name(name) in headline}
        # A generic last word extracted from a spaced corporate name cannot
        # replace that exact corporation unless it was also named separately.
        headline_body = re.sub(r"^(?:\s*\[[^\]]+\]\s*)+", "", item.title)
        names = {name for name in names if not any(
            other.endswith(" " + name) and not _mentioned(name, headline_body.replace(other, " "))
            for other in names
        )}
        targets = []
        for name in names:
            if not name or not _mentioned(name, item.title) or _names_a_subsidiary(name, item.title):
                continue
            token = re.escape(name)
            if re.search(rf"(?:^|[\s'‘\"“]){token}['’\"”]?\s+(?:경영권\s*)?인수(?:\s|[.…]|$)", item.title) or re.match(
                rf"^[\s'‘\"“]*{token}['’\"”]?\s*[,，]\s*경영권\s*(?:양수도|매각|양도)\s*(?:계약|추진|검토|체결)", item.title,
            ):
                targets.append(("target", name))
        bindings = sorted(set(targets) | set(_headline_sale_bindings(item, names)))
        return sorted(set(bindings) | set(_current_snippet_buyers(item, bindings)))
    if not isinstance(roles, dict):
        return []
    result = []
    for source_role, role in _GEOGRAPHY_ROLE_EQUIVALENTS.items():
        values = roles.get(source_role, [])
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            for name in values:
                if isinstance(name, str) and len(_name(name)) >= 2 and _mentioned(name, item.title + " " + item.raw_snippet) and not _names_a_subsidiary(name, item.title):
                    result.append((role, name))
    # A partial role extraction must not prevent an independently explicit
    # headline buyer from contributing its country. Require the same target;
    # never overwrite a different explicit buyer or target with a heuristic.
    if not any(role in {"buyer", "seller"} for role, _ in result):
        names = item.metadata.get("companies", [])
        inferred = _headline_sale_bindings(item, set(names) if isinstance(names, list) else set())
        targets = {_name(name) for role, name in result if role == "target"}
        inferred_targets = {_name(name) for role, name in inferred if role == "target"}
        if targets and targets == inferred_targets:
            result.extend(row for row in inferred if row[0] in {"buyer", "seller"})
    return sorted(set(result) | set(_current_snippet_buyers(item, result)))


def domestic_open_sale_target(items: list[NewsItem]) -> bool:
    """Explain a verified Korean target when the reports leave the buyer open."""
    if not any("매각" in item.title for item in items):
        return False
    target_names = set()
    for item in items:
        if item.origin == "dart" or transaction_asset_location(item):
            return False
        text = item.title + " " + item.raw_snippet
        if re.search(r"우선협상|우협|인수\s*후보|유력\s*원매자|인수\s*계약|매각\s*(?:완료|종결)|해외\s*(?:공장|사업장|법인)", text):
            return False
        roles = _bindings(item)
        if any(role == "buyer" for role, _ in roles):
            return False
        targets = [party for party in validated_geography_parties(item) if party["role"] == "target"]
        if not targets or any(p["country"] != "KR" or p["relationship"] != "exact_legal_entity" for p in targets):
            return False
        for party in targets:
            name = party["name"]
            if not re.search(re.escape(name) + r"(?:의)?\s*(?:경영권\s*|지분\s*)?매각(?:설|\s*(?:추진|검토|가능성))", text):
                return False
            target_names.add(party["canonical_name"])
    return len(target_names) == 1


def _current_snippet_buyers(item: NewsItem, bindings: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Bind an explicitly named acquirer of the headline target's shares.

    A generic buyer in the title can be named in the source lead. Require the
    same target and direct subject/object grammar; an investor, customer or
    parent mentioned elsewhere is not a counterparty country signal.
    """
    if any(role == "buyer" for role, _ in bindings):
        return []
    targets = {name for role, name in bindings if role == "target" and _mentioned(name, item.title)}
    if not targets:
        return []
    text = item.raw_snippet
    dense = _name(text)
    names = {row.get("name", "") for row in _load_registry() if isinstance(row, dict)}
    names = {name for name in names if name and name not in targets and _name(name) in dense}
    buyers = set()
    # A locally defined fund-manager abbreviation in the headline can refer
    # to different legal entities elsewhere. Bind its expanded name only
    # where this excerpt attributes the acquisition to that manager.
    for legal in names:
        alias = re.search(re.escape(legal) + r"\s*\(이하\s+([가-힣A-Za-z0-9&.-]{2,30})\)(?:이|가|은|는)\s", text)
        if alias and len(targets) == 1 and re.search(
            rf"(?:^|[\s’']){re.escape(alias[1])}\s*[,，]\s*[^,，…|]{{0,60}}"
            rf"{re.escape(next(iter(targets)))}\s+(?:경영권\s*)?인수", item.title,
        ):
            buyers.add(("buyer", legal))
    for clause in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", text):
        if re.search(r"지난해|작년|과거|당시|이전\s*거래", clause):
            continue
        # A current procedural update can name its counterparty by role even
        # when the title names only the target: '이에 따라 ... 인수자인 ID B'.
        # Require that linkage plus an ongoing deal action; a country mentioned
        # in an old negotiation, customer paragraph or comparison is not enough.
        if (re.match(r"\s*(?:이에\s*따라|이번\s*거래에서)", clause)
                and re.search(r"(?:거래\s*종결|인수|매각).{0,35}(?:목표|절차|진행|추진|완료)|후속\s*절차", clause)
                and len(targets) == 1):
            country = "|".join(_PLACES.values())
            named = re.search(
                rf"(?:인수자|매수자)(?:인|로\s*참여한)\s+(?:{country})\s+"
                r"(?P<name>[가-힣A-Za-z0-9&.·-]{2,40}?)(?:은|는|이|가)\s", clause,
            )
            if named and not re.search(r"사실\s*무근|부인|확인되지|미확인", clause):
                buyers.add(("buyer", named["name"]))
        for buyer in names:
            for target in targets:
                if re.search(
                    rf"(?:^|\s){re.escape(buyer)}(?:은|는|이|가)\s*"
                    rf"(?:(?:이와\s*별도로|이번에|현재|추가로|또한)\s*)?{re.escape(target)}"
                    r"(?:가\s*발행하는|의)?\s*(?:신주|주식|지분)[^.!?。]{0,100}"
                    r"(?:인수|취득)(?:한다|했다|할|하기로|하는)", clause,
                ):
                    buyers.add(("buyer", buyer))
    return sorted(buyers)


def _headline_sale_bindings(item: NewsItem, names: set[str]) -> list[tuple[str, str]]:
    """Bind named current parties for country checks without inventing a buyer.

    Company extraction can identify a seller and target yet leave the role
    dictionary empty, especially before bidding begins.  A country lookup must
    not depend on the existence of an acquirer.  These bindings are deliberately
    local to geography and never replace the transaction identity metadata.
    """
    title = str(item.metadata.get("primary_event_title") or item.title)
    title = re.sub(r"^(?:\s*\[[^\]]+\]\s*)+", "", title)
    clause = re.split(r"[…]|\.{3}|[;；]", title, maxsplit=1)[0]
    if re.search(r"과거|지난해|작년|당시|사례|세미나|설명회|강연|교육|전략\s*공유", clause):
        return []
    action = re.search(r"매각|양도|인수|양수도|공개매수|품는다", clause)
    if action is None:
        return []
    before = clause[:action.start()]
    after = clause[action.end():]
    if re.match(r"(?:한|했던|됐던)\s", after):
        return []
    candidates = {
        name.strip() for name in names
        if isinstance(name, str) and len(_name(name)) >= 2
        and not _names_a_subsidiary(name, clause)
    }
    # A raw headline candidate may include a particle while the same source
    # also supplies the clean legal name.  Use that evidenced clean spelling.
    candidates = {name for name in candidates if not any(
        other != name and re.fullmatch(re.escape(other) + r"(?:까지|마저|조차|도|만)", name)
        for other in candidates
    )}
    matches = []
    for name in candidates:
        pattern = rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:['’\"”])?(?:까지|마저|조차|도|만)?(?=\s|[,，]|$)"
        found = list(re.finditer(pattern, before, re.I))
        if found:
            matches.append((found[-1].start(), name))
    if not matches:
        return []
    # The object nearest the transaction verb is the named target.  Require
    # only transaction nouns after it, so an incidental earlier company cannot
    # become the target of an unnamed subsidiary, building or business.
    position, target = max(matches)
    tail = before[position + len(target):]
    tail = re.sub(r"^[’'\"”]?(?:까지|마저|조차|도|만)?\s*", "", tail)
    if re.fullmatch(r"(?:[,，]\s*)?(?:(?:경영권|지분(?:\s*\d{1,3}(?:\.\d+)?\s*%)?|전량|일부|주식|공개경쟁입찰|경쟁입찰|방식|회생|회사|기업)\s*)*", tail) is None:
        return []
    result = [("target", target)]
    lead = re.match(r"^[\s'‘\"“]*(?P<name>[^,，]+?)['’\"”]?\s*[,，]", clause)
    if lead:
        counterparty = lead["name"].strip()
        if counterparty in candidates and counterparty != target:
            role = "seller" if action.group() in {"매각", "양도"} else "buyer"
            result.append((role, counterparty))
    return result


def _bound_role_metadata(item: NewsItem) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for role, name in _bindings(item):
        result.setdefault(role, []).append(name)
    return result


def _headline_subject_names(item: NewsItem) -> set[str]:
    """Names actually present in the headline, without claiming deal roles."""
    names = item.metadata.get("companies", [])
    title = transaction_geography_headline(item.title)
    return {name for name in names if isinstance(name, str) and _mentioned(name, title)
            and not _names_a_subsidiary(name, item.title)} if isinstance(names, list) else set()


def validated_geography_subjects(item: NewsItem) -> list[dict[str, Any]]:
    """Verified company nationalities whose current transaction roles are unknown.

    These rows cannot establish a buyer, target, or transaction direction. They
    only prevent a wholly foreign headline from bypassing overseas selection
    merely because its role parser failed.
    """
    evidence = item.metadata.get("geography_evidence", {})
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1:
        return []
    day = _day(evidence.get("as_of"))
    names = {_name(name) for name in _headline_subject_names(item)}
    if day is None or not names:
        return []
    registry = _load_registry()
    result = []
    for row in evidence.get("subjects", []) if isinstance(evidence.get("subjects"), list) else []:
        if not isinstance(row, dict) or _name(row.get("name", "")) not in names:
            continue
        if any(row == record and not record.get("transaction_scope") and _valid_registry_row(record, day)
               for record in registry if isinstance(record, dict)):
            result.append(dict(row))
    return result


def all_headline_subjects_verified_foreign(item: NewsItem) -> bool:
    names = {_name(name) for name in _headline_subject_names(item)}
    rows = validated_geography_subjects(item)
    countries: dict[str, set[str]] = {}
    for row in rows:
        countries.setdefault(_name(row["name"]), set()).add(row["country"])
    return bool(names) and names.issubset(countries) and all(
        len(countries[name]) == 1 and "KR" not in countries[name] for name in names
    )


def _load_registry(path: Path | str | None = None) -> list[dict]:
    try:
        source = Path(path or REGISTRY_PATH)
        stat = source.stat()
        return _cached_registry(str(source.resolve()), stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, TypeError, AttributeError):
        return []


@lru_cache(maxsize=8)
def _cached_registry(path: str, mtime_ns: int, size: int) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("entities", []) if data.get("schema_version") == 1 else []


def _valid_registry_row(row: dict, as_of: date) -> bool:
    if any(not isinstance(row.get(key), str) for key in (
        "name", "canonical_name", "country", "relationship", "source_url", "checked_at", "verification_method", "evidence_text",
    )):
        return False
    checked = _day(row.get("checked_at"))
    if not checked or not 0 <= (as_of - checked).days <= REGISTRY_TTL_DAYS:
        return False
    source = row.get("source_url", "")
    if not _is_public_article_url(source) or row.get("country") not in ISO_ALPHA2:
        return False
    host = (urllib.parse.urlsplit(source).hostname or "").lower()
    domains = row.get("official_domains", [])
    if not isinstance(domains, list) or not any(host == d or host.endswith("." + d) for d in domains if isinstance(d, str) and d):
        return False
    if row.get("relationship") == "notified_transaction_party":
        scope = row.get("transaction_scope")
        if (not isinstance(scope, dict) or not _day(scope.get("announced_on"))
                or not all(isinstance(scope.get(k), str) and scope[k] for k in ("buyer", "target", "seller"))
                or row.get("name") not in {scope["buyer"], scope["target"]}):
            return False
    return bool(row.get("name") and row.get("canonical_name") and row.get("evidence_text")
                and row.get("relationship") in {"exact_legal_entity", "brand_operator", "notified_transaction_party"}
                and row.get("verification_method") in {"official_search_index", "official_page"})


def _registry_party_matches(record: dict, item: NewsItem, role: str, bindings: list[tuple[str, str]]) -> bool:
    """A regulator's named acquisition vehicle belongs only to its notified deal."""
    if record.get("relationship") != "notified_transaction_party":
        return not record.get("transaction_scope")
    scope = record.get("transaction_scope")
    if not isinstance(scope, dict) or role not in {"buyer", "target"} or scope.get(role) != record.get("name"):
        return False
    day = _day(item.published_at)
    announced = _day(scope.get("announced_on"))
    if not day or not announced or day < announced:
        return False
    if scope.get("project_stake") and project_stake_parties(item.title, item.raw_snippet) != (
        scope["buyer"], scope["target"], scope["seller"]
    ):
        return False
    for party_role in ("buyer", "target"):
        names = {_name(name) for bound_role, name in bindings if bound_role == party_role}
        if not scope.get(party_role) or names != {_name(scope[party_role])}:
            return False
    # The same sponsor may also finance a previous acquisition of the target
    # or sell it to a later bidder. Require the notified seller in that role.
    seller = scope.get("seller")
    if not seller:
        return False
    sellers = {_name(name) for party_role, name in bindings if party_role == "seller"}
    if sellers:
        return sellers == {_name(seller)}
    target = re.escape(scope["target"])
    seller_statement = (rf"(?<![가-힣A-Za-z0-9]){re.escape(seller)}(?:로부터\s+{target}(?:을|를|\s+지분을)?\s*인수|"
                        rf"(?:은|는)\s+{target}(?:을|를)\s+(?:팔려던|매각하는|매도하는)\s*매도자)")
    for clause in re.split(r"[.!?…|]", item.title + ". " + item.raw_snippet):
        if (re.search(seller_statement, clause, re.I)
                and not re.search(r"과거|당시|작년|지난해|예전|이전\s*거래|아니|아닌|부인|사실무근|하지\s*않", clause)):
            return True
    return False


def _asserted_location(sentence: str, match: re.Match) -> bool:
    # A denial of the *deal* does not negate an asserted headquarters modifier.
    # Stop at that distinct predicate, but retain nationality/headquarters
    # corrections and uncertainty attached to the location claim itself.
    tail = sentence[match.end():]
    deal = re.search(r"인수|매각|합병|공개\s*매수|경영권|투자\s*유치", tail)
    if deal:
        tail = tail[:deal.start()]
    context = sentence[max(0, match.start() - 24):match.end()] + tail
    return not bool(re.search(
        r"아니|아닌|아님|아냐|않|못하|사실\s*무근|허위|거짓|오보|오기|오류|정정|잘못|부인|부정"
        r"|추정|추측|미확인|불확실|불명확|불명|가능성|소문|루머|주장"
        r"|확인\s*(?:되지|안|할\s*수\s*없)|(?:본사|소재지|국적).{0,20}(?:알\s*수\s*없|확인\s*필요)"
        r"|(?:것으로|듯하|듯\s*보|것\s*같).{0,12}(?:보인|보여|보이|추측|추정)", context,
    ))


@lru_cache(maxsize=8192)
def _location_evidence(text: str, name: str) -> list[tuple[str, str]]:
    """Require a literal party immediately connected to its own headquarters."""
    target = re.escape(name)
    places = "|".join(_PLACES.values())
    foreign_suffix = rf"(?!\s*(?:(?:{places}|국내|해외|현지|말레이시아|태국|필리핀)\s*)?(?:법인|지사|자회사|지점))"
    boundary = foreign_suffix + r"(?=$|[\s,.'\"’”()·]|[은는이가을를의와과](?:\s|$))"
    findings = []
    # Canonical collection joins independent search observations with " | ".
    # Treat that separator as a boundary, not as part of a nationality claim.
    for sentence in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", html.unescape(text)):
        if re.search(r"과거|이전\s*본사|본사.{0,20}(?:이전할|옮길|예정)", sentence):
            continue
        if not re.search(target, sentence, re.I):
            continue
        for country, places in _PLACES.items():
            # Every binding below requires a literal place in this same
            # sentence. Avoid building party-specific patterns otherwise.
            if not re.search(places, sentence, re.I) and not (country == "KR" and "국내" in sentence):
                continue
            location = rf"(?:{places})"
            patterns = [
                rf"{location}(?:에|에다)\s*본사(?:를|을)\s*(?:둔|두고\s*있는)\s*{target}{boundary}",
                rf"(?<![a-zA-Z0-9가-힣]){target}(?:은|는|의)?\s*(?:본사(?:는|가)?\s*:?\s*)?{location}(?:에|에다)\s*본사(?:를|을)\s*(?:두|뒀)",
                rf"(?<![a-zA-Z0-9가-힣]){target}(?:의)?\s*본사(?:는|가)?\s*:?\s*{location}(?:에|\s|$)",
                rf"{location}\s*(?:소재|기반)의?\s*(?:기업|회사|법인)?\s*{target}{boundary}",
                rf"(?<![a-zA-Z0-9가-힣]){target}(?:은|는)\s*{location}\s*(?:기업|회사|법인)(?:이|으로|이다|\s|$)",
                # An explicit subject modifier ("독일 매수회사가 ...") is
                # nationality, unlike travel or market prose around a name.
                # Anchor it at the sentence start so a past/comparison clause
                # cannot lend its country to the current headline transaction.
                rf"^[\s'‘\"“]*{location}\s+{target}{foreign_suffix}(?:은|는|이|가)\s",
                rf"(?:인수자|매수자|매도자)(?:인|로\s*참여한)\s+{location}\s+{target}{foreign_suffix}(?:은|는|이|가)\s",
                # Headquarters descriptions can include a city and a narrow
                # industry descriptor before the exact named company.
                rf"{location}(?:\s+[가-힣A-Za-z]+){{0,2}}에\s*본사를\s*둔\s+"
                rf"(?:[가-힣A-Za-z0-9()·-]+\s+){{0,12}}[가-힣A-Za-z]*(?:기업|회사)\s+{target}{boundary}",
            ]
            # "A는 대전에 본사를 둔 제조업체다" describes A itself, while
            # "A는 대전에 본사를 둔 B를 인수" locates a different company.
            if "둔" in sentence and not re.search(
                r"것으로|알려진|추정|전해진|예정|둔\s+[^,.!?]{1,60}[의을를와과]\s", sentence,
            ):
                patterns.append(
                    rf"(?<![a-zA-Z0-9가-힣]){target}(?:은|는)\s+{location}에\s*본사를\s*둔\s+"
                    r"(?:[가-힣A-Za-z0-9·-]{1,18}\s+){0,4}(?:전문|제조|중소)?(?:업체|기업|회사|제조사)"
                    r"(?:(?:이)?다[.。]?$|(?:으)?로,)"
                )
            # A factual description such as "문학동네는 한국 최대 단행본
            # 출판사" establishes that exact company's country.  Market rank
            # alone ("한국 시장 점유율 1위") and a customer's nationality do not.
            nationality = r"(?:대한민국|한국|국내)" if country == "KR" else location
            company_kind = r"(?:기업|회사|법인|출판사|은행|운용사|제조사|스타트업)"
            modifiers = r"(?:(?:최대|최초|대표적|주요|유수|선도|신생|단행본|전문|온라인|비상장|상장|반도체|핀테크|바이오|소프트웨어|보안|양자|스토리지|AI|사모\s*펀드(?:\s*\(PEF\))?|벤처\s*캐피탈(?:\s*\(VC\))?)\s*){0,3}"
            patterns.extend([
                rf"(?<![a-zA-Z0-9가-힣]){target}(?:은|는)\s*{nationality}(?:의)?\s*{modifiers}{company_kind}(?:이|으로|로|다|인|이며|,|\s|$)",
                rf"{nationality}(?:의)?\s*{modifiers}{company_kind}\s*['‘\"“]?{target}{boundary}",
            ])
            supplier = rf"{nationality}\s+(?P<industry>[가-힣A-Za-z·-]{{1,16}})\s*업체\s+['‘\"“]?{target}{boundary}"
            matches_industry = any(
                not _MARKET_ACTIVITY.search(match["industry"]) and _asserted_location(sentence, match)
                for match in re.finditer(supplier, sentence, re.I)
            )
            if matches_industry or any(_asserted_location(sentence, match) for pattern in patterns for match in re.finditer(pattern, sentence, re.I)):
                findings.append((country, sentence.strip()[:1000]))
    return findings


def _literal_korean_target_operations(item: NewsItem) -> list[dict[str, str]]:
    """Evidence about the current target's Korean operation, not incorporation.

    "한국 [brand] 매각" scopes the asset being sold even when the brand's
    operator and a prospective buyer have no verified legal-entity country.
    These rows are deliberately separate from validated_geography_parties.
    """
    if not _is_public_article_url(item.url):
        return []
    targets = {name for role, name in _bindings(item) if role == "target"}
    if not targets and not item.metadata.get("transaction_party_roles"):
        # The headline may name the sale target before any bidder exists.
        names = item.metadata.get("companies", [])
        for name in names if isinstance(names, list) else []:
            if isinstance(name, str) and len(_name(name)) >= 2 and re.match(
                rf"^[\s'‘\"“]*{re.escape(name)}['’\"”]?\s+(?:매각|예비입찰|본입찰)(?=\s|[,，.…]|$)",
                item.title,
            ):
                targets.add(name)
    result = []
    foreign_places = "|".join(value for country, value in _PLACES.items() if country != "KR")
    for name in targets:
        if _names_a_subsidiary(name, item.title) or re.search(
            rf"(?:{foreign_places})\s+{re.escape(name)}(?=$|[\s의,，])", item.title,
        ):
            continue
        action = r"(?:매각|인수|양수도)"
        # A Korea-listed target establishes a Korean transaction connection,
        # not Korean incorporation (foreign companies can list here too).
        listing = re.search(
            rf"(?:코스닥|코스피|유가증권시장)\s*(?:상장사|상장기업|상장법인)\s+"
            rf"['‘\"“]?{re.escape(name)}['’\"”]?\s+(?:잔여\s*지분\s*)?(?:공개\s*매수|인수|매각)",
            item.title,
        )
        if listing:
            result.append({
                "name": name, "role": "target", "operation_country": "KR",
                "relationship": "current_transaction_target_operation",
                "source_url": item.url, "evidence_text": listing.group(),
                "verification_method": "literal_current_target_scope",
            })
        scope = re.compile(
            rf"(?<![가-힣a-z0-9])(?:대한민국|한국|국내)\s+{re.escape(name)}(?:의)?\s+"
            rf"(?:(?:경영권|지분|사업부?|영업)\s*)?{action}"
            rf"|(?<![가-힣a-z0-9])(?:대한민국|한국|국내)\s+{re.escape(name)}\s+"
            rf"운영사\s+[가-힣a-z0-9&.+㈜-]{{2,40}}(?:\([a-z0-9 .&-]{{1,40}}\))?\s+"
            rf"(?:(?:경영권|지분)\s*)?{action}",
            re.I,
        )
        regions = rf"(?:{_KOREAN_OPERATING_REGIONS})"
        operating_area = re.compile(
            rf"(?<![가-힣a-z0-9]){re.escape(name)}(?:은|는)\s+{regions}"
            rf"(?:\s*(?:[·ㆍ,/]|및|와|과)\s*{regions})*"
            r"(?:을|를)\s+영업(?:구역|권)으로\s+둔\s+"
            r"(?:(?:소형|지역|지방)\s+)?(?:저축은행|은행)(?:이다|이며)(?=$|[\s.,，])",
            re.I,
        )
        # A source can state the target's Korean operating mandate before
        # naming it in the immediately following consequence. This establishes
        # a Korean operation, not incorporation or the buyer's nationality.
        maritime_scope = re.compile(
            r"국내\s+(?:(?:lng|가스|원유|에너지)\s+)?수입\s*물량을\s*운송하는\s*"
            r"(?:주요\s*)?국적\s*선사다\.\s*이\s*때문에\s*(?:일각에서는\s*)?"
            rf"{re.escape(name)}(?:이|가)\s+해외\s*기업에\s*넘어갈",
            re.I,
        )
        for observation in re.split(r"[|\r\n]+", html.unescape(item.raw_snippet)):
            match = maritime_scope.search(observation)
            if match and not re.search(r"과거|당시|지난해|작년|사실\s*무근|미확인", observation):
                result.append({
                    "name": name, "role": "target", "operation_country": "KR",
                    "relationship": "current_transaction_target_operation",
                    "source_url": item.url, "evidence_text": match.group(),
                    "verification_method": "literal_target_operating_area",
                })
        for sentence in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", html.unescape(item.title + "\n" + item.raw_snippet)):
            if re.search(
                r"과거|당시|지난(?:해|달|주)|작년|전년|종전|예전에|"
                r"(?:매각|인수|양수도).{0,12}(?:때와|때처럼|사례|사례와|와\s*달리)",
                sentence,
            ):
                continue
            years = [int(value) for value in re.findall(r"\b(20\d{2})\s*년", sentence)]
            if years and (item.published_at is None or any(year < item.published_at.year for year in years)):
                continue
            match = scope.search(sentence)
            method = "literal_current_target_scope"
            if match is None and _mentioned(name, item.title):
                # A named bank's current operating territory links this
                # target to Korea, without asserting incorporation or the
                # nationality of its parent, buyer or prospective bidders.
                match = operating_area.search(sentence)
                method = "literal_target_operating_area"
            if match and _asserted_location(sentence, match):
                result.append({
                    "name": name, "role": "target", "operation_country": "KR",
                    "relationship": "current_transaction_target_operation",
                    "source_url": item.url, "evidence_text": sentence.strip(),
                    "verification_method": method,
                })
    return result


def _operation_party_key(item: NewsItem) -> tuple[tuple[str, str], ...]:
    bindings = [(role, _name(name)) for role, name in _bindings(item)]
    roles = {role for role, _ in bindings}
    # A pre-bid sale has a target (and sometimes a seller), not an unidentified
    # buyer. Keep that exact scope instead of sharing from another bidder or
    # another named asset merely because the parent company is the same.
    if "target" not in roles:
        return ()
    allowed = {"buyer", "target"} if "buyer" in roles else {"seller", "target"}
    return tuple(sorted(set((role, name) for role, name in bindings if role in allowed)))


def _same_day_country_source(item: NewsItem, row: dict, as_of: date) -> bool:
    """Bind a filtered observation to the same current buyer/target pair."""
    if item.published_at is None or not _operation_party_key(item):
        return False
    if any(not isinstance(row.get(key), str) for key in (
        "source_title", "source_url", "source_published_at", "source_snippet",
    )) or not isinstance(row.get("source_party_roles"), dict):
        return False
    try:
        published = datetime.fromisoformat(row["source_published_at"])
        if published.date() != item.published_at.date() or not 0 <= (as_of - published.date()).days <= 1:
            return False
        source = NewsItem(
            row["source_title"], row["source_url"], "geography_provenance",
            published_at=published, raw_snippet=row["source_snippet"],
            metadata={"transaction_party_roles": row["source_party_roles"]},
        )
    except (KeyError, TypeError, ValueError):
        return False
    # A role field alone is insufficient: both current parties must occur in
    # the source headline, and the headline must name their acquisition.
    bindings = _bindings(source)
    return bool(
        _operation_party_key(source) == _operation_party_key(item)
        and all(_mentioned(name, source.title) for role, name in bindings if role in {"buyer", "seller", "target"})
        and re.search(r"인수|매각|양수도|합병|품는다", source.title)
        and not re.search(r"과거|지난해|작년|당시|사례|비교|20\d{2}년", source.title)
    )


def _shared_target_operation_rows(item: NewsItem, sources: list[dict], as_of: date) -> list[dict]:
    """Recheck same-day, same-party operation quotations without country inference."""
    parties = _operation_party_key(item)
    if not parties or item.published_at is None:
        return []
    foreign_places = "|".join(value for country, value in _PLACES.items() if country != "KR")
    for role, name in _bindings(item):
        if role == "target" and re.search(
            rf"(?:{foreign_places})\s+{re.escape(name)}(?=$|[\s의,，])", item.title,
        ):
            return []
    result = []
    for row in sources:
        if not isinstance(row, dict) or any(not isinstance(row.get(key), str) for key in (
            "source_title", "source_url", "source_published_at", "source_snippet",
        )) or not isinstance(row.get("source_party_roles"), dict):
            continue
        try:
            published_at = datetime.fromisoformat(row["source_published_at"])
            if published_at.date() != item.published_at.date() or not 0 <= (as_of - published_at.date()).days <= CACHE_TTL_DAYS:
                continue
            source = NewsItem(
                row["source_title"], row["source_url"], "geography_provenance",
                published_at=published_at, raw_snippet=row["source_snippet"],
                metadata={"transaction_party_roles": row["source_party_roles"]},
            )
        except (KeyError, TypeError, ValueError):
            continue
        if _operation_party_key(source) != parties:
            continue
        if canonical_article_url_key(source.url) == canonical_article_url_key(item.url):
            continue
        for proof in _literal_korean_target_operations(source):
            if proof["verification_method"] != "literal_target_operating_area":
                continue
            if all(row.get(key) == value for key, value in proof.items()):
                result.append(dict(row))
                break
    return result


def current_cross_market_tender_connection(items: list[NewsItem]) -> dict[str, str]:
    """A Korean-listed buyer and its foreign-listed tender target are linked.

    Listing venue proves a transaction connection only, never incorporation.
    Recompute the current party roles from news and require the same official
    filing buyer/target, rather than trusting a saved geography annotation.
    """
    from newsclipper.company_extractor import current_subsidiary_tender_evidence

    for news in items:
        if news.origin == "dart" or not _is_public_article_url(news.url):
            continue
        proof = current_subsidiary_tender_evidence(news.title, news.raw_snippet)
        if not proof:
            continue
        buyer, target = str(proof["buyer"]), str(proof["target"])
        clause = str(proof.get("evidence_clause") or "")
        listing = re.search(
            rf"(?:미국\s*)?(?:나스닥|뉴욕증권거래소|NYSE)\s*상장\s*"
            rf"(?:자회사(?:인)?\s*)?['‘\"“]?{re.escape(target)}",
            clause, re.I,
        )
        if not listing or re.search(r"과거|지난해|상장\s*(?:예정|계획)|미확인|사실무근", clause):
            continue
        for filing in items:
            meta = filing.metadata
            if (filing.origin != "dart" or meta.get("dart_detail_status") != "ok"
                    or not re.fullmatch(r"\d{14}", str(meta.get("receipt_no", "")))
                    or not re.fullmatch(r"\d{6}", str(meta.get("stock_code", "")))
                    or not news.published_at or not filing.published_at
                    or abs((news.published_at.date() - filing.published_at.date()).days) > 1):
                continue
            issuer = filing.title.split(" - ", 1)[0].strip()
            roles = meta.get("transaction_party_roles") or {}
            buyers = roles.get("buyer") or []
            targets = roles.get("target") or []
            if isinstance(buyers, str):
                buyers = [buyers]
            if isinstance(targets, str):
                targets = [targets]
            target_names = {_name(re.sub(r"\([^()]*\)", "", str(value))) for value in targets}
            if (_name(issuer) != _name(buyer) or _name(buyer) not in {_name(str(value)) for value in buyers}
                    or _name(target) not in target_names):
                continue
            return {"buyer": buyer, "target": target, "relationship": "current_cross_market_tender",
                    "news_url": news.url, "filing_url": filing.url, "evidence_text": listing.group()}
    return {}


def korean_transaction_target_operations(item: NewsItem) -> list[dict[str, Any]]:
    result = _literal_korean_target_operations(item)
    evidence = item.metadata.get("geography_evidence", {})
    if isinstance(evidence, dict) and evidence.get("schema_version") == 1:
        day = _day(evidence.get("as_of"))
        sources = evidence.get("operations")
        if day is not None and isinstance(sources, list):
            result.extend(_shared_target_operation_rows(item, sources, day))
    return result


def validated_geography_parties(item: NewsItem) -> list[dict[str, Any]]:
    evidence = item.metadata.get("geography_evidence", {})
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1:
        return []
    as_of = _day(evidence.get("as_of"))
    if as_of is None:
        return []
    bound_parties = _bindings(item)
    bindings = {(role, _name(name)) for role, name in bound_parties}
    registry = _load_registry()
    result = []
    for row in evidence.get("parties", []) if isinstance(evidence.get("parties"), list) else []:
        if not isinstance(row, dict) or any(not isinstance(row.get(key), str) for key in (
            "role", "name", "canonical_name", "country", "relationship", "source_url", "checked_at", "verification_method", "evidence_text",
        )) or (row.get("role"), _name(row.get("name", ""))) not in bindings:
            continue
        checked = _day(row.get("checked_at"))
        if not checked or checked > as_of or not _is_public_article_url(row.get("source_url", "")):
            continue
        method = row.get("verification_method")
        if method in {"official_search_index", "official_page"}:
            keys = ("canonical_name", "country", "relationship", "source_url", "checked_at", "verification_method", "evidence_text")
            if not any(_name(record.get("name", "")) == _name(row["name"])
                       and all(record.get(key) == row.get(key) for key in keys)
                       and _valid_registry_row(record, as_of)
                       and record.get("transaction_scope") == row.get("transaction_scope")
                       and _registry_party_matches(record, item, row["role"], bound_parties)
                       for record in registry if isinstance(record, dict)):
                continue
        elif method == API_METHOD:
            if not verified_official_party(item, row["name"], row, as_of):
                continue
        elif method in {"article_snippet", "article_body", "shared_article_snippet", "shared_article_body"}:
            quote = row.get("evidence_text", "")
            if (as_of - checked).days > CACHE_TTL_DAYS or row.get("relationship") != "exact_legal_entity" or _name(row.get("canonical_name", "")) != _name(row["name"]):
                continue
            if method.startswith("shared_"):
                # Nationality is a fact about this exact legal entity, not
                # about its earlier transaction role. Keep the original
                # publisher and quotation when using it for another article.
                if _name(row.get("source_name", "")) != _name(row["name"]):
                    continue
                if method == "shared_article_snippet" and quote not in html.unescape(str(row.get("source_snippet", ""))):
                    continue
                if row.get("source_scope") == "same_day_transaction" and not _same_day_country_source(item, row, as_of):
                    continue
            else:
                if canonical_article_url_key(row["source_url"]) != canonical_article_url_key(item.url):
                    continue
                if method == "article_snippet" and quote not in html.unescape(item.raw_snippet):
                    continue
            if (row.get("country"), quote) not in _location_evidence(quote, row["name"]):
                continue
        else:
            continue
        if row not in result:
            result.append(dict(row))
    return result


def _article_rows(item: NewsItem, text: str, method: str, as_of: date) -> list[dict]:
    return [dict(role=role, name=name, canonical_name=name, country=country,
                 source_url=item.url, checked_at=as_of.isoformat(), relationship="exact_legal_entity",
                 verification_method=method, evidence_text=quote)
            for role, name in _bindings(item) for country, quote in _location_evidence(text, name)]


def _shared_article_rows(item: NewsItem, sources: list[dict], as_of: date) -> list[dict]:
    """Reuse literal entity facts without aliases or parent-country inheritance."""
    result = []
    for role, name in _bindings(item):
        for source in sources:
            if not isinstance(source, dict) or _name(source.get("name", "")) != _name(name):
                continue
            if canonical_article_url_key(str(source.get("source_url", ""))) == canonical_article_url_key(item.url):
                continue
            if source.get("relationship") != "exact_legal_entity" or _name(source.get("canonical_name", "")) != _name(name):
                continue
            checked = _day(source.get("checked_at"))
            method = str(source.get("verification_method", "")).removeprefix("shared_")
            if method not in {"article_snippet", "article_body"} or not checked or not 0 <= (as_of - checked).days <= CACHE_TTL_DAYS:
                continue
            quote = source.get("evidence_text")
            if not isinstance(quote, str) or not _is_public_article_url(str(source.get("source_url", ""))):
                continue
            if (source.get("country"), quote) not in _location_evidence(quote, name):
                continue
            if source.get("source_scope") == "same_day_transaction" and not _same_day_country_source(item, source, as_of):
                continue
            # Never convert a brand's operator into an alias for its brand,
            # nor a parent's country into a subsidiary's country.
            row = dict(source, role=role, name=name, canonical_name=name,
                       verification_method="shared_" + method, source_name=name)
            if method == "article_snippet":
                snippet = source.get("source_snippet", quote)
                if not isinstance(snippet, str) or quote not in html.unescape(snippet):
                    continue
                row["source_snippet"] = snippet
            if row not in result:
                result.append(row)
    return result


class _ArticleBody(HTMLParser):
    """Only explicit article containers; publisher footers never provide evidence."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool, bool]] = []
        self.parts: list[str] = []
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        marker = " ".join(str(attrs.get(key, "")) for key in ("id", "class", "itemprop"))
        active = tag == "article" or bool(re.search(r"(?:^|\s)(?:article[-_]?body|articleBodyContents|article-view-content|newsct_article|newsEndContents|articleBody)(?:\s|$)", marker, re.I))
        excluded = tag in {"footer", "nav", "aside", "header", "script", "style", "form"} or bool(re.search(r"footer|related|recommend|advert|copyright|reporter|author-bio", marker, re.I))
        if tag == "link" and "canonical" in (attrs.get("rel") or "").split():
            self.urls.append(attrs.get("href") or "")
        if tag == "meta" and (attrs.get("property") or "").lower() == "og:url":
            self.urls.append(attrs.get("content") or "")
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append((tag, active, excluded))
        if tag in {"p", "br", "div"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in {"p", "div", "article"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if any(active for _, active, _ in self.stack) and not any(excluded for _, _, excluded in self.stack):
            self.parts.append(data)


def _article_text(markup: str, source_url: str) -> str:
    parser = _ArticleBody()
    parser.feed(markup)
    if any(canonical_article_url_key(urllib.parse.urljoin(source_url, url)) != canonical_article_url_key(source_url) for url in parser.urls if url):
        return ""
    return "".join(parser.parts)


def _fetch_article(url: str, *, timeout: float, deadline: float) -> tuple[str, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "Korea-MNA-Briefing/1.0", "Accept-Encoding": "identity"})
    with urllib.request.build_opener(_SameArticleRedirect()).open(request, timeout=timeout) as response:
        final_url = response.geturl()
        if not _is_public_article_url(final_url) or canonical_article_url_key(final_url) != canonical_article_url_key(url):
            raise ValueError("Geography source changed article")
        if response.headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
            raise ValueError("Geography source is not HTML")
        chunks, remaining = [], 524288
        reader = getattr(response, "read1", response.read)
        while remaining and time.monotonic() < deadline:
            chunk = reader(min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
        encoding = response.headers.get_content_charset()
    for candidate in dict.fromkeys([encoding or "utf-8", "utf-8", "cp949"]):
        try:
            return codecs.getincrementaldecoder(candidate)(errors="strict").decode(payload, final=False), final_url
        except (LookupError, UnicodeDecodeError):
            continue
    raise ValueError("Unknown geography source encoding")


def load_country_cache(cache_path, day: date | None = None, *, publication=None):
    """Load only dated v1 evidence; the current article must still bind each party."""
    if cache_path is None:
        return {}, {}
    try:
        stored = json.loads(Path(cache_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(stored, dict) or type(stored.get("schema_version")) is not int or stored["schema_version"] != 1:
        return {}, {}

    # Carry the independent publication evidence through the earlier article
    # pass. Neither pass should erase the other's entries when saving a hit.
    if publication is not None and isinstance(stored.get("publication"), dict):
        publication.update(stored["publication"])
    day = day or datetime.now(KST).date()
    articles = {}
    for key, entry in _cache_entries(stored.get("articles")):
        as_of = _day(entry.get("as_of"))
        if (entry.get("schema_version") != 1 or as_of is None or as_of > day
                or not isinstance(entry.get("parties"), list)):
            continue
        rows = []
        for row in entry["parties"]:
            if not isinstance(row, dict) or not all(isinstance(row.get(field), str) for field in (
                "source_url", "checked_at", "role", "name", "canonical_name", "country", "evidence_text",
            )):
                continue
            checked = _day(row["checked_at"])
            if (row.get("verification_method") == "article_body" and checked and checked <= as_of
                    and 0 <= (day - checked).days <= CACHE_TTL_DAYS and _is_public_article_url(row["source_url"])
                    and canonical_article_url_key(row["source_url"]) == key):
                rows.append(row)
        if rows:
            articles[key] = dict(entry, parties=rows)
    entities = {key: row for key, row in _cache_entries(stored.get("entities")) if valid_official_row(row, day)}
    return articles, entities


def _cache_entries(section):
    if not isinstance(section, dict):
        return
    for key, entry in section.items():
        if isinstance(entry, dict):
            yield key, entry


def save_country_cache(cache_path, articles, entities, stats, *, publication=None):
    path = Path(cache_path)
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            data = dict(schema_version=1, articles=articles, entities=entities)
            if publication:
                data["publication"] = publication
            json.dump(data, handle, ensure_ascii=False, indent=2)
        temporary.replace(path)
    except OSError:
        stats["cache_write_failed"] = True
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                stats["cache_write_failed"] = True


def enrich_unknown_geographies(
    classified_items: list[ClassifiedItem], *, as_of: datetime | date,
    evidence_items: list[ClassifiedItem] | None = None,
    registry_path: Path | str | None = None, allow_network: bool = False,
    cache_path: Path | str | None = None, max_pages: int = 8,
    timeout_seconds: float = 4.0, budget_seconds: float = 20.0,
) -> dict[str, Any]:
    """Attach evidence only; caller decides geography by reclassifying changed items."""
    day = _day(as_of)
    if day is None:
        raise ValueError("A valid geography evidence cutoff is required")
    started = time.monotonic()
    stats: dict[str, Any] = dict(examined=0, enriched=0, requests=0, fetch_failures=0,
                                cache_hits=0, budget_skipped=0, enriched_urls=[],
                                unbound_items=0, entity_groups=0,
                                shared_evidence_items=0, requested_urls=[])
    registry = _load_registry(registry_path)
    publication = {}
    cache, entity_cache = load_country_cache(cache_path, day, publication=publication)
    fetched: dict[str, str] = {}
    changed_cache = False
    # Read every existing quotation before spending network requests. Evidence
    # discovered in the 20th headline must also benefit the first headline.
    shared_sources: list[dict] = []
    operation_sources: list[dict] = []
    for classified in classified_items:
        shared_sources.extend(_article_rows(classified.item, classified.item.raw_snippet, "article_snippet", day))
    for classified in evidence_items or []:
        source = classified.item
        if source.published_at is None or not _operation_party_key(source):
            continue
        # A newsworthiness filter must not discard a literal country fact
        # about the same current transaction. Preserve the original document
        # and require the dated buyer/target binding again at consumption.
        for proof in _article_rows(source, source.raw_snippet, "article_snippet", day):
            if re.search(r"과거|지난해|작년|당시|사례|비교|20\d{2}년", proof["evidence_text"]):
                continue
            row = dict(
                proof, source_scope="same_day_transaction",
                source_title=source.title, source_snippet=source.raw_snippet,
                source_published_at=source.published_at.isoformat(),
                source_party_roles=_bound_role_metadata(source),
            )
            if _same_day_country_source(source, row, day):
                shared_sources.append(row)
        for proof in _literal_korean_target_operations(source):
            if proof["verification_method"] == "literal_target_operating_area":
                operation_sources.append(dict(
                    proof, source_title=source.title, source_snippet=source.raw_snippet,
                    source_published_at=source.published_at.isoformat(),
                    source_party_roles=_bound_role_metadata(source),
                ))
    for stored in cache.values():
        if isinstance(stored, dict) and stored.get("schema_version") == 1:
            source_rows = stored.get("parties", [])
            if isinstance(source_rows, list):
                shared_sources.extend(row for row in source_rows if isinstance(row, dict))
    entries = []
    groups: dict[tuple[str, ...], deque] = {}
    registry_names = {_name(row["name"]) for row in registry if isinstance(row, dict) and _valid_registry_row(row, day)}
    for classified in classified_items:
        item = classified.item
        # Initial outbound/inbound hints can be hidden at publication without
        # exact-party corroboration. Consult the existing dated registry when
        # both sides are identified or the source names the subsidiary owner.
        bindings = _bindings(item)
        registered_roles = {role for role, name in bindings if _name(name) in registry_names}
        complete_direction = {"buyer", "target"} <= registered_roles and (
            classified.geography in {"domestic", "outbound", "inbound", "cross_border"}
            or voting_cap_subscription_evidence(item.title, item.raw_snippet)
        )
        local_sale = ("seller" in registered_roles and bool(subsidiary_sale_rumor_evidence(item.title, item.raw_snippet)))
        need_official_proof = classified.geography != "unknown" and not (
            complete_direction or "merger_party" in registered_roles or local_sale or transaction_asset_location(item) or _article_rows(item, item.raw_snippet, "article_snippet", day)
            or _shared_article_rows(item, shared_sources, day)
        )
        if need_official_proof and not (
            (allow_network or entity_cache) and classified.geography in {"korea_related", "outbound", "inbound", "cross_border"}
            and any(official_lookup_candidate(item, name) for _, name in bindings)
        ):
            continue
        stats["examined"] += 1
        headline_names = {_name(name) for name in _headline_subject_names(item)}
        subjects = [dict(record) for record in registry if isinstance(record, dict)
                    and not record.get("transaction_scope") and _name(record.get("name", "")) in headline_names
                    and _valid_registry_row(record, day)]
        if not bindings:
            stats["unbound_items"] += 1
            if subjects:
                original = item.metadata.get("geography_evidence")
                updated = dict(schema_version=1, as_of=day.isoformat(), parties=[], subjects=subjects)
                if updated != original:
                    item.metadata["geography_evidence"] = updated
                    stats["enriched"] += 1
                    stats["enriched_urls"].append(canonical_article_url_key(item.url))
            continue
        rows = []
        for role, name in bindings:
            rows.extend(dict(record, role=role, name=name) for record in registry
                        if isinstance(record, dict) and _name(record.get("name", "")) == _name(name) and _valid_registry_row(record, day)
                        and _registry_party_matches(record, item, role, bindings))
        rows.extend(_article_rows(item, item.raw_snippet, "article_snippet", day))
        key = canonical_article_url_key(item.url)
        original = item.metadata.get("geography_evidence")
        if isinstance(cache.get(key), dict):
            item.metadata["geography_evidence"] = dict(cache[key], as_of=day.isoformat())
            cached_rows = validated_geography_parties(item)
            rows.extend(row for row in cached_rows if row not in rows)
            stats["cache_hits"] += bool(cached_rows)
            if original is None:
                item.metadata.pop("geography_evidence", None)
            else:
                item.metadata["geography_evidence"] = original
        entry = dict(item=item, key=key, original=original, rows=rows, subjects=subjects, bindings=bindings,
                     need_official_proof=need_official_proof,
                     allow_fetch=classified.geography == "unknown",
                     operations=_shared_target_operation_rows(item, operation_sources, day))
        entries.append(entry)
        # Offer one publisher per actual target before another publisher for
        # the same target. One widely syndicated deal cannot consume all eight
        # page reads while another company's sole report is never attempted.
        targets = tuple(sorted({_name(name) for role, name in bindings if role == "target"}))
        entity_key = targets or tuple(sorted({_name(name) for _, name in bindings}))
        groups.setdefault(entity_key, deque()).append(entry)

    stats["entity_groups"] = len(groups)
    # Source validation is CPU work. Give the bounded network phase its own
    # deadline so slow validation cannot silently prevent every article read.
    stats["preparation_seconds"] = round(time.monotonic() - started, 3)
    deadline = time.monotonic() + max(0, min(20.0, budget_seconds))
    lookup = OfficialCountryLookup(entity_cache, day, allow_network,
                                   min(deadline, time.monotonic() + 8.0),
                                   max(.001, min(4.0, timeout_seconds)),
                                   listed_directory_path=Path(cache_path).with_name("dart-listed-v1.json")
                                   if cache_path and allow_network else None)
    for entry in entries if lookup.live or entity_cache else []:
        item, rows = entry["item"], entry["rows"]
        known = {(row["role"], _name(row["name"])) for row in rows + _shared_article_rows(item, shared_sources, day)}
        for role, name in entry["bindings"]:
            if (role, _name(name)) not in known:
                record = lookup.resolve(item, name)
                if record:
                    rows.append(dict(record, role=role, name=name))
    stats["official_registry"] = lookup.stats
    pending = deque(groups.values())
    while pending:
        group = pending.popleft()
        entry = group.popleft()
        if group:
            pending.append(group)
        item, key, rows = entry["item"], entry["key"], entry["rows"]
        shared = _shared_article_rows(item, shared_sources, day)
        rows.extend(row for row in shared if row not in rows)
        if rows or entry["operations"] or not entry["allow_fetch"] or not allow_network or not _is_public_article_url(item.url):
            continue
        if key not in fetched and (stats["requests"] >= min(8, max_pages) or time.monotonic() >= deadline):
            stats["budget_skipped"] += 1
            continue
        if key not in fetched:
            stats["requests"] += 1
            stats["requested_urls"].append(item.url)
            try:
                markup, final_url = _fetch_article(item.url, timeout=max(.001, min(4.0, timeout_seconds, deadline-time.monotonic())), deadline=deadline)
                fetched[key] = _article_text(markup, final_url)
            except Exception:
                stats["fetch_failures"] += 1
                fetched[key] = ""
        body_rows = _article_rows(item, fetched.get(key, ""), "article_body", day)
        rows.extend(body_rows)
        shared_sources.extend(body_rows)
        if body_rows and cache_path is not None:
            cache[key] = dict(schema_version=1, as_of=day.isoformat(), parties=body_rows)
            changed_cache = True

    for entry in entries:
        item, key, rows, original = entry["item"], entry["key"], entry["rows"], entry["original"]
        if entry["need_official_proof"] and not any(row.get("verification_method") == API_METHOD for row in rows):
            continue
        # Include later discoveries and contradictions rather than silently
        # keeping whichever publisher happened to be processed first.
        rows.extend(row for row in _shared_article_rows(item, shared_sources, day) if row not in rows)
        operations = entry["operations"]
        if rows or operations or entry["subjects"]:
            stats["shared_evidence_items"] += bool(operations) or any(
                str(row.get("verification_method", "")).startswith("shared_")
                for row in rows
            )
            item.metadata["geography_evidence"] = dict(schema_version=1, as_of=day.isoformat(), parties=rows)
            if entry["subjects"]:
                item.metadata["geography_evidence"]["subjects"] = entry["subjects"]
            if operations:
                item.metadata["geography_evidence"]["operations"] = operations
            if item.metadata["geography_evidence"] != original:
                stats["enriched"] += 1
                if key not in stats["enriched_urls"]:
                    stats["enriched_urls"].append(key)
        elif original is None:
            item.metadata.pop("geography_evidence", None)
        else:
            item.metadata["geography_evidence"] = original
    if cache_path is not None and (changed_cache or lookup.changed):
        save_country_cache(cache_path, cache, entity_cache, stats, publication=publication)
    stats["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return stats
