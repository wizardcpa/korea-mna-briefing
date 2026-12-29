"""Publish the location of the acquired business, separately from deal direction."""
from __future__ import annotations

from newsclipper import target_history
from newsclipper.subsidiary_purchase import subsidiary_purchase
from newsclipper.acquisition_inquiry import bank_control_plan
from newsclipper.market_subjects import (
    absorption_location, absorption_pair, directed_sale, domestic_acquisition_subjects,
    domestic_merger_evidence, resource_stake, shipyard_location,
)
from newsclipper.official_sites import renew_site, verified_site_evidence
from newsclipper.sale_packages import sale_package

from collections import defaultdict
from functools import lru_cache
from datetime import date, datetime, timedelta
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from newsclipper.sale_objects import regional_share_trade, subsidiary_sale, whole_operator_bid
from newsclipper.termination_evidence import termination_evidence
from newsclipper.country_codes import ISO_ALPHA2
from newsclipper.company_extractor import (
    executive_background_sale_target, executive_current_deal, korean_name_stem, project_stake_parties,
    ownership_headline_roles, snippet_declared_korean_parties,
)
from newsclipper.geography_evidence import (
    _article_text, _day, _fetch_article, _load_registry, _valid_registry_row, _location_evidence, _PLACES,
    _KOREAN_OPERATING_REGIONS, _MARKET_ACTIVITY,
    load_country_cache, save_country_cache, transaction_asset_location,
    validated_geography_parties, transaction_geography_headline,
)
from newsclipper.official_geography import (
    KST, UNLISTED_BASIS, OfficialCountryLookup, _dart_name, unlisted_subject, verified_official_party,
)
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.sources.title_recovery import _is_public_article_url
from newsclipper.tender_terms import reviewed_offer_parties
from newsclipper.transaction_pairs import verified_target_name
from newsclipper.tender_results import disclosed_result_target
from newsclipper.reported_milestones import reviewed_recap

PROFILES = Path(__file__).resolve().parents[1] / "config" / "target-market-profiles.json"
PUBLISHER_PAGE_LIMIT = 12
PUBLISHER_TARGET_LIMIT = 3
PUBLISHER_SECONDS = 12.0
PLACE = {"태국": "TH", "싱가포르": "SG", "인도": "IN", "필리핀": "PH", "말레이시아": "MY", "캐나다": "CA",
         "한국": "KR", "국내": "KR", "미국": "US", "美": "US", "일본": "JP", "日": "JP",
         "중국": "CN", "中": "CN", "인도네시아": "ID", "인니": "ID", "영국": "GB", "독일": "DE", "프랑스": "FR", "베트남": "VN", "호주": "AU",
         "이스라엘": "IL", "튀르키예": "TR", "터키": "TR", "뉴질랜드": "NZ", "해외": "foreign_unspecified",
         "이탈리아": "IT", "英": "GB"}
LABEL = {"IT": "이탈리아", "TH": "태국", "SG": "싱가포르", "IN": "인도", "PH": "필리핀", "MY": "말레이시아", "CA": "캐나다",
         "KR": "한국", "US": "미국", "JP": "일본", "CN": "중국", "GB": "영국", "DE": "독일",
         "FR": "프랑스", "VN": "베트남", "AU": "호주", "AT": "오스트리아", "NO": "노르웨이", "IL": "이스라엘",
         "JE": "저지", "ID": "인도네시아", "TR": "튀르키예", "NZ": "뉴질랜드"}
Q = r"""['"‘’“”]?"""
PART = r"(?:(?:경영권|지분(?:\s*(?:[\d.]+%|전량))?)(?:을|를)?\s*)?"
PRICE = r"(?:[\d.,]+\s*(?:조|억|만|천|원|달러|엔|유로|파운드|대|에|\s|\d|,|\.)*\s*)?"
ACTION = r"(?:공개매수|인수|매입|재?매각|양도|흡수합병)"
PLACES = "|".join(PLACE)
ASSET = re.compile(rf"[,，]\s*(?P<place>{PLACES})\s+(?:(?:해상|육상)\s+(?=유전|가스전|광구))?"
                   rf"(?P<asset>(?:소재\s+)?(?:셰일가스|유전|가스전|광구|광산|생산시설|공장|물류센터|데이터센터)"
                   rf"(?:\s*생산자산)?)\s*(?:을|를)?\s*{PART}{PRICE}{ACTION}")
# 12/02 "오케스트라PE, 日 동관 제조기업 KMCT 인수", "'日 최대 동관 제조사' KMCT":
# a descriptive phrase ending in a company noun may sit between place and name.
NAMED_TARGET = re.compile(rf"[,，]\s*{Q}(?P<place>{PLACES})\s+(?:(?:현지\s+)?(?:기업|회사|스타트업)\s+|"
                          rf"(?:(?:[가-힣·A-Z]{{1,10}}|\d+위)\s+){{0,3}}?[가-힣]{{0,8}}(?:기업|회사|스타트업|업체|제조사|운영사|플랫폼){Q}\s+)?"
                          rf"{Q}(?P<target>[가-힣A-Za-z0-9&.\-]{{2,36}}?){Q}(?:을|를|[와과](?=\s+인수\s*(?:협상|논의)))?\s+{PART}{PRICE}{ACTION}")
GOLF_LOCATION = re.compile(r"(?:강원도|강원특별자치도|경기도|충청북도|충청남도|전라남도|경상북도|제주도)"
                           r"\s+[가-힣]{2,8}\s+소재\s+골프장\s+([가-힣A-Za-z0-9]+(?:CC|컨트리클럽))"
                           r"(?:을|를)?\s+인수", re.I)
_STORE_SALE = re.compile(
    r"^(?:[^,，…]{2,30}[,，]\s*)?(?P<place>서울|인천|대전|대구|광주|부산|울산|세종)\s+"
    r"(?P<store>[가-힣A-Za-z0-9]{2,25}?)점?(?:을|를)?\s+(?:매각|양도)(?:\s|$|…)"
)


# 11/27: "경남 통영 해상풍력 발전사업" places the project in Korea, whoever
# its exiting partner is; "도쿄가스(9531)는 … 니지오 합동회사를" is a
# Tokyo-listed issuer (Korean codes have six digits) and a Japanese legal form.
_LISTING_CODE = re.compile(r"(?P<name>[가-힣A-Za-z0-9&]{2,20})\s*[(（](?!19\d\d|20\d\d)(?P<code>\d{4})[)）](?=[은는이가의]|\s)")
_JAPAN_MARKER = re.compile(r"합동회사|도쿄증권거래소|도쿄증시|東証|(?:프라임|스탠다드|그로스)\s*시장|간이합병[·ㆍ\s]*약식합병")


def _located_project(title, snippet):
    """A project stake whose project the article places in a Korean region."""
    parties = project_stake_parties(title, snippet)
    if not parties:
        return ""
    project = parties[1]
    place = project.split()[0]
    if re.search(rf"(?<![가-힣])(?:{_KOREAN_OPERATING_REGIONS})\s+{re.escape(place)}\s*(?:{re.escape(project.split()[-1])})?",
                 f"{title} {snippet}"):
        return project
    return ""


def _japan_listed_subject(title, snippet):
    """The headline lead, when the article gives it a four-digit code and a Japanese marker."""
    lead = re.match(r"^\s*(?:\[[^\]]*\]\s*)*([가-힣A-Za-z0-9&]{2,20})\s*[,，]", title)
    if not lead or not _JAPAN_MARKER.search(f"{title} {snippet}"):
        return ""
    return lead[1] if any(match["name"] == lead[1] for match in _LISTING_CODE.finditer(snippet)) else ""


def _object(name, title):
    # A parent's name in "A의 일본 자회사 B 인수" is not the object.
    return re.search(r"(?<![가-힣A-Za-z0-9])" + re.escape(name) + Q
                     + rf"(?:을|를|의)?\s+(?:['‘][^'’]{{1,20}}['’]\s+(?=인수전))?{PART}{PRICE}{ACTION}", title, re.I)


def _profile_names(record):
    return [record["name"], *record.get("aliases", [])]


def _profiles(day):
    return [r for r in [*_load_registry(), *_load_registry(PROFILES)]
            if r.get("relationship") in {"exact_legal_entity", "brand_operator"}
            and not r.get("transaction_scope") and _valid_registry_row(r, day)]


_PARTY = r"[A-Za-z가-힣0-9][A-Za-z가-힣0-9&.-]{1,45}"
_ACTOR = re.compile(rf"^(?:\[[^\]]+\]\s*)*{Q}(?P<actor>{_PARTY}){Q}\s*[,，]\s*")
_CONTROL_SALE = re.compile(_ACTOR.pattern + r"경영권\s*매각\s*(?:추진|절차|검토|착수)")
_ACQUIRED = re.compile(rf"(?<![A-Za-z가-힣0-9]){Q}(?P<target>{_PARTY}?){Q}(?:을|를)?\s+{PART}"
                       rf"{PRICE}(?P<action>공개매수|인수|매입|매각|양도)(?=$|[\s,…⋯]|에|를|합의|계약|검토|추진|가격\s*\d)")
_UNBOUND = {"자회사", "현지법인", "사업부", "계열사", "저축은행", "업체", "스타트업", "경영권", "공장",
            "지분", "기업", "회사", "사업", "대상회사", "공개매수", "주식", "기업가치", "최대주주"}
_INCIDENTAL = re.compile(r"당시|지난해|재작년|과거|한때|인수\s*(?:때|이후|효과|자문|금융|지원)|매각\s*자문")
_JOINT = re.compile(rf"^(?:\[[^\]]+\]\s*)*({_PARTY})\s*[,·ㆍ]\s*({_PARTY}?)(?:과|와)?\s+(?:흡수)?합병(?:\s|$)")
_OPEN_SALE = re.compile(rf"^(?:\[[^\]]+\]\s*)*{Q}({_PARTY}?){Q}(?:의)?\s+(?:경영권\s*|지분\s*)?매각\s*(?:추진|절차|검토|장기화|착수)")


# The country must qualify the stake being sold in the actor's own clause.
_LOCATED_STAKE = re.compile(_ACTOR.pattern + rf"(?P<place>{PLACES})\s+"
                            r"(?P<target>(?:[가-힣A-Za-z]{2,12}\s+)?(?:합작법인|법인|여전사|공장))"
                            rf"\s+(?:지분\s*(?:[\d.]+%\s*)?)?{PRICE}매각")


