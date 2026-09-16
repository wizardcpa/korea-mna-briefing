from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterator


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
    r")\s*원?(?!\s*(?:\d[\d,.]*\s*만\s*)?(?:미\s*달러|달러|불|usd|유로|eur|엔(?:화)?|jpy|위안|cny|파운드|gbp))"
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


def iter_korean_won_amounts(text: str) -> Iterator[KoreanWonAmount]:
    """Yield Korean won amounts normalized to units of 100 million won."""

    for match in KOREAN_WON_AMOUNT_PATTERN.finditer(str(text or "")):
        eok = _match_eok_value(match)
        if eok is None:
            continue
        yield KoreanWonAmount(
            raw=match.group(0),
            start=match.start(),
            end=match.end(),
            eok=eok,
        )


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
            value = _decimal_number(match.group("jo")) * Decimal("10000")
            if match.group("jo_eok"):
                value += _decimal_number(match.group("jo_eok"))
            elif match.group("jo_eok_korean"):
                value += Decimal(
                    _korean_large_number_fragment(match.group("jo_eok_korean"))
                )
            return value
        if match.group("eok"):
            return _decimal_number(match.group("eok"))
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
