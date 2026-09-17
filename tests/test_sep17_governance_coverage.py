from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, render_telegram, _has_named_current_governance_action
from newsclipper.taxonomy import EVENT_GOVERNANCE, EVENT_MNA, is_material_governance_analysis


AS_OF = datetime.fromisoformat("2026-09-17T08:10:00+09:00")


def saved_articles():
    rows = json.loads((Path(__file__).parent / "fixtures/sep17_governance_coverage.json").read_text(encoding="utf-8"))["items"]
    raw = []
    for row in rows:
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        raw.append(NewsItem(**row))
    canonical, _ = _coalesce_recent_canonical_items(raw)
    return [classify_item(item, load_queries()) for item in canonical]


class September17GovernanceCoverageTest(unittest.TestCase):
    def test_saved_hyundai_structure_analysis_is_public_without_media_whitelist_or_comma(self):
        items = [item for item in saved_articles() if "1313914" in item.item.url or "144520" in item.item.url]
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertEqual(item.event_type, EVENT_GOVERNANCE)
            self.assertEqual(item.story_role, "analysis")
            self.assertEqual(item.deal_status, "unknown")
            self.assertTrue(is_relevant(item.item, item))
            self.assertTrue(is_material_governance_analysis(item.item.title, item.item.raw_snippet, source="another-publisher.example"))
        clusters = cluster_items(items)
        self.assertEqual(filter_telegram_delivery_clusters(clusters), clusters)
        event_ids = [history_event_id(cluster) for cluster in clusters]
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=event_ids, as_of=AS_OF)
        self.assertEqual(set(gate.public_event_ids), set(event_ids), gate.review_entries)
        rendered = render_telegram(Briefing(AS_OF, items, [], delivery_clusters=clusters, display_event_ids=event_ids))
        self.assertIn("[지배구조·승계·제도]", rendered)
        self.assertNotIn("거래 종결", rendered)

    def test_saved_general_tax_advice_and_unconfirmed_meeting_stay_out(self):
        items = [item for item in saved_articles() if any(key in item.item.url for key in ("90377", "7184484", "548414"))]
        self.assertEqual(len(items), 3)
        self.assertEqual(filter_telegram_delivery_clusters(cluster_items(items)), [])
        for item in items:
            self.assertFalse(is_material_governance_analysis(item.item.title, item.item.raw_snippet))

    def test_saved_owner_trading_concern_does_not_become_a_new_control_purchase(self):
        item = next(item for item in saved_articles() if "2026091609032007180" in item.item.url)
        self.assertEqual((item.event_type, item.story_role), (EVENT_GOVERNANCE, "analysis"))
        self.assertEqual(item.deal_status, "unknown")
        self.assertEqual(item.control_effect, "unknown")
        self.assertTrue(is_relevant(item.item, item))
        self.assertTrue(filter_telegram_delivery_clusters(cluster_items([item])))

    def test_saved_enforcement_is_regulatory_governance_not_an_announced_acquisition(self):
        item = next(item for item in saved_articles() if "AKR20260916177700002" in item.item.url)
        self.assertEqual((item.event_type, item.story_role), (EVENT_GOVERNANCE, "regulatory"))
        self.assertEqual(item.deal_status, "unknown")
        self.assertEqual(item.control_effect, "unknown")
        self.assertTrue(is_relevant(item.item, item))
        self.assertTrue(filter_telegram_delivery_clusters(cluster_items([item])))

    def test_saved_kakao_capital_return_explains_reorganization_not_new_dunamu_sale(self):
        item = next(item for item in saved_articles() if "04746166645580776" in item.item.url)
        self.assertEqual((item.event_type, item.story_role), (EVENT_GOVERNANCE, "analysis"))
        self.assertEqual(item.deal_status, "unknown")
        self.assertTrue(is_relevant(item.item, item))
        self.assertTrue(filter_telegram_delivery_clusters(cluster_items([item])))

    def test_saved_hecto_investment_has_verified_korean_party_without_gate_bypass(self):
        item = next(item for item in saved_articles() if "헥토헬스, 노바웰스" in item.item.title)
        self.assertEqual(item.event_type, "minority_equity")
        self.assertEqual(item.geography, "domestic")
        self.assertTrue(is_relevant(item.item, item))
        clusters = cluster_items([item])
        ids = [history_event_id(cluster) for cluster in clusters]
        gate = run_pre_send_quality_gate(clusters, selected_event_ids=ids, as_of=AS_OF)
        self.assertEqual(gate.public_event_ids, ids, gate.review_entries)

    def test_generic_or_speculative_structure_is_not_promoted_by_publisher_or_badge(self):
        for title, snippet in (
            ("[기획] 기업 지배구조 개편 필요", "인적분할과 합병을 추진하는 기업이 많다."),
            ("[한화 승계구도] 김동선 독자노선 키우나? 지분 정리 가능성", ""),
            ("가람홀딩스 지배구조 개편 검토", "구체적인 인적분할 방안은 아직 확정되지 않았다."),
            ("금융지주 회장 회동…승계절차 논의", "구체적인 개선안은 확정되지 않았다."),
            ("가람홀딩스 지배구조 개편 사례", "2005년에 인적분할을 완료했다."),
        ):
            self.assertFalse(is_material_governance_analysis(title, snippet, source="thebell.co.kr"), title)

    def test_planned_or_denied_enforcement_does_not_fall_back_to_a_confirmed_deal(self):
        for suffix in ("고발 검토", "제재 예정", "고발 안 해"):
            title = "증선위, 공개매수 미공개정보 이용 " + suffix
            item = NewsItem(title, "https://example.com/enforcement", "example.com", AS_OF, "", "naver_news")
            classified = classify_item(item, load_queries())
            self.assertEqual(classified.event_type, EVENT_GOVERNANCE)
            self.assertEqual(classified.deal_status, "unknown")
            self.assertFalse(is_relevant(item, classified))
            self.assertFalse(filter_telegram_delivery_clusters(cluster_items([classified])))

    def test_actual_acquisition_milestone_wins_over_governance_rationale(self):
        item = NewsItem("가람홀딩스, 누리기업 경영권 인수 계약 체결…지배구조 개편", "https://example.com/deal",
                        "example.com", AS_OF, "누리기업 지분 100% 인수 계약을 체결했다.", "naver_news")
        classified = classify_item(item, load_queries())
        self.assertEqual(classified.event_type, EVENT_MNA)

    def test_general_succession_guidance_is_not_a_named_company_event(self):
        for title, snippet in (
            ("절세가인, 비상장주식 증여와 가업승계 골든타임", "일반 절세 칼럼으로 특정 회사의 경영권 변동은 없다."),
            ("세무길잡이, 비상장주식 증여와 가업승계 전략", "증여세 절세 방법을 설명하는 상담 콘텐츠다. 지분 10% 증여를 예로 들어 설명한다."),
            ("승계연구소, 비상장주식 증여로 가업승계 준비", "지분 증여와 상속세 절세 전략을 안내한다."),
        ):
            with self.subTest(title=title):
                item = NewsItem(title, "https://example.com/tax-guidance", "example.com", AS_OF, snippet, "naver_news")
                classified = classify_item(item, load_queries())
                self.assertFalse(is_material_governance_analysis(title, snippet))
                self.assertFalse(is_relevant(item, classified))
                self.assertFalse(_has_named_current_governance_action(classified))

    def test_actual_company_gift_remains_public_when_tax_planning_is_mentioned(self):
        title = "빙그레, 오너 2세에 지분 10% 증여…승계 구도 재편"
        snippet = "빙그레 최대주주가 오너 2세에게 지분 10%를 증여했다. 증여세 절세 전략도 거론된다."
        item = NewsItem(title, "https://example.com/company-gift", "example.com", AS_OF, snippet, "naver_news")
        classified = classify_item(item, load_queries())
        self.assertTrue(is_material_governance_analysis(title, snippet))
        self.assertTrue(is_relevant(item, classified))
        self.assertTrue(filter_telegram_delivery_clusters(cluster_items([classified])))

    def test_sector_roundup_and_editorial_badge_do_not_supply_company_identity(self):
        for title, snippet in (
            ("제약 오너 일가 지분 증여 잇따라…'저평가·세제개편'에 승계 속도",
             "일양·유나이티드 등 후계자 개인 최대주주로 종근당·국제약품은 사업회사 지분 이전…국내 전통 제약기업 창업주들의 고령화와 맞물려 올해 들어 승계 움직임이 한층 빨라졌다."),
            ("[MD포커스] 계열분리 속도 내는 신세계…정용진·정유경 ‘경영 구도’...",
             "주요 계열사 인사가 각 사업 방향에 맞춰 독립적으로 이뤄질 경우 양측의 경영 경계는 뚜렷해질 수 있다. 반면 기존 공통 조직과 인사 체계가 상당 부분 유지된다면..."),
        ):
            with self.subTest(title=title):
                item = NewsItem(title, "https://example.com/structure-outlook", "example.com", AS_OF, snippet, "naver_news")
                classified = classify_item(item, load_queries())
                self.assertFalse(is_material_governance_analysis(title, snippet))
                self.assertFalse(filter_telegram_delivery_clusters(cluster_items([classified])))


if __name__ == "__main__":
    unittest.main()
