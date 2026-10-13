from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import extract_companies
from newsclipper.config import load_queries
from newsclipper.event_history import (
    event_url_hash,
    evaluate_event_history,
    history_event_id,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import IssueCluster, cluster_items, issue_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    display_section,
    render_html,
    render_json,
    render_markdown,
    render_telegram,
)
from newsclipper.taxonomy import (
    CONTROL_JOINT,
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    CONTROL_UNKNOWN,
    EVENT_IPO,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_NON_DEAL,
    EVENT_STARTUP_FUNDING,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    GEO_INBOUND,
    GEO_OUTBOUND,
    GEO_UNKNOWN,
    STATUS_REVIEW,
    STATUS_RUMOR,
    STATUS_SIGNED,
)


def _news(
    title: str,
    snippet: str = "",
    *,
    index: int = 1,
    origin: str = "naver_news",
    metadata: dict | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/july27-{index}",
        source="example.com" if origin != "dart" else "OpenDART",
        published_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin=origin,
        metadata=dict(metadata or {}),
    )


class July27EditorialGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_non_transaction_content_is_excluded(self) -> None:
        cases = [
            (
                "AI 호황에 곳간 채운 한국 기업들 … 미국 M&A로 투자 확대",
                "한국 기업들이 미국 M&A와 지분 투자를 확대하는 시장 동향이다.",
            ),
            (
                "삼성전자 로봇 사업 본격화, 이재용 200조 실탄으로 로봇기업 추가 인수",
                "향후 로봇기업 추가 인수 가능성을 전망했다.",
            ),
            (
                "최태원, 재산분할금 지급 시나리오…지분매각·담보대출·실트론",
                "이혼 재산분할 재원 마련 시나리오를 분석했다.",
            ),
            (
                "하나은행, 테헤란로 역삼 하이츠 저층부 매각한다",
                "하나은행이 보유 건물 저층부 부동산을 매각한다.",
            ),
            (
                "[IB 라운지] 미래에셋 부사장 인수금융 다시 키운다",
                "인수금융 사업 전략을 설명한 인터뷰다.",
            ),
            (
                "세무법인 한영, 중소벤처기업부 M&A 자문기관 등록",
                "M&A 자문 서비스 기관으로 등록했다.",
            ),
            (
                "상장사 M&A 소폭 감소…주식매수청구대금 83% 급감",
                "상장사 M&A 시장 통계를 정리했다.",
            ),
            (
                "페이팔, 530억 달러 인수전 격돌…2분기 실적이 운명 결정",
                "실적과 주가에 따른 인수 가능성을 전망했다.",
            ),
            (
                "하이브, 또 M&A 잔혹사…이번엔 음성AI 수퍼톤 청산 수순",
                "과거 인수한 자회사의 청산을 다뤘다.",
            ),
            (
                "이 대통령, 실리콘밸리 VC도 만나 다음 세대의 삼성 함께 만들자",
                "정부와 벤처캐피탈 관계자의 정책 간담회다.",
            ),
            (
                "[VC’s Pick] 국경 넘는 커머스 잡자…기업들 투자 유치",
                "여러 기업의 투자유치 동향을 묶은 종합기사다.",
            ),
            (
                "[IPO챗] 인제니아 청약 돌입…네오뷰 코스닥 재상장",
                "두 회사의 서로 다른 IPO 일정을 함께 정리했다.",
            ),
        ]
        for index, (title, snippet) in enumerate(cases, 1):
            with self.subTest(title=title):
                item = _news(title, snippet, index=index)
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item, classified))

    def test_investment_and_ipo_routes_are_disjoint(self) -> None:
        cases = [
            (
                _news(
                    "디든로보틱스, 신규 투자유치 1000억원",
                    "국내 로봇 스타트업 디든로보틱스가 시리즈B 투자를 유치했다.",
                    index=20,
                ),
                EVENT_STARTUP_FUNDING,
                "스타트업 자금조달",
            ),
            (
                _news(
                    "에스에프씨, 코스피 상장예비심사 신청",
                    "국내 OLED 소재기업이 상장예비심사를 신청했다.",
                    index=21,
                ),
                EVENT_IPO,
                "IPO·자본시장",
            ),
            (
                _news(
                    "엘앤에프, 씨아이에스케미칼에 전략적 지분 투자 결정",
                    "지분을 취득하지만 경영권 변동은 없다.",
                    index=22,
                ),
                EVENT_MINORITY_EQUITY,
                "지분투자",
            ),
            (
                _news(
                    "한빛AI, 대기업 SI 참여로 시리즈A 투자유치",
                    "국내 스타트업 한빛AI가 전략적 투자자의 참여로 시리즈A 투자를 유치했다.",
                    index=23,
                ),
                EVENT_STARTUP_FUNDING,
                "스타트업 자금조달",
            ),
        ]
        for item, event_type, section in cases:
            with self.subTest(title=item.title):
                classified = classify_item(item, self.queries)
                self.assertTrue(is_relevant(item, classified))
                self.assertEqual(classified.event_type, event_type)
                self.assertEqual(display_section(classified), section)

    def test_generic_midmarket_raise_is_not_called_startup_funding(self) -> None:
        item = _news(
            "중견기업 한빛산업, 1000억원 투자유치 완료",
            "생산설비 확장을 위해 기관투자자 자금을 유치했다.",
            index=24,
        )
        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_STARTUP_FUNDING)
        self.assertFalse(is_relevant(item, classified))

    def test_shareholder_rank_does_not_define_control(self) -> None:
        no_control = _news(
            "삼성전자, 미국 엘리먼트 바이오사이언스 1대 주주 지위 확보",
            "추가 지분 투자 뒤에도 경영권 변동은 없다.",
            index=30,
        )
        no_control_classified = classify_item(no_control, self.queries)
        self.assertEqual(no_control_classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertEqual(no_control_classified.control_effect, CONTROL_NON_CONTROL)

        joint_control = _news(
            "한빛그룹, 미래테크에 전략적 지분 투자해 2대 주주 등극",
            "주주간계약으로 공동 경영과 공동 지배 권리를 확보한다.",
            index=31,
        )
        joint_classified = classify_item(joint_control, self.queries)
        self.assertEqual(joint_classified.event_type, EVENT_MNA)
        self.assertEqual(joint_classified.control_effect, CONTROL_JOINT)

        rank_only = _news(
            "한빛그룹, 미래테크에 전략적 지분 투자해 2대 주주 등극",
            "양사는 사업 협력을 확대할 계획이다.",
            index=32,
        )
        rank_only_classified = classify_item(rank_only, self.queries)
        self.assertEqual(
            rank_only_classified.event_type,
            EVENT_MINORITY_EQUITY,
        )
        self.assertEqual(rank_only_classified.control_effect, CONTROL_UNKNOWN)
        rank_only_text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
                items=[rank_only_classified],
                top_items=[],
            )
        )
        self.assertNotIn("지배력 확인 필요", rank_only_text)
        self.assertNotIn("비경영권", rank_only_text)

    def test_explicit_non_control_stake_purchase_overrides_legacy_mna_stage(self) -> None:
        classified = classify_item(
            _news(
                "한빛그룹, 미래테크 지분 20% 인수 계약",
                "경영권 변동은 없다.",
                index=33,
            ),
            self.queries,
        )

        self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertEqual(display_section(classified), "지분투자")

    def test_current_mna_headline_wins_over_funding_or_ipo_background(self) -> None:
        cases = [
            (
                "한빛그룹, 미래테크 인수 계약 체결",
                "미래테크는 지난해 시리즈B 투자유치를 마쳤다.",
            ),
            (
                "한빛그룹, 미래테크 경영권 매각 추진",
                "미래테크는 코스닥 상장예비심사를 준비해 왔다.",
            ),
        ]
        for index, (title, snippet) in enumerate(cases, 70):
            with self.subTest(title=title):
                classified = classify_item(
                    _news(title, snippet, index=index),
                    self.queries,
                )
                self.assertEqual(classified.event_type, EVENT_MNA)

    def test_deal_status_keeps_review_rumor_and_signed_separate(self) -> None:
        cases = [
            (
                "한빛그룹, 미래테크 인수 검토",
                STATUS_REVIEW,
            ),
            (
                "한빛그룹의 미래테크 인수설 확산",
                STATUS_RUMOR,
            ),
            (
                "한빛그룹, 미래테크 인수 계약 체결",
                STATUS_SIGNED,
            ),
        ]
        for index, (title, status) in enumerate(cases, 80):
            with self.subTest(title=title):
                classified = classify_item(
                    _news(title, index=index),
                    self.queries,
                )
                self.assertEqual(classified.deal_status, status)

    def test_control_requires_transaction_context_not_an_unrelated_percentage(self) -> None:
        majority = classify_item(
            _news(
                "한빛그룹, 미래테크 지분 51% 인수 계약",
                index=90,
            ),
            self.queries,
        )
        unrelated = classify_item(
            _news(
                "한빛그룹, 미래테크 인수 검토",
                "미래테크의 해외 매출 비중은 60%다.",
                index=91,
            ),
            self.queries,
        )
        self.assertEqual(majority.control_effect, CONTROL_TRANSFER)
        self.assertEqual(majority.event_type, EVENT_MNA)
        self.assertEqual(unrelated.control_effect, CONTROL_UNKNOWN)

    def test_preliminary_control_deal_does_not_read_as_completed_transfer(self) -> None:
        classified = classify_item(
            _news(
                "메디파이프, 경영권 매각 검토",
                "국내외 제약사와 접촉하고 있다.",
                index=92,
                metadata={"geography": "domestic"},
            ),
            self.queries,
        )
        text = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
                items=[classified],
                top_items=[],
            )
        )
        self.assertIn("경영권 매각 검토", text)
        self.assertNotIn("- 경영권 거래", text)
        self.assertNotIn("경영권 이전", text)

    def test_targetless_acquisition_plan_variants_are_not_deals(self) -> None:
        cases = [
            "인수 대상은 아직 정해지지 않았다.",
            "구체적인 후보 미정 상태다.",
        ]
        for index, snippet in enumerate(cases, 95):
            with self.subTest(snippet=snippet):
                classified = classify_item(
                    _news(
                        "삼성전자, 미국 AI 기업 추가 인수 검토",
                        snippet,
                        index=index,
                    ),
                    self.queries,
                )
                self.assertEqual(classified.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(classified.item, classified))

    def test_opposite_direction_strategic_stake_headlines_form_one_event(self) -> None:
        items = [
            _news(
                "한빛그룹, 미래테크에 전략적 지분 투자",
                "경영권 변동은 없다.",
                index=100,
            ),
            _news(
                "미래테크, 한빛그룹으로부터 지분 투자 유치",
                "한빛그룹이 미래테크 지분 20%를 취득했다.",
                index=101,
            ),
        ]
        classified = [classify_item(item, self.queries) for item in items]
        for item in classified:
            self.assertTrue(is_relevant(item.item, item))
            self.assertEqual(item.event_type, EVENT_MINORITY_EQUITY)
            self.assertEqual(
                set(extract_companies(item.item)),
                {"한빛그룹", "미래테크"},
            )
            self.assertNotIn("취득했다", extract_companies(item.item))
        self.assertEqual(issue_key(classified[0]), issue_key(classified[1]))

        preflight = run_daily_preflight(classified)
        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(len(preflight.clusters[0].items), 2)
        self.assertEqual(preflight.diagnostics["delivery_card_count"], 1)


