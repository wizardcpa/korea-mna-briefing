"""Identify a reported exploratory approach and analysis that revisits it."""
from functools import lru_cache
import re

from newsclipper.config import load_json
from newsclipper.transaction_evidence import is_bidder_withdrawal

_NAME = r"[A-Za-z가-힣][A-Za-z가-힣0-9&.-]{1,35}"
_PRICE = r"(?:[\d,.]+\s*(?:조|억|만)\s*(?:달러|弗|원|엔|유로)(?:에|의|짜리)?\s*)?"
_QUOTE = r"""['"‘’“”]?"""
_PREFIX = re.compile(r"""^(?:(?:\[[^\]]+\]|<[^>]+>)\s*|['"‘“]\s*)+""")
_LEAD = re.compile(
    rf"^(?P<actor>{_NAME})(?:\s+{_NAME}\s+(?:회장|대표)|\s+회장)?"
    rf"(?:\s*[,，]\s*|(?:은|는)?\s+(?:왜\s+)?)"
    rf"(?:(?:한때|과거|지난해|당시|최근)\s+)?{_PRICE}{_QUOTE}(?P<target>{_NAME})\s+"
    rf"{_QUOTE}{_PRICE}{_QUOTE}\s*(?:경영권\s+)?인수{_QUOTE}"
)
_QUOTED_INTENT = re.compile(
    rf"^(?P<target>{_NAME})\s+통째로\s+(?:삼키려\s*했다|사겠다){_QUOTE}\s*(?:…|\.{{2,}})\s*"
    rf"(?P<actor>{_NAME}?)(?:가\s+검토한|[,，]\s*[^…]*인수\s*자금\s*알아봤다)"
)
_REVERSE_BID = re.compile(rf"^(?P<target>{_NAME})\s+{_PRICE}인수{_QUOTE}\s+(?P<actor>{_NAME}?)의\s+(?:빅베팅|베팅)")
_CURRENT_ACTION = re.compile(
    r"(?:인수|협상|실사|공개매수)(?:을|를|에)?\s*(?:재개|재추진|착수|돌입|완료)|"
    r"(?:인수|매매|양수도)\s*(?:본)?계약(?:을)?\s*체결|(?:제안서|의향서)(?:를)?\s*제출|"
    r"(?:정식|공식)\s*(?:인수\s*)?제안|(?:제안가|입찰가)\s*인상|"
    r"공개매수\s*(?:개시|공고)|(?:우협|우선협상대상자)\s*선정"
)
_INACTIVE = re.compile(
    r"(?:현재|더\s*이상|더는|지금)[^.!?…]{0,22}?(?:검토|고려|추진)(?:\s*중단|\s*대상\s*아냐|\s*안\s*해|하지\s*않|하고\s*있지\s*않)|"
    r"인수\s*검토(?:했(?:다|다가))?\s*(?:현재는\s*)?중단"
)
_ANALYSIS_ANGLES = (
    ("control-defense", "경영권 방어 여건",
     re.compile(r"경영권\s*방어(?:력|\s*능력)?\s*(?:시험대|쟁점|과제|가능성|허점|시사점|취약|여건\s*분석)")),
    ("acquisition-financing", "자금조달 여건",
     re.compile(r"(?:자금\s*조달|인수\s*금융)\s*(?:여건|부담|구조|가능성)\s*(?:분석|진단|전망|해설)")),
    ("regulatory-feasibility", "규제 심사 쟁점",
     re.compile(r"(?:기업\s*결합|규제|당국)\s*심사\s*(?:쟁점|변수|가능성)\s*(?:분석|진단|전망|해설)")),
)


@lru_cache(maxsize=1)
def _target_aliases() -> dict[str, str]:
    # Use the same vetted target aliases as the public market profile. A
    # shorter corporate name by itself is not evidence of the same company.
    from newsclipper.geography_evidence import _load_registry
    from newsclipper.target_market import PROFILES

    names = {}
    for record in _load_registry(PROFILES):
        if record.get("relationship") == "exact_legal_entity":
            for alias in [record["name"], *record.get("aliases", [])]:
                names.setdefault(alias.casefold(), set()).add(record["name"])
    return {alias: next(iter(values)) for alias, values in names.items() if len(values) == 1}


