from __future__ import annotations

from newsclipper import regex as re
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from typing import Any, Iterable, Mapping, Sequence


LETTER_NAMES = {
    "a": "에이",
    "b": "비",
    "c": "씨",
    "d": "디",
    "e": "이",
    "f": "에프",
    "g": "지",
    "h": "에이치",
    "i": "아이",
    "j": "제이",
    "k": "케이",
    "l": "엘",
    "m": "엠",
    "n": "엔",
    "o": "오",
    "p": "피",
    "q": "큐",
    "r": "알",
    "s": "에스",
    "t": "티",
    "u": "유",
    "v": "브이",
    "w": "더블유",
    "x": "엑스",
    "y": "와이",
    "z": "제트",
}
LETTER_NAME_PARTS = tuple(
    sorted(
        ((name, letter) for letter, name in LETTER_NAMES.items()),
        key=lambda pair: (-len(pair[0]), pair[0]),
    )
)
BLOCKED_ACRONYMS = {
    "ai",
    "api",
    "ceo",
    "cfo",
    "cvc",
    "ebitda",
    "etf",
    "fi",
    "ipo",
    "ir",
    "it",
    "kst",
    "ma",
    "mna",
    "pe",
    "pef",
    "si",
    "spac",
    "sw",
    "vc",
}
LEGAL_ENTITY_SUFFIXES = (
    "companylimited",
    "corporation",
    "incorporated",
    "limited",
    "holdings",
    "주식회사",
    "유한회사",
    "company",
    "corp",
    "inc",
    "ltd",
)
OBSERVED_DESCRIPTOR_PREFIXES = (
    "기술",
    "기업",
    "스타트업",
    "업체",
    "개발사",
    "운영사",
    "제조사",
)


@dataclass(frozen=True, slots=True)
class EntityIdentity:
    entity_id: str
    canonical_name: str
    aliases: tuple[str, ...]
    resolution: str


