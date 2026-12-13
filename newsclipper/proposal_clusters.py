"""Same-day, source-bound deal proposals whose headlines emphasize different roles."""
import re
from collections import defaultdict
from datetime import timedelta

from newsclipper.issues import IssueCluster, canonical_company_name
from newsclipper.sources.title_recovery import is_truncated_title

NAME = r"[가-힣A-Za-z0-9&]{2,35}"
HEAD = re.compile(r"^(?:\[[^]]+\]\s*)*(?:['‘][^’']+['’]\s*)?(?P<actor>" + NAME + r")\s*[,，]\s*")
FIRM = re.compile(r"계약\s*(?:체결|해지)|(?:인수|매각|거래)\s*(?:완료|종결|철회)|매각가\s*(?:확정|변경)")
SELF_RESPONSE = re.compile(r"(?:M&A\s*)?매물(?:설|\s*보도).{0,45}(?:확정된\s*(?:바|사항)[이가은는]?\s*없|미확정)", re.I)
TARGET_RESPONSE = re.compile(rf"(?P<target>{NAME})\s+매각설에\s*[“'\"](?:검토\s*중|미확정|확정된\s*바\s*없)")
SHARE_SALE = re.compile(rf"(?P<target>{NAME})\s+지분\s*(?P<ratio>\d+(?:\.\d+)?)\s*%\s*매각")
STAKE_ROLES = re.compile(
    rf"(?P<buyer>{NAME})(?:\([A-Za-z .]+\))?에(?:게)?\s+(?P<target>{NAME})\s+지분\s*"
    r"(?P<ratio>\d+(?:\.\d+)?)\s*%를?\s*매각"
)


def proposal(cluster_or_items):
    items = cluster_or_items.items if isinstance(cluster_or_items, IssueCluster) else cluster_or_items
    if items and (marker := items[0].item.metadata.get("_reviewed_proposal")):
        if all(row.item.metadata.get("_reviewed_proposal") == marker for row in items):
            return marker
    return None


def bind(clusters, primary, key, roles, facts, *, detail="", control="unknown", status="review"):
    parties = list(dict.fromkeys(name for values in roles.values() for name in values))
    marker = {"primary": primary.item.url, "parties": parties, "facts": sorted(facts), "key": key, "detail": detail}
    rows = [row for cluster in clusters for row in cluster.items]
    for row in rows:
        row.item.metadata.update(_reviewed_proposal=marker, _coalesced_event_id=key,
                                 transaction_parties=parties, transaction_party_roles=roles)
        row.stage, row.deal_status, row.control_effect = "진행 중 딜/매각설", status, control
        row.event_type, row.story_role = "mna", "transaction"
    return IssueCluster(key, primary, rows)


def _named(title, name):
    return bool(re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|[^가-힣A-Za-z0-9]|[이가은는의을를]\s)", title, re.I))


def _issuer_scope(row):
    title = row.item.title
    if row.item.origin == "dart" or not (lead := HEAD.match(title)):
        return None
    actor, claim = lead["actor"], title[lead.end():]
    if SELF_RESPONSE.search(claim) and re.search(r"확정|결정|공시", row.item.raw_snippet):
        return (actor, actor)
    if (sale := TARGET_RESPONSE.match(claim)) and sale["target"] != actor:
        return (actor, sale["target"])
    return None


def _contemporaneous(cluster, primary):
    return bool(primary.item.published_at and all(
        row.item.published_at and abs(row.item.published_at - primary.item.published_at) <= timedelta(days=2)
        for row in cluster.items
    ))


def _scope_cluster(cluster, actor, target):
    if any(row.item.origin == "dart" or FIRM.search(row.item.title) for row in cluster.items):
        return False
    for row in cluster.items:
        title = row.item.title
        if actor != target:
            if (not _named(title, target)
                    or not re.search(rf"{re.escape(target)}['’”\"]?(?:의)?\s*(?:매각|인수|관련\s*지분거래|편입)", title, re.I)):
                return False
        elif (not _named(title, target)
              or not re.search(r"경영권\s*매각|매각\s*(?:추진|가능)|매물(?:설|\s*보도)|매각설|M&A\s*가능성|구조조정", title)):
            return False
        if re.search(r"자회사|사업부|부동산|사옥|공장|별도\s*매물", title):
            return False
    return True


