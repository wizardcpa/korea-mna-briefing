from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.company_extractor import attach_companies
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_debug, issue_key
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.preflight import run_daily_preflight


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 9, 1, 8, 10, tzinfo=KST)


def _classified(
    title: str,
    *,
    index: int,
    snippet: str = "",
    origin: str = "naver_news",
    metadata: dict | None = None,
    stage: str = "확정 딜/공시",
    event_type: str = "mna",
    deal_status: str = "announced",
    control_effect: str = "control_transfer",
    story_role: str = "transaction",
    geography: str = "domestic",
) -> ClassifiedItem:
    news = NewsItem(
        title=title,
        url=f"https://example.com/sep01-identity-{index}",
        source="OpenDART" if origin == "dart" else "example.com",
        published_at=AS_OF + timedelta(minutes=index),
        raw_snippet=snippet or title,
        origin=origin,
        metadata=dict(metadata or {}),
    )
    attach_companies(news)
    return ClassifiedItem(
        item=news,
        stage=stage,
        sector="에너지/인프라" if "오션플랜트" in title else "기타",
        confidence="높음",
        score=80 + index,
        summary=title,
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        geography=geography,
        story_role=story_role,
    )


class September01IdentityRecallTest(unittest.TestCase):
    def test_legal_marker_funding_subject_merges_with_named_series_a(self) -> None:
        truncated = _classified(
            "김해시중장년기술창업센터 입주기업 최초,㈜티온랩테라퓨틱스 시리즈 A...",
            index=1,
            snippet="티온랩테라퓨틱스가 60억원 규모 시리즈A 투자를 유치했다.",
            stage="VC/스타트업 투자",
            event_type="startup_funding",
            control_effect="unknown",
            geography="unknown",
        )
        named = _classified(
            "김해 바이오기업 티온랩테라퓨틱스, 60억원 시리즈A 투자 유치",
            index=2,
            stage="VC/스타트업 투자",
            event_type="startup_funding",
            control_effect="unknown",
            geography="unknown",
        )

        self.assertEqual(issue_key(truncated), "funding:티온랩테라퓨틱스")
        self.assertNotIn("최초", truncated.item.metadata.get("companies", []))
        clusters = cluster_items([truncated, named])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:funding:티온랩테라퓨틱스:round:series-a",
        )

    def test_sk_ocean_plant_names_and_mixed_taxonomy_remain_one_event(self) -> None:
        items: list[ClassifiedItem] = []
        mna_titles = (
            "SK에코플랜트, SK오션플랜트 4100억원에 매각…AI·반도체 집중",
            "디오션 컨소시엄, SK오션플랜트 4100억 원 인수…투자 이어갈 것",
            "SK오션플랜트, SK 품 떠나 디오션 품으로…4100억원에 경영권 매각",
        )
        for index in range(28):
            items.append(
                _classified(
                    mna_titles[index % len(mna_titles)],
                    index=100 + index,
                    control_effect="control_transfer" if index % 4 == 0 else "unknown",
                )
            )
        for index in range(7):
            items.append(
                _classified(
                    "SK에코플랜트, SK오션플랜트 지분 전량 매각…4100억원 규모",
                    index=200 + index,
                    event_type="minority_equity",
                    control_effect="non_control",
                )
            )
        items.append(
            _classified(
                "SK오션플랜트, 디오션 품으로…최대주주 변경",
                index=220,
                event_type="governance",
                story_role="status_update",
            )
        )
        for index in range(2):
            items.append(
                _classified(
                    "SK에코플랜트, 오션플랜트 매각 본계약…우협 선정 1년 만",
                    index=230 + index,
                    deal_status="signed",
                    control_effect="non_control",
                    story_role="reaction",
                )
            )

        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:sk오션플랜트",
        )
        preflight = run_daily_preflight(items)
        self.assertEqual(len(preflight.clusters), 1, preflight.diagnostics)
        self.assertEqual(
            preflight.diagnostics["taxonomy_conflict_clusters_withheld"],
            [],
        )

    def test_tkg_news_and_dart_tender_offer_use_the_same_target_event(self) -> None:
        news = _classified(
            "TKG태광, 애강 지분 31% 공개매수…자진상폐 목적 [시그널]",
            index=300,
            snippet="TKG태광이 티케이지애강 잔여지분 공개매수를 결정했다.",
            control_effect="non_control",
        )
        filing = _classified(
            "티케이지애강 - 공개매수신고서",
            index=301,
            origin="dart",
            snippet=(
                "공개매수가격 대상회사 티케이지애강 "
                "생년월 또는 사업자등록번호 등"
            ),
            metadata={
                "corp_code": "00140061",
                "entity_refs": [
                    {
                        "entity_id": "dart:00140061",
                        "name": "티케이지애강",
                        "kind": "company",
                        "role": "issuer",
                    }
                ],
                "transaction_parties": [
                    "티케이지애강",
                    "공개매수가격대상회사",
                    "생년월또는사업자등록번호등",
                ],
                "transaction_party_roles": {
                    "target": ["공개매수가격대상회사"],
                },
                "transaction_type": "take-private",
            },
        )

        filing_companies = filing.item.metadata.get("companies", [])
        self.assertNotIn("공개매수가격대상회사", filing_companies)
        self.assertNotIn("생년월또는사업자등록번호등", filing_companies)
        clusters = cluster_items([news, filing])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:ownership-transfer:티케이지애강",
        )

    def test_bare_aegang_alias_does_not_match_aegang_rimetek(self) -> None:
        item = _classified(
            "애강리메텍, 자회사 지분 전량 매각",
            index=302,
        )

        event_id = history_event_id(cluster_items([item])[0])

        self.assertNotIn("티케이지애강", event_id)

    def test_aekyung_article_does_not_inherit_taekwang_truston_alias(self) -> None:
        article = _classified(
            "[새주인 맞은 애경산업] 1000억대 현금 곳간 보유, 성장 마중물 촉각",
            index=400,
            snippet=(
                "애경산업은 새 주인을 맞았다. 별도 시장 기사에서는 "
                "태광산업 2대주주 트러스톤자산운용이 밸류업을 요구했다."
            ),
        )

        debug = issue_debug(article)
        self.assertNotIn("태광산업트러스톤", debug["aliases"])
        self.assertFalse(issue_key(article).startswith("alias:태광산업트러스톤"))

    def test_ains_sky_particle_variant_keeps_verified_legal_identity(self) -> None:
        article = _classified(
            "항공 부품업체 아인스스카이 경영권 매각 추진",
            index=410,
            snippet="아인스스카이가 경영권 매각 자문사 선정에 착수했다.",
            stage="진행 중 딜/매각설",
            deal_status="process",
        )

        self.assertEqual(
            history_event_id(cluster_items([article])[0]),
            "event:ownership-transfer:아인스스카이",
        )


if __name__ == "__main__":
    unittest.main()