_COURT_SALE = re.compile(
    r"(?:서울|수원|부산|대전|대구|광주)회생법원(?:은|이)\s+(?:최근\s+)?"
    r"(?P<target>[가-힣A-Za-z0-9&]{2,30})의\s+M&A를\s+통한\s+회생"
)
# A domestic brokerage can also operate foreign subsidiaries. Match the
# domestic qualifier to the brokerage being acquired, never to those assets.
_BROKER_BID = re.compile(
    _ACTOR.pattern + r"(?P<target>[가-힣A-Za-z0-9&]{1,24}증권)(?:을|를)?\s+(?:품는다|인수)(?=$|[\s,…⋯])"
)


def _domestic_brokerage_target(item):
    match = _BROKER_BID.match(item.title)
    if match and re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(match['actor'])}(?:이|가|은|는)\s+국내\s+"
        rf"(?:\d{{1,3}}위권?\s+)?증권사인\s+{re.escape(match['target'])}(?:을|를)\s+"
        rf"{PRICE}인수", item.raw_snippet,
    ):
        return match["target"]
    return ""


_KOREAN_ISSUER_ALIAS = re.compile(
    r"(?<![가-힣])국내\s+(?:중견\s+|중소\s+|대형\s+)?"
    r"(?P<industry>(?:[가-힣A-Za-z·]{1,10}\s+){0,3})(?:전문기업|제조사|기업|업체)\s+"
    r"(?P<issuer>[가-힣]{2,30})\s*[(（]이하\s+['‘]?(?P<alias>[A-Za-z][A-Za-z0-9&.-]{1,20})['’]?[)）]"
    r"(?:가|이|은|는)\s+(?:경영권\s*)?매각"
)
_GOLF_COURSE = re.compile(
    rf"(?<![가-힣A-Za-z0-9])(?:{_KOREAN_OPERATING_REGIONS})\s+[가-힣]{{2,8}}\s+"
    r"\d{1,3}홀\s*(?:규모\s*)?(?:회원제\s*)?골프장(?:의)?\s+매각", re.I,
)


def _court_sale_target(item):
    """The same company must be the debtor and the business offered for sale."""
    targets = {m["target"] for m in _COURT_SALE.finditer(item.raw_snippet)}
    if len(targets) != 1:
        return ""
    company = targets.pop()
    if re.search(rf"(?:^|[…⋯]){re.escape(company)}[,，]\s*[^,，…⋯]{{0,20}}매각\s*(?:추진|절차|검토)", item.title) and re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(company)}(?:가|이)\s+(?:인수합병(?:\(M&A\))?|M&A)\s*시장에\s*매물로", item.raw_snippet,
    ):
        return company
    return ""


def _regional_industrial_target(item):
    """A group-qualified issuer operates a plant at the place in its own name."""
    if "공장" not in item.raw_snippet or "지분" not in item.title:
        return ""
    trade = _article_trade(item)
    if not trade or trade[0] != "seller":
        return ""
    _, group, target = trade
    place = re.match(rf"({_KOREAN_OPERATING_REGIONS})[가-힣]{{2,20}}$", target)
    if not place or len(group) > 4:
        return ""
    full_name = group + target
    if re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(full_name)}(?:은|는)\s+[^.!?…|]{{0,36}}생산설비[^.!?…|]{{0,15}}"
        rf"{place[1]}에\s+(?:넓은\s+)?공장\s*부지를\s*보유", item.raw_snippet,
    ):
        return full_name
    return ""


# A quoted industry description can precede a seller's own name. Require
# the lead to confirm that it is this company whose control is for sale.
_DESCRIBED_SALE = re.compile(
    r"^(?:['‘“\"][가-힣A-Za-z0-9· -]{1,28}(?:사|기업|업체)['’”\"] +)?"
    r"(?P<target>[가-힣A-Za-z0-9&]{2,30})[,，] *경영권 *매각 *추진$"
)
_CONTROL_SALE_LEAD = re.compile(
    r"^(?:[가-힣A-Za-z0-9· -]{1,38}(?:제조사|업체|기업|회사) +)?"
    r"(?P<target>[가-힣A-Za-z0-9&]{2,30})(?:이|가|은|는) +경영권 +매각을 +추진한다[.。]"
)


def _confirmed_control_sale(item):
    title = _DESCRIBED_SALE.fullmatch(item.title)
    if not title or title["target"] in _UNBOUND:
        return None
    lead = _CONTROL_SALE_LEAD.match(item.raw_snippet)
    if not lead or lead["target"] != title["target"]:
        return None
    subject = item.title + " " + lead[0]
    if _FOREIGN_PLACE.search(subject) or re.search(r"자회사|계열사|지사|법인|해외|외국|현지|과거|소문|관측|매각설", subject):
        return None
    return lead


# A company-led outcome names the subject; after a comma the company
# could be the seller, so require an explicit sale of its own control.
_SALE_OUTCOME = re.compile(
    rf"^(?:\[[^\]]+\]\s*)*{Q}(?P<target>{_PARTY}){Q}"
    r"(?:\s+(?:경영권\s*)?|[,，]\s*경영권\s*)"
    r"(?:매각\s*(?:(?:또(?:다시)?|결국|전격|계획|절차)\s*)?(?:무산|불발|결렬|철회|재개|재추진)"
    r"|재매각\s*(?:추진|개시|착수))\s*$"
)
_SALE_ASSET = (r"(?:지분|주식|자사주|보유주|보통주|우선주|채권|회사채|사업부(?:문)?|영업권|"
               r"계열사|자회사|법인|공장|사옥|부동산|빌딩|부지|자산|점포|지점|매장|골프장|병원선)")


def _article_trade(item):
    """A direct actor/object pair, not a list of companies mentioned in a story."""
    if item.origin != "dart" and (plan := bank_control_plan(item.title, item.raw_snippet)):
        return "buyer", plan["actor"], plan["target"]
    if ("합병" in item.title) and (merger := absorption_pair(item)):
        return "absorption", *merger
    if item.origin == "dart":
        if (urlsplit(item.url).hostname != "dart.fss.or.kr" or item.metadata.get("dart_detail_status") != "ok"
                or not re.search("타법인주식|출자증권", item.title)):
            return None
        roles = item.metadata.get("transaction_party_roles") or {}
        targets = roles.get("target") if isinstance(roles, dict) else None
        kind = {"acquisition": "buyer", "sale": "seller"}.get(item.metadata.get("transaction_type"))
        if kind and isinstance(targets, list) and len(targets) == 1 and isinstance(targets[0], str):
            return kind, item.title.partition(" - ")[0], targets[0]
        return None
    # A quoted refutation names the business for sale, not the speaker.
    rebuttal = re.match(rf'^{_PARTY}\s+["“]({_PARTY})\s+매각\s+불발(?:설)?\s*(?:아냐|아니다|사실무근|반박)', item.title)
    if rebuttal and rebuttal[1] not in _UNBOUND and not re.search(_SALE_ASSET + r"$", rebuttal[1]):
        return "open_sale", "", rebuttal[1]
    if stake := resource_stake(item.title, PLACE):
        role = "seller" if stake["action"] in {"매각", "양도"} else "buyer"
        return role, stake["actor"], stake["place"] + " " + stake["asset"]
    if regional := regional_share_trade(item.title):
        return regional[0], regional[1], regional[3]
    if sale := directed_sale(item):
        seller, brand, operator = sale
        return "seller", seller, operator or brand
    if offer := reviewed_offer_parties(item):
        return "buyer", *offer
    if sale := subsidiary_sale(item.title):
        from newsclipper.issues import canonical_company_name
        actor, place = sale
        return "seller", canonical_company_name(actor) or actor, place + "법인"
    if lead := _confirmed_control_sale(item):
        return "open_sale", "", lead["target"]
    if "회생법원" in item.raw_snippet and (target := _court_sale_target(item)):
        return "open_sale", "", target
    if (operator := whole_operator_bid(item.title, item.raw_snippet)) and (buyer := _ACTOR.match(item.title)):
        return "buyer", buyer["actor"], operator
    if stake := _LOCATED_STAKE.match(item.title):
        return "seller", stake["actor"], stake["target"]
    if subject := executive_background_sale_target(item.title):
        return "open_sale", "", subject
    roles = ownership_headline_roles(item.title)
    if targets := roles.get("target"):
        return "ownership_change", "", targets[0]
    if project_stake := project_stake_parties(item.title, item.raw_snippet):
        buyer, target, _seller = project_stake
        return "buyer", buyer, target
    title = executive_current_deal(item.title) or transaction_geography_headline(item.title)
    head = re.split(r"[…⋯]|\.{3}|\s\|\s", title, maxsplit=1)[0]
    actor = _ACTOR.match(head)
    if _INCIDENTAL.search(head):
        return None
    if outcome := _SALE_OUTCOME.fullmatch(head):
        from newsclipper.company_extractor import is_plausible_transaction_entity
        target = outcome["target"]
        if (target in _UNBOUND or re.search(_SALE_ASSET + r"$", target)
                or not is_plausible_transaction_entity(target)
                or re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(target)}"
                             rf"(?:점|[의이가은는]?\s+(?:[가-힣A-Za-z0-9.%]{{1,12}}\s*)?{_SALE_ASSET})"
                             r"[^.!?…|]{0,24}매각", item.raw_snippet)):
            return None
        return "open_sale", "", target
    if not actor:
        sale = _OPEN_SALE.match(head)
        if sale and sale[1] not in _UNBOUND:
            return "open_sale", "", sale[1]
        return None
    # Anchor the actor and require the acquired object in the same clause.
    # A branch/facility sale has its own target. A place next to the parent
    # never establishes the location of its subsidiary or real estate.
    tail = head[actor.end():]
    if _CONTROL_SALE.match(head) and actor["actor"] not in _UNBOUND:
        return "open_sale", "", actor["actor"]
    # An exchange listing does not locate the subsidiary. Bind an explicitly
    # named tender target to the same buyer's filing, keeping the raw spelling.
    tender = re.fullmatch(rf"(?:\S+\s+상장\s+)?자회사\s+({_PARTY})\s+공개매수(?:\s+조건\s+완화)?", tail)
    if tender and verified_target_name(actor["actor"], tender[1]):
        return "buyer", actor["actor"], tender[1]
    if re.search(r"[,，;]|자회사|계열사|법인\s+지분|(?:공장|사업부|부동산|생산자산|영업권)\s*(?:을|를)?\s*(?:매각|인수)", tail):
        return None
    match = _ACQUIRED.search(tail)
    if not match:
        return None
    target = match["target"].rstrip("'’")
    if (target in _UNBOUND or target == actor["actor"] or not re.search(r"[가-힣A-Za-z]", target)
            or (_SALE_OUTCOME.fullmatch(tail) and re.search(_SALE_ASSET + r"$", target))
            or re.search(r"\d(?:억|조|원|만)|\d%", target)):
        return None
    # More than one named object is not one legal target.
    before_target = tail[:match.start()]
    if re.search(r"[·ㆍ&]$|(?:와|과)\s*$", before_target):
        return None
    role = "seller" if match["action"] in {"매각", "양도"} else "buyer"
    # In litigation titles the speaker is often the former target and
    # "B 매각 무산 소송" refers to selling to B, not selling B.
    if role == "seller" and re.search(r"매각\s*무산\s*소송", tail):
        return None
    # A missing space after a product category can create a second, fictitious
    # target. Require the same buyer and the bare issuer in the lead's SPA.
    if role == "buyer" and before_target.strip() and target.startswith("브랜드"):
        issuer = target.removeprefix("브랜드")
        if (len(issuer) >= 2 and issuer not in _UNBOUND and issuer != actor["actor"]
                and re.match(rf"^{re.escape(actor['actor'])}(?:은|는|이|가)\s+{re.escape(issuer)}(?:의)?\s+"
                             r"지분\s*100\s*%[를을]?\s+인수하는\s+주식매매계약(?:\(SPA\))?을\s*체결했",
                             item.raw_snippet)):
            target = issuer
    return role, actor["actor"], target


