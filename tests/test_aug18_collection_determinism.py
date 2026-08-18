from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import (
    _coalesce_recent_canonical_items,
    run_pipeline,
)


class Aug18CollectionDeterminismTest(unittest.TestCase):
    def _duplicates(self) -> tuple[NewsItem, NewsItem]:
        published_at = datetime(2026, 8, 18, 7, 1, tzinfo=timezone.utc)
        weak = NewsItem(
            title="현대로템, 방산 사업 검토",
            url="https://example.com/news/1?utm_source=naver",
            source="source-a.example",
            published_at=published_at,
            raw_snippet="그룹 사업 재편에 관한 배경 설명입니다.",
            origin="naver_news",
            metadata={
                "query": "기업 인수",
                "query_provenance": ["기업 인수"],
                "collection_passes": ["initial"],
                "country": "KR",
                "source_payload": {"reporter": "A"},
            },
        )
        strong = NewsItem(
            title="현대로템, 현대위아 방산 특수사업부 연내 인수 추진",
            url="https://example.com/news/1",
            source="source-b.example",
            published_at=published_at,
            raw_snippet="현대위아 특수사업부를 연말까지 넘기는 SPA 협의를 진행 중입니다.",
            origin="naver_news",
            metadata={
                "query": "사업부 매각",
                "query_provenance": ["사업부 매각"],
                "collection_passes": ["catchup"],
                "companies": ["현대로템", "현대위아"],
                "korea_relevant": True,
                "source_payload": {"desk": "M&A"},
            },
        )
        return weak, strong

    def test_same_url_merge_is_deterministic_and_preserves_all_evidence(self) -> None:
        weak, strong = self._duplicates()

        forward, forward_diagnostics = _coalesce_recent_canonical_items(
            [weak, strong]
        )
        reverse, reverse_diagnostics = _coalesce_recent_canonical_items(
            [strong, weak]
        )

        self.assertEqual(len(forward), 1)
        merged = forward[0]
        self.assertEqual(
            merged.title,
            "현대로템, 현대위아 방산 특수사업부 연내 인수 추진",
        )
        self.assertIn("그룹 사업 재편에 관한 배경 설명", merged.raw_snippet)
        self.assertIn("SPA 협의를 진행 중", merged.raw_snippet)
        self.assertEqual(
            set(merged.metadata["query_provenance"]),
            {"기업 인수", "사업부 매각"},
        )
        self.assertEqual(
            merged.metadata["collection_passes"],
            ["initial", "catchup"],
        )
        self.assertEqual(merged.metadata["country"], "KR")
        self.assertTrue(merged.metadata["korea_relevant"])
        self.assertEqual(
            merged.metadata["source_payload"],
            {"desk": "M&A", "reporter": "A"},
        )
        self.assertEqual(
            set(merged.metadata["canonical_sources"]),
            {"source-a.example", "source-b.example"},
        )
        self.assertNotIn("canonical_source_metadata", merged.metadata)
        self.assertEqual(forward_diagnostics["duplicates_collapsed"], 1)
        self.assertEqual(forward_diagnostics, reverse_diagnostics)
        self.assertEqual(
            self._stable_item_payload(forward[0]),
            self._stable_item_payload(reverse[0]),
        )

    def test_named_transaction_title_beats_longer_generic_strategy_title(self) -> None:
        specific = NewsItem(
            title="현대로템, 현대위아 방산 특수사업부 인수",
            url="https://example.com/news/hyundai-wia",
            source="direct.example",
            published_at=None,
            raw_snippet="현대로템이 현대위아의 방산 특수사업부를 인수한다.",
            origin="direct",
            metadata={"query": "사업부 인수"},
        )
        generic = NewsItem(
            title=(
                "현대로템, 미래 성장동력 확보 위해 올해 사업 포트폴리오 "
                "재편 속도 낸다"
            ),
            url="https://example.com/news/hyundai-wia?utm_source=naver",
            source="naver.example",
            published_at=None,
            raw_snippet="현대로템의 중장기 성장 전략과 사업 재편 방향을 설명했다.",
            origin="naver_news",
            metadata={"query": "사업 포트폴리오"},
        )

        forward, _ = _coalesce_recent_canonical_items([specific, generic])
        reverse, _ = _coalesce_recent_canonical_items([generic, specific])

        self.assertEqual(forward[0].title, specific.title)
        self.assertEqual(
            self._stable_item_payload(forward[0]),
            self._stable_item_payload(reverse[0]),
        )

    def test_single_transaction_word_does_not_create_named_title_priority(self) -> None:
        published_at = datetime(2026, 8, 18, 7, 1, tzinfo=timezone.utc)
        specific = NewsItem(
            title="현대로템, 현대위아 방산 특수사업부 인수",
            url="https://example.com/news/hyundai-wia",
            source="direct.example",
            published_at=published_at,
            raw_snippet="현대로템이 현대위아의 방산 특수사업부를 인수한다.",
            origin="direct",
            metadata={},
        )
        generic_with_keyword = NewsItem(
            title=(
                "현대로템, 미래 성장동력 확보 위해 신사업 인수 검토하며 "
                "포트폴리오 재편 속도"
            ),
            url="https://example.com/news/hyundai-wia?utm_source=naver",
            source="naver.example",
            published_at=published_at,
            raw_snippet="신사업 인수 가능성을 포함한 일반 성장 전략을 설명했다.",
            origin="naver_news",
            metadata={},
        )

        merged, _ = _coalesce_recent_canonical_items(
            [generic_with_keyword, specific]
        )

        self.assertEqual(merged[0].title, specific.title)

    def test_latest_published_title_wins_when_same_url_lifecycle_changes(self) -> None:
        current = datetime(2026, 8, 18, 7, 5, tzinfo=timezone.utc)
        completed = NewsItem(
            title="알파, 베타 인수 완료",
            url="https://example.com/news/lifecycle?utm_source=initial",
            source="direct-old.example",
            published_at=current - timedelta(hours=1),
            raw_snippet="알파가 베타 인수를 완료했다.",
            origin="direct",
            metadata={
                "query": "인수 완료",
                "country": "US",
                "source_state": "completed",
            },
        )
        withdrawn = NewsItem(
            title="알파, 베타 인수 철회",
            url="https://example.com/news/lifecycle",
            source="naver-new.example",
            published_at=current,
            raw_snippet="알파가 베타 인수 계획을 철회했다.",
            origin="naver_news",
            metadata={
                "query": "인수 철회",
                "country": "KR",
                "source_state": "failed",
            },
        )

        merged, _ = _coalesce_recent_canonical_items([completed, withdrawn])
        classified = classify_item(merged[0], load_queries())

        self.assertEqual(merged[0].title, withdrawn.title)
        self.assertEqual(merged[0].published_at, current)
        self.assertEqual(merged[0].source, withdrawn.source)
        self.assertEqual(merged[0].origin, withdrawn.origin)
        self.assertEqual(merged[0].metadata["country"], "KR")
        self.assertEqual(merged[0].metadata["source_state"], "failed")
        self.assertIn(completed.raw_snippet, merged[0].raw_snippet)
        self.assertIn(withdrawn.raw_snippet, merged[0].raw_snippet)
        self.assertEqual(classified.deal_status, "failed")

    def test_https_url_is_preferred_over_shorter_http_variant(self) -> None:
        published_at = datetime(2026, 8, 18, 7, 1, tzinfo=timezone.utc)
        http_item = NewsItem(
            title="알파, 베타 인수 추진",
            url="http://example.com/news/secure",
            source="example.com",
            published_at=published_at,
            raw_snippet="알파가 베타 인수를 추진한다.",
            origin="naver_news",
            metadata={},
        )
        https_item = NewsItem(
            title=http_item.title,
            url="https://example.com/news/secure?utm_source=naver",
            source="example.com",
            published_at=published_at,
            raw_snippet=http_item.raw_snippet,
            origin="naver_news",
            metadata={},
        )

        merged, _ = _coalesce_recent_canonical_items([http_item, https_item])

        self.assertEqual(merged[0].url, https_item.url)

    def test_speculative_completion_does_not_beat_process_title_at_same_time(self) -> None:
        published_at = datetime(2026, 8, 18, 7, 1, tzinfo=timezone.utc)
        process = NewsItem(
            title="현대로템, 현대위아 방산 특수사업부 연내 인수 추진",
            url="https://example.com/news/speculative-completion",
            source="example.com",
            published_at=published_at,
            raw_snippet="현대로템이 현대위아 사업부 인수를 추진한다.",
            origin="naver_news",
            metadata={},
        )
        speculative = NewsItem(
            title="현대로템, 현대위아 방산 특수사업부 인수 완료 가능할까",
            url=(
                "https://example.com/news/speculative-completion"
                "?utm_source=naver"
            ),
            source="example.com",
            published_at=published_at,
            raw_snippet="연내 거래 완료 가능성을 짚었다.",
            origin="naver_news",
            metadata={},
        )

        merged, _ = _coalesce_recent_canonical_items([speculative, process])
        classified = classify_item(merged[0], load_queries())

        self.assertEqual(merged[0].title, process.title)
        self.assertEqual(classified.deal_status, "process")

    def test_pipeline_classifies_same_canonical_url_once(self) -> None:
        weak, strong = self._duplicates()
        now = datetime.now(timezone.utc)
        weak.published_at = now
        strong.published_at = now
        classified_inputs: list[NewsItem] = []

        def fake_classify(item: NewsItem, _queries: dict) -> ClassifiedItem:
            classified_inputs.append(item)
            self.assertIn("그룹 사업 재편에 관한 배경 설명", item.raw_snippet)
            self.assertIn("SPA 협의를 진행 중", item.raw_snippet)
            return ClassifiedItem(
                item=item,
                stage="확정 딜/공시",
                sector="제조/산업재",
                confidence="높음",
                score=80,
                summary=item.title,
                event_type="mna",
                deal_status="announced",
                control_effect="business_transfer",
                geography="domestic",
                story_role="transaction",
            )

        with tempfile.TemporaryDirectory() as directory, patch(
            "newsclipper.pipeline.collect_live_items",
            return_value=[weak, strong],
        ), patch(
            "newsclipper.pipeline.load_queries",
            return_value={},
        ), patch(
            "newsclipper.pipeline.load_sources",
            return_value={"output_policy": {"top_items": 3}},
        ), patch(
            "newsclipper.pipeline.classify_item",
            side_effect=fake_classify,
        ), patch(
            "newsclipper.pipeline.is_relevant",
            return_value=False,
        ):
            _briefing, outputs = run_pipeline("live", Path(directory))
            audit = json.loads(
                outputs["collection_audit"].read_text(encoding="utf-8")
            )

        self.assertEqual(len(classified_inputs), 1)
        self.assertEqual(audit["counts"]["raw_collected"], 2)
        self.assertEqual(audit["counts"]["recent_after_time_filter"], 2)
        self.assertEqual(audit["counts"]["classified"], 1)
        self.assertEqual(
            audit["counts"][
                "preclassification_canonical_url_duplicates_collapsed"
            ],
            1,
        )
        classifications = [row["classification"] for row in audit["items"]]
        self.assertTrue(all(value is not None for value in classifications))
        self.assertEqual(
            {value["relevant"] for value in classifications if value},
            {False},
        )
        self.assertEqual(
            audit["item_outcome_counts"],
            {"classifier_irrelevant": 1, "canonical_url_duplicate": 1},
        )
        self.assertNotIn(
            "preclassification_canonical_url_duplicate_groups",
            audit["source_statuses"]["preflight"],
        )
        self.assertEqual(
            len(audit["preclassification_canonical_url_duplicate_groups"]),
            1,
        )

    @staticmethod
    def _stable_item_payload(item: NewsItem) -> str:
        return json.dumps(
            {
                "title": item.title,
                "url": item.url,
                "source": item.source,
                "published_at": (
                    item.published_at.isoformat()
                    if item.published_at is not None
                    else None
                ),
                "raw_snippet": item.raw_snippet,
                "origin": item.origin,
                "metadata": item.metadata,
            },
            ensure_ascii=False,
            sort_keys=True,
        )


if __name__ == "__main__":
    unittest.main()
