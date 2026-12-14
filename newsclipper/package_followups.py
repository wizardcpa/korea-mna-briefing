"""Reunite coverage of an evidenced package or the same attributed offer report."""
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta
import re

from newsclipper.amounts import canonical_korean_won_amount, format_korean_won_amount, iter_foreign_currency_amounts, iter_korean_won_amounts
from newsclipper.entity_identity import compact_entity_text
from newsclipper.issues import IssueCluster
from newsclipper.proposal_clusters import bind

NAME = r"[가-힣A-Za-z0-9&]{2,32}"
BUYER = rf"{NAME}(?:\s+PE)?"
BTA = re.compile(
    rf"(?<!\w)(?P<buyer>{BUYER})(?:는|가)\s+(?:(?:전일|이날|앞서)\s+)?(?P<seller>{NAME})"
    rf"(?:\([^)]{{1,25}}\))?[와과]\s+(?P<unit>{NAME})\s*사업부(?:문)?의?\s*인수를?\s*위한\s*"
    rf"(?:사업|영업)양수도계약(?:\(BTA\))?[,·]\s*(?:중국\s+|일본\s+|미국\s+)?(?P<site>{NAME}법인)\s*"
    r"지분\s*(?:100\s*%|전량)[^.!?…|]{0,20}주식매매계약(?:\(SPA\))?을?\s*체결했다")
UNIT_HEAD = re.compile(rf"(?P<seller>{NAME})\s*[,，]\s*(?P<label>{NAME}\s*(?:[·ㆍ]|및|과|와)\s*{NAME}\s+"
                       rf"(?P<unit>{NAME}))\s*사업(?:부문|부)?\s*매각")
REVISION = re.compile(r"철회|무산|해지|부인|거래\s*(?:종결|완료)|매각\s*(?:완료|가액\s*조정)|재매각|조건\s*변경")
OFFER = re.compile(
    rf"(?P<day>\d{{1,2}}일)(?:\(현지시간\))?\s+(?P<wire>{NAME}(?:\([A-Z]+\))?)에\s*따르면\s*"
    rf"(?P<buyer>{NAME})(?:는|은|가|이)\s+약\s*(?P<amount>[\d,.]+\s*(?:억|조)\s*달러)\s*규모의\s*"
    rf"(?P<target>{NAME})\s+인수\s*계약\s*체결에\s*근접")


def _near(item, anchor):
    return (item.origin != "dart" and item.published_at and anchor.published_at
            and abs(item.published_at - anchor.published_at) <= timedelta(days=3))


def _label(value):
    return re.sub(r"\s|[·ㆍ]|및", "", value)


def _amount_after(pattern, text):
    return {a.eok for a in iter_korean_won_amounts(text)
            if re.search(pattern + r"\s*$", text[:a.start])}


def _division(clusters, evidence, anchor, match):
    buyer, seller, unit, site = match.groups()
    detail_names = {}
    for item in evidence:
        if not _near(item, anchor) or site not in item.raw_snippet or not (m := UNIT_HEAD.search(item.title)):
            continue
        if m["seller"] == seller and re.search(re.escape(site) + r"\)?\s*지분\s*(?:전량|100\s*%)", item.raw_snippet):
            detail_names[_label(m["label"])] = (m["unit"], item)
    if len(detail_names) != 1:
        return
    (label, (historical_unit, detail)), = detail_names.items()
    # Validate a single price as the sum of the domestic unit and subsidiary
    # shares in an independently reported breakdown. Other figures are context.
    totals = _amount_after(r"거래\s*금액은\s*총", anchor.raw_snippet)
    breakdown = {}
    for item in evidence:
        if not _near(item, anchor) or site not in item.raw_snippet or buyer not in item.raw_snippet:
            continue
        for a in _amount_after(r"국내\s*영업양도", item.raw_snippet):
            for b in _amount_after(re.escape(site) + r"\s*지분", item.raw_snippet):
                if a + b in totals and a > 0 and b > 0:
                    breakdown[a, b] = item
    if len(breakdown) != 1:
        return
    ((domestic, shares), split), = breakdown.items()
    total = domestic + shares
    seller_names = {seller}
    for item in evidence:
        if not _near(item, anchor) or seller not in item.raw_snippet:
            continue
        shortened = re.search(rf"(?P<short>{NAME})[,，]\s*[^…]+", item.title)
        if (shortened and seller.startswith(shortened["short"]) and buyer in item.title and unit in item.title
                and any(a.eok == total for a in iter_korean_won_amounts(item.title))):
            seller_names.add(shortened["short"])

    def belongs(row):
        item = row.item
        if not _near(item, anchor) or REVISION.search(item.title) or row.item.metadata.get("_transaction_leg"):
            return False
        if item.url in (anchor.url, detail.url, split.url):
            return True
        title = re.split(r"…|\.\.", item.title)[0]
        head = re.search(rf"(?P<seller>{NAME})[,，]\s*(?P<body>.+)", title)
        if not head or head["seller"] not in seller_names:
            return False
        body = head["body"]
        known_unit = re.search(rf"(?<!\w){re.escape(unit)}\s*사업", body) or label + "사업" in _label(body)
        if not known_unit or not re.search(r"매각|양도|넘긴다", body):
            return False
        counterparties = re.findall(rf"({BUYER})(?:에|에게|와|과|로)\s+", body)
        if any(name != buyer and not re.search(r"사업부?문?$|규모$|원$|억$", name) for name in counterparties):
            return False
        prices = {a.eok for a in iter_korean_won_amounts(body)}
        return not prices or prices == {total}

    parts = [c for c in clusters if c.items and all(belongs(r) for r in c.items)]
    rows = [r for c in parts for r in c.items]
    # The known total and a named purchaser must also be present in a public
    # source, rather than substituting a search excerpt for the lead article.
    leaders = [r for r in rows if buyer in r.item.title and unit in r.item.title
               and any(a.eok == total for a in iter_korean_won_amounts(r.item.title))]
    if len(parts) < 2 or not leaders:
        return
    lead = max(leaders, key=lambda r: ("계약" in r.item.title, "매각" in r.item.title, r.item.url))
    target = f"{seller} {historical_unit} 사업부"
    key = "event:ownership-transfer:" + compact_entity_text(target)
    country = re.search(rf"(중국|일본|미국)\s+{re.escape(site)}\s*지분", match[0])
    site_label = (country[1] + " " if country else "") + site
    package = dict(kind="division_sale", primary_url=lead.item.url, parties=dict(seller=seller, buyer=buyer, target=target),
                   title=f"{seller}, {buyer}에 {unit} 사업 매각 계약 체결",
                   terms=f"전체 매각 규모 {format_korean_won_amount(total)} · 국내 영업양도 {format_korean_won_amount(domestic)}"
                         f" · {site_label} 지분 {format_korean_won_amount(shares)}", country_source=split.url,
                   source_urls=list(dict.fromkeys((lead.item.url, anchor.url, split.url, detail.url))),
                   facts=["status:contract", "stage:confirmed", "control:business_transfer", "price:" + canonical_korean_won_amount(total)])
    return parts, lead, key, package