_BANK_PLAN = re.compile(
    rf"^[日美英中]?({_NAME})[,，]\s*([가-힣]{{2,7}})\s+"
    rf"(?:({_NAME}(?:은행|뱅크))\s+(?:지분\s*)?과반\s+인수\s+검토|대형은행\s+인수\s+방침)"
    r"""(?:…약\s*[\d,.]+\s*조\s*원\s*이상\s*투입)?[”"']?$"""
)


@lru_cache(maxsize=512)
def bank_control_plan(title: str, snippet: str) -> dict[str, str]:
    """Link a named majority bid and a bank named only in a subsidiary plan."""
    if ("인수" not in title or not ("은행" in title or "뱅크" in title)
            or not (match := _BANK_PLAN.fullmatch(_PREFIX.sub("", title)))):
        return {}
    actor, place, target = match.groups()
    if not target:
        targets = set(re.findall(
            rf"(?<!\w){re.escape(actor)}[은는]\s+({_NAME}(?:은행|뱅크))[을를]\s+"
            r"자회사로\s+편입할\s+방침이다", snippet))
        if len(targets) != 1:
            return {}
        target = targets.pop()
    # Do not drop the group suffix or translate a bank name globally.
    pairs = {(row["party"], row["name"]) for row in load_json("config/verified-transaction-aliases.json")["aliases"]
             if row.get("bank_market") == place and actor in (row["party"], *row.get("party_aliases", []))
             and target in (row["name"], *row["aliases"])}
    if len(pairs) != 1:
        return {}
    buyer, name = pairs.pop()
    return {"actor": buyer, "target": name, "role": "disclosure", "place": place,
            "scope": "majority" if match[3] else "subsidiary"}


