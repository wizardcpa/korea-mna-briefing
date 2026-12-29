from __future__ import annotations
from newsclipper.amounts import iter_foreign_currency_amounts, iter_korean_won_amounts


from newsclipper import regex as re
from datetime import datetime


def compact_event_text(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def minority_sale_subject(title: str) -> str:
    match = re.match(r"^(?:\[[^\]]+\]\s*)?(?:['‘“][^'’”]+['’”]\s*)?"
                     r"([가-힣A-Za-z0-9&]{2,40})\s*[,，]?\s*소수\s*지분(?:이|을)?\s*(?:매각|매물)", title)
    return match[1] if match else ""


def minority_sale_proposal_adviser(title: str, snippet: str) -> str:
    """Bind a named adviser and current inbound proposals to the target."""
    issuer = minority_sale_subject(title)
    if not issuer:
        return ""
    for clause in re.split(r"[.!?…|]", snippet):
        if re.search(r"지난해|당시|과거|예정|가능성|계획|부인|않았|않고", clause):
            continue
        match = re.search(r"([가-힣A-Za-z0-9&]{2,40})(?:를|을)\s*매각\s*주관사로\s*(?:두고|선정해)"
                          rf"[^.!?…|]{{0,80}}{re.escape(issuer)}\s*지분\s*거래\s*(?:제안|방안)(?:을|를)?\s*"
                          r"(?:받아\s*보고\s*있|접수하고\s*있|접수했)", clause)
        if match:
            return match[1]
    return ""


def has_rejected_transaction_application(title: str) -> bool:
    """A rejected acquisition application differs from a rejected challenge.

    Bind the ruling to the application for the deal itself. A shareholder's
    injunction or invalidity lawsuit cannot satisfy this local grammar.
    """
    from newsclipper.taxonomy import transaction_claim_context

    dense = compact_event_text(title)
    pattern = (
        r"(?:인수|매각|합병|기업결합)(?:승인|허가|인가)?"
        r"(?:신청|신고|승인안|심사)(?:을|를|이|가|은|는)?"
        r"(?:최종|전부|모두)?(?:기각|각하|불허)"
    )
    for match in re.finditer(pattern, dense):
        if transaction_claim_context(dense, match.start(), match.end()) != "current":
            continue
        tail = dense[match.end():]
        if re.match(r"(?:은|는|이|가)?(?:가능성|우려|전망|예상|예정|될까|될수|않|안|아니|여부|[?？])", tail):
            continue
        if re.match(r"(?:결정|처분)?(?:을|를)?취소(?:소송|청구|요구|신청)", tail):
            continue
        return True
    return False


def has_invalidated_transaction_ruling(title: str) -> bool:
    """An actual transaction-nullity ruling, not an invalidity claim."""
    from newsclipper.taxonomy import transaction_claim_context

    dense = compact_event_text(title)
    for match in re.finditer(
        r"(?:인수|매각|합병|거래)(?:계약)?(?:이|가|은|는)?"
        r"(?:무효|취소)(?:라는)?(?:판결|확정)", dense,
    ):
        if transaction_claim_context(dense, match.start(), match.end()) != "current":
            continue
        if re.match(r"(?:을|를)?(?:파기|뒤집|취소(?:소송|청구|요구|신청))", dense[match.end():]):
            continue
        return True
    return False


def has_cleared_transaction_challenge(title: str, snippet: str = "") -> bool:
    """A current dismissed challenge clears a deal obstacle, not the deal.

    Only the headline supplies this milestone. A pending deal must not borrow
    an old or unrelated lawsuit outcome from a search snippet.
    """
    from newsclipper.taxonomy import transaction_claim_context

    clauses = re.split(r"[…⋯]|\.{2,}|[;|]", compact_event_text(title))
    primary = clauses[0]
    if not re.search(r"인수|매각|합병|거래|공개매수", primary):
        return False
    # A procedural continuation shares the leading deal; a newly named deal
    # in a later clause must establish its own event rather than donate facts.
    scoped = primary + "…" + "…".join(
        clause for clause in clauses[1:]
        if re.match(r"(?:(?:\d+대|소액|기존)?주주|법원|재판부|가처분|소송)", clause)
    )
    if re.search(r"(?:가처분|기각|무효판결)(?:결정)?취소(?:소송|청구)", scoped):
        return False
    removal = bool(re.search(r"(?:걸림돌|불확실성|장애물).{0,12}(?:제거|해소)", primary))
    pattern = (
        r"(?:(?:금지|정지|중지)가처분(?:신청)?|(?:무효|취소)(?:청구)?소송|무효청구소송)"
        r"[^…|;]{0,15}(?:기각|각하)"
    )
    if removal:
        pattern = r"(?:가처분|소송)(?:신청)?[^…|;]{0,15}(?:기각|각하)"
    for match in re.finditer(pattern, scoped):
        if transaction_claim_context(scoped, match.start(), match.end()) == "current":
            return True
    return False


def is_unconfirmed_transaction_headline(title: str) -> bool:
    """An issuer's denial of a decision must not match bare ``확정``."""
    dense = compact_event_text(title)
    if not re.search(r"인수|매각|합병|공개매수|지분.{0,8}처분", dense):
        return False
    # A firm contract with an undecided price/timetable is still a contract.
    if re.search(r"(?:인수|매각|합병|주식양수도)계약(?:을)?(?:체결|맺)|(?:인수|매각|합병)(?:완료|종결)", dense):
        return False
    return bool(re.search(
        r"(?:확정|결정)(?:된|한|된바|한바)?(?:것|사항|내용|바)?(?:은|이|는)?(?:없|않)|"
        r"정해진(?:것|사항)(?:은|이)?없|아직미확정", dense
    ))


def is_business_dispute_without_current_deal(title: str, snippet: str = "") -> bool:
    """A technology/label dispute does not itself announce a share sale."""
    dense = compact_event_text(title)
    dispute = bool(
        re.search(r"기술.{0,6}(?:탈취|유출).{0,12}(?:의혹|분쟁|논란)|(?:탈취|유출)의혹", dense)
        or (re.search(r"레이블|소속사", dense) and re.search(r"갈등|분쟁|족쇄", dense))
        or (re.search(r"(?:인수|매각).{0,24}(?:도왔|개입|조력|관여)", dense)
            and re.search(r"의혹|주장|반박|허위|사실무근|정정보도", dense)
            and not re.search(r"(?:경찰|검찰|법원|국회)(?:에)?출석|압수수색|수사착수|기소|선고", dense))
    )
    if not dispute:
        return False
    current_action = (
        r"(?:인수|매각|합병|지분처분|주식양수도)(?:계약)?(?:을|를)?"
        r"(?:체결|맺|완료|종결|철회|취소|무산|추진|검토|착수|개시|결정)|"
        r"(?:매각|인수)(?:절차|협상)(?:를)?(?:개시|착수)|"
        r"본입찰|예비입찰|우선협상대상자"
    )
    if re.search(current_action, dense):
        return False
    # Preserve an explicit new transaction in the lead. Historical IPO
    # promises and old acquisitions in background cannot meet this guard.
    for clause in re.split(r"\s*[|]\s*|(?<=[.!?])\s+", snippet):
        if re.search(r"이번|이날|이달|최근|새로|금일", clause) and re.search(current_action, compact_event_text(clause)):
            if not re.search(r"과거|당시|했던|앞서|전제로|\d+년\s*전", clause):
                return False
    return True


def is_investment_recommendation_article(title: str, snippet: str = "") -> bool:
    """A broker withdrawing a buy rating does not cancel the acquisition."""
    from newsclipper.taxonomy import is_active_samsung_sdi_display_stake_sale

    # Preserve the existing, identity-bound sale-process exception. It checks
    # the seller/target and a live process, and rejects an old completed sale.
    # A mere target-price note or the UBS advisory/rating story does not pass.
    if is_active_samsung_sdi_display_stake_sale(title, snippet):
        return False
    headline = re.sub(r"^(?:\s*\[[^]]+\])+\s*", "", str(title or ""))
    dense = compact_event_text(headline)
    # A current transaction assertion outside the series badge wins.
    if re.search(r"(?:인수|매각|합병|주식양수도)(?:계약)?(?:을|를)?(?:체결|완료|종결|철회|취소|무산|해지|추진|검토|승인|본입찰)", dense):
        return False
    rating = r"투자의견|목표주가|목표가|적정주가|적정가|매수의견|매수['’\"”]?철회|중립으로하향"
    if re.search(rating, dense):
        return True
    # The provider may truncate precisely before the recommendation wording.
    return bool(
        re.search(r"\.\.\.|…|⋯", headline)
        and re.match(r"\s*(?:[A-Za-z]{2,12}|[가-힣]{1,12}증권)\s*[,，]", headline)
        and re.search(rating, compact_event_text(snippet))
    )


def is_transaction_education_event(title: str) -> bool:
    dense = compact_event_text(title)
    if re.search(r"(?:직원|임직원|주주)(?:대상)?설명회", dense) and re.search(r"인수|매각|합병", dense):
        # An employee/shareholder briefing is part of the named live process,
        # not a seminar selling general M&A education.
        return False
    # A concrete new agreement announced at an event remains a transaction.
    if re.search(
        r"(?:인수|매각|합병|주식양수도)계약(?:을|를)?(?:체결|맺)"
        r"|(?:인수|매각|합병)(?:을|를)?(?:완료|종결|공식발표)"
        r"|투자(?:를)?유치(?:했다|완료|성공)",
        dense,
    ):
        return False
    opening = re.search(r"개최|개막|연다|열린다|마련|참가자모집|수강생모집", dense)
    event = re.search(r"세미나|설명회|강연|교육|포럼|워크숍|교류회|간담회|컨퍼런스|심포지엄", dense)
    # The activity, rather than just an event-name dictionary, establishes
    # that generic transactions are the subject taught/shared, not new deals.
    knowledge_activity = re.search(
        r"(?:인수|매각|합병|m&a|투자유치|기술이전).{0,18}"
        r"(?:전략|사례|경험|기법|실무|노하우).{0,14}(?:공유|소개|발표|강의|논의)",
        dense,
    )
    if not opening or not (event or knowledge_activity):
        return False
    return True


def is_operating_contract(title: str, snippet: str = "") -> bool:
    """The contracted work is development, construction or supply of a product."""
    if re.search(
        r"경영권|지분|주식|영업\s*양[수도]|사업권|인수|매각|합병|공개\s*매수|투자(?:를)?\s*유치|"
        r"유상\s*증자|상장\s*(?:예심|예비심사|신청|승인)|\bIPO\b", title, re.I,
    ):
        return False
    if re.search(r"(?:개발|제작|건조|공급|납품|구축)\s*(?:사업\s*)?['’”\"]?\s*(?:본\s*)?계약", title):
        return True
    # Engineering/construction contracts specify the work, not a change of
    # ownership. Require a project object or an explicit procurement method.
    if re.search(r"(?:(?<![가-힣])플랜트|LNG\s*다운스트림|시설\s*공사|\b(?:EPC|EPCIC|EPSCC))"
                 r"(?:\s*(?:건설|시공|도급|사업|프로젝트))?\s*(?:본\s*)?계약", title, re.I):
        return True
    # Some headlines only announce development; require the snippet to tie
    # the procurement milestone to that work, rather than another contract.
    return bool(
        re.search(r"(?:개발|제작|건조|구축)(?:한다|키로)\s*$", title)
        and re.search(r"(?:개발|제작|건조|구축)\s*사업(?:의|에)?\s*(?:우선\s*협상|입찰|수주)", snippet)
    )


def is_funding_program_cumulative_result(title: str, snippet: str = "") -> bool:
    dense = compact_event_text(title)
    # Cohort numbers describe the programme only when the amount follows
    # directly and the article identifies multiple beneficiaries.
    if (re.search(r"\d+기[,，]?(?:누적|총)?[\d,.]+억(?:원)?(?:규모)?투자유치", dense)
            and re.search(r"참여\s*기업|입주\s*기업|보육\s*기업|선발\s*기업|\d+개사", snippet)
            and re.search(r"프로그램|육성|지원|액셀러레이터|데모데이", title + " " + snippet)):
        return True
    # Counted beneficiaries followed by aggregate operating/funding metrics
    # describe the programme. An intervening company name scopes the amount
    # to that company instead.
    cohort = re.search(r"\d+개(?:사|기업|팀)(?:를|을)?(?:육성|지원|보육)[…⋯.,·ㆍ:]+(.+)", dense)
    if cohort:
        metric = r"(?:투자유치|매출액?|고용|일자리)"
        amount = r"[\d,.]+(?:조|억|만)(?:원)?|[\d,]+(?:명|건|개)"
        metric_value = rf"(?:총|누적|신규|합계)?(?:{metric}(?:총|누적|합계)?(?:{amount})|(?:{amount}){metric})(?:달성|창출|기록)?"
        fields = re.split(r"[·ㆍ,/…⋯]|및", cohort[1])
        if "투자유치" in cohort[1] and all(re.fullmatch(metric_value, field) for field in fields):
            return True
    if (re.search(r"(?:클러스터|창업단지|창업캠퍼스)[,，]?(?:총|올해|누적)?[\d,.]+억(?:원)?(?:이상|규모)?투자유치", dense)
            and re.search(r"\d+\s*개\s*(?:거점|사|기업)|참여\s*기업|입주\s*기업|기업지원센터", snippet)):
        return True
    # 12/01 "제주 청년창업기업 6곳 투자유치… 4년간 누적 51억원": a programme's
    # count of companies and multi-year total, not one company's round.
    if (re.search(r"\d+(?:곳|개사|개기업|개팀|개社)", dense) and "투자유치" in dense
            and re.search(r"\d+년간|누적|성과", dense)):
        return True
    # 12/09 "UNIST 지원 스타트업 15곳, 두 달간 50억원 투자 유치", "UNIST가 키운
    # 스타트업 15곳, 두달 새 50억원", "UNIST 지원 스타트업, 두달새 50억": a
    # counted or supported group of start-ups is a programme total.
    if "투자유치" in dense and (
        re.search(r"(?:스타트업|기업|벤처)(?:들)?\d+(?:곳|개사|개기업|개팀|개)(?!으로부터|로부터|에서|서)", dense)
        or re.search(r"(?:지원|육성|보육|입주|산하|참여|선정|졸업|키운|발굴한)(?:스타트업|벤처)(?:들)?"
                     r"[,，]?(?:이|은|는|의|가)?(?:[가-힣\d]{0,6}(?:새|간|만|동안))?(?:올해|누적|총)?"
                     r"[\d,.]+(?:조|억)(?:원)?(?:규모)?투자(?:를)?유치", dense)
    ):
        return True
    # 12/03 "김해의생명산업진흥원 보육기업, 올해 투자유치 실적 107억 원",
    # "산업은행, 벤처플랫폼 투자유치 3823억", "V:Launch 48개사 3823억 투자 유치":
    # an agency's portfolio total, counted across many companies.
    if "투자유치" in dense and (
        # The group itself raised money ("보육기업, 올해 … 107억", "산하기업
        # 107억"), not one named member ("지원기업 (주)오너브, 62억").
        re.search(r"(?:보육|산하|입주|지원|육성|참여|선정|졸업)기업(?:들)?(?:[,，]|이|은|는|의)?(?:올해|누적|총|\d)", dense)
        or re.search(r"투자유치\s*실적|\d+(?:곳|개사|개기업|개팀)\s*[\d,.]+\s*(?:조|억)", dense)
        or re.search(r"(?:진흥원|센터|재단|협회|산업은행|기술보증기금|신용보증기금|벤처플랫폼|플랫폼)\s*(?:의|,)?\s*.{0,24}투자유치\s*[\d,.]+\s*(?:조|억)", dense)
    ):
        return True
    return bool(
        re.search(r"누적.{0,8}투자유치|누적.{0,15}(?:억원|조원).{0,8}투자유치", dense)
        and re.search(r"\d+개(?:팀|기업|사)|\d+년간|창업지원|성과공유|캠프|프로그램", dense)
        and not re.search(r"(?:이번|신규|시리즈[a-f]|브릿지|브리지|시드).{0,20}투자유치", dense)
    )


def is_investment_fund_raising(title: str, snippet: str = "") -> bool:
    headline = compact_event_text(title)
    if is_named_acquisition_financing_headline(title):
        # A fund close can be the current financing update of a named live
        # acquisition. Keep that deal link without treating fund size as price.
        return False
    if re.search(r"펀드(?:로부터|에서).{0,25}투자(?:를)?유치", headline):
        return False
    if re.search(r"(?:시리즈[a-f]|브릿지|브리지|시드).{0,20}투자유치", headline):
        return False
    if re.search(r"펀드.{0,20}(?:결성|조성|모집|클로징)|펀드레이징", headline):
        # A company receiving a fund's investment is a separate current event.
        return not re.search(r"펀드(?:로부터|에서).{0,25}투자(?:를)?유치", headline)
    return bool(
        re.search(r"투자유치|자금조달", headline)
        and re.search(r"(?:투자자|출자자|기관|lp)(?:들)?(?:로부터|에게)", headline)
        and re.search(r"(?:새|신규|인수를위한|투자를위한)펀드.{0,6}(?:조성|결성)|자금.{0,35}펀드(?:를)?조성", compact_event_text(snippet))
    )


def is_named_acquisition_financing_headline(title: str) -> bool:
    """Require the current headline, not an old portfolio name in a snippet."""
    target_pattern = re.compile(
        r"(?:^|[,，:;…⋯!?]|\.{3})\s*[\"'‘’“”]?"
        r"(?P<target>[가-힣a-z0-9&.㈜-]{2,40})[\"'‘’“”]?\s+"
        r"(?:경영권\s*)?인수(?:전)?\s*"
        r"(?:에\s*(?:투입|사용)|(?:재원|자금)\s*(?:확보|마련))"
        r"(?!했|됐|했던|된|하던|한\s*바)",
        flags=re.IGNORECASE,
    )
    generic = re.compile(
        r"(?:(?:유망|국내외|국내|해외|글로벌|중소|대형|ai|인공지능|로봇|테크|바이오|게임|플랫폼)*)"
        r"(?:기업|회사|업체|스타트업|자회사|계열사|사업부|사업부문)",
        flags=re.IGNORECASE,
    )
    return any(not generic.fullmatch(match['target']) for match in target_pattern.finditer(str(title or '')))


def _tender_headline_issuer(title: str) -> str:
    match = re.match(
        r"^\s*(?:\[[^\]]+\]\s*)*[\"'‘“]?([가-힣A-Za-z0-9&.-]+)"
        r"(?:\s*[,，]|\s+(?=\d[\d,.]*\s*(?:조|억|만)(?:\s*원)?\s*공개\s*매수))",
        title,
    )
    return match.group(1) if match else ""


def self_tender_issuer(title: str, snippet: str = "") -> str:
    """Return the locally bound issuer only for a verified own-share offer."""
    return _tender_headline_issuer(title) if is_self_tender_offer(title, snippet) else ""


def is_self_tender_offer(title: str, snippet: str = "") -> bool:
    headline = compact_event_text(title)
    if "공개매수" not in headline:
        return False
    if is_owner_stake_tender_offer(title, snippet):
        # Journalists also call a director's personal purchases "자사주";
        # that does not make the issuer the buyer of its own shares.
        return False
    if re.search(r"경영권인수|적대적인수", headline) or _has_external_tender_target(title):
        return False
    own = r"(?:자사주|자기주식|(?:자사|당사|자기)(?:의)?(?:발행)?(?:주식|보통주))"
    action = r"(?:공개매수|재매입)"
    pattern = rf"{own}.{{0,32}}{action}|{action}.{{0,40}}{own}.{{0,24}}(?:취득|매입|소각|재매입)"
    issuer = _tender_headline_issuer(title)
    other_issuer = re.search(
        r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&.-]+?)(?:은|는|이|가|의)\s+"
        r"(?:자사주|자기주식)", title,
    )
    has_other_issuer = bool(
        issuer and other_issuer
        and other_issuer.group(1) not in {"기존", "현재", "당사", "자사", "자기"}
        and compact_event_text(issuer) != compact_event_text(other_issuer.group(1))
    )
    if re.search(pattern, headline) and not has_other_issuer:
        return True
    # An abbreviated headline can put the purpose only in the lead. Bind
    # that evidence to the issuer, not another company's background buyback.
    for clause in re.split(r"[。|]|(?<=[.!?])\s+", snippet):
        dense = compact_event_text(clause)
        if issuer and re.search(
            re.escape(compact_event_text(issuer))
            + rf"(?:의)?(?:이번)?공개매수(?:는|가)(?:회사|당사)(?:가|는){own}",
            dense,
        ):
            # Even a search snippet clipped immediately after "자기주식을"
            # explicitly binds this issuer's tender to its own shares.
            return True
        if not re.search(pattern, dense):
            continue
        if issuer and compact_event_text(issuer) not in dense:
            # Generic subject continuations are allowed; an explicit other
            # company as the subject cannot provide this issuer's own-share fact.
            if re.match(r"\s*[가-힣A-Za-z0-9&.-]{2,}(?:은|는|이|가)\s+", clause):
                continue
        return True
    return False


