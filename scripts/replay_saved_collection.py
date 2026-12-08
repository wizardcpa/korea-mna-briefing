"""Replay archived collector input offline, without touching delivery state."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timedelta
import hashlib
import html
import json
from pathlib import Path
import re
import sys
import time
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from newsclipper.event_history import LEGACY_EVENT_IDS_BY_CURRENT_ID, record_sent_events
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.models import NewsItem
from newsclipper.filing_summaries import filing_terms
from newsclipper.share_exchange import _set_exchange_parties
from newsclipper.tender_terms import extract_tender_terms
from newsclipper.geography_evidence import (
    korean_transaction_target_operations, validated_geography_parties, validated_geography_subjects,
)
from newsclipper.pipeline import run_pipeline
from newsclipper.sources.title_recovery import (
    _is_completion, _is_public_article_url, _looks_truncated, _title_text, strip_publisher_suffix,
)
import newsclipper.pipeline as pipeline_module


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


ARCHIVED_FILING_ROWS = REPO / "scripts" / "replay_evidence" / "verified-filing-rows.json"
ARCHIVED_EXCHANGES = ARCHIVED_FILING_ROWS.with_name("verified-exchange-filings.json")
VERIFIED_TENDERS = REPO / "config" / "verified-tender-filings.json"


def restore_archived_exchange(filing: NewsItem, source: dict) -> bool:
    # Older archives retained the ratio but dropped the counterparty and
    # vertically merged correction rows. Only restore independently checked
    # fields for that exact issuer and receipt. Never register a global alias.
    meta = filing.metadata
    if not source or meta.get("corp_code") != source["corp_code"] or filing.url != source["source"]:
        return False
    issuer = source["issuer"]
    old = source["parent_in_table_9"]
    target = source["counterparty_in_table_2"]
    fields = meta.get("transaction_material_fields", {})
    ratio = fields.get("exchange_ratio", "")
    original = source["original"].split("rcpNo=")[-1]
    roles = meta.get("transaction_party_roles") or {}
    if (filing.title.partition(" - ")[0] != issuer or old not in ratio or target not in ratio
            or roles.get("buyer") not in ([issuer], [old])
            or roles.get("target") not in ([target], [issuer])
            or meta.get("dart_original_receipt_no") not in (None, "", original)):
        return False
    supplied = {row["item"]: row for row in source["changes"]}
    if all(change in (meta.get("dart_correction_changes") or []) for change in supplied.values()) and roles == {"buyer": [issuer], "target": [target]}:
        return False
    if any(change.get("item") in supplied and supplied[change["item"]] != change
           for change in meta.get("dart_correction_changes") or []):
        return False
    meta["dart_original_receipt_no"] = original
    _set_exchange_parties(filing, issuer, old, target)
    changes = list(meta.get("dart_correction_changes") or [])
    changes.extend(deepcopy(row) for row in source["changes"] if row not in changes)
    meta["dart_correction_changes"] = changes
    return True


def restore_archived_filing_terms(items, forms, exchanges, tenders):
    """Reparse verified rows omitted by earlier collectors, after saving the raw snapshot."""
    restored = []
    for item in items:
        meta = item.metadata
        if item.origin != "dart":
            continue
        receipt = str(meta.get("receipt_no", ""))
        if receipt in exchanges and "주식교환" in item.title and restore_archived_exchange(item, exchanges[receipt]):
            restored.append(receipt)
        if "dart_tender_terms" not in meta and "공개매수신고서" in item.title and receipt in tenders:
            tender = tenders[receipt]
            if item.url == tender["source"] and meta.get("corp_code") == tender["corp_code"]:
                terms = extract_tender_terms(tender["rows"])
                if terms.get("target") and terms["target"] == item.title.partition(" - ")[0]:
                    meta["dart_tender_terms"] = terms
                    restored.append(receipt)
        if "dart_filing_summary_terms" in meta:
            continue
        source = forms.get(receipt)
        issuer, _, name = item.title.partition(" - ")
        report = re.sub(r"\s+", "", name)
        fields = meta.get("transaction_material_fields")
        if (not source or not isinstance(fields, dict) or item.url != source["source"]
                or meta.get("corp_code") != source["corp_code"] or issuer != source["issuer"]
                or report != source["report"] or any(fields.get(k) != v for k, v in source["matches"].items())):
            continue
        if terms := filing_terms(source["rows"], report):
            meta["dart_filing_summary_terms"] = terms
            meta["dart_filing_summary_evidence"] = {
                "kind": "archived_verified_rows", "receipt_no": receipt, "source_url": source["source"],
                "rows": deepcopy(source["rows"]),
            }
            restored.append(receipt)
    return sorted(set(restored))


def state_snapshot():
    return {str(p): digest(p) for directory in (".briefing-state", ".delivery-receipts", ".sent-markers")
            for p in (REPO / directory).rglob("*") if p.is_file()}


def code_snapshot():
    paths = [p for directory in ("newsclipper", "config") for p in (REPO / directory).rglob("*")
             if p.is_file() and p.suffix in {".py", ".json"}]
    paths.extend((REPO / "scripts").glob("replay_*.py"))
    paths.extend(ARCHIVED_FILING_ROWS.parent.glob("*.json"))
    return {str(p): digest(p) for p in paths}


def value_digest(value):
    def encode(item):
        if is_dataclass(item):
            return asdict(item)
        if isinstance(item, datetime):
            return item.isoformat()
        if isinstance(item, set):
            return sorted(item, key=repr)
        return str(item)
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=encode).encode("utf-8")).hexdigest()


def recorded_entry(events, event_id):
    owners = [(key, entry) for key, entry in events.items()
              if key == event_id or event_id in entry.get("reviewed_history_aliases", [])]
    if len(owners) != 1:
        raise AssertionError(f"Delivery must resolve to exactly one recorded entry: {event_id}")
    return owners[0]


def prior_sent_facts(initial_events, event_id, recorded_id, recorded_urls):
    """Recognize existing sent facts carried by an explicit historical ID map.

    Old receipts may predate URL provenance. Only the reviewed static map and
    actual prior sent facts count; observations and similarly named events do
    not authorize a new fact in the simulated delivery ledger.
    """
    owners = {recorded_id, event_id, *LEGACY_EVENT_IDS_BY_CURRENT_ID.get(event_id, ())}
    facts = set()
    for key, entry in initial_events.items():
        if key in owners or recorded_urls.intersection(entry.get("observed_url_hashes", [])):
            facts.update(entry.get("facts", []))
    return facts


def _validate_archive_clocks(audit, collection, briefing, kind):
    clocks = (
        (audit.get("collection_started_at"), collection.get("collection_started_at")),
        (audit.get("collection_cutoff_at"), briefing.get("collection_cutoff_at")),
        (audit.get("generated_at"), briefing.get("generated_at")),
    )
    if any(not actual or not expected or datetime.fromisoformat(actual) != datetime.fromisoformat(expected)
           for actual, expected in clocks):
        raise ValueError(f"{kind} evidence does not belong to this archived collection")


def archived_title_recoveries(audit, collection, briefing):
    """Read recorded publisher evidence from the matching collection audit.

    A final briefing title alone is insufficient. The archived metadata must
    establish the original title, accepted source field and same article URL.
    No archive classification, company or deal fact is reused.
    """
    _validate_archive_clocks(audit, collection, briefing, "Title recovery")
    allowed = {"same_url_observation": {"title"}, "publisher_page": {"og:title", "twitter:title", "title"}}
    evidence = {}
    conflicts = set()
    rejected = 0
    for row in audit.get("items", []):
        recovery = row.get("title_recovery")
        if not isinstance(recovery, dict):
            continue
        original, restored = recovery.get("original_title"), recovery.get("recovered_title")
        source_url = recovery.get("evidence_url")
        row_url = row.get("url")
        if (recovery.get("status") != "recovered"
            or not isinstance(recovery.get("source_field"), str)
            or recovery.get("source_field") not in allowed.get(str(recovery.get("method")), set())
            or not all(isinstance(value, str) and value.strip() for value in (original, restored, source_url, row_url))
            or not _is_public_article_url(source_url) or not _is_public_article_url(row_url)
            or canonical_article_url_key(source_url) != canonical_article_url_key(row_url)
            or _title_text(str(row.get("title", ""))) != _title_text(restored)
            or not _looks_truncated(original)
            or not _is_completion(original, restored, archived_publisher_title=recovery.get("method") == "publisher_page")):
            rejected += 1
            continue
        key = (canonical_article_url_key(row_url), _title_text(original))
        if key in evidence and evidence[key]["recovered_title"] != recovery["recovered_title"]:
            conflicts.add(key)
        evidence[key] = deepcopy(recovery)
    for key in conflicts:
        evidence.pop(key, None)
    return evidence, {"accepted_recoveries": len(evidence), "rejected_records": rejected, "conflicting_recoveries": len(conflicts)}


def restore_archived_titles(items, evidence, *, evidence_path, evidence_sha256):
    """Apply only to a still-truncated matching raw observation, in memory."""
    restored = Counter()
    for item in items:
        key = (canonical_article_url_key(item.url), _title_text(item.title))
        recovery = evidence.get(key)
        if not recovery or not _looks_truncated(item.title):
            continue
        item.title = _title_text(recovery["recovered_title"])
        if recovery.get("method") == "publisher_page":
            # Older archives kept the publisher's site label in the title.
            item.title = strip_publisher_suffix(item.title, recovery["original_title"])
        item.metadata["title_recovery"] = deepcopy(recovery)
        item.metadata["replay_title_evidence"] = {
            "kind": "archived_title_recovery", "path": str(evidence_path), "sha256": evidence_sha256,
        }
        restored[recovery["method"]] += 1
    return dict(restored)


def _geography_conflicts(parties):
    countries = {}
    for party in parties:
        key = (party["role"], "".join(party["canonical_name"].split()).casefold())
        countries.setdefault(key, set()).add(party["country"])
    return any(len(values) > 1 for values in countries.values())


def archived_geography_evidence(audit, collection, briefing):
    """Index saved evidence, never saved country labels or party assignments."""
    _validate_archive_clocks(audit, collection, briefing, "Geography")
    cutoff = datetime.fromisoformat(briefing["collection_cutoff_at"]).astimezone(pipeline_module.KST).date()
    evidence, conflicts = {}, set()
    rejected = 0
    for row in audit.get("items", []):
        saved = row.get("geography_evidence")
        if not isinstance(saved, dict):
            continue
        url, title = row.get("url"), row.get("title")
        try:
            saved_day = date.fromisoformat(saved.get("as_of", ""))
        except (ValueError, TypeError):
            saved_day = None
        if (saved.get("schema_version") != 1 or saved_day != cutoff
                or not isinstance(url, str) or not _is_public_article_url(url)
                or not isinstance(title, str) or not _title_text(title)
                or not isinstance(saved.get("parties"), list)):
            rejected += 1
            continue
        key = (canonical_article_url_key(url), _title_text(title))
        accepted = []
        for party in saved["parties"]:
            if (not isinstance(party, dict) or not all(isinstance(party.get(field), str)
                    and party[field].strip() for field in
                    ("role", "name", "canonical_name", "country", "source_url", "checked_at"))):
                rejected += 1
                continue
            try:
                checked = date.fromisoformat(party["checked_at"])
            except ValueError:
                rejected += 1
                continue
            if checked > cutoff or not _is_public_article_url(party["source_url"]):
                rejected += 1
                continue
            if party not in accepted:
                accepted.append(deepcopy(party))
        if not accepted:
            continue
        merged = evidence.setdefault(key, {"schema_version": 1, "as_of": saved_day.isoformat(), "parties": []})
        merged["parties"].extend(party for party in accepted if party not in merged["parties"])
        if _geography_conflicts(merged["parties"]):
            conflicts.add(key)
    # Keep potentially contradictory rows for current-party validation. A
    # valid contradiction must survive into taxonomy as unknown, while an
    # invalid/expired row must not veto otherwise supported country evidence.
    return evidence, {"accepted_items": len(evidence), "accepted_records": sum(len(v["parties"]) for v in evidence.values()),
        "rejected_records": rejected, "conflicting_items": len(conflicts)}


def restore_archived_geographies(items, evidence, *, as_of, evidence_path, evidence_sha256):
    """Validate archived rows against freshly classified parties, in memory."""
    applied, records, rejected, conflicts, urls = 0, 0, 0, 0, []
    for classified in items:
        item = classified.item
        key = (canonical_article_url_key(item.url), _title_text(item.title))
        saved = evidence.get(key)
        if not saved:
            continue
        if classified.geography != "unknown" and not any(
            row.get("verification_method") == "official_registry_api" for row in saved["parties"]
        ):
            continue
        # Only current classification binds roles. The archived audit's
        # company lists, taxonomy and section are deliberately never copied.
        probe = deepcopy(item)
        probe.metadata["geography_evidence"] = deepcopy(saved)
        probe.metadata["geography_evidence"]["as_of"] = as_of.date().isoformat()
        valid = validated_geography_parties(probe)
        rejected += len(saved["parties"]) - len(valid)
        current = validated_geography_parties(item)
        merged = current + [party for party in valid if party not in current]
        if _geography_conflicts(merged):
            conflicts += 1
            # Do not silently prefer today's registry/snippet over a valid
            # archived source. Taxonomy sees both and keeps geography unknown.
        if not valid:
            continue
        restored = {"schema_version": 1, "as_of": as_of.date().isoformat(), "parties": merged}
        current_operations = [
            row for row in korean_transaction_target_operations(item)
            if row in item.metadata.get("geography_evidence", {}).get("operations", [])
        ]
        if current_operations:
            restored["operations"] = deepcopy(current_operations)
        # Replacing party evidence must not erase independently verified
        # headline-company proof used by overseas eligibility. Revalidate at
        # this replay's cutoff rather than trusting the current record's clock.
        subject_probe = deepcopy(item)
        if not isinstance(subject_probe.metadata.get("geography_evidence"), dict):
            subject_probe.metadata["geography_evidence"] = {}
        subject_probe.metadata.setdefault("geography_evidence", {})["as_of"] = as_of.date().isoformat()
        current_subjects = validated_geography_subjects(subject_probe)
        if current_subjects:
            restored["subjects"] = deepcopy(current_subjects)
        if item.metadata.get("geography_evidence") == restored:
            continue
        item.metadata["geography_evidence"] = restored
        item.metadata["replay_geography_evidence"] = {
            "kind": "archived_geography_evidence", "path": str(evidence_path), "sha256": evidence_sha256,
        }
        applied += 1
        records += len(valid)
        urls.append(key[0])
    return {"archived_applied_items": applied, "archived_applied_records": records,
        "archived_rejected_records": rejected, "archived_conflicting_items": conflicts,
        "archived_enriched_urls": urls}


def telegram_card_text_by_url(message):
    """Read the delivered text and its primary URL, excluding neighbouring cards."""
    cards = {}
    for block in re.split(r"\n\s*\n", message):
        start = re.search(r"(?m)^\d+\. <b>", block)
        if not start:
            continue
        block = block[start.start():]
        link = re.search(r'<a href="([^"]+)">원문 열기', block)
        if link:
            url = html.unescape(link[1])
            visible = html.unescape(re.sub(r"<[^>]+>", "", block))
            cards.setdefault(url, []).append("".join(visible.split()))
    return cards


def _card_message_matches(card, messages, pattern, *, required):
    # The primary URL, and not a related link or the same words on a
    # neighbouring card, binds the rendered text to this editorial claim.
    urls = {link["url"] for link in card.get("source_links", [])
            if link.get("article_id") == card.get("representative_article_id") and link.get("url")}
    texts = [text for url in urls for text in messages.get(url, [])]
    return len(texts) == 1 and bool(re.search(pattern, texts[0])) == required


def editorial_checks(golden, cards, events, event_facts, delivered_facts, newly_recorded, *, telegram=""):
    """Check independently specified editorial outcomes, including omissions."""
    checks = {}
    normalize = lambda value: "".join(str(value).split()).casefold()
    def group_matches_card(group, card):
        title = card.get("title", "")
        title_match = (
            any(term in title for term in group.get("title_contains_any", []))
            and all(term in title for term in group.get("title_contains_all", []))
        )
        source_urls = [card.get("url", ""), card.get("representative_url", "")]
        source_urls.extend(link.get("url", "") for link in card.get("source_links", []))
        source_match = any(
            fragment and fragment in url
            for fragment in group.get("match_source_urls", [])
            for url in source_urls if url
        )
        # A representative can legitimately omit the issuer's name. Its
        # independently reviewed source URL still identifies the card, while
        # event-type restrictions apply equally to either matching route.
        return (title_match or source_match) and (
            not group.get("match_event_types")
            or card.get("event_type") in group["match_event_types"]
        )
    messages = telegram_card_text_by_url(telegram)
    for group in golden.get("groups", []):
        name = group["name"]
        matches = [c for c in cards if group_matches_card(group, c)]
        for key in ("card_message_patterns", "card_message_forbidden_patterns"):
            for pattern in group.get(key, []):
                checks[f"{name}:{key}:{pattern}"] = all(
                    _card_message_matches(card, messages, pattern, required=key == "card_message_patterns")
                    for card in matches
                )
        if "card_count" in group:
            checks[name + ":card_count"] = len(matches) == group["card_count"]
        if "max_card_count" in group:
            checks[name + ":max_card_count"] = len(matches) <= group["max_card_count"]
        if group.get("candidate_source_urls"):
            candidates = [e for e in events if any(fragment in link.get("url", "")
                for fragment in group["candidate_source_urls"] for link in e.get("source_links", []))]
            checks[name + ":candidate_preserved"] = bool(candidates) and all(
                any(fragment in link.get("url", "") for e in candidates for link in e.get("source_links", []))
                for fragment in group["candidate_source_urls"])
            if "candidate_status" in group:
                checks[name + ":candidate_history_status"] = bool(candidates) and all(
                    e.get("status") == group["candidate_status"] for e in candidates)
            if country := group.get("candidate_target_country"):
                checks[name + ":candidate_target_country"] = bool(candidates) and all(
                    (event.get("target_market") or {}).get("country") == country for event in candidates
                )
            if group.get("candidate_required_parties"):
                parties = {normalize(value) for value in group["candidate_required_parties"]}
                checks[name + ":candidate_subject"] = bool(candidates) and all(
                    parties.issubset({normalize(value) for value in e.get("transaction_parties", [])})
                    for e in candidates)
            if group.get("candidate_forbidden_facts"):
                checks[name + ":candidate_supported_facts"] = bool(candidates) and all(
                    not set(group["candidate_forbidden_facts"]).intersection(e.get("material_facts", []))
                    for e in candidates)
        for key, same in (("same_event_source_urls", True), ("separate_event_source_urls", False)):
            if group.get(key):
                owners = [{e["event_id"] for e in events
                           if any(fragment in link["url"] for link in e.get("source_links", []))}
                          for fragment in group[key]]
                checks[name + (":same_event_including_held" if same else ":separate_events_including_held")] = (
                    all(len(value) == 1 for value in owners)
                    and (all(value == owners[0] for value in owners) if same
                         else len(set.union(*owners)) == len(owners)))
        for field, key in (("public_section", "section"), ("story_role", "story_role")):
            if field in group:
                checks[name + ":" + key] = all(c.get(field) == group[field] for c in matches)
        if group.get("forbidden_statuses"):
            checks[name + ":supported_status"] = all(c.get("deal_status") not in group["forbidden_statuses"] for c in matches)
        if group.get("required_facts"):
            checks[name + ":required_facts"] = all(set(group["required_facts"]).issubset(event_facts.get(c["event_id"], [])) for c in matches)
        if group.get("required_delivered_facts"):
            checks[name + ":delivered_facts"] = all(
                set(group["required_delivered_facts"]).issubset(delivered_facts.get(c["event_id"], []))
                for c in matches
            )
        if group.get("title_must_contain"):
            checks[name + ":title_meaning_preserved"] = all(all(term in c["title"] for term in group["title_must_contain"]) for c in matches)
        if group.get("title_must_not_contain"):
            checks[name + ":no_title_noise"] = all(not any(term in c["title"] for term in group["title_must_not_contain"]) for c in matches)
        if group.get("forbidden_facts"):
            checks[name + ":supported_facts"] = all(
                not set(group["forbidden_facts"]).intersection(facts)
                for c in matches for facts in (event_facts.get(c["event_id"], []),
                    delivered_facts.get(c["event_id"], []), newly_recorded.get(c["event_id"], [])))
        for field in ("related_companies", "transaction_parties"):
            for prefix in ("required_", "forbidden_"):
                key = prefix + field
                if group.get(key):
                    required = {normalize(value) for value in group[key]}
                    checks[name + ":" + key] = all(
                        required.issubset({normalize(v) for v in c.get(field, [])}) if prefix == "required_"
                        else not required.intersection({normalize(v) for v in c.get(field, [])}) for c in matches)
        if group.get("metadata_must_contain"):
            checks[name + ":metadata_meaning_preserved"] = all(
                all(normalize(term) in normalize(" | ".join(c.get("display_metadata", [])))
                    for term in group["metadata_must_contain"]) for c in matches)
        if group.get("omit_amount"):
            checks[name + ":amount_omitted"] = all(
                not any(f.startswith(("price:", "amount:", "funding-target:")) for f in delivered_facts.get(c["event_id"], []))
                and not any("억" in value for value in c.get("display_metadata", [])) for c in matches)
    # These independent, human-reviewed constraints deliberately do not derive
    # correctness from the event IDs produced by the extraction being tested.
    forbidden_subjects = {normalize(v) for v in golden.get("forbidden_identity_subjects", [])}
    if forbidden_subjects:
        def has_valid_identity_subject(card):
            identity = card["event_id"]
            parts = identity.split(":")
            if any(part.startswith("executive-departure") for part in parts):
                # This typed identity has separate company and person slots.
                # Validate its shape before checking the company subject; a
                # person in the company slot must still fail the same guard.
                departure = re.fullmatch(
                    r"event:governance:(?P<company>[^:|]+):executive-departure:(?P<person>[가-힣]{2,4})",
                    identity,
                )
                if not departure or card.get("event_type") != "governance":
                    return False
                subject = normalize(departure["company"])
                return bool(subject) and subject not in forbidden_subjects
            return not forbidden_subjects.intersection(normalize(part) for part in parts[-1].split("|"))

        checks["no_non_entity_identity_subjects"] = all(
            has_valid_identity_subject(card) for card in cards
        )
    if golden.get("require_complete_delivery_titles"):
        from newsclipper.sources.title_recovery import is_truncated_title
        checks["complete_delivery_titles"] = all(
            not is_truncated_title(c["title"]) for c in cards
        )
    return checks


def simulated_receipt_briefing(delivered_events, delivered_facts):
    """Project the renderer's visible facts onto the actual events in published cards."""
    event_ids = list(dict.fromkeys(event["event_id"] for event in delivered_events))
    return {
        "event_ids": event_ids,
        "delivered_event_facts": {
            event_id: sorted(set(delivered_facts[event_id]))
            for event_id in event_ids if event_id in delivered_facts
        },
    }


