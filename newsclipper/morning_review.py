"""One live collection and sender, with an optional, bounded editorial round trip."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, time
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from newsclipper.business_calendar import KST
from newsclipper.delivery_audit import delivery_pair_audit, duplicate_card_pairs, flag_checks
from newsclipper.event_history import history_event_id
from newsclipper.models import Briefing
from newsclipper.quality_gate import location_review_only, run_pre_send_quality_gate
from newsclipper.target_market import bind_reviewed_location
from newsclipper.renderers import (
    _overseas_selection_scope, display_cluster_section, public_cluster_section,
    select_telegram_delivery_event_ids, write_outputs,
)
from newsclipper.review_choices import parse_choices
from newsclipper.review_exchange import publish_request, read_result
from newsclipper.review_packet import build_packet

REVIEW_CUTOFF = time(8, 33, 30)
SEND_TIME = time(8, 35)


def _now() -> datetime:
    return datetime.now(KST)


def _wait_until(target: datetime) -> None:
    remaining = (target - _now()).total_seconds()
    if remaining > 0:
        sleep(remaining)


@dataclass(frozen=True)
class MorningReview:
    day: date
    run_id: str
    attempt: str
    receipts: Path

    @classmethod
    def for_workflow(cls, receipts: Path) -> MorningReview | None:
        now = _now()
        # The usual trigger is an external workflow_dispatch at 08:10 KST.
        # Leave afternoon/manual recovery runs immediate.
        if (os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch"
                or os.getenv("GITHUB_REF") != "refs/heads/main"
                or not time(8, 10) <= now.time() < SEND_TIME):
            return None
        return cls(now.date(), os.getenv("GITHUB_RUN_ID", ""), os.getenv("GITHUB_RUN_ATTEMPT", ""), receipts)

    @property
    def deadline(self) -> datetime:
        return datetime.combine(self.day, SEND_TIME, tzinfo=KST)

    def wait_to_send(self) -> None:
        _wait_until(self.deadline)
        if _now().date() != self.day:
            raise RuntimeError("Refusing to send a previous day's draft")

    @property
    def review_cutoff(self) -> datetime:
        return datetime.combine(self.day, REVIEW_CUTOFF, tzinfo=KST)

    def _collect(self, packet: dict) -> bytes | None:
        publish_request(packet)
        print("Review packet ready. Preparing delivery for 08:35 KST.", flush=True)
        # Give the editor time to work, then reserve 90 s for a checked re-render.
        _wait_until(datetime.combine(self.day, time(8, 30), tzinfo=KST))
        while _now() < self.review_cutoff:
            try:
                raw = read_result(packet["result_path"])
            except RuntimeError:
                raw = None
            if raw is not None:
                return raw if _now() < self.review_cutoff else None
            sleep(min(30.0, max(0.0, (self.review_cutoff - _now()).total_seconds())))
        return None

    def review(self, draft: Briefing, outputs: dict[str, Path]) -> Briefing:
        """Keep the already-rendered draft intact on any editorial failure."""
        info = {"date": str(self.day), "run_id": self.run_id, "attempt": self.attempt,
                "decision": "fallback", "reason": "window_closed"}
        result = draft
        try:
            if _now() < self.review_cutoff and draft.generated_at_kst.date() == self.day:
                info["reason"] = "packet_failed"
                source = json.loads(outputs["json"].read_text(encoding="utf-8"))
                packet = build_packet(
                    source, run_id=self.run_id, attempt=self.attempt, prior_receipts=self.receipts,
                    quality_review=draft.quality_review,
                    telegram_blocks=draft.telegram_blocks,
                    snippets={row.item.url: row.item.raw_snippet for row in draft.items},
                    published={row.item.url: row.item.published_at for row in draft.items},
                )
                info.update(digest=packet["digest"], reason="exchange_failed",
                            cards_reviewable=len(packet["cards"]), suggestions=len(packet["options"]))
                raw = self._collect(packet)
                if raw is None:
                    info["reason"] = "no_result"
                else:
                    info["reason"] = "invalid_result"
                    choices = parse_choices(raw, packet, source["delivery_cards"])
                    info["reason"] = "render_failed"
                    held = {c["id"]: c for c in packet["held"]}
                    audit = {**info, "decision": "reviewed", "holds": choices["holds"],
                             "flags": choices["flags"], "rejected": choices["rejected"],
                             "rejection_codes": choices["rejection_codes"],
                             "watch": [held[i] for i in choices["watch"]], "restored": []}
                    del audit["reason"]
                    dropped = {source["delivery_cards"][h["id"] - 1]["event_id"] for h in choices["holds"]}
                    try:
                        cleared = _recheck_locations(draft, audit["watch"])
                    except Exception as exc:
                        # A failed optional lookup must not undo independent edits.
                        audit["recheck_error"] = type(exc).__name__
                        cleared = set()
                    audit["location_cleared"] = [c["id"] for c in audit["watch"] if c["event_id"] in cleared]
                    audit["restored"], audit["watch_unrestored"] = _refill(draft, audit["watch"], dropped, cleared)
                    if choices["holds"] or audit["restored"]:
                        try:
                            result = _render_review(draft, source, outputs, audit)
                        except _RetainedContentChanged:
                            # A restored story can coalesce with a protected
                            # card. Keep independently approved holds if safe.
                            if not (choices["holds"] and audit["restored"]) or _now() >= self.review_cutoff:
                                raise
                            audit["watch_unrestored"].extend(
                                {"id": i, "code": "render_conflict"} for i in audit["restored"])
                            audit["restored"] = []
                            result = _render_review(draft, source, outputs, audit)
                    info = audit
        except Exception as exc:
            # No payloads, remote errors or credentials in Actions logs.
            info["error"] = type(exc).__name__
        # Audit the actual render, including protected cards and fallback drafts.
        pair_audit = delivery_pair_audit(outputs.get("json"))
        result.source_statuses["delivery_pair_audit"] = pair_audit
        if info["decision"] == "reviewed":
            # Only inspect what survived the verified render. Do not treat
            # reciprocal suggestions or warnings on removed cards as leftovers.
            try:
                final = packet
                if info["holds"] or info["restored"]:
                    final = build_packet(
                        json.loads(outputs["json"].read_text(encoding="utf-8")),
                        run_id=self.run_id, attempt=self.attempt,
                        telegram_blocks=result.telegram_blocks,
                        snippets={row.item.url: row.item.raw_snippet for row in result.items},
                        published={row.item.url: row.item.published_at for row in result.items},
                    )
                info["final_check"] = _final_check(packet, final, info, pair_audit.get("duplicate_pairs", []))
                info["flag_checks"] = flag_checks(packet, final, info["flags"], info["final_check"])
            except Exception as exc:
                # Auditing must never undo an already verified file swap.
                info["final_check"] = {"error": type(exc).__name__}
        result.source_statuses["morning_review"] = info
        print("Morning review:", info["decision"], info.get("reason", ""),
              "held", len(info.get("holds", [])), "watch", len(info.get("watch", [])), flush=True)
        return result


def _final_check(original, final, audit, delivery_pairs=None):
    """Report pairs in the original request's ID space, including restored cards."""
    ids = {c["event_id"]: c["id"] for c in original["cards"] + original["held"]}
    remaining = {c["id"]: ids[c["event_id"]] for c in final["cards"]}
    pairs = {tuple(sorted((remaining[o["id"]], remaining[o["keep"]])))
             for o in final["options"] if o["reason"] == "duplicate"}
    if delivery_pairs is None:
        delivery_pairs = duplicate_card_pairs(final["cards"])
    # Delivery positions are independent of any IDs carried over by a packet.
    by_position = dict(enumerate(remaining.values(), 1))
    pairs.update(tuple(sorted((by_position[left], by_position[right]))) for left, right in delivery_pairs)
    flags = sorted(f["id"] for f in audit["flags"]
                   if f["reason"] == "duplicate" and f["id"] in remaining.values())
    return {"cards": len(remaining), "duplicate_pairs": [list(pair) for pair in sorted(pairs)],
            "duplicate_flags": flags}