def _has_external_tender_target(title: str) -> bool:
    """A named other issuer wins over the buyer's background cancellation."""
    body = re.split(r"[,，]", title, maxsplit=1)
    if len(body) < 2:
        return False
    issuer = compact_event_text(re.sub(r"^\s*(?:\[[^\]]+\]\s*)*", "", body[0]))
    before = re.split(r"공개\s*매수", body[1], maxsplit=1)[0]
    if not before or len(before) == len(body[1]):
        return False
    generic = {"자사주", "자기주식", "자사", "자기", "당사", "보통주", "주식", "지분",
               "발행주식", "현금", "최대", "기존", "전량", "규모", "소각", "보유"}
    # Only the clause immediately preceding the tender can name its target.
    clause = re.sub(r"[\"'‘’“”]", "", re.split(r"…|⋯|\.{3}|[;]", before)[-1])
    named_securities = re.search(
        r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z][가-힣A-Za-z0-9&.-]{1,30})\s+(?:주식|보통주)[·ㆍ와과및 ]+(?:워런트|신주인수권)",
        clause,
    )
    if named_securities:
        name = named_securities.group(1).removesuffix("의")
        if name not in generic and compact_event_text(name) != issuer:
            return True
    for match in re.finditer(
        r"(?<![가-힣A-Za-z0-9])(?P<name>[가-힣A-Za-z][가-힣A-Za-z0-9&.-]{1,30})(?:의)?\s+"
        r"(?:(?:지분|주식|보통주)(?:을|를)?\s*(?:\d[\d,.]*\s*%\s*)?"
        r"|(?:발행\s*주식)\s*|(?:\d[\d,.]*\s*(?:조|억|만)?\s*원(?:에|어치)?\s*)|(?:에\s*대한\s*))?$",
        clause,
    ):
        name = match.group("name")
        if name not in generic and compact_event_text(name) != issuer:
            return True
    return False


