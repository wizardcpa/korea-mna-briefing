"""Identify a verified re-report when the search snippet omitted the earlier deal date."""
from datetime import date, datetime
from functools import lru_cache
from hashlib import sha256
import re

from newsclipper.config import load_json
from newsclipper.models import NewsItem
from newsclipper.official_geography import KST


@lru_cache(maxsize=1)
def _reviewed_recaps():
    return load_json("config/reviewed-transaction-recaps.json")


def reviewed_recap(item: NewsItem) -> dict | None:
    """Revalidate the reviewed source and its chronology before using any fact."""
    row = _reviewed_recaps().get(item.url)
    if not row or item.origin == "dart" or item.title not in row["observed_titles"]:
        return None
    if item.published_at != datetime.fromisoformat(row["published_at"]):
        return None
    completed = date.fromisoformat(row["completed_on"])
    public = date.fromisoformat(row["previously_public_on"])
    if not completed <= public < item.published_at.astimezone(KST).date():
        return None
    # A merged article can contain several independently collected leads.
    # A new lead on the same URL may describe a material development.
    snippets = {" ".join(part.split()) for part in item.raw_snippet.split(" | ")}
    digests = {sha256(snippet.encode("utf-8")).hexdigest() for snippet in snippets}
    return row if digests.issubset(row["snippet_sha256"]) else None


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


def bind_prior_public_completions(items: list[NewsItem], window_start: datetime) -> None:
    for item in items:
        item.metadata.pop("_prior_public_completion", None)
        review = past_milestone_review(item, window_start) or prior_public_completion(item, window_start)
        if review:
            item.metadata["_prior_public_completion"] = {
                key: review[key] for key in ("target", "country", "completed_on", "previously_public_on", "source_url")
                if key in review
            }

@lru_cache(maxsize=1)
def _acquisition_reports():
    return load_json("config/verified-acquisition-reports.json")


def reviewed_acquisition_pair(item: NewsItem) -> tuple[str, str] | None:
    """Use both complete legal names when a later headline explicitly names the same pair."""
    if item.origin == "dart" or not item.published_at or not item.published_at.tzinfo or "인수" not in item.title:
        return None
    parts = re.split(r"[…⋯]|\.{3}", item.title.strip(), maxsplit=1)
    if len(parts) == 2 and re.search(r"인수|매각|지분|합병|주식교환|분할", parts[1]):
        return None
    for report in _acquisition_reports().values():
        buyer, target = report["buyer"], report["target"]
        if target not in item.title or item.published_at < datetime.fromisoformat(report["filing"]["accepted_at"]):
            continue
        # Bind only the whole target in the current action. Its factory, a
        # different bidder, and an article about a deal years ago are separate.
        action = (rf"(?:\[[^]]+\]\s*)*{re.escape(buyer)}[,，]\s*{re.escape(target)}(?:을|를)?\s+"
                  r"(?:[\d,.]+\s*(?:조|억)(?:\s*[\d,.]+억)?\s*원에\s*)?인수"
                  r"(?:\s*(?:완료|종결|승인|계약\s*체결|추진|무산|철회|합의))?")
        if re.fullmatch(action, parts[0].strip()):
            return buyer, target
    return None


def supporting_acquisition_filing(cluster) -> dict | None:
    """An 8-K about this agreement, rather than a country or company profile."""
    for member in cluster.items:
        item = member.item
        report = _acquisition_reports().get(item.url)
        if not report or item.title != report["headline"] or item.published_at != datetime.fromisoformat(report["reported_at"]):
            continue
        filing = report["filing"]
        accepted = datetime.fromisoformat(filing["accepted_at"])
        if filing["fact"] != "merger_agreement_signed" or not date.fromisoformat(filing["agreement_date"]) <= accepted.date() or accepted > item.published_at:
            continue
        accession = filing["accession"].replace("-", "")
        if not re.fullmatch(rf"https://www\.sec\.gov/Archives/edgar/data/\d+/{accession}/[A-Za-z0-9.-]+\.htm", filing["source_url"]):
            continue
        if item.title.startswith(f'{report["buyer"]}, {report["target"]} ') and item.title.endswith("인수"):
            return filing
    return None
