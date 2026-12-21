import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import _cluster_to_dict, _telegram_cluster_lines, _telegram_delivered_facts
from scripts.replay_briefing_sequence import carry_visible_titles
from scripts.replay_saved_collection import simulated_receipt_briefing


class LongRunningReceiptTest(unittest.TestCase):
    now = datetime.fromisoformat("2026-10-20T08:12:00+09:00")
    previous_url = "https://old.example/prior-report"

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = self.root / "events.json"
        self.receipt = self.root / "receipts" / "prior" / "delivered.json"
        self.receipt.parent.mkdir(parents=True)
        self.queries = load_queries()

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://unseen.example/later", "unseen.example",
                                      self.now - timedelta(hours=20), snippet, "naver_news"), self.queries)

    def seed(self, owner, title, facts, *, digest_ok=True, url_ok=True, days=37, sent=True):
        stamp = (self.now - timedelta(days=days)).isoformat()
        title_line = f'1. <b>{title}</b>\n<a href="{self.previous_url}">원문 열기 ↗</a>'
        receipt = {"status": "delivered", "channel": "telegram", "sent_at": stamp,
                   "briefing": {"delivered_event_facts": {owner: facts}},
                   "delivery": {"messages": [{"text": title_line, "sha256": hashlib.sha256(title_line.encode()).hexdigest() if digest_ok else "bad"}]}}
        self.receipt.write_text(json.dumps(receipt))
        entry = {"first_seen": stamp, "last_seen": stamp, "last_sent": stamp if sent else None,
                 "facts_schema_version": 4, "facts": facts, "observed_facts": [],
                 "observed_url_hashes": [event_url_hash(self.previous_url if url_ok else "https://other.example/other")]}
        self.ledger.write_text(json.dumps({"version": 1, "events": {owner: entry}}))

    def evaluate(self, item):
        before = self.receipt.read_bytes(), self.ledger.read_bytes()
        display, statuses, _ = evaluate_event_history([item], self.ledger, as_of=self.now, receipt_dir=self.root / "receipts")
        self.assertEqual(before, (self.receipt.read_bytes(), self.ledger.read_bytes()))
        return next(iter(statuses.values())), display

    def test_new_signing_links_a_verified_month_old_proposal_with_same_owner_and_asset(self):
        item = self.article("오름캐피탈PE, 누리항공 매각 계약 체결", "지분 매각 본계약을 체결했다.")
        event_id = history_event_id(cluster_items([item])[0])
        old_title = "누리항공 매각 논의…오름캐피탈, 이달 계약 추진"
        self.seed(event_id, old_title, ["price:4조원"])
        self.assertEqual(self.evaluate(item), ("updated", [event_id]))
        prior = item.item.metadata["_prior_inquiry_report"]
        self.assertEqual((prior["title"], prior["url"], prior["sent_at"]),
                         (old_title, self.previous_url, (self.now - timedelta(days=37)).isoformat()))
        for unrelated in ("누리항공 매각 논의…다른캐피탈, 이달 계약 추진",
                          "누리항공화물사업부 매각 논의…오름캐피탈, 이달 계약 추진",
                          "다른캐피탈, 누리항공 매각 계약 체결…오름캐피탈 분석"):
            with self.subTest(unrelated=unrelated):
                self.seed(event_id, unrelated, ["price:4조원"])
                self.evaluate(item)
                self.assertNotIn("_prior_inquiry_report", item.item.metadata)

    def test_december_signing_renders_the_actual_november_receipt(self):
        self.now = datetime.fromisoformat("2026-12-07T08:12:00+09:00")
        item = self.article("센트로이드PE, 테일러메이드 매각 계약 체결… 3.8조원")
        cluster = cluster_items([item])[0]
        event_id = history_event_id(cluster)
        original = Path(__file__).resolve().parents[1] / ".delivery-receipts/2026-11-04/41735635665.json"
        receipt = json.loads(original.read_text())
        self.previous_url = "https://www.ebn.co.kr/news/articleView.html?idxno=1730308"
        self.seed(event_id, "", receipt["briefing"]["delivered_event_facts"][event_id])
        self.receipt.write_bytes(original.read_bytes())
        stored = json.loads(self.ledger.read_text())
        for key in ("first_seen", "last_seen", "last_sent"):
            stored["events"][event_id][key] = receipt["sent_at"]
        self.ledger.write_text(json.dumps(stored))
        self.assertEqual(self.evaluate(item), ("updated", [event_id]))
        telegram = "\n".join(_telegram_cluster_lines(cluster, 1, False, "updated", {"status:contract"}))
        self.assertIn("11/4 브리핑", telegram)
        self.assertIn(self.previous_url, telegram)
        self.assertIn("이달 계약 추진", telegram)

    def test_rollover_decision_links_sale_without_reopening_it(self):
        article = self.article("프리미어, 한국펀드파트너스 품는다…PTA 재출자 불참")
        first = "한국펀드파트너스 매각 18일 종결…PTA, 첫 엑시트"
        owner = "event:ownership-transfer:한국펀드파트너스"
        self.seed(owner, first, ["status:observed"], days=3)
        status, ids = self.evaluate(article)
        self.assertEqual(status, "updated")
        self.assertTrue(ids)
        cluster, = cluster_items([article])
        facts = {"condition:rollover-declined:pta"}
        message = "\n".join(_telegram_cluster_lines(cluster, 1, False, status, facts))
        self.assertIn("한국펀드파트너스 인수 후속…PTA 재출자 불참", message)
        self.assertIn(first, message)
        self.assertEqual(_telegram_delivered_facts(cluster, facts), facts)
        card = _cluster_to_dict(cluster, briefing=Briefing(self.now, [article], []))
        self.assertEqual((card["story_role"], card["deal_status"]), ("status_update", "unknown"))
        self.assertEqual(card["title_presentation"]["changes"], ["seller_rollover_update"])
        for title in (first.replace("PTA", "다른회사"), first.replace("파트너스", "증권"),
                      first.replace("종결", "결렬"), first.replace("종결", "종결 전망")):
            self.seed(owner, title, ["status:observed"], days=3)
            self.assertEqual(self.evaluate(article)[0], "new")
            self.assertNotIn("_prior_inquiry_report", article.item.metadata)
        self.seed(ids[0], "프리미어, 한국펀드파트너스 인수 후속…PTA 재출자 불참", sorted(facts), days=1)
        self.assertEqual(self.evaluate(article)[0], "unchanged")

    def test_sequence_carries_only_visible_facts_and_links_the_next_milestone(self):
        item = self.article("오름캐피탈, 누리항공 매각 계약 체결")
        owner = history_event_id(cluster_items([item])[0])
        title = "오름캐피탈, 누리항공 매각 계약 추진"
        self.seed(owner, title, ["stage:ongoing"])
        simulated = json.loads(self.receipt.read_text())
        self.receipt.unlink()
        self.receipt.parent.rmdir()
        preview = self.root / "preview"
        preview.mkdir()
        (preview / "telegram.txt").write_text(simulated["delivery"]["messages"][0]["text"])
        # The prior source had a proposed price that did not appear in the
        # card. Another event was held back. Neither belongs in a receipt.
        public_events = [{"event_id": owner, "material_facts": ["stage:ongoing", "price:500억원"]},
                         {"event_id": "event:second-leg"}]
        receipt_projection = simulated_receipt_briefing(public_events, {
            owner: ["stage:ongoing", "stage:ongoing"], "event:held": ["status:completed"], "event:second-leg": [],
        })
        report = {"simulated_at": simulated["sent_at"], "receipt_briefing": receipt_projection,
                  "cards": [{"event_id": owner, "facts": public_events[0]["material_facts"]}]}
        history = self.root / "receipts"
        day = report["simulated_at"][:10]
        carry_visible_titles(self.root, day, report, history)
        self.receipt = history / day / "simulation-only.json"
        result = json.loads(self.receipt.read_text())["briefing"]
        self.assertEqual(result["event_ids"], [owner, "event:second-leg"])
        self.assertEqual(result["delivered_event_facts"], {owner: ["stage:ongoing"], "event:second-leg": []})
        self.assertEqual(self.evaluate(item), ("updated", [owner]))
        self.assertEqual(item.item.metadata["_prior_inquiry_report"]["url"], self.previous_url)

        # Historical replays without renderer facts remain readable but cannot
        # fabricate receipt ownership from the report's observed card list.
        self.receipt.unlink()
        self.receipt.parent.rmdir()
        del report["receipt_briefing"]
        carry_visible_titles(self.root, day, report, history)
        self.assertNotIn("briefing", json.loads(self.receipt.read_text()))
        self.evaluate(item)
        self.assertNotIn("_prior_inquiry_report", item.item.metadata)

    def test_exact_completed_stake_is_not_rediscovered_under_a_new_event_id(self):
        prior = "오름캐피탈, 누리항공 지분 85% 인수 완료"
        owner = "event:ownership-transfer:누리항공"
        self.seed(owner, prior, ["stage:confirmed", "status:completed", "stake-ratio:85"])
        recap = "9월 13일자 보도에 따르면 오름캐피탈은 누리항공 지분 85% 인수를 완료했다."
        self.assertEqual(self.evaluate(self.article(prior + "…실적에 관심", recap)), ("unchanged", []))
        for other_report in (recap.replace("85%", "35%"), recap.replace("9월 13일", "9월 14일"),
                             recap + " 오늘 같은 규모 지분을 취득했다.", "오늘 별도 계약을 통해 지분을 샀다."):
            with self.subTest(other_report=other_report):
                self.assertEqual(self.evaluate(self.article(prior, other_report))[0], "new")
        for title in (prior.replace("85%", "5%"), prior.replace("오름캐피탈", "다른캐피탈"),
                      prior.replace("누리항공", "누리항공화물사업부"),
                      prior.replace("인수 완료", "추가 인수 완료")):
            with self.subTest(title=title):
                self.assertEqual(self.evaluate(self.article(title, recap))[0], "new")
        self.assertEqual(self.evaluate(self.article(prior + "…인수대금 500억원", recap))[0], "updated")

    def test_receipt_digest_date_event_owner_and_delivered_status_are_required(self):
        prior = "오름캐피탈, 누리항공 지분 85% 인수 완료"
        for opts in ({"digest_ok": False}, {"url_ok": False}, {"days": -1},
                     {"days": 122}, {"sent": False}):
            with self.subTest(opts=opts):
                self.seed("event:ownership-transfer:누리항공", prior, ["status:completed"], **opts)
                self.assertEqual(self.evaluate(self.article(prior, "9월 13일자 기사에서 오름캐피탈이 누리항공 지분 85% 인수를 완료했다고 알렸다."))[0], "new")
        self.seed("event:ownership-transfer:누리항공", prior, ["status:contract"])
        self.assertEqual(self.evaluate(self.article(prior, "9월 13일자 기사에서 오름캐피탈이 누리항공 지분 85% 인수를 완료했다고 알렸다."))[0], "new")