def has_ambiguous_rejected_bid_and_tender(title: str, snippet: str = "") -> bool:
    dense = compact_event_text(title)
    return bool(
        (
            re.search(r"인수제안(?:을)?거절.{0,40}공개매수", dense)
            or (
                re.search(r"(?:주식|보통주).{0,12}(?:워런트|신주인수권).{0,40}공개매수", dense)
                and not _has_external_tender_target(title)
                and not re.search(r"경영권인수|적대적인수", dense)
            )
        )
        and not is_self_tender_offer(title, snippet)
    )


def is_owner_stake_tender_offer(title: str, snippet: str = "") -> bool:
    from newsclipper.company_extractor import personal_stake_transaction_parties

    headline = compact_event_text(title)
    text = compact_event_text(title + " " + snippet)
    if "공개매수" not in text or not re.search(r"지분|공개매수", headline):
        return False
    # Use the same role-bound issuer/person evidence as event identity.
    if not personal_stake_transaction_parties(title, snippet):
        return False
    if re.search(r"적대적|경영권인수|경영권매각|경영권분쟁|외부인수|상장폐지", headline):
        return False
    return True


def is_fund_closing_context(value: str) -> bool:
    """Return whether ``closing`` refers to a fund raise, not a deal close."""

    compact = compact_event_text(value)
    if "클로징" not in compact and not re.search(r"\bfundclos(?:e|ing)\b", compact):
        return False
    return bool(
        re.search(
            r"(?:블라인드)?펀드(?:레이징)?.{0,40}클로징"
            r"|클로징.{0,40}(?:블라인드)?펀드(?:레이징)?"
            r"|\bfund.{0,20}clos(?:e|ing)\b",
            compact,
            flags=re.IGNORECASE,
        )
    )


