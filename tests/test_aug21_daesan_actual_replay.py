from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_key
from newsclipper.models import ClassifiedItem, NewsItem


FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "aug21_daesan1_actual.json"
)
FULL_FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "aug21_relevant_110_actual.json"
)
KST = timezone(timedelta(hours=9))
EXPECTED_KEY = "regulatory-asset:롯데hd현대|대산1호:combination"
EXPECTED_EVENT_ID = "event:" + EXPECTED_KEY


def _saved_classified(
    row: dict,
    *,
    defaults: dict,
    summary_prefix: str,
) -> ClassifiedItem:
    classification = dict(defaults)
    classification.update(
        {
            key: value
            for key, value in row.items()
            if key
            in {
                "stage",
                "sector",
                "confidence",
                "score",
                "tags",
                "needs_review",
                "event_type",
                "deal_status",
                "control_effect",
                "investor_type",
                "geography",
                "story_role",
            }
        }
    )
    item = NewsItem(
        title=row["title"],
        url=row["url"],
        source=row["source"],
        published_at=datetime.fromisoformat(row["published_at"]),
        raw_snippet="",
        origin=row["origin"],
        metadata={"companies": list(row["companies"])},
    )
    return ClassifiedItem(
        item=item,
        summary=row.get("summary") or summary_prefix + row["title"],
        **classification,
    )


def _regulatory_item(
    title: str,
    *,
    url: str,
    published_at: datetime,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source="test",
            published_at=published_at,
            raw_snippet="",
            origin="naver_news",
            metadata={"companies": []},
        ),
        stage="공정위/규제",
        sector="제조/산업재",
        confidence="보통",
        score=60,
        summary=title,
        tags=["공정위", "기업결합", "조건부 승인"],
        needs_review=True,
        event_type="mna",
        deal_status="regulatory_review",
        control_effect="unknown",
        investor_type="unknown",
        geography="domestic",
        story_role="regulatory",
    )