def _recheck_locations(draft, watch):
    """A watch ID requests verification. It cannot supply evidence or waive a gate."""
    retry = {e["event_id"] for e in draft.quality_review
             if not e.get("duplicate_of") and location_review_only(e.get("reason_codes"))}
    requested = {w["event_id"] for w in watch if w.get("recheckable") and w["event_id"] in retry
                 and draft.event_statuses.get(w["event_id"]) in {"new", "updated"}}
    receipts = draft.source_statuses.get("target_market_recheck", {}).get("retrieved_evidence", [])
    if not requested or not receipts:
        return set()
    # Compare with every cluster including unchanged ones, without letting
    # secondary validation change the primary draft or overwrite its facts.
    clusters = deepcopy(draft.delivery_clusters)
    cutoff = draft.collection_cutoff_at_kst
    proven = [event_id for c in clusters if (event_id := history_event_id(c)) in requested
              and bind_reviewed_location(c, receipts, cutoff)]
    if not proven:
        return set()
    start = draft.source_statuses.get("collection_window", {}).get("lower_bound")
    gate = run_pre_send_quality_gate(clusters, selected_event_ids=proven, event_facts=draft.event_facts,
                                    as_of=cutoff, window_start=datetime.fromisoformat(start) if start else None)
    if not gate.public_event_ids:
        return set()
    selected = select_telegram_delivery_event_ids(
        clusters, display_event_ids=gate.public_event_ids, event_statuses=draft.event_statuses,
        event_fact_deltas=draft.event_fact_deltas)
    return set(selected).intersection(proven)


