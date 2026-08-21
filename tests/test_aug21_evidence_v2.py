from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from decimal import Decimal

from newsclipper.entity_identity import EntityRegistry
from newsclipper.event_model_v2 import (
    ActorRole,
    AmountRole,
    ArticleObservation,
    ClaimKind,
    Currentness,
    DealEventCandidate,
    EditorialDecision,
    EditorialDisposition,
    EmbeddedEvidenceProvenanceError,
    EntityRef,
    EventKind,
    EvidenceClaim,
    EvidenceSpan,
    Geography,
    IssueSeverity,
    LifecycleStatus,
    Modality,
    MonetaryValue,
    Negation,
    SourceStrength,
    evaluate_status_transition,
)
from newsclipper.models import ClassifiedItem, NewsItem


NOW = datetime(2026, 8, 21, 8, 10, tzinfo=timezone.utc)


def _observation(
    title: str,
    *,
    slug: str,
    claims_builder,
    source_strength: SourceStrength = SourceStrength.PRIMARY_REPORTING,
) -> ArticleObservation:
    url = f"https://example.com/{slug}"
    observation_id = ArticleObservation.make_id(
        url=url,
        source="Example News",
        title=title,
        published_at=NOW,
    )
    claims = tuple(claims_builder(observation_id))
    return ArticleObservation(
        observation_id=observation_id,
        url=url,
        title=title,
        source="Example News",
        published_at=NOW,
        origin="naver_news",
        source_strength=source_strength,
        claims=claims,
    )


def _kind(observation_id: str, kind: EventKind) -> EvidenceClaim:
    return EvidenceClaim(
        kind=ClaimKind.EVENT_KIND,
        observation_id=observation_id,
        event_kind=kind,
        source_strength=SourceStrength.PRIMARY_REPORTING,
        rule_code="test:event-kind",
    )


def _actor(
    observation_id: str,
    name: str,
    role: ActorRole,
    *,
    resolver=None,
) -> EvidenceClaim:
    return EvidenceClaim(
        kind=ClaimKind.ACTOR,
        observation_id=observation_id,
        entity=EntityRef.from_name(name, resolver=resolver),
        actor_role=role,
        source_strength=SourceStrength.PRIMARY_REPORTING,
        rule_code=f"test:actor:{role.value}",
    )


def _status(
    observation_id: str,
    status: LifecycleStatus,
    *,
    modality: Modality = Modality.ASSERTED,
    negation: Negation = Negation.AFFIRMED,
    currentness: Currentness = Currentness.CURRENT,
) -> EvidenceClaim:
    return EvidenceClaim(
        kind=ClaimKind.STATUS,
        observation_id=observation_id,
        status=status,
        modality=modality,
        negation=negation,
        currentness=currentness,
        source_strength=SourceStrength.PRIMARY_REPORTING,
        rule_code="test:status",
    )


