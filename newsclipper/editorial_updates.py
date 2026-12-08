"""Source-local observations used when deciding what a briefing can claim."""
from __future__ import annotations

import re
from datetime import date, timedelta

from .models import NewsItem


def is_owner_date_field(label: str) -> bool:
    label = re.sub(r"[\s:·\-]", "", label)
    return bool(re.fullmatch(r"(?:변경예정)?최대주주변경예정일자?", label))


def corrected_owner_date(metadata: dict) -> tuple[str, str] | None:
    """Pair the visible correction with its history fact only for one explicit date change."""
    dates = set()
    for row in metadata.get("dart_correction_changes") or []:
        if not isinstance(row, dict) or not is_owner_date_field(str(row.get("item", ""))):
            continue
        values = []
        for key in ("before", "after"):
            match = re.fullmatch(
                r"\s*(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*[일.]?\s*",
                str(row.get(key, "")),
            )
            if not match:
                return None
            try:
                values.append(date(*map(int, match.groups())).isoformat())
            except ValueError:
                return None
        if values[0] != values[1]:
            dates.add(tuple(values))
    if len(dates) != 1:
        return None
    before, after = dates.pop()
    return (
        f"최대주주 변경 예정일 {before}→{after}".replace("-", "."),
        f"condition:owner-change-date:{before}>{after}",
    )


BEAR_HUG_TOPIC = "bear-hug-rule"
_BEAR_HUG_NAME = re.compile(r"(?:한국형\s*)?베어\s*허그(?:\s*법)?|곰의\s*포옹")
_BILL_NUMBER = re.compile(r"의안\s*번호\s*[:：]?\s*(?:제\s*)?(\d{6,8})(?!\d)")


def _bear_hug_clauses(text: str) -> list[str]:
    """Keep a milestone attached to the named bill, including question marks."""
    clauses = []
    for clause in re.split(r"[.!。！;；…⋯|\n]+|(?<=[?？])|(?<=지만)|(?<=했고)|(?<=됐고)", text):
        if not _BEAR_HUG_NAME.search(clause):
            continue
        # Do not borrow passage of another bill from a multi-law sentence.
        other = _BEAR_HUG_NAME.sub("", clause)
        if re.search(r"(?:상법|[가-힣]{2,}법)(?:안|이|은|을|과|도|\s|[,，]|$)", other):
            continue
        clauses.append(clause)
    return clauses


def bear_hug_evidence(title: str, snippet: str = "") -> tuple[str, list[str]]:
    if not _BEAR_HUG_NAME.search(title):
        return "", []
    if not re.search(r"한국형\s*베어\s*허그|베어\s*허그\s*법|제도|도입|입법|규정|실효성|개정|법안|이사회의\s*역할", title):
        return "", []
    # Numbered proposals can advance independently. A change of calendar
    # week alone supplies no evidence of a different bill.
    headlines = _bear_hug_clauses(title)
    leads = _bear_hug_clauses(snippet)
    numbers = set(_BILL_NUMBER.findall(" ".join(headlines))) or set(_BILL_NUMBER.findall(" ".join(leads)))
    if len(numbers) > 1:
        return BEAR_HUG_TOPIC, []
    if not numbers:
        return BEAR_HUG_TOPIC, headlines + leads
    # A separately numbered bill in background coverage cannot supply the
    # current bill's status, even if both are called the bear-hug bill.
    clauses = [clause for clause in headlines + leads if set(_BILL_NUMBER.findall(clause)) <= numbers]
    return BEAR_HUG_TOPIC + ":" + numbers.pop(), clauses