class EntityRegistry:
    """Resolve article name variants to stable, conservative entity IDs."""

    def __init__(
        self,
        aliases_by_canonical: Mapping[str, Sequence[str]],
        *,
        entity_ids: Mapping[str, str] | None = None,
        alias_resolutions: Mapping[str, str] | None = None,
    ) -> None:
        explicit_ids = entity_ids or {}
        explicit_resolutions = alias_resolutions or {}
        records: dict[str, EntityIdentity] = {}
        alias_index: dict[str, str] = {}
        resolved_by_alias: dict[str, str] = {}

        for canonical, raw_aliases in aliases_by_canonical.items():
            canonical_name = compact_entity_text(canonical)
            if not canonical_name:
                raise ValueError("Entity canonical name must not be empty.")
            entity_id = explicit_ids.get(canonical, f"entity:name:{canonical_name}")
            aliases = _unique_aliases((canonical, *raw_aliases))
            record = EntityIdentity(
                entity_id=entity_id,
                canonical_name=canonical_name,
                aliases=aliases,
                resolution="registry",
            )
            if entity_id in records:
                raise ValueError(f"Duplicate entity ID: {entity_id}")
            records[entity_id] = record

            for alias in aliases:
                normalized = compact_entity_text(alias)
                previous = alias_index.get(normalized)
                if previous is not None and previous != entity_id:
                    raise ValueError(
                        f"Entity alias collision for {alias!r}: {previous} and {entity_id}"
                    )
                alias_index[normalized] = entity_id
                resolved_by_alias[normalized] = explicit_resolutions.get(
                    normalized,
                    "registry",
                )

        self._records = records
        self._alias_index = alias_index
        self._resolution_by_alias = resolved_by_alias
        self._source_aliases = {
            canonical: tuple(raw_aliases)
            for canonical, raw_aliases in aliases_by_canonical.items()
        }
        self._source_entity_ids = dict(explicit_ids)
        self._source_alias_resolutions = dict(explicit_resolutions)
        self._source_canonical_by_id = {
            record.entity_id: canonical
            for canonical, record in (
                (
                    canonical,
                    records[
                        explicit_ids.get(
                            canonical,
                            f"entity:name:{compact_entity_text(canonical)}",
                        )
                    ],
                )
                for canonical in aliases_by_canonical
            )
        }

    def resolve(self, value: str) -> EntityIdentity | None:
        normalized = compact_entity_text(value)
        if not normalized:
            return None

        entity_id = self._alias_index.get(normalized)
        if entity_id:
            return self._resolved_record(entity_id, normalized)

        stripped = strip_legal_entity_suffix(normalized)
        entity_id = self._alias_index.get(stripped)
        if entity_id:
            return self._resolved_record(entity_id, stripped)
        return None

    def _resolved_record(
        self,
        entity_id: str,
        normalized_alias: str,
    ) -> EntityIdentity:
        record = self._records[entity_id]
        resolution = self._resolution_by_alias.get(
            normalized_alias,
            record.resolution,
        )
        if resolution == record.resolution:
            return record
        return EntityIdentity(
            entity_id=record.entity_id,
            canonical_name=record.canonical_name,
            aliases=record.aliases,
            resolution=resolution,
        )

    def canonical_name(self, value: str) -> str:
        identity = self.resolve(value)
        if identity:
            return identity.canonical_name
        return compact_entity_text(value)

    def entity_id(self, value: str) -> str:
        identity = self.resolve(value)
        if identity:
            return identity.entity_id
        normalized = compact_entity_text(value)
        return f"entity:name:{normalized}" if normalized else ""

    def variants(self, canonical_or_alias: str) -> tuple[str, ...]:
        identity = self.resolve(canonical_or_alias)
        if identity:
            return identity.aliases
        return (canonical_or_alias,)

    def identities(self) -> tuple[EntityIdentity, ...]:
        return tuple(self._records.values())

    def with_entity_references(
        self,
        references: Sequence[Mapping[str, Any]],
    ) -> EntityRegistry:
        names_by_official_id: dict[str, list[str]] = {}
        official_ids_by_name: dict[str, set[str]] = {}
        for reference in references:
            official_id = str(reference.get("entity_id") or "").strip()
            name = str(reference.get("name") or "").strip()
            normalized_name = compact_entity_text(name)
            if not official_id or not normalized_name:
                continue
            names_by_official_id.setdefault(official_id, [])
            if name not in names_by_official_id[official_id]:
                names_by_official_id[official_id].append(name)
            official_ids_by_name.setdefault(normalized_name, set()).add(
                official_id
            )

        ambiguous_names = {
            name
            for name, official_ids in official_ids_by_name.items()
            if len(official_ids) > 1
        }
        source_aliases = dict(self._source_aliases)
        source_entity_ids = dict(self._source_entity_ids)
        source_alias_resolutions = dict(self._source_alias_resolutions)
        proposals: list[tuple[str, str, tuple[str, ...], list[str]]] = []
        official_ids_by_canonical: dict[str, set[str]] = {}
        changed = False

        for official_id, raw_names in sorted(names_by_official_id.items()):
            names = [
                name
                for name in raw_names
                if compact_entity_text(name) not in ambiguous_names
            ]
            if not names:
                continue
            existing_ids = {
                identity.entity_id
                for name in names
                if (identity := self.resolve(name)) is not None
            }
            if len(existing_ids) > 1:
                continue

            if existing_ids:
                current_id = next(iter(existing_ids))
                canonical = self._source_canonical_by_id[current_id]
                aliases = _unique_aliases(
                    (*source_aliases[canonical], *names)
                )
            else:
                canonical = _preferred_reference_name(names)
                aliases = _unique_aliases((canonical, *names))

            proposals.append((official_id, canonical, aliases, names))
            official_ids_by_canonical.setdefault(canonical, set()).add(
                official_id
            )

        for official_id, canonical, aliases, names in proposals:
            if len(official_ids_by_canonical[canonical]) > 1:
                continue
            if (
                source_entity_ids.get(
                    canonical,
                    f"entity:name:{compact_entity_text(canonical)}",
                )
                == official_id
                and source_aliases.get(canonical) == aliases
            ):
                continue
            source_aliases[canonical] = aliases
            source_entity_ids[canonical] = official_id
            for name in names:
                source_alias_resolutions[compact_entity_text(name)] = (
                    "official-identifier"
                )
            changed = True

        if not changed:
            return self
        return EntityRegistry(
            source_aliases,
            entity_ids=source_entity_ids,
            alias_resolutions=source_alias_resolutions,
        )

    def with_filing_names(self, groups: Iterable[tuple[str, str, tuple[str, ...]]],
                          references: Sequence[Mapping[str, Any]]) -> EntityRegistry:
        """Link reviewed display aliases while keeping an established event's canonical name."""
        groups = set(groups)
        if not groups:
            return self
        names, ids = dict(self._source_aliases), dict(self._source_entity_ids)
        resolutions = dict(self._source_alias_resolutions)
        referenced_ids: dict[str, set[str]] = {}
        for ref in references:
            if (reference_id := str(ref.get("entity_id") or "")).startswith("dart:"):
                referenced_ids.setdefault(compact_entity_text(str(ref.get("name") or "")), set()).add(reference_id)
        for code, history_name, forms in sorted(groups):
            if any(referenced_ids.get(compact_entity_text(form), set()) - {code} for form in forms):
                continue
            existing = {record.entity_id for form in forms if (record := self.resolve(form))}
            if any(key.startswith("dart:") and key != code for key in existing) or len(existing) > 1:
                continue
            # A news source may use only the brand in its official reference.
            # Keep the pre-existing ledger spelling even if the reference was
            # first resolved under that brand earlier in this batch.
            previous = self._source_canonical_by_id[next(iter(existing))] if existing else history_name
            previous_names = names.get(previous, ())
            if previous != history_name:
                names.pop(previous, None)
                ids.pop(previous, None)
            ids[history_name] = code
            names[history_name] = _unique_aliases((*names.get(history_name, ()), *previous_names, *forms))
            for form in forms:
                resolutions[compact_entity_text(form)] = "reviewed-disclosure-name"
        return EntityRegistry(names, entity_ids=ids, alias_resolutions=resolutions)

    def with_bilingual_legal_names(self, values: Sequence[str]) -> EntityRegistry:
        """Use explicit bilingual names from verified legal target fields only.

        Callers must supply DART's target-role field, not arbitrary article
        parentheses. The raw legal field remains a variant, with no invented
        official identifier. Conflicting/country-qualified forms fail closed.
        """
        grouped: dict[str, list[tuple[str, str, str]]] = {}
        for raw in values:
            if pair := bilingual_legal_name(raw):
                grouped.setdefault(compact_entity_text(pair[0]), []).append((str(raw), *pair))
        aliases = dict(self._source_aliases)
        entity_ids = dict(self._source_entity_ids)
        resolutions = dict(self._source_alias_resolutions)
        changed = False
        for korean, rows in grouped.items():
            if len({compact_entity_text(row[2]) for row in rows}) != 1:
                continue
            forms = list(dict.fromkeys(value for row in rows for value in row))
            existing = {identity.entity_id for name in forms if (identity := self.resolve(name))}
            if len(existing) > 1:
                continue
            if existing:
                canonical = self._source_canonical_by_id[next(iter(existing))]
            else:
                canonical = korean
                entity_ids[canonical] = f"entity:name:{canonical}"
            aliases[canonical] = _unique_aliases((*aliases.get(canonical, (canonical,)), *forms))
            for name in forms:
                resolutions[compact_entity_text(name)] = "verified-bilingual-legal-field"
            changed = True
        return EntityRegistry(aliases, entity_ids=entity_ids, alias_resolutions=resolutions) if changed else self

    def with_observed_names(self, values: Sequence[str]) -> EntityRegistry:
        observed_names: dict[str, list[str]] = {}
        candidates: dict[str, dict[str, list[str]]] = {}
        for value in values:
            raw = str(value).strip()
            normalized = compact_entity_text(raw)
            if normalized:
                observed_names.setdefault(normalized, [])
                if raw not in observed_names[normalized]:
                    observed_names[normalized].append(raw)
            bilingual = _bilingual_legal_acronym(raw)
            latin_key = _latin_acronym_key(raw)
            hangul_key = _hangul_acronym_key(raw)
            if bilingual:
                # The same acronym is explicitly repeated in Korean and
                # Latin in one legal-name field. This is stronger evidence
                # than deleting arbitrary Latin text or a holding-company
                # suffix from an otherwise unrelated name.
                korean, latin = bilingual
                bucket = candidates.setdefault(latin.lower(), {"latin": [], "hangul": []})
                for form, alias in (("hangul", raw), ("hangul", korean), ("latin", latin)):
                    if alias not in bucket[form]:
                        bucket[form].append(alias)
            key = latin_key or hangul_key
            if not key:
                continue
            form = "latin" if latin_key else "hangul"
            bucket = candidates.setdefault(key, {"latin": [], "hangul": []})
            if raw not in bucket[form]:
                bucket[form].append(raw)

        source_aliases = dict(self._source_aliases)
        source_entity_ids = dict(self._source_entity_ids)
        source_alias_resolutions = dict(self._source_alias_resolutions)
        changed = False
        for acronym, forms in candidates.items():
            if not forms["latin"] or not forms["hangul"]:
                continue
            aliases = [*forms["hangul"], *forms["latin"]]
            existing_ids = {
                identity.entity_id
                for alias in aliases
                if (identity := self.resolve(alias)) is not None
            }
            unresolved_aliases = [
                alias for alias in aliases if self.resolve(alias) is None
            ]
            if len(existing_ids) > 1:
                continue
            if existing_ids and not unresolved_aliases:
                continue
            if existing_ids:
                existing_id = next(iter(existing_ids))
                canonical = self._source_canonical_by_id[existing_id]
                source_aliases[canonical] = _unique_aliases(
                    (*source_aliases[canonical], *aliases)
                )
            else:
                canonical = acronym_to_hangul(acronym)
                source_aliases[canonical] = _unique_aliases((canonical, *aliases))
                source_entity_ids[canonical] = f"entity:name:{canonical}"
            for alias in unresolved_aliases or aliases:
                source_alias_resolutions[compact_entity_text(alias)] = (
                    "acronym-pronunciation"
                )
            changed = True

        for longer, longer_names in sorted(observed_names.items()):
            matches = [
                (prefix, longer[len(prefix) :])
                for prefix in OBSERVED_DESCRIPTOR_PREFIXES
                if longer.startswith(prefix)
                and len(longer) >= len(prefix) + 4
                and longer[len(prefix) :] in observed_names
            ]
            if len(matches) != 1:
                continue
            _prefix, shorter = matches[0]
            aliases = [*observed_names[shorter], *longer_names]
            existing_ids = {
                identity.entity_id
                for alias in aliases
                if (identity := self.resolve(alias)) is not None
            }
            if len(existing_ids) > 1:
                continue
            if existing_ids:
                existing_id = next(iter(existing_ids))
                canonical = self._source_canonical_by_id[existing_id]
                source_aliases[canonical] = _unique_aliases(
                    (*source_aliases[canonical], *aliases)
                )
            else:
                canonical = shorter
                source_aliases[canonical] = _unique_aliases((canonical, *aliases))
                source_entity_ids[canonical] = f"entity:name:{canonical}"
            for alias in aliases:
                source_alias_resolutions[compact_entity_text(alias)] = (
                    "observed-descriptor-prefix"
                )
            changed = True

        if not changed:
            return self
        return EntityRegistry(
            source_aliases,
            entity_ids=source_entity_ids,
            alias_resolutions=source_alias_resolutions,
        )


