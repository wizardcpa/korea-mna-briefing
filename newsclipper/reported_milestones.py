"""Bind public transaction evidence to the parties, asset and milestone actually reported."""
from datetime import date, datetime, timedelta
from functools import lru_cache
import re

from newsclipper.amounts import iter_korean_won_amounts, parse_korean_won_amount
from newsclipper.config import load_json
from newsclipper.tracked_agreements import current_announcement
from newsclipper.models import NewsItem
from newsclipper.official_geography import KST
from newsclipper.transaction_evidence import confirmed_contract_clauses


@lru_cache(maxsize=1)
def _verified_completions():
    return load_json("config/verified-public-completions.json")


def _quoted_name(name: str) -> str:
    return rf"(?<!\w){re.escape(name)}(?=$|[^\w]|(?:은|는|이|가|의|을|를|에|에게|로)(?=$|[^\w]))"


def _different_event_date(clause: str, completed_on: str) -> bool:
    known = date.fromisoformat(completed_on)
    dates = re.findall(r"(?:(20\d\d)년\s*)?(\d{1,2})월\s*(\d{1,2})일", clause)
    return any((year and int(year) != known.year) or int(month) != known.month or int(day) != known.day
               for year, month, day in dates)


def _seller_reported_by_parent(item: NewsItem, reported_actor: str, row: dict) -> bool:
    """Verify the named seller and purchase in this story without aliasing two legal entities."""
    if not row.get("stake_percent") or not row.get("seller"):
        return False
    text = item.raw_snippet
    seller, buyer, target, parent = map(re.escape, (row["seller"], row["buyer"], row["target"], reported_actor))
    linked_seller = re.search(
        rf"(?<!\w){parent}(?:(?:의|은|는|이|가)?\s+(?:[가-힣A-Za-z]+\s+){{0,2}}(?:자회사|손자회사|현지법인)[인\s]+{seller}"
        rf"|(?:은|는|이|가)\s+매각\s*대금[을은]?\s+{seller}(?:의)?\s+(?:정상화|재무|자본|유동성))", text)
    if not linked_seller:
        return False
    stake = re.escape(row["stake_percent"])
    agreed = (rf"{buyer}(?:은|는|이|가)\s+[^.!?…|]{{0,35}}{seller}(?:와|과)\s+"
              rf"{target}(?:의)?\s+지분\s*{stake}(?:\.0+)?\s*%[를을]?\s*인수")
    public_date = date.fromisoformat(row["previously_public_on"])
    cited = (rf"(?<!\d)(?:(20\d\d)년\s*)?{public_date.month}월\s*{public_date.day}일(?:자)?\s*(?:참고|공시|보도)"
             rf"[^.!?|>]{{0,100}}지분\s*{stake}(?:\.0+)?\s*%[를을]?\s*(?:인수|매각)\s*(?:완료|종결)")
    if not re.search(agreed, text):
        return False
    published = item.published_at.astimezone(KST).date()
    inferred_year = published.year - (public_date.month > published.month)
    return any((int(match[1]) if match[1] else inferred_year) == public_date.year
               for match in re.finditer(cited, text))