def _refill(draft, watch, dropped, cleared=frozenset()):
    """Use verified overflow and rechecked candidates within both delivery caps."""
    if not watch:
        return [], []
    selection = draft.source_statuses["selection"]
    overflow = {e["event_id"]: e["reason"] for e in selection["excluded_events"]}
    blocked = {e["event_id"] for e in draft.quality_review}
    remaining = set(draft.display_event_ids or ()) - dropped
    slots = selection.get("total_limit", 0) - len(remaining)
    candidates = {row["event_id"] for row in watch if row["restorable"]} | cleared
    foreign = set()
    if candidates and slots > 0:
        relevant = candidates | remaining | dropped
        foreign = {event_id for c in deepcopy(draft.delivery_clusters or ())
                   if (event_id := history_event_id(c)) in relevant and _overseas_selection_scope(c)}
    foreign_slots = selection.get("overseas_limit", 0) - len(foreign & remaining)
    restored, skipped = [], []
    for row in watch:
        event_id = row["event_id"]
        reason = overflow.get(event_id)
        if event_id in blocked and event_id not in cleared:
            code = "quality_review"
        elif (draft.event_statuses.get(event_id) in {"observed", "unchanged"}
              or row.get("reason") in {"observed", "unchanged", "no_visible_material_delta"}):
            code = "no_new_event"
        elif event_id in remaining or event_id in dropped:
            code = "already_considered"
        elif event_id not in cleared and (not row["restorable"] or reason not in {"total_cap", "overseas_cap"}):
            code = "not_approved_overflow"
        elif slots <= 0:
            code = "no_total_slot"
        elif reason == "overseas_cap" and event_id not in foreign:
            code = "no_overseas_slot"
        elif event_id in foreign and foreign_slots <= 0:
            code = "no_overseas_slot"
        else:
            restored.append(row["id"])
            remaining.add(event_id)
            slots -= 1
            if event_id in foreign:
                foreign_slots -= 1
            continue
        skipped.append({"id": row["id"], "code": code})
    return restored, skipped


class _RetainedContentChanged(ValueError):
    """The staged render changed an unrelated card or its delivery facts."""


def _unchanged_blocks(draft, result, retained):
    # Section-local numbering shifts after an edit. Check everything else,
    # including prices outside bold titles, supporting text and source links.
    for card in retained:
        key = card["event_id"]
        old = draft.telegram_blocks.get(key, ())
        new = result.telegram_blocks.get(key, ())
        if old != new and not (old and new and old[0].partition(". ")[1] and
                               old[0].partition(". ")[2] == new[0].partition(". ")[2]
                               and old[1:] == new[1:]):
            return False
    return True