def has_explicit_transaction_price_context(value: str) -> bool:
    """Return whether text directly labels an amount as the deal price."""

    compact = compact_event_text(value)
    return bool(
        re.search(
            r"(?:거래대금|거래금액|매매대금|양수도대금|양수가액|양도가액|"
            r"인수대금|매각대금|인수가|매각가|공개매수가|주당)"
            r".{0,18}\d"
            r"|\d[\d,.]*(?:조|억|만|천|백)?원(?:에|으로)(?:인수|매각|양수|양도)",
            compact,
            flags=re.IGNORECASE,
        )
    )


def amount_is_share_cancellation(value: str, start: int, end: int) -> bool:
    """Bind a cancellation/reduction amount to its own nearby clause.

    A share cancellation can prepare a sale, but its book amount is not the
    sale consideration.  Inspect each amount separately so a genuine price
    in the same headline survives alongside the capital action.
    """

    text = str(value or "")
    before = text[max(0, start - 48):start]
    after = text[end:min(len(text), end + 48)]
    # An explicit price immediately introducing this amount, or the amount
    # directly qualifying an acquisition, has a different role even when
    # another clause discusses cancelling shares.
    if re.search(
        r"(?:거래|매매|양수도|양수|양도|인수|매각)\s*(?:대금|금액|가액|가)"
        r"\s*(?:은|는|이|가|약|총|:)?\s*$",
        before,
    ) or re.match(r"\s*(?:에|으로)\s*(?:인수|매각|양수|양도)", after):
        return False

    # Do not cross another amount: ``소각 후 매각대금 500억원`` and a
    # later, separate sale price must not inherit the cancellation role.
    before = re.split(r"[\d…;|!?]|\.(?!\d)", before)[-1]
    after = re.split(r"[\d…;|!?]|\.(?!\d)", after)[0]
    cancellation_label = (
        r"(?:소각\s*(?:금액|규모|가액|액)|감자\s*(?:금액|규모|액)|"
        r"(?:자사주|자기주식|보통주|주식|지분|자본금)\s*(?:전량\s*)?(?:소각|감자))"
    )
    if re.search(
        cancellation_label + r"\s*(?:은|는|이|가|:)?\s*(?:약|총|무려)?\s*$",
        before,
    ):
        return True

    if re.match(
        r"[\s\"'‘’“”]*(?:어치|규모(?:의)?|상당(?:의)?|의)?\s*"
        r"(?:자사주|자기\s*주식|보통주(?:\s*지분)?|주식|지분|자본금)"
        r"\s*(?:이|가|은|는|을|를)?\s*(?:과\s*주주로서의\s*권리를\s*)?"
        r"(?:전량|모두|전액)?\s*(?:사라(?:진|졌)|소멸|잃(?:었|은))",
        after,
    ):
        # A written-off equity value, including a historical acquisition
        # investment whose shares/rights were lost, is not a new sale price.
        # Require the loss to describe this amount's shares directly; general
        # operating losses or a different transaction remain separate.
        return True

    return bool(re.match(
        r"[\s\"'‘’“”]*(?:어치|규모(?:의)?|상당(?:의)?|의)?\s*"
        r"(?:(?:자사주|자기\s*주식|보통주|주식|지분|자본금)[\s\"'‘’“”]*(?:을|를)?)?\s*"
        r"(?:전량|모두|전액)?\s*(?:을|를)?\s*"
        r"(?:소각|감자)(?=$|[\s\"'‘’“”.,…·:;!?]|한|하|했|해|후|결정|완료|추진|예정)",
        after,
    ))


