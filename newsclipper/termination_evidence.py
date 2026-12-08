"""Bind a present termination to named counterparties and the discontinued legal step."""
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
import re

from newsclipper.config import load_json
from newsclipper.dedupe import independent_publisher_count

_NAME = r"[가-힣A-Za-z][가-힣A-Za-z0-9&]{1,34}"
_PAIR = re.compile(rf"(?<![가-힣A-Za-z0-9])({_NAME})\s*[-·ㆍ–•]\s*({_NAME})(?=[\s,，…'’\"]|$)")
_END = re.compile(r"(?:합병|결합)(?:\s*(?:관련|논의|협상|계획|추진|최종|결국))*\s*(?:[은는이가을를]?\s*)?(?:무산|결렬|불발|종료|중단)|협상\s*(?:종료|결렬|중단)")
_UNCERTAIN = re.compile(r"\?|가능성|우려|전망|무산설|검토\s*중|종료설|일시\s*중단|잠정\s*중단|중단설|종료\s*후|재개|재협상|협상\s*타결|합병\s*계약\s*체결|요구|촉구|설마|여부|지난해|작년|과거|[0-9]+년\s*(?:전|만)|(?:무산|결렬|해지)\s*(?:후|뒤|가능|위기|아니|부인|일축)|(?:무산|결렬)[되될]?[나까지]")
_VALUATION = re.compile(r"(?:합산\s*(?:시가총액|시총)|합산\s*기업가치|합병(?:이\s*성사되면|\s*(?:후|기업의))\s*(?:기업가치|시가총액)|합병\s*기업의\s*시가총액)")
_CONTRACT_SUBJECT = re.compile(rf"^(?:\[[^]]+\]\s*)*(?:(?:미국|美|英|英國|일본|日)\s+)?({_NAME})\s*[,，]")
_COUNTERPARTY = re.compile(rf"(?<![가-힣A-Za-z])({_NAME})\s*(계열사)?(?:와|과)\s*(?:체결(?:했던|한)\s*)?(?:인수합병|인수|매각|합병|주식매매)\s*계약(?:을|의)?\s*(?:해지|종료|해제|파기)(?:했다|했으며|했다고|를?\s*통보)")
_GENERIC = {"합병", "관련", "업계", "주주", "회사", "양사", "증시", "매각", "인수", "기업", "업체", "당국", "계열사", "새주인", "투자자"}


def contract_termination(title, snippet):
    """A price move is incidental only when the report establishes an actual terminated agreement."""
    if _UNCERTAIN.search(title) or not re.search(r"(?:인수|매각|합병)\s*(?:계약\s*)?(?:최종\s*)?(?:무산|해지|결렬|파기|종료)", title):
        return None
    lead = _CONTRACT_SUBJECT.match(title)
    if not lead or lead[1] in _GENERIC or not re.search(re.escape(lead[1]), snippet):
        return None
    names = set()
    for clause in re.split(r"[|…!?]|(?<=다)\.", snippet):
        if _UNCERTAIN.search(clause):
            continue
        for other in _COUNTERPARTY.finditer(clause):
            # Search results concatenate distinct leads. A different named party's
            # terminated contract in one sentence cannot prove this headline.
            before = clause[:other.start()]
            named_actor = re.search(re.escape(lead[1]) + r"[가-힣]{0,10}(?:은|는|이|가)\s.{0,40}$", before)
            company_ref = re.search(r"회사(?:가|는)\s.{0,30}$", before) and re.search(
                re.escape(lead[1]) + r"(?:은|는|이|가)\s*.{0,25}?계약\s*(?:해지|종료|해제|파기)", snippet)
            if not (named_actor or company_ref):
                continue
            if other[1] not in _GENERIC and other[1] != lead[1]:
                names.add((lead[1], other[1] + (" 계열사" if other[2] else "")))
    return next(iter(names)) if len(names) == 1 else None


_MONEY = re.compile(
    r"(?:이|은|는|가)?\s*(?:약|최소|최대|총|대략|무려)?\s*"
    r"(?P<base>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>조|억|만)"
    r"(?:\s*(?P<sub>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<thousand>천)?억)?\s*(?P<currency>달러|원)"
)


def _combined_valuations(rows):
    claims = []
    seen = set()
    for row in rows:
        for clause in re.split(r"[|…]|(?<=다)\.", row.item.raw_snippet):
            for role in _VALUATION.finditer(clause):
                match = _MONEY.match(clause, role.end())
                if not match or (match["sub"] and match["unit"] != "조"):
                    continue
                scale = {"조": 1e12, "억": 1e8, "만": 1e4}[match["unit"]]
                total = float(match["base"].replace(",", "")) * scale
                if match["sub"]:
                    total += float(match["sub"].replace(",", "")) * (1e11 if match["thousand"] else 1e8)
                quote = clause[role.start():match.end()]
                if (row.item.url, quote) not in seen:
                    seen.add((row.item.url, quote))
                    claims.append({"source_url": row.item.url, "quote": quote, "value": total,
                                   "currency": "KRW" if match["currency"] == "원" else "USD"})
    return claims


