"""Bind reports to the parties and terms of one filed merger decision."""
import re
from decimal import Decimal
from os.path import commonprefix

_OTHER_STEP = re.compile(
    r"무산|철회|반대|변경|수정|정정|연기|부결|승인|가결|심사|신고서|취소|가정|미확정|합병설|"
    r"과거|지난해|작년|검토|주주총회|주총|공개매수|매각|지분\s*(?:처분|취득)|[?？]|"
    r"합병\s*(?:완료|종결|등기|종료)|합병\s*후\s*\d+년"
)
_DATE = re.compile(r"합병\s*기일[은을이인:]?\s*(?:내년\s*)?(?:(\d{4})[년./-]\s*)?"
                   r"(\d{1,2})[월./-]\s*(\d{1,2})(?!\d)")
_RATIO = re.compile(r"합병\s*비율[은을이인:]?\s*(\d+(?:\.\d+)?)\s*[:대]\s*(\d+(?:\.\d+)?)")


def _conflicting_terms(text: str, scope: str) -> bool:
    date, _, ratio = scope.partition(":")
    for year, month, day in _DATE.findall(text):
        if date and f"{year or date[:4]}-{int(month):02}-{int(day):02}" != date:
            return True
    for left, right in _RATIO.findall(text):
        if ratio and (Decimal(left), Decimal(right)) != tuple(map(Decimal, ratio.split("/"))):
            return True
    return False


def matches_merger_decision(title: str, actor: str, target: str, *, lead: str = "", scope: str = "") -> bool:
    """A shortened target needs the full survivor in the same absorption clause.

    For a governance report, require both full names and a merger reference in
    the source itself. Never rely on a group name or a bag of packet keywords.
    """
    title, actor, target, lead = (s.casefold() for s in (title, actor, target, lead))
    if not actor or not target or actor == target or _OTHER_STEP.search(title):
        return False
    if actor not in title + " " + lead or _conflicting_terms(title + " " + lead, scope):
        return False
    actor_re, target_re = re.escape(actor), re.escape(target)
    prefix = commonprefix([actor, target])
    short = target[len(prefix):]
    if len(prefix) >= 2 and len(short) >= 3 and short not in {"홀딩스", "주식회사", "투자회사", "자회사"}:
        target_re = f"(?:{target_re}|{re.escape(short)})"
    if re.search(rf"(?<!\w){actor_re}(?:\s*[,，]\s*|\s+)(?:(?:완전)?자회사\s+)?"
                 rf"{target_re}(?:을|를|와|과)?\s*(?:흡수\s*)?합병", title):
        return True
    if not lead or not re.search(r"합병|흡수|지배구조\s*(?:개편|재편)|품는다", title):
        return False
    # Commentary or historical context cannot override a different subject or
    # an explicitly reversed direction in the headline.
    if re.search(r"(?:^|[…⋯])\s*\w+\s*[,，]\s*(?:(?:완전)?자회사\s+)?\w+\s*흡수합병", title):
        if not (len(prefix) >= 2 and title.startswith(prefix) and "그룹" in title
                and re.search(rf"[,，]\s*{target_re}\s*흡수합병", title)):
            return False
    if re.search(rf"^{actor_re}(?:가|이|는|은)\s+(?:자회사\s+)?{re.escape(target)}(?:을|를)\s*흡수합병", lead):
        return True
    if (not re.search(rf"(?<!\w){actor_re}(?:[이가은는의]|\b)", lead)
            or not re.search(rf"(?<!\w){re.escape(target)}(?:[이가은는의을를]|\b)", lead)):
        return False
    # A group's headline may substitute its group name for the direct parent.
    if len(prefix) >= 2 and title.startswith(prefix) and "그룹" in title:
        if (re.search(rf"{target_re}\s*흡수합병", title)
                or ("중간지주" in title and re.search(rf"{re.escape(target)}[을를]\s*흡수합병", lead))):
            return True
    return bool((actor in title or (len(prefix) >= 2 and prefix in title and "그룹" in title))
                and ("품는다" in title or re.search(r"지배구조\s*(?:개편|재편)", title))
                and re.search(r"합병\s*(?:비율|기일|이\s*완료되면)|피합병회사", lead))
