from __future__ import annotations

import json
import unittest
from collections import Counter

from newsclipper.event_history import history_event_id
from newsclipper.models import Briefing
from newsclipper.renderers import (
    DART_SECTION, MARKET_INSIGHT_SECTION, MINORITY_EQUITY_SECTION,
    TELEGRAM_GOVERNANCE_SECTION, TELEGRAM_MA_DOMESTIC_SECTION,
    TELEGRAM_MA_GLOBAL_SECTION, TELEGRAM_STARTUP_IPO_SECTION,
    filter_telegram_delivery_clusters, public_cluster_section,
    render_json, render_telegram, select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE, EVENT_MARKET_INSIGHT, EVENT_MINORITY_EQUITY,
    EVENT_MNA, EVENT_REVIEW, EVENT_STARTUP_FUNDING,
    GEO_CROSS_BORDER, GEO_DOMESTIC, GEO_FOREIGN, ROLE_FILING,
    ROLE_STATUS_UPDATE, ROLE_TRANSACTION,
)
from tests.test_aug05_editorial_redesign import AS_OF, _add_independent_coverage, _clusters, _manual


class September16SelectionPolicyTest(unittest.TestCase):
    def test_domestic_and_supporting_sections_can_exceed_former_caps_without_omissions(self):
        specs = (
            (5, EVENT_MNA, ROLE_TRANSACTION, "국내 경영권 인수", "naver_news", TELEGRAM_MA_DOMESTIC_SECTION),
            (4, EVENT_MINORITY_EQUITY, ROLE_TRANSACTION, "소수지분 투자", "naver_news", MINORITY_EQUITY_SECTION),
            (4, EVENT_MARKET_INSIGHT, "analysis", "국내 M&A 시장 분석", "naver_news", MARKET_INSIGHT_SECTION),
            (6, EVENT_STARTUP_FUNDING, ROLE_TRANSACTION, "10억원 시리즈 A 투자 유치", "naver_news", TELEGRAM_STARTUP_IPO_SECTION),
            (4, EVENT_GOVERNANCE, ROLE_STATUS_UPDATE, "최대주주 지분 변경 결정", "naver_news", TELEGRAM_GOVERNANCE_SECTION),
            (7, EVENT_MNA, ROLE_FILING, "타법인주식및출자증권취득결정", "dart", DART_SECTION),
            (2, EVENT_REVIEW, ROLE_TRANSACTION, "거래 사실 확인", "naver_news", "확인 필요"),
        )
        items = []
        expected = {}
        for count, kind, role, label, origin, section in specs:
            expected[section] = count
            for _ in range(count):
                index = len(items) + 1
                items.append(_manual(f"기업{index}, {label}", index=index,
                                     event_type=kind, story_role=role, origin=origin))
        clusters = _clusters(items)
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)
        self.assertEqual(len(selected), sum(expected.values()))
        self.assertEqual(diagnostics["selected_by_section"], expected)
        self.assertEqual(diagnostics["omitted_by_section"], {})
        self.assertEqual(diagnostics["exclusion_reason_counts"], {})
        briefing = Briefing(AS_OF, items, [], delivery_clusters=clusters,
                            display_event_ids=selected, source_statuses={"selection": diagnostics})
        telegram = render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        self.assertEqual({card["event_id"] for card in payload["delivery_cards"]}, set(selected))
        self.assertEqual(set(briefing.delivered_event_facts), set(selected))
        for item in items:
            self.assertEqual(telegram.count(f'href="{item.item.url}"'), 1)
        self.assertNotIn("분량 제한", telegram)
        self.assertNotIn("전체 기사 수 제한", telegram)

    def test_total_capacity_prioritizes_korea_linked_ma_over_higher_scored_sections(self):
        items = []
        for index in range(1, 53):
            if index <= 25:
                kind, geography, label = EVENT_MNA, GEO_DOMESTIC, "경영권 인수 계약 체결"
            elif index <= 37:
                kind, geography, label = EVENT_MNA, GEO_CROSS_BORDER, "해외 기업 경영권 인수 계약 체결"
            elif index <= 42:
                kind, geography, label = EVENT_MNA, GEO_FOREIGN, "2조원에 해외 기업 인수"
            else:
                kind, geography, label = EVENT_STARTUP_FUNDING, GEO_DOMESTIC, "10억원 시리즈 A 투자 유치"
            item = _manual(f"기업{index}, {label}", index=index, event_type=kind, geography=geography)
            item.score = 1 if index <= 37 else 1000 + index
            items.append(item)
        clusters = _clusters(items)
        for cluster in clusters:
            if cluster.representative.geography == GEO_FOREIGN:
                _add_independent_coverage(cluster)
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)
        ids = [history_event_id(cluster) for cluster in clusters]
        self.assertEqual(len(selected), 40)
        self.assertEqual(set(selected[:37]), set(ids[:37]))
        self.assertEqual(len(set(selected).intersection(ids[37:42])), 3)
        self.assertFalse(set(selected).intersection(ids[42:]))
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"overseas_cap": 2, "total_cap": 10})
        self.assertEqual(diagnostics["omitted_by_section"], {TELEGRAM_MA_GLOBAL_SECTION: 2, TELEGRAM_STARTUP_IPO_SECTION: 10})
        self.assertEqual(Counter(row["reason"] for row in diagnostics["excluded_events"]),
                         {"overseas_cap": 2, "total_cap": 10})
        self.assertEqual(set(selected).union(row["event_id"] for row in diagnostics["excluded_events"]), set(ids))

    def test_foreign_amount_eligibility_requires_coverage_and_selection_has_three_card_quota(self):
        items = [_manual(f"기업{index}, {amount} 인수", index=index,
                         event_type=EVENT_MNA, geography=GEO_FOREIGN)
                 for index, amount in enumerate(("1조원", "2조원", "3조원", "10억달러", "500억원"), 1)]
        clusters = [_add_independent_coverage(cluster) for cluster in _clusters(items)]
        retained = filter_telegram_delivery_clusters(clusters)
        self.assertEqual({history_event_id(cluster) for cluster in retained},
                         {history_event_id(cluster) for cluster in clusters[:4]})
        self.assertEqual(Counter(public_cluster_section(cluster) for cluster in retained),
                         {TELEGRAM_MA_GLOBAL_SECTION: 4})
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)
        self.assertEqual(len(selected), 3)
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"overseas_cap": 1})


if __name__ == "__main__":
    unittest.main()
