"""Corroborate a current agreement and a previously delivered report on the same acquisition."""
from datetime import datetime, timedelta
from functools import lru_cache
from urllib.parse import urlsplit
import re

from newsclipper.config import load_json
from newsclipper.amounts import iter_foreign_currency_amounts


@lru_cache(maxsize=1)
def _announcements():
    return load_json("config/verified-acquisition-announcements.json")


def _names(record, role):
    return [record[role], *record.get(role + "_aliases", [])]


def _announcement_action(title, record):
    """Require the buyer and the acquired object in the same directed headline."""
    buyer, target = ("|".join(map(re.escape, _names(record, role))) for role in ("buyer", "target"))
    descriptions = "|".join(map(re.escape, record.get("target_descriptions", [])))
    quote = r"""['‘’"“”]?"""
    price = r"(?:[\d,.]+(?:조|억|만)[\d,.억만]*\s*(?:원|달러)에\s*)?"
    lead = rf"^(?:\[[^]]+\]\s*)*(?:{buyer})\s*[,，]\s*(?:(?:{descriptions})\s+)?"
    subject = rf"{quote}(?:{target}){quote}(?:을|를)?\s+{price}인수"
    head, *tail = re.split(r"[…⋯]|\.{3}", title.strip(), maxsplit=1)
    if tail and re.search(r"인수|매각|합병|철회|보류|부인|무산|완료|종결|재협상|취소|미확정", tail[0]):
        return ""
    match = re.fullmatch(lead + subject + r"(?:\s*(키로|계약\s*체결|합의|협상|추진|논의|검토))?", head)
    if not match:
        return ""
    return "prior_process" if match[1] in {"협상", "추진", "논의", "검토"} else "agreement"


def current_announcement(item):
    if item.origin == "dart" or not item.published_at or not item.published_at.tzinfo or "인수" not in item.title:
        return None
    for record in _announcements():
        if not any(name in item.title for name in _names(record, "buyer")):
            continue
        if (record["milestone"] != "definitive_agreement" or _announcement_action(item.title, record) != "agreement"
                or not timedelta(0) <= item.published_at - datetime.fromisoformat(record["announced_at"]) <= timedelta(days=3)):
            continue
        usd_prices = {a.value for a in iter_foreign_currency_amounts(item.title) if a.currency == "usd"}
        if usd_prices and usd_prices != {record["price_usd"]}:
            continue
        # A current denial, amended contract or actual close is a distinct event.
        if re.search(r"(?:거래|인수|매각|계약)(?:이|가|을|를)?\s*(?:이미\s*)?(?:종결|완료|철회|해지|부인|무산|취소|재협상|변경)(?:했|됐다|되었다|한다|했다)|"
                     r"(?:계약을\s*체결|합의)하지\s*않|합의된\s*(?:바|사항)\s*없", item.raw_snippet):
            continue
        return record
    return None


def agreement_for_items(items):
    evidence = [current_announcement(row.item) for row in items]
    return evidence[0] if evidence and evidence[0] and all(row == evidence[0] for row in evidence) else None


def earlier_agreement_report(event_id, rows, receipts):
    """Only a verified primary receipt of the same deal can open the follow-up."""
    record = agreement_for_items(rows)
    if not record:
        return None
    parties = sorted((record["buyer"].casefold(), record["target"].casefold()))
    if event_id != "event:deal:" + "|".join(parties) + "|acquisition":
        return None
    ids = {event_id, *("event:ownership-transfer:" + name.casefold() for name in _names(record, "target"))}
    announced = datetime.fromisoformat(record["announced_at"])
    matched = [card for card in receipts if card.owner in ids and _announcement_action(card.title, record)]
    if not matched:
        return None
    latest = max(matched, key=lambda c: c.sent_at)
    if (latest.sent_at >= announced or _announcement_action(latest.title, record) != "prior_process"
            or latest.delivered.intersection({"status:contract", "status:completed", "status:failed"})
            or any(row.item.url == latest.url for row in rows)):
        return None
    return latest


class VerifiedAgreementFollowup(dict):
    """Constructed only during history evaluation after verifying the delivery receipt."""


def direct_contract_url(items):
    """Allow a new issuer/regulator release explicitly signing a named acquisition."""
    for row in items:
        item = row.item
        if (item.origin not in {"company_release", "regulator", "government"}
                or not item.published_at or not item.published_at.tzinfo
                or urlsplit(item.url).scheme != "https" or not urlsplit(item.url).hostname):
            continue
        if re.fullmatch(r"(?:\[[^]]+\]\s*)*[가-힣A-Za-z0-9&.-]{2,50}\s*[,，]\s*"
                        r"[가-힣A-Za-z0-9&.-]{2,50}(?:을|를)?\s+인수\s*계약(?:을)?\s*(?:체결|서명)(?:했다)?[.!]?", item.title):
            return item.url
    return None


def credited_followup(cluster):
    """Check the live publication decision and the identified current primary source."""
    receipt = cluster.representative.item.metadata.get("_prior_inquiry_report") or {}
    return isinstance(receipt, VerifiedAgreementFollowup) and bool(agreement_for_items(cluster.items) or direct_contract_url(cluster.items))
