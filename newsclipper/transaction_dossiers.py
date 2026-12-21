"""Bind source observations to specific transaction legs before legacy clustering."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta, timezone
from decimal import Decimal
from functools import lru_cache

from newsclipper.amounts import canonical_korean_won_amount, iter_korean_won_amounts
from newsclipper.models import ClassifiedItem
from newsclipper.full_acquisitions import full_acquisitions
from newsclipper.merger_coverage import matches_merger_decision
from newsclipper.transaction_evidence import current_disposal_parties


KST = timezone(timedelta(hours=9))
# These are entity spellings, never assertions that two entities made a deal.
SPELLINGS = {
    "lg유플러스": ("LG U+", "LGU+", "LG유플러스"),
    "볼트업": ("LG유플러스볼트업", "볼트업"),
    "카카오모빌리티": ("카카오모빌리티", "카모"),
    "현대엘리베이터": ("현대엘리베이터", "현대엘리"),
    "현대무벡스": ("현대무벡스", "무벡스"),
    "로크웰오토메이션": ("로크웰 오토메이션", "로크웰오토메이션", "Rockwell Automation"),
    "agilox": ("애질록스", "AGILOX"),
    "mbk파트너스": ("MBK파트너스", "MBK"),
    "와콤": ("와콤", "Wacom"),
    "팔로알토네트웍스": ("팔로알토네트웍스", "팔로알토 네트웍스", "팔로알토", "Palo Alto Networks"),
    "어플라이드컴퓨트": ("Applied Compute", "어플라이드 컴퓨트", "어플라이드컴퓨트"),
    "hlb": ("HLB", "에이치엘비"),
    "hlb생명과학": ("HLB생과", "HLB생명과학", "에이치엘비생명과학"),
    "kt스카이라이프": ("KT스카이라이프", "케이티스카이라이프", "스카이라이프"),
    "kt에이치씨엔": ("KT HCN", "HCN", "케이티에이치씨엔"),
    "sk하이닉스": ("SK하이닉스", "SK하닉"),
    "키옥시아": ("키옥시아", "키오시아", "Kioxia"),
}
_ALIASES = {s.casefold(): key for key, values in SPELLINGS.items() for s in values}
_TOKEN = r"[가-힣A-Za-z0-9&+]{2,32}"
_ALT = "|".join(re.escape(s) for s in sorted(_ALIASES, key=len, reverse=True))
_WORDS = re.compile(rf"(?<![a-zA-Z0-9가-힣])({_ALT})(?=$|[^a-zA-Z0-9가-힣]|(?:이|가|은|는|을|를|의|와|과|도|에|로)(?=\s|$))", re.I)
_NOT_NAME = {"기업", "업체", "회사", "자회사", "계열사", "모회사", "스타트업", "지원기업", "지원업체", "전문기업", "중소기업", "원대", "번째"}
_UNSAFE = re.compile(r"사실무근|계획\s*없|인수.{0,6}부인|철회|무산|불발|재매각|재입찰|경쟁입찰|반대매매")
_SEPARATE = re.compile(r"(?:재|별도|추가|[12]차|브리지|브릿지)\s*(?:매각|인수|취득|투자|조달)|공동\s*인수|인수\s*컨소시엄")


def name(value: str) -> str:
    return _ALIASES.get(value.casefold(), value.casefold())


@lru_cache(maxsize=8192)
def normalized(text: str) -> str:
    text = re.sub(r"^(?:\s*\[[^\]]{1,40}\]\s*)+", "", text)
    return _WORDS.sub(lambda m: name(m[1]), text).casefold()


@dataclass(frozen=True, order=True)
class Leg:
    kind: str
    actor: str
    target: str
    scope: str

    @property
    def key(self):
        if self.kind == "merger-review":
            return "event:deal:" + "|".join(sorted((self.actor.casefold(), self.target.casefold()))) + "|merger"
        if self.kind == "full-acquisition":
            return "event:deal:" + "|".join(sorted((self.actor, self.target))) + "|acquisition"
        return "event:leg:" + "|".join((self.kind, self.actor, self.target, self.scope))


def _day(row):
    at = row.item.published_at
    return at.astimezone(KST).date() if at and at.tzinfo else None


def _amounts(text):
    return {v.eok for v in iter_korean_won_amounts(text)}


def displayed_disposal_prices(cluster, title):
    """Report only the visible rounded price of a filing-backed disposal."""
    if cluster.key.startswith("event:leg:reported-stake-sale|") and (leg := _reported_disposal(title)) and leg.key == cluster.key:
        return {"price:" + leg.scope}
    if not cluster.key.startswith("event:leg:disposal|") or not re.search(r"매각|처분", title):
        return set()
    for row in cluster.items:
        if row.item.origin == "dart" and (leg := _filing(row)) and leg.key == cluster.key:
            exact = Decimal(leg.scope.rsplit(":", 1)[1]) / 100000000
            return {"price:" + canonical_korean_won_amount(v) for v in _amounts(title)
                    if abs(v - exact) < min(1, exact / 500)}
    return set()


def internal_merger_terms(cluster, title):
    """Show terms only in filed order, against the surviving company's own filing."""
    # Later reconciliation may attach commentary without a dossier key.
    # Check every *filing* for agreement rather than asking news for that key.
    filings = [r for r in cluster.items if r.item.origin == "dart"]
    keys = {r.item.metadata.get("_transaction_leg", "") for r in filings}
    if len(keys) != 1 or not next(iter(keys)).startswith("event:leg:merger|"):
        return ""
    for row in filings:
        if row.item.metadata.get("internal_reorganization") is not True:
            continue
        leg = _filing(row)
        if not leg or leg.key not in keys:
            continue
        issuer = row.item.title.partition(" - ")[0]
        target = row.item.metadata["transaction_material_fields"]["target"]
        roles = row.item.metadata["transaction_party_roles"]
        if (issuer not in roles.get("surviving_company", ()) or target not in roles.get("dissolving_company", ())
                or name(issuer) != leg.actor or not re.search(
                    rf"{re.escape(issuer)}.*?{re.escape(target)}(?:을|를)?\s*(?:흡수\s*)?합병", title)):
            continue
        day, _, ratio = leg.scope.partition(":")
        if not ratio or "합병기일" in title or "합병비율" in title:
            continue
        try:
            effective = date.fromisoformat(day)
        except ValueError:
            continue
        return f"합병비율 {ratio.replace('/', '대 ')} · 합병기일 {effective:%Y.%m.%d}"
    return ""


