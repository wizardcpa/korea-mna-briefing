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