def supervision_topic(title: str, snippet: str = "") -> str:
    """A dated supervisory announcement is independent of the deals it cites."""
    if re.search(r"금감원|금융감독원", title) and re.search(
        r"공개매수(?:\s*(?:신고서|공시))?\s*심사.{0,12}(?:내실화|강화|개선)", title
    ):
        return "fss:tender-disclosure-review"
    kftc = re.search(r"공정위|공정거래위원회", title) or re.search(r"공정위|공정거래위원회", snippet[:160])
    if kftc and re.search(
        r"(?:기업\s*결합|인수|영업\s*양수|애크\s*하이어|인력\s*(?:확보|영입))[^…⋯]{0,20}(?:신고|심사)\s*(?:대상|해야|받는다|기준|요령)"
        r"|기업\s*결합\s*(?:신고|심사)\s*(?:요령|기준|고시)|(?:고시|신고\s*요령|심사\s*기준)\s*(?:개정|시행|손질)", title,
    ) and not re.search(r"승인|불허|조건부|과징금|제재", title):
        # 12/01: fifteen reports of the KFTC's revised merger-notification
        # rules were split into fifteen M&A cards and held for geography.
        return "kftc:merger-notification-rules"
    topic, _ = bear_hug_evidence(title, snippet)
    if topic:
        return topic
    cap = re.search(
        r"(?:대주주\s*)?(?:지분|소유)\s*(?:\d+(?:\.\d+)?\s*%\s*)?(?:제한|상한|규제|한도)", title)
    if cap and re.search(r"추진|도입|법안|개정|제동|반대|반발|입법|시행|확정|의결|발의", title) and not re.search(
        r"(?:인수|매각|합병)\s*(?:계약|완료|결정|추진)", title.split("…")[0]):
        # 12/02 "가상자산거래소 지분 20% 제한 추진…매각 부담 커지고 M&A 위축
        # 우려" was keyed as the sale of a company named 가상자산거래소. Key
        # the sector the cap applies to, not the word before it.
        sector = re.search(r"(?:가상자산|가상화폐|암호화폐|코인|디지털자산)?\s*거래소|인터넷\s*은행|저축은행|은행|증권사|보험사|카드사|"
                           r"플랫폼|방송사|통신사", title[:cap.end()])
        if sector:
            industry = re.sub(r"^(?:가상자산|가상화폐|암호화폐|코인|디지털자산)(?=거래소)", "", re.sub(r"\s+", "", sector[0]))
        elif re.search(r"업비트|빗썸|코인|가상자산|가상화폐|암호화폐|디지털자산", title):
            industry = "거래소"
        else:
            return ""
        return "ownership-cap:" + industry
    if not re.search(r"개인정보위|개인정보보호위원회", title):
        return ""
    if not re.search(r"점검|보호.{0,12}권고|보호\s*조치|기업결합.{0,12}정보\s*유출\s*우려", title):
        return ""
    if re.search(r"기업\s*결합|인수[·\s]*합병|합병\s*(?:때|시|과정)", title + " " + snippet):
        return "pipc:merger-data-protection"
    return ""


def quoted_sale_subject(title: str, snippet: str) -> str:
    match = re.search(r"[‘'“\"]([가-힣A-Za-z0-9&]{2,25})[’'”\"](?:의)?\s*(?:경영권\s*)?매각\s*(?:검토|추진)", title)
    if not match or match[1] not in snippet:
        return ""
    if not re.search(r"(?:매각\s*주관사.{0,25}선정|매각\s*대상.{0,55}지분\s*100\s*%)", snippet):
        return ""
    return match[1]


def company_denied_sale(title: str, snippet: str) -> str:
    """The reported sale subject whose own side says no sale is under way.

    The card keeps the publisher's headline; the denial is shown beside it.
    """
    target = quoted_sale_subject(title, snippet)
    if target and re.search(
        rf"{re.escape(target)}\s*측은[^.!?|]{{0,50}}매각을?\s*진행하는\s*것은\s*아니", snippet
    ):
        return target
    return ""


def disclosed_family_gift(title: str, snippet: str) -> tuple[str, str] | None:
    company = re.match(r"^(?:\[[^\]]+\]\s*)*([가-힣A-Za-z0-9&]+)\s+(?:후계|오너|승계)", title)
    actor = re.search(r"(?:장녀|차녀|장남|차남)\s+([가-힣]{2,4})(?=[\s,，]).{0,20}지분\s*(?:추월|확대|증가)", title)
    if company and actor and re.search(r"이번\s*(?:주식\s*|지분\s*)?증여(?!세)", snippet):
        return company[1], actor[1]
    return None


def loi_receipt(title: str) -> tuple[str, str]:
    """Bind an explicit receipt claim to the named auction subject in its headline."""
    if "인수의향서" not in title:
        return "", ""
    match = re.match(r"^(?:\[[^\]]+\]\s*)*([가-힣A-Za-z0-9&]{2,24})(?=\s|[,，])", title)
    if not match or match[1] in {"노조", "사측", "인수의향서", "매각주관사", "정부", "단독"}:
        return "", ""
    if re.search(r"인수의향서\s*접수.{0,7}(?:확인\s*안|미확인|확인\s*못)", title):
        return match[1], "question"
    confirmed = re.search(
        r"인수의향서\s*접수\s*(?:재확인|확인)(?:했다|됐다|했습니다|됐습니다)?"
        r'(?=\s*(?:$|["”’…⋯,，.]|·{2,}))', title,
    )
    if confirmed and not re.search(
        r"요청|요구|질의|사실무근|사실이\s*아니|부인|확인되지|확인\s*(?:안|못)|[?？]", title[confirmed.end():]
    ):
        return match[1], "confirmed"
    return "", ""


_LOI_SUBMISSION_RE = re.compile(
    r"인수의향서\s*(?:를\s*)?(?:제출|접수)|인수\s*의향\s*(?:서\s*)?접수|인수\s*희망자|"
    r"인수(?:에|전에)?\s*[^…⋯]{0,15}컨소시엄\s*(?:이\s*)?나섰"
)


