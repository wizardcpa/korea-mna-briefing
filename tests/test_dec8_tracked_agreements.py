from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash, history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_cluster_lines, filter_telegram_delivery_clusters
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from newsclipper.tracked_agreements import current_announcement, direct_contract_url


ROOT = Path(__file__).resolve().parents[1]
TODAY = datetime.fromisoformat("2026-12-08T08:13:08+09:00")
OLD_ID = "event:ownership-transfer:레터박스"
PRIOR_URL = "https://news.einfomax.co.kr/news/articleView.html?idxno=4443531"
TITLE = "NYT, 영화 리뷰 플랫폼 레터박스드 4300억원에 인수"


def item(title=TITLE, snippet="", when=TODAY, origin="naver_news", url="https://www.kbmaeil.com/article/20261208500032"):
    return NewsItem(title, url, "news", when, raw_snippet=snippet, origin=origin)


def prepare(rows):
    classified = [classify_item(row, load_queries()) for row in rows]
    clusters = cluster_items(classified)
    prepare_target_markets(clusters, TODAY.date())
    recheck_publication_target_markets(clusters, classified, as_of=TODAY)
    return classified, clusters


class TrackedAgreementTest(TestCase):
    def test_actual_receipt_allows_only_a_new_verified_agreement(self):
        actual = json.loads(next((ROOT / ".delivery-receipts/2026-11-09").glob("*.json")).read_text())
        previous = {"facts": actual["briefing"]["delivered_event_facts"][OLD_ID],
                    "last_sent": actual["sent_at"], "last_seen": actual["sent_at"],
                    "observed_url_hashes": [event_url_hash(PRIOR_URL)]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            receipts = folder / "receipts/2026-11-09"
            receipts.mkdir(parents=True)
            ledger = folder / "history.json"
            ledger.write_text(json.dumps(dict(version=1, events={OLD_ID: previous})))
            rows, clusters = prepare([item(snippet="거래는 2027년 1분기에 마무리될 전망이다.")])
            cluster = clusters[0]
            eid = history_event_id(cluster)
            self.assertEqual(material_event_facts(cluster), {"price:3.3억달러", "status:contract"})
            def compare():
                _, statuses, _ = evaluate_event_history(rows, ledger, as_of=TODAY, clusters=clusters, receipt_dir=receipts.parent)
                return statuses[eid], filter_telegram_delivery_clusters(clusters)
            self.assertEqual(compare(), ("new", []))
            rows[0].item.metadata["_prior_inquiry_report"] = {"basis": "receipt-to-definitive-agreement", "url": PRIOR_URL}
            self.assertFalse(filter_telegram_delivery_clusters(clusters))
            saved = receipts / "test.json"
            saved.write_text(json.dumps(actual))
            self.assertEqual(compare(), ("updated", [cluster]))
            text = "\n".join(_telegram_cluster_lines(cluster, 1, True, history_status="updated"))
            self.assertIn("레터박스드 3억3000만달러에 인수 계약 체결", text)
            self.assertIn("11/9 브리핑", text)
            self.assertIn(PRIOR_URL, text)
            self.assertIn("investors.tiny.com", text)
            self.assertNotIn("4300억원", text)
            self.assertNotIn("거래 종결", text)
            current = {"facts": ["status:contract", "price:3.3억달러"], "last_seen": (TODAY - timedelta(hours=1)).isoformat(),
                       "last_sent": (TODAY - timedelta(hours=1)).isoformat()}
            ledger.write_text(json.dumps(dict(version=1, events={OLD_ID: previous, eid: current})))
            self.assertEqual(compare(), ("unchanged", []))
            ledger.write_text(json.dumps(dict(version=1, events={OLD_ID: previous})))
            # An invalid digest or a different buyer with a genuine digest is insufficient.
            for message in actual["delivery"]["messages"]:
                message["text"] = message["text"].replace("뉴욕타임스", "다른인수사")
            saved.write_text(json.dumps(actual))
            self.assertEqual(compare(), ("new", []))
            for message in actual["delivery"]["messages"]:
                message["sha256"] = sha256(message["text"].encode()).hexdigest()
            saved.write_text(json.dumps(actual))
            self.assertEqual(compare(), ("new", []))

    def test_pr_excludes_other_parties_old_reports_and_changed_stages(self):
        for title, snippet, date in [
            ("NYT, 레터박스드 인수 계약 철회", "", TODAY),
            ("다른인수자, 레터박스드 인수", "", TODAY),
            ("NYT, 레터박스드 6억달러에 인수", "", TODAY),
            ("NYT, 레터박스드 인수 추진", "", TODAY),
            (TITLE, "이번 인수 계약을 해지했다.", TODAY),
            (TITLE, "", TODAY - timedelta(days=2)),
            (TITLE, "", TODAY + timedelta(days=5)),
        ]:
            with self.subTest(title=title, date=date):
                self.assertIsNone(current_announcement(item(title, snippet, date)))
        self.assertTrue(current_announcement(item("NYT, 레터박스드 3억3000만달러에 인수")))

    def test_new_unlisted_case_requires_direct_release(self):
        title = "알파그룹, 베타필름 인수 계약 체결"
        official = item(title, origin="company_release", url="https://alpha.example.com/press/agreement")
        news = item(title)
        self.assertEqual(direct_contract_url(prepare([official])[0]), official.url)
        self.assertIsNone(direct_contract_url(prepare([news])[0]))
        self.assertIsNone(direct_contract_url(prepare([item(title + " 예정", origin="company_release")])[0]))

    def test_other_foreign_issuer_can_report_certified_advance_without_configuration(self):
        release = item("알파그룹, 베타필름 인수 계약 체결", origin="company_release",
                       url="https://alpha.example.org/releases/transaction")
        rows, clusters = prepare([release])
        cluster = clusters[0]
        eid = history_event_id(cluster)
        release.metadata["_publication_target_market"] = dict(market="overseas", korea_link=False, foreign_only=True,
                                                              country="US", evidence=[], reason="target_located")
        prior = "https://archive.example.org/deal/1"
        time = (TODAY - timedelta(days=10)).isoformat()
        text = f'1. <b>알파그룹, 베타필름 인수 협상</b>\n<a href="{prior}">원문 열기 ↗</a>'
        payload = dict(status="delivered", channel="telegram", sent_at=time,
                       delivery=dict(messages=[dict(text=text, sha256=sha256(text.encode()).hexdigest())]),
                       briefing=dict(delivered_event_facts={eid: ["stage:ongoing"]}))
        entry = dict(last_seen=time, last_sent=time, facts=["stage:ongoing"], observed_url_hashes=[event_url_hash(prior)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            ledger = store / "history.json"
            ledger.write_text(json.dumps(dict(version=1, events={eid: entry})))
            day = store / "receipts" / time[:10]
            day.mkdir(parents=True)
            self.assertFalse(filter_telegram_delivery_clusters(clusters))
            (day / "test.json").write_text(json.dumps(payload))
            _, statuses, _ = evaluate_event_history(rows, ledger, as_of=TODAY, receipt_dir=day.parent, clusters=clusters)
            self.assertEqual(statuses[eid], "updated")
            self.assertEqual(filter_telegram_delivery_clusters(clusters), [cluster])
            self.assertIn(prior, "\n".join(_telegram_cluster_lines(cluster, 1, True)))
