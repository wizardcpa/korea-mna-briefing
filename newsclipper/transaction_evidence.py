"""Small, shared checks for what a transaction sentence actually asserts.

These helpers preserve original clauses: conditions, old transactions and an
assessment of business strategy must not become today's signing or failure.
Callers remain responsible for matching the parties to the headline event.
"""
from __future__ import annotations

from dataclasses import dataclass
from newsclipper import regex as re


@dataclass(frozen=True, slots=True)
class TransactionClaim:
    text: str
    action: str
    modality: str
    current: bool


_HISTORICAL = re.compile(r"지난해|작년|재작년|과거|종전|당시|예전|지난\s*\d{1,2}\s*월|기존\s*계약")
_CONTRACT = re.compile(
    r"(?:주식\s*(?:양수도|매매)\s*계약|(?:인수|매각|합병|영업\s*양수도)\s*계약|본계약|spa|계약)"
    r"(?:\s*\(spa\))?\s*(?:을|를|이|이란|은)?\s*(?:새로|새롭게|다시|재)?\s*"
    r"(?:체결|맺|조인)", re.I,
)
_FAILURE = re.compile(r"불발|무산|실패|철회|취하|취소|결렬|중단|몰취|원점으로|계약\s*(?:해제|해지|파기)|계약금[^.!?。|]{0,20}?반환\s*불가")
_TRANSACTION = re.compile(r"인수|매각|합병|공개매수|입찰|주식|지분|경영권|최대주주\s*변경|계약|협상|매수|거래|매매|매물|m&a", re.I)


