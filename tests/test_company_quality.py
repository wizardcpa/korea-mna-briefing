from __future__ import annotations

import unittest

from newsclipper.company_extractor import clean_company_candidate, clean_company_candidates, extract_companies
from newsclipper.issues import IssueCluster, issue_debug, issue_key
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import _telegram_cluster_related_companies
from newsclipper.renderers import _company_alias_key


def _news(
    title: str,
    snippet: str = "",
    *,
    companies: list[str] | str | None = None,
    origin: str = "naver_news",
) -> NewsItem:
    metadata = {}
    if companies is not None:
        metadata["companies"] = companies
    return NewsItem(
        title=title,
        url=f"https://example.com/{abs(hash(title))}",
        source="example.com",
        raw_snippet=snippet,
        origin=origin,
        metadata=metadata,
    )


def _classified(
    title: str,
    *,
    companies: list[str] | str,
    stage: str = "진행 중 딜/매각설",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=_news(title, companies=companies),
        stage=stage,
        sector="기타",
        confidence="high",
        score=90,
        summary=title,
    )


class CompanyExtractionQualityTest(unittest.TestCase):
    def test_largest_shareholder_transition_keeps_both_transaction_companies(self) -> None:
        titles = (
            "그래피, 레이 최대주주 오른다…492억원에 지분 26%·경영권 인수",
            "그래피, 레이 최대주주로 변경된다…경영권 인수 절차 착수",
        )

        for title in titles:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title))[:2], ["그래피", "레이"])

    def test_schema_regulator_and_predicate_fragments_are_not_companies(self) -> None:
        item = _news(
            "그래피, 레이 최대주주 오른다",
            companies=[
                "그래피",
                "레이",
                "거래소",
                "한국거래소",
                "가치로",
                "빌려",
                "내역",
                "양도주식수",
                "양수주식수",
            ],
        )

        companies = extract_companies(item)

        self.assertEqual(companies[:2], ["그래피", "레이"])
        self.assertTrue(
            {
                "거래소",
                "한국거래소",
                "가치로",
                "빌려",
                "내역",
                "양도주식수",
                "양수주식수",
            }.isdisjoint(companies)
        )

    def test_quoted_descriptor_before_funding_company_is_not_the_company(self) -> None:
        item = _news("'바이오항공유 원료' 그린다, 49억 프리 A2 투자 유치")

        companies = extract_companies(item)

        self.assertIn("그린다", companies)
        self.assertNotIn("바이오항공유 원료", companies)

    def test_gabia_article_does_not_promote_sentence_fragments(self) -> None:
        item = _news(
            "맥쿼리운용, 가비아 주식 공개매수 추진…인수 후 자진상폐",
            "인수하는 3명은 매매대금을 지급하고 맥쿼리자산운용이 가비아를 인수한다.",
        )

        companies = extract_companies(item)

        self.assertEqual(companies[:2], ["맥쿼리운용", "가비아"])
        self.assertIn("맥쿼리자산운용", companies)
        self.assertTrue({"3명", "인수하", "매매대금"}.isdisjoint(companies))

    def test_control_transfer_keeps_counterparty_and_drops_payment_words(self) -> None:
        item = _news(
            "스모트로닉, 최대주주 변경 수반 주식양수도 계약 체결",
            "최대주주가 퓨트로닉에게 주식을 양도하는 계약이며 대금은 추후 지급한다.",
        )

        self.assertEqual(extract_companies(item), ["스모트로닉", "퓨트로닉"])

    def test_possessive_target_and_multiple_transaction_parties_are_kept(self) -> None:
        cases = [
            ("블랙스톤, 퓨트로닉의 경영권 인수", ["블랙스톤", "퓨트로닉"]),
            ("대한항공·아시아나 기업결합", ["대한항공", "아시아나"]),
            ("공정위, 한빛산업-미래로지스 기업결합", ["한빛산업", "미래로지스"]),
            ("한빛산업과 미래로지스 합병", ["한빛산업", "미래로지스"]),
            ("공정위, 한빛산업의 미래로지스 인수 승인", ["한빛산업", "미래로지스"]),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), expected)

    def test_transaction_particles_are_consumed_by_context_patterns(self) -> None:
        cases = [
            ("인피니티가 투자 유치", "인피니티"),
            ("메가가 투자 유치", "메가"),
            ("퓨트로닉이 지분 매각", "퓨트로닉"),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), [expected])

    def test_dative_particle_variant_is_dropped_when_base_company_is_known(self) -> None:
        item = _news(
            "홈플 익스프레스, NS홈쇼핑 인수 완료",
            "홈플러스 익스프레스 운영 법인이 NS홈쇼핑에 인수됐다.",
        )

        companies = extract_companies(item)

        self.assertIn("NS홈쇼핑", companies)
        self.assertNotIn("NS홈쇼핑에", companies)

    def test_multiword_investor_names_and_numeric_brand_are_preserved(self) -> None:
        cases = [
            ("MBK 파트너스, 가비아 인수", ["MBK 파트너스", "가비아"]),
            ("베인 캐피탈, 가비아 인수", ["베인 캐피탈", "가비아"]),
            ("어피너티 에쿼티 파트너스, 가비아 인수", ["어피너티 에쿼티 파트너스", "가비아"]),
            ("스톤브릿지 벤처스, 인피니티 투자 유치", ["스톤브릿지 벤처스", "인피니티"]),
            ("신한 벤처투자, 인피니티 투자 유치", ["신한 벤처투자", "인피니티"]),
            ("8퍼센트, 100억원 투자 유치", ["8퍼센트"]),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), expected)

    def test_multiword_descriptors_are_not_part_of_investor_names(self) -> None:
        cases = [
            ("글로벌 사모펀드 MBK 파트너스, 가비아 인수", ["MBK 파트너스", "가비아"]),
            ("투자자 MBK 파트너스는 가비아를 인수", ["가비아", "MBK 파트너스"]),
            ("세계 최대 자산운용사 맥쿼리 자산운용, 가비아 인수", ["맥쿼리 자산운용", "가비아"]),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), expected)

    def test_acronym_companies_and_amount_adjacent_subjects_are_kept(self) -> None:
        cases = [
            ("LG CNS, 대상회사 인수", ["LG CNS"]),
            ("CJ ENM, 대상회사 인수", ["CJ ENM"]),
            ("SK C&C, 대상회사 인수", ["SK C&C"]),
            ("인피니티 1500만달러 투자 유치", ["인피니티"]),
            ("AI 스타트업 인피니티 1500만달러 투자 유치", ["인피니티"]),
            ("퓨트로닉 주식 100% 취득", ["퓨트로닉"]),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), expected)

    def test_funding_generic_words_and_percentage_values_are_not_companies(self) -> None:
        for title in [
            "스타트업 투자 유치",
            "100억원 규모로 투자 유치",
            "추가로 투자 유치",
            "최종 투자 유치",
            "신규 투자 유치",
        ]:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), [])

        self.assertEqual(extract_companies(_news("8퍼센트, 100억원 투자 유치")), ["8퍼센트"])
        self.assertEqual(extract_companies(_news("인피니티, 8퍼센트 투자 유치")), ["인피니티"])
        self.assertEqual(extract_companies(_news("피투자기업, 8퍼센트 지분 인수")), [])

    def test_generic_role_phrases_do_not_become_company_names(self) -> None:
        for title in ["국내 기업 인수", "글로벌 업체 매각", "제약사 합병", "운용사 인수"]:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), [])

    def test_quoted_leading_company_is_kept(self) -> None:
        for title in [
            "'가비아', 맥쿼리가 공개매수",
            "‘가비아’, 맥쿼리가 공개매수",
            "[단독] ‘가비아’, 맥쿼리가 공개매수",
        ]:
            with self.subTest(title=title):
                self.assertEqual(extract_companies(_news(title)), ["가비아", "맥쿼리"])

    def test_funding_subject_outranks_amount_and_round_words(self) -> None:
        item = _news(
            "AI 인프라 스타트업 인피니티, 1500만달러 투자 유치",
            "기업가치는 상승했고 라운드가 마무리됐다.",
            companies=["1500만달러", "가치", "라운드", "인피니티"],
        )

        self.assertEqual(extract_companies(item), ["인피니티"])

    def test_company_names_ending_in_korean_particles_are_not_truncated(self) -> None:
        for name in ["카카오페이", "11번가", "메가", "3M", "IMM PE"]:
            with self.subTest(name=name):
                self.assertEqual(clean_company_candidate(name), name)

        item = _news("얼라인에 시달리던 가비아…백기사 맥쿼리가 공개매수")
        self.assertIn("맥쿼리", extract_companies(item))
        self.assertNotIn("맥쿼리가", extract_companies(item))
        item = _news(
            "행동주의에 시달린 가비아 맥쿼리운용에 경영권 매각",
            companies=["맥쿼리운용에"],
        )
        self.assertNotIn("맥쿼리운용에", extract_companies(item))

        self.assertEqual(clean_company_candidates(["카카오페이", "카카오페"])[0], "카카오페이")
        self.assertEqual(clean_company_candidates(["11번가", "11번"])[0], "11번가")
        self.assertEqual(
            extract_companies(_news("카카오페이, 타사 인수", companies=["카카오페"])),
            ["카카오페이"],
        )
        self.assertEqual(
            extract_companies(_news("11번가, 타사 인수", companies=["11번"])),
            ["11번가"],
        )

    def test_observed_non_company_candidates_are_rejected(self) -> None:
        noise = {
            "3명",
            "2인",
            "1500만달러",
            "327만248주",
            "인수하",
            "양도하",
            "매매대금",
            "대금",
            "가치",
            "라운드",
            "유지하",
            "한다",
            "B사",
            "코스닥시장본부",
            "경영권",
            "안성공장",
            "ETF",
            "USA",
            "이수만",
            "공동대표진",
            "병행해",
            "법령상",
            "선정했다",
            "대표로",
            "부회장",
            "투자와",
        }

        self.assertEqual({value for value in noise if clean_company_candidate(value)}, set())

    def test_corporate_suffix_particle_is_normalized_without_damaging_brand(self) -> None:
        self.assertEqual(clean_company_candidate("폴리펩타이드그룹과"), "폴리펩타이드그룹")
        self.assertEqual(clean_company_candidate("맥쿼리자산운용에"), "맥쿼리자산운용")
        self.assertEqual(clean_company_candidate("카카오페이"), "카카오페이")

    def test_issue_identity_uses_cleaned_funding_company(self) -> None:
        item = _classified(
            "AI 인프라 스타트업 인피니티, 1500만달러 투자 유치",
            companies=["1500만달러", "가치", "라운드", "인피니티"],
            stage="VC/스타트업 투자",
        )

        self.assertEqual(issue_key(item), "funding:인피니티")
        self.assertEqual(issue_debug(item)["canonical_entities"], ["인피니티"])

    def test_string_company_metadata_is_one_company_not_characters(self) -> None:
        item = _classified("가비아 공개매수", companies="가비아")

        self.assertEqual(issue_key(item), "company:가비아|deal")
        self.assertEqual(issue_debug(item)["canonical_entities"], ["가비아"])

    def test_issue_key_deduplicates_canonical_aliases_before_limiting_parties(self) -> None:
        item = _classified(
            "두 항공사 거래 검토",
            companies=["아시아나", "아시아나항공", "대한항공"],
        )

        self.assertEqual(issue_key(item), "company:대한항공|아시아나항공|deal")
        self.assertEqual(issue_debug(item)["canonical_entities"], ["아시아나항공", "대한항공"])


