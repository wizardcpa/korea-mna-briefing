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
from newsclipper.event_history import history_event_id
from newsclipper.models import Briefing
from newsclipper.renderers import display_cluster_section, public_cluster_section, write_outputs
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
                             "watch": [held[i] for i in choices["watch"]], "restored": []}
                    del audit["reason"]
                    if choices["holds"]:
                        result = _render_review(draft, source, outputs, audit)
                    info = audit
        except Exception as exc:
            # No payloads, remote errors or credentials in Actions logs.
            info["error"] = type(exc).__name__
        result.source_statuses["morning_review"] = info
        print("Morning review:", info["decision"], info.get("reason", ""),
              "held", len(info.get("holds", [])), "watch", len(info.get("watch", [])), flush=True)
        return result


def _render_review(draft: Briefing, source: dict, outputs: dict[str, Path], audit: dict) -> Briefing:
    """Only refill seats from previously eligible overflow. Render all text locally."""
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
    # Restore only existing candidates which passed every gate and lost a place
    # solely to the overall length limit. Never override overseas or quality caps.
    overflow = {e["event_id"] for e in selection["excluded_events"] if e["reason"] == "total_cap"}
    slots = max(0, min(len(dropped), selection.get("total_limit", 0) - len(result.display_event_ids)))
    restored = [c for c in audit["watch"] if c["restorable"] and c["event_id"] in overflow][:slots]
    extra = {c["event_id"] for c in restored}
    if extra:
        result.display_event_ids.extend(c["event_id"] for c in restored)
        selected = [c for c in result.delivery_clusters if history_event_id(c) in result.display_event_ids]
        selection["excluded_events"] = [e for e in selection["excluded_events"] if e["event_id"] not in extra]
        selection["omitted_by_section"] = dict(Counter(
            e["public_section"] for e in selection["excluded_events"]
            if e["reason"] in {"section_cap", "overseas_cap", "total_cap"}
        ))
    audit["restored"] = [c["id"] for c in restored]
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
        preflight["telegram_section_policy_excluded_count"] -= len(extra)
    # Work on an isolated copy, including the renderer's mutable delivery facts.
    # Refuse presentation regrouping that would lose/change another card.
    with TemporaryDirectory(dir=outputs["json"].parent) as temp:
        staged = write_outputs(result, Path(temp))
        after = json.loads(staged["json"].read_text(encoding="utf-8"))
        expected = [c for c in cards if c["event_id"] not in dropped]
        retained = [c for c in after["delivery_cards"] if c["event_id"] not in extra]
        refilled = [c["event_id"] for c in after["delivery_cards"] if c["event_id"] in extra]
        if (retained != expected or sorted(refilled) != sorted(extra)
                or {k: v for k, v in result.delivered_event_facts.items() if k not in extra}
                != {k: v for k, v in draft.delivered_event_facts.items() if k not in dropped}
                or set(result.delivered_event_facts) != set(result.display_event_ids)):
            raise ValueError("Re-render changed retained content")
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
