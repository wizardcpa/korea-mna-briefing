"""Archived party restoration preserves current, cutoff-valid subject proof."""
from copy import deepcopy
from datetime import datetime, timedelta
import unittest

from newsclipper.dedupe import canonical_article_url_key
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_subjects
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import filter_telegram_delivery_clusters
from scripts.replay_saved_collection import _title_text, restore_archived_geographies


NOW = datetime.fromisoformat("2026-10-28T08:10:00+09:00")


class GeographyReplaySubjectsTest(unittest.TestCase):
    def fixture(self):
        item = NewsItem("인스타카트, 사업 재편…도어대시 매각설",
            "https://news.example.com/role-context", "fixture", NOW, "", "naver_news",
            {"companies": ["인스타카트", "도어대시"],
             "transaction_party_roles": {"seller": ["인스타카트"]}})
        row = ClassifiedItem(item, "진행 중 딜/매각설", "기타", "보통", 50, "",
            event_type="mna", deal_status="process", geography="unknown", story_role="transaction")
        enrich_unknown_geographies([row], as_of=NOW, allow_network=False)
        self.assertEqual(len(validated_geography_subjects(item)), 2)
        saved = deepcopy(item.metadata["geography_evidence"])
        saved.pop("subjects")
        # Archived body evidence predates the official registry check. This
        # keeps restoration active in the earlier-cutoff negative test.
        saved["parties"][0].update(canonical_name="인스타카트", relationship="exact_legal_entity",
            source_url=item.url, checked_at="2026-10-27", verification_method="article_body",
            evidence_text="미국에 본사를 둔 인스타카트는 온라인 장보기 기업이다.")
        key = (canonical_article_url_key(item.url), _title_text(item.title))
        return row, {key: saved}

    def restore(self, row, saved, as_of=NOW):
        stats = restore_archived_geographies([row], saved, as_of=as_of,
            evidence_path="collection_audit.json", evidence_sha256="fixture-digest")
        self.assertEqual(stats["archived_applied_items"], 1)

    def test_party_restore_keeps_verified_subjects_and_overseas_eligibility(self):
        row, saved = self.fixture()
        group = IssueCluster("fixture-country", row, [row])
        self.assertFalse(filter_telegram_delivery_clusters([group]))
        subjects = deepcopy(validated_geography_subjects(row.item))
        self.restore(row, saved)
        self.assertEqual(validated_geography_subjects(row.item), subjects)
        self.assertFalse(filter_telegram_delivery_clusters([group]))

    def test_tampered_current_subject_is_not_preserved(self):
        row, saved = self.fixture()
        row.item.metadata["geography_evidence"]["subjects"][0]["country"] = "KR"
        self.restore(row, saved)
        self.assertEqual(len(row.item.metadata["geography_evidence"]["subjects"]), 1)
        self.assertEqual(len(validated_geography_subjects(row.item)), 1)

    def test_current_subject_proof_checked_after_replay_cutoff_is_not_copied(self):
        row, saved = self.fixture()
        self.restore(row, saved, as_of=NOW - timedelta(days=1))
        self.assertEqual(validated_geography_subjects(row.item), [])
        self.assertNotIn("subjects", row.item.metadata["geography_evidence"])


if __name__ == "__main__":
    unittest.main()