class Aug21DaesanActualReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.rows = list(payload["articles"])
        cls.items = [
            _saved_classified(
                row,
                defaults=payload["classification_defaults"],
                summary_prefix=payload["summary_prefix"],
            )
            for row in cls.rows
        ]
        full_payload = json.loads(
            FULL_FIXTURE_PATH.read_text(encoding="utf-8")
        )
        cls.full_rows = list(full_payload["articles"])
        cls.full_items = [
            _saved_classified(
                row,
                defaults={},
                summary_prefix="",
            )
            for row in cls.full_rows
        ]

    def test_actual_eighteen_rows_form_one_owner_scoped_event(self) -> None:
        self.assertEqual(len(self.rows), 18)
        self.assertIn(["롯데케미칼은", "LDPE"], [row["companies"] for row in self.rows])
        self.assertTrue(any(row["companies"] == [] for row in self.rows))

        clusters = cluster_items(self.items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 18)
        self.assertEqual(clusters[0].key, EXPECTED_KEY)
        self.assertEqual(history_event_id(clusters[0]), EXPECTED_EVENT_ID)
        self.assertGreater(
            sum(issue_key(item) != EXPECTED_KEY for item in self.items),
            0,
        )

    def test_full_archived_relevant_context_keeps_all_eighteen_members(self) -> None:
        self.assertEqual(len(self.full_rows), 110)

        clusters = cluster_items(self.full_items)
        alias_url = (
            "https://www.daejonilbo.com/news/articleView.html?idxno=2295686"
        )
        daesan_cluster = next(
            cluster
            for cluster in clusters
            if any(item.item.url == alias_url for item in cluster.items)
        )

        self.assertEqual(len(daesan_cluster.items), 18)
        self.assertEqual(daesan_cluster.key, EXPECTED_KEY)
        self.assertEqual(history_event_id(daesan_cluster), EXPECTED_EVENT_ID)
        self.assertEqual(
            {item.item.url for item in daesan_cluster.items},
            {row["url"] for row in self.rows},
        )

    def test_other_owner_pair_does_not_capture_ambiguous_generic_coverage(self) -> None:
        published = datetime(2026, 8, 20, 17, tzinfo=KST)
        lotte = _regulatory_item(
            "공정위, 롯데케미칼·HD현대오일뱅크 '대산 1호' 기업결합 조건부 승인",
            url="https://example.test/lotte-hd-daesan",
            published_at=published,
        )
        other = _regulatory_item(
            "공정위, 한빛산업·미래로지스 '대산 1호' 기업결합 조건부 승인",
            url="https://example.test/hanbit-mirae-daesan",
            published_at=published + timedelta(minutes=1),
        )
        generic = _regulatory_item(
            "공정위, 석화재편 '대산 1호 프로젝트' 조건부 승인",
            url="https://example.test/generic-daesan",
            published_at=published + timedelta(minutes=2),
        )

        clusters = cluster_items([lotte, other, generic])

        self.assertEqual(len(clusters), 3)
        lotte_cluster = next(
            cluster for cluster in clusters if lotte in cluster.items
        )
        other_cluster = next(
            cluster for cluster in clusters if other in cluster.items
        )
        generic_cluster = next(
            cluster for cluster in clusters if generic in cluster.items
        )
        self.assertEqual(history_event_id(lotte_cluster), EXPECTED_EVENT_ID)
        self.assertNotEqual(
            history_event_id(other_cluster),
            EXPECTED_EVENT_ID,
        )
        self.assertNotEqual(
            history_event_id(generic_cluster),
            EXPECTED_EVENT_ID,
        )

    def test_generic_coverage_outside_twenty_four_hours_stays_separate(self) -> None:
        published = datetime(2026, 8, 20, 8, tzinfo=KST)
        owner = _regulatory_item(
            "공정위, 롯데·HD현대 '대산 1호' 기업결합 조건부 승인",
            url="https://example.test/owner-window",
            published_at=published,
        )
        stale_generic = _regulatory_item(
            "공정위, 석유화학 '대산 1호' 결합 조건부 승인",
            url="https://example.test/generic-window",
            published_at=published + timedelta(hours=24, seconds=1),
        )

        clusters = cluster_items([owner, stale_generic])

        self.assertEqual(len(clusters), 2)
        owner_cluster = next(
            cluster for cluster in clusters if owner in cluster.items
        )
        self.assertEqual(history_event_id(owner_cluster), EXPECTED_EVENT_ID)

    def test_reform_number_one_alias_rejects_other_region_and_owner(self) -> None:
        published = datetime(2026, 8, 20, 16, tzinfo=KST)
        owner = _regulatory_item(
            "공정위, 롯데·HD현대 '대산 1호' 기업결합 조건부 승인",
            url="https://example.test/lotte-daesan-alias",
            published_at=published,
        )
        other_region = _regulatory_item(
            "\"석유화학 재편 1호\" 울산 기업결합 조건부 승인",
            url="https://example.test/ulsan-reform-one",
            published_at=published + timedelta(minutes=1),
        )
        other_owner = _regulatory_item(
            "공정위, 한빛산업·미래로지스 \"석유화학 재편 1호\" "
            "대산 기업결합 조건부 승인",
            url="https://example.test/other-owner-reform-one",
            published_at=published + timedelta(minutes=2),
        )

        region_clusters = cluster_items([owner, other_region])
        owner_clusters = cluster_items([owner, other_owner])

        self.assertEqual(len(region_clusters), 2)
        self.assertEqual(len(owner_clusters), 2)
        self.assertEqual(
            history_event_id(
                next(cluster for cluster in region_clusters if owner in cluster.items)
            ),
            EXPECTED_EVENT_ID,
        )
        self.assertNotEqual(issue_key(other_region), EXPECTED_KEY)
        self.assertNotEqual(
            history_event_id(
                next(
                    cluster
                    for cluster in owner_clusters
                    if other_owner in cluster.items
                )
            ),
            EXPECTED_EVENT_ID,
        )


if __name__ == "__main__":
    unittest.main()