def _same_reported_completion(item: NewsItem, row: dict) -> bool:
    # Match the headline's direction, then require independent identifying
    # detail in the same article. A city/industry or one party is not enough.
    head, *tail = re.split(r"…|⋯|\.{3,}", item.title, maxsplit=1)
    actor, action = (row["seller"], "매각") if row.get("seller") else (row["buyer"], "인수")
    subject = re.match(rf"^(?:\[[^]]+\]\s*)*{re.escape(actor)}(?:[,，]|은|는|가|이)\s*", head)
    parent_report = subject is None
    if parent_report:
        subject = re.match(r"^(?:\[[^]]+\]\s*)*([^,， ]+?)(?:[,，]\s*|(?:은|는|가|이)\s+)", head)
        if not subject or not _seller_reported_by_parent(item, subject[1], row):
            return False
    if not re.search(rf"{action}(?:을|를)?\s*(?:완료|종결|마무리)?\s*$", head):
        return False
    remaining = " ".join([*tail, item.raw_snippet])
    if tail and re.search(r"승인|허가|철회|취소|부인|무산|계약|유상증자|공개매수|합병|신규\s*투자|"
                          r"(?:지분|경영권).{0,16}(?:취득|인수|매각)|의결|주주서한", tail[0]):
        return False
    if re.search(
        r"(?:추가|잔여|별도|새로운|신규|또\s*다른|두\s*번째|제\s*2)(?:의)?[\s\w%.,-]{0,24}(?:센터|지분|인수|매각|계약)|"
        r"(?:계약|대금|거래\s*조건|지분율|인수가|매각가).{0,12}(?:변경|정정|철회|인상|인하|공개)|"
        r"재매각|재인수|계약\s*(?:해지|취소)|거래\s*무산|추가\s*취득|"
        r"경영권\s*분쟁|(?:상장|예심|예비심사)\s*(?:신청|승인)|(?:투자|자금)(?:를|을)?\s*(?:유치했|조달했)|"
        r"(?:새로|오늘|금일|이날|이번에).{0,25}(?:계약|결정|종결|완료|취득|승인|허가|철회)|"
        r"(?:거래|계약)(?:가|이|을|를)?\s*(?:중단|보류|재개)|유상증자.{0,10}(?:결정|의결)|"
        r"(?:양수|인수|매각|취득)\s*(?:대금|금액|가격)[은는이:]?\s*[\d,.]+\s*(?:조|억)",
        item.title + " | " + item.raw_snippet,
    ):
        return False
    if stake := row.get("stake_percent"):
        # A repeated percentage must belong to the current disposal. A
        # comparison with another company's deal elsewhere cannot supply it.
        obj = rf"(?:지분\s*)?{re.escape(stake)}(?:\.0+)?\s*%\s*(?:를|을)?\s*{action}"
        places = "|".join(map(re.escape, row["place_names"]))
        types = "|".join(map(re.escape, row["target_type_names"]))
        description = rf"(?:{places})\s*(?:현지\s*)?(?:{types})"
        named = re.escape(row["target"])
        # A headline may omit a Latin group prefix from the target name. The
        # full legal name and both counterparties still have to occur in the
        # parent's corroborating trade description above.
        if parent_report:
            short = re.sub(r"^[A-Z]{1,6}(?=[가-힣]{3,})", "", row["target"])
            named = rf"(?:{named}|{re.escape(short)})"
        target_object = rf"(?:(?:(?:{places})\s+)?{named}|{description})(?:의)?\s*"
        if not re.fullmatch(target_object + obj + r"(?:를|을)?\s*(?:완료|종결|마무리)?", head[subject.end():].strip()):
            return False
        target = _quoted_name(row["target"])
        buyer = _quoted_name(row["buyer"])
        named_target = target + r"(?:의)?\s*지분"
        if not parent_report and not re.search(named_target, head):
            seller = _quoted_name(row["seller"])
            if not re.search(seller + r"[^|.!?…]{0,75}" + named_target, item.raw_snippet):
                return False
        for sentence in re.split(r"[|!?…]|(?<=다)\.", item.raw_snippet):
            if row["target"] in sentence and re.search(r"매각.{0,16}(?:종결|완료|마쳤)", sentence):
                if _different_event_date(sentence, row["completed_on"]):
                    return False
        return bool(re.search(
            buyer + r"(?:에|에게|로)\s*.{0,20}(?:넘겼|양도|매각)|"
            + buyer + r"(?:은|는|이|가)\s*(?:지분|경영권).{0,22}(?:가져갔|인수했|취득했)", remaining,
        ))
    asset, place = map(re.escape, (row["asset"], row["location"]))
    full_place = re.escape(row["target"].removesuffix(row["asset"]).strip())
    object_name = rf"(?:(?:{full_place}|{place})(?:\s*소재)?\s*)?{asset}"
    if not re.fullmatch(object_name + r"(?:의|을|를)?\s*인수(?:를|을)?\s*(?:완료|종결|마무리)?",
                        head[subject.end():].strip()):
        return False
    # An unnamed facility needs its location as well as its buyer; attach
    # them to the same assertion of completion, not independent mentions.
    located = rf"(?<!\w){place}(?:에\s*(?:있는|위치한|소재한)|\s*소재)?\s*{asset}"
    closed = (r"(?:\([^()]{1,30}\))?(?:의|을|를)?\s*인수(?:를|을)?"
              r"\s*(?:성공적으로\s*)?(?:완료|종결|마무리)")
    located_completion = False
    for clause in re.split(r"[|!?…]|(?<=다)\.", head + " | " + item.raw_snippet):
        if not re.search(_quoted_name(actor) + r"(?:은|는|이|가|[,，])?\s*.{0,42}?" + located + closed, clause):
            continue
        if _different_event_date(clause, row["completed_on"]):
            return False
        located_completion = True
    return located_completion


