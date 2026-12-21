"""The editor may find a pair that the suggested choices missed, with local proof."""
from datetime import datetime, timedelta
import json
from unittest import TestCase

from newsclipper.review_choices import parse_choices
from newsclipper.review_packet import build_packet

DAY = datetime.fromisoformat("2026-12-18T08:12:00+09:00")


def card(i, title, **fields):
    return dict(event_id=f"event:{i}", title=title, public_section="스타트업·IPO",
                event_type="startup_funding", deal_status="announced", status="new",
                representative_article_id=str(i), source_links=[dict(article_id=str(i),
                url=f"https://example.org/{i}", title=title)], **fields)


class FullReviewTests(TestCase):
    def setUp(self):
        self.cards = [
            card(1, "AB쓰리디랩스 기업가치 300억…투자 유치로 지분 재편", material_facts=["status:observed"]),
            card(2, "AB 3D랩스, 50억 투자 유치", material_facts=["amount:krw:50억"]),
            card(3, "다른 기업의 주식 취득결정", material_facts=["filing:share-acquisition"],
                 display_metadata=["주식 취득일 12월 30일"]),
        ]
        self.choice = dict(id=1, keep=2, reason="duplicate", quote="AB쓰리디랩스")

    def packet(self, hours=20, evidence="증자 전 기업가치 300억 원"):
        return build_packet({
            "generated_at": DAY.isoformat(), "collection_cutoff_at": DAY.isoformat(),
            "delivery_cards": self.cards, "events": self.cards,
        }, run_id="46", attempt="2",
            snippets={"https://example.org/1": "기존 주주", "https://example.org/2": evidence},
            published={"https://example.org/1": DAY - timedelta(hours=hours), "https://example.org/2": DAY})

    def decide(self, packet, holds, flags=None):
        data = {k: packet[k] for k in ("date", "test", "digest", "run_id", "attempt")}
        data.update(schema="ma-review-result-v1", holds=holds, flags=flags or [], watch=[])
        return parse_choices(json.dumps(data).encode(), packet, self.cards)

    def test_unlisted_pair_accepted_only_with_independent_evidence(self):
        packet = self.packet()
        self.assertEqual(packet["options"], [])
        self.assertEqual(packet["cards"][0]["valuation_of"], 2)
        self.assertTrue(packet["cards"][2]["protected"])
        self.assertEqual(packet["cards"][2]["labels"], ["주식 취득일 12월 30일"])
        flags = [{"id": 3, "reason": "stage"}]
        outcome = self.decide(packet, [self.choice], flags)
        self.assertEqual(outcome["holds"], [self.choice])
        self.assertEqual(outcome["flags"], flags)
        for wrong in (self.packet(hours=26), self.packet(evidence="올해 매출액 300억원"),
                      self.packet(evidence="증자 전 기업가치 310억원")):
            outcome = self.decide(wrong, [self.choice])
            self.assertEqual(outcome["holds"], [])
            self.assertEqual(outcome["rejected"], [{"id": 1, "reason": "duplicate"}])

    def test_protected_cards_and_new_conditions_stay_visible(self):
        for fact in ("filing:share-acquisition", "round:series-c", "amount:krw:60억"):
            self.cards[0]["material_facts"] = [fact]
            self.assertFalse(self.decide(self.packet(), [self.choice])["holds"])
        for invalid in (dict(id=True, reason="stage"), dict(id=4, reason="party"),
                        dict(id=2, reason="edit"), dict(id=1, reason="region", title="replace")):
            with self.assertRaises(ValueError):
                self.decide(self.packet(), [], [invalid])

    def test_non_deal_evidence_required_even_when_no_suggestions(self):
        self.cards[0]["title"] = "미공개정보로 20억 차익…기업 인수 담당자 기소"
        hold = dict(id=1, reason="non_transaction", quote=self.cards[0]["title"])
        self.assertEqual(self.decide(self.packet(), [hold])["holds"], [hold])
        self.cards[0]["title"] = "새봄, 다온 인수 본계약 체결"
        hold["quote"] = self.cards[0]["title"]
        self.assertFalse(self.decide(self.packet(), [hold])["holds"])

    def test_only_the_same_filed_merger_decision_can_bridge_status_labels(self):
        event = "event:leg:merger|하늘홀딩스|하늘전자소재|2027-02-23:1/0"
        parties = ["하늘홀딩스", "하늘전자소재"]
        self.cards[0].update(title="하늘홀딩스, 전자소재 흡수합병", transaction_parties=parties,
                             event_type="mna", public_section="국내 M&A")
        self.cards[1].update(title="하늘홀딩스, 하늘전자소재 흡수합병 결정", event_id=event,
                             deal_status="signed", transaction_parties=parties, event_type="mna",
                             public_section="기업재편", material_facts=["filing:merger-decision"])
        hold = dict(id=1, reason="duplicate", quote="하늘홀딩스", keep=2)
        packet = self.packet()
        self.assertTrue(packet["cards"][1]["protected"])
        self.assertIn(hold, packet["options"])
        self.assertEqual(self.decide(packet, [hold])["holds"], [hold])
        reverse = dict(hold, id=2, keep=1)
        self.assertEqual(self.decide(packet, [reverse])["rejection_codes"],
                         [{"id": 2, "code": "protected_card"}])
        for title in ("하늘전자소재, 하늘홀딩스 흡수합병", "하늘홀딩스, 다른소재 흡수합병",
                      "하늘홀딩스, 전자소재 흡수합병 승인", "하늘홀딩스, 전자소재 흡수합병 철회",
                      "하늘홀딩스, 전자소재 흡수합병…합병기일 3월 5일",
                      "하늘홀딩스, 전자소재 흡수합병…합병 비율 1:0.2"):
            with self.subTest(title=title):
                self.cards[0]["title"] = title
                self.assertFalse(self.decide(self.packet(), [hold])["holds"])
        self.cards[0]["title"] = packet["cards"][0]["title"]
        self.cards[0]["material_facts"] = ["price:30억원"]
        self.assertEqual(self.decide(self.packet(), [hold])["rejection_codes"],
                         [{"id": 1, "code": "distinct_terms"}])
        self.cards[0]["material_facts"] = []
        self.cards[1]["event_ids"] = [event, "other-deal"]
        self.assertFalse(self.decide(self.packet(), [hold])["holds"])

    def test_guarded_operating_and_programme_holds_even_if_unlisted(self):
        for title, status, reason in (
                ("우림건설, 해외 LNG 플랜트 본계약 체결", "signed", "non_transaction"),
                ("창업원, 지역 스타트업 투자유치 누적 100억원", "announced", "non_transaction"),
                ("소재사, 투자유치 활성화 공로로 장관포상", "announced", "non_transaction"),
                ("20억 투자 유치부터 공공구매까지…광역 R&D로 성장하는 혁신기업", "announced", "support_only")):
            with self.subTest(title=title):
                self.cards[0].update(title=title, deal_status=status)
                proposal = dict(id=1, reason=reason, quote=title)
                packet = self.packet()
                self.assertIn(proposal, packet["options"])
                packet["options"] = []
                self.assertEqual(self.decide(packet, [proposal])["holds"], [proposal])
        self.cards[0].update(title="우림건설, LNG 플랜트 지분 인수 본계약 체결", deal_status="signed")
        proposal = dict(id=1, reason="non_transaction", quote=self.cards[0]["title"])
        self.assertFalse(self.decide(self.packet(), [proposal])["holds"])

    def test_private_snippet_can_veto_an_award_headline_without_exposing_the_article(self):
        title = "소재사, 투자유치 활성화 공로로 장관포상"
        self.cards[1].update(title=title)
        packet = self.packet(evidence="이날 민간투자사로부터 50억원을 투자 유치했다.")
        self.assertNotIn("민간투자사", json.dumps(packet, ensure_ascii=False))
        proposal = dict(id=2, reason="non_transaction", quote=title)
        self.assertEqual(self.decide(packet, [proposal])["rejection_codes"],
                         [{"id": 2, "code": "new_development"}])

    def test_invalid_quote_does_not_cancel_independently_confirmed_holds(self):
        self.cards.extend(card(i, f"상장 예심 소식 {i}") for i in range(4, 7))
        invalid = dict(id=4, reason="support_only", quote="없는 지원사업")
        outcome = self.decide(self.packet(), [invalid, self.choice])
        self.assertEqual(outcome["holds"], [self.choice])
        self.assertEqual(outcome["rejection_codes"], [{"id": 4, "code": "quote_not_found"}])
        with self.assertRaises(ValueError):
            self.decide(self.packet(), [dict(invalid, id=7), self.choice])

    def test_years_of_ownership_do_not_turn_a_sale_into_a_retrospective(self):
        self.cards[0].update(title="한빛, 中 톈진 법인 13년 만에 매각", event_type="mna", source_links=[])
        proposal = dict(id=1, reason="retrospective", quote="13년 만에")
        packet = self.packet()
        self.assertNotIn(proposal, packet["options"])
        self.assertEqual(self.decide(packet, [proposal])["rejection_codes"],
                         [{"id": 1, "code": "current_transfer"}])

    def test_ending_a_long_relationship_is_not_a_retrospective_on_a_new_stake_sale(self):
        self.cards[0].update(title="한빛, 음악기업 지분 4.3% 새봄이 인수",
                             event_type="minority_equity", transaction_parties=["한빛", "새봄"],
                             material_facts=["stake-ratio:4.3"],
                             source_links=[dict(title="한빛 지분 전량 매각…10년 만에 주주계약 종료")])
        proposal = dict(id=1, reason="retrospective", quote="10년 만에")
        packet = self.packet()
        self.assertNotIn(proposal, packet["options"])
        self.assertEqual(self.decide(packet, [proposal])["rejection_codes"],
                         [{"id": 1, "code": "new_stake_transfer"}])
        self.cards[0].update(title="돌아본 한빛 지분 4.3% 인수 효과", source_links=[])
        review = dict(proposal, quote="돌아본")
        self.assertEqual(self.decide(self.packet(), [review])["holds"], [review])
