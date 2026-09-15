from __future__ import annotations

import unittest
from datetime import datetime, timezone, timedelta

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import headline_reported_transaction_target
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import canonical_company_name, cluster_items, issue_debug
from newsclipper.models import NewsItem


class September15IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet="", index=0):
        return classify_item(NewsItem(
            title, f"https://example.org/sep15/{index}", "example.org",
            datetime(2026, 9, 15, 8, tzinfo=timezone(timedelta(hours=9))),
            snippet, "naver_news",
        ), self.queries)

    def test_timeworld_legal_short_and_spaced_names_form_one_sale(self):
        rows = [self.article(title, index=i) for i, title in enumerate([
            "한화갤러리아 타임월드 지분매각 추진…누가 주인 되나",
            "직원설명회도 개최…한화갤러리아타임월드 매각 힘받나",
            "갤러리아타임월드 매각 검토 '수면 위'... 대전 유통시장 재편 가능성",
            "한화 품 떠나나…갤러리아타임월드 지분 매각 검토",
        ])]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), "event:ownership-transfer:갤러리아타임월드")
        self.assertNotEqual(canonical_company_name("한화갤러리아"), canonical_company_name("타임월드"))

    def test_target_sale_restructure_joins_buyer_restart_without_losing_sources(self):
        titles = [
            "SK스토아 인수 재신청한 라포랩스…연내 성사될까",
            "적자 지속 라포랩스, SK스토아 인수 재도전…'재무구조 개선'이 관건",
            "SK그룹 리밸런싱 멈추지 않았다…SK스토아 매각 구조 바꿔 재도전",
            "라포랩스, SK스토아 인수 재도전…자금조달 그대로, SKT 지분 남긴다",
            "SK스토아 인수 조건 손본 '퀸잇' 라포랩스 … 이번엔 품을까",
        ]
        rows = [self.article(title, index=i) for i, title in enumerate(titles)]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 5)
        other_target = self.article("라포랩스, 네온리테일 인수 재도전", index=6)
        other_asset = self.article("SK스토아 부산 건물 매각 추진", index=7)
        self.assertEqual(len(cluster_items([*rows, other_target, other_asset])), 3)

    def test_operator_share_sale_does_not_merge_with_property_sale_or_other_store(self):
        rows = [self.article(title, index=i) for i, title in enumerate([
            "갤러리아타임월드 지분 매각 추진",
            "타임월드 토지와 건물 매각 후 재임차 추진",
            "한화갤러리아 광교점 매각 추진",
        ])]
        self.assertEqual(len(cluster_items(rows)), 3)

    def test_same_owner_different_named_property_remains_separate(self):
        rows = [self.article("네온홀딩스 부산 건물 매각 추진", index=1), self.article("네온홀딩스 서울 건물 매각 추진", index=2)]
        self.assertEqual(len(cluster_items(rows)), 2)

    def test_historical_property_snippet_does_not_change_current_share_sale(self):
        item = self.article("갤러리아타임월드 지분 매각 검토", "2021년 타임월드 토지와 건물 매각 후 재임차를 추진했다.")
        self.assertEqual(history_event_id(cluster_items([item])[0]), "event:ownership-transfer:갤러리아타임월드")

    def test_audit_and_reaction_subject_survives_price_and_legal_modifiers(self):
        titles = [
            "감사원 “尹 정부, YTN 민영화 부당 개입… 헐값 매각은 아냐”",
            '감사원 "YTN 전량매각에 방통위·산업부 개입...저가 매각은 아냐"',
            "감사원 “YTN 통매각, 이동관 부당 개입”… 범여권 “매각 취소를”",
            '조국혁신당 "YTN 불법 매각 즉시 취소하고 바로 잡아야"',
        ]
        rows = [self.article(title, index=i) for i, title in enumerate(titles)]
        for row in rows:
            self.assertEqual(headline_reported_transaction_target(row.item.title), "YTN")
            self.assertEqual(row.item.metadata["transaction_party_roles"]["target"], ["YTN"])
            self.assertFalse({"헐값", "저가", "불법", "감사원"}.intersection(row.item.metadata.get("companies", [])))
        self.assertEqual(len(cluster_items(rows)), 1)
        self.assertEqual(history_event_id(cluster_items(rows)[0]), "event:ownership-transfer:ytn")

    def test_other_audited_company_cannot_share_a_price_modifier_identity(self):
        rows = [self.article(f'감사원 “{name} 민영화 부당 개입… 헐값 매각은 아냐”', index=i) for i, name in enumerate(["YTN", "알파방송"])]
        self.assertEqual(len(cluster_items(rows)), 2)
        self.assertEqual({history_event_id(c) for c in cluster_items(rows)}, {"event:ownership-transfer:ytn", "event:ownership-transfer:알파방송"})

    def test_modifier_only_statement_does_not_manufacture_target(self):
        for word in ["헐값", "저가", "불법", "특혜"]:
            row = self.article(f'감사원 “{word} 매각 여부 확인”')
            self.assertEqual(canonical_company_name(word), "")
            self.assertTrue(history_event_id(cluster_items([row])[0]).startswith("event:article:"))

    def test_omitted_target_can_use_one_direct_statement_by_headline_buyer(self):
        pairs = [
            ("국민銀, 베트남 대형 민간은행 지분 인수 검토",
             "KB국민은행이 베트남 테크콤뱅크 지분 인수를 검토한다.",
             "KB국민은행, 베트남 테크콤뱅크 지분 인수 추진"),
            ("NH투증, 인도 증권사 지분 투자",
             "NH투자증권이 인도 Choice 증권사 지분에 투자했다.",
             "NH투자증권, 인도 초이스증권 전략적 투자"),
        ]
        for short_title, snippet, named_title in pairs:
            with self.subTest(title=short_title):
                rows = [self.article(short_title, snippet, 1), self.article(named_title, index=2)]
                clusters = cluster_items(rows)
                self.assertEqual(len(clusters), 1)
                self.assertEqual(len(clusters[0].items), 2)
                self.assertNotIn("민간은행", history_event_id(clusters[0]))

    def test_direct_snippet_cannot_override_different_current_target_or_historical_scope(self):
        cases = [
            ("태광산업, 넥스플렉스 인수 검토", "태광산업이 예별손보 지분 인수를 검토한다.", "예별손보매각"),
            ("국민銀, 베트남 대형 민간은행 지분 인수 검토", "지난 2023년 KB국민은행이 베트남 테크콤뱅크 지분 인수를 검토했다.", "kb국민은행테크콤뱅크"),
            ("NH투증, 해외 지분투자 포트폴리오 확대", "과거 NH투자증권이 인도 Choice 증권사 지분에 투자했다.", "nh투자증권초이스증권"),
        ]
        for title, snippet, forbidden_alias in cases:
            with self.subTest(title=title):
                self.assertNotIn(forbidden_alias, issue_debug(self.article(title, snippet))["aliases"])

    def test_family_reaction_to_named_sellers_share_sale_does_not_invent_other_actor(self):
        rows = [
            self.article('한미 차남 임종훈 "어머님, 누님과 함께 할 것"',
                "임종훈 한미사이언스 지분 매각 후 경영권 분쟁 구도가 바뀌었다.", 1),
            self.article('한미 임종훈, "어머니와 누나 뜻 따라가겠다"…제3자에 지분 매각',
                "임종훈이 한미사이언스 지분을 제3자에 매각했다.", 2),
        ]
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertNotIn("신동국", history_event_id(clusters[0]))
        self.assertFalse({"제3자에", "어머니", "누나"}.intersection(rows[1].item.metadata["companies"]))

    def test_reporting_agencies_are_not_companies_but_state_owned_company_remains(self):
        row = self.article('감사원 "YTN 전량매각에 방통위·산업부 개입...저가 매각은 아냐"',
            "한전KDN이 보유한 YTN 지분 매각을 조사했다. 공수처가 수사한다.")
        agencies = {"감사원", "산업부", "방통위", "방미통위", "공수처"}
        self.assertFalse(agencies.intersection(row.item.metadata["companies"]))
        self.assertFalse(agencies.intersection(issue_debug(row)["canonical_entities"]))
        self.assertNotEqual(canonical_company_name("한전KDN"), "")
        self.assertNotEqual(canonical_company_name("부산산업"), "")

    def test_desired_sale_price_does_not_create_a_company_named_hope(self):
        row = self.article("버거킹, 맘스터치 희망 매각가 1조? 사모펀드와 버거 '불편한 함수'")
        self.assertNotIn("희망", row.item.metadata["companies"])
        self.assertNotIn("희망", issue_debug(row)["canonical_entities"])

    def test_financing_preserves_target_instead_of_first_two_named_actors(self):
        rows = [
            self.article("태광산업 이탈로 넥스플렉스 인수 자금 공백… MBK, 부산EP에 재출자 가능성 거론", "향후 부산EP의 자금조달 상황과 인수금융 조건에 따라 MBK파트너스의 역할이 결정될 전망이다.", 1),
            self.article("MBK파트너스, 넥스플렉스 인수금융 지원 검토", index=2),
        ]
        self.assertEqual(len(cluster_items(rows)), 1)
        for row in rows:
            self.assertEqual(history_event_id(cluster_items([row])[0]), "event:ownership-transfer:넥스플렉스")
            self.assertIn("넥스플렉스", issue_debug(row)["key"])
        other = self.article("MBK파트너스, 네온테크 인수금융 지원 검토", index=3)
        self.assertEqual(len(cluster_items([*rows, other])), 2)

    def test_background_alias_cannot_overwrite_named_headline_event(self):
        broad = self.article("[Invest]M&A마다 등판한 태광산업, '현금 풀라' 주주 압박에 셈법 복잡", "애경산업과 동성제약에 투자한 데 이어 케이조선과 넥스플렉스 인수전에도 이름을 올렸다. 그룹 차원에서 이지스자산운용과 KDB생명, 예별손해보험 등 금융사 매물도 잇따라 검토했다.", 1)
        nex = self.article("태광 빠진 넥스플렉스 매각, 새 SI 찾기 전 '브릿지' 카드 부상", "태광산업의 이탈로 넥스플렉스 매각 과정에서 브릿지 파이낸싱이 대안으로 거론된다.", 2)
        self.assertNotIn("예별손보매각", issue_debug(broad)["aliases"])
        for cluster in cluster_items([broad, nex]):
            if nex in cluster.items:
                self.assertNotIn("예별손보", history_event_id(cluster))
        actual = self.article("예별손보 매각 본입찰 4파전", index=3)
        self.assertIn("예별손보매각", issue_debug(actual)["aliases"])
        self.assertFalse(any(nex in c.items and actual in c.items for c in cluster_items([nex, broad, actual])))


if __name__ == "__main__":
    unittest.main()