class July27GeographyAndDedupeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_mna_geography_uses_four_explicit_buckets(self) -> None:
        cases = [
            (
                _news(
                    "롯데케미칼, 건자재 사업부 매각 추진",
                    "롯데케미칼이 국내 건자재 사업부를 매각한다.",
                    index=40,
                ),
                GEO_DOMESTIC,
                "M&A · 국내 거래",
            ),
            (
                _news(
                    "블랙스톤, 에스앤아이코퍼레이션 인수 추진",
                    "글로벌 사모펀드 블랙스톤이 한국 에스앤아이를 인수한다.",
                    index=41,
                ),
                GEO_INBOUND,
                "M&A · 한국 연계 크로스보더",
            ),
            (
                _news(
                    "현대차, 스위스 로봇기업 로보틱스AG 인수 추진",
                    "한국 현대차가 스위스 기업을 인수한다.",
                    index=42,
                ),
                GEO_OUTBOUND,
                "M&A · 한국 연계 크로스보더",
            ),
            (
                _news(
                    "우버, 독일 딜리버리히어로 인수 계약",
                    "미국 우버가 독일 딜리버리히어로를 인수한다.",
                    index=43,
                ),
                GEO_FOREIGN,
                "M&A · 해외 거래",
            ),
            (
                _news(
                    "한빛산업, 미래테크 경영권 인수 계약",
                    "양사는 경영권 이전 계약을 체결했다.",
                    index=44,
                ),
                GEO_UNKNOWN,
                "M&A · 지역 확인 필요",
            ),
        ]
        for item, geography, section in cases:
            with self.subTest(title=item.title):
                classified = classify_item(item, self.queries)
                self.assertTrue(is_relevant(item, classified))
                self.assertEqual(classified.geography, geography)
                self.assertEqual(display_section(classified), section)

    def test_lotte_building_materials_views_form_one_event(self) -> None:
        items = [
            _news(
                "롯데케미칼 건자재 사업부 매각 검토 중",
                "롯데케미칼이 건자재 사업부 매각을 검토한다.",
                index=50,
            ),
            _news(
                "KCC그룹, 롯데케미칼 건자재사업 인수 검토",
                "KCC가 롯데케미칼 건자재 사업 인수를 검토한다.",
                index=51,
            ),
        ]
        classified = [classify_item(item, self.queries) for item in items]
        relevant = [item for item in classified if is_relevant(item.item, item)]
        clusters = cluster_items(relevant)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:kcc롯데건자재|acquisition",
        )

    def test_taylormade_sale_views_form_one_event(self) -> None:
        items = [
            _news(
                "테일러메이드 인수 우협에 미국 엔트라다파트너스",
                "테일러메이드 매각 우선협상대상자가 선정됐다.",
                index=52,
            ),
            _news(
                "3조 대어 테일러메이드 매각한다…미국 투자자 인수",
                "테일러메이드 경영권 매각 거래다.",
                index=53,
            ),
        ]
        classified = [classify_item(item, self.queries) for item in items]
        clusters = cluster_items(
            [item for item in classified if is_relevant(item.item, item)]
        )
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)

    def test_gabia_news_and_dart_form_one_card(self) -> None:
        items = [
            _news(
                "맥쿼리 vs 주요 주주, 가비아 공개매수 두고 공정성 전쟁",
                "맥쿼리자산운용의 가비아 주식 공개매수다.",
                index=54,
            ),
            _news(
                "가비아 - [기재정정]공개매수신고서",
                "가비아 공개매수신고서",
                index=55,
                origin="dart",
                metadata={"companies": ["가비아"]},
            ),
        ]
        classified = [classify_item(item, self.queries) for item in items]
        clusters = cluster_items(classified)
        self.assertEqual(len(clusters), 1)
        briefing = Briefing(
            generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
            items=classified,
            top_items=[],
            delivery_clusters=clusters,
        )
        text = render_telegram(briefing)
        self.assertEqual(text.count("가비아"), 1)
        self.assertIn("관련 공시 1건", text)
        self.assertNotIn("[공시 확인 필요]", text)

    def test_operating_market_background_is_not_a_foreign_counterparty(self) -> None:
        domestic = classify_item(
            _news(
                "삼성전자, 한빛AI 인수 계약 체결",
                "미국 시장에서 기업 경쟁력을 강화한다.",
                index=56,
            ),
            self.queries,
        )
        outbound = classify_item(
            _news(
                "삼성전자, 미국 로봇기업 한빛로보틱스 인수 계약",
                index=57,
            ),
            self.queries,
        )
        ascii_noise = classify_item(
            _news(
                "Riskified, TaskUs 인수 계약 체결",
                index=58,
            ),
            self.queries,
        )
        self.assertEqual(domestic.geography, GEO_DOMESTIC)
        self.assertEqual(outbound.geography, GEO_OUTBOUND)
        self.assertNotEqual(ascii_noise.geography, GEO_DOMESTIC)

        unresolved_buyers = classify_item(
            _news(
                "메디파이프, 경영권 매각 검토",
                "국내외 제약사와 접촉하고 있다.",
                index=158,
            ),
            self.queries,
        )
        self.assertEqual(unresolved_buyers.geography, GEO_UNKNOWN)

    def test_target_first_headlines_resolve_inbound_and_outbound(self) -> None:
        cases = [
            (
                "에스앤아이코퍼레이션, 블랙스톤에 매각",
                GEO_INBOUND,
            ),
            (
                "스위스 로봇기업 로보틱스AG, 현대차에 매각",
                GEO_OUTBOUND,
            ),
        ]
        for index, (title, geography) in enumerate(cases, 59):
            with self.subTest(title=title):
                classified = classify_item(
                    _news(title, index=index),
                    self.queries,
                )
                self.assertEqual(classified.geography, geography)

    def test_company_particles_and_action_words_do_not_churn_event_id(self) -> None:
        spac = classify_item(
            _news(
                "스토리캔버스, 블루스팩7호와 합병 예비심사 청구",
                "스토리캔버스가 블루스팩7호와 합병한다.",
                index=64,
            ),
            self.queries,
        )
        sale = classify_item(
            _news(
                "메디파이프, 경영권 매각 검토...국내외 제약사 접촉",
                index=65,
            ),
            self.queries,
        )
        self.assertEqual(
            set(extract_companies(spac.item)),
            {"스토리캔버스", "블루스팩7호"},
        )
        self.assertNotIn("접촉", extract_companies(sale.item))
        self.assertNotIn("블루스팩7호와", issue_key(spac))
        self.assertNotIn("접촉", issue_key(sale))
        sale_repeat = classify_item(
            _news(
                "메디파이프, 경영권 매각 검토...국내외 제약사 접촉",
                index=67,
            ),
            self.queries,
        )
        sale_event_id = history_event_id(cluster_items([sale])[0])
        self.assertEqual(
            sale_event_id,
            history_event_id(cluster_items([sale_repeat])[0]),
        )
        self.assertEqual(sale_event_id, "event:ownership-transfer:메디파이프")

    def test_cluster_geography_and_section_match_every_renderer(self) -> None:
        metadata = {
            "companies": ["한빛산업", "미래테크"],
            "transaction_type": "acquisition",
            "transaction_parties": ["한빛산업", "미래테크"],
        }
        domestic = _news(
            "한빛산업, 미래테크 인수 추진",
            index=62,
            metadata={**metadata, "geography": GEO_DOMESTIC},
        )
        foreign = _news(
            "한빛산업, 미래테크 인수 계약 체결",
            index=63,
            metadata={**metadata, "geography": GEO_FOREIGN},
        )
        classified = [
            classify_item(domestic, self.queries),
            classify_item(foreign, self.queries),
        ]
        clusters = cluster_items(classified)
        self.assertEqual(len(clusters), 1)
        briefing = Briefing(
            generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
            items=classified,
            top_items=[],
            delivery_clusters=clusters,
        )
        section = "M&A · 지역 확인 필요"
        telegram = render_telegram(briefing)
        markdown = render_markdown(briefing)
        html = render_html(briefing)
        payload = json.loads(render_json(briefing))

        self.assertIn("[M&amp;A · 지역 확인 중]", telegram)
        self.assertIn("## M&A · 지역 확인 중", markdown)
        self.assertIn("<h2>M&amp;A · 지역 확인 중</h2>", html)
        self.assertEqual(payload["events"][0]["display_section"], section)
        self.assertEqual(payload["events"][0]["geography"], "unknown")
        self.assertNotIn("크로스보더", telegram)
        self.assertNotIn("- 해외 |", telegram)

        top_briefing = Briefing(
            generated_at=briefing.generated_at,
            items=classified,
            top_items=[classified[1]],
            delivery_clusters=clusters,
        )
        top_telegram = render_telegram(top_briefing)
        top_markdown = render_markdown(top_briefing)
        top_html = render_html(top_briefing)

        self.assertNotIn("크로스보더", top_telegram)
        self.assertNotIn("- 해외 |", top_telegram)
        self.assertIn("- 표시 섹션: M&A · 지역 확인 중", top_markdown)
        self.assertIn(
            '<span class="tag">M&amp;A · 지역 확인 중</span>',
            top_html,
        )
        self.assertNotIn('<span class="tag">크로스보더</span>', top_html)