def _issuer_sales(clusters):
    anchors = defaultdict(list)
    for cluster in clusters:
        for row in cluster.items:
            if scope := _issuer_scope(row):
                anchors[scope].append((cluster, row))
    result = list(clusters)
    for (actor, target), sources in anchors.items():
        primary = max((row for _, row in sources), key=lambda r: (
            not is_truncated_title(r.item.title), "매물설" in r.item.title or "매각설" in r.item.title, r.score))
        # Explicitly control the target of the issuer's denial. Other named
        # targets (or a fresh signed transaction) may appear on the same day.
        group = [c for c in result if _contemporaneous(c, primary) and _scope_cluster(c, actor, target)]
        if not group or not any(any(row is primary for row in c.items) for c in group):
            continue
        if ((len(group) == 1 and actor == target)
                or len({r.item.url for c in group for r in c.items}) < 2):
            continue
        roles = {"target": [target]}
        detail = ""
        facts = {"stage:ongoing"}
        if actor == target:
            facts.add("status:unconfirmed")
        else:
            roles["seller"] = [actor]
            buyers = set()
            for cluster in group:
                for row in cluster.items:
                    for m in re.finditer(rf"(?P<buyer>{NAME})(?:을|를)\s+(?:{re.escape(target)}\s+매각\s+)?우선협상대상자로\s+선정", row.item.raw_snippet):
                        buyers.add(m["buyer"])
            if len(buyers) == 1:
                buyer = buyers.pop()
                roles["bidder"] = [buyer]
                facts.add("status:preferred-bidder")
                detail = f"우선협상대상자 선정 보도 · {buyer}"
        key = "event:ownership-transfer:" + canonical_company_name(target).casefold()
        result = [c for c in result if c not in group] + [bind(group, primary, key, roles, facts, detail=detail)]
    return result


def _stake_targets(clusters):
    anchors = {}
    for cluster in clusters:
        for row in cluster.items:
            title = SHARE_SALE.search(row.item.title)
            actor = HEAD.match(row.item.title)
            offered = STAKE_ROLES.search(row.item.raw_snippet)
            if (row.item.origin != "dart" and title and actor and offered and title["ratio"] == offered["ratio"]
                    and re.search(r"공동\s*경영", row.item.raw_snippet)):
                anchors.setdefault((actor["actor"], offered["buyer"], offered["target"], offered["ratio"]), row)
    result = list(clusters)
    for (seller, buyer, target, ratio), primary in anchors.items():
        group = []
        for c in result:
            if _contemporaneous(c, primary) and all(row.item.origin != "dart" and not FIRM.search(row.item.title)
                   and (h := SHARE_SALE.search(row.item.title)) and h["ratio"] == ratio
                   and (lead := HEAD.match(row.item.title))
                   and (lead["actor"] == seller or (len(lead["actor"]) >= 2 and seller.startswith(lead["actor"])))
                   and target in row.item.raw_snippet and buyer in row.item.raw_snippet
                   and (h["target"] in target or h["target"].replace("석화", "석유화학") in target)
                   and not any(m["buyer"] != buyer for m in STAKE_ROLES.finditer(row.item.raw_snippet))
                   for row in c.items):
                group.append(c)
        if len(group) < 2 or not any(primary in c.items for c in group):
            continue
        facts = {"stage:ongoing", "control:joint_control", "stake-ratio:"+ratio}
        detail = f"{buyer} 측과 공동경영 추진"
        if any(re.search(rf"{re.escape(target)}\s*지분\s*인수\s*건을\s*기업결합\s*간이심사\s*대상으로\s*지정", row.item.raw_snippet) for c in group for row in c.items):
            detail += " · 기업결합 간이심사 대상 지정"
            facts.add("status:regulatory-review")
        key = "event:deal:" + "|".join(sorted((buyer.casefold(), target.casefold()))) + "|acquisition"
        result = [c for c in result if c not in group] + [bind(group, primary, key, {"buyer": [buyer], "target": [target], "seller": [seller]}, facts, detail=detail, control="joint_control")]
    return result


def group_sale_proposals(clusters):
    return _stake_targets(_issuer_sales(clusters))
