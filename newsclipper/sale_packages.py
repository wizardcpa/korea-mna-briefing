"""Reconcile an evidenced deal total with its component share sales.

Only join whole clusters backed by the same named parties, deal window and
target. Neither a common purchase price nor a common investor is an identity.
"""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from newsclipper import regex as re
from newsclipper.amounts import (
    canonical_korean_won_amount, financing_or_valuation_role, format_korean_won_amount, iter_korean_won_amounts,
)
from newsclipper.dedupe import independent_publisher_count
from newsclipper.entity_identity import compact_entity_text
from newsclipper.issues import IssueCluster

_NAME = r"[가-힣A-Za-z0-9&]{2,30}"
_BUYER = rf"{_NAME}(?:\s+PE)?"
_CHANGED = re.compile(r"정정|조건\s*변경|무산|철회|결렬|부인|매각설|인수설|계약\s*해지|(?:거래|인수|매각)\s*(?:완료|종결)(?!\s*(?:예정|앞둬|목표))")
_OPERATOR = re.compile(
    rf"^(?:\[[^]]+\]\s*)?(?P<buyer>{_BUYER})[,，]\s*['‘]?(?P<brand>{_NAME})['’]?\s+"
    r"(?:국내\s*)?(?:운영사\s*)?(?:지분\s*)?(?P<ratio>\d+(?:\.\d+)?)\s*%\s*"
    r"(?:인수|매입)\s*(?:합의|결정|계약)(?!\s*(?:전|설|예정|추진|검토|불발|미정|가능))"
)
_COMBINED_INVESTMENT = re.compile(
    r"구주\s*(?:매입|인수)?(?:과|와|[·+])?\s*신주\s*(?:인수|매입)(?:에|를\s*합쳐)?\s*"
    r"(?:총|합계)\s*(?:약\s*)?$"
)
_SIGNED_UNIT = re.compile(
    rf"^(?P<buyer>{_BUYER}),\s*(?P<owner>{_NAME})\s+(?P<unit>{_NAME})\s*사업부(?:문)?\s*인수"
    r".{0,12}(?:SPA|주식매매계약|본계약)\s*체결(?!\s*예정)"
)


def _in_window(row, anchor):
    stamp = row.item.published_at
    return (stamp and anchor.item.published_at and
            abs(stamp.date() - anchor.item.published_at.date()) <= timedelta(days=1)
            and not _CHANGED.search(row.item.title))


