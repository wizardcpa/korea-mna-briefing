from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.company_extractor import (
    clean_company_candidate,
    extract_companies,
)
from newsclipper.issues import (
    canonical_company_name,
    cluster_event_id,
    cluster_items,
    issue_debug,
    issue_key,
)
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight


KST = timezone(timedelta(hours=9))


def _classified(
    title: str,
    *,
    index: int,
    origin: str = "naver_news",
    metadata: dict | None = None,
    raw_snippet: str | None = None,
):
    item = NewsItem(
        title=title,
        url=f"https://example.com/july28-{index}",
        source="OpenDART" if origin == "dart" else "example.com",
        published_at=datetime(2026, 7, 28, 0, tzinfo=KST)
        + timedelta(minutes=index),
        raw_snippet=raw_snippet if raw_snippet is not None else title,
        origin=origin,
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


class July28EventIdentityTest(unittest.TestCase):
    def test_sfc_english_and_korean_names_share_one_ipo_event(self) -> None:
        items = [
            _classified(
                "코스피 IPO 물꼬…SFC, 상장 예비심사 신청",
                index=700,
            ),
            _classified(
                "에스에프씨, 코스피 상장예비심사 청구",
                index=701,
            ),
        ]

        preflight = run_daily_preflight(items)

        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(len(preflight.clusters[0].items), 2)
        self.assertEqual(
            history_event_id(preflight.clusters[0]),
            "event:capital-market:에스에프씨:ipo",
        )

    def test_unregistered_acronym_and_hangul_spelling_share_one_ipo_event(self) -> None:
        items = [
            _classified(
                "XYZ, 코스피 상장예비심사 청구",
                index=702,
            ),
            _classified(
                "엑스와이제트, 코스피 상장 예비심사 신청",
                index=703,
            ),
        ]

        preflight = run_daily_preflight(items)

        self.assertEqual(len(preflight.clusters), 1)
        self.assertEqual(len(preflight.clusters[0].items), 2)
        self.assertEqual(
            history_event_id(preflight.clusters[0]),
            "event:capital-market:엑스와이제트:ipo",
        )
        self.assertEqual(
            preflight.diagnostics["entity_identity_groups"],
            [
                {
                    "entity_id": "entity:name:엑스와이제트",
                    "canonical_name": "엑스와이제트",
                    "observed_names": ["XYZ", "엑스와이제트"],
                    "resolution_sources": ["acronym-pronunciation"],
                    "official_entity_ids": [],
                    "article_count": 2,
                }
            ],
        )

    def test_same_acronym_company_does_not_merge_different_event_types(self) -> None:
        ipo = _classified(
            "XYZ, 코스피 상장예비심사 청구",
            index=704,
        )
        acquisition = _classified(
            "엑스와이제트, 한빛테크 인수 계약 체결",
            index=705,
            metadata={
                "transaction_parties": ["엑스와이제트", "한빛테크"],
                "transaction_type": "acquisition",
            },
        )

        clusters = cluster_items([ipo, acquisition])

        self.assertEqual(len(clusters), 2)
        self.assertNotEqual(issue_key(ipo), issue_key(acquisition))

    def test_official_dart_reference_becomes_internal_entity_id(self) -> None:
        item = _classified(
            "한빛테크, 코스닥 상장예비심사 청구",
            index=706,
            metadata={
                "entity_refs": [
                    {
                        "entity_id": "dart:00123456",
                        "name": "한빛테크",
                        "kind": "company",
                        "role": "issuer",
                        "identifiers": {
                            "dart_corp_code": "00123456",
                        },
                    }
                ]
            },
        )

        debug = issue_debug(item)

        self.assertIn("dart:00123456", debug["entity_ids"])
        self.assertEqual(
            debug["official_entity_ids"],
            ["dart:00123456"],
        )

    def test_same_official_id_clusters_korean_and_english_issuer_names(self) -> None:
        reference_id = "dart:00123456"
        items = [
            _classified(
                "AlphaBio, 코스닥 상장예비심사 청구",
                index=707,
                metadata={
                    "entity_refs": [
                        {
                            "entity_id": reference_id,
                            "name": "AlphaBio",
                        }
                    ]
                },
            ),
            _classified(
                "알파바이오, 코스닥 상장 예비심사 신청",
                index=708,
                metadata={
                    "entity_refs": [
                        {
                            "entity_id": reference_id,
                            "name": "알파바이오",
                        }
                    ]
                },
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:capital-market:알파바이오:ipo",
        )

    def test_sale_process_is_target_centered_and_preferred_bidder_wins(self) -> None:
        preferred = _classified(
            "이음PE, 의료용 영상장비社 디앤티 인수 우선협상대상자 선정",
            index=1,
        )
        shortlist = _classified(
            "디앤티 인수전에 제네시스PE도 참전…빠르면 이달 내 숏리스트 선정",
            index=2,
        )
        # Raw article score must not let an earlier process step replace the
        # newly selected preferred bidder.
        preferred.score = 1
        shortlist.score = 999

        clusters = cluster_items([shortlist, preferred])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:디앤티",
        )
        self.assertIs(clusters[0].representative, preferred)
        self.assertIn("status:preferred-bidder", material_event_facts(clusters[0]))

    def test_sk_siltron_title_variants_are_one_sale_process(self) -> None:
        items = [
            _classified(
                "두산에 SK실트론 지분 매각…7개월 협상, 이르면 31일 결론",
                index=3,
            ),
            _classified(
                "[하이닉스 렌즈로 본 SK]① SK실트론 매각 지연…쏠리는 눈",
                index=4,
            ),
            _classified(
                "반도체 초호황에 몸값 뛴 SK실트론…이번주 매각 협상 분수령",
                index=5,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(
            len(clusters),
            1,
            [
                (
                    cluster.key,
                    [
                        (
                            member.item.title,
                            member.event_type,
                            member.stage,
                            issue_key(member),
                        )
                        for member in cluster.items
                    ],
                )
                for cluster in clusters
            ],
        )
        self.assertEqual(len(clusters[0].items), 3)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:sk실트론",
        )
        self.assertTrue(
            all(
                "이번주" not in issue_debug(item)["canonical_entities"]
                for item in items
            )
        )

    def test_temporal_words_cannot_become_company_or_event_identity(self) -> None:
        item = NewsItem(
            title="반도체 초호황에 몸값 뛴 SK실트론…이번주 매각 협상 분수령",
            url="https://example.com/temporal-company",
            source="example.com",
            raw_snippet="이번주 중 매각 협상이 결론날 전망이다.",
            origin="naver_news",
        )
        classified = classify_item(item, load_queries())

        self.assertNotIn("이번주", extract_companies(item))
        self.assertEqual(canonical_company_name("이번주"), "")
        self.assertNotIn("이번주", issue_key(classified))
        self.assertNotIn("이번주", history_event_id(cluster_items([classified])[0]))

    def test_sk_oceanplant_opposition_is_one_non_failed_update(self) -> None:
        titles = [
            '고성군 "SK오션플랜트의 미래가 고성의 미래…매각 철회하라"',
            "고성군, 지역 대표기업 SK오션플랜트 매각 철회 재차 촉구",
            "고성군, SK오션플랜트 '사모펀드 매각' 제동…기회발전특구 취소 불사",
            "하학열 고성군수 “SK오션플랜트 사모펀드 매각 강행시 특구 취소”",
        ]
        clusters = cluster_items(
            [
                _classified(title, index=10 + index)
                for index, title in enumerate(titles)
            ]
        )

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 4)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:sk오션플랜트",
        )
        facts = material_event_facts(clusters[0])
        self.assertNotIn("status:failed", facts)
        self.assertNotIn("party:고성군", facts)

    def test_payward_and_kraken_parent_names_share_magic_labs_event(self) -> None:
        items = [
            _classified(
                "페이워드, 매직랩스 지갑사업 인수…6000만 지갑 확보",
                index=20,
            ),
            _classified(
                "크라켄 모회사, 매직 지갑 인수…6000만 지갑 옮긴다",
                index=21,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:deal:매직랩스|페이워드|acquisition",
        )

    def test_hankook_group_rental_review_headlines_are_one_event(self) -> None:
        items = [
            _classified(
                "실탄 두둑한 한국타이어, 롯데렌탈·SK렌터카 인수 추진",
                index=22,
            ),
            _classified(
                "한국앤컴퍼니, 롯데렌탈 인수전 뛰어드나",
                index=23,
            ),
            _classified(
                '한국타이어, 롯데렌탈 인수 나선다…"다양한 사업 기회 모색"',
                index=24,
            ),
            _classified(
                "한국앤컴퍼니, 롯데렌탈 품나…인수 검토 '착수'",
                index=25,
                raw_snippet=(
                    "롯데렌탈은 기존 TPG 인수 절차가 무산된 뒤 "
                    "한국앤컴퍼니가 새 인수 후보로 검토에 착수했다."
                ),
            ),
            _classified(
                "재매각 나선 롯데렌탈, TPG 이어 한국타이어도 새주인 후보로 급부상",
                index=49,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 5)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:한국앤컴퍼니렌터카검토|acquisition",
        )
        self.assertEqual(
            {issue_key(item) for item in items},
            {"alias:한국앤컴퍼니렌터카검토|acquisition"},
        )

    def test_hankook_alias_requires_lotte_rental_target(self) -> None:
        sk_rentacar_only = _classified(
            "한국타이어, SK렌터카 인수 검토",
            index=26,
        )

        self.assertNotIn(
            "한국앤컴퍼니렌터카검토",
            issue_key(sk_rentacar_only),
        )

    def test_spac_merger_news_and_dart_filing_are_one_visible_card(self) -> None:
        dart = _classified(
            "한화플러스제5호스팩 - 주요사항보고서(회사합병결정)",
            index=27,
            origin="dart",
        )
        news_items = [
            _classified(
                "솔리스, 한화플러스제5호스팩과 합병상장 예심 신청",
                index=28,
            ),
            _classified(
                "솔리스, 한화플러스제5호스팩과 합병상장 예심 청구",
                index=29,
            ),
            _classified(
                "한화플러스제5호스팩, SPAC 합병 예비심사 청구로 거래정지",
                index=30,
            ),
        ]

        result = run_daily_preflight([dart, *news_items])

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 4)
        self.assertIn(result.clusters[0].representative, news_items)
        self.assertEqual(
            history_event_id(result.clusters[0]),
            (
                "event:capital-market:"
                "한화플러스제5호스팩|솔리스:spac-merger"
            ),
        )
        self.assertEqual(
            {issue_key(item) for item in [dart, *news_items]},
            {
                "capital-market:한화플러스제5호스팩|솔리스:spac-merger",
                "capital-market:한화플러스제5호스팩:spac-merger",
                (
                    "capital-market:"
                    "한화플러스제5호스팩:spac-merger-status"
                ),
            },
        )
        self.assertEqual(
            result.diagnostics["taxonomy_conflict_cards_withheld"],
            0,
        )

    def test_generic_spac_industry_story_does_not_join_specific_merger(self) -> None:
        generic = _classified(
            "증권사들, 스팩 합병 주관 경쟁 본격화",
            index=31,
            metadata={"companies": ["한화플러스제5호스팩"]},
            raw_snippet=(
                "한화플러스제5호스팩과 솔리스 사례를 포함해 "
                "올해 스팩 합병 시장 전반을 분석했다."
            ),
        )
        filing = _classified(
            "한화플러스제5호스팩 - 주요사항보고서(회사합병결정)",
            index=32,
            origin="dart",
        )
        issuer_named_but_targetless = _classified(
            "한화플러스제5호스팩, 스팩 합병 시장 확대 전망",
            index=33,
            metadata={"companies": ["한화플러스제5호스팩"]},
        )

        clusters = cluster_items([generic, filing, issuer_named_but_targetless])

        self.assertEqual(len(clusters), 3)
        self.assertNotEqual(issue_key(generic), issue_key(filing))
        self.assertNotIn(
            "spac-merger",
            issue_key(issuer_named_but_targetless),
        )

    def test_same_spac_different_merger_targets_remain_separate(self) -> None:
        alpha = _classified(
            "알파, 미래제1호스팩과 합병상장 예심 신청",
            index=34,
        )
        beta = _classified(
            "베타, 미래제1호스팩과 합병상장 예심 신청",
            index=35,
        )

        clusters = cluster_items([alpha, beta])

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {
                cluster_event_id(cluster)
                for cluster in clusters
            },
            {
                "capital-market:미래제1호스팩|알파:spac-merger",
                "capital-market:미래제1호스팩|베타:spac-merger",
            },
        )

    def test_targetless_spac_filing_does_not_choose_between_two_targets(self) -> None:
        alpha = _classified(
            "알파, 미래제1호스팩과 합병상장 예심 신청",
            index=44,
        )
        beta = _classified(
            "베타, 미래제1호스팩과 합병상장 예심 신청",
            index=45,
        )
        filing = _classified(
            "미래제1호스팩 - 주요사항보고서(회사합병결정)",
            index=46,
            origin="dart",
        )

        clusters = cluster_items([alpha, beta, filing])

        self.assertEqual(len(clusters), 3)

    def test_targetless_specific_spac_status_supports_one_target_event(self) -> None:
        target = _classified(
            "알파, 미래제1호스팩과 합병상장 예심 신청",
            index=36,
        )
        status = _classified(
            "미래제1호스팩, SPAC 합병 예비심사 청구로 거래정지",
            index=37,
        )

        clusters = cluster_items([target, status])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:capital-market:미래제1호스팩|알파:spac-merger",
        )

    def test_hankook_alias_ignores_past_deal_only_in_search_snippet(self) -> None:
        unrelated = _classified(
            "한국타이어, 신사업 포트폴리오 점검",
            index=38,
            metadata={"companies": ["한국타이어", "롯데렌탈"]},
            raw_snippet=(
                "과거 한국앤컴퍼니, 롯데렌탈 인수 검토 착수 보도가 있었지만 "
                "현재 기사와는 무관하다."
            ),
        )

        self.assertNotIn(
            "한국앤컴퍼니렌터카검토",
            issue_key(unrelated),
        )

    def test_hankook_alias_accepts_explicit_structured_lotte_target(self) -> None:
        structured = _classified(
            "한국앤컴퍼니, 인수 검토 착수",
            index=39,
            metadata={
                "transaction_parties": ["한국앤컴퍼니", "롯데렌탈"],
                "transaction_party_roles": {
                    "buyer": ["한국앤컴퍼니"],
                    "target": ["롯데렌탈"],
                },
                "transaction_type": "acquisition",
            },
        )

        self.assertEqual(
            issue_key(structured),
            "alias:한국앤컴퍼니렌터카검토|acquisition",
        )

    def test_bnk_jb_merger_opposition_reports_are_one_event(self) -> None:
        items = [
            _classified(
                '부산 시민단체 "BNK·JB 금융 합병 시도 즉각 중단하라"',
                index=40,
            ),
            _classified(
                (
                    '"행동주의 펀드, 지역금융 훼손 말라"…'
                    "시민단체 BNK·JB금융 합병 중단 촉구"
                ),
                index=41,
            ),
            _classified(
                (
                    "부산 시민단체 “지역금융 공공성 훼손”… "
                    "행동주의펀드 BNK·JB 합병 제동"
                ),
                index=42,
            ),
            _classified(
                (
                    "부산 시민단체 “지역금융 공공성 훼손”… "
                    "행동주의펀드 BNK·JB 합병 제..."
                ),
                index=50,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 4)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:bnkjb합병반대|shareholder-activism",
        )

    def test_bnk_jb_merger_announcement_is_not_opposition_alias(self) -> None:
        announcement = _classified(
            "BNK금융, JB금융과 합병 추진 공식화",
            index=43,
        )

        self.assertNotIn("bnkjb합병반대", issue_key(announcement))

    def test_lotte_city_sale_uses_current_asset_not_background_rental_failure(self) -> None:
        item = _classified(
            (
                "[롯데시티 매각 동상이몽] 호텔롯데, 자산이관 '무게'"
                "…렌탈 매각 무산..."
            ),
            index=51,
        )

        self.assertEqual(
            issue_key(item),
            "alias:롯데시티호텔매각|acquisition",
        )

    def test_kdb_sale_identity_ignores_hanwha_acuon_comparison_snippet(self) -> None:
        kdb = _classified(
            "[KDB생명 매각①] KDB생명 본입찰 임박…흥국·한투 유력설",
            index=52,
            raw_snippet=(
                "한화생명이 과거 애큐온캐피탈 인수 "
                "우선협상대상자로 선정된 사례와 비교했다."
            ),
        )
        actual_hanwha_acuon = _classified(
            "한화생명, 애큐온캐피탈 인수 우선협상대상자 선정",
            index=53,
        )

        self.assertEqual(issue_key(kdb), "alias:kdb생명|acquisition")
        self.assertEqual(issue_debug(kdb)["aliases"], ["kdb생명"])
        self.assertEqual(
            history_event_id(cluster_items([kdb])[0]),
            "event:alias:kdb생명|acquisition",
        )
        self.assertIn("kdb생명", issue_debug(kdb)["canonical_entities"])
        self.assertNotIn("한화생명", issue_debug(kdb)["canonical_entities"])
        self.assertNotIn("애큐온캐피탈", issue_debug(kdb)["canonical_entities"])
        self.assertNotIn("status:preferred-bidder", material_event_facts([kdb]))
        self.assertIn("status:binding-bid", material_event_facts([kdb]))
        self.assertEqual(
            issue_key(actual_hanwha_acuon),
            "alias:한화생명애큐온|acquisition",
        )

        unrelated = _classified(
            "알파생명, 베타캐피탈 인수 본입찰",
            index=54,
            raw_snippet="KDB생명 매각 사례도 시장 비교 대상으로 언급됐다.",
        )
        self.assertNotIn("kdb생명", issue_key(unrelated))

    def test_kdb_buyer_transaction_does_not_reuse_kdb_sale_identity(self) -> None:
        sale = _classified(
            "KDB생명 매각 본입찰에 원매자 3곳 참여",
            index=55,
        )
        outbound = _classified(
            "KDB생명, 베트남 보험사 인수 추진",
            index=56,
        )
        structured_outbound = _classified(
            "KDB생명 해외 보험사 거래 추진",
            index=60,
            metadata={
                "transaction_parties": ["KDB생명", "베트남 보험사"],
                "transaction_party_roles": {
                    "buyer": ["KDB생명"],
                    "target": ["베트남 보험사"],
                },
                "transaction_type": "acquisition",
            },
        )

        self.assertEqual(issue_key(sale), "alias:kdb생명|acquisition")
        self.assertNotIn("kdb생명", issue_debug(outbound)["aliases"])
        self.assertNotEqual(issue_key(outbound), issue_key(sale))
        self.assertNotIn(
            "kdb생명",
            issue_debug(structured_outbound)["aliases"],
        )
        clusters = cluster_items([sale, outbound])
        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            len({history_event_id(cluster) for cluster in clusters}),
            2,
        )

    def test_kdb_bidder_first_title_joins_kdb_sale_process(self) -> None:
        sale = _classified(
            "[KDB생명 매각] KDB생명 본입찰 임박",
            index=57,
        )
        bidder_first_items = [
            _classified(
                "흥국생명, KDB생명 인수 본입찰 참여",
                index=58,
            ),
            _classified(
                "흥국생명, KDB생명 인수 추진",
                index=61,
            ),
            _classified(
                "흥국생명, KDB생명 인수 검토",
                index=62,
            ),
            _classified(
                "흥국생명, KDB생명 인수 협상",
                index=63,
            ),
        ]
        outbound = _classified(
            "KDB생명, 베트남 보험사 인수 추진",
            index=59,
        )

        sale_cluster = cluster_items([sale, *bidder_first_items])
        self.assertEqual(len(sale_cluster), 1)
        self.assertEqual(len(sale_cluster[0].items), 5)
        self.assertEqual(
            history_event_id(sale_cluster[0]),
            "event:alias:kdb생명|acquisition",
        )
        self.assertTrue(
            all(
                issue_key(item) == "alias:kdb생명|acquisition"
                for item in bidder_first_items
            )
        )

        all_clusters = cluster_items([sale, *bidder_first_items, outbound])
        self.assertEqual(len(all_clusters), 2)
        self.assertEqual(
            sum(
                history_event_id(cluster)
                == "event:alias:kdb생명|acquisition"
                for cluster in all_clusters
            ),
            1,
        )
        outbound_cluster = next(
            cluster
            for cluster in all_clusters
            if outbound in cluster.items
        )
        self.assertNotEqual(
            history_event_id(outbound_cluster),
            "event:alias:kdb생명|acquisition",
        )

    def test_company_role_prefixes_are_removed_from_real_names(self) -> None:
        self.assertEqual(
            clean_company_candidate(
                "그룹은 인더스트리얼 그로스 파트너스"
            ),
            "인더스트리얼 그로스 파트너스",
        )
        self.assertEqual(
            clean_company_candidate(
                "사모펀드인 하빈저 스포츠 파트너스"
            ),
            "하빈저 스포츠 파트너스",
        )

    def test_target_centering_does_not_merge_different_targets(self) -> None:
        alpha = _classified(
            "삼성, 알파 인수 추진",
            index=30,
            metadata={"companies": ["삼성", "알파"]},
        )
        beta = _classified(
            "삼성, 베타 인수 추진",
            index=31,
            metadata={"companies": ["삼성", "베타"]},
        )

        clusters = cluster_items([alpha, beta])

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {
                history_event_id(cluster)
                for cluster in clusters
            },
            {
                "event:ownership-transfer:알파",
                "event:ownership-transfer:베타",
            },
        )

    def test_target_centering_does_not_merge_distinct_signed_deals(self) -> None:
        first = _classified(
            "오로라, 알파 인수 계약 체결",
            index=32,
            metadata={
                "companies": ["오로라", "알파"],
                "transaction_parties": ["오로라", "알파"],
                "transaction_party_roles": {
                    "buyer": ["오로라"],
                    "target": ["알파"],
                },
                "transaction_type": "acquisition",
            },
        )
        second = _classified(
            "제니스, 알파 인수 계약 체결",
            index=33,
            metadata={
                "companies": ["제니스", "알파"],
                "transaction_parties": ["제니스", "알파"],
                "transaction_party_roles": {
                    "buyer": ["제니스"],
                    "target": ["알파"],
                },
                "transaction_type": "acquisition",
            },
        )

        clusters = cluster_items([first, second])

        self.assertEqual(len(clusters), 2)
        self.assertNotEqual(
            history_event_id(clusters[0]),
            history_event_id(clusters[1]),
        )

    def test_two_spac_issuers_do_not_merge(self) -> None:
        first = _classified(
            "한화플러스제5호스팩, SPAC 합병 예비심사 청구",
            index=34,
        )
        second = _classified(
            "미래에셋제10호스팩, SPAC 합병 예비심사 청구",
            index=35,
        )

        clusters = cluster_items([first, second])

        self.assertEqual(len(clusters), 2)


if __name__ == "__main__":
    unittest.main()
