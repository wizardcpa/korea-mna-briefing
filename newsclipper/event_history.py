from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from newsclipper.entity_identity import legacy_acronym_event_ids
from newsclipper.issues import (
    ALIAS_ACTION_OVERRIDES,
    IssueCluster,
    cluster_event_id,
    cluster_items,
    entity_identity_context,
    entity_name_variants,
)
from newsclipper.models import Briefing, ClassifiedItem


LEDGER_VERSION = 1
FACTS_SCHEMA_VERSION = 2
KST = timezone(timedelta(hours=9))
EVENT_REUSE_AFTER = timedelta(days=120)
SEED_HYDRATION_WINDOW = timedelta(hours=36)
LEADING_COUNTERPARTY_RE = re.compile(
    r"^\s*(?:\[[^\]]+\]\s*)?(?P<party>[가-힣A-Za-z0-9&.㈜ ]{2,40})\s*[,，]"
)
FUNDING_ACTION_RE = re.compile(r"(?:투자\s*유치|투자를\s*유치|투자유치)", flags=re.IGNORECASE)
FUNDING_AMOUNT_RE = re.compile(
    r"(?<!\d)(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>조|억|만)?\s*(?P<currency>원|달러)",
    flags=re.IGNORECASE,
)
FUNDING_BARE_WON_RE = re.compile(
    r"(?<!\d)(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>조|억|만)"
    r"(?=\s*(?:원\s*)?(?:규모\s*)?(?:투자|시리즈|조달))",
    flags=re.IGNORECASE,
)
FUNDING_MATERIAL_CONTEXT_RE = re.compile(
    r"(?:투자\s*유치(?:액)?|유치액|자금\s*조달(?:액)?|조달액|펀딩|"
    r"투자액|투자금|시리즈\s*[a-e]|series\s*[a-e]|프리\s*[a-e]|"
    r"pre-?\s*[a-e]|시드|seed|라운드|round|증액)",
    flags=re.IGNORECASE,
)
FUNDING_BACKGROUND_AMOUNT_RE = re.compile(
    r"(?:기업\s*가치|밸류에이션|매출(?:액)?|영업\s*이익|순이익|거래액|"
    r"시가\s*총액|자산|부채|적자|흑자|주당|주가|공모가)",
    flags=re.IGNORECASE,
)
FUNDING_AMOUNT_CONTEXT_DISTANCE = 32
AMBIGUOUS_FUNDING_SUBJECTS = {
    "ai",
    "기업",
    "대기업",
    "벤처",
    "삼성",
    "스타트업",
    "시장",
    "정부",
    "중소기업",
    "투자",
    "한국",
}
TRUSTED_DEAL_ACTIONS = {
    "acquisition",
    "control-transfer",
    "failed-deal",
    "merger",
    "regulatory",
    "sale-process",
    "strategic-stake",
    "take-private",
}

# Event identity became stricter after the 2026-07-22 delivery.  These aliases
# connect the malformed IDs already persisted by that run to their corrected
# identities.  The mapping is deliberately one-way: once a corrected event is
# observed, record_sent_events carries the original first/last-sent history
# forward without making the old parser output authoritative again.
LEGACY_EVENT_IDS_BY_CURRENT_ID: dict[str, tuple[str, ...]] = {
    "event:alias:sk실트론매각|acquisition": (
        "event:ownership-transfer:7개월",
        "event:ownership-transfer:sk실트론",
    ),
    "event:alias:cj제일제당전분당매각|acquisition": (
        "event:article:cf67646c97c44b9f80ff0476",
        "event:ownership-transfer:분할",
    ),
    "event:alias:sk하이닉스키옥시아지분관측|strategic-stake": (
        "event:ownership-transfer:키옥시아",
    ),
    "event:alias:sk하이닉스키옥시아인수관측|acquisition": (
        "event:deal:sk하이닉스|키옥시아|acquisition",
    ),
    "event:alias:토스토스페이먼츠합병|merger": (
        "event:deal:비바리퍼블리카|채권|merger",
        "event:article:184934c5ef8a83477d25b456",
    ),
    "event:alias:bnkjb합병|merger": (
        "event:alias:bnkjb합병반대|shareholder-activism",
        "event:deal:jb|지방금융|failed-deal",
        "event:deal:bnk|jb|failed-deal",
    ),
    "event:alias:fifa월드컵자회사|strategic-stake": (
        "event:ownership-transfer:fifa",
        "event:ownership-transfer:민간",
    ),
    "event:alias:이지스두산타워|acquisition": (
        "event:article:512e58dac748b8e7b225a131",
    ),
    "event:alias:알에프텍에코볼트합병|merger": (
        "event:article:0a89bec311241f031afa149d",
        "event:article:ae324cbc2319ae0b45387580",
    ),
    "event:alias:삼성바이오폴리펩타이드|acquisition": (
        "event:ownership-transfer:인수와",
    ),
    "event:ownership-transfer:가비아": (
        "event:ownership-transfer:끌어들여",
        "event:ownership-transfer:상폐",
        "event:ownership-transfer:맥쿼리",
    ),
    "event:alias:테일러메이드매각|acquisition": (
        "event:deal:엔트라다파트너스|테일러메이드|acquisition",
        "event:deal:큰손|테일러메이드|acquisition",
    ),
    "event:deal:파라택시스이더리움|파라택시스코리아|merger": (
        "event:deal:파라택시스이더리움주|파라택시스코리아|merger",
    ),
    "event:funding:바드림:round:pre-a": (
        "event:funding:액스벤처스:round:pre-a",
    ),
    "event:funding:그린다:round:pre-a": (
        "event:funding:블루포인트파트너스:round:pre-a",
    ),
    "event:alias:gs건설서초타워|acquisition": (
        "event:deal:에스원|젠스타메이트|acquisition",
    ),
    "event:alias:템퍼스퍼스날리스|acquisition": (
        "event:deal:전격|퍼스날리스|acquisition",
    ),
    "event:alias:넷플릭스인터포지티브|acquisition": (
        "event:deal:넷플릭스|달러에|acquisition",
    ),
    "event:alias:인텔렉추얼데이터프론테오코리아|acquisition": (
        "event:deal:부상|코리아|acquisition",
    ),
    "event:alias:팍스톤씨엠디기술단|acquisition": (
        "event:deal:ibk캐피탈|ibk캐피탈팍스톤|acquisition",
    ),
    "event:alias:dl그룹카리플렉스|acquisition": (
        "event:deal:dl그룹|카리플렉스|acquisition",
    ),
    "event:capital-market:글로벌테크놀로지:ipo": (
        "event:article:900031d43682fd436b1692ed",
    ),
    "event:capital-market:넥스아이:ipo": (
        "event:article:4900af850d02b5452472bc78",
    ),
    "event:capital-market:덕산넵코어스:ipo": (
        "event:article:6d82647f4abae8933115e015",
    ),
    "event:capital-market:디티에스:ipo": (
        "event:article:0246f15ff0fd25460bbc427a",
        "event:article:726ce0f0620f8074010c83bb",
        "event:article:edc494381538fd625d70e69a",
        "event:article:2e759f8ef3d1c0cde7b58548",
    ),
    "event:capital-market:아델:ipo": (
        "event:article:8e40422fe50fbbbebb73b08d",
    ),
    "event:capital-market:에스에프씨:ipo": (
        "event:capital-market:sfc:ipo",
    ),
    # DART detail enrichment can be temporarily unavailable.  Preserve the
    # already-delivered filing even when the corrected parser falls back to
    # article identity, and cover the legal-suffix normalization when detail
    # extraction succeeds.
    "event:article:2a8f8c9adec04139edecca82": (
        "event:deal:우정바이오|콜마바이오텍주식회사|merger",
    ),
    "event:deal:우정바이오|콜마바이오텍|merger": (
        "event:deal:우정바이오|콜마바이오텍주식회사|merger",
    ),
    "event:deal:엠오디머티어리얼즈|우정바이오|merger": (
        "event:deal:우정바이오|콜마바이오텍주식회사|merger",
    ),
    "event:article:d21b68f03a7d0e6959d3def6": (
        "event:deal:대표이사|미래에셋|acquisition",
    ),
}


