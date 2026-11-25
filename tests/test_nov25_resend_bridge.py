"""November 25: the same deal resent under a new event ID after a wording change.

포스코인터 셰일가스 인수 완료 and MBK·와콤 were sent on 11/23, 바로팜·정우신약 on
11/24; on 11/25 each came back as "new" because the wording, not the deal,
changed. A delivered headline that names two of today's distinct parties and
the same kind of deal within three weeks is now the comparison baseline.
"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _telegram_cluster_lines

RECEIPTS = Path(__file__).resolve().parents[1] / ".delivery-receipts"
SENT = [
    # receipt, original event ID, ledger last_sent, primary URLs of the sent cards, delivered facts
    ("2026-11-23/45081777002.json", "event:deal:셰일가스|포스코인터내셔널|acquisition",
     "2026-11-23T08:16:28.497955+09:00", ["http://sateconomy.co.kr/news/view/1065607098461253"],
     ["stage:confirmed", "status:completed"]),
    ("2026-11-23/45081777002.json", "event:ownership-transfer:mbk가",
     "2026-11-23T08:16:28.497955+09:00", ["https://www.khan.co.kr/article/202611211636001"], ["price:1조원"]),
    ("2026-11-24/45286437259.json", "event:article:8b11d36e4a2e4831c82e9201",
     "2026-11-24T08:16:20.587564+09:00", ["https://www.kpanews.co.kr/news/articleView.html?idxno=549660"],
     ["price:100억원"]),
]


class ResendBridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.receipts = root / "receipts"
        self.ledger = root / "events.json"
        events = {}
        for path, event_id, sent_at, urls, facts in SENT:
            destination = self.receipts / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(RECEIPTS / path, destination)
            events[event_id] = {"first_seen": sent_at, "last_seen": sent_at, "last_sent": sent_at,
                                "facts": facts, "facts_schema_version": 4,
                                "observed_url_hashes": [event_url_hash(url) for url in urls]}
        self.ledger.write_text(json.dumps({"version": 1, "events": events}), encoding="utf-8")
        self.as_of = datetime.fromisoformat("2026-11-25T08:11:00+09:00")

    def evaluate(self, *titles, as_of=None):
        as_of = as_of or self.as_of
        rows = [classify_item(NewsItem(title, f"https://today{index}.example/news/{index}", f"today{index}.example",
                                       as_of - timedelta(hours=index + 1), "", "news_search"), self.queries)
                for index, title in enumerate(titles)]
        clusters = run_daily_preflight(rows).clusters
        self.assertEqual(len(clusters), 1, [cluster.key for cluster in clusters])
        ids, statuses, _facts = evaluate_event_history(rows, self.ledger, as_of=as_of, clusters=clusters,
                                                       receipt_dir=self.receipts)
        return clusters[0], statuses

    def test_reworded_repeat_of_a_sent_deal_is_not_new(self):
        for titles in (
            ("바로팜, 정우신약 100억원에 인수 추진…내년 상반기 마무리", "바로팜, 정우신약 100억에 인수 추진…GMP 생산기지 확보"),
            ("포스코인터, 美 셰일가스전 인수 완료⋯LNG 생산거점 확대",),
            ("MBK파트너스, 日 와콤 인수 추진⋯삼성전자, 재투자 통해 지분 유지",),
        ):
            with self.subTest(titles=titles):
                _cluster, statuses = self.evaluate(*titles)
                self.assertNotIn("new", statuses.values(), statuses)

    def test_new_visible_fact_is_an_update_that_names_the_sent_card(self):
        cluster, statuses = self.evaluate("포스코인터내셔널, 5억5000만달러 투자해 미국 셰일가스전 인수 완료")
        self.assertEqual(list(statuses.values()), ["updated"])
        text = "\n".join(_telegram_cluster_lines(cluster, 1, True, history_status="updated"))
        self.assertIn("11/23 브리핑: ", text)
        self.assertIn("포스코인터, 美 셰일가스 인수 완료", text)

    def test_one_shared_party_another_deal_kind_or_an_old_send_stays_new(self):
        for titles, as_of in (
            (("MBK파트너스, 日 산큐 인수 추진",), None),        # same buyer, another target
            (("KKR, 日 와콤 인수 추진",), None),               # rival bidder for the same target
            (("바로팜, 정우신약 흡수합병 결정",), None),          # a merger is another event
            (("정우신약, 바로팜 인수 추진",), None),              # buyer and target reversed
            (("바로팜, 정우신약 100억원에 인수 추진",), datetime.fromisoformat("2026-12-20T08:11:00+09:00")),
        ):
            with self.subTest(titles=titles):
                _cluster, statuses = self.evaluate(*titles, as_of=as_of)
                self.assertEqual(list(statuses.values()), ["new"], statuses)

    def test_compound_foreign_amounts_and_annual_returns(self):
        def facts(title):
            item = classify_item(NewsItem(title, "https://x.example/1", "x", self.as_of, "", "news_search"), self.queries)
            return {fact for fact in material_event_facts([item]) if fact.startswith("price:")}
        self.assertEqual(facts("포스코인터내셔널, 5억5000만달러 투자해 미국 셰일가스전 인수 완료"), {"price:5.5억달러"})
        self.assertEqual(facts("A사, B사 12억 5000만 달러에 인수"), {"price:12.5억달러"})
        self.assertEqual(facts("포스코 미국 셰일가스전 인수 완료…연 1000억원 수익원 확보"), set())

    def test_creditors_are_not_the_company_being_sold(self):
        cluster, = cluster_items([classify_item(NewsItem(
            "중앙일보, 빚 전액 갚고 새 주인 맞는다…채권단 매각 승인", "https://x.example/2", "x",
            self.as_of, "", "news_search"), self.queries)])
        from newsclipper.event_history import history_event_id
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:중앙일보")


if __name__ == "__main__":
    unittest.main()