def reviewed_recap(item: NewsItem) -> dict | None:
    """Apply a previously public completion across outlets, only on a unique match."""
    if item.origin == "dart" or not item.published_at or not item.published_at.tzinfo:
        return None
    published = item.published_at.astimezone(KST).date()
    matches = []
    for source_url, row in _verified_completions().items():
        if (row.get("seller") or row["buyer"]) not in item.title and not (
            row.get("seller") and row["seller"] in item.raw_snippet and row["target"] in item.raw_snippet
        ):
            continue
        if (date.fromisoformat(row["completed_on"]) <= date.fromisoformat(row["previously_public_on"]) <= published
                and _same_reported_completion(item, row)):
            matches.append({**row, "source_url": source_url})
    return matches[0] if len(matches) == 1 else None


def past_milestone_review(item: NewsItem, window_start: datetime) -> dict | None:
    row = reviewed_recap(item)
    if row and date.fromisoformat(row["previously_public_on"]) < window_start.astimezone(KST).date():
        return row
    return None


_PARTY = r"[가-힣A-Za-z0-9&.-]{2,45}"
_CLOSED_TITLE = re.compile(
    rf"^(?:\[[^]]+\]\s*)*(?P<actor>{_PARTY})[,，]\s*(?P<target>{_PARTY}?)(?:의|을|를)?\s+"
    r"(?:지분\s*(?:[\d.]+%\s*)?)?(?P<action>인수|매각|양도|양수)(?:를|을)?\s*(?:종결|완료|마무리)"
    r"(?=$|[,.…⋯\s])"
)
_DATED_PUBLIC_RECORD = re.compile(
    r"(?:(?P<year>20\d{2})년\s*)?(?P<month>\d{1,2})월\s*(?P<day>\d{1,2})일"
    r"(?:자\s*|에?\s*(?:공개된|발표된|제출된|게재된)\s*)(?:공시|보도자료|보도|발표자료)"
)
_FRESH_DEAL = re.compile(
    r"(?:추가|잔여|후속|재차|새로|별도).{0,25}(?:인수|매각|취득|양도|계약|지분)|"
    r"계약.{0,10}(?:변경|해제|체결)|(?:승인|허가|철회|취소|해제|반대매수|정정공시)|"
    r"(?:주식|지분|회사|사업).{0,12}(?:재매각|재인수)|(?:인수|매각|양수|양도).{0,10}(?:결정|추진|완료|확정)"
)


def prior_public_completion(item: NewsItem, window_start: datetime) -> dict | None:
    """A past release must already have reported that named transaction as complete."""
    if item.origin == "dart" or not item.published_at or not item.published_at.tzinfo:
        return None
    headline = _CLOSED_TITLE.match(item.title)
    if not headline or _FRESH_DEAL.search(item.title[headline.end():]):
        return None
    actor, target, action = headline.groups()
    if actor == target or target in {"지분", "회사", "법인", "자회사", "기업", "사업", "사업부", "합작사", "현지법인"}:
        return None
    closing = re.compile(rf"(?<![가-힣A-Za-z0-9]){re.escape(target)}(?:을|를|의)?\s+"
                         rf"(?:지분\s*(?:[\d.]+%\s*)?)?{action}(?:를|을)?\s*"
                         r"(?:완료(?:했|됐|했다|됐다| 사실)|종결(?:했|됐|했다|됐다| 사실)|마쳤)")
    actor_name = re.compile(rf"(?<![가-힣A-Za-z0-9]){re.escape(actor)}(?:이|가|은|는)?(?=\s|,)")
    published = item.published_at.astimezone(KST).date()
    historic = None
    for sentence in re.split(r"[|!?…]|(?<=다)\.", item.raw_snippet):
        record = _DATED_PUBLIC_RECORD.search(sentence)
        closed = closing.search(sentence, record.end()) if record else None
        if not (closed and actor_name.search(sentence)):
            if _FRESH_DEAL.search(sentence):
                return None
            continue
        if _FRESH_DEAL.search(sentence[closed.end():]):
            return None
        if re.search(r"오늘|이번에|당일\s*처음|처음\s*공개|예정|계획|예상|조건부|부인", sentence):
            return None
        year = int(record["year"] or published.year)
        try:
            old = date(year, int(record["month"]), int(record["day"]))
        except ValueError:
            return None
        # An unspecified year never turns a future date into a past event.
        if old >= min(published, window_start.astimezone(KST).date()):
            return None
        historic = {"target": target, "previously_public_on": old.isoformat(), "source_url": item.url}
    return historic


