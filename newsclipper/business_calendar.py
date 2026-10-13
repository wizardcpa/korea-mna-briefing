"""Korean public/substitute holidays, with reviewed special-day overrides."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

KST = timezone(timedelta(hours=9))
OVERRIDES = Path(__file__).resolve().parents[1] / "config/holiday-overrides.json"


@lru_cache(maxsize=8)
def _calendar(year: int):
    import holidays
    return holidays.country_holidays("KR", years=year, observed=True, language="ko")


def non_business_day_reason(day: date, *, override_path: Path = OVERRIDES) -> str:
    # Malformed or missing policy fails explicitly before any send; never
    # silently treat an unknown holiday configuration as a business day.
    policy = json.loads(override_path.read_text(encoding="utf-8"))
    additional = policy["additional_holidays"]
    working = policy["working_days"]
    if not isinstance(additional, dict) or not isinstance(working, list):
        raise ValueError("Invalid holiday override configuration")
    for value in [*additional, *working]:
        date.fromisoformat(value)
    key = day.isoformat()
    if key in additional:
        return str(additional[key]) or "지정 휴일"
    if key in working:
        return ""
    if day.weekday() >= 5:
        return "주말"
    return str(_calendar(day.year).get(day, ""))


def lookback_hours(now: datetime) -> int:
    today = now.astimezone(KST).date()
    previous = today - timedelta(days=1)
    while non_business_day_reason(previous):
        previous -= timedelta(days=1)
        if (today - previous).days > 31:
            raise ValueError("No business day found within the previous 31 days")
    return (today - previous).days * 24