class EventLedgerError(RuntimeError):
    """Raised when the persisted event ledger cannot be trusted."""


def evaluate_event_history(
    items: list[ClassifiedItem],
    ledger_path: str | Path,
    *,
    as_of: datetime | None = None,
    clusters: list[IssueCluster] | None = None,
    fact_deltas: dict[str, list[str]] | None = None,
) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """Classify current transaction events as new, updated, or unchanged.

    Article titles, URLs, sources, and article counts are deliberately excluded
    from the material comparison.  A new publisher repeating an existing fact
    must not make yesterday's transaction look new again.
    """

    current_time = _as_kst(as_of or datetime.now(timezone.utc))
    ledger = load_event_ledger(ledger_path)
    previous_events = ledger.get("events", {})
    if not isinstance(previous_events, dict):
        raise EventLedgerError("Event ledger 'events' must be an object.")

    event_order: list[str] = []
    current_facts: dict[str, set[str]] = {}
    current_items: dict[str, list[ClassifiedItem]] = {}
    current_url_hashes: dict[str, set[str]] = {}
    observed_clusters = clusters if clusters is not None else cluster_items(items)
    for cluster in observed_clusters:
        event_id = history_event_id(cluster)
        if event_id not in current_facts:
            event_order.append(event_id)
            current_facts[event_id] = set()
            current_items[event_id] = []
            current_url_hashes[event_id] = set()
        current_facts[event_id].update(material_event_facts(cluster))
        current_items[event_id].extend(cluster.items)
        current_url_hashes[event_id].update(
            value
            for item in cluster.items
            if (value := event_url_hash(item.item.url))
        )

    previous_ids_by_url_hash = _recent_event_ids_by_url_hash(previous_events, current_time)

    statuses: dict[str, str] = {}
    display_event_ids: list[str] = []
    serialized_facts: dict[str, list[str]] = {}
    for event_id in event_order:
        facts = sorted(current_facts[event_id])
        serialized_facts[event_id] = facts
        previous_entries = _matching_previous_entries(
            event_id,
            current_url_hashes[event_id],
            previous_events,
            previous_ids_by_url_hash,
            current_time,
        )
        if not previous_entries:
            status = "new"
            additions = {
                fact for fact in facts if fact != "status:observed"
            }
        else:
            previous_facts = {
                str(value)
                for previous in previous_entries
                for value in previous.get("facts", [])
                if str(value).strip()
            }
            observed_fingerprints = {
                str(value)
                for previous in previous_entries
                for value in previous.get("observed_fingerprints", [])
                if str(value).strip()
            }
            for item in current_items[event_id]:
                fingerprint = _seed_item_fingerprint(item)
                if fingerprint and fingerprint in observed_fingerprints:
                    # The exact article was already recorded after a successful
                    # delivery.  Hydrate any parser-only fact changes so an ID
                    # refactor cannot turn the same article into an update.
                    previous_facts.update(material_event_facts([item]))
            for previous in previous_entries:
                if not _seed_hydration_is_allowed(previous, current_time):
                    continue
                seed_fingerprints = {
                    str(value)
                    for value in previous.get("seed_fingerprints", [])
                    if str(value).strip()
                }
                for item in current_items[event_id]:
                    if _seed_item_fingerprint(item) in seed_fingerprints:
                        previous_facts.update(material_event_facts([item]))
            facts_schema_is_outdated = any(
                _facts_schema_version(previous) < FACTS_SCHEMA_VERSION
                for previous in previous_entries
            )
            current_fingerprints = {
                value
                for item in current_items[event_id]
                if (value := _seed_item_fingerprint(item))
            }
            exact_articles_were_already_observed = bool(
                current_fingerprints
            ) and current_fingerprints.issubset(observed_fingerprints)
            schema_migration_matches_observation = any(
                current_url_hashes[event_id].intersection(
                    _entry_url_hashes(previous)
                )
                or current_fingerprints.intersection(
                    {
                        str(value)
                        for field in (
                            "observed_fingerprints",
                            "seed_fingerprints",
                        )
                        for value in previous.get(field, [])
                        if str(value).strip()
                    }
                )
                for previous in previous_entries
            )
            if facts_schema_is_outdated and schema_migration_matches_observation:
                # Taxonomy control facts were added after ledger v1 was
                # already in production.  Hydrate parser-only facts only when
                # URL/fingerprint provenance proves this is the same observed
                # article.  A genuinely new article disclosing control or a
                # signed contract must still surface as an update.
                previous_facts.update(
                    _facts_added_by_schema_v2(set(facts))
                )
            # A parser correction over the exact same URL/title set cannot
            # prove that a failed or completed transaction actually restarted.
            if (
                not exact_articles_were_already_observed
                and _is_new_generation(set(facts), previous_facts)
            ):
                status = "new"
                additions = {
                    fact for fact in facts if fact != "status:observed"
                }
            else:
                additions = _material_additions(set(facts), previous_facts)
                status = "updated" if additions else "unchanged"
        statuses[event_id] = status
        if fact_deltas is not None:
            fact_deltas[event_id] = sorted(additions)
        if status != "unchanged":
            display_event_ids.append(event_id)

    return display_event_ids, statuses, serialized_facts


