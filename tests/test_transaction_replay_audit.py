import unittest

from scripts.audit_transaction_replay import compare


class SourceCoverageTests(unittest.TestCase):
    def test_preserves_many_to_one_and_reports_nonpublic_sources(self):
        def card(title, urls, status="new"):
            return {"title": title, "source_links": [{"url": url} for url in urls], "status": status}

        a, b, c, d = (card(name, [name]) for name in "abcd")
        merged, extra = card("combined", ["a","b"]), card("extra", ["e"])
        report = compare({"delivery_cards": [a,b,c,d]},
                         {"delivery_cards": [merged,extra], "events": [merged,extra,card("c",["c"],"unchanged")]})
        self.assertEqual(report["old_cards_with_source_in_public"], 2)
        self.assertEqual(report["shared_public_destinations"], [{"new_title":"combined","old_titles":["a","b"]}])
        self.assertEqual([(r["old_title"], [c["status"] for c in r["candidate_matches"]])
                          for r in report["old_cards_without_public_source_match"]], [("c",["unchanged"]),("d",[])])
        self.assertEqual(report["new_without_old_source"], ["extra"])