def _operator_sale(clusters, filing):
    meta = filing.item.metadata
    fields = meta.get("transaction_material_fields") or {}
    roles = meta.get("transaction_party_roles") or {}
    seller = filing.item.title.partition(" - ")[0].strip()
    if not isinstance(fields, dict) or not isinstance(roles, dict):
        return
    target = fields.get("target")
    cash = str(fields.get("transaction_amount", "")).replace(",", "")
    if (meta.get("transaction_type") != "sale" or meta.get("dart_detail_status") != "ok"
            or meta.get("dart_is_correction") or not seller or not isinstance(target, str)
            or roles.get("target") != [target] or not target or not re.fullmatch(r"[0-9]{1,24}", cash)):
        return
    try:
        closing = date.fromisoformat(str(fields.get("closing_date", "")))
    except ValueError:
        return
    secondary = Decimal(cash).scaleb(-8)
    # A local brand licence or a foreign brand name is not the target's domicile.
    # Require an explicit reference to the named Korean operating company.
    anchors = []
    for cluster in clusters:
        for row in cluster.items:
            item = row.item
            match = _OPERATOR.match(item.title)
            if not match or not _in_window(row, filing) or item.published_at.date() >= closing:
                continue
            buyer, brand, ratio = match.groups()
            if not 50 < Decimal(ratio) <= 100:
                continue
            ratio = format(Decimal(ratio).normalize(), "f")
            relation = re.compile(
                rf"{re.escape(brand)}['’]?(?:의)?\s*국내\s*운영사(?:인)?\s*{re.escape(target)}(?:의)?\s*"
                rf"지분\s*{re.escape(ratio)}(?:\.0+)?\s*%"
            )
            # Search providers concatenate snippets for the same URL. A total
            # from another snippet might describe a different transaction.
            for snippet in item.raw_snippet.split("|"):
                if not relation.search(snippet) or buyer not in snippet:
                    continue
                for amount in iter_korean_won_amounts(snippet):
                    if _COMBINED_INVESTMENT.search(snippet[:amount.start]):
                        anchors.append((buyer, brand, ratio, amount.eok, row))
    if len({a[:4] for a in anchors}) != 1:
        return
    buyer, brand, ratio, total, primary = min(anchors, key=lambda a: a[-1].item.url)
    parts = []
    for cluster in clusters:
        if all(row is filing or (
            row.item.origin != "dart" and _in_window(row, filing)
            and re.search(r"매각|인수|경영권|구주|넘긴다", row.item.title)
            and (brand in row.item.title or target in row.item.title)
            and (buyer in row.item.title + row.item.raw_snippet or seller in row.item.title + row.item.raw_snippet)
        ) for row in cluster.items):
            parts.append(cluster)
    rows = [row for part in parts for row in part.items]
    if filing not in rows or primary not in rows:
        return
    # The filing concerns the seller's existing shares only. The subscription
    # must be separately identified by the operator, buyer and resulting stake.
    subscriptions = {}
    for row in rows:
        item = row.item
        if seller not in item.title or brand not in item.title or "경영권" not in item.title:
            continue
        for snippet in item.raw_snippet.split("|"):
            if not (target in snippet and re.search(r"신주\s*인수", snippet)
                    and re.search(rf"{re.escape(buyer)}(?:의)?\s*(?:지분율은?\s*)?{re.escape(ratio)}(?:\.0+)?\s*%", snippet)):
                continue
            for amount in iter_korean_won_amounts(snippet):
                if re.match(r"\s*에\s*발행", snippet[amount.end:]):
                    subscriptions[amount.eok] = row
    if len(subscriptions) != 1:
        return
    subscription, source = subscriptions.popitem()
    if (secondary < 1 or subscription <= 0 or abs(secondary + subscription - total) >= Decimal("0.5")
            or independent_publisher_count([source, primary]) < 2):
        return
    for row in rows:
        if row.item.origin == "dart":
            continue
        named = re.search(rf"경영권(?:을)?\s+({_BUYER})에(?:게)?\s*(?:매각|넘)", row.item.title)
        if named and not named[1][0].isdigit() and named[1] not in (buyer, buyer + "코리아"):
            return
        for amount in iter_korean_won_amounts(row.item.title):
            prefix = row.item.title[:amount.start]
            if re.search(r"지분\s*가치(?:는|가)?\s*(?:약\s*)?$", prefix):
                continue
            if min(abs(amount.eok - value) for value in (secondary, subscription, total)) >= Decimal("0.5"):
                return
    parties = {"buyer": buyer, "seller": seller, "target": target}
    rounded = secondary.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return parts, primary, {
        "kind": "operator_sale", "parties": parties, "country_source": primary.item.url,
        "title": f"{buyer}, {seller}의 {brand} 국내 운영사 {target} 경영권 인수 합의",
        "terms": (f"구주 약 {format_korean_won_amount(rounded)} · 신주 {format_korean_won_amount(subscription)}"
                  f" · 총투자 약 {format_korean_won_amount(total)} · 거래 후 지분율 {ratio}% · 종결 예정일 {closing:%Y.%m.%d}"),
        "facts": ["control:control_transfer", "stake-ratio:" + ratio, "price:" + canonical_korean_won_amount(total),
                  "condition:secondary-eok:" + str(rounded), "condition:subscription-eok:" + format(subscription.normalize(), "f"),
                  "condition:expected-closing:" + closing.isoformat()],
        "source_urls": [primary.item.url, source.item.url, filing.item.url],
    }