def has_non_transaction_amount_context(
    value: str,
    *,
    amount_span: tuple[int, int] | None = None,
) -> bool:
    """Return whether a nearby amount describes financing or another metric."""

    if amount_span is not None and amount_is_share_cancellation(value, *amount_span):
        return True
    if amount_span is None:
        amounts = [*iter_korean_won_amounts(value), *iter_foreign_currency_amounts(value)]
        if amounts and all(amount_is_share_cancellation(value, amount.start, amount.end) for amount in amounts):
            return True
    if has_explicit_transaction_price_context(value):
        return False
    compact = compact_event_text(value)
    if any(
        term in compact
        for term in (
            "펀드클로징",
            "펀드결성",
            "펀드규모",
            "펀드레이징",
            "재무벽",
            "재무부담",
            "자금부담",
            "인수재원",
            "인수금융",
            "인수실탄",
            "매각실탄",
            "이혼자금",
            "재산분할",
            "위자료",
            "개인자금",
            "상속세",
            "증여세",
            "대출",
            "차입",
            "브릿지론",
            "담보대출",
            "기업가치",
            "몸값",
            "희망가",
            "예상가",
            "시장추정",
            "거론",
            "비싸다",
            "통할까",
            "가격부담",
            "평가차익",
            "평가이익",
            "과징금",
            "배당",
            "장기자금",
        )
    ) or bool(re.search(r"\d+호펀드", compact)):
        return True

    # Amounts in an M&A-adjacent article are often operating metrics rather
    # than consideration.  Keep this scoped to an amount and an explicit
    # metric label so company names such as ``자산운용`` do not accidentally
    # hide a genuine acquisition price.
    metric = (
        r"(?:총자산|자산규모|운용자산|영업손실|영업이익|순손실|순이익|"
        r"매출액?|플랫폼거래액|누적거래액|연간거래액|총거래액|gmv|"
        r"선수영입예산|영입예산|이적료)"
    )
    amount = r"\d[\d,.]*(?:조|억|만|천|백)?(?:원|달러)?"
    return bool(
        re.search(rf"{metric}.{{0,18}}{amount}|{amount}.{{0,18}}{metric}", compact)
        # Headlines also abbreviate GMV as ``7조 거래 플랫폼`` without the
        # word ``거래액``.  This describes platform throughput, not IPO or
        # M&A consideration.
        or re.search(rf"{amount}.{{0,6}}거래플랫폼", compact)
    )


