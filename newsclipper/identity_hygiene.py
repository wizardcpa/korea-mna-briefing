"""Grammar that must never become part of a durable event identity.

12/09: ``ownership-transfer:한투와`` (KDB생명 sale talks *with* 한투),
``funding:달간`` / ``funding:두달새`` / ``funding:달만`` (time phrases) and
``funding:업스테이지가`` reached the delivery ledger. The ledger already held
about 90 such IDs (``jtbc는``, ``hll중앙도``, ``mbk가``), so a later report of
the same company could never match them. The sale suffix of alias IDs
(``alias:홈플러스매각``) is the established scheme of long-running stories and
stays in the ID; same-day comparisons remove it with ``alias=True``.

Particles are removed only where Korean grammar allows them: ``가``/``는``/
``를``/``와`` follow a vowel and ``은``/``을``/``과`` a final consonant, so
``11번가`` and ``롯데제과`` keep their names.
"""
from __future__ import annotations

from functools import lru_cache
import re

# Particles that follow a syllable without a final consonant (or a Latin
# acronym read as one, "mbk가").
_VOWEL_PARTICLES = ("가", "는", "를", "와")
_CONSONANT_PARTICLES = ("은", "을", "과")
# Particles that attach after either kind of syllable.
_FREE_PARTICLES = ("으로부터", "로부터", "에게", "에서", "에도", "도", "에", "의")
_TIME_PHRASE = re.compile(
    r"(?:\d+|한|두|세|석|넉|네|다섯|여섯|몇|수)?(?:달|개월|주|주일|년|해|일|분기)(?:간|새|만|째|동안|여)"
)
_SALE_SUFFIX = re.compile(r"(?:매각|인수)(?:추진|작업|협상|설)?$")


def _final_consonant(char: str) -> bool | None:
    code = ord(char) - 0xAC00
    if 0 <= code < 11172:
        return code % 28 != 0
    if char.isascii() and char.isalnum():
        return None
    return None


def strip_trailing_particle(name: str) -> str:
    """``jtbc는`` → ``jtbc``, ``한투와`` → ``한투``; ``11번가`` is a name."""
    for particle in _FREE_PARTICLES:
        if name.endswith(particle) and len(name) - len(particle) >= 2:
            return name[: -len(particle)]
    for particles, needs_consonant in ((_VOWEL_PARTICLES, False), (_CONSONANT_PARTICLES, True)):
        for particle in particles:
            if not name.endswith(particle) or len(name) - len(particle) < 2:
                continue
            final = _final_consonant(name[-len(particle) - 1])
            if final is None:
                # A Latin acronym is read with a final vowel ("엠비케이가").
                if not needs_consonant and name[-2].isascii() and name[-2].isalpha():
                    return name[: -len(particle)]
                continue
            if final == needs_consonant:
                return name[: -len(particle)]
    return name


def is_time_phrase(name: str) -> bool:
    return bool(_TIME_PHRASE.fullmatch(name))


def clean_identity_name(name: str, *, alias: bool = False) -> str:
    """Return the name without grammar, or "" when nothing identifying is left."""
    value = name.strip()
    if (not value or is_time_phrase(value) or value in {"나선다", "빚에", "빚", "무산된", "불발된", "차례"}
            or re.fullmatch(r"(?:\d+|[한두세네다섯여섯일곱여덟아홉열]+)(?:번|차례)", value)):
        return ""
    value = strip_trailing_particle(value)
    if alias:
        trimmed = _SALE_SUFFIX.sub("", value)
        if len(trimmed) >= 2:
            value = trimmed
    if len(value) < 2 or is_time_phrase(value):
        return ""
    return value


@lru_cache(maxsize=8192)
def clean_event_identity(event_id: str) -> str | None:
    """Normalize the subject of a name-keyed event ID.

    Returns the cleaned ID, ``None`` when the ID has no free-text subject
    (DART deals, article hashes), or ``""`` when the subject is only grammar,
    so the caller falls back to an article identity.
    """
    if match := re.fullmatch(r"event:ownership-transfer:(?P<name>[^|:]+)", event_id):
        name = clean_identity_name(match["name"])
        return "event:ownership-transfer:" + name if name else ""
    if match := re.fullmatch(r"event:funding:(?P<name>[^|:]+)(?P<rest>(?::.*)?)", event_id):
        name = clean_identity_name(match["name"])
        return "event:funding:" + name + match["rest"] if name else ""
    if match := re.fullmatch(r"event:alias:(?P<names>[^:]+)\|(?P<action>[a-z-]+)", event_id):
        names = [clean_identity_name(name) for name in match["names"].split("|")]
        if not all(names):
            return ""
        return "event:alias:" + "|".join(dict.fromkeys(names)) + "|" + match["action"]
    return None
