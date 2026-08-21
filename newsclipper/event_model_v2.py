from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Iterable, Mapping, Protocol, Sequence, TYPE_CHECKING

if TYPE_CHECKING:
    from newsclipper.models import ClassifiedItem, NewsItem


SCHEMA_VERSION = 2
EVENT_UUID_NAMESPACE = uuid.UUID("91b67d99-917e-4b75-b430-2e925cd4a366")


class TextEnum(str, Enum):
    """String-valued enum with JSON-friendly values."""


class EventKind(TextEnum):
    UNKNOWN = "unknown"
    CONTROL_ACQUISITION = "control_acquisition"
    MERGER = "merger"
    BUSINESS_TRANSFER = "business_transfer"
    MINORITY_INVESTMENT = "minority_investment"
    STARTUP_FUNDING = "startup_funding"
    IPO = "ipo"
    POLICY = "policy"
    GOVERNANCE = "governance"
    ASSET_SALE = "asset_sale"
    FINANCING = "financing"
    NON_DEAL = "non_deal"


class ClaimKind(TextEnum):
    EVENT_KIND = "event_kind"
    ACTOR = "actor"
    ASSET = "asset"
    ACTION = "action"
    STATUS = "status"
    AMOUNT = "amount"
    GEOGRAPHY = "geography"
    POLICY_TOPIC = "policy_topic"
    GENERATION = "generation"


class ActorRole(TextEnum):
    BUYER = "buyer"
    SELLER = "seller"
    TARGET = "target"
    INVESTOR = "investor"
    ISSUER = "issuer"
    BIDDER = "bidder"
    SURVIVING_COMPANY = "surviving_company"
    DISSOLVING_COMPANY = "dissolving_company"
    BORROWER = "borrower"
    LENDER = "lender"
    REGULATOR = "regulator"
    SUBJECT = "subject"


class TransactionAction(TextEnum):
    ACQUIRE = "acquire"
    SELL = "sell"
    MERGE = "merge"
    TRANSFER_BUSINESS = "transfer_business"
    INVEST = "invest"
    RAISE_FUNDS = "raise_funds"
    FILE_IPO = "file_ipo"
    ENACT_POLICY = "enact_policy"
    APPROVE = "approve"
    FINANCE = "finance"
    CONSIDER = "consider"
    BID = "bid"
    SELECT_PREFERRED_BIDDER = "select_preferred_bidder"
    SIGN = "sign"
    CLOSE = "close"
    WITHDRAW = "withdraw"
    FAIL = "fail"
    DENY = "deny"


class LifecycleStatus(TextEnum):
    UNKNOWN = "unknown"
    RUMOR = "rumor"
    CONSIDERING = "considering"
    BIDDING = "bidding"
    PREFERRED_BIDDER = "preferred_bidder"
    SIGNED = "signed"
    REGULATORY_REVIEW = "regulatory_review"
    APPROVED = "approved"
    COMPLETED = "completed"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"
    DENIED = "denied"


class AmountRole(TextEnum):
    DEAL_VALUE = "deal_value"
    VALUATION = "valuation"
    FINANCING = "financing"
    FUNDING = "funding"
    CAPEX = "capex"
    FUND_SIZE = "fund_size"
    REVENUE = "revenue"
    ASSET_VALUE = "asset_value"
    GMV = "gmv"
    UNKNOWN = "unknown"


class Geography(TextEnum):
    UNKNOWN = "unknown"
    DOMESTIC = "domestic"
    KOREA_LINKED_CROSS_BORDER = "korea_linked_cross_border"
    FOREIGN = "foreign"


class Currentness(TextEnum):
    CURRENT = "current"
    HISTORICAL_BACKGROUND = "historical_background"
    FUTURE = "future"
    UNKNOWN = "unknown"


class Modality(TextEnum):
    ASSERTED = "asserted"
    REPORTED = "reported"
    SPECULATIVE = "speculative"
    CONDITIONAL = "conditional"
    UNKNOWN = "unknown"


class Negation(TextEnum):
    AFFIRMED = "affirmed"
    NEGATED = "negated"
    UNKNOWN = "unknown"


class SourceStrength(TextEnum):
    UNKNOWN = "unknown"
    AGGREGATOR = "aggregator"
    SECONDARY_REPORTING = "secondary_reporting"
    PRIMARY_REPORTING = "primary_reporting"
    COMPANY_STATEMENT = "company_statement"
    REGULATOR = "regulator"
    OFFICIAL_FILING = "official_filing"


SOURCE_STRENGTH_RANK = {
    SourceStrength.UNKNOWN: 0,
    SourceStrength.AGGREGATOR: 1,
    SourceStrength.SECONDARY_REPORTING: 2,
    SourceStrength.PRIMARY_REPORTING: 3,
    SourceStrength.COMPANY_STATEMENT: 4,
    SourceStrength.REGULATOR: 5,
    SourceStrength.OFFICIAL_FILING: 6,
}


class IssueSeverity(TextEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class EditorialDisposition(TextEnum):
    AUTO_SEND = "auto_send"
    REVIEW = "review"
    QUARANTINE = "quarantine"
    EXCLUDE = "exclude"


class IdentityResolver(Protocol):
    """Minimal hook implemented by the existing ``EntityRegistry``."""

    def resolve(self, value: str) -> Any | None:
        ...


class EmbeddedEvidenceProvenanceError(ValueError):
    """Raised when embedded evidence belongs to a different source item."""


def _compact_identity_text(value: str) -> str:
    return re.sub(r"[^0-9a-z가-힣&]+", "", str(value or "").lower())


def _canonical_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower()


def _json_payload(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _stable_digest(value: str, *, length: int = 24) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]


def _enum_value(value: TextEnum | None) -> str | None:
    return value.value if value is not None else None


def _enum_or_none(enum_type: type[TextEnum], value: Any) -> Any:
    if value in (None, ""):
        return None
    return enum_type(str(value))


def _string_mapping(value: Mapping[str, Any] | None) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(key): str(item)
        for key, item in value.items()
        if str(key).strip() and str(item).strip()
    }


