from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.issues import cluster_items, issue_key
from newsclipper.item_quality import representative_quality
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.taxonomy import EVENT_MNA, GEO_DOMESTIC, ROLE_TRANSACTION


def _news(title: str, snippet: str = "", *, companies: list[str] | None = None) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/{abs(hash(title))}",
        source="example.com",
        published_at=datetime(2026, 7, 20, 9, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin="naver_news",
        metadata={"companies": companies or []},
    )


def _classified(
    title: str,
    *,
    stage: str,
    companies: list[str],
    snippet: str = "",
    score: int = 65,
    source: str = "example.com",
) -> ClassifiedItem:
    item = _news(title, snippet, companies=companies)
    item.source = source
    return ClassifiedItem(
        item=item,
        stage=stage,
        sector="기타",
        confidence="보통",
        score=score,
        summary=title,
    )


def _mark_domestic_transaction(*items: ClassifiedItem) -> None:
    for item in items:
        item.event_type = EVENT_MNA
        item.geography = GEO_DOMESTIC
        item.story_role = ROLE_TRANSACTION


class July21FundingQualityTest(unittest.TestCase):
    def test_obvious_policy_event_and_market_noise_is_not_vc_funding(self) -> None:
        queries = load_queries()
        noise = [
            _news(
                "전남광주시 '2030년 투자 200조·소득 4만 달러 목표'",
                "대전환기획위가 특별시 청사진과 지역경제 육성 목표를 발표했다.",
            ),
            _news(
                "경남스타트업 IR(A.C.E) 경진대회 오픈리그 참여기업 모집",
                "지역 스타트업의 투자유치 역량을 지원하는 경진대회다.",
            ),
            _news(
                "모터스포츠부터 여자배구까지…기업 스포츠 마케팅 확대",
                "기업의 전략적 투자와 브랜드 스폰서십 동향을 다뤘다.",
            ),
            _news(
                "국산 NPU, 클라우드 타고 확산…AI 추론 시장 '탈GPU' 경쟁",
                "AI 스타트업과 벤처투자 업계의 시장 경쟁을 분석했다.",
            ),
            _news(
                "한울반도체, AI MLCC 전수검사 시스템 개발 완료",
                "투자유치 이력이 있는 스타트업의 제품 개발 소식이다.",
            ),
            _news(
                "'세금 탓에 투자·고용 위축'…기업승계 특별법 입법 탄력받나",
                "특정 회사의 경영권 변동이 아닌 일반 입법 논의다.",
            ),
            _news("에버커머스(EVCM), 분기 실적 개선"),
            _news("글로벌 VC, 한국이 기회다…투자시장 전망"),
            _news("초장기펀드 경업금지 완화 필요"),
            _news("15년 초장기펀드 도입 논의"),
        ]

        for item in noise:
            with self.subTest(title=item.title):
                classified = classify_item(item, queries)
                self.assertFalse(is_relevant(item, classified))

    def test_actual_july21_korean_funding_events_are_preserved(self) -> None:
        queries = load_queries()
        actual = [
            _news(
                "아이메디텍, 시리즈B 투자 유치..한국투자증권·IBK기업은행 등 참여",
                "아이메디텍이 시리즈B 투자를 유치했다.",
            ),
            _news(
                "협동 호러게임 '백룸컴퍼니' 개발사 하이퍼센트, 시드 투자 유치",
                "하이퍼센트가 시드 투자를 유치했다.",
            ),
            _news(
                "정형데이터 AI 모델 개발 넘즈에이아이, 40억원 투자 유치",
                "넘즈에이아이가 신규 투자를 유치했다.",
            ),
        ]

        for item in actual:
            with self.subTest(title=item.title):
                classified = classify_item(item, queries)
                self.assertEqual(classified.stage, "VC/스타트업 투자")
                self.assertTrue(is_relevant(item, classified))

    def test_company_specific_kosdaq_preliminary_application_is_preserved(self) -> None:
        items = [
            _news("에버온, 코스닥 상장 예비심사 신청…전기차 충전 시장 주목"),
            _news("코스닥 상장예심 신청 2곳 접수…전기차 충전업체 에버온 IPO 도전"),
        ]

        for item in items:
            with self.subTest(title=item.title):
                classified = classify_item(item, load_queries())
                self.assertEqual(classified.stage, "VC/스타트업 투자")
                self.assertTrue(is_relevant(item, classified))

    def test_concrete_amount_acquisition_survives_without_search_snippet(self) -> None:
        item = _news("삼성바이오로직스, 스위스 폴리펩타이드 2.7조원 인수")

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "확정 딜/공시")
        self.assertTrue(is_relevant(item, classified))

    def test_debt_amount_and_acquisition_concern_is_not_a_confirmed_deal(self) -> None:
        concern = _news("부채 2800억 떠안고 유통업 존속? 대백 인수 '우려 섞인 시선'")
        sale_process = _news("'경영권 매각' 수순 대구백화점…매각 방식 두고 설왕설래")

        concern_result = classify_item(concern, load_queries())
        sale_result = classify_item(sale_process, load_queries())

        self.assertFalse(is_relevant(concern, concern_result))
        self.assertEqual(sale_result.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(sale_process, sale_result))

    def test_failed_contract_deposit_is_not_labeled_as_newly_confirmed(self) -> None:
        item = _news("[단독] 현대운용, 민국저축은행 인수계약금 100억 몰취")

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "딜 무산/후속")
        self.assertTrue(is_relevant(item, classified))

    def test_generic_funding_requires_startup_or_round_evidence(self) -> None:
        generic = _news("알파AI, 100억원 자금조달 완료")
        round_backed = _news(
            "알파AI, 100억원 자금조달 완료",
            "알파AI가 시리즈A 투자 유치를 완료했다.",
        )

        generic_classified = classify_item(generic, load_queries())
        round_classified = classify_item(round_backed, load_queries())

        self.assertFalse(is_relevant(generic, generic_classified))
        self.assertEqual(round_classified.stage, "VC/스타트업 투자")
        self.assertTrue(is_relevant(round_backed, round_classified))

    def test_non_vc_financing_instruments_are_not_startup_funding(self) -> None:
        items = [
            _news("알파AI, 회사채 발행으로 100억원 자금조달 완료"),
            _news("알파AI, 은행 대출로 100억원 자금조달 완료"),
            _news("알파AI, 100억원 차입으로 자금조달 완료"),
            _news("알파AI, PF로 100억원 자금조달 완료"),
            _news("알파AI, 유상증자로 100억원 자금조달 완료"),
            _news("알파AI, 전환사채(CB)로 100억원 자금조달 완료"),
        ]

        for item in items:
            with self.subTest(title=item.title):
                classified = classify_item(item, load_queries())
                self.assertEqual(classified.stage, "확인 필요")
                self.assertFalse(is_relevant(item, classified))

    def test_non_vc_financing_disclosed_only_in_snippet_is_not_startup_funding(self) -> None:
        snippets = [
            "이번 자금은 회사채 발행으로 마련했다.",
            "은행 대출을 통해 조달했다.",
            "운영자금을 차입했다.",
            "부동산 PF 금융을 실행했다.",
            "일반공모 유상증자로 조달했다.",
        ]

        for snippet in snippets:
            with self.subTest(snippet=snippet):
                item = _news("알파AI, 100억원 자금조달 완료", snippet)
                classified = classify_item(item, load_queries())

                self.assertEqual(classified.stage, "확인 필요")
                self.assertFalse(is_relevant(item, classified))

    def test_explicit_vc_raise_is_kept_when_implemented_through_rights_offering(self) -> None:
        item = _news("알파AI, 시리즈A 투자 유치…제3자배정 유상증자")

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "VC/스타트업 투자")
        self.assertTrue(is_relevant(item, classified))

    def test_named_activism_cases_are_governance_but_general_profiles_stay_out(self) -> None:
        queries = load_queries()
        case = _news("[한국에서의 주주행동주의 사례 ②] 얼라인파트너스 vs. SM(2022-2023년)")
        classified = classify_item(case, queries)
        self.assertEqual(classified.event_type, "governance")
        self.assertTrue(is_relevant(case, classified))
        noise = [
            _news("인수금융 강자로 떠오른 우리투자증권…시너지 효과 톡톡"),
            _news("롯데·CJ·한화 오너 3·4세, ‘밥상’에서 붙었다"),
        ]

        for item in noise:
            with self.subTest(title=item.title):
                classified = classify_item(item, queries)
                self.assertFalse(is_relevant(item, classified))

    def test_existing_acquisition_financing_maturity_is_not_a_new_deal(self) -> None:
        item = _news("고배당에 체력 빠진 한샘…8000억 인수금융 만기 ‘먹구름’")

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "확인 필요")
        self.assertFalse(is_relevant(item, classified))

    def test_active_acquisition_financing_for_a_named_deal_is_preserved(self) -> None:
        item = _news("센트로이드, 애큐온 인수를 위한 1000억원 인수금융 조달 추진")

        classified = classify_item(item, load_queries())

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertTrue(is_relevant(item, classified))


