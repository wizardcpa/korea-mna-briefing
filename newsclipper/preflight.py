from __future__ import annotations

from newsclipper import regex as re
from collections import Counter
from functools import cached_property
from datetime import timedelta
from dataclasses import dataclass
from typing import Any

from newsclipper.corroborated_sales import fold_corroborated_sales
from newsclipper.dedupe import canonical_article_url_key
from newsclipper.merger_proposals import group_merger_proposals
from newsclipper.proposal_clusters import group_sale_proposals
from newsclipper.tender_responses import partition_tender_responses
from newsclipper.entity_identity import compact_entity_text
from newsclipper.company_extractor import COMPANY_CORE, personal_stake_transaction_parties, personal_share_disposal_parties, headline_equity_parties
from newsclipper.event_semantics import is_owner_stake_tender_offer, spac_merger_vote_passed
from newsclipper.event_history import history_event_id
from newsclipper.identity_hygiene import clean_identity_name
from newsclipper.issues import (
    IssueCluster,
    cluster_event_id,
    cluster_items,
    headline_percentage_purchase,
    SPAC_COMPANY_IN_TITLE_RE,
    canonical_company_name,
    entity_identity_diagnostics,
    event_representative_sort_key,
    explicit_transaction_company_keys,
    explicit_current_transaction_targets,
    entity_identity_context,
    entity_name_variants,
    issue_debug,
    issue_key,
    is_linked_funding_cluster,
    sort_event_items_for_representative,
    transaction_scope_conflict,
)
from newsclipper.models import ClassifiedItem
from newsclipper.transaction_dossiers import group_stem, partition_transactions
from newsclipper.transaction_pairs import same_deal_update, transaction_pair
from newsclipper.same_event_reports import corroborated_holder_result, scheduled_merger_coverage
from newsclipper.target_market import bind_named_cross_border_parties, minority_transfer_reports
from newsclipper.taxonomy import (
    CONTROL_BUSINESS_TRANSFER,
    CONTROL_JOINT,
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    CONTROL_UNKNOWN,
    CONTROL_INTERNAL_REORGANIZATION,
    EVENT_IPO,
    EVENT_MARKET_INSIGHT,
    EVENT_GOVERNANCE,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_STARTUP_FUNDING,
    current_event_evidence_text,
    current_transaction_clause,
    effective_event_type,
    effective_story_role,
    is_specific_ipo_event,
    is_specific_minority_equity_event,
    is_specific_startup_funding_event,
)


TITLE_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9&]+")
TITLE_TOKEN_STOPWORDS = {
    "관련",
    "거래",
    "단독",
    "매각",
    "인수",
    "합병",
    "추진",
    "진행",
    "결정",
    "완료",
    "공개매수",
    "투자",
    "투자유치",
    "ipo",
    "m&a",
}


@dataclass(slots=True)
class DailyPreflightResult:
    items: list[ClassifiedItem]
    clusters: list[IssueCluster]
    diagnostics: dict[str, Any]


def _reconcile_personal_share_disposals(items: list[ClassifiedItem]) -> list[dict[str, Any]]:
    """Supply omitted personal-role evidence only for the exact same pair/day.

    A company name alone is not a person. Weak headline parses can join a
    holder/issuer event only when another current article proves that exact
    holder is an individual disposing shares of that exact issuer.
    """
    anchors: dict[tuple[str, str, Any], list[str]] = {}
    for row in items:
        if row.item.origin == "dart" or row.event_type != EVENT_GOVERNANCE or not row.item.published_at:
            continue
        pair = personal_share_disposal_parties(row.item.title, row.item.raw_snippet)
        if pair:
            anchors.setdefault((*pair, row.item.published_at.date()), []).append(row.item.url)
    changes = []
    for row in items:
        if row.item.origin == "dart" or not row.item.published_at:
            continue
        if personal_share_disposal_parties(row.item.title, row.item.raw_snippet):
            continue
        candidates = tuple(sorted({(holder, issuer) for holder, issuer, day in anchors if day == row.item.published_at.date()}))
        pair = personal_share_disposal_parties(
            row.item.title, row.item.raw_snippet, require_person_evidence=False,
            holder_candidates=candidates,
        )
        if not pair:
            continue
        source_urls = anchors.get((*pair, row.item.published_at.date()), [])
        if not source_urls:
            continue
        evidence = {"holder": pair[0], "issuer": pair[1], "corroborated_by": sorted(set(source_urls))}
        row.item.metadata["personal_share_disposal_evidence"] = evidence
        previous_type = row.event_type
        row.event_type = EVENT_GOVERNANCE
        row.story_role = "status_update"
        row.control_effect = CONTROL_UNKNOWN
        changes.append({"url": row.item.url, "previous_type": previous_type, **evidence})
    return changes


def _reconcile_personal_control_sales(items: list[ClassifiedItem]) -> list[dict[str, Any]]:
    """A largest holder's sale of a control stake is the issuer's M&A sale.

    11/25: "이병철 회장, 다올투자증권 지분 매각 추진" (a personal disposal, governance)
    and "이병철 회장, 다올투자증권 경영권 지분 매각 추진" (M&A) were two cards of
    one sale. Only a personal disposal whose own text says the stake carries
    control, on a day when another current headline reports that issuer's
    control sale, becomes the M&A transaction.
    """
    from newsclipper.company_extractor import clean_company_candidate
    from newsclipper.entity_identity import compact_entity_text

    control_issuers: dict[tuple[str, Any], list[str]] = {}
    for row in items:
        if row.item.origin == "dart" or effective_event_type(row) != EVENT_MNA or not row.item.published_at:
            continue
        for match in re.finditer(rf"(?P<issuer>{COMPANY_CORE})\s*경영권\s*(?:지분\s*)?(?:매각|매물|판다)", row.item.title):
            issuer = compact_entity_text(clean_company_candidate(match.group("issuer")))
            if len(issuer) >= 2:
                control_issuers.setdefault((issuer, row.item.published_at.date()), []).append(
                    compact_entity_text(row.item.title))
    changes = []
    for row in items:
        if row.item.origin == "dart" or row.event_type != EVENT_GOVERNANCE or not row.item.published_at:
            continue
        pair = personal_share_disposal_parties(row.item.title, row.item.raw_snippet, require_person_evidence=False)
        day = row.item.published_at.date()
        # One collection window spans about a day, so coverage may straddle midnight.
        anchors = [title for offset in (-1, 0, 1)
                   for title in control_issuers.get((compact_entity_text(pair[1]), day + timedelta(days=offset)), [])] if pair else []
        if not anchors:
            continue
        # The stake carries control by its own text, or the control-sale
        # headline names this same holder.
        if not (re.search(r"경영권", f"{row.item.title} {row.item.raw_snippet}")
                or any(compact_entity_text(pair[0]) in title for title in anchors)):
            continue
        row.event_type = EVENT_MNA
        row.story_role = "transaction"
        row.control_effect = CONTROL_TRANSFER
        evidence = {"holder": pair[0], "issuer": pair[1]}
        row.item.metadata["personal_control_sale_evidence"] = evidence
        changes.append({"url": row.item.url, **evidence})
    return changes


def _absorb_same_acquisition_cards(leg, leg_cluster: IssueCluster, clusters: list[IssueCluster]) -> None:
    """Fold a plain acquisition card into the remaining-stake leg of the same purchase.

    11/25: "포스코인터내셔널, 美 셰일가스전 인수 완료" (``event:deal:셰일가스전|포스코그룹``)
    and the remaining-stake leg bought from 코드에너지 were one purchase shown
    twice. The card must name the leg's exact target and an acquirer of the
    same group; a different target or an unrelated buyer stays separate.
    """
    from newsclipper.entity_identity import compact_entity_text
    from newsclipper.event_history import history_event_id

    if leg.kind != "remaining-stake":
        return
    target = compact_entity_text(leg.target)
    stem = compact_entity_text(group_stem(leg.actor))
    if len(target) < 2 or len(stem) < 2:
        return
    for cluster in list(clusters):
        match = re.fullmatch(r"event:deal:([^|]+)\|([^|]+)\|acquisition", history_event_id(cluster))
        if not match:
            continue
        names = [compact_entity_text(value) for value in match.groups()]
        buyers = [name for name in names if name != target]
        if target not in names or len(buyers) != 1:
            continue
        buyer = compact_entity_text(group_stem(buyers[0]))
        if len(buyer) < 2 or not (stem.startswith(buyer) or buyer.startswith(stem)):
            continue
        for item in cluster.items:
            item.item.metadata["_transaction_leg"] = leg.key
        leg_cluster.items.extend(item for item in cluster.items if item not in leg_cluster.items)
        clusters.remove(cluster)


def run_daily_preflight(items: list[ClassifiedItem]) -> DailyPreflightResult:
    """Apply conservative, same-delivery safety checks.

    Only exact canonical-URL duplicates are removed here.  Event clusters with
    the same trusted history ID are recorded as one delivery-card group; the
    Telegram renderer also coalesces trusted history IDs while preserving
    supporting links.  A remaining high-confidence duplicate group fails
    closed at the card boundary: one representative card is kept while every
    distinct supporting article and material fact remains attached to it.
    """

    canonical_items, url_groups = _dedupe_canonical_urls(items)
    bind_named_cross_border_parties(canonical_items)
    minority_stake_ids = _reconcile_small_stake_titles(canonical_items)
    personal_disposal_reconciliations = _reconcile_personal_share_disposals(canonical_items)
    personal_control_sale_reconciliations = _reconcile_personal_control_sales(canonical_items)
    owner_tender_reconciliations = _reconcile_owner_tender_taxonomy(canonical_items)
    internal_transfer_reconciliations = _reconcile_internal_stake_transfers(canonical_items)
    internal_merger_reconciliations = _reconcile_internal_merger_filings(canonical_items)
    completed_combination_reconciliations = _reconcile_completed_combinations(canonical_items)
    for_transactions, responses = partition_tender_responses(canonical_items)
    remainder, dossiers = partition_transactions(for_transactions)
    clusters = cluster_items(remainder)
    for cluster in clusters:
        stake_ids = {minority_stake_ids.get(id(row)) for row in cluster.items}
        if len(stake_ids) == 1 and None not in stake_ids:
            cluster.key, = stake_ids
            for row in cluster.items:
                row.item.metadata["_coalesced_event_id"] = cluster.key
    for leg, members in dossiers:
        ordered = sort_event_items_for_representative(members)
        leg_cluster = IssueCluster(leg.key, ordered[0], ordered)
        _absorb_same_acquisition_cards(leg, leg_cluster, clusters)
        clusters.append(leg_cluster)
    history_groups = _duplicate_history_event_groups(clusters)
    delivery_clusters = coalesce_history_event_clusters(clusters)
    delivery_clusters, tender_filing_reconciliations = _attach_current_tender_filings(delivery_clusters)
    fallback_candidates = _fallback_duplicate_candidates(delivery_clusters)
    coalesced_groups: list[dict[str, Any]] = []
    guard_passes = 1
    remaining_candidates = fallback_candidates
    while remaining_candidates:
        delivery_clusters, additional_groups = _coalesce_fallback_duplicate_clusters(
            delivery_clusters,
            remaining_candidates,
        )
        coalesced_groups.extend(additional_groups)
        guard_passes += 1
        if guard_passes > len(clusters) + 1:
            raise RuntimeError("Daily delivery duplicate guard did not converge.")
        remaining_candidates = _fallback_duplicate_candidates(delivery_clusters)

    delivery_clusters, sales = fold_corroborated_sales(delivery_clusters, _merge_introduces_price_conflict)
    delivery_clusters, named_folds = _fold_named_transaction_variants(delivery_clusters)
    delivery_clusters, followup_folds = _fold_same_deal_followups(delivery_clusters)
    followup_folds.extend(sales)
    followup_folds.extend(named_folds)
    delivery_clusters, unanchored_merges = _merge_unanchored_same_actor_reports(delivery_clusters)
    followup_folds.extend(unanchored_merges)
    delivery_clusters, sanction_merges = _merge_same_sanction_reports(delivery_clusters)
    followup_folds.extend(sanction_merges)
    delivery_clusters, target_folds = _fold_same_target_sales(delivery_clusters)
    followup_folds.extend(target_folds)
    delivery_clusters, pair_folds = _fold_same_pair_updates(delivery_clusters)
    followup_folds.extend(pair_folds)
    delivery_clusters = group_sale_proposals(delivery_clusters)
    delivery_clusters = group_merger_proposals(delivery_clusters)

    # The named response and legislative topic have already been separated.
    # A committee quoted in both cannot reconnect them through fuzzy matching.
    if responses:
        delivery_clusters = coalesce_history_event_clusters([*delivery_clusters, *responses])
    stage_conflicts = _title_stage_conflicts(canonical_items)
    taxonomy_conflicts = _taxonomy_conflicts(canonical_items, delivery_clusters)
    taxonomy_conflict_clusters = _taxonomy_conflict_cluster_diagnostics(
        delivery_clusters
    )
    entity_identity_groups = entity_identity_diagnostics(canonical_items)
    withheld_taxonomy_event_ids = {
        row["event_id"] for row in taxonomy_conflict_clusters
    }
    if withheld_taxonomy_event_ids:
        delivery_clusters = [
            cluster
            for cluster in delivery_clusters
            if history_event_id(cluster) not in withheld_taxonomy_event_ids
        ]

    delivery_event_ids = [history_event_id(cluster) for cluster in delivery_clusters]
    if len(delivery_event_ids) != len(set(delivery_event_ids)):
        repeated = [key for key, count in Counter(delivery_event_ids).items() if count > 1]
        raise RuntimeError(f"Daily delivery contains duplicate event IDs: {', '.join(repeated)}")

    diagnostics: dict[str, Any] = {
        "status": (
            "warnings"
            if stage_conflicts or taxonomy_conflicts
            else "coalesced"
            if coalesced_groups
            else "ok"
        ),
        "input_items": len(items),
        "transaction_dossiers": [
            {"key": leg.key, "actor": leg.actor, "target": leg.target, "scope": leg.scope,
             "sources": sorted(r.item.url for r in members)} for leg, members in dossiers
        ],
        "output_items": len(canonical_items),
        "owner_tender_taxonomy_reconciliations": owner_tender_reconciliations,
        "personal_share_disposal_reconciliations": personal_disposal_reconciliations,
        "personal_control_sale_reconciliations": personal_control_sale_reconciliations,
        "same_deal_followups_folded": followup_folds,
        "internal_transfer_reconciliations": internal_transfer_reconciliations,
        "internal_merger_reconciliations": internal_merger_reconciliations,
        "completed_combination_reconciliations": completed_combination_reconciliations,
        "tender_filing_reconciliations": tender_filing_reconciliations,
        "canonical_url_duplicates_collapsed": sum(
            int(group["duplicate_count"]) for group in url_groups
        ),
        "canonical_url_duplicate_groups": url_groups,
        "history_event_card_groups_coalesced": sum(
            int(group["cluster_count"]) - 1 for group in history_groups
        ),
        "history_event_duplicate_groups": history_groups,
        # Retain the original keys for compatibility with saved diagnostics.
        # The guard now compares every event pair, not only URL-fallback IDs.
        "article_fallback_duplicate_candidate_count": len(fallback_candidates),
        "article_fallback_duplicate_candidates": [
            {
                key: value
                for key, value in candidate.items()
                if not key.startswith("_")
            }
            for candidate in fallback_candidates[:30]
        ],
        # Legacy keys remain additive/backward compatible, but supporting
        # articles are no longer dropped when duplicate cards are resolved.
        "fallback_duplicate_groups_withheld": [],
        "fallback_duplicate_items_withheld": 0,
        "fallback_duplicate_groups_coalesced": coalesced_groups,
        "fallback_duplicate_cards_coalesced": sum(
            int(group["coalesced_card_count"]) for group in coalesced_groups
        ),
        "fallback_duplicate_articles_preserved": sum(
            int(group["preserved_article_count"]) for group in coalesced_groups
        ),
        "semantic_duplicate_candidate_count": len(fallback_candidates),
        "delivery_duplicate_guard_passes": guard_passes,
        "delivery_card_count": len(delivery_clusters),
        "delivery_event_ids_unique": True,
        "title_stage_conflicts": stage_conflicts,
        "taxonomy_conflicts": taxonomy_conflicts,
        "taxonomy_conflict_cards_withheld": len(taxonomy_conflict_clusters),
        "taxonomy_conflict_articles_withheld": sum(
            int(row["article_count"]) for row in taxonomy_conflict_clusters
        ),
        "taxonomy_conflict_clusters_withheld": taxonomy_conflict_clusters,
        "entity_identity_group_count": len(entity_identity_groups),
        "entity_identity_groups": entity_identity_groups,
    }
    return DailyPreflightResult(
        items=canonical_items,
        clusters=delivery_clusters,
        diagnostics=diagnostics,
    )


