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
    def test_core_is_domestic_ma_only_and_does_not_fill_three_slots(self) -> None:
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

        self.assertEqual(selected, [domestic])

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

        self.assertIn("<b>[국내 M&amp;A 핵심]</b>", telegram)
        self.assertIn("## 국내 M&A 핵심", markdown)
        self.assertIn("<h2>국내 M&amp;A 핵심</h2>", html)
        self.assertNotIn("오늘 꼭 봐야 할 3건", html)
        self.assertEqual(
            [item["title"] for item in payload["top_items"]],
            [domestic.item.title],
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
        self.assertNotIn("<b>[M&amp;A · 국내 거래]</b>", text)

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

        self.assertIn("<b>[IPO·자본시장]</b>", text)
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


if __name__ == "__main__":
    unittest.main()
