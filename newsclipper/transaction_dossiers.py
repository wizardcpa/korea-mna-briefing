"""Bind source observations to specific transaction legs before legacy clustering."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta, timezone
from decimal import Decimal
from functools import lru_cache

from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.models import ClassifiedItem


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
}
_ALIASES = {s.casefold(): key for key, values in SPELLINGS.items() for s in values}
_TOKEN = r"[가-힣A-Za-z0-9&+]{2,32}"
_ALT = "|".join(re.escape(s) for s in sorted(_ALIASES, key=len, reverse=True))
_WORDS = re.compile(rf"(?<![a-zA-Z0-9가-힣])({_ALT})(?=$|[^a-zA-Z0-9가-힣]|(?:이|가|은|는|을|를|의|와|과|도|에|로)(?=\s|$))", re.I)
_NOT_NAME = {"기업", "업체", "회사", "스타트업", "지원기업", "지원업체", "전문기업", "중소기업", "원대", "번째"}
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
        return "event:leg:" + "|".join((self.kind, self.actor, self.target, self.scope))


def _day(row):
    at = row.item.published_at
    return at.astimezone(KST).date() if at and at.tzinfo else None


def _amounts(text):
    return {v.eok for v in iter_korean_won_amounts(text)}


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
    if not re.search(r"전량|단독\s*(?:소유|경영)|완전자회사|100\s*%", title + " " + lead):
        return None
    # Bind the owner of the shares, not the buyer's joint venture partner as target.
    src = re.search(rf"({_TOKEN})(?:가|이)\s*(?:가진|보유한)\s+(?:[가-힣]+\s+){{0,3}}?['‘’\"]?({_TOKEN})['‘’\"]?(?:의)?\s*(?:지분|주식)", lead)
    buyer = re.match(rf"^({_TOKEN})\s*[,，]", title)
    if src and buyer:
        seller, target = src.groups()
        target = target.removesuffix("의")
        if len({seller, target, buyer[1]}) == 3 and target not in _NOT_NAME and target in title:
            return Leg("remaining-stake", buyer[1], target, seller)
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
    if anchor.kind == "merger":
        if day < min(dates) or re.search(r"반대|철회|가정|미확정|합병설", title):
            return False
        actor, target = re.escape(anchor.actor), re.escape(anchor.target)
        return bool(re.search(rf"^{actor}\s*[,，]\s*(?:자회사\s+)?{target}(?:을|를|와|과)?\s*(?:흡수)?합병", title)
                    or re.search(rf"^{actor}(?:가|이|는|은)\s+(?:자회사\s+)?{target}(?:을|를)\s*흡수합병", lead))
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
        if anchor.target not in title:
            return False
        if anchor.scope not in title + " " + lead and not re.search(r"단독\s*경영", title):
            return False
        return (bool(re.match(re.escape(anchor.actor) + r"(?:\s*[,，]|\s+\d)", title))
                and bool(re.search(r"전량|단독\s*(?:소유|경영)|완전자회사|100\s*%", title + " " + lead))
                or title.startswith(anchor.scope + ",") and "매각" in title and anchor.actor in lead)
    return False


def partition_transactions(items: list[ClassifiedItem]):
    """Return evidenced dossiers and unassigned observations; ambiguity never bridges two legs."""
    direct = {}
    dates = defaultdict(set)
    # The existing intra-group reconciler has already bound owner, holding
    # and buyer to a primary source. Never reparse a weaker subset of it.
    protected = {id(row) for row in items if row.item.metadata.get("reconciled_internal_transfer")}
    for row in items:
        row.item.metadata.pop("_transaction_leg", None)
        if (id(row) in protected or not _day(row) or _UNSAFE.search(row.item.title)
                or _SEPARATE.search(row.item.title)):
            continue
        leg = _filing(row) if row.item.origin == "dart" else (_funding(row) or _buyout(row) or _takeover(row))
        if leg:
            direct[id(row)] = leg
            dates[leg].add(_day(row))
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
        if len(members) < 2 or (max(days) - min(days)).days > 3 or all(r.item.origin == "dart" for r in members):
            rest.extend(members)
            continue
        retained_control = leg.kind == "disposal" and any(re.search(
            r"(?:최대주주|경영권).{0,20}(?:유지|변함없|변동이 없다)", r.item.raw_snippet) for r in members)
        for row in members:
            row.item.metadata["_transaction_leg"] = leg.key
            if row.item.origin == "dart":
                continue
            if leg.kind == "remaining-stake":
                row.event_type, row.control_effect = "mna", "control_transfer"
            elif leg.kind == "merger" and any(r.item.origin == "dart" and
                    r.item.metadata.get("internal_reorganization") is True for r in members):
                row.event_type, row.control_effect = "mna", "internal_reorganization"
            elif retained_control:
                row.event_type, row.control_effect = "minority_equity", "non_control"
        result.append((leg, members))
    return rest, result
