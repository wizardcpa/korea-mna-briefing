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