def _division_sale(clusters, primary, match):
    buyer, owner, unit = match.groups()
    item = primary.item
    # The shorter group name in the headline must expand to a legal seller
    # in the sentence describing THIS acquisition and the signed contract.
    contract = re.search(
        rf"{re.escape(buyer)}(?:는|가)\s+(?:이날\s+)?({re.escape(owner)}[가-힣A-Za-z0-9]*)[와과]\s+"
        rf"([^.!?|…]{{1,65}}{re.escape(unit)})\s*사업부(?:문)?를?\s+인수[^.!?|…]{{0,35}}?계약(?:\(SPA\))?을?\s*체결했다",
        item.raw_snippet,
    )
    if not contract:
        return
    seller, description = contract.groups()

    def addresses_unit(row):
        title = row.item.title
        if row.item.origin == "dart" or not _in_window(row, primary) or buyer not in title or "사업" not in title:
            return False
        name = re.search(rf"(?<![가-힣A-Za-z0-9])({re.escape(owner)}[가-힣A-Za-z0-9]*)(?=[,，\s])", title)
        return bool(name and seller.startswith(name[1]))

    priced = defaultdict(list)
    parts = []
    bridge = set()
    unit_evidence = defaultdict(set)
    for cluster in clusters:
        if not all(addresses_unit(row) for row in cluster.items):
            continue
        amounts = []
        for row in cluster.items:
            title = row.item.title
            if "매각" not in title:
                continue
            values = list(iter_korean_won_amounts(title))
            if any(financing_or_valuation_role(title, amount.start, amount.end) for amount in values):
                return
            if len(values) > 1:
                return
            if values:
                value = values[0].eok
                amounts.append((row, value))
                if unit in title and any(token in description for token in re.findall(_NAME, title)
                                         if token != unit and token not in seller and token not in buyer):
                    bridge.add(value)
        if amounts or primary in cluster.items:
            parts.append(cluster)
            for row, value in amounts:
                priced[value].append(row)
            for row in cluster.items:
                label = re.search(rf"({_NAME})\s+사업(?:부문|부)?", row.item.title)
                if not label:
                    continue
                # Two business labels may describe the same package. Require a
                # common named subsidiary stake in the sale scope as a bridge.
                unit_evidence[label[1]].update(re.findall(
                    r"(?:이번\s*거래|매각\s*대상)[^.|…]{0,120}?([가-힣A-Za-z0-9]{2,}법인)\s*지분",
                    row.item.raw_snippet,
                ))
    if len(priced) != 1 or primary not in [row for part in parts for row in part.items]:
        return
    price, sources = priced.popitem()
    if price not in bridge or independent_publisher_count(sources) < 2:
        return
    included_stakes = unit_evidence.get(unit, set())
    if any(label != unit and not sites.intersection(included_stakes)
           for label, sites in unit_evidence.items()):
        return
    target = f"{seller} {unit} 사업부"
    scope = next((row for row in sources if re.search(
        r"매각\s*대상[^.|…]{0,110}국내\s*사업부문", row.item.raw_snippet)), None)
    return parts, primary, {
        "kind": "division_sale", "parties": {"buyer": buyer, "seller": seller, "target": target},
        "country_source": scope.item.url if scope else "",
        "title": f"{buyer}, {target} 인수 계약 체결", "terms": "전체 매각 규모 " + format_korean_won_amount(price),
        "facts": ["status:contract", "stage:confirmed", "control:business_transfer", "price:" + canonical_korean_won_amount(price)],
        "source_urls": [item.url, *[row.item.url for row in sources]],
    }


# A 100% acquisition and one shareholder selling their entire holding may
# be reported for different sums. Require explicit share counts, an owner,
# and a purchase filing. Matching a percentage by arithmetic alone is unsafe.
_PART_SALE = re.compile(
    rf"(?<!\w)(?P<seller>{_NAME})(?:은|는|이|가)\s+(?:(?:지난\s*)?\d{{1,2}}일\s+)?"
    rf"(?P<buyer>{_NAME})(?:와|과|에|에게)\s+(?P<target>[가-힣A-Za-z0-9& ]{{2,42}}?)\s+"
    r"(?:주식|지분)\s*(?:(?P<man>[0-9,]{1,8})만\s*)?(?P<units>[0-9,]{1,13})?주\s*"
    r"\(\s*(?:지분율\s*)?(?P<pct>\d{1,2}(?:\.\d+)?)\s*%\s*\)(?:을|를)?\s*(?:약\s*)?$"
)