def material_event_facts(cluster: IssueCluster | list[ClassifiedItem]) -> set[str]:
    items = cluster.items if isinstance(cluster, IssueCluster) else list(cluster)
    facts: set[str] = set()
    state_observations: list[tuple[datetime, int, str, bool]] = []
    event_id = cluster_event_id(items)
    is_funding_event = event_id.startswith("funding:") or (
        event_id.startswith("alias:") and event_id.endswith("|startup-funding")
    )
    ownership_subject = (
        event_id.removeprefix("event:ownership-transfer:")
        if event_id.startswith("event:ownership-transfer:")
        else ""
    )
    for index, classified in enumerate(items):
        item = classified.item
        headline_text = _normalize_material_text(item.title)
        text = _normalize_material_text(f"{item.title} {item.raw_snippet}")
        headline_status_facts = _status_facts(headline_text)
        if item.origin != "dart" and (
            headline_status_facts
            or classified.deal_status in {"process", "review", "rumor"}
        ):
            # A search snippet often recaps an older signed contract while the
            # current headline only reports review, bidding, or negotiation.
            # Do not promote that background phrase into a material update.
            item_status_facts = headline_status_facts
        else:
            item_status_facts = _status_facts(text)
        current_state = _classified_current_state(classified, text)
        # A reaction can quote words such as "철회", "취소" or "중단"
        # without establishing that the transaction itself ended.  Treat the
        # reaction role as a hard provenance boundary: a terminal fact must
        # come from a transaction/status article, not from an opponent's
        # demand or threat.
        if classified.story_role == "reaction":
            item_status_facts.difference_update(
                {"status:completed", "status:failed"}
            )
        else:
            # Search snippets routinely recap an older completion, failure, or
            # abandoned attempt.  The title-driven classifier resolves which
            # state the current article is reporting, so keep at most that
            # terminal state from this item.
            item_status_facts.difference_update(
                {"status:completed", "status:failed"}
            )
            if current_state in {"completed", "failed"}:
                item_status_facts.add(f"status:{current_state}")
        if current_state:
            state_observations.append(
                (
                    _published_state_time(item.published_at),
                    index,
                    current_state,
                    _is_current_process_headline(classified),
                )
            )
        facts.update(item_status_facts)
        facts.update(_round_facts(text))
        facts.update(_price_facts(text))
        if classified.control_effect in {
            "control_transfer",
            "business_transfer",
            "joint_control",
            "non_control",
        }:
            facts.add(f"control:{classified.control_effect}")
        if is_funding_event:
            # Round identity deliberately stays stable when a raise grows.
            # Keep the announced amount as a material fact so, for example,
            # a Series B increase from 70억 to 120억 is still surfaced.
            facts.update(
                _funding_material_amount_discriminators(
                    f"{item.title} {item.raw_snippet}"
                )
            )
        if item.origin == "dart":
            filing = _dart_filing_family(text)
            if filing:
                facts.add(f"filing:{filing}")
        if ownership_subject:
            counterparty = _leading_counterparty(item.title, ownership_subject)
            if counterparty:
                facts.add(f"party:{counterparty}")

    latest_state = _latest_material_event_state(state_observations)
    if not latest_state:
        if any(item.stage == "확정 딜/공시" for item in items):
            latest_state = "confirmed"
        elif any(item.stage == "진행 중 딜/매각설" for item in items):
            latest_state = "ongoing"

    facts.discard("stage:confirmed")
    facts.discard("stage:ongoing")
    if latest_state in {"completed", "confirmed"}:
        facts.add("stage:confirmed")
    elif latest_state == "ongoing":
        facts.add("stage:ongoing")

    facts = _reconcile_current_event_facts(
        facts,
        current_state=latest_state,
    )
    return facts or {"status:observed"}


def _classified_current_state(
    classified: ClassifiedItem,
    normalized_text: str,
) -> str:
    """Return the state asserted by this article, excluding reactions."""

    if classified.story_role == "reaction":
        return ""
    if (
        classified.stage == "딜 무산/후속"
        and _has_actual_failed_status(normalized_text)
    ):
        return "failed"
    if classified.deal_status == "completed":
        return "completed"
    if classified.deal_status == "failed":
        return "failed"
    if (
        classified.deal_status in {"process", "review", "rumor"}
        and classified.stage == "진행 중 딜/매각설"
    ):
        return "ongoing"
    if classified.deal_status in {"signed", "announced"}:
        if classified.stage == "확정 딜/공시":
            return "confirmed"
        if classified.stage == "진행 중 딜/매각설":
            return "ongoing"
    # Legacy seeds and a few tests predate structured deal status.  Preserve
    # their material title/snippet transitions only when the structured status
    # is genuinely unavailable; live-classified process articles never take
    # this fallback, so stale snippets cannot override the current headline.
    terminal_facts = _status_facts(normalized_text).intersection(
        {"status:completed", "status:failed"}
    )
    if len(terminal_facts) == 1:
        return next(iter(terminal_facts)).removeprefix("status:")
    if classified.stage == "진행 중 딜/매각설":
        return "ongoing"
    if classified.stage == "확정 딜/공시":
        return "confirmed"
    return ""


def _published_state_time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_explicit_restart_headline(classified: ClassifiedItem) -> bool:
    if classified.stage != "진행 중 딜/매각설":
        return False
    title = _normalize_material_text(classified.item.title)
    return any(
        term in title
        for term in (
            "재추진",
            "다시추진",
            "재매각",
            "협상재개",
            "입찰재개",
            "새원매자",
        )
    )


def _is_current_process_headline(classified: ClassifiedItem) -> bool:
    """Return whether an ongoing headline can supersede an older terminal state.

    Publication time alone is not enough: search results can publish a recap
    after a closing or cancellation.  Require a present-tense transaction
    milestone in the headline, and reject explicit retrospective framing.
    """

    if classified.stage != "진행 중 딜/매각설":
        return False
    if _is_explicit_restart_headline(classified):
        return True

    title = _normalize_material_text(classified.item.title)
    retrospective_terms = (
        "과정재조명",
        "재조명",
        "과거보도",
        "과거기사",
        "당시",
        "회고",
        "되짚",
        "비하인드",
        "전말",
    )
    if any(term in title for term in retrospective_terms):
        return False

    current_process_terms = (
        "매각추진",
        "인수추진",
        "매각착수",
        "인수검토",
        "매각검토",
        "우선협상대상자선정",
        "우협선정",
        "본입찰",
        "예비입찰",
        "실사착수",
        "협상중",
    )
    return any(term in title for term in current_process_terms)


def _latest_material_event_state(
    observations: list[tuple[datetime, int, str, bool]],
) -> str:
    if not observations:
        return ""

    terminal = [
        value
        for value in observations
        if value[2] in {"completed", "failed"}
    ]
    if not terminal:
        return max(observations, key=lambda value: (value[0], value[1]))[2]

    latest_terminal = max(terminal, key=lambda value: (value[0], value[1]))
    later_current_processes = [
        value
        for value in observations
        if value[2] == "ongoing"
        and value[3]
        and (value[0], value[1]) > (latest_terminal[0], latest_terminal[1])
    ]
    if later_current_processes:
        return max(
            later_current_processes,
            key=lambda value: (value[0], value[1]),
        )[2]
    # Process articles often repeat an older milestone after a closing or
    # cancellation.  Only a current-tense process headline may supersede it.
    return latest_terminal[2]


def _reconcile_current_event_facts(
    facts: set[str],
    *,
    current_state: str = "",
) -> set[str]:
    """Remove mutually exclusive current-state facts from one event card.

    Event history compares the facts visible in the current cluster.  Earlier
    process milestones remain useful until a terminal outcome is present, but
    once the transaction is completed or genuinely failed they must not make
    the same card look simultaneously ongoing.
    """

    reconciled = set(facts)
    process_facts = {
        "status:preferred-bidder",
        "status:binding-bid",
        "status:preliminary-bid",
        "status:due-diligence",
    }
    if current_state == "completed" or (
        not current_state and "status:completed" in reconciled
    ):
        reconciled.discard("status:failed")
        reconciled.difference_update(process_facts)
        reconciled.discard("stage:ongoing")
        reconciled.add("stage:confirmed")
    elif current_state == "failed" or (
        not current_state and "status:failed" in reconciled
    ):
        reconciled.discard("status:completed")
        reconciled.difference_update(process_facts)
        reconciled.discard("stage:ongoing")
        reconciled.discard("stage:confirmed")
    elif current_state == "ongoing":
        reconciled.discard("status:completed")
        reconciled.discard("status:failed")
        reconciled.discard("stage:confirmed")
        reconciled.add("stage:ongoing")
    elif current_state == "confirmed":
        reconciled.discard("status:failed")
        reconciled.discard("stage:ongoing")
        reconciled.add("stage:confirmed")
    return reconciled


def history_event_id(cluster: IssueCluster) -> str:
    """Return a conservative cross-day identity.

    Semantic identity is limited to ownership transfers with an explicit
    subject, canonical deals with two parties, curated aliases that describe a
    specific transaction, concrete issuer-level IPOs, and funding events with
    an explicit round or amount.
    Noisy keys such as ``funding:삼성`` and all company/topic/url keys retain
    the representative article URL (or title), so ambiguity fails open.
    """

    with entity_identity_context(cluster.items):
        return _history_event_id_with_entity_identity(cluster)


