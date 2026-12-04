"""Separate a corroborated sale timetable from work actually starting."""

import re
from datetime import datetime, timedelta, timezone

from newsclipper.models import ClassifiedItem


KST = timezone(timedelta(hours=9))
_MONTH = r"(?:이달|이번\s*달|내달|다음\s*달|(?:\d{4}년\s*)?(?:1[0-2]|[1-9])월)"
_PLAN = re.compile(
    rf"매각\s*주관사(?:인)?\s+(?P<advisor>[\w&]+?)(?:은|는|이|가)\s+"
    rf"(?P<month>{_MONTH})(?:\s*중)?(?P<subject>[^.!?…|]{{0,55}})"
    r"현장\s*실사(?:에|를)?\s*(?:진행|착수|실시|시작)할\s*예정"
    r"(?=이다|입니다|이라고\s*(?:밝|전)|[.…|,]|$)"
)
_PREFIX = "condition:diligence-month:"


def _month(value: str, reference: datetime) -> str:
    when = reference.astimezone(KST)
    if value in {"내달", "다음달"}:
        return f"{when.year + (when.month == 12):04}-{when.month % 12 + 1:02}"
    if value in {"이달", "이번달"}:
        return when.strftime("%Y-%m")
    explicit = re.fullmatch(r"(?:(\d{4})년)?(\d+)월", value)
    month = int(explicit[2])
    year = int(explicit[1]) if explicit[1] else when.year + (month < when.month)
    return f"{year:04}-{month:02}"


def visible_diligence_month(title: str, published: datetime) -> str:
    """An old card may already say '이달 중 매각 실사' without a stored fact."""
    if "실사" not in title:
        return ""
    match = re.search(
        rf"(?<!\d)({_MONTH})\s*(?:중\s*)?(?:매각\s*)?(?:현장\s*)?실사"
        r"(?=\s*예정|[.…⋯,]|$)", title,
    )
    return _PREFIX + _month(re.sub(r"\s+", "", match[1]), published) if match else ""


def diligence_schedule(items: list[ClassifiedItem]) -> dict:
    """Two outlets must identify the same target, adviser and planned month."""
    if len(items) < 2 or not any("실사" in row.item.title for row in items):
        return {}
    plans = {}
    for row in items:
        item = row.item
        if item.origin == "dart" or re.search(
            r"실사(?:에|를)?\s*(?:착수|돌입|시작|완료|종료)(?!할|\s*예정)|계약\s*체결|"
            r"매각\s*(?:철회|무산)|거래\s*종결|실사.{0,15}(?:취소|연기|보류)",
            item.title,
        ):
            return {}
        if not item.published_at:
            continue
        target = re.match(r"^([\w&]{2,})(?=\s|[,，])", item.title)
        if not target:
            continue
        for match in _PLAN.finditer(item.raw_snippet or ""):
            if not re.search(rf"(?<!\w){re.escape(target[1])}(?:의)?(?=\s|$)", match["subject"]):
                continue
            month = _month(re.sub(r"\s+", "", match["month"]), item.published_at)
            plans.setdefault((target[1], match["advisor"], month), []).append(row)
    if len(plans) != 1:
        return {}
    (target, advisor, month), sources = next(iter(plans.items()))
    if len({r.item.source.lower().removeprefix("www.") for r in sources if r.item.source}) < 2:
        return {}
    year, number = month.split("-")
    return {
        "fact": _PREFIX + month, "urls": {r.item.url for r in sources},
        "title": f"{target} 매각 주관사 {advisor}, {year}년 {int(number)}월 현장 실사 예정",
    }
