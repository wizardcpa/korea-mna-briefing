"""Identify the legal object of a sale when a headline uses a shorthand."""
import re
from functools import lru_cache

from newsclipper.company_extractor import OVERSEAS_SUBSIDIARY_COUNTRIES

# Only an unqualified national subsidiary directly sold by the headline actor.
# A named second entity, stake tranche or branch has its own identity.
_SUBSIDIARY = re.compile(
    r"^(?:\[[^\]]*\]\s*)*(?P<seller>[가-힣A-Za-z0-9&證]{2,28})(?:\s*[,，]\s*|\s+)"
    rf"(?:\d+년\s*만에\s+)?(?P<place>{'|'.join(OVERSEAS_SUBSIDIARY_COUNTRIES)})"
    r"\s*(?:현지\s*)?법인(?:을|를)?\s+(?:분리\s*)?매각(?=$|[\s,，…⋯])"
)


@lru_cache(maxsize=1024)
def subsidiary_sale(title: str) -> tuple[str, str] | None:
    match = _SUBSIDIARY.match(title)
    if not match or match["seller"] in {"국내", "해외", "현지", "기업", "대기업", "자회사", "해당", "법인", "회사", "계열사"}:
        return None
    if not re.search(r"매각\s*(?:자문|주선|설명회|보도에|관측에)", title):
        return match["seller"], match["place"]
    return None


_BRAND_BID = re.compile(
    r"^(?:\[[^\]]*\]\s*)*([가-힣A-Za-z0-9&]{2,30})\s*[,，]\s*"
    r"[^,，…⋯]{0,25}?[‘'“\"]([가-힣A-Za-z0-9&]{2,30})[’'”\"]\s+인수\s*(?:추진|검토|협상)"
)


@lru_cache(maxsize=512)
def whole_operator_bid(title: str, snippet: str) -> str:
    """Require this bidder to be pursuing all shares in the named brand owner."""
    match = _BRAND_BID.match(title)
    if not match:
        return ""
    buyer, brand = map(re.escape, match.groups())
    targets = set(re.findall(
        rf"(?<![가-힣A-Za-z0-9]){buyer}(?:이|가|은|는)\s+[‘'“\"]?{brand}[’'”\"]?(?:을|를)\s+"
        r"(?:보유한|갖고\s*있는|운영하는)\s+(?:기업\s+|회사\s+)?([가-힣A-Za-z0-9&]{2,30}?)(?:의)?\s+"
        r"지분\s*100\s*%\s*인수(?:를)?\s*(?:추진|검토|협상)", snippet,
    ))
    return next(iter(targets)) if len(targets) == 1 else ""


_PRICED_SALE = re.compile(
    r"^(?:\[[^\]]*\]\s*)*(?P<seller>[가-힣A-Za-z0-9&]{2,30})[,，]\s*"
    r"(?P<target>[가-힣A-Za-z0-9&]{2,30})\s+(?P<buyer>[가-힣A-Za-z0-9&]{2,30})에게?\s+"
    r"[\d,.]+\s*억(?:\s*원)?(?:에)?\s*매각(?=$|[\s,…⋯])"
)


def named_share_sale(title: str, snippet: str) -> tuple[str, str, str] | None:
    """Resolve 'seller, target to buyer for price' only with an identified share transfer."""
    m = _PRICED_SALE.match(title)
    if not m or m["target"] in {"자회사", "지분", "계열사", "주식", "법인", "회사", "사업부", "보유지분"}:
        return None
    if len(set(m.groups())) != 3 or not re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(m['target'])}(?:의)?\s+(?:발행\s*)?(?:주식|지분)\s*전량",
        snippet,
    ):
        return None
    return m["seller"], m["target"], m["buyer"]
