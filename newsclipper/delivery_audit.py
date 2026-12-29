"""Warning-only checks over the exact final delivery, independent of editorial choices."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import json
import re
from pathlib import Path


def named_merger(title: str) -> str:
    # Quoted remarks may put a political party in the buyer field.
    match = re.search(r"([가-힣]{2,12}·[가-힣]{2,10}은행)\s*합병", title)
    return match[1] if match else ""


def duplicate_card_pairs(cards: list[dict]) -> list[list[int]]:
    """Group by directed buyer/target or explicitly named merger, using 1-based positions."""
    from newsclipper.transaction_pairs import transaction_pairs

    groups = defaultdict(list)
    for number, pair in enumerate(transaction_pairs(cards), 1):
        if pair and all(pair):
            groups[pair].append(number)
        if merger := named_merger(cards[number - 1].get("title", "")):
            groups[merger].append(number)
    return [list(pair) for pair in sorted({pair for group in groups.values() for pair in combinations(group, 2)})]


def delivery_pair_audit(path: Path) -> dict:
    """Never change the selection or block delivery, even on a malformed artifact."""
    try:
        cards = json.loads(path.read_text(encoding="utf-8"))["delivery_cards"]
        pairs = duplicate_card_pairs(cards)
        flagged = sorted({number for pair in pairs for number in pair})
        return {"cards": len(cards), "duplicate_pairs": pairs,
                "flags": [{"id": number, "reason": "duplicate"} for number in flagged]}
    except Exception as exc:
        return {"error": type(exc).__name__}


def flag_checks(original, final, flags, check):
    """Reconcile warnings against the post-edit message, keeping the original IDs."""
    from newsclipper.amounts import canonical_korean_won_amount, iter_korean_won_amounts
    from newsclipper.transaction_evidence import merger_withdrawal_demand

    by_key = {c["event_id"]: c for c in final["cards"]}
    matches = {i for pair in check["duplicate_pairs"] for i in pair}
    prior = {t for day in original.get("prior", []) for t in day["titles"]}

    def verify(i, reason):
        row = by_key.get(original["cards"][i - 1]["event_id"])
        if row is None:
            return "held"
        title = row["title"]
        rendered = " ".join(row.get("rendered") or [title])
        if reason == "duplicate":
            if i in matches:
                return "same_pair"
            if title in prior:
                return "previous_headline"
        if reason == "irrelevant" and row.get("governance_focus"):
            return "governance_kept"
        if reason == "stage":
            status = row["deal_status"]
            if status in {"failed", "terminated"} and merger_withdrawal_demand(title):
                return "demand_not_failure"
            if status == "completed" and re.search(r"예정|검토|추진", title):
                return "future_completion"
            if (status == "completed" and "status:completed" in row["facts"]
                    and re.search(r"(?:취득|인수|자회사\s*편입|합병)\s*완료", title)):
                return "completion_in_headline"
        if reason == "amount":
            prices = {s[6:] for s in row["facts"] if s.startswith("price:")}
            shown = {canonical_korean_won_amount(a.eok) for a in iter_korean_won_amounts(rendered)}
            if prices and "잔금" in title and not re.search(r"총액|거래대금|매각가", title):
                return "balance_as_price"
            if prices and shown and prices.isdisjoint(shown):
                return "price_mismatch"
            if not prices and "잔금" in title and "status:process-delayed" in row["facts"]:
                return "balance_not_booked_as_price"
        if reason == "party" and (not row["parties"] or set(row["parties"]) & {"조합", "주주", "펀드"}):
            return "missing_or_generic_party"
        if reason == "party" and len(row["parties"]) == 2 and "투자 유치" in title:
            recipient, source = row["parties"]
            if recipient in title and re.search(re.escape(source) + r"(?:에서|서|로부터)\s", title):
                return "funding_parties_in_headline"
        if reason == "region" and "확인 중" in row["section"]:
            return "unresolved_location"
        # No conclusive local match is NOT evidence the warning was false.
        return "needs_review"

    return [dict(f, outcome=verify(f["id"], f["reason"])) for f in flags]
