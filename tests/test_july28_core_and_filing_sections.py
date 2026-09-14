from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import (
    _merge_same_company_merger_dart_clusters,
    _select_top_items,
    run_pipeline,
)
from newsclipper.renderers import (
    display_section,
    render_html,
    render_json,
    render_markdown,
    render_telegram,
)
from newsclipper.taxonomy import (
    EVENT_IPO,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    GEO_OUTBOUND,
    ROLE_FILING,
    ROLE_REACTION,
    ROLE_TRANSACTION,
)


def _classified(
    title: str,
    *,
    index: int,
    event_type: str = EVENT_MNA,
    geography: str = GEO_DOMESTIC,
    story_role: str = ROLE_TRANSACTION,
    origin: str = "naver_news",
    score: int = 90,
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=f"https://example.com/{index}",
            source="example.com" if origin != "dart" else "OpenDART",
            raw_snippet=title,
            origin=origin,
            metadata={"companies": [f"회사{index}", f"대상{index}"]},
        ),
        stage="확정 딜/공시",
        sector="기타",
        confidence="높음",
        score=score,
        summary=title,
        event_type=event_type,
        deal_status="signed",
        control_effect="control_transfer",
        geography=geography,
        story_role=story_role,
    )


class July28CoreAndFilingSectionsTest(unittest.TestCase):
    def test_dart_termination_report_is_completed_and_renders_as_closed(self) -> None:
        item = NewsItem(
            title="하이퍼코퍼레이션 - 합병등종료보고서(자산양수도)",
            url="https://dart.fss.or.kr/example-completion",
            source="OpenDART",
            raw_snippet="합병등종료보고서(자산양수도)",
            origin="dart",
            metadata={"companies": ["하이퍼코퍼레이션", "큐비스트"]},
        )
        classified = classify_item(item, load_queries())
        briefing = Briefing(
            generated_at=datetime(2026, 7, 28, tzinfo=timezone.utc),
            items=[classified],
            top_items=[],
        )

        self.assertEqual(classified.deal_status, "completed")
        self.assertIn('- 거래 종결', render_telegram(briefing))

    def test_highlights_are_diverse_and_exclude_incomplete_filings(self) -> None:
        domestic = _classified(
            "국내인수자, 국내대상 경영권 인수 계약 체결",
            index=1,
            score=70,
        )
        foreign = _classified(
            "해외기업A, 해외기업B 인수 계약 체결",
            index=2,
            geography=GEO_FOREIGN,
            score=100,
        )
        outbound = _classified(
            "국내기업, 미국기업 인수 계약 체결",
            index=3,
            geography=GEO_OUTBOUND,
            score=99,
        )
        minority = _classified(
            "국내기업, 스타트업 소수지분 투자",
            index=4,
            event_type=EVENT_MINORITY_EQUITY,
            score=98,
        )
        filing = _classified(
            "국내기업 - 주요사항보고서(회사합병결정)",
            index=5,
            origin="dart",
            story_role=ROLE_FILING,
            score=97,
        )

        selected = _select_top_items(
            [foreign, outbound, minority, filing, domestic],
            3,
        )

        self.assertEqual(len(selected), 3)
        self.assertIn(domestic, selected)
        self.assertIn(minority, selected)
        self.assertNotIn(filing, selected)

        clusters = [
            IssueCluster(
                key=f"cluster-{index}",
                representative=item,
                items=[item],
            )
            for index, item in enumerate(
                [domestic, foreign, outbound, minority, filing],
                1,
            )
        ]
        briefing = Briefing(
            generated_at=datetime(2026, 7, 28, tzinfo=timezone.utc),
            items=[domestic, foreign, outbound, minority, filing],
            # Renderer-level filtering also protects legacy/manual briefings.
            top_items=[domestic, foreign, outbound],
            delivery_clusters=clusters,
        )

        telegram = render_telegram(briefing)
        markdown = render_markdown(briefing)
        html = render_html(briefing)
        payload = json.loads(render_json(briefing))

        self.assertIn("<b>[오늘의 하이라이트]</b>", telegram)
        self.assertIn("## 오늘의 하이라이트", markdown)
        self.assertIn("<h2>오늘의 하이라이트</h2>", html)
        self.assertNotIn("오늘 꼭 봐야 할 3건", html)
        self.assertEqual(
            [item["title"] for item in payload["top_items"]],
            [domestic.item.title, outbound.item.title],
        )

    def test_domestic_reaction_does_not_displace_transaction_in_core(self) -> None:
        transaction = _classified(
            "이음PE, 디앤티 인수 우선협상대상자 선정",
            index=6,
            score=60,
        )
        reaction = _classified(
            "고성군, SK오션플랜트 매각 철회 재차 촉구",
            index=7,
            story_role=ROLE_REACTION,
            score=100,
        )

        selected = _select_top_items([reaction, transaction], 3)

        self.assertEqual(selected, [transaction])

    def test_dart_only_ma_cluster_is_rendered_under_major_filings(self) -> None:
        filing = _classified(
            "선광 - [기재정정]최대주주변경을수반하는주식양수도계약체결",
            index=10,
            origin="dart",
            story_role=ROLE_FILING,
        )
        cluster = IssueCluster(
            key="filing-only",
            representative=filing,
            items=[filing],
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 28, tzinfo=timezone.utc),
            items=[filing],
            top_items=[],
            delivery_clusters=[cluster],
        )

        text = render_telegram(briefing)

        self.assertEqual(display_section(filing), "주요 공시")
        self.assertIn("<b>[주요 공시]</b>", text)
        self.assertNotIn("<b>[국내 M&amp;A]</b>", text)

    def test_spac_merger_news_and_dart_become_one_ipo_card(self) -> None:
        news = NewsItem(
            title=(
                "한화플러스제5호스팩, SPAC 합병 예비심사 청구로 "
                "거래정지→추후 심사 재개"
            ),
            url=(
                "https://www.topstarnews.net/news/"
                "articleView.html?idxno=16146965"
            ),
            source="topstarnews.net",
            raw_snippet="스팩 합병 예비심사 청구",
            origin="naver_news",
            metadata={"companies": ["한화플러스제5호스팩"]},
        )
        filing = NewsItem(
            title="한화플러스제5호스팩 - 주요사항보고서(회사합병결정)",
            url=(
                "https://dart.fss.or.kr/dsaf001/main.do?"
                "rcpNo=20260727000299"
            ),
            source="OpenDART",
            raw_snippet="회사합병결정",
            origin="dart",
            metadata={"companies": ["한화플러스제5호스팩"]},
        )

        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "newsclipper.pipeline.collect_live_items",
                return_value=[news, filing],
            ):
                briefing, _outputs = run_pipeline(
                    mode="live",
                    out_dir=Path(tmp),
                    since_hours=24,
                )

        self.assertEqual(len(briefing.delivery_clusters or []), 1)
        self.assertIn(
            "supporting_dart_cards_merged",
            briefing.source_statuses["preflight"],
        )
        self.assertEqual(len(briefing.top_items), 0)

        text = render_telegram(briefing)

        self.assertIn("<b>[스타트업·IPO]</b>", text)
        self.assertIn("관련 공시 1건", text)
        self.assertNotIn("<b>[주요 공시]</b>", text)
        self.assertEqual(text.count("한화플러스제5호스팩"), 1)

        # Exercise the pipeline bridge independently of any earlier preflight
        # improvement that may already recognize this same SPAC event.
        classified_news = classify_item(news, load_queries())
        classified_filing = classify_item(filing, load_queries())
        merged, merged_count = _merge_same_company_merger_dart_clusters(
            [
                IssueCluster(
                    key="news",
                    representative=classified_news,
                    items=[classified_news],
                ),
                IssueCluster(
                    key="dart",
                    representative=classified_filing,
                    items=[classified_filing],
                ),
            ]
        )
        self.assertEqual(merged_count, 1)
        self.assertEqual(len(merged), 1)
        self.assertEqual(
            {item.item.origin for item in merged[0].items},
            {"naver_news", "dart"},
        )

    def test_merger_dart_bridge_requires_company_in_news_headline(self) -> None:
        generic_news = NewsItem(
            title="증권사들, 스팩 합병 주관 경쟁 본격화",
            url="https://example.com/generic-spac-sector",
            source="example.com",
            raw_snippet=(
                "한화플러스제5호스팩과 솔리스 사례를 포함해 "
                "스팩 합병 시장 전반을 분석했다."
            ),
            origin="naver_news",
            metadata={"companies": ["한화플러스제5호스팩"]},
        )
        filing = NewsItem(
            title="한화플러스제5호스팩 - 주요사항보고서(회사합병결정)",
            url="https://dart.fss.or.kr/example-unrelated-bridge",
            source="OpenDART",
            raw_snippet="회사합병결정",
            origin="dart",
            metadata={"companies": ["한화플러스제5호스팩"]},
        )
        classified_news = classify_item(generic_news, load_queries())
        classified_filing = classify_item(filing, load_queries())

        merged, merged_count = _merge_same_company_merger_dart_clusters(
            [
                IssueCluster(
                    key="generic-news",
                    representative=classified_news,
                    items=[classified_news],
                ),
                IssueCluster(
                    key="specific-filing",
                    representative=classified_filing,
                    items=[classified_filing],
                ),
            ]
        )

        self.assertEqual(merged_count, 0)
        self.assertEqual(len(merged), 2)

    def test_merger_dart_bridge_accepts_explicit_structured_company(self) -> None:
        structured_news = NewsItem(
            title="합병 예비심사 청구…거래정지",
            url="https://example.com/structured-spac-event",
            source="example.com",
            raw_snippet="합병 예비심사 청구",
            origin="naver_news",
            metadata={
                "transaction_parties": ["솔리스", "한화플러스제5호스팩"],
                "transaction_party_roles": {
                    "buyer": ["한화플러스제5호스팩"],
                    "target": ["솔리스"],
                },
                "transaction_type": "merger",
            },
        )
        filing = NewsItem(
            title="한화플러스제5호스팩 - 주요사항보고서(회사합병결정)",
            url="https://dart.fss.or.kr/example-structured-bridge",
            source="OpenDART",
            raw_snippet="회사합병결정",
            origin="dart",
            metadata={"companies": ["한화플러스제5호스팩"]},
        )
        classified_news = classify_item(structured_news, load_queries())
        classified_filing = classify_item(filing, load_queries())

        merged, merged_count = _merge_same_company_merger_dart_clusters(
            [
                IssueCluster(
                    key="structured-news",
                    representative=classified_news,
                    items=[classified_news],
                ),
                IssueCluster(
                    key="specific-filing",
                    representative=classified_filing,
                    items=[classified_filing],
                ),
            ]
        )

        self.assertEqual(merged_count, 1)
        self.assertEqual(len(merged), 1)

    def test_merger_dart_bridge_does_not_choose_between_two_targets(self) -> None:
        alpha = NewsItem(
            title="알파, 미래제1호스팩과 합병상장 예심 신청",
            url="https://example.com/alpha-spac",
            source="example.com",
            raw_snippet="알파와 미래제1호스팩 합병상장",
            origin="naver_news",
        )
        beta = NewsItem(
            title="베타, 미래제1호스팩과 합병상장 예심 신청",
            url="https://example.com/beta-spac",
            source="example.com",
            raw_snippet="베타와 미래제1호스팩 합병상장",
            origin="naver_news",
        )
        filing = NewsItem(
            title="미래제1호스팩 - 주요사항보고서(회사합병결정)",
            url="https://dart.fss.or.kr/ambiguous-spac-filing",
            source="OpenDART",
            raw_snippet="회사합병결정",
            origin="dart",
            metadata={"companies": ["미래제1호스팩"]},
        )
        classified_alpha = classify_item(alpha, load_queries())
        classified_beta = classify_item(beta, load_queries())
        classified_filing = classify_item(filing, load_queries())

        merged, merged_count = _merge_same_company_merger_dart_clusters(
            [
                IssueCluster(
                    key="alpha",
                    representative=classified_alpha,
                    items=[classified_alpha],
                ),
                IssueCluster(
                    key="beta",
                    representative=classified_beta,
                    items=[classified_beta],
                ),
                IssueCluster(
                    key="dart",
                    representative=classified_filing,
                    items=[classified_filing],
                ),
            ]
        )

        self.assertEqual(merged_count, 0)
        self.assertEqual(len(merged), 3)


if __name__ == "__main__":
    unittest.main()