class July21IssueIdentityTest(unittest.TestCase):
    def test_strategic_funding_wording_and_vc_wording_merge(self) -> None:
        items = [
            _classified(
                "데이터브릭스, 기업가치 1,880억 달러로 전략적 투자 유치 가속",
                stage="전략적 투자",
                companies=["데이터브릭스"],
            ),
            _classified(
                "데이터브릭스, 기업가치 1880억 달러 규모 투자 유치 추진",
                stage="VC/스타트업 투자",
                companies=["데이터브릭스"],
            ),
        ]

        self.assertEqual(issue_key(items[0]), "funding:데이터브릭스")
        self.assertEqual(issue_key(items[0]), issue_key(items[1]))
        self.assertEqual(len(cluster_items(items)), 1)

    def test_daegu_department_store_name_variants_merge(self) -> None:
        items = [
            _classified(
                "'경영권 매각' 수순 대구백화점…매각 방식 두고 설왕설래",
                stage="확정 딜/공시",
                companies=["대구백화점", "화성산업"],
            ),
            _classified(
                "부채 2800억 떠안고 유통업 존속? 대백 인수 '우려 섞인 시선'",
                stage="확정 딜/공시",
                companies=["대백", "화성산업"],
            ),
        ]

        self.assertEqual(issue_key(items[0]), issue_key(items[1]))
        self.assertEqual(len(cluster_items(items)), 1)

    def test_short_daebaek_alias_does_not_match_maximum_hundred_million_phrase(self) -> None:
        unrelated = _classified(
            "A사, 최대 백억원에 B사 인수",
            stage="확정 딜/공시",
            companies=["A사", "B사"],
        )

        self.assertNotIn("대구백화점", issue_key(unrelated))
        self.assertNotIn("대구백화점", str(unrelated.item.metadata))

    def test_exchange_metadata_does_not_merge_unrelated_ipo_articles(self) -> None:
        items = [
            _classified(
                "한국거래소, 코스닥 상장예비심사 3개사 승인",
                stage="VC/스타트업 투자",
                companies=["한국거래소"],
            ),
            _classified(
                "인제니아테라퓨틱스 수요예측…공모주 청약",
                stage="VC/스타트업 투자",
                companies=["한국거래소"],
            ),
        ]

        self.assertNotEqual(issue_key(items[0]), issue_key(items[1]))
        self.assertEqual(len(cluster_items(items)), 2)

    def test_numz_ai_spelling_variants_merge(self) -> None:
        items = [
            _classified(
                "정형데이터 AI 모델 개발 넘즈에이아이, 40억원 투자 유치",
                stage="VC/스타트업 투자",
                companies=["넘즈에이아이"],
            ),
            _classified(
                "엔비디아도 노린 정형 데이터AI…넘즈AI, 40억 투자 유치",
                stage="VC/스타트업 투자",
                companies=["넘즈AI"],
            ),
        ]

        self.assertEqual(issue_key(items[0]), issue_key(items[1]))
        self.assertEqual(len(cluster_items(items)), 1)

    def test_everon_ipo_headline_variants_merge(self) -> None:
        items = [
            _classified(
                "에버온, 코스닥 상장 예비심사 신청…전기차 충전 시장 주목",
                stage="VC/스타트업 투자",
                companies=["에버온"],
            ),
            _classified(
                "한국거래소, 코스닥 상장예비심사 신청 접수…에버온 포함",
                stage="VC/스타트업 투자",
                companies=["에버온"],
            ),
            _classified(
                "코스닥 상장예심 신청 접수…전기차 충전업체 에버온 IPO 도전",
                stage="VC/스타트업 투자",
                companies=["에버온"],
            ),
        ]

        self.assertEqual(len({issue_key(item) for item in items}), 1)
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertIs(clusters[0].representative, items[0])


