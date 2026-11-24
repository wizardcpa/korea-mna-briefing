from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    material_event_facts,
)
from newsclipper.issues import (
    IssueCluster,
    cluster_items,
    event_representative_sort_key,
    issue_key,
)
from newsclipper.item_quality import representative_sort_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import (
    _headline_transaction_values,
    filter_telegram_delivery_clusters,
    render_json,
    render_telegram,
    select_telegram_delivery_event_ids,
)
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_IPO,
    EVENT_STARTUP_FUNDING,
    GEO_DOMESTIC,
    GEO_FOREIGN,
)


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    index: int,
    snippet: str | None = None,
    metadata: dict | None = None,
):
    item = NewsItem(
        title=title,
        url=f"https://example.com/july30-{index}",
        source="example.com",
        published_at=datetime(2026, 7, 30, 7, tzinfo=KST)
        + timedelta(minutes=index),
        raw_snippet=snippet if snippet is not None else title,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


def _corroborated(item):
    supporting = copy.deepcopy(item)
    supporting.item.url = supporting.item.url.replace("example.com", "second-publisher.test")
    supporting.item.source = "second-publisher.test"
    return [item, supporting]


def _briefing(items):
    return Briefing(
        generated_at=datetime(2026, 7, 29, 23, tzinfo=timezone.utc),
        items=list(items),
        top_items=[],
    )


class July30PublicSectionsTest(unittest.TestCase):
    def test_today_geography_examples_use_transaction_parties(self) -> None:
        cases = [
            (
                "사이에라, 10억달러에 오아시스 시큐리티 인수",
                GEO_FOREIGN,
            ),
            (
                "해시키, MAS 인가 에이펙스 인수 추진",
                GEO_FOREIGN,
            ),
            (
                "구다이글로벌, 토리든 소수지분 투자 추진",
                GEO_DOMESTIC,
            ),
            (
                "골프존홀딩스 지분 3% 쥔 美 터톤캐피탈, 공개매수 제동",
                GEO_DOMESTIC,
            ),
        ]
        for index, (title, expected) in enumerate(cases, 100):
            classified = _classified(title, index=index)
            with self.subTest(title=title):
                self.assertEqual(classified.geography, expected)

    def test_three_ma_sections_and_foreign_materiality_gate(self) -> None:
        domestic = _classified(
            "CJ제일제당, 전분당 사업 매각 추진",
            index=1,
        )
        korea_linked = _classified(
            "SK텔레콤, 싱가포르 브리지 데이터센터 인수전 참여",
            index=2,
        )
        foreign_major = _classified(
            "사이에라, 10억달러에 오아시스 시큐리티 인수",
            index=3,
        )
        foreign_undisclosed = _classified(
            "해시키, 에이펙스 인수 추진",
            index=4,
        )

        self.assertEqual(domestic.geography, GEO_DOMESTIC)
        self.assertEqual(foreign_major.geography, GEO_FOREIGN)
        self.assertEqual(foreign_undisclosed.geography, GEO_FOREIGN)

        text = render_telegram(
            _briefing(
                [
                    domestic,
                    korea_linked,
                    *_corroborated(foreign_major),
                    foreign_undisclosed,
                ]
            )
        )

        self.assertEqual(text.count("<b>[국내 M&amp;A]</b>"), 1)
        self.assertEqual(text.count("<b>[한국 연계 M&amp;A]</b>"), 1)
        self.assertEqual(text.count("<b>[해외 주요 M&amp;A]</b>"), 1)
        self.assertNotIn("해외·크로스보더 M&amp;A", text)
        self.assertIn("사이에라", text)
        self.assertNotIn("해시키", text)

    def test_market_recheck_applies_foreign_materiality_and_corroboration(self) -> None:
        for price, publishers, expected in (("9억달러", 2, False), ("10억달러", 1, False), ("10억달러", 2, True)):
            with self.subTest(price=price, publishers=publishers):
                item = _classified(f"헤론테크, 다이아소프트 {price}에 인수", index=20)
                cluster, = cluster_items(_corroborated(item) if publishers == 2 else [item])
                # A dollar-only card with no won amount, Korean party or Korean
                # context already faces the overseas threshold while unlocated.
                self.assertEqual(bool(filter_telegram_delivery_clusters([cluster])), expected)
                market = {"market": "overseas", "foreign_only": True, "korea_link": False}
                cluster.representative.item.metadata["_publication_target_market"] = market
                self.assertEqual(bool(filter_telegram_delivery_clusters([cluster])), expected)
                market.update(foreign_only=False, korea_link=True)
                self.assertEqual(len(filter_telegram_delivery_clusters([cluster])), 1)

    def test_foreign_threshold_uses_current_headline_only(self) -> None:
        at_threshold = _classified(
            "사이에라, 10억달러에 오아시스 시큐리티 인수",
            index=10,
        )
        below_threshold = _classified(
            "사이에라, 9억달러에 오아시스 시큐리티 인수",
            index=11,
        )
        stale_large_snippet = _classified(
            "해시키, 9억달러에 에이펙스 인수",
            index=12,
            snippet="과거 다른 거래는 20억달러 규모로 종결됐다.",
        )
        large_valuation_small_price = _classified(
            "해시키, 기업가치 20억달러 에이펙스 5억달러에 인수",
            index=14,
        )
        labeled_large_valuation_small_price = _classified(
            "해시키, 기업가치 20억달러 에이펙스 인수…인수가 5억달러",
            index=15,
        )

        self.assertIn("사이에라", render_telegram(_briefing(_corroborated(at_threshold))))
        self.assertNotIn(
            "사이에라",
            render_telegram(_briefing(_corroborated(below_threshold))),
        )
        self.assertNotIn(
            "해시키",
            render_telegram(_briefing(_corroborated(stale_large_snippet))),
        )
        self.assertNotIn(
            "해시키",
            render_telegram(_briefing(_corroborated(large_valuation_small_price))),
        )
        self.assertNotIn(
            "해시키",
            render_telegram(
                _briefing(_corroborated(labeled_large_valuation_small_price))
            ),
        )

    def test_each_amount_keeps_its_own_semantic_scope(self) -> None:
        valuation_above_price_below = (
            "사이에라, 기업가치가 업계 추산 기준으로 무려 20억달러에 "
            "달하는 오아시스를 5억달러에 인수"
        )
        valuation_and_major_price = (
            "사이에라, 기업가치 20억달러 오아시스를 15억달러에 인수"
        )

        self.assertEqual(
            _headline_transaction_values(valuation_above_price_below),
            (0.0, 500_000_000.0),
        )
        self.assertEqual(
            _headline_transaction_values(valuation_and_major_price),
            (0.0, 1_500_000_000.0),
        )

        below = _classified(
            valuation_above_price_below,
            index=16,
        )
        major = _classified(
            valuation_and_major_price,
            index=17,
        )
        self.assertNotIn(
            "사이에라",
            render_telegram(_briefing(_corroborated(below))),
        )
        self.assertIn(
            "사이에라",
            render_telegram(_briefing(_corroborated(major))),
        )

    def test_eligible_foreign_deals_are_retained_for_audit_but_only_three_are_selected(self) -> None:
        foreign_deals = [
            _classified(
                f"{buyer}, {amount}억달러에 {target} 인수",
                index=150 + index,
                metadata={
                    "companies": [buyer, target],
                    "geography": "foreign",
                },
            )
            for index, (buyer, target, amount) in enumerate(
                (
                    ("알파원", "베타원", 10),
                    ("알파투", "베타투", 20),
                    ("알파쓰리", "베타쓰리", 30),
                    ("알파포", "베타포", 40),
                )
            )
        ]

        retained = filter_telegram_delivery_clusters(
            cluster_items([source for item in foreign_deals for source in _corroborated(item)])
        )
        retained_titles = {
            cluster.representative.item.title for cluster in retained
        }

        self.assertEqual(len(retained), 4)
        diagnostics = {}
        selected = select_telegram_delivery_event_ids(retained, selection_diagnostics=diagnostics)
        self.assertEqual(len(selected), 3)
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"overseas_cap": 1})
        self.assertIn(
            "알파원, 10억달러에 베타원 인수",
            retained_titles,
        )
        self.assertIn(
            "알파투, 20억달러에 베타투 인수",
            retained_titles,
        )

    def test_unresolved_transaction_is_not_guessed_as_domestic(self) -> None:
        unresolved = _classified(
            "알파홀딩스, 베타솔루션 인수 계약 체결",
            index=13,
            metadata={"companies": ["알파홀딩스", "베타솔루션"]},
        )
        self.assertEqual(unresolved.geography, "unknown")

        text = render_telegram(_briefing([unresolved]))

        self.assertIn("알파홀딩스", text)
        self.assertIn("<b>[M&amp;A · 지역 확인 중]</b>", text)
        self.assertNotIn("<b>[국내 M&amp;A]</b>", text)

    def test_policy_filter_precedes_history_and_renderer_assertion(self) -> None:
        domestic = _classified(
            "CJ제일제당, 전분당 사업 매각 추진",
            index=20,
        )
        foreign_small = _classified(
            "해시키, 9억달러에 에이펙스 인수",
            index=21,
        )
        all_clusters = cluster_items([domestic, foreign_small])
        eligible = filter_telegram_delivery_clusters(all_clusters)

        with tempfile.TemporaryDirectory() as temp_dir:
            display_ids, statuses, facts = evaluate_event_history(
                [domestic, foreign_small],
                Path(temp_dir) / "events.json",
                clusters=eligible,
                as_of=datetime(2026, 7, 30, 8, tzinfo=KST),
            )
        briefing = _briefing([domestic, foreign_small])
        briefing.delivery_clusters = all_clusters
        briefing.display_event_ids = display_ids
        briefing.event_statuses = statuses
        briefing.event_facts = facts

        text = render_telegram(briefing)

        self.assertIn("CJ제일제당", text)
        self.assertNotIn("해시키", text)

    def test_renderer_preserves_history_representative_for_article_ids(self) -> None:
        earlier_high_quality = _classified(
            "1조원 매각 추진",
            index=307,
            metadata={"geography": "domestic"},
        )
        later_milestone = _classified(
            "매각 우선협상대상자 선정",
            index=308,
            metadata={"geography": "domestic"},
        )
        members = [earlier_high_quality, later_milestone]
        self.assertIs(
            max(members, key=representative_sort_key),
            earlier_high_quality,
        )
        self.assertIs(
            max(members, key=event_representative_sort_key),
            later_milestone,
        )

        cluster = IssueCluster(
            key="synthetic-article-fallback",
            representative=later_milestone,
            items=members,
        )
        event_id = history_event_id(cluster)
        self.assertTrue(event_id.startswith("event:article:"))
        briefing = _briefing(members)
        briefing.delivery_clusters = [cluster]
        briefing.display_event_ids = [event_id]

        text = render_telegram(briefing)

        self.assertIn("우선협상대상자", text)

    def test_startup_and_ipo_share_public_section_but_keep_taxonomy(self) -> None:
        funding = _classified(
            "엠아이디, 157억원 시리즈A 투자 유치",
            index=30,
        )
        ipo = _classified(
            "에버온, 코스닥 상장예비심사 신청",
            index=31,
        )
        self.assertEqual(funding.event_type, EVENT_STARTUP_FUNDING)
        self.assertEqual(ipo.event_type, EVENT_IPO)

        briefing = _briefing([funding, ipo])
        text = render_telegram(briefing)
        payload = json.loads(render_json(briefing))

        self.assertEqual(text.count("<b>[스타트업·IPO]</b>"), 1)
        self.assertNotIn("<b>[스타트업 자금조달]</b>", text)
        self.assertNotIn("<b>[IPO·자본시장]</b>", text)
        self.assertIn(funding.item.title, text)
        self.assertIn(ipo.item.title, text)
        self.assertEqual(
            {card["display_section"] for card in payload["delivery_cards"]},
            {"스타트업 자금조달", "IPO·자본시장"},
        )
        self.assertEqual(
            {card["public_section"] for card in payload["delivery_cards"]},
            {"스타트업·IPO"},
        )


