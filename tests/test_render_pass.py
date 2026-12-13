import unittest
from unittest.mock import patch

from newsclipper import renderers
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem


class RenderEvidenceTest(unittest.TestCase):
    def test_evidence_is_scoped_to_input_and_pass(self):
        row = ClassifiedItem(NewsItem("거래", "https://example.org/1", "출처"), "", "", "", 1, "")
        cluster = IssueCluster("deal", row, [row])

        @renderers._reuse_cluster_facts
        def render():
            renderers._cluster_facts(cluster).clear()
            self.assertEqual(renderers._cluster_facts(cluster), {"status:observed"})
            row.item.metadata["new_evidence"] = True
            self.assertEqual(renderers._cluster_facts(cluster), {"status:contract"})
            raise ValueError("interrupted")

        with patch.object(renderers, "material_event_facts",
                          side_effect=[{"status:observed"}, {"status:contract"}, {"status:completed"}]):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                render()
            self.assertEqual(renderers._cluster_facts(cluster), {"status:completed"})

    def test_status_rendering_cannot_rewrite_classification_evidence(self):
        news = NewsItem("가나다 IPO 포기, 모회사 완전 자회사화 추진", "https://example.org/2", "보도",
                        raw_snippet="모회사가 지분을 확보한다.",
                        metadata={"event_evidence_snippet": "가나다의 기존 발송 비교 근거"})
        row = ClassifiedItem(news, "", "", "", 1, "", event_type="mna")
        renderers._transaction_status_label(row)
        self.assertEqual(news.metadata["event_evidence_snippet"], "가나다의 기존 발송 비교 근거")