def _divestiture_financial_recap(item: NewsItem, window_start: datetime, previous_events: dict) -> bool:
    """A company's financial position can be today's subject while a disposal is background."""
    title, snippet = item.title, item.raw_snippet
    if item.origin == "dart" or not item.published_at or "매각" not in title:
        return False
    if not re.search(r"현금\s*흐름|재무\s*(?:정상화|건전성|부담)|부채\s*(?:비율|부담)", title):
        return False
    background = re.search(r"(?:자산|사업부(?:문)?|지분)\s*매각(?:으로|에도|[.…⋯·])", title)
    if not background or re.search(r"(?:별도|신규|추가|잔여|또\s*다른|두\s*번째)[^.!?…|]{0,18}매각", title):
        return False
    if re.search(r"매각\s*(?:추진|착수|검토|협상|결정|합의|완료|무산|철회)|매각가.{0,10}(?:인상|확정)|"
                 r"매각\s*계약|계약\s*(?:체결|변경|해지)|(?:거래|인수)\s*종결|(?:예비|본)입찰|우선협상|우협 선정", title):
        return False
    # A fresh milestone or changed term in the article outweighs its framing.
    # Do not let a dated background sale (or a different prospective asset)
    # supply the new milestone.
    if confirmed_contract_clauses(title, snippet) or re.search(r"(?:오늘|이날|이번에|새로|추가로|새롭게)[^.!?…|]{0,75}(?:계약|결정|체결|승인|종결|철회|변경|매각했)|"
                 r"(?:거래|매각|양도|양수|인수|매매)\s*(?:계약|대금|가액|예정일|종결일)[^.!?…|]{0,22}(?:변경|조정|확정|정정|해제)|"
                 r"(?:양수인|원매자|우선협상대상자|인수후보)[^.!?…|]{0,20}(?:교체|선정|확정)|"
                 r"(?:잔여|추가)\s*지분[^.!?…|]{0,20}(?:매각|처분)|(?:매각|양도)(?:하기로|을|를)?\s*(?:결정|의결|계약 체결)", snippet):
        return False
    month = re.search(r"(?:(20\d\d)년\s*)?(?<!\d)(\d{1,2})월[^.!?…|]{0,110}(?:매각|양도)했다", snippet)
    if month and 1 <= int(month[2]) <= 12:
        published = item.published_at.astimezone(KST).date()
        year = int(month[1]) if month[1] else published.year - (int(month[2]) > published.month)
        lower = window_start.astimezone(KST).date()
        if (year, int(month[2])) < (lower.year, lower.month):
            return True
    # An undated accounting recap needs separate evidence that its business
    # disposal at that price was already sent, before this article appeared.
    if not re.search(r"손상차손|처분손익|매각손실", snippet):
        return False
    seller = re.match(r"^([가-힣A-Za-z0-9&]+)[,，]", title)
    sale_prices = {m.eok for m in iter_korean_won_amounts(snippet)
                   if re.match(r"\s*(?:규모의?\s*)?(?:사업부(?:문)?|영업부문)\s*(?:매각|양도)", snippet[m.end:])}
    if not seller or len(sale_prices) != 1:
        return False
    matches = []
    for event_id, entry in previous_events.items():
        parties = event_id.removeprefix("event:deal:").split("|")
        if not event_id.startswith("event:deal:") or seller[1].casefold() not in parties[:-1]:
            continue
        facts = entry.get("facts", [])
        if entry.get("delivery_disposition") != "delivered" or "control:business_transfer" not in facts:
            continue
        prices = {parse_korean_won_amount(fact.removeprefix("price:")) for fact in facts if fact.startswith("price:")}
        if prices != sale_prices:
            continue
        try:
            sent = datetime.fromisoformat(entry["last_sent"])
        except (KeyError, TypeError, ValueError):
            continue
        if sent.tzinfo and sent < min(window_start, item.published_at):
            matches.append(event_id)
    return len(matches) == 1