@lru_cache(maxsize=8192)
def acquisition_inquiry_evidence(title: str, snippet: str = "") -> dict[str, str]:
    """Require named parties, a preliminary inquiry and a report about that inquiry.

    The actor is the person or company that sounded out a purchase. No offer
    to the seller, agreed consideration or committed acquisition vehicle follows.
    """
    if "인수" not in title or re.search(r"인수\s*(?:타진|검토)(?:할까|하나|할지|한다면)", title):
        return {}
    if plan := bank_control_plan(title, snippet):
        return plan
    head = _PREFIX.sub("", title).strip()
    # Korean headlines sometimes identify the inquirer as "company person,"
    # instead of "person company chairman,". Require a matching title in the
    # article before dropping the company prefix.
    person = re.match(rf"^{_NAME}\s+([가-힣]{{2,4}})\s*,", head)
    if person and re.search(rf"(?:{re.escape(person[1])}|{re.escape(person[1][0])})\s*(?:회장|대표)", snippet):
        head = head[person.start(1):]
    match = _LEAD.match(head)
    quoted_intent = _QUOTED_INTENT.match(head)
    if quoted_intent:
        match = quoted_intent
    bid_question = bool(re.search(r"왜\s*멈췄나[?？]?\s*$", head))
    if not match and bid_question:
        match = _REVERSE_BID.match(head)
    if not match:
        return {}
    # A bidder announcing the end of its review is a current exit. Preserve
    # that event unless the source specifically places the inquiry in the
    # past or says it never reached an offer or negotiations.
    if is_bidder_withdrawal(head) and not (
        re.search(r"(?:한때|과거|지난해|당시).{0,35}인수", head)
        or re.search(r"(?:실제|정식|공식)\s*(?:협상|제안)(?:으로|까지|에)\s*"
                     r"(?:이어지지|이르지|들어가지)\s*(?:못|않)", snippet)
    ):
        return {}
    actor, target = match["actor"], match["target"]
    if actor.endswith(("는", "은")) and " 왜 " in head:
        actor = actor[:-1]
    if target.endswith(("을", "를")):
        target = target[:-1]
    if (actor in {"한때", "과거", "지난해", "당시", "최근", "단독", "보도", "업계"}
            or target in {"기업", "회사", "기업들", "국내", "해외", "지분", "경영권", "매물", "스타트업"}):
        return {}
    following = head[match.end():]
    inquiry = re.match(r"\s*(?:한때\s*)?(?:타진|검토|구상|설|저울질)", following)
    clauses = re.split(r"[.!?…|\n]", snippet)
    inactive = _INACTIVE.search(head) or any(
        (target in clause or actor in clause) and _INACTIVE.search(clause) for clause in clauses
    )
    # A present-tense "인수 타진" is the ordinary opening step of a live deal
    # and must keep that deal's identity. Only an approach that the report
    # places in the past, says was dropped, or that the target disclaims is
    # treated as a disclosure about an earlier inquiry.
    if not bid_question and not quoted_intent and not (inquiry and (
        inactive or re.search(r"한때|당시|과거|지난해|타진했|검토했|"
                              r"자금\s*조달.{0,8}타진|검토\s*중단|"
                              r"(?:검토|인수설)[^.!?]{0,24}아는\s*바\s*없", head)
        or re.search(r"금융기관.{0,32}자금\s*조달.{0,14}(?:타진|문의)|검토한\s*것으로\s*알려", snippet)
    )):
        return {}
    # A headline or reported current step in the body can be a genuine
    # development even when it opens with the earlier exploratory approach.
    if any(not re.match(r"\s*(?:없이|여부|했는지|은?\s*미확인|한\s*바\s*없)", head[step.end():])
           for step in _CURRENT_ACTION.finditer(head)):
        return {}
    for clause in clauses:
        if ((target in clause or actor in clause or "양사" in clause)
                and not re.search(r"지난해|수년\s*전|당시에는", clause)
                and _CURRENT_ACTION.search(clause)
                and not re.search(r"않|없|부인|여부|가정|가능성|했는지", clause)):
            return {}
    if bid_question:
        # The question assumes an approach in its framing. On its own it
        # establishes neither an acquisition nor the end of a signed deal.
        if re.search(r"(?:처음|최초|새로)\s*(?:공개|확인|밝)|"
                     r"(?:오늘|이날|이번에).{0,40}(?:철회|중단|해지|취소)(?:했|를?\s*발표)", snippet):
            return {}
        return {"actor": actor, "target": _target_aliases().get(target.casefold(), target), "role": "recap"}
    result = {"actor": actor, "target": _target_aliases().get(target.casefold(), target), "role": "disclosure"}
    # Explicitly disclosing a new approach is itself news, even when the
    # same headline also offers analysis. A bank inquiry is a reported act.
    first_report = re.search(r"(?:처음|최초|새로)\s*(?:공개|확인|밝혀)|처음\s*드러", head)
    financing_contact = re.search(r"(?:금융기관|은행|월가).{0,18}자금\s*조달.{0,10}(?:타진|문의)", head)
    if not first_report and not financing_contact:
        for angle, subject, pattern in _ANALYSIS_ANGLES:
            focus = pattern.search(following)
            if not focus:
                continue
            # A trailing analysis about another named deal must not be
            # attributed to this inquiry merely because they share a title.
            prefix = re.split(r"[…⋯|,，]|\.{2,}", following[:focus.start()])[-1].strip()
            aligned = prefix in {"", "해당 거래", "해당 거래의", "양사", "양사의",
                                 actor, actor + "의", target, target + "의"}
            if aligned or (angle == "control-defense" and re.fullmatch(_NAME + r"그룹(?:의)?", prefix)):
                result.update(role="analysis", angle=angle, subject=subject)
                break
    if inactive:
        result["inactive"] = "true"
    return result