def _history_event_id_with_entity_identity(cluster: IssueCluster) -> str:
    semantic_id = cluster_event_id(cluster)
    if semantic_id.startswith("event:ownership-transfer:"):
        return semantic_id
    if _is_trusted_deal_event_id(cluster, semantic_id):
        return "event:" + semantic_id
    if _is_trusted_alias_event_id(semantic_id):
        return "event:" + semantic_id
    if _is_trusted_capital_market_event_id(cluster, semantic_id):
        return "event:" + semantic_id
    funding_id = _conservative_funding_event_id(cluster, semantic_id)
    if funding_id:
        return funding_id
    representative = cluster.representative
    url = _normalize_event_url(representative.item.url)
    if url:
        anchor = "url:" + url
    else:
        title = _normalize_material_text(representative.item.title)
        anchor = "title:" + title
    return "event:article:" + hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:24]


def event_url_hash(url: str) -> str:
    normalized = _normalize_event_url(url)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _entry_url_hashes(entry: dict[str, Any]) -> set[str]:
    """Return URL provenance from both current and legacy seed fields."""

    return {
        str(value)
        for field in ("observed_url_hashes", "seed_url_hashes")
        for value in entry.get(field, [])
        if str(value).strip()
    }


def _recent_event_ids_by_url_hash(
    events: dict[str, Any],
    current_time: datetime,
) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for event_id, entry in events.items():
        if not isinstance(entry, dict) or not _entry_is_recent(entry, current_time):
            continue
        for value in _entry_url_hashes(entry):
            result.setdefault(value, set()).add(event_id)
    return result


def _matching_previous_entries(
    event_id: str,
    url_hashes: set[str],
    events: dict[str, Any],
    event_ids_by_url_hash: dict[str, set[str]],
    current_time: datetime,
) -> list[dict[str, Any]]:
    matching_ids: set[str] = set()
    exact = events.get(event_id)
    if isinstance(exact, dict) and _entry_is_recent(exact, current_time):
        matching_ids.add(event_id)
    matching_ids.update(LEGACY_EVENT_IDS_BY_CURRENT_ID.get(event_id, ()))
    matching_ids.update(legacy_acronym_event_ids(event_id))
    for value in url_hashes:
        matching_ids.update(event_ids_by_url_hash.get(value, set()))
    return [
        entry
        for matching_id in sorted(matching_ids)
        if isinstance((entry := events.get(matching_id)), dict)
        and _entry_is_recent(entry, current_time)
    ]


def _current_event_provenance(
    items: list[ClassifiedItem],
    clusters: list[IssueCluster] | None = None,
) -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    observed_clusters = clusters if clusters is not None else cluster_items(items)
    for cluster in observed_clusters:
        event_id = history_event_id(cluster)
        values = result.setdefault(
            event_id,
            {"url_hashes": set(), "fingerprints": set()},
        )
        values["url_hashes"].update(
            value
            for item in cluster.items
            if (value := event_url_hash(item.item.url))
        )
        values["fingerprints"].update(
            value
            for item in cluster.items
            if (value := _seed_item_fingerprint(item))
        )
    return result


