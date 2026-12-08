"""Material terms of a completed tender, separate from its offer and any delisting."""

import re
from collections import defaultdict
from decimal import Decimal

from newsclipper.models import ClassifiedItem, NewsItem

_FORM = re.compile(r"^(.+?)\s+-\s+공개\s*매수\s*결과\s*보고서$")
_INTEGER = r"(?:\d{1,3}(?:,\d{3}){1,5}|\d{1,18})"
_SHARES = rf"{_INTEGER}(?:\s*만\s*(?:{_INTEGER})?)?"
_RATIO = r"(?:100|\d{1,2})(?:\.\d{1,6})?"
_NUM = rf"{_INTEGER}(?:\.\d{{1,6}})?"
_AMOUNT = re.compile(rf"공개\s*매수(?:에는?|\s*대금(?:은|으로)?)\s*(?:약\s*)?({_NUM})\s*억\s*원"
                     r"(?:이\s*들었다|을\s*(?:썼다|투입했다)|이었다|이다)")
_FIELDS = {
    "shares": ("주", ("공개매수한주식수", "실제매수수량", "매수한수량")),
    "won": ("원", ("실제공개매수대금", "실제매수대금", "실제지급한공개매수대금")),
    "holding": ("%", ("공개매수후보유비율", "공개매수후보유지분율", "공개매수후지분율")),
}


def _number(raw: str) -> str:
    return format(Decimal(raw.replace(",", "")).normalize(), "f")


def tender_result_rows(rows: list[list[str]]) -> dict:
    """Keep only explicitly labelled actual result cells with their units."""
    claims = defaultdict(set)
    for cells in rows:
        if not isinstance(cells, list) or len(cells) != 2 or not all(isinstance(v, str) for v in cells):
            continue
        label, value = (re.sub(r"\s+", "", v) for v in cells)
        for field, (unit, labels) in _FIELDS.items():
            unit_in_label = label.endswith(f"({unit})")
            if label.removesuffix(f"({unit})") not in labels:
                continue
            pattern = _RATIO if field == "holding" else _INTEGER
            suffix = re.escape(unit) + ("?" if unit_in_label else "")
            match = re.fullmatch(rf"({pattern}){suffix}", value)
            if match and (field != "holding" or Decimal(match[1]) <= 100):
                claims[field].add((_number(match[1]), tuple(cells)))
    result = {}
    for field, entries in claims.items():
        if len({v for v, _ in entries}) == 1:
            value, row = min(entries)
            result[field] = {"value": value, "row": list(row)}
    return result


def _target(filing: NewsItem) -> str:
    if filing.origin != "dart" or filing.metadata.get("non_mna_corporate_action"):
        return ""
    receipt = str(filing.metadata.get("receipt_no", ""))
    if not re.fullmatch(r"\d{14}", receipt) or filing.url != f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}":
        return ""
    match = _FORM.fullmatch(filing.title.strip())
    return match[1] if match else ""


def _accepted_quantity(text: str, target: str) -> tuple[str, str, str] | None:
    match = re.search(r"(?<![가-힣A-Za-z0-9])" + re.escape(target) + r"(?:은|는)\s+([가-힣A-Za-z0-9&.]+)의\s+공개\s*매수에\s+"
                      rf"(?:보통주\s*)?({_SHARES})\s*주가\s*응모(?:했고|했으며|하였고),?\s*"
                      r"응모\s*(?:물량|주식)(?:을|은)\s*전량\s*매수했(?:다고\s*공시했다|다)", text)
    if match:
        digits = re.sub(r"[\s,]", "", match[2])
        top, sep, low = digits.partition("만")
        quantity = int(top) * 10_000 + int(low or "0") if sep else int(top)
        if quantity and (not sep or len(low) <= 4):
            return match[1], str(quantity), match[0]
    return None


def _reported_values(rows: list[NewsItem], target: str, named: re.Pattern) -> dict:
    shares = []
    for row in rows:
        for fragment in row.raw_snippet.split(" | "):
            if match := _accepted_quantity(fragment, target):
                shares.append((*match, row.url))
    buyers = {buyer for buyer, *_ in shares}
    if len(buyers) > 1 or any(re.search(r"(?:경쟁|대항)\s*공개매수", r.title) for r in rows):
        return {}
    claims = defaultdict(list)
    for _, quantity, excerpt, url in shares:
        claims["shares"].append((quantity, excerpt, url))
    buyer = next(iter(buyers), "")
    matched = [r for r in rows if named.search(r.title) and (not buyer or buyer in r.title + r.raw_snippet)]
    holding = re.compile(r"(?<![가-힣A-Za-z0-9])" + re.escape(target) + r"(?:의)?\s+공개\s*매수를\s*(?:마치고|완료하고)\s+"
                         rf"(?:보유\s*)?지분율을\s*({_RATIO})\s*%까지\s*(?:끌어올렸다|높였다)")
    for row in matched:
        for match in holding.finditer(row.raw_snippet):
            if Decimal(match[1]) <= 100:
                claims["holding"].append((_number(match[1]), match[0], row.url))
    ratios = {v for v, *_ in claims["holding"]}
    for row in matched if buyer else ():
        for fragment in row.raw_snippet.split(" | "):
            for match in _AMOUNT.finditer(fragment):
                # A price clause without the target must independently match
                # the precise post-offer percentage in the following sentence.
                prefix = re.split(r"[.!?…|]", fragment[:match.start()])[-1]
                same_holding = re.match(rf"\.\s*(?:보유\s*)?지분율은\s*({_RATIO})%", fragment[match.end():])
                if not named.search(prefix) and not (same_holding and ratios == {_number(same_holding[1])}
                        and any(url != row.url for _, _, url in claims["holding"])):
                    continue
                claims["eok"].append((_number(match[1]), match[0], row.url))
    evidence = {}
    for name, records in claims.items():
        if len({v for v, _, _ in records}) == 1:
            value, excerpt, url = min(records)
            evidence[name] = {"value": value, "source": url, "text": excerpt}
    return evidence


