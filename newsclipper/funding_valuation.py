"""Match valuation coverage to a raise without using the valuation as proceeds."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from newsclipper import regex as re
from newsclipper.amounts import iter_korean_won_amounts
from newsclipper.models import ClassifiedItem


_PREFIX = r"^\s*(?:\[[^\]]+\]\s*)*"
_VALUE = r"(?:몸값|기업\s*가치|주식\s*가치)(?:는|가|인)?\s*(?:약\s*)?"
_SUBJECT = re.compile(_PREFIX + r"(?P<name>[A-Za-z가-힣0-9&]{2,30})\s+" + _VALUE +
                      r"\d[\d,.]*\s*(?:조|억).{0,16}투자\s*유치")
_RAISE = re.compile(_PREFIX + r"(?P<name>[A-Z]{2,8}\s*\d[Dd][가-힣A-Za-z]{2,24})\s*[,，]"
                    r"\s*\d[\d,.]*\s*(?:조|억).{0,16}투자\s*유치")
_PRE_MONEY = re.compile(r"(?:증자|투자|신주\s*발행)\s*전\s*" + _VALUE + "$")
# Transliteration only disambiguates a pair with independent financial evidence.
_DIMENSIONS = {"2d": "투디", "3d": "쓰리디", "4d": "포디"}


def funding_value_issuer(title: str) -> str:
    if "유치" not in title:
        return ""
    match = _SUBJECT.match(title) or _RAISE.match(title)
    return re.sub(r"\s+", "", match["name"]) if match else ""


def _name_key(issuer: str) -> str:
    return re.sub(r"[234]d", lambda m: _DIMENSIONS[m[0]], issuer.casefold())


def valuation_pair(valuation_title: str, valuation_snippet: str,
                   anchor_title: str, anchor_snippet: str) -> bool:
    """Corroborate the transaction terms. Callers enforce publication windows."""
    from newsclipper.company_extractor import explicit_funding_investors

    if not _SUBJECT.match(valuation_title) or not _RAISE.match(anchor_title):
        return False
    if any(re.search(r"과거|지난해|추가|후속|무산|철회|전망|검토|추진", t)
           for t in (valuation_title, anchor_title)):
        return False
    if _name_key(funding_value_issuer(valuation_title)) != _name_key(funding_value_issuer(anchor_title)):
        return False
    values = list(iter_korean_won_amounts(valuation_title))
    pre_money = {a.eok for a in iter_korean_won_amounts(anchor_snippet)
                 if _PRE_MONEY.search(anchor_snippet[max(0, a.start - 24):a.start])}
    if len(values) != 1 or pre_money != {values[0].eok}:
        return False
    left = set(explicit_funding_investors(valuation_title, valuation_snippet))
    right = set(explicit_funding_investors(anchor_title, anchor_snippet))
    return not (left and right and left.isdisjoint(right))


def bind_value_reports(rows: list[ClassifiedItem]) -> None:
    """Only resolve an alternate spelling against a unique, contemporary pre-money quote."""
    anchors, reports = [], []
    for row in rows:
        item = row.item
        item.metadata.pop("_value_report_issuer", None)
        if (row.event_type != "startup_funding" or item.origin == "dart" or not item.published_at
                or not item.published_at.tzinfo or "유치" not in item.title):
            continue
        if _SUBJECT.match(item.title):
            reports.append(item)
        elif _RAISE.match(item.title):
            anchors.append(item)
    for item in reports:
        matches = [source for source in anchors
                   if abs(source.published_at - item.published_at) <= timedelta(hours=24)
                   and valuation_pair(item.title, item.raw_snippet, source.title, source.raw_snippet)]
        if len(matches) == 1:
            item.metadata["_value_report_issuer"] = funding_value_issuer(matches[0].title)


def verified_pre_money(rows: list[ClassifiedItem]) -> Decimal | None:
    """Show the valuation only while both evidence sources remain on the card."""
    amounts = set()
    for row in rows:
        item = row.item
        issuer = item.metadata.get("_value_report_issuer")
        if issuer and any(
            funding_value_issuer(anchor.item.title) == issuer
            and valuation_pair(item.title, item.raw_snippet, anchor.item.title, anchor.item.raw_snippet)
            for anchor in rows if anchor is not row
        ):
            amounts.add(next(iter_korean_won_amounts(item.title)).eok)
    return amounts.pop() if len(amounts) == 1 else None
