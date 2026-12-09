"""Real-estate asset deals are not company M&A and are left out of the briefing.

12/02: a building, tower, site, arena, museum or store branch changing hands
(신한은행 퍼시픽타워, 스틱 로즈데일빌딩, K-컬처밸리 아레나, 금호미술관,
한화갤러리아 보령빌딩) is a property transaction, not a transfer of a
company, stake or business. The test reads the object of each transaction
verb in the headline: a card is a property deal only when some object is a
property and no live object is a company, stake or business. Data centres
stay: operators such as Bridge Data Centres are companies named after them.
"""
from __future__ import annotations

from typing import Iterable

from newsclipper import regex as re

_VERB_RE = re.compile(r"(?P<prefix>통|분리|공개|일괄|재|전격)?(?P<verb>인수|매입|매각|매물|양수|양도)")
# Words that merely contain a transaction verb.
_NOT_VERB_RE = re.compile(r"^(?:인수\s*(?:위|인계|금융|자금|대금|후보|단|가)|양도\s*(?:세|소득|성)|매각\s*(?:대금|가)|매입\s*(?:가|대금))")
_CANCELLED_RE = re.compile(r"^(?:철회|무산|중단|백지화|취소|포기|접[어은었]|불발|없던\s*일)")
_PROPERTY_RE = re.compile(
    r"(?:빌딩|타워|사옥|오피스텔?|건물|토지|부지|물류\s*(?:센터|창고)|호텔|아레나|"
    r"미술관|박물관|경기장|합숙소|기숙사|연수원|사택|아파트|상가|점포|영업점|부동산|"
    # 12/09 "옹진군 옛 병원선 매각 또 무산", "대동, 비상경영…희망퇴직·자산 매각
    # 추진": a vessel or unnamed assets are not a company.
    r"병원선|여객선|관공선|어업지도선|선박|청사|관사|폐교|^(?:유휴|비핵심|보유|일부)?자산)$"
)
_NOT_PROPERTY_RE = re.compile(r"(?:컨트롤|관제)타워$")
_STORE_BRANCH_RE = re.compile(r"(?:百|백화점|마트|아울렛)\s*[가-힣]{1,5}점$")
# Objects that are neither a company nor a property: own shares, receivables,
# loans. They do not decide the card either way.
_NEUTRAL_RE = re.compile(r"^(?:자사주|자기주식|채권|부실채권|npl|대출|여신|cp|사채|전환사채|cb|bw)$", re.IGNORECASE)
_PRICE_RE = re.compile(
    r"^(?:약|총|최대|최소)?\d[\d,.]*\s*(?:조|억|만|천)?(?:\d[\d,.]*\s*(?:억|만|천))?\s*(?:원|달러|엔|유로)?"
    r"(?:대|규모|가량|안팎|이상)?(?:에|에도|으로|로)?$"
)
_ADVERB_RE = re.compile(r"^(?:다시|결국|끝내|전격|본격|최종|사실상|또|재차|공동|일괄|통째로|통으로|모두|직접|첫|연내|내년|올해)$")
_PARTICLE_RE = re.compile(r"(?:을|를|도|마저|까지|만|은|는|이|가|의)$")
_ADVERBIAL_CASE_RE = re.compile(r"(?:에|에서|에게|으로|로|와|과|하고|며|고|해|서)$")
_CLAUSE_SPLIT_RE = re.compile(r"\s*(?:…|⋯|\.{2,}|·|ㆍ|;|\||/|!|\?|\[|\]|\(|\)|<|>|〈|〉|《|》|\s-\s)\s*")
_QUOTES_RE = re.compile(r"[‘’“”'\"「」『』]")


_PLACE_RE = re.compile(
    r"^(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|"
    r"목포|포항|경주|여수|순천|창원|김해|천안|청주|전주|평택|수원|성남|고양|용인|강릉|속초|"
    r"[가-힣]{1,4}(?:시|군|구|동|읍|면))$")


def _object_kind(token: str, previous: str = "") -> str:
    word = _QUOTES_RE.sub("", token).strip()
    bare = _PARTICLE_RE.sub("", word) if len(word) > 2 else word
    if not bare:
        return ""
    if _NEUTRAL_RE.match(bare) or _PLACE_RE.match(bare):
        # 12/03 "라한호텔 분리매각 추진…목포·울산·포항 매물로": the cities
        # locate the hotels being sold; they are no company.
        return ""
    joined = f"{_QUOTES_RE.sub('', previous)} {bare}".strip()
    if _STORE_BRANCH_RE.search(joined) or _STORE_BRANCH_RE.search(bare):
        return "property"
    if _PROPERTY_RE.search(bare) and not _NOT_PROPERTY_RE.search(bare):
        return "property"
    # Company names, stakes and business units are all corporate objects.
    return "corporate"