def bind_tender_results(items: list[NewsItem]) -> None:
    """Bind contemporaneous, target-specific reporting to one original filing."""
    filings = defaultdict(list)
    for item in items:
        if target := _target(item):
            filings[target].append(item)
    for target, candidates in filings.items():
        if len(candidates) != 1 or not (filed := candidates[0].published_at):
            continue
        filing = candidates[0]
        named = re.compile(r"(?<![가-힣A-Za-z0-9])" + re.escape(target) +
                           r"(?=(?:의|은|는|이|가|에|을|를|와|과)?(?:[^가-힣A-Za-z0-9]|$))")
        rows = [r for r in items if r.origin != "dart" and r.published_at and r.url
                and abs((r.published_at.date() - filed.date()).days) <= 1
                and named.search(r.title + " " + r.raw_snippet) and "공개매수" in (r.title + r.raw_snippet)]
        evidence = _reported_values(rows, target, named)
        official = filing.metadata.get("dart_tender_result_rows")
        if isinstance(official, dict):
            source_rows = [r["row"] for r in official.values() if isinstance(r, dict) and "row" in r]
            for name, record in tender_result_rows(source_rows).items():
                evidence[name] = {**record, "source": filing.url}
        if "won" in evidence:
            evidence.pop("eok", None)
        if evidence:
            filing.metadata["tender_result_evidence"] = evidence


def disclosed_result_target(item: NewsItem) -> str:
    """Locate the target only when the result evidence identifies its role."""
    issuer = _target(item)
    if not issuer:
        return ""
    roles = item.metadata.get("transaction_party_roles")
    if item.metadata.get("dart_detail_status") == "ok" and isinstance(roles, dict):
        targets, buyers = roles.get("target"), roles.get("buyer")
        if isinstance(targets, list) and len(targets) == 1 and isinstance(targets[0], str) and targets[0]:
            if isinstance(buyers, list) and buyers and targets[0] not in buyers:
                return targets[0]
        if targets or buyers:
            return ""
    evidence = item.metadata.get("tender_result_evidence")
    shares = evidence.get("shares") if isinstance(evidence, dict) else None
    if isinstance(shares, dict) and isinstance(shares.get("text"), str) and shares.get("source"):
        accepted = _accepted_quantity(shares["text"], issuer)
        if accepted and accepted[0] != issuer and accepted[1] == shares.get("value"):
            return issuer
    return ""


def result_for_items(items: list[ClassifiedItem]) -> NewsItem | None:
    filings = [row.item for row in items if _target(row.item)]
    return filings[0] if len(filings) == 1 else None


def result_terms(filing: NewsItem) -> tuple[str, set[str]]:
    # A result report alone establishes that a result was filed. A successful
    # purchase requires a separately evidenced positive acquired share count.
    labels = ["공개매수 결과 공시"]
    facts = {"status:tender-result-filed", "filing:tender-result"}
    evidence = filing.metadata.get("tender_result_evidence")
    if not isinstance(evidence, dict):
        return labels[0], facts
    for key in ("shares", "won", "eok", "holding"):
        proof = evidence.get(key)
        if not isinstance(proof, dict) or not proof.get("source"):
            continue
        value = str(proof.get("value", ""))
        number = _RATIO if key == "holding" else _NUM if key == "eok" else _INTEGER
        if "," in value or not re.fullmatch(number, value) or (key == "holding" and Decimal(value) > 100):
            continue
        if key == "shares":
            labels.append(f"실제 매수 {int(value):,}주")
            facts.add(f"condition:tender-acquired-shares:{value}")
            if int(value) > 0:
                facts.add("status:tender-purchases-completed")
        elif key in {"won", "eok"}:
            amount = f"{int(value):,}원" if key == "won" else f"약 {Decimal(value):,f}억 원"
            labels.append("매수대금 " + amount)
            facts.add(f"condition:tender-consideration-{key}:{value}")
        elif key == "holding":
            labels.append(f"매수 후 지분율 {value}%")
            facts.add(f"condition:tender-post-holding:{value}")
    return " · ".join(labels), facts
