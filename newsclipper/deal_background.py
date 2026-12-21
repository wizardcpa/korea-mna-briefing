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
    if item.origin == "dart":
        return ""
    # A weekly preview lists separate transactions without reporting a new
    # action. Attaching it to the first target imports the next one's facts.
    if (re.search(r"(?:촉각|관심|주목|변수|전망)[…⋯]|(?:촉각|관심|주목|변수|전망)\.{2,}", title)
            and re.search(r"(?:향방|추이|성사\s*여부)\s*(?:관심|주목|촉각)\s*$", title)
            and len(set(re.findall(r"([\w&]{2,})\s+(?:공개매수|인수|매각|합병)", title))) > 1
            and re.search(r"(?:이번|다음|금)\s*주|주간\s*전망|주요\s*(?:거래|딜)", snippet)
            and not re.search(r"계약|확정|체결|결정|발표|완료|승인|철회|무산|연기|개시|상향|변경|[0-9]\s*(?:억|조|%)", title)):
        return "multi_deal_preview"
    # A sector survey can mention a failed bid, a signed contract and a
    # different target awaiting approval. None is the subject of this title.
    if (re.search(r"(?:M&A|인수[· ]?합병)\s*(?:활발|활기|봇물|러시|열풍|잇따라)", title, re.I)
            and not re.search(r"인수(?![· ]?합병)|매각|지분|계약|체결|승인|종결|완료|무산|철회|우협|입찰|공개매수|[0-9]\s*(?:억|조|%)", title)
            # The generic term 인수합병 is a single cue, including spaced and dotted forms.
            and len(re.findall(r"매각|인수(?:\s*(?:[·ㆍ]|및)?\s*합병)?|합병|우선협상|\bSPA", snippet, re.I)) >= 2):
        return "industry_deal_survey"
    # The amount in a prosecution for trading on inside information is
    # typically an illicit gain. A separate deal action must remain visible.
    if (re.search(r"인수|매각|합병|공개매수", title)
            and re.search(r"기소|송치|구속|징역|벌금|유죄|실형|집행유예", title)
            and re.search(r"(?:인수|매각|합병|공개매수)\s*(?:관련\s*)?(?:미공개\s*|내부\s*)?정보"
                          r"|미공개\s*정보|내부자\s*거래", title)
            and not re.search(r"계약\s*(?:체결|해지)|(?:인수|매각|합병|거래)\s*(?:완료|무산|종결|승인|철회|재개|추진|발표|결정)", title)):
        return "insider_trading_prosecution"
    if not _DEAL.search(title):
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
