from __future__ import annotations

from newsclipper import regex as re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable, Iterator


# Keep this pattern shared by delivery rendering and event-history facts.  In
# particular, a decimal point must be interpreted before generic text
# normalization removes punctuation (``2.3조`` must never become ``23조``).
_ARABIC_NUMBER = r"\d[\d,]*(?:\.\d+)?"
# Consume the complete mixed numeral before interpreting it. Matching just
# the last digits of '2천700억' creates a false 700억 price conflict.
_AMOUNT_NUMBER = rf"{_ARABIC_NUMBER}(?:\s*[천백십]\s*(?:{_ARABIC_NUMBER})?)*"
KOREAN_WON_AMOUNT_PATTERN = re.compile(
    rf"(?<![\d천백십조兆억만])(?<!\d[,.])(?:"
    rf"(?P<jo>{_AMOUNT_NUMBER})\s*(?:조|兆)"
    rf"(?:\s*(?P<jo_eok>{_AMOUNT_NUMBER})\s*억)?"
    rf"|(?P<eok>{_AMOUNT_NUMBER})\s*억"
    rf")(?:\s*(?P<man>{_AMOUNT_NUMBER})\s*만)?"
    rf"\s*원?(?!\s*(?:{_AMOUNT_NUMBER})\s*(?:조|兆|억|만))"
    # A malformed "1.2억만불" is not 1.2억 원. Leave the foreign value
    # unparsed rather than guessing which of the adjacent scales is correct.
    r"(?!\s*(?:만\s*)?(?:미\s*달러|달러|불|usd|유로|eur|엔(?:화)?|jpy|위안|cny|파운드|gbp))"
    r"(?=$|[^\d])",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class KoreanWonAmount:
    raw: str
    start: int
    end: int
    eok: Decimal


@dataclass(frozen=True)
class ForeignCurrencyAmount:
    raw: str
    start: int
    end: int
    currency: str
    value: Decimal


# These amounts are neither consideration nor evidence of transaction size.
# Use the same exclusions when ranking the search results and the final cards.
NON_CONSIDERATION_ROLES = frozenset({
    "appraisal_rights", "guarantee", "investment_gain", "price_decrease", "price_increase",
    "assets_under_management", "refund_claim", "market_turnover", "acquisition_budget",
    "historical_estimate", "partial_payment",
})


def financing_or_valuation_role(text: str, start: int, end: int) -> str:
    """Identify amounts that cannot support a transaction price on their own."""
    before, after = text[max(0, start - 55):start], text[end:end + 36]
    # Keep the qualifier tied to this figure. A later signed price in the
    # same sentence is still eligible for both the card and the ledger.
    label = re.sub(r"""\s|['‘’"“”:：]""", "", before)
    suffix = r"(?:은|는|이|가)?(?:약|최대|최소|총)?$"
    # Financial background can precede or follow the amount, including
    # compressed headlines such as "1년 내 만기 8500억" and "1조 빚에".
    debt = r"(?:차입금|차입액|차입잔액|부채(?:총액)?|빚(?:더미)?|대출잔액)"
    earnings = r"(?:회계(?:상)?이익|영업(?:이익|익)|순이익|매각차익|처분이익)"
    tail = re.sub(r"\s", "", after)
    if (re.search(r"(?:잔금|중도금)(?:지급액|납입액)?" + suffix, label)
            or re.match(r"(?:원)?(?:의)?(?:잔금|중도금)(?!으로)", tail)):
        return "partial_payment"
    if re.search(r"(?:거론된|거론됐던|거론되던)(?:예상)?(?:매각가|인수가)(?:는|격은)?$", label):
        return "historical_estimate"
    if (re.search(r"(?:투자차익|매각차익|처분차익)" + suffix, label)
            or re.match(r"(?:원)?(?:규모)?(?:의)?(?:투자차익|매각차익|처분차익)", tail)):
        return "investment_gain"
    # "가격 100억 낮춰" describes the size of a change. "100억으로
    # 낮춰" gives the revised consideration and must remain a price.
    if re.search(r"(?:인수|매각|거래|양수|양도|처분)(?:가(?:격)?|대금|금액|액)(?:을|를)?(?:약|총)?$", label):
        if re.match(r"(?:원)?(?:이나|가량|만큼)?(?:낮춰|낮췄|깎아|인하|하향|감액)", tail):
            return "price_decrease"
        if re.match(r"(?:원)?(?:이나|가량|만큼)?(?:올려|올렸|인상|상향|증액)", tail):
            return "price_increase"
    # Appraisal rights and payment guarantees are separate obligations even
    # when the same headline also contains the actual consideration.
    obligation = r"(?:주식)?매수청구(?:권)?(?:행사)?(?:금액|액|규모|대금)?"
    guarantee = r"(?:채무|지급|지급채무|거래대금지급)보증(?:금액|액|규모|한도)?"
    if re.search(obligation + suffix, label) or re.match(r"(?:규모)?(?:의)?" + obligation, tail):
        return "appraisal_rights"
    if (re.search(guarantee + suffix, label)
            or re.match(r"(?:규모)?(?:의)?" + guarantee, tail)
            or re.match(r"(?:까지|한도로|을|를)?보증", tail)):
        return "guarantee"
    if (re.match(r"(?:원)?(?:규모)?(?:를|을)?(?:굴리는|운용하는|운용중인)", tail)
            or re.search(r"(?:운용자산|수탁고|운용규모|aum)" + suffix, label, re.I)):
        return "assets_under_management"
    if (re.match(r"(?:원)?(?:의|을|를)?(?:돌려달|돌려받|돌려줘|반환(?:소송|요구|청구|분쟁))", tail)
            or re.search(r"(?:반환청구액|환급요구액)" + suffix, label)):
        return "refund_claim"
    # An insurer's regulatory capital is a balance, even when a headline
    # puts it directly after acquisition or merger language.
    if re.search(r"(?:기본자본|보완자본|보통주자본)(?:금액|잔액)?"
                 r"(?:은|는|이|가)?(?:약|총)?(?:마이너스|[−－△-])?$", label):
        return "book_value"
    if (re.search(debt + suffix, label)
            or re.search(r"(?:년|개월|일)(?:이?내|안에)만기(?:도래)?(?:액|금액|규모)?" + suffix, label)
            or re.match(r"(?:원)?(?:규모)?(?:의)?" + debt, tail)):
        return "financing"
    # Conditional capital needed to maintain solvency is not consideration.
    if re.match(r"(?:원)?(?:을|를)?(?:추가)?투입(?:해도|하더라도|한다면|할경우)"
                r".{0,10}(?:지급여력|자본확충|자본비율|건전성|K-?ICS)", tail, re.I):
        return "financing"
    if re.search(earnings + suffix, label) or re.match(r"(?:원)?(?:규모)?(?:의)?" + earnings, tail):
        return "operating_metric"
    if re.search(r"지분가치" + suffix, label) or re.match(r"(?:원)?(?:규모)?(?:의)?지분가치", tail):
        return "equity_value"
    if re.search(r"(?:장부(?:상)?(?:가(?:격|액)?|금액)|회계상가치)" + suffix, label):
        return "book_value"
    if re.search(r"희망(?:매각|매도|인수|매수)?가(?:격)?" + suffix, label):
        return "asking_price"
    # The renderer may already have consumed the range suffix in its match.
    is_range = text[start:end].endswith("대") or re.match(r"\s*(?:원)?대(?:에|로|의|인|를|가|는|$|[^\w])", after)
    if is_range and re.search(
        r"(?:매각|인수|매도|매수|거래)(?:가(?:격)?|대금|금액|액)" + suffix, label
    ):
        # A named negotiating party's reported bid can be shown as a
        # range. An asking price or a speculative valuation stays out.
        context = text[max(0, start - 70):end + 24]
        if (re.search(r"(?:인수\s*|우선\s*)협상(?:대상)?자(?:에|로)\s*\S", context)
                and not re.search(r"희망|추산|추정|거론|전망|미정|불투명|미확정|물망|후보군", context)):
            return ""
        return "price_range"
    if re.match(r"\s*(?:원)?(?:대\s*)?대어", after):
        return "enterprise_value"
    # An exchange quote can recap an old deal next to today's traded shares.
    # A bare 거래대금 is still eligible for the negotiated consideration.
    if re.search(r"\d주(?:가|는)?거래(?:됐|되었)(?:으며|고|다)[,.;]?거래대금" + suffix, label):
        return "market_turnover"
    if re.match(r"(?:원)?(?:의|규모의)?실탄", tail):
        return "acquisition_budget"
    if re.search(r"(?:\bPF\b|프로젝트\s*파이낸싱)(?:\s*대출)?\s*$", before, re.I):
        return "financing"
    if re.match(r"\s*(?:(?:규모(?:의)?|어치)\s*)?(?:EB\b|교환사채)\s*(?:를\s*)?인수", after, re.I):
        return "financing"
    # 12/01 "보령빌딩 인수 추진…250억 조건부 투자확약": a consortium member's
    # commitment, not the asset's price; "PEF에 400억 출자" likewise.
    if re.match(r"\s*(?:원)?\s*(?:규모(?:의)?\s*)?(?:(?:(?:선행)?조건부\s*)?(?:투자\s*확약|투자\s*약정|LOC\b|출자)|(?:선행)?조건부\s*투자)", after, re.I):
        return "financing"
    if re.search(r"(?:투자\s*약정\s*금액|투자\s*확약(?:서)?|LOC|출자\s*(?:금|액)?)\s*(?:은|는|이|가|을|를)?\s*$", before[-20:], re.I):
        return "financing"
    # 12/02 "LG생건, 2100억 투입한 해태htb 결국 매각": money the seller put
    # into its subsidiary over the years, not the sale price.
    if re.match(r"\s*(?:원)?\s*(?:을|를)?\s*(?:투입한|투입했던|쏟아부은|쏟은|들인|출자한|지원한)\s+[가-힣A-Za-z]", after):
        return "financing"
    if re.search(r"\bRCPS\b|상환전환우선주", before, re.I) and re.match(
        r"\s*(?:을|를)?\s*(?:유치|조달|투자\s*확약)", after,
    ):
        return "financing"
    return ""


def grant_funding_amount_role(text: str, start: int, end: int) -> str:
    """Separate grants, guarantees and combined announcements from equity proceeds."""
    before = text[max(0, start - 115):start]
    after = text[end:end + 38]
    if (re.match(r"\s*(?:규모(?:의)?\s*)?(?:신용|기술|대출)?보증(?:금액|한도|서|을|이|\s|$)", after)
            or re.search(r"보증\s*(?:금액|한도|지원액)(?:은|는|이|가)?\s*$", before)):
        return "credit_guarantee"
    program = r"(?:스케일업\s*)?(?:팁스|TIPS)|정부\s*(?:지원금|보조금)|연구개발\s*지원금"
    if re.search(r"(?:정부\s*지원금|보조금)\s*(?:최대\s*)?$", before) or (
        re.search(program, before, re.I) and (
            re.match(r"\s*(?:의\s*)?(?:연구개발\s*자금|R\s*&\s*D\s*자금|보조금|지원금)", after, re.I)
            or (re.search(r"(?:연구개발|R\s*&\s*D)\s*(?:최대\s*)?$", before, re.I)
                and re.match(r"\s*지원", after))
        )
    ):
        return "government_grant"
    # Require a joined funding/program phrase and a connective that binds
    # both to this amount. A mention of TIPS elsewhere is insufficient.
    if re.search(
        rf"(?:투자\s*유치|시리즈\s*[A-F])\s*(?:와|과|및|·|\+)\s*"
        rf"(?:중소벤처기업부\s*)?['‘]?(?:{program})['’]?\s*"
        r"(?:선정(?:을|으로)?\s*)?(?:을\s*포함해|포함해|포함한|통해|으로|로)?\s*(?:총|합계)?\s*$",
        before, re.I,
    ):
        return "funding_and_grant_total"
    return ""


def is_cumulative_funding_amount(text: str, start: int, end: int) -> bool:
    """Bind a cumulative-funding label to this amount, never the whole story.

    In ``650억 투자 유치…누적 투자금 1,078억``, ``투자금`` is closer to
    the second number than ``누적``. Proximity alone cannot make it a new
    round. A separate current amount elsewhere in the sentence stays valid.
    """
    funding = r"(?:투자(?:\s*유치)?|유치|조달)(?:\s*(?:금액|금|액|규모))?"
    cumulative = rf"누적(?:\s*{funding})?"
    before, after = text[max(0, start - 60):start], text[end:end + 40]
    return bool(
        re.search(rf"(?<![가-힣A-Za-z0-9]){cumulative}(?:은|는|이|가)?\s*(?:총\s*)?(?:약\s*)?$", before)
        or re.match(rf"\s*(?:의\s*)?누적\s*{funding}(?=$|[\s,，.…]|은|는|이|가)", after)
    )


def iter_foreign_currency_amounts(text: str) -> Iterator[ForeignCurrencyAmount]:
    """Parse compound Korean foreign amounts without losing the 억 component."""
    number = r"\d[\d,]*(?:\.\d+)?"
    pattern = re.compile(
        rf"(?<![\d,.])(?:(?P<eok>{number})\s*억\s*"
        rf"(?:(?P<eok_man>{number})\s*만)?|(?P<man>{number})\s*만|(?P<base>{number}))"
        r"\s*(?P<currency>미\s*달러|달러|유로|파운드|엔|위안)",
    )
    currencies = {"미달러": "usd", "달러": "usd", "유로": "eur", "파운드": "gbp", "엔": "jpy", "위안": "cny"}
    for match in pattern.finditer(str(text or "")):
        value = Decimal(0)
        for group, factor in (("eok", 100000000), ("eok_man", 10000), ("man", 10000), ("base", 1)):
            if match.group(group):
                value += Decimal(match.group(group).replace(",", "")) * factor
        yield ForeignCurrencyAmount(match.group(), match.start(), match.end(), currencies[re.sub(r"\s+", "", match.group("currency"))], value)


def iter_korean_won_amounts(
    text: str, *, include_small_amounts: bool = False,
) -> Iterator[KoreanWonAmount]:
    """Yield Korean won amounts normalized to units of 100 million won."""

    value = str(text or "")
    occupied: list[tuple[int, int]] = []
    for match in KOREAN_WON_AMOUNT_PATTERN.finditer(value):
        # If a rejected compound/currency expression has spaces, do not
        # restart at its trailing component ('1조 2천700억 달러').
        if _continues_amount(value, match.start()):
            continue
        if (
            not match.group().rstrip().endswith("원")
            and re.match(r"\s*(?:쌍|개|명|주|건|회|대|톤)(?:은|는|이|가|도|을|를|의|에)?(?=[\s,.;·…]|$)", value[match.end():])
        ):
            continue
        eok = _match_eok_value(match)
        if eok is None:
            continue
        occupied.append(match.span())
        yield KoreanWonAmount(
            raw=match.group(0),
            start=match.start(),
            end=match.end(),
            eok=eok,
        )
    if include_small_amounts:
        # Funding facts also accept small seed rounds. Keep that opt-in so a
        # per-share price elsewhere cannot become a corporate purchase price.
        for match in re.finditer(rf"(?<![\d천백십조兆억만])(?<!\d[,.])({_AMOUNT_NUMBER})\s*만\s*원", value):
            if _continues_amount(value, match.start()) or any(start <= match.start() < end for start, end in occupied):
                continue
            try:
                amount = _mixed_number(match.group(1)) / Decimal(10000)
            except (InvalidOperation, ValueError):
                continue
            yield KoreanWonAmount(match.group(), match.start(), match.end(),
                                  amount)


def parse_korean_won_amount(value: str) -> Decimal | None:
    """Parse a standalone Korean won amount and return its value in 억원."""

    text = str(value or "")
    matches = list(iter_korean_won_amounts(text))
    if len(matches) != 1:
        return None
    amount = matches[0]
    if text[: amount.start].strip() or text[amount.end :].strip():
        return None
    return amount.eok


def canonical_korean_won_amount(eok: Decimal) -> str:
    """Return one stable event-history representation for a won amount."""

    value = Decimal(eok)
    if value >= Decimal("10000"):
        return f"{_decimal_text(value / Decimal('10000'))}조원"
    return f"{_decimal_text(value)}억원"


def is_bid_offer_amount(text: str, start: int, end: int) -> bool:
    """Recognize the amount explicitly offered in a bidding headline."""
    return bool(
        re.match(r"\s*(?:대)?\s*(?:을|를|으로)?\s*제시", text[end:end + 20])
        and re.search(
            r"우선협상|우협|입찰",
            text[max(0, start - 48):end + 48],
        )
    )


def parse_funding_amount_fact(fact: str) -> Decimal | None:
    """Read current and legacy KRW funding facts in units of 억원."""
    match = re.fullmatch(r"amount:krw:(\d+(?:\.\d+)?)(조|억|만)?", str(fact))
    if not match:
        return None
    exponent = {"조": 4, "억": 0, "만": -4, None: -8}
    return Decimal(match.group(1)).scaleb(exponent[match.group(2)])


def korean_won_amounts_compatible(values: Iterable[Decimal]) -> bool:
    """Accept precise/coarse reports of one amount, never broad proximity.

    A coarser written amount must be the half-up rounding of every finer one,
    and the spread may not exceed one percent. Decimal precision is retained:
    34.0 and 34.2 are distinct, while integer 34 can summarize 34.2. Trailing
    zeros in an integer can be headline rounding (3584 -> 3600).
    Callers must separately reject an explicit price revision.
    """
    amounts = list(values)
    if not amounts:
        return True
    if min(amounts) <= 0:
        return len(set(amounts)) <= 1
    if (max(amounts) - min(amounts)) / min(amounts) > Decimal("0.01"):
        return False
    for left in amounts:
        for right in amounts:
            if left == right:
                continue
            left_quantum = _written_amount_quantum(left)
            right_quantum = _written_amount_quantum(right)
            coarse, fine, quantum = (
                (left, right, left_quantum) if left_quantum > right_quantum
                else (right, left, right_quantum)
            )
            if left_quantum == right_quantum:
                return False
            if (fine / quantum).quantize(Decimal(1), rounding=ROUND_HALF_UP) * quantum != coarse:
                return False
    return True


def _written_amount_quantum(value: Decimal) -> Decimal:
    exponent = value.as_tuple().exponent
    if exponent < 0:
        return Decimal(1).scaleb(exponent)
    return Decimal(1).scaleb(value.normalize().as_tuple().exponent)


def format_korean_won_amount(eok: Decimal) -> str:
    """Return the compact, readable Telegram representation of a won amount."""

    value = Decimal(eok)
    integral = value == value.to_integral_value()
    if integral:
        integer_eok = int(value)
        if integer_eok >= 10_000:
            jo, remainder = divmod(integer_eok, 10_000)
            if remainder:
                return f"{jo:,}조 {remainder:,}억 원"
            return f"{jo:,}조 원"
        return f"{integer_eok:,}억 원"
    if value >= Decimal("10000"):
        return f"{_decimal_text(value / Decimal('10000'))}조 원"
    return f"{_decimal_text(value)}억 원"


def _match_eok_value(match: re.Match[str]) -> Decimal | None:
    try:
        if match.group("jo"):
            value = _mixed_number(match.group("jo")).scaleb(4)
            if match.group("jo_eok"):
                remainder = _mixed_number(match.group("jo_eok"))
                if remainder >= 10000:
                    return None
                value += remainder
            if match.group("man"):
                remainder = _mixed_number(match.group("man"))
                if remainder >= 10000:
                    return None
                value += remainder / Decimal(10000)
            return value
        if match.group("eok"):
            remainder = _mixed_number(match.group("man")) if match.group("man") else Decimal(0)
            if remainder >= 10000:
                return None
            return _mixed_number(match.group("eok")) + remainder / Decimal(10000)
    except (InvalidOperation, ValueError):
        return None
    return None


def _decimal_number(value: str) -> Decimal:
    return Decimal(str(value or "").replace(",", "").strip())


def _continues_amount(text: str, start: int) -> bool:
    return bool(re.search(r"\d[\d,.]*\s*[천백십조兆억만]\s*$", text[:start]))


def _mixed_number(value: str) -> Decimal:
    """Parse descending numeric units, rejecting incomplete/overlapping parts."""
    text = re.sub(r"\s+", "", value)
    if not re.search(r"[천백십]", text):
        return _decimal_number(text)
    pieces = list(re.finditer(rf"({_ARABIC_NUMBER})([천백십]?)", text))
    if "".join(part.group() for part in pieces) != text:
        raise ValueError("Incomplete mixed numeral")
    total = Decimal(0)
    last_scale = None
    for index, part in enumerate(pieces):
        scale = {"천": 1000, "백": 100, "십": 10, "": 1}[part.group(2)]
        component = _decimal_number(part.group(1)) * scale
        if last_scale is not None and (scale >= last_scale or component >= last_scale):
            raise ValueError("Overlapping mixed numeral components")
        if not part.group(2) and index != len(pieces) - 1:
            raise ValueError("Missing mixed numeral unit")
        total += component
        last_scale = scale
    return total


def _decimal_text(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