class July30GovernanceAndQualityTest(unittest.TestCase):
    def test_confirmed_law_and_company_actions_are_kept(self) -> None:
        cases = [
            ("상법 개정안, 국회 본회의 통과", "법안 통과"),
            ("자본시장법 개정안, 국회 발의", "법안 발의"),
            (
                "자본시장법 시행령 개정안, 국무회의 의결",
                "제도 확정",
            ),
            (
                "신도리코 최대주주, 자녀에게 지분 증여…승계 공식화",
                "승계",
            ),
        ]
        items = []
        for index, (title, _label) in enumerate(cases, 40):
            classified = _classified(title, index=index)
            with self.subTest(title=title):
                self.assertEqual(classified.event_type, EVENT_GOVERNANCE)
                self.assertTrue(is_relevant(classified.item, classified))
                self.assertIn(
                    title,
                    render_telegram(_briefing([classified])),
                )
                policy_facts = material_event_facts(
                    cluster_items([classified])[0]
                )
                if "시행령" in title:
                    self.assertIn("policy-status:confirmed", policy_facts)
                    self.assertNotIn("policy-status:effective", policy_facts)
                if "발의" in title:
                    self.assertIn("policy-status:proposal", policy_facts)
            items.append(classified)

        text = render_telegram(_briefing(items))

        self.assertEqual(text.count("<b>[지배구조·상속·승계]</b>"), 1)
        self.assertEqual(text.count("<b>[법·제도]</b>"), 1)
        self.assertNotIn("추가 2건", text)
        self.assertEqual(sum(text.count(item.item.url) for item in items), len(items))

    def test_unconfirmed_legal_milestones_are_rejected(self) -> None:
        titles = [
            "상법 개정안, 국회 통과 가능성 커져",
            "상법 개정안, 국회 통과 무산",
            "자본시장법 시행령 개정안, 국무회의 의결 보류",
        ]
        for index, title in enumerate(titles, 45):
            classified = _classified(title, index=index)
            with self.subTest(title=title):
                self.assertNotEqual(
                    classified.event_type,
                    EVENT_GOVERNANCE,
                )
                self.assertFalse(
                    is_relevant(classified.item, classified)
                )

    def test_governance_actions_under_review_are_rejected(self) -> None:
        titles = [
            "한빛홀딩스, 지주사 전환 검토",
            "한빛홀딩스, 대표이사 선임 검토",
            "한빛홀딩스, 주주제안 제출 검토",
        ]
        for index, title in enumerate(titles, 48):
            classified = _classified(
                title,
                index=index,
                metadata={"companies": ["한빛홀딩스"]},
            )
            with self.subTest(title=title):
                self.assertNotEqual(
                    classified.event_type,
                    EVENT_GOVERNANCE,
                )
                self.assertFalse(
                    is_relevant(classified.item, classified)
                )

    def test_executed_share_gift_quantity_variants_are_kept(self) -> None:
        titles = [
            "신도리코, 자녀에게 지분 5.2% 증여",
            "신도리코, 주식 100만주 증여 완료",
            "신도리코, 지분 일부를 증여",
        ]
        items = []
        for index, title in enumerate(titles, 52):
            classified = _classified(
                title,
                index=index,
                metadata={"companies": ["신도리코"]},
            )
            with self.subTest(title=title):
                self.assertEqual(
                    classified.event_type,
                    EVENT_GOVERNANCE,
                )
                self.assertTrue(
                    is_relevant(classified.item, classified)
                )
            items.append(classified)

        self.assertIn('지분 일부를 증여', render_telegram(_briefing(items)))

    def test_law_reform_aliases_are_scoped_to_the_amendment_subject(self) -> None:
        loyalty_articles = [
            _classified(
                "상법 개정안, 이사의 주주 충실의무 담아 국회 본회의 통과",
                index=56,
            ),
            _classified(
                "이사 충실의무 확대 상법 개정안 국회 통과",
                index=57,
            ),
        ]
        treasury_share = _classified(
            "자사주 소각 의무 담은 상법 개정안 국회 본회의 통과",
            index=58,
        )

        self.assertEqual(
            issue_key(loyalty_articles[0]),
            issue_key(loyalty_articles[1]),
        )
        self.assertNotEqual(
            issue_key(loyalty_articles[0]),
            issue_key(treasury_share),
        )
        self.assertEqual(len(cluster_items(loyalty_articles)), 1)
        self.assertEqual(
            len(cluster_items([loyalty_articles[0], treasury_share])),
            2,
        )

    def test_commentary_services_and_personal_inheritance_are_rejected(self) -> None:
        titles = [
            "상법 개정 필요…전문가 제언",
            "자본시장법 개정 필요…전문가 제언",
            "'기업 승계' 1226곳, 우리은행 손 잡았다",
            "[매경이코노미스트] 기업승계는 미래의 문제다",
            "8월 약가개편 앞둔 제약업계…R&D·지배구조 재편 속도",
            "구준엽, 210억 펜트하우스 물려받았다…상속 보류",
        ]
        for index, title in enumerate(titles, 50):
            classified = _classified(title, index=index)
            with self.subTest(title=title):
                self.assertFalse(is_relevant(classified.item, classified))

    def test_today_duplicate_variants_collapse_to_one_event_each(self) -> None:
        items = [
            _classified(
                "CJ제일제당, 전분당 사업 매각 추진",
                index=60,
            ),
            _classified(
                "백설 물엿·올리고당, 새 주인 맞나?…CJ, 전분당 사업 매각 추진",
                index=61,
            ),
            _classified(
                '"월드컵도 판다"…FIFA, 29조원 자회사 세워 지분 매각 추진',
                index=62,
            ),
            _classified(
                "축구의 민주화라고? FIFA, 월드컵 상업권 민간 매각 추진한다",
                index=63,
            ),
            _classified(
                "엠아이디, 157억원 시리즈A 투자 유치",
                index=64,
            ),
            _classified(
                "우주부품 스타트업 '엠아이디' 157억원 투자 유치",
                index=65,
            ),
        ]

        clusters = cluster_items(items)
        sizes = sorted(len(cluster.items) for cluster in clusters)

        self.assertEqual(sizes, [2, 2, 2])

    def test_today_obvious_startup_and_ipo_noise_is_rejected(self) -> None:
        titles = [
            "사무실부터 투자유치까지…서울관광플라자 입주 스타트업 모집",
            "김정민 다임바이오 대표 '시리즈B 클로징 임박'",
            "'10조 IPO 대어' 무신사·구다이글로벌 온다",
            "이노보테라퓨틱스, 코스닥 상장 도전…IPO 절차 본격화",
            "[6월 상장예비심사上] 제이앤티지, 씨엔티테크, 티앤이코리아 등",
            "[브릴스 IPO] 400억 FI에도 오버행 제한적",
            "[빅웨이브로보틱스 IPO] 잇단 정정 속 고평가 논란",
            "[와이즈플래닛컴퍼니 IPO] 신고서 제출 임박",
        ]
        for index, title in enumerate(titles, 70):
            classified = _classified(title, index=index)
            with self.subTest(title=title):
                self.assertFalse(is_relevant(classified.item, classified))

    def test_queries_cover_confirmed_law_and_succession_events(self) -> None:
        queries = load_queries()
        naver_queries = set(queries["naver_queries"])
        governance_terms = set(
            queries["stage_keywords"]["지배구조/승계"]
        )

        self.assertIn("상법 개정 국회 통과", naver_queries)
        self.assertIn("자본시장법 시행령 공포", naver_queries)
        self.assertIn("기업 승계 지분 증여", naver_queries)
        self.assertIn("상법 개정", governance_terms)
        self.assertIn("자본시장법 개정", governance_terms)


if __name__ == "__main__":
    unittest.main()
