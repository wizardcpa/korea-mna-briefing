"""Dated evidence for a target, separate from both the seller and delivery history."""
from __future__ import annotations

from datetime import datetime, timedelta
import re

from newsclipper.amounts import iter_korean_won_amounts, financing_or_valuation_role
from newsclipper.country_codes import ISO_ALPHA2
from newsclipper.dedupe import publisher_domain
from newsclipper.geography_evidence import _location_evidence
from newsclipper.sources.title_recovery import _is_public_article_url


MAX_RECORDS = 1500
MAX_AGE = timedelta(days=90)
# The business description must modify this company, not a customer elsewhere
# in the article. Two words avoid single generic labels like "제조" or "투자".
_BUSINESS = r"([가-힣A-Za-z]{2,12}\s+[가-힣A-Za-z]{3,20}?)\s*(?:전문\s*)?(?:제조사|제조업체|업체|기업|전문회사)"
_HQ = re.compile(r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&]{2,35})(?:는|은)\s+"
                 r"[가-힣]{2,9}에\s*본사를\s*둔\s+")
_NON_ENTITY = re.compile(r"(?:자회사|현지법인|해외법인|사업부|공장|지분|영업권|물류센터|지점|판매법인|법인)$")


def _industry(text):
    return re.sub(r"용?\s+", "", text).casefold()


def _description(quote, target):
    head = _HQ.search(quote)
    if head and head[1] == target:
        # e.g. "수술·진단·초음파용 의료 디스플레이 전문업체"
        match = re.search(_BUSINESS, quote[head.end():].split(",")[0][:75])
        if match:
            return _industry(match[1])
    return ""


def observations(item, trade, as_of):
    """Learn from original source material only. Never extend a hit's lifetime."""
    published = item.published_at
    if (not published or not published.tzinfo or not as_of - timedelta(hours=72) <= published <= as_of
            or not _is_public_article_url(item.url)):
        return
    common = dict(source_url=item.url, published_at=published.isoformat(), checked_at=as_of.isoformat())
    if item.origin == "dart":
        proof = item.metadata.get("dart_target_nationality")
        if not (trade and isinstance(proof, dict) and proof.get("target") == trade[2]
                and isinstance(proof.get("country"), str) and proof["country"] in ISO_ALPHA2 and not item.metadata.get("dart_is_correction")
                and not re.search("정정|철회|취소", item.title)):
            return
        amount = str(item.metadata.get("transaction_value", "")).replace(",", "")
        if re.fullmatch(r"[1-9][0-9]{0,20}", amount):
            yield dict(common, kind="filing", target=trade[2], actor=trade[1], role=trade[0],
                       country=proof["country"], amount=amount)
        return
    if "본사" not in item.raw_snippet:
        return
    for sentence in re.split(r"(?<=[.!?。])\s+|[|\n\r]", item.raw_snippet):
        if len(sentence) > 420 or len(heads := list(_HQ.finditer(sentence))) != 1:
            continue
        target = heads[0][1]
        if not _description(sentence, target) or _NON_ENTITY.search(target):
            continue
        for code, _ in _location_evidence(sentence, target):
            yield dict(common, kind="headquarters", target=target, country=code, quote=sentence.strip())


def _valid(row, as_of):
    if not isinstance(row, dict) or not all(isinstance(v, str) and 0 < len(v) <= 1024 for v in row.values()):
        return False
    try:
        published = datetime.fromisoformat(row["published_at"])
        checked = datetime.fromisoformat(row["checked_at"])
        target, code, url = row["target"], row["country"], row["source_url"]
        if not (as_of - MAX_AGE <= published <= checked <= as_of and code in ISO_ALPHA2
                and 2 <= len(target) <= 50 and not _NON_ENTITY.search(target) and _is_public_article_url(url)):
            return False
        if row["kind"] == "filing":
            return (bool(re.fullmatch(r"https://dart\.fss\.or\.kr/dsaf001/main\.do\?rcpNo=[0-9]{14}", url))
                    and row["role"] in {"buyer", "seller"} and bool(row["actor"])
                    and bool(re.fullmatch(r"[1-9][0-9]{0,20}", row["amount"])))
        return (row["kind"] == "headquarters" and bool(_description(row["quote"], target))
                and any(c == code for c, _ in _location_evidence(row["quote"], target)))
    except (KeyError, ValueError, TypeError):
        return False


def load_history(publication, as_of):
    rows = publication.get("history")
    if not isinstance(rows, list):
        return []
    return [r for r in rows[-MAX_RECORDS:] if _valid(r, as_of)]


def merge_history(previous, new, as_of):
    rows = {(r["source_url"], r["target"], r["country"]): r for r in previous}
    for row in new:
        if _valid(row, as_of):
            rows.setdefault((row["source_url"], row["target"], row["country"]), row)
    return sorted(rows.values(), key=lambda r: r["published_at"])[-MAX_RECORDS:]


def _same_transaction(row, trade, item):
    if (row["role"], row["actor"]) != trade[:2] or item.origin == "dart":
        return False
    # Exact reported price plus the named acquiring/selling party. A
    # valuation, debt or an amount buried in background prose cannot qualify.
    values = list(iter_korean_won_amounts(item.title))
    if len(values) != 1 or values[0].eok * 100000000 != int(row["amount"]):
        return False
    value = values[0]
    if financing_or_valuation_role(item.title, value.start, value.end):
        return False
    action = r"(?:인수|매입|취득)" if trade[0] == "buyer" else r"(?:매각|양도)"
    return (bool(re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(trade[2])}['’]?(?:를|을)?\s+(?:지분\s+)?$",
                           item.title[:value.start]))
            and bool(re.match(rf"\s*(?:에|규모로)?\s*{action}", item.title[value.end:])))


def matches(previous, pairs, as_of):
    """Match by named filing terms or independent corroboration of an exact HQ."""
    pairs = list(pairs)
    if not pairs:
        return [], False
    target = pairs[0][0][2]
    candidates = [r for r in previous if isinstance(r, dict) and r.get("target") == target and _valid(r, as_of)]
    if not candidates:
        return [], False
    company = re.compile(_BUSINESS + rf"\s+{re.escape(target)}(?=$|[^가-힣A-Za-z0-9]|[은는이가을를의])")
    sectors = {_industry(m[1]) for _, item in pairs for text in (item.title, item.raw_snippet)
               for m in company.finditer(text)
               if not re.search(r"아니|아닌|아님|사실무근|자회사|해외법인|사업부", text[m.end():m.end() + 24])}
    found = []
    for row in candidates:
        if row["kind"] == "filing":
            if any(_same_transaction(row, trade, item) for trade, item in pairs):
                found.append(row)
        elif _description(row["quote"], target) in sectors:
            found.append(row)
    # A name + sector from just one news source is not a reliable identifier.
    domains = {publisher_domain(r["source_url"]) for r in found if r["kind"] == "headquarters"}
    if len(domains - {""}) < 2:
        found = [r for r in found if r["kind"] == "filing"]
    return found, not found


def evidence(row):
    return dict(country=row["country"], target=row["target"], source_url=row["source_url"],
                basis="prior_" + row["kind"], checked_at=row["checked_at"], published_at=row["published_at"])
