"""Resolve a sale target that another account describes by its business or plant."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from newsclipper import regex as re

from newsclipper.entity_identity import compact_entity_text
from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster, sort_event_items_for_representative
from newsclipper.models import ClassifiedItem
from newsclipper.sources.title_recovery import is_truncated_title
from newsclipper.taxonomy import EVENT_MINORITY_EQUITY, EVENT_MNA, effective_event_type

TOKEN = r"[가-힣a-zA-Z0-9&]+"
ACTOR = re.compile(rf"(?:^|[\[\"'‘“\] ]+)(?P<actor>{TOKEN})\s*[,，]\s*")
SECTOR = re.compile(
    rf"(?P<country>美|미국|中|중국|日|일본)\s*(?:데이터\s*센터\s*)?(?P<sector>{TOKEN}?)"
    rf"(?:시스템\s*)?\s*(?:업체|기업)\s*['‘“]?(?:(?P<target>{TOKEN})['’”]?\s*)?인수"
)
JV = re.compile(rf"(?:{TOKEN}\s*)?\((?P<abbr>[A-Z][A-Z0-9]{{2,}})\)(?:의)?\s*(?:보유\s*)?지분|"
                rf"합작(?:법인|사)\s+(?P<abbr_first>[A-Z][A-Z0-9]{{2,}})\s*\([^)]{{2,60}}\)\s*지분")
SITE = re.compile(rf"(?P<site>{TOKEN})\s+(?:생산\s*)?(?:합작\s*)?(?:법인|공장)(?:의)?\s*(?:지분|매각)")
HISTORICAL_SIGNING = re.compile(r"(?:지난\s*)?(?P<month>1[012]|[1-9])월\s+[^.。…⋯]{0,110}?계약을?\s*체결(?:했다|했으며|한 것으로)")
RESALE = re.compile(rf"(?P<target>{TOKEN})\s+재매각")
PARENT_RESALE = re.compile(
    rf"(?P<target>{TOKEN})\s*[,，]\s*(?P<parent>{TOKEN})(?:의)?\s+완전\s*자회사\s*편입"
    r"(?:\s*후|\s*\d+\s*(?:년|개월)\s*만에)\s*재매각"
)
NON_TARGETS = {"기업", "법인", "공장", "업체", "대상", "지분", "계열사", "자회사", "합작사", "합작법인"}


@dataclass(slots=True)
class Sale:
    kind: str
    actor: str
    target: str
    event_id: str
    sources: list[ClassifiedItem] = field(default_factory=list)
    descriptors: set[str] = field(default_factory=set)


def _actor(title: str) -> str:
    found = ACTOR.search(title)
    return compact_entity_text(found["actor"]) if found else ""


def _sector(title: str) -> tuple[str, str]:
    found = SECTOR.search(title)
    if not found:
        return "", ""
    name = re.sub(r"(?:와|과)$", "", found["target"] or "")
    return compact_entity_text(found["country"]) + ":" + compact_entity_text(found["sector"]), compact_entity_text(name)


def _sale_pairs(clusters: list[IssueCluster]) -> list[Sale]:
    sales = {}

    def register(kind, actor, target, key, row, descriptor=""):
        sale = sales.setdefault((kind, actor, target), Sale(kind, actor, target, key))
        sale.sources.append(row)
        if descriptor:
            sale.descriptors.add(descriptor)

    for cluster in clusters:
        for row in cluster.items:
            title, snippet = row.item.title, row.item.raw_snippet
            actor = _actor(title)
            if not actor or not row.item.published_at or row.item.origin == "dart":
                continue
            sector, target = _sector(title)
            if sector and target and target not in NON_TARGETS:
                key = "event:deal:" + "|".join(sorted((actor, target))) + "|acquisition"
                register("named_acquisition", actor, target, key, row, sector)
            if "매각" in title and re.search(r"합작|법인|공장", title) and (found := JV.search(snippet)):
                target = (found["abbr"] or found["abbr_first"]).lower()
                key = "event:deal:" + "|".join(sorted((actor, target))) + "|acquisition"
                site = SITE.search(title)
                register("joint_venture_sale", actor, target, key, row, site["site"] if site else "")
            resale = RESALE.search(title)
            if resale and ("자회사" in snippet and re.search(r"미확정|확정된\s*(?:바|사안|사항)", title + " " + snippet)):
                target = compact_entity_text(resale["target"])
                if target not in NON_TARGETS:
                    register("resale_response", "", target, "event:ownership-transfer:" + target, row)
        # A trusted alias already expresses the subject of this particular sale.
        # A buyer-led report can spell the same subject out as the company being sold.
        if any(re.search(r"인수\s*(?:검토|추진)|매각\s*(?:협상|도전|재도전)", row.item.title) for row in cluster.items):
            key = history_event_id(cluster)
            alias = re.fullmatch(r"event:alias:([^|:]+)\|acquisition", key)
            if alias:
                target = alias[1]
                for row in cluster.items:
                    if target in compact_entity_text(row.item.title) and row.item.published_at:
                        register("sale_review", "", target, key, row)
    return [
        sale for sale in sales.values()
        if (sale.kind != "named_acquisition" or
            len({descriptor.split(":", 1)[0] for descriptor in sale.descriptors}) == 1)
    ]


def _match(row: ClassifiedItem, sale: Sale) -> bool:
    title, snippet = row.item.title, row.item.raw_snippet
    if not row.item.published_at or not any(
        abs(other.item.published_at - row.item.published_at) <= timedelta(days=3) for other in sale.sources
    ):
        return False
    if row.item.origin == "dart" or effective_event_type(row) not in {EVENT_MNA, EVENT_MINORITY_EQUITY}:
        return False
    if re.search(r"(?:협상|인수|매각|거래)\s*(?:결렬|무산|철회|중단|종결|완료)(?!\s*(?:가능|우려|될까))", title):
        return False
    if sale.kind == "sale_review":
        return (sale.target in compact_entity_text(title)
                and bool(re.search(r"인수\s*(?:검토|추진|가능성|의향)|인수설|매각\s*(?:도전|재도전|협상|기로)", title)))
    if sale.kind == "resale_response":
        found = RESALE.search(title)
        actor = _actor(title)
        spelled = [compact_entity_text(other.item.title + " " + other.item.raw_snippet).replace("에스케이", "sk")
                   for other in sale.sources]
        parent = PARENT_RESALE.search(title)
        if parent and compact_entity_text(parent["target"]) == sale.target:
            return any(compact_entity_text(parent["parent"]) in text for text in spelled)
        return bool(found and compact_entity_text(found["target"]) == sale.target and actor
                    and any(actor in text for text in spelled))
    if _actor(title) != sale.actor:
        return False
    if sale.kind == "joint_venture_sale":
        if "매각" not in title or not re.search(r"지분|합작|법인|공장", title):
            return False
        found = JV.search(snippet)
        if found:
            return (found["abbr"] or found["abbr_first"]).lower() == sale.target
        site = SITE.search(title)
        return bool(site and site["site"] in sale.descriptors)
    if not re.search(r"인수", title):
        return False
    sector, target = _sector(title)
    if target:
        return target == sale.target and sector in sale.descriptors
    if sale.target in compact_entity_text(title):
        return True
    return sector in sale.descriptors


def _compatible_buyers(cluster: IssueCluster, sale: Sale) -> bool:
    if sale.kind != "sale_review":
        return True
    anchors = [compact_entity_text(row.item.title) for row in sale.sources]
    for row in cluster.items:
        lead = _actor(row.item.title)
        if lead and lead != sale.target and not any(lead in title for title in anchors):
            return False
        # Reports led by the target name the new interested buyer after the
        # headline break. A separate bidder for that issuer is its own leg.
        found = re.search(rf"(?:[,，…⋯]\s*|이번엔\s+)(?P<buyer>{TOKEN})\s*(?:인수\s*검토|거론)", row.item.title)
        if found and not any(compact_entity_text(found["buyer"]) in title for title in anchors):
            return False
    return True


def _dated_contract(sale: Sale, rows: list[ClassifiedItem]) -> str:
    if sale.kind != "joint_venture_sale":
        return ""
    # One directly identified plant sale can be reported months after signing.
    # A new signing or completion in a headline takes precedence over that recap.
    if any(re.search(r"(?:금일|오늘|이날).{0,22}(?:계약\s*체결|거래\s*종결)|(?:매각|인수)\s*완료", row.item.title) for row in rows):
        return ""
    months = set()
    for row in rows:
        for found in HISTORICAL_SIGNING.finditer(row.item.raw_snippet):
            if sale.target not in compact_entity_text(found[0]):
                continue
            if int(found["month"]) < row.item.published_at.month:
                months.add(int(found["month"]))
    return f"{months.pop()}월 계약 체결" if len(months) == 1 else ""


def _sale_parties(sale: Sale, rows: list[ClassifiedItem]) -> dict[str, str]:
    """Keep the spelling from the article that identifies each current party."""
    if sale.kind in {"joint_venture_sale", "named_acquisition"}:
        actor = next(ACTOR.search(row.item.title)["actor"] for row in sale.sources)
        if sale.kind == "named_acquisition":
            name = next(SECTOR.search(row.item.title)["target"] for row in sale.sources)
            return {"buyer": actor, "target": re.sub(r"(?:와|과)$", "", name)}
        parties = {"seller": actor, "target": sale.target.upper()}
        buyers = set()
        for row in sale.sources:
            match = re.search(rf"지분\s*(?:[\d.]+\s*%)?\s*(?:전량)?(?:을|를)\s+({TOKEN})에(?:게)?\s+넘기", row.item.raw_snippet)
            if match:
                buyers.add(match[1])
        if len(buyers) == 1:
            parties["buyer"] = buyers.pop()
        return parties
    if sale.kind == "sale_review":
        candidates = set()
        for row in rows:
            actor = ACTOR.search(row.item.title)
            subject = re.search(re.escape(sale.target) + r"\s*인수\s*(?:가능성\s*검토|검토|추진|설)", row.item.title, re.I)
            if actor and subject and actor.end() <= subject.start() and compact_entity_text(actor["actor"]) != sale.target:
                candidates.add(actor["actor"])
        # A spelled-out brand prefix, e.g. IBK기업은행, is part of the same
        # name only if the complete shorter name is also independently present.
        full = {name for name in candidates if not any(
            other.endswith(name) and re.fullmatch(r"[A-Z]{2,4}", other[:-len(name)]) for other in candidates if other != name
        )}
        if len(full) != 1:
            return {}
        buyer = full.pop()
        sellers = {actor["actor"] for row in rows if (actor := ACTOR.search(row.item.title))
                   and re.search(re.escape(sale.target) + r"\s*매각\s*협상", row.item.title, re.I)
                   and any(name in row.item.title for name in candidates) and actor["actor"] not in candidates}
        name = re.search(re.escape(sale.target), sale.sources[0].item.title, re.I)
        parties = {"buyer": buyer, "target": name[0] if name else sale.target}
        if len(sellers) == 1:
            parties["seller"] = sellers.pop()
        return parties
    if sale.kind == "resale_response":
        owners = {found["parent"] for row in rows if (found := PARENT_RESALE.search(row.item.title))
                  and compact_entity_text(found["target"]) == sale.target}
        if len(owners) == 1:
            return {"seller": owners.pop(), "target": sale.target}
    return {}


def fold_corroborated_sales(clusters: list[IssueCluster],
                            price_conflict: Callable[[list[IssueCluster]], bool]):
    """An ambiguous descriptor never selects between two named acquisition targets."""
    sales = _sale_pairs(clusters)
    if not sales:
        return clusters, []
    groups = defaultdict(list)
    for cluster in clusters:
        matches = [sale for sale in sales if any(_match(row, sale) for row in cluster.items)]
        if len(matches) == 1:
            sale = matches[0]
            if (sale.kind == "sale_review" and cluster.key in (sale.event_id, sale.event_id.removeprefix("event:"))
                    and all(row.item.origin != "dart" and effective_event_type(row) == EVENT_MNA
                            and not re.search(r"(?:협상|거래)\s*(?:종결|결렬|중단)", row.item.title)
                            for row in cluster.items)):
                groups[sale.event_id].append(cluster)
            elif all(_match(row, sale) for row in cluster.items) and _compatible_buyers(cluster, sale):
                groups[sale.event_id].append(cluster)
    if not groups:
        return clusters, []
    owners = {history_event_id(cluster): id(cluster) for cluster in clusters}
    merged = {}
    diagnostics = []
    for sale in sales:
        parts = groups.get(sale.event_id, [])
        if not parts or (len(parts) > 1 and price_conflict(parts)):
            continue
        if sale.event_id in owners and all(id(part) != owners[sale.event_id] for part in parts):
            continue
        if sale.kind == "sale_review" and len(parts) == 1:
            continue
        rows = [row for part in parts for row in part.items]
        sources = sorted({row.item.url for row in sale.sources})
        evidence = {"kind": sale.kind, "target": sale.target, "actor": sale.actor, "source_urls": sources}
        evidence["parties"] = _sale_parties(sale, rows)
        old_signing = _dated_contract(sale, rows)
        if old_signing:
            evidence["reported_contract"] = old_signing
        def primary_order(row):
            title = row.item.title
            if sale.kind == "named_acquisition":
                return (not is_truncated_title(title), sale.target in compact_entity_text(title) and _actor(title) == sale.actor
                        and not re.search(r"목표가|목표주가|투자의견|(?:넘는|넘어|웃돌)", title),)
            if sale.kind == "sale_review":
                return (bool(re.search(r"인수\s*검토", title) and re.search(r"확정된\s*바\s*없|미확정|구체\s*결정\s*없", title)),)
            if sale.kind == "resale_response":
                return (bool(re.search(r"미확정|확정된\s*(?:바|사안|사항)", title)),)
            return (effective_event_type(row) == EVENT_MNA and bool(SITE.search(title)), not is_truncated_title(title))

        representative = max(sort_event_items_for_representative(rows), key=primary_order)
        evidence["primary_url"] = representative.item.url
        for row in rows:
            row.item.metadata["_corroborated_sale_target"] = evidence
            row.item.metadata["_coalesced_event_id"] = sale.event_id
        combined = IssueCluster(sale.event_id, representative, rows)
        for part in parts:
            merged[id(part)] = combined
        diagnostics.append({"kind": sale.kind, "kept_event_id": sale.event_id,
                            "source_urls": sorted(row.item.url for row in rows)})
    result = {}
    for cluster in clusters:
        combined = merged.get(id(cluster), cluster)
        result[id(combined)] = combined
    return list(result.values()), diagnostics