def has_regulatory_subcommittee_passage(
    value: str, *, title: str = "", published_at: datetime | None = None,
) -> bool:
    """Recognize a completed transaction review step, not final permission.

    Consume transaction-scoped evidence. A future plenary vote can coexist
    with an already passed agenda-subcommittee review in separate sentences.
    """

    if is_transaction_education_event(title):
        return False
    dense_title = compact_event_text(title)
    if re.search(
        r"(?:인수|합병|거래).{0,24}(?:\d+주년|회고|돌아보|기념|경험공유)",
        dense_title,
    ):
        return False
    dense_value = compact_event_text(value)
    if re.search(
        r"(?:최종승인|최종의결)(?:을|를)?(?:받았|받아|했|됐|완료)|"
        r"(?:인수|거래)(?:를|가)?(?:완료했|종결했|완료됐|종결됐)",
        dense_value,
    ):
        return False
    for clause in re.split(r"(?<=[.!?])\s+|[。|\n]", value):
        dense = compact_event_text(clause)
        explicit_years = [int(year) for year in re.findall(r"((?:19|20)\d{2})년", dense)]
        if explicit_years and (
            published_at is None or any(year < published_at.year for year in explicit_years)
        ):
            # Compare against this article's date, never the replay machine's
            # current year. Without a publication date, an explicitly dated
            # background approval is insufficient evidence of a new step.
            continue
        if not (
            re.search(r"금융위원회|금융위|금융당국", dense)
            and re.search(r"안건소위원회|안건소위", dense)
            and re.search(r"대주주변경|기업결합", dense)
            and re.search(r"인수|합병|기업결합", dense)
        ):
            continue
        if re.search(
            r"과거|지난해|작년|당시|지난\d{1,2}월|"
            r"(?:통과|가결|의결)(?:할|될|시킬|시키는|될것|할것)|"
            r"(?:통과|가결|의결).{0,8}(?:예정|전망|예상|관측|기대|가능성|여부|못했|않았|실패)|"
            r"철회|취소|무산|부결",
            dense,
        ):
            continue
        if re.search(
            r"(?:승인안|심사안|인수안|합병안|기업결합심사)(?:을|를|이|가)?"
            r"(?:통과시켰|통과했|통과됐|통과하였|통과되었|가결했|가결됐|의결했)|"
            r"(?:인수|합병|기업결합).{0,30}안건소위(?:원회)?(?:를)?통과(?:[.…]|$)",
            dense,
        ):
            return True
    return False


NAMED_SPAC_MERGER_HEADLINE = re.compile(
    r"^(?:\[[^\]]+\]\s*)*(?P<issuer>[\w&.-]{2,40})\s*[,，]\s*"
    r"(?P<spac>[\w&.-]{2,35}?(?:(?:스팩|SPAC)\d+호|(?:스팩|SPAC)))"
    r"(?:과|와)\s*합병\s*", re.I,
)


