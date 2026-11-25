"""List same-day delivered cards that may report one deal (read-only audit).

Usage: audit_split_cards.py OUTPUT.json REPLAY_DIR [REPLAY_DIR ...]
Each REPLAY_DIR holds preview/briefing.json from scripts/replay_saved_collection.py.
A pair is flagged when the two cards share two distinct named companies, or
share one named company that both headlines name, with the same kind of deal.
Flags are candidates for human labelling, not judgements.
"""
from __future__ import annotations

import itertools
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1] if (Path(__file__).resolve().parents[1] / "newsclipper").is_dir() else None
if REPO:
    sys.path.insert(0, str(REPO))
from newsclipper.entity_identity import compact_entity_text  # noqa: E402

GENERIC = {"정부", "금융위", "금융당국", "공정위", "업계", "주주", "채권단", "국내", "해외", "미국", "일본", "중국",
           "증권가", "시장", "회사", "그룹", "투자자", "dart", "kosdaq", "kospi"}


def family(title: str) -> str:
    if re.search(r"투자\s*유치|시리즈\s*[a-zA-Z]|프리\s*[aA]|시드", title):
        return "funding"
    if re.search(r"상장|IPO|공모", title):
        return "ipo"
    if re.search(r"공개\s*매수|인수|매각|매물|양수|양도|사들|팔|경영권|지분", title):
        return "transfer"
    if re.search(r"합병|분할", title):
        return "merger"
    return "other"


def names(card: dict, articles: dict) -> set[str]:
    values = list(card.get("transaction_parties") or []) + list(card.get("related_companies") or [])
    rep = articles.get(card.get("representative_article_id"))
    if rep:
        values.extend(rep.get("companies") or [])
    out = set()
    for value in values:
        compact = re.sub(r"그룹$", "", compact_entity_text(str(value)))
        if len(compact) >= 2 and compact not in GENERIC and not re.fullmatch(r"[a-z0-9]{1,2}", compact):
            out.add(compact)
    return out


def shared(left: set[str], right: set[str]) -> list[str]:
    hits = []
    for a in left:
        for b in right:
            if a == b or (min(len(a), len(b)) >= 3 and (a in b or b in a)):
                hits.append(min(a, b, key=len))
    return sorted(set(hits))


def audit(replay: Path) -> list[dict]:
    briefing = json.loads((replay / "preview" / "briefing.json").read_text(encoding="utf-8"))
    articles = {row["article_id"]: row for row in briefing["articles"]}
    statuses = briefing.get("event_history", {}).get("statuses", {})
    cards = briefing["delivery_cards"]
    rows = []
    for left, right in itertools.combinations(cards, 2):
        common = shared(names(left, articles), names(right, articles))
        if not common:
            continue
        lf, rf = family(left["title"]), family(right["title"])
        both_titles = [name for name in common
                       if name in compact_entity_text(left["title"]) and name in compact_entity_text(right["title"])]
        if len(common) >= 2:
            rule = "two_shared_companies"
        elif both_titles and lf == rf and lf != "other":
            rule = "shared_headline_company_same_kind"
        else:
            continue
        ids = (left["event_id"], right["event_id"])
        rows.append({
            "date": briefing.get("generated_at_kst", "")[:10],
            "rule": rule,
            "shared": common,
            "kinds": [lf, rf],
            "id_shapes": [value.split(":")[1] if value.count(":") >= 1 else value for value in ids],
            "cross_section": left["public_section"] != right["public_section"],
            "left": {"title": left["title"], "event_id": ids[0], "section": left["public_section"],
                     "articles": left["article_count"], "status": statuses.get(ids[0])},
            "right": {"title": right["title"], "event_id": ids[1], "section": right["public_section"],
                      "articles": right["article_count"], "status": statuses.get(ids[1])},
        })
    return rows


def main() -> None:
    output = Path(sys.argv[1])
    rows = []
    for directory in sys.argv[2:]:
        rows.extend(audit(Path(directory)))
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(rows)} candidate pairs from {len(sys.argv) - 2} days -> {output}")


if __name__ == "__main__":
    main()