def _trade_key(trade):
    role, actor, target = (v.casefold().strip() for v in trade)
    if role == "buyer":
        target = verified_target_name(actor, target) or target
    return role, actor, target


def bind_named_cross_border_parties(items):
    """Give a named business in a priced foreign headline an identity before grouping.

    Repair only a missing quoted issuer followed by an explicit deal amount.
    Rebinding an already identified target changes ownership-transfer history
    and breaks the common target used to reconcile tender and syndicate terms.
    """
    from newsclipper.issues import canonical_company_name, explicit_transaction_company_keys

    pending = []
    for member in items:
        item = member.item
        if (item.origin == "dart" or member.event_type not in {"mna", "minority_equity"}
                or item.metadata.get("transaction_party_roles")):
            continue
        head = re.split(r"[…⋯]|\.{3}", item.title, maxsplit=1)[0]
        match = NAMED_TARGET.search(head)
        if (not match or PLACE[match["place"]] == "KR" or match["target"] in _UNBOUND
                or head[match.start("target") - 1] not in "'‘“\""
                or not re.match(r"""['’”"](?:을|를)?\s+""" + PART + r"[0-9][\d.,]*\s*(?:조|억|만|천|원|달러|엔|유로|파운드)",
                                head[match.end("target"):match.end()])
                or re.match(r"\s*(?:참여|합류)에", head[match.end():])
                or canonical_company_name(match["target"]) in explicit_transaction_company_keys(member)
                or _MARKET_ACTIVITY.search(head, match.end("place"), match.start("target"))
                or not re.search(rf"(?<!\w){re.escape(match['target'])}(?=$|\W|[은는이가의을를])", item.raw_snippet)):
            continue
        trade = _article_trade(item)
        if not trade or trade[0] not in {"buyer", "seller"} or trade[2] != match["target"]:
            continue
        # Existing direct reports can already anchor this exact role pair.
        # Inspect the original rows only, before applying any repairs.
        target = canonical_company_name(trade[2])
        if any(other is not member and trade[1] in other.item.title and trade[2] in other.item.title
               and _article_trade(other.item) == trade
               and target in explicit_transaction_company_keys(other) for other in items):
            continue
        pending.append((item, trade))
    for item, trade in pending:
        item.metadata["transaction_party_roles"] = {trade[0]: [trade[1]], "target": [trade[2]]}
        item.metadata["transaction_parties"] = list(trade[1:])


def _announced_buyer_matches(record, trade, published_at):
    """A short buyer alias applies only to the pair named in its dated issuer release."""
    for scope in record.get("announced_buyer_aliases", ()):
        if not isinstance(scope, dict) or (scope.get("buyer"), scope.get("target")) != trade[1:]:
            continue
        day = _day(scope.get("announced_on"))
        url = scope.get("source_url")
        if (day and day <= published_at.astimezone(KST).date() and isinstance(url, str) and _is_public_article_url(url)
                and urlsplit(url).hostname in record["official_domains"]):
            return True
    return False


def minority_transfer_reports(items):
    """Match 'S sold its entire holding' to the buyer B's minority purchase.

    The stake belongs to issuer T (a ticker and alias in the article), not
    to S or B. Require the same full legal name, seller and a single buyer.
    """
    from newsclipper.entity_identity import acronym_to_hangul

    anchors = defaultdict(list)
    reports = []
    for row in items:
        item = row.item
        if (item.origin == "dart" or not item.published_at or not item.published_at.tzinfo
                or row.event_type not in {"minority_equity", "mna"}
                or re.search(r"경영권|지배권|최대주주\s*변경|철회|무산|부인|검토|추진|전망", item.title)):
            continue
        sale = re.match(rf"^(?:{PLACES})?\s*({_PARTY})[,，]\s*({_PARTY})\s+지분\s*전량\s*매각", item.title)
        if sale:
            reports.append((row, sale[1], sale[2]))
        purchase = re.search(rf"지분\s*(\d{{1,2}}(?:\.\d+)?)\s*%\s+({_PARTY})\s+인수$", item.title)
        if not purchase or not 0 < float(purchase[1]) < 50:
            continue
        subject = re.search(rf"(?<!\w)({_PARTY})[이가]\s+보유하던\s+({_PARTY})\(\d{{6}},\s*이하\s+({_PARTY})\)\s*지분", item.raw_snippet)
        if not subject or not all(name in item.title for name in (subject[1], subject[3])):
            continue
        seller, issuer, alias = subject.groups()
        if len({seller, issuer, purchase[2]}) < 3:
            continue
        names = {issuer}
        # Only expand the explicitly declared acronym and preserve the full suffix.
        if re.fullmatch(r"[A-Z]{2,6}", alias) and issuer.startswith(prefix := acronym_to_hangul(alias)):
            names.add(alias + issuer[len(prefix):])
        anchors[seller, issuer].append((row, purchase[2], purchase[1], names))
    for (seller, issuer), observations in anchors.items():
        if len(observations) != 1:
            continue
        buyer_row, buyer, pct, names = observations[0]
        matches = [r for r, holder, target in reports if holder == seller and target in names
                   and abs(r.item.published_at - buyer_row.item.published_at) <= timedelta(hours=72)]
        if matches:
            yield [buyer_row, *matches], buyer, issuer, seller, pct


def _listed_filing_actor(item, trade):
    """A KRX listing ties this disclosed buyer/seller to Korea, not the target.

    _article_trade has already required a parsed DART equity filing with one
    named target. Do not infer incorporation or transfer a parent's listing
    to the affiliate making the transaction.
    """
    role, issuer, target = trade
    meta = item.metadata
    receipt, stock = meta.get("receipt_no"), meta.get("stock_code")
    action = r"(?:취득|양수)결정" if role == "buyer" else r"(?:처분|양도)결정"
    if (not re.fullmatch(r"[0-9]{14}", str(receipt))
            or item.url != f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}"
            or not isinstance(stock, str) or not re.fullmatch(r"[0-7][0-9]{3}[0-9A-Z][0-9]", stock)
            or stock == "000000"
            or not re.search(action, item.title)
            or not issuer or not target or _dart_name(issuer) == _dart_name(target)):
        return False
    named = meta["transaction_party_roles"].get(role)
    if isinstance(named, str):
        named = [named]
    if (not isinstance(named, list) or len(named) != 1 or not isinstance(named[0], str)
            or _dart_name(named[0]) != _dart_name(issuer)):
        return False
    return all(meta.get(field) in (None, "", "KR") for field in ("issuer_country", role + "_country"))


def _participant_countries(cluster, profiles):
    countries = defaultdict(set)
    listed_actors = set()
    names = {"buyer": set(), "seller": set()}
    multi = False
    targets = set()
    for member in cluster.items:
        item = member.item
        trade = _article_trade(item)
        if trade and trade[0] in names:
            names[trade[0]].add(trade[1].casefold())
            targets.add(trade[2].casefold())
            if item.origin == "dart" and _listed_filing_actor(item, trade):
                listed_actors.add((trade[0], _dart_name(trade[1])))
            if trade[0] == "buyer" and item.published_at:
                for record in profiles:
                    if _announced_buyer_matches(record, trade, item.published_at):
                        countries[("buyer", trade[1].casefold())].add(record["country"])
        meta = item.metadata
        roles = meta.get("transaction_party_roles") or {}
        for role in names:
            values = roles.get(role, []) if isinstance(roles, dict) else None
            if isinstance(values, str):
                values = [values]
            if not isinstance(values, (list, tuple)) or any(not isinstance(v, str) for v in values):
                multi = True
                continue
            role_names = {v.strip().casefold() for v in values if v.strip()}
            names[role].update(role_names)
            country = meta.get(role + "_country")
            if (trade and trade[0] == role and isinstance(country, str) and country in ISO_ALPHA2
                    and (not role_names or role_names == {trade[1].casefold()})):
                countries[(role, trade[1].casefold())].add(country)
        for row in validated_geography_parties(item):
            if row["role"] == "target":
                targets.add(row["name"].casefold())
            if row["role"] in names:
                name = row["name"].casefold()
                names[row["role"]].add(name)
                countries[(row["role"], name)].add(row["country"])
        multi |= bool(re.search(r"컨소시엄|공동\s*인수|[·ㆍ&][^,]{1,40}[,，]", item.title))
    parties = {(role, name) for role in names for name in names[role]}
    for party in parties:
        for record in profiles:
            if party[1] in {v.casefold() for v in _profile_names(record)}:
                countries[party].add(record["country"])
    linked = any(values == {"KR"} for values in countries.values())
    # A foreign legal address takes precedence over the exchange venue.
    if listed_actors:
        foreign_actors = {(role, _dart_name(name)) for (role, name), codes in countries.items() if codes - {"KR"}}
        linked |= bool(listed_actors - foreign_actors)
    foreign = (bool(names["buyer"]) and len(targets) == 1 and not multi and not linked
               and all(len(countries[party]) == 1 and "KR" not in countries[party] for party in parties))
    return linked, foreign


