"""Editorial checks must see anonymous representatives and every source owner."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from scripts.replay_saved_collection import editorial_checks


class October21EditorialVerifierTest(unittest.TestCase):
    def check(self, group, cards, events=()):
        return editorial_checks({"groups": [group]}, cards, list(events), {}, {}, {})

    def golden_group(self, name):
        path = Path(__file__).parent / "fixtures/oct21_editorial_expectations.json"
        golden = json.loads(path.read_text(encoding="utf-8"))
        return next(group for group in golden["groups"] if group["name"] == name)

    def source_group(self, **overrides):
        return {"name": "reviewed", "title_contains_any": ["세라젬"],
                "match_source_urls": ["segye.com/newsView/20261020519020"],
                "card_count": 1, **overrides}

    def anonymous_card(self, **overrides):
        return {"event_id": "anonymous", "title": "친자식도 아닌데… 20년 함께한 직원에 경영권 ‘양자승계’",
                "event_type": "governance", "public_section": "지배구조·상속·승계",
                "related_companies": [], "transaction_parties": ["세라젬", "이환성", "이경수"],
                **overrides}

    def test_source_url_is_an_alternative_to_title_match_in_every_card_url_field(self):
        url = "https://www.segye.com/newsView/20261020519020?OutUrl=naver"
        for fields in ({"url": url}, {"representative_url": url}, {"source_links": [{"url": url}]}):
            with self.subTest(fields=fields):
                self.assertTrue(self.check(self.source_group(), [self.anonymous_card(**fields)])["reviewed:card_count"])
        # The title route is still valid even when a new representative URL is used.
        card = self.anonymous_card(title="세라젬, 양자 입양 후 지분 승계", url="https://new-outlet.test/a")
        self.assertTrue(self.check(self.source_group(), [card])["reviewed:card_count"])

    def test_multiple_matching_sources_and_title_count_one_card(self):
        url = "https://www.segye.com/newsView/20261020519020"
        card = self.anonymous_card(title="세라젬 지분 승계", url=url, representative_url=url,
                                   source_links=[{"url": url}, {"url": url + "?OutUrl=naver"}])
        self.assertTrue(self.check(self.source_group(), [card])["reviewed:card_count"])

    def test_incidental_url_text_and_unrelated_sources_do_not_match(self):
        group = self.source_group(card_count=0)
        cards = [
            self.anonymous_card(url="https://www.segye.com/newsView/20261020519021"),
            self.anonymous_card(url="https://other.test/newsView/20261020519020"),
            self.anonymous_card(title="segye.com/newsView/20261020519020 관련 언론 동향",
                                summary="segye.com/newsView/20261020519020", url="https://other.test/b"),
            self.anonymous_card(source_links=[{"url": "https://other.test/a"}]),
        ]
        self.assertTrue(self.check(group, cards)["reviewed:card_count"])
        self.assertTrue(self.check(self.source_group(match_source_urls=[""], card_count=0), cards)["reviewed:card_count"])

    def test_event_type_filter_applies_to_both_matching_routes(self):
        group = self.source_group(match_event_types=["governance"], card_count=0)
        cards = [self.anonymous_card(title="세라젬 제품 출시", event_type="non_deal"),
                 self.anonymous_card(event_type="non_deal", url="https://www.segye.com/newsView/20261020519020")]
        self.assertTrue(self.check(group, cards)["reviewed:card_count"])

    def test_url_match_does_not_require_all_title_terms(self):
        group = self.source_group(title_contains_all=["세라젬", "이환성"])
        card = self.anonymous_card(url="https://www.segye.com/newsView/20261020519020")
        self.assertTrue(self.check(group, [card])["reviewed:card_count"])
        self.assertFalse(self.check(group, [self.anonymous_card(title="세라젬 지분 승계")])["reviewed:card_count"])

    def ceragem_sources(self):
        return [
            "https://www.chosun.com/economy/industry-company/2026/10/21/WU5OP6U7KJERPHLU524INN7MNU/",
            "http://www.finomy.com/news/articleView.html?idxno=264140",
            "https://www.segye.com/newsView/20261020519020?OutUrl=naver",
            "https://www.viva100.com/article/20261020501140",
        ]

    def test_actual_four_outlet_sources_can_have_one_anonymous_representative(self):
        group = self.golden_group("ceragem-one-succession-event")
        sources = [{"url": url} for url in self.ceragem_sources()]
        card = self.anonymous_card(url=self.ceragem_sources()[2], source_links=sources)
        result = self.check(group, [card], [{"event_id": "anonymous", "source_links": sources}])
        self.assertTrue(all(result.values()), result)

    def test_actual_named_and_anonymous_split_fails_count_and_source_ownership(self):
        group = self.golden_group("ceragem-one-succession-event")
        urls = self.ceragem_sources()
        anonymous = self.anonymous_card(url=urls[2], source_links=[{"url": url} for url in urls[:3]])
        named = self.anonymous_card(event_id="named", title="세라젬 이환성 회장, 이경수 대표 양자 입양 후 지분 승계",
                                    url=urls[3], source_links=[{"url": urls[3]}])
        result = self.check(group, [anonymous, named], [anonymous, named])
        self.assertFalse(result[group["name"] + ":card_count"])
        self.assertFalse(result[group["name"] + ":same_event_including_held"])
        # A third anonymous card must not evade the same check either.
        third = self.anonymous_card(event_id="third", url=urls[1], source_links=[{"url": urls[1]}])
        anonymous["source_links"] = [{"url": urls[0]}, {"url": urls[2]}]
        result = self.check(group, [anonymous, named, third], [anonymous, named, third])
        self.assertFalse(result[group["name"] + ":card_count"])
        self.assertFalse(result[group["name"] + ":same_event_including_held"])

    def test_one_public_card_does_not_hide_a_held_split_or_missing_source(self):
        group = self.golden_group("ceragem-one-succession-event")
        urls = self.ceragem_sources()
        card = self.anonymous_card(url=urls[2], source_links=[{"url": u} for u in urls[:3]])
        held = {"event_id": "held", "source_links": [{"url": urls[3]}]}
        for events in ([card, held], [card]):
            with self.subTest(events=events):
                result = self.check(group, [card], events)
                self.assertTrue(result[group["name"] + ":card_count"])
                self.assertFalse(result[group["name"] + ":same_event_including_held"])

    def test_non_company_words_on_anonymous_card_are_rejected(self):
        group = self.golden_group("ceragem-one-succession-event")
        sources = [{"url": url} for url in self.ceragem_sources()]
        card = self.anonymous_card(url=self.ceragem_sources()[2], source_links=sources)
        for field, word in (("related_companies", "파격"), ("related_companies", "역합병"),
                            ("transaction_parties", "파격"), ("transaction_parties", "역합병")):
            with self.subTest(field=field, word=word):
                wrong = deepcopy(card)
                wrong[field].append(word)
                result = self.check(group, [wrong], [wrong])
                self.assertFalse(result[group["name"] + ":forbidden_" + field])

    def test_reverse_merger_action_is_not_a_party_or_related_company(self):
        group = self.golden_group("parent-absorption-is-internal-restructuring")
        card = {"event_id": "matin", "title": "마뗑킴, 모회사 하고하우스 흡수합병", "public_section": "기업재편",
                "transaction_parties": ["마뗑킴", "하고하우스"], "related_companies": []}
        self.assertTrue(all(self.check(group, [card]).values()))
        for field in ("transaction_parties", "related_companies"):
            with self.subTest(field=field):
                wrong = deepcopy(card)
                wrong[field].append("역합병")
                self.assertFalse(self.check(group, [wrong])[group["name"] + ":forbidden_" + field])

    def identity_subject_check(self, event_id, event_type="governance"):
        result = editorial_checks(
            {"groups": [], "forbidden_identity_subjects": ["김소영", "사임"]},
            [{"event_id": event_id, "event_type": event_type}], [], {}, {}, {},
        )
        return result["no_non_entity_identity_subjects"]

    def test_named_departure_checks_company_slot_instead_of_named_person(self):
        self.assertTrue(self.identity_subject_check("event:governance:문학동네:executive-departure:김소영"))
        self.assertTrue(self.identity_subject_check("event:governance:푸른출판:executive-departure:박민수"))

    def test_named_person_or_non_entity_in_company_slot_remains_forbidden(self):
        for identity in (
            "event:governance:김소영:executive-departure:박민수",
            "event:governance:사임:executive-departure:박민수",
            "event:ownership-transfer:김소영",
            "event:deal:푸른출판|김소영|acquisition",
            "event:deal:김소영|푸른출판|acquisition",
        ):
            with self.subTest(identity=identity):
                self.assertFalse(self.identity_subject_check(identity))

    def test_malformed_or_wrongly_typed_departure_identity_is_not_exempted(self):
        for identity in (
            "event:governance:문학동네:executive-departure",
            "event:governance::executive-departure:박민수",
            "event:governance:  :executive-departure:박민수",
            "event:governance:문학동네:executive-departure:",
            "event:governance:문학동네:executive-departure:박민수:extra",
            "event:governance:문학동네:executive-departure:박민수|김영수",
            "event:governance:문학동네|푸른출판:executive-departure:박민수",
            "event:governance:문학동네:executive-departure:123",
            "event:mna:문학동네:executive-departure:박민수",
            "governance:문학동네:executive-departure:박민수",
            "event:governance:문학동네:executive-departure-invalid:박민수",
        ):
            with self.subTest(identity=identity):
                self.assertFalse(self.identity_subject_check(identity))
        for event_type in ("mna", "review", "", None):
            with self.subTest(event_type=event_type):
                self.assertFalse(self.identity_subject_check(
                    "event:governance:문학동네:executive-departure:박민수", event_type,
                ))


if __name__ == "__main__":
    unittest.main()
