from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable, Iterator


# Keep this pattern shared by delivery rendering and event-history facts.  In
# particular, a decimal point must be interpreted before generic text
# normalization removes punctuation (``2.3조`` must never become ``23조``).
KOREAN_WON_AMOUNT_PATTERN = re.compile(
    r"(?<![\d,])(?:"
    r"(?P<jo>\d[\d,]*(?:\.\d+)?)\s*(?:조|兆)"
    r"(?:\s*(?:"
    r"(?P<jo_eok>\d[\d,]*(?:\.\d+)?)|"
    r"(?P<jo_eok_korean>\d+\s*천(?:\s*\d+\s*백)?|\d+\s*백)"
    r")\s*억)?"
    r"|(?P<eok>\d[\d,]*(?:\.\d+)?)\s*억"
    r")(?:\s*(?P<man>\d[\d,]*(?:\.\d+)?)\s*만)?"
    r"\s*원?(?!\s*(?:\d[\d,.]*\s*만\s*)?(?:미\s*달러|달러|불|usd|유로|eur|엔(?:화)?|jpy|위안|cny|파운드|gbp))"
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
        if (
            not match.group().rstrip().endswith("원")
            and re.match(r"\s*(?:쌍|개|명|주|건|회|대|톤)(?=[\s,.;·…]|$)", value[match.end():])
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
        for match in re.finditer(r"(?<![\d,.])(\d[\d,]*(?:\.\d+)?)\s*만\s*원", value):
            if any(start <= match.start() < end for start, end in occupied):
                continue
            yield KoreanWonAmount(match.group(), match.start(), match.end(),
                                  _decimal_number(match.group(1)) / Decimal(10000))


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
            value = _decimal_number(match.group("jo")).scaleb(4)
            if match.group("jo_eok"):
                value += _decimal_number(match.group("jo_eok"))
            elif match.group("jo_eok_korean"):
                value += Decimal(
                    _korean_large_number_fragment(match.group("jo_eok_korean"))
                )
            if match.group("man"):
                value += _decimal_number(match.group("man")) / Decimal(10000)
            return value
        if match.group("eok"):
            return _decimal_number(match.group("eok")) + (
                _decimal_number(match.group("man")) / Decimal(10000)
                if match.group("man") else Decimal(0)
            )
    except (InvalidOperation, ValueError):
        return None
    return None


def _decimal_number(value: str) -> Decimal:
    return Decimal(str(value or "").replace(",", "").strip())


def _decimal_text(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _korean_large_number_fragment(value: str) -> int:
    normalized = re.sub(r"\s+", "", str(value or ""))
    match = re.fullmatch(r"(?:(\d+)천)?(?:(\d+)백)?", normalized)
    if not match or not any(match.groups()):
        return 0
    return int(match.group(1) or 0) * 1000 + int(match.group(2) or 0) * 100