def _market_result(observations, korean_participant, overseas_parties=False):
    codes = {row["country"] for row in observations}
    countries = codes - {"foreign_unspecified"}
    conflicting = len(countries) > 1 or ("KR" in codes and len(codes) > 1)
    market = ("unknown" if conflicting or not codes else "domestic" if codes == {"KR"} else "overseas")
    country = next(iter(countries)) if len(countries) == 1 and not conflicting else ""
    return {"country": country, "market": market, "korea_link": korean_participant, "evidence": observations,
            "foreign_only": bool(market == "overseas" and country and overseas_parties and not korean_participant),
            "reason": "conflicting_target_countries" if conflicting else "target_located" if codes else "target_not_located"}


def _domestic_issuer_evidence(cluster):
    """Bind a Korean ticker and domestic company description to the issuer itself."""
    rows = [r.item for r in cluster.items if r.item.metadata.get("_reviewed_proposal")]
    if not rows or len(rows) != len(cluster.items):
        return
    proposal = rows[0].metadata["_reviewed_proposal"]
    if "status:unconfirmed" not in proposal["facts"] or len(proposal["parties"]) != 1:
        return
    name, = proposal["parties"]
    subject = rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}"
    ticker = re.compile(subject + r"\s*\(\d{6}\)")
    domestic = re.compile(
        r"국내\s*(?:대표|최대|1위)?\s*[가-힣A-Za-z]{2,15}\s*(?:1위\s*)?(?:제조)?(?:업체|기업)\s+"
        + subject + r"(?=\s|\(|[이가는은의]|$)"
    )
    listed = [r for r in rows if ticker.search(r.raw_snippet)]
    described = [r for r in rows if domestic.search(r.raw_snippet)]
    if listed and described:
        for source in (listed[0], described[0]):
            yield name, source.url


def assess_target_market(cluster, profiles):
    observations = []
    korean_participant = False

    def add(country, target, method, url):
        row = {"country": country, "target": target, "basis": method, "source_url": url}
        if row not in observations:
            observations.append(row)

    for target, url in _domestic_issuer_evidence(cluster):
        add("KR", target, "domestic_issuer_and_ticker", url)
    if (sale := sale_package(cluster.items)) and sale.get("country_source"):
        add("KR", sale["parties"]["target"], sale["kind"] + "_domestic_scope", sale["country_source"])
    if (termination := termination_evidence(cluster)) and (filing := termination.get("filing")):
        for source_url in filing["country_source_urls"]:
            add(filing["country"], " / ".join(termination["parties"]), "verified_termination_parties", source_url)
        return _market_result(observations, filing["country"] == "KR", overseas_parties=filing["country"] != "KR")
    items = [r for r in cluster.items if r.story_role in {"transaction", "status_update", "filing", "regulatory"}] or cluster.items
    # One article's "시몬느자산운용은 … 국내 사모펀드 운용사다" locates the
    # target every report of the same deal names.
    declared_names = set().union(*(snippet_declared_korean_parties(r.item.raw_snippet)
                                   for r in cluster.items if r.item.origin != "dart"))
    for classified in items:
        item = classified.item
        title = executive_current_deal(item.title) or transaction_geography_headline(item.title)
        if subject := executive_background_sale_target(item.title):
            title = subject + " 매각"
        # A consequence, comparison or second headline is not the object.
        head = re.split(r"[…⋯]|\.{3}", title, maxsplit=1)[0]
        meta = item.metadata
        # An intentionally long lookback can include an old sale. Its verified
        # evidence still locates the asset and the participating legal entity.
        if review := reviewed_recap(item):
            add(review["country"], review["target"], "reviewed_public_completion", review["source_url"])
            korean_participant |= bool(review.get("korean_participant") and review.get("participant_source_url"))
        if item.origin != "dart" and (shipyard := shipyard_location(item)):
            add("US", shipyard[0], "located_asset", item.url)
            korean_participant |= shipyard[1]
            continue
        if item.origin != "dart" and (resource := resource_stake(head, PLACE)):
            add(PLACE[resource["place"]], resource["place"] + " " + resource["asset"], "located_asset", item.url)
            continue
        if item.origin != "dart" and (regional := regional_share_trade(item.title)):
            add(PLACE[regional[2]], regional[3], "located_subsidiary", item.url)
            continue
        if item.origin != "dart" and (sale := directed_sale(item)) and sale[2]:
            for record in profiles:
                if record["relationship"] == "exact_legal_entity" and sale[2] in _profile_names(record):
                    add(record["country"], sale[2], "target_profile", record["source_url"])
            continue
        if item.origin != "dart" and (plan := bank_control_plan(title, item.raw_snippet)) and plan["place"] in PLACE:
            add(PLACE[plan["place"]], plan["target"], "located_target", item.url)
            continue
        if item.origin != "dart" and (broker := _domestic_brokerage_target(item)):
            add("KR", broker, "article_declared_domestic", item.url)
        if item.origin != "dart" and (plant := _regional_industrial_target(item)):
            add("KR", plant, "located_industrial_operation", item.url)
        if item.origin != "dart" and _GOLF_COURSE.search(item.raw_snippet):
            courses = set(re.findall(r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9]{2,25}(?:CC|컨트리클럽))(?=\s|[,，…⋯]|$)", title, re.I))
            if len(courses) == 1 and "매각" in title and not foreign_target_signal(cluster):
                add("KR", courses.pop(), "located_golf_course", item.url)
        asset = transaction_asset_location(item)
        asset_match = ASSET.search(head)
        named_golf = GOLF_LOCATION.search(item.raw_snippet)
        store = _STORE_SALE.match(head)
        located_store = store and re.search(
            rf"(?<![가-힣A-Za-z0-9]){re.escape(store['store'])}점(?:[은는이가을를의]|\s|$)",
            item.raw_snippet,
        )
        located_project = _located_project(item.title, item.raw_snippet) if item.origin != "dart" else ""
        japan_listed = _japan_listed_subject(item.title, item.raw_snippet) if item.origin != "dart" else ""
        if item.origin != "dart" and (sale := subsidiary_sale(item.title)):
            add(PLACE[sale[1]], sale[1] + "법인", "located_subsidiary", item.url)
            if isinstance(meta.get("target_country"), str) and meta["target_country"] in ISO_ALPHA2:
                add(meta["target_country"], sale[1] + "법인", "structured_target_country", item.url)
            korean_participant |= meta.get("seller_country") == "KR"
            continue
        located_stake = _LOCATED_STAKE.match(head)
        if located_stake:
            add(PLACE[located_stake["place"]], located_stake["target"], "located_stake", item.url)
        if japan_listed:
            add("JP", japan_listed, "listing_code", item.url)
        if located_project:
            add("KR", located_project, "located_asset", item.url)
        elif located_store:
            add("KR", store["place"] + " " + store["store"] + "점", "located_asset", item.url)
        elif asset:
            add(asset["country"], asset["asset"], "located_asset", item.url)
        elif asset_match:
            add(PLACE[asset_match["place"]], asset_match["asset"], "located_asset", item.url)
        elif named_golf and _object(named_golf[1], head):
            add("KR", named_golf[1], "located_asset", item.url)
        parties = validated_geography_parties(item)
        # A country directly qualifying the object ("삼성베트남법인") names
        # the target's location even when the parent's brand is Korean.
        located_subsidiary = False
        if "법인" in head:
            for country, places in _PLACES.items():
                location = re.search(
                    rf"(?P<target>[가-힣A-Za-z0-9&.-]*(?:{places})\s*(?:현지\s*)?법인)"
                    rf"{Q}(?:을|를|의)?\s+{PART}{PRICE}{ACTION}", head,
                )
                if location:
                    add(country, location["target"], "located_target", item.url)
                    located_subsidiary = True
        korean_participant |= any(p["role"] in {"seller", "buyer"} and p["country"] == "KR" for p in parties)
        declared = _declared_korean_trade(item, declared_names)
        if declared.get("target") and not located_subsidiary:
            add("KR", declared["target"], "article_declared_domestic", item.url)
        korean_participant |= bool(declared.get("actor"))
        korean_participant |= any(str(meta.get(field) or "").strip().upper() == "KR"
                                  for field in ("buyer_country", "seller_country"))
        # A located project still records its verified issuer below.
        if located_store or asset or asset_match or (named_golf and _object(named_golf[1], head)):
            continue
        # When the headline names a brand but the bid is for all shares of
        # its operator, only evidence about the latter locates the target.
        operator = whole_operator_bid(item.title, item.raw_snippet) if item.origin != "dart" else ""
        for party in parties:
            if party["role"] == "target" and (not operator or operator in {party["name"], party["canonical_name"]}):
                add(party["country"], party["canonical_name"], "verified_target", party["source_url"])
        # The authority's nationality says nothing about the firms. A
        # combination needs *both* legal names and matching jurisdictions.
        if classified.story_role == "regulatory" and "공정위" in item.title and (pair := re.search(
                rf"(?<![\w·ㆍ])({_PARTY})[·ㆍ]({_PARTY})\s+기업\s*결합(?=[,，\s]|$)", item.title)):
            records = [p for p in profiles if p["relationship"] == "exact_legal_entity" and p["name"] in pair.groups()]
            if (len({p["name"] for p in records}) == len({p["canonical_name"] for p in records}) == 2
                    and {p["country"] for p in records} == {"KR"}):
                for profile in records:
                    add("KR", profile["canonical_name"], "merger_parties", profile["source_url"])
                korean_participant = True
        joint = [p for p in parties if p["role"] == "merger_party"]
        if len({p["canonical_name"] for p in joint}) == 2 and len({p["country"] for p in joint}) == 1:
            add(joint[0]["country"], " / ".join(sorted({p["canonical_name"] for p in joint})), "merger_parties", item.url)
        target_country = str(meta.get("target_country") or "").strip().upper()
        if target_country in ISO_ALPHA2:
            add(target_country, "", "structured_target_country", item.url)
        if operator:
            for record in profiles:
                if record["relationship"] == "exact_legal_entity" and operator in _profile_names(record):
                    add(record["country"], record["canonical_name"], "target_profile", record["source_url"])
            continue
        if project_stake_parties(item.title, item.raw_snippet):
            # In "project X, sponsor Y's stake", Y's domicile cannot locate X.
            continue
        match = NAMED_TARGET.search(head)
        if match and not _MARKET_ACTIVITY.search(head, match.end("place"), match.start("target")):
            if not re.search(r"(?:에서|으로|이|가|은|는|측)$", match["target"]) and match["target"] not in {
                "기업", "회사", "정부", "사업", "진출", "매출", "시장", "수출", "업계", "업체", "투자자", "컨소시엄",
            }:
                add(PLACE[match["place"]], match["target"], "located_target", item.url)
        if cluster.key.startswith("event:leg:conversion|") and meta.get("_transaction_leg") == cluster.key:
            roles = meta.get("transaction_party_roles") or {}
            for target in roles.get("target", []):
                bound = re.search(rf"(?<![가-힣A-Za-z])({PLACES})\s+{re.escape(target)}\s+(?:전환사채|CB|지분)", head, re.I)
                if bound:
                    add(PLACE[bound[1]], target, "located_conversion_issuer", item.url)
            investors = {v.casefold() for v in roles.get("investor", [])}
            korean_participant |= any(record["country"] == "KR" and any(
                name.casefold() in investors for name in _profile_names(record)) for record in profiles)
        if tender_target := disclosed_result_target(item):
            for record in profiles:
                if tender_target in _profile_names(record):
                    add(record["country"], record["canonical_name"], "tender_result_target_profile", record["source_url"])
            continue
        explicit_targets = ownership_headline_roles(item.title).get("target", [])
        if owner := _CONTROL_SALE.match(head):
            explicit_targets.append(owner["actor"])
        offer = reviewed_offer_parties(item)
        if offer:
            explicit_targets = [offer[1]]
        for record in profiles:
            if any(name in explicit_targets or (not offer and _object(name, head))
                   for name in _profile_names(record) if name.casefold() in head.casefold()):
                add(record["country"], record["canonical_name"], "target_profile", record["source_url"])
    return _market_result(observations, korean_participant)


