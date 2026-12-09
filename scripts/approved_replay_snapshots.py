"""Compare an individual historical morning with its versioned editorial reference."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import html
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.pipeline import KST
from scripts.replay_saved_collection import replay, write_json


REFERENCE_DIR = ROOT / "tests" / "fixtures" / "approved_briefings"
TERM_FAMILIES = ("status:", "stage:", "price:", "amount:", "funding-target:", "condition:",
                 "stake-ratio:", "round:", "round-tranche:")


def _visible(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", markup)).split())


def _public_cards(message):
    # A numbered card may immediately follow its section header. Primary
    # original links are unrelated to follow-up/previous-briefing links.
    cards = {}
    section = None
    for block in re.split(r"\n\s*\n", message):
        header = re.search(r"(?m)^<b>\[([^\n]+?)\]</b>$", block)
        if header:
            section = html.unescape(header[1])
        start = re.search(r"(?m)^\d+\. <b>", block)
        if not start:
            continue
        lines = block[start.start():].splitlines()
        primary = re.search(r'<a href="([^"]+)">원문 열기', block)
        if not section or not primary:
            raise ValueError(f"Missing section or original link for {lines[0]}")
        url = canonical_article_url_key(html.unescape(primary[1]))
        if url in cards:
            raise ValueError(f"Two public cards share an original link: {url}")
        card = {
            "section": section,
            "headline": re.sub(r"^\d+\. ", "", _visible(lines[0])),
        }
        notes = []
        references = []
        for line in lines[1:]:
            links = re.findall(r'<a href="([^"]+)">([^<]*)</a>', line)
            if links:
                for target, caption in links:
                    label = _visible(caption)
                    if label == "추가 보도":
                        card["additional_link"] = html.unescape(target)
                        continue
                    if label == "원문 열기 ↗":
                        continue
                    references.append([_visible(line.split("<a ", 1)[0]), label, html.unescape(target)])
            else:
                notes.append(_visible(line))
        if notes:
            card["notes"] = notes
        if references:
            card["references"] = references
        cards[url] = card
    return cards


def snapshot(day, report, briefing, message):
    """Snapshot authenticated replay inputs, source membership and reader-facing claims."""
    if datetime.fromisoformat(briefing["collection_cutoff_at"]).astimezone(KST).date().isoformat() != day:
        raise ValueError("Briefing cutoff does not match snapshot date")
    rendered = _public_cards(message)
    cards = []
    for row in briefing["delivery_cards"]:
        primary_links = {link["url"] for link in row["source_links"]
                         if link["article_id"] == row["representative_article_id"]}
        if len(primary_links) != 1:
            raise ValueError(f"Ambiguous primary source for {row['title']}")
        primary = primary_links.pop()
        key = canonical_article_url_key(primary)
        if key not in rendered:
            raise ValueError(f"Cannot identify rendered card for {primary}")
        card = rendered.pop(key)
        if card["section"] != row["public_section"]:
            raise ValueError(f"JSON section differs from the public message for {primary}")
        # These source URLs are independent of generated deal IDs. Include
        # every clustered source, even if Telegram shows one additional link.
        other = sorted({link["url"] for link in row["source_links"]
                        if canonical_article_url_key(link["url"]) != key})
        event_ids = sorted({row["event_id"], *row.get("event_ids", []),
                            *(leg["event_id"] for leg in row.get("transaction_events", []))})
        cards.append({
            "event_id": row["event_id"], **({"event_ids": event_ids} if len(event_ids) > 1 else {}),
            "source": primary, **({"also": other} if other else {}), **card,
            "stage": row["stage"], "deal_status": row["deal_status"],
            "terms": sorted({fact for leg in row.get("transaction_events", [row])
                             for fact in leg.get("material_facts", []) if fact.startswith(TERM_FAMILIES)}),
        })
    if rendered:
        raise ValueError("Telegram contains cards missing from the structured briefing")
    return {
        "schema_version": 1, "date": day, "input_sha256": report["input_sha256"],
        "history_sha256": report["baseline_sha256"], "cards": cards,
    }


def _index(cards):
    index = defaultdict(set)
    for i, card in enumerate(cards):
        for url in [card["source"], *card.get("also", [])]:
            index[canonical_article_url_key(url)].add(i)
    return index


def compare(approved, current):
    if approved.get("schema_version") != 1 or current.get("schema_version") != 1:
        raise ValueError("Unsupported snapshot format")
    if any(approved.get(key) != current.get(key) for key in ("date", "input_sha256", "history_sha256")):
        raise ValueError("Snapshot date, archived input, or pre-send history differs from the reference")
    old, new = approved["cards"], current["cards"]
    old_index, new_index = _index(old), _index(new)
    edges = set()
    for url in old_index.keys() & new_index.keys():
        # Reused contextual links in two groups cannot establish their
        # identity. A split or merge can still span several distinct sources.
        if len(old_index[url]) == 1 or len(new_index[url]) == 1:
            edges.update((i, j) for i in old_index[url] for j in new_index[url])
    for i, left in enumerate(old):
        for j, right in enumerate(new):
            if canonical_article_url_key(left["source"]) == canonical_article_url_key(right["source"]):
                edges.add((i, j))
    outgoing, incoming = defaultdict(set), defaultdict(set)
    for i, j in edges:
        outgoing[i].add(j)
        incoming[j].add(i)

    differences = []
    def issue(kind, before, after, fields=None):
        change = {"kind": kind, "before": [[old[i]["headline"], old[i]["source"]] for i in sorted(before)],
                  "after": [[new[i]["headline"], new[i]["source"]] for i in sorted(after)]}
        if fields:
            change["fields"] = fields
        differences.append(change)

    for i, left in enumerate(old):
        matches = outgoing[i]
        if not matches:
            issue("missing", [i], [])
        elif len(matches) > 1:
            issue("split", [i], matches)
        else:
            j = next(iter(matches))
            if len(incoming[j]) == 1:
                right = new[j]
                fields = {key: {"before": left.get(key), "after": right.get(key)}
                          for key in ("section", "headline", "stage", "deal_status", "terms", "notes", "references", "event_id", "event_ids")
                          if left.get(key) != right.get(key)}
                if canonical_article_url_key(left["source"]) != canonical_article_url_key(right["source"]):
                    fields["primary_source"] = {"before": left["source"], "after": right["source"]}
                if canonical_article_url_key(left.get("additional_link", "")) != canonical_article_url_key(right.get("additional_link", "")):
                    fields["additional_link"] = {"before": left.get("additional_link"), "after": right.get("additional_link")}
                previous_urls, current_urls = _source_keys(left), _source_keys(right)
                if previous_urls != current_urls:
                    fields["source_membership"] = {
                        "removed": sorted(previous_urls - current_urls),
                        "added": sorted(current_urls - previous_urls),
                    }
                if fields:
                    issue("changed", [i], [j], fields)
    for j in range(len(new)):
        if not incoming[j]:
            issue("added", [], [j])
        elif len(incoming[j]) > 1:
            issue("merged", incoming[j], [j])
    return differences


def _source_keys(card):
    return {canonical_article_url_key(url) for url in [card["source"], *card.get("also", [])]}


def _same_card(left, right):
    # Apply the same URL normalization to specifically diagnosed exceptions.
    def canonical(card):
        values = {k: v for k, v in card.items() if k not in {"source", "also", "additional_link"}}
        return values, canonical_article_url_key(card["source"]), canonical_article_url_key(card.get("additional_link", "")), _source_keys(card)
    return canonical(left) == canonical(right)


def review_differences(reference, proposed):
    """Keep independently diagnosed historical errors visible and reversible."""
    current = list(proposed["cards"])
    reviewed = list(reference["cards"])
    known = []
    for issue in reference.get("known_issues", []):
        decision = {"kind": issue["kind"], "source": issue["source"], "reason": issue["reason"]}
        key = canonical_article_url_key(issue["source"])
        matches = [card for card in current if key in _source_keys(card)]
        if issue["kind"] == "missing":
            # Restoring this independently reviewed, previously dispatched card
            # is safe. Additional claims or new source groups require review.
            state = "still_missing"
            if len(matches) == 1 and _same_card(issue["expected_card"], matches[0]):
                current.remove(matches[0])
                state = "restored"
            elif matches:
                state = "changed_review_needed"
        elif issue["kind"] in {"incomplete_headline", "incorrect_claim"}:
            state = "still_present"
            if len(matches) == 1:
                card = matches[0]
                anchor = next((old for old in reviewed if canonical_article_url_key(old["source"]) == key), None)
                if anchor is None:
                    raise ValueError("Missing source for reviewed correction")
                # Apply only complete, source-supported replacements of named
                # fields. Ordinary comparison still checks all other fields.
                for replacement in issue["accepted_corrections"]:
                    if all(card.get(field) == value for field, value in replacement.items()):
                        reviewed[reviewed.index(anchor)] = {**anchor, **replacement}
                        state = "corrected"
                        break
        elif issue["kind"] in {"false_positive", "duplicate"}:
            original = issue["observed_card"]
            if key not in _source_keys(original):
                raise ValueError("Known issue does not match its recorded source")
            # Only the precisely recorded error is tolerated. A new article,
            # price, section, or source group still goes through review.
            exact = next((card for card in matches if _same_card(card, original)), None)
            if exact is not None:
                current.remove(exact)
                state = "still_present"
            elif not matches:
                state = "removed"
            elif (issue["kind"] == "duplicate" and len(matches) == 1
                  and canonical_article_url_key(issue["same_deal_source"]) in _source_keys(matches[0])):
                state = "combined"
                keep = canonical_article_url_key(issue["same_deal_source"])
                anchor = next((old for old in reviewed if canonical_article_url_key(old["source"]) == keep), None)
                if anchor:
                    merged_urls = _source_keys(matches[0]) & _source_keys(original)
                    already = _source_keys(anchor)
                    extras = [url for url in [original["source"], *original.get("also", [])]
                              if canonical_article_url_key(url) in merged_urls - already]
                    reviewed[reviewed.index(anchor)] = {**anchor, "also": [*anchor.get("also", []), *extras]}
            else:
                state = "changed_review_needed"
        else:
            raise ValueError(f"Unknown historical review decision: {issue['kind']}")
        if issue.get("resolution_required") and state in {"still_present", "still_missing"}:
            state = "recurred"
        known.append({**decision, "status": state})
    changes = compare({**reference, "cards": reviewed}, {**proposed, "cards": current})
    for item in known:
        if item["status"] in {"changed_review_needed", "recurred"}:
            change_kind = "known_issue_recurred" if item["status"] == "recurred" else "known_issue_changed"
            changes.append({"kind": change_kind, "source": item["source"], "reason": item["reason"]})
    return changes, known


def validate_review(reference):
    review = reference.get("review", {})
    if (not re.fullmatch(r"[0-9a-f]{40}", str(review.get("reference_commit", "")))
            or not re.fullmatch(r"[0-9a-f]{64}", str(review.get("reference_telegram_sha256", "")))
            or not str(review.get("reason", "")).strip()):
        raise ValueError("The proposed snapshot needs an explicit editorial review and its reference revision/digest")


def check_date(day, entry, output, receipts, root=REFERENCE_DIR):
    # The same archived collection can have a different output in a rolling
    # simulation. Here each replay starts with the day's real pre-send ledger.
    expected = root / (day + ".json")
    report = replay(entry["input"], entry["briefing"], entry["ledger"], output, receipt_dir=receipts,
                    collect_failures=True)
    preview = output / "preview"
    message = (preview / "telegram.txt").read_text(encoding="utf-8")
    proposed = snapshot(day, report, json.loads((preview / "briefing.json").read_text()), message)
    write_json(output / "proposed-snapshot.json", proposed)
    changes = None
    actual_delivery_diff = None
    known = []
    if expected.exists():
        reference = json.loads(expected.read_text())
        validate_review(reference)
        changes, known = review_differences(reference, proposed)
        status = "changed" if changes else "matched"
    else:
        original = Path(entry["briefing"])
        actual = snapshot(day, report, json.loads(original.read_text()),
                          original.with_name("telegram.txt").read_text(encoding="utf-8"))
        actual_delivery_diff = compare(actual, proposed)
        status = "review_required"
    failed = [name for name, ok in report["checks"].items() if not ok]
    result = {"date": day, "status": status, "changes": changes, "runtime_failures": failed,
              "input_sha256": report["input_sha256"], "history_sha256": report["baseline_sha256"]}
    result["known_issues"] = known
    result["proposed_telegram_sha256"] = sha256(message.encode("utf-8")).hexdigest()
    if actual_delivery_diff is not None:
        result["compared_to_actual_dispatch"] = actual_delivery_diff
    write_json(output / "snapshot-diff.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--receipts", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    entries = json.loads(args.manifest.read_text())
    failed = []
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            print("|발송일|기준 비교|미검토 차이|알려진 미해결|확인된 해결|실행 검증 실패|"
                  "\n|---|---|---:|---:|---:|---:|", file=summary)
    pending_reference = []
    if not entries:
        raise SystemExit("Empty archive manifest")
    for entry in entries:
        day = entry["date"]
        destination = args.out / day
        try:
            result = check_date(day, entry, destination, args.receipts)
        except (ValueError, FileNotFoundError) as exc:
            destination.mkdir(parents=True, exist_ok=True)
            result = {"date": day, "status": "invalid_reference_or_input", "reason": str(exc),
                      "changes": None, "runtime_failures": []}
            write_json(destination / "snapshot-diff.json", result)
        # A morning without a reviewed reference (normally the newest, the
        # holdout) is compared with what was actually sent. That difference
        # is reported for review but cannot fail the check: no reference
        # exists to say which side is right.
        differences = result["changes"] or result.get("compared_to_actual_dispatch") or []
        print(f"{day} {result['status']} ({len(differences)} differences)"
              f" {result.get('reason', '')}", flush=True)
        decisions = result.get("known_issues", [])
        unresolved = sum(item["status"] in {"still_present", "still_missing", "changed_review_needed", "recurred"}
                         for item in decisions)
        if decisions:
            print(f"{day} historical editorial findings: {unresolved} unresolved, "
                  f"{len(decisions) - unresolved} resolved", flush=True)
        label = result["status"] + {(True, True): " (홀드아웃·실제 발송 대비)", (True, False): " (실제 발송 대비)",
                                    (False, True): " (홀드아웃)"}.get(
            (result["status"] == "review_required", bool(entry.get("holdout"))), "")
        if summary_path:
            with open(summary_path, "a", encoding="utf-8") as summary:
                print(f"|{day}|{label}|{len(differences)}|"
                      f"{unresolved}|{len(decisions) - unresolved}|{len(result['runtime_failures'])}|", file=summary)
        if result["status"] == "review_required" and not result["runtime_failures"]:
            pending_reference.append(day)
        elif result["status"] != "matched" or result["runtime_failures"]:
            failed.append(day)
    if pending_reference:
        print("No reviewed reference yet (compared with the actual dispatch): " + ", ".join(pending_reference), flush=True)
    if failed:
        raise SystemExit("Snapshot review required for " + ", ".join(failed))


if __name__ == "__main__":
    main()
