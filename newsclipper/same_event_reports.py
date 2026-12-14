"""Narrow cross-checks for differently labelled reports of one current event."""
from datetime import timedelta
import re

from newsclipper.company_extractor import largest_shareholder_change_parties
from newsclipper.taxonomy import (
    CONTROL_NON_CONTROL, CONTROL_UNKNOWN, EVENT_GOVERNANCE, EVENT_MINORITY_EQUITY,
    EVENT_MNA, effective_event_type,
)


_HOLDING = re.compile(r"지분(?:율)?\s*(\d+(?:\.\d+)?)\s*%(?!\s*(?:p|포인트))", re.I)
_HOLDER_STAKE = re.compile(
    r"^(?:\[[^\]]+\]\s*)*([가-힣A-Za-z0-9&]{2,25})(?:\s+회장)?\s*[,，]\s*"
    r"([가-힣A-Za-z0-9&]{2,25})\s+지분\s*\d+(?:\.\d+)?\s*%\s*확보(?=$|…|⋯|\.{2,})"
)


def corroborated_holder_result(rows) -> bool:
    """A holder's resulting percentage also reported as a change of rank.

    The holder and issuer are ordered. A different percentage, majority
    purchase, or the rival's own increase is not corroboration.
    """
    pairs = set()
    ratios = {EVENT_GOVERNANCE: set(), EVENT_MINORITY_EQUITY: set()}
    for row in rows:
        if row.item.origin == "dart" or row.control_effect not in {CONTROL_NON_CONTROL, CONTROL_UNKNOWN}:
            return False
        title = row.item.title
        category = effective_event_type(row)
        if category == EVENT_GOVERNANCE:
            pair = largest_shareholder_change_parties(title, row.item.raw_snippet)
            if not pair or not re.search(r"최대주주로(?:\s*복귀)?(?:$|…|⋯|\.{2,})", title):
                return False
        elif category == EVENT_MINORITY_EQUITY and (stake := _HOLDER_STAKE.match(title)):
            pair = stake.groups()
        else:
            return False
        pairs.add(pair)
        ratios[category].update(float(value) for value in _HOLDING.findall(title))
    held, reported = ratios[EVENT_GOVERNANCE], ratios[EVENT_MINORITY_EQUITY]
    return len(pairs) == len(held) == 1 and held == reported and 0 < next(iter(held)) < 50


_SCHEDULED_MERGER = re.compile(
    r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&]{2,28})(?:은|는|이|가)\s+오는\s+"
    r"(\d{1,2})일\s+(?:모회사\s+)?([가-힣A-Za-z0-9&]{2,28}?)(?:에|와의|과의)\s+"
    r"(?:흡수합병되며|합병을\s+마무리하고)"
)


def scheduled_merger_coverage(rows) -> bool:
    """A launch outlook and a merger report must agree on both names and date."""
    schedules, types = set(), set()
    for row in rows:
        item = row.item
        if not item.published_at or item.origin == "dart":
            return False
        category = effective_event_type(row)
        types.add(category)
        matches = set(_SCHEDULED_MERGER.findall(item.raw_snippet))
        if len(matches) != 1:
            return False
        first, day, second = matches.pop()
        if first == second:
            return False
        # "오는 17일" is an upcoming day of month, not a previous approval.
        dates = (item.published_at.date() + timedelta(days=i) for i in range(1, 8))
        date = next((d for d in dates if d.day == int(day)), None)
        if not date:
            return False
        if category == EVENT_MNA:
            if not all(word in item.title for word in (first, second, f"{day}일", "합병")):
                return False
        elif category == EVENT_GOVERNANCE:
            if not (first in item.title and "출범" in item.title and "지배구조" in item.title):
                return False
            if re.search(r"변경|교체|선임|개편|재편|최대주주|인수|매각|지분", item.title):
                return False
        else:
            return False
        schedules.add((frozenset((first, second)), date))
    return types == {EVENT_MNA, EVENT_GOVERNANCE} and len(schedules) == 1