class July27RenderingSafetyTest(unittest.TestCase):
    def test_json_contains_additive_taxonomy(self) -> None:
        item = _news(
            "롯데케미칼, 건자재 사업부 매각 추진",
            "롯데케미칼이 국내 건자재 사업부를 매각한다.",
            index=60,
        )
        classified = classify_item(item, load_queries())
        payload = json.loads(
            render_json(
                Briefing(
                    generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
                    items=[classified],
                    top_items=[],
                )
            )
        )
        self.assertEqual(payload["schema_version"], 2)
        self.assertEqual(payload["taxonomy_version"], 1)
        for field in (
            "event_type",
            "deal_status",
            "control_effect",
            "investor_type",
            "geography",
            "story_role",
        ):
            self.assertIn(field, payload["articles"][0])
            self.assertIn(field, payload["events"][0])

    def test_markdown_and_html_hide_the_legacy_stage_label(self) -> None:
        ipo = classify_item(
            _news(
                "에스에프씨, 코스피 상장예비심사 신청",
                "국내 OLED 소재기업이 상장예비심사를 신청했다.",
                index=66,
            ),
            load_queries(),
        )
        briefing = Briefing(
            generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
            items=[ipo],
            top_items=[],
            delivery_clusters=cluster_items([ipo]),
        )

        markdown = render_markdown(briefing)
        html = render_html(briefing)

        self.assertIn("스타트업·IPO", markdown)
        self.assertIn("스타트업·IPO", html)
        self.assertNotIn("VC/스타트업 투자", markdown)
        self.assertNotIn("VC/스타트업 투자", html)

    def test_live_renderer_fails_if_history_marks_an_unrendered_event(self) -> None:
        item = _news(
            "롯데케미칼, 건자재 사업부 매각 추진",
            "롯데케미칼이 국내 건자재 사업부를 매각한다.",
            index=61,
        )
        classified = classify_item(item, load_queries())
        cluster = cluster_items([classified])[0]
        briefing = Briefing(
            generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
            items=[classified],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=["event:missing"],
            event_statuses={"event:missing": "new"},
        )
        with self.assertRaisesRegex(RuntimeError, "delivery event mismatch"):
            render_telegram(briefing)


