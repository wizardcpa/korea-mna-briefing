"""Replay the two mornings' actual titles and old projections, with short synthetic leads."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.repair_event_ledger import apply_correction_plan
from newsclipper.renderers import _telegram_cluster_lines
from newsclipper.review_choices import parse_choices
from newsclipper.review_packet import build_packet
from newsclipper.transaction_pairs import same_deal_update, transaction_pair


FIXTURE = Path(__file__).parent / "fixtures" / "dec23_transaction_pairs.json"


def morning(day):
    return json.loads(FIXTURE.read_text(encoding="utf-8"))[f"2026-12-{day}"]


def validate(case, held, keep, quote):
    # Renumber the compact fixture and retain the real 1/3 limit.
    cards = [dict(row, event_type="mna") for row in case["cards"]]
    if len(cards) == 2:
        cards.append(dict(event_id="event:other", title="별건", public_section="주요 공시"))
    packet = build_packet(dict(generated_at=case["cutoff"], collection_cutoff_at=case["cutoff"],
                               delivery_cards=cards), run_id=case["run_id"], attempt="1")
    choice = dict(id=held, reason="duplicate", keep=keep, quote=quote)
    data = {key: packet[key] for key in ("date", "run_id", "attempt", "test", "digest")}
    data.update(schema="ma-review-result-v1", holds=[choice], watch=[], flags=[])
    return parse_choices(json.dumps(data).encode(), packet, cards)


class DeliveryPairsTests(TestCase):
    def test_actual_settlement_remains_an_update_after_the_mislabeled_approval(self):
        root = FIXTURE.parents[2]
        plan = root / "config/ledger-corrections/2026-12-23-combination-approval.json"
        change, = json.loads(plan.read_text(encoding="utf-8"))["changes"]
        key = change["event_id"]
        when = datetime.fromisoformat("2026-12-24T08:12:00+09:00")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "comparison.json"
            path.write_text(json.dumps({"version": 1, "events": {key: change["before"]}}), encoding="utf-8")
            apply_correction_plan(path, plan, evidence_root=root, apply=True)
            self.assertTrue(apply_correction_plan(path, plan, evidence_root=root)["already_applied"])
            fixed = json.loads(path.read_text(encoding="utf-8"))["events"][key]
            for field in ("facts", "last_sent", "observed_url_hashes", "observed_fingerprints"):
                self.assertEqual(fixed[field], change["before"][field])
            self.assertEqual(fixed["reviewed_comparison_excluded_facts"], ["status:completed"])
            row = classify_item(NewsItem("다우·CJ 컨소시엄, 중앙일보 인수대금 납입 완료",
                                         "https://example.org/settlement", "news", when), load_queries())
            deltas = {}
            display, statuses, _ = evaluate_event_history(
                [row], path, as_of=when, clusters=[IssueCluster(key, row, [row])],
                receipt_dir=Path(folder) / "receipts", fact_deltas=deltas,
            )
            self.assertIn(key, display)
            self.assertEqual(statuses[key], "updated")
            self.assertIn("status:completed", deltas[key])

    def test_filing_and_news_headlines_identify_the_same_buyer_and_target(self):
        for title, expected in (
            ("비트맥스, 앱튼 주식 약 317억 원에 취득 결정", ("비트맥스", "앱튼")),
            ("한국첨단소재, 한국첨단솔루션 주식 약 20억 원에 취득 결정", ("한국첨단소재", "한국첨단솔루션")),
            ("한빛그룹, 美 태양전자 45% 지분 인수", ("한빛그룹", "태양전자")),
            ("11번가, 태양전자 지분 45% 인수", ("11번가", "태양전자")),
            ("더블유게임즈가 더블다운 공개매수 조건 완화", ("더블유게임즈", "더블다운인터액티브")),
        ):
            with self.subTest(title=title):
                self.assertEqual(transaction_pair({"title": title}), expected)

    def test_adverse_updates_are_distinct_even_with_the_same_consideration(self):
        title = "한빛그룹, 청운전자 지분 55% 1000억원 인수"
        for change in ("계약 해지", "계약 해제", "잔금 미납", "납입 연기", "사실 아냐", "법원 제동"):
            with self.subTest(change=change):
                self.assertFalse(same_deal_update({"title": title}, {"title": title + "…" + change}))
                case = morning(23)
                for i, text in enumerate((title + "…" + change, title)):
                    case["cards"][i].update(title=text, transaction_parties=["한빛그룹", "청운전자"],
                                            deal_status="announced", material_facts=["price:1000억원"])
                self.assertFalse(validate(case, 1, 2, "청운전자")["holds"])

    def test_articles_are_grouped_before_optional_review_in_either_order(self):
        queries = load_queries()
        for day, status in [(22, "status:tender-offer"), (23, "status:regulatory-approved")]:
            rows = morning(day)["cards"]
            for ordered in (rows, rows[::-1]):
                with self.subTest(day=day, first=ordered[0]["delivery_id"]):
                    news = [classify_item(NewsItem(
                        title=r["title"], url=r["url"], source="news_search",
                        raw_snippet=r["sample_lead"], published_at=datetime.fromisoformat(r["published_at"]),
                    ), queries) for r in ordered]
                    clusters = run_daily_preflight(news).clusters
                    self.assertEqual(len(clusters), 1)
                    self.assertCountEqual([c.item.url for c in clusters[0].items], [r["url"] for r in rows])
                    facts = material_event_facts(clusters[0])
                    self.assertIn(status, facts)
                    self.assertIn("stage:confirmed", facts)
                    self.assertNotIn("stage:ongoing", facts)
                    lines = _telegram_cluster_lines(clusters[0], 1, True)
                    self.assertNotRegex(" ".join(lines), r"관련 회사: (DDI|다우키움)")
                    self.assertFalse({"status:preferred-bidder", "status:completed"} & set(facts))

    def test_old_stage_mismatch_is_insufficient_to_veto_the_same_update(self):
        self.assertTrue(validate(morning(22), 1, 2, "더블유게임즈")["holds"])
        case = morning(23)
        self.assertTrue(validate(case, 1, 3, "중앙일보")["holds"])
        # Keep the only source of explicit terms if this fallback would discard it.
        self.assertEqual(validate(case, 2, 3, "중앙일보")["rejection_codes"],
                         [{"id": 2, "code": "distinct_terms"}])
        for other in (1, 3):
            self.assertTrue(validate(case, other, 2, "중앙일보")["holds"])

    def test_editor_cannot_hide_a_filing_another_buyer_or_changed_consideration(self):
        for changes in (
            {"public_section": "주요 공시"},
            {"title": "공정위, 가람그룹의 중앙일보 인수 승인"},
            {"material_facts": ["price:5900억원"]},
            {"title": "다우·CJ, 중앙일보 인수대금 납입 완료", "deal_status": "completed"},
        ):
            with self.subTest(changes=changes):
                case = morning(23)
                case["cards"][0].update(changes)
                self.assertFalse(validate(case, 1, 2, "중앙일보")["holds"])
