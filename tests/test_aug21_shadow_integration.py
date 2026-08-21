from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.event_model_v2 import ArticleObservation, SourceStrength
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import (
    _build_event_model_v2_shadow,
    _write_event_model_v2_shadow_fail_open,
    run_pipeline,
)


class Aug21ShadowIntegrationTest(unittest.TestCase):
    def test_complete_structured_merger_produces_stable_shadow_event(self) -> None:
        metadata = {
            "transaction_type": "merger",
            "transaction_party_roles": {
                "surviving_company": ["한빛산업"],
                "dissolving_company": ["새봄테크"],
            },
            "event_generation": "2026 합병",
            "event_generation_id": "merger:한빛산업:새봄테크:2026-01",
        }
        item = ClassifiedItem(
            item=NewsItem(
                title="한빛산업, 새봄테크 흡수합병 결정",
                url="https://example.com/merger",
                source="example.com",
                published_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
                metadata=metadata,
            ),
            stage="진행 중 딜/매각설",
            sector="제조/산업재",
            confidence="높음",
            score=80,
            summary="한빛산업이 새봄테크를 흡수합병한다.",
            event_type="mna",
            deal_status="announced",
            control_effect="internal_reorganization",
            geography="domestic",
            story_role="transaction",
        )
        cluster = IssueCluster(key="merger", representative=item, items=[item])

        first = _build_event_model_v2_shadow(
            [cluster],
            generated_at=datetime(2026, 8, 21, 8, 10, tzinfo=timezone.utc),
        )
        second = _build_event_model_v2_shadow(
            [cluster],
            generated_at=datetime(2026, 8, 21, 8, 11, tzinfo=timezone.utc),
        )

        self.assertEqual(first["counts"]["shadow_errors"], 0)
        self.assertEqual(first["counts"]["dispositions"]["auto_send"], 1)
        self.assertEqual(first["coverage_status"], "complete")
        self.assertEqual(first["counts"]["v2_identity_covered"], 1)
        self.assertEqual(first["counts"]["actor_role_covered"], 1)
        self.assertEqual(first["counts"]["canonical_generation_covered"], 1)
        self.assertTrue(first["events"][0]["v2_event_id"].startswith("event:v2:"))
        self.assertEqual(
            first["events"][0]["v2_event_id"],
            second["events"][0]["v2_event_id"],
        )

    def test_incomplete_identity_is_quarantined_without_breaking_shadow_run(self) -> None:
        item = ClassifiedItem(
            item=NewsItem(
                title="알파, 베타 인수 검토",
                url="https://example.com/incomplete",
                source="example.com",
                published_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
                metadata={},
            ),
            stage="진행 중 딜/매각설",
            sector="기타",
            confidence="낮음",
            score=20,
            summary="인수 검토 보도",
            event_type="mna",
            deal_status="rumor",
            geography="unknown",
            story_role="transaction",
        )
        cluster = IssueCluster(key="incomplete", representative=item, items=[item])

        payload = _build_event_model_v2_shadow(
            [cluster],
            generated_at=datetime(2026, 8, 21, 8, 10, tzinfo=timezone.utc),
        )

        self.assertEqual(payload["counts"]["shadow_errors"], 0)
        self.assertEqual(payload["events"][0]["decision"]["disposition"], "quarantine")
        self.assertEqual(payload["coverage_status"], "incomplete")
        self.assertEqual(payload["counts"]["v2_identity_missing"], 1)
        self.assertEqual(payload["counts"]["actor_role_missing"], 1)
        self.assertEqual(payload["counts"]["canonical_generation_missing"], 1)
        self.assertEqual(
            payload["events"][0]["coverage"]["missing"],
            ["actor_roles", "canonical_generation", "stable_event_identity"],
        )
        self.assertIn(
            "missing-canonical-event-generation",
            payload["events"][0]["decision"]["reason_codes"],
        )

    def test_embedded_evidence_from_another_article_is_quarantined(self) -> None:
        published_at = datetime(2026, 8, 21, tzinfo=timezone.utc)
        embedded = ArticleObservation(
            observation_id=ArticleObservation.make_id(
                url="https://old.example/article",
                source="old.example",
                title="이전 기사",
                published_at=published_at,
            ),
            url="https://old.example/article",
            title="이전 기사",
            source="old.example",
            published_at=published_at,
            origin="naver_news",
            source_strength=SourceStrength.SECONDARY_REPORTING,
        )
        item = ClassifiedItem(
            item=NewsItem(
                title="현재 기사",
                url="https://new.example/article",
                source="new.example",
                published_at=published_at,
                origin="naver_news",
                metadata={"event_evidence_v2": embedded.to_dict()},
            ),
            stage="진행 중 딜/매각설",
            sector="기타",
            confidence="낮음",
            score=20,
            summary="현재 기사",
            event_type="mna",
            deal_status="rumor",
            geography="unknown",
            story_role="transaction",
        )
        cluster = IssueCluster(key="mismatch", representative=item, items=[item])

        payload = _build_event_model_v2_shadow(
            [cluster],
            generated_at=published_at,
        )

        self.assertEqual(payload["counts"]["shadow_errors"], 0)
        self.assertEqual(payload["events"][0]["decision"]["disposition"], "quarantine")
        self.assertEqual(
            payload["events"][0]["decision"]["reason_codes"],
            ["embedded-evidence-provenance-mismatch"],
        )

    def test_shadow_failure_is_redacted_and_does_not_change_delivery_selection(self) -> None:
        with tempfile.TemporaryDirectory() as normal_directory:
            normal, _ = run_pipeline(mode="sample", out_dir=normal_directory)
        with tempfile.TemporaryDirectory() as failed_directory:
            with patch(
                "newsclipper.pipeline._build_event_model_v2_shadow",
                side_effect=RuntimeError("api_key=supersecret123"),
            ):
                failed, outputs = run_pipeline(
                    mode="sample",
                    out_dir=failed_directory,
                )
            audit = json.loads(
                Path(outputs["collection_audit"]).read_text(encoding="utf-8")
            )

        self.assertEqual(failed.display_event_ids, normal.display_event_ids)
        self.assertEqual(
            [item.item.title for item in failed.top_items],
            [item.item.title for item in normal.top_items],
        )
        self.assertIn("telegram", outputs)
        self.assertNotIn("event_model_v2_shadow", outputs)
        self.assertEqual(audit["event_model_v2_shadow"]["status"], "error")
        self.assertIsNone(audit["event_model_v2_shadow"]["artifact"])
        serialized = json.dumps(audit, ensure_ascii=False)
        self.assertNotIn("supersecret123", serialized)
        self.assertIn("api_key=***", serialized)

    def test_shadow_artifact_write_failure_is_fail_open_and_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                Path,
                "write_text",
                side_effect=OSError("token=writersecret"),
            ):
                payload, path = _write_event_model_v2_shadow_fail_open(
                    [],
                    generated_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
                    out_dir=Path(directory),
                )

        self.assertIsNone(path)
        self.assertEqual(payload["status"], "error")
        self.assertFalse(payload["artifact_written"])
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("writersecret", serialized)
        self.assertIn("token=***", serialized)

    def test_shadow_serialization_failure_is_fail_open(self) -> None:
        unserializable = {
            "schema_version": 2,
            "mode": "shadow",
            "status": "ok",
            "coverage_status": "complete",
            "counts": {},
            "events": [],
            "invalid_value": object(),
        }
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "newsclipper.pipeline._build_event_model_v2_shadow",
                return_value=unserializable,
            ):
                payload, path = _write_event_model_v2_shadow_fail_open(
                    [],
                    generated_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
                    out_dir=Path(directory),
                )

        self.assertIsNone(path)
        self.assertEqual(payload["status"], "error")
        self.assertFalse(payload["artifact_written"])
        self.assertEqual(
            payload["artifact_error"]["reason_code"],
            "shadow-serialization-failed",
        )

    def test_per_event_shadow_error_is_redacted_in_written_artifact(self) -> None:
        published_at = datetime(2026, 8, 21, tzinfo=timezone.utc)
        item = ClassifiedItem(
            item=NewsItem(
                title="알파, 베타 인수 검토",
                url="https://example.com/redaction",
                source="example.com",
                published_at=published_at,
            ),
            stage="진행 중 딜/매각설",
            sector="기타",
            confidence="낮음",
            score=20,
            summary="인수 검토 보도",
            event_type="mna",
            deal_status="rumor",
            geography="unknown",
            story_role="transaction",
        )
        cluster = IssueCluster(key="redaction", representative=item, items=[item])

        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "newsclipper.pipeline.history_event_id",
                side_effect=RuntimeError("api_key=supersecret123"),
            ):
                payload, path = _write_event_model_v2_shadow_fail_open(
                    [cluster],
                    generated_at=published_at,
                    out_dir=Path(directory),
                )
            self.assertIsNotNone(path)
            artifact_text = Path(path).read_text(encoding="utf-8")

        self.assertEqual(payload["status"], "partial")
        self.assertEqual(payload["counts"]["shadow_errors"], 1)
        self.assertNotIn("supersecret123", artifact_text)
        self.assertIn("api_key=***", artifact_text)

    def test_pipeline_writes_shadow_artifact_and_audit_pointer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            _, outputs = run_pipeline(mode="sample", out_dir=directory)
            shadow = json.loads(
                Path(outputs["event_model_v2_shadow"]).read_text(encoding="utf-8")
            )
            audit = json.loads(
                Path(outputs["collection_audit"]).read_text(encoding="utf-8")
            )

        self.assertEqual(shadow["schema_version"], 2)
        self.assertEqual(shadow["mode"], "shadow")
        self.assertTrue(shadow["artifact_written"])
        self.assertEqual(shadow["counts"]["events"], len(shadow["events"]))
        self.assertEqual(
            shadow["counts"]["publishable_events"],
            shadow["counts"]["v2_identity_covered"]
            + shadow["counts"]["v2_identity_missing"],
        )
        self.assertEqual(
            shadow["counts"]["canonical_generation_required"],
            shadow["counts"]["canonical_generation_covered"]
            + shadow["counts"]["canonical_generation_missing"],
        )
        self.assertEqual(
            audit["event_model_v2_shadow"]["artifact"],
            "event_model_v2_shadow.json",
        )
        self.assertEqual(audit["event_model_v2_shadow"]["status"], "ok")
        self.assertEqual(
            audit["event_model_v2_shadow"]["coverage_status"],
            shadow["coverage_status"],
        )
        self.assertEqual(
            audit["event_model_v2_shadow"]["counts"],
            shadow["counts"],
        )


if __name__ == "__main__":
    unittest.main()
