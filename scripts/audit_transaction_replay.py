"""Compare every previously delivered card to an offline replay by source URLs.

No ID inferred by the new grouping logic is used as a ground-truth deal label.
Run on one day at a time: python scripts/audit_transaction_replay.py OLD.json NEW.json
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path


def sources(card):
    return {link["url"] for link in card["source_links"] if link.get("url")}


def index(rows):
    by_url = defaultdict(set)
    for i, row in enumerate(rows):
        for url in sources(row):
            by_url[url].add(i)
    return by_url


def compare(before, after):
    old = before["delivery_cards"]
    cards, events = after["delivery_cards"], after["events"]
    public, candidates = index(cards), index(events)
    coverage, missing = defaultdict(list), []
    for row in old:
        urls = sources(row)
        hits = sorted({i for url in urls for i in public[url]})
        for i in hits:
            coverage[i].append(row["title"])
        if not hits:
            retained = sorted({i for url in urls for i in candidates[url]})
            missing.append({"old_title": row["title"], "source": next((link["url"] for link in row["source_links"] if link.get("url")), ""),
                            "source_urls": sorted(urls),
                            "candidate_matches": [{"title": events[i]["title"], "status": events[i]["status"]}
                                                  for i in retained]})
    return {"before": len(old), "after": len(cards), "old_cards_with_source_in_public": len(old)-len(missing),
            "shared_public_destinations": [{"new_title": cards[i]["title"], "old_titles": titles}
                                           for i,titles in coverage.items() if len(titles) > 1],
            "old_cards_without_public_source_match": missing,
            "new_without_old_source": [r["title"] for i,r in enumerate(cards) if i not in coverage]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    before, after = (json.loads(path.read_text(encoding="utf8")) for path in (args.before, args.after))
    print(json.dumps(compare(before, after), ensure_ascii=False, indent=2))
