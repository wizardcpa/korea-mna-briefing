"""Keep a signed purchase of all shares from multiple owners together."""
from __future__ import annotations

from collections import defaultdict
import re

from newsclipper.issues import CANONICAL_ENTITY_ALIASES, _canonical_company_name


_NAME = r"[가-힣A-Za-z0-9&]{2,32}"
# Both sellers and the entire stake must be in the same signed clause.
# A report about one holder selling its interest is not enough.
_SPA = re.compile(
    rf"(?<![가-힣A-Za-z0-9])(?P<actor>{_NAME})(?:은|는|이|가)\s+(?:(?:\d+일|이날)\s+)?"
    rf"(?P<first>{_NAME})(?:\([A-Za-z ]{{1,45}}\))?(?:\s*(?:[·ㆍ,]|및|와|과)\s*)"
    rf"(?P<second>{_NAME})(?:(?:와|과)|(?:이|가)\s*보유한)\s+"
    rf"(?P<target>{_NAME}(?:\s+{_NAME})?)(?:\((?:이하\s*)?(?P<short>{_NAME})\))?(?:의)?\s+"
    r"(?:지분|주식)\s*(?:100\s*%|전량)(?:을|를)\s*(?:인수|취득)(?:하는|하기\s*위한)\s+"
    r"(?:주식\s*(?:매매|양수도)\s*계약(?:\(SPA\))?|본계약)(?:을|를)?\s*체결(?:했|하였다)", re.I,
)
_OTHER = re.compile(
    r"추진|협상|검토|예정|인수설|불발|철회|취소|부인|잔여|나머지|추가\s*인수|공동\s*인수|"
    r"(?:인수|거래)\s*(?:완료|종결|마무리)|계약\s*(?:해지|해제|파기)|합병|공개매수|[?？]"
)


def _agreements(item):
    if item.origin == "dart" or "체결" not in item.raw_snippet:
        return
    for clause in re.split(r"[.!?…⋯|]", item.raw_snippet):
        if re.search(r"지난해|작년|당시|과거|지난\s*\d+월|사실무근|부인|철회|무산|전례", clause):
            continue
        for agreement in _SPA.finditer(clause):
            actor = _canonical_company_name(agreement["actor"])
            target = _canonical_company_name(agreement["short"] or agreement["target"].replace(" ", ""))
            sellers = (agreement["first"], agreement["second"])
            if (not actor or not target or len({actor, target, *sellers}) != 4
                    or target not in re.sub(r"\s+", "", item.title.casefold())):
                continue
            yield actor, target, tuple(sorted(sellers))


def _headline_buyer(title, target):
    # Preserve word boundaries for the buyer. A discarded alternative in
    # "A 접은 B, C 지분 100% 인수" cannot supply either of the current parties.
    if _OTHER.search(title) or re.search(
        r"(?:인수|취득)\s*(?:계약\s*)?(?:예고|포기|재추진|가능성)|지분\s*(?!100\s*%)\d+[.\d]*\s*%", title,
    ):
        return ""
    names = CANONICAL_ENTITY_ALIASES.get(target, (target,))
    target_pattern = "|".join(r"\s*".join(map(re.escape, name)) for name in names)
    match = re.search(
        rf"(?<![가-힣A-Za-z0-9])({_NAME})\s*[,，]\s*[^,，]{{0,65}}?"
        rf"(?<![가-힣A-Za-z0-9])(?:{target_pattern})(?:의|를|을)?\s*(?:지분\s*)?(?:(?:100\s*%|전량)\s*)?"
        r"(?:인수|품는다)", title, re.I,
    )
    if match:
        return match[1]
    direct = re.match(rf"^({_NAME})\s+{re.escape(target)}\s+(?:지분\s*)?(?:100\s*%\s*)?인수", title, re.I)
    return direct[1] if direct else ""


def full_acquisitions(rows):
    """Assign only uniquely corroborated purchases, before weaker single-holder parsing."""
    rows = [r for r in rows if r.item.origin != "dart" and re.search(r"인수|품는다", r.item.title)]
    evidence = {id(r): set(_agreements(r.item)) for r in rows}
    deals = defaultdict(set)
    for agreements in evidence.values():
        for actor, target, sellers in agreements:
            deals[actor, target].add(sellers)
    result = {}
    for (actor, target), owners in deals.items():
        if len(owners) != 1:
            continue
        sellers, = owners
        # A short form is local to this contract. Another article must
        # actually pair that spelling with the full signed sentence.
        aliases = {_headline_buyer(r.item.title, target) for r in rows
                   if (actor, target, sellers) in evidence[id(r)]}
        if not any(alias and _canonical_company_name(alias) == actor for alias in aliases):
            continue
        members = []
        for row in rows:
            raw = _headline_buyer(row.item.title, target)
            if not raw:
                continue
            confirmed = (actor, target, sellers) in evidence[id(row)]
            if evidence[id(row)] and not confirmed:
                continue
            if not confirmed:
                if re.search(r"보유|잔여|나머지|매도자|합작|컨소시엄", row.item.title):
                    continue
                # Do not turn a contradictory affiliate headline into an alias.
                if _canonical_company_name(raw) != actor and not (raw in aliases and len(raw) < len(actor)):
                    continue
            members.append(row)
        if len(members) >= 2:
            for row in members:
                result.setdefault(id(row), set()).add((actor, target, sellers))
    return {key: v.pop() for key, v in result.items() if len(v) == 1}
