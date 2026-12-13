"""Recognize previously described deal plans used as background to a different development."""
import re
from datetime import timedelta, timezone

from newsclipper.models import NewsItem

_DEAL = re.compile(r"지분|매각|인수|합병")
_DECISIVE_STEP = re.compile(
    r"(?:본계약|주식\s*(?:매매|양수도)\s*계약|(?:인수|매각|합병)\s*계약|SPA)"
    r"(?:을|를|에)?\s*(?:최종\s*)?(?:체결|서명|해지|파기|맺었)|"
    r"(?:거래|인수|매각|지분\s*(?:취득|이전)|인수\s*절차|잔금\s*(?:지급|납입))"
    r"(?:을|를|가|이)?\s*(?:최종\s*)?(?:종결|완료|마무리|마쳤|성사됐)|"
    r"(?:기업결합|인수|합병)(?:을|를)?\s*(?:최종\s*승인|조건부\s*승인)", re.I)
_NEGATED = re.compile(r"^\s*(?:하지\s*않|되지\s*않|여부|가능성|목표|예정|전망|할\s*계획|를\s*목표|을\s*목표)")
_PRIOR_REVIEW = re.compile(
    r"(?:(?:지난\s*)?(?P<month>\d{1,2})월\s*)?(?:지난\s*)?(?P<day>\d{1,2})일\s*"
    r"[^|.!?…]{0,35}?(?:경쟁\s*당국|시장감독[^|.!?…]{0,12}|규제\s*당국)"
    r"[^|.!?…]{0,40}?(?:공개한|공개했던|발표한|게시한)\s*(?:기업결합|심사|자료)")


def _earlier_review(snippet, published):
    if published is None or published.tzinfo is None:
        return False
    day = published.astimezone(timezone(timedelta(hours=9))).date()
    for match in _PRIOR_REVIEW.finditer(snippet):
        try:
            prior = day.replace(month=int(match["month"] or day.month), day=int(match["day"]))
        except ValueError:
            continue
        if 2 <= (day - prior).days <= 31:
            return True
    return False


def deal_background_reason(item: NewsItem) -> str:
    title, snippet = item.title, item.raw_snippet
    if item.origin == "dart" or not _DEAL.search(title):
        return ""
    if "특허" in title and re.search(r"특허\s*(?:방어|유지|무효|침해|분쟁|판결|소송)", title + " " + snippet):
        if (re.search(r"(?:계열사|그룹)\s*(?:간|내)\s*(?:지분|주식)\s*(?:이전|거래|양수도)", snippet)
                and re.search(r"(?:거래|인수)(?:의)?\s*(?:최종\s*)?(?:완료|종결)\s*여부"
                              r"[^|.!?…]{0,80}?(?:확인되지|미확인|확인할\s*수\s*없)", snippet)):
            reason = "patent_news_with_prior_intragroup_transfer"
        else:
            return ""
    elif (re.search(r"주주.{0,15}(?:모르|모른|깜깜|정보\s*격차|알\s*수\s*없)|공시.{0,12}(?:허점|격차|사각지대)", title)
          and re.search(r"해명\s*공시|공시\s*내용", snippet)
          and re.search(r"(?:매각|거래).{0,12}확정하지\s*않|(?:매각|거래).{0,20}미확정", snippet)
          and _earlier_review(snippet, item.published_at)):
        reason = "disclosure_commentary_on_prior_proposal"
    else:
        return ""
    for clause in re.split(r"[|!?…]|(?<=다)\.", title + " | " + snippet):
        for step in _DECISIVE_STEP.finditer(clause):
            if not _NEGATED.match(clause[step.end():]):
                return ""
    return reason