def _merge_record_entries(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge recent URL-linked history before recording a stabilized ID."""

    if not entries:
        return {}

    merged: dict[str, Any] = {
        "facts": sorted(
            {
                str(value)
                for entry in entries
                for value in entry.get("facts", [])
                if str(value).strip()
            }
        ),
        "observed_url_hashes": sorted(
            {value for entry in entries for value in _entry_url_hashes(entry)}
        ),
        "facts_schema_version": max(
            (_facts_schema_version(entry) for entry in entries),
            default=1,
        ),
    }
    first_seen = [str(entry["first_seen"]) for entry in entries if entry.get("first_seen")]
    last_seen = [
        str(entry.get("last_seen") or entry.get("last_sent"))
        for entry in entries
        if entry.get("last_seen") or entry.get("last_sent")
    ]
    if first_seen:
        merged["first_seen"] = _earliest_timestamp_value(first_seen)
    if last_seen:
        merged["last_seen"] = _latest_timestamp_value(last_seen)

    sent_entries = [entry for entry in entries if entry.get("last_sent")]
    if sent_entries:
        latest_sent = max(
            sent_entries,
            key=lambda entry: _parse_ledger_timestamp(entry["last_sent"]),
        )
        merged["last_sent"] = str(latest_sent["last_sent"])
        if latest_sent.get("last_sent_status"):
            merged["last_sent_status"] = str(latest_sent["last_sent_status"])

    observed_fingerprints = {
        str(value)
        for entry in entries
        for value in entry.get("observed_fingerprints", [])
        if str(value).strip()
    }
    if observed_fingerprints:
        merged["observed_fingerprints"] = sorted(observed_fingerprints)

    seeded_entries = [entry for entry in entries if entry.get("seed_incomplete") is True]
    if seeded_entries:
        merged["seed_incomplete"] = True
        merged["seed_url_hashes"] = sorted(
            {
                str(value)
                for entry in seeded_entries
                for value in entry.get("seed_url_hashes", [])
                if str(value).strip()
            }
        )
        merged["seed_fingerprints"] = sorted(
            {
                str(value)
                for entry in seeded_entries
                for value in entry.get("seed_fingerprints", [])
                if str(value).strip()
            }
        )
        seeded_at = [str(entry["seeded_at"]) for entry in seeded_entries if entry.get("seeded_at")]
        if seeded_at:
            merged["seeded_at"] = _latest_timestamp_value(seeded_at)
    return merged


def _facts_schema_version(entry: dict[str, Any]) -> int:
    """Return a safe positive fact-schema version for old or malformed ledgers."""

    try:
        return max(1, int(entry.get("facts_schema_version", 1) or 1))
    except (TypeError, ValueError):
        return 1


def _seed_item_fingerprint(item: ClassifiedItem) -> str:
    """Fingerprint the exact URL/title pair captured by a seed baseline."""

    normalized_url = _normalize_event_url(item.item.url)
    normalized_title = _normalize_material_text(item.item.title)
    if not normalized_url or not normalized_title:
        return ""
    value = f"url:{normalized_url}\ntitle:{normalized_title}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _seed_hydration_is_allowed(entry: dict[str, Any], current_time: datetime) -> bool:
    """Allow one short, exact-article hydration after an artifact seed.

    Older ledgers intentionally fail open: without both a seed timestamp and
    URL/title fingerprints, newly discovered facts are treated as updates
    rather than silently absorbed into the baseline.
    """

    if entry.get("seed_incomplete") is not True or not entry.get("seeded_at"):
        return False
    fingerprints = entry.get("seed_fingerprints")
    if not isinstance(fingerprints, list) or not fingerprints:
        return False
    seeded_at = _parse_ledger_timestamp(entry["seeded_at"])
    elapsed = _as_kst(current_time) - seeded_at
    return timedelta(0) <= elapsed <= SEED_HYDRATION_WINDOW


def baseline_observed_events(
    items: list[ClassifiedItem],
    ledger_path: str | Path,
    *,
    observed_at: datetime | None = None,
) -> int:
    """Record a no-send observation baseline while preserving sent history.

    This is an explicit migration operation, not part of normal collection.
    Every current event receives its material facts, ``last_seen`` timestamp,
    source URL hashes, exact URL/title fingerprints, and a seed timestamp.
    Entries that have never been delivered do not get ``last_sent``.  When a
    stronger semantic ID replaces a legacy URL-based ID, matching seed URL
    hashes merge the old entry into the new one and keep the original delivery
    timestamp.
    """

    timestamp = _as_kst(observed_at or datetime.now(timezone.utc)).isoformat()
    current_time = datetime.fromisoformat(timestamp)
    observations: dict[str, dict[str, set[str]]] = {}
    for cluster in cluster_items(items):
        event_id = history_event_id(cluster)
        observation = observations.setdefault(
            event_id,
            {"facts": set(), "url_hashes": set(), "fingerprints": set()},
        )
        observation["facts"].update(material_event_facts(cluster))
        observation["url_hashes"].update(
            value
            for item in cluster.items
            if (value := event_url_hash(item.item.url))
        )
        observation["fingerprints"].update(
            value
            for item in cluster.items
            if (value := _seed_item_fingerprint(item))
        )

    if not observations:
        return 0

    payload = load_event_ledger(ledger_path)
    events = payload.setdefault("events", {})
    if not isinstance(events, dict):
        raise EventLedgerError("Event ledger 'events' must be an object.")

    ids_by_url_hash: dict[str, set[str]] = {}
    for legacy_id, entry in events.items():
        if not isinstance(entry, dict) or not _entry_is_recent(entry, current_time):
            continue
        for value in _entry_url_hashes(entry):
            ids_by_url_hash.setdefault(value, set()).add(legacy_id)

    matching_ids_by_event: dict[str, set[str]] = {}
    target_ids_by_legacy: dict[str, set[str]] = {}
    for event_id, observation in observations.items():
        matching_ids = {event_id} if event_id in events else set()
        matching_ids.update(
            legacy_id
            for legacy_id in legacy_acronym_event_ids(event_id)
            if legacy_id in events
        )
        for url_hash in observation["url_hashes"]:
            matching_ids.update(ids_by_url_hash.get(url_hash, set()))
        matching_ids_by_event[event_id] = matching_ids
        for legacy_id in matching_ids:
            target_ids_by_legacy.setdefault(legacy_id, set()).add(event_id)

    migrated_legacy_ids = {
        legacy_id
        for matching_ids in matching_ids_by_event.values()
        for legacy_id in matching_ids
    }
    merged_events = {
        event_id: entry
        for event_id, entry in events.items()
        if event_id not in migrated_legacy_ids
    }
    for event_id, observation in observations.items():
        matching_ids = matching_ids_by_event[event_id]
        source_entries: list[dict[str, Any]] = []
        for legacy_id in matching_ids:
            source = events.get(legacy_id)
            if not isinstance(source, dict):
                continue
            source_copy = dict(source)
            if len(target_ids_by_legacy.get(legacy_id, set())) > 1:
                # A legacy cluster can split after identity rules improve.  In
                # that case each current event inherits the delivery timestamp
                # but only the provenance hashes that actually belong to it.
                source_copy["seed_url_hashes"] = sorted(
                    set(str(value) for value in source.get("seed_url_hashes", []))
                    .intersection(observation["url_hashes"])
                )
                source_copy["observed_url_hashes"] = sorted(
                    set(str(value) for value in source.get("observed_url_hashes", []))
                    .intersection(observation["url_hashes"])
                )
            source_entries.append(source_copy)
        merged = _merge_baseline_entries(
            source_entries,
            facts=observation["facts"],
            url_hashes=observation["url_hashes"],
            fingerprints=observation["fingerprints"],
            timestamp=timestamp,
        )
        merged_events[event_id] = merged

    payload["events"] = merged_events

    payload["version"] = LEDGER_VERSION
    payload["updated_at"] = _latest_timestamp_value(
        [value for value in [payload.get("updated_at"), timestamp] if value]
    )
    _write_json_atomic(Path(ledger_path), payload)
    return len(observations)


def load_event_ledger(path: str | Path) -> dict[str, Any]:
    ledger_path = Path(path)
    if not ledger_path.exists():
        return {"version": LEDGER_VERSION, "updated_at": None, "events": {}}
    try:
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EventLedgerError(f"Cannot read event ledger: {ledger_path}") from exc
    if not isinstance(payload, dict) or payload.get("version") != LEDGER_VERSION:
        raise EventLedgerError(
            f"Unsupported event ledger schema in {ledger_path}; expected version {LEDGER_VERSION}."
        )
    if not isinstance(payload.get("events"), dict):
        raise EventLedgerError(f"Event ledger has an invalid events object: {ledger_path}")
    _validate_ledger_payload(payload, ledger_path)
    return payload


def record_sent_events(
    briefing: Briefing,
    ledger_path: str | Path,
    recorded_at: datetime | None = None,
    *,
    seed_url_hashes: dict[str, list[str]] | None = None,
) -> None:
    """Persist event state only after Telegram delivery has succeeded."""

    if briefing.display_event_ids is None:
        return
    timestamp = (recorded_at or datetime.now(timezone.utc)).astimezone(KST).isoformat()
    current_time = datetime.fromisoformat(timestamp)
    payload = load_event_ledger(ledger_path)
    events = payload.setdefault("events", {})
    observed_clusters = (
        briefing.delivery_clusters
        if briefing.delivery_clusters is not None
        else cluster_items(briefing.items)
    )
    current_provenance = _current_event_provenance(
        briefing.items,
        clusters=observed_clusters,
    )
    event_ids_by_url_hash = _recent_event_ids_by_url_hash(events, current_time)
    seed_fingerprints: dict[str, list[str]] = {}
    if seed_url_hashes is not None:
        for cluster in observed_clusters:
            event_id = history_event_id(cluster)
            allowed_hashes = set(seed_url_hashes.get(event_id, []))
            if not allowed_hashes:
                continue
            seed_fingerprints[event_id] = sorted(
                {
                    value
                    for item in cluster.items
                    if event_url_hash(item.item.url) in allowed_hashes
                    if (value := _seed_item_fingerprint(item))
                }
            )
    current_event_ids = set(briefing.event_statuses)
    delivered_event_facts = (
        briefing.event_facts
        if briefing.delivered_event_facts is None
        else briefing.delivered_event_facts
    )
    for event_id in list(events):
        entry = events[event_id]
        if event_id not in current_event_ids and not _entry_is_recent(entry, current_time):
            del events[event_id]
    for event_id, status in briefing.event_statuses.items():
        provenance = current_provenance.get(
            event_id,
            {"url_hashes": set(), "fingerprints": set()},
        )
        exact_previous = events.get(event_id)
        has_exact_previous = isinstance(exact_previous, dict) and _entry_is_recent(
            exact_previous,
            current_time,
        )
        previous_entries = _matching_previous_entries(
            event_id,
            provenance["url_hashes"],
            events,
            event_ids_by_url_hash,
            current_time,
        )
        entry = _merge_record_entries(previous_entries)
        needs_facts_schema_migration = (
            _facts_schema_version(entry) < FACTS_SCHEMA_VERSION
        )
        matched_by_url = bool(previous_entries) and not has_exact_previous
        prior_facts = {
            str(value)
            for value in entry.get("facts", [])
            if str(value).strip()
        }
        if status == "new" and _is_new_generation(
            set(briefing.event_facts.get(event_id, [])),
            prior_facts,
        ):
            entry = {}
            prior_facts = set()
        was_seed_incomplete = entry.get("seed_incomplete") is True
        same_observed_article = bool(
            provenance["fingerprints"].intersection(
                {
                    str(value)
                    for previous in previous_entries
                    for value in previous.get("observed_fingerprints", [])
                    if str(value).strip()
                }
            )
        )
        same_observed_url = bool(
            provenance["url_hashes"].intersection(
                {
                    value
                    for previous in previous_entries
                    for value in _entry_url_hashes(previous)
                }
            )
        )
        if status in {"new", "updated"} or was_seed_incomplete or matched_by_url or same_observed_article:
            # The ledger is a record of facts that were actually delivered,
            # not every fact merely observed by the collector.  Unchanged
            # events only refresh last_seen.
            prior_facts.update(delivered_event_facts.get(event_id, []))
        if needs_facts_schema_migration and (
            same_observed_article or same_observed_url
        ):
            prior_facts.update(
                _facts_added_by_schema_v2(
                    set(briefing.event_facts.get(event_id, []))
                )
            )
        entry["facts"] = sorted(prior_facts)
        entry["facts_schema_version"] = FACTS_SCHEMA_VERSION
        entry["first_seen"] = entry.get("first_seen") or timestamp
        entry["last_seen"] = timestamp
        entry["observed_url_hashes"] = sorted(
            _entry_url_hashes(entry).union(provenance["url_hashes"])
        )
        if seed_url_hashes is None:
            entry["observed_fingerprints"] = sorted(
                {
                    str(value)
                    for value in entry.get("observed_fingerprints", [])
                    if str(value).strip()
                }.union(provenance["fingerprints"])
            )
        if status in {"new", "updated"}:
            entry["last_sent"] = timestamp
            entry["last_sent_status"] = status
        if seed_url_hashes is not None and event_id in seed_url_hashes:
            entry["seed_incomplete"] = True
            entry["seed_url_hashes"] = sorted(
                {value for value in seed_url_hashes[event_id] if value}
            )
            entry["seed_fingerprints"] = seed_fingerprints.get(event_id, [])
            entry["seeded_at"] = timestamp
        else:
            for field in (
                "seed_incomplete",
                "seed_url_hashes",
                "seed_fingerprints",
                "seeded_at",
            ):
                entry.pop(field, None)
        events[event_id] = entry

    payload["version"] = LEDGER_VERSION
    payload["updated_at"] = timestamp
    _write_json_atomic(Path(ledger_path), payload)


def _is_trusted_alias_event_id(semantic_id: str) -> bool:
    if not semantic_id.startswith("alias:") or "|" not in semantic_id:
        return False
    alias_text, _action = semantic_id.removeprefix("alias:").rsplit("|", 1)
    aliases = {value for value in alias_text.split("|") if value}
    return bool(aliases.intersection(ALIAS_ACTION_OVERRIDES))


def _is_trusted_deal_event_id(cluster: IssueCluster, semantic_id: str) -> bool:
    if not semantic_id.startswith("deal:"):
        return False
    parts = semantic_id.removeprefix("deal:").split("|")
    if len(parts) != 3 or parts[-1] not in TRUSTED_DEAL_ACTIONS:
        return False
    if _structured_parties_cover_entities(cluster, parts[:2]):
        return True
    title = _normalize_material_text(cluster.representative.item.title)
    for entity in parts[:2]:
        variants = entity_name_variants(entity)
        if not any(_normalize_material_text(variant) in title for variant in variants):
            return False
    return True


def _is_trusted_capital_market_event_id(cluster: IssueCluster, semantic_id: str) -> bool:
    if not semantic_id.startswith("capital-market:"):
        return False
    if semantic_id.endswith(":ipo"):
        suffix = ":ipo"
        required_terms = (
            "ipo",
            "기업공개",
            "상장예비심사",
            "상장예심",
            "코스닥상장",
            "코스피상장",
            "공모",
        )
    elif semantic_id.endswith(":spac-merger"):
        suffix = ":spac-merger"
        required_terms = ("스팩합병", "spac합병")
    else:
        return False
    subject = semantic_id.removeprefix("capital-market:").removesuffix(suffix)
    if not subject or subject in AMBIGUOUS_FUNDING_SUBJECTS:
        return False
    normalized = _normalize_material_text(
        " ".join(
            f"{item.item.title} {item.item.raw_snippet}"
            for item in cluster.items
        )
    )
    return any(term in normalized for term in required_terms)


def _structured_parties_cover_entities(cluster: IssueCluster, entities: list[str]) -> bool:
    for classified in cluster.items:
        parties = classified.item.metadata.get("transaction_parties")
        if not isinstance(parties, list) or len(parties) < 2:
            continue
        normalized_parties = [_normalize_material_text(str(value)) for value in parties]
        if all(
            any(
                _normalize_material_text(variant) in party
                for party in normalized_parties
                for variant in entity_name_variants(entity)
            )
            for entity in entities
        ):
            return True
    return False


def _conservative_funding_event_id(cluster: IssueCluster, semantic_id: str) -> str:
    if not semantic_id.startswith("funding:"):
        return ""
    subject = _normalize_funding_subject(semantic_id.removeprefix("funding:"))
    if not subject or subject in AMBIGUOUS_FUNDING_SUBJECTS:
        return ""

    rounds: set[str] = set()
    amounts: set[str] = set()
    has_explicit_funding_action = False
    has_material_funding_context = False
    for classified in cluster.items:
        title = classified.item.title
        normalized = _normalize_material_text(title)
        item_rounds = _round_facts(normalized)
        explicit_action = bool(FUNDING_ACTION_RE.search(title))
        material_context = bool(FUNDING_MATERIAL_CONTEXT_RE.search(title))
        if not explicit_action and not item_rounds and not material_context:
            continue
        has_explicit_funding_action = has_explicit_funding_action or explicit_action
        has_material_funding_context = has_material_funding_context or material_context
        rounds.update(item_rounds)
        amounts.update(_funding_material_amount_discriminators(title))

    if len(rounds) == 1:
        return f"event:funding:{subject}:{next(iter(rounds))}"
    if (has_explicit_funding_action or has_material_funding_context) and len(amounts) == 1:
        return f"event:funding:{subject}:{next(iter(amounts))}"
    if (
        not rounds
        and not amounts
        and (has_explicit_funding_action or has_material_funding_context)
    ):
        # A concrete raise without a trustworthy round or proceeds amount is
        # still safer to group by a non-ambiguous investee than by a valuation
        # figure or publisher URL.  Generic "투자 소식" does not satisfy the
        # context guard and continues to fail open to article identity.
        return f"event:funding:{subject}"
    return ""


def _normalize_funding_subject(value: str) -> str:
    subject = re.sub(r"[^가-힣a-z0-9&.+-]", "", str(value or "").lower())
    # Korean and Latin spellings commonly alternate between outlets.  Limit
    # this normalization to the company-name suffix to avoid broad phonetic
    # matching that could merge unrelated issuers.
    return re.sub(r"에이아이$", "ai", subject)


def _funding_amount_discriminators(value: str) -> set[str]:
    text = str(value or "").lower().replace(",", "")
    result: set[str] = set()
    occupied: list[tuple[int, int]] = []
    for match in FUNDING_AMOUNT_RE.finditer(text):
        unit = match.group("unit") or ""
        currency = "krw" if match.group("currency") == "원" else "usd"
        result.add(f"amount:{currency}:{match.group('number')}{unit}")
        occupied.append(match.span())
    for match in FUNDING_BARE_WON_RE.finditer(text):
        if any(start <= match.start() and match.end() <= end for start, end in occupied):
            continue
        result.add(f"amount:krw:{match.group('number')}{match.group('unit')}")
    return result


def _funding_material_amount_discriminators(value: str) -> set[str]:
    """Return only amounts locally described as funding proceeds.

    A funding article often includes valuation and operating metrics alongside
    the actual raise.  The nearest local label wins, so ``기업가치 1000억`` is
    excluded even when the same headline also says ``70억 투자 유치``.
    """

    text = str(value or "").lower().replace(",", "")
    positive_spans = [
        match.span() for match in FUNDING_MATERIAL_CONTEXT_RE.finditer(text)
    ]
    if not positive_spans:
        return set()
    background_spans = [
        match.span() for match in FUNDING_BACKGROUND_AMOUNT_RE.finditer(text)
    ]

    candidates: list[tuple[tuple[int, int], str]] = []
    occupied: list[tuple[int, int]] = []
    for match in FUNDING_AMOUNT_RE.finditer(text):
        unit = match.group("unit") or ""
        currency = "krw" if match.group("currency") == "원" else "usd"
        candidates.append(
            (
                match.span(),
                f"amount:{currency}:{match.group('number')}{unit}",
            )
        )
        occupied.append(match.span())
    for match in FUNDING_BARE_WON_RE.finditer(text):
        if any(start <= match.start() and match.end() <= end for start, end in occupied):
            continue
        candidates.append(
            (
                match.span(),
                f"amount:krw:{match.group('number')}{match.group('unit')}",
            )
        )

    result: set[str] = set()
    for amount_span, fact in candidates:
        positive_distance = min(
            _span_distance(amount_span, context_span)
            for context_span in positive_spans
        )
        background_distance = min(
            (
                _span_distance(amount_span, context_span)
                for context_span in background_spans
            ),
            default=FUNDING_AMOUNT_CONTEXT_DISTANCE + 1,
        )
        if (
            positive_distance <= FUNDING_AMOUNT_CONTEXT_DISTANCE
            and positive_distance < background_distance
        ):
            result.add(fact)
    return result


def _span_distance(left: tuple[int, int], right: tuple[int, int]) -> int:
    if left[1] <= right[0]:
        return right[0] - left[1]
    if right[1] <= left[0]:
        return left[0] - right[1]
    return 0


def _merge_baseline_entries(
    source_entries: list[dict[str, Any]],
    *,
    facts: set[str],
    url_hashes: set[str],
    fingerprints: set[str],
    timestamp: str,
) -> dict[str, Any]:
    merged_facts = {str(value) for value in facts if str(value).strip()}
    merged_hashes = {str(value) for value in url_hashes if str(value).strip()}
    observed_fingerprints: set[str] = set()
    first_seen_values = [timestamp]
    last_seen_values = [timestamp]
    sent_candidates: list[tuple[datetime, str, str | None]] = []

    for entry in source_entries:
        merged_facts.update(
            str(value)
            for value in entry.get("facts", [])
            if str(value).strip()
        )
        merged_hashes.update(_entry_url_hashes(entry))
        observed_fingerprints.update(
            str(value)
            for value in entry.get("observed_fingerprints", [])
            if str(value).strip()
        )
        if entry.get("first_seen"):
            first_seen_values.append(str(entry["first_seen"]))
        if entry.get("last_seen"):
            last_seen_values.append(str(entry["last_seen"]))
        elif entry.get("last_sent"):
            last_seen_values.append(str(entry["last_sent"]))
        if entry.get("last_sent"):
            sent_value = str(entry["last_sent"])
            sent_candidates.append(
                (
                    _parse_ledger_timestamp(sent_value),
                    sent_value,
                    str(entry.get("last_sent_status")) if entry.get("last_sent_status") else None,
                )
            )

    merged: dict[str, Any] = {
        "facts": sorted(merged_facts),
        "first_seen": _earliest_timestamp_value(first_seen_values),
        "last_seen": _latest_timestamp_value(last_seen_values),
        # Seed JSON intentionally omits snippets.  An exact URL/title
        # fingerprint lets the next live observation hydrate richer facts for
        # a short window without hiding a changed or genuinely updated story.
        "seed_incomplete": True,
        "seed_url_hashes": sorted(merged_hashes),
        "observed_url_hashes": sorted(merged_hashes),
        "seed_fingerprints": sorted(
            str(value) for value in fingerprints if str(value).strip()
        ),
        "seeded_at": timestamp,
    }
    if observed_fingerprints:
        merged["observed_fingerprints"] = sorted(observed_fingerprints)
    if sent_candidates:
        _sent_at, sent_value, sent_status = max(
            sent_candidates,
            key=lambda value: (value[0], value[2] or ""),
        )
        merged["last_sent"] = sent_value
        if sent_status:
            merged["last_sent_status"] = sent_status
    return merged


def _earliest_timestamp_value(values: list[str]) -> str:
    return min(values, key=lambda value: _parse_ledger_timestamp(value))


def _latest_timestamp_value(values: list[str]) -> str:
    return max(values, key=lambda value: _parse_ledger_timestamp(value))


def _status_facts(text: str) -> set[str]:
    groups = {
        "status:completed": ["거래종결", "인수완료", "잔금완납", "대금완납", "클로징"],
        "status:contract": [
            "주식양수도계약",
            "본계약",
            "spa체결",
            "인수계약체결",
            "인수계약",
            "매각계약",
            "합병계약",
        ],
        "status:tender-offer": ["공개매수"],
        "status:take-private": ["자진상폐", "자진상장폐지", "상장폐지추진"],
        "status:preferred-bidder": ["우선협상대상자", "우협대상자"],
        "status:binding-bid": ["본입찰"],
        "status:preliminary-bid": ["예비입찰"],
        "status:due-diligence": ["실사착수", "본실사", "실사돌입"],
        "status:regulatory-approved": ["기업결합승인", "조건부승인", "인수승인", "합병승인"],
        "status:regulatory-blocked": ["기업결합불허", "승인불허", "심사기각"],
        "status:shareholder-reaction": ["주주서한", "주주가치", "행동주의", "이해상충", "대체인수자"],
    }
    facts = {
        fact
        for fact, terms in groups.items()
        if any(term in text for term in terms)
    }
    if _has_actual_failed_status(text):
        facts.add("status:failed")
    facts.update(_capital_market_status_facts(text))
    return facts


def _has_actual_failed_status(text: str) -> bool:
    text = re.sub(
        r"(?:특구|지정|허가|면허|자격)취소",
        "",
        text,
    )
    if not any(
        term in text
        for term in ("무산", "불발", "철회", "취소", "결렬", "중단", "몰취")
    ):
        return False
    requested_stop = re.search(
        r"(?:철회|취소|중단).{0,12}(?:하라|촉구|요구|요청|압박|주장)",
        text,
    )
    completed_stop = re.search(
        r"(?:철회|취소|중단)(?:결정|확정|통보|발표|완료|했다|됐다)",
        text,
    )
    return not requested_stop or bool(completed_stop)


def _capital_market_status_facts(text: str) -> set[str]:
    """Extract ordered IPO milestones without treating an application as a listing."""

    facts: set[str] = set()
    if any(
        term in text
        for term in [
            "상장예비심사신청",
            "상장예비심사청구",
            "상장예심신청",
            "상장예심청구",
            "예비심사신청",
            "예비심사청구",
            "예심신청",
            "예심청구",
            "상장신청서제출",
        ]
    ):
        facts.add("status:ipo-applied")
    if any(
        term in text
        for term in [
            "상장예비심사승인",
            "상장예비심사통과",
            "상장예심승인",
            "상장예심통과",
            "예비심사승인",
            "예비심사통과",
            "예심승인",
            "예심통과",
            "상장승인",
        ]
    ):
        facts.add("status:ipo-approved")
    if any(
        term in text
        for term in [
            "상장완료",
            "상장성공",
            "상장첫날",
            "거래개시",
            "매매개시",
            "코스닥입성",
            "코스피입성",
            "증시입성",
        ]
    ):
        facts.add("status:ipo-listed")
    return facts


def _entry_is_recent(entry: object, as_of: datetime) -> bool:
    if not isinstance(entry, dict):
        return False
    timestamp = entry.get("last_seen") or entry.get("last_sent")
    if not timestamp:
        return False
    seen_at = _parse_ledger_timestamp(timestamp)
    return _as_kst(as_of) - seen_at <= EVENT_REUSE_AFTER


def _parse_ledger_timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise EventLedgerError(f"Invalid event ledger timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise EventLedgerError(f"Event ledger timestamp must include a timezone: {value!r}")
    return parsed.astimezone(KST)


def _as_kst(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Event history timestamps must include a timezone.")
    return value.astimezone(KST)


def _has_material_addition(current: set[str], previous: set[str]) -> bool:
    return bool(_material_additions(current, previous))


def _material_additions(current: set[str], previous: set[str]) -> set[str]:
    additions = current - previous
    if not additions:
        return set()

    phase_rank = {"stage:ongoing": 1, "stage:confirmed": 2}
    previous_phase = max((phase_rank.get(value, 0) for value in previous), default=0)
    ipo_phase_rank = {
        "status:ipo-applied": 1,
        "status:ipo-approved": 2,
        "status:ipo-listed": 3,
    }
    previous_ipo_phase = max(
        (ipo_phase_rank.get(value, 0) for value in previous),
        default=0,
    )
    material: set[str] = set()
    for fact in additions:
        if fact == "status:observed":
            continue
        if fact.startswith("stage:") and phase_rank.get(fact, 0) <= previous_phase:
            continue
        if fact in ipo_phase_rank and ipo_phase_rank[fact] <= previous_ipo_phase:
            continue
        material.add(fact)
    return material


def _facts_added_by_schema_v2(facts: set[str]) -> set[str]:
    """Facts introduced or broadened with taxonomy/history schema v2."""

    return {
        fact
        for fact in facts
        if fact.startswith("control:") or fact == "status:contract"
    }


def _is_new_generation(current: set[str], previous: set[str]) -> bool:
    terminal = {"status:failed", "status:completed"}
    active = {
        "stage:ongoing",
        "status:tender-offer",
        "status:preliminary-bid",
        "status:binding-bid",
        "status:due-diligence",
    }
    return bool(
        previous.intersection(terminal)
        and current.intersection(active)
        and not current.intersection(terminal)
    )


def _round_facts(text: str) -> set[str]:
    facts: set[str] = set()
    for label, terms in {
        "seed": ["시드", "seed"],
        "pre-a": ["프리a", "prea"],
        "series-a": ["시리즈a", "seriesa"],
        "series-b": ["시리즈b", "seriesb"],
        "series-c": ["시리즈c", "seriesc"],
        "series-d": ["시리즈d", "seriesd"],
        "series-e": ["시리즈e", "seriese"],
        "pre-ipo": ["프리ipo", "preipo"],
    }.items():
        if any(term in text for term in terms):
            facts.add(f"round:{label}")
    return facts


def _price_facts(text: str) -> set[str]:
    facts: set[str] = set()
    patterns = [
        r"(?:공개매수가|매수가|주당)(\d[\d,]*(?:\.\d+)?원)",
        r"(?:거래대금|인수가|매각가)(\d[\d,]*(?:\.\d+)?(?:조원|억원|억|만원|원))",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            facts.add(f"price:{match.group(1).replace(',', '')}")
    return facts


def _dart_filing_family(text: str) -> str:
    families = [
        ("tender-offer-report", ["공개매수신고서"]),
        ("share-transfer-contract", ["최대주주변경을수반하는주식양수도계약체결"]),
        ("merger-decision", ["회사합병결정", "합병결정"]),
        ("share-acquisition", ["타법인주식및출자증권양수", "타법인주식및출자증권취득"]),
        ("share-disposal", ["타법인주식및출자증권양도", "타법인주식및출자증권처분"]),
        ("deal-completion", ["합병등종료보고서", "자산양수도종료보고서"]),
    ]
    for label, terms in families:
        if any(term in text for term in terms):
            return label
    return ""


def _normalize_material_text(value: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]", "", value.lower())


def _leading_counterparty(title: str, ownership_subject: str) -> str:
    normalized_title = _normalize_material_text(title)
    if re.search(
        r"(?:철회|취소|중단).{0,12}(?:하라|촉구|요구|요청|압박|주장)",
        normalized_title,
    ) or any(
        term in normalized_title
        for term in ("매각제동", "매각반대", "매각반발", "매각강행시", "취소불사")
    ):
        # The leading municipality, union or shareholder is the source of an
        # objection, not a transaction counterparty.
        return ""
    match = LEADING_COUNTERPARTY_RE.search(title)
    if not match:
        return ""
    party = _normalize_material_text(match.group("party"))
    party = re.sub(
        r"(?:경영권|지분|주식)?(?:인수전|인수|매각|합병|공개매수)$",
        "",
        party,
    )
    if not party or party == ownership_subject:
        return ""
    if party in {"단독", "속보", "뉴스", "공시"} or re.fullmatch(r"\d+(?:조|억|만)?원(?:에)?", party):
        return ""
    return party


def _normalize_event_url(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return text
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path,
            parts.query,
            "",
        )
    )


def _validate_ledger_payload(payload: dict[str, Any], ledger_path: Path) -> None:
    updated_at = payload.get("updated_at")
    if updated_at is not None:
        _reject_implausible_future(_parse_ledger_timestamp(updated_at))
    events = payload["events"]
    for event_id, entry in events.items():
        if not isinstance(event_id, str) or not event_id.strip():
            raise EventLedgerError(f"Event ledger contains an invalid event ID: {ledger_path}")
        if not isinstance(entry, dict):
            raise EventLedgerError(f"Event ledger entry must be an object: {event_id}")
        facts = entry.get("facts", [])
        if not isinstance(facts, list) or any(not isinstance(value, str) for value in facts):
            raise EventLedgerError(f"Event ledger facts must be a string array: {event_id}")
        for field in ("first_seen", "last_seen", "last_sent", "seeded_at"):
            value = entry.get(field)
            if value is not None:
                _reject_implausible_future(_parse_ledger_timestamp(value))
        if "seed_incomplete" in entry and not isinstance(entry["seed_incomplete"], bool):
            raise EventLedgerError(f"Event ledger seed_incomplete must be boolean: {event_id}")
        hashes = entry.get("seed_url_hashes", [])
        if not isinstance(hashes, list) or any(not isinstance(value, str) for value in hashes):
            raise EventLedgerError(f"Event ledger seed_url_hashes must be a string array: {event_id}")
        fingerprints = entry.get("seed_fingerprints", [])
        if not isinstance(fingerprints, list) or any(
            not isinstance(value, str) for value in fingerprints
        ):
            raise EventLedgerError(
                f"Event ledger seed_fingerprints must be a string array: {event_id}"
            )
        for field in ("observed_url_hashes", "observed_fingerprints"):
            values = entry.get(field, [])
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                raise EventLedgerError(f"Event ledger {field} must be a string array: {event_id}")


def _reject_implausible_future(value: datetime) -> None:
    if value > datetime.now(timezone.utc).astimezone(KST) + timedelta(days=2):
        raise EventLedgerError(f"Event ledger timestamp is implausibly far in the future: {value.isoformat()}")


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