def _reconcile_owner_tender_taxonomy(items: list[ClassifiedItem]) -> list[dict[str, Any]]:
    """Carry explicit owner/issuer evidence into matching same-day coverage.

    A headline saying only that an individual buys a stake can be labelled
    M&A or minority equity, while another report identifies the same person's
    existing issuer role and private funding. Reconcile only that named pair
    and current tender/purchase, before clustering; majority voting would hide
    genuine control disagreements. Preserve each article's progress status.
    """
    anchors: list[tuple[ClassifiedItem, str, str]] = []
    for item in items:
        if item.item.origin == "dart" or not is_owner_stake_tender_offer(item.item.title, item.item.raw_snippet):
            continue
        parties = personal_stake_transaction_parties(item.item.title, item.item.raw_snippet)
        if parties:
            anchors.append((item, *(canonical_company_name(party) for party in parties)))
    reconciliations: list[dict[str, Any]] = []
    for item in items:
        if item.item.origin == "dart" or effective_event_type(item) not in {EVENT_MNA, EVENT_MINORITY_EQUITY}:
            continue
        title = item.item.title
        if (item.control_effect in {CONTROL_TRANSFER, CONTROL_BUSINESS_TRANSFER, CONTROL_JOINT}
                or re.search(r"적대적|경영권\s*(?:인수|매각|분쟁)|외부\s*인수|상장폐지", title)):
            continue
        current_purchase = bool(re.search(r"공개\s*매수|지분.{0,30}(?:매입|매수|사들|확대)|지분\s*\d+(?:\.\d+)?\s*%\s*매입", title))
        pending_owner_change = bool(re.search(r"최대주주.{0,10}(?:눈앞|등극|임박)", title) and re.search(r"지분\s*\d+(?:\.\d+)?\s*%\s*공개\s*매수", item.item.raw_snippet))
        if not current_purchase and not pending_owner_change:
            continue
        parties = personal_stake_transaction_parties(title, item.item.raw_snippet)
        named_pair = tuple(canonical_company_name(party) for party in parties) if parties else None
        title_keys = {canonical_company_name(token) for token in TITLE_TOKEN_RE.findall(title)}
        transaction_keys = explicit_transaction_company_keys(item)
        evidence_keys = transaction_keys | title_keys
        matches = []
        for anchor, buyer, issuer in anchors:
            # Do not propagate identity from historical background or a later
            # share purchase by the same person. Missing dates require review.
            if (not item.item.published_at or not anchor.item.published_at
                    or item.item.published_at.date() != anchor.item.published_at.date()):
                continue
            if named_pair and named_pair != (buyer, issuer):
                continue
            if buyer not in title_keys or issuer not in evidence_keys:
                continue
            if transaction_keys - {buyer, issuer}:
                continue
            # Different advertised stake sizes establish different purchases.
            ratio_pattern = r"지분\s*(\d+(?:\.\d+)?)\s*%"
            ratio = re.search(ratio_pattern, title)
            anchor_ratios = {
                float(match[1])
                for other, other_buyer, other_issuer in anchors
                if (other_buyer, other_issuer) == (buyer, issuer)
                and other.item.published_at
                and other.item.published_at.date() == item.item.published_at.date()
                and (match := re.search(ratio_pattern, other.item.title))
            }
            if ratio and anchor_ratios and float(ratio[1]) not in anchor_ratios:
                continue
            matches.append((anchor, buyer, issuer))
        if not matches or len({(buyer, issuer) for _, buyer, issuer in matches}) != 1:
            continue
        anchor, buyer, issuer = matches[0]
        previous = {key: getattr(item, key) for key in ("event_type", "story_role", "control_effect", "stage")}
        item.event_type = EVENT_GOVERNANCE
        item.story_role = "status_update"
        item.control_effect = CONTROL_UNKNOWN
        item.stage = "지배구조/승계"
        evidence = {
            "title": title, "buyer": buyer, "issuer": issuer,
            "anchor_url": anchor.item.url, "previous": previous,
        }
        item.item.metadata["owner_tender_taxonomy_reconciliation"] = evidence
        reconciliations.append(evidence)
    return reconciliations


def _reconcile_internal_stake_transfers(items: list[ClassifiedItem]) -> list[dict[str, Any]]:
    """Use a named parent/subsidiary holding transfer as one current event.

    The source must explicitly say the parent buys a holding from its own
    subsidiary. Group strategy alone, an external purchase and an issuer-only
    filing never provide this evidence. Raw roles are retained in diagnostics.
    """
    pattern = re.compile(
        rf"(?P<buyer>{COMPANY_CORE})(?:가|는|은|이)\s*(?:\d+일\s*)?"
        rf"자회사(?:인)?\s*(?P<seller>{COMPANY_CORE})(?:가|이)\s*"
        rf"보유(?:하고\s*있던|한)\s*(?:계열사\s*)?(?P<target>{COMPANY_CORE})"
        r"(?:\s*\([^)]*\))?\s*(?:지분|보통주)"
    )
    anchors = []
    changes = []
    with entity_identity_context(items):
        for item in items:
            if item.item.origin == 'dart' or not item.item.published_at:
                continue
            current_detail = ' | '.join(
                current_transaction_clause(clause, reference_year=item.item.published_at.year)
                for clause in re.split(r'\s*\|\s*|(?<=[.!?])\s+', item.item.raw_snippet)
            )
            for match in pattern.finditer(current_detail):
                buyer = canonical_company_name(match['buyer'].removesuffix('그룹'))
                seller = canonical_company_name(match['seller'])
                target = canonical_company_name(match['target'])
                if not all((buyer, seller, target)) or len({buyer, seller, target}) != 3:
                    continue
                if not re.search(r"인수|매입|사들|직접|편입", item.item.title + ' ' + match.string[match.end():match.end()+100]):
                    continue
                # An unrelated background paragraph cannot supply the parent.
                if not any(variant.lower() in item.item.title.lower() for variant in entity_name_variants(buyer)):
                    continue
                explicit_targets = explicit_current_transaction_targets(item)
                if pair := headline_equity_parties(item.item.title):
                    explicit_targets.add(canonical_company_name(pair[1]))
                if explicit_targets and target not in explicit_targets:
                    continue
                if re.search(r'인수|매입|사들', item.item.title) and not any(
                    variant.lower() in item.item.title.lower() for variant in entity_name_variants(target)
                ):
                    continue
                anchors.append((item, buyer, seller, target))
        for item in items:
            if item.item.origin == 'dart' or not item.item.published_at:
                continue
            if effective_event_type(item) not in {EVENT_MNA, EVENT_GOVERNANCE, EVENT_MINORITY_EQUITY}:
                continue
            title, detail = item.item.title, item.item.raw_snippet
            if not re.search(r"지배\s*구조|자회사\s*편입|지분.{0,20}(?:인수|매입)", title):
                continue
            matches = []
            for anchor, buyer, seller, target in anchors:
                if item.item.published_at.date() != anchor.item.published_at.date():
                    continue
                explicit_targets = explicit_current_transaction_targets(item)
                if pair := headline_equity_parties(title):
                    explicit_targets.add(canonical_company_name(pair[1]))
                if explicit_targets and target not in explicit_targets:
                    continue
                if re.search(r'별개\s*거래|이전과(?:는)?\s*별개|외부\s*(?:기업|회사).{0,25}인수', detail):
                    continue
                has = lambda name, text: any(re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(variant)}(?=\W|[은는이가의를를]|그룹|$)", text, re.I) for variant in entity_name_variants(name))
                # A concrete acquisition headline needs the same target in
                # the headline; background holdings cannot supply its object.
                if re.search(r'인수|매입|사들', title) and not has(target, title):
                    continue
                if has(buyer, title) and has(seller, detail) and has(target, title + ' ' + detail):
                    matches.append((anchor, buyer, seller, target))
            if not matches or len({(b, s, t) for _, b, s, t in matches}) != 1:
                continue
            anchor, buyer, seller, target = matches[0]
            previous = {key: getattr(item, key) for key in ('event_type','control_effect','story_role')}
            previous['transaction_party_roles'] = item.item.metadata.get('transaction_party_roles')
            item.event_type = EVENT_MNA
            item.control_effect = CONTROL_INTERNAL_REORGANIZATION
            item.story_role = 'transaction'
            item.item.metadata['transaction_party_roles'] = {'buyer':[buyer], 'seller':[seller], 'target':[target]}
            item.item.metadata['transaction_parties'] = [buyer, seller, target]
            evidence = {'buyer':buyer, 'seller':seller, 'target':target, 'anchor_url':anchor.item.url, 'previous':previous}
            item.item.metadata['reconciled_internal_transfer'] = evidence
            changes.append({'title':title, **evidence})
    return changes


def _attach_current_tender_filings(clusters: list[IssueCluster]) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Attach an issuer's offer forms to its sole named current tender offer.

    A target name alone is insufficient: require a direct buyer/target tender
    headline, an actual target-issuer offer form, a single matching bidder and
    an adjacent publication date. Competing bidders or a different filing
    counterparty remain separate. This is presentation support, not invented
    buyer metadata in the filing.
    """
    result, changes = list(clusters), []
    with entity_identity_context([item for cluster in clusters for item in cluster.items]):
        for filing_cluster in list(result):
            if not filing_cluster.items or any(item.item.origin != "dart" for item in filing_cluster.items):
                continue
            if any(not re.search(r"공개매수(?:신고서|설명서)", item.item.title) for item in filing_cluster.items):
                continue
            issuers = {canonical_company_name(item.item.title.split(" - ", 1)[0]) for item in filing_cluster.items}
            if len(issuers) != 1 or not next(iter(issuers)):
                continue
            issuer = next(iter(issuers))
            candidates = []
            for news_cluster in result:
                if news_cluster is filing_cluster:
                    continue
                proofs = []
                for news in news_cluster.items:
                    if news.item.origin == "dart" or not news.item.published_at:
                        continue
                    if not re.search(r"공개\s*매수", news.item.title) or re.search(r"과거|지난해|작년|종료|철회|실패|무산", news.item.title):
                        continue
                    roles = news.item.metadata.get("transaction_party_roles", {})
                    buyers, targets = roles.get("buyer", []), roles.get("target", [])
                    if not isinstance(buyers, list) or not isinstance(targets, list) or len(buyers) != 1 or len(targets) != 1:
                        continue
                    if canonical_company_name(targets[0]) != issuer or buyers[0] not in news.item.title or targets[0] not in news.item.title:
                        continue
                    buyer = canonical_company_name(buyers[0])
                    if not buyer or buyer == issuer:
                        continue
                    compatible = True
                    for filing in filing_cluster.items:
                        if not filing.item.published_at or not 0 <= (filing.item.published_at.date() - news.item.published_at.date()).days <= 1:
                            compatible = False
                            break
                        filing_roles = filing.item.metadata.get("transaction_party_roles", {})
                        named_buyers = filing_roles.get("buyer", [])
                        named_targets = filing_roles.get("target", [])
                        if ((named_buyers and {canonical_company_name(n) for n in named_buyers} != {buyer})
                                or {canonical_company_name(n) for n in named_targets} != {issuer}):
                            compatible = False
                            break
                    if compatible:
                        proofs.append((news, buyer))
                if proofs:
                    candidates.append((news_cluster, proofs))
            if len(candidates) != 1 or len({buyer for _, buyer in candidates[0][1]}) != 1:
                continue
            news_cluster, proofs = candidates[0]
            proof, buyer = proofs[0]
            record = {"target": issuer, "buyer": buyer, "news_url": proof.item.url,
                      "filing_urls": [row.item.url for row in filing_cluster.items]}
            for filing in filing_cluster.items:
                filing.item.metadata["supporting_delivery_evidence"] = record
            combined = IssueCluster(key=news_cluster.key, representative=news_cluster.representative,
                                    items=[*news_cluster.items, *filing_cluster.items])
            result[result.index(news_cluster)] = combined
            result.remove(filing_cluster)
            changes.append(record)
    return result, changes


def _quotes_previous_day_merger_filing(news: ClassifiedItem, filing: ClassifiedItem) -> bool:
    """Accept an overnight report only when it dates this issuer's filing."""
    if not news.item.published_at or not filing.item.published_at:
        return False
    source_day, filing_day = news.item.published_at.date(), filing.item.published_at.date()
    if (source_day - filing_day).days != 1:
        return False
    issuer = filing.item.title.split(" - ", 1)[0].strip()
    if not issuer or "회사합병결정" not in filing.item.title:
        return False
    pattern = re.compile(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(issuer)}(?:은|는|이|가)\s+"
        r"(?:(?P<year>20\d{2})년\s*)?(?:(?P<month>\d{1,2})월\s*)?"
        r"(?P<day>\d{1,2})일\s+[^.!?。|]{0,55}(?:DART|전자공시시스템)"
        r"[^.!?。|]{0,30}제출한\s*주요사항보고서\s*\(회사합병결정\)", re.I,
    )
    for match in pattern.finditer(news.item.raw_snippet):
        # Compare the actual adjacent calendar dates: 31일 may be the previous
        # month; an explicitly written month/year must agree as well.
        if (int(match["day"]) == filing_day.day
                and (not match["month"] or int(match["month"]) == filing_day.month)
                and (not match["year"] or int(match["year"]) == filing_day.year)):
            return True
    return False