class July21EditorialRankingTest(unittest.TestCase):
    def test_failed_deposit_story_does_not_beat_large_confirmed_acquisition(self) -> None:
        failed = _classified(
            "[단독] 현대운용, 민국저축은행 인수계약금 100억 몰취",
            stage="딜 무산/후속",
            companies=["현대운용", "민국저축은행"],
            score=26,
        )
        confirmed = _classified(
            "삼성바이오로직스, 국내 폴리펩타이드 생산업체 2.7조원 인수",
            stage="확정 딜/공시",
            companies=["삼성바이오로직스", "폴리펩타이드코리아"],
            score=65,
        )
        _mark_domestic_transaction(failed, confirmed)

        self.assertIs(_select_top_items([failed, confirmed], 1)[0], confirmed)

    def test_material_confirmed_deals_beat_generic_control_filing_headline(self) -> None:
        candidates = [
            _classified(
                "한빛테크, 최대주주 변경 수반 주식양수도 계약 체결",
                stage="확정 딜/공시",
                companies=["한빛테크", "새봄홀딩스"],
                snippet="한빛테크 최대주주 변경 계약이다.",
                score=65,
            ),
            _classified(
                "삼성바이오로직스, 국내 폴리펩타이드 생산업체 2.7조원 인수",
                stage="확정 딜/공시",
                companies=["삼성바이오로직스", "폴리펩타이드코리아"],
                score=40,
            ),
            _classified(
                "[Invest]한빛PE, 퓨트로닉 경영권 인수 계약…기업가치 약 1조원 평가",
                stage="확정 딜/공시",
                companies=["한빛PE", "퓨트로닉"],
                score=40,
            ),
            _classified(
                "새봄PE, 가비아 6276억원에 인수 추진…공개매수 후 상장폐지",
                stage="확정 딜/공시",
                companies=["새봄PE", "가비아"],
                score=65,
            ),
        ]
        _mark_domestic_transaction(*candidates)

        top_titles = [item.item.title for item in _select_top_items(candidates, 3)]

        self.assertTrue(any("삼성바이오로직스" in title for title in top_titles))
        self.assertTrue(any("한빛PE" in title for title in top_titles))
        self.assertFalse(any("한빛테크" in title for title in top_titles))

    def test_complete_blackstone_headline_beats_generic_change_notice(self) -> None:
        complete = _classified(
            "[Invest]블랙스톤, 퓨트로닉 경영권 인수 계약…기업가치 약 1조원 평가",
            stage="확정 딜/공시",
            companies=["블랙스톤", "퓨트로닉"],
            score=40,
        )
        generic = _classified(
            "스모트로닉, 최대주주 변경 수반 주식양수도 계약 체결",
            stage="확정 딜/공시",
            companies=["스모트로닉", "퓨트로닉"],
            score=65,
        )

        self.assertGreater(representative_quality(complete), representative_quality(generic))


if __name__ == "__main__":
    unittest.main()
