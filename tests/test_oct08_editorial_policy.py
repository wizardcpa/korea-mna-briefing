"""Reader-facing editorial contract; synthetic boundary cases, not raw replay."""
from datetime import datetime, timedelta, timezone
import html
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import run_pipeline
from newsclipper.renderers import (
    filter_telegram_delivery_clusters, public_cluster_section,
    render_json, render_telegram, select_telegram_delivery_event_ids,
    _startup_investment_label, _telegram_material_update_extra,
)

NOW = datetime(2026, 10, 8, 0, tzinfo=timezone.utc)


def transaction(name, geography, *, amount="2조원", control="control_transfer", publishers=2):
    items = []
    for i in range(publishers):
        title = f"{name}홀딩스, {name}소재 {amount}에 인수 본계약 체결"
        metadata = {"companies": [name + "홀딩스", name + "소재"]}
        if geography in {"inbound", "outbound"}:
            metadata.update(buyer_country="KR" if geography == "outbound" else "US",
                            target_country="US" if geography == "outbound" else "KR")
        item = ClassifiedItem(NewsItem(title, f"https://publisher{i}.example/{name}", f"publisher{i}.example",
                                      NOW, metadata=metadata),
                              "확정 딜/공시", "기타", "높음", 80, title,
                              event_type="mna", deal_status="signed", control_effect=control,
                              geography=geography, story_role="transaction")
        items.append(item)
    return IssueCluster(name, items[0], items)