def _reconcile_internal_merger_filings(items: list[ClassifiedItem]) -> list[dict[str, Any]]:
    """Use an identified same-day filing's internal-merger fact for its news."""
    changes = []
    with entity_identity_context(items):
        anchors = []
        for row in items:
            metadata = row.item.metadata
            if (row.item.origin != "dart" or not row.item.published_at
                    or metadata.get("transaction_type") != "merger"
                    or metadata.get("internal_reorganization") is not True):
                continue
            names = metadata.get("transaction_party_roles", {}).get("merger_party", [])
            if not isinstance(names, list):
                continue
            pair = {canonical_company_name(name) for name in names if isinstance(name, str)} - {""}
            if len(pair) == 2:
                anchors.append((row, pair))
        if not anchors:
            return changes
        pattern = re.compile(
            rf"^(?P<left>{COMPANY_CORE})\s*[,·ㆍ]\s*(?P<right>{COMPANY_CORE}?)"
            r"(?:와|과)?\s+(?:(?:무증자|소규모|흡수)\s*)?(?:흡수)?합병(?:\s|$)"
        )
        for row in items:
            if row.item.origin == "dart" or not row.item.published_at:
                continue
            title = re.sub(r"^(?:\s*\[[^\]]+\]\s*)+", "", row.item.title)
            match = pattern.match(title)
            if not match or re.search(r"과거|지난해|작년|무산|철회|취소|외부\s*매각|경영권\s*매각", title):
                continue
            pair = {canonical_company_name(match["left"]), canonical_company_name(match["right"])} - {""}
            matches = [anchor for anchor, names in anchors
                       if pair == names and len(pair) == 2
                       and (row.item.published_at.date() == anchor.item.published_at.date()
                            or _quotes_previous_day_merger_filing(row, anchor))]
            if not matches:
                continue
            anchor = max(matches, key=lambda value: value.item.published_at)
            evidence = {
                "parties": sorted(pair), "anchor_url": anchor.item.url,
                "anchor_published_at": anchor.item.published_at.isoformat(),
                "evidence_field": "internal_reorganization",
                "previous_control_effect": row.control_effect,
            }
            row.control_effect = CONTROL_INTERNAL_REORGANIZATION
            row.event_type = EVENT_MNA
            row.item.metadata["reconciled_internal_merger"] = evidence
            changes.append({"title": row.item.title, **evidence})
    return changes


def _reconcile_completed_combinations(items: list[ClassifiedItem]) -> list[dict[str, Any]]:
    """Bind acquire/merge wording when the same completed pair is explicit."""
    changes = []
    with entity_identity_context(items):
        anchors = []
        for item in items:
            match = re.match(rf"(?P<left>{COMPANY_CORE})\s*[·ㆍ]\s*(?P<right>{COMPANY_CORE})\s*합병\s*완료", item.item.title)
            if item.event_type != EVENT_MNA or item.deal_status != 'completed' or not match:
                continue
            pair = {canonical_company_name(match['left']), canonical_company_name(match['right'])} - {''}
            # Existing identity extraction can expand a short title name from
            # this report's explicit lead (e.g. Warner -> Warner Discovery).
            existing = issue_key(item)
            if existing.startswith('deal:') and existing.endswith('|merger'):
                contextual = set(existing.removeprefix('deal:').rsplit('|', 1)[0].split('|'))
                if len(contextual) == 2 and any(name in contextual for name in pair):
                    pair = contextual
            if len(pair) == 2:
                anchors.append((item, pair))
        for item in items:
            if item.event_type != EVENT_MNA or item.deal_status != 'completed' or not item.item.published_at:
                continue
            matches = []
            text = item.item.title + ' ' + item.item.raw_snippet
            for anchor, pair in anchors:
                if not anchor.item.published_at or item.item.published_at.date() != anchor.item.published_at.date():
                    continue
                if not all(any(v.lower() in text.lower() for v in entity_name_variants(name)) for name in pair):
                    continue
                # Both full participants, or one explicit acquirer plus a
                # short target expanded by the current completion sentence.
                title_names = [name for name in pair if any(v.lower() in item.item.title.lower() for v in entity_name_variants(name))]
                if len(title_names) < 1:
                    continue
                if len(title_names) == 1 and not re.search(r"인수(?:를)?\s*(?:완료|마무리)", item.item.raw_snippet):
                    continue
                matches.append((anchor, pair))
            if not matches or len({frozenset(pair) for _, pair in matches}) != 1:
                continue
            anchor, pair = matches[0]
            evidence = {'parties': sorted(pair), 'anchor_url': anchor.item.url}
            item.item.metadata['completed_combination_identity'] = evidence
            changes.append({'title': item.item.title, **evidence})
    return changes


def coalesce_history_event_clusters(
    items_or_clusters: list[ClassifiedItem] | list[IssueCluster],
) -> list[IssueCluster]:
    """Return one presentation cluster per trusted history event ID.

    Every member is retained so the winning card can still expose supporting
    news and DART links.  This is intentionally a presentation operation; it
    does not rewrite the event ledger or silently equate different article
    fallback IDs.
    """

    if not items_or_clusters:
        return []
    first = items_or_clusters[0]
    clusters = (
        list(items_or_clusters)
        if isinstance(first, IssueCluster)
        else cluster_items(list(items_or_clusters))
    )

    grouped: dict[str, list[ClassifiedItem]] = {}
    order: list[str] = []
    for cluster in clusters:
        event_id = history_event_id(cluster)
        if event_id not in grouped:
            grouped[event_id] = []
            order.append(event_id)
        known_objects = {id(item) for item in grouped[event_id]}
        grouped[event_id].extend(
            item for item in cluster.items if id(item) not in known_objects
        )

    result: list[IssueCluster] = []
    for event_id in order:
        members = sort_event_items_for_representative(grouped[event_id])
        representative = members[0]
        result.append(
            IssueCluster(
                key=event_id,
                representative=representative,
                items=members,
            )
        )
    return result


def canonical_article_url(value: str) -> str:
    """Return a comparison key that ignores presentation and tracking noise."""

    return canonical_article_url_key(value)


def _dedupe_canonical_urls(
    items: list[ClassifiedItem],
) -> tuple[list[ClassifiedItem], list[dict[str, Any]]]:
    groups: dict[str, list[tuple[int, ClassifiedItem]]] = {}
    passthrough: list[tuple[int, ClassifiedItem]] = []
    for index, item in enumerate(items):
        key = canonical_article_url(item.item.url)
        if not key:
            passthrough.append((index, item))
            continue
        groups.setdefault(key, []).append((index, item))

    retained: list[tuple[int, ClassifiedItem]] = list(passthrough)
    diagnostics: list[dict[str, Any]] = []
    for key, members in groups.items():
        representative_index, representative = max(
            members,
            key=lambda value: (event_representative_sort_key(value[1]), -value[0]),
        )
        retained.append((min(index for index, _item in members), representative))
        if len(members) <= 1:
            continue
        diagnostics.append(
            {
                "canonical_url": key,
                "duplicate_count": len(members) - 1,
                "representative_title": representative.item.title,
                "sources": sorted(
                    {
                        member.item.source
                        for _index, member in members
                        if member.item.source.strip()
                    }
                ),
            }
        )

    retained.sort(key=lambda value: value[0])
    diagnostics.sort(key=lambda value: str(value["canonical_url"]))
    return [item for _index, item in retained], diagnostics


def _duplicate_history_event_groups(
    clusters: list[IssueCluster],
) -> list[dict[str, Any]]:
    grouped: dict[str, list[IssueCluster]] = {}
    for cluster in clusters:
        grouped.setdefault(history_event_id(cluster), []).append(cluster)

    diagnostics: list[dict[str, Any]] = []
    for event_id, members in grouped.items():
        if len(members) <= 1:
            continue
        diagnostics.append(
            {
                "event_id": event_id,
                "cluster_count": len(members),
                "item_count": sum(len(cluster.items) for cluster in members),
                "titles": sorted(
                    {cluster.representative.item.title for cluster in members}
                ),
            }
        )
    diagnostics.sort(key=lambda value: str(value["event_id"]))
    return diagnostics


@dataclass
class _FallbackIdentity:
    """Identity facts for one cluster during a single read-only comparison pass."""
    cluster: IssueCluster

    @cached_property
    def event_id(self) -> str:
        return history_event_id(self.cluster)

    @cached_property
    def debug(self) -> dict[str, object]:
        return issue_debug(self.cluster.representative)

    @cached_property
    def primary_pair(self) -> tuple[str, str] | None:
        return _issue_key_party_pair(self.cluster.representative, self.debug)

    @cached_property
    def resolved_pairs(self) -> set[tuple[str, str]]:
        # Resolve against the article's own registry, never a different
        # cluster's or a previously merged version of this cluster.
        result = set()
        for row in self.cluster.items:
            if row.item.origin == "dart":
                continue
            if row is self.cluster.representative:
                debug, pair = self.debug, self.primary_pair
            else:
                debug = issue_debug(row)
                pair = _issue_key_party_pair(row, debug)
            if pair:
                names = {compact_entity_text(str(value)) for value in debug.get("canonical_entities", [])}
                if all(name in names for name in pair):
                    result.add(pair)
        return result


