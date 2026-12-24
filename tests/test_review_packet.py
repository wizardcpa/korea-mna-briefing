import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.review_packet import build_packet, packet_digest


def card(event_id, title):
    return {
        "event_id": event_id, "title": title, "public_section": "국내 M&A",
        "status": "updated", "deal_status": "signed",
        "transaction_parties": ["한빛전자", "누리소재"],
        "material_facts": ["price:300억원", "status:contract", "deal-field:value:PRIVATE"],
        "representative_article_id": "primary",
        "source_links": [
            {"article_id": "second", "title": "추가 보도", "url": "https://news.example/b"},
            {"article_id": "primary", "title": title, "url": "https://news.example/a"},
        ],
    }


class ReviewPacketTests(TestCase):
    def setUp(self):
        self.briefing = {
            "generated_at": "2026-12-15T23:14:02+00:00",
            "collection_cutoff_at_kst": "2026-12-16T08:12:45+09:00",
            "source_statuses": {"secret": "PRIVATE"},
            "delivery_cards": [card("e2", "한빛전자 인수 계약"), card("e1", "다른 거래")],
            "events": [card("e1", "다른 거래"), card("e3", "보류된 거래")],
        }

    def packet(self, **kwargs):
        return build_packet(self.briefing, run_id="999", attempt="2", **kwargs)

    def test_korean_linked_and_eligible_watch_survive_truncation_without_waiving_checks(self):
        self.briefing["events"] = [dict(card(str(i), "기발송 기사"), status="unchanged", article_count=90)
                                   for i in range(60)]
        self.briefing["events"].extend([
            dict(card("deal", "한빛전자, 해외기업 지분 인수"), public_section="한국 연계 M&A"),
            dict(card("extra", "별도 계약"), material_facts=["status:contract"]),
        ])
        self.briefing["source_statuses"]["selection"] = {"excluded_events": [
            {"event_id": k, "reason": "total_cap"} for k in ("deal", "extra", "1")]}
        packet = self.packet(quality_review=[
            {"event_id": "deal", "reason_codes": ["conflicting_amounts", "https://example.org"]}])
        first, second, *others = packet["held"]
        self.assertEqual((first["event_id"], first["checks"]), ("deal", ["conflicting_amounts"]))
        self.assertFalse(first["restorable"])
        self.assertEqual(second["event_id"], "extra")
        self.assertTrue(second["restorable"])
        self.assertFalse(any(row["restorable"] for row in others))
        self.assertEqual(packet_digest(packet), packet["digest"])

    def test_binding_order_and_minimal_data(self):
        packet = self.packet(test=True, snippets={
            "https://news.example/a": "본문 확인 한빛전자 2020년 인수 test@example.org 010-1234-5678 " + "가" * 200 + "PRIVATE",
            "https://news.example/b": "PRIVATE",
        })
        self.assertEqual(packet["date"], "2026-12-16")
        self.assertEqual(packet["result_path"], "results/999-2.json")
        self.assertTrue(packet["test"])
        self.assertEqual([(c["id"], c["event_id"]) for c in packet["cards"]], [(1, "e2"), (2, "e1")])
        self.assertEqual([(c["id"], c["title"]) for c in packet["held"]], [(3, "보류된 거래")])
        self.assertEqual(packet["cards"][0]["evidence"], ["추가 보도"])
        self.assertEqual(packet["cards"][0]["snippet"], "한빛전자 · 2020년 · 인수")
        self.assertNotIn("본문 확인", json.dumps(packet, ensure_ascii=False))
        self.assertNotIn("https://", json.dumps(packet))
        self.assertNotIn("PRIVATE", json.dumps(packet))
        self.assertEqual(packet["digest"], packet_digest(json.loads(json.dumps(packet))))
        packet["attempt"] = "3"
        self.assertNotEqual(packet["digest"], packet_digest(packet))

    def test_recent_deliveries_use_only_past_dated_headlines(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            for day in range(10, 18):
                name = f"2026-12-{day}"
                (root / name).mkdir()
                receipt = {
                    "status": "failed" if day == 13 else "delivered", "briefing_date": name,
                    "sent_at": name + "T08:17:00+09:00",
                    "delivery": {"messages": [{"id": "PRIVATE", "text":
                        f'1. <b>M&amp;A {day}</b> · 300억\n<a href="https://example.org/">PRIVATE</a>'}]},
                }
                (root / name / "1.json").write_text(json.dumps(receipt), encoding="utf-8")
            packet = self.packet(prior_receipts=root)
            self.assertEqual([v["titles"] for v in packet["prior"]], [["M&A 15"], ["M&A 14"], ["M&A 12"]])
            self.assertNotIn("PRIVATE", json.dumps(packet))

    def test_invalid_or_ambiguous_identity_fails_closed(self):
        with self.assertRaises(ValueError):
            build_packet(self.briefing, run_id="../99", attempt="2")
        self.briefing["delivery_cards"].append(self.briefing["delivery_cards"][0])
        with self.assertRaises(ValueError):
            self.packet()
