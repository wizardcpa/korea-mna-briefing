"""Preserve ownership scrutiny without inventing a current takeover."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.taxonomy import is_ownership_transaction_scrutiny


class September18RetrospectiveFollowupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        cls.fixture = json.loads((Path(__file__).parent / "fixtures/sep18_retrospective_raw.json").read_text(encoding="utf-8"))

    def article(self, title, snippet="", *, index=0):
        return classify_item(NewsItem(title, f"https://example.org/news/{index}", "example.org",
            datetime.fromisoformat("2026-09-17T13:44:00+09:00"), snippet, "naver_news"), self.config)

    def assert_scrutiny(self, item):
        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual((item.event_type, item.story_role), ("governance", "analysis"))
        self.assertEqual(item.stage, "지배구조/승계")
        self.assertEqual(item.deal_status, "unknown")
        self.assertEqual(item.control_effect, "unknown")
        self.assertEqual(material_event_facts([item]), {"status:observed"})

    def test_every_saved_collector_observation_and_canonical_item_are_preserved_as_analysis(self):
        raw = []
        for row in deepcopy(self.fixture["items"]):
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            item = NewsItem(**row)
            raw.append(item)
            with self.subTest(snippet=item.raw_snippet):
                self.assert_scrutiny(classify_item(item, self.config))
        canonical, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(canonical), 1)
        classified = classify_item(canonical[0], self.config)
        self.assert_scrutiny(classified)
        final = run_daily_preflight([classified])
        self.assertEqual(len(final.clusters), 1)
        self.assertEqual(final.clusters[0].representative.event_type, "governance")

    def test_rule_does_not_depend_on_company_url_or_publisher(self):
        for company in ("누리메디칼", "한빛산업"):
            for framing in ("수상한", "논란의", "의문의", "불투명한"):
                self.assert_scrutiny(self.article(
                    f"[{company} 미스터리] {framing} 경영권 매각, 한몸처럼 움직인 세력들",
                    f"{company}의 기존 최대주주 지분을 산 FI는 단기간 차익을 실현했다.",
                ))

    def test_explicit_history_and_inquiry_remain_analysis_without_series_badge(self):
        for title, snippet in (
            ("한빛산업, 과거 경영권 매각 재조명…FI 차익실현 의혹", "2021년 거래 과정이 다시 쟁점이 됐다."),
            ("한빛산업 경영권 매각", "과거 경영권 거래 과정이 주가조작 의혹으로 재조명되고 있다."),
            ("한빛산업, 지난 2021년 경영권 매각 계약 체결의 전말", "과거 거래를 재조명했다."),
        ):
            with self.subTest(title=title):
                self.assert_scrutiny(self.article(title, snippet))

    def test_fresh_buyer_action_wins_over_background_scrutiny(self):
        for title, snippet in (
            ("누리파트너스, 한빛산업 경영권 인수 추진…과거 매각 의혹 딛나", "한빛산업의 2021년 매각 과정은 주가조작 의혹으로 재조명됐다."),
            ("한빛산업 경영권 매각 계약 체결…과거 거래 의혹과 별개", "누리파트너스가 오늘 새 계약을 체결했다."),
            ("한빛산업 경영권 매각 본입찰…과거 의혹 재조명", "오늘 세 회사가 참여했다."),
            ("한빛산업, 과거 의혹 딛고 경영권 매각 재추진", "올해 다시 주관사를 선정했다."),
        ):
            with self.subTest(title=title):
                item = self.article(title, snippet)
                self.assertFalse(is_ownership_transaction_scrutiny(title, snippet))
                self.assertTrue(is_relevant(item.item, item))
                self.assertEqual(item.event_type, "mna")
                self.assertNotEqual(item.story_role, "analysis")
        buyer = self.article("누리파트너스, 한빛산업 경영권 인수 추진", "과거 주가조작 의혹이 제기된 한빛산업의 새 인수 후보로 등장했다.")
        self.assertIn("누리파트너스", buyer.item.metadata.get("companies", []))
        self.assertIn("한빛산업", buyer.item.metadata.get("companies", []))

    def test_unnamed_generic_scrutiny_and_old_deal_alone_do_not_qualify(self):
        for title, snippet in (
            ("수상한 경영권 매각, 한몸처럼 움직인 세력들", "과거 거래를 재조명했다."),
            ("[기업 미스터리] 수상한 경영권 매각", "경영권 거래의 일반적 구조를 설명했다."),
            ("한빛산업 과거 경영권 매각", "2021년에 거래됐다."),
            ("한빛산업 매장 매각 의혹", "개별 부동산 거래다."),
        ):
            self.assertFalse(is_ownership_transaction_scrutiny(title, snippet), title)

    def test_confirmed_current_failure_wins_but_uncertainty_or_demand_is_not_failure(self):
        for outcome in ("매각 무산", "인수 철회", "매각 계약 해제"):
            title = f"한빛산업 경영권 {outcome}…과거 주가조작 의혹 불거져"
            item = self.article(title, "과거 경영권 거래가 재조명되고 있다.")
            self.assertFalse(is_ownership_transaction_scrutiny(title, item.item.raw_snippet))
            self.assertTrue(is_relevant(item.item, item))
            self.assertEqual(item.event_type, "mna")
            self.assertEqual(item.deal_status, "failed")
            self.assertIn("status:failed", material_event_facts([item]))
        for outcome in ("매각 무산 가능성", "매각 취소 요구", "매각 무산 우려"):
            item = self.article(f"한빛산업 경영권 {outcome}…과거 주가조작 의혹 재조명")
            self.assertNotEqual(item.deal_status, "failed")
            self.assertNotIn("status:failed", material_event_facts([item]))

    def test_analysis_and_current_takeover_do_not_share_one_deal_cluster(self):
        old = self.article("[한빛산업 미스터리] 수상한 경영권 매각, 한몸처럼 움직인 세력들", "한빛산업 과거 거래를 재조명했다.")
        new = self.article("누리파트너스, 한빛산업 경영권 인수 추진", "이번 매각은 과거 경영권 거래와 별개다.", index=1)
        clusters = cluster_items([old, new])
        self.assertEqual(len(clusters), 2)
        self.assertEqual(material_event_facts([old]), {"status:observed"})
        self.assertIn("stage:ongoing", material_event_facts([new]))

    def test_saved_direct_stake_increase_does_not_assert_new_ultimate_control(self):
        row = deepcopy(self.fixture["direct_ownership_items"][0])
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        item = classify_item(NewsItem(**row), self.config)
        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual(item.deal_status, "process")
        self.assertEqual(item.control_effect, "unknown")
        self.assertEqual(item.event_type, "mna")
        facts = material_event_facts([item])
        self.assertNotIn("control:control_transfer", facts)
        self.assertNotIn("status:completed", facts)

    def test_internal_share_move_requires_explicit_continuing_control(self):
        title = "누리은행, 누리시스템 인도네시아 지분 95.1% 인수 추진"
        base = "인수가 완료되면 누리은행의 직접 지분율은 기존보다 확대돼 99.99%가 된다. "
        current = self.article(title, base + "이번 거래 후 최종 지배력은 누리금융지주에 유지된다.")
        self.assertEqual(current.control_effect, "internal_reorganization")
        self.assertEqual(current.event_type, "mna")
        self.assertEqual(current.deal_status, "process")
        self.assertNotIn("status:completed", material_event_facts([current]))
        for suffix in ("유지되지 않는다", "유지할지 미정이다", "유지 여부는 불확실하다"):
            uncertain = self.article(title, base + "최종 지배력은 누리금융지주에 " + suffix)
            self.assertEqual(uncertain.control_effect, "unknown", suffix)
        background = self.article(title, base + "지난해 다른 거래에서는 최종 지배력이 한빛금융지주에 유지됐다.")
        self.assertEqual(background.control_effect, "unknown")
        external = self.article("누리은행, 한빛시스템 지분 95.1% 인수 추진", "현재 지분을 보유하지 않은 누리은행이 외부 기업의 경영권을 인수한다.")
        self.assertEqual(external.control_effect, "control_transfer")
        controlling = self.article("누리은행, 한빛시스템 경영권 인수…지분 95.1% 취득", base)
        self.assertEqual(controlling.control_effect, "control_transfer")
        existing = self.article("누리은행, 한빛시스템 지분 40% 추가 취득 추진",
            "이미 자회사를 지배하는 누리은행의 직접 지분율은 기존 60%보다 확대돼 100%가 된다.")
        self.assertNotEqual(existing.control_effect, "control_transfer")
        self.assertNotIn("status:completed", material_event_facts([existing]))


if __name__ == "__main__":
    unittest.main()