class October8EditorialPolicyTest(unittest.TestCase):
    def test_korean_transactions_precede_foreign_and_internal_reorganization(self):
        clusters = [transaction("해외", "foreign"), transaction("국내", "domestic", amount="30억원"),
                    transaction("유입", "inbound", amount="20억원"), transaction("진출", "outbound", amount="10억원"),
                    transaction("계열", "domestic", control="internal_reorganization")]
        briefing = Briefing(NOW, [i for c in clusters for i in c.items], [], delivery_clusters=clusters)
        text = html.unescape(render_telegram(briefing))
        sections = ["[국내 M&A]", "[한국 연계 M&A]", "[해외 주요 M&A]", "[기업재편]"]
        self.assertEqual([text.index(s) for s in sections], sorted(text.index(s) for s in sections))
        self.assertNotIn("M&A·기업재편", text)
        self.assertIn("유입소재", text)
        self.assertIn("진출소재", text)
        cards = json.loads(render_json(briefing))["delivery_cards"]
        self.assertEqual({c['public_section'] for c in cards}, {s[1:-1] for s in sections})

    def test_foreign_gate_requires_current_deal_value_and_multiple_publishers(self):
        major = transaction("메이저", "foreign")
        single = transaction("단독", "foreign", publishers=1)
        small = transaction("소형", "foreign", amount="500억원")
        translated_metric = transaction("평가", "foreign")
        for item in translated_metric.items:
            item.item.title = "평가홀딩스, 평가소재 인수…합산 매출 2조원"
        self.assertEqual(filter_telegram_delivery_clusters([major, single, small, translated_metric]), [major])

    def test_duplicate_queries_and_subdomains_are_not_independent_coverage(self):
        cluster = transaction("반복", "foreign")
        cluster.items[0].item.url = "https://www.publisher.co.kr/a"
        cluster.items[1].item.url = "https://m.publisher.co.kr/a?query=2"
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])
        cluster.items[1].item.url = "https://independent.co.kr/b"
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])

    def test_foreign_cap_is_reported_without_capping_domestic_or_cross_border(self):
        clusters = [transaction(f"세계{i}", "foreign") for i in range(5)]
        clusters += [transaction(f"한국{i}", "domestic", amount="10억원") for i in range(8)]
        clusters += [transaction("해외진출", "outbound", amount="5억원")]
        diagnostics = {}
        ids = select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)
        self.assertEqual(len(ids), 12)
        self.assertEqual(diagnostics['selected_by_section']['해외 주요 M&A'], 3)
        self.assertEqual(diagnostics['selected_by_section']['국내 M&A'], 8)
        self.assertEqual(diagnostics['selected_by_section']['한국 연계 M&A'], 1)
        self.assertEqual(diagnostics['exclusion_reason_counts'], {'overseas_cap': 2})
        self.assertEqual(diagnostics['overseas_limit'], 3)
        for cluster in clusters[5:]:
            self.assertIn(history_event_id(cluster), ids)
        briefing = Briefing(NOW, [i for c in clusters for i in c.items], [], delivery_clusters=clusters)
        self.assertIn("해외 주요 거래 3건 제한", render_telegram(briefing))

    def test_foreign_noncontrolling_investment_never_becomes_mna(self):
        cluster = transaction("지분", "foreign")
        for item in cluster.items:
            item.event_type = "minority_equity"
            item.control_effect = "non_control"
        self.assertEqual(public_cluster_section(cluster), "지분투자")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_pipeline_audit_counts_overseas_cap_as_editorial_exclusion(self):
        rows = []
        for name in ('알파', '베타', '감마', '델타', '엡실론'):
            cluster = transaction(name, 'foreign')
            for classified in cluster.items:
                classified.item.metadata.update(buyer_country='US', target_country='US')
                rows.append(classified.item)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return NOW.astimezone(tz)
        with tempfile.TemporaryDirectory() as tmp, patch('newsclipper.pipeline.sample_items', return_value=rows), patch('newsclipper.pipeline.datetime', Clock), patch('urllib.request.urlopen', side_effect=AssertionError('offline')):
            briefing, outputs = run_pipeline('sample', Path(tmp))
            selection = briefing.source_statuses['selection']
            self.assertEqual(selection['exclusion_reason_counts'], {'overseas_cap': 2})
            audit = json.loads(outputs['collection_audit'].read_text())
            self.assertEqual(briefing.source_statuses['preflight']['telegram_section_policy_excluded_count'], 2)
            self.assertEqual(briefing.source_statuses['preflight']['telegram_post_quality_visibility_excluded_count'], 0)
            exclusions = [row for row in audit['events'] if row.get('exclusion_reason') == 'overseas_cap']
            self.assertTrue(exclusions)
            self.assertTrue(all(row['outcome'] == 'section_or_total_policy_excluded' for row in exclusions))

    def test_bridge_headline_beats_historical_series_a(self):
        for spelling in ("브릿지", "브리지"):
            item = classify_item(NewsItem(f"빅크, {spelling} 투자 유치…미디어 사업 확대",
                "https://example.com/bigc", "example.com", NOW,
                "빅크는 지난해 시리즈 A 투자유치를 마쳤다."), load_queries())
            self.assertEqual(_startup_investment_label(item), "브리지")

    def test_bridge_in_investor_name_is_not_a_round(self):
        for investor in ("스톤브릿지", "Bridgewater", "브리지벤처스"):
            item = classify_item(NewsItem(f"루미노랩, {investor}로부터 시리즈 A 투자 유치",
                "https://example.com/funding", "example.com", NOW), load_queries())
            self.assertEqual(_startup_investment_label(item), "시리즈 A")

    def test_quality_review_country_omission_is_honored_in_heading(self):
        cluster = transaction("미확인", "domestic")
        cluster.items[0].item.metadata['_publication_geography'] = 'unknown'
        self.assertEqual(public_cluster_section(cluster), 'M&A · 지역 확인 중')

    def test_generic_raise_cannot_inherit_investors_other_portfolio_round(self):
        item = classify_item(NewsItem("네온랩, 신규 투자 유치",
            "https://example.com/raise", "example.com", NOW,
            "참여 투자자는 작년 타사 미래랩의 시리즈 B 투자에 참여했다."), load_queries())
        self.assertEqual(_startup_investment_label(item), "투자유치")

    def test_preferred_bidder_recap_is_not_followup_after_signed_contract(self):
        primary = classify_item(NewsItem("예보, OK금융그룹과 예별손보 매각 본계약 체결",
            "https://example.com/signed", "example.com", NOW), load_queries())
        old = classify_item(NewsItem("예별손보 매각, OK금융그룹 우선협상대상자 선정",
            "https://example.com/old", "example.com", NOW - timedelta(days=1)), load_queries())
        self.assertIsNone(_telegram_material_update_extra(primary, [old], {"status:preferred-bidder"}))
        completion = classify_item(NewsItem("예보, OK금융그룹에 예별손보 매각 완료",
            "https://example.com/completed", "example.com", NOW), load_queries())
        self.assertIs(_telegram_material_update_extra(primary, [completion], {"status:completed"}), completion)


if __name__ == "__main__":
    unittest.main()
