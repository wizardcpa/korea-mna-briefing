from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries, load_sources
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import (
    _attach_collection_provenance,
    _cluster_section_counts,
    _specialized_watchlist_coverage,
)
from newsclipper.quality_gate import _dual_clock_evidence, run_pre_send_quality_gate
from newsclipper.renderers import (
    MA_DOMESTIC_SECTION,
    filter_telegram_delivery_clusters,
)


KST = timezone(timedelta(hours=9))


def _cluster(
    title: str,
    *,
    url: str,
    geography: str = "domestic",
    published_at: datetime | None = None,
    parties: list[str] | None = None,
    roles: dict[str, list[str]] | None = None,
    deal_status: str = "process",
    origin: str = "naver_news",
) -> IssueCluster:
    metadata: dict[str, object] = {}
    if parties:
        metadata["transaction_parties"] = parties
        metadata["companies"] = parties
    if roles:
        metadata["transaction_party_roles"] = roles
    item = ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source="example.co.kr",
            published_at=published_at or datetime(2026, 8, 31, 7, tzinfo=KST),
            raw_snippet=title,
            origin=origin,
            metadata=metadata,
        ),
        stage="진행 중 딜/매각설",
        sector="기타",
        confidence="보통",
        score=50,
        summary=title,
        event_type="mna",
        deal_status=deal_status,
        control_effect="control_transfer",
        geography=geography,
        story_role="transaction",
    )
    return IssueCluster(key=title, representative=item, items=[item])