class July27DeliveryHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_snippet_amount_shown_in_card_is_recorded_as_delivered(self) -> None:
        first = classify_item(
            _news(
                "한화, 미래테크 인수 계약 체결",
                "매각가 1,000억원에 합의했다.",
                index=110,
            ),
            self.queries,
        )
        cluster = cluster_items([first])[0]
        event_id = history_event_id(cluster)
        facts = {event_id: sorted(material_event_facts(cluster))}
        as_of = datetime(2026, 7, 27, 8, tzinfo=timezone.utc)
        briefing = Briefing(
            generated_at=as_of,
            items=[first],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            event_facts=facts,
            event_fact_deltas=facts,
        )
        text = render_telegram(briefing)
        self.assertIn("1,000억 원", text)
        self.assertIn(
            "price:1000억원",
            briefing.delivered_event_facts[event_id],
        )

        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "events.json"
            record_sent_events(briefing, ledger_path, recorded_at=as_of)
            repeated = classify_item(
                _news(
                    "한화, 미래테크 인수 계약 체결",
                    "매각가 1,000억원에 합의했다.",
                    index=111,
                ),
                self.queries,
            )
            display, statuses, _ = evaluate_event_history(
                [repeated],
                ledger_path,
                as_of=as_of + timedelta(days=1),
            )

        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_updated_fact_is_named_and_recorded_on_the_supporting_link(self) -> None:
        metadata = {
            "companies": ["한빛그룹", "미래테크"],
            "transaction_type": "acquisition",
            "transaction_parties": ["한빛그룹", "미래테크"],
            "geography": "domestic",
        }
        transaction = classify_item(
            _news(
                "한빛그룹, 미래테크 인수 추진",
                index=115,
                metadata=metadata,
            ),
            self.queries,
        )
        approval = classify_item(
            _news(
                "공정위, 한빛그룹의 미래테크 인수 기업결합 승인",
                index=116,
                metadata=metadata,
            ),
            self.queries,
        )
        cluster = cluster_items([transaction, approval])[0]
        self.assertEqual(len(cluster.items), 2)
        event_id = history_event_id(cluster)
        briefing = Briefing(
            generated_at=datetime(2026, 7, 27, 8, tzinfo=timezone.utc),
            items=[transaction, approval],
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_facts={event_id: sorted(material_event_facts(cluster))},
            event_fact_deltas={
                event_id: ["status:regulatory-approved"],
            },
        )

        text = render_telegram(briefing)

        self.assertNotIn("[업데이트", text)
        self.assertIn("중요 후속", text)
        self.assertIn("기업결합 승인", text)
        self.assertNotIn("유사 보도 1건", text)
        self.assertIn(
            "status:regulatory-approved",
            briefing.delivered_event_facts[event_id],
        )

    def test_new_non_control_evidence_is_a_material_update(self) -> None:
        metadata = {
            "companies": ["한빛그룹", "미래테크"],
            "transaction_type": "strategic-stake",
            "transaction_parties": ["한빛그룹", "미래테크"],
        }
        first = classify_item(
            _news(
                "한빛그룹, 미래테크에 전략적 지분 투자 결정",
                index=117,
                metadata=metadata,
            ),
            self.queries,
        )
        first_cluster = cluster_items([first])[0]
        event_id = history_event_id(first_cluster)
        as_of = datetime(2026, 7, 27, 8, tzinfo=timezone.utc)
        first_facts = {event_id: sorted(material_event_facts(first_cluster))}
        briefing = Briefing(
            generated_at=as_of,
            items=[first],
            top_items=[],
            delivery_clusters=[first_cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "new"},
            event_facts=first_facts,
            event_fact_deltas=first_facts,
        )
        render_telegram(briefing)

        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "events.json"
            record_sent_events(briefing, ledger_path, recorded_at=as_of)
            confirmed_non_control = classify_item(
                _news(
                    "한빛그룹, 미래테크에 전략적 지분 투자 결정",
                    "경영권 변동은 없다.",
                    index=118,
                    metadata=metadata,
                ),
                self.queries,
            )
            deltas: dict[str, list[str]] = {}
            display, statuses, _ = evaluate_event_history(
                [confirmed_non_control],
                ledger_path,
                as_of=as_of + timedelta(days=1),
                fact_deltas=deltas,
            )

        self.assertEqual(display, [event_id])
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("control:non_control", deltas[event_id])

    def test_material_fact_in_older_dart_is_rendered_and_recorded(self) -> None:
        metadata = {
            "companies": ["한빛그룹", "미래테크"],
            "transaction_type": "acquisition",
            "transaction_parties": ["한빛그룹", "미래테크"],
        }
        primary = classify_item(
            _news(
                "한빛그룹, 미래테크 인수 추진",
                index=122,
                metadata=metadata,
            ),
            self.queries,
        )
        material_filing = classify_item(
            _news(
                "한빛그룹 - 주요사항보고서(주식양수도계약체결)",
                "미래테크 주식양수도계약을 체결했다.",
                index=123,
                origin="dart",
                metadata=metadata,
            ),
            self.queries,
        )
        latest_filing = classify_item(
            _news(
                "한빛그룹 - [기재정정]주요사항보고서(타법인 주식 양수결정)",
                index=124,
                origin="dart",
                metadata=metadata,
            ),
            self.queries,
        )
        material_filing.item.published_at = datetime(
            2026, 7, 27, 7, tzinfo=timezone.utc
        )
        latest_filing.item.published_at = datetime(
            2026, 7, 27, 9, tzinfo=timezone.utc
        )
        cluster = IssueCluster(
            key="deal:한빛그룹|미래테크|acquisition",
            representative=primary,
            items=[primary, material_filing, latest_filing],
        )
        event_id = history_event_id(cluster)
        briefing = Briefing(
            generated_at=datetime(2026, 7, 27, 10, tzinfo=timezone.utc),
            items=cluster.items,
            top_items=[],
            delivery_clusters=[cluster],
            display_event_ids=[event_id],
            event_statuses={event_id: "updated"},
            event_facts={event_id: sorted(material_event_facts(cluster))},
            event_fact_deltas={event_id: ["status:contract"]},
        )

        text = render_telegram(briefing)

        self.assertIn("관련 공시", text)
        self.assertIn(material_filing.item.url, text)
        self.assertIn("계약 체결", text)
        self.assertIn(
            "status:contract",
            briefing.delivered_event_facts[event_id],
        )

    def test_schema_migration_suppresses_only_the_same_observation(self) -> None:
        current = classify_item(
            _news(
                "한빛그룹, 미래테크에 전략적 지분 투자",
                "주주간계약으로 공동 지배권을 확보한다.",
                index=120,
            ),
            self.queries,
        )
        cluster = cluster_items([current])[0]
        event_id = history_event_id(cluster)
        as_of = datetime(2026, 7, 27, 8, tzinfo=timezone.utc)
        payload = {
            "version": 1,
            "updated_at": as_of.isoformat(),
            "events": {
                event_id: {
                    "facts": ["status:observed"],
                    "first_seen": as_of.isoformat(),
                    "last_seen": as_of.isoformat(),
                    "last_sent": as_of.isoformat(),
                    "observed_url_hashes": [event_url_hash(current.item.url)],
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "events.json"
            ledger_path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            same_display, same_statuses, _ = evaluate_event_history(
                [current],
                ledger_path,
                as_of=as_of + timedelta(hours=1),
            )

            new_article = classify_item(
                _news(
                    "한빛그룹, 미래테크에 전략적 지분 투자",
                    "주주간계약으로 공동 지배권을 새로 확보한다.",
                    index=121,
                ),
                self.queries,
            )
            new_display, new_statuses, _ = evaluate_event_history(
                [new_article],
                ledger_path,
                as_of=as_of + timedelta(days=1),
            )

        self.assertEqual(same_display, [])
        self.assertEqual(same_statuses[event_id], "unchanged")
        self.assertEqual(new_display, [event_id])
        self.assertEqual(new_statuses[event_id], "updated")


if __name__ == "__main__":
    unittest.main()
