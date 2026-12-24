"""Identify a fresh affiliate tender after a previously delivered result."""

import re
from collections import defaultdict
from datetime import datetime

from newsclipper.business_calendar import KST
from newsclipper.models import ClassifiedItem, NewsItem

_FORMS = {"공개매수신고서", "공개매수설명서"}
_BINDING = "_renewed_tender_report"


class _VerifiedReport(str):
    """A replay must reconstruct the binding from source rows and the prior ledger."""


def bind_renewed_tenders(items: list[NewsItem], events: dict, as_of: datetime) -> None:
    """A document-wide treasury-share mention can also occur in an external offer.

    Require both original filings to identify the same target and an affiliate
    relationship. A new receipt pair proves filing only, never changed terms.
    """
    groups = defaultdict(list)
    for item in items:
        data = item.metadata
        data.pop(_BINDING, None)
        form = data.get("dart_report_family")
        if (item.origin != "dart" or not isinstance(form, str) or form not in _FORMS
                or not item.published_at or not item.published_at.tzinfo):
            continue
        day = item.published_at.astimezone(KST).date()
        code, receipt = str(data.get("corp_code", "")), str(data.get("receipt_no", ""))
        target, _, suffix = item.title.partition(" - ")
        if (suffix == form and target and re.fullmatch(r"[0-9]{8}", code)
                and re.fullmatch(r"[0-9]{14}", receipt) and receipt[:8] == day.strftime("%Y%m%d")
                and day <= as_of.astimezone(KST).date()
                and item.url == f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}"):
            groups[target, code, day].append(data)

    for (target, code, day), pair in groups.items():
        if len(pair) != 2 or {d["dart_report_family"] for d in pair} != _FORMS:
            continue
        if (not all(_affiliate_offer(d, target) for d in pair)
                or pair[0]["transaction_party_roles"] != pair[1]["transaction_party_roles"]):
            continue
        previous = events.get(f"event:ownership-transfer:{target.casefold()}", {})
        try:
            sent = datetime.fromisoformat(str(previous.get("last_sent"))).astimezone(KST).date()
        except ValueError:
            continue
        observed = set(previous.get("observed_family_keys", []))
        receipts = {f"dart:receipt:{code}:{d['receipt_no']}" for d in pair}
        if (sent >= day or len(receipts) != 2 or observed.intersection(receipts)
                or f"dart:family:{code}:공개매수결과보고서" not in observed
                or "filing:tender-result" not in previous.get("facts", [])):
            continue
        report = next(d for d in pair if d["dart_report_family"] == "공개매수신고서")
        for data in pair:
            data[_BINDING] = _VerifiedReport(report["receipt_no"])


def _affiliate_offer(data: dict, target: str) -> bool:
    roles = data.get("transaction_party_roles")
    terms = data.get("transaction_material_fields")
    return (data.get("dart_is_correction") is False and data.get("dart_detail_status") == "ok"
            and data.get("transaction_type") == "take-private"
            and isinstance(roles, dict) and roles.get("target") == [target]
            and isinstance(roles.get("buyer", []), list) and target not in roles.get("buyer", [])
            and isinstance(terms, dict) and terms.get("target") == target
            and re.sub(r"\s+", "", str(terms.get("ownership_relationship"))) == "대상회사의계열회사")


def renewed_tender(rows: list[ClassifiedItem]) -> bool:
    filings = [row.item.metadata for row in rows if row.item.origin == "dart"]
    return (len(filings) == 2 and all(isinstance(d.get(_BINDING), _VerifiedReport) for d in filings)
            and {d.get("dart_report_family") for d in filings} == _FORMS
            and len({d[_BINDING] for d in filings}) == 1)