def completed_spac_milestones(title: str, snippet: str = "") -> frozenset[str] | None:
    """Identify an issuer's completed merger or listing with the named SPAC.

    Only the issuer-led headline can bind the parties. A bare exchange listing
    in its second clause needs a current statement of listing in the source.
    """
    if "합병" not in title or re.search(r"지난해|작년|과거|당시|회고|되짚|되돌아|사실무근|오보|사실과\s*달라", title):
        return None
    head = NAMED_SPAC_MERGER_HEADLINE.match(title)
    if not head:
        return None
    issuer, spac = head["issuer"], head["spac"]
    if issuer in {"회사", "당사", "기업", "스타트업", "지난해", "당시", "업체"} or re.search(r"스팩|spac", issuer, re.I):
        return None
    pair = re.escape(issuer.lower()) + r"(?:은|는|이|가)(?:지난해|작년|과거|당시)"
    if re.search(pair + r".{0,15}" + re.escape(spac.lower()) + r"(?:과|와)합병", compact_event_text(snippet)):
        return None
    clauses = re.split(r"[…⋯]+|\.{2,}|[,，]", compact_event_text(title[head.end():]), maxsplit=1)
    settled = re.fullmatch(r"(?:을)?(?:완료|마무리)(?:했다|됐다|해|하고)?", clauses[0])
    if settled:
        tail = clauses[1] if len(clauses) == 2 else ""
    elif joined := re.match(r"^(?:을통해|을거쳐|후)(.*)$", clauses[0]):
        tail = joined[1] or (clauses[1] if len(clauses) == 2 else "")
    else:
        return None
    facts = {"status:completed"} if settled else set()
    exchange = r"(?:코스닥|코스피|유가증권)(?:시장)?(?:에)?(?:신규|합병)?상장"
    if re.fullmatch(exchange + r"(?:완료|성공|했다|됐다|첫날)", tail):
        facts.add("status:ipo-listed")
    elif re.fullmatch(exchange, tail):
        for sentence in re.split(r"…|\.{2,}|(?<=[다요])\.|[!?|]", snippet):
            current = compact_event_text(sentence)
            listed_subject = re.escape(issuer.lower()) + r"(?:은|는|이|가)(?:오늘|이날|\d{1,2}일)?"
            merger_clause = r"(?:" + re.escape(spac.lower()) + r"(?:과|와)(?:의)?합병(?:을)?(?:완료하고|거쳐|통해))?"
            if (re.search(listed_subject + merger_clause + exchange + r"(?:했다|됐다|을완료했다|에성공했다)", current)
                    and not re.search(r"지난해|작년|과거|당시|예정|철회|무산|부인", current)):
                facts.add("status:ipo-listed")
                break
    return frozenset(facts) if facts else None


def spac_merger_vote_passed(title: str, snippet: str = "") -> bool:
    """A current vote by shareholders is a milestone in a SPAC listing."""
    headline = compact_event_text(title)
    if not re.search(r"(?:스팩|spac)", headline) or "합병" not in headline:
        return False
    vote = r"(?:주주총회|주총)"
    result = r"(?:가결|승인|통과)"
    if not re.search(r"합병(?:안|안건)?(?:을|이)?(?:양사)?(?:" + vote + r"(?:에서)?)?" + result
                     + r"|" + vote + r"(?:에서)?.{0,12}합병안(?:을|이)?" + result, headline):
        return False
    if re.search(r"(?:승인|가결|통과)(?:을|이)?(?:예정|목표|전망|가능|여부|앞두|기대|요청|신청|실패|불발|무산|못|안돼|될까|되나|하나|\?)", headline):
        return False
    if re.search(r"공정위|금융위|거래소|당국|법원|이사회", headline):
        return False
    for clause in [headline, *(compact_event_text(part) for part in re.split(r"[.!?…|]", snippet))]:
        if re.search(r"지난(?:해|달|주|\d+월)|과거|당시|부결|미승인", clause):
            continue
        if clause != headline and "합병" not in clause and not re.search(r"이번(?:주주총회|주총)승인에따라", clause):
            continue
        if re.search(vote + r"(?:에서|서)?(?:양사간)?(?:합병안(?:건)?(?:이|을)?)?(?:모두)?(?:원안대로)?"
                     + result + r"(?!예정|목표|여부|될|을앞두|을요청|이필요|을추진|가능)", clause):
            return True
    return False


def announced_tender_relaxation(title: str) -> bool:
    """The terms changed now, even if a later closing is only planned."""
    text = compact_event_text(title)
    return bool(
        re.search(r"공개매수조건완화(?:$|[…⋯,·]|했다|결정)", text)
        and not re.search(r"검토|요구|촉구|반대|부인|철회|취소|실패|무산|[?？]|"
                          r"(?:완료|종결|종료|성공)(?!예정|추진|계획|목표|전망)", text)
    )


def acquisition_payment_completed(title: str, snippet: str = "") -> bool:
    """Require payment of the acquisition price, not a deposit or a plan."""
    headline = compact_event_text(title)
    if not re.search(r"인수|거래종결", headline):
        return False
    paid = (r"인수(?:대금|잔금)(?:을)?(?:전액)?(?:[\d,.조억만원]+)?(?:을)?(?:전액)?"
            r"(?:완납|(?:납입|지급)(?:을)?(?:완료|마쳤|마쳐|했다|했다고|하며|하고))"
            r"(?:$|[.,…·]|했다|됐다|하고|다|다고)")
    pending = r"앞서|당시|과거|지난(?:해|달|주|\d+월)|내일|예정|전망|목표|기대|일부|분할|잔여|실패|미납|불발|부인|계획|[?？]"
    if re.search(pending, headline):
        return False
    if re.search(paid, headline):
        return True
    # A payment in the lead can corroborate a closing headline. Do not use
    # body-only references to mark an approval or an old transaction as paid.
    if not re.search(r"(?:인수|거래)(?:완료|종결)|인수대금(?:납입|지급)", headline):
        return False
    lead = compact_event_text(re.split(r"(?<!\d)\.|[!?…|\n]", snippet.strip(), maxsplit=1)[0])
    return bool(re.search(paid, lead) and not re.search(pending, lead))


_PENDING_APPROVAL = (
    r"(?:결정|발표|확정|의결|통보)?[,·:…-]?(?:을|이|도|은|에|를|가|는)?"
    r"(?:신청|요청|심사|대기|기다|지연|예정|추진|검토|가능|전망|확실시|계획|보류|연기|"
    r"예상|관측|여부|필요|전|앞|임박|목표|기대|유력|대상|조건|시|돼야|되면|한다면|"
    r"받으면|받아야|받아도|해도|돼도|받지|하지|되지|실패|불발|못|취소|철회|될|할|되나|하나|[?？])"
)


