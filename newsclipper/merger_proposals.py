"""Separate a proposed merger from previous unsuccessful sales of one participant."""

from __future__ import annotations

import re
from collections import defaultdict

from newsclipper.issues import IssueCluster, canonical_company_name
from newsclipper.models import ClassifiedItem


_NAME = r"[A-Za-z가-힣0-9&]{2,30}"
_HISTORICAL_SALE = re.compile(
    rf"(?:\d+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|수)\s*(?:번|차례|차)\s*"
    rf"매각(?:이|이\s*잇따라)?\s*(?:불발|무산|결렬)(?:됐던|된|됐지만)\s+(?P<subject>{_NAME})"
)
_PAIR = re.compile(rf"(?P<left>{_NAME})\s*[-·ㆍ]\s*(?P<right>{_NAME})(?:의)?\s+"
                   r"(?:흡수)?합병(?:설|\s*(?:검토|추진|논의))")
_REVIEW = re.compile(r"(?:흡수)?합병\s*(?:검토|추진|논의)")
# A new step must retain its own evidence and date, even beside a review article.
_DECISION = re.compile(r"합병(?:안|계약|협상)?(?:이|을|은)?\s*(?:계약\s*)?(?:승인|체결|결의|가결|부결|철회|무산|결렬|완료|종료|취소)")
_FRESH_BID = re.compile(r"(?:입찰|실사)\s*(?:참여|착수|제출)|우선협상대상자\s*선정|인수\s*계약\s*체결")


def _past_sale_subject(title: str) -> str:
    match = _HISTORICAL_SALE.search(title)
    return match["subject"] if match else ""


def _party_pair(row: ClassifiedItem) -> tuple[str, str] | None:
    title = row.item.title
    if row.item.origin == "dart" or _DECISION.search(title):
        return None
    match = _PAIR.search(title)
    if match:
        return match["left"], match["right"]
    subject = _past_sale_subject(title)
    partner = re.search(rf"(?P<name>{_NAME}?)(?:과|와)\s+(?:흡수)?합병\s*(?:검토|논의|추진)", title)
    return (subject, partner["name"]) if subject and partner else None


def _in_source(row: ClassifiedItem, names: tuple[str, str]) -> bool:
    text = row.item.title + " " + row.item.raw_snippet
    return all(name.casefold() in text.casefold() for name in names)


def _matches_pair(row: ClassifiedItem, names: tuple[str, str]) -> bool:
    pair = _party_pair(row)
    if not pair or not _in_source(row, names):
        return False
    # A newspaper may abbreviate a name in its headline. Both full names
    # must occur locally and only one component may be shortened.
    for left, right in (pair, pair[::-1]):
        if ((left == names[0] and names[1].startswith(right)) or
                (right == names[1] and names[0].startswith(left))):
            return True
    return False


def _parent_names(members: list[ClassifiedItem], party: str) -> set[str]:
    parents = set()
    relation = re.compile(rf"(?<!\w)({_NAME}?)(?:의|은|는)?\s+(?:보험\s+)?자회사(?:인)?\s+{re.escape(party)}")
    for row in members:
        parents.update(canonical_company_name(match[1]) for match in relation.finditer(row.item.raw_snippet))
    return parents


def _related_commentary(row: ClassifiedItem, subject: str, parents: set[str]) -> bool:
    # An old bid and a proposed merger are not automatically the same leg.
    # Require the current commentary to name the prospective parent of the
    # merging company and frame the previous attempts as background.
    if (row.item.origin == "dart" or _past_sale_subject(row.item.title) != subject
            or _FRESH_BID.search(row.item.title) or not re.search(r"고민|과제|부담|셈법", row.item.title)):
        return False
    candidate = re.search(rf"(?:새|유력(?:한)?)\s*인수\s*후보로\s+({_NAME}?)(?:이|가)\s+", row.item.raw_snippet)
    return bool(candidate and canonical_company_name(candidate[1]) in parents)


def group_merger_proposals(clusters: list[IssueCluster]) -> list[IssueCluster]:
    """Attach directly corroborated coverage to a named merger review."""
    rows = [row for cluster in clusters for row in cluster.items]
    proposals = {_party_pair(row) for row in rows if _past_sale_subject(row.item.title)}
    proposals.discard(None)
    if not proposals:
        return clusters
    matched = defaultdict(list)
    for subject, other in sorted(proposals):
        if subject == other:
            continue
        names = (subject, other)
        direct = [row for row in rows if _matches_pair(row, names)]
        if len({row.item.source for row in direct}) < 2:
            continue
        if any(_DECISION.search(row.item.title) and _in_source(row, names) for row in rows):
            continue
        parents = _parent_names(direct, other)
        for cluster in clusters:
            if all(_matches_pair(row, names) or _related_commentary(row, subject, parents) for row in cluster.items):
                matched[id(cluster)].append(names)
    result = []
    by_pair = defaultdict(list)
    for cluster in clusters:
        matches = matched[id(cluster)]
        if len(matches) == 1:
            by_pair[matches[0]].append(cluster)
        else:
            result.append(cluster)
    for names, matched_clusters in by_pair.items():
        members = [row for cluster in matched_clusters for row in cluster.items]
        direct = [row for row in members if _matches_pair(row, names)]
        if not direct:
            result.extend(matched_clusters)
            continue
        primary = max(direct, key=lambda row: (
            all(name in row.item.title for name in names), not _past_sale_subject(row.item.title),
            "합병 검토" in row.item.title, bool(_REVIEW.search(row.item.title)), row.score, row.item.url,
        ))
        key = "event:deal:" + "|".join(sorted(canonical_company_name(n).casefold() for n in names)) + "|merger"
        evidence = {"key": key, "primary": primary.item.url, "parties": list(names),
                    "facts": ["stage:ongoing", "status:merger-review"]}
        for row in members:
            row.item.metadata["_reviewed_proposal"] = evidence
            row.item.metadata["_coalesced_event_id"] = key
            row.item.metadata["transaction_parties"] = list(names)
            row.item.metadata["transaction_party_roles"] = {"merger_parties": list(names)}
            row.event_type, row.deal_status, row.control_effect = "mna", "review", "unknown"
            row.stage, row.story_role = "진행 중 딜/매각설", "transaction"
        result.append(IssueCluster(key, primary, members))
    return result