def compact_entity_text(value: str) -> str:
    return _compact_entity_text(str(value))


@lru_cache(maxsize=8192)
def _compact_entity_text(value: str) -> str:
    normalized = value.lower()
    normalized = normalized.replace("日", "일본").replace("美", "미국").replace("中", "중국")
    normalized = normalized.replace("重", "중공업").replace("社", "")
    return re.sub(r"[^가-힣a-z0-9&]+", "", normalized)


def strip_legal_entity_suffix(normalized: str) -> str:
    result = normalized
    for suffix in LEGAL_ENTITY_SUFFIXES:
        if result.endswith(suffix) and len(result) > len(suffix) + 1:
            result = result[: -len(suffix)]
            break
    return result


def acronym_identity_key(value: str) -> str:
    return _latin_acronym_key(value) or _hangul_acronym_key(value)


def bilingual_legal_name(value: str) -> tuple[str, str] | None:
    """Parse an exact Korean (English legal name) field without dropping scope."""
    match = re.fullmatch(
        r"\s*(?P<korean>[가-힣][가-힣0-9&.· -]{1,59})\s*\(\s*"
        r"(?P<latin>[A-Za-z][A-Za-z0-9 &.'-]{1,100}?\s+"
        r"(?:Co\.?\s*,?\s*(?:Ltd\.?|Limited)|Corporation|Corp\.?|Inc\.?|Ltd\.?|Limited|LLC))\s*\)\s*",
        str(value), flags=re.IGNORECASE,
    )
    if not match:
        return None
    korean, latin = match['korean'].strip(), match['latin'].strip()
    for english, local in ((r"usa|u\.?s\.?a?\.?|america", "미국"), ("japan", "일본"),
                           ("china", "중국"), ("vietnam", "베트남"), ("india", "인도"),
                           ("indonesia", "인도네시아"), ("singapore", "싱가포르"),
                           ("hong kong", "홍콩"), ("uk|united kingdom", "영국")):
        if re.search(r"(?<![A-Za-z])(?:" + english + r")(?![A-Za-z])", latin, re.I) and local not in korean:
            return None
    if re.search(r"\b(?:holdings?|holdco|subsidiary)\b", latin, re.I) and not re.search(r"홀딩|지주|자회사", korean):
        return None
    return korean, latin