def is_merger_remedy_supervision_reform(title: str, snippet: str = "") -> bool:
    """A general merger-remedy rule change is not a company's merger review."""
    headline = " ".join(str(title or "").split()).lower()
    text = headline + " " + " ".join(str(snippet or "").split()).lower()
    if not re.search(r"공정위|공정거래위원회", text):
        return False
    if not re.search(r"기업\s*결합|기업\s*인수[·\s]*합병|m&a|합병\s*조건", headline):
        return False
    if not re.search(r"시정\s*(?:조치|명령)|이행\s*(?:감독|점검)|감독\s*위원", text):
        return False
    # Headlines naming a particular company's merger cannot borrow a general
    # rule-change paragraph to become a new policy event. A generic rule lead
    # can use its current explanatory sentence as the reform evidence.
    generic_lead = re.match(
        r"^(?:(?:공정위|공정거래위원회)\s*[,，:]?\s*)?['‘\"“]?"
        r"(?:기업\s*결합|기업\s*인수[·\s]*합병|m&a|합병\s*조건)", headline,
    )
    if not generic_lead:
        return False
    if re.search(r"명문화|행정\s*예고|근거\s*마련|보수.{0,20}승인\s*추진", headline):
        return True
    return bool(generic_lead and (
        re.search(r"이번\s*(?:고시\s*)?개정|고시\s*개정안|행정\s*예고|개정안(?:은|에\s*따르면)|명문화|별도\s*규정.{0,12}마련", text)
        or re.search(r"감독\s*위원.{0,16}(?:선임|선정|보수).{0,30}공정위\s*승인", text)
        or re.search(r"전담\s*감시\s*기구\s*도입", headline)
    ))


def current_combination_approval(title: str, snippet: str = "") -> bool:
    """A competition ruling in the headline or lead, not an earlier or pending step."""
    headline = compact_event_text(title)
    regulator = r"(?:공정위|공정거래위원회|기업결합)"
    if not re.search(regulator, headline) and not re.search(regulator, compact_event_text(snippet)):
        return False

    if (is_merger_remedy_supervision_reform(title, snippet)
            or re.search(r"기업결합승인(?:받고|이후|후)(?:시정조치|시정명령|이행감독)", headline)):
        return False

    def ruling(clause: str) -> bool:
        if not re.search(regulator, clause) or not re.search(r"기업결합|인수|합병|매각|취득|주식교환", clause):
            return False
        if re.search(r"앞서|과거|당시|지난(?:해|달|주|\d+월)|주총|주주총회|이사회|안건소위|"
                     r"불허|미승인|불승인|승인취소|승인철회", clause):
            return False
        for match in re.finditer(
            r"(?:(?:공정위|공정거래위원회|기업결합|인수|합병|매각|취득|심사)(?:을|를|이|가|에대한)?"
            r"(?:최종|전격|조건부|무조건)?승인|심사를마치고(?:이를)?승인|"
            r"(?:심사|문턱)(?:을)?(?:통과|넘어|넘었)|인수(?:에)?문제없어)", clause
        ):
            if not re.match(_PENDING_APPROVAL, clause[match.end():]):
                return True
        return False

    # A report of actual settlement supersedes clearance. A payment *due*
    # tomorrow or the completion of the regulator's review is not settlement.
    if re.search(r"(?:인수|매각|합병|거래|취득|납입|지급|주식교환|주식이전)(?:을|를)?(?:완료|종결|마무리)"
                 r"(?!(?:를|을)?(?:예정|목표|임박|전망|앞|기대|계획))|무산|계약해지", headline) or acquisition_payment_completed(title):
        return False
    if ruling(headline):
        return True
    if not re.search(r"공정위|기업결합|인수|합병|매각|취득|주식교환", headline) or re.search(
        r"승인|심사|주총|주주총회|이사회|본계약|계약체결|우선협상|불허|철회|부결|반대", headline
    ):
        return False
    lead = re.split(r"(?<!\d)\.|[!?…|\n]", snippet.strip(), maxsplit=1)[0]
    return ruling(compact_event_text(lead))


def has_confirmed_regulatory_approval(value: str) -> bool:
    """Distinguish an approval outcome from an application or wait state."""

    compact = compact_event_text(value)
    approval_terms = (
        "기업결합최종승인",
        "기업결합조건부승인",
        "기업결합승인",
        "결합최종승인",
        "결합조건부승인",
        "결합승인",
        "조건부승인",
        "인수승인",
        "합병승인",
    )
    for term in approval_terms:
        if term == "합병승인" and re.search(r"스팩|spac", compact) and not re.search(
            r"공정위|금융위|거래소|당국|기업결합", compact
        ):
            continue
        start = 0
        while True:
            index = compact.find(term, start)
            if index < 0:
                break
            if not re.match(_PENDING_APPROVAL, compact[index + len(term):]):
                return True
            start = index + len(term)
    return False


def tax_reform_policy_topic(title: str) -> str:
    """Return a conservative topic for inheritance-related tax reform news."""

    compact = compact_event_text(title)
    if any(
        term in compact
        for term in (
            "가업상속공제",
            "가업승계",
            "제3자승계",
            "사후관리기간",
        )
    ):
        return "business-succession-deduction"
    if any(
        term in compact
        for term in (
            "주가누르기",
            "저pbr",
            "할증과세",
            "상속증여세평가",
            "상속·증여세평가",
        )
    ):
        return "inheritance-valuation"
    if any(
        term in compact
        for term in (
            "상속세율",
            "상속세최고세율",
            "상속세율완화",
        )
    ):
        return "inheritance-tax-rate"
    return ""


def is_tax_reform_policy_title(title: str) -> bool:
    return bool(tax_reform_policy_topic(title))