@dataclass(frozen=True, slots=True)
class EvidenceSpan:
    """Exact source fragment supporting one claim.

    ``field`` identifies the source surface (for example ``title``, ``snippet``
    or a DART table path). Offsets are optional because structured feeds can
    provide a cell locator without a character range. ``text`` is never
    normalized so an audit can reproduce exactly what the rule observed.
    """

    field: str
    text: str
    start: int | None = None
    end: int | None = None
    locator: str = ""

    def __post_init__(self) -> None:
        if not self.field.strip():
            raise ValueError("EvidenceSpan.field must not be empty")
        if not self.text:
            raise ValueError("EvidenceSpan.text must not be empty")
        if (self.start is None) != (self.end is None):
            raise ValueError("EvidenceSpan offsets must both be present or absent")
        if self.start is not None and (self.start < 0 or self.end < self.start):
            raise ValueError("EvidenceSpan offsets are invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "locator": self.locator,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EvidenceSpan:
        return cls(
            field=str(value.get("field") or ""),
            text=str(value.get("text") or ""),
            start=(int(value["start"]) if value.get("start") is not None else None),
            end=(int(value["end"]) if value.get("end") is not None else None),
            locator=str(value.get("locator") or ""),
        )


@dataclass(frozen=True, slots=True)
class EntityRef:
    entity_id: str
    display_name: str
    canonical_name: str
    country_code: str = ""
    aliases: tuple[str, ...] = ()
    identifiers: Mapping[str, str] = field(default_factory=dict)
    resolution: str = "unresolved-name"

    def __post_init__(self) -> None:
        if not self.entity_id.strip():
            raise ValueError("EntityRef.entity_id must not be empty")
        if not self.display_name.strip():
            raise ValueError("EntityRef.display_name must not be empty")
        object.__setattr__(self, "aliases", tuple(self.aliases))
        object.__setattr__(self, "identifiers", _string_mapping(self.identifiers))

    @classmethod
    def from_name(
        cls,
        name: str,
        *,
        resolver: IdentityResolver | None = None,
        entity_references: Sequence[Mapping[str, Any]] = (),
        country_code: str = "",
    ) -> EntityRef:
        raw_name = str(name or "").strip()
        if not raw_name:
            raise ValueError("Entity name must not be empty")
        compact = _compact_identity_text(raw_name)

        for reference in entity_references:
            reference_name = str(reference.get("name") or "").strip()
            aliases = tuple(str(item) for item in reference.get("aliases") or ())
            if compact not in {
                _compact_identity_text(reference_name),
                *(_compact_identity_text(alias) for alias in aliases),
            }:
                continue
            entity_id = str(reference.get("entity_id") or "").strip()
            if entity_id:
                identifiers = _string_mapping(reference.get("identifiers"))
                return cls(
                    entity_id=entity_id,
                    display_name=raw_name,
                    canonical_name=reference_name or raw_name,
                    country_code=str(reference.get("country_code") or country_code),
                    aliases=aliases,
                    identifiers=identifiers,
                    resolution="official-reference",
                )

        if resolver is not None:
            identity = resolver.resolve(raw_name)
            if identity is not None:
                return cls(
                    entity_id=str(identity.entity_id),
                    display_name=raw_name,
                    canonical_name=str(identity.canonical_name),
                    aliases=tuple(getattr(identity, "aliases", ()) or ()),
                    country_code=country_code,
                    resolution=str(getattr(identity, "resolution", "registry")),
                )

        return cls(
            entity_id=f"entity:name:{compact}",
            display_name=raw_name,
            canonical_name=compact,
            country_code=country_code,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "display_name": self.display_name,
            "canonical_name": self.canonical_name,
            "country_code": self.country_code,
            "aliases": list(self.aliases),
            "identifiers": dict(self.identifiers),
            "resolution": self.resolution,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EntityRef:
        return cls(
            entity_id=str(value.get("entity_id") or ""),
            display_name=str(value.get("display_name") or ""),
            canonical_name=str(value.get("canonical_name") or ""),
            country_code=str(value.get("country_code") or ""),
            aliases=tuple(str(item) for item in value.get("aliases") or ()),
            identifiers=_string_mapping(value.get("identifiers")),
            resolution=str(value.get("resolution") or "unresolved-name"),
        )


@dataclass(frozen=True, slots=True)
class MonetaryValue:
    """A typed amount; ``value`` is expressed in ordinary currency units."""

    value: Decimal | None
    currency: str
    raw_text: str = ""

    def __post_init__(self) -> None:
        if not self.currency.strip():
            raise ValueError("MonetaryValue.currency must not be empty")
        if self.value is not None:
            object.__setattr__(self, "value", Decimal(self.value))

    def canonical_key(self) -> str:
        if self.value is None:
            return f"{self.currency.upper()}:raw:{_canonical_text(self.raw_text)}"
        normalized = format(self.value.normalize(), "f")
        return f"{self.currency.upper()}:{normalized}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": str(self.value) if self.value is not None else None,
            "currency": self.currency,
            "raw_text": self.raw_text,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> MonetaryValue:
        raw_value = value.get("value")
        return cls(
            value=Decimal(str(raw_value)) if raw_value not in (None, "") else None,
            currency=str(value.get("currency") or ""),
            raw_text=str(value.get("raw_text") or ""),
        )


@dataclass(frozen=True, slots=True)
class EvidenceClaim:
    kind: ClaimKind
    observation_id: str
    value: str = ""
    # Stable producer-supplied identity for non-company subjects such as a
    # business unit, brand, property, or policy instrument. Display text is
    # intentionally kept separate so paraphrases cannot split one event.
    identity_key: str = ""
    entity: EntityRef | None = None
    actor_role: ActorRole | None = None
    action: TransactionAction | None = None
    status: LifecycleStatus | None = None
    amount: MonetaryValue | None = None
    amount_role: AmountRole | None = None
    geography: Geography | None = None
    event_kind: EventKind | None = None
    currentness: Currentness = Currentness.CURRENT
    modality: Modality = Modality.ASSERTED
    negation: Negation = Negation.AFFIRMED
    source_strength: SourceStrength = SourceStrength.UNKNOWN
    span: EvidenceSpan | None = None
    rule_code: str = ""
    claim_id: str = ""

    def __post_init__(self) -> None:
        if not self.observation_id.strip():
            raise ValueError("EvidenceClaim.observation_id must not be empty")
        required = {
            ClaimKind.EVENT_KIND: self.event_kind,
            ClaimKind.ACTOR: self.entity if self.actor_role is not None else None,
            ClaimKind.ACTION: self.action,
            ClaimKind.STATUS: self.status,
            ClaimKind.AMOUNT: self.amount if self.amount_role is not None else None,
            ClaimKind.GEOGRAPHY: self.geography,
        }
        if self.kind in required and required[self.kind] is None:
            raise ValueError(f"Claim {self.kind.value} is missing its typed payload")
        if self.kind in {
            ClaimKind.ASSET,
            ClaimKind.POLICY_TOPIC,
            ClaimKind.GENERATION,
        } and not self.value.strip():
            raise ValueError(f"Claim {self.kind.value} requires value")
        if not self.claim_id:
            payload = {
                "observation_id": self.observation_id,
                "kind": self.kind.value,
                "value": self.value,
                "identity_key": self.identity_key,
                # The claim digest is also the integrity boundary for nested
                # evidence.  Hash the complete serialized entity rather than
                # only its ID so country, canonical naming, aliases, official
                # identifiers, or resolution provenance cannot be altered
                # while retaining a previously trusted claim_id.
                "entity": self.entity.to_dict() if self.entity else None,
                "actor_role": _enum_value(self.actor_role),
                "action": _enum_value(self.action),
                "status": _enum_value(self.status),
                # raw_text is evidence provenance even when the normalized
                # currency/value remain the same, so retain the whole amount.
                "amount": self.amount.to_dict() if self.amount else None,
                "amount_role": _enum_value(self.amount_role),
                "geography": _enum_value(self.geography),
                "event_kind": _enum_value(self.event_kind),
                "currentness": self.currentness.value,
                "modality": self.modality.value,
                "negation": self.negation.value,
                "source_strength": self.source_strength.value,
                "rule_code": self.rule_code,
                "span": self.span.to_dict() if self.span else None,
            }
            object.__setattr__(
                self,
                "claim_id",
                f"claim:v2:{_stable_digest(_json_payload(payload))}",
            )

    @property
    def is_current_affirmed(self) -> bool:
        return (
            self.currentness == Currentness.CURRENT
            and self.negation == Negation.AFFIRMED
        )

    @property
    def canonical_value(self) -> str:
        if self.entity:
            return self.entity.entity_id
        if self.amount:
            return self.amount.canonical_key()
        if self.identity_key:
            return self.identity_key
        for value in (self.event_kind, self.action, self.status, self.geography):
            if value is not None:
                return value.value
        return _canonical_text(self.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "kind": self.kind.value,
            "observation_id": self.observation_id,
            "value": self.value,
            "identity_key": self.identity_key,
            "entity": self.entity.to_dict() if self.entity else None,
            "actor_role": _enum_value(self.actor_role),
            "action": _enum_value(self.action),
            "status": _enum_value(self.status),
            "amount": self.amount.to_dict() if self.amount else None,
            "amount_role": _enum_value(self.amount_role),
            "geography": _enum_value(self.geography),
            "event_kind": _enum_value(self.event_kind),
            "currentness": self.currentness.value,
            "modality": self.modality.value,
            "negation": self.negation.value,
            "source_strength": self.source_strength.value,
            "span": self.span.to_dict() if self.span else None,
            "rule_code": self.rule_code,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EvidenceClaim:
        entity = value.get("entity")
        amount = value.get("amount")
        span = value.get("span")
        supplied_claim_id = str(value.get("claim_id") or "")
        claim = cls(
            # Recompute from the payload below. Never allow a supplied digest
            # to bless modified evidence.
            claim_id="",
            kind=ClaimKind(str(value.get("kind"))),
            observation_id=str(value.get("observation_id") or ""),
            value=str(value.get("value") or ""),
            identity_key=str(value.get("identity_key") or ""),
            entity=EntityRef.from_dict(entity) if isinstance(entity, Mapping) else None,
            actor_role=_enum_or_none(ActorRole, value.get("actor_role")),
            action=_enum_or_none(TransactionAction, value.get("action")),
            status=_enum_or_none(LifecycleStatus, value.get("status")),
            amount=MonetaryValue.from_dict(amount) if isinstance(amount, Mapping) else None,
            amount_role=_enum_or_none(AmountRole, value.get("amount_role")),
            geography=_enum_or_none(Geography, value.get("geography")),
            event_kind=_enum_or_none(EventKind, value.get("event_kind")),
            currentness=Currentness(str(value.get("currentness") or Currentness.CURRENT.value)),
            modality=Modality(str(value.get("modality") or Modality.ASSERTED.value)),
            negation=Negation(str(value.get("negation") or Negation.AFFIRMED.value)),
            source_strength=SourceStrength(
                str(value.get("source_strength") or SourceStrength.UNKNOWN.value)
            ),
            span=EvidenceSpan.from_dict(span) if isinstance(span, Mapping) else None,
            rule_code=str(value.get("rule_code") or ""),
        )
        if supplied_claim_id and supplied_claim_id != claim.claim_id:
            raise ValueError("EvidenceClaim.claim_id does not match its payload")
        return claim


@dataclass(frozen=True, slots=True)
class ArticleObservation:
    observation_id: str
    url: str
    title: str
    source: str
    published_at: datetime | None
    origin: str
    source_strength: SourceStrength
    claims: tuple[EvidenceClaim, ...] = ()
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.observation_id.strip():
            raise ValueError("ArticleObservation.observation_id must not be empty")
        object.__setattr__(self, "claims", tuple(self.claims))
        mismatched = [
            claim.claim_id
            for claim in self.claims
            if claim.observation_id != self.observation_id
        ]
        if mismatched:
            raise ValueError("All claims must reference their containing observation")

    @staticmethod
    def make_id(*, url: str, source: str, title: str, published_at: datetime | None) -> str:
        payload = {
            "url": str(url or "").strip(),
            "source": _canonical_text(source),
            "title": _canonical_text(title),
            "published_at": published_at.isoformat() if published_at else "",
        }
        return f"observation:v2:{_stable_digest(_json_payload(payload))}"

    def with_claims(self, claims: Iterable[EvidenceClaim]) -> ArticleObservation:
        return ArticleObservation(
            observation_id=self.observation_id,
            url=self.url,
            title=self.title,
            source=self.source,
            published_at=self.published_at,
            origin=self.origin,
            source_strength=self.source_strength,
            claims=tuple(claims),
            schema_version=self.schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "observation_id": self.observation_id,
            "url": self.url,
            "title": self.title,
            "source": self.source,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "origin": self.origin,
            "source_strength": self.source_strength.value,
            "claims": [claim.to_dict() for claim in self.claims],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ArticleObservation:
        published_at = value.get("published_at")
        parsed_published_at = (
            datetime.fromisoformat(str(published_at)) if published_at else None
        )
        expected_observation_id = cls.make_id(
            url=str(value.get("url") or ""),
            source=str(value.get("source") or ""),
            title=str(value.get("title") or ""),
            published_at=parsed_published_at,
        )
        supplied_observation_id = str(value.get("observation_id") or "")
        if (
            supplied_observation_id
            and supplied_observation_id != expected_observation_id
        ):
            raise ValueError(
                "ArticleObservation.observation_id does not match its payload"
            )
        observation_id = supplied_observation_id or expected_observation_id
        observation = cls(
            schema_version=int(value.get("schema_version") or SCHEMA_VERSION),
            observation_id=observation_id,
            url=str(value.get("url") or ""),
            title=str(value.get("title") or ""),
            source=str(value.get("source") or ""),
            published_at=parsed_published_at,
            origin=str(value.get("origin") or ""),
            source_strength=SourceStrength(
                str(value.get("source_strength") or SourceStrength.UNKNOWN.value)
            ),
            claims=tuple(
                EvidenceClaim.from_dict(claim)
                for claim in value.get("claims") or ()
                if isinstance(claim, Mapping)
            ),
        )
        return observation

    @classmethod
    def from_current_item(
        cls,
        item: NewsItem,
        *,
        classified: ClassifiedItem | None = None,
        resolver: IdentityResolver | None = None,
    ) -> ArticleObservation:
        """Adapt current structured fields without interpreting title/snippet text.

        A producer can attach a complete ``event_evidence_v2`` observation to
        metadata. When it is absent, this adapter maps only already-structured
        legacy fields. It deliberately does not run regexes over prose.
        """

        metadata = item.metadata if isinstance(item.metadata, Mapping) else {}
        embedded = metadata.get("event_evidence_v2")
        if isinstance(embedded, Mapping):
            observation_payload = embedded.get("observation", embedded)
            if isinstance(observation_payload, Mapping) and observation_payload.get("claims") is not None:
                observation = cls.from_dict(observation_payload)
                if not _observation_matches_current_item(observation, item):
                    raise EmbeddedEvidenceProvenanceError(
                        "Embedded event evidence provenance does not match the current item"
                    )
                return observation

        source_strength = _legacy_source_strength(item.origin, item.source)
        observation_id = cls.make_id(
            url=item.url,
            source=item.source,
            title=item.title,
            published_at=item.published_at,
        )
        claims: list[EvidenceClaim] = []
        references = tuple(
            reference
            for reference in metadata.get("entity_refs") or ()
            if isinstance(reference, Mapping)
        )

        event_kind = _legacy_event_kind(classified, metadata)
        claims.append(
            EvidenceClaim(
                kind=ClaimKind.EVENT_KIND,
                observation_id=observation_id,
                event_kind=event_kind,
                source_strength=source_strength,
                rule_code="legacy:classified.event_type+control_effect",
            )
        )

        if classified is not None:
            status = _legacy_status(classified.deal_status)
            if status != LifecycleStatus.UNKNOWN:
                claims.append(
                    EvidenceClaim(
                        kind=ClaimKind.STATUS,
                        observation_id=observation_id,
                        status=status,
                        modality=(
                            Modality.SPECULATIVE
                            if status in {LifecycleStatus.RUMOR, LifecycleStatus.CONSIDERING}
                            else Modality.REPORTED
                        ),
                        source_strength=source_strength,
                        rule_code="legacy:classified.deal_status",
                    )
                )
            geography = _legacy_geography(classified.geography)
            if geography != Geography.UNKNOWN:
                claims.append(
                    EvidenceClaim(
                        kind=ClaimKind.GEOGRAPHY,
                        observation_id=observation_id,
                        geography=geography,
                        source_strength=source_strength,
                        rule_code="legacy:classified.geography",
                    )
                )

        roles = metadata.get("transaction_party_roles")
        seen_role_entities: set[tuple[ActorRole, str]] = set()
        if isinstance(roles, Mapping):
            for raw_role, raw_names in roles.items():
                role = _legacy_actor_role(str(raw_role))
                if role is None:
                    continue
                names = raw_names if isinstance(raw_names, (list, tuple, set)) else (raw_names,)
                for raw_name in names:
                    name = str(raw_name or "").strip()
                    if not name:
                        continue
                    entity = EntityRef.from_name(
                        name,
                        resolver=resolver,
                        entity_references=references,
                    )
                    marker = (role, entity.entity_id)
                    if marker in seen_role_entities:
                        continue
                    seen_role_entities.add(marker)
                    claims.append(
                        EvidenceClaim(
                            kind=ClaimKind.ACTOR,
                            observation_id=observation_id,
                            entity=entity,
                            actor_role=role,
                            source_strength=source_strength,
                            rule_code=f"legacy:metadata.transaction_party_roles.{raw_role}",
                        )
                    )

        material = metadata.get("transaction_material_fields")
        if isinstance(material, Mapping):
            for key in ("asset", "business_unit"):
                raw_asset = material.get(key)
                if str(raw_asset or "").strip():
                    asset_identity = str(
                        material.get(f"{key}_id")
                        or metadata.get("transaction_asset_id")
                        or ""
                    ).strip()
                    claims.append(
                        EvidenceClaim(
                            kind=ClaimKind.ASSET,
                            observation_id=observation_id,
                            value=str(raw_asset).strip(),
                            identity_key=asset_identity,
                            source_strength=source_strength,
                            rule_code=f"legacy:metadata.transaction_material_fields.{key}",
                        )
                    )
            amount_specs = (
                ("transaction_amount", AmountRole.DEAL_VALUE),
                ("valuation", AmountRole.VALUATION),
                ("financing_amount", AmountRole.FINANCING),
                ("investment_amount", AmountRole.FUNDING),
                ("capex", AmountRole.CAPEX),
            )
            for key, role in amount_specs:
                raw_amount = material.get(key)
                if raw_amount in (None, ""):
                    continue
                monetary = _structured_monetary_value(raw_amount, metadata)
                claims.append(
                    EvidenceClaim(
                        kind=ClaimKind.AMOUNT,
                        observation_id=observation_id,
                        amount=monetary,
                        amount_role=role,
                        source_strength=source_strength,
                        rule_code=f"legacy:metadata.transaction_material_fields.{key}",
                    )
                )

        generation_value = ""
        generation_identity = ""
        generation_source_key = ""
        for value_key, identity_key in (
            ("event_generation", "event_generation_id"),
            ("funding_round", "funding_round_id"),
            ("ipo_generation", "ipo_generation_id"),
        ):
            value = str(metadata.get(value_key) or "").strip()
            if not value:
                continue
            generation_value = value
            generation_identity = str(metadata.get(identity_key) or "").strip()
            generation_source_key = value_key
            break
        if generation_value:
            claims.append(
                EvidenceClaim(
                    kind=ClaimKind.GENERATION,
                    observation_id=observation_id,
                    value=generation_value,
                    identity_key=generation_identity,
                    source_strength=source_strength,
                    rule_code=f"legacy:metadata.{generation_source_key}",
                )
            )

        policy_topic = str(metadata.get("policy_topic") or "").strip()
        if policy_topic:
            claims.append(
                EvidenceClaim(
                    kind=ClaimKind.POLICY_TOPIC,
                    observation_id=observation_id,
                    value=policy_topic,
                    identity_key=str(
                        metadata.get("policy_identity_id")
                        or metadata.get("policy_topic_id")
                        or ""
                    ).strip(),
                    source_strength=source_strength,
                    rule_code="legacy:metadata.policy_topic",
                )
            )

        return cls(
            observation_id=observation_id,
            url=item.url,
            title=item.title,
            source=item.source,
            published_at=item.published_at,
            origin=item.origin,
            source_strength=source_strength,
            claims=tuple(claims),
        )

    @classmethod
    def from_current_classified(
        cls,
        classified: ClassifiedItem,
        *,
        resolver: IdentityResolver | None = None,
    ) -> ArticleObservation:
        return cls.from_current_item(
            classified.item,
            classified=classified,
            resolver=resolver,
        )


@dataclass(frozen=True, slots=True)
class StableEventIdentityInput:
    event_kind: EventKind
    primary_entity_ids: tuple[str, ...]
    asset_keys: tuple[str, ...] = ()
    generation_key: str = ""
    policy_topic: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "primary_entity_ids", tuple(sorted(set(self.primary_entity_ids))))
        object.__setattr__(
            self,
            "asset_keys",
            tuple(
                sorted(
                    {
                        _canonical_text(value)
                        for value in self.asset_keys
                        if _canonical_text(value)
                    }
                )
            ),
        )
        if not self.primary_entity_ids and not self.asset_keys and not self.policy_topic:
            raise ValueError("Stable event identity requires an entity, asset, or policy topic")

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_kind": self.event_kind.value,
            "primary_entity_ids": list(self.primary_entity_ids),
            "asset_keys": list(self.asset_keys),
            "generation_key": _canonical_text(self.generation_key),
            "policy_topic": _canonical_text(self.policy_topic),
        }

    def event_uuid(self) -> uuid.UUID:
        return uuid.uuid5(EVENT_UUID_NAMESPACE, _json_payload(self.canonical_payload()))

    def event_id(self) -> str:
        return f"event:v2:{self.event_uuid()}"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    severity: IssueSeverity
    message: str
    claim_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "claim_ids": list(self.claim_ids),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ValidationIssue:
        return cls(
            code=str(value.get("code") or ""),
            severity=IssueSeverity(str(value.get("severity") or IssueSeverity.WARNING.value)),
            message=str(value.get("message") or ""),
            claim_ids=tuple(str(item) for item in value.get("claim_ids") or ()),
        )


INVALID_ENTITY_TOKENS = {
    "m&a",
    "mna",
    "전부",
    "일반주주",
    "잔여주식",
    "대상기간",
    "회사명",
    "직업",
    "직위명",
    "내역",
    "거래대상회사",
    "취득일자",
    "양수도주식수",
    "합병법인",
    "피합병법인",
}


TRANSACTION_EVENT_KINDS = {
    EventKind.CONTROL_ACQUISITION,
    EventKind.MERGER,
    EventKind.BUSINESS_TRANSFER,
    EventKind.MINORITY_INVESTMENT,
}

PUBLISHABLE_EVENT_KINDS = {
    *TRANSACTION_EVENT_KINDS,
    EventKind.STARTUP_FUNDING,
    EventKind.IPO,
    EventKind.POLICY,
    EventKind.GOVERNANCE,
}

# These event families can recur for the same company, parties, or asset. A
# producer-assigned generation ID is therefore part of identity; publication
# date is deliberately not a substitute.
GENERATION_REQUIRED_EVENT_KINDS = {
    EventKind.CONTROL_ACQUISITION,
    EventKind.MERGER,
    EventKind.BUSINESS_TRANSFER,
    EventKind.MINORITY_INVESTMENT,
    EventKind.STARTUP_FUNDING,
    EventKind.IPO,
    EventKind.GOVERNANCE,
}


@dataclass(frozen=True, slots=True)
class DealEventCandidate:
    event_kind: EventKind
    observations: tuple[ArticleObservation, ...]
    claims: tuple[EvidenceClaim, ...]
    generation_key: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(self, "claims", tuple(self.claims))
        known_observations = {item.observation_id for item in self.observations}
        if any(claim.observation_id not in known_observations for claim in self.claims):
            raise ValueError("Candidate claims must belong to candidate observations")

    @classmethod
    def from_observations(
        cls,
        observations: Sequence[ArticleObservation],
        *,
        event_kind: EventKind | None = None,
        generation_key: str = "",
    ) -> DealEventCandidate:
        claims = tuple(claim for observation in observations for claim in observation.claims)
        kinds = {
            claim.event_kind
            for claim in claims
            if claim.kind == ClaimKind.EVENT_KIND and claim.is_current_affirmed
        }
        inferred = event_kind
        if inferred is None:
            inferred = next(iter(kinds)) if len(kinds) == 1 else EventKind.UNKNOWN
        generations = {
            _canonical_text(claim.identity_key)
            for claim in claims
            if claim.kind == ClaimKind.GENERATION
            and claim.is_current_affirmed
            and _canonical_text(claim.identity_key)
        }
        inferred_generation = generation_key
        if not inferred_generation and len(generations) == 1:
            inferred_generation = next(iter(generations))
        return cls(
            event_kind=inferred,
            observations=tuple(observations),
            claims=claims,
            generation_key=inferred_generation,
        )

    def effective_claims(self, kind: ClaimKind | None = None) -> tuple[EvidenceClaim, ...]:
        return tuple(
            claim
            for claim in self.claims
            if claim.is_current_affirmed and (kind is None or claim.kind == kind)
        )

    def actor_entities(self, *roles: ActorRole) -> tuple[EntityRef, ...]:
        role_set = set(roles)
        by_id: dict[str, EntityRef] = {}
        for claim in self.effective_claims(ClaimKind.ACTOR):
            if claim.entity is None or (role_set and claim.actor_role not in role_set):
                continue
            by_id.setdefault(claim.entity.entity_id, claim.entity)
        return tuple(by_id[key] for key in sorted(by_id))

    def amount_claims(self, role: AmountRole | None = None) -> tuple[EvidenceClaim, ...]:
        return tuple(
            claim
            for claim in self.effective_claims(ClaimKind.AMOUNT)
            if role is None or claim.amount_role == role
        )

    def deal_price_claims(self) -> tuple[EvidenceClaim, ...]:
        return self.amount_claims(AmountRole.DEAL_VALUE)

    def identity_input(self) -> StableEventIdentityInput:
        asset_claims = self.effective_claims(ClaimKind.ASSET)
        assets = tuple(
            claim.identity_key or _compact_identity_text(claim.value)
            for claim in asset_claims
            if claim.identity_key or _compact_identity_text(claim.value)
        )
        if self.event_kind == EventKind.BUSINESS_TRANSFER:
            # Only producer-assigned canonical asset identities are safe for a
            # business-transfer UUID. Display-label fallbacks would split one
            # unit when headlines paraphrase its name.
            assets = tuple(
                claim.identity_key
                for claim in asset_claims
                if claim.identity_key.strip()
            )
        policy_topics = tuple(
            _canonical_text(claim.identity_key)
            for claim in self.effective_claims(ClaimKind.POLICY_TOPIC)
            if _canonical_text(claim.identity_key)
        )

        if self.event_kind == EventKind.CONTROL_ACQUISITION:
            entities = self.actor_entities(ActorRole.TARGET, ActorRole.ISSUER)
            if not entities:
                entities = self.actor_entities(ActorRole.BUYER, ActorRole.SELLER)
        elif self.event_kind == EventKind.MERGER:
            surviving = self.actor_entities(ActorRole.SURVIVING_COMPANY)
            dissolving = self.actor_entities(ActorRole.DISSOLVING_COMPANY)
            if surviving and dissolving:
                entities = (*surviving, *dissolving)
            else:
                entities = (
                    *self.actor_entities(ActorRole.BUYER),
                    *self.actor_entities(ActorRole.TARGET),
                )
        elif self.event_kind == EventKind.BUSINESS_TRANSFER:
            # A business unit can be sold to different buyers during one sale
            # process. The stable owner/issuer plus canonical asset and explicit
            # generation identify the event without bidder-driven fragmentation.
            entities = self.actor_entities(ActorRole.SELLER, ActorRole.ISSUER)
        elif self.event_kind == EventKind.MINORITY_INVESTMENT:
            entities = self.actor_entities(
                ActorRole.TARGET,
                ActorRole.ISSUER,
                ActorRole.INVESTOR,
            )
        elif self.event_kind in {EventKind.STARTUP_FUNDING, EventKind.IPO}:
            entities = self.actor_entities(ActorRole.ISSUER, ActorRole.TARGET)
        elif self.event_kind == EventKind.FINANCING:
            entities = self.actor_entities(ActorRole.BORROWER, ActorRole.LENDER)
        elif self.event_kind in {EventKind.GOVERNANCE, EventKind.ASSET_SALE}:
            entities = self.actor_entities(ActorRole.SUBJECT, ActorRole.TARGET, ActorRole.SELLER)
        elif self.event_kind == EventKind.POLICY:
            entities = ()
        else:
            entities = self.actor_entities()

        return StableEventIdentityInput(
            event_kind=self.event_kind,
            primary_entity_ids=tuple(entity.entity_id for entity in entities),
            asset_keys=assets,
            generation_key=self.generation_key,
            policy_topic=policy_topics[0] if len(set(policy_topics)) == 1 else "",
        )

    def event_id(self) -> str:
        return self.identity_input().event_id()

    def validation_issues(self) -> tuple[ValidationIssue, ...]:
        issues: list[ValidationIssue] = []
        active = self.effective_claims()

        event_kind_claims = {
            claim.event_kind
            for claim in active
            if claim.kind == ClaimKind.EVENT_KIND and claim.event_kind is not None
        }
        if len(event_kind_claims) > 1:
            claims = tuple(
                claim.claim_id for claim in active if claim.kind == ClaimKind.EVENT_KIND
            )
            issues.append(
                ValidationIssue(
                    code="conflicting-event-kind",
                    severity=IssueSeverity.ERROR,
                    message="Evidence assigns more than one current event kind.",
                    claim_ids=claims,
                )
            )
        elif len(event_kind_claims) == 1:
            evidenced_kind = next(iter(event_kind_claims))
            if evidenced_kind != self.event_kind:
                issues.append(
                    ValidationIssue(
                        code="candidate-event-kind-mismatch",
                        severity=IssueSeverity.ERROR,
                        message=(
                            "Candidate event kind differs from its unique active "
                            "event-kind evidence."
                        ),
                        claim_ids=tuple(
                            claim.claim_id
                            for claim in active
                            if claim.kind == ClaimKind.EVENT_KIND
                        ),
                    )
                )
        elif self.event_kind in PUBLISHABLE_EVENT_KINDS:
            issues.append(
                ValidationIssue(
                    code="missing-event-kind-evidence",
                    severity=IssueSeverity.ERROR,
                    message="Publishable candidates require active event-kind evidence.",
                )
            )
        if self.event_kind == EventKind.POLICY and any(
            kind in TRANSACTION_EVENT_KINDS for kind in event_kind_claims
        ):
            issues.append(
                ValidationIssue(
                    code="policy-deal-conflict",
                    severity=IssueSeverity.ERROR,
                    message="A policy topic cannot also be emitted as a transaction.",
                )
            )

        policy_identity_claims = {
            _canonical_text(claim.identity_key)
            for claim in active
            if claim.kind == ClaimKind.POLICY_TOPIC
            and _canonical_text(claim.identity_key)
        }
        if self.event_kind == EventKind.POLICY and not policy_identity_claims:
            issues.append(
                ValidationIssue(
                    code="missing-canonical-policy-identity",
                    severity=IssueSeverity.ERROR,
                    message=(
                        "Policy publication requires a producer-assigned canonical "
                        "bill or instrument identity."
                    ),
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.POLICY_TOPIC
                    ),
                )
            )
        elif len(policy_identity_claims) > 1:
            issues.append(
                ValidationIssue(
                    code="conflicting-canonical-policy-identity",
                    severity=IssueSeverity.ERROR,
                    message="Evidence contains more than one canonical policy identity.",
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.POLICY_TOPIC
                    ),
                )
            )

        invalid_actor_claims = tuple(
            claim.claim_id
            for claim in active
            if claim.kind == ClaimKind.ACTOR
            and claim.entity is not None
            and _compact_identity_text(claim.entity.display_name)
            in {_compact_identity_text(value) for value in INVALID_ENTITY_TOKENS}
        )
        if invalid_actor_claims:
            issues.append(
                ValidationIssue(
                    code="invalid-actor-token",
                    severity=IssueSeverity.ERROR,
                    message="A generic label or table header was used as an entity.",
                    claim_ids=invalid_actor_claims,
                )
            )

        for role in AmountRole:
            values: dict[str, list[str]] = {}
            for claim in self.amount_claims(role):
                if claim.amount is None:
                    continue
                values.setdefault(claim.amount.canonical_key(), []).append(claim.claim_id)
            if len(values) > 1:
                issues.append(
                    ValidationIssue(
                        code=f"conflicting-{role.value}-amounts",
                        severity=IssueSeverity.ERROR if role == AmountRole.DEAL_VALUE else IssueSeverity.WARNING,
                        message=f"Current evidence has conflicting {role.value} amounts.",
                        claim_ids=tuple(item for ids in values.values() for item in ids),
                    )
                )

        geography_claims = {
            claim.geography
            for claim in active
            if claim.kind == ClaimKind.GEOGRAPHY
            and claim.geography not in {None, Geography.UNKNOWN}
        }
        if len(geography_claims) > 1:
            issues.append(
                ValidationIssue(
                    code="conflicting-geography",
                    severity=IssueSeverity.ERROR,
                    message="Current evidence has incompatible geography assignments.",
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.GEOGRAPHY
                    ),
                )
            )

        generation_claims = {
            _canonical_text(claim.identity_key)
            for claim in active
            if claim.kind == ClaimKind.GENERATION
            and _canonical_text(claim.identity_key)
        }
        if len(generation_claims) > 1:
            issues.append(
                ValidationIssue(
                    code="conflicting-event-generation",
                    severity=IssueSeverity.ERROR,
                    message="Evidence refers to more than one transaction generation.",
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.GENERATION
                    ),
                )
            )
        elif len(generation_claims) == 1 and (
            _canonical_text(self.generation_key) != next(iter(generation_claims))
        ):
            issues.append(
                ValidationIssue(
                    code="candidate-generation-mismatch",
                    severity=IssueSeverity.ERROR,
                    message=(
                        "Candidate generation differs from its unique active "
                        "generation evidence."
                    ),
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.GENERATION
                    ),
                )
            )

        if (
            self.event_kind in GENERATION_REQUIRED_EVENT_KINDS
            and not generation_claims
        ):
            issues.append(
                ValidationIssue(
                    code="missing-canonical-event-generation",
                    severity=IssueSeverity.ERROR,
                    message=(
                        "This repeatable event family requires a producer-assigned "
                        "canonical generation identity."
                    ),
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.GENERATION
                    ),
                )
            )

        if Geography.KOREA_LINKED_CROSS_BORDER in geography_claims:
            country_codes = {
                claim.entity.country_code.upper()
                for claim in active
                if claim.kind == ClaimKind.ACTOR
                and claim.entity is not None
                and claim.entity.country_code
            }
            if "KR" not in country_codes or not (country_codes - {"KR"}):
                issues.append(
                    ValidationIssue(
                        code="crossborder-parties-unverified",
                        severity=IssueSeverity.WARNING,
                        message=(
                            "Cross-border classification requires a verified Korean "
                            "party and a verified non-Korean party."
                        ),
                        claim_ids=tuple(
                            claim.claim_id
                            for claim in active
                            if claim.kind in {ClaimKind.ACTOR, ClaimKind.GEOGRAPHY}
                        ),
                    )
                )

        statuses = {
            claim.status: claim
            for claim in active
            if claim.kind == ClaimKind.STATUS and claim.status is not None
        }
        terminal = {
            LifecycleStatus.COMPLETED,
            LifecycleStatus.FAILED,
            LifecycleStatus.WITHDRAWN,
            LifecycleStatus.DENIED,
        }
        terminal_present = terminal.intersection(statuses)
        if len(terminal_present) > 1:
            issues.append(
                ValidationIssue(
                    code="conflicting-terminal-status",
                    severity=IssueSeverity.ERROR,
                    message="Failure, withdrawal, denial, and completion are distinct outcomes.",
                    claim_ids=tuple(statuses[value].claim_id for value in sorted(terminal_present, key=lambda x: x.value)),
                )
            )

        nonterminal_present = set(statuses) - terminal
        if terminal_present and nonterminal_present:
            issues.append(
                ValidationIssue(
                    code="conflicting-terminal-current-status",
                    severity=IssueSeverity.ERROR,
                    message=(
                        "A terminal outcome and a different current lifecycle "
                        "status cannot both be active."
                    ),
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if claim.kind == ClaimKind.STATUS
                    ),
                )
            )

        if self.event_kind == EventKind.MERGER:
            surviving = self.actor_entities(ActorRole.SURVIVING_COMPANY)
            dissolving = self.actor_entities(ActorRole.DISSOLVING_COMPANY)
            buyers = self.actor_entities(ActorRole.BUYER)
            targets = self.actor_entities(ActorRole.TARGET)
            role_complete = bool(
                (
                    surviving
                    and dissolving
                    and {item.entity_id for item in surviving}
                    .isdisjoint(item.entity_id for item in dissolving)
                )
                or (
                    buyers
                    and targets
                    and {item.entity_id for item in buyers}
                    .isdisjoint(item.entity_id for item in targets)
                )
            )
            if not role_complete:
                issues.append(
                    ValidationIssue(
                        code="incomplete-merger-core-roles",
                        severity=IssueSeverity.ERROR,
                        message=(
                            "A merger requires distinct surviving/dissolving "
                            "companies or distinct buyer/target roles."
                        ),
                        claim_ids=tuple(
                            claim.claim_id
                            for claim in active
                            if claim.kind == ClaimKind.ACTOR
                        ),
                    )
                )

        if self.event_kind == EventKind.BUSINESS_TRANSFER:
            owner_entities = self.actor_entities(ActorRole.SELLER, ActorRole.ISSUER)
            canonical_assets = tuple(
                claim
                for claim in self.effective_claims(ClaimKind.ASSET)
                if claim.identity_key.strip()
            )
            missing_parts: list[str] = []
            if not owner_entities:
                missing_parts.append("seller-or-issuer")
            if not canonical_assets:
                missing_parts.append("canonical-asset-id")
            if not generation_claims:
                missing_parts.append("generation")
            if missing_parts:
                issues.append(
                    ValidationIssue(
                        code="incomplete-business-transfer-identity",
                        severity=IssueSeverity.ERROR,
                        message=(
                            "Business transfer identity is missing: "
                            + ", ".join(missing_parts)
                        ),
                        claim_ids=tuple(
                            claim.claim_id
                            for claim in active
                            if claim.kind in {ClaimKind.ACTOR, ClaimKind.ASSET, ClaimKind.GENERATION}
                        ),
                    )
                )

        if self.event_kind in PUBLISHABLE_EVENT_KINDS:
            try:
                self.identity_input()
            except ValueError:
                issues.append(
                    ValidationIssue(
                        code="insufficient-event-identity",
                        severity=IssueSeverity.ERROR,
                        message="Transaction lacks a validated target, asset, or party identity.",
                    )
                )

        if any(not claim.rule_code and claim.span is None for claim in active):
            issues.append(
                ValidationIssue(
                    code="claim-missing-provenance",
                    severity=IssueSeverity.WARNING,
                    message="At least one claim has neither a rule code nor an evidence span.",
                    claim_ids=tuple(
                        claim.claim_id
                        for claim in active
                        if not claim.rule_code and claim.span is None
                    ),
                )
            )

        return tuple(sorted(issues, key=lambda issue: (issue.severity.value, issue.code)))

    def to_dict(self) -> dict[str, Any]:
        try:
            event_id: str | None = self.event_id()
        except ValueError:
            event_id = None
        return {
            "schema_version": self.schema_version,
            "event_id": event_id,
            "event_kind": self.event_kind.value,
            "generation_key": self.generation_key,
            "observations": [observation.to_dict() for observation in self.observations],
            "claims": [claim.to_dict() for claim in self.claims],
            "validation_issues": [issue.to_dict() for issue in self.validation_issues()],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> DealEventCandidate:
        observations = tuple(
            ArticleObservation.from_dict(item)
            for item in value.get("observations") or ()
            if isinstance(item, Mapping)
        )
        # Candidate-level claims are authoritative. Falling back to observation
        # claims keeps older v2 snapshots readable during schema rollout.
        raw_claims = value.get("claims")
        claims = (
            tuple(
                EvidenceClaim.from_dict(item)
                for item in raw_claims
                if isinstance(item, Mapping)
            )
            if isinstance(raw_claims, list)
            else tuple(claim for observation in observations for claim in observation.claims)
        )
        return cls(
            schema_version=int(value.get("schema_version") or SCHEMA_VERSION),
            event_kind=EventKind(str(value.get("event_kind") or EventKind.UNKNOWN.value)),
            generation_key=str(value.get("generation_key") or ""),
            observations=observations,
            claims=claims,
        )


@dataclass(frozen=True, slots=True)
class StatusTransitionDecision:
    previous: LifecycleStatus
    proposed: LifecycleStatus
    allowed: bool
    material: bool
    reason: str


TERMINAL_STATUSES = {
    LifecycleStatus.COMPLETED,
    LifecycleStatus.FAILED,
    LifecycleStatus.WITHDRAWN,
    LifecycleStatus.DENIED,
}

ALLOWED_STATUS_TRANSITIONS = {
    LifecycleStatus.UNKNOWN: set(LifecycleStatus),
    LifecycleStatus.RUMOR: set(LifecycleStatus) - {LifecycleStatus.UNKNOWN},
    LifecycleStatus.CONSIDERING: {
        LifecycleStatus.CONSIDERING,
        LifecycleStatus.BIDDING,
        LifecycleStatus.PREFERRED_BIDDER,
        LifecycleStatus.SIGNED,
        LifecycleStatus.REGULATORY_REVIEW,
        LifecycleStatus.APPROVED,
        LifecycleStatus.COMPLETED,
        LifecycleStatus.FAILED,
        LifecycleStatus.WITHDRAWN,
        LifecycleStatus.DENIED,
    },
    LifecycleStatus.BIDDING: {
        LifecycleStatus.BIDDING,
        LifecycleStatus.PREFERRED_BIDDER,
        LifecycleStatus.SIGNED,
        LifecycleStatus.REGULATORY_REVIEW,
        LifecycleStatus.APPROVED,
        LifecycleStatus.COMPLETED,
        LifecycleStatus.FAILED,
        LifecycleStatus.WITHDRAWN,
        LifecycleStatus.DENIED,
    },
    LifecycleStatus.PREFERRED_BIDDER: {
        LifecycleStatus.PREFERRED_BIDDER,
        LifecycleStatus.SIGNED,
        LifecycleStatus.REGULATORY_REVIEW,
        LifecycleStatus.APPROVED,
        LifecycleStatus.COMPLETED,
        LifecycleStatus.FAILED,
        LifecycleStatus.WITHDRAWN,
        LifecycleStatus.DENIED,
    },
    LifecycleStatus.SIGNED: {
        LifecycleStatus.SIGNED,
        LifecycleStatus.REGULATORY_REVIEW,
        LifecycleStatus.APPROVED,
        LifecycleStatus.COMPLETED,
        LifecycleStatus.FAILED,
        LifecycleStatus.WITHDRAWN,
    },
    LifecycleStatus.REGULATORY_REVIEW: {
        LifecycleStatus.REGULATORY_REVIEW,
        LifecycleStatus.APPROVED,
        LifecycleStatus.COMPLETED,
        LifecycleStatus.FAILED,
        LifecycleStatus.WITHDRAWN,
    },
    LifecycleStatus.APPROVED: {
        LifecycleStatus.APPROVED,
        LifecycleStatus.COMPLETED,
        LifecycleStatus.FAILED,
        LifecycleStatus.WITHDRAWN,
    },
    **{status: {status} for status in TERMINAL_STATUSES},
}


def evaluate_status_transition(
    previous: LifecycleStatus,
    proposed_claim: EvidenceClaim,
) -> StatusTransitionDecision:
    if proposed_claim.kind != ClaimKind.STATUS or proposed_claim.status is None:
        raise ValueError("Status transition requires a status claim")
    proposed = proposed_claim.status
    if proposed_claim.negation != Negation.AFFIRMED:
        return StatusTransitionDecision(previous, proposed, False, False, "negated-or-unknown-claim")
    if proposed_claim.currentness != Currentness.CURRENT:
        return StatusTransitionDecision(previous, proposed, False, False, "non-current-claim")
    if (
        proposed in TERMINAL_STATUSES
        and proposed_claim.modality in {Modality.SPECULATIVE, Modality.CONDITIONAL, Modality.UNKNOWN}
    ):
        return StatusTransitionDecision(previous, proposed, False, False, "terminal-status-not-asserted")
    allowed = proposed in ALLOWED_STATUS_TRANSITIONS.get(previous, set())
    return StatusTransitionDecision(
        previous=previous,
        proposed=proposed,
        allowed=allowed,
        material=allowed and previous != proposed,
        reason="allowed" if allowed else "backward-or-terminal-transition",
    )


@dataclass(frozen=True, slots=True)
class EditorialDecision:
    disposition: EditorialDisposition
    reason_codes: tuple[str, ...]
    event_id: str | None = None
    section: str = ""
    selected_claim_ids: tuple[str, ...] = ()
    decided_by: str = "event-model-v2"

    @classmethod
    def evaluate(cls, candidate: DealEventCandidate) -> EditorialDecision:
        issues = candidate.validation_issues()
        errors = tuple(issue.code for issue in issues if issue.severity == IssueSeverity.ERROR)
        warnings = tuple(issue.code for issue in issues if issue.severity == IssueSeverity.WARNING)
        try:
            event_id = candidate.event_id()
        except ValueError:
            event_id = None

        if candidate.event_kind in PUBLISHABLE_EVENT_KINDS and event_id is None:
            return cls(
                EditorialDisposition.QUARANTINE,
                tuple(dict.fromkeys((*errors, "missing-publishable-event-id"))),
                event_id=None,
            )
        if errors:
            return cls(EditorialDisposition.QUARANTINE, errors, event_id=event_id)
        if candidate.event_kind in {
            EventKind.NON_DEAL,
            EventKind.FINANCING,
            EventKind.ASSET_SALE,
        }:
            return cls(
                EditorialDisposition.EXCLUDE,
                (f"non-briefing-kind:{candidate.event_kind.value}",),
                event_id=event_id,
            )
        if candidate.event_kind == EventKind.UNKNOWN or warnings:
            return cls(
                EditorialDisposition.REVIEW,
                warnings or ("unknown-event-kind",),
                event_id=event_id,
            )
        section = {
            EventKind.POLICY: "지배구조·승계·제도",
            EventKind.GOVERNANCE: "지배구조·승계·제도",
            EventKind.STARTUP_FUNDING: "스타트업·IPO",
            EventKind.IPO: "스타트업·IPO",
            EventKind.MINORITY_INVESTMENT: "지분투자",
        }.get(candidate.event_kind, "M&A")
        return cls(
            EditorialDisposition.AUTO_SEND,
            ("validated",),
            event_id=event_id,
            section=section,
            selected_claim_ids=tuple(claim.claim_id for claim in candidate.effective_claims()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "disposition": self.disposition.value,
            "reason_codes": list(self.reason_codes),
            "event_id": self.event_id,
            "section": self.section,
            "selected_claim_ids": list(self.selected_claim_ids),
            "decided_by": self.decided_by,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EditorialDecision:
        return cls(
            disposition=EditorialDisposition(str(value.get("disposition"))),
            reason_codes=tuple(str(item) for item in value.get("reason_codes") or ()),
            event_id=str(value.get("event_id")) if value.get("event_id") else None,
            section=str(value.get("section") or ""),
            selected_claim_ids=tuple(
                str(item) for item in value.get("selected_claim_ids") or ()
            ),
            decided_by=str(value.get("decided_by") or "event-model-v2"),
        )


def _legacy_event_kind(
    classified: ClassifiedItem | None,
    metadata: Mapping[str, Any] | None = None,
) -> EventKind:
    transaction_type = _canonical_text(
        str((metadata or {}).get("transaction_type") or "")
    ).replace("_", "-")
    explicit_types = {
        "merger": EventKind.MERGER,
        "company-merger": EventKind.MERGER,
        "합병": EventKind.MERGER,
        "asset-transfer": EventKind.BUSINESS_TRANSFER,
        "business-transfer": EventKind.BUSINESS_TRANSFER,
        "사업양수도": EventKind.BUSINESS_TRANSFER,
        "strategic-stake": EventKind.MINORITY_INVESTMENT,
        "minority-stake": EventKind.MINORITY_INVESTMENT,
        "acquisition": EventKind.CONTROL_ACQUISITION,
        "control-acquisition": EventKind.CONTROL_ACQUISITION,
        "takeover": EventKind.CONTROL_ACQUISITION,
    }
    if transaction_type in explicit_types:
        return explicit_types[transaction_type]
    if classified is None:
        return EventKind.UNKNOWN
    event_type = str(classified.event_type or "")
    control = str(classified.control_effect or "")
    if event_type == "mna":
        if control == "business_transfer":
            return EventKind.BUSINESS_TRANSFER
        if control == "internal_reorganization":
            return EventKind.MERGER
        return EventKind.CONTROL_ACQUISITION
    return {
        "minority_equity": EventKind.MINORITY_INVESTMENT,
        "startup_funding": EventKind.STARTUP_FUNDING,
        "ipo": EventKind.IPO,
        "governance": EventKind.GOVERNANCE,
        "non_deal": EventKind.NON_DEAL,
        "review": EventKind.UNKNOWN,
        "unknown": EventKind.UNKNOWN,
    }.get(event_type, EventKind.UNKNOWN)


def _observation_matches_current_item(
    observation: ArticleObservation,
    item: NewsItem,
) -> bool:
    """Bind an embedded observation to the exact article that carries it.

    Embedded evidence is an optimization for a producer that already emitted
    v2 claims.  It must never act as a cross-article pointer: accepting a stale
    observation would give the current cluster claims, identities, and source
    strength belonging to another article.
    """

    return bool(
        str(observation.url or "").strip() == str(item.url or "").strip()
        and _canonical_text(observation.title) == _canonical_text(item.title)
        and _canonical_text(observation.source) == _canonical_text(item.source)
        and _canonical_text(observation.origin) == _canonical_text(item.origin)
        and observation.published_at == item.published_at
    )


def _legacy_status(value: str) -> LifecycleStatus:
    return {
        "rumor": LifecycleStatus.RUMOR,
        "considering": LifecycleStatus.CONSIDERING,
        "process": LifecycleStatus.BIDDING,
        "preferred_bidder": LifecycleStatus.PREFERRED_BIDDER,
        "signed": LifecycleStatus.SIGNED,
        "announced": LifecycleStatus.SIGNED,
        "regulatory_review": LifecycleStatus.REGULATORY_REVIEW,
        "approved": LifecycleStatus.APPROVED,
        "completed": LifecycleStatus.COMPLETED,
        "failed": LifecycleStatus.FAILED,
        "withdrawn": LifecycleStatus.WITHDRAWN,
        "denied": LifecycleStatus.DENIED,
    }.get(str(value or ""), LifecycleStatus.UNKNOWN)


def _legacy_geography(value: str) -> Geography:
    return {
        "domestic": Geography.DOMESTIC,
        "inbound": Geography.KOREA_LINKED_CROSS_BORDER,
        "outbound": Geography.KOREA_LINKED_CROSS_BORDER,
        "cross_border": Geography.KOREA_LINKED_CROSS_BORDER,
        "foreign": Geography.FOREIGN,
    }.get(str(value or ""), Geography.UNKNOWN)


def _legacy_actor_role(value: str) -> ActorRole | None:
    aliases = {
        "acquirer": ActorRole.BUYER,
        "acquiring_company": ActorRole.BUYER,
        "transferor": ActorRole.SELLER,
        "transferee": ActorRole.BUYER,
        "company": ActorRole.SUBJECT,
    }
    if value in aliases:
        return aliases[value]
    try:
        return ActorRole(value)
    except ValueError:
        return None


def _legacy_source_strength(origin: str, source: str) -> SourceStrength:
    normalized_origin = str(origin or "").lower()
    normalized_source = str(source or "").lower()
    if normalized_origin == "dart" or "dart" in normalized_source:
        return SourceStrength.OFFICIAL_FILING
    if normalized_origin in {"company_release", "press_release"}:
        return SourceStrength.COMPANY_STATEMENT
    if normalized_origin in {"regulator", "government"}:
        return SourceStrength.REGULATOR
    if normalized_origin in {"naver_news", "news_search"}:
        return SourceStrength.SECONDARY_REPORTING
    return SourceStrength.UNKNOWN


def _structured_monetary_value(
    raw_value: Any,
    metadata: Mapping[str, Any],
) -> MonetaryValue:
    currency = str(metadata.get("transaction_currency") or "KRW")
    if isinstance(raw_value, Mapping):
        return MonetaryValue.from_dict(raw_value)
    raw_text = str(raw_value).strip()
    # This is a structured numeric field adapter, not prose extraction. Values
    # containing Korean unit words remain unnormalized until a producer supplies
    # an explicit normalized value.
    try:
        numeric = Decimal(raw_text.replace(",", ""))
    except (InvalidOperation, ValueError):
        numeric = None
    return MonetaryValue(value=numeric, currency=currency, raw_text=raw_text)
