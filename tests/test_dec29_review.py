"""Verify what the editor sees, what can change and what survives the final render."""
from copy import deepcopy
from datetime import datetime
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from newsclipper import morning_review as review
from newsclipper.business_calendar import KST
from newsclipper.delivery_audit import duplicate_card_pairs, flag_checks
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing
from newsclipper.review_choices import parse_choices
from newsclipper.review_packet import build_packet
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from newsclipper.taxonomy import governance_feature
from tests.test_listed_issuer_target import FakeDart, article


ACTIVISM = "[한국에서의 주주행동주의 사례⑥] 트러스톤자산운용 vs 태광산업(2023년~2026년)"
CONTROL = "카카오게임즈, 최대주주 변경 반년…새해 실적 반등 기대감"
DEMAND = "조국혁신당·진보당 경남도당, 경남은행 합병 철회 촉구"
GOV = "지배구조·상속·승계"


class EditorialEvidenceTests(TestCase):
    def setUp(self):
        self.cards = [
            dict(event_id=str(i), title=t, public_section=GOV if i in (2, 3) else "국내 M&A",
                 status="new", deal_status="unknown")
            for i, t in enumerate(('조국혁신당 경남도당 "경남·부산은행 합병 철회"',
                                   '"BNK경남·부산은행 합병 계획 철회해야"', ACTIVISM, CONTROL,
                                   "화일약품 매각… 잔금 550억 원 지급 연기", "한빛테크 매각"))
        ]
        self.cards[0].update(deal_status="failed", source_links=[dict(title=DEMAND, url="https://news.example/a")])
        self.cards[4]["material_facts"] = ["price:550억원"]
        self.hold = dict(id=1, reason="demand_only", quote=DEMAND)

    def packet(self, **kwargs):
        data = dict(generated_at="2026-12-29T08:14:00+09:00", collection_cutoff_at_kst="2026-12-29T08:12:00+09:00",
                    delivery_cards=self.cards, events=[])
        return build_packet(data, run_id="15", attempt="1", **kwargs)

    def parse(self, packet, *holds):
        data = {k: packet[k] for k in ("date", "run_id", "attempt", "test", "digest")}
        data.update(schema="ma-review-result-v1", holds=list(holds), watch=[], flags=[])
        return parse_choices(json.dumps(data).encode(), packet, self.cards)

    def test_governance_followups_and_named_case_studies_survive(self):
        packet = self.packet()
        self.assertEqual([r["governance_focus"] for r in packet["cards"][2:4]],
                         ["activism_case", "control_followup"])
        result = self.parse(packet, dict(id=3, reason="non_transaction", quote=ACTIVISM),
                            dict(id=4, reason="retrospective", quote=CONTROL))
        self.assertFalse(result["holds"])
        self.assertEqual([r["code"] for r in result["rejection_codes"]], ["protected_card"] * 2)
        self.assertFalse(governance_feature("한빛기업, 최대주주 변경 후 신규 인수 계약 체결"))
        self.assertFalse(governance_feature("행동주의 사례 연구 포럼 개최"))
        self.assertFalse(governance_feature('가온증권 "한빛, 최대주주 변경 뒤 목표가 상향"'))
        self.assertEqual(governance_feature("가온자산운용의 행동주의 사례연구"), "activism_case")

    def test_watch_includes_alternative_headlines_but_no_body_or_url(self):
        event = dict(event_id="pending", title="두 기업 결합 전망", status="updated",
                     source_links=[dict(title=t, url="https://news.example") for t in
                                   ("두 기업 결합 전망", "업계 동향", "공정위, 30일 전 결론")],
                     summary="private text")
        packet = build_packet(dict(generated_at="2026-12-29T08:14:00+09:00",
                                   collection_cutoff_at_kst="2026-12-29T08:12:00+09:00",
                                   delivery_cards=self.cards, events=[event]),
                              run_id="15", attempt="1", quality_review=[
                                  dict(event_id="pending", reason_codes=["unresolved_transaction_geography"])])
        row, = packet["held"]
        self.assertTrue(row["recheckable"])
        self.assertFalse(row["restorable"])
        self.assertEqual(row["evidence"], ["공정위, 30일 전 결론", "업계 동향"])
        self.assertNotIn("private text", str(row))
        self.assertNotIn("https:", str(row))

    def test_ambiguous_quotation_needs_both_attribution_and_a_surviving_followup(self):
        packet = self.packet()
        self.assertIn(self.hold, packet["options"])
        self.assertEqual(self.parse(packet, self.hold)["holds"], [self.hold])
        self.assertIn([1, 2], duplicate_card_pairs(self.cards))
        self.cards[1]["title"] = "경남·부산은행 합병 철회 결정"
        self.assertFalse(self.parse(self.packet(), self.hold)["holds"])
        self.cards[0]["title"] = "경남·부산은행 합병 철회 결정"
        self.cards[1]["title"] = "경남·부산은행 합병 철회해야"
        self.assertFalse(self.parse(self.packet(), self.hold)["holds"])

    def test_flag_checks_record_warnings_without_removing_cards(self):
        packet = self.packet()
        flags = [dict(id=i, reason=r) for i, r in [(1, "stage"), (2, "duplicate"), (3, "irrelevant"), (5, "amount")]]
        final = deepcopy(packet)
        found = flag_checks(packet, final, flags, {"duplicate_pairs": [[1, 2]]})
        self.assertEqual([r["outcome"] for r in found],
                         ["demand_not_failure", "same_pair", "governance_kept", "balance_as_price"])
        self.assertEqual(packet, final)
        final["cards"].pop(0)
        self.assertEqual(flag_checks(packet, final, flags, {"duplicate_pairs": []})[0]["outcome"], "held")

    def test_a_long_separation_does_not_make_a_scheduled_merger_a_retrospective(self):
        self.cards[5].update(title="한빛지주, 내년 1월 1일 한빛유통 흡수합병",
                             source_links=[dict(title="한빛지주, 한빛유통 흡수합병…12년 만에 한 조직")])
        packet = self.packet()
        proposal = dict(id=6, reason="retrospective", quote="12년 만에")
        self.assertNotIn(proposal, packet["options"])
        self.assertEqual(self.parse(packet, proposal)["rejection_codes"], [dict(id=6, code="current_merger")])

    def test_exact_text_without_links_contacts_or_synthetic_quotes(self):
        blocks = {r["event_id"]: ("1. <b>" + r["title"] + "</b>",) for r in self.cards}
        blocks["5"] = ("6. <b>한빛테크 매각</b> · 1,919억 원",
                       '- <a href="https://example.org/link">후속 인사</a> 010-1111-2222 mail@example.org',
                       '<a href="https://example.org/article">원문 열기 ↗</a>')
        packet = self.packet(telegram_blocks=blocks)
        self.assertEqual(packet["cards"][5]["rendered"], ["한빛테크 매각 · 1,919억 원", "- 후속 인사"])
        packet["cards"][5]["snippet"] = "과거 · 2020년"
        rejected = self.parse(packet, dict(id=6, reason="retrospective", quote="2020년"))
        self.assertEqual(rejected["rejection_codes"][0]["code"], "quote_not_found")
        old = SimpleNamespace(telegram_blocks=blocks)
        new = deepcopy(old)
        new.telegram_blocks["5"] = ("5. <b>한빛테크 매각</b> · 1,919억 원", *blocks["5"][1:])
        self.assertTrue(review._unchanged_blocks(old, new, self.cards))
        new.telegram_blocks["5"] = ("5. <b>한빛테크 매각</b> · 5,200억 원", *blocks["5"][1:])
        self.assertFalse(review._unchanged_blocks(old, new, self.cards))