def _render_review(draft: Briefing, source: dict, outputs: dict[str, Path], audit: dict) -> Briefing:
    """Render approved edits locally and check the complete output before replacing it."""
    cards = source["delivery_cards"]
    dropped = {cards[h["id"] - 1]["event_id"]: h["reason"] for h in audit["holds"]}
    original = set(draft.display_event_ids or ())
    if not dropped.keys() < original:
        raise ValueError("Invalid reviewed subset")
    result = deepcopy(draft)
    result.display_event_ids = [i for i in draft.display_event_ids if i not in dropped]
    selected = [c for c in result.delivery_clusters if history_event_id(c) in result.display_event_ids]
    statuses = result.source_statuses
    selection = statuses["selection"]
    restored = [c for c in audit["watch"] if c["id"] in audit["restored"]]
    extra = {c["event_id"] for c in restored}
    if extra:
        result.display_event_ids.extend(c["event_id"] for c in restored)
        selected = [c for c in result.delivery_clusters if history_event_id(c) in result.display_event_ids]
        selection["excluded_events"] = [e for e in selection["excluded_events"] if e["event_id"] not in extra]
        selection["omitted_by_section"] = dict(Counter(
            e["public_section"] for e in selection["excluded_events"]
            if e["reason"] in {"section_cap", "overseas_cap", "total_cap"}
        ))
    statuses["morning_review"] = audit
    for card in cards:
        if card["event_id"] in dropped:
            selection["excluded_events"].append({
                "event_id": card["event_id"], "reason": "editorial_hold",
                "editorial_reason": dropped[card["event_id"]], "title": card["title"],
                "public_section": card["public_section"],
            })
    selection["exclusion_reason_counts"] = dict(Counter(e["reason"] for e in selection["excluded_events"]))
    selection["selected_by_section"] = dict(Counter(map(public_cluster_section, selected)))
    preflight = statuses["preflight"]
    preflight["telegram_delivery_selected_count"] = len(result.display_event_ids)
    preflight["telegram_selected_section_counts"] = dict(Counter(map(display_cluster_section, selected)))
    preflight["telegram_post_quality_visibility_excluded_count"] += len(dropped)
    if extra:
        from_overflow = sum(r["id"] not in audit.get("location_cleared", ()) for r in restored)
        preflight["telegram_section_policy_excluded_count"] -= from_overflow
        preflight["telegram_quality_recovered_count"] = len(extra) - from_overflow
        result.quality_review = [r for r in result.quality_review if r["event_id"] not in extra]
    # Work on an isolated copy, including the renderer's mutable delivery facts.
    # Refuse presentation regrouping that would lose/change another card.
    with TemporaryDirectory(dir=outputs["json"].parent) as temp:
        staged = write_outputs(result, Path(temp))
        after = json.loads(staged["json"].read_text(encoding="utf-8"))
        expected = [c for c in cards if c["event_id"] not in dropped]
        retained = [c for c in after["delivery_cards"] if c["event_id"] not in extra]
        refilled = [c["event_id"] for c in after["delivery_cards"] if c["event_id"] in extra]
        if (retained != expected or sorted(refilled) != sorted(extra)
                or not _unchanged_blocks(draft, result, retained)
                or {k: v for k, v in result.delivered_event_facts.items() if k not in extra}
                != {k: v for k, v in draft.delivered_event_facts.items() if k not in dropped}
                or set(result.delivered_event_facts) != set(result.display_event_ids)):
            raise _RetainedContentChanged("Re-render changed retained content")
        # Telegram is swapped last. Roll back any earlier archive replacements
        # if a file operation fails before delivery.
        originals = {k: outputs[k].read_bytes() for k in staged}
        replaced = []
        try:
            for key in ("json", "html", "markdown", "telegram"):
                staged[key].replace(outputs[key])
                replaced.append(key)
        except OSError:
            for key in replaced:
                outputs[key].write_bytes(originals[key])
            raise
    return result
