"""Verified delivery identity repair, plus synthetic fail-open counterexamples."""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, event_url_hash
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


class October13ReceiptIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.as_of = datetime.fromisoformat("2026-10-14T08:10:00+09:00")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ledger = self.root / "events.json"
        self.receipts = self.root / "receipts"
        self.receipt = self.receipts / "2026-10-13" / "receipt.json"
        self.receipt.parent.mkdir(parents=True)

    def article(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://new-publisher.example/next-day", "new-publisher.example",
            self.as_of - timedelta(hours=1), snippet, "naver_news"), self.queries)

    def seed(self, title="삼성SDS, 우정항공 인수 계약", *, valid=True, sent_at=None,
             delivered=True, anchor=True, observed_only=False, linked_title=False, facts=None):
        sent_at = sent_at or self.as_of - timedelta(days=1)
        url = "https://old-publisher.example/deal"
        text = (f'1. <a href="{url}">{title}</a>' if linked_title else
                f'1. <b>{title}</b>\n<a href="{url}">원문 열기 ↗</a>')
        self.ledger.write_text(json.dumps({"version": 1, "events": {"event:deal:오염된|당사자|acquisition": {
            "facts": facts or ["status:observed"], "observed_facts": [], "facts_schema_version": 4,
            "last_sent": None if observed_only else sent_at.isoformat(),
            "first_seen": sent_at.isoformat(), "last_seen": sent_at.isoformat(),
            "observed_url_hashes": [event_url_hash(url if anchor else "https://other.example/unrelated")],
        }}}, ensure_ascii=False), encoding="utf-8")
        self.receipt.write_text(json.dumps({
            "status": "delivered" if delivered else "failed", "channel": "telegram", "sent_at": sent_at.isoformat(),
            "delivery": {"messages": [{"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest() if valid else "bad"}]},
        }, ensure_ascii=False), encoding="utf-8")

    def evaluate(self, items):
        before = self.ledger.read_bytes(), self.receipt.read_bytes()
        result = evaluate_event_history(items, self.ledger, as_of=self.as_of, receipt_dir=self.receipts)
        self.assertEqual(before, (self.ledger.read_bytes(), self.receipt.read_bytes()))
        return result

    def test_actual_receipt_and_ledger_preserve_five_corrected_ids_at_new_publisher(self):
        fixtures = Path(__file__).parent / "fixtures"
        history = json.loads((fixtures / "oct13_receipt_identity_history.json").read_text(encoding="utf-8"))
        self.ledger.write_text(json.dumps({"version": 1, "events": history["prior_events"]}, ensure_ascii=False), encoding="utf-8")
        self.receipt.write_text(json.dumps(history["prior_receipt"], ensure_ascii=False), encoding="utf-8")
        rows = json.loads((fixtures / "oct13_identity_raw.json").read_text(encoding="utf-8"))["items"]
        items = []
        for index, raw in enumerate(rows):
            row = deepcopy(raw)
            row["url"] = f"https://new-publisher.example/next-day/{index}"
            row["published_at"] = self.as_of - timedelta(hours=1)
            items.append(classify_item(NewsItem(**row), self.queries))
        display, statuses, _ = self.evaluate(items)
        self.assertEqual(display, [])
        self.assertEqual(len(statuses), 5)
        self.assertEqual(set(statuses.values()), {"unchanged"})

    def test_verified_headline_links_and_primary_links_supply_visible_baseline(self):
        for linked in (False, True):
            self.seed(linked_title=linked)
            self.assertEqual(self.evaluate([self.article("삼성SDS, 우정항공 인수 계약")])[0], [])

    def test_unverified_unanchored_unsent_future_and_old_receipts_do_not_supply_baseline(self):
        for options in ({"valid": False}, {"delivered": False}, {"anchor": False}, {"observed_only": True},
                        {"sent_at": self.as_of + timedelta(hours=1)}, {"sent_at": self.as_of - timedelta(days=8)}):
            with self.subTest(options=options):
                self.seed(**options)
                _, statuses, _ = self.evaluate([self.article("삼성SDS, 우정항공 인수 계약")])
                self.assertEqual(set(statuses.values()), {"new"})

    def test_different_buyer_target_or_reversed_roles_stay_new(self):
        self.seed()
        for title in ("네이버, 우정항공 인수 계약", "삼성SDS, 누리항공 인수 계약", "우정항공, 삼성SDS 인수 계약"):
            with self.subTest(title=title):
                self.assertEqual(set(self.evaluate([self.article(title)])[1].values()), {"new"})

    def test_new_closing_and_new_price_are_material_updates(self):
        self.seed(facts=["status:observed", "price:999억원", "status:completed"])
        # Polluted old entry facts cannot suppress either newly visible fact.
        for title, snippet in (
            ("삼성SDS, 우정항공 인수 완료", "삼성SDS는 우정항공 지분 100% 인수를 완료했다."),
            ("삼성SDS, 우정항공 인수가격 999억원으로 변경", "양사는 인수가격을 999억원으로 변경했다."),
        ):
            with self.subTest(title=title):
                self.assertEqual(set(self.evaluate([self.article(title, snippet)])[1].values()), {"updated"})

    def test_future_contract_headline_does_not_hide_subsequent_signing(self):
        self.seed(title="삼성SDS, 우정항공 인수 계약 추진")
        self.assertEqual(set(self.evaluate([self.article("삼성SDS, 우정항공 인수 계약 체결",
            "삼성SDS는 우정항공 인수 계약을 체결했다.")])[1].values()), {"updated"})

    def recovered_subject_articles(self):
        fixtures = Path(__file__).parent / 'fixtures'
        history = json.loads((fixtures / 'oct13_article_subject_history.json').read_text(encoding='utf-8'))
        self.ledger.write_text(json.dumps({'version': 1, 'events': history['prior_events']}, ensure_ascii=False), encoding='utf-8')
        self.receipt.write_text(json.dumps(history['prior_receipt'], ensure_ascii=False), encoding='utf-8')
        raw = []
        for row in json.loads((fixtures / 'oct13_article_subjects_raw.json').read_text(encoding='utf-8'))['items']:
            row['published_at'] = datetime.fromisoformat(row['published_at'])
            raw.append(NewsItem(**row))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        # Deliberately discard collection metadata and source URLs: only the
        # same published text is carried to a hypothetical new publisher.
        return [classify_item(NewsItem(
            item.title, f'https://new-publisher.example/recovered/{index}',
            'new-publisher.example', self.as_of - timedelta(hours=1),
            item.raw_snippet, item.origin,
        ), self.queries) for index, item in enumerate(canonical)]

    def test_four_actual_recovered_subjects_at_new_publisher_stay_unchanged(self):
        items = self.recovered_subject_articles()
        display, statuses, _ = self.evaluate(items)
        self.assertEqual(len(statuses), 4)
        self.assertEqual(set(statuses.values()), {'unchanged'})
        self.assertEqual(display, [])
        self.assertIn('event:governance-analysis:한화:2026-10-14', statuses)

    def test_actual_recovered_contract_and_prices_remain_updates(self):
        originals = self.recovered_subject_articles()
        for original in originals:
            title, snippet = original.item.title, original.item.raw_snippet
            if '블루엠텍' in title:
                title = title.replace('경영권 매각', '경영권 매각 계약 체결')
            elif '홈플러스' in title:
                title = '홈플러스, 매각 본계약 체결…인수대금 3000억원'
                snippet = '홈플러스 경영권 매각 본계약을 오늘 체결했다. 인수대금은 3000억원으로 확정됐다.'
            elif '아센디아' in title:
                title += '…인수대금 500억원 확정'
                snippet += ' 이번 지분 인수대금은 500억원으로 확정됐다.'
            else:
                continue
            with self.subTest(title=title):
                self.assertEqual(set(self.evaluate([self.article(title, snippet)])[1].values()), {'updated'})

    def test_control_sale_receipt_does_not_bridge_other_parties_or_past_sale(self):
        items = self.recovered_subject_articles()
        original = next(item for item in items if '블루엠텍' in item.item.title)
        for old, new in (('블루엠텍', '누리팜'), ('산은인베', '미래인베')):
            other = self.article(original.item.title.replace(old, new), original.item.raw_snippet.replace(old, new))
            self.assertEqual(set(self.evaluate([other])[1].values()), {'new'})
        self.seed(title=original.item.title.replace('경영권 매각', '경영권 매각했던'))
        self.assertEqual(set(self.evaluate([original])[1].values()), {'new'})

    def test_named_analysis_bridge_requires_identical_title_company_and_verified_receipt(self):
        items = self.recovered_subject_articles()
        original = next(item for item in items if '갈라진 주주가치' in item.item.title)
        for old, new in (('한화', '누리홀딩스'), ('③', '④'), ('한쪽에만?', '다르게 적용되나?')):
            other = self.article(original.item.title.replace(old, new), original.item.raw_snippet.replace(old, new))
            self.assertEqual(set(self.evaluate([other])[1].values()), {'new'})
        for options in ({'valid': False}, {'delivered': False}, {'anchor': False}, {'observed_only': True},
                        {'sent_at': self.as_of + timedelta(hours=1)}, {'sent_at': self.as_of - timedelta(days=8)}):
            with self.subTest(options=options):
                self.seed(title=original.item.title, **options)
                self.assertEqual(set(self.evaluate([original])[1].values()), {'new'})


if __name__ == "__main__":
    unittest.main()