def _declared_korean_trade(item, cluster_declared: set[str] | None = None) -> dict[str, str]:
    """Locate a trade's parties from the article's own description of them.

    12/02: "국내 사모펀드(PEF) 운용사 나우IB캐피탈이 … 어니스트에프앤티를
    인수", "시몬느자산운용은 … 국내 사모펀드(PEF) 운용사다", "울산항 탱크터미널
    운영사 센트럴터미널코리아". A company registered as "…코리아" and a
    business a DART registrant transfers (영업양수도) are Korean as well.
    """
    if item.origin == "dart":
        if re.search(r"영업\s*(?:양수|양도)", item.title) and item.metadata.get("dart_detail_status") == "ok":
            return {"target": item.title.partition(" - ")[0].strip()}
        if re.search(r"공개매수(?:신고서|설명서)", item.title):
            # 12/03 "메타바이오메드 - 공개매수신고서": a tender filed under the
            # name of a Korean-listed target.
            return {"target": item.title.partition(" - ")[0].strip()}
        return {}
    trade = _article_trade(item)
    if not trade:
        return {}
    _role, actor, target = trade
    declared = snippet_declared_korean_parties(item.raw_snippet) | set(cluster_declared or ())
    for legal_form in re.finditer(r"(?:농업회사법인|영농조합법인|사회적협동조합)\s*(?:\(주\)|㈜)?\s*([가-힣A-Za-z0-9&]{2,30})",
                                  item.raw_snippet):
        declared.add(re.sub(r"(?:을|를|이|가|은|는|의|와|과)$", "", legal_form[1]))

    def matches(name: str) -> bool:
        key = re.sub(r"\s+", "", name or "").casefold()
        return bool(key) and any(
            len(stem) >= 2 and stem in key
            for value in declared for stem in {re.sub(r"\s+", "", value).casefold(),
                                               re.sub(r"\s+", "", korean_name_stem(value)).casefold()})

    result = {}
    if matches(actor):
        result["actor"] = actor
    for match in _KOREAN_ISSUER_ALIAS.finditer(item.raw_snippet):
        if match["alias"].casefold() == target.casefold() and not _MARKET_ACTIVITY.search(match["industry"]):
            result["target"] = target
    if _role == "open_sale" and (brand := re.search(
        rf"(?<!\w)국내\s+([가-힣]{{2,10}})\s+브랜드\s+{re.escape(target)}(?:의)?\s+경영권\s+매각",
        item.raw_snippet,
    )) and not _MARKET_ACTIVITY.search(brand[1]):
        result["target"] = target
    if _role == "open_sale" and "회생법원" in item.raw_snippet and _court_sale_target(item) == target:
        result["target"] = target
    if matches(target) or re.search(r"[가-힣A-Za-z]{2,}코리아$", target or ""):
        result["target"] = target
    return result


def prepare_target_markets(clusters, as_of: date):
    profiles = _profiles(as_of)
    for cluster in clusters:
        result = assess_target_market(cluster, profiles)
        # A foreign target is not evidence of a foreign buyer or seller. Consult
        # dated party profiles before the first (pre-history) eligibility check.
        linked, foreign = _participant_countries(cluster, profiles)
        result["korea_link"] |= linked
        if result["market"] == "overseas":
            result["foreign_only"] = foreign and not result["korea_link"]
        for member in cluster.items:
            member.item.metadata["_publication_target_market"] = result


def verified_cross_border_asset(cluster):
    """Require a dated Korean actor profile and a located object in that actor's deal."""
    market = cluster.representative.item.metadata.get("_publication_target_market") or {}
    if (market.get("market") != "overseas" or market.get("korea_link") is not True
            or not market.get("country") or market.get("foreign_only")):
        return False
    located = {(e.get("source_url"), e.get("target")) for e in market.get("evidence", ())
               if e.get("country") == market["country"] and e.get("basis") in {"located_asset", "located_target"}}
    for row in cluster.items:
        item = row.item
        trade = _article_trade(item)
        if (not trade or trade[0] not in {"buyer", "seller"} or (item.url, trade[2]) not in located
                or not item.published_at):
            continue
        profiles = _profiles(item.published_at.astimezone(KST).date())
        if any(r["relationship"] == "exact_legal_entity" and r["country"] == "KR"
               and trade[1] in _profile_names(r) for r in profiles):
            return True
    return False


def needs_participant_review(cluster):
    """Defer foreign size limits for a named actor until the listed-issuer check."""
    market = cluster.representative.item.metadata.get("_publication_target_market")
    if not market or market.get("foreign_only") or market.get("korea_link") or market["market"] == "domestic":
        return False
    return any(trade and trade[0] in {"buyer", "seller"} and trade[1]
               for trade in (_article_trade(member.item) for member in cluster.items))


def _dated_source(item, cutoff):
    return (_is_public_article_url(item.url) and item.published_at and item.published_at.tzinfo
            and cutoff - timedelta(hours=72) <= item.published_at <= cutoff)


_PLACE_MENTION = re.compile("|".join(_PLACES.values()) + "|국내")


# An omitted subject can be recovered only from an uninterrupted lead
# followed immediately by a headquarters description. The predicate has
# no slot for a different named company, a planned move or a plant alone.
_LOCAL_HQ = re.compile(
    rf" +(?:{_KOREAN_OPERATING_REGIONS})"
    r"(?:(?: +[가-힣]{1,6}(?:시|군|구|동|읍|면)){0,2}|(?: +[가-힣]{2,6})? +[가-힣]{1,8}(?:산단|산업단지))에 +"
    r"본사(?:를|와 +공장을) +(?:두고 +있다|뒀다|둔 +"
    r"(?:연매출 +[\d,]{1,8} *(?:억|조) *원 +(?:안팎|수준|규모)의 +)?"
    r"(?:(?:중소형?|중견|대형|중형|소형) *)?(?:제조업체|기업|회사|제조사)(?:이)?다)[.。](?= |$)"
)


def _target_locations(text, target):
    for segment in re.split(r"(?<=[.!?。])\s+|[|\r\n]+", text):
        if len(segment) <= 4000 and target.casefold() in segment.casefold() and _PLACE_MENTION.search(segment):
            yield from _location_evidence(segment, target)


def _review_evidence(trade, item, profiles):
    target = trade[2]
    found = []
    if item.origin == "dart":
        if trade[0] == "absorption" and (location := absorption_location(item, trade[1:])):
            found.append(location)
        row = item.metadata.get("dart_target_nationality")
        if (isinstance(row, dict) and row.get("target") == target and isinstance(row.get("country"), str)
                and row["country"] in ISO_ALPHA2):
            found.append(dict(country=row["country"], target=target, basis="filing_target_nationality", source_url=item.url))
    else:
        host = urlsplit(item.url).hostname
        parties = {name.casefold() for name in trade[1:] if name}
        official_source = any(host in row["official_domains"] and parties.intersection(
            name.casefold() for name in _profile_names(row)) for row in profiles)
        basis = "same_deal_official_source" if official_source else "same_deal_report"
        if trade[0] == "open_sale" and (lead := _confirmed_control_sale(item)) and lead["target"] == target:
            hq = _LOCAL_HQ.match(item.raw_snippet, lead.end())
            if hq and not (_FOREIGN_PLACE.search(hq[0]) or re.search("과거|옛|종전|해외|법인|자회사", hq[0])):
                found.append(dict(country="KR", target=target, basis=basis, source_url=item.url,
                                  evidence_text=item.raw_snippet[:hq.end()]))
        for country, quote in _target_locations(item.raw_snippet, target):
            found.append(dict(country=country, target=target, basis=basis, source_url=item.url,
                              evidence_text=quote))
    for row in validated_geography_parties(item):
        if row["role"] == "target" and row["name"].casefold() == target.casefold():
            found.append(dict(country=row["country"], target=target, basis="same_deal_verified_target",
                              source_url=row["source_url"], article_url=item.url))
    return found