def _reported_disposal(title):
    parties = current_disposal_parties(title)
    if parties:
        amounts = _amounts(title)
        if len(amounts) == 1:
            return Leg("reported-stake-sale", name(parties[0]), name(parties[1]), canonical_korean_won_amount(amounts.pop()))
    return None


def _funding(row):
    title, lead = row.item.title, row.item.raw_snippet
    if not re.search(r"지원기업|성과공유회|기술개발 지원|R\s*[&＆]\s*D", title, re.I):
        return None
    # The beneficiary must be the grammatical subject of this amount/round.
    for match in re.finditer(rf"(?<![가-힣A-Za-z])(?:㈜)?({_TOKEN}?)(?:㈜)?[이가는은의]\s+(?:약\s*)?"
                             r"([\d,]+)\s*억\s*원\s*(?:규모(?:의)?\s*)?시리즈\s*([A-F])\s*투자", lead, re.I):
        target, amount, series = match.groups()
        if target not in _NOT_NAME and target in title:
            return Leg("funding", name(target), name(target), f"{series.upper()}:{amount.replace(',', '')}억")
    return None


def _filing(row):
    item = row.item
    if item.origin != "dart" or item.metadata.get("dart_detail_status") != "ok":
        return None
    fields = item.metadata.get("transaction_material_fields") or {}
    if not re.fullmatch(r"\d{14}", str(item.metadata.get("receipt_no", ""))):
        return None
    roles = item.metadata.get("transaction_party_roles") or {}
    if item.title.endswith((" - 주요사항보고서(회사합병결정)", " - 회사합병결정")):
        issuer, target = item.title.partition(" - ")[0], fields.get("target", "")
        effective = re.fullmatch(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일", str(fields.get("effective_date", "")))
        if (effective and isinstance(target, str) and re.fullmatch(_TOKEN, target)
                and target in roles.get("merger_party", []) and issuer in fields.get("parties", [])
                and name(issuer) != name(target)):
            left, right = name(issuer), name(target)
            scope = "-".join(v.zfill(2) for v in effective.groups())
            # Both issuers can file the same exchange. Use the published
            # order and ratio, never infer a legal survivor from word order.
            ratio_text = re.sub(r"㈜|\(주\)", "", str(fields.get("merger_ratio", "")))
            ratio = re.match(rf"^({_TOKEN})\s*:\s*({_TOKEN})\s*=\s*([\d.]+)\s*:\s*([\d.]+)(?![\d.])", ratio_text)
            if ratio and {name(ratio[1]), name(ratio[2])} == {left, right}:
                left, right = name(ratio[1]), name(ratio[2])
                if all(re.fullmatch(r"\d+(?:\.\d+)?", value) for value in ratio.groups()[2:]):
                    scope += ":" + "/".join(format(Decimal(v).normalize(), "f") for v in ratio.groups()[2:])
            return Leg("merger", left, right, scope)
        return None
    if ("타법인주식및출자증권처분결정" not in item.title
            or fields.get("target") not in roles.get("target", [])):
        return None
    target = re.split(r"㈜|\(주\)|\(", str(fields.get("target", "")))[0].strip()
    cash = re.match(r"^([\d,]+)(?:\s|$)", str(fields.get("transaction_amount", "")))
    shares = str(fields.get("share_count", "")).replace(",", "")
    if not target or not cash or not shares.isdigit() or not _day(row):
        return None
    actor = item.title.partition(" - ")[0]
    if actor == item.title or not re.fullmatch(_TOKEN, target):
        return None
    return Leg("disposal", name(actor), name(target), f"{_day(row)}:{shares}:{cash[1].replace(',', '')}")


def _buyout(row):
    title, lead = normalized(row.item.title), normalized(row.item.raw_snippet)
    if (re.search(r"전환사채|간접\s*(?:지분|보유)|주식\s*전환|\bCB\b", title + " " + lead, re.I)
            or not re.search(r"인수|사들|매입|완전자회사|단독\s*(?:경영|소유)", title)):
        return None
    if not re.search(r"전량|단독\s*(?:소유|경영)|완전자회사|100\s*%", title + " " + lead):
        return None
    # Bind the owner of the shares, not the buyer's joint venture partner as target.
    src = re.search(rf"({_TOKEN})(?:가|이)\s*(?:가진|보유한)\s+(?:[가-힣]+\s+){{0,3}}?['‘’\"]?({_TOKEN})['‘’\"]?(?:의)?\s*(?:지분|주식)", lead)
    buyer = re.match(rf"^({_TOKEN})\s*[,，]", title)
    if src and buyer:
        seller, target = src.groups()
        target = target.removesuffix("의")
        owner_clause = re.split(r"\.(?!\d)|[!?…|]", lead[src.end():], maxsplit=1)[0]
        if re.search(r"공개매수에?\s*응모|인수회사에\s*재출자", owner_clause):
            return None
        if len({seller, target, buyer[1]}) == 3 and not _NOT_NAME.intersection((seller, target, buyer[1])) and target in title:
            return Leg("remaining-stake", buyer[1], target, seller)
    return None


def _conversion(row):
    title = normalized(row.item.title)
    action = re.match(rf"^({_TOKEN})\s*[,，]\s*(?:(?:일본|미국|日|美)\s*)?({_TOKEN})\s+"
                      r"(?:(?:투자|보유)\s*)?(?:전환사채|cb).{0,25}?(?:주식|보통주)\s*(?:으로\s*)?전환", title)
    ratio = re.search(r"(?:간접\s*)?지분(?:율)?\s*([\d.]+)\s*%\s*(?:를?\s*)?(?:보유|확보)", title)
    if action and ratio and re.fullmatch(r"\d+(?:\.\d+)?", ratio[1]) and Decimal(0) < Decimal(ratio[1]) < 50:
        return Leg("conversion", action[1], action[2], ratio[1] + "%")
    return None


def _takeover(row):
    title, lead = normalized(row.item.title), normalized(row.item.raw_snippet)
    if re.search(r"합작|완전자회사|단독\s*경영", title + " " + lead) or re.search(r"지분.{0,20}전량", title):
        return None
    # Use the reviewed entity vocabulary only when current source syntax binds
    # both roles. A customer, adviser or reinvesting shareholder is not a buyer.
    # New names need two independent grammatical observations within the
    # source; reviewed spellings can also bridge a title and its named lead.
    pairs = {(actor, target) for actor in {name(m[1]) for m in _WORDS.finditer(row.item.title)}
             for target in SPELLINGS if actor != target and (target in title or target in lead)}
    explicit = re.match(rf"^({_TOKEN})\s*[,，]\s*({_TOKEN}?)(?:을|를)?\s+인수(?:\s|[…⋯]|$)", title)
    if explicit:
        buyer, acquired = explicit.groups()
        if (buyer != acquired and not {buyer, acquired}.intersection(_NOT_NAME)
                and re.search(rf"^{re.escape(buyer)}(?:가|이|는|은)\s+{re.escape(acquired)}(?:을|를)\s+인수", lead)):
            pairs.add((buyer, acquired))
    matches = set()
    for actor, target in sorted(pairs):
        actor_re, target_re = map(re.escape, (actor, target))
        qualifiers = r"(?:[\d조억천백만,. 원대에달러]+)?"
        direct = re.search(rf"(?:^|[…⋯])\s*{actor_re}\s*[,，]\s*[^,…⋯]{{0,40}}?{target_re}(?:을|를)?\s*{qualifiers}인수", title)
        reverse = re.search(rf"{target_re}\s*(?:[,，]|[…⋯]+)\s*{actor_re}(?:가|이|,|\s*품으로[…⋯])\s*{qualifiers}인수", title)
        postposed = re.search(rf"{target_re}\s*인수\s*합의한\s*{actor_re}", title)
        actor_subject = rf"(?<![가-힣a-z]){actor_re}(?:\([^()]{{1,50}}\))?(?:가|이|는|은)\s+"
        bound_lead = re.search(actor_subject + rf"[^.!?…|]{{0,60}}?{target_re}(?:(?:을|를)\s*{qualifiers}인수|(?:와|과)\s+인수\s*계약을?\s*(?:맺|체결))", lead)
        if not (direct or reverse or postposed or bound_lead and re.search(rf"{actor_re}\s*[,，].{{0,42}}인수", title)):
            continue
        if re.search(r"지분|사업부|공장|보유분|추가\s*취득|전환사채", re.split(r"[…⋯]", title)[0]):
            continue
        matches.add(Leg("acquisition", actor, target, "company"))
    return matches.pop() if len(matches) == 1 else None


def _supports(row, anchor, dates):
    day = _day(row)
    if not day or not any(abs((day - d).days) <= 3 for d in dates):
        return False
    item = row.item
    title, lead = normalized(item.title), normalized(item.raw_snippet)
    if item.origin == "dart" or _UNSAFE.search(title) or _SEPARATE.search(title):
        return False
    if anchor.kind == "conversion":
        if not title.startswith(anchor.actor + ",") or anchor.target not in title.partition(",")[2]:
            return False
        if re.search(r"장내|공개매수|시간외|블록딜|유상증자|신주\s*인수|지분\s*매각", title):
            return False
        ratio = r"(?<![\d.])" + re.escape(anchor.scope)
        return bool(re.search(r"(?:지분(?:율)?\s*(?:약\s*)?|(?:주식|보통주)\s*전환.{0,5})"
                              + ratio + r"\s*(?:간접\s*)?(?:확보|보유)", title)
                    or (re.search(r"(?:전환사채|\bcb\b).{0,30}(?:주식|보통주)\s*(?:으로\s*)?전환", title)
                        and re.search(r"(?:간접\s*지분|지분율?|지분)\s*" + ratio, title + " " + lead)))
    if anchor.kind == "merger":
        return day >= min(dates) and matches_merger_decision(
            title, anchor.actor, anchor.target, lead=lead, scope=anchor.scope)
    if anchor.kind == "disposal":
        date, shares, cash = anchor.scope.split(":")
        if str(day) < date or not re.search(r"매각|처분|팔아", title) or re.search(r"별도|추가\s*(?:로\s*)?(?:매각|처분)|2차\s*매각", title):
            return False
        if not re.search(rf"^{re.escape(anchor.actor)}(?:\s*[,，]|\s+{re.escape(anchor.target)})", title) or anchor.target not in title:
            return False
        exact = Decimal(cash) / 100000000
        terms = _amounts(title)
        counts = [int(m[1].replace(",", "")) * (10000 if m[2] else 1) for m in re.finditer(r"(\d[\d,]*)\s*(만?)\s*주(?:를|\s*매각|\s*처분)", title)]
        if counts and any(n != int(shares) for n in counts):
            return False
        tolerance = min(Decimal("1"), exact / 500)
        if terms:
            if all(abs(v - exact) < tolerance for v in terms):
                return True
            # A coarse headline still needs its precise amount in the lead.
            if not (re.search(r"\d천억", title) and any(abs(v - exact) < tolerance for v in _amounts(lead))):
                return False
        return bool(counts) or any(abs(v - exact) < tolerance for v in _amounts(lead)) or shares + "주" in re.sub(r"[,\s]", "", lead)
    if anchor.kind == "remaining-stake":
        if re.search(r"전환사채|간접\s*지분|주식\s*전환", title + " " + lead):
            return False
        if anchor.target not in title:
            return False
        if anchor.scope not in title + " " + lead and not re.search(r"단독\s*경영", title):
            return False
        return (bool(re.match(re.escape(anchor.actor) + r"(?:\s*[,，]|\s+\d)", title))
                and bool(re.search(r"전량|단독\s*(?:소유|경영)|완전자회사|100\s*%", title + " " + lead))
                or title.startswith(anchor.scope + ",") and "매각" in title and anchor.actor in lead)
    if anchor.kind == "acquisition":
        # A disclosed buyer may be absent from a headline about a supplier.
        # An explicitly reinvesting customer is not a competing buyer.
        return bool(re.search(re.escape(anchor.target) + r"(?:을|를)?\s+[\d조억천백만,. 원대에달러]*인수", title)
                    and re.search(r"(?:거래소|감독원)\s*공시에\s*따르면\s+" + re.escape(anchor.actor) + r"(?:는|은|가|이)\s", lead)
                    and re.search(r"인수회사에\s*재출자", lead))
    return False


def group_stem(actor: str) -> str:
    return re.sub(r"(?:그룹|홀딩스|지주)$", "", actor) or actor


def _group_variant_legs(legs: set) -> dict:
    """Map acquirer-name variants of one remaining-stake purchase to its most specific name.

    Only the remaining-stake leg is merged, and only when kind, target and
    seller agree and one acquirer name is the other's group prefix. Different
    targets, sellers or unrelated buyers never merge.
    """
    mapping = {}
    by_scope = defaultdict(list)
    for leg in legs:
        if leg.kind == "remaining-stake":
            by_scope[(leg.kind, leg.target, leg.scope)].append(leg)
    for variants in by_scope.values():
        if len(variants) < 2:
            continue
        stems = {leg: group_stem(leg.actor) for leg in variants}
        shortest = min(stems.values(), key=len)
        if len(shortest) < 2 or not all(stem.startswith(shortest) for stem in stems.values()):
            continue
        chosen = max(variants, key=lambda leg: (len(leg.actor), leg.actor))
        mapping.update({leg: chosen for leg in variants})
    return mapping


def _affiliate_merger_reviews(items):
    """A proposed subsidiary merger can follow the parent's abandoned sale talks."""
    rows = [r for r in items if r.item.origin != "dart" and "합병" in r.item.title
            and re.search(r"합병\s*(?:검토|설|시\b|카드|방안)", r.item.title)
            and not re.search(r"승인|체결|완료|부인|합병\s*(?:무산|철회|불발)", r.item.title)]
    anchors = set()
    for row in rows:
        for m in re.finditer(
            rf"({_TOKEN})(?:와|과)\s+({_TOKEN})(?:은|는|이|가)\s+각각\s+자회사\s+"
            rf"({_TOKEN})(?:와|과)\s+({_TOKEN})(?:을|를)\s+(?:흡수)?합병하는\s+방안을\s+검토하고\s+있다",
            row.item.raw_snippet,
        ):
            if len(set(m.groups())) == 4 and all(v in row.item.title for v in m.groups()[2:]):
                anchors.add(m.groups())
    for row in rows:
        candidates = set()
        for parent_a, parent_b, a, b in anchors:
            title = row.item.title
            if a in title and b in title:
                candidates.add(Leg("merger-review", a, b, "subsidiaries"))
                continue
            # A research headline can name the parent. Require its own
            # excerpt to identify both subsidiaries as merger parties.
            if ((a in title or b in title) and re.search(r"합병\s*시\b", title)
                    and any(parent in title or re.sub(r"^[A-Z]{2,4}(?=[가-힣])", "", parent) in title
                            for parent in (parent_a, parent_b))
                    and re.search(rf"{re.escape(a)}(?:이|가)\s+{re.escape(b)}(?:을|를)\s+흡수합병", row.item.raw_snippet)):
                candidates.add(Leg("merger-review", a, b, "subsidiaries"))
        if len(candidates) == 1:
            yield id(row), candidates.pop()


def partition_transactions(items: list[ClassifiedItem]):
    """Return evidenced dossiers and unassigned observations; ambiguity never bridges two legs."""
    direct = {}
    dates = defaultdict(set)
    # The existing intra-group reconciler has already bound owner, holding
    # and buyer to a primary source. Never reparse a weaker subset of it.
    protected = {id(row) for row in items if row.item.metadata.get("reconciled_internal_transfer")}
    dated = [r for r in items if id(r) not in protected and _day(r)]
    whole = full_acquisitions(dated)
    direct.update(_affiliate_merger_reviews(dated))
    for row in items:
        if str(row.item.metadata.get("_transaction_leg", "")).startswith("event:deal:"):
            row.item.metadata.pop("_full_purchase_target", None)
            row.item.metadata.pop("_corroborated_sale_target", None)
            row.item.metadata.pop("_coalesced_event_id", None)
        row.item.metadata.pop("_transaction_leg", None)
        if id(row) in protected or id(row) in direct or not _day(row):
            continue
        if id(row) in whole:
            actor, target, sellers = whole[id(row)]
            direct[id(row)] = Leg("full-acquisition", actor, target, "+".join(sellers))
            continue
        leg = _reported_disposal(row.item.title) if row.item.origin != "dart" else None
        if not leg:
            if _UNSAFE.search(row.item.title) or _SEPARATE.search(row.item.title):
                continue
            leg = _filing(row) if row.item.origin == "dart" else (_funding(row) or _conversion(row) or _buyout(row) or _takeover(row))
        if leg:
            direct[id(row)] = leg
    # One acquirer reported as "포스코", "포스코그룹", "포스코인터" and
    # "포스코인터내셔널" buying the same target from the same seller is one leg.
    canonical = _group_variant_legs(set(direct.values()))
    by_id = {id(row): row for row in items}
    for key, leg in list(direct.items()):
        direct[key] = canonical.get(leg, leg)
        dates[direct[key]].add(_day(by_id[key]))
    groups = defaultdict(list)
    rest = []
    for row in items:
        if id(row) in protected:
            rest.append(row)
            continue
        leg = direct.get(id(row))
        if leg is None:
            matches = [k for k, ds in dates.items() if _supports(row, k, ds)]
            leg = matches[0] if len(matches) == 1 else None
        if leg:
            groups[leg].append(row)
        else:
            rest.append(row)
    result = []
    for leg, members in sorted(groups.items()):
        days = [_day(r) for r in members]
        if ((len(members) < 2 and leg.kind != "reported-stake-sale") or (max(days) - min(days)).days > 3
                or all(r.item.origin == "dart" for r in members)):
            rest.extend(members)
            continue
        retained_control = leg.kind == "disposal" and any(re.search(
            r"(?:최대주주|경영권).{0,20}(?:유지|변함없|변동이 없다)", r.item.raw_snippet) for r in members)
        for row in members:
            row.item.metadata["_transaction_leg"] = leg.key
            if row.item.origin == "dart":
                continue
            if leg.kind == "full-acquisition":
                row.item.metadata["_coalesced_event_id"] = leg.key
                row.item.metadata["_full_purchase_target"] = leg.target
                row.item.metadata["_corroborated_sale_target"] = {
                    "kind": "full-acquisition", "parties": {"buyer": leg.actor, "target": leg.target},
                }
                row.tags = [tag for tag in row.tags if tag != "우선협상대상자 선정"]
                row.event_type, row.control_effect = "mna", "control_transfer"
            elif leg.kind == "merger-review":
                row.item.metadata["_coalesced_event_id"] = leg.key
                row.event_type, row.stage, row.deal_status = "mna", "진행 중 딜/매각설", "review"
                row.item.metadata["_corroborated_sale_target"] = {
                    "kind": "merger-review", "parties": {"participant": leg.actor, "other": leg.target},
                }
                row.tags = ["합병 검토"]
            elif leg.kind == "remaining-stake":
                row.event_type, row.control_effect = "mna", "control_transfer"
            elif leg.kind == "conversion":
                row.event_type, row.control_effect = "minority_equity", "unknown"
                row.item.metadata["transaction_party_roles"] = {"investor": [leg.actor], "target": [leg.target]}
            elif leg.kind == "merger" and any(r.item.origin == "dart" and
                    r.item.metadata.get("internal_reorganization") is True for r in members):
                row.event_type, row.control_effect = "mna", "internal_reorganization"
            elif retained_control:
                row.event_type, row.control_effect = "minority_equity", "non_control"
        result.append((leg, members))
    return rest, result
