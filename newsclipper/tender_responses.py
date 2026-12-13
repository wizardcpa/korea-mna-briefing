"""Keep an issuer's response about a possible tender with its named acquisition."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import timedelta

from newsclipper.issues import IssueCluster, canonical_company_name, entity_name_variants, sort_event_items_for_representative
from newsclipper.models import ClassifiedItem
from newsclipper.sources.title_recovery import is_truncated_title

COMMENTATOR = re.compile(r"위원회|대전환위|자본시장위|자대위")
NAME = r"[가-힣A-Za-z0-9&證]{2,32}"
LEAD = re.compile(rf"^(?:\[[^]]+\]\s*)?(?P<buyer>{NAME})(?:\s*[,，]\s*|\s*[“\"]\s*)"
                  rf"(?P<target>{NAME})\s+(?:경영권\s+)?(?:인수|공개매수)")
PENDING = re.compile(r"공개\s*매수(?:의?\s*(?:여부|계획|관련|추진|실시|진행|계획에\s*대해))?"
                     r"\s*(?:은|는|에\s*대해)?\s*(?:아직\s*)?(?:미정|미확정|"
                     r"(?:결정|확정|정해)(?:된|진)?\s*(?:바|사항|것)(?:이|은|는)?\s*없)")
FIRM_TENDER = re.compile(r"공개\s*매수\s*(?:신고서\s*제출|개시(?:했다|$|[ …,])|완료|종료)")
POLICY = re.compile(r"의무\s*공개\s*매수|공개\s*매수\s*(?:제도|법안|의무화)")
CASE = re.compile(r"인수|매각|지분\s*거래|공개\s*매수|주주\s*권익|경영권")
REACTION = re.compile(r"우려|비판|저격|지적|제동|브레이크|불평등|소외|형평|소액주주|주주|경영권\s*프리미엄|공개\s*매수|인수\s*자금")
NEW_LEG = re.compile(r"(?:인수|매각|주식매매|양수도)\s*계약.{0,6}(?:체결|해지)|"
                     r"(?:인수|매각|거래)\s*(?:종결|완료|무산|철회|확정)|"
                     r"(?:인수가|매각가|거래조건).{0,6}(?:인상|인하|변경)|(?:본입찰|본실사)\s*(?:참여|착수|완료)")
LEGISLATION = re.compile(r"입법|제도\s*개선|의무화|자본시장법|법안|국회|의무\s*공개\s*매수.{0,10}손질|50\s*%\s*\+\s*1\s*주")



def tender_demand_context(title: str) -> str:
    """Separate a disputed or hypothetical demand from launching a tender."""
    if FIRM_TENDER.search(title):
        return ""
    if re.search(r"(?:100\s*%|전량|전체)\s*(?:공개\s*매수|인수)\s*요구(?:설)?"
                 r".{0,12}(?:사실\s*(?:무근|아니|아냐)|부인)", title):
        return "denied"
    if re.search(r"공개\s*매수(?:를)?\s*(?:요구|강제)(?:하|한다|될|할|했을)?(?:면|\s*경우|\s*시)", title):
        return "conditional"
    return ""


def pending_tender(title: str) -> bool:
    return bool(PENDING.search(title)) and not FIRM_TENDER.search(title)


def _anchor(row: ClassifiedItem) -> tuple[str, str] | None:
    if row.item.origin == "dart" or not row.item.published_at or not pending_tender(row.item.title):
        return None
    lead = LEAD.match(row.item.title)
    if not lead or COMMENTATOR.search(lead["buyer"]):
        return None
    buyer, target = (canonical_company_name(lead[k]) for k in ("buyer", "target"))
    source = row.item.title + " " + row.item.raw_snippet
    if buyer != target and all(name and name.casefold() in source.casefold() for name in (buyer, target)):
        return buyer, target
    return None


def _aliases(company: str, source_spelling: set[str]) -> set[str]:
    return {company, *entity_name_variants(company), *source_spelling}


def _mentions(text: str, aliases: set[str]) -> bool:
    return any(re.search(r"(?<![가-힣A-Za-z0-9])" + re.escape(name)
                         + r"(?=$|[^가-힣A-Za-z0-9]|(?:이|가|을|를|은|는|과|와|에|의|측)(?=$|\s))", text, re.I)
               for name in aliases)


def partition_tender_responses(rows: list[ClassifiedItem]) -> tuple[list[ClassifiedItem], list[IssueCluster]]:
    anchors = defaultdict(list)
    for row in rows:
        if pair := _anchor(row):
            anchors[pair].append(row)
    if not anchors:
        return rows, []
    aliases = {}
    for pair, reports in anchors.items():
        leads = [LEAD.match(row.item.title) for row in reports]
        aliases[pair] = [_aliases(name, {lead[role] for lead in leads}) for name, role in zip(pair, ("buyer", "target"))]
    # A current filing or a fresh offer by this buyer belongs to the normal
    # milestone pipeline. Its new terms must survive an earlier non-decision.
    for pair, (buyers, targets) in list(aliases.items()):
        if any((FIRM_TENDER.search(row.item.title) or NEW_LEG.search(row.item.title))
               and _mentions(row.item.title, buyers) and _mentions(row.item.title, targets) for row in rows):
            del aliases[pair]
    if not aliases:
        return rows, []
    groups = defaultdict(list)
    policy = []
    remainder = []
    for row in rows:
        title = row.item.title
        matches = []
        if (row.item.origin != "dart" and CASE.search(title) and REACTION.search(title)
                and not NEW_LEG.search(title) and not FIRM_TENDER.search(title)):
            for pair, (buyers, targets) in aliases.items():
                # An article on legislation can cite a transaction as an
                # example. A company response must have a named headline leg.
                if not row.item.published_at or not any(
                    abs(row.item.published_at - source.item.published_at) <= timedelta(days=2) for source in anchors[pair]
                ):
                    continue
                has_buyer, has_target = _mentions(title, buyers), _mentions(title, targets)
                # Some search headlines cut the target name mid-word. Require
                # the full transacting pair in the source text to complete it.
                truncated = re.search(r"([가-힣A-Za-z0-9]{3,})\.{2,}$", title)
                if (truncated and pair[1].startswith(truncated[1]) and _mentions(row.item.raw_snippet, buyers)
                        and _mentions(row.item.raw_snippet, targets)):
                    has_target = True
                if POLICY.search(title) and not (has_buyer and has_target):
                    continue
                if not (has_buyer or has_target):
                    continue
                lead = LEAD.match(title)
                if (lead and canonical_company_name(lead["buyer"]) != pair[0]
                        and not COMMENTATOR.search(lead["buyer"])):
                    continue
                text = title + " " + row.item.raw_snippet
                # A target-led shareholder reaction may omit the actor. Only
                # use it when the sale scope is explicit and the response pair
                # is unique. A named alternative bidder needs its own evidence.
                target_reaction = (has_target and re.search(r"지분\s*거래|경영권\s*매각|(?:증권|證)\s*매각|인수\s*방식", title)
                                   and re.search(r"위원회|대전환위|자본시장위|자대위|소액주주|개미\s*소외", title)
                                   and not re.search(r"(?:증권|證)\s*[,，].{0,20}인수", title))
                if (_mentions(text, buyers) and _mentions(text, targets)) or target_reaction:
                    matches.append(pair)
        if len(matches) == 1:
            groups[matches[0]].append(row)
        elif (row.item.origin != "dart" and LEGISLATION.search(title)
              and re.search(r"자본시장|자대위|대전환위|정무위", title + " " + row.item.raw_snippet)
              and (POLICY.search(title) or ("공개매수" in title and "50%" in title))):
            policy.append(row)
        else:
            remainder.append(row)
    clusters = []
    if policy:
        key = "event:alias:자본시장법개정:의무공개매수|legal-reform"
        ordered = sort_event_items_for_representative(policy)
        for row in ordered:
            row.item.metadata["_coalesced_event_id"] = key
            row.item.metadata["_mandatory_tender_policy"] = True
            row.stage, row.event_type, row.deal_status, row.story_role = "지배구조/승계", "governance", "unknown", "policy"
        clusters.append(IssueCluster(key, ordered[0], ordered))
    for (buyer, target), members in groups.items():
        sources = [row for row in members if _anchor(row) == (buyer, target)]
        if not sources:
            remainder.extend(members)
            continue
        # Keep the complete, attributable issuer response and its original link.
        primary = max(sources, key=lambda row: (not is_truncated_title(row.item.title),
                      buyer in row.item.title, "인수" in row.item.title, row.score))
        key = "event:deal:" + "|".join(sorted((buyer.casefold(), target.casefold()))) + "|acquisition"
        ordered = [primary, *(row for row in sort_event_items_for_representative(members) if row is not primary)]
        for row in ordered:
            meta = row.item.metadata
            meta["_tender_response"] = {"buyer": buyer, "target": target, "primary": primary.item.url}
            meta["_coalesced_event_id"] = key
            meta["transaction_party_roles"] = {"buyer": [buyer], "target": [target]}
            meta["transaction_parties"] = [buyer, target]
            row.event_type, row.story_role = "mna", "transaction"
            row.stage, row.deal_status = "진행 중 딜/매각설", "review"
        clusters.append(IssueCluster(key, primary, ordered))
    return remainder, clusters
