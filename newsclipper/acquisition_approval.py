"""Distinguish an approved acquisition from its later share transfer."""
from dataclasses import dataclass
from datetime import date, timedelta
import re

from newsclipper.business_calendar import KST
from newsclipper.models import ClassifiedItem


@dataclass(frozen=True)
class PendingAcquisition:
    buyer: str
    target: str
    closing: date

    @property
    def title(self) -> str:
        return f"{self.buyer}, {self.target} 인수 승인…{self.closing.isoformat()} 주식 취득 예정"


def pending_acquisition(items: list[ClassifiedItem]) -> PendingAcquisition | None:
    """A dated DART correction supersedes premature closing language for this pair only."""
    if len(items) < 2:
        return None
    filings = [row.item for row in items if row.item.origin == "dart"]
    if len(filings) != 1:
        return None
    filing = filings[0]
    meta = filing.metadata
    if (meta.get("transaction_type") != "acquisition" or meta.get("dart_detail_status") != "ok"
            or not meta.get("dart_is_correction") or not filing.published_at
            or not re.fullmatch(r"(?:금융당국|금융위원회|금융위|공정위|공정거래위원회)(?:의)?(?:기업결합|인수)?"
                                r"승인에따른(?:주식)?취득예정일(?:자)?확정[.]?",
                                re.sub(r"\s+", "", str(meta.get("dart_correction_reason", ""))))):
        return None
    buyer, _, report = filing.title.partition(" - ")
    fields = meta.get("transaction_material_fields")
    roles = meta.get("transaction_party_roles")
    if (not isinstance(fields, dict) or not isinstance(roles, dict)
            or "타법인주식및출자증권취득결정" not in report or not buyer):
        return None
    target = fields.get("target")
    if not isinstance(target, str) or not target or roles.get("target") != [target] or buyer == target:
        return None
    try:
        closing = date.fromisoformat(str(fields.get("closing_date", "")))
    except ValueError:
        return None
    changes = meta.get("dart_correction_changes")
    if not isinstance(changes, list):
        return None
    dates = {str(row.get("after")) for row in changes
             if isinstance(row, dict) and re.sub(r"\s+", "", str(row.get("item"))) == "취득예정일자"}
    if dates != {closing.isoformat()}:
        return None
    # Use source publication dates for replay. Never downgrade a later closing,
    # an additional tranche or a different acquisition by the same buyer.
    filed = filing.published_at.astimezone(KST).date()
    names = [re.compile(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:이|가|의|은|는|을|를)?(?![가-힣A-Za-z0-9])")
             for name in (buyer, target)]
    for row in items:
        item = row.item
        if not item.published_at or not item.published_at.tzinfo:
            return None
        day = item.published_at.astimezone(KST).date()
        if day >= closing or abs(day - filed) > timedelta(days=3):
            return None
        if item is not filing and (
                not all(pattern.search(item.title) for pattern in names)
                or not re.search(r"인수|취득", item.title)
                or re.search(r"무산|철회|해지|잔여|(?:추가|[0-9]차)\s*(?:지분\s*)?(?:취득|인수|납입)", item.title)):
            return None
    return PendingAcquisition(buyer, target, closing)