def loi_submission_headline(title: str) -> bool:
    """A headline that reports the letter of intent itself, not a dispute over it."""
    return bool(_LOI_SUBMISSION_RE.search(title)) and not re.search(
        r"재확인|확인\s*(?:안|못)|미확인|진위|요구|요청|[?？]", title)


def bind_corrected_payment_schedules(items: list[NewsItem]) -> None:
    """Recover a changed payment schedule from same-day reporting of this filing.

    Issuer, disclosure type, total consideration, and the two dated installments
    must agree. Keep the reporting source for inspection and reject ambiguity.
    """
    filings = {}
    for item in items:
        item.metadata.pop("_corrected_payment_schedule", None)
        if (item.origin == "dart" and item.published_at and item.metadata.get("dart_is_correction")
                and item.metadata.get("dart_detail_status") == "ok"
                and item.metadata.get("dart_report_family") == "최대주주변경을수반하는주식양수도계약체결"):
            issuer = item.title.partition(" - ")[0].strip()
            filings.setdefault(issuer, []).append(item)
    if not filings:
        return
    candidates = {}
    for item in items:
        if item.origin == "dart" or not item.published_at or not re.search(r"지분.{0,18}양도\s*일정.{0,14}분할", item.title):
            continue
        issuer = item.title.split()[0]
        matching_filings = filings.get(issuer, [])
        if len(matching_filings) != 1:
            continue
        for filing in matching_filings:
            if item.published_at.date() != filing.published_at.date():
                continue
            total = re.search(r"총\s*양수도\s*대금은?\s*([\d,]+)\s*억\s*원", item.raw_snippet)
            value = str(filing.metadata.get("transaction_value") or "").replace(",", "")
            if not total or not value.isdigit() or int(total[1].replace(",", "")) * 100000000 != int(value):
                continue
            parts = re.search(
                r"1차\s*잔금\s*([\d,]+)\s*억\s*원은?\s*(?:(\d{1,2})월\s*)?(\d{1,2})일[,，]\s*"
                r"2차\s*잔금\s*([\d,]+)\s*억\s*원은?\s*(\d{1,2})월\s*(\d{1,2})일", item.raw_snippet,
            )
            if not parts:
                continue
            a, month1, day1, b, month2, day2 = parts.groups()
            month1 = month1 or str(item.published_at.month)
            if int(a.replace(",", "")) + int(b.replace(",", "")) > int(total[1].replace(",", "")):
                continue
            try:
                first_day = filing.published_at.replace(month=int(month1), day=int(day1))
                second_day = first_day.replace(month=int(month2), day=int(day2))
            except ValueError:
                continue
            if first_day > second_day:
                continue
            label = f"{month1}월 {day1}일 {a}억원·{month2}월 {day2}일 {b}억원"
            candidates.setdefault(id(filing), {})[label] = {"issuer": issuer, "label": label, "url": item.url}
    for group in filings.values():
        for filing in group:
            matches = candidates.get(id(filing), {})
            if len(matches) == 1:
                filing.metadata["_corrected_payment_schedule"] = next(iter(matches.values()))


def bind_superseded_loi_questions(items: list[NewsItem]) -> None:
    """Suppress an earlier uncertainty only when this collection contains its answer."""
    confirmations = {}
    questions = []
    for item in items:
        item.metadata.pop("_loi_question_superseded", None)
        target, state = loi_receipt(item.title)
        if not target or not item.published_at:
            continue
        if state == "question":
            questions.append((target, item))
        elif re.search(r"매각\s*주관사|사측.{0,12}공식|공식.{0,10}재확인", item.raw_snippet):
            confirmations.setdefault(target, []).append(item.published_at)
    for target, item in questions:
        if any(timedelta(0) < moment - item.published_at <= timedelta(hours=36)
               for moment in confirmations.get(target, [])):
            item.metadata["_loi_question_superseded"] = True


_BID_ENTRY = re.compile(
    r"^(?:(?P<old>[가-힣A-Za-z0-9&]+)\s*인수\s*(?:실패한|무산됐던|무산된)\s+)?"
    r"(?P<bidder>[가-힣A-Za-z0-9&]+)\s*[,，]\s*(?P<target>[가-힣A-Za-z0-9&]+)\s*"
    r"인수전(?:에)?\s*(?:뛰어들었다|참여|합류|도전)(?=$|[\s…⋯.,])"
)


def bidder_entry(title: str) -> re.Match | None:
    match = _BID_ENTRY.match(title.strip())
    if match and match["old"] != match["target"] and match["bidder"] != match["target"]:
        return match
    return None


def scheduled_binding_bid(title: str) -> bool:
    return bool(re.search(r"본입찰(?:은|는|을|이)?\s*(?:내년\s*|오는\s*)?\d{1,2}월\s*\d{1,2}일"
                          r"(?:에|로|까지)?\s*(?:마감|예정|실시|진행)", title))
