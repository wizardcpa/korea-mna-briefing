from __future__ import annotations

import json
from datetime import datetime, timezone
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster, funding_amount_review, _funding_amount_is_target
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import render_json, render_telegram, _telegram_display_title, _looks_like_company_name


NOW = datetime(2026, 9, 18, tzinfo=timezone.utc)


def funding(title, snippet="", index=1):
    return classify_item(NewsItem(title, f"https://example.com/funding/{index}",
        "example.com", NOW, snippet, "naver_news"), load_queries())


class September18PresentationTest(unittest.TestCase):
    def test_planned_round_keeps_upper_bound_and_action(self):
        # Exact source title and first sentence captured in the Sept 18 run.
        item = funding("[더벨]사이오닉에이아이, 최대 1000억 시리즈B 추진",
            "엔터프라이즈 인공지능(AI) 기업 사이오닉에이아이가 최대 1000억원 규모의 "
            "시리즈B 투자유치에 나섰다. 지난해 250억원 규모의 시리즈A 라운드를 "
            "마무리한 데 이어 1년여 만에 대규모 후속 자금 조달을 추진한다.")
        cluster = IssueCluster("funding-plan", item, [item])
        review = funding_amount_review(cluster)
        self.assertEqual({c['role'] for c in review['claims']}, {'round_target'})
        self.assertFalse(review['suppress_amount'], review)
        briefing = Briefing(NOW, [item], [], delivery_clusters=[cluster])
        text = render_telegram(briefing)
        self.assertIn("사이오닉에이아이, 최대 1000억 시리즈B 추진", text)
        self.assertNotIn("투자 규모 확인 필요", text)
        card = json.loads(render_json(briefing))['delivery_cards'][0]
        self.assertEqual(card['title_presentation']['source_title'], item.item.title)
        self.assertEqual(card['title_presentation']['changes'], ['display_cleanup'])

    def test_conflicting_targets_still_disclose_planned_status(self):
        rows = [funding(f"사이오닉에이아이, 최대 {amount}억 시리즈B 추진", index=i)
                for i, amount in enumerate((900, 1000), 1)]
        cluster = IssueCluster("funding-plan", rows[0], rows)
        self.assertTrue(funding_amount_review(cluster)['suppress_amount'])
        briefing = Briefing(NOW, rows, [], delivery_clusters=[cluster])
        text = render_telegram(briefing)
        self.assertIn("추진", text)
        self.assertIn("투자 규모 확인 필요", text)
        self.assertNotIn("900억", text)
        self.assertNotIn("1000억", text)
        shown = (briefing.delivered_event_facts or {}).get(history_event_id(cluster), [])
        self.assertFalse(any(f.startswith(('amount:', 'price:', 'funding-target:')) for f in shown))

    def test_completed_round_does_not_become_planned_due_to_business_plan(self):
        row = funding("벤처랩, 100억 시리즈B 투자 유치",
            "벤처랩은 100억원의 시리즈B 투자 유치에 성공했다. 해외 사업 확대를 추진한다.")
        review = funding_amount_review([row])
        self.assertTrue(review['claims'])
        self.assertEqual({c['role'] for c in review['claims']}, {'round_total'})

    def test_target_qualifier_belongs_to_its_amount_clause(self):
        self.assertTrue(_funding_amount_is_target("기업, 최대 ", " 시리즈B 투자유치 추진"))
        self.assertTrue(_funding_amount_is_target("기업, 시리즈B 투자유치 목표 ", "원"))
        self.assertTrue(_funding_amount_is_target("기업, 시리즈B ", " 투자유치에 나선다"))
        self.assertTrue(_funding_amount_is_target("기업, ", " 투자유치 속도낸다"))
        self.assertFalse(_funding_amount_is_target("기업, ", " 시리즈B 유치 완료…해외 사업 추진"))
        self.assertFalse(_funding_amount_is_target("기업, ", " 투자 유치 성공, 내년 IPO 추진"))
        self.assertFalse(_funding_amount_is_target("기업, 시리즈B ", " 유치 후 500억원 추가 투자유치 목표"))

    def test_completed_amount_and_next_target_have_distinct_roles(self):
        row = funding("벤처랩, 시리즈B 100억 유치 후 500억원 추가 투자유치 목표")
        claims = funding_amount_review([row])['claims']
        self.assertEqual({(c['value'], c['role']) for c in claims},
                         {('10000000000', 'round_total'), ('50000000000', 'round_target')})

    def test_cleanup_removes_only_known_brand_and_editorial_noise(self):
        source = "\ufeff홈플러스, 67개 대형마트·본사·온라인 '통매각' - 메디컬투데이"
        self.assertEqual(_telegram_display_title(source),
                         "홈플러스, 67개 대형마트·본사·온라인 '통매각'")
        self.assertEqual(_telegram_display_title("[IB탈탈털기] 기업 인수 분석 - 뉴스워커"), "기업 인수 분석")
        self.assertEqual(_telegram_display_title("(단독)NHN벅스 매각 재추진 무산"), "NHN벅스 매각 재추진 무산")
        self.assertEqual(_telegram_display_title("[세종메디칼 미스터리] 거래 분석 - 남은 쟁점"),
                         "[세종메디칼 미스터리] 거래 분석 - 남은 쟁점")

    def test_property_counts_and_headquarters_are_not_company_supplements(self):
        for value in ("본사", "19개점", "67점포", "12개매장"):
            with self.subTest(value=value):
                self.assertFalse(_looks_like_company_name(value))
        self.assertTrue(_looks_like_company_name("홈플러스"))


if __name__ == '__main__':
    unittest.main()
