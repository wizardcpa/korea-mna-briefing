"""Validate a tender price and maximum consideration against the same DART filing."""

import json
import re
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from newsclipper.amounts import iter_korean_won_amounts, parse_korean_won_amount
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.sources.title_recovery import is_truncated_title


def extract_tender_terms(rows: list[list[str]]) -> dict:
    # Multiple prices, bidders or share classes need independent verification.
    values = {}
    patterns = {
        "공개매수자": ("buyer", r"성명[:：]([^■□]+)"),
        "공개매수대상회사명": ("target", r"^(.+?)(?:\(이하|$)"),
        "매수예정수량(비율)": ("shares", r"최대([\d,]+)주"),
        "매수가격": ("unit", r"주당([\d,]+)원"),
        "공개매수대금(A)": ("cap", r"최대([\d,]+)원"),
    }
    for cells in rows:
        if len(cells) < 2:
            continue
        key = re.sub(r"\s+", "", cells[0])
        if key not in patterns:
            continue
        field, pattern = patterns[key]
        for value in re.findall(pattern, re.sub(r"\s+", "", "".join(cells[1:]))):
            if field in {"buyer", "target"}:
                value = re.sub(r"주식회사|㈜|\(주\)", "", value)
            else:
                digits = value.replace(",", "")
                if not digits:
                    return {}
                value = int(digits)
            if not value or (field in values and value != values[field]):
                return {}
            values[field] = value
    if len(values) != len(patterns) or values["unit"] * values["shares"] != values["cap"]:
        return {}
    return values


@lru_cache(maxsize=1)
def _verified_rows() -> dict:
    path = Path(__file__).resolve().parents[1] / "config" / "verified-tender-filings.json"
    return json.loads(path.read_text(encoding="utf-8"))


def reviewed_offer_parties(item: NewsItem) -> tuple[str, str] | None:
    """Resolve the parties of a target's response to a recent, identified offer."""
    if item.origin == "dart" or not item.published_at or "공개매수" not in item.title:
        return None
    response = re.match(r"^(?:\[[^]]+\]\s*)*([가-힣A-Za-z0-9&.-]+)[,，]\s*"
                        r"([가-힣A-Za-z0-9&.-]+?)(?:의)?\s+공개매수(?:에|를)?"
                        r"""\s*["'‘“]?(?:단호히\s*)?(?:반대|거부|반발)""", item.title)
    if not response:
        return None
    for receipt, source in _verified_rows().items():
        filed = datetime.strptime(receipt[:8], "%Y%m%d").date()
        if not 0 <= (item.published_at.date() - filed).days <= 90:
            continue
        if source["source"] != f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}":
            continue
        terms = extract_tender_terms(source["rows"])
        if (terms.get("target"), terms.get("buyer")) == response.groups():
            return terms["buyer"], terms["target"]
    return None


def filing_tender_terms(item: NewsItem) -> dict:
    if item.origin != "dart" or "공개매수신고서" not in item.title:
        return {}
    if terms := item.metadata.get("dart_tender_terms"):
        return terms
    # Old collection snapshots retained a generic share count but omitted
    # the tender table. Restore only the independently checked receipt.
    source = _verified_rows().get(item.metadata.get("receipt_no"))
    if source and source["source"] == item.url and source["corp_code"] == item.metadata.get("corp_code"):
        return extract_tender_terms(source["rows"])
    return {}


def review_tender_terms(items: list[ClassifiedItem], price_facts: list[str] | None = None) -> dict[str, Any] | None:
    """Keep a reported offer when its unit price and maximum outlay were compared."""
    if price_facts is not None and len(price_facts) != 2:
        return None
    targets = {
        row.item.title.partition(" - ")[0] for row in items
        if row.item.origin == "dart" and "공개매수신고서" in row.item.title
        and row.item.title.partition(" - ")[0] in (row.item.metadata.get("transaction_party_roles") or {}).get("target", [])
    }
    if len(targets) != 1:
        return None
    target = next(iter(targets))
    # Both sides must be named. Competing offers on the same issuer can
    # have different limits and cannot corroborate each other's terms.
    parties = re.compile(r"^(?:\[[^]]+\]\s*)*([가-힣A-Za-z0-9&.]{2,35})[,，\s]+\s*" + re.escape(target)
                         + r"(?:의|를|을)?(?=\s|[,，…])")
    bidders = set()
    claims = []
    candidates = []
    for row in items:
        title = row.item.title
        pair = parties.match(title)
        if row.item.origin == "dart" or not pair:
            continue
        text = title + " | " + row.item.raw_snippet
        if not re.search(r"공개\s*매수", text):
            continue
        claim_count = len(claims)
        if (not re.search(r"\d|실패|철회|취소|불발|[?？]", title)
                and re.search(r"공개\s*매수", title) and not is_truncated_title(title)):
            bidders.add(pair[1])
            candidates.append(row)
        for match in re.finditer(r"주당\s*(?:공개매수가(?:격)?(?:은|는)?\s*)?(\d[\d,]*)\s*원", text):
            claims.append({"role": "price_per_share", "value": match[1].replace(",", "") + "원",
                           "source_url": row.item.url, "evidence": match[0]})
        for amount in iter_korean_won_amounts(text):
            before, after = text[max(0, amount.start - 15):amount.start], text[amount.end:amount.end + 42]
            if re.search(r"최대\s*$", before) and re.match(r"(?:을|를)?\s*(?:투입[^|.]{0,24})?공개\s*매수", after):
                claims.append({"role": "tender_cap", "value": str(amount.eok),
                               "source_url": row.item.url, "evidence": before + amount.raw + after})
        if len(claims) > claim_count:
            bidders.add(pair[1])
    units = {c["value"] for c in claims if c["role"] == "price_per_share"}
    caps = {Decimal(c["value"]) for c in claims if c["role"] == "tender_cap"}
    if len(bidders) != 1 or len(units) != 1 or len(caps) != 1 or not candidates:
        return None
    if price_facts is not None:
        values = {fact.removeprefix("price:") for fact in price_facts}
        if not units < values or parse_korean_won_amount(next(iter(values - units))) not in caps:
            return None
    # Suppress the generic deal-price label. A separate line is safe only
    # when the official table corroborates both parties, units and rounding.
    primary = max(candidates, key=lambda row: ("경영권" in row.item.title, row.score, row.item.url))
    review = {"suppress_amount": True, "selected_amount_free_url": primary.item.url,
              "review_kind": "tender_unit_and_cap", "price_facts": price_facts or [], "claims": claims}
    filings = [row.item for row in items if row.item.origin == "dart" and "공개매수신고서" in row.item.title]
    if len(filings) == 1 and (terms := filing_tender_terms(filings[0])):
        exact = Decimal(terms["cap"]) / 100_000_000
        reported = next(iter(caps))
        if (terms["target"] == target and terms["buyer"] in bidders and str(terms["unit"]) + "원" in units
                and exact.quantize(reported) == reported):
            review["verified_tender_terms"] = {
                "unit": terms["unit"], "reported_cap": str(reported), "approximate": exact != reported,
                "maximum_shares": terms["shares"], "maximum_consideration_krw": terms["cap"],
                "source": filings[0].url,
                "facts": [f"condition:tender-unit-krw:{terms['unit']}",
                          f"condition:tender-cap-eok:{reported}", "filing:tender-offer-report"],
            }
    return review
