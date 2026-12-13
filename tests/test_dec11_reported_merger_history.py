import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.config import load_queries
from newsclipper.event_history import _receipt_identity_comparison_facts, event_url_hash
from newsclipper.issues import IssueCluster
from newsclipper.merger_proposals import group_merger_proposals
from newsclipper.models import NewsItem


class ReportedMergerHistoryTests(unittest.TestCase):
    def setUp(self):
        self.day = datetime(2026, 12, 10, tzinfo=timezone.utc)
        self.url = "https://prior.example/1"
        self.title = "일곱 번 매각 무산된 KDB생명…IBK연금보험과 합병 검토"
        self.old_id = "event:deal:ibk연금보험|kdb생명|failed-deal"
        groups = []
        for n, title in enumerate((self.title, "산업은행, KDB생명·IBK연금보험 합병 검토")):
            article = NewsItem(title, f"https://news{n}.example/2", f"news{n}", self.day, "", "news_search")
            row = classify_item(article, load_queries())
            groups.append(IssueCluster(str(n), row, [row]))
        self.current, = group_merger_proposals(groups)

    def compare(self, title, old_id, *, sent=None, receipt_url=None):
        return _receipt_identity_comparison_facts(
            [(title, receipt_url or self.url, self.day)], {self.current.key: self.current.items},
            {old_id: {"last_sent": (sent or self.day).isoformat(), "facts": ["status:failed"]}},
            {event_url_hash(self.url): {old_id}}, as_of=self.day + timedelta(days=1),
        ).get(self.current.key, set())

    def test_printed_merger_review_is_already_known_despite_old_failed_sale_key(self):
        self.assertEqual(self.compare(self.title, self.old_id), {"status:merger-review", "stage:ongoing"})

    def test_an_unrelated_owner_missing_receipt_or_different_transaction_cannot_bridge(self):
        for title, owner, sent, url in (
            (self.title, "event:deal:ibk은행|kdb생명|failed-deal", self.day, self.url),
            (self.title, self.old_id, self.day - timedelta(days=1), self.url),
            (self.title, self.old_id, self.day, "https://different.example/1"),
            (self.title.replace("IBK연금보험", "한빛연금보험"), self.old_id, self.day, self.url),
            (self.title.replace("합병 검토", "합병 계약 체결"), self.old_id, self.day, self.url),
            (self.title + "설 부인", self.old_id, self.day, self.url),
            (self.title + " 가능성?", self.old_id, self.day, self.url),
            (self.title + '…“정해진 바 없다”', self.old_id, self.day, self.url),
        ):
            with self.subTest(title=title, owner=owner, sent=sent, url=url):
                self.assertNotIn("status:merger-review", self.compare(title, owner, sent=sent, receipt_url=url))

    def test_counter_is_not_a_related_company(self):
        self.assertEqual(clean_company_candidate("차례"), "")
        self.assertEqual(clean_company_candidate("차례산업"), "차례산업")