def _bilingual_legal_acronym(value: str) -> tuple[str, str] | None:
    """Recognize an exact Hangul acronym plus its Latin legal spelling.

    Require character-for-character pronunciation equality, so an English
    subsidiary/holding name or an unrelated parenthetical name cannot be
    silently linked to the Korean company.
    """
    match = re.fullmatch(
        r"(?P<korean>[가-힣]+)\s*\(?\s*(?P<latin>[A-Za-z]{2,6}?)\s*"
        r"(?:Co\.?\s*,?\s*(?:Ltd\.?|Limited)|Corporation|Corp\.?|Inc\.?|Ltd\.?)\s*\)?",
        value, flags=re.IGNORECASE,
    )
    if not match:
        return None
    korean, latin = match.group("korean"), match.group("latin").upper()
    if not _latin_acronym_key(latin) or _hangul_acronym_key(korean) != latin.lower():
        return None
    return korean, latin


def _latin_acronym_key(value: str) -> str:
    raw = str(value).strip()
    latin_candidate = re.sub(r"[\s.&\-_/]", "", raw)
    if (
        re.fullmatch(r"[A-Z]{2,6}", latin_candidate)
        and (key := latin_candidate.lower()) not in BLOCKED_ACRONYMS
    ):
        return key
    return ""