class TelegramRelatedCompanyQualityTest(unittest.TestCase):
    def test_cluster_uses_valid_counterparties_and_suppresses_aliases_and_noise(self) -> None:
        primary = _classified(
            "맥쿼리운용, 가비아 주식 공개매수 추진…인수 후 자진상폐",
            companies=["맥쿼리운용", "맥쿼리", "3명", "인수하", "매매대금"],
        )
        align = _classified(
            "얼라인, 가비아 공개매수 절차 문제 제기",
            companies=["얼라인", "얼라인파트너스", "유지하", "가비아"],
        )
        dck = _classified(
            "가비아, 맥쿼리와 손잡고 자진 상장폐지 추진",
            companies=["디씨케이인베스트먼트", "맥쿼리PE", "한다"],
        )
        cluster = IssueCluster(key="gabia", representative=primary, items=[primary, align, dck])

        self.assertEqual(
            _telegram_cluster_related_companies(cluster),
            ["얼라인파트너스"],
        )

    def test_title_alias_is_not_repeated_as_related_company(self) -> None:
        item = _classified(
            "대원저축은행 인수 추진",
            companies=["대원상호저축은행", "인수하"],
        )
        cluster = IssueCluster(key="daewon", representative=item, items=[item])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_known_canonical_title_aliases_are_not_repeated(self) -> None:
        cases = [
            ("삼성바이오, 폴리펩타이드 인수", "삼성바이오로직스"),
            ("아시아나 합병 승인", "아시아나항공"),
            ("아모레, 생산시설 매각", "아모레퍼시픽"),
            ("롯데손보 매각 검토", "롯데손해보험"),
        ]
        for title, formal_name in cases:
            with self.subTest(title=title):
                item = _classified(title, companies=[formal_name])
                cluster = IssueCluster(key=formal_name, representative=item, items=[item])
                self.assertNotIn(formal_name, _telegram_cluster_related_companies(cluster))

    def test_distinct_suffix_companies_are_not_collapsed(self) -> None:
        item = _classified(
            "대상 기업 거래 검토",
            companies=["한빛파트너스", "한빛인베스트먼트"],
        )
        cluster = IssueCluster(key="hanbit", representative=item, items=[item])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])
        self.assertNotEqual(_company_alias_key("Stripe"), _company_alias_key("Stri"))
        self.assertNotEqual(_company_alias_key("Skype"), _company_alias_key("Sky"))

    def test_background_companies_without_current_title_roles_are_hidden(self) -> None:
        cases = [
            (
                "두산타워",
                [
                    _classified(
                        "이지스운용, 두산타워 인수 완료",
                        companies=["이지스운용", "두산타워", "키움투자자산운용"],
                    ),
                    _classified(
                        "동대문 두산타워 새주인 됐다…이지스운용 9000억 인수",
                        companies=["이지스운용", "두산타워", "키움투자자산운용"],
                    ),
                ],
            ),
            (
                "KDB생명",
                [
                    _classified(
                        "KDB생명 본입찰 임박…흥국·한투 유력설",
                        companies=["애큐온저축은행", "애큐온캐피탈"],
                    )
                ],
            ),
            (
                "롯데렌탈",
                [
                    _classified(
                        "롯데렌탈 재매각…한국타이어 새주인 후보",
                        companies=["한국앤컴퍼니", "한온시스템"],
                    )
                ],
            ),
        ]
        for key, items in cases:
            with self.subTest(key=key):
                cluster = IssueCluster(
                    key=key,
                    representative=items[0],
                    items=items,
                )
                self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_alias_ranking_counts_supporting_articles_not_variants(self) -> None:
        primary = _classified("대상 기업 매각 검토", companies=[])
        primary.score = 100
        primary.stage = "확정 딜/공시"
        aliases = _classified(
            "첫 번째 관련 보도",
            companies=["맥쿼리", "맥쿼리운용", "맥쿼리PE"],
        )
        counterparty_one = _classified(
            "퓨트로닉, 대상 기업 인수 참여",
            companies=["퓨트로닉"],
        )
        counterparty_two = _classified(
            "대상 기업 인수전에 퓨트로닉 합류",
            companies=["퓨트로닉"],
        )
        cluster = IssueCluster(
            key="support-count",
            representative=primary,
            items=[primary, aliases, counterparty_one, counterparty_two],
        )

        self.assertEqual(_telegram_cluster_related_companies(cluster)[0], "퓨트로닉")

    def test_outdated_bidder_is_hidden_after_preferred_bidder_selection(self) -> None:
        primary = _classified(
            "이음PE, 디앤티 인수 우선협상대상자 선정",
            companies=["이음PE", "디앤티"],
        )
        older_bid = _classified(
            "디앤티 인수전에 제네시스PE도 참전…숏리스트 선정 예정",
            companies=["디앤티", "제네시스PE"],
        )
        cluster = IssueCluster(
            key="dnt",
            representative=primary,
            items=[primary, older_bid],
        )

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_failed_supporting_bidder_is_hidden_after_deal_completion(self) -> None:
        primary = _classified(
            "이음PE, 타깃B 인수 완료",
            companies=["이음PE", "타깃B"],
            stage="확정 딜/공시",
        )
        primary.deal_status = "completed"
        failed_support = _classified(
            "제네시스PE, 타깃B 인수 무산",
            companies=["제네시스PE", "타깃B"],
            stage="딜 무산/후속",
        )
        failed_support.deal_status = "failed"
        cluster = IssueCluster(
            key="target-b",
            representative=primary,
            items=[primary, failed_support],
        )

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_valid_company_without_corporate_suffix_is_kept(self) -> None:
        cases = [
            ("스모트로닉, 최대주주 변경 수반 주식양수도 계약 체결", "퓨트로닉"),
            ("협동 호러게임 개발사 하이퍼센트, 시드 투자 유치", "스페로아"),
            ("얼라인파트너스 vs. SM 주주행동주의 사례", "하이브"),
        ]
        for title, related in cases:
            with self.subTest(related=related):
                item = _classified(title, companies=[related, "라운드", "경영진"])
                item.item.metadata["transaction_parties"] = [related]
                cluster = IssueCluster(key=related, representative=item, items=[item])
                self.assertEqual(_telegram_cluster_related_companies(cluster), [related])

    def test_single_article_generic_korean_tokens_are_not_shown_as_related_companies(self) -> None:
        item = _classified(
            "인수 후보 검토",
            companies=["가비아", "사업", "부문", "병행해"],
        )
        cluster = IssueCluster(key="low-confidence", representative=item, items=[item])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_repeated_generic_nouns_are_not_promoted_by_cross_article_count(self) -> None:
        first = _classified("첫 거래 보도", companies=["사업", "부문", "소재"])
        second = _classified("후속 거래 보도", companies=["사업", "부문", "소재"])
        cluster = IssueCluster(key="generic-repeat", representative=first, items=[first, second])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_repeated_unverified_fragments_do_not_become_companies(self) -> None:
        first = _classified("거래 관심도 새롭게 높아져", companies=["관심도", "새롭게"])
        second = _classified("시장 관심도 새롭게 부각", companies=["관심도", "새롭게"])
        cluster = IssueCluster(key="fragment-repeat", representative=first, items=[first, second])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_repeated_dry_run_fragments_are_not_promoted_as_companies(self) -> None:
        fragments = [
            "글로벌",
            "1분기",
            "방식만으로도",
            "상장폐지와",
            "내역",
            "말했다.동아쏘시오홀딩스",
        ]
        first = _classified("첫 거래 보도", companies=fragments)
        second = _classified("후속 거래 보도", companies=fragments)
        cluster = IssueCluster(
            key="dry-run-noise",
            representative=first,
            items=[first, second],
        )

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_joined_party_label_is_not_shown_as_a_third_company(self) -> None:
        item = _classified(
            "동아쏘시오홀딩스, 동아제약 흡수합병 결정",
            companies=[
                "동아쏘시오홀딩스",
                "동아제약",
                "동아쏘시오홀딩스-동아제약",
            ],
        )
        cluster = IssueCluster(key="donga", representative=item, items=[item])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])

    def test_unlabeled_person_in_dart_seller_role_is_not_a_related_company(self) -> None:
        item = _classified(
            "신스틸 - 타법인주식및출자증권취득결정",
            companies=["신스틸", "이상준"],
        )
        item.item.origin = "dart"
        item.item.metadata["transaction_parties"] = ["신스틸", "이상준"]
        item.item.metadata["transaction_party_roles"] = {"seller": ["이상준"]}
        cluster = IssueCluster(key="sindsteel", representative=item, items=[item])

        self.assertEqual(_telegram_cluster_related_companies(cluster), [])


if __name__ == "__main__":
    unittest.main()
