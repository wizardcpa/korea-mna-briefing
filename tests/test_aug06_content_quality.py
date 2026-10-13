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
    evaluate_event_history,
    history_event_id,
    material_event_facts,
)
from newsclipper.issues import cluster_items, issue_key
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import _startup_investment_label, _telegram_public_section
from newsclipper.taxonomy import GEO_DOMESTIC, GEO_FOREIGN, ROLE_ANALYSIS


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 6, 8, tzinfo=KST)


def _classified(
    title: str,
    *,
    index: int,
    snippet: str | None = None,
    metadata: dict | None = None,
    origin: str = "naver_news",
) -> ClassifiedItem:
    item = NewsItem(
        title=title,
        url=f"https://example.com/aug06-{index}",
        source="example.com" if origin != "dart" else "OpenDART",
        published_at=AS_OF + timedelta(minutes=index),
        raw_snippet=title if snippet is None else snippet,
        origin=origin,
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


class August06ContentQualityTest(unittest.TestCase):
    def test_saudi_ea_deal_is_one_foreign_event_without_generic_parties(self) -> None:
        items = [
            _classified(
                "EA, 사우디 국부 펀드 컨소시엄에 인수 완료…비상장 기업 전환",
                index=1,
                metadata={"companies": ["EA", "컨소시엄에"]},
            ),
            _classified(
                "EA, 사우디 국부펀드에 인수 완료… 78조 원 규모 역대급 빅딜",
                index=2,
                metadata={"companies": ["EA", "국부펀드에"]},
            ),
        ]

        self.assertTrue(all(item.geography == GEO_FOREIGN for item in items))
        self.assertTrue(all(is_relevant(item.item, item) for item in items))
        self.assertTrue(
            all(
                "컨소시엄에" not in extract_companies(item.item)
                and "국부펀드에" not in extract_companies(item.item)
                for item in items
            )
        )
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertNotIn("컨소시엄", history_event_id(clusters[0]))
        self.assertNotIn("국부펀드", history_event_id(clusters[0]))
        self.assertEqual(_telegram_public_section(clusters[0]), "해외 주요 M&A")

    def test_insurance_roundups_do_not_overwrite_lotte_sale_event(self) -> None:
        roundup = _classified(
            "'흥행' 예별손보, '결렬' 롯데손보… 시시각각 변하는 보험사 인수전",
            index=10,
            metadata={"companies": ["예별손보"]},
        )
        financing = _classified(
            "보험사 사려면 자본부터…한투 M&A 발목 잡는 '이중레버리지'",
            index=11,
            snippet="롯데손보 인수 검토 과정에서 한투의 자본 여력을 분석했다.",
            metadata={"companies": ["롯데손보"]},
        )
        lotte = _classified(
            "[들어보니]롯데손보 공개매각 채비…“매각 희망가 1조5000억 vs 시장 1조...",
            index=12,
        )

        self.assertEqual(roundup.story_role, ROLE_ANALYSIS)
        self.assertEqual(financing.story_role, ROLE_ANALYSIS)
        self.assertFalse(is_relevant(roundup.item, roundup))
        self.assertFalse(is_relevant(financing.item, financing))
        self.assertTrue(is_relevant(lotte.item, lotte))
        self.assertFalse(
            any(fact.startswith("price:") for fact in material_event_facts(cluster_items([lotte])[0]))
        )

    def test_kdb_life_question_is_analysis_and_reuses_sale_identity(self) -> None:
        concrete = _classified(
            "본입찰 앞둔 KDB생명, 삼성·흥국·한투 등 인수 각축전",
            index=20,
            metadata={"companies": ["KDB생명", "삼성", "흥국", "한투"]},
        )
        speculative = _classified(
            "김병철 대표 첫 과제…KDB생명 7번째 매각 성공할까",
            index=21,
            snippet="KDB생명 매각 본입찰 가능성을 살펴봤다.",
            metadata={"companies": ["김병철", "7번째"]},
        )

        self.assertTrue(is_relevant(concrete.item, concrete))
        self.assertEqual(speculative.story_role, ROLE_ANALYSIS)
        self.assertFalse(is_relevant(speculative.item, speculative))
        self.assertEqual(issue_key(concrete), "alias:kdb생명|acquisition")
        self.assertEqual(issue_key(speculative), "alias:kdb생명|acquisition")
        self.assertNotIn("7번째", extract_companies(speculative.item))

    def test_commentary_and_recap_headlines_are_not_public_cards(self) -> None:
        cases = [
            (
                "잘나가던 신한금융 M&A, 자산신탁만 흔들렸다",
                "자산신탁 매각 우선협상대상자 선정 이력을 분석했다.",
                {"companies": ["신한금융"]},
            ),
            (
                "[마켓인]1세대 떠나고 새 주인 맞은 STO…사업 지형 바뀐다",
                "한국법인의 인수 추진 중단 등 업계 변화를 짚었다.",
                {"companies": ["한국법인"]},
            ),
            (
                "[오늘Who] 빗썸 이재원 IPO 카드 다시 꺼내, 지배구조 투명화로 전통금융...",
                "거래소와 금융권 사이의 과제를 분석했다.",
                {"companies": ["사이"]},
            ),
            (
                "암 유전체 빅데이터 기업 이노크라스, 투자 유치 [VC 브리핑]",
                "이노크라스 등 벤처 투자 소식을 정리했다.",
                {"companies": ["이노크라스"]},
            ),
        ]
        items = [
            _classified(title, index=30 + index, snippet=snippet, metadata=metadata)
            for index, (title, snippet, metadata) in enumerate(cases)
        ]

        self.assertTrue(all(item.story_role == ROLE_ANALYSIS for item in items))
        self.assertTrue(all(not is_relevant(item.item, item) for item in items))

        specific_round = _classified(
            "[VC 브리핑] 이노크라스, 시리즈B 451억원 투자 유치",
            index=39,
            metadata={"companies": ["이노크라스"]},
        )
        self.assertTrue(is_relevant(specific_round.item, specific_round))

    def test_funding_launch_is_process_and_valuation_is_not_raise_amount(self) -> None:
        liner = _classified(
            "정확도에서 챗GPT 앞섰던 라이너, 500억 투자유치 시동… 몸값 2500억원",
            index=40,
            metadata={"companies": ["에이티넘인베스트먼트", "KB인베스트먼트"]},
        )

        self.assertEqual(liner.deal_status, "process")
        self.assertEqual(_startup_investment_label(liner), "투자유치 추진")
        facts = material_event_facts(cluster_items([liner])[0])
        self.assertIn("amount:krw:500억", facts)
        self.assertNotIn("amount:krw:2500억", facts)

    def test_hashed_name_does_not_become_a_seed_round(self) -> None:
        hashed = _classified(
            "해시드 투자사 모드하우스, 에이티넘인베스트먼트서 투자 유치",
            index=41,
        )
        actual_seed = _classified(
            "모드하우스, 시드 투자 유치",
            index=42,
        )

        hashed_cluster = cluster_items([hashed])[0]
        seed_cluster = cluster_items([actual_seed])[0]

        self.assertEqual(_startup_investment_label(hashed), "투자유치")
        self.assertNotIn("round:seed", material_event_facts(hashed_cluster))
        self.assertEqual(
            history_event_id(hashed_cluster),
            "event:funding:모드하우스",
        )

        self.assertEqual(_startup_investment_label(actual_seed), "시드")
        self.assertIn("round:seed", material_event_facts(seed_cluster))

    def test_business_unit_acquisition_is_not_a_strategic_stake(self) -> None:
        item = _classified(
            "주성코퍼레이션, 200억에 최대주주 물류사업 인수…수익성 개선할까",
            index=43,
        )
        filing = _classified(
            "주성코퍼레이션 - [기재정정]주요사항보고서(영업양수결정)",
            index=44,
            origin="dart",
        )

        clusters = cluster_items([item, filing])
        cluster = clusters[0]

        self.assertTrue(is_relevant(item.item, item))
        self.assertNotIn("물류사업", extract_companies(item.item))
        self.assertEqual(
            issue_key(item),
            "deal:물류사업|주성코퍼레이션|acquisition",
        )
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(cluster),
            "event:deal:물류사업|주성코퍼레이션|acquisition",
        )

    def test_corrected_aug06_ids_reuse_legacy_delivery_history(self) -> None:
        cases = [
            (
                _classified(
                    "EA, 사우디 국부 펀드 컨소시엄에 인수 완료…비상장 기업 전환",
                    index=80,
                ),
                "event:ownership-transfer:ea",
                "event:deal:ea|컨소시엄에|acquisition",
            ),
            (
                _classified(
                    "호반, 한진칼 지분 20.15% 확보…경영권 변수",
                    index=81,
                ),
                "event:deal:한진칼|호반|strategic-stake",
                "event:article:eb2a903904799c9f702d276d",
            ),
            (
                _classified(
                    "라이너, 500억 투자유치 시동",
                    index=82,
                ),
                "event:funding:라이너:amount:krw:500억",
                "event:article:31311e9e44414330bbeb3fe4",
            ),
            (
                _classified(
                    "'고주파 치료기 강자' 알에프메디컬 매물로",
                    index=83,
                ),
                "event:ownership-transfer:알에프메디컬",
                "event:article:f9ffd47ebd973b7cbdcc18fd",
            ),
            (
                _classified(
                    "주성코퍼레이션, 200억에 최대주주 물류사업 인수",
                    index=84,
                ),
                "event:deal:물류사업|주성코퍼레이션|acquisition",
                "event:article:4d811559825b53a6f473bf46",
            ),
            (
                _classified(
                    "해시드 투자사 모드하우스, 에이티넘인베스트먼트서 투자 유치",
                    index=85,
                ),
                "event:funding:모드하우스",
                "event:funding:모드하우스:round:seed",
            ),
            (
                _classified(
                    '카카오게임즈 "라인게임즈 합병 계획 없다"',
                    index=88,
                ),
                "event:alias:카카오게임즈라인게임즈합병|merger",
                "event:article:3b2d93a7492e3ab485342f6d",
            ),
            (
                _classified(
                    "정기선 HD현대 회장, 37년 만의 '오너경영' 힘 받는다",
                    index=89,
                ),
                "event:governance:hd현대:succession:정기선",
                "event:article:4607cab80ac5b98ff070351d",
            ),
        ]

        for item, expected_id, legacy_id in cases:
            with self.subTest(expected_id=expected_id), tempfile.TemporaryDirectory() as directory:
                cluster = cluster_items([item])[0]
                current_id = history_event_id(cluster)
                facts = sorted(material_event_facts(cluster))
                path = Path(directory) / "events.json"
                path.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "updated_at": AS_OF.isoformat(),
                            "events": {
                                legacy_id: {
                                    "facts": facts,
                                    "first_seen": AS_OF.isoformat(),
                                    "last_seen": AS_OF.isoformat(),
                                    "last_sent": AS_OF.isoformat(),
                                    "last_sent_status": "new",
                                }
                            },
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

                display, statuses, _facts = evaluate_event_history(
                    [item],
                    path,
                    as_of=AS_OF + timedelta(days=1),
                )

                self.assertEqual(current_id, expected_id)
                self.assertEqual(display, [])
                self.assertEqual(statuses[current_id], "unchanged")

    def test_round_encoded_in_funding_id_is_not_a_false_update(self) -> None:
        item = _classified(
            "스텝랩, 시리즈 A 110억 원 투자유치",
            index=86,
        )
        cluster = cluster_items([item])[0]
        event_id = history_event_id(cluster)
        path_payload = {
            "version": 1,
            "updated_at": AS_OF.isoformat(),
            "events": {
                event_id: {
                    "facts": ["amount:krw:110억"],
                    "observed_facts": ["amount:krw:110억", "round:series-a"],
                    "facts_schema_version": 4,
                    "first_seen": AS_OF.isoformat(),
                    "last_seen": AS_OF.isoformat(),
                    "last_sent": AS_OF.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(
                json.dumps(path_payload, ensure_ascii=False),
                encoding="utf-8",
            )
            display, statuses, _facts = evaluate_event_history(
                [item],
                path,
                as_of=AS_OF + timedelta(days=1),
            )

        self.assertEqual(event_id, "event:funding:스텝랩:round:series-a")
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_line_games_denial_and_hd_hyundai_succession_use_stable_ids(self) -> None:
        line_games = [
            _classified(
                '카카오게임즈 "라인게임즈 합병 계획 없다"…오딘Q는 내년 출시',
                index=90,
            ),
            _classified(
                "카카오게임즈, 라인게임즈와 합병설 부인",
                index=91,
            ),
        ]
        succession = [
            _classified(
                "정기선 HD현대 회장, 37년 만의 '오너경영' 힘 받는다",
                index=92,
            ),
            _classified(
                "[HD현대 3세 경영] 2대주주 오르는 정기선, '8년 승계' 정공법",
                index=93,
            ),
            _classified(
                "[Invest]현대家다운 정기선 회장의 정공법 승계",
                index=94,
            ),
        ]

        line_clusters = cluster_items(line_games)
        succession_clusters = cluster_items(succession)

        self.assertEqual(len(line_clusters), 1)
        self.assertEqual(
            history_event_id(line_clusters[0]),
            "event:alias:카카오게임즈라인게임즈합병|merger",
        )
        self.assertEqual(len(succession_clusters), 1)
        self.assertEqual(
            history_event_id(succession_clusters[0]),
            "event:governance:hd현대:succession:정기선",
        )

    def test_hanjin_legacy_title_ratio_is_not_a_false_update(self) -> None:
        item = _classified(
            "호반, 한진칼 지분 20.15% 확보…경영권 변수",
            index=87,
        )
        event_id = history_event_id(cluster_items([item])[0])
        legacy_id = "event:article:eb2a903904799c9f702d276d"
        payload = {
            "version": 1,
            "updated_at": AS_OF.isoformat(),
            "events": {
                legacy_id: {
                    "facts": ["control:non_control"],
                    "observed_facts": [
                        "control:non_control",
                        "stake-ratio:0.41",
                        "stake-ratio:20.15",
                    ],
                    "facts_schema_version": 4,
                    "first_seen": AS_OF.isoformat(),
                    "last_seen": AS_OF.isoformat(),
                    "last_sent": AS_OF.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            display, statuses, _facts = evaluate_event_history(
                [item],
                path,
                as_of=AS_OF + timedelta(days=1),
            )

        self.assertEqual(
            event_id,
            "event:deal:한진칼|호반|strategic-stake",
        )
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_line_games_legacy_failed_label_is_not_a_false_update(self) -> None:
        item = _classified(
            '카카오게임즈 "라인게임즈 합병 계획 없다"',
            index=95,
        )
        event_id = history_event_id(cluster_items([item])[0])
        legacy_id = "event:article:3b2d93a7492e3ab485342f6d"
        payload = {
            "version": 1,
            "updated_at": AS_OF.isoformat(),
            "events": {
                legacy_id: {
                    "facts": ["status:observed"],
                    "observed_facts": ["status:failed"],
                    "facts_schema_version": 4,
                    "first_seen": AS_OF.isoformat(),
                    "last_seen": AS_OF.isoformat(),
                    "last_sent": AS_OF.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            display, statuses, _facts = evaluate_event_history(
                [item],
                path,
                as_of=AS_OF + timedelta(days=1),
            )

        self.assertEqual(
            event_id,
            "event:alias:카카오게임즈라인게임즈합병|merger",
        )
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")

    def test_sale_target_and_stake_identity_ignore_background_noise(self) -> None:
        rf_medical = _classified(
            "'고주파 치료기 강자' 알에프메디컬 매물로",
            index=50,
            snippet="잠재적 원매자로 스틱인베스트먼트가 거론된다.",
            metadata={"companies": ["잠재적", "스틱인베스트먼트"]},
        )
        hanjin = _classified(
            "호반, 한진칼 지분 20.15% 확보…조원태와 격차 0.41%p ‘경영권 변수’...",
            index=51,
            snippet="대한항공 우호 지분 구도를 함께 분석했다.",
            metadata={"companies": ["호반", "한진칼", "대한항공", "우호"]},
        )

        self.assertTrue(is_relevant(rf_medical.item, rf_medical))
        self.assertEqual(rf_medical.sector, "바이오/헬스케어")
        self.assertEqual(rf_medical.geography, GEO_DOMESTIC)
        self.assertIn("알에프메디컬", extract_companies(rf_medical.item))
        self.assertNotIn("잠재적", extract_companies(rf_medical.item))
        self.assertEqual(
            history_event_id(cluster_items([rf_medical])[0]),
            "event:ownership-transfer:알에프메디컬",
        )

        self.assertEqual(issue_key(hanjin), "deal:한진칼|호반|strategic-stake")
        self.assertNotIn("우호", extract_companies(hanjin.item))
        facts = material_event_facts(cluster_items([hanjin])[0])
        self.assertIn("stake-ratio:20.15", facts)
        self.assertNotIn("stake-ratio:0.41", facts)

    def test_plain_company_split_filing_is_not_an_ma_card(self) -> None:
        split = _classified(
            "현대홈쇼핑 - 주요사항보고서(회사분할결정)",
            index=60,
            metadata={"companies": ["현대홈쇼핑"]},
            origin="dart",
        )
        split_merger = _classified(
            "테스트홀딩스 - 주요사항보고서(분할합병결정)",
            index=61,
            metadata={"companies": ["테스트홀딩스"]},
            origin="dart",
        )

        self.assertFalse(is_relevant(split.item, split))
        self.assertTrue(is_relevant(split_merger.item, split_merger))

    def test_operational_antitrust_and_succession_advice_are_not_deals(self) -> None:
        duty_free = _classified(
            "공정위, 대한항공 기내면세 재편 제동…독과점 가능성 검토",
            index=70,
        )
        succession_advice = _classified(
            '[2026 세제개편]"상속 닥치면 늦다"…가업승계 성패, 시간에 달렸다',
            index=71,
            metadata={"companies": ["인수합병"]},
        )
        activism_report = _classified(
            "먹튀냐 동반자냐…기세등등 K-행동주의 [스페셜리포트]",
            index=72,
        )

        self.assertFalse(is_relevant(duty_free.item, duty_free))
        self.assertEqual(succession_advice.story_role, ROLE_ANALYSIS)
        self.assertFalse(is_relevant(succession_advice.item, succession_advice))
        self.assertNotIn("인수합병", extract_companies(succession_advice.item))
        self.assertEqual(activism_report.story_role, ROLE_ANALYSIS)
        self.assertFalse(is_relevant(activism_report.item, activism_report))


if __name__ == "__main__":
    unittest.main()