def _issuer_notice(item, parties):
    """A direct, attributed corporate filing statement with both parties in the same clause."""
    for clause in re.split(r"[|.!?…]", item.raw_snippet):
        if not re.search(re.escape(parties[0]) + r"(?:은|는|이|가)\s", clause):
            continue
        if parties[1] not in clause or not _COUNTERPARTY.search(clause) or _UNCERTAIN.search(clause):
            continue
        if re.search(r"(?:계약(?:을)?\s*(?:해지|해제|종료|파기)(?:했다고|를?\s*통보했다고)\s*공시했다)", clause):
            return {"source_url": item.url, "quote": clause.strip()}
    return None


def _negotiation_pair(title):
    if not _END.search(title) or "합병" not in title or _UNCERTAIN.search(title):
        return None
    # Other news in a market digest cannot identify the deal's participants.
    if re.search(r"모닝\s*브리핑|주요\s*뉴스|특징주|증시|코스피|코스닥", title):
        return None
    pairs = {tuple(sorted((m[1], m[2]), key=str.casefold)) for m in _PAIR.finditer(title)
             if m[1] != m[2] and not {m[1], m[2]}.intersection(_GENERIC)
             and _END.search(title[m.end():m.end()+62])}
    return next(iter(pairs)) if len(pairs) == 1 else None


@lru_cache(maxsize=1)
def _official_documents():
    return load_json("config/verified-termination-filings.json")


def _filing(parties, stage, observed):
    """A document covers the same legal step and two named parties for a bounded publication window."""
    found = []
    for accession, doc in _official_documents().items():
        if doc["fact"] != stage or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
            continue
        if not re.fullmatch(r"https://www\.sec\.gov/Archives/edgar/data/\d+/" + accession.replace("-", "") + r"/[a-zA-Z0-9.-]+\.htm", doc["source_url"]):
            continue
        age = observed - datetime.fromisoformat(doc["accepted_at"])
        match = [[i for i, aliases in enumerate(doc["party_aliases"]) if party.casefold() in {a.casefold() for a in aliases}] for party in parties]
        if all(len(index) == 1 for index in match) and match[0] != match[1] and timedelta(0) <= age <= timedelta(days=3):
            found.append(doc)
    return found[0] if len(found) == 1 else None


def termination_evidence(cluster):
    return cluster.representative.item.metadata.get("_current_termination")


def bind_termination_evidence(clusters, as_of):
    for cluster in clusters:
        for row in cluster.items:
            row.item.metadata.pop("_current_termination", None)
        reports = defaultdict(list)
        for row in cluster.items:
            item = row.item
            if item.origin == "dart" or not item.published_at or not item.published_at.tzinfo or not timedelta(0) <= as_of-item.published_at <= timedelta(days=3):
                continue
            if pair := contract_termination(item.title, item.raw_snippet):
                reports[("agreement_terminated", pair)].append(row)
            elif pair := _negotiation_pair(item.title):
                reports[("merger_talks_ended", pair)].append(row)
        if len(reports) != 1:
            continue
        (stage, parties), rows = next(iter(reports.items()))
        if cluster.representative not in rows:
            continue
        filings = [_filing(parties, stage, row.item.published_at) for row in rows]
        filing = next((doc for doc in filings if doc), None)
        issuer_notice = next((notice for row in rows if (notice := _issuer_notice(row.item, parties))), None) if stage == "agreement_terminated" else None
        if not filing and not issuer_notice and independent_publisher_count(rows) < 2:
            continue
        # A combined company valuation can establish scale but is never the purchase price.
        # Without a source specifying what the figure measures, keep normal amount conflict checks.
        valuations = _combined_valuations(rows)
        stock_exchange = any(re.search(r"주식\s*교환|주식을\s*맞바꾸|주식\s*교환비율", row.item.raw_snippet) for row in rows)
        if stage == "merger_talks_ended":
            talks_ended = any(re.search(r"(?:논의|협상)(?:을|를|가|이)?\s*(?:최종\s*)?(?:종료|중단|결렬)",
                                        row.item.title + " | " + row.item.raw_snippet) for row in rows)
            if not (valuations and stock_exchange and (filing or talks_ended)):
                continue
        if any(re.search(r"(?:계약\s*(?:체결|해지)|거래\s*종결|협상\s*재개|새\s*계약)", row.item.title) for row in cluster.items if row not in rows):
            continue
        article = max(rows, key=lambda r: (not bool(re.search(r"\d",r.item.title)), r.score, r.item.url))
        names = list(parties)
        if stage == "merger_talks_ended":
            title = "·".join(names) + ", 합병 협상 종료"
        else:
            title = names[0] + "·" + names[1] + ", 인수합병 계약 해지"
        evidence = {"stage": stage, "parties": names, "title": title, "source_url": article.item.url,
                    "corroborating_urls": [r.item.url for r in rows], "valuation_evidence": valuations, "filing": filing, "issuer_notice": issuer_notice}
        cluster.representative.item.metadata["_current_termination"] = evidence