def _clauses(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|[。|]|\n+", str(text or "")) if s.strip()]


def _modality(clause: str, start: int, end: int) -> str:
    """Inspect the assertion locally, retaining a later current contrast."""
    prefix, suffix = clause[:start], clause[end:end + 60]
    if _CONTRACT.fullmatch(clause[start:end]):
        # Search snippets can end at '향후 ... 계약을 체결하고...' before
        # the eventual '예정이다'. Keep that local forward time modifier;
        # an earlier planning clause or an explicit past signing does not
        # make a separate current contract prospective.
        local_prefix = re.split(
            r"[,，;…⋯]|(?:한|수립|검토|논의|확정)\s*(?:후|뒤)|"
            r"그러나|하지만|한편|(?:했|됐)(?:고|으며|지만)", prefix,
        )[-1]
        if re.match(r"\s*(?:시점|시기|일정|여부)(?:은|는|이|가)?\s*(?:아직\s*)?"
                    r"(?:미정|미확정|확정되지|정해지지|결정되지|불투명)", suffix):
            return "prospective"
        if re.match(r"\s*(?:에|이|가|은|는|을|를)?\s*(?:근접|임박|목전|초읽기|눈앞|앞두|앞둔)", suffix):
            return "prospective"
        future = re.search(r"향후|앞으로|추후|장차|내년|내달|다음\s*(?:달|주)|오는\s*(?:\d+월\s*)?\d+일", local_prefix)
        confirmed_past = re.match(
            r"\s*(?:한|은)\s*(?:것으로|사실이)\s*(?:확인(?:됐|되었)|알려졌)", suffix,
        ) and not _HISTORICAL.search(local_prefix)
        if future and not re.search(r"오늘|이날|금일|어제|이미|지난\s*\d+\s*일", local_prefix[future.end():]) and not re.match(
            r"\s*(?:했|하였|해(?:서|\s|$)|됐|되었)", suffix,
        ) and not confirmed_past:
            return "prospective"
    if _FAILURE.fullmatch(clause[start:end]) and re.match(
        r"\s*(?:땐|때(?:는|에)?|시(?:에는|엔|에)?(?=\s|[,，]|$)|의\s*가능성|(?:하나|되나)(?=\s*[?？…⋯.]|\s*$))",
        suffix,
    ):
        # A contingency such as '통매각 불발 땐 분리매각' does not
        # assert that the sale has failed. Bind this to the failure mention.
        return "conditional"
    # Restrict every modality to this action, not to a later approval,
    # cancellation condition or another company's sentence.
    attached = re.split(r"(?:했|됐|되었)(?:고|으며|지만)|해\s|한\s*뒤|한\s*후|[,.…⋯]", suffix, maxsplit=1)[0]
    if re.search(r"(?:되면|된다면|될\s*경우|될\s*때|되기\s*전|하기\s*전|한다면|하면|할\s*경우|할\s*때|여부|가능성|우려|위기|리스크|직전|위험|할까|될까|하나\?|되나(?:\s|[?？]|$)|(?:될|할)\s*수\s*(?:있|없))", attached):
        return "conditional"
    if re.search(r"예정|계획|목표|추진|검토|협의|논의|예고|앞두|남겨|준비|전망", attached):
        return "prospective"
    if re.search(r"(?:하지|되지|하지는|되지는)\s*않|사실.{0,6}없|사실무근|부인|아니(?:다|라고)|거짓", attached):
        return "denied"
    if re.search(r"요구|촉구|해야|하라|해라|말라", attached):
        return "requested"
    if _HISTORICAL.search(prefix) and not re.search(r"(?:이번(?:에는|엔|에)?|현재|새롭게|새로|재추진|딛고|넘어|그러나|하지만|이후|뒤\s|후\s).*$", prefix[_HISTORICAL.search(prefix).end():]):
        return "historical"
    return "asserted"


def current_transaction_claims(title: str, snippet: str = "") -> list[TransactionClaim]:
    result: list[TransactionClaim] = []
    for clause in _clauses(title) + _clauses(snippet):
        for match in _CONTRACT.finditer(clause):
            modality = _modality(clause, match.start(), match.end())
            result.append(TransactionClaim(clause, "contract", modality, modality == "asserted"))
        for match in _FAILURE.finditer(clause):
            modality = _modality(clause, match.start(), match.end())
            before = clause[max(0, match.start() - 55):match.start()]
            assessment = r"사업\s*다각화|시너지|성장\s*전략|경영\s*전략|사업\s*확장|재도약|정상화|(?:인수\s*)?실탄\s*마련|인수\s*자금\s*조달"
            if re.search(assessment, before):
                # A distinct subsequent deal clause can still fail; the last
                # grammatical subject before the outcome must be a deal.
                tail = re.split(assessment, before)[-1]
                if not _TRANSACTION.search(tail):
                    modality = "assessment"
            result.append(TransactionClaim(clause, "failure", modality, modality == "asserted"))
    return result


def pending_signing_only(title: str, snippet: str = "") -> bool:
    """Does this account anticipate signing without reporting an actual signature?"""
    text = title + " " + snippet
    if not re.search(r"인수|매각|합병|주식매매|주식양수도|영업양수도|본계약|SPA", text, re.I) or not re.search(
        r"근접|임박|초읽기|눈앞|목전|예정|계획|오는|향후|내년|추진|논의|미정|미확정|시점|시기|일정", text
    ):
        return False
    claims = [c for c in current_transaction_claims(title, snippet) if c.action == "contract"]
    return any(c.modality == "prospective" for c in claims) and not any(c.current for c in claims)


def confirmed_contract_clauses(title: str, snippet: str = "") -> list[str]:
    return list(dict.fromkeys(c.text for c in current_transaction_claims(title, snippet)
                             if c.action == "contract" and c.current))


def new_bid_after_failed_talks(title: str) -> tuple[str, str, str] | None:
    """Return the new buyer, target and current acquisition clause."""
    # In "A와 매각 협상 결렬된 B, C가 인수 검토", only A's talks failed.
    if re.search(r"(?:결렬|무산|불발)된", title):
        subsequent = re.match(
            r"^(?:\[[^]]+\]\s*)?(?P<old>[가-힣A-Za-z0-9&.]{2,30})(?:와|과)\s*"
            r"(?:매각|인수)\s*협상(?:이)?\s*(?:결렬|무산|불발)된\s+"
            r"(?P<current>(?P<target>[가-힣A-Za-z0-9&.]{2,30})\s*[,，]\s*(?P<new>[가-힣A-Za-z0-9&.]{2,30})"
            r"(?:이|가|는|은)\s+인수\s*(?:검토|추진|협상|논의|타진).*)", title,
        )
        if subsequent and subsequent["old"] != subsequent["new"]:
            return subsequent["new"], subsequent["target"], subsequent["current"]
    return None


def current_action_after_background(title: str) -> str:
    """Strip a prior failed proposal when the headline identifies a new act."""
    if bid := new_bid_after_failed_talks(title):
        return bid[2]
    merger = re.sub(r"(?:지난해|작년|과거)\s*(?:무산|불발)된\s*(합병)\s*(다시\s*추진|재추진)", r"\1 \2", title)
    if merger != title:
        return merger
    stake = re.sub(r"합병\s*검토\s*요구\s*철회\s*(?:[한두세네]|\d+)\s*(?:달|개월)\s*만에\s*(?=.{1,45}지분.{0,25}매각)", "", title)
    return stake if stake != title else ""


def current_disposal_parties(title: str) -> tuple[str, str] | None:
    if "철회" not in title:
        return None
    current = current_action_after_background(title)
    match = re.fullmatch(r"([가-힣A-Za-z0-9&.]{2,30})\s*[,，]\s*([가-힣A-Za-z0-9&.]{2,30})\s+"
                         r"지분\s+[\d,.]+\s*억\s*원(?:에|어치)?\s*(?:매각|처분)", current)
    if match and match[1] != match[2]:
        return match[1], match[2]
    return None


_FAILURE_REBUTTAL = re.compile(
    r"(?:매각|인수|합병|거래|협상)(?:협상)?(?:이|가|은|는)?(?:불발|무산|결렬)"
    r"(?:됐다는|됐단|되었다는)?(?:설|보도|주장|소식)?(?:을|를|은|는|이|가|에)?"
    r"(?:정면|전면|공식)?(?:아냐|아니다|아니라고|아니라며|사실(?:이)?아니[다라]|사실무근|부인|반박)"
)


def is_deal_failure_rebuttal(title: str) -> bool:
    """A denial of the reported collapse is not a denial of the transaction."""
    if not any(term in title for term in ("불발", "무산", "결렬")):
        return False
    dense = re.sub(r"""[\s"'‘’“”]""", "", title)
    match = _FAILURE_REBUTTAL.search(dense)
    if not match or re.match(r"하지않|안해|도못|하지못|요구|촉구|해야|여부|할까", dense[match.end():]):
        return False
    # Never erase a separate outcome, such as "무산설 부인했지만 결국 계약 해지".
    rest = dense[:match.start()] + dense[match.end():]
    return not (_FAILURE.search(rest) or _CONTRACT.search(rest)
                or re.search(r"지난해|과거|완료|종결|[?？]", rest))


def merger_withdrawal_demand(title: str, snippet: str = "") -> bool:
    """An activist can call for an end to merger talks without ending them."""
    if "합병" not in title or re.search(
        r"계약|(?:철회|중단)(?:했|됐|하기로)|결정|확정|무산|완료|종결|가결|부결|승인|결의|백지화했", title
    ):
        return False
    if re.search(r"합병\s*(?:검토|추진|계획|논의)?\s*(?:즉각\s*)?(?:철회|중단)(?:를|을)?\s*"
                 r"(?:하라|해야|촉구|요구|요청|주장)", title):
        return True
    # A quotation with no verb is ambiguous for the issuer. Only treat
    # named third-party speakers as demands. Check the lead when available.
    return bool(re.search(
        r"""(?:도당|시당|정당|노조|노동조합|시의회|도의회|시민단체)\s*[,，]?\s*["“‘']"""
        r"""[^"”’']{1,36}합병\s*(?:검토|추진|계획|논의)?\s*(?:철회|중단)["”’']\s*$""", title)
        and (not snippet or re.search(
            r"합병[^.!?…|]{0,32}(?:철회|중단)(?:하라|해야|를?\s*(?:촉구|요구|요청))", snippet)))


def failure_is_transaction_outcome(title: str, snippet: str = "") -> bool:
    from newsclipper.event_semantics import has_rejected_transaction_application, has_invalidated_transaction_ruling

    title = current_action_after_background(title) or title
    if is_deal_failure_rebuttal(title) or merger_withdrawal_demand(title, snippet):
        return False
    if re.search(r"(?:연내|올해|연말|금년|이달|이번\s*달|연중)\s*(?:매각|인수|거래|종결|딜|합병)?\s*(?:은|도)?\s*(?:무산|불발|물\s*건너|어려워)", title):
        # 12/01 "상상인저축은행, 연내 매각 무산": the deal missed this year,
        # while the filing moved closing to 12/31 and the buyer keeps
        # negotiating. A missed deadline is a delay, not a terminated deal.
        return False
    if has_rejected_transaction_application(title) or has_invalidated_transaction_ruling(title):
        return True
    if is_bidder_withdrawal(title):
        return True
    for claim in current_transaction_claims(title, snippet):
        if claim.action == "failure" and claim.current and _TRANSACTION.search(claim.text):
            return True
    return False


def withdrawal_terminates_contract(title: str) -> bool:
    """An explicit contract termination belongs to the existing purchase."""
    if "계약" not in title:
        return False
    match = re.search(
        r"인수(?:를)?\s*(?:(?:최종|공식|전격)\s*)?(?:포기|철회|중단)"
        r"[\s,…⋯.·]*(?:본|주식\s*(?:매매|양수도)\s*|인수\s*)?"
        r"(?P<termination>계약\s*(?:해제|해지|파기))", title,
    )
    return bool(match and _modality(title, *match.span("termination")) == "asserted")


def is_bidder_withdrawal(title: str, snippet: str = "") -> bool:
    """A reported bidder exit, including a decision to end acquisition review."""
    if withdrawal_terminates_contract(title or ""):
        return False
    main = re.split(r"[…⋯]|\.{2,}", str(title or ""), maxsplit=1)[0]
    match = re.search(
        r"인수(?:전)?(?:\s*(?:참여|추진|검토(?:했다가)?|계획|의향|재도전도?))?(?:에서|서|을|를)?\s*"
        r"(?:안\s*(?:한다|하기로|하겠다)|않기로|하지\s*않기로|"
        r"(?:(?:최종|공식|전격)\s*)?(?:철회|중단|포기|철수|이탈)|(?:최종\s*)?접(?:었|는다)|손\s*뗐|발(?:을)?\s*(?:뺀|뺐)|없던\s*일로)", main,
    )
    if match and re.match(r"(?:설|하라|하나|할까|\s*(?:설|압박|관측|시\b|의혹|가능|요구|전망|[?？]))", main[match.end():]):
        return False
    return bool(match and _modality(main, match.start(), match.end()) == "asserted")


def is_fundraising_process_headline(title: str) -> bool:
    """A target or active fundraising effort is not an achieved round."""
    headline = str(title or "").lower()
    for clause in re.split(r"[…⋯]|\.{2,}|[;|]", headline):
        match = re.search(
            r"(?:투자\s*유치|자금\s*조달|펀딩)(?:에|를|는)?\s*"
            r"(?:추진|목표|계획|예정|나선|나서|나섰|속도\s*낸|속도(?:를)?\s*내|착수|준비|모색)",
            clause,
        )
        if match and not re.search(r"(?:유치|조달)\s*(?:완료|성공|마무리|했다)", clause[:match.start()]):
            return True
    return False


def has_only_background_failure(text: str) -> bool:
    claims = [c for c in current_transaction_claims(text) if c.action == "failure"]
    return bool(claims) and all(c.modality in {"assessment", "historical"} for c in claims)


def has_only_conditional_failure(text: str) -> bool:
    claims = [c for c in current_transaction_claims(text) if c.action == "failure"]
    return bool(claims) and all(c.modality == "conditional" for c in claims)


def headline_is_operational_investment(title: str, snippet: str = "") -> bool:
    """An expansion headline cannot reuse an older acquisition as its event."""
    headline = str(title or "").lower()
    if re.search(r"투자\s*유치|시리즈\s*[a-e]|시드\s*투자", headline):
        return False
    main = re.split(r"[…]|\.{2,}", headline, maxsplit=1)[0]
    if _TRANSACTION.search(main):
        return False
    operational = bool(re.search(
        r"(?:ccl|설비|공장|생산\s*능력|증설|연구\s*개발|r&d|데이터센터).{0,28}"
        r"(?:\d[\d,.]*\s*(?:조|억|만)|투자|확대|증설)|"
        r"(?:\d[\d,.]*\s*(?:조|억|만)).{0,18}(?:설비|증설|생산\s*능력)", main,
    ))
    if not operational:
        return False
    # A genuinely announced acquisition in a second clause remains useful.
    remainder = headline[len(main):]
    return not re.search(r"(?:인수|매각|합병).{0,12}(?:계약\s*체결|완료|추진|결정)", remainder)


def is_project_finance_fundraising(title: str, snippet: str = "") -> bool:
    headline = str(title or "").lower()
    text = f"{headline} {snippet}".lower()
    if not re.search(r"투자\s*유치|자금\s*조달|펀딩", headline):
        return False
    if not re.search(r"데이터센터|발전소|물류센터|프로젝트|인프라|팩토리", headline):
        return False
    if re.search(r"스타트업|시리즈\s*[a-e]|시드\s*투자|지분\s*(?:투자|취득|인수)|소수\s*지분", headline):
        return False
    return bool(re.search(r"대형\s*은행|대주단|인프라\s*금융|프로젝트\s*파이낸싱|(?<![a-z])pf(?![a-z])|대출|차입", text))


def is_support_selection_with_past_funding(title: str, snippet: str = "") -> bool:
    """A grant/program selection is distinct from the earlier seed round."""
    headline = str(title or "").lower()
    if not re.search(r"프리\s*팁스|pre[-\s]*tips|팁스|(?<![a-z])tips(?![a-z])|lips|지원\s*사업", headline):
        return False
    if not re.search(r"선정|합격|지원\s*대상", headline):
        return False
    current_part = re.split(r"이후|이어|바탕으로|힘입어|거쳐", headline)[-1]
    actual_raise = re.search(r"(?:\d[\d,.]*\s*(?:억|만|조)\s*원|시리즈\s*[a-e]|시드).{0,12}투자\s*(?:유치|완료|확보)", current_part)
    return not bool(actual_raise)