def _claim(trade, item):
    return dict(article_url=item.url, trade=list(trade), published_at=item.published_at.isoformat(), source_title=item.title)


def _check_receipt(receipt, trade, item, day, *, allow_unlisted=False):
    if any(receipt.get(field) != value for field, value in _claim(trade, item).items()):
        return []
    target = trade[2]
    official = receipt.get("record")
    if isinstance(official, dict) and official.get("match_basis") == UNLISTED_BASIS and not allow_unlisted:
        return []
    if isinstance(official, dict) and verified_official_party(item, target, official, day):
        return [dict(country=official["country"], target=target, basis="official_registry_api",
                     source_url=official["source_url"], article_url=item.url)]
    quote = receipt.get("body_quote")
    if not isinstance(quote, str) or len(quote) > 1000:
        return []
    return [dict(country=code, target=target, basis="same_deal_body", source_url=item.url, evidence_text=text)
            for code, text in _target_locations(quote, target)]


def _participant_receipt(receipt, trade, item, day):
    """A listed buyer/seller record bound to this exact article and clause."""
    if receipt.get("participant") != trade[1] or any(
            receipt.get(field) != value for field, value in _claim(trade, item).items()):
        return False
    official = receipt.get("record")
    return (isinstance(official, dict) and official.get("match_basis") != UNLISTED_BASIS and official.get("country") == "KR"
            and verified_official_party(item, trade[1], official, day))


# Text signals about where a transaction happens. They never establish a
# country for display; they only gate presentation fallbacks and the stricter
# overseas-deal policy for cards whose acquired business is still unlocated.
_FOREIGN_UNIT = (r"(?:(?:미국|호주|캐나다|싱가포르|홍콩|대만|뉴질랜드)\s*)?"
                 r"(?:달러|弗|유로|엔(?!터)|파운드|위안|루피|스위스\s*프랑|크로나|크로네|링깃|바트|페소|헤알|리라)")
_FOREIGN_CURRENCY = re.compile(r"\d[\d,.]*\s*(?:조|억|천만|백만|천|만)?\s*" + _FOREIGN_UNIT)
_KRW_CONVERSION = re.compile(
    r"[(（]\s*(?:한화|원화)?\s*(?:약\s*)?\d[\d,.]*\s*(?:조|억|천만|만|천)?\s*"
    r"(?:\d[\d,.]*\s*(?:억|만|천)\s*)?원\s*(?:대|가량|규모|안팎)?\s*[)）]"
)
# Korean headlines often drop 원 ("7400억에 인수"). A 조/억 figure is a won
# amount unless a foreign currency unit follows it.
_KRW = re.compile(
    r"\d[\d,.]*\s*(?:조|억|천만|만|천)?\s*(?:\d[\d,.]*\s*(?:억|만|천)\s*)?원|"
    r"\d[\d,.]*\s*(?:조|억)(?![\d,.\s조억천백만]*" + _FOREIGN_UNIT + r")"
)
_FOREIGN_PLACE = re.compile(
    "|".join(pattern for code, pattern in _PLACES.items() if code not in {"KR", "IN"})
    + r"|인도네시아|(?<![가-힣])(?:美|英|獨|佛|豪)(?![가-힣])|현지\s*시간"
    # 11/26: "Austral Resources Australia Ltd(ASX: AR1)…퀸즐랜드주" named no
    # foreign place in Korean; English country names, foreign exchanges and
    # states locate a company abroad as well.
    + r"|\b(?:Australia|Canada|Japan|Germany|France|Brazil|Mexico|Singapore|Vietnam|Indonesia|Malaysia"
    r"|Thailand|Netherlands|Sweden|Switzerland|Italy|Spain|Israel|Britain|England)\b"
    r"|\b(?:ASX|TSXV?|NYSE|NASDAQ|LSE|HKEX|SGX)\b|퀸즐랜드|뉴사우스웨일스|웨스턴오스트레일리아|온타리오|브리티시컬럼비아"
    r"|캘리포니아|텍사스|델라웨어|뉴저지|매사추세츠"
)
# A foreign legal form in an English name ("(Hammer Metals Ltd)") names a
# company registered abroad.
_FOREIGN_ENTITY_SUFFIX = re.compile(
    r"[(（](?=[^)）]*[A-Za-z])[^)）가-힣]*\b(?:Ltd|Limited|Inc|Corp|Corporation|GmbH|LLC|PLC|Pty|S\.A|N\.V|AG|SE)\b\.?[)）]"
)
_KOREAN_CONTEXT = re.compile(
    _PLACES["KR"] + r"|국내|韓|코스피|코스닥|유가증권시장|금융위|금감원|금융감독원|공정위|공정거래위원회|"
    r"국민연금|산업은행|K-|케이-"
)


@lru_cache(maxsize=1)
def _korean_party_pattern():
    # The curated Korean party vocabulary plus verified Korean registry names.
    # Latin terms need word boundaries so "sk" never matches "risk".
    from newsclipper.taxonomy import KOREAN_PARTY_TERMS

    names = {str(term).strip().casefold() for term in KOREAN_PARTY_TERMS if str(term).strip()}
    for path in (None, PROFILES):
        for row in _load_registry(path) if path else _load_registry():
            if row.get("country") == "KR":
                names.update(str(name).casefold() for name in _profile_names(row) if len(str(name)) >= 2)
    parts = [rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])" if re.fullmatch(r"[a-z0-9&. ]+", name) else re.escape(name)
             for name in sorted(names, key=len, reverse=True)]
    return re.compile("|".join(parts), re.IGNORECASE)


def _cluster_texts(cluster):
    return [f"{member.item.title} {member.item.raw_snippet}" for member in cluster.items if member.item.origin != "dart"]


def foreign_transaction_signal(cluster) -> bool:
    """A foreign currency amount or foreign place is mentioned by a card's articles."""
    if any(foreign_partner_buyer(row.item) for row in cluster.items):
        return True
    return any(_FOREIGN_CURRENCY.search(text) or _FOREIGN_PLACE.search(text) for text in _cluster_texts(cluster))


# "프랑스 부품사 OP모빌리티", "미국 사모펀드": the place describes a buyer or
# bidder, which says nothing about where the company being sold is located.
_FOREIGN_COUNTERPARTY = re.compile(
    r"(?:" + _FOREIGN_PLACE.pattern + r")\s*(?:계\s*)?(?:대형\s*|글로벌\s*)?"
    r"(?:부품사|기업|회사|업체|제조사|그룹|펀드|사모펀드|PEF|투자사|투자자|자본|컨소시엄|운용사|원매자|인수자|매수자)"
)


def foreign_target_signal(cluster) -> bool:
    """A foreign amount or place that could locate the acquired business itself."""
    if any(foreign_partner_buyer(row.item) for row in cluster.items):
        return True
    for text in _cluster_texts(cluster):
        text = _FOREIGN_COUNTERPARTY.sub(" ", text)
        if (_FOREIGN_CURRENCY.search(text) or _FOREIGN_PLACE.search(text) or _FOREIGN_ENTITY_SUFFIX.search(text)
                or _LISTING_CODE.search(text)):
            return True
    return False


def korean_unlocated_target_signal(cluster, *, require_won_amount: bool) -> bool:
    """Korean evidence of the deal itself for a named target no registry located.

    11/26 left 현대그린푸드's 메디굿파트너스 (1500억원), LB PE's 유정시스템 (1000억원)
    and 프리미어파트너스's 한국펀드파트너스 in the unresolved section only
    because their unlisted targets were named. A Korean deal clause (a won
    amount supported by a Korean place, market or party) with no foreign amount, place or
    legal form anywhere in the coverage places them at home. Without a
    quality-reviewed domestic reading, a won amount tied to the deal is
    required as well.
    """
    if foreign_target_signal(cluster):
        return False
    texts = [(member.item.title, member.item.raw_snippet) for member in cluster.items if member.item.origin != "dart"]
    # A local bid in won for a brand does not locate its legal owner.
    if any(whole_operator_bid(title, snippet) for title, snippet in texts):
        return False
    # The absence of a foreign place means something only once article text
    # was read; a headline alone ("아이엘, 리드엔지니어링 128억원에 인수")
    # still waits for country evidence.
    if not any(len((snippet or "").strip()) >= 40 for _title, snippet in texts):
        return False
    # A Korean outlet may express a fully overseas acquisition in won. Require
    # separate local evidence even when it is the only reported currency.
    won_price = any(_DEAL_KRW.search(_KRW_CONVERSION.sub(" ", f"{title} {snippet}")) for title, snippet in texts)
    local_evidence = any(
        _korean_transaction_signal(_KRW.sub("", title), _KRW.sub("", snippet))
        for title, snippet in texts
    )
    return local_evidence and (won_price or not require_won_amount)


# Exchange and regulator names place a story in the Korean market wherever they appear.
_KOREAN_MARKET = re.compile(r"韓|코스피|코스닥|유가증권시장|금융위|금감원|금융감독원|공정위|공정거래위원회|국민연금|산업은행")
_DEAL_CLAUSE = re.compile(r"인수|매각|매입|취득|양수|양도|합병|공개\s*매수|사들|팔[았아]|투자")
# A Korean company described as a customer, supplier or rival is not a party.
_RELATION = re.compile(r"고객사|고객으로|협력사|납품처|납품|공급처|공급사|거래처|파트너사|경쟁사")
_PRICE_WORD = r"(?:인수|매각|거래|취득|양수|양도)\s*(?:가격?|금액|대금|규모|가액)(?:은|는|이|가|로|으로)?\s*(?:약|최대|총)?\s*"
_DEAL_KRW = re.compile(
    rf"{_PRICE_WORD}(?:{_KRW.pattern})|(?:{_KRW.pattern})\s*(?:규모(?:로|의)?|에|으로|어치)?\s*[^.,…]{{0,14}}?"
    r"(?:인수|매각|매입|취득|양수|양도|공개\s*매수|투자|사들|팔)"
)


