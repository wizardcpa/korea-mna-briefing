from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.company_extractor import attach_companies, clean_company_candidate
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import canonical_company_name, cluster_items, funding_amount_review, issue_key
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate


AS_OF = datetime(2026, 9, 9, 8, 10, tzinfo=timezone(timedelta(hours=9)))


def article(title: str, index: int = 0, *, event_type: str = "startup_funding", days: int = 0, snippet: str = "", geography: str = "domestic") -> ClassifiedItem:
    news = NewsItem(
        title=title,
        url=f"https://example.com/sep09-identity-{index}",
        source="example.com",
        published_at=AS_OF - timedelta(hours=1, days=days),
        raw_snippet=snippet or title,
        origin="naver_news",
    )
    attach_companies(news)
    return ClassifiedItem(
        item=news,
        stage="VC/스타트업 투자" if event_type == "startup_funding" else "전략적 투자" if event_type == "minority_equity" else "진행 중 딜/매각설",
        event_type=event_type,
        deal_status="announced",
        control_effect="unknown",
        story_role="transaction",
        geography=geography,
        sector="기타",
        confidence="보통",
        score=60,
        summary=title,
    )


class September09IdentityQualityTest(unittest.TestCase):
    def test_mistral_korean_and_latin_aliases_are_exact(self) -> None:
        for name in ("미스트랄", "미스트랄AI", "미스트랄 AI", "Mistral AI"):
            with self.subTest(name=name):
                self.assertEqual(canonical_company_name(name), "미스트랄ai")
        self.assertNotEqual(canonical_company_name("미스트랄바이오"), "미스트랄ai")

    def test_recipient_wins_over_investor_and_comparative_brand(self) -> None:
        titles = (
            "삼성전자, 유럽의 오픈AI '미스트랄AI'에 4.3조 투자 유치 주도",
            '프랑스 미스트랄AI "삼성전자 주도로 30억 유로 투자 유치"',
            "삼성전자 손잡은 미스트랄AI, 4.7조 투자 유치",
            "AI기업 미스트랄, 30억유로 투자 유치…삼성전자 주도",
            "삼성전자가 택한 유럽 AI 주권…미스트랄, 30억 유로 시리즈 D 유치",
        )
        for index, title in enumerate(titles):
            with self.subTest(title=title):
                self.assertEqual(issue_key(article(title, index)), "funding:미스트랄ai")

    def test_generic_investor_led_recipient_is_not_a_mistral_override(self) -> None:
        item = article("오름벤처스, '네온랩스'에 120억 투자 유치 주도")
        self.assertEqual(issue_key(item), "funding:네온랩스")

    def test_prose_does_not_become_company(self) -> None:
        for value in ("대규모", "앞두고", "주도", "주도로", "잠재"):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), "")
                self.assertEqual(canonical_company_name(value), "")
        self.assertEqual(clean_company_candidate("내재화..미스트랄"), "미스트랄")

    def test_round_and_investor_views_form_one_preflight_card(self) -> None:
        rows = [
            article("삼성전자가 택한 유럽 AI 주권…미스트랄, 30억 유로 시리즈 D 유치", 1),
            article("삼성전자, 유럽의 오픈AI '미스트랄AI'에 4.3조 투자 유치 주도", 2),
            article("삼성전자 손잡은 미스트랄AI, 4.7조 투자 유치", 3),
            article("삼성전자, 반도체 AI 내재화..미스트랄에 지분 투자", 4, event_type="minority_equity"),
            article("삼성전자, 미스트랄 AI와 반도체 특화 AI 공동개발…지분 투자도 단행", 5, event_type="minority_equity"),
        ]
        result = run_daily_preflight(rows)
        self.assertEqual(len(result.clusters), 1, result.diagnostics)
        self.assertEqual(len(result.clusters[0].items), 5)
        self.assertEqual(history_event_id(result.clusters[0]), "event:funding:미스트랄ai:round:series-d")
        self.assertEqual(result.clusters[0].representative.event_type, "startup_funding")

    def test_different_rounds_do_not_merge(self) -> None:
        rows = [article("미스트랄AI, 100억 시리즈 C 투자 유치", 1), article("미스트랄, 200억 시리즈 D 투자 유치", 2)]
        self.assertEqual(len(run_daily_preflight(rows).clusters), 2)

    def test_distant_raises_do_not_merge_in_identity(self) -> None:
        rows = [article("미스트랄AI, 100억 투자 유치", 1, days=10), article("미스트랄, 100억 투자 유치", 2)]
        self.assertEqual(len(cluster_items(rows)), 2)

    def test_unrelated_target_or_secondary_purchase_stays_separate(self) -> None:
        rows = [
            article("삼성전자 주도 미스트랄, 30억 유로 시리즈 D 투자 유치", 1),
            article("삼성전자, 네온랩스에 지분 투자", 2, event_type="minority_equity"),
            article("삼성전자, 미스트랄AI 기존 주주 구주 지분 인수", 3, event_type="minority_equity"),
        ]
        self.assertEqual(len(cluster_items(rows)), 3)

    def test_one_verified_round_can_publish_without_disputed_amounts(self) -> None:
        rows = [article("미스트랄, 4.7조 시리즈 D 투자 유치", 1), article("미스트랄AI, 4.3조 시리즈 D 투자 유치", 2)]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        result = run_pre_send_quality_gate(clusters, selected_event_ids=[history_event_id(clusters[0])], as_of=AS_OF)
        self.assertEqual(result.public_event_ids, [history_event_id(clusters[0])])
        self.assertFalse(result.review_entries)
        self.assertEqual(len(result.field_reviews), 1)
        self.assertFalse(any(fact.startswith("amount:") for fact in material_event_facts(clusters[0])))
        review = funding_amount_review(clusters[0])
        self.assertEqual(review["value_unit"], "currency_base_unit")
        self.assertEqual({int(claim["value"]) for claim in review["claims"]}, {4700000000000, 4300000000000})

    def test_without_a_verified_round_conflicting_amounts_stay_held(self) -> None:
        rows = [article("미스트랄, 4.7조 투자 유치", 1), article("미스트랄AI, 4.3조 투자 유치", 2)]
        self.assertFalse(funding_amount_review(rows)["safe_to_publish_without_amount"])
        clusters = cluster_items(rows)
        result = run_pre_send_quality_gate(clusters, selected_event_ids=[history_event_id(cluster) for cluster in clusters], as_of=AS_OF)
        self.assertFalse(result.public_event_ids)
        self.assertTrue(any("conflicting_funding_amounts" in entry.reason_codes for entry in result.review_entries))

    def test_bridge_financing_cannot_merge_with_original_round(self) -> None:
        rows = [article("미스트랄, 100억 시리즈 D 투자 유치", 1), article("미스트랄AI, 20억 후속 투자 유치", 2)]
        self.assertEqual(len(cluster_items(rows)), 2)


if __name__ == "__main__":
    unittest.main()
