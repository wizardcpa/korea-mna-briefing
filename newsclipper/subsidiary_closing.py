"""Scope one member's disclosed consideration separately from a consortium subscription."""

from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
import re

from newsclipper.amounts import canonical_korean_won_amount, format_korean_won_amount, iter_korean_won_amounts
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem

_ACTORS = re.compile(r"^([가-힣A-Za-z0-9&]{2,30})[,，]\s*([가-힣A-Za-z0-9&]{2,30})\s+")
_STAKE = re.compile(r"지분(?:율)?\s*(\d+(?:\.\d+)?)\s*%")
_DONE = re.compile(r"자회사\s*편입\s*완료(?=\s*$|[·,⋯…])")
_UNCERTAIN = re.compile(r"정정|예정|추진|무산|논의|분쟁|부인|철회|취소|검토|계획|증액|감액|가능성|[?？]")


@dataclass(frozen=True)
class SubsidiaryClosing:
    primary: ClassifiedItem
    buyer: str
    target: str
    ratio: str
    paid: Decimal
    total: Decimal
    price_url: str

    def label(self):
        return (f"{self.buyer} 취득금액 {format_korean_won_amount(self.paid)}"
                f" · 컨소시엄 신주인수 총액 {format_korean_won_amount(self.total)}")

    def facts(self):
        return {"stage:confirmed", "status:completed", "stake-ratio:" + self.ratio,
                "price:" + canonical_korean_won_amount(self.paid)}


def _key(row):
    title = row.item.title
    if row.item.origin == "dart" or "자회사" not in title or _UNCERTAIN.search(title):
        return None
    pair = _ACTORS.match(title)
    ratios = _STAKE.findall(title)
    if pair and pair[1] != pair[2] and len(ratios) == 1 and 0 < Decimal(ratios[0]) <= 100:
        return (*pair.groups(), ratios[0])


def subsidiary_closing(items):
    """Only bind an achieved closing, the same member's stake and one labelled total."""
    if len(items) < 2 or not any("편입" in row.item.title for row in items):
        return None
    anchors = [r for r in items if _DONE.search(r.item.title) and _key(r)]
    if not anchors or len({_key(r) for r in anchors}) != 1:
        return None
    buyer, target, ratio = _key(anchors[0])
    totals, prices = {}, {}
    for row in items:
        item = row.item
        if (item.origin == "dart" or target not in item.title or buyer not in item.title
                or _UNCERTAIN.search(item.title) or not item.published_at
                or not anchors[0].item.published_at or not item.published_at.tzinfo
                or not anchors[0].item.published_at.tzinfo
                or abs(item.published_at - anchors[0].item.published_at) > timedelta(days=1)
                or any(p != ratio for p in _STAKE.findall(item.title))):
            return None
        if row in anchors:
            for match in re.finditer(
                rf"(?<!\w){re.escape(buyer)}(?!\w)[^|.!?]{{0,50}}컨소시엄(?:은|이|의)?\s*"
                rf"{re.escape(target)}(?:을|를|와|과)\s*(?:총\s*)?"
                r"([\d,]+억\s*원)\s*(?:규모의?\s*)?신주\s*인수\s*계약", item.raw_snippet
            ):
                for amount in iter_korean_won_amounts(match[1]):
                    if amount.eok not in totals or row.event_type == "mna":
                        totals[amount.eok] = row
        for amount in iter_korean_won_amounts(item.title):
            if (_key(row) != (buyer, target, ratio) or not item.url
                    or not re.search(r"자회사\s*편입[.…⋯,\s]+$", item.title[:amount.start])
                    or not re.match(r"에\s*['‘]?지분", item.title[amount.end:])):
                return None
            prices.setdefault(amount.eok, item.url)
    if (len(totals) == len(prices) == 1 and min(prices) < min(totals)
            and totals[min(totals)].event_type == "mna"):
        return SubsidiaryClosing(totals[min(totals)], buyer, target, ratio, min(prices), min(totals), prices[min(prices)])
    return None


def fold_subsidiary_closings(clusters):
    """Avoid unlinking the price into a minority-stake card merely because the stake is below 50%."""
    by_key = {}
    for c in clusters:
        keys = {k for row in c.items if (k := _key(row))}
        if len(keys) == 1:
            by_key.setdefault(keys.pop(), []).append(c)
    consumed, merged = set(), {}
    for group in by_key.values():
        rows = [r for c in group for r in c.items]
        if not (closing := subsidiary_closing(rows)):
            continue
        anchor = next(c for c in group if closing.primary in c.items)
        primary = replace(closing.primary, deal_status="completed", control_effect="control_transfer")
        merged[id(anchor)] = IssueCluster(anchor.key, primary,
            [primary if row is closing.primary else row for row in rows])
        consumed.update(id(c) for c in group if c is not anchor)
    return [merged.get(id(c), c) for c in clusters if id(c) not in consumed]


def closing_appointments(clusters):
    """Present a same-day executive appointment with its closing, retaining both history IDs."""
    parents = [(c, closing) for c in clusters if (closing := subsidiary_closing(c.items))]
    if not parents:
        return {}
    linked = {}
    for cluster in clusters:
        row = cluster.representative
        if len(cluster.items) != 1 or row.event_type != "governance" or row.item.origin == "dart":
            continue
        item = row.item
        if not item.published_at or not item.url or not re.search(r"대표이사\s*선임$", item.title):
            continue
        matches = [c for c, closing in parents
                   if re.search(rf"(?<!\w){re.escape(closing.target)}\s+대표이사", item.title)
                   and item.published_at.date() == closing.primary.item.published_at.date()
                   and re.search(rf"(?<!\w){re.escape(closing.buyer)}(?!\w).{{0,30}}컨소시엄.{{0,20}}"
                                 rf"{re.escape(closing.target)}.{{0,24}}신주\s*인수\s*계약", item.raw_snippet)]
        if len(matches) == 1:
            linked.setdefault(id(matches[0]), []).append(cluster)
    return linked
