"""Publish the location of the acquired business, separately from deal direction."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import re

from newsclipper.country_codes import ISO_ALPHA2
from newsclipper.geography_evidence import (
    _load_registry, _valid_registry_row, transaction_asset_location,
    validated_geography_parties, transaction_geography_headline,
)

PROFILES = Path(__file__).resolve().parents[1] / "config" / "target-market-profiles.json"
PLACE = {"한국": "KR", "국내": "KR", "미국": "US", "美": "US", "일본": "JP", "日": "JP",
         "중국": "CN", "영국": "GB", "독일": "DE", "프랑스": "FR", "베트남": "VN", "호주": "AU",
         "이스라엘": "IL", "해외": "foreign_unspecified"}
LABEL = {"KR": "한국", "US": "미국", "JP": "일본", "CN": "중국", "GB": "영국", "DE": "독일",
         "FR": "프랑스", "VN": "베트남", "AU": "호주", "AT": "오스트리아", "NO": "노르웨이", "IL": "이스라엘"}
Q = r"""['"‘’“”]?"""
PART = r"(?:경영권\s*|지분(?:\s*[\d.]+%)?\s*)?"
PRICE = r"(?:[\d.,]+\s*(?:조|억|만|천|원|달러|엔|유로|파운드|대|에|\s|\d|,|\.)*\s*)?"
ACTION = r"(?:공개매수|인수|매입|매각|양도|흡수합병)"
PLACES = "|".join(PLACE)
ASSET = re.compile(rf"[,，]\s*(?P<place>{PLACES})\s+(?P<asset>(?:소재\s+)?(?:셰일가스|유전|가스전|"
                   rf"광산|생산시설|공장|물류센터|데이터센터)(?:\s*생산자산)?)\s*(?:을|를)?\s*{ACTION}")
NAMED_TARGET = re.compile(rf"[,，]\s*(?P<place>{PLACES})\s+(?:(?:현지\s+)?(?:기업|회사|스타트업)\s+)?"
                          rf"{Q}(?P<target>[가-힣A-Za-z0-9&.\-]{{2,36}}){Q}(?:을|를)?\s+{PART}{PRICE}{ACTION}")
GOLF_LOCATION = re.compile(r"(?:강원도|강원특별자치도|경기도|충청북도|충청남도|전라남도|경상북도|제주도)"
                           r"\s+[가-힣]{2,8}\s+소재\s+골프장\s+([가-힣A-Za-z0-9]+(?:CC|컨트리클럽))"
                           r"(?:을|를)?\s+인수", re.I)


def _object(name, title):
    # A parent's name in "A의 일본 자회사 B 인수" is not the object.
    return re.search(r"(?<![가-힣A-Za-z0-9])" + re.escape(name) + Q
                     + rf"(?:을|를|의)?\s+(?:['‘][^'’]{{1,20}}['’]\s+(?=인수전))?{PART}{PRICE}{ACTION}", title, re.I)


def _profile_names(record):
    return [record["name"], *record.get("aliases", [])]


def assess_target_market(cluster, profiles):
    observations = []
    korean_participant = False

    def add(country, target, method, url):
        row = {"country": country, "target": target, "basis": method, "source_url": url}
        if row not in observations:
            observations.append(row)

    items = [r for r in cluster.items if r.story_role in {"transaction", "status_update", "filing", "regulatory"}] or cluster.items
    for classified in items:
        item = classified.item
        title = transaction_geography_headline(item.title)
        # A consequence, comparison or second headline is not the object.
        head = re.split(r"[…⋯]|\.{3}", title, maxsplit=1)[0]
        meta = item.metadata
        asset = transaction_asset_location(item)
        asset_match = ASSET.search(head)
        named_golf = GOLF_LOCATION.search(item.raw_snippet)
        if asset:
            add(asset["country"], asset["asset"], "located_asset", item.url)
        elif asset_match:
            add(PLACE[asset_match["place"]], asset_match["asset"], "located_asset", item.url)
        elif named_golf and _object(named_golf[1], head):
            add("KR", named_golf[1], "located_asset", item.url)
        parties = validated_geography_parties(item)
        korean_participant |= any(p["role"] in {"seller", "buyer"} and p["country"] == "KR" for p in parties)
        korean_participant |= any(str(meta.get(field) or "").strip().upper() == "KR"
                                  for field in ("buyer_country", "seller_country"))
        if asset or asset_match or (named_golf and _object(named_golf[1], head)):
            continue
        for party in parties:
            if party["role"] == "target":
                add(party["country"], party["canonical_name"], "verified_target", party["source_url"])
        joint = [p for p in parties if p["role"] == "merger_party"]
        if len({p["canonical_name"] for p in joint}) == 2 and len({p["country"] for p in joint}) == 1:
            add(joint[0]["country"], " / ".join(sorted({p["canonical_name"] for p in joint})), "merger_parties", item.url)
        target_country = str(meta.get("target_country") or "").strip().upper()
        if target_country in ISO_ALPHA2:
            add(target_country, "", "structured_target_country", item.url)
        if match := NAMED_TARGET.search(head):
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
        for record in profiles:
            if any(_object(name, head) for name in _profile_names(record) if name.casefold() in head.casefold()):
                add(record["country"], record["canonical_name"], "target_profile", record["source_url"])
    codes = {row["country"] for row in observations}
    countries = codes - {"foreign_unspecified"}
    market = ("domestic" if codes == {"KR"} else "overseas" if codes and "KR" not in codes else "unknown")
    country = next(iter(countries)) if market != "unknown" and len(countries) == 1 else ""
    return {"country": country, "market": market, "korea_link": korean_participant, "evidence": observations,
            "reason": "conflicting_target_countries" if len(countries) > 1 or ("KR" in codes and market == "unknown")
            else "target_located" if codes else "target_not_located"}


def prepare_target_markets(clusters, as_of: date):
    profiles = [row for row in [*_load_registry(), *_load_registry(PROFILES)]
                if row.get("relationship") in {"exact_legal_entity", "brand_operator"}
                and not row.get("transaction_scope") and _valid_registry_row(row, as_of)]
    for cluster in clusters:
        result = assess_target_market(cluster, profiles)
        for member in cluster.items:
            member.item.metadata["_publication_target_market"] = result


def target_market_label(record):
    if not record or record.get("market") == "unknown":
        return ""
    label = "대상 지역: " + (LABEL.get(record["country"], record["country"]) or "해외 (국가 확인 중)")
    return label + (" · 한국 연계" if record["market"] == "overseas" and record["korea_link"] else "")
