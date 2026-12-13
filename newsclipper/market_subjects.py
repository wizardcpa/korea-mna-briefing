"""Match a named asset, operator, or absorbed company to the transaction clause."""
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from newsclipper.official_geography import KST, KR_ADDRESS

_NAME = r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9&.\-]{1,44}"
_RESOURCE_STAKE = re.compile(
    rf"^(?:\[[^\]]+\]\s*)*(?P<actor>{_NAME})[,，]\s*"
    r"(?:[가-힣A-Za-z0-9&.-]{1,40}(?:을|를)?\s+제치고\s+)?(?P<place>[^\s,，]{1,8})\s+"
    r"(?P<asset>(?:(?:대형|해상|육상|소재)\s+){0,2}(?:가스전|유전|광산|광구))"
    r"(?:의)?\s+지분\s+\d{1,3}(?:\.\d+)?\s*%[를을]?\s*"
    r"(?P<action>품나|품는다|인수|매입|매각|양도)(?=$|[\s…⋯,，?])"
)
_DIRECTED_SALE = re.compile(
    rf"^(?:\[[^\]]+\]\s*)*(?P<seller>{_NAME})[,，]\s*['‘]?(?P<brand>{_NAME})['’]?\s+"
    rf"경영권\s+{_NAME}?에(?:게)?\s+"
    r"(?:[\d,.]+\s*(?:조|억|만)(?:\s*원)?(?:에)?\s+)?(?:매각|양도)(?=$|[\s…⋯,，])"
)
_ABSORPTION = re.compile(rf"^(?:\[[^\]]+\]\s*)*({_NAME})[,，]\s*({_NAME}?)"
                         r"(?:을|를)?\s+흡수\s*합병(?=$|[\s…⋯,，])")
_LEGAL = r"(?:㈜|\(주\)|주식회사)\s*"
_RATIO = re.compile(rf"^({_LEGAL}{_NAME})\s*:\s*({_LEGAL}{_NAME})\s+\d+(?:\.\d+)?\s*:\s*\d+(?:\.\d+)?$")


def resource_stake(headline, countries):
    match = _RESOURCE_STAKE.match(headline)
    return match if match and match["place"] in countries else None


def directed_sale(item):
    """In 'A, B 경영권 C에 매각', C is the recipient, B the object."""
    match = _DIRECTED_SALE.match(item.title)
    if not match:
        return None
    brand = match["brand"]
    seller = match["seller"]
    # The article must identify the same seller, brand, domestic operating
    # company and interests sold. The brand owner's domicile may be elsewhere.
    operator = re.search(
        rf"(?<!\w){re.escape(seller)}[은는이가]\s+['‘]?{re.escape(brand)}['’]?(?:의)?\s+"
        rf"국내\s+운영사(?:인)?\s+({_NAME}?)(?:의)?\s+경영권[을를](?=\s|$)",
        item.raw_snippet,
    )
    return seller, brand, operator[1] if operator else ""


def absorption_pair(item):
    """Require directional absorption, not an unordered pair of merger participants."""
    if item.origin != "dart":
        match = _ABSORPTION.match(item.title)
        # "A, B에 흡수합병" uses the passive direction. Do not promote
        # the survivor plus its locative particle to an absorbed company.
        # Leave that wording to the existing issuer/filing review.
        if (match and match[1] != match[2]
                and not match[2].endswith(("에", "에게", "으로"))):
            return match.groups()
        return None
    meta = item.metadata
    if (urlsplit(item.url).hostname != "dart.fss.or.kr" or meta.get("dart_detail_status") != "ok"
            or meta.get("transaction_type") != "merger" or "회사합병결정" not in item.title):
        return None
    fields = meta.get("transaction_material_fields") or {}
    roles = meta.get("transaction_party_roles")
    parties = roles.get("merger_party") if isinstance(roles, dict) else None
    if not isinstance(fields, dict) or not isinstance(parties, list) or len(parties) != 1:
        return None
    ratio = _RATIO.fullmatch(str(fields.get("merger_ratio") or ""))
    if not ratio or not isinstance(parties[0], str):
        return None
    acquirer, absorbed = (re.sub("^" + _LEGAL, "", name) for name in ratio.groups())
    named_party = re.sub(r"\(\s*\*?주\s*\d+\s*\)$", "", parties[0]).strip()
    if re.sub("^" + _LEGAL, "", named_party) != absorbed or acquirer == absorbed:
        return None
    return acquirer, absorbed


def merger_address_rows(rows, continued):
    """Keep the location under the absorbed entity's own spanning role cell."""
    found = set()
    target = ""
    for index, row in enumerate(rows):
        if index not in continued:
            target = ""
            if (len(row) == 3 and re.sub(r"[\s()]", "", row[0]) == "합병후소멸법인피합병법인"
                    and row[1] in {"상호", "회사명", "법인명"}):
                target = re.sub("^" + _LEGAL, "", row[2]).strip()
        elif target and len(row) == 2 and row[0] in {"소재지", "본점소재지"}:
            found.add((target, row[1].strip()))
    if len(found) == 1:
        target, address = found.pop()
        if KR_ADDRESS.match(address):
            return {"target": target, "address": address, "country": "KR"}
    return None


@lru_cache(maxsize=1)
def _reviewed_filing_locations():
    path = Path(__file__).resolve().parents[1] / "config" / "verified-merger-locations.json"
    return json.loads(path.read_text(encoding="utf-8"))


def absorption_location(item, pair):
    """Use only the actual dated, detailed DART notice for these exact parties."""
    if item.origin != "dart" or absorption_pair(item) != pair:
        return None
    meta = item.metadata
    receipt = meta.get("receipt_no")
    if not (isinstance(receipt, str) and re.fullmatch(r"[0-9]{14}", receipt)
            and item.url == "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt
            and item.published_at and item.published_at.tzinfo
            and item.published_at.astimezone(KST).strftime("%Y%m%d") == receipt[:8]):
        return None
    proof = meta.get("dart_absorbed_company_location")
    mirror = None
    if proof is None:
        # Older archived input predates extraction of the address row. Bind its
        # verified transcription to all the original filing identifiers.
        reviewed = _reviewed_filing_locations().get(receipt)
        if not (reviewed and reviewed["source_url"] == item.url and reviewed["corp_code"] == meta.get("corp_code")
                and reviewed["acquirer"] == pair[0] and reviewed["target"] == pair[1]
                and reviewed["ratio"] == (meta.get("transaction_material_fields") or {}).get("merger_ratio")):
            return None
        proof = reviewed
        mirror = reviewed["transcript_url"]
    if not (isinstance(proof, dict) and proof.get("target") == pair[1] and proof.get("country") == "KR"
            and isinstance(proof.get("address"), str) and KR_ADDRESS.match(proof["address"])):
        return None
    result = dict(country="KR", target=pair[1], basis="absorption_filing_address",
                  source_url=item.url, evidence_text=pair[1] + " · 소멸법인 소재지 " + proof["address"])
    if mirror:
        result["transcript_url"] = mirror
    return result
