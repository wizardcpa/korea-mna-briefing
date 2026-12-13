from datetime import datetime, timezone
import unittest

from newsclipper.issues import IssueCluster
from newsclipper.merger_proposals import group_merger_proposals
from newsclipper.models import ClassifiedItem, NewsItem


def cluster(title, snippet="", *, source="신문", origin="news_search"):
    row = ClassifiedItem(
        NewsItem(title, "https://" + source + ".example/" + title, source,
                 datetime(2026, 12, 9, tzinfo=timezone.utc), snippet, origin),
        "무산", "", "", 50, "", [],
    )
    return IssueCluster(title, row, [row])


class MergerProposalTest(unittest.TestCase):
    def setUp(self):
        self.prior = cluster("일곱 번 매각 무산된 KDB생명…IBK연금보험과 합병 검토",
                             "IBK기업은행의 자회사인 IBK연금보험과 합병하는 방안을 검토하고 있다.", source="가")
        self.owners = cluster("산은, KDB생명·IBK연금 합병 추진", "KDB생명과 IBK연금보험의 합병이 거론된다.", source="나")
        self.review = cluster("산업은행, KDB생명·IBK연금보험 합병 검토…자본확충 부담 관건", source="다")

    def test_prior_auctions_belong_to_history_of_proposed_merger(self):
        context = cluster("7번 매각 불발된 KDB생명…IBK 장민영 앞에 놓인 고민들",
                          "KDB생명의 새 인수 후보로 IBK기업은행이 떠올랐다.")
        (group,) = group_merger_proposals([self.prior, self.owners, self.review, context])
        self.assertEqual(group.key, "event:deal:ibk연금보험|kdb생명|merger")
        self.assertIs(group.representative, self.review.representative)
        for row in group.items:
            self.assertEqual(row.item.metadata["_reviewed_proposal"]["facts"], ["stage:ongoing", "status:merger-review"])
            self.assertEqual(row.item.metadata["transaction_parties"], ["KDB생명", "IBK연금보험"])
            self.assertEqual(row.deal_status, "review")

    def test_unrelated_parent_bid_and_other_merger_are_independent(self):
        competitor = cluster("7번 매각 불발된 KDB생명…다른금융 앞에 놓인 고민들",
                             "KDB생명의 새 인수 후보로 다른금융이 떠올랐다.")
        bid = cluster("7번 매각 불발된 KDB생명…IBK 본입찰 참여, 남은 과제",
                      "KDB생명의 새 인수 후보로 IBK기업은행이 떠올랐다.")
        different = cluster("산업은행, KDB생명·IBK연금자산 합병 검토")
        for separate in (competitor, bid, different):
            with self.subTest(title=separate.key):
                results = group_merger_proposals([self.prior, self.owners, self.review, separate])
                self.assertIn(separate, results)
                self.assertNotIn("_reviewed_proposal", separate.representative.item.metadata)

    def test_same_pair_actual_decision_is_preserved(self):
        for title in ("KDB생명·IBK연금보험 합병안 승인", "KDB생명·IBK연금보험 합병계약 체결",
                      "KDB생명·IBK연금보험 합병 철회"):
            with self.subTest(title=title):
                records = [self.prior, self.review, cluster(title)]
                self.assertEqual(group_merger_proposals(records), records)
                self.assertTrue(all("_reviewed_proposal" not in row.representative.item.metadata for row in records))

    def test_unrelated_sale_does_not_attach_without_named_parent(self):
        no_parent = cluster("세 차례 매각 무산된 한빛생명…샘연금보험과 합병 검토", source="가")
        proposal = cluster("소유주, 한빛생명·샘연금보험 합병 추진", source="나")
        context = cluster("7번 매각 불발된 한빛생명…샘은행 앞에 놓인 고민들",
                          "한빛생명의 새 인수 후보로 샘은행이 떠올랐다.")
        result = group_merger_proposals([no_parent, proposal, context])
        self.assertEqual(len(result), 2)
        self.assertIn(context, result)