def replay(input_path, sent_path, ledger_path, out, *, repeat=False, expectations=None, receipt_dir=None,
           title_evidence_path=None, history_as_of=None, collect_failures=False):
    input_path, sent_path, ledger_path, out = map(Path, (input_path, sent_path, ledger_path, out))
    out = out.resolve()
    protected = [input_path, sent_path, ledger_path, REPO / ".briefing-state/events-v1.json", REPO / ".delivery-receipts/latest.json"]
    if title_evidence_path is None:
        candidate = sent_path.parent / "collection_audit.json"
        title_evidence_path = candidate if candidate.is_file() else None
    if title_evidence_path is not None:
        title_evidence_path = Path(title_evidence_path).resolve()
        if not title_evidence_path.is_file():
            raise ValueError("Archived title evidence file does not exist")
        protected.append(title_evidence_path)
    if expectations:
        protected.append(Path(expectations))
    if receipt_dir is not None:
        receipt_dir = Path(receipt_dir).resolve()
        if not receipt_dir.is_dir():
            raise ValueError("Receipt evidence directory does not exist")
        protected.extend(receipt_dir.rglob("*.json"))
    if any(p.resolve().is_relative_to(out) for p in protected):
        raise ValueError("Replay output must not contain original inputs or operational state")
    for directory in (REPO / ".briefing-state", REPO / ".delivery-receipts", REPO / ".sent-markers"):
        if out.is_relative_to(directory.resolve()):
            raise ValueError("Replay output cannot be a delivery-state directory")
    evidence_files = (ARCHIVED_FILING_ROWS, ARCHIVED_EXCHANGES, VERIFIED_TENDERS)
    protected.extend(evidence_files)
    forms, exchanges, tenders = [json.loads(path.read_text(encoding="utf-8")) for path in evidence_files]
    restored_filings = set()
    before = {str(p): digest(p) for p in protected if p.exists()}
    code_before = code_snapshot()
    state_before = state_snapshot()
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    sent = json.loads(sent_path.read_text(encoding="utf-8"))
    title_evidence, title_evidence_review = {}, {"status": "not_available"}
    geography_evidence, geography_evidence_review = {}, {"status": "not_available"}
    target_evidence = []
    if title_evidence_path is not None:
        audit = json.loads(title_evidence_path.read_text(encoding="utf-8"))
        title_evidence, title_evidence_review = archived_title_recoveries(
            audit, payload, sent,
        )
        title_evidence_review.update(status="validated_archive", path=str(title_evidence_path), sha256=digest(title_evidence_path))
        geography_evidence, geography_evidence_review = archived_geography_evidence(audit, payload, sent)
        geography_evidence_review.update(status="validated_archive", path=str(title_evidence_path), sha256=digest(title_evidence_path))
        statuses = audit.get("source_statuses")
        review = statuses.get("target_market_recheck") if isinstance(statuses, dict) else None
        if isinstance(review, dict) and isinstance(review.get("retrieved_evidence"), list):
            target_evidence = review["retrieved_evidence"]
    start = datetime.fromisoformat(payload["collection_started_at"])
    cutoff = datetime.fromisoformat(sent["collection_cutoff_at"])
    generated = datetime.fromisoformat(sent["generated_at"])
    if history_as_of is not None and (history_as_of.tzinfo is None or history_as_of < cutoff):
        raise ValueError("History comparison time must be timezone-aware and no earlier than the saved cutoff")
    comparison_time = history_as_of or cutoff
    simulation_timestamp = max(generated, comparison_time)
    out.mkdir(parents=True, exist_ok=True)
    comparison = out / "comparison-ledger.json"
    comparison.write_bytes(ledger_path.read_bytes())
    ticks = iter((start, cutoff))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(ticks, generated).astimezone(tz)

    class HistoryClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return comparison_time.astimezone(tz)

    def samples():
        return [NewsItem(
            title=row["title"], url=row["url"], source=row["source"],
            published_at=datetime.fromisoformat(row["published_at"]) if row.get("published_at") else None,
            raw_snippet=row.get("raw_snippet", ""), origin=row.get("origin", "news_search"),
            metadata=deepcopy(row.get("metadata", {})),
        ) for row in payload["items"]]

    def forbidden(*args, **kwargs):
        raise AssertionError("Offline replay attempted a network call or delivery")

    stage_times = []
    preflight_cache = {}
    recovery_runs = []
    geography_runs = []
    with ExitStack() as stack:
        stack.enter_context(patch("newsclipper.pipeline.sample_items", side_effect=samples))
        stack.enter_context(patch("newsclipper.pipeline.datetime", Clock))
        stack.enter_context(patch("newsclipper.event_history.datetime", HistoryClock))
        original_recovery = pipeline_module.recover_article_titles
        def offline_recovery(items, **kwargs):
            # Run the current same-URL observation logic first. Replay archived
            # publisher reads only afterwards, never as fabricated raw input.
            kwargs["allow_network"] = False
            restored_filings.update(restore_archived_filing_terms(items, forms, exchanges, tenders))
            stats = original_recovery(items, **kwargs)
            archived = restore_archived_titles(items, title_evidence,
                evidence_path=title_evidence_path, evidence_sha256=title_evidence_review.get("sha256", ""))
            stats["archived_recovered_items"] = sum(archived.values())
            stats["archived_recovery_methods"] = archived
            stats["recovered_items"] += sum(archived.values())
            recovery_runs.append({"archived_recovered_items": sum(archived.values()), "methods": archived})
            return stats
        stack.enter_context(patch("newsclipper.pipeline.recover_article_titles", side_effect=offline_recovery))
        original_geography = pipeline_module.enrich_unknown_geographies
        def offline_geography(items, **kwargs):
            # This hook runs after raw input was snapshotted and classified.
            # The pipeline observes the metadata change and reclassifies it.
            before_geography = {id(item.item): deepcopy(item.item.metadata.get("geography_evidence")) for item in items}
            kwargs.update(allow_network=False, cache_path=None)
            stats = original_geography(items, **kwargs)
            archived = restore_archived_geographies(items, geography_evidence,
                as_of=kwargs["as_of"], evidence_path=title_evidence_path,
                evidence_sha256=geography_evidence_review.get("sha256", ""))
            stats.update(archived)
            stats["enriched"] = sum(before_geography[id(item.item)] != item.item.metadata.get("geography_evidence") for item in items)
            stats["enriched_urls"] = list(dict.fromkeys(stats.get("enriched_urls", []) + archived["archived_enriched_urls"]))
            geography_runs.append({**archived, "requests": stats.get("requests", 0)})
            return stats
        stack.enter_context(patch("newsclipper.pipeline.enrich_unknown_geographies", side_effect=offline_geography))
        original_target_recheck = pipeline_module.recheck_publication_target_markets
        def offline_target_recheck(*args, **kwargs):
            return original_target_recheck(*args, **dict(kwargs, allow_network=False, cache_path=None,
                                                         archived_evidence=target_evidence))
        stack.enter_context(patch("newsclipper.pipeline.recheck_publication_target_markets", side_effect=offline_target_recheck))
        for target in (
            "urllib.request.urlopen", "urllib.request.OpenerDirector.open",
            "socket.socket.connect", "socket.socket.connect_ex",
            "newsclipper.senders.telegram.send_telegram_message",
            "newsclipper.senders.email_sender.send_email_message",
            "newsclipper.delivery_receipt.write_telegram_delivery_receipt",
        ):
            stack.enter_context(patch(target, side_effect=forbidden))
        for name in ("_coalesce_recent_canonical_items", "run_daily_preflight", "evaluate_event_history", "run_pre_send_quality_gate", "select_telegram_delivery_event_ids"):
            fn = getattr(pipeline_module, name)
            def traced(*args, _name=name, _fn=fn, **kwargs):
                if _name == "evaluate_event_history":
                    kwargs["as_of"] = comparison_time
                    if receipt_dir is not None:
                        kwargs["receipt_dir"] = receipt_dir
                print(f"Starting {_name}", flush=True)
                began = time.monotonic()
                signature = value_digest((args, kwargs)) if _name == "run_daily_preflight" else None
                sources = code_snapshot() if signature else None
                reused = bool(signature and signature == preflight_cache.get("signature") and sources == preflight_cache.get("sources"))
                result = deepcopy(preflight_cache["result"]) if reused else _fn(*args, **kwargs)
                if signature and not reused and sources == code_snapshot():
                    preflight_cache.update(signature=signature, sources=sources, result=deepcopy(result))
                stage_times.append({"stage": _name, "seconds": round(time.monotonic() - began, 3), "reused_identical_preflight": reused, **({"input_sha256": signature} if signature else {})})
                print(f"Finished {_name}: {stage_times[-1]['seconds']}s", flush=True)
                return result
            stack.enter_context(patch(f"newsclipper.pipeline.{name}", side_effect=traced))
        briefing, paths = run_pipeline("sample", out / "preview", since_hours=int(payload["lookback_hours"]), event_ledger_path=comparison)
        assert comparison.read_bytes() == ledger_path.read_bytes(), "Generation changed the comparison ledger"
        simulation = out / "simulation-only-ledger.json"
        simulation.write_bytes(ledger_path.read_bytes())
        record_sent_events(briefing, simulation, recorded_at=simulation_timestamp)
        second_cards = None
        if repeat:
            ticks = iter((start, cutoff))
            comparison_time = simulation_timestamp + timedelta(seconds=1)
            simulated_hash = digest(simulation)
            second, second_paths = run_pipeline("sample", out / "repeat-preview", since_hours=int(payload["lookback_hours"]), event_ledger_path=simulation)
            second_cards = json.loads(second_paths["json"].read_text(encoding="utf-8"))["delivery_cards"]
            assert digest(simulation) == simulated_hash, "Repeat generation changed simulated history"
    data = json.loads(paths["json"].read_text(encoding="utf-8"))
    cards = data["delivery_cards"]
    delivered_events = [event for card in cards for event in card.get("transaction_events", [card])]
    checks = {
        "protected_files_unchanged": all(digest(Path(p)) == sha for p, sha in before.items()),
        "all_operational_state_unchanged": state_snapshot() == state_before,
        "source_unchanged_during_replay": code_snapshot() == code_before,
        "unique_event_ids": len(delivered_events) == len({c["event_id"] for c in delivered_events}),
    }
    initial_events = json.loads(ledger_path.read_text(encoding="utf-8"))["events"]
    simulated_events = json.loads(simulation.read_text(encoding="utf-8"))["events"]
    unexpected = []
    newly_recorded_by_event = {}
    for card in delivered_events:
        event_id = card["event_id"]
        recorded_id, recorded = recorded_entry(simulated_events, event_id)
        recorded_urls = set(recorded.get("observed_url_hashes", []))
        # Historical facts can move with a corrected ID. Account for their
        # exact source URLs, never accept an arbitrary current hidden fact.
        previous = prior_sent_facts(initial_events, event_id, recorded_id, recorded_urls)
        newly_recorded = set(recorded.get("facts", [])) - previous
        newly_recorded_by_event[event_id] = newly_recorded
        extra = newly_recorded - set((briefing.delivered_event_facts or {}).get(event_id, []))
        if extra:
            unexpected.append({"event_id": event_id, "facts": sorted(extra)})
    checks["no_unexpected_new_sent_facts"] = not unexpected
    if repeat:
        checks["same_input_after_simulated_delivery_has_no_cards"] = not second_cards
    text = paths["telegram"].read_text(encoding="utf-8")
    if expectations:
        golden = json.loads(Path(expectations).read_text(encoding="utf-8"))
        checks.update(editorial_checks(golden, cards, data["events"], briefing.event_facts,
                                      briefing.delivered_event_facts or {}, newly_recorded_by_event, telegram=text))
        # Captions and follow-up links can still assert a withdrawn decision
        # or an unsupported price even when the primary card facts are clean.
        visible = " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())
        for term in golden.get("message_must_contain", []):
            checks["visible_required:" + term] = term in visible
        for term in golden.get("message_must_not_contain", []):
            checks["visible_forbidden:" + term] = term not in visible
    (out / "telegram-preview.html").write_text('<!doctype html><meta charset="utf-8"><title>M&A 미리보기</title><main style="max-width:850px;margin:36px auto;padding:24px;white-space:pre-wrap;font:16px/1.7 system-ui;overflow-wrap:anywhere">' + text + '</main>', encoding="utf-8")
    result = {
        "mode": "offline_saved_collection_replay", "input": str(input_path), "input_sha256": digest(input_path),
        "baseline_sha256": digest(ledger_path), "source_sha256": code_before,
        "history_comparison_as_of": (history_as_of or cutoff).isoformat(),
        "simulated_at": simulation_timestamp.isoformat(),
        "receipt_briefing": simulated_receipt_briefing(delivered_events, briefing.delivered_event_facts or {}),
        "repeat_history_comparison_as_of": comparison_time.isoformat() if repeat else None,
        "source_item_count": len(payload["items"]), "card_count": len(cards),
        "archived_filing_evidence": {"sources": {p.name: digest(p) for p in evidence_files}, "receipts": sorted(restored_filings)},
        "archived_title_evidence": {**title_evidence_review, "replay_runs": recovery_runs},
        "archived_geography_evidence": {**geography_evidence_review, "replay_runs": geography_runs},
        "section_counts": dict(Counter(c["public_section"] for c in cards)),
        "checks": checks, "repeat_cards": second_cards, "stage_times": stage_times,
        "unexpected_new_sent_facts": unexpected,
        "repeat_scope": "History, quality, selection and rendering rerun. Preflight can reuse only an isolated deep copy when all arguments and complete source/config/script hashes match; otherwise it executes again.",
        "cards": [{"title": c["title"], "event_id": c["event_id"], "facts": briefing.event_facts.get(c["event_id"], [])} for c in cards],
    }
    write_json(out / "verification.json", result)
    print(json.dumps({k: result[k] for k in ("card_count", "section_counts", "checks")}, ensure_ascii=False, indent=2), flush=True)
    if not collect_failures and not all(checks.values()):
        raise SystemExit("Replay verification failed; inspect verification.json")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--briefing", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--expectations", type=Path)
    parser.add_argument("--receipts", type=Path, help="Read-only prior delivery receipt evidence")
    parser.add_argument("--title-evidence", type=Path, help="Read-only matching collection audit; defaults to the briefing's sibling collection_audit.json")
    parser.add_argument("--history-as-of", type=datetime.fromisoformat, help="Later comparison clock for already-delivered history; original collection and title evidence stay unchanged")
    args = parser.parse_args()
    replay(args.input, args.briefing, args.ledger, args.out, repeat=args.repeat, expectations=args.expectations, receipt_dir=args.receipts, title_evidence_path=args.title_evidence, history_as_of=args.history_as_of)
