from __future__ import annotations

import unittest

from newsclipper.entity_identity import (
    EntityRegistry,
    acronym_identity_key,
    build_entity_reference,
    legacy_acronym_event_ids,
)


class EntityIdentityTest(unittest.TestCase):
    def test_unregistered_english_acronym_and_hangul_spelling_share_identity(self) -> None:
        registry = EntityRegistry({}).with_observed_names(
            ["XYZ", "엑스와이제트"]
        )

        english = registry.resolve("XYZ")
        korean = registry.resolve("엑스와이제트")

        self.assertIsNotNone(english)
        self.assertIsNotNone(korean)
        self.assertEqual(english.entity_id, "entity:name:엑스와이제트")
        self.assertEqual(english.entity_id, korean.entity_id)
        self.assertEqual(english.canonical_name, "엑스와이제트")
        self.assertEqual(english.canonical_name, korean.canonical_name)
        self.assertEqual(english.resolution, "acronym-pronunciation")

    def test_editorial_and_transaction_acronyms_are_not_company_identities(self) -> None:
        registry = EntityRegistry({}).with_observed_names(
            ["IPO", "아이피오", "PE", "피이", "VC", "브이씨", "AI", "에이아이"]
        )

        for value in ("IPO", "아이피오", "PE", "피이", "VC", "브이씨", "AI", "에이아이"):
            with self.subTest(value=value):
                self.assertEqual(acronym_identity_key(value), "")
                self.assertIsNone(registry.resolve(value))

    def test_latin_brand_alone_is_not_rewritten_as_hangul_letter_names(self) -> None:
        registry = EntityRegistry({}).with_observed_names(["NEO"])

        self.assertIsNone(registry.resolve("NEO"))
        self.assertEqual(registry.canonical_name("NEO"), "neo")

    def test_registry_rejects_one_alias_assigned_to_two_entities(self) -> None:
        with self.assertRaisesRegex(ValueError, "Entity alias collision"):
            EntityRegistry(
                {
                    "알파": ("ABC",),
                    "베타": ("ABC",),
                }
            )

    def test_dart_reference_preserves_official_and_listed_identifiers(self) -> None:
        reference = build_entity_reference(
            name="한빛테크",
            role="issuer",
            dart_corp_code="00123456",
            stock_code="123456",
        )

        self.assertEqual(reference["entity_id"], "dart:00123456")
        self.assertEqual(
            reference["identifiers"],
            {
                "dart_corp_code": "00123456",
                "stock_code": "123456",
            },
        )

    def test_same_official_id_links_different_observed_names(self) -> None:
        registry = EntityRegistry({}).with_entity_references(
            [
                {"entity_id": "dart:00123456", "name": "Hanbit Tech"},
                {"entity_id": "dart:00123456", "name": "한빛테크"},
            ]
        )

        english = registry.resolve("Hanbit Tech")
        korean = registry.resolve("한빛테크")

        self.assertEqual(english.entity_id, "dart:00123456")
        self.assertEqual(english.entity_id, korean.entity_id)
        self.assertEqual(english.canonical_name, "한빛테크")
        self.assertEqual(english.resolution, "official-identifier")

    def test_same_name_with_conflicting_official_ids_is_not_auto_linked(self) -> None:
        registry = EntityRegistry({}).with_entity_references(
            [
                {"entity_id": "dart:00111111", "name": "ABC"},
                {"entity_id": "dart:00222222", "name": "ABC"},
            ]
        )

        self.assertIsNone(registry.resolve("ABC"))

    def test_conflicting_official_ids_for_registered_aliases_fail_closed(self) -> None:
        registry = EntityRegistry(
            {"알파": ("알파", "Alpha")}
        ).with_entity_references(
            [
                {"entity_id": "dart:00111111", "name": "Alpha"},
                {"entity_id": "dart:00222222", "name": "알파"},
            ]
        )

        self.assertEqual(
            registry.resolve("Alpha").entity_id,
            "entity:name:알파",
        )
        self.assertEqual(
            registry.resolve("알파").entity_id,
            "entity:name:알파",
        )

    def test_hangul_acronym_event_exposes_legacy_english_id(self) -> None:
        self.assertEqual(
            legacy_acronym_event_ids(
                "event:capital-market:엑스와이제트:ipo"
            ),
            ("event:capital-market:xyz:ipo",),
        )


if __name__ == "__main__":
    unittest.main()