class Aug21EvidenceModelV2Test(unittest.TestCase):
    def test_embedded_observation_must_match_its_current_article(self) -> None:
        embedded = ArticleObservation(
            observation_id=ArticleObservation.make_id(
                url="https://old.example/article",
                source="Old News",
                title="이전 기사",
                published_at=NOW,
            ),
            url="https://old.example/article",
            title="이전 기사",
            source="Old News",
            published_at=NOW,
            origin="naver_news",
            source_strength=SourceStrength.SECONDARY_REPORTING,
        )
        current = NewsItem(
            title="현재 기사",
            url="https://new.example/article",
            source="New News",
            published_at=NOW,
            origin="naver_news",
            metadata={"event_evidence_v2": embedded.to_dict()},
        )

        with self.assertRaises(EmbeddedEvidenceProvenanceError):
            ArticleObservation.from_current_item(current)

        matching = NewsItem(
            title=embedded.title,
            url=embedded.url,
            source=embedded.source,
            published_at=embedded.published_at,
            origin=embedded.origin,
            metadata={"event_evidence_v2": embedded.to_dict()},
        )
        self.assertEqual(
            ArticleObservation.from_current_item(matching),
            embedded,
        )

    def test_candidate_kind_and_generation_must_match_active_evidence(self) -> None:
        observation = _observation(
            "그래파이 시리즈A 투자 유치",
            slug="candidate-evidence-mismatch",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.STARTUP_FUNDING),
                _actor(oid, "그래파이", ActorRole.ISSUER),
                EvidenceClaim(
                    kind=ClaimKind.GENERATION,
                    observation_id=oid,
                    value="series-a-2026",
                    identity_key="generation:graphai:series-a:2026",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:generation",
                ),
            ),
        )
        candidate = DealEventCandidate.from_observations(
            [observation],
            event_kind=EventKind.IPO,
            generation_key="generation:graphai:series-b:2026",
        )

        codes = {issue.code for issue in candidate.validation_issues()}
        self.assertIn("candidate-event-kind-mismatch", codes)
        self.assertIn("candidate-generation-mismatch", codes)
        self.assertEqual(
            EditorialDecision.evaluate(candidate).disposition,
            EditorialDisposition.QUARANTINE,
        )

    def test_every_publishable_kind_without_event_identity_is_quarantined(self) -> None:
        for event_kind in (EventKind.STARTUP_FUNDING, EventKind.POLICY):
            with self.subTest(event_kind=event_kind):
                observation = _observation(
                    f"identity missing {event_kind.value}",
                    slug=f"missing-{event_kind.value}",
                    claims_builder=lambda oid, event_kind=event_kind: (
                        _kind(oid, event_kind),
                    ),
                )
                candidate = DealEventCandidate.from_observations([observation])
                decision = EditorialDecision.evaluate(candidate)

                self.assertEqual(decision.disposition, EditorialDisposition.QUARANTINE)
                self.assertIsNone(decision.event_id)
                self.assertIn("missing-publishable-event-id", decision.reason_codes)

    def test_incomplete_merger_roles_are_quarantined(self) -> None:
        incomplete = _observation(
            "현대엔지니어링 합병 결정",
            slug="incomplete-merger",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.MERGER),
                _actor(oid, "현대엔지니어링", ActorRole.SURVIVING_COMPANY),
            ),
        )
        complete = _observation(
            "현대엔지니어링, 한충전 흡수합병",
            slug="complete-merger",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.MERGER),
                _actor(oid, "현대엔지니어링", ActorRole.SURVIVING_COMPANY),
                _actor(oid, "한국전기차충전서비스", ActorRole.DISSOLVING_COMPANY),
                EvidenceClaim(
                    kind=ClaimKind.GENERATION,
                    observation_id=oid,
                    value="2026 합병",
                    identity_key="generation:hyundai-korea-ev:merger:2026",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:generation",
                ),
            ),
        )

        incomplete_candidate = DealEventCandidate.from_observations([incomplete])
        complete_candidate = DealEventCandidate.from_observations([complete])

        self.assertIn(
            "incomplete-merger-core-roles",
            {issue.code for issue in incomplete_candidate.validation_issues()},
        )
        self.assertEqual(
            EditorialDecision.evaluate(incomplete_candidate).disposition,
            EditorialDisposition.QUARANTINE,
        )
        self.assertNotIn(
            "incomplete-merger-core-roles",
            {issue.code for issue in complete_candidate.validation_issues()},
        )

    def test_business_transfer_identity_uses_owner_asset_id_and_generation(self) -> None:
        def candidate(
            *,
            slug: str,
            seller: str = "에이치라인해운",
            buyer: str = "SW해운",
            asset_label: str = "석탄수송사업부",
            asset_id: str = "asset:h-line-coal-shipping",
            generation: str = "2026-divestiture",
        ) -> DealEventCandidate:
            observation = _observation(
                f"{seller}, {asset_label}를 {buyer}에 양도",
                slug=slug,
                claims_builder=lambda oid: (
                    _kind(oid, EventKind.BUSINESS_TRANSFER),
                    _actor(oid, seller, ActorRole.SELLER),
                    _actor(oid, buyer, ActorRole.BUYER),
                    EvidenceClaim(
                        kind=ClaimKind.ASSET,
                        observation_id=oid,
                        value=asset_label,
                        identity_key=asset_id,
                        source_strength=SourceStrength.PRIMARY_REPORTING,
                        rule_code="test:canonical-asset",
                    ),
                    EvidenceClaim(
                        kind=ClaimKind.GENERATION,
                        observation_id=oid,
                        value=generation,
                        identity_key=f"generation:h-line-coal:{generation}",
                        source_strength=SourceStrength.PRIMARY_REPORTING,
                        rule_code="test:generation",
                    ),
                ),
            )
            return DealEventCandidate.from_observations([observation])

        base = candidate(slug="business-base")
        paraphrase = candidate(
            slug="business-paraphrase",
            buyer="다른 우선협상대상자",
            asset_label="석탄 운송 부문",
        )
        other_owner = candidate(slug="business-owner", seller="다른선사")
        other_asset = candidate(
            slug="business-asset",
            asset_id="asset:h-line-lng-shipping",
        )
        other_generation = candidate(
            slug="business-generation",
            generation="2027-divestiture",
        )

        identity = base.identity_input().canonical_payload()
        self.assertEqual(
            identity["primary_entity_ids"],
            ["entity:name:에이치라인해운"],
        )
        self.assertEqual(identity["asset_keys"], ["asset:h-line-coal-shipping"])
        self.assertEqual(
            identity["generation_key"],
            "generation:h-line-coal:2026-divestiture",
        )
        self.assertEqual(base.event_id(), paraphrase.event_id())
        self.assertNotEqual(base.event_id(), other_owner.event_id())
        self.assertNotEqual(base.event_id(), other_asset.event_id())
        self.assertNotEqual(base.event_id(), other_generation.event_id())

    def test_business_transfer_without_canonical_parts_is_quarantined(self) -> None:
        observation = _observation(
            "사업부 양도",
            slug="business-missing-parts",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.BUSINESS_TRANSFER),
                _actor(oid, "인수회사", ActorRole.BUYER),
                EvidenceClaim(
                    kind=ClaimKind.ASSET,
                    observation_id=oid,
                    value="사업부",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:uncanonical-asset",
                ),
            ),
        )
        candidate = DealEventCandidate.from_observations([observation])

        self.assertIn(
            "incomplete-business-transfer-identity",
            {issue.code for issue in candidate.validation_issues()},
        )
        self.assertEqual(
            EditorialDecision.evaluate(candidate).disposition,
            EditorialDisposition.QUARANTINE,
        )

    def test_signed_and_denied_current_statuses_are_quarantined(self) -> None:
        observation = _observation(
            "인수 계약 체결과 인수설 부인이 충돌",
            slug="signed-denied",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.CONTROL_ACQUISITION),
                _actor(oid, "충돌대상", ActorRole.TARGET),
                _status(oid, LifecycleStatus.SIGNED),
                _status(oid, LifecycleStatus.DENIED),
            ),
        )
        candidate = DealEventCandidate.from_observations([observation])

        self.assertIn(
            "conflicting-terminal-current-status",
            {issue.code for issue in candidate.validation_issues()},
        )
        self.assertEqual(
            EditorialDecision.evaluate(candidate).disposition,
            EditorialDisposition.QUARANTINE,
        )

    def test_legacy_adapter_honors_explicit_transaction_type(self) -> None:
        expected = {
            "merger": EventKind.MERGER,
            "asset-transfer": EventKind.BUSINESS_TRANSFER,
            "strategic-stake": EventKind.MINORITY_INVESTMENT,
            "acquisition": EventKind.CONTROL_ACQUISITION,
        }
        for transaction_type, event_kind in expected.items():
            with self.subTest(transaction_type=transaction_type):
                item = NewsItem(
                    title="구조화 거래 유형",
                    url=f"https://example.com/type/{transaction_type}",
                    source="Example News",
                    published_at=NOW,
                    raw_snippet="",
                    origin="naver_news",
                    metadata={"transaction_type": transaction_type},
                )
                classified = ClassifiedItem(
                    item=item,
                    stage="진행 중 딜/매각설",
                    sector="기타",
                    confidence="높음",
                    score=90,
                    summary=item.title,
                    event_type="mna",
                    deal_status="process",
                    control_effect="control_transfer",
                    geography="unknown",
                    story_role="transaction",
                )

                observation = ArticleObservation.from_current_classified(classified)
                kind_claim = observation.claims[0]
                self.assertEqual(kind_claim.kind, ClaimKind.EVENT_KIND)
                self.assertEqual(kind_claim.event_kind, event_kind)

    def test_claim_and_observation_ids_reject_serialized_tampering(self) -> None:
        observation = _observation(
            "한투금융, KDB생명 인수설 부인",
            slug="tamper-check",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.CONTROL_ACQUISITION),
                _actor(oid, "KDB생명", ActorRole.TARGET),
                _status(oid, LifecycleStatus.DENIED),
            ),
        )

        tampered_claim = observation.claims[2].to_dict()
        tampered_claim["status"] = LifecycleStatus.FAILED.value
        with self.assertRaisesRegex(ValueError, "claim_id"):
            EvidenceClaim.from_dict(tampered_claim)

        tampered_observation = observation.to_dict()
        tampered_observation["title"] = "변조된 제목"
        with self.assertRaisesRegex(ValueError, "observation_id"):
            ArticleObservation.from_dict(tampered_observation)

    def test_actor_claim_id_covers_all_entity_identity_fields(self) -> None:
        claim = EvidenceClaim(
            kind=ClaimKind.ACTOR,
            observation_id="observation:v2:entity-integrity",
            entity=EntityRef(
                entity_id="entity:dart:00123456",
                display_name="KDB생명",
                canonical_name="KDB생명보험",
                country_code="KR",
                aliases=("케이디비생명", "KDB Life"),
                identifiers={
                    "dart_corp_code": "00123456",
                    "lei": "TESTLEI0001",
                },
                resolution="official-reference",
            ),
            actor_role=ActorRole.TARGET,
            source_strength=SourceStrength.OFFICIAL_FILING,
            rule_code="test:entity-integrity",
        )
        payload = claim.to_dict()

        def mutate_country(value: dict) -> None:
            value["entity"]["country_code"] = "US"

        def mutate_canonical_name(value: dict) -> None:
            value["entity"]["canonical_name"] = "변조생명보험"

        def mutate_identifier(value: dict) -> None:
            value["entity"]["identifiers"]["dart_corp_code"] = "99999999"

        def mutate_aliases(value: dict) -> None:
            value["entity"]["aliases"].append("변조별칭")

        def mutate_resolution(value: dict) -> None:
            value["entity"]["resolution"] = "unresolved-name"

        for label, mutate in (
            ("country", mutate_country),
            ("canonical_name", mutate_canonical_name),
            ("identifier", mutate_identifier),
            ("aliases", mutate_aliases),
            ("resolution", mutate_resolution),
        ):
            with self.subTest(field=label):
                tampered = json.loads(json.dumps(payload, ensure_ascii=False))
                mutate(tampered)
                with self.assertRaisesRegex(ValueError, "claim_id"):
                    EvidenceClaim.from_dict(tampered)

        restored = EvidenceClaim.from_dict(
            json.loads(json.dumps(payload, ensure_ascii=False))
        )
        self.assertEqual(restored, claim)
        self.assertEqual(restored.claim_id, claim.claim_id)

    def test_amount_claim_id_covers_raw_evidence_text(self) -> None:
        claim = EvidenceClaim(
            kind=ClaimKind.AMOUNT,
            observation_id="observation:v2:amount-integrity",
            amount=MonetaryValue(
                value=Decimal("100000000000"),
                currency="KRW",
                raw_text="1,000억 원",
            ),
            amount_role=AmountRole.DEAL_VALUE,
            source_strength=SourceStrength.PRIMARY_REPORTING,
            rule_code="test:amount-integrity",
        )
        tampered = claim.to_dict()
        tampered["amount"]["raw_text"] = "9,000억 원"

        with self.assertRaisesRegex(ValueError, "claim_id"):
            EvidenceClaim.from_dict(tampered)

    def test_merger_uuid_ignores_optional_buyer_and_seller_evidence(self) -> None:
        def merger(slug: str, include_optional_roles: bool) -> DealEventCandidate:
            def claims(observation_id: str) -> tuple[EvidenceClaim, ...]:
                core = (
                    _kind(observation_id, EventKind.MERGER),
                    _actor(
                        observation_id,
                        "현대엔지니어링",
                        ActorRole.SURVIVING_COMPANY,
                    ),
                    _actor(
                        observation_id,
                        "한국전기차충전서비스",
                        ActorRole.DISSOLVING_COMPANY,
                    ),
                    EvidenceClaim(
                        kind=ClaimKind.GENERATION,
                        observation_id=observation_id,
                        value="2026 흡수합병",
                        identity_key="generation:hyundai-korea-ev:merger:2026",
                        source_strength=SourceStrength.PRIMARY_REPORTING,
                        rule_code="test:generation",
                    ),
                )
                if not include_optional_roles:
                    return core
                return (
                    *core,
                    _actor(observation_id, "현대엔지니어링", ActorRole.BUYER),
                    _actor(observation_id, "매각주주", ActorRole.SELLER),
                )

            observation = _observation(
                "현대엔지니어링과 한충전 합병",
                slug=slug,
                claims_builder=claims,
            )
            return DealEventCandidate.from_observations([observation])

        core_only = merger("merger-core", False)
        with_optional_roles = merger("merger-extra-roles", True)

        self.assertEqual(core_only.event_id(), with_optional_roles.event_id())
        self.assertEqual(
            core_only.identity_input().primary_entity_ids,
            with_optional_roles.identity_input().primary_entity_ids,
        )

    def test_repeatable_funding_and_acquisition_require_canonical_generation(self) -> None:
        cases = (
            (EventKind.STARTUP_FUNDING, ActorRole.ISSUER, "그래파이"),
            (EventKind.CONTROL_ACQUISITION, ActorRole.TARGET, "KDB생명"),
        )
        for event_kind, role, company in cases:
            with self.subTest(event_kind=event_kind):
                missing = _observation(
                    f"{company} 2026년 거래",
                    slug=f"generation-missing-{event_kind.value}",
                    claims_builder=lambda oid, event_kind=event_kind, role=role, company=company: (
                        _kind(oid, event_kind),
                        _actor(oid, company, role),
                        EvidenceClaim(
                            kind=ClaimKind.GENERATION,
                            observation_id=oid,
                            value="2026 거래",
                            # A date-like display label is not a canonical ID.
                            identity_key="",
                            source_strength=SourceStrength.PRIMARY_REPORTING,
                            rule_code="test:generation-label-only",
                        ),
                    ),
                )
                missing_candidate = DealEventCandidate.from_observations([missing])

                self.assertIn(
                    "missing-canonical-event-generation",
                    {issue.code for issue in missing_candidate.validation_issues()},
                )
                self.assertEqual(
                    EditorialDecision.evaluate(missing_candidate).disposition,
                    EditorialDisposition.QUARANTINE,
                )

                def canonical(generation_id: str, slug: str) -> DealEventCandidate:
                    observation = _observation(
                        f"{company} 거래",
                        slug=slug,
                        claims_builder=lambda oid: (
                            _kind(oid, event_kind),
                            _actor(oid, company, role),
                            EvidenceClaim(
                                kind=ClaimKind.GENERATION,
                                observation_id=oid,
                                value="거래 세대",
                                identity_key=generation_id,
                                source_strength=SourceStrength.PRIMARY_REPORTING,
                                rule_code="test:canonical-generation",
                            ),
                        ),
                    )
                    return DealEventCandidate.from_observations([observation])

                first = canonical(
                    f"generation:{company}:{event_kind.value}:one",
                    f"generation-one-{event_kind.value}",
                )
                second = canonical(
                    f"generation:{company}:{event_kind.value}:two",
                    f"generation-two-{event_kind.value}",
                )
                self.assertNotEqual(first.event_id(), second.event_id())
                self.assertNotIn(
                    "missing-canonical-event-generation",
                    {issue.code for issue in first.validation_issues()},
                )

    def test_legacy_adapter_never_invents_generation_from_publication_date(self) -> None:
        item = NewsItem(
            title="KDB생명 인수 추진",
            url="https://example.com/no-generated-generation",
            source="Example News",
            published_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
            raw_snippet="",
            origin="naver_news",
            metadata={
                "transaction_type": "acquisition",
                "transaction_party_roles": {"target": ["KDB생명"]},
            },
        )
        classified = ClassifiedItem(
            item=item,
            stage="진행 중 딜/매각설",
            sector="금융/핀테크",
            confidence="높음",
            score=90,
            summary=item.title,
            event_type="mna",
            deal_status="process",
            control_effect="control_transfer",
            geography="domestic",
            story_role="transaction",
        )

        observation = ArticleObservation.from_current_classified(classified)
        candidate = DealEventCandidate.from_observations([observation])

        self.assertEqual(candidate.effective_claims(ClaimKind.GENERATION), ())
        self.assertIn(
            "missing-canonical-event-generation",
            {issue.code for issue in candidate.validation_issues()},
        )

    def test_same_deal_paraphrase_and_alias_have_stable_uuid(self) -> None:
        registry = EntityRegistry(
            {
                "현대엔지니어링": ["현대ENG"],
                "한국전기차충전서비스": ["한충전"],
            },
            entity_ids={
                "현대엔지니어링": "corp:hyundai-engineering",
                "한국전기차충전서비스": "corp:korea-ev-charging",
            },
        )

        first = _observation(
            "현대엔지니어링, 한국전기차충전서비스 흡수합병",
            slug="full-names",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.MERGER),
                _actor(
                    oid,
                    "현대엔지니어링",
                    ActorRole.SURVIVING_COMPANY,
                    resolver=registry,
                ),
                _actor(
                    oid,
                    "한국전기차충전서비스",
                    ActorRole.DISSOLVING_COMPANY,
                    resolver=registry,
                ),
                EvidenceClaim(
                    kind=ClaimKind.GENERATION,
                    observation_id=oid,
                    value="2026 흡수합병",
                    identity_key="generation:hyundai-korea-ev:merger:2026",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:generation",
                ),
            ),
        )
        second = _observation(
            "현대ENG가 한충전을 합병한다",
            slug="aliases",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.MERGER),
                _actor(
                    oid,
                    "현대ENG",
                    ActorRole.SURVIVING_COMPANY,
                    resolver=registry,
                ),
                _actor(
                    oid,
                    "한충전",
                    ActorRole.DISSOLVING_COMPANY,
                    resolver=registry,
                ),
                EvidenceClaim(
                    kind=ClaimKind.GENERATION,
                    observation_id=oid,
                    value="2026년 합병 거래",
                    identity_key="generation:hyundai-korea-ev:merger:2026",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:generation",
                ),
            ),
        )

        first_event = DealEventCandidate.from_observations([first])
        second_event = DealEventCandidate.from_observations([second])

        self.assertEqual(first_event.event_id(), second_event.event_id())
        self.assertTrue(first_event.event_id().startswith("event:v2:"))
        self.assertNotIn("example.com", first_event.event_id())

    def test_distinct_asset_and_transaction_generation_never_merge(self) -> None:
        def business_transfer(asset: str, slug: str, generation: str) -> DealEventCandidate:
            observation = _observation(
                f"H라인해운 {asset} 사업 양도",
                slug=slug,
                claims_builder=lambda oid: (
                    _kind(oid, EventKind.BUSINESS_TRANSFER),
                    _actor(oid, "H라인해운", ActorRole.SELLER),
                    EvidenceClaim(
                        kind=ClaimKind.ASSET,
                        observation_id=oid,
                        value=asset,
                        identity_key=f"asset:h-line:{asset}",
                        source_strength=SourceStrength.PRIMARY_REPORTING,
                        rule_code="test:asset",
                    ),
                    EvidenceClaim(
                        kind=ClaimKind.GENERATION,
                        observation_id=oid,
                        value=generation,
                        identity_key=f"generation:h-line:{generation}",
                        source_strength=SourceStrength.PRIMARY_REPORTING,
                        rule_code="test:generation",
                    ),
                ),
            )
            return DealEventCandidate.from_observations([observation])

        coal_2026 = business_transfer("석탄수송사업부", "coal-2026", "2026-sale-process")
        lng_2026 = business_transfer("LNG수송사업부", "lng-2026", "2026-sale-process")
        coal_2027 = business_transfer("석탄수송사업부", "coal-2027", "2027-sale-process")

        self.assertNotEqual(coal_2026.event_id(), lng_2026.event_id())
        self.assertNotEqual(coal_2026.event_id(), coal_2027.event_id())

    def test_financing_and_valuation_are_not_transaction_price(self) -> None:
        observation = _observation(
            "카카오엔터 인수금융 연장",
            slug="amount-roles",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.FINANCING),
                _actor(oid, "카카오엔터", ActorRole.BORROWER),
                EvidenceClaim(
                    kind=ClaimKind.AMOUNT,
                    observation_id=oid,
                    amount=MonetaryValue(Decimal("310000000000"), "KRW", "3100억원"),
                    amount_role=AmountRole.FINANCING,
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:financing-amount",
                ),
                EvidenceClaim(
                    kind=ClaimKind.AMOUNT,
                    observation_id=oid,
                    amount=MonetaryValue(Decimal("11000000000000"), "KRW", "11조원"),
                    amount_role=AmountRole.VALUATION,
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:valuation",
                ),
            ),
        )
        candidate = DealEventCandidate.from_observations([observation])

        self.assertEqual(candidate.deal_price_claims(), ())
        self.assertEqual(len(candidate.amount_claims(AmountRole.FINANCING)), 1)
        self.assertEqual(len(candidate.amount_claims(AmountRole.VALUATION)), 1)
        self.assertEqual(
            EditorialDecision.evaluate(candidate).disposition,
            EditorialDisposition.EXCLUDE,
        )

    def test_denial_failure_and_speculation_are_distinct(self) -> None:
        observation_id = "observation:v2:status"
        denial = _status(observation_id, LifecycleStatus.DENIED)
        failure = _status(observation_id, LifecycleStatus.FAILED)
        possible_failure = _status(
            observation_id,
            LifecycleStatus.FAILED,
            modality=Modality.SPECULATIVE,
        )
        negated_failure = _status(
            observation_id,
            LifecycleStatus.FAILED,
            negation=Negation.NEGATED,
        )

        denied_transition = evaluate_status_transition(LifecycleStatus.RUMOR, denial)
        failed_transition = evaluate_status_transition(LifecycleStatus.RUMOR, failure)
        speculative_transition = evaluate_status_transition(
            LifecycleStatus.RUMOR,
            possible_failure,
        )
        negated_transition = evaluate_status_transition(
            LifecycleStatus.RUMOR,
            negated_failure,
        )

        self.assertTrue(denied_transition.allowed)
        self.assertEqual(denied_transition.proposed, LifecycleStatus.DENIED)
        self.assertTrue(failed_transition.allowed)
        self.assertEqual(failed_transition.proposed, LifecycleStatus.FAILED)
        self.assertFalse(speculative_transition.allowed)
        self.assertEqual(speculative_transition.reason, "terminal-status-not-asserted")
        self.assertFalse(negated_transition.allowed)
        self.assertEqual(negated_transition.reason, "negated-or-unknown-claim")

    def test_denial_and_failure_in_same_candidate_are_a_conflict(self) -> None:
        observation = _observation(
            "인수설 부인과 매각 무산을 한 사건으로 잘못 합친 사례",
            slug="status-conflict",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.CONTROL_ACQUISITION),
                _actor(oid, "테스트대상", ActorRole.TARGET),
                _status(oid, LifecycleStatus.DENIED),
                _status(oid, LifecycleStatus.FAILED),
            ),
        )
        candidate = DealEventCandidate.from_observations([observation])

        issues = {issue.code: issue for issue in candidate.validation_issues()}
        self.assertIn("conflicting-terminal-status", issues)
        self.assertEqual(
            issues["conflicting-terminal-status"].severity,
            IssueSeverity.ERROR,
        )

    def test_policy_cannot_be_emitted_as_a_deal(self) -> None:
        observation = _observation(
            "의무공개매수제도 도입 법안",
            slug="policy-deal-conflict",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.POLICY),
                _kind(oid, EventKind.CONTROL_ACQUISITION),
                EvidenceClaim(
                    kind=ClaimKind.POLICY_TOPIC,
                    observation_id=oid,
                    value="mandatory-tender-offer-bill",
                    identity_key="policy:kr-capital-markets-act:mandatory-tender-offer:2026",
                    source_strength=SourceStrength.REGULATOR,
                    rule_code="test:policy-topic",
                ),
            ),
        )
        candidate = DealEventCandidate.from_observations(
            [observation],
            event_kind=EventKind.POLICY,
        )

        codes = {issue.code for issue in candidate.validation_issues()}
        self.assertIn("conflicting-event-kind", codes)
        self.assertIn("policy-deal-conflict", codes)
        self.assertEqual(
            EditorialDecision.evaluate(candidate).disposition,
            EditorialDisposition.QUARANTINE,
        )

    def test_policy_identity_uses_canonical_id_not_label_or_article_url(self) -> None:
        def policy(
            slug: str,
            title: str,
            *,
            label: str,
            identity_key: str,
        ) -> DealEventCandidate:
            observation = _observation(
                title,
                slug=slug,
                claims_builder=lambda oid: (
                    _kind(oid, EventKind.POLICY),
                    EvidenceClaim(
                        kind=ClaimKind.POLICY_TOPIC,
                        observation_id=oid,
                        value=label,
                        identity_key=identity_key,
                        source_strength=SourceStrength.REGULATOR,
                        rule_code="test:policy-topic",
                    ),
                ),
            )
            return DealEventCandidate.from_observations([observation])

        canonical_id = "policy:kr-capital-markets-act:mandatory-tender-offer:2026"
        first = policy(
            "policy-1",
            "일반주주 보호 위한 의무공개매수제",
            label="의무공개매수제 도입",
            identity_key=canonical_id,
        )
        second = policy(
            "policy-2",
            "잔여주식 공개매수 법안 추진",
            label="일반주주 잔여주식 공개매수 법안",
            identity_key=canonical_id,
        )
        different_instrument = policy(
            "policy-3",
            "별도 공개매수 시행령 개정",
            label="의무공개매수제 도입",
            identity_key="policy:kr-capital-markets-enforcement-decree:tender-offer:2027",
        )
        missing_identity = policy(
            "policy-4",
            "표준 식별자 없는 의무공개매수제 기사",
            label="의무공개매수제 도입",
            identity_key="",
        )

        self.assertEqual(first.event_id(), second.event_id())
        self.assertNotEqual(first.event_id(), different_instrument.event_id())
        self.assertIn(
            "missing-canonical-policy-identity",
            {issue.code for issue in missing_identity.validation_issues()},
        )
        self.assertEqual(
            EditorialDecision.evaluate(missing_identity).disposition,
            EditorialDisposition.QUARANTINE,
        )

    def test_exact_provenance_survives_json_round_trip(self) -> None:
        exact_text = "한투금융은 KDB생명 인수설을 부인했다."
        observation_id = ArticleObservation.make_id(
            url="https://example.com/provenance",
            source="Example News",
            title=exact_text,
            published_at=NOW,
        )
        span = EvidenceSpan(
            field="title",
            text="인수설을 부인했다",
            start=12,
            end=21,
            locator="headline",
        )
        claim = EvidenceClaim(
            kind=ClaimKind.STATUS,
            observation_id=observation_id,
            status=LifecycleStatus.DENIED,
            modality=Modality.ASSERTED,
            source_strength=SourceStrength.COMPANY_STATEMENT,
            span=span,
            rule_code="status.denial.explicit-v1",
        )
        observation = ArticleObservation(
            observation_id=observation_id,
            url="https://example.com/provenance",
            title=exact_text,
            source="Example News",
            published_at=NOW,
            origin="company_release",
            source_strength=SourceStrength.COMPANY_STATEMENT,
            claims=(claim,),
        )

        serialized = json.loads(json.dumps(observation.to_dict(), ensure_ascii=False))
        restored = ArticleObservation.from_dict(serialized)

        self.assertEqual(restored, observation)
        self.assertEqual(restored.claims[0].span.text, "인수설을 부인했다")
        self.assertEqual(restored.claims[0].span.start, 12)
        self.assertEqual(restored.claims[0].span.end, 21)
        self.assertEqual(restored.claims[0].rule_code, "status.denial.explicit-v1")
        self.assertEqual(restored.claims[0].claim_id, claim.claim_id)

    def test_legacy_adapter_uses_structured_fields_without_prose_reparse(self) -> None:
        item = NewsItem(
            title="누리웍스 매각 절차",
            url="https://example.com/adapter",
            source="Example News",
            published_at=NOW,
            raw_snippet="비교 사례로 미국 스페이스X의 해외 인수설이 언급됐다.",
            origin="naver_news",
            metadata={
                "transaction_party_roles": {
                    "buyer": ["마루캐피탈"],
                    "target": ["누리웍스"],
                },
                "entity_refs": [
                    {
                        "entity_id": "dart:00123456",
                        "name": "누리웍스",
                        "identifiers": {"dart_corp_code": "00123456"},
                    }
                ],
                "transaction_material_fields": {
                    "transaction_amount": "100000000000",
                    "financing_amount": "30000000000",
                },
            },
        )
        classified = ClassifiedItem(
            item=item,
            stage="진행 중 딜/매각설",
            sector="테크/AI/SW",
            confidence="높음",
            score=90,
            summary=item.title,
            event_type="mna",
            deal_status="process",
            control_effect="control_transfer",
            geography="domestic",
            story_role="transaction",
        )

        observation = ArticleObservation.from_current_item(
            item,
            classified=classified,
        )
        candidate = DealEventCandidate.from_observations([observation])
        actor_names = {
            claim.entity.display_name
            for claim in candidate.effective_claims(ClaimKind.ACTOR)
            if claim.entity is not None
        }

        self.assertEqual(actor_names, {"마루캐피탈", "누리웍스"})
        self.assertNotIn("스페이스X", actor_names)
        self.assertEqual(
            candidate.actor_entities(ActorRole.TARGET)[0].entity_id,
            "dart:00123456",
        )
        self.assertEqual(len(candidate.deal_price_claims()), 1)
        self.assertEqual(len(candidate.amount_claims(AmountRole.FINANCING)), 1)
        self.assertEqual(
            candidate.effective_claims(ClaimKind.GEOGRAPHY)[0].geography,
            Geography.DOMESTIC,
        )

    def test_invalid_table_header_actor_is_quarantined(self) -> None:
        observation = _observation(
            "골프존 공시",
            slug="invalid-party",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.CONTROL_ACQUISITION),
                _actor(oid, "직업", ActorRole.TARGET),
            ),
            source_strength=SourceStrength.OFFICIAL_FILING,
        )
        candidate = DealEventCandidate.from_observations([observation])

        self.assertIn(
            "invalid-actor-token",
            {issue.code for issue in candidate.validation_issues()},
        )
        self.assertEqual(
            EditorialDecision.evaluate(candidate).disposition,
            EditorialDisposition.QUARANTINE,
        )

    def test_backward_status_transition_is_blocked(self) -> None:
        claim = _status("observation:v2:backward", LifecycleStatus.RUMOR)
        decision = evaluate_status_transition(LifecycleStatus.SIGNED, claim)

        self.assertFalse(decision.allowed)
        self.assertFalse(decision.material)
        self.assertEqual(decision.reason, "backward-or-terminal-transition")

    def test_candidate_round_trip_retains_identity(self) -> None:
        observation = _observation(
            "커피베이 상표권 사업 양수",
            slug="candidate-roundtrip",
            claims_builder=lambda oid: (
                _kind(oid, EventKind.BUSINESS_TRANSFER),
                _actor(oid, "커피베이", ActorRole.SELLER),
                _actor(oid, "페트리코", ActorRole.BUYER),
                EvidenceClaim(
                    kind=ClaimKind.ASSET,
                    observation_id=oid,
                    value="커피베이 상표권·프랜차이즈 사업",
                    identity_key="asset:coffeebay-franchise-business",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:asset",
                ),
                EvidenceClaim(
                    kind=ClaimKind.GENERATION,
                    observation_id=oid,
                    value="2026 사업 양수",
                    identity_key="generation:coffeebay-transfer:2026",
                    source_strength=SourceStrength.PRIMARY_REPORTING,
                    rule_code="test:generation",
                ),
            ),
        )
        candidate = DealEventCandidate.from_observations([observation])

        restored = DealEventCandidate.from_dict(
            json.loads(json.dumps(candidate.to_dict(), ensure_ascii=False))
        )

        self.assertEqual(restored.event_id(), candidate.event_id())
        self.assertEqual(restored.claims, candidate.claims)
        self.assertEqual(restored.observations, candidate.observations)


if __name__ == "__main__":
    unittest.main()