def _korean_transaction_signal(title: str, snippet: str) -> bool:
    """Korean context of the deal itself, not of a company merely mentioned.

    A headline counts in full. In a lead, a Korean company, place or won
    amount counts only inside a clause that reports the deal and does not
    describe a customer or supplier relationship: "삼성전자는 고객사" or
    "국내 시장 진출도 검토" says nothing about who is buying.
    """
    if (_KRW.search(_KRW_CONVERSION.sub(" ", title)) or _KOREAN_CONTEXT.search(title)
            or _korean_party_pattern().search(title) or _KOREAN_MARKET.search(snippet)):
        return True
    for clause in re.split(r"(?<=[다요])\.|[…⋯|]|\.{3}", snippet):
        if not _DEAL_CLAUSE.search(clause) or _RELATION.search(clause):
            continue
        if (_DEAL_KRW.search(_KRW_CONVERSION.sub(" ", clause)) or _KOREAN_CONTEXT.search(clause)
                or _korean_party_pattern().search(clause)):
            return True
    return False


_FOREIGN_LOCATIONS = "|".join(value for code, value in _PLACES.items() if code != "KR") + "|폴란드"
_PARTNER_ACQUISITION = re.compile(
    r"""^\s*['‘"“](?P<relation>[^'‘’"“”]{2,50}\s+(?:파트너사?|협력사|고객사|공급사))['’"”]\s*"""
    rf"(?P<deal>(?P<country>{_FOREIGN_LOCATIONS})\s+(?P<buyer>[가-힣A-Za-z0-9.-]{{2,30}})\s*[,，]\s*"
    rf"(?:{_FOREIGN_LOCATIONS}|[동서남북]?유럽|동남아)\s+[가-힣]{{0,8}}(?:기업|업체|회사)\s+인수(?:\s*(?:추진|검토))?)\s*$"
)


def foreign_partner_buyer(item) -> str:
    """A quoted commercial partner is not a bidder in a separate overseas deal."""
    match = _PARTNER_ACQUISITION.match(item.title)
    if not match or item.origin == "dart" or re.search(r"인수|매각|지분|합작|공동|투자|컨소시엄", match["relation"]):
        return ""
    # "폴란드 국내 기업" describes the explicitly named buyer country.
    lead = re.sub(re.escape(match["country"]) + r"\s+국내", match["country"], item.raw_snippet)
    if (any(str(item.metadata.get(f"{role}_country", "")).upper() in {"KR", "KOR", "KOREA", "SOUTH KOREA"}
            for role in ("buyer", "seller", "target"))
            or _korean_transaction_signal(match["deal"], lead)
            or re.search(r"공동|컨소시엄|합작|매각|매도|양도", lead)
            or any(row["country"] == "KR" for row in validated_geography_parties(item))):
        return ""
    return match["buyer"]


def foreign_only_transaction_text(cluster) -> bool:
    """Foreign amounts or places, with no won amount and no Korean context in the deal.

    A won conversion printed in parentheses after a foreign amount is part of
    that foreign amount, not a separate Korean figure.
    """
    texts = _cluster_texts(cluster)
    if not texts or not foreign_transaction_signal(cluster):
        return False
    return not any(not foreign_partner_buyer(member.item)
                   and _korean_transaction_signal(member.item.title, member.item.raw_snippet)
                   for member in cluster.items if member.item.origin != "dart")


def _listed_headline_parties(cluster, as_of, lookup, archived, day, stats) -> list[dict]:
    """Countries of KRX-listed companies named by headlines that name no separate target.

    "케이디켐 합병 임시주총 주주 기준일 27일" has no acquired-company clause; the
    only company it names is a listed Korean issuer, so the deal is Korean.
    A headline about an unnamed overseas target ("해외 M&A") is not bound.
    """
    found = []
    for member in cluster.items:
        item = member.item
        if item.origin == "dart" or not _dated_source(item, as_of) or re.search(r"해외|글로벌|외국|현지", item.title):
            continue
        if ownership_headline_roles(item.title).get("seller"):
            # A sale denial locates the responding parent, not its business unit.
            continue
        candidates = item.metadata.get("company_candidates_by_source")
        names = candidates.get("title", []) if isinstance(candidates, dict) else []
        for name in dict.fromkeys(name for name in names if isinstance(name, str) and len(name) >= 2):
            trade = ("headline_party", "", name)
            receipts = list(archived[item.url])
            official = lookup.resolve_listed(item, name)
            if official:
                receipts.append(dict(_claim(trade, item), record=official))
            for receipt in receipts:
                evidence = _check_receipt(receipt, trade, item, day)
                if evidence:
                    found.extend(dict(row, basis="listed_headline_party") for row in evidence)
                    if receipt not in stats["retrieved_evidence"]:
                        stats["retrieved_evidence"].append(receipt)
    return found


def _listed_participant(pairs, lookup, archived, day, stats) -> bool:
    """Whether a buyer or seller named by a card's own deal clause is a KRX-listed Korean company.

    Only the actor of the article's own trade clause is looked up; a company
    mentioned elsewhere (a customer, a competitor) is never a participant.
    """
    for trade, item in pairs:
        if trade[0] not in {"buyer", "seller"} or not trade[1]:
            continue
        receipts = [row for row in archived[item.url] if row.get("participant") == trade[1]]
        official = lookup.resolve_listed(item, trade[1])
        if official:
            receipts.append(dict(_claim(trade, item), participant=trade[1], record=official))
        for receipt in receipts:
            if _participant_receipt(receipt, trade, item, day):
                if receipt not in stats["retrieved_evidence"]:
                    stats["retrieved_evidence"].append(receipt)
                stats["listed_participants"] = stats.get("listed_participants", 0) + 1
                return True
    return False


def _past_target_evidence(checked, history, archived, stats, as_of):
    # Replay only the records archived against this exact input. Revalidate
    # country, issuer, dates, industry and price just as on the live path.
    pairs = list(checked.values())
    trade, item = pairs[0]
    claim = _claim(trade, item)
    for receipt in archived.get(item.url, ()):
        if (isinstance(receipt.get("history"), list)
                and all(receipt.get(k) == v for k, v in claim.items())):
            history = receipt["history"]
            break
    found, ambiguous = target_history.matches(history, pairs, as_of)
    if found:
        stats["retrieved_evidence"].append(dict(claim, history=found))
        stats["history_hits"] += 1
    return [target_history.evidence(r) for r in found], ambiguous


def _registry_target_evidence(cluster, pairs, lookup, archived, day, stats, ambiguous):
    """Check the entire target before accepting any archived unlisted match."""
    allow_unlisted = not (ambiguous or foreign_target_signal(cluster) or foreign_transaction_signal(cluster))
    before = (lookup.stats.get("errors"), lookup.stats.get("budget_skipped"))
    pending = []
    reviewed = None
    for trade, item in pairs:
        target = trade[2]
        subject = unlisted_subject(item, target, day) if allow_unlisted else None
        # A reviewed rename must not fall through to a listed namesake.
        if subject and subject.required_number:
            if subject.identity:
                reviewed = (target, subject.identity)
            official = None
        else:
            official = lookup.resolve(item, target) or lookup.resolve_listed(item, target)
        if not official and subject:
            official = lookup.resolve_unlisted(item, target, subject)
        claim = _claim(trade, item)
        receipts = list(archived[item.url])
        if official:
            receipts.append(dict(claim, record=official))
        conflict = dict(claim, unlisted_conflict=True)
        if target in lookup.unlisted_conflicts or conflict in receipts:
            ambiguous = True
            if conflict not in stats["retrieved_evidence"]:
                stats["retrieved_evidence"].append(conflict)
        pending.extend((trade, item, receipt) for receipt in receipts)
    unavailable = before != (lookup.stats.get("errors"), lookup.stats.get("budget_skipped"))
    observations = []
    for trade, item, receipt in pending:
        evidence = _check_receipt(receipt, trade, item, day, allow_unlisted=allow_unlisted and not ambiguous)
        observations.extend(evidence)
        if evidence and receipt not in stats["retrieved_evidence"]:
            stats["retrieved_evidence"].append(receipt)
    # A reviewed domestic address is independent of an API response. A
    # conflicting directory or overview invalidates this fallback on replay too.
    if reviewed and not ambiguous and not any(r["basis"] == "official_registry_api" for r in observations):
        target, identity = reviewed
        observations.append(dict(target=target, country=identity["country"],
                                 basis="verified_name_history", source_url=identity["source_url"],
                                 checked_on=identity["checked_on"], evidence_text=identity["evidence_text"],
                                 rename_url=identity["rename_source"]["source_url"]))
    return observations, ambiguous, unavailable


def _unresolved_reason(result, names, ambiguous, limited, unavailable):
    if result["reason"] == "conflicting_target_countries":
        return "conflicting_evidence"
    if not names:
        return "target_unbound"
    if len(names) > 1:
        return "multiple_targets"
    if ambiguous:
        return "ambiguous_identity"
    if limited:
        return "publisher_limit"
    if unavailable:
        return "registry_unavailable"
    return "no_target_evidence"