def _fallback_duplicate_candidates(
    clusters: list[IssueCluster],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    profiles = [_FallbackIdentity(cluster) for cluster in clusters]
    for left_index, left_profile in enumerate(profiles):
        left, left_id = left_profile.cluster, left_profile.event_id
        if left_id.startswith("event:leg:"):
            continue
        left_debug = left_profile.debug
        for right_index in range(left_index + 1, len(profiles)):
            right_profile = profiles[right_index]
            right, right_id = right_profile.cluster, right_profile.event_id
            if left_id == right_id or right_id.startswith("event:leg:"):
                continue
            right_debug = right_profile.debug
            reason = _fallback_candidate_reason(left_profile, right_profile)
            if not reason:
                continue
            candidates.append(
                {
                    "reason": reason,
                    "_left_index": left_index,
                    "_right_index": right_index,
                    "_subjectless_funding_index": (
                        left_index
                        if reason.startswith("subjectless-funding-")
                        and not left_debug.get("canonical_entities")
                        else right_index
                        if reason.startswith("subjectless-funding-")
                        and not right_debug.get("canonical_entities")
                        else None
                    ),
                    "event_ids": sorted([left_id, right_id]),
                    "titles": sorted(
                        [
                            left.representative.item.title,
                            right.representative.item.title,
                        ]
                    ),
                }
            )
    # A target-less report can resemble two same-issuer filings. It must not
    # bridge their independently evidenced targets into a single component.
    neighbours: dict[int, set[int]] = {}
    for candidate in candidates:
        a, b = int(candidate["_left_index"]), int(candidate["_right_index"])
        neighbours.setdefault(a, set()).add(b)
        neighbours.setdefault(b, set()).add(a)
    ambiguous = {
        index for index, matches in neighbours.items()
        if any(
            _cluster_scope_conflict(clusters[a], clusters[b])
            for a in matches for b in matches if a < b
        )
    }
    candidates = [candidate for candidate in candidates if not (
        candidate["_left_index"] in ambiguous or candidate["_right_index"] in ambiguous
    )]
    subjectless_match_counts = Counter(
        int(index)
        for candidate in candidates
        if (index := candidate.get("_subjectless_funding_index")) is not None
    )
    candidates = [
        candidate
        for candidate in candidates
        if (
            candidate.get("_subjectless_funding_index") is None
            or subjectless_match_counts[
                int(candidate["_subjectless_funding_index"])
            ]
            == 1
        )
    ]
    candidates.sort(
        key=lambda value: (
            str(value["reason"]),
            tuple(value["event_ids"]),
        )
    )
    return candidates


_SAME_DEAL_BRIDGE_REASONS = ("shared-issue-key-parties:", "seller-buyer-bridge:", "owner-unit-variant:")


def _owner_unit_variant(left: _FallbackIdentity, right: _FallbackIdentity) -> str:
    """One sale keyed by the company and by a unit named only in a snippet.

    11/09: "홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항" became
    ownership-transfer:홈플러스대형마트사업부 from its snippet ("대형마트 사업부
    매각도 지연"), beside ownership-transfer:홈플러스 for the same headline
    elsewhere. When no headline of the unit card names the unit, it reports
    the company's sale; a headline that names the unit ("…대형마트 사업부
    매각") may be a separate sale and stays apart.
    """
    prefix = "event:ownership-transfer:"
    left_id, right_id = left.event_id, right.event_id
    if not (left_id.startswith(prefix) and right_id.startswith(prefix)):
        return ""
    owner_id, unit_id, unit_cluster = sorted(
        ((left_id, right_id, right.cluster), (right_id, left_id, left.cluster)), key=lambda row: len(row[0]))[0]
    owner, unit_subject = owner_id.removeprefix(prefix), unit_id.removeprefix(prefix)
    unit = unit_subject.removeprefix(owner)
    if len(owner) < 2 or unit == unit_subject or not re.fullmatch(r"[가-힣A-Za-z0-9]{1,12}(?:사업부문|사업부|공장)", unit):
        return ""
    if any(unit in compact_entity_text(item.item.title) for item in unit_cluster.items):
        return ""
    return owner + "|" + unit


def _coalesce_fallback_duplicate_clusters(
    clusters: list[IssueCluster],
    candidates: list[dict[str, Any]],
) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Fail closed to one card while preserving every supporting article.

    Candidate components are merged at the delivery boundary.  This keeps
    source URLs and material facts available to event history instead of
    deleting the losing card's evidence.
    """

    if not candidates:
        return clusters, []

    parents = list(range(len(clusters)))
    members = [{index} for index in range(len(clusters))]

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int, *, guard_withholding: bool = False) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            if any(_cluster_scope_conflict(clusters[a], clusters[b])
                   for a in members[left_root] for b in members[right_root]):
                return
            if guard_withholding and _merge_would_be_withheld(
                    [clusters[index] for index in sorted(members[left_root] | members[right_root])]):
                return
            retained, consumed = min(left_root, right_root), max(left_root, right_root)
            parents[consumed] = retained
            members[retained].update(members[consumed])

    involved: set[int] = set()
    # Same-deal reasons that join differently keyed cards go last and are
    # checked against the whole component they would create.
    late = [candidate for candidate in candidates
            if str(candidate["reason"]).startswith(_SAME_DEAL_BRIDGE_REASONS)]
    for candidate in [candidate for candidate in candidates if candidate not in late] + late:
        left_index = int(candidate["_left_index"])
        right_index = int(candidate["_right_index"])
        involved.update((left_index, right_index))
        union(left_index, right_index, guard_withholding=candidate in late)

    components: dict[int, list[int]] = {}
    for index in range(len(clusters)):
        components.setdefault(find(index), []).append(index)

    result: list[IssueCluster] = []
    diagnostics: list[dict[str, Any]] = []
    for indexes in sorted(components.values(), key=min):
        if len(indexes) == 1:
            result.append(clusters[indexes[0]])
            continue
        pairs = {pair for index in indexes for item in clusters[index].items
                 if (pair := _issue_key_party_pair(item))}
        winner_index = max(
            indexes,
            key=lambda index: (
                not history_event_id(clusters[index]).startswith("event:article:"),
                # Prefer the card whose headline names both parties of the deal
                # ("…계열사 아이리드비엠에스 경영권 매각") over a seller-only one.
                any(all(name in compact_entity_text(clusters[index].representative.item.title) for name in pair)
                    for pair in pairs),
                len(clusters[index].items),
                event_representative_sort_key(clusters[index].representative),
                -index,
            ),
        )
        members = [
            member
            for index in indexes
            for member in clusters[index].items
        ]
        unique_members = sort_event_items_for_representative(
            list({id(member): member for member in members}.values())
        )
        representative = unique_members[0]
        winner_id = history_event_id(clusters[winner_index])
        if not winner_id.startswith(("event:article:", "event:leg:")):
            # Mixed member keys cannot rebuild one trusted ID; keep the
            # winner's so the next day still finds this deal's history.
            for member in unique_members:
                member.item.metadata["_coalesced_event_id"] = winner_id
        result.append(
            IssueCluster(
                key=winner_id,
                representative=representative,
                items=unique_members,
            )
        )
        diagnostics.append(
            {
                "retained_title": clusters[winner_index].representative.item.title,
                "coalesced_titles": sorted(
                    {
                        clusters[index].representative.item.title
                        for index in indexes
                        if index != winner_index
                    }
                ),
                "coalesced_card_count": len(indexes) - 1,
                "preserved_article_count": len(unique_members),
            }
        )

    diagnostics.sort(key=lambda value: str(value["retained_title"]))
    return coalesce_history_event_clusters(result), diagnostics


def _cluster_scope_conflict(left: IssueCluster, right: IssueCluster) -> bool:
    return any(transaction_scope_conflict(a, b) for a in left.items for b in right.items)


def _fallback_candidate_reason(left_profile: _FallbackIdentity, right_profile: _FallbackIdentity) -> str:
    left, right = left_profile.cluster, right_profile.cluster
    # The second merge pass must preserve the same editorial boundary as
    # cluster_items: a market roundup is not evidence for an individual sale.
    if ((left.representative.event_type == EVENT_MARKET_INSIGHT)
            != (right.representative.event_type == EVENT_MARKET_INSIGHT)):
        return ""
    # Resolve cheap entity/action/title support before the stricter scope
    # parser. Most all-pairs comparisons cannot possibly merge.
    reason = _unscoped_fallback_candidate_reason(left_profile, right_profile)
    if reason and _cluster_scope_conflict(left, right):
        return ""
    return reason


def _unscoped_fallback_candidate_reason(left_profile: _FallbackIdentity, right_profile: _FallbackIdentity) -> str:
    left, right = left_profile.cluster, right_profile.cluster
    left_debug, right_debug = left_profile.debug, right_profile.debug
    left_entities = {
        str(value)
        for value in left_debug.get("canonical_entities", [])
        if str(value).strip()
    }
    right_entities = {
        str(value)
        for value in right_debug.get("canonical_entities", [])
        if str(value).strip()
    }
    shared_entities = sorted(left_entities.intersection(right_entities))
    left_action = str(left_debug.get("action") or "")
    right_action = str(right_debug.get("action") or "")
    compatible_action = _compatible_action(left_action, right_action)
    left_headline_action = _headline_transaction_action(
        left.representative.item.title
    )
    right_headline_action = _headline_transaction_action(
        right.representative.item.title
    )
    funding_reason = _funding_amount_topic_fallback_reason(
        left,
        right,
        left_entities=left_entities,
        right_entities=right_entities,
    )
    if funding_reason:
        return funding_reason
    if (
        effective_event_type(left.representative) == EVENT_IPO
        and effective_event_type(right.representative) == EVENT_IPO
    ):
        left_issuers = _ipo_primary_issuer_keys(left, left_debug)
        right_issuers = _ipo_primary_issuer_keys(right, right_debug)
        # IPO milestones are repetitive by construction.  Words such as
        # "코스닥 상장예비심사 승인" therefore cannot prove that two cards
        # describe the same issuer.  Require a positive issuer overlap before
        # any of the generic entity/title fallbacks below can join them.
        #
        # Use only the representative issuer here.  A multi-issuer roundup can
        # be supporting coverage for one specific issuer, but it must not
        # become a transitive bridge that combines every issuer in the roundup
        # into one event.
        if not left_issuers or not right_issuers:
            return ""
        if left_issuers.isdisjoint(right_issuers):
            return ""

    left_tokens = _title_tokens(left.representative.item.title)
    right_tokens = _title_tokens(right.representative.item.title)
    overlap = left_tokens.intersection(right_tokens)
    union = left_tokens.union(right_tokens)
    similarity = len(overlap) / max(len(union), 1)

    if len(shared_entities) >= 2 and compatible_action:
        return "shared-entity-and-action:" + "|".join(shared_entities[:3])
    same_kind = (effective_event_type(left.representative) == effective_event_type(right.representative)
                 and effective_story_role(left.representative) in {"transaction", "status_update"}
                 and effective_story_role(right.representative) in {"transaction", "status_update"})
    key_pair = left_profile.primary_pair if same_kind else None
    if key_pair and key_pair == right_profile.primary_pair and not _merge_would_be_withheld([left, right]):
        # 11/13: "일동제약, 계열사 매각설에…" omits the subsidiary its own
        # issue key already names; both cards are 아이리드비엠에스's sale.
        return "shared-issue-key-parties:" + "|".join(key_pair)
    bridge = _seller_buyer_bridge(left_profile, right_profile) if same_kind else ""
    if bridge and not _merge_would_be_withheld([left, right]):
        return "seller-buyer-bridge:" + bridge
    owner_unit = _owner_unit_variant(left_profile, right_profile) if same_kind else ""
    if owner_unit and not _merge_would_be_withheld([left, right]):
        return "owner-unit-variant:" + owner_unit
    if (
        len(shared_entities) >= 2
        and left_headline_action
        and left_headline_action == right_headline_action
    ):
        return (
            f"shared-entity-headline-{left_headline_action}:"
            + "|".join(shared_entities[:3])
        )
    if (
        shared_entities
        and compatible_action
        and len(overlap) >= 2
        and similarity >= 0.35
    ):
        return "shared-entity-title-match:" + "|".join(shared_entities[:3])
    # Repetitive M&A headline language is not an entity identity signal.
    # Without at least one shared company, two unrelated transactions can have
    # near-identical titles and must remain separate cards.
    if _matching_related_dart_filing_signature(left, right):
        return "related-dart-filing-signature"
    return ""


def _issue_key_party_pair(item: ClassifiedItem, debug: dict[str, object] | None = None) -> tuple[str, str] | None:
    """The two companies of a sale or acquisition issue key, if exactly two."""
    if item.item.origin == "dart":
        return None
    key = str(debug["key"]) if debug is not None and "key" in debug else issue_key(item)
    match = re.fullmatch(r"(?:deal|company):([^|:]+)\|([^|:]+)\|(acquisition|sale-process|control-transfer)", key)
    if not match or match.group(1) == match.group(2):
        return None
    # Both names must be recognized companies of this article, not words
    # such as "시설" that a loose parse left in the key.
    if debug is None:
        debug = issue_debug(item)
    known = {compact_entity_text(str(value)) for value in debug.get("canonical_entities", [])}
    known |= {compact_entity_text(str(value)) for value in item.item.metadata.get("companies", []) or []}
    if not all(compact_entity_text(name) in known for name in (match.group(1), match.group(2))):
        return None
    return tuple(sorted((match.group(1), match.group(2))))


_FOLLOWUP_GENERIC_TOKENS = {
    "인수", "매각", "추진", "협상", "지분", "투자", "검토", "완료", "계약", "체결", "본계약", "단독", "속보", "종합",
    "해외", "국내", "진출", "확대", "전략", "기업", "업체", "사업", "시장", "글로벌", "미국", "일본", "중국", "유럽",
    "美", "日", "中", "본격화", "가능성", "전망", "기대", "확보", "통해", "위한", "나선다", "나서", "인수합병", "m&a",
}


_SALE_WORD_RE = re.compile(r"매물|매각|인수|원매자|경영권|새\s*주인")


def _anchor_sale_subject(anchor: IssueCluster) -> set[str]:
    """The company changing hands in an ownership-transfer card, with its aliases."""
    from newsclipper.issues import CANONICAL_ENTITY_ALIASES

    event_id = history_event_id(anchor)
    if not event_id.startswith("event:ownership-transfer:"):
        return set()
    subject = event_id.removeprefix("event:ownership-transfer:")
    if len(subject) < 3:
        return set()
    # The card's own headline must present the company as the one being sold
    # ("다올투자증권, 경영권 매각설에…"); an ID that merely names a party
    # ("영풍·MBK, 공개매수가 인상에도 콜옵션…") is no sale of that party.
    if not any(re.search(re.escape(subject) + r".{0,12}(?:매각|매물|경영권|새주인|인수전)",
                         compact_entity_text(item.item.title))
               for item in anchor.items if item.item.origin != "dart"):
        return set()
    aliases = {subject}
    for key, values in CANONICAL_ENTITY_ALIASES.items():
        forms = {compact_entity_text(key)} | {compact_entity_text(value) for value in values}
        if subject in forms:
            aliases |= forms
    return {alias for alias in aliases if len(alias) >= 3}


def _anchored_deal_cluster(cluster: IssueCluster) -> bool:
    event_id = history_event_id(cluster)
    return (event_id.startswith(("event:ownership-transfer:", "event:deal:", "event:alias:", "event:leg:"))
            and effective_story_role(cluster.representative) in {"transaction", "status_update"}
            and effective_event_type(cluster.representative) in {EVENT_MNA, EVENT_MINORITY_EQUITY})


def _cluster_party_names(cluster: IssueCluster) -> set[str]:
    names: set[str] = set()
    for item in cluster.items:
        roles = item.item.metadata.get("transaction_party_roles")
        if isinstance(roles, dict):
            for values in roles.values():
                if isinstance(values, list):
                    names.update(compact_entity_text(str(value)) for value in values)
        if pair := _issue_key_party_pair(item):
            names.update(pair)
    return {name for name in names if len(name) >= 2}


_WIRE_SERVICE_RE = re.compile(r"블룸버그|로이터|월스트리트저널|WSJ|CNBC|AFP|연합뉴스|외신|닛케이|파이낸셜타임스|FT", re.IGNORECASE)


def _headline_actor_or_first_company(item: ClassifiedItem) -> str:
    actor = _headline_actor_key(item.item.title)
    if actor:
        return actor
    # A speaker lead ("삼성생명 \"해외 M&A 검토…\"") heads the headline too.
    # A wire service quoting someone ("블룸버그 “삼성전자…”") is not the actor.
    speaker = re.match(r"^\s*(?:\[[^\]]*\]\s*)?([가-힣A-Za-z0-9&·]{2,})\s*[\"“‘']", item.item.title)
    if speaker and not _WIRE_SERVICE_RE.fullmatch(speaker.group(1)):
        return compact_entity_text(speaker.group(1))
    candidates = item.item.metadata.get("company_candidates_by_source")
    titles = candidates.get("title", []) if isinstance(candidates, dict) else []
    return compact_entity_text(str(titles[0])) if titles else ""


def _distinctive_title_tokens(title: str, exclude: set[str]) -> set[str]:
    tokens = {compact_entity_text(token) for token in TITLE_TOKEN_RE.findall(title)}
    return {token for token in tokens if len(token) >= 2 and token not in _FOLLOWUP_GENERIC_TOKENS
            and not any(_same_company(token, name) or token in name or name in token for name in exclude)}


def _buyer_named_as_target(cluster: IssueCluster) -> bool:
    """An ID that names the headline buyer as the company changing hands.

    "블룸버그 “삼성전자 美 데이터센터 냉각전문기업 인수 추진”" names no target,
    so its ID fell back to ownership-transfer:삼성전자. That is no deal identity.
    """
    event_id = history_event_id(cluster)
    if len(cluster.items) != 1 or not event_id.startswith("event:ownership-transfer:"):
        return False
    title = cluster.representative.item.title
    if re.search(r"매각|매물|팔아|판다|새\s*주인", title):
        return False
    subject = event_id.removeprefix("event:ownership-transfer:")
    compact_title = compact_entity_text(title)
    position = compact_title.find(subject)
    return bool(subject) and position >= 0 and "인수" in compact_title[position + len(subject):]


_TOKEN_PARTICLE_TAIL_RE = re.compile(r"(?:에서도|에서|서도|에도|으로|에게|까지|부터|에|서|도|은|는|이|가|을|를|의|로|와|과|만)")


_STATUS_CHANGE_FACTS = {"status:process-delayed", "status:process-restart", "status:failed",
                        "status:preferred-bidder", "status:binding-bid", "status:preliminary-bid",
                        "status:due-diligence", "status:contract", "status:completed"}


def _shared_status_change(left: IssueCluster, right: IssueCluster) -> bool:
    """Both cards report the same change of deal status today.

    11/09: "[단독] 홈플러스 M&A 장기화…인수 제안 상시 접수 추진" shares no
    headline word with "홈플러스, 급여·납품대금 줄줄이 밀려…매각 협상도 난항",
    but both report the dropped deadline for letters of intent.
    """
    from newsclipper.event_history import material_event_facts

    return bool(material_event_facts(left) & material_event_facts(right) & _STATUS_CHANGE_FACTS)


def _title_tokens_overlap(left: set[str], right: set[str]) -> bool:
    """Shared headline words, allowing a particle on one side ("몽골" and "몽골서도")."""
    for a in left:
        for b in right:
            if a == b:
                return True
            short, long = sorted((a, b), key=len)
            if len(short) >= 2 and long.startswith(short) and _TOKEN_PARTICLE_TAIL_RE.fullmatch(long[len(short):]):
                return True
    return False


def _reconcile_small_stake_titles(items: list[ClassifiedItem]) -> dict[int, str]:
    # Becoming the largest shareholder does not by itself establish control.
    # Reconcile only matching named purchases in the same collection, and
    # never override an explicit acquisition of control or management rights.
    named_stakes: dict[tuple[str, str, str], list[ClassifiedItem]] = {}
    for item in items:
        item.item.metadata.pop("_corroborated_stake_purchase", None)
        if item.item.origin != "dart" and (parties := headline_percentage_purchase(item.item.title)):
            if 0 < float(parties[2]) < 50:
                named_stakes.setdefault(parties, []).append(item)
    reconciled = {}
    for (buyer, target, pct), reports in named_stakes.items():
        if sum(pair[:2] == (buyer, target) for pair in named_stakes) != 1:
            continue
        if not any(row.event_type == EVENT_MINORITY_EQUITY and row.control_effect == CONTROL_NON_CONTROL for row in reports):
            continue
        control = r"경영권|지배권|공동\s*지배|이사회\s*과반"
        if any(re.search(control, row.item.title + " " + row.item.raw_snippet) for row in reports):
            continue
        if not any("최대" in row.item.title for row in reports):
            continue
        names = {compact_entity_text(alias) for alias in entity_name_variants(target)} | {target}
        anchors = [(row.item.url, row.item.published_at) for row in reports if row.item.url and row.item.published_at]
        for row in items:
            if row.item.origin == "dart" or re.search(control, row.item.title + " " + row.item.raw_snippet):
                continue
            if row not in reports:
                holder = re.match(rf"^\s*({COMPANY_CORE})\s*[,，]\s*['‘“\"]?({COMPANY_CORE}(?: +{COMPANY_CORE})?)"
                                  r"['’”\"]?\s+최대\s*주주(?:로|\s*등극|\s*된다)", row.item.title)
                if not holder or canonical_company_name(holder[1]) != buyer:
                    continue
                shown = compact_entity_text(holder[2])
                percentages = re.findall(r"지분\s*(\d+(?:\.\d+)?)\s*%", row.item.title + " " + row.item.raw_snippet)
                if any(value != pct for value in percentages):
                    continue
                if (canonical_company_name(holder[2]) != target
                    and not (pct in percentages and any(name.endswith(shown) and name in compact_entity_text(row.item.raw_snippet)
                                                        for name in names))):
                    continue
            sources = sorted({url for url, published in anchors if row.item.published_at
                              and abs(published - row.item.published_at) <= timedelta(hours=36)})
            if not sources:
                continue
            if row.event_type in {EVENT_GOVERNANCE, EVENT_MNA} and re.search(r"최대\s*주주", row.item.title):
                row.event_type = EVENT_MINORITY_EQUITY
                row.control_effect = CONTROL_NON_CONTROL
                row.story_role = "transaction"
            if row.event_type == EVENT_MINORITY_EQUITY:
                row.item.metadata["_corroborated_stake_purchase"] = {
                    "buyer": buyer, "issuer": target, "stake_pct": pct, "sources": sources,
                }
                reconciled[id(row)] = "event:deal:" + "|".join(sorted((buyer, target))) + "|strategic-stake"
    for reports, buyer, issuer, seller, pct in minority_transfer_reports(items):
        key = "event:deal:" + "|".join(sorted((buyer.casefold(), issuer.casefold()))) + "|strategic-stake"
        for row in reports:
            row.event_type, row.control_effect = EVENT_MINORITY_EQUITY, CONTROL_NON_CONTROL
            row.story_role = "transaction"
            row.item.metadata["transaction_party_roles"] = {"seller": [seller], "target": [issuer], "buyer": [buyer]}
            row.item.metadata["transaction_parties"] = [seller, issuer, buyer]
            row.item.metadata["_corroborated_stake_purchase"] = {
                "buyer": buyer, "issuer": issuer, "stake_pct": pct, "sources": [r.item.url for r in reports],
                "buyer_report": row is reports[0],
            }
            reconciled[id(row)] = key
    return reconciled


def _named_transaction_anchors(cluster: IssueCluster) -> set[tuple[str, str, str, str]]:
    event_id = history_event_id(cluster)
    if match := re.fullmatch(r"event:capital-market:([^|:]+)\|([^|:]+):spac-merger", event_id):
        if any(spac_merger_vote_passed(row.item.title, row.item.raw_snippet) for row in cluster.items):
            return {("spac_vote", match[2], match[1], "")}
    if match := re.fullmatch(r"event:ownership-transfer:([a-z]{2,})([가-힣]{2,})", event_id):
        if effective_event_type(cluster.representative) == EVENT_MINORITY_EQUITY:
            return {("minority_sale", match[1], match[2], "")}
    match = re.fullmatch(r"event:deal:([^|:]+)\|([^|:]+)\|acquisition", event_id)
    if not match or match[1] == match[2]:
        return set()
    parties = {match[1], match[2]}
    anchors = set()
    for row in cluster.items:
        for relation in re.finditer(
            rf"(?P<brand>{COMPANY_CORE})['’”\"]*\s+운영사(?:인)?\s+['‘“\"]*(?P<operator>{COMPANY_CORE})",
            row.item.title + " " + row.item.raw_snippet,
        ):
            operator = canonical_company_name(relation["operator"].removesuffix("의"))
            brand = compact_entity_text(relation["brand"])
            if operator in parties and brand in compact_entity_text(row.item.title):
                buyer, = parties - {operator}
                if buyer in compact_entity_text(row.item.title):
                    anchors.add(("brand_acquisition", buyer, brand, operator))
    return anchors


def _fold_named_transaction_variants(clusters: list[IssueCluster]) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Attach an abbreviated report only to a unique, source-named deal."""
    anchors = [(cluster, *evidence) for cluster in clusters for evidence in _named_transaction_anchors(cluster)]
    anchor_ids = {id(anchor) for anchor, *_ in anchors}
    folded = set()
    changes = []
    for cluster in clusters:
        row = cluster.representative
        title = row.item.title
        event_type = effective_event_type(row)
        if id(cluster) in anchor_ids or any(item.item.origin == "dart" for item in cluster.items):
            continue
        matches = {}
        for anchor, kind, first, second, operator in anchors:
            anchor_date = anchor.representative.item.published_at
            if not row.item.published_at or not anchor_date or abs(row.item.published_at - anchor_date) > timedelta(hours=36):
                continue
            if event_type != effective_event_type(anchor.representative):
                continue
            if kind == "spac_vote":
                named_partners = {
                    canonical_company_name(name["subject"])
                    for item in cluster.items for text in (item.item.title, item.item.raw_snippet)
                    for name in SPAC_COMPANY_IN_TITLE_RE.finditer(text)
                }
                match = (canonical_company_name(title.split(",", 1)[0]) == first
                         and spac_merger_vote_passed(title, row.item.raw_snippet)
                         and named_partners.issubset({second}))
            elif kind == "minority_sale":
                # SK '리밸런싱 마지막 퍼즐' 팜테코 소수지분 매각 and SK팜테코.
                match = re.search(rf"(?<![a-z가-힣]){re.escape(first)}\s+['‘“][^'’”]+['’”]\s*"
                                  rf"{re.escape(second)}\s+소수\s*지분\s*매각", title, flags=re.I)
            else:
                dense = compact_entity_text(title)
                match = (first in dense and second in dense and re.search(r"인수|품는다|품었다|경영권\s*확보", title)
                         and not re.search(r"상표권|라이선스|영업권|인수설|인수가격|성공\s*스토리", title))
            if not match:
                continue
            if kind == "brand_acquisition":
                # DART names the legal target, while a news headline may
                # name its brand. Only relax that distinction for this deal.
                if any(not explicit_current_transaction_targets(item).issubset({operator, second})
                       or first not in compact_entity_text(item.item.title)
                       or second not in compact_entity_text(item.item.title)
                       for item in cluster.items):
                    continue
                if not any(operator in compact_entity_text(item.item.raw_snippet) for item in cluster.items):
                    continue
                matches[id(anchor)] = (anchor, kind)
            elif not _cluster_scope_conflict(anchor, cluster):
                matches[id(anchor)] = (anchor, kind)
        if len(matches) != 1:
            continue
        anchor, kind = next(iter(matches.values()))
        anchor_id = history_event_id(anchor)
        for item in anchor.items + cluster.items:
            item.item.metadata["_coalesced_event_id"] = anchor_id
        anchor.key = anchor_id
        anchor.items.extend(item for item in cluster.items if item not in anchor.items)
        folded.add(id(cluster))
        changes.append({"kept_event_id": anchor_id, "folded_title": title, "kind": kind})
    return [cluster for cluster in clusters if id(cluster) not in folded], changes


def _unit_sale_report_of_filing(cluster: IssueCluster, anchor: IssueCluster) -> bool:
    """Today's report of a business-unit sale by the issuer of today's transfer filing.

    11/27: "정우성 지분 매각→광고 사업부 대금 지급 지연…아티스트컴퍼니" and
    "아티스트컴퍼니 - [기재정정]주요사항보고서(영업양도결정)" are one sale.
    The filing title names only its issuer, so no actor match is possible.
    """
    from newsclipper.event_history import _UNIT_SALE_HEADLINE_RE, _UNIT_TRANSFER_FILING_RE

    filings = [item for item in anchor.items if item.item.origin == "dart"]
    if not filings or any(item.item.origin != "dart" for item in anchor.items):
        return False
    issuers = {compact_entity_text(canonical_company_name(match.group(1)) or match.group(1))
               for item in filings if (match := _UNIT_TRANSFER_FILING_RE.match(item.item.title))}
    if len(issuers) != 1 or len(filings) != len([i for i in filings if _UNIT_TRANSFER_FILING_RE.match(i.item.title)]):
        return False
    issuer = next(iter(issuers))
    return len(issuer) >= 2 and all(
        issuer in compact_entity_text(item.item.title) and _UNIT_SALE_HEADLINE_RE.search(item.item.title)
        for item in cluster.items)


def _fold_same_deal_followups(clusters: list[IssueCluster]) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Fold a same-day commentary or unanchored report into the one deal card it covers.

    Commentary (a governance analysis) joins when its headline names two of
    the deal card's parties. A report with no deal identity of its own joins
    when its headline actor and kind of deal match the deal card and they
    share a distinctive headline word ("몽골", "데이터센터"). Exactly one deal
    card must match; market roundups are never folded.
    """
    buyer_named = {id(cluster) for cluster in clusters if _buyer_named_as_target(cluster)}
    anchors = [cluster for cluster in clusters if _anchored_deal_cluster(cluster) and id(cluster) not in buyer_named]
    folds: list[dict[str, Any]] = []
    absorbed: set[int] = set()
    for cluster in clusters:
        if cluster in anchors or any(item.item.origin == "dart" for item in cluster.items):
            continue
        rep = cluster.representative
        event_id = history_event_id(cluster)
        commentary = (effective_story_role(rep) == "analysis"
                      and effective_event_type(rep) in {EVENT_GOVERNANCE, EVENT_MNA, EVENT_MINORITY_EQUITY,
                                                        EVENT_MARKET_INSIGHT})
        unanchored = ((event_id.startswith("event:article:") or id(cluster) in buyer_named)
                      and effective_story_role(rep) in {"transaction", "status_update"})
        if not (commentary or unanchored):
            continue
        matches = []
        if unanchored:
            # A filing alone is not an anchor for actor matching, but its
            # issuer's same-day unit-sale report belongs to it.
            matches = [filing for filing in clusters if filing is not cluster
                       and effective_event_type(rep) == effective_event_type(filing.representative)
                       and _unit_sale_report_of_filing(cluster, filing)
                       and not _merge_would_be_withheld([filing, cluster])]
        for anchor in ([] if matches else anchors):
            parties = _cluster_party_names(anchor)
            titles = [compact_entity_text(item.item.title) for item in cluster.items]
            if commentary:
                named = {party for party in parties
                         if any(party in title or any(_same_company(party, token) for token in
                                                       _distinctive_title_tokens(item.item.title, set()))
                                for title, item in zip(titles, cluster.items))}
                # 11/26: "다올투증 매물에 원매자 '두 갈래 셈법'" analyses the
                # 다올투자증권 sale by a short form of its target only.
                subject = _anchor_sale_subject(anchor)
                names_subject = bool(subject) and any(
                    any(alias in title for alias in subject) and _SALE_WORD_RE.search(item.item.title)
                    for title, item in zip(titles, cluster.items))
                if (len(named) >= 2 or names_subject) and not _merge_would_be_withheld([anchor, cluster]):
                    matches.append(anchor)
                continue
            if effective_event_type(rep) != effective_event_type(anchor.representative):
                continue
            actor = _headline_actor_or_first_company(rep)
            anchor_actors = {_headline_actor_or_first_company(item) for item in anchor.items if item.item.origin != "dart"}
            same_actor = bool(actor) and any(_same_company(actor, other) for other in anchor_actors if other)
            if not same_actor and not _headline_actor_key(rep.item.title):
                # A headline with no "X," lead ("[더밸류 브리핑] 오늘의 카카오뱅크
                # 소식...몽골 지분 투자") still covers the anchor when it names
                # the anchor's actor.
                rep_title = compact_entity_text(rep.item.title)
                same_actor = any(other in rep_title for other in anchor_actors if len(other) >= 3)
                actor = next((other for other in anchor_actors if len(other) >= 3 and other in rep_title), actor)
            if not same_actor:
                continue
            if _headline_transaction_action(rep.item.title) != _headline_transaction_action(anchor.representative.item.title):
                continue
            exclude = parties | {actor}
            mine = _distinctive_title_tokens(rep.item.title, exclude)
            theirs = set().union(*(_distinctive_title_tokens(item.item.title, exclude)
                                   for item in anchor.items if item.item.origin != "dart"))
            if ((_title_tokens_overlap(mine, theirs) or _shared_status_change(cluster, anchor))
                    and not _cluster_scope_conflict(cluster, anchor)
                    and not _merge_would_be_withheld([anchor, cluster])):
                matches.append(anchor)
        if len(matches) != 1:
            continue
        anchor = matches[0]
        combined = IssueCluster(anchor.key, anchor.representative, anchor.items + cluster.items)
        if len(_cluster_primary_event_types(combined)) > 1:
            # One card must never mix primary taxonomies; it would be withheld.
            continue
        anchor_id = history_event_id(anchor)
        for item in anchor.items + cluster.items:
            item.item.metadata["_coalesced_event_id"] = anchor_id
        anchor.items.extend(item for item in cluster.items if item not in anchor.items)
        anchor.key = anchor_id
        absorbed.add(id(cluster))
        folds.append({"kept_event_id": anchor_id, "folded_title": rep.item.title,
                      "kind": "commentary" if commentary else "unanchored_report"})
    return [cluster for cluster in clusters if id(cluster) not in absorbed], folds


_SALE_TARGET_ID_RE = re.compile(
    r"event:(?:ownership-transfer:(?P<subject>[^|:]+)|alias:(?P<alias>[^|:]+)\|(?:acquisition|control-transfer))"
)
_DEAL_PAIR_ID_RE = re.compile(r"event:deal:(?P<first>[^|:]+)\|(?P<second>[^|:]+)\|acquisition")


def _sale_id_subject(match: re.Match[str]) -> str:
    # "alias:kdb생명매각" and "ownership-transfer:kdb생명" name one target.
    return match["subject"] or clean_identity_name(match["alias"], alias=True)


def _news_titles(cluster: IssueCluster) -> list[str]:
    return [compact_entity_text(item.item.title) for item in cluster.items if item.item.origin != "dart"]


def _cluster_text(cluster: IssueCluster) -> str:
    return " ".join(compact_entity_text(item.item.title + " " + item.item.raw_snippet) for item in cluster.items)


def _absorb(anchor: IssueCluster, cluster: IssueCluster) -> str:
    anchor_id = history_event_id(anchor)
    for item in anchor.items + cluster.items:
        item.item.metadata["_coalesced_event_id"] = anchor_id
    anchor.items.extend(item for item in cluster.items if item not in anchor.items)
    anchor.key = anchor_id
    return anchor_id


def _fold_same_pair_updates(clusters: list[IssueCluster]) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Reconcile independently keyed reports before selection and editorial review."""
    from newsclipper.event_history import material_event_facts

    groups = {}
    for cluster in clusters:
        if any(row.item.origin == "dart" for row in cluster.items):
            continue
        if effective_event_type(cluster.representative) not in {EVENT_MNA, EVENT_MINORITY_EQUITY}:
            continue
        if pair := transaction_pair({"title": cluster.representative.item.title}):
            groups.setdefault(pair, []).append(cluster)

    absorbed, folds = set(), []
    for group in groups.values():
        if len(group) < 2:
            continue
        # Prefer a stable existing target key to an article hash. Retain all
        # original sources and check every member to avoid a missing-price
        # report bridging two conflicting explicit prices.
        group.sort(key=lambda c: (not history_event_id(c).startswith("event:ownership-transfer:"),
                                  -len(c.items), history_event_id(c)))
        anchors = []
        for cluster in group:
            card = {"title": cluster.representative.item.title, "event_id": history_event_id(cluster),
                    "facts": material_event_facts(cluster)}
            for anchor, members in anchors:
                if not all(same_deal_update(member, card) for member in members):
                    continue
                if _merge_would_be_withheld([anchor, cluster]):
                    continue
                folded_id = history_event_id(cluster)
                kept = _absorb(anchor, cluster)
                members.append(card)
                absorbed.add(id(cluster))
                anchor.representative = sort_event_items_for_representative(anchor.items)[0]
                folds.append({"kept_event_id": kept, "folded_event_id": folded_id,
                              "folded_title": card["title"], "kind": "same_pair_update"})
                break
            else:
                anchors.append((cluster, [card]))
    return [c for c in clusters if id(c) not in absorbed], folds


def _fold_same_target_sales(clusters: list[IssueCluster]) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Join same-day cards that key one company's sale under different IDs.

    12/09: 47 reports of the KDB생명 sale went out as alias:kdb생명, and three
    more headlines as separate cards: ownership-transfer:kdb생명 ("KDB생명
    일곱 번째 매각 불발"), ownership-transfer:한투와 ("한투와 매각 협상 결렬된
    KDB생명, 기업은행이 인수 검토") and ownership-transfer:ibk기업은행 ("KDB생명,
    8번째 매각 도전…IBK기업은행 인수 검토 착수"). 폴라리스우노's completed
    acquisition went out twice, keyed by the buyer (루멘스바이오스) and by its
    group (로아홀딩스그룹).

    A card joins the largest card for company T when every headline names T
    and its own key is T, or a company the larger card's headlines name (the
    bidder). Two buyer-led deal cards for one target join when each card's
    articles name the other's buyer. Filings keep their own cards.
    """
    folds: list[dict[str, Any]] = []
    absorbed: set[int] = set()
    by_target: dict[str, list[IssueCluster]] = {}
    for cluster in clusters:
        if any(item.item.origin == "dart" for item in cluster.items) or not _news_titles(cluster):
            continue
        match = _SALE_TARGET_ID_RE.fullmatch(history_event_id(cluster))
        if match:
            by_target.setdefault(_sale_id_subject(match), []).append(cluster)
    for target, owners in by_target.items():
        if len(target) < 2:
            continue
        anchor = max(owners, key=lambda cluster: (len(cluster.items), history_event_id(cluster).startswith("event:alias:")))
        anchor_titles = _news_titles(anchor)
        if not all(target in title for title in anchor_titles):
            continue
        for cluster in clusters:
            if cluster is anchor or id(cluster) in absorbed or any(item.item.origin == "dart" for item in cluster.items):
                continue
            match = _SALE_TARGET_ID_RE.fullmatch(history_event_id(cluster))
            if not match:
                continue
            subject = _sale_id_subject(match)
            titles = _news_titles(cluster)
            if not titles or not all(target in title for title in titles):
                continue
            bidder = subject != target and len(subject) >= 3 and any(subject in title for title in anchor_titles)
            if subject != target and not bidder:
                continue
            if (effective_event_type(cluster.representative) != effective_event_type(anchor.representative)
                    or _cluster_scope_conflict(anchor, cluster) or _merge_would_be_withheld([anchor, cluster])):
                continue
            folded_id = history_event_id(cluster)
            kept = _absorb(anchor, cluster)
            absorbed.add(id(cluster))
            folds.append({"kept_event_id": kept, "folded_event_id": folded_id,
                          "folded_title": cluster.representative.item.title,
                          "kind": "same_target_bidder" if bidder else "same_target"})

    deals = []
    for cluster in clusters:
        if id(cluster) in absorbed or any(item.item.origin == "dart" for item in cluster.items):
            continue
        if match := _DEAL_PAIR_ID_RE.fullmatch(history_event_id(cluster)):
            deals.append((cluster, {match["first"], match["second"]}))
    for index, (left, left_parties) in enumerate(deals):
        for right, right_parties in deals[index + 1:]:
            if id(left) in absorbed or id(right) in absorbed or len(left_parties & right_parties) != 1:
                continue
            target, = left_parties & right_parties
            left_buyer, = left_parties - {target}
            right_buyer, = right_parties - {target}
            # Each headline leads with its own buyer and names the target.
            if not all(_headline_actor_key(item.item.title) in {left_buyer} and target in compact_entity_text(item.item.title)
                       for item in left.items) or not all(
                    _headline_actor_key(item.item.title) in {right_buyer} and target in compact_entity_text(item.item.title)
                    for item in right.items):
                continue
            if right_buyer not in _cluster_text(left) or left_buyer not in _cluster_text(right):
                continue
            from newsclipper.event_history import material_event_facts

            left_status = material_event_facts(left) & _STATUS_CHANGE_FACTS
            right_status = material_event_facts(right) & _STATUS_CHANGE_FACTS
            if left_status != right_status or _merge_would_be_withheld([left, right]):
                continue
            anchor, cluster = (left, right) if len(left.items) >= len(right.items) else (right, left)
            folded_id = history_event_id(cluster)
            kept = _absorb(anchor, cluster)
            absorbed.add(id(cluster))
            folds.append({"kept_event_id": kept, "folded_event_id": folded_id,
                          "folded_title": cluster.representative.item.title, "kind": "same_target_affiliated_buyer"})
    return [cluster for cluster in clusters if id(cluster) not in absorbed], folds


# Geography words are generic across deals, but between two target-less
# reports of one actor on one day they mark the same story ("삼성생명, 해외
# 운용사·보험사 M&A 검토" and "삼성생명 \"해외 M&A 검토…\"").
_GEOGRAPHY_CLASS = {"domestic": "domestic", "inbound": "korea_linked", "outbound": "korea_linked",
                    "cross_border": "korea_linked", "foreign": "foreign"}


def _cluster_geographies(clusters: list[IssueCluster]) -> set[str]:
    """Classifier geography classes; inbound, outbound and cross-border agree."""
    return {_GEOGRAPHY_CLASS[item.geography] for cluster in clusters for item in cluster.items
            if item.item.origin != "dart" and item.geography in _GEOGRAPHY_CLASS}


def _merge_would_be_withheld(parts: list[IssueCluster]) -> str:
    """Why the joined card would be withheld when no part is, if it would.

    11/06: the 동아에스티 stake sale (399억원) joined to 이음PE's 디앤티 purchase
    (5000억원) reads as two prices for one deal and the whole card is held.
    11/13: joining a domestic and a cross-border reading of 삼성생명's plans
    leaves a cross-border card with no foreign party. Keeping the cards apart
    delivers both; a merge that hides the deal is worse than a split.
    """
    if len(_cluster_geographies(parts)) > 1 and all(len(_cluster_geographies([part])) <= 1 for part in parts):
        return "mixed_geography"
    return "conflicting_prices" if _merge_introduces_price_conflict(parts) else ""


def _merge_introduces_price_conflict(parts: list[IssueCluster]) -> bool:
    from newsclipper.event_history import material_event_facts
    from newsclipper.quality_gate import _has_conflicting_price_facts, _has_explicit_price_change

    def price_conflict(clusters: list[IssueCluster]) -> bool:
        combined = IssueCluster(clusters[0].key, clusters[0].representative,
                                [item for cluster in clusters for item in cluster.items])
        prices = sorted(fact for fact in material_event_facts(combined) if fact.startswith("price:"))
        return _has_conflicting_price_facts(prices, clusters=[combined]) and not _has_explicit_price_change([combined])

    return price_conflict(parts) and not any(price_conflict([part]) for part in parts)


_UNANCHORED_PAIR_GENERIC_TOKENS = _FOLLOWUP_GENERIC_TOKENS - {"해외"}


def _unanchored_report_tokens(title: str, actor: str) -> set[str]:
    tokens = {compact_entity_text(token) for token in TITLE_TOKEN_RE.findall(title)}
    return {token for token in tokens if len(token) >= 2 and token not in _UNANCHORED_PAIR_GENERIC_TOKENS
            and not (actor and (token.startswith(actor) or actor.startswith(token)))}


_SANCTION_AMOUNT_RE = re.compile(
    r"(\d[\d,.]*)\s*(억|조)\s*원?\s*(?:의\s*)?과징금|과징금\s*(?:을|를)?\s*(\d[\d,.]*)\s*(억|조)"
)
_SANCTION_GENERIC_TOKENS = {
    "증선위", "증권선물위원회", "금융위", "금융위원회", "금감원", "금융감독원", "공정위", "중수청", "검찰", "고발",
    "통보", "과징금", "부과", "부과한다", "제재", "의결", "조치", "등", "등에", "후", "주식", "기사", "보도",
}


def _sanction_amounts(title: str) -> set[str]:
    return {f"{(m.group(1) or m.group(3)).replace(',', '')}{m.group(2) or m.group(4)}"
            for m in _SANCTION_AMOUNT_RE.finditer(title)}


def _merge_same_sanction_reports(
    clusters: list[IssueCluster],
) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Join same-day reports of one regulatory sanction.

    11/26 법·제도 carried "증선위, 주식 선매수 후 호재성 기사 보도한 기자
    고발…과징금 50억원 부과", "증선위, '선행 매매' 언론사 기자 중수청 고발…50억
    과징금 부과" and "선행매매 후 기사 보도…금융위, 언론사 기자 등에 50억
    과징금" as three cards. The same fine and a shared distinctive word bind
    them; another case of the same regulator that day ("미공개중요정보 이용
    코스닥 상장사 임직원 등 중수청 통보") names no such fine and stays apart.
    """
    eligible = []
    for cluster in clusters:
        rep = cluster.representative
        if (effective_story_role(rep) != "regulatory" or effective_event_type(rep) != EVENT_GOVERNANCE
                or not history_event_id(cluster).startswith("event:article:")):
            continue
        amounts = set().union(*(_sanction_amounts(item.item.title) for item in cluster.items))
        if not amounts:
            continue
        tokens = {compact_entity_text(token) for item in cluster.items for token in TITLE_TOKEN_RE.findall(item.item.title)}
        tokens = {token for token in tokens if len(token) >= 2 and token not in _SANCTION_GENERIC_TOKENS
                  and not re.fullmatch(r"\d[\d,.]*(?:억|조|원|억원)?", token)}
        eligible.append((cluster, amounts, tokens))
    groups: list[list[int]] = []
    for index, (_cluster, amounts, tokens) in enumerate(eligible):
        for group in groups:
            if any(amounts & eligible[other][1] and _title_tokens_overlap(tokens, eligible[other][2]) for other in group):
                group.append(index)
                break
        else:
            groups.append([index])
    merges: list[dict[str, Any]] = []
    absorbed: set[int] = set()
    for group in groups:
        if len(group) < 2:
            continue
        members = [eligible[index][0] for index in group]
        winner = max(members, key=lambda cluster: (len(cluster.items), -clusters.index(cluster)))
        winner_id = history_event_id(winner)
        items = [item for member in members for item in member.items]
        for item in items:
            item.item.metadata["_coalesced_event_id"] = winner_id
        winner.items[:] = items
        winner.key = winner_id
        for member in members:
            if member is not winner:
                absorbed.add(id(member))
                merges.append({"kept_event_id": winner_id, "folded_title": member.representative.item.title,
                               "kind": "same_sanction"})
    return [cluster for cluster in clusters if id(cluster) not in absorbed], merges


def _claims_transaction(clusters: list[IssueCluster]) -> bool:
    from newsclipper.quality_gate import _claimed_transaction

    return any(_claimed_transaction(cluster) for cluster in clusters)


def _merge_unanchored_same_actor_reports(
    clusters: list[IssueCluster],
) -> tuple[list[IssueCluster], list[dict[str, Any]]]:
    """Join same-day reports with no deal identity when one actor heads both.

    Two headlines of one actor and one kind of deal that name no target are
    one story told twice far more often than two unnamed deals; they still
    need a shared distinctive word and no scope conflict.
    """
    eligible = []
    for cluster in clusters:
        rep = cluster.representative
        if (not history_event_id(cluster).startswith("event:article:")
                or effective_story_role(rep) not in {"transaction", "status_update"}
                or any(item.item.origin == "dart" for item in cluster.items)):
            continue
        actor = _headline_actor_or_first_company(rep)
        if len(actor) < 3:
            continue
        tokens = set().union(*(_unanchored_report_tokens(item.item.title, actor) for item in cluster.items))
        eligible.append((cluster, actor, tokens))
    parent = {id(cluster): id(cluster) for cluster, _, _ in eligible}

    def find(key: int) -> int:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for index, (left, left_actor, left_tokens) in enumerate(eligible):
        for right, right_actor, right_tokens in eligible[index + 1:]:
            if not _same_company(left_actor, right_actor):
                continue
            if effective_event_type(left.representative) != effective_event_type(right.representative):
                continue
            actions = {_headline_transaction_action(left.representative.item.title),
                       _headline_transaction_action(right.representative.item.title)} - {""}
            if len(actions) > 1 or not _title_tokens_overlap(left_tokens, right_tokens):
                continue
            left_root, right_root = find(id(left)), find(id(right))
            if left_root == right_root:
                continue
            left_group = [cluster for cluster, _, _ in eligible if find(id(cluster)) == left_root]
            right_group = [cluster for cluster, _, _ in eligible if find(id(cluster)) == right_root]
            # A chain must not join two reports that conflict with each other.
            if any(_cluster_scope_conflict(a, b) for a in left_group for b in right_group):
                continue
            if _merge_would_be_withheld(left_group + right_group):
                continue
            if _claims_transaction(left_group) != _claims_transaction(right_group):
                # The card keeps an article ID, and the gate holds an article
                # card once any headline claims a deal ("…인수 검토") with no
                # named target. 11/13: "삼성생명, 해외 운용사·보험사 M&A 검토"
                # went out alone and must not be held by joining that reading.
                continue
            parent[right_root] = left_root
    groups: dict[int, list[IssueCluster]] = {}
    for cluster, _, _ in eligible:
        groups.setdefault(find(id(cluster)), []).append(cluster)
    merges: list[dict[str, Any]] = []
    absorbed: set[int] = set()
    for members in groups.values():
        if len(members) < 2:
            continue
        actor = next(actor for cluster, actor, _ in eligible if cluster is members[0])

        def names_actor(cluster: IssueCluster) -> bool:
            # The report whose own parties resolve to the actor keeps a deal
            # identity the gate can check (11/13: "삼성생명, 해외 운용사·보험사
            # M&A 검토" rather than a reading whose parties are 영국 운용사).
            resolved = {compact_entity_text(str(value))
                        for value in issue_debug(cluster.representative).get("canonical_entities", [])}
            return any(_same_company(actor, name) for name in resolved)

        winner = max(members, key=lambda cluster: (names_actor(cluster), len(cluster.items), -clusters.index(cluster)))
        items = [item for member in members for item in member.items]
        combined = IssueCluster(winner.key, winner.representative, items)
        if len(_cluster_primary_event_types(combined)) > 1:
            continue
        winner_id = history_event_id(winner)
        for item in items:
            item.item.metadata["_coalesced_event_id"] = winner_id
        winner.items[:] = items
        winner.key = winner_id
        for member in members:
            if member is not winner:
                absorbed.add(id(member))
                merges.append({"kept_event_id": winner_id, "folded_title": member.representative.item.title,
                               "kind": "unanchored_same_actor"})
    return [cluster for cluster in clusters if id(cluster) not in absorbed], merges


def _same_company(left: str, right: str) -> bool:
    """Equal names, or a company and its own holding-company name."""
    if left == right:
        return True
    short, long = sorted((left, right), key=len)
    return len(short) >= 2 and long.startswith(short) and bool(re.fullmatch(r"(?:홀딩스|홀딩컴퍼니|홀딩|지주)", long[len(short):]))


def _headline_actor_key(title: str) -> str:
    match = re.match(r"^\s*(?:\[[^\]]*\]\s*)?([가-힣A-Za-z0-9&·]+)\s*[,，]", title)
    return compact_entity_text(match.group(1)) if match else ""


def _seller_buyer_bridge(left: _FallbackIdentity, right: _FallbackIdentity) -> str:
    """Join a buyer-led and a seller-led card of one target when a headline names the other side.

    11/06: "이음PE, 디앤티 인수 본계약…하일랜드·동아에스티 동반 엑시트" and
    "동아에스티, 디앤티 지분 전량 매각" are one sale. The shared company must be
    the object in both headlines (never a headline actor), and one card's
    headline must name the other card's counterparty.
    """
    def titles(cluster):
        return [compact_entity_text(item.item.title) for item in cluster.items if item.item.origin != "dart"]

    def actors(cluster):
        return {actor for item in cluster.items if item.item.origin != "dart"
                and (actor := _headline_actor_key(item.item.title))}

    left_titles, right_titles = titles(left.cluster), titles(right.cluster)
    blocked = actors(left.cluster) | actors(right.cluster)
    for left_pair in left.resolved_pairs:
        for right_pair in right.resolved_pairs:
            for common_left in left_pair:
                for common_right in right_pair:
                    if not _same_company(common_left, common_right):
                        continue
                    if any(_same_company(common_left, actor) or _same_company(common_right, actor) for actor in blocked):
                        continue
                    other_left = next(name for name in left_pair if name != common_left)
                    other_right = next(name for name in right_pair if name != common_right)
                    if _same_company(other_left, other_right):
                        continue
                    if (any(other_right in title for title in left_titles)
                            or any(other_left in title for title in right_titles)):
                        return "|".join(sorted((common_left, other_left, other_right)))
    # The same seller and the same company under its holding-company name.
    for left_pair in left.resolved_pairs:
        for right_pair in right.resolved_pairs:
            if left_pair != right_pair and all(any(_same_company(a, b) for b in right_pair) for a in left_pair):
                return "|".join(left_pair)
    return ""


def _funding_amount_topic_fallback_reason(
    left: IssueCluster,
    right: IssueCluster,
    *,
    left_entities: set[str],
    right_entities: set[str],
) -> str:
    """Join a subject-less funding headline to one named version conservatively."""

    if (
        effective_event_type(left.representative) != EVENT_STARTUP_FUNDING
        or effective_event_type(right.representative) != EVENT_STARTUP_FUNDING
    ):
        return ""
    # This bridge exists only for one feed title that omitted the investee.
    # Two named but different companies must never merge on amount/topic.
    if bool(left_entities) == bool(right_entities):
        return ""
    if (
        _headline_transaction_action(left.representative.item.title) != "funding"
        or _headline_transaction_action(right.representative.item.title) != "funding"
    ):
        return ""

    left_amounts = _headline_funding_amounts(left.representative.item.title)
    right_amounts = _headline_funding_amounts(right.representative.item.title)
    shared_amounts = sorted(left_amounts.intersection(right_amounts))
    if len(shared_amounts) != 1:
        return ""

    left_stems = _distinctive_funding_stems(left.representative.item.title)
    right_stems = _distinctive_funding_stems(right.representative.item.title)
    shared_stems = sorted(
        {
            min(left_stem, right_stem, key=len)
            for left_stem in left_stems
            for right_stem in right_stems
            if left_stem in right_stem or right_stem in left_stem
        }
    )
    if not shared_stems:
        return ""
    return (
        "subjectless-funding-amount-topic:"
        + shared_amounts[0]
        + ":"
        + shared_stems[0]
    )


def _headline_funding_amounts(title: str) -> set[str]:
    return {
        re.sub(r"\.0+$", "", match.group("number").replace(",", ""))
        + match.group("unit")
        for match in re.finditer(
            r"(?<!\d)(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
            r"(?P<unit>조|억|만)\s*원?",
            title,
        )
    }


def _distinctive_funding_stems(title: str) -> set[str]:
    generic = {
        "자동화",
        "기업",
        "기술",
        "사업",
        "시장",
        "산업",
        "투자",
        "유치",
        "규모",
        "경쟁력",
        "디지털",
        "스타트업",
        "시리즈",
        "지원기업",
    }
    return {
        token
        for token in re.findall(r"[가-힣]{3,}", title)
        if token not in generic
        and not token.endswith(("억원", "만원", "조원"))
    }


def _ipo_primary_issuer_keys(
    cluster: IssueCluster,
    debug: dict[str, object],
) -> set[str]:
    """Return conservative issuer identities for an IPO representative."""

    result: set[str] = set()
    issue_key = str(debug.get("key") or "")
    if issue_key.startswith("capital-market:") and issue_key.endswith(":ipo"):
        subject = issue_key.removeprefix("capital-market:").removesuffix(":ipo")
        if subject:
            result.add(_normalize_ipo_issuer_key(subject))

    # A malformed extractor can occasionally use a phrase such as
    # "최단기간" as the capital-market subject.  The company immediately
    # before the first headline comma supplies a narrow correction without
    # trusting every company in metadata (which can include an underwriter).
    title = re.sub(
        r"^\s*(?:\[[^\]]+\]\s*)+",
        "",
        cluster.representative.item.title,
    )
    leading = re.match(r"(?P<prefix>[^,，]{2,100})[,，]", title)
    if leading:
        # For a roundup, keep only its first listed issuer.  The roundup may
        # support that issuer's card, but cannot link otherwise-disjoint issuer
        # events through fallback coalescing.
        first_listed = re.split(r"[·ㆍ・/]", leading.group("prefix"), maxsplit=1)[0]
        tokens = re.findall(r"[가-힣A-Za-z0-9&.]+", first_listed)
        if tokens:
            result.add(_normalize_ipo_issuer_key(tokens[-1]))

    return {value for value in result if value}


def _normalize_ipo_issuer_key(value: str) -> str:
    return re.sub(r"[^가-힣a-z0-9&]+", "", value.lower())


def _compatible_action(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    ownership = {
        "acquisition",
        "control-transfer",
        "failed-deal",
        "sale-process",
        "take-private",
    }
    return left in ownership and right in ownership


def _headline_transaction_action(title: str) -> str:
    lowered = title.lower()
    if "합병" in lowered:
        return "merger"
    if "공개매수" in lowered:
        return "tender-offer"
    if any(term in lowered for term in ("주식양수도", "경영권 양수도")):
        return "control-transfer"
    if any(term in lowered for term in ("인수", "매각")):
        return "acquisition"
    if any(term in lowered for term in ("투자 유치", "투자유치", "시리즈")):
        return "funding"
    return ""


def _title_tokens(value: str) -> set[str]:
    result: set[str] = set()
    for raw_token in TITLE_TOKEN_RE.findall(value):
        token = raw_token.lower()
        if len(token) >= 4 and token.endswith(("에게", "에서", "으로")):
            token = token[:-2]
        elif len(token) >= 3 and token.endswith(
            ("은", "는", "이", "가", "을", "를", "의", "에", "와", "과")
        ):
            token = token[:-1]
        if len(token) >= 2 and token not in TITLE_TOKEN_STOPWORDS:
            result.add(token)
    return result


def _matching_related_dart_filing_signature(
    left: IssueCluster,
    right: IssueCluster,
) -> bool:
    left_item = left.representative.item
    right_item = right.representative.item
    if left_item.origin != "dart" or right_item.origin != "dart":
        return False
    left_issuer, left_report = _dart_title_parts(left_item.title)
    right_issuer, right_report = _dart_title_parts(right_item.title)
    if not left_issuer or not right_issuer or not left_report or not right_report:
        return False
    left_family = _dart_report_family(left_report)
    right_family = _dart_report_family(right_report)
    if not left_family or left_family != right_family:
        return False

    if _dart_parties_support_same_transaction(left_item.metadata, right_item.metadata):
        return True

    # DART can publish the same corrected merger once as the issuer's
    # securities registration and once as its holding company's material
    # event report.  Keep this title-only fallback deliberately narrow:
    # name-prefix alone would incorrectly combine unrelated filings such as
    # Kakao and KakaoBank.
    return (
        left_family == "merger"
        and "정정" in left_report
        and "정정" in right_report
        and (
            left_report == right_report
            or _is_complementary_merger_filing_pair(left_report, right_report)
        )
        and _is_holding_company_issuer_pair(left_issuer, right_issuer)
    )


def _dart_title_parts(title: str) -> tuple[str, str]:
    parts = re.split(r"\s*[-–—]\s*", title, maxsplit=1)
    if len(parts) != 2:
        return "", ""
    issuer = re.sub(r"[^가-힣a-z0-9]", "", parts[0].lower())
    report = re.sub(r"[^가-힣a-z0-9]", "", parts[1].lower())
    return issuer, report


def _dart_report_family(report: str) -> str:
    if "합병" in report:
        return "merger"
    if "공개매수" in report:
        return "tender-offer"
    if any(
        term in report
        for term in (
            "타법인주식",
            "출자증권",
            "주식양수도",
            "영업양수",
            "영업양도",
            "최대주주변경",
        )
    ):
        return "ownership-transfer"
    return ""


def _dart_parties_support_same_transaction(
    left_metadata: dict[str, Any],
    right_metadata: dict[str, Any],
) -> bool:
    left_parties = _normalized_dart_parties(left_metadata)
    right_parties = _normalized_dart_parties(right_metadata)
    return len(left_parties) >= 2 and len(right_parties) >= 2 and len(
        left_parties.intersection(right_parties)
    ) >= 2


def _normalized_dart_parties(metadata: dict[str, Any]) -> set[str]:
    raw_parties = metadata.get("transaction_parties") or []
    if isinstance(raw_parties, str):
        raw_parties = [raw_parties]
    if not isinstance(raw_parties, list):
        return set()
    return {
        normalized
        for party in raw_parties
        if (
            normalized := re.sub(
                r"[^가-힣a-z0-9]",
                "",
                str(party).lower(),
            )
        )
    }


def _is_complementary_merger_filing_pair(left_report: str, right_report: str) -> bool:
    reports = (left_report, right_report)
    return (
        any("증권신고서" in report and "합병" in report for report in reports)
        and any(
            "주요사항보고서" in report and "회사합병결정" in report
            for report in reports
        )
    )


def _is_holding_company_issuer_pair(left_issuer: str, right_issuer: str) -> bool:
    shorter, longer = sorted((left_issuer, right_issuer), key=len)
    if not shorter or not longer.startswith(shorter):
        return False
    suffix = longer[len(shorter) :]
    return suffix in {"홀딩스", "지주", "holdings"}


def _title_stage_conflicts(
    items: list[ClassifiedItem],
) -> list[dict[str, str]]:
    diagnostics: list[dict[str, str]] = []
    for classified in items:
        title = re.sub(r"\s+", " ", classified.item.title).strip()
        normalized = title.lower()
        reason = ""
        if classified.stage == "확정 딜/공시" and any(
            term in normalized
            for term in (
                "인수하나",
                "인수 검토",
                "매각 검토",
                "저울질",
                "가능성",
                "금시초문",
                "사실무근",
                "부인",
                "철회",
                "취하",
                "무산",
                "불발",
            )
        ):
            reason = "uncertain-or-negative headline classified as confirmed"
        elif (
            classified.stage == "진행 중 딜/매각설"
            and any(
                term in normalized
                for term in (
                    "인수 완료",
                    "거래 종결",
                    "합병 완료",
                    "합병 결정",
                    "계약 체결",
                )
            )
            and not _completion_signal_is_uncertain(normalized)
        ):
            reason = "completed-or-decided headline classified as ongoing"
        elif classified.stage == "딜 무산/후속":
            active_terms = ("매각 검토", "인수 검토", "입찰 참여", "인수전 참전")
            failed_terms = ("철회", "취하", "무산", "불발", "중단", "부인")
            has_active_signal = any(term in normalized for term in active_terms) or (
                "매각" in normalized and "저울질" in normalized
            )
            if has_active_signal and not any(term in normalized for term in failed_terms):
                reason = "active-review headline classified as failed"

        if not reason:
            continue
        diagnostics.append(
            {
                "title": title,
                "stage": classified.stage,
                "reason": reason,
            }
        )
    diagnostics.sort(key=lambda value: (value["stage"], value["title"]))
    return diagnostics


def _completion_signal_is_uncertain(title: str) -> bool:
    """Return whether completion wording is explicitly uncertain or negated."""

    completion = (
        r"(?:인수\s*완료|거래\s*종결|합병\s*완료|합병\s*결정|"
        r"(?:본)?계약\s*체결)"
    )
    uncertainty = (
        r"(?:안갯속|불투명|불확실|미정|미체결|여부|가능성|"
        r"장담\s*못|기약\s*없)"
    )
    return bool(
        re.search(rf"{completion}.{{0,16}}{uncertainty}", title)
        or re.search(rf"{uncertainty}.{{0,16}}{completion}", title)
    )


def _taxonomy_conflicts(
    items: list[ClassifiedItem],
    clusters: list[IssueCluster],
) -> list[dict[str, str]]:
    diagnostics: list[dict[str, str]] = []
    for item in items:
        event_type = effective_event_type(item)
        reason = _item_taxonomy_conflict_reason(item)
        if reason:
            diagnostics.append(
                {
                    "title": item.item.title,
                    "event_type": event_type,
                    "reason": reason,
                }
            )

    for cluster in clusters:
        primary_types = _cluster_primary_event_types(cluster)
        if len(primary_types) > 1:
            diagnostics.append(
                {
                    "title": cluster.representative.item.title,
                    "event_type": ",".join(sorted(primary_types)),
                    "reason": "one event cluster contains conflicting primary event types",
                }
            )
    diagnostics.sort(key=lambda value: (value["reason"], value["title"]))
    return diagnostics


def _item_taxonomy_conflict_reason(item: ClassifiedItem) -> str:
    event_type = effective_event_type(item)
    if event_type == EVENT_MINORITY_EQUITY and item.control_effect in {
        CONTROL_BUSINESS_TRANSFER,
        CONTROL_TRANSFER,
        CONTROL_JOINT,
    }:
        return "minority-equity item carries a control-change signal"
    if (event_type == EVENT_MINORITY_EQUITY and not item.item.metadata.get("_corroborated_stake_purchase")
        and not item.item.metadata.get("corporate_equity_review") and not is_specific_minority_equity_event(
        item.item.title,
        item.item.raw_snippet,
    )):
        if not str(item.item.metadata.get("_transaction_leg", "")).startswith(("event:leg:disposal|", "event:leg:conversion|")):
            return "minority-equity item lacks a concrete equity transaction"
    if event_type == EVENT_STARTUP_FUNDING and not is_specific_startup_funding_event(
        item.item.title,
        item.item.raw_snippet,
    ):
        return "startup-funding item lacks a concrete raise"
    if event_type == EVENT_IPO and not is_specific_ipo_event(
        item.item.title,
        item.item.raw_snippet,
    ):
        return "ipo item lacks an issuer-level milestone"
    return ""


def _cluster_primary_event_types(cluster: IssueCluster) -> set[str]:
    primary_items = [
        item
        for item in cluster.items
        if effective_story_role(item) in {"transaction", "status_update"}
    ]
    primary_types = {effective_event_type(item) for item in primary_items}
    primary_types.discard("review")
    if primary_types == {EVENT_GOVERNANCE, EVENT_MINORITY_EQUITY} and corroborated_holder_result(primary_items):
        return {EVENT_GOVERNANCE}
    if primary_types == {EVENT_GOVERNANCE, EVENT_MNA} and scheduled_merger_coverage(primary_items):
        return {EVENT_MNA}
    if (primary_types == {EVENT_MNA, EVENT_MINORITY_EQUITY}
            and all((row.item.metadata.get("_corroborated_sale_target") or {}).get("kind") == "joint_venture_sale"
                    for row in primary_items)
            and any(re.search(r"합작.{0,8}(?:청산|종료|정리)", row.item.title)
                    for row in primary_items)):
        # A partner's whole stake disposal ending this very same JV is one
        # exit viewed through two taxonomies. Keep each article's own role.
        return {EVENT_MNA}
    semantic_id = cluster_event_id(cluster)
    if (
        semantic_id.startswith("funding:")
        and primary_types.issubset({EVENT_STARTUP_FUNDING, EVENT_MINORITY_EQUITY})
        and is_linked_funding_cluster(cluster.items)
    ):
        return {EVENT_STARTUP_FUNDING}
    # A SPAC merger is both an M&A legal filing and an IPO transaction story.
    # Treat those views as one capital-market event instead of withholding the
    # combined news+DART card as a taxonomy contradiction.
    if (
        semantic_id.startswith("capital-market:")
        and semantic_id.endswith(":spac-merger")
        and primary_types.issubset({EVENT_IPO, EVENT_MNA})
    ):
        return {EVENT_IPO}
    if (
        EVENT_MNA in primary_types
        and primary_types.issubset(
            {EVENT_MNA, EVENT_MINORITY_EQUITY, EVENT_GOVERNANCE}
        )
        and (
            _is_control_deal_with_residual_minority_followup(cluster)
            or _is_control_deal_with_stake_coverage(cluster)
            or _is_named_subunit_acquisition_with_undisclosed_control(cluster)
            or _is_internal_transfer_with_governance_coverage(cluster)
            or _is_dominant_explicit_transaction_cluster(cluster, primary_items)
            or _is_mna_with_unquantified_stake_coverage(primary_items)
        )
    ):
        return {EVENT_MNA}
    return primary_types


def _is_mna_with_unquantified_stake_coverage(primary_items: list[ClassifiedItem]) -> bool:
    """A stake headline with no size or control claim inside an acquisition.

    10/13 "한화證, 日GI캐피털 지분인수 계약" beside six "증권 부문 인수"
    reports withheld the whole deal as a taxonomy conflict. A minority label
    with no percentage and no non-control claim cannot outvote them.
    """
    types = Counter(effective_event_type(item) for item in primary_items)
    if set(types) - {EVENT_MNA, EVENT_MINORITY_EQUITY} or not types[EVENT_MINORITY_EQUITY]:
        return False
    if types[EVENT_MNA] < 2 * types[EVENT_MINORITY_EQUITY]:
        return False
    return all(
        item.control_effect not in {CONTROL_NON_CONTROL}
        and not re.search(r"\d+(?:\.\d+)?\s*%", item.item.title)
        and not _has_explicit_non_control_claim(item)
        for item in primary_items if effective_event_type(item) == EVENT_MINORITY_EQUITY
    )


def _is_internal_transfer_with_governance_coverage(cluster: IssueCluster) -> bool:
    primary = [item for item in cluster.items if effective_story_role(item) in {'transaction', 'status_update'}]
    if {effective_event_type(item) for item in primary} != {EVENT_MNA, EVENT_GOVERNANCE}:
        return False
    transfers = [item for item in primary if effective_event_type(item) == EVENT_MNA]
    if not transfers or any(not item.item.metadata.get('reconciled_internal_transfer') for item in transfers):
        return False
    identities = {tuple(item.item.metadata['reconciled_internal_transfer'][k] for k in ('buyer','seller','target')) for item in transfers}
    if len(identities) != 1:
        return False
    buyer, seller, _target = next(iter(identities))
    for item in primary:
        if effective_event_type(item) != EVENT_GOVERNANCE:
            continue
        if not (re.search(r'지배\s*구조.{0,20}(?:개편|단순화|재편)', item.item.title)
                and buyer.lower() in item.item.title.lower() and seller.lower() in item.item.raw_snippet.lower()):
            return False
    return True


def _is_named_subunit_acquisition_with_undisclosed_control(cluster: IssueCluster) -> bool:
    """An undisclosed stake size is not affirmative minority/control evidence.

    Keep the named business-unit acquisition and signed share contract in one
    M&A card when only the labels differ. This changes neither control effect
    nor transaction progress; explicit non-control or minority claims still
    require their own classification and must not pass this reconciliation.
    """
    primary = [item for item in cluster.items if effective_story_role(item) in {"transaction", "status_update"}]
    if {effective_event_type(item) for item in primary} != {EVENT_MNA, EVENT_MINORITY_EQUITY}:
        return False
    if any(item.control_effect != CONTROL_UNKNOWN or _has_explicit_non_control_claim(item) for item in primary):
        return False
    if any(re.search(r"소수\s*지분|비경영권|지분\s*\d+(?:\.\d+)?\s*%", current_event_evidence_text(item.item)) for item in primary):
        return False
    anchors = []
    for item in primary:
        parties = explicit_transaction_company_keys(item)
        unit = re.search(r"([가-힣]{2,12})\s*(?:사업\s*)?부문\s*(?:지분\s*)?인수", item.item.title)
        if effective_event_type(item) == EVENT_MNA and len(parties) == 2 and unit:
            anchors.append((parties, unit[1]))
    if not anchors:
        return False
    if len({(frozenset(parties), unit) for parties, unit in anchors}) != 1:
        return False
    anchor_parties = anchors[0][0]
    if any(explicit_transaction_company_keys(item) != anchor_parties for item in primary if effective_event_type(item) == EVENT_MNA):
        return False
    for item in primary:
        if effective_event_type(item) != EVENT_MINORITY_EQUITY:
            continue
        evidence = current_event_evidence_text(item.item)
        if not re.search(r"주식\s*매매\s*계약|주식\s*취득\s*계약", evidence):
            return False
        keys = explicit_transaction_company_keys(item)
        tokens = TITLE_TOKEN_RE.findall(evidence)
        keys.update(canonical_company_name(token) for token in tokens)
        keys.update(canonical_company_name(re.sub(r"(?:은|는|이|가|의|을|를)$", "", token)) for token in tokens)
        if not any(parties.issubset(keys) and re.search(rf"{re.escape(unit)}\s*(?:사업\s*)?부문", evidence) for parties, unit in anchors):
            return False
    return True


def _is_control_deal_with_stake_coverage(cluster: IssueCluster) -> bool:
    """A sub-50% stake report can describe an evidenced control acquisition.

    Use the same named buyer and target, not article counts or a shared buyer,
    to reconcile equity-framed headlines with explicit control evidence.
    Explicit non-control claims remain contradictory and require review.
    """
    primary_types = {
        effective_event_type(item) for item in cluster.items
        if effective_story_role(item) in {"transaction", "status_update"}
        # 12/02 "[단독] 유진그룹, 다올투자증권 최대주주로…이병철 회장 지분
        # 인수" is the same takeover told as a shareholder change.
        and not (effective_event_type(item) == EVENT_GOVERNANCE and _is_governance_transaction_outlier(item))
    }
    primary_types.discard("review")
    if not primary_types.issubset({EVENT_MNA, EVENT_MINORITY_EQUITY}):
        return False
    anchors: list[set[str]] = []
    minority_items = []
    for item in cluster.items:
        if effective_event_type(item) == EVENT_MINORITY_EQUITY:
            minority_items.append(item)
        if effective_event_type(item) != EVENT_MNA or item.control_effect != CONTROL_TRANSFER:
            continue
        if item.item.origin == "dart":
            roles = item.item.metadata.get("transaction_party_roles", {})
            buyers = roles.get("buyer", []) if isinstance(roles, dict) else []
            if isinstance(buyers, str):
                buyers = [buyers]
            issuer = canonical_company_name(re.split(r"\s+[-–—]\s+", item.item.title, maxsplit=1)[0])
            for buyer in buyers:
                pair = {issuer, canonical_company_name(str(buyer))} - {""}
                if len(pair) == 2:
                    anchors.append(pair)
        elif re.search(r"경영권\s*(?:인수|확보|매각|양도)|최대주주\s*(?:변경|등극)", item.item.title):
            parties = explicit_transaction_company_keys(item)
            if len(parties) == 2:
                anchors.append(parties)
    if not anchors or not minority_items:
        return False
    for item in minority_items:
        title = item.item.title
        if _has_explicit_non_control_claim(item):
            return False
        parties = explicit_transaction_company_keys(item)
        # A quoted target can be missed by free-text extraction. Match only
        # complete title tokens against the independently evidenced pair.
        parties.update(canonical_company_name(token) for token in TITLE_TOKEN_RE.findall(title))
        # "유진그룹, 다올투자증권 품는다…이병철 지분 29% 인수 우협" names the
        # buyer's group, whose 유진투자증권 signs the same takeover.
        groups = {party[:-2] for party in parties if party.endswith("그룹") and len(party) > 3}
        if not any(pair.issubset(parties) or any(
            len(pair - parties) == 1 and next(iter(pair - parties)).startswith(stem) for stem in groups
        ) for pair in anchors):
            return False
    return True


def _has_explicit_non_control_claim(item: ClassifiedItem) -> bool:
    return bool(re.search(
        r"경영권\s*(?:없이|없는|제외)|비경영권|단순\s*투자|경영\s*참여\s*(?:없|안)",
        current_event_evidence_text(item.item),
    ))


def _is_dominant_explicit_transaction_cluster(
    cluster: IssueCluster,
    primary_items: list[ClassifiedItem],
) -> bool:
    """Keep a large control deal when non-M&A labels are transaction outliers."""

    if len(primary_items) < 5:
        return False
    counts = Counter(effective_event_type(item) for item in primary_items)
    mna_share = counts[EVENT_MNA] / len(primary_items)
    mna_items = [
        item
        for item in primary_items
        if effective_event_type(item) == EVENT_MNA
    ]
    governance_items = [
        item
        for item in primary_items
        if effective_event_type(item) == EVENT_GOVERNANCE
    ]
    if governance_items and not all(
        _is_governance_transaction_outlier(item) for item in governance_items
    ):
        return False
    minority_items = [
        item
        for item in primary_items
        if effective_event_type(item) == EVENT_MINORITY_EQUITY
    ]
    if minority_items:
        # A full-stake sale can be inconsistently labelled minority equity by
        # some outlets.  Permit that mixed shape only with a 75% M&A majority
        # and at least one explicit control-transfer classification.
        if mna_share < 0.75 or not any(
            item.control_effect == CONTROL_TRANSFER for item in mna_items
        ):
            return False
        if not all(_is_full_stake_sale_outlier(item) for item in minority_items):
            return False
    elif mna_share < 0.8:
        # Preserve the existing governance-outlier rule: four concordant M&A
        # reports may overrule one maximum-shareholder framing even when the
        # individual M&A classifiers did not infer control effect.
        return False
    semantic_id = cluster_event_id(cluster)
    return semantic_id.startswith(
        (
            "alias:",
            "deal:",
            "ownership-transfer:",
            "event:ownership-transfer:",
        )
    )


def _is_full_stake_sale_outlier(item: ClassifiedItem) -> bool:
    """Recognize a full holding sale mislabeled as a minority transaction."""

    if item.control_effect not in {CONTROL_NON_CONTROL, CONTROL_UNKNOWN}:
        return False
    compact = re.sub(r"\s+", "", item.item.title.lower())
    return bool(
        re.search(r"(?:지분|주식).{0,16}(?:전량|100%).{0,12}(?:매각|양도)", compact)
        or re.search(r"(?:전량|100%).{0,12}(?:지분|주식).{0,12}(?:매각|양도)", compact)
    )


def _is_governance_transaction_outlier(item: ClassifiedItem) -> bool:
    if _headline_transaction_action(item.item.title) in {
        "acquisition",
        "control-transfer",
    }:
        return True
    if item.control_effect in {
        CONTROL_TRANSFER,
        CONTROL_BUSINESS_TRANSFER,
        CONTROL_JOINT,
    }:
        return True
    compact = re.sub(r"\s+", "", item.item.title.lower())
    return bool(
        re.search(r"(?:최대주주|경영권|지분|주식)", compact)
        and re.search(
            r"(?:변경|교체|매각|양도|양수도|무산|철회|취소|계약해제)",
            compact,
        )
    )


def _is_control_deal_with_residual_minority_followup(
    cluster: IssueCluster,
) -> bool:
    """Keep a residual-stake follow-up inside its confirmed control deal.

    A signed controlling acquisition can be accompanied by coverage of the
    seller's remaining minority stake.  When both views already carry the
    same trusted issue identity, that is supporting coverage rather than a
    contradictory event taxonomy.
    """

    primary_items = [
        item
        for item in cluster.items
        if effective_story_role(item) in {"transaction", "status_update"}
    ]
    mna_items = [
        item
        for item in primary_items
        if effective_event_type(item) == EVENT_MNA
    ]
    minority_items = [
        item
        for item in primary_items
        if effective_event_type(item) == EVENT_MINORITY_EQUITY
    ]
    if not mna_items or not minority_items:
        return False
    if not any(item.control_effect == CONTROL_TRANSFER for item in mna_items):
        return False
    if any(
        item.control_effect not in {CONTROL_NON_CONTROL, CONTROL_UNKNOWN}
        or _has_explicit_non_control_claim(item)
        for item in minority_items
    ):
        return False

    mna_issue_keys = {
        value for item in mna_items if (value := issue_key(item))
    }
    return bool(mna_issue_keys) and all(
        issue_key(item) in mna_issue_keys for item in minority_items
    )


def _taxonomy_conflict_cluster_diagnostics(
    clusters: list[IssueCluster],
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    for cluster in clusters:
        primary_items = [
            item
            for item in cluster.items
            if effective_story_role(item) in {"transaction", "status_update"}
        ]
        dominant_control_transaction = _is_dominant_explicit_transaction_cluster(
            cluster,
            primary_items,
        )
        reasons = {
            reason
            for item in cluster.items
            if (reason := _item_taxonomy_conflict_reason(item))
            and not (
                dominant_control_transaction
                and effective_event_type(item) == EVENT_MINORITY_EQUITY
                and _is_full_stake_sale_outlier(item)
            )
        }
        primary_types = _cluster_primary_event_types(cluster)
        if len(primary_types) > 1:
            reasons.add("one event cluster contains conflicting primary event types")
        if not reasons:
            continue
        diagnostics.append(
            {
                "event_id": history_event_id(cluster),
                "title": cluster.representative.item.title,
                "article_count": len(cluster.items),
                "reasons": sorted(reasons),
            }
        )
    diagnostics.sort(key=lambda value: (value["event_id"], value["title"]))
    return diagnostics