def _whole_purchase(cluster, filing):
    """Resolve only an already linked acquisition. Preserve its original ID."""
    meta = filing.item.metadata
    if (meta.get("transaction_type") != "acquisition" or meta.get("dart_detail_status") != "ok"
            or meta.get("dart_is_correction") or "타법인주식및출자증권취득결정" not in filing.item.title
            or not filing.item.published_at or sum(r.item.origin == "dart" for r in cluster.items) != 1):
        return
    fields = meta.get("transaction_material_fields") or {}
    roles = meta.get("transaction_party_roles") or {}
    if not isinstance(fields, dict) or not isinstance(roles, dict):
        return
    legal = fields.get("target")
    if (not isinstance(legal, str) or not legal or roles.get("target") != [legal]
            or legal not in (meta.get("transaction_parties") or [])
            or not re.fullmatch(r"\d{14}", str(meta.get("receipt_no", "")))
            or not re.fullmatch(r"100(?:\.0+)?", str(fields.get("holding_ratio")))):
        return
    shares, cash = [str(fields.get(k, "")).replace(",", "") for k in ("share_count", "transaction_amount")]
    if not all(re.fullmatch(r"[1-9][0-9]{0,19}", v) for v in (shares, cash)):
        return
    buyer = filing.item.title.partition(" - ")[0].strip()
    # Use only the issuer's own English company name in the target field.
    alias = re.search(r"\(([A-Za-z][A-Za-z0-9 &]+?)\s+(?:Co\.,?\s*Ltd\.?|Inc\.?)\)$", legal, re.I)
    names = {legal, alias[1]} if alias else {legal}
    total = Decimal(cash).scaleb(-8)
    rounded = total.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    sellers = {}
    reports = [r for r in cluster.items if r is not filing]
    if not any("매각" in r.item.title for r in reports):
        return
    from newsclipper.quality_gate import _has_explicit_price_change
    if _has_explicit_price_change([cluster]):
        return
    for row in reports:
        item = row.item
        if (not item.published_at or abs(item.published_at - filing.item.published_at) > timedelta(days=3)
                or _CHANGED.search(item.title)
                or re.search(r"계약\s*(?:체결|파기|해제)|인수\s*포기|협상\s*중단|주당\s*[0-9]", item.title)):
            return
        for clause in item.raw_snippet.split("|"):
            for amt in iter_korean_won_amounts(clause):
                match = _PART_SALE.search(clause[:amt.start])
                if not match or match["buyer"] != buyer or match["target"] not in names:
                    continue
                if not re.match(r"\s*에\s*(?:매각|양도)", clause[amt.end:]):
                    continue
                if re.search(r"(?:지난해|작년|과거|당시|이전 거래)[^.|…]{0,30}$", clause[:match.start()]):
                    continue
                count = (int((match["man"] or "").replace(",", "") or 0) * 10000
                         + int((match["units"] or "").replace(",", "") or 0))
                pct = Decimal(match["pct"])
                part = total * pct / 100
                if (count * 100 != int(shares) * pct or not 0 < pct < 100 or match["seller"] == buyer
                        or part.quantize(Decimal(1), rounding=ROUND_HALF_UP) != amt.eok or amt.eok >= rounded):
                    return
                sellers[match["seller"], match["target"], pct, amt.eok] = row
    if len(sellers) != 1:
        return
    (seller, target, pct, proceeds), source = sellers.popitem()
    primary = []
    for row in reports:
        title = row.item.title
        for amt in iter_korean_won_amounts(title):
            if amt.eok == proceeds:
                if not (title.startswith(seller + ",") and "매각" in title
                        and not re.search(r"지분\s*100(?:\.0+)?\s*%", title)
                        and all(s in title + row.item.raw_snippet for s in (target, buyer))):
                    return
            elif amt.eok != rounded or buyer not in title:
                return
            elif (title.startswith(buyer + ",") and target in title
                  and re.search(r"지분\s*100(?:\.0+)?\s*%", title) and "인수" in title):
                primary.append(row)
    if not primary:
        return
    lead = min(primary, key=lambda r: (len(r.item.title), r.item.url))
    country = meta.get("dart_target_nationality") or {}
    domestic = isinstance(country, dict) and country.get("target") == legal and country.get("country") == "KR"
    return lead, {
        "kind": "whole_purchase", "parties": {"buyer": buyer, "seller": seller, "target": target},
        "country_source": filing.item.url if domestic else "",
        "title": f"{buyer}, {target} 지분 100% 인수 결정",
        "terms": (f"전체 취득금액 약 {format_korean_won_amount(rounded)}"
                  f" · {seller} 보유 지분 {pct}% 매각대금 약 {format_korean_won_amount(proceeds)}"),
        "facts": ["stage:confirmed", "control:control_transfer", "stake-ratio:100",
                  "price:" + canonical_korean_won_amount(rounded)],
        "primary_url": lead.item.url, "source_urls": [lead.item.url, source.item.url, filing.item.url],
    }


def fold_sale_packages(clusters):
    candidates = []
    for cluster in clusters:
        for row in cluster.items:
            if row.item.origin == "dart":
                if whole := _whole_purchase(cluster, row):
                    lead, package = whole
                    for member in cluster.items:
                        member.item.metadata["_corroborated_sale_target"] = package
                        member.item.metadata["_coalesced_event_id"] = cluster.key
                    cluster.representative = lead
                elif result := _operator_sale(clusters, row):
                    candidates.append(result)
            elif match := _SIGNED_UNIT.match(row.item.title):
                if result := _division_sale(clusters, row, match):
                    candidates.append(result)
    overlaps = Counter(id(part) for parts, _, _ in candidates for part in parts)
    replaced = {}
    for parts, primary, sale in candidates:
        if any(overlaps[id(part)] > 1 for part in parts):
            continue
        rows = [row for part in parts for row in part.items]
        key = "event:ownership-transfer:" + compact_entity_text(sale["parties"]["target"])
        sale["primary_url"] = primary.item.url
        for row in rows:
            row.item.metadata["_corroborated_sale_target"] = sale
            row.item.metadata["_coalesced_event_id"] = key
        merged = IssueCluster(key, primary, rows)
        replaced.update({id(part): merged for part in parts})
    result = {}
    for cluster in clusters:
        combined = replaced.get(id(cluster), cluster)
        result[id(combined)] = combined
    return list(result.values())


def sale_package(rows):
    if rows and (sale := rows[0].item.metadata.get("_corroborated_sale_target")) and sale.get("terms"):
        if (any(row.item.url == sale["primary_url"] for row in rows)
                and all(row.item.metadata.get("_corroborated_sale_target") == sale for row in rows)):
            return sale
    return None