def _pending_offers(clusters, evidence):
    groups = defaultdict(list)
    for c in clusters:
        for row in c.items:
            for m in OFFER.finditer(row.item.raw_snippet):
                groups[m["day"],m["wire"],m["amount"].replace(" ","")].append((c,row,m))
    replacements = {}
    for (_, _, amount), claims in groups.items():
        if len({id(c) for c, _, _ in claims}) != 2:
            continue
        money = next(iter_foreign_currency_amounts(amount), None)
        if not money or money.raw != amount:
            continue
        shorts = [m for _, _, m in claims if re.fullmatch(r"[A-Z]{2,5}", m["buyer"])]
        leads = [(c, r, m) for c, r, m in claims if re.fullmatch(r"[가-힣]{3,}", m["buyer"])
                 and r.item.title.startswith(m["buyer"] + ",")]
        if len({(m["buyer"], m["target"]) for m in shorts}) != 1 or len(leads) != 1:
            continue
        main, lead, full = leads[0]
        short = shorts[0]
        target = re.search(rf",\s*(?:(?:[美英日中佛獨]|[가-힣]{{2,8}})\s+)?({NAME})\s+인수\s*(?:추진|협상)", lead.item.title)
        if not target or not full["target"].startswith(target[1]) or not target[1].startswith(short["target"]):
            continue
        abbr, buyer = short["buyer"], full["buyer"]
        # Independent same-day copy uses the abbreviation as its headline
        # subject and the full company as subject of the acquisition financing.
        if not any(_near(i, lead.item) and re.search(rf"(?:^|…)\s*{re.escape(abbr)}\s*,", i.title)
                   and re.search(rf"{re.escape(buyer)}(?:는|가|은|이)\s*인수에\s*필요한\s*자금", i.raw_snippet) for i in evidence):
            continue
        parts = list({id(c): c for c, _, _ in claims}.values())
        claimed_urls = {j.item.url for _, j, _ in claims}
        if not all(_near(r.item, lead.item) and not REVISION.search(r.item.title)
                   and not re.search(r"(?:계약\s*체결|인수\s*완료)(?:[.…]|$)", r.item.title)
                   and not re.search(r"(?:이후|오늘|결국|양사는)\s*[^.!?…|]{0,35}(?:최종|본)계약을?\s*체결했다", r.item.raw_snippet)
                   and (r.item.url in claimed_urls or
                        (r.item.title.startswith(buyer + ",") and target[1] in r.item.title and "협상" in r.item.title))
                   for c in parts for r in c.items):
            continue
        merged = bind(parts, lead, main.key, {"buyer": [buyer], "target": [target[1]]}, {"stage:ongoing"},
                      detail=f"협상 보도액 약 {money.raw.removesuffix('달러')} 달러 · 인수 조건 논의 중",
                      status="process", control="control_transfer")
        replacements.update({id(c): merged for c in parts})
    return replacements


def group_reported_packages(clusters, evidence):
    replacements = _pending_offers(clusters, evidence)
    candidates = {}
    for item in evidence:
        if "사업양수도계약" not in item.raw_snippet and "영업양수도계약" not in item.raw_snippet:
            continue
        for match in BTA.finditer(item.raw_snippet):
            if result := _division(clusters, evidence, item, match):
                parts, lead, key, package = result
                candidates[key, tuple(package["facts"]), tuple(package["parties"].values())] = result
    for parts, lead, key, package in candidates.values():
        if (sum(key == k[0] for k in candidates) != 1 or any(id(c) in replacements for c in parts)
                or any(c.key == key and c not in parts for c in clusters)):
            continue
        rows = [r for c in parts for r in c.items]
        for row in rows:
            row.item.metadata.update(_coalesced_event_id=key, _corroborated_sale_target=package)
        # The independently confirmed contracts establish the stage of the
        # combined sale. Preserve the original headline article's own label.
        signed = replace(lead, stage="확정 딜/공시", deal_status="signed")
        merged = IssueCluster(key, signed, [signed if r is lead else r for r in rows])
        replacements.update({id(c): merged for c in parts})
    result = {}
    for c in clusters:
        final = replacements.get(id(c), c)
        result[id(final)] = final
    return list(result.values())
