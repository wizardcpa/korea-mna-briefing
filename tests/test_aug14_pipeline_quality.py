from __future__ import annotations

import unittest
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_semantics import has_non_transaction_amount_context
from newsclipper.models import NewsItem
from newsclipper.event_history import history_event_id
from newsclipper.pipeline import _select_top_items, run_pipeline
from newsclipper.preflight import run_daily_preflight


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 14, 8, 10, tzinfo=KST)


def _news(title: str, snippet: str = "") -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/aug14/{abs(hash((title, snippet)))}",
        source="example.com",
        published_at=AS_OF,
        raw_snippet=snippet or title,
        origin="naver_news",
    )


class August14PipelineQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_operating_metrics_are_not_transaction_prices(self) -> None:
        contexts = (
            "2951억원 영업손실 아시아나, 화물 매각 이후 실적 부담",
            "바로팜, 플랫폼 누적 거래액 7조원 돌파",
            "바로팜, 약국 90% 잡고 7조 거래 플랫폼으로",
            "KDB생명 총자산 17조원으로 장기자금 기반 확보",
            "리버풀, 선수 영입 예산 5777억원 전망",
        )
        for value in contexts:
            with self.subTest(value=value):
                self.assertTrue(has_non_transaction_amount_context(value))

        self.assertFalse(
            has_non_transaction_amount_context(
                "롯데, 롯데렌탈을 1조3105억원에 TPG에 매각"
            )
        )

    def test_post_sale_earnings_story_cannot_fill_domestic_core(self) -> None:
        item = _news(
            "2951억원 영업손실 아시아나, 화물 매각·환율 부담",
            "화물사업은 2025년 8월 에어제타에 매각 완료됐고 현재는 실적 영향을 분석한다.",
        )
        classified = classify_item(item, self.queries)
        preflight = run_daily_preflight([classified])

        selected = _select_top_items(
            preflight.items,
            3,
            clusters=preflight.clusters,
        )

        self.assertEqual(selected, [])

    def test_august14_receipt_failures_are_removed_in_sender_free_render(self) -> None:
        published_at = datetime.now(timezone.utc)

        def article(title: str, snippet: str, suffix: str) -> NewsItem:
            return NewsItem(
                title=title,
                url=f"https://example.com/aug14-live/{suffix}",
                source="example.com",
                published_at=published_at,
                raw_snippet=snippet,
                origin="naver_news",
            )

        news = [
            article(
                "'6전7기' KDB생명 새주인에 한투금융, 17조 장기자금 엔진 단다 [fn마켓워치]",
                "KDB생명 매각은 과거 여섯 차례 무산됐다. "
                "산업은행은 한국투자금융지주를 우선협상대상자로 선정했다.",
                "kdb",
            ),
            article(
                "태광산업, 부산EP와 손잡고 1조 넥스플렉스 인수전",
                "태광산업과 부산EP가 컨소시엄 구성을 논의하며 인수를 검토한다.",
                "nexflex",
            ),
            article(
                "2951억원 영업손실 아시아나, 화물 매각·환율 부담",
                "화물사업 매각 이후 영업실적 부담을 분석했다.",
                "asiana",
            ),
            article(
                "비은행 사냥 나선 금융권…증권·보험 M&A 잇따라",
                "여러 증권사와 보험사 인수합병 사례를 분석했다.",
                "finance-roundup",
            ),
            article(
                "버거부터 디저트까지 '새 주인 찾기'…외식업계 M&A 활기",
                "여러 외식기업 매각 사례를 짚었다.",
                "food-roundup",
            ),
            article(
                "정수기도 렌터카도 미국 손에…외국계 PEF, 국내 M&A 싹쓸이",
                "외국계 사모펀드의 여러 국내 인수 사례를 분석했다.",
                "pef-roundup",
            ),
            article(
                "현대로템, KAI와 장거리 공대공 미사일 개발 협력…'KAI 인수전' 한화 급부상",
                "현대로템과 KAI가 미사일 개발에 협력한다.",
                "kai-cooperation",
            ),
            article(
                "'베이조스 인수 시나리오 완료되면 4명에 5,777억!' 리버풀 초호화 영입",
                "구단 인수를 가정해 선수 영입 명단과 예산을 전망했다.",
                "liverpool",
            ),
            article(
                "그래파이, 170억원 시리즈 A 투자 유치",
                "그래파이가 170억원 규모 시리즈A 투자를 유치했다.",
                "graphy-direct",
            ),
            article(
                "그래프·벡터·관계형 DB 한 엔진에…그래파이, 170억원 시리즈A",
                "그래파이가 170억원 규모 시리즈A 투자를 유치했다.",
                "graphy-product",
            ),
            article(
                "바로팜, 코스닥 상장예비심사 승인…약국 90% 잡고 7조 거래 플랫폼으로",
                "누적 거래액 7조원의 약국 플랫폼이다.",
                "baropharm",
            ),
        ]

        with tempfile.TemporaryDirectory() as directory:
            with patch("newsclipper.pipeline.collect_live_items", return_value=news):
                briefing, outputs = run_pipeline(
                    mode="live",
                    out_dir=Path(directory),
                    since_hours=24,
                )
            telegram = outputs["telegram"].read_text(encoding="utf-8")

        self.assertIn("KDB생명", telegram)
        self.assertIn("우선협상대상자 선정", telegram)
        self.assertNotIn("무산·철회", telegram)
        self.assertNotIn("17조 원", telegram)
        self.assertEqual(briefing.top_items, [])
        self.assertNotIn("오늘의 하이라이트", telegram)
        self.assertIn("넥스플렉스", telegram)
        self.assertTrue(any("넥스플렉스" in item.item.title and item.sector == "제조/산업재" for item in briefing.items))
        self.assertNotIn("제조/산업재", telegram)
        self.assertNotIn("1조 원", telegram)
        self.assertIn("바로팜", telegram)
        self.assertTrue(any("바로팜" in item.item.title and item.sector == "바이오/헬스케어" for item in briefing.items))
        self.assertNotIn("바이오/헬스케어", telegram)
        self.assertNotIn("7조 원", telegram)
        self.assertNotIn("지배력 확인 필요", telegram)
        self.assertIn("[시장 동향·업계 해설]", telegram)
        self.assertIn(">비은행 사냥", telegram)
        self.assertNotIn("\n- 시장 해설", telegram)
        self.assertIn(">정수기도 렌터카도", telegram)
        insight_section = telegram.split("[시장 동향·업계 해설]</b>", 1)[1].split("\n\n<b>[", 1)[0]
        self.assertEqual(len(re.findall(r"^\d+\. ", insight_section, flags=re.MULTILINE)), 2)

        for excluded in (
            "2951억원 영업손실",
            "버거부터 디저트까지",
            "장거리 공대공 미사일",
            "베이조스 인수 시나리오",
        ):
            with self.subTest(excluded=excluded):
                self.assertNotIn(excluded, telegram)

        graphy_clusters = [
            cluster
            for cluster in briefing.delivery_clusters or []
            if any("그래파이" in item.item.title for item in cluster.items)
        ]
        self.assertEqual(len(graphy_clusters), 1)
        self.assertEqual(
            history_event_id(graphy_clusters[0]),
            "event:funding:그래파이:round:series-a",
        )


if __name__ == "__main__":
    unittest.main()
