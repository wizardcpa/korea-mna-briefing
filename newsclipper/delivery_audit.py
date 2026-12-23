"""Warning-only checks over the exact final delivery, independent of editorial choices."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path


def duplicate_card_pairs(cards: list[dict]) -> list[list[int]]:
    """Group by directed buyer and target only, using 1-based delivery card numbers."""
    from newsclipper.transaction_pairs import transaction_pairs

    groups = defaultdict(list)
    for number, pair in enumerate(transaction_pairs(cards), 1):
        if pair and all(pair):
            groups[pair].append(number)
    return sorted([left, right] for group in groups.values() for left, right in combinations(group, 2))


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