def recheck_publication_target_markets(clusters, evidence_items, *, as_of: datetime, allow_network=False,
                                       cache_path=None, archived_evidence=None, listed_directory_path=None):
    """Check target evidence after quality review, without changing identity or ledger facts.

    A target named by the current transaction clause can be bound to a
    KRX-listed issuer by its exact, unique legal name in the DART directory.
    Unlisted targets require additional support from this transaction and
    a unique full-directory match or a reviewed change of legal name.
    Each result records whether a source-bound target existed, so a later
    presentation fallback never relocates an unresolved named target.
    """
    if as_of.tzinfo is None:
        raise ValueError("Publication country review requires a timezone-aware collection cutoff")
    day = as_of.astimezone(KST).date()
    profiles = _profiles(day)
    stats = dict(examined=0, resolved=0, conflicts=0, unbound=0, page_requests=0,
                 page_errors=0, retrieved_evidence=[], history_hits=0, site_hits=0, unresolved_reasons={})
    sources = defaultdict(dict)
    new_observations = []
    domestic_subjects = defaultdict(list)
    for member in evidence_items:
        item = member.item
        if not _dated_source(item, as_of):
            continue
        for name in domestic_acquisition_subjects(item):
            domestic_subjects[name].append(item)
        trade = _article_trade(item)
        if cache_path:
            new_observations.extend(target_history.observations(item, trade, as_of))
        if trade and trade[1]:
            sources[_trade_key(trade)][canonical_article_url_key(item.url)] = (trade, item)
    archived = defaultdict(list)
    for row in archived_evidence or []:
        if isinstance(row, dict) and isinstance(row.get("article_url"), str):
            archived[row["article_url"]].append(row)
    publication = {}
    articles, entities = load_country_cache(cache_path, day, publication=publication)
    history = target_history.load_history(publication, as_of)
    site_checks = publication.get("site_checks")
    if not isinstance(site_checks, dict):
        site_checks = {}
    for receipt in archived_evidence or []:
        if isinstance(receipt, dict) and isinstance(receipt.get("site_checks"), dict):
            site_checks.update(receipt["site_checks"])
    # Retry targets missed by resource limits first on their next appearance.
    # Sorting this private pass must not reorder cards or create a new send.
    pending = publication.get("pending")
    retry = {name for name, stamp in pending.items() if isinstance(name, str)
             and (seen := _day(stamp)) and 0 <= (day - seen).days <= 14} if isinstance(pending, dict) else set()
    waitlist = {name: pending[name] for name in retry}
    if retry:
        def priority(cluster):
            return not any((trade := _article_trade(m.item)) and trade[2] in retry for m in cluster.items)
        clusters = sorted(clusters, key=priority)
    # A source reached late in the pass still gets its reserved share of I/O time.
    publisher_seconds_left = PUBLISHER_SECONDS
    publisher_attempts = defaultdict(int)
    lookup = OfficialCountryLookup(entities, day, allow_network, time.monotonic() + 10, 2.0, max_requests=14,
                                   listed_directory_path=listed_directory_path)
    def renew(row):
        return renew_site(row, day, site_checks, stats, live=lookup.live)

    pages = {}
    for cluster in clusters:
        record = cluster.representative.item.metadata.get("_publication_target_market")
        if not isinstance(record, dict):
            record = assess_target_market(cluster, profiles)
        if any(row["basis"] == "verified_termination_parties" for row in record["evidence"]):
            continue
        observations = list(record["evidence"])
        linked, overseas_parties = _participant_countries(cluster, profiles)
        target_bound = None
        names = []
        ambiguous = limited = unavailable = False
        if record["reason"] == "target_not_located":
            stats["examined"] += 1
            bound = {}
            subjects = {}
            for member in cluster.items:
                if _dated_source(member.item, as_of) and (trade := _article_trade(member.item)):
                    key = _trade_key(trade)
                    subjects[key[2]] = trade[2]
                    bound.setdefault(key, dict(sources.get(key, {})))[canonical_article_url_key(member.item.url)] = (trade, member.item)
            # Several purported targets in one card cannot establish a country for the whole card.
            names = sorted(subjects.values())
            target_bound = bool(names)
            if len(names) == 1:
                checked = {}
                for matching in bound.values():
                    checked.update(matching)
                for trade, item in checked.values():
                    observations.extend(_review_evidence(trade, item, profiles))
                    if trade[0] == "absorption" and (proof := domestic_merger_evidence(trade[1:], domestic_subjects)):
                        observations.append(proof)
                prior, ambiguous = _past_target_evidence(checked, history, archived, stats, as_of)
                observations.extend(prior)
                sites = verified_site_evidence(names[0], [item for _, item in checked.values()], day, renew=renew)
                observations.extend(sites)
                stats["site_hits"] += bool(sites)
                official, ambiguous, unavailable = _registry_target_evidence(
                    cluster, checked.values(), lookup, archived, day, stats, ambiguous)
                observations.extend(official)
                # A KRX-listed buyer or seller named by the same clause is a
                # Korean participant even while the target is unresolved or
                # abroad, so the card cannot be treated as a foreign-only deal.
                if not linked and not any(row["country"] == "KR" for row in observations):
                    linked = _listed_participant(checked.values(), lookup, archived, day, stats)
                if not observations and lookup.live:
                    for key, (trade, item) in checked.items():
                        if item.origin == "dart":
                            continue
                        if key not in pages:
                            # Don't let one widely syndicated transaction consume the
                            # whole publication pass. Cached pages carry no I/O cost.
                            if (stats["page_requests"] >= PUBLISHER_PAGE_LIMIT
                                    or publisher_seconds_left <= 0
                                    or publisher_attempts[names[0]] >= PUBLISHER_TARGET_LIMIT):
                                limited = True
                                continue
                            stats["page_requests"] += 1
                            publisher_attempts[names[0]] += 1
                            started = time.monotonic()
                            attempt_budget = min(2.0, publisher_seconds_left)
                            try:
                                markup, url = _fetch_article(item.url, timeout=attempt_budget, deadline=started + attempt_budget)
                                pages[key] = _article_text(markup, url)
                            except Exception:
                                stats["page_errors"] += 1
                                pages[key] = ""
                            finally:
                                publisher_seconds_left -= time.monotonic() - started
                        for _, quote in _target_locations(pages[key], trade[2]):
                            receipt = dict(_claim(trade, item), body_quote=quote)
                            evidence = _check_receipt(receipt, trade, item, day)
                            if evidence and receipt not in stats["retrieved_evidence"]:
                                stats["retrieved_evidence"].append(receipt)
                            observations.extend(evidence)
            elif not bound:
                # Joint mergers can lack a purchased-company role. Only
                # establish one market if both named participants are proved.
                for member in cluster.items:
                    if not _dated_source(member.item, as_of):
                        continue
                    if match := _JOINT.match(member.item.title):
                        records = [[r for r in profiles if name.casefold() in {v.casefold() for v in _profile_names(r)}]
                                   for name in match.groups()]
                        if all(records):
                            observations.extend(dict(country=r["country"], target=r["canonical_name"], basis="merger_parties",
                                                     source_url=r["source_url"]) for group in records for r in group)
                if not observations and not foreign_target_signal(cluster):
                    observations.extend(_listed_headline_parties(cluster, as_of, lookup, archived, day, stats))
                if not observations:
                    stats["unbound"] += 1
        elif record["market"] == "overseas" and not (linked or record["korea_link"]):
            # A target located abroad says nothing about the buyer. A KRX-listed
            # buyer or seller of the same clause makes the card Korea-linked
            # (e.g. "한빛정밀, 미국 다이렉트미드스트림 인수"), so it is not held
            # to the threshold for purely foreign deals.
            pairs = [(trade, member.item) for member in cluster.items
                     if _dated_source(member.item, as_of) and (trade := _article_trade(member.item))]
            if _listed_participant(pairs, lookup, archived, day, stats):
                linked, overseas_parties = True, False
        unique = []
        for row in observations:
            if row not in unique:
                unique.append(row)
        result = _market_result(unique, linked or record["korea_link"], overseas_parties)
        trades = (_trade_key(trade) for member in cluster.items
                  if _dated_source(member.item, as_of) and (trade := _article_trade(member.item)))
        if purchase := subsidiary_purchase(result, trades, sources):
            result.update(korea_link=True, subsidiary_purchase=purchase)
        if target_bound is not None:
            result["target_bound"] = target_bound
        for name in names:
            waitlist.pop(name, None)
        if result["market"] == "unknown":
            reason = _unresolved_reason(result, names, ambiguous, limited, unavailable)
            result.update(unresolved_reason=reason, review_targets=names)
            counts = stats["unresolved_reasons"]
            counts[reason] = counts.get(reason, 0) + 1
            if (limited or unavailable) and len(names) == 1 and names[0] not in retry:
                waitlist[names[0]] = day.isoformat()
        if record["reason"] == "target_not_located":
            stats["resolved"] += result["market"] != "unknown"
            stats["conflicts"] += result["reason"] == "conflicting_target_countries"
        for member in cluster.items:
            member.item.metadata["_publication_target_market"] = result
    if site_checks and stats["site_hits"]:
        stats["retrieved_evidence"].append(dict(site_checks=site_checks))
    if cache_path:
        updated = target_history.merge_history(history, new_observations, as_of)
        stats["history_records"] = len(updated)
        stats["priority_rechecks"] = len(retry - waitlist.keys())
        saved = dict(history=updated, pending=waitlist, site_checks=site_checks)
        if lookup.changed or publication != saved:
            save_country_cache(cache_path, articles, entities, stats, publication=saved)
    stats["official_registry"] = lookup.stats
    return stats


def bind_reviewed_location(cluster, receipts, as_of):
    """Revalidate the late country lookup against the original article and role.

    Used only on an isolated copy for a second pass through the quality gate.
    An editor's vote, a country guess or a record for another URL never suffices.
    """
    market = cluster.representative.item.metadata.get("_publication_target_market") or {}
    country = market.get("country")
    if (not country or market.get("market") not in {"domestic", "overseas"}
            or market.get("foreign_only") or market.get("reason") == "conflicting_target_countries"):
        return False
    day = as_of.astimezone(KST).date()
    for row in cluster.items:
        item = row.item
        if not _dated_source(item, as_of) or not (trade := _article_trade(item)):
            continue
        if trade[0] not in {"buyer", "seller"}:
            continue
        for receipt in receipts:
            if not isinstance(receipt.get("record"), dict):
                continue
            if country == "KR":
                matches = _check_receipt(receipt, trade, item, day)
                if not any(m in market.get("evidence", ()) and m["country"] == "KR"
                           and m["basis"] == "official_registry_api" for m in matches):
                    continue
                updates = {"target_country": "KR"}
            else:
                if not (market.get("korea_link") is True and _participant_receipt(receipt, trade, item, day)
                        and any(m.get("country") == country and m.get("target") == trade[2]
                                and item.url in (m.get("article_url"), m.get("source_url"))
                                for m in market.get("evidence", ()))):
                    continue
                updates = {trade[0] + "_country": "KR", "target_country": country}
            if all(not item.metadata.get(k) or item.metadata[k] == v for k, v in updates.items()):
                item.metadata.update(updates)
                return True
    return False


def target_market_label(record):
    if not record or record.get("market") == "unknown":
        return ""
    label = "대상 지역: " + (LABEL.get(record["country"], record["country"]) or "해외 (국가 확인 중)")
    return label + (" · 한국 연계" if record["market"] == "overseas" and record["korea_link"] else "")
