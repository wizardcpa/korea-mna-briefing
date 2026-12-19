"""Join a listed parent's separate funding filing to an overseas acquisition.

The filing identifies the parent and vehicle. Only a report on the purchase
can identify the end target and stake. Never copy between the two sets of terms.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
import re

from newsclipper.entity_identity import acronym_identity_key

_QUOTE = r"""["'‘’“”]?"""
_VIA = re.compile(
    rf"(?:자회사|종속회사)(?:인)?\s*{_QUOTE}(?P<vehicle>[가-힣A-Za-z0-9&.-]{{2,40}}){_QUOTE}"
    rf"(?:\s*\((?P<alias>[가-힣A-Za-z0-9&. -]{{2,50}})\){_QUOTE})?"
    rf"(?:[을를]\s*통해|[으]?로)\s+{_QUOTE}(?P<target>[가-힣A-Za-z0-9&.-]{{2,40}}?){_QUOTE}"
    r"(?:의)?\s+지분\s*(?P<pct>\d{1,3}(?:\.\d+)?)\s*%[을를]?\s*"
    r"(?:확보|취득|인수)(?:할\s*(?:예정|계획)|하기로\s*(?:의결|결정)|하는\s*안건을\s*(?:의결|승인))"
)


def _funding_filings(sources):
    for reports in sources.values():
        for (role, issuer, vehicle), item in reports.values():
            meta = item.metadata
            if (role == "buyer" and item.origin == "dart" and meta.get("dart_detail_status") == "ok"
                    and re.fullmatch(r"https://dart\.fss\.or\.kr/dsaf001/main\.do\?rcpNo=\d{14}", item.url)
                    and re.fullmatch(r"\d{6}", str(meta.get("stock_code", "")))
                    and (meta.get("dart_acquisition_relationship") or {}).get("relation") in
                    {"자회사", "종속회사", "계열회사", "계열사"}):
                yield issuer, vehicle, item


def subsidiary_purchase(record, trades, sources):
    """Require an unambiguous overseas target and both ends of a dated ownership chain."""
    if record["market"] != "overseas" or record["foreign_only"]:
        return None
    targets = {e["target"].casefold() for e in record["evidence"] if e.get("target")}
    if len(targets) != 1:
        return None
    filings = list(_funding_filings(sources))
    if not filings:
        return None
    proofs = {}
    for key in sorted(set(trades)):
        if key[0] != "buyer" or key[2] not in targets:
            continue
        for (_, buyer, target), item in sources.get(key, {}).values():
            if item.origin == "dart" or re.search(r"과거|회고|무산|철회|취소|부인|지분\s*매각", item.title):
                continue
            for match in _VIA.finditer(item.raw_snippet):
                if match["target"].casefold() != key[2] or not 0 < Decimal(match["pct"]) <= 100:
                    continue
                vehicles = {match["vehicle"].casefold(), (match["alias"] or "").casefold()}
                for issuer, vehicle, filing in filings:
                    if vehicle.casefold() not in vehicles or vehicle.casefold() in targets:
                        continue
                    if abs(filing.published_at - item.published_at) > timedelta(hours=36):
                        continue
                    acronym = acronym_identity_key(issuer)
                    if issuer.casefold() != key[1] and not (acronym and acronym == acronym_identity_key(buyer)):
                        continue
                    ratio = format(Decimal(match["pct"]).normalize(), "f")
                    proof = dict(
                        parent=issuer, vehicle=vehicle, target=target, stake=ratio,
                        source_url=item.url, filing_url=filing.url,
                    )
                    # Input ranking can vary across collectors. Keep the same source on replay.
                    key_id = (issuer, vehicle, ratio, filing.url)
                    if key_id not in proofs or item.url < proofs[key_id]["source_url"]:
                        proofs[key_id] = proof
    return next(iter(proofs.values())) if len(proofs) == 1 else None