class August31BriefingReliabilityTest(unittest.TestCase):
    def test_jtbc_sale_process_is_recognized_as_domestic(self) -> None:
        item = NewsItem(
            title="JTBC 매각 추진…법원 재정 파탄 우려",
            url="https://www.donga.com/news/Society/article/all/20260828/134566751/2",
            source="donga.com",
            published_at=datetime(2026, 8, 29, 1, 45, tzinfo=KST),
            raw_snippet="JTBC 매각 절차를 추진한다.",
            origin="naver_news",
            metadata={"companies": ["JTBC"]},
        )

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.event_type, "mna")
        self.assertEqual(classified.geography, "domestic")

    def test_named_mna_survives_missing_country_with_field_review(self) -> None:
        cluster = _cluster(
            "알파PE, 베타테크 경영권 인수 추진",
            url="https://example.co.kr/2026/08/31/alpha-beta",
            geography="unknown",
            parties=["알파PE", "베타테크"],
            roles={"buyer": ["알파PE"], "target": ["베타테크"]},
        )
        event_id = "event:deal:알파pe|베타테크|acquisition"

        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        self.assertEqual(
            filter_telegram_delivery_clusters(
                [cluster],
                retain_unresolved_for_review=True,
            ),
            [cluster],
        )
        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])
        self.assertEqual(cluster.representative.geography, "unknown")
        self.assertEqual(result.field_reviews[0]["field"], "geography")
        self.assertEqual(result.field_reviews[0]["disposition"], "omit_geography_label")
        self.assertIn(
            "unresolved_transaction_geography",
            result.field_reviews[0]["reason_codes"],
        )

    def test_s_and_i_macquarie_crossborder_roles_are_publishable(self) -> None:
        cluster = _cluster(
            "맥쿼리PE, S&I코퍼레이션 매각 중단",
            url="https://www.thebell.co.kr/free/content/ArticleView.asp?key=202608300000000000000001",
            geography="cross_border",
            parties=["맥쿼리PE", "S&I코퍼레이션"],
            roles={"seller": ["맥쿼리PE"], "target": ["S&I코퍼레이션"]},
            deal_status="failed",
        )
        event_id = "event:ownership-transfer:s&i코퍼레이션"

        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_old_publisher_url_with_fresh_search_clock_is_quarantined(self) -> None:
        cluster = _cluster(
            "가비아 매각 이후 첫 성적표",
            url=(
                "https://www.thebell.co.kr/free/content/ArticleView.asp?"
                "key=202608210000000000000001"
            ),
            published_at=datetime(2026, 8, 30, 7, tzinfo=KST),
            parties=["가비아", "새주인PE"],
            roles={"buyer": ["새주인PE"], "target": ["가비아"]},
        )
        event_id = "event:deal:가비아|새주인pe|acquisition"

        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [])
        self.assertIn(
            "stale_republication_clock",
            result.review_entries[0].reason_codes,
        )

    def test_clock_thresholds_are_source_specific_and_boundary_safe(self) -> None:
        event_ids: dict[int, str] = {}
        clusters: list[IssueCluster] = []
        cases = (
            ("gap3", "20260827", datetime(2026, 8, 30, 7, tzinfo=KST)),
            ("gap4", "20260826", datetime(2026, 8, 30, 7, tzinfo=KST)),
            ("gap14", "20260816", datetime(2026, 8, 30, 7, tzinfo=KST)),
            ("gap15", "20260815", datetime(2026, 8, 30, 7, tzinfo=KST)),
        )
        for name, key_date, published_at in cases:
            cluster = _cluster(
                f"알파PE, {name}테크 경영권 인수 추진",
                url=(
                    "https://www.thebell.co.kr/free/content/ArticleView.asp?"
                    f"key={key_date}0000000000000001"
                ),
                published_at=published_at,
                parties=["알파PE", f"{name}테크"],
                roles={"buyer": ["알파PE"], "target": [f"{name}테크"]},
            )
            clusters.append(cluster)
            event_ids[id(cluster)] = f"event:deal:{name}"

        with patch(
            "newsclipper.quality_gate.history_event_id",
            side_effect=lambda cluster: event_ids[id(cluster)],
        ):
            result = run_pre_send_quality_gate(
                clusters,
                selected_event_ids=list(event_ids.values()),
            )

        self.assertEqual(result.public_event_ids, ["event:deal:gap3"])
        reasons = {
            entry.event_id: entry.reason_codes
            for entry in result.review_entries
        }
        self.assertEqual(reasons["event:deal:gap4"], ["stale_republication_clock"])
        self.assertEqual(reasons["event:deal:gap14"], ["stale_republication_clock"])
        self.assertEqual(reasons["event:deal:gap15"], ["stale_dual_clock_conflict"])

    def test_old_supporting_article_does_not_quarantine_fresh_representative(self) -> None:
        fresh = _cluster(
            "알파PE, 베타테크 경영권 인수 본계약 체결",
            url=(
                "https://www.thebell.co.kr/free/content/ArticleView.asp?"
                "key=202608300000000000000001"
            ),
            published_at=datetime(2026, 8, 30, 8, tzinfo=KST),
            parties=["알파PE", "베타테크"],
            roles={"buyer": ["알파PE"], "target": ["베타테크"]},
        ).representative
        stale_support = _cluster(
            "알파PE, 베타테크 인수 검토",
            url=(
                "https://www.thebell.co.kr/free/content/ArticleView.asp?"
                "key=202608100000000000000001"
            ),
            published_at=datetime(2026, 8, 30, 7, tzinfo=KST),
            parties=["알파PE", "베타테크"],
            roles={"buyer": ["알파PE"], "target": ["베타테크"]},
        ).representative
        cluster = IssueCluster(
            key="mixed-clock",
            representative=fresh,
            items=[fresh, stale_support],
        )
        event_id = "event:deal:알파pe|베타테크|acquisition"

        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_authoritative_direct_listing_clock_overrides_thebell_key_age(self) -> None:
        cluster = _cluster(
            "알파PE, 베타테크 경영권 인수 본계약 체결",
            url=(
                "https://www.thebell.co.kr/front/newsview.asp?"
                "code=0103&key=202608250000000000000001"
            ),
            published_at=datetime(2026, 8, 30, 7, tzinfo=KST),
            parties=["알파PE", "베타테크"],
            roles={"buyer": ["알파PE"], "target": ["베타테크"]},
            origin="direct_source",
        )
        event_id = "event:deal:알파pe|베타테크|acquisition"

        with patch("newsclipper.quality_gate.history_event_id", return_value=event_id):
            result = run_pre_send_quality_gate(
                [cluster],
                selected_event_ids=[event_id],
            )

        self.assertEqual(result.public_event_ids, [event_id])
        self.assertEqual(result.review_entries, [])

    def test_dual_clock_compares_publisher_and_search_dates_in_kst(self) -> None:
        evidence = _dual_clock_evidence(
            "https://example.co.kr/news/2026/08/30/story",
            datetime(2026, 8, 30, 0, 30, tzinfo=KST),
        )

        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["published_date"], "2026-08-30")
        self.assertEqual(evidence["url_date"], "2026-08-30")
        self.assertEqual(evidence["gap_days"], 0)

        naive_utc = _dual_clock_evidence(
            "https://example.co.kr/news/2026/08/31/story",
            datetime(2026, 8, 30, 15, 30),
        )
        self.assertEqual(naive_utc["published_date"], "2026-08-31")
        self.assertEqual(naive_utc["gap_days"], 0)

    def test_naver_provenance_keeps_search_and_publisher_clocks_separate(self) -> None:
        item = NewsItem(
            title="알파PE, 베타테크 인수",
            url="https://example.co.kr/news/2026/08/21/alpha-beta",
            source="example.co.kr",
            published_at=datetime(2026, 8, 30, 7, tzinfo=KST),
            origin="naver_news",
            metadata={"query": "기업 인수", "collection_pass": "catchup"},
        )

        _attach_collection_provenance([item])

        self.assertEqual(item.metadata["publisher_url_date"], "2026-08-21")
        self.assertEqual(
            item.metadata["search_published_at"],
            "2026-08-30T07:00:00+09:00",
        )

    def test_specialist_and_milestone_queries_are_in_catchup_pass(self) -> None:
        queries = set(load_queries()["naver_catchup_queries"])

        self.assertTrue(
            {
                "재매각",
                "매각 중단",
                "합병 검토",
                "site:dealsite.co.kr 인수 매각",
                "site:thecfo.kr 인수 매각",
                "site:investchosun.com 매각",
            }.issubset(queries)
        )

    def test_specialist_watchlist_reports_unique_hits_and_zero_domains(self) -> None:
        items = [
            NewsItem(
                title="한빛산업 매각",
                url="https://dealsite.co.kr/articles/100?ref=naver",
                source="dealsite.co.kr",
                origin="naver_news",
            ),
            NewsItem(
                title="한빛산업 매각 후속",
                url="https://dealsite.co.kr/articles/100",
                source="dealsite.co.kr",
                origin="naver_news",
            ),
        ]
        domains = load_sources()["specialized_watchlist_domains"]

        coverage = _specialized_watchlist_coverage(items, domains)

        self.assertEqual(coverage["domain_counts"]["dealsite.co.kr"], 1)
        self.assertIn("thebell.co.kr", coverage["domains_without_results"])
        self.assertEqual(coverage["unique_item_count"], 1)

    def test_section_diagnostics_count_candidate_cards(self) -> None:
        cluster = _cluster(
            "알파PE, 베타테크 경영권 인수 추진",
            url="https://example.co.kr/2026/08/31/alpha-beta",
            parties=["알파PE", "베타테크"],
        )

        self.assertEqual(
            _cluster_section_counts([cluster]),
            {MA_DOMESTIC_SECTION: 1},
        )


if __name__ == "__main__":
    unittest.main()