class LocationReviewTests(TestCase):
    def test_only_exact_fresh_registry_evidence_can_reopen_a_location_only_hold(self):
        day = datetime.now(KST).replace(microsecond=0)
        item = article("가온펀드, 한빛정밀 인수", cutoff=day)
        cluster = IssueCluster("same-id", item, [item])
        prepare_target_markets([cluster], day.date())
        with patch.dict(os.environ, {"DART_API_KEY": "test-key"}), patch(
                "newsclipper.official_geography._read", FakeDart()):
            stats = recheck_publication_target_markets([cluster], [item], as_of=day, allow_network=True)
        key = review.history_event_id(cluster)
        reasons = ["unresolved_transaction_geography"]
        draft = Briefing(generated_at=day, collection_cutoff_at=day, items=[item], top_items=[],
                         source_statuses={"target_market_recheck": stats, "selection": {
                             "total_limit": 1, "overseas_limit": 0, "excluded_events": []}},
                         delivery_clusters=[cluster], event_statuses={key: "new"}, event_facts={key: []},
                         quality_review=[dict(event_id=key, reason_codes=reasons)])
        watch = [dict(id=4, event_id=key, recheckable=True, restorable=False)]
        before = deepcopy(item.item.metadata)
        confirmed = review._recheck_locations(draft, watch)
        self.assertEqual(confirmed, {key})
        self.assertEqual(review._refill(draft, watch, set(), confirmed), ([4], []))
        self.assertEqual(before, item.item.metadata)
        draft.event_statuses[key] = "unchanged"
        self.assertFalse(review._recheck_locations(draft, watch))
        draft.event_statuses[key] = "new"
        reasons.append("price_conflict")
        self.assertFalse(review._recheck_locations(draft, watch))
        reasons.pop()
        receipt = stats["retrieved_evidence"][0]
        with patch.dict(receipt, {"article_url": "https://another.example/wrong"}):
            self.assertFalse(review._recheck_locations(draft, watch))
        with patch.dict(receipt["record"], {"checked_at": "2020-01-01"}):
            self.assertFalse(review._recheck_locations(draft, watch))
        self.assertFalse(review._refill(draft, watch, set())[0])
