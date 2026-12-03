"""Identify a corrected share exchange by its filing and its effective date."""

import json
import re
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from newsclipper.models import NewsItem


@lru_cache(maxsize=1)
def _verified_filings() -> dict:
    path = Path(__file__).resolve().parents[1] / "config" / "verified-exchange-filings.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _set_exchange_parties(filing: NewsItem, issuer: str, former: str, target: str) -> None:
    meta = filing.metadata
    meta["dart_exchange_former_parent"] = former
    meta["transaction_party_roles"] = {"buyer": [issuer], "target": [target]}
    meta["transaction_parties"] = [issuer, target]
    meta["companies"] = [issuer, target]
    meta.setdefault("transaction_material_fields", {}).update(target=target, parties=[issuer, target])
    # The old digest included the old party list. Rebuild from current roles
    # and the original receipt when history asks for this filing's family.
    meta.pop("dart_event_family_keys", None)


def _restore_missing_rows(filing: NewsItem) -> None:
    # Older archives retained the ratio but dropped the counterparty and
    # vertically merged correction rows. Only restore independently checked
    # fields for that exact issuer and receipt. Never register a global alias.
    meta = filing.metadata
    source = _verified_filings().get(meta.get("receipt_no"))
    if not source or meta.get("corp_code") != source["corp_code"] or filing.url != source["source"]:
        return
    issuer = source["issuer"]
    old = source["parent_in_table_9"]
    target = source["counterparty_in_table_2"]
    fields = meta.get("transaction_material_fields", {})
    ratio = fields.get("exchange_ratio", "")
    original = source["original"].split("rcpNo=")[-1]
    roles = meta.get("transaction_party_roles") or {}
    if (filing.title.partition(" - ")[0] != issuer or old not in ratio or target not in ratio
            or roles.get("buyer") not in ([issuer], [old])
            or roles.get("target") not in ([target], [issuer])
            or meta.get("dart_original_receipt_no") not in (None, "", original)):
        return
    meta["dart_original_receipt_no"] = original
    _set_exchange_parties(filing, issuer, old, target)
    changes = list(meta.get("dart_correction_changes") or [])
    changes.extend(row for row in source["changes"] if row not in changes)
    meta["dart_correction_changes"] = changes


def _date(value: str) -> date | None:
    match = re.fullmatch(r"\s*(\d{4})[년./-]\s*(\d{1,2})[월./-]\s*(\d{1,2})[일.]?\s*", value)
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            pass
    return None


def _schedule(filing: NewsItem) -> dict:
    meta = filing.metadata
    roles = meta.get("transaction_party_roles") or {}
    buyers, targets = roles.get("buyer", []), roles.get("target", [])
    if (not isinstance(buyers, list) or not isinstance(targets, list)
            or len(buyers) != 1 or len(targets) != 1 or buyers == targets
            or not all(isinstance(name, str) and name.strip() for name in buyers + targets)):
        return {}
    dates = {"exchange": set(), "listing": set()}
    for row in meta.get("dart_correction_changes") or []:
        label = re.sub(r"[^가-힣]", "", row.get("item", ""))
        if re.search(r"교환(?:이전)?(?:예정)?일(?:자)?$", label):
            key = "exchange"
        elif label.endswith(("신주의상장예정일", "신주상장예정일")):
            key = "listing"
        else:
            continue
        before, after = _date(row.get("before", "")), _date(row.get("after", ""))
        if before and after and before != after:
            dates[key].add((before, after))
    if len(dates["exchange"]) != 1:
        return {}
    before, after = dates["exchange"].pop()
    issuer, target = buyers[0], targets[0]
    former = meta.get("dart_exchange_former_parent", "")
    display = f"{issuer}(옛 {former})" if former else issuer
    start = f"{before.month}월 {before.day}일"
    end = f"{after.day}일" if before.month == after.month else f"{after.month}월 {after.day}일"
    if before.year != after.year:
        start = f"{before.year}년 {start}"
        end = f"{after.year}년 {after.month}월 {after.day}일"
    listing = ""
    if len(dates["listing"]) == 1:
        _, revised = dates["listing"].pop()
        listing = f"신주 상장 예정일 {revised.year}년 {revised.month}월 {revised.day}일"
    family = meta.get("dart_original_receipt_no") or meta.get("receipt_no")
    if not re.fullmatch(r"\d{14}", str(family)):
        return {}
    return {
        "key": f"exchange:{family}", "parent": issuer, "former": former, "target": target,
        "date": after.isoformat(), "fact": "condition:exchange-date:" + after.isoformat(),
        "title": f"{display}, {target} 주식교환일 {start}→{end}로 변경", "listing": listing,
        "internal": meta.get("transaction_material_fields", {}).get("ownership_relationship") == "계열회사",
    }


def _matches(news: NewsItem, update: dict) -> bool:
    title = news.title
    action = re.search(r"주식\s*교환|완전\s*자회사\s*편입", title)
    if not action or re.search(r"철회|취소|무산|부인", title):
        return False

    def mentions(name: str) -> bool:
        return len(name) >= 2 and bool(re.search(
            rf"(?<!\w){re.escape(name)}(?:은|는|가|이|을|를|와|과|의)?(?!\w)", title
        ))

    # Single-character names such as 원 also denote currencies and prefixes.
    if not mentions(update["target"]) or not any(mentions(name) for name in (update["parent"], update["former"])):
        return False
    exchange_clause = re.split(r"상장|주총|주주총회", title[action.end():], maxsplit=1)[0]
    dates = re.findall(r"(?:(\d+)년\s*)?(?:(\d+)월\s*)?(\d+)일(?:로|까지)?\s*(?:변경|연기|늦춰|조정)",
                       exchange_clause)
    if len(dates) != 1:
        return False
    year, month, day = dates[0]
    after = date.fromisoformat(update["date"])
    return (int(day) == after.day and (not month or int(month) == after.month)
            and (not year or int(year) == after.year))


def _nearby(news: NewsItem, filing: NewsItem) -> bool:
    return bool(news.published_at and filing.published_at
                and abs(news.published_at.date() - filing.published_at.date()) <= timedelta(days=1))


def bind_share_exchange_updates(items: list[NewsItem]) -> None:
    filings = []
    for item in items:
        item.metadata.pop("_exchange_update", None)
        if item.origin != "dart" or "주식교환" not in item.title.replace(" ", ""):
            continue
        _restore_missing_rows(item)
        if update := _schedule(item):
            # When an issuer renamed between the decision and its correction,
            # use the current name only with an explicit same-deal alias.
            issuer = item.title.partition(" - ")[0].strip()
            old = update["parent"]
            if issuer and issuer not in (old, update["target"]) and not update["former"]:
                alias = re.compile(rf"(?<!\w){re.escape(issuer)}\s*\(\s*(?:옛|구)\s*{re.escape(old)}\s*\)")
                if any(news.origin != "dart" and alias.search(news.title)
                       and _nearby(news, item) and _matches(news, update)
                       for news in items):
                    _set_exchange_parties(item, issuer, old, update["target"])
                    update = _schedule(item)
            item.metadata["_exchange_update"] = update
            filings.append((item, update))
    if not filings:
        return
    for item in items:
        if item.origin == "dart" or not item.published_at:
            continue
        matches = [update for filing, update in filings if _nearby(item, filing) and _matches(item, update)]
        if len(matches) == 1:
            item.metadata["_exchange_update"] = matches[0]