def headline_transaction_objects(title: str) -> list[tuple[str, str, bool]]:
    """Return (object, kind, live) for each transaction verb in a headline.

    ``kind`` is "property" or "corporate". A verb whose next word cancels it
    (매각 철회, 인수 무산) is not live.
    """
    results: list[tuple[str, str, bool]] = []
    lead_title = re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", title or "")
    for clause in _CLAUSE_SPLIT_RE.split(lead_title):
        if not clause.strip():
            continue
        lead = ""
        if re.search(r"[,，]", clause):
            head, _, _ = re.split(r"([,，])", clause, maxsplit=1)
            lead_tokens = head.split()
            lead = lead_tokens[-1] if lead_tokens else ""
        tokens = [tok for tok in re.split(r"[\s,，]+", clause) if tok]
        for index, token in enumerate(tokens):
            stripped = _QUOTES_RE.sub("", token)
            match = _VERB_RE.match(stripped)
            if not match or _NOT_VERB_RE.match(stripped):
                continue
            following = _QUOTES_RE.sub("", tokens[index + 1]) if index + 1 < len(tokens) else ""
            remainder = stripped[match.end():]
            live = not (_CANCELLED_RE.match(remainder) or _CANCELLED_RE.match(following))
            position = index - 1
            while position >= 0 and (
                _PRICE_RE.match(_QUOTES_RE.sub("", tokens[position]))
                or _ADVERB_RE.match(_QUOTES_RE.sub("", tokens[position]))
            ):
                position -= 1
            # "사옥 계열 리츠에 815억원 매각": skip the recipient only
            # when this exposes a concrete property object.
            if position > 0 and re.search(r"(?:에게|에)$", tokens[position]):
                pos = position - 1
                if tokens[pos] in {"계열", "그룹", "관계"}:
                    pos -= 1
                if pos >= 0 and _object_kind(tokens[pos]) == "property":
                    position = pos
            obj, previous = "", ""
            if position >= 0 and not _ADVERBIAL_CASE_RE.search(_QUOTES_RE.sub("", tokens[position])):
                obj = tokens[position]
                previous = tokens[position - 1] if position >= 1 else ""
            elif lead:
                # "인천 낙원아파트, 재정난에 다시 매각 검토": the subject is sold.
                obj = lead
            if not obj:
                continue
            kind = _object_kind(obj, previous)
            if kind:
                results.append((_QUOTES_RE.sub("", obj), kind, live))
    return results


def is_property_asset_headline(title: str) -> bool:
    objects = headline_transaction_objects(title)
    return any(kind == "property" for _, kind, _ in objects) and not any(
        kind == "corporate" and live for _, kind, live in objects
    )


def has_corporate_transaction_headline(title: str) -> bool:
    return any(kind == "corporate" and live for _, kind, live in headline_transaction_objects(title))


def is_property_only_report(title: str, snippet: str = "") -> bool:
    """Resolve elliptical asset headlines only with corroborating text."""
    if re.search(r"경영권|지분|최대주주|사업부|영업\s*양[수도]|법인\s*매각|운영사\s*(?:인수|매각)", title):
        return False
    if not re.search(r"매각|매물", title):
        return False
    if re.search(r"(?:경영권|법인|사업부|지분)\s*(?:을|를|의)?\s*(?:함께\s*)?(?:매각|양도|인수)", snippet):
        return False
    if (re.search(r"펀드.{0,25}(?:모회사|계열사|관계사)\s*매각", title)
            and re.search(r"부동산\s*펀드의\s*[^.]{0,30}자산을.{0,30}(?:모회사|계열사|관계사)", snippet)):
        return True
    return bool(re.search(r"(?:개발\s*)?프로젝트(?:가|를|의)?\s*매각", snippet)
                and re.search(r"공사(?:가|를)?\s*(?:중단|멈|중지)|착공\s*중단", snippet))


_PROPERTY_VEHICLE_RE = re.compile(
    r"(?:위탁관리부동산투자회사|기업구조조정부동산투자회사|자기관리부동산투자회사|부동산투자회사|"
    r"리츠|REIT|부동산\s*(?:투자\s*)?(?:신탁|펀드)|부동산[가-힣]*투자신탁|프로젝트금융투자|PFV)",
    re.IGNORECASE,
)


def is_property_vehicle(name: str) -> bool:
    return bool(_PROPERTY_VEHICLE_RE.search(re.sub(r"\s+", "", name or "")))


def dart_property_vehicle_filing(title: str, parties: Iterable[str]) -> bool:
    """A DART share filing whose counterparties are all property vehicles.

    12/01 "한국토지신탁 - 타법인주식및출자증권취득결정" bought units of
    케이원감만1위탁관리부동산투자회사: a REIT holding a building. The filer
    itself may be the REIT (이지스밸류플러스리츠 disposing of a property fund).
    """
    filer = re.split(r"\s+-\s+", title or "", maxsplit=1)[0].strip()
    names = [name for name in parties if name and re.sub(r"\s+", "", name) != re.sub(r"\s+", "", filer)]
    if is_property_vehicle(filer):
        return True
    return bool(names) and all(is_property_vehicle(name) for name in names)
