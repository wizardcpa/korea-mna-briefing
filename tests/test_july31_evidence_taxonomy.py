from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import (
    FAILED_DEAL_STAGE,
    STRATEGIC_INVESTMENT_STAGE,
    classify_item,
    is_relevant,
)
from newsclipper.company_extractor import clean_company_candidate, extract_companies
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.issues import canonical_company_name, issue_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    filter_telegram_delivery_clusters,
    render_telegram,
)
from newsclipper.taxonomy import (
    CONTROL_INTERNAL_REORGANIZATION,
    CONTROL_NON_CONTROL,
    CONTROL_TRANSFER,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    GEO_CROSS_BORDER,
    GEO_DOMESTIC,
    STATUS_REVIEW,
)


def _news(
    title: str,
    snippet: str = "",
    *,
    metadata: dict | None = None,
    published_at: datetime | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/{abs(hash(title))}",
        source="example.com",
        published_at=published_at,
        raw_snippet=snippet,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )


class July31EvidenceTaxonomyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def test_question_about_sale_or_withdrawal_is_not_a_failed_deal(self) -> None:
        item = _news(
            "'5조' SK실트론 매각 혹은 철회?…오늘 이사회서 윤곽 나오나",
            "이사회가 매각 지속과 철회 가능성을 함께 검토할 것으로 알려졌다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertEqual(classified.deal_status, STATUS_REVIEW)

    def test_withdrawal_possibility_and_withdrawal_theory_are_not_outcomes(self) -> None:
        titles = (
            "SK실트론 매각 철회 가능성…이사회서 최종 논의",
            "SK실트론 매각 철회론 부상…매각 여부 재검토",
        )
        for title in titles:
            with self.subTest(title=title):
                classified = classify_item(_news(title), self.queries)
                self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)

    def test_withdrawal_decision_question_is_not_an_outcome(self) -> None:
        titles = (
            "이사회, SK실트론 매각 철회 결정 여부 논의",
            "SK실트론 매각 철회 결정할지 오늘 결론?",
            "SK실트론 매각 철회 결정?",
        )
        for title in titles:
            with self.subTest(title=title):
                classified = classify_item(_news(title), self.queries)
                self.assertNotEqual(classified.stage, FAILED_DEAL_STAGE)
                self.assertEqual(classified.deal_status, STATUS_REVIEW)

    def test_current_headline_does_not_inherit_preferred_bidder_from_background_deal(self) -> None:
        item = _news(
            "KG캐피탈 껍데기만 매각...알뜰한 M&A 면허 장사",
            (
                "앞서 한화생명은 애큐온캐피탈 인수 우선협상대상자로 "
                "선정돼 경영권을 확보했다."
            ),
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertNotEqual(classified.control_effect, "control_transfer")
        self.assertNotIn("우선협상대상자", classified.tags)
        self.assertNotIn("우선협상/MOU", classified.tags)
        self.assertEqual(item.metadata["companies"], ["KG캐피탈"])
        self.assertEqual(
            item.metadata["company_provenance"]["KG캐피탈"],
            ["title"],
        )
        self.assertIn(
            "애큐온캐피탈",
            item.metadata["company_candidates_by_source"]["snippet"],
        )

    def test_current_contract_snippet_can_add_a_new_counterparty(self) -> None:
        item = _news(
            "롯데손해보험, 매각 본계약 체결",
            "신한금융이 인수자로 참여해 본계약을 체결했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(item, classified))
        self.assertIn("신한금융", item.metadata["companies"])
        self.assertIn(
            "신한금융",
            item.metadata.get("event_evidence_snippet", ""),
        )

    def test_explicit_four_percent_stake_is_non_control_despite_background_control_wording(self) -> None:
        item = _news(
            "삼성SDS, 두나무 지분 4% 품었다...스테이블코인 결제판 흔드나",
            "시장에서는 과거 경영권 인수 사례와 비교하지만 이번 취득 지분은 4%다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertEqual(classified.stage, STRATEGIC_INVESTMENT_STAGE)

    def test_fifty_percent_plus_one_share_is_a_control_acquisition(self) -> None:
        item = _news(
            "현대차, 알파모빌리티 지분 50%+1주 인수 계약 체결"
        )

        classified = classify_item(item, self.queries)
        preflight = run_daily_preflight([classified])
        rendered = render_telegram(
            Briefing(
                generated_at=datetime(
                    2026, 7, 31, 8, tzinfo=timezone.utc
                ),
                items=[classified],
                top_items=[],
                delivery_clusters=preflight.clusters,
            )
        )

        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(classified.control_effect, CONTROL_TRANSFER)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertNotEqual(classified.stage, STRATEGIC_INVESTMENT_STAGE)
        self.assertIn("<b>[M&amp;A·기업재편]</b>", rendered)
        self.assertNotIn("<b>[지분투자]</b>", rendered)

    def test_old_transaction_repackaged_as_analysis_is_not_sent(self) -> None:
        item = _news(
            "삼성SDS, 두나무 지분 4% 품었다...스테이블코인 결제판 흔드나",
            (
                "앞서 삼성SDS는 지난 5월 28일 두나무 지분 4%를 "
                "취득하기로 결정했다."
            ),
            published_at=datetime(2026, 7, 30, 23, tzinfo=timezone.utc),
        )

        classified = classify_item(item, self.queries)

        self.assertFalse(is_relevant(item, classified))
        self.assertEqual(item.metadata["event_occurred_at"], "2026-05-28")

    def test_curated_korean_entities_resolve_hidden_domestic_deals(self) -> None:
        titles = (
            "참존 조건부 인수자 입찰에 3곳 이상 참전…이르면 이달 우협 선정",
            "대한항공, 기내식 자회사 지분 전량 인수 일정 연기…공정위 심사 지연",
            "[딜 인사이드] 에스디바이오, 아스타 인수 전략 유지…사업 시너지 기대",
            "박진규 에넥스 회장 지분 전량 매각...주인 바뀐다",
            "메테우스자산운용 매각 불발…경영권 교체로 가닥",
        )
        for title in titles:
            with self.subTest(title=title):
                classified = classify_item(_news(title), self.queries)
                self.assertEqual(classified.geography, GEO_DOMESTIC)

    def test_structured_known_company_evidence_can_resolve_domestic_geography(self) -> None:
        item = _news(
            "최대주주 변경 수반 주식양수도 계약 체결",
            metadata={"companies": ["에넥스"]},
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.geography, GEO_DOMESTIC)

    def test_new_korean_company_names_use_strong_deal_context_not_allowlist(self) -> None:
        titles = (
            "NHN, NHN벅스 매각 재시동...'뮤즈엠'이 인수 검토",
            "[단독] 한국펀드파트너스 인수 우협에 프리미어 선정",
            "15개월 키운 브랜드 품었다…부스터즈, '프론투라인' 경영권 인수",
            "'600억 장전' 그래피…레이 인수 채비 마쳤다",
        )
        classified_items = []
        for index, title in enumerate(titles):
            with self.subTest(title=title):
                item = _news(
                    title,
                    published_at=datetime(
                        2026,
                        7,
                        31,
                        index,
                        tzinfo=timezone.utc,
                    ),
                )
                classified = classify_item(item, self.queries)
                self.assertEqual(classified.geography, GEO_DOMESTIC)
                classified_items.append(classified)

        rendered = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, 8, tzinfo=timezone.utc),
                items=classified_items,
                top_items=[],
            )
        )
        for expected in ("NHN벅스", "한국펀드파트너스", "부스터즈", "그래피"):
            self.assertIn(expected, rendered)
        self.assertNotIn("지역 확인 필요", rendered)

    def test_unknown_company_names_need_more_than_generic_acquisition_language(self) -> None:
        titles = (
            "노바랩스, 루멘테크 인수 추진",
            "노바랩스, 루멘테크 경영권 10억달러 인수",
            "노바랩스, 미국 루멘테크 경영권 인수",
        )
        for title in titles:
            with self.subTest(title=title):
                classified = classify_item(_news(title), self.queries)
                self.assertNotEqual(classified.geography, GEO_DOMESTIC)

    def test_editorial_governance_series_without_new_action_are_excluded(self) -> None:
        titles = (
            "[기업인사이트 9] 행동주의 펀드는 왜 기업과 싸울까…주주가치인가",
            "[기자수첩] 청호나이스 매각, 상속세 때문만은 아니다",
            "[위기의 기업] 알엔투테크놀로지, 반복된 최대주주 교체와 레버리지 M&A",
            "[김동선 독립경영②] 한화그룹 25년 전부터 승계 플랜 추진",
            "최태원 1조 원 재산분할금, 지배구조 안 흔들고 마련할 '묘수'는?",
            "기부도 승계도 보상도 '주식'...아모레퍼시픽의 지분 활용법",
            "[제약가 상속자들⑥] 승계 마친 '일양약품 3세' 정유석",
        )
        for title in titles:
            with self.subTest(title=title):
                item = _news(title)
                classified = classify_item(item, self.queries)
                self.assertFalse(is_relevant(item, classified))

    def test_take_private_dispute_stays_with_the_ma_event(self) -> None:
        items = (
            _news(
                "얼라인, 금감원에 가비아 공개매수 관련 진정…중요정보 공개 촉구",
                (
                    "얼라인파트너스가 맥쿼리자산운용의 가비아 "
                    "공개매수 절차에 진정을 제기했다."
                ),
            ),
            _news(
                '얼라인 "가비아 공개매수 관련 진정…중요정보 공개돼야"',
                (
                    "얼라인파트너스가 맥쿼리자산운용의 가비아 "
                    "공개매수에 문제를 제기했다."
                ),
            ),
            _news(
                "얼라인, 금감원에 가비아 공개매수 진정…“핵심 정보 빠졌다”",
                (
                    "얼라인파트너스가 맥쿼리자산운용의 가비아 "
                    "공개매수에 진정을 냈다."
                ),
            ),
            _news(
                "가비아 상폐 '60.5%의 벽' 부딪힌 맥쿼리"
                "…행동주의와 치열한 수싸움",
                "",
            ),
        )

        classified = [classify_item(item, self.queries) for item in items]
        take_private = classified[-1]
        preflight = run_daily_preflight(classified)

        relevance = [is_relevant(item.item, item) for item in classified]
        self.assertTrue(
            all(relevance),
            [
                (
                    item.item.title,
                    item.stage,
                    item.event_type,
                    item.story_role,
                    relevant,
                )
                for item, relevant in zip(classified, relevance)
            ],
        )
        self.assertEqual(take_private.stage, "확정 딜/공시")
        self.assertEqual(take_private.event_type, EVENT_MNA)
        self.assertEqual(
            preflight.diagnostics["taxonomy_conflict_cards_withheld"],
            0,
        )
        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(len(preflight.clusters[0].items), 4)

    def test_target_special_committee_and_activist_tender_coverage_form_one_event(
        self,
    ) -> None:
        items = (
            _news(
                "얼라인, 금감원에 가비아 공개매수 진정…“핵심 정보 빠졌다”",
                (
                    "얼라인파트너스가 맥쿼리자산운용의 가비아 "
                    "공개매수에 진정을 냈다."
                ),
                published_at=datetime(
                    2026, 7, 31, 15, 11, tzinfo=timezone.utc
                ),
            ),
            _news(
                "가비아, 독립 특별위원회 설치…"
                "맥쿼리 공개매수 공정성 검토 착수",
                (
                    "가비아가 맥쿼리자산운용의 공개매수 절차를 "
                    "검토할 독립 특별위원회를 설치했다."
                ),
                published_at=datetime(
                    2026, 7, 31, 17, 54, tzinfo=timezone.utc
                ),
            ),
        )

        classified = [classify_item(item, self.queries) for item in items]
        preflight = run_daily_preflight(classified)

        self.assertEqual(len(preflight.clusters), 1)
        cluster = preflight.clusters[0]
        self.assertEqual(cluster.key, "event:ownership-transfer:가비아")
        self.assertEqual(len(cluster.items), 2)
        self.assertEqual(
            {item.deal_status for item in cluster.items},
            {"announced"},
        )
        self.assertTrue(
            any("특별위원회 설치" in item.item.title for item in cluster.items)
        )

    def test_bidder_investment_committee_does_not_become_tender_target(
        self,
    ) -> None:
        classified = classify_item(
            _news(
                "맥쿼리, 투자심의 특별위원회 구성…"
                "가비아 공개매수 결정"
            ),
            self.queries,
        )

        clusters = run_daily_preflight([classified]).clusters

        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].key, "event:ownership-transfer:가비아")

    def test_enex_headline_variants_form_one_transaction_event(self) -> None:
        items = [
            _news("기로에 선 에넥스, 결국 새 주인 맞나"),
            _news(
                "박진규 에넥스 회장 지분 전량 매각...주인 바뀐다"
            ),
        ]

        classified = [classify_item(item, self.queries) for item in items]
        clusters = run_daily_preflight(classified).clusters

        self.assertEqual(
            [item.item.metadata.get("companies") for item in classified],
            [["에넥스"], ["에넥스"]],
        )
        self.assertEqual(classified[0].deal_status, "rumor")
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)

    def test_enex_sale_delay_uses_real_target_and_buyer_identity(self) -> None:
        item = _news(
            "경영권 매각 에넥스, 인수자 측 자금 모집 난항… 관리종목 지정 가능성",
            (
                "에넥스의 경영권 인수를 추진하는 에넥스미래성장조합이 "
                "인수 자금을 마련하는 데 난항을 겪고 있다. 에넥스는 기존 "
                "최대주주 지분 전량을 에넥스미래성장조합 측에 매각한다고 밝혔다."
            ),
        )

        classified = classify_item(item, self.queries)
        item_key = issue_key(classified)
        clusters = run_daily_preflight([classified]).clusters

        self.assertEqual(
            item_key,
            "deal:에넥스|에넥스미래성장조합|acquisition",
        )
        self.assertNotIn("에넥스미래성장조합이", item_key)
        self.assertNotIn("측에", item_key)
        self.assertEqual(canonical_company_name("인수자"), "")
        self.assertEqual(canonical_company_name("측에"), "")
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].key, "event:ownership-transfer:에넥스")

    def test_s_and_i_name_variants_keep_sale_halt_as_one_latest_state(self) -> None:
        items = [
            _news(
                "S&I코퍼레이션 매각 협의 계속…맥쿼리 원금 65% 회수",
                "맥쿼리PE가 S&I코퍼레이션 경영권 매각 협의를 진행해왔다.",
                published_at=datetime(2026, 8, 30, 6, tzinfo=timezone.utc),
            ),
            _news(
                "si코퍼레이션 매각 절차 진행…신사업 성과 확인",
                "맥쿼리PE가 si코퍼레이션 매각 절차를 진행하고 있다.",
                published_at=datetime(2026, 8, 29, 6, tzinfo=timezone.utc),
            ),
            _news(
                "맥쿼리PE, 에스앤아이코퍼레이션 매각 중단",
                "맥쿼리PE가 에스앤아이코퍼레이션 매각 절차를 중단했다.",
                published_at=datetime(2026, 8, 28, 6, tzinfo=timezone.utc),
            ),
        ]

        classified = [classify_item(item, self.queries) for item in items]
        clusters = run_daily_preflight(classified).clusters

        self.assertEqual(
            {
                canonical_company_name("S&I코퍼레이션"),
                canonical_company_name("si코퍼레이션"),
                canonical_company_name("에스앤아이코퍼레이션"),
            },
            {"에스앤아이코퍼레이션"},
        )
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 3)
        self.assertEqual(
            clusters[0].key,
            "event:ownership-transfer:에스앤아이코퍼레이션",
        )
        self.assertEqual(clusters[0].representative.deal_status, "failed")
        self.assertIn("매각 중단", clusters[0].representative.item.title)

    def test_contract_rumor_is_not_labeled_as_signed(self) -> None:
        classified = classify_item(
            _news(
                "램프 매각 본계약설에 고용불안 확산…"
                '사무연구직 "강제 전적 반대"',
                metadata={"geography": "domestic"},
            ),
            self.queries,
        )

        self.assertEqual(classified.deal_status, "rumor")
        self.assertIn("\n- 관측", render_telegram(
            Briefing(
                generated_at=datetime(
                    2026, 7, 31, 8, tzinfo=timezone.utc
                ),
                items=[classified],
                top_items=[],
            )
        ))

    def test_take_private_policy_explainer_is_not_a_transaction(self) -> None:
        item = _news(
            "자진상폐와 기업 지배구조 쟁점은",
            "일반적인 공개매수·상장폐지 제도를 해설한 기사다.",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_MNA)

    def test_generic_delisting_threshold_is_not_a_take_private_transaction(
        self,
    ) -> None:
        item = _news(
            "코스닥 상폐 심사, 대주주 지분 60.5% 벽 부딪혀",
        )

        classified = classify_item(item, self.queries)

        self.assertNotEqual(classified.event_type, EVENT_MNA)
        self.assertFalse(is_relevant(item, classified))

    def test_existing_stake_accounting_commentary_is_not_a_new_investment(
        self,
    ) -> None:
        item = _news(
            'KAI 지분 14.64%까지 확보한 한화에어로 '
            '"금융자산으로 분류"[컨콜]'
        )

        classified = classify_item(item, self.queries)

        self.assertFalse(is_relevant(item, classified))

    def test_kai_takeover_denial_is_a_strategic_minority_investment(self) -> None:
        item = _news(
            '한화에어로 "KAI 인수 안냐 지분은 전략적 투자"…',
            (
                "한화에어로스페이스가 한국항공우주산업 경영권 인수를 "
                "추진할 것이란 관측이 나온다."
            ),
        )

        classified = classify_item(item, self.queries)
        rendered = render_telegram(
            Briefing(
                generated_at=datetime(2026, 7, 31, 8, tzinfo=timezone.utc),
                items=[classified],
                top_items=[],
            )
        )

        self.assertEqual(classified.control_effect, CONTROL_NON_CONTROL)
        self.assertEqual(classified.event_type, EVENT_MINORITY_EQUITY)
        self.assertIn("한화에어로", item.metadata["companies"])
        self.assertNotIn("안냐", item.metadata["companies"])
        self.assertNotIn("kai인수전", issue_key(classified))
        self.assertIn("<b>[지분투자]</b>", rendered)
        self.assertIn("KAI 인수 아냐", rendered)
        self.assertNotIn("KAI 인수 안냐", rendered)

    def test_kai_takeover_denial_typo_variants_are_not_companies(self) -> None:
        for denial in ("안냐", "아냐"):
            with self.subTest(denial=denial):
                item = _news(
                    f'한화에어로 "KAI 인수 {denial}, 지분은 전략적 투자"'
                )
                companies = extract_companies(item)
                self.assertIn("한화에어로", companies)
                self.assertNotIn(denial, companies)

    def test_cross_border_parties_without_title_direction_stay_neutral(self) -> None:
        item = _news(
            "메테우스자산운용, 거래 구조 협의",
            (
                "한국 메테우스자산운용과 스위스계 투자자가 "
                "지분 거래 조건을 논의했다."
            ),
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.geography, GEO_CROSS_BORDER)

    def test_foreign_comparison_snippet_does_not_hide_domestic_deal(self) -> None:
        item = _news(
            "누리웍스 매각 우선협상대상자에 마루캐피탈 선정",
            (
                "비교 사례로 미국 아폴로가 영국 기업을 인수한 "
                "거래가 거론됐다."
            ),
        )

        classified = classify_item(item, self.queries)
        preflight = run_daily_preflight([classified])
        eligible = filter_telegram_delivery_clusters(preflight.clusters)
        rendered = render_telegram(
            Briefing(
                generated_at=datetime(
                    2026, 7, 31, 8, tzinfo=timezone.utc
                ),
                items=[classified],
                top_items=[],
                delivery_clusters=preflight.clusters,
            )
        )

        self.assertTrue(is_relevant(item, classified))
        self.assertEqual(item.metadata.get("event_evidence_snippet"), "")
        self.assertEqual(classified.geography, GEO_DOMESTIC)
        self.assertEqual(len(eligible), 1)
        self.assertIn("<b>[M&amp;A·기업재편]</b>", rendered)
        self.assertNotIn("<b>[해외 주요 딜]</b>", rendered)

    def test_internal_affiliate_merger_is_not_a_control_transfer(self) -> None:
        item = _news(
            "신한금융, 부동산 자회사 통합…신한자산신탁, 신한리츠운용 흡수합병",
            "두 회사는 신한금융그룹의 100% 자회사로 그룹 내부 합병을 결정했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(
            classified.control_effect,
            CONTROL_INTERNAL_REORGANIZATION,
        )
        self.assertNotEqual(classified.control_effect, "control_transfer")

    def test_known_company_sector_outweighs_generic_ai_or_bio_wording(self) -> None:
        cases = (
            (
                "씨이케이, 105억원 투자 유치…반도체 장비 생산 확대",
                "IPO를 준비 중인 제조기업",
                "제조/산업재",
            ),
            (
                "다시물결, 프리시리즈A 투자 유치",
                "생분해성 바이오플라스틱 소재 개발",
                "제조/산업재",
            ),
            (
                "메디큐스타, 프리 시리즈B 투자 유치",
                "AI 기반 결핵 진단 의료기기",
                "바이오/헬스케어",
            ),
            (
                "이노보테라퓨틱스, 신약개발 투자 유치",
                "AI를 활용한 합성신약 연구",
                "바이오/헬스케어",
            ),
            (
                "유림테크, 100억원 투자 유치",
                "자동차 부품 생산기업",
                "제조/산업재",
            ),
        )
        for title, snippet, expected in cases:
            with self.subTest(title=title):
                classified = classify_item(
                    _news(title, snippet),
                    self.queries,
                )
                self.assertEqual(classified.sector, expected)

    def test_dart_table_field_labels_are_never_transaction_parties(self) -> None:
        document = """
        <TABLE>
          <TR>
            <TD>합병상대회사</TD><TD>회사명</TD><TD>직위명</TD><TD>신한리츠운용</TD>
          </TR>
          <TR>
            <TD>발행회사</TD><TD>회사명</TD><TD>취득일자</TD><TD>신한자산신탁</TD>
          </TR>
        </TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="신한자산신탁",
            report_name="주요사항보고서(회사합병결정)",
        )

        self.assertIn("신한리츠운용", detail["transaction_parties"])
        self.assertNotIn("직위명", detail["transaction_parties"])
        self.assertNotIn("취득일자", detail["transaction_parties"])

    def test_dart_share_count_and_generic_labels_are_never_party_roles(self) -> None:
        document = """
        <TABLE>
          <TR><TD>발행회사</TD><TD>회사명</TD><TD>양도주식수</TD></TR>
          <TR><TD>대상회사</TD><TD>회사명</TD><TD>양수주식수</TD></TR>
          <TR><TD>거래상대방</TD><TD>회사명</TD><TD>내역</TD></TR>
        </TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="그래피",
            report_name="주요사항보고서(타법인주식및출자증권양수결정)",
        )

        self.assertEqual(detail["transaction_parties"], ["그래피"])
        self.assertNotIn("transaction_party_roles", detail)
        self.assertTrue(
            {"양도주식수", "양수주식수", "내역"}.isdisjoint(
                detail["transaction_parties"]
            )
        )

    def test_dart_disposal_target_does_not_cross_into_representative_field(self) -> None:
        document = """
        <TABLE>
          <TR>
            <TD>발행회사</TD><TD>회사명(국적)</TD><TD>대한민국</TD>
            <TD>대표이사</TD><TD>권민철</TD>
          </TR>
        </TABLE>
        <P>당사가 보유한 대선조선 주식회사 주식 전부를 처분합니다.</P>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="동일스틸럭스",
            report_name="타법인주식및출자증권처분결정",
        )

        self.assertEqual(
            detail["transaction_material_fields"]["target"],
            "대선조선",
        )
        self.assertEqual(
            detail["transaction_party_roles"]["target"],
            ["대선조선"],
        )
        self.assertIn("대선조선", detail["transaction_parties"])
        self.assertNotIn("권민철", detail["transaction_parties"])

    def test_dart_merger_role_prose_does_not_become_a_company(self) -> None:
        document = """
        <TABLE>
          <TR>
            <TD>지엘팜텍(주)(존속회사)</TD>
            <TD>지엘파마(주)(소멸회사)</TD>
          </TR>
        </TABLE>
        <P>
          합병법인(존속회사)인 지엘팜텍 주식회사는
          피합병법인(소멸회사)인 지엘파마 주식회사의 주식을
          100% 소유하고 있습니다.
        </P>
        <P>인 지엘팜텍 주식회사는 피합병법인 (합병회사)</P>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="지엘팜텍",
            report_name="합병등종료보고서(합병)",
        )

        self.assertEqual(
            detail["transaction_party_roles"]["surviving_company"],
            ["지엘팜텍"],
        )
        self.assertEqual(
            detail["transaction_party_roles"]["dissolving_company"],
            ["지엘파마"],
        )
        self.assertEqual(
            detail["transaction_parties"],
            ["지엘팜텍", "지엘파마"],
        )
        self.assertNotIn("합병법인", repr(detail))
        self.assertNotIn("피합병법인", repr(detail))

    def test_dart_spac_merger_cancellation_is_a_failed_ma_event(self) -> None:
        item = NewsItem(
            title=(
                "교보15호스팩 - "
                "기업인수목적회사관련합병취소ㆍ부인사실발생"
            ),
            url="https://dart.fss.or.kr/example-cancellation",
            source="OpenDART",
            published_at=datetime(2026, 7, 31, tzinfo=timezone.utc),
            raw_snippet="기업인수목적회사관련합병취소ㆍ부인사실발생",
            origin="dart",
            metadata={"companies": ["교보15호스팩"]},
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, FAILED_DEAL_STAGE)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertEqual(classified.deal_status, "failed")

    def test_dart_material_fields_are_exposed_for_semantic_correction_diff(self) -> None:
        document = """
        <TABLE>
          <TR><TD>발행회사</TD><TD>회사명</TD><TD>두나무</TD></TR>
          <TR><TD>취득금액(원)</TD><TD>153,200,000,000</TD></TR>
          <TR><TD>취득주식수(주)</TD><TD>1,200,000</TD></TR>
          <TR><TD>취득 후 지분비율(%)</TD><TD>4.0</TD></TR>
          <TR><TD>계약체결일</TD><TD>2026년 5월 28일</TD></TR>
          <TR><TD>대금지급일</TD><TD>2026년 8월 31일</TD></TR>
        </TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="삼성SDS",
            report_name="타법인주식및출자증권취득결정",
        )

        fields = detail["transaction_material_fields"]
        self.assertEqual(fields["target"], "두나무")
        self.assertEqual(fields["transaction_amount"], "153,200,000,000")
        self.assertEqual(fields["share_count"], "1,200,000")
        self.assertEqual(fields["holding_ratio"], "4.0")
        self.assertEqual(fields["contract_date"], "2026년 5월 28일")
        self.assertEqual(fields["payment_date"], "2026년 8월 31일")
        self.assertEqual(fields["parties"][:2], ["삼성SDS", "두나무"])

    def test_dart_correction_summary_uses_after_value(self) -> None:
        document = """
        <TABLE>
          <TR><TD>항목</TD><TD>정정 전</TD><TD>정정 후</TD><TD>정정 사유</TD></TR>
          <TR><TD>합병비율</TD><TD>1:0.50</TD><TD>1:0.60</TD><TD>평가 변경</TD></TR>
          <TR><TD>합병기일</TD><TD>2026년 9월 1일</TD><TD>2026년 10월 1일</TD><TD>일정 변경</TD></TR>
        </TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="한빛산업",
            report_name="[기재정정]주요사항보고서(회사합병결정)",
        )

        fields = detail["transaction_material_fields"]
        self.assertEqual(fields["merger_ratio"], "1:0.60")
        self.assertEqual(fields["effective_date"], "2026년 10월 1일")

    def test_dart_correction_after_column_does_not_leak_to_later_table(self) -> None:
        document = """
        <TABLE>
          <TR><TD>항목</TD><TD>정정 전</TD><TD>정정 후</TD><TD>정정 사유</TD></TR>
          <TR><TD>합병비율</TD><TD>1:0.50</TD><TD>1:0.60</TD><TD>평가 변경</TD></TR>
        </TABLE>
        <TABLE>
          <TR><TD>합병기일</TD><TD>2026년 11월 1일</TD><TD>별도 주석</TD></TR>
        </TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="한빛산업",
            report_name="[기재정정]주요사항보고서(회사합병결정)",
        )

        fields = detail["transaction_material_fields"]
        self.assertEqual(fields["merger_ratio"], "1:0.60")
        self.assertEqual(fields["effective_date"], "2026년 11월 1일")

    def test_generic_sentence_fragments_are_not_companies(self) -> None:
        for value in (
            "껍데기만",
            "보유한",
            "거론되는",
            "취득일자",
            "직위명",
            "제시했다",
            "집행했다",
            "참여해",
            "뒤에도",
            "본업",
        ):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), "")

    def test_secondary_share_sale_valuation_feature_is_not_ma(self) -> None:
        item = _news(
            "[뉴스워커_IB탈탈털기] SB선보 8000억 몸값에 "
            "240억 구주매각…'5배 평가'",
            "앞서 대선조선 인수계약을 체결했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertFalse(is_relevant(item, classified))

    def test_startup_support_program_is_not_a_funding_event(self) -> None:
        item = _news(
            "투자유치 넘어 성장 전략까지…경기혁신센터, "
            "도약기 스타트업 맞춤 지원",
            "경기혁신센터가 스타트업 투자유치 지원사업을 운영한다.",
        )

        classified = classify_item(item, self.queries)

        self.assertFalse(is_relevant(item, classified))

    def test_personal_partial_stake_sale_analysis_is_not_ma(self) -> None:
        item = _news(
            "신동빈 회장, 밸류업 외치더니…롯데쇼핑 지분 매각한 속사정은",
            "신동빈 회장이 보유한 롯데쇼핑 일부 지분을 매각했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertFalse(is_relevant(item, classified))

    def test_acquisition_strategy_update_is_not_promoted_to_confirmed_stage(
        self,
    ) -> None:
        item = _news(
            "에스디바이오, 아스타 인수 전략 유지…사업 시너지 기대",
            "앞서 에스디바이오가 아스타 인수 계약을 체결했다.",
        )

        classified = classify_item(item, self.queries)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")


if __name__ == "__main__":
    unittest.main()
