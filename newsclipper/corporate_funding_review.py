"""Bind a current financing review to its issuer and earlier merger context."""
from collections import defaultdict
from datetime import timedelta

from newsclipper import regex as re
from newsclipper.models import NewsItem


_ISSUER = r"(?P<issuer>[A-Za-z가-힣0-9&.-]{2,45})"
_JOINT = re.compile(r"^" + _ISSUER + r"\s*[,，]\s*투자\s*유치\s*[·ㆍ]\s*(?:재)?합병설\s+동시\s*부상")
_RAISE = re.compile(r"^(?:\[[^\]]+\]\s*)*" + _ISSUER + r"\s*[,，].{0,18}신규\s*투자\s*유치\s*(?:시동|추진|검토)")


def financing_review_issuer(item: NewsItem) -> str:
    """The issuer is exploring funding. The parent merger is a separate, older report."""
    match = _JOINT.match(item.title)
    if (not match or "검토" not in item.title or "모회사와의 재합병설" not in item.raw_snippet
            or not re.search(r"지난달\s*\d+일\s+합병\s*추진\s*보도.{0,60}검토", item.raw_snippet)
            or re.search(r"합병\s*(?:계약\s*체결|결의|승인|완료)|투자\s*유치\s*(?:성공|완료)", item.title)):
        return ""
    return match["issuer"]


def _structure_clause(issuer: str, text: str) -> str:
    clause = re.search(re.escape(issuer) + r"(?:는|은|가|이)\s+최근\s+신주\s*발행과\s+"
                       r"(?:기존\s*주주의\s*)?구주\s*매각을?\s*병행[^.!?…|]*", text)
    if clause and not re.search(r"부인|않|무관|철회|종결|완료|당시|지난해", clause[0]):
        return clause[0].strip()
    return ""


def clear_equity_review(item: NewsItem) -> None:
    previous = item.metadata.pop("corporate_equity_review", None)
    if isinstance(previous, dict) and isinstance(issuer := previous.get("issuer"), str):
        if item.metadata.get("transaction_party_roles") == {"target": [issuer]}:
            item.metadata.pop("transaction_party_roles", None)
        if item.metadata.get("transaction_parties") == [issuer]:
            item.metadata.pop("transaction_parties", None)


def equity_review_matches_article(item: NewsItem) -> bool:
    review = item.metadata.get("corporate_equity_review")
    if item.origin == "dart" or not isinstance(review, dict):
        return False
    fields = ("issuer", "source_url", "source_title", "structure_evidence")
    if any(not isinstance(review.get(field), str) or not review[field].strip() for field in fields):
        return False
    issuer = financing_review_issuer(item)
    source = _RAISE.match(review["source_title"])
    return bool(issuer and review["issuer"] == issuer and source and source["issuer"] == issuer
                and _structure_clause(issuer, review["structure_evidence"]))


def bind_corporate_equity_reviews(items: list[NewsItem]) -> None:
    """Require contemporary, same-issuer evidence for a proposed equity financing."""
    reviews = []
    for row in items:
        if "corporate_equity_review" in row.metadata:
            clear_equity_review(row)
        if row.origin != "dart" and "합병설" in row.title and (issuer := financing_review_issuer(row)):
            reviews.append((row, issuer))
    if not reviews:
        return
    structures = defaultdict(list)
    for row in items:
        if row.origin == "dart" or "신주" not in row.raw_snippet or not (match := _RAISE.match(row.title)):
            continue
        issuer = match["issuer"]
        # Only a current clause with this issuer as actor can supply structure.
        if clause := _structure_clause(issuer, row.raw_snippet):
            structures[issuer].append((row, clause))
    for row, issuer in reviews:
        for source, clause in structures.get(issuer, []):
            if (row.published_at and source.published_at and row.published_at.tzinfo and source.published_at.tzinfo
                    and timedelta(0) <= row.published_at - source.published_at <= timedelta(hours=24)):
                row.metadata["corporate_equity_review"] = {
                    "issuer": issuer, "structure_evidence": clause, "source_url": source.url,
                    "source_title": source.title,
                }
                break