def _hangul_acronym_key(value: str) -> str:
    raw = str(value).strip()
    normalized = compact_entity_text(raw)
    if not normalized or re.search(r"[^가-힣]", normalized):
        return ""
    parsed = _parse_hangul_letter_names(normalized)
    if (
        parsed
        and 2 <= len(parsed) <= 6
        and parsed not in BLOCKED_ACRONYMS
    ):
        return parsed
    return ""


def acronym_to_hangul(value: str) -> str:
    return "".join(LETTER_NAMES[letter] for letter in value.lower() if letter in LETTER_NAMES)


def legacy_acronym_event_ids(event_id: str) -> tuple[str, ...]:
    """Return prior name-based IDs for a newly linked Hangul acronym entity."""

    if not event_id.startswith(
        (
            "event:capital-market:",
            "event:deal:",
            "event:funding:",
            "event:ownership-transfer:",
        )
    ):
        return ()

    parts = re.split(r"([:|])", event_id)
    options: list[tuple[str, ...]] = []
    changed = False
    for part in parts:
        acronym = _hangul_acronym_key(part)
        if acronym:
            options.append((part, acronym))
            changed = True
        else:
            options.append((part,))
    if not changed:
        return ()

    variants = {
        "".join(values)
        for values in product(*options)
    }
    variants.discard(event_id)
    return tuple(sorted(variants))


def _parse_hangul_letter_names(value: str) -> str:
    memo: dict[int, tuple[str, ...]] = {}

    def parse(position: int) -> tuple[str, ...]:
        if position == len(value):
            return ("",)
        if position in memo:
            return memo[position]
        results: list[str] = []
        for name, letter in LETTER_NAME_PARTS:
            if not value.startswith(name, position):
                continue
            for suffix in parse(position + len(name)):
                candidate = letter + suffix
                if candidate not in results:
                    results.append(candidate)
                if len(results) > 1:
                    memo[position] = tuple(results)
                    return memo[position]
        memo[position] = tuple(results)
        return memo[position]

    results = parse(0)
    return results[0] if len(results) == 1 else ""


def build_entity_reference(
    *,
    name: str,
    role: str,
    dart_corp_code: str | None = None,
    stock_code: str | None = None,
) -> dict[str, Any] | None:
    clean_name = str(name).strip()
    corp_code = re.sub(r"\D", "", str(dart_corp_code or ""))
    listed_code = re.sub(r"\D", "", str(stock_code or ""))
    if not clean_name or not corp_code:
        return None

    identifiers: dict[str, str] = {"dart_corp_code": corp_code}
    if listed_code:
        identifiers["stock_code"] = listed_code
    return {
        "entity_id": f"dart:{corp_code}",
        "name": clean_name,
        "kind": "company",
        "role": role,
        "identifiers": identifiers,
    }


def metadata_entity_references(metadata: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_references = metadata.get("entity_refs") or []
    if not isinstance(raw_references, list):
        return []
    return [
        reference
        for reference in raw_references
        if isinstance(reference, dict)
        and str(reference.get("entity_id") or "").strip()
        and str(reference.get("name") or "").strip()
    ]


def _unique_aliases(values: Sequence[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        raw = str(value).strip()
        normalized = compact_entity_text(raw)
        if not normalized or normalized in seen:
            continue
        result.append(raw)
        seen.add(normalized)
    return tuple(result)


def _preferred_reference_name(values: Sequence[str]) -> str:
    normalized = [strip_legal_entity_suffix(compact_entity_text(value)) for value in values]
    return min(
        (value for value in normalized if value),
        key=lambda value: (
            not bool(re.search(r"[가-힣]", value)),
            len(value),
            value,
        ),
    )