def bind_prior_public_completions(
    items: list[NewsItem], window_start: datetime, previous_events: dict | None = None,
) -> None:
    for item in items:
        item.metadata.pop("_prior_public_completion", None)
        item.metadata.pop("_divestiture_financial_recap", None)
        if _divestiture_financial_recap(item, window_start, previous_events or {}):
            item.metadata["_divestiture_financial_recap"] = True
        review = past_milestone_review(item, window_start) or prior_public_completion(item, window_start)
        if review:
            item.metadata["_prior_public_completion"] = {
                key: review[key] for key in ("target", "country", "completed_on", "previously_public_on", "source_url")
                if key in review
            }


@lru_cache(maxsize=1)
def _acquisition_reports():
    return load_json("config/verified-acquisition-reports.json")


def _acquisition_report(item: NewsItem) -> tuple[dict, str] | None:
    """Identify the whole buyer/target pair and the current action across publishers."""
    if item.origin == "dart" or not item.published_at or not item.published_at.tzinfo or "인수" not in item.title:
        return None
    parts = re.split(r"[…⋯]|\.{3}", item.title.strip(), maxsplit=1)
    if len(parts) == 2 and re.search(r"인수|매각|지분|합병|주식교환|분할|철회|무산|부인|해지|종결|재협상", parts[1]):
        return None
    matches = []
    for accession, report in _acquisition_reports().items():
        buyer, target = report["buyer"], report["target"]
        if target not in parts[0] or buyer not in parts[0]:
            continue
        filing = report["filing"]
        if accession != filing["accession"] or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
            continue
        if not re.fullmatch(rf"https://www\.sec\.gov/Archives/edgar/data/\d+/{accession.replace('-', '')}/[A-Za-z0-9.-]+\.htm", filing["source_url"]):
            continue
        accepted = datetime.fromisoformat(filing["accepted_at"])
        if (filing["fact"] != "merger_agreement_signed" or accepted > item.published_at
                or date.fromisoformat(filing["agreement_date"]) > accepted.date()):
            continue
        action = (rf"(?:\[[^]]+\]\s*)*{re.escape(buyer)}(?:[,，]|은|는|가|이)\s*"
                  rf"(?:미국\s+|美\s+)?{re.escape(target)}(?:을|를)?\s*"
                  r"(?:[\d,.]+\s*(?:(?:조|억)(?:\s*[\d,.]+억)?\s*(?:원|달러))에\s*)?인수"
                  r"(?:\s*(?P<stage>계약\s*(?:체결|서명)|합의|완료|종결|승인|추진|무산|철회))?")
        if match := re.fullmatch(action, parts[0].strip()):
            matches.append((report, match["stage"] or ""))
    return matches[0] if len(matches) == 1 else None


def reviewed_acquisition_pair(item: NewsItem) -> tuple[str, str] | None:
    if record := current_announcement(item):
        return record["buyer"], record["target"]
    if match := _acquisition_report(item):
        report, _ = match
        return report["buyer"], report["target"]
    return None


def supporting_acquisition_filing(cluster) -> dict | None:
    """An agreement filing corroborates an announcement, not a subsequent close or cancellation."""
    item = cluster.representative.item
    match = _acquisition_report(item)
    if not match:
        return None
    report, stage = match
    if stage and not re.fullmatch(r"계약\s*(?:체결|서명)|합의", stage):
        return None
    filing = report["filing"]
    accepted = datetime.fromisoformat(filing["accepted_at"])
    agreement = date.fromisoformat(filing["agreement_date"])
    # Initial reports often omit the agreement date. Later coverage must
    # identify the original signing to avoid reusing it for a new purchase.
    if item.published_at - accepted > timedelta(days=7):
        same_date = rf"{agreement.year}년\s*{agreement.month}월\s*{agreement.day}일"
        if not re.search(same_date + r".{0,45}(?:인수|합병)\s*계약.{0,15}(?:체결|서명)", item.raw_snippet):
            return None
    # A signing does not support a conflicting status even when the headline
    # repeats just the deal name. Ignore background on *different* deals.
    for row in cluster.items:
        peer = row.item
        for clause in re.split(r"[|!?…]|(?<=다)\.", peer.title + " | " + peer.raw_snippet):
            if report["target"] in clause and re.search(
                r"(?:인수|합병|거래|계약).{0,14}(?:무산|철회|해지|부인|종결|완료|재협상|미확정|추진설)", clause,
            ):
                return None
    return filing


def supporting_transaction_filing(cluster) -> dict | None:
    termination = cluster.representative.item.metadata.get("_current_termination")
    return (termination and termination["filing"]) or supporting_acquisition_filing(cluster)
