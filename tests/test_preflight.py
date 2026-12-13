from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _select_top_items, run_pipeline
from newsclipper.preflight import (
    _fallback_duplicate_candidates,
    canonical_article_url,
    coalesce_history_event_clusters,
    run_daily_preflight,
)
from newsclipper.renderers import _cluster_telegram_items


def _classified(
    title: str,
    url: str,
    *,
    stage: str = "진행 중 딜/매각설",
    source: str = "매체",
    companies: list[str] | None = None,
    score: int = 80,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url,
            source=source,
            raw_snippet=title,
            origin="naver_news",
            metadata={"companies": companies or []},
        ),
        stage=stage,
        sector="기타",
        confidence="high",
        score=score,
        summary=title,
    )


def _ipo(
    title: str,
    url: str,
    *,
    companies: list[str],
) -> ClassifiedItem:
    item = _classified(
        title,
        url,
        stage="VC/스타트업 투자",
        companies=companies,
    )
    item.event_type = "ipo"
    item.deal_status = "announced"
    item.geography = "domestic"
    item.story_role = "transaction"
    return item


class DailyPreflightTest(unittest.TestCase):
    def test_each_pass_rebuilds_identity_once_for_each_candidate(self) -> None:
        # A later merging pass can have different IDs and evidence, even if
        # the representative article is the same Python object.
        from newsclipper import preflight

        rows = [
            _classified("가람, 나래 경영권 매각 추진", "https://example.com/1"),
            _classified("누리, 다온 인수 추진", "https://example.com/2"),
            _classified("라온, 마루 매각 추진", "https://example.com/3"),
            _classified("세움, 바른 인수 추진", "https://example.com/4"),
        ]
        clusters = [IssueCluster("event:ownership-transfer:" + str(i), row, [row]) for i, row in enumerate(rows)]
        for cluster in clusters:
            cluster.representative.item.metadata["_coalesced_event_id"] = cluster.key
        with patch.object(preflight, "history_event_id", wraps=preflight.history_event_id) as ids:
            before = _fallback_duplicate_candidates(clusters)
            self.assertEqual(ids.call_count, len(clusters))
            clusters[0].key = "event:leg:acquisition|new"
            clusters[0].representative.item.metadata["_coalesced_event_id"] = clusters[0].key
            after = _fallback_duplicate_candidates(clusters)
            self.assertEqual(ids.call_count, 2 * len(clusters))
        self.assertEqual(before, [])
        self.assertEqual(after, before)

    def test_canonical_url_ignores_tracking_but_preserves_article_identity(self) -> None:
        tracked = (
            "https://www.yna.co.kr/view/AKR20260724021200003/"
            "?input=1195m&utm_source=naver"
        )
        clean = "http://yna.co.kr/view/AKR20260724021200003"
        different = "https://yna.co.kr/view/AKR20260724021200004"

        self.assertEqual(canonical_article_url(tracked), canonical_article_url(clean))
        self.assertNotEqual(canonical_article_url(clean), canonical_article_url(different))

    def test_exact_canonical_article_is_retained_once(self) -> None:
        lower_quality = _classified(
            "SK, SK시그넷 공개매수 추진",
            "https://www.yna.co.kr/view/AKR20260724021200003?input=1195m",
            source="연합뉴스",
            score=70,
        )
        higher_quality = _classified(
            "SK㈜, SK시그넷 주식 공개매수",
            "http://yna.co.kr/view/AKR20260724021200003",
            stage="확정 딜/공시",
            source="연합뉴스",
            score=95,
        )

        result = run_daily_preflight([lower_quality, higher_quality])

        self.assertEqual(len(result.items), 1)
        self.assertIs(result.items[0], higher_quality)
        self.assertEqual(
            result.diagnostics["canonical_url_duplicates_collapsed"],
            1,
        )
        self.assertEqual(
            result.diagnostics["canonical_url_duplicate_groups"][0]["sources"],
            ["연합뉴스"],
        )

    def test_pipeline_reaches_preflight_with_all_url_variants(self) -> None:
        lower_quality = NewsItem(
            title="SK, SK시그넷 공개매수 추진 가능성",
            url="https://www.yna.co.kr/view/AKR20260724021200003?input=1195m",
            source="연합뉴스",
            raw_snippet="공개매수를 추진할 수 있다는 관측이다.",
            origin="naver_news",
        )
        higher_quality = NewsItem(
            title="SK㈜, SK시그넷 주식 공개매수 결정",
            url="http://yna.co.kr/view/AKR20260724021200003",
            source="연합뉴스",
            raw_snippet="SK가 SK시그넷 공개매수를 결정했다.",
            origin="naver_news",
        )

        with tempfile.TemporaryDirectory() as directory, patch(
            "newsclipper.pipeline.sample_items",
            return_value=[lower_quality, higher_quality],
        ):
            briefing, _outputs = run_pipeline("sample", Path(directory))

        self.assertEqual(len(briefing.items), 1)
        self.assertEqual(
            briefing.items[0].item.title,
            higher_quality.title,
        )
        self.assertEqual(
            briefing.source_statuses["preflight"][
                "canonical_url_duplicates_collapsed"
            ],
            1,
        )

    def test_july24_failed_stage_contradiction_is_reported(self) -> None:
        item = _classified(
            "라포랩스, '산지 직송 식품 플랫폼' 팔도감 매각 '저울질'",
            "https://www.bloter.net/news/articleView.html?idxno=668711",
            stage="딜 무산/후속",
            companies=["라포랩스", "팔도감"],
        )

        result = run_daily_preflight([item])

        conflicts = result.diagnostics["title_stage_conflicts"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["stage"], "딜 무산/후속")
        self.assertIn("active-review", conflicts[0]["reason"])
        self.assertEqual(result.diagnostics["status"], "warnings")

    def test_entityless_similar_subjects_remain_separate(self) -> None:
        first = _classified(
            "딥서치 넥스트증권 공동금융 협력 인수 추진",
            "https://www.newspim.com/news/view/20260723000820",
        )
        second = _classified(
            "딥서치 넥스트증권 공동금융 협력 매각 검토",
            "https://www.sentv.co.kr/article/view/sentv202607220152",
            stage="지배구조/승계",
        )

        result = run_daily_preflight([first, second])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(len(result.clusters), 2)
        self.assertEqual(
            result.diagnostics["article_fallback_duplicate_candidates"],
            [],
        )
        self.assertEqual(
            result.diagnostics["fallback_duplicate_items_withheld"],
            0,
        )
        self.assertEqual(
            result.diagnostics["fallback_duplicate_cards_coalesced"],
            0,
        )
        self.assertEqual(
            result.diagnostics["taxonomy_conflict_cards_withheld"],
            0,
        )
        self.assertEqual(
            result.diagnostics["taxonomy_conflict_articles_withheld"],
            0,
        )
        self.assertEqual(result.diagnostics["status"], "ok")

    def test_same_buyer_different_targets_are_not_withheld(self) -> None:
        alpha = _classified(
            "삼성, 알파 인수 추진",
            "https://news.example.com/alpha",
            companies=["삼성", "알파"],
        )
        beta = _classified(
            "삼성, 베타 인수 추진",
            "https://news.example.com/beta",
            companies=["삼성", "베타"],
        )

        result = run_daily_preflight([alpha, beta])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(
            result.diagnostics["fallback_duplicate_items_withheld"],
            0,
        )

    def test_disconnected_snippet_deal_does_not_merge_similar_headlines(
        self,
    ) -> None:
        """Exercise extractor -> classifier -> preflight with real identities."""

        raw_items = [
            NewsItem(
                title=(
                    "알파테크, 베타솔루션 경영권 인수 본계약 체결로 "
                    "차세대 모바일 결제 플랫폼 경쟁력 강화"
                ),
                url="https://news.example.com/alpha-beta",
                source="매체A",
                raw_snippet=(
                    "공통파트너스는 감마산업 인수를 추진하고 있다."
                ),
                origin="naver_news",
            ),
            NewsItem(
                title=(
                    "델타테크, 엡실론솔루션 경영권 인수 본계약 체결로 "
                    "차세대 모바일 결제 플랫폼 경쟁력 강화"
                ),
                url="https://news.example.com/delta-epsilon",
                source="매체B",
                raw_snippet=(
                    "공통파트너스는 감마산업 인수를 추진하고 있다."
                ),
                origin="naver_news",
            ),
        ]
        classified = [
            classify_item(item, load_queries())
            for item in raw_items
        ]

        self.assertTrue(
            all(is_relevant(item.item, item) for item in classified)
        )
        self.assertEqual(
            raw_items[0].metadata["companies"],
            ["알파테크", "베타솔루션"],
        )
        self.assertEqual(
            raw_items[1].metadata["companies"],
            ["델타테크", "엡실론솔루션"],
        )
        # Keep rejected candidates for diagnostics without allowing them to
        # become semantic parties.
        for raw_item in raw_items:
            self.assertIn(
                "공통파트너스",
                raw_item.metadata["company_candidates_by_source"]["snippet"],
            )
            self.assertIn(
                "감마산업",
                raw_item.metadata["company_candidates_by_source"]["snippet"],
            )

        result = run_daily_preflight(classified)

        self.assertEqual(len(result.clusters), 2)
        self.assertEqual(
            result.diagnostics["article_fallback_duplicate_candidates"],
            [],
        )

    def test_conflicting_semantic_ids_for_same_parties_fail_closed(self) -> None:
        acquisition = _classified(
            "Stripe, AI 라우터 OpenRouter 인수",
            "https://news.example.com/stripe-openrouter",
            companies=["Stripe", "OpenRouter"],
            score=95,
        )
        misclassified = _classified(
            "OpenRouter 품은 Stripe, AI 결제 확장",
            "https://news.example.com/openrouter-stripe",
            companies=["OpenRouter", "Stripe"],
            score=80,
        )
        clusters = [
            IssueCluster(
                key="deal",
                representative=acquisition,
                items=[acquisition],
            ),
            IssueCluster(
                key="funding",
                representative=misclassified,
                items=[misclassified],
            ),
        ]

        def event_id(cluster: IssueCluster) -> str:
            if cluster.representative is acquisition:
                return "event:deal:stripe|openrouter|acquisition"
            return "event:funding:stripe"

        with patch(
            "newsclipper.preflight.cluster_items",
            return_value=clusters,
        ), patch(
            "newsclipper.preflight.history_event_id",
            side_effect=event_id,
        ), patch(
            "newsclipper.preflight.issue_debug",
            return_value={
                "canonical_entities": ["stripe", "openrouter"],
                "action": "acquisition",
            },
        ):
            result = run_daily_preflight([acquisition, misclassified])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)
        self.assertTrue(result.diagnostics["delivery_event_ids_unique"])
        self.assertEqual(
            result.diagnostics["fallback_duplicate_items_withheld"],
            0,
        )
        self.assertEqual(
            result.diagnostics["fallback_duplicate_cards_coalesced"],
            1,
        )

    def test_same_merger_headline_wins_over_misclassified_investment_action(self) -> None:
        merger = _classified(
            "동아쏘시오홀딩스, 동아제약 흡수합병 결정",
            "https://news.example.com/donga-merger",
            companies=["동아쏘시오홀딩스", "동아제약"],
            score=95,
        )
        investment = _classified(
            "동아쏘시오홀딩스, 동아제약 흡수합병…신사업 투자 확대",
            "https://news.example.com/donga-investment",
            companies=["동아쏘시오홀딩스", "동아제약"],
            score=80,
        )
        clusters = [
            IssueCluster(key="merger", representative=merger, items=[merger]),
            IssueCluster(
                key="investment",
                representative=investment,
                items=[investment],
            ),
        ]

        with patch(
            "newsclipper.preflight.cluster_items",
            return_value=clusters,
        ), patch(
            "newsclipper.preflight.history_event_id",
            side_effect=lambda cluster: (
                "event:deal:동아쏘시오홀딩스|동아제약|merger"
                if cluster.representative is merger
                else "event:deal:동아쏘시오홀딩스|동아제약|strategic-stake"
            ),
        ), patch(
            "newsclipper.preflight.issue_debug",
            side_effect=lambda item: {
                "canonical_entities": ["동아쏘시오홀딩스", "동아제약"],
                "action": "merger" if item is merger else "strategic-stake",
            },
        ):
            result = run_daily_preflight([merger, investment])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)

    def test_related_dart_correction_cards_fail_closed_to_one(self) -> None:
        humax = _classified(
            "휴맥스 - [기재정정]증권신고서(합병)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        holdings = _classified(
            "휴맥스홀딩스 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=2",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        humax.item.origin = "dart"
        holdings.item.origin = "dart"

        result = run_daily_preflight([humax, holdings])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)
        self.assertEqual(
            result.diagnostics["fallback_duplicate_items_withheld"],
            0,
        )

    def test_name_prefix_alone_does_not_withhold_separate_dart_filings(self) -> None:
        parent = _classified(
            "카카오 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=5",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        subsidiary = _classified(
            "카카오뱅크 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=6",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        parent.item.origin = "dart"
        subsidiary.item.origin = "dart"

        result = run_daily_preflight([parent, subsidiary])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(
            result.diagnostics["fallback_duplicate_items_withheld"],
            0,
        )

    def test_corrected_merger_reports_from_issuer_and_holdings_fail_closed(self) -> None:
        issuer = _classified(
            "휴맥스 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=9",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        holdings = _classified(
            "휴맥스홀딩스 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=10",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        issuer.item.origin = "dart"
        holdings.item.origin = "dart"

        result = run_daily_preflight([issuer, holdings])

        self.assertEqual(len(result.items), 2)
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)

    def test_matching_structured_parties_can_coalesce_related_dart_filings(self) -> None:
        first = _classified(
            "알파 - [기재정정]증권신고서(합병)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=7",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        second = _classified(
            "베타 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=8",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        first.item.origin = "dart"
        second.item.origin = "dart"
        first.item.metadata["transaction_parties"] = ["알파", "베타"]
        second.item.metadata["transaction_parties"] = ["베타", "알파"]

        result = run_daily_preflight([first, second])

        self.assertEqual(len(_cluster_telegram_items(result.items)), 1)

    def test_unrelated_dart_issuers_with_same_report_name_remain_separate(self) -> None:
        alpha = _classified(
            "알파 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=3",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        beta = _classified(
            "베타 - [기재정정]주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=4",
            stage="확정 딜/공시",
            source="OpenDART",
        )
        alpha.item.origin = "dart"
        beta.item.origin = "dart"

        result = run_daily_preflight([alpha, beta])

        self.assertEqual(len(result.items), 2)

    def test_dart_receipt_query_is_not_removed_as_tracking(self) -> None:
        first = canonical_article_url(
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260724000001"
        )
        second = canonical_article_url(
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260724000003"
        )

        self.assertNotEqual(first, second)

    def test_similar_ipo_milestones_for_different_issuers_stay_separate(self) -> None:
        items = [
            _ipo(
                "멜콘, 코스닥 상장예비심사 승인",
                "https://news.example.com/melcon-ipo",
                companies=["멜콘"],
            ),
            _ipo(
                "래블업, 코스닥 상장예비심사 승인",
                "https://news.example.com/lablup-ipo",
                companies=["래블업"],
            ),
            _ipo(
                "엠비디, 코스닥 상장예비심사 승인",
                "https://news.example.com/mbd-ipo",
                companies=["엠비디"],
            ),
        ]

        result = run_daily_preflight(items)

        self.assertEqual(len(result.clusters), 3)
        self.assertEqual(
            {cluster.representative.item.title for cluster in result.clusters},
            {item.item.title for item in items},
        )
        self.assertFalse(
            any(
                candidate["reason"].startswith("high-title-similarity:")
                for candidate in result.diagnostics[
                    "article_fallback_duplicate_candidates"
                ]
            )
        )

    def test_shared_ipo_underwriter_does_not_count_as_shared_issuer(self) -> None:
        melcon = _ipo(
            "멜콘, 코스닥 상장예비심사 승인…주관사 미래에셋증권",
            "https://news.example.com/melcon-underwriter",
            companies=["멜콘", "미래에셋증권"],
        )
        lablup = _ipo(
            "래블업, 코스닥 상장예비심사 승인…주관사 미래에셋증권",
            "https://news.example.com/lablup-underwriter",
            companies=["래블업", "미래에셋증권"],
        )

        result = run_daily_preflight([melcon, lablup])

        self.assertEqual(len(result.clusters), 2)
        self.assertEqual(
            {cluster.representative.item.title for cluster in result.clusters},
            {melcon.item.title, lablup.item.title},
        )

    def test_same_ipo_issuer_variants_still_coalesce(self) -> None:
        direct = _ipo(
            "래블업, 코스닥 상장예비심사 승인",
            "https://news.example.com/lablup-direct",
            companies=["래블업"],
        )
        variant = _ipo(
            "래블업, 올해 최단기간 코스닥 상장예비심사 승인",
            "https://news.example.com/lablup-fastest",
            companies=["래블업"],
        )

        result = run_daily_preflight([direct, variant])

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(
            {item.item.url for item in result.clusters[0].items},
            {direct.item.url, variant.item.url},
        )

    def test_multi_issuer_ipo_roundup_still_supports_standalone_issuer(self) -> None:
        roundup = _ipo(
            "멜콘·래블업·엠비디, 코스닥 상장예비심사 승인",
            "https://news.example.com/ipo-roundup",
            companies=["멜콘", "래블업", "엠비디"],
        )
        standalone = _ipo(
            "래블업, 코스닥 상장예비심사 승인",
            "https://news.example.com/lablup-standalone",
            companies=["래블업"],
        )

        result = run_daily_preflight([roundup, standalone])

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(
            {item.item.url for item in result.clusters[0].items},
            {roundup.item.url, standalone.item.url},
        )

    def test_identical_history_event_clusters_become_one_card_with_all_links(self) -> None:
        primary = _classified(
            "동아쏘시오홀딩스, 동아제약 흡수합병 결정",
            "https://news.example.com/donga",
            stage="확정 딜/공시",
            source="뉴스",
            score=95,
        )
        filing = _classified(
            "동아쏘시오홀딩스 - 주요사항보고서(회사합병결정)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260723000549",
            stage="확정 딜/공시",
            source="OpenDART",
            score=90,
        )
        filing.item.origin = "dart"
        clusters = [
            IssueCluster(key="news", representative=primary, items=[primary]),
            IssueCluster(key="dart", representative=filing, items=[filing]),
        ]

        with patch(
            "newsclipper.preflight.history_event_id",
            return_value="event:deal:동아쏘시오홀딩스|동아제약|merger",
        ), patch("newsclipper.preflight.cluster_items", return_value=clusters):
            result = coalesce_history_event_clusters(clusters)
            renderer_result = _cluster_telegram_items([primary, filing])

        self.assertEqual(len(result), 1)
        self.assertIs(result[0].representative, primary)
        self.assertEqual(result[0].items, [primary, filing])
        self.assertEqual(len(renderer_result), 1)
        self.assertEqual(renderer_result[0].items, [primary, filing])

    def test_duplicate_event_does_not_consume_two_core_slots(self) -> None:
        first = _classified(
            "첫 거래 본문",
            "https://news.example.com/deal-a",
            stage="확정 딜/공시",
            score=100,
        )
        same_event = _classified(
            "첫 거래 공시",
            "https://dart.example.com/deal-a",
            stage="확정 딜/공시",
            score=99,
        )
        second_event = _classified(
            "두 번째 거래",
            "https://news.example.com/deal-b",
            stage="확정 딜/공시",
            score=90,
        )
        for item in (first, same_event, second_event):
            item.event_type = "mna"
            item.geography = "domestic"
            item.story_role = "transaction"
        clusters = [
            IssueCluster(key="a-news", representative=first, items=[first]),
            IssueCluster(key="a-dart", representative=same_event, items=[same_event]),
            IssueCluster(key="b", representative=second_event, items=[second_event]),
        ]

        def event_id(cluster: IssueCluster) -> str:
            if cluster.representative in (first, same_event):
                return "event:deal:first|target|acquisition"
            return "event:deal:second|target|acquisition"

        with patch("newsclipper.preflight.cluster_items", return_value=clusters), patch(
            "newsclipper.preflight.history_event_id",
            side_effect=event_id,
        ):
            selected = _select_top_items([first, same_event, second_event], 2)

        self.assertEqual(len(selected), 2)
        self.assertIn(first, selected)
        self.assertIn(second_event, selected)


if __name__ == "__main__":
    unittest.main()
