"""Cross-day exact parties, and an attributed demand versus an issuer decision."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id, material_event_facts
from newsclipper.issues import IssueCluster, _governance_analysis_event_key
from newsclipper.models import NewsItem
from newsclipper.preflight import coalesce_history_event_clusters, run_daily_preflight
from newsclipper.renderers import _cluster_transaction_parties, _telegram_cluster_lines, _telegram_delivered_facts
from newsclipper.transaction_evidence import merger_withdrawal_demand

DAY = datetime.fromisoformat("2026-12-29T08:12:00+09:00")
SENT = "2026-12-28T08:35:00+09:00"
QUOTE = '조국혁신당 경남도당 "경남·부산은행 합병 철회"'
LEAD = "조국혁신당 경남도당이 부산은행과 경남은행 합병 검토를 즉각 철회하라고 촉구했습니다."
DEMAND = "조국혁신당·진보당 경남도당, 경남은행 합병 철회 촉구"
MERGER = "event:deal:경남은행|부산은행|merger"


def row(title, snippet="", i=1):
    return classify_item(NewsItem(title, f"https://example.org/{i}", "source", DAY, snippet), load_queries())


class Dec29IdentityTests(TestCase):
    def test_round_recipient_and_funding_source(self):
        for title, lead, recipient, source, suffix in [
            ("로봇에 ‘반사신경’ 구현한 에이드올, MYSC서 10억 원 투자 유치",
             "에이드올이 MYSC로부터 10억원을 투자받았다.",
             "에이드올", "MYSC", "amount:krw:10억"),
            ("비지트, 현대차증권 운용 블라인드 조합서 시리즈A 투자 유치",
             "비지트가 현대차증권이 운용하는 블라인드 조합으로부터 시리즈A 투자를 유치했다.",
             "비지트", "현대차증권 운용 블라인드 조합", "round:series-a"),
        ]:
            with self.subTest(title=title):
                item = row(title, lead)
                cluster = IssueCluster(f"event:funding:{recipient}:{suffix}", item, [item])
                self.assertEqual(_cluster_transaction_parties(cluster), [recipient, source])

    def test_governance_names_come_from_profile_or_company_not_position(self):
        for title, companies, name in [
            ("수출입은행 한화오션 공적자금 회수에 한화 지주사 전환비용 늘어나나 : 한화 지배구조 변화 주목",
             ["수석부회장", "한화오션"], "한화오션"),
            ("[진단_식품업계 ③샘표식품] 수익성 둔화 속 지배구조 개편 추진", ["강화와"], "샘표식품"),
            ("[진단_식품업계 ③] 샘표식품 지배구조 개편 추진", ["샘표식품"], "샘표식품"),
        ]:
            with self.subTest(title=title):
                item = row(title, "올해 지분 30% 이전을 추진한다.")
                item.item.metadata["companies"] = companies
                item.story_role, item.event_type = "analysis", "governance"
                self.assertEqual(_governance_analysis_event_key(item, set()),
                                 f"governance-analysis:{name}:2026-12-29")
                if "③샘표식품" in title:
                    subject = IssueCluster(_governance_analysis_event_key(item, set()), item, [item])
                    self.assertEqual(_cluster_transaction_parties(subject), [name])
                    wrapped, = coalesce_history_event_clusters([subject])
                    self.assertEqual(_cluster_transaction_parties(wrapped), [name])
                self.assertEqual(_governance_analysis_event_key(item, {"established"}),
                                 "governance-analysis:established:2026-12-29")

    def compare(self, previous, key, facts, current):
        folder = Path(self.enterContext(TemporaryDirectory()))
        receipts = folder / "receipts"
        path = receipts / SENT[:10] / "receipt.json"
        path.parent.mkdir(parents=True)
        url = "https://prior.example/article"
        text = f'1. <b>{previous}</b>\n<a href="{url}">원문 열기 ↗</a>'
        message = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
        receipt = {"status": "delivered", "channel": "telegram", "sent_at": SENT, "delivery": {"messages": [message]}}
        path.write_text(json.dumps(receipt))
        ledger = folder / "ledger.json"
        entry = dict(last_sent=SENT, last_seen=SENT, facts=facts, observed_url_hashes=[event_url_hash(url)])
        original = json.dumps({"version": 1, "events": {key: entry}})
        ledger.write_text(original)
        shown, _, _ = evaluate_event_history([current], ledger, as_of=DAY, receipt_dir=receipts)
        self.assertEqual(ledger.read_text(), original)
        return shown

    def test_quoted_brand_requires_same_actor_and_terms(self):
        previous = "골드만삭스 ‘티맵’ 경영권 인수 계약 체결...6000억원 투자"
        old = ["status:contract", "stage:confirmed", "price:6000억원", "control:control_transfer"]
        for title, visible in (
            ("골드만삭스, 티맵모빌리티 6,000억원에 인수", False),
            ("골드만삭스, 티맵모빌리티 6,200억원에 인수", True),
            ("골드만삭스, 티맵모빌리티 6000억원에 인수 완료", True),
            ("한빛투자, 티맵모빌리티 6,000억원에 인수", True),
        ):
            with self.subTest(title=title):
                self.assertEqual(bool(self.compare(previous, "event:ownership-transfer:티맵", old, row(title))), visible)

    def test_divestiture_of_subsidiary_is_not_the_parent_buyout(self):
        story = row("티맵, 자회사 YLP 분리매각…'우협' E&F 향방 주목",
                    "골드만삭스가 티맵모빌리티 경영권 인수 계약을 체결하면서 자회사 와이엘피(YLP) 분리매각에도 속도가 붙을지 주목된다.")
        group, = run_daily_preflight([story]).clusters
        self.assertEqual(history_event_id(group), "event:ownership-transfer:ylp")
        self.assertEqual(_cluster_transaction_parties(group), ["티맵", "YLP"])

    def test_one_demand_with_attributed_source_and_no_failed_fact(self):
        stories = [row(QUOTE, LEAD), row(DEMAND, "경남은행·부산은행 합병 철회를 촉구했다.", 2),
                   row('"BNK경남·부산은행 합병 계획 철회해야"', "", 3)]
        cluster, = run_daily_preflight(stories).clusters
        self.assertEqual(history_event_id(cluster), MERGER)
        self.assertEqual(_cluster_transaction_parties(cluster), ["경남은행", "부산은행"])
        self.assertEqual(len(cluster.items), 3)
        lines = _telegram_cluster_lines(cluster, 1, True)
        self.assertIn(DEMAND, lines[0])
        self.assertIn("https://example.org/2", "\n".join(lines))
        facts = material_event_facts(cluster)
        self.assertNotIn("status:failed", facts)
        self.assertIn("status:merger-withdrawal-demand", _telegram_delivered_facts(cluster, facts))

    def test_old_misclassified_quote_does_not_hide_real_decision(self):
        decision = "경남은행·부산은행 합병 철회 결정"
        self.assertFalse(merger_withdrawal_demand(decision))
        self.assertFalse(merger_withdrawal_demand('BNK금융 "경남·부산은행 합병 철회"'))
        self.assertIn("status:failed", material_event_facts([row(decision)]))
        self.assertTrue(self.compare(QUOTE, MERGER, ["status:failed"], row(decision)))
        self.assertFalse(self.compare(decision, MERGER, ["status:failed"], row(decision)))

    def test_unattributed_demands_are_not_new_milestones(self):
        previous = "경남·부산은행 합병 추진"
        for title in ("경남·부산은행 합병 추진 중단 촉구 잇따라", "부산·경남은행 합병 검토 철회해야"):
            with self.subTest(title=title):
                story = row(title)
                self.assertNotIn("status:failed", material_event_facts([story]))
                self.assertFalse(self.compare(previous, MERGER, ["status:observed"], story))
        roundup = row("경남·부산은행 합병 추진에 들끓는 경남…연일 반대 목소리")
        self.assertNotIn("status:merger-withdrawal-demand", material_event_facts([roundup, row(QUOTE, LEAD, 2)]))
        self.assertTrue(self.compare(previous, MERGER, ["status:observed"], row(QUOTE, LEAD)))
