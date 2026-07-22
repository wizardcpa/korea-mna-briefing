from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import (
    LEGACY_EVENT_IDS_BY_CURRENT_ID,
    baseline_observed_events,
    evaluate_event_history,
    history_event_id,
)
from newsclipper.issues import cluster_event_id, cluster_items, issue_key
from newsclipper.models import NewsItem
from newsclipper.sources.dart import DartClient


def _item(
    title: str,
    snippet: str = "",
    *,
    url: str | None = None,
    origin: str = "naver_news",
    companies: list[str] | None = None,
    metadata: dict | None = None,
) -> NewsItem:
    item_metadata = dict(metadata or {})
    if companies is not None:
        item_metadata["companies"] = companies
    return NewsItem(
        title=title,
        url=url or f"https://example.com/{abs(hash(title))}",
        source="example.com" if origin != "dart" else "OpenDART",
        published_at=datetime(2026, 7, 21, 0, tzinfo=timezone.utc),
        raw_snippet=snippet,
        origin=origin,
        metadata=item_metadata,
    )


def _classified(item: NewsItem):
    return classify_item(item, load_queries())


class KoreaInvestmentGateTest(unittest.TestCase):
    def test_foreign_funding_without_korean_party_is_hidden(self) -> None:
        items = [
            _item(
                "AI 인프라 스타트업 인피니티, 1500만달러 투자 유치",
                "인피니티가 신규 투자 라운드를 마쳤다.",
            ),
            _item("Neo, 1억 달러 투자 유치…a16z·베세머 주도"),
            _item("Mask AI, 시리즈A 투자 유치"),
            _item("미국 스타트업 Mask AI, 한국 진출 앞두고 시리즈A 투자 유치"),
            _item("데이터브릭스, 기업가치 1,880억 달러로 전략적 투자 유치 가속"),
            _item(
                "AI 인프라 경쟁에 베팅… 데이터브릭스, 기업가치 1,880억 달러 투자 유치",
                origin="direct_source",
                metadata={"direct_source": "venturesquare"},
            ),
        ]

        for item in items:
            with self.subTest(title=item.title):
                self.assertFalse(is_relevant(item, _classified(item)))

    def test_korean_funding_evidence_is_preserved(self) -> None:
        items = [
            _item("아이메디텍, 시리즈B 투자 유치…한국투자증권·IBK기업은행 참여"),
            _item("정형데이터 AI 모델 개발 넘즈에이아이, 40억원 투자 유치"),
            _item("협동 호러게임 개발사 하이퍼센트, 시드 투자 유치"),
        ]

        for item in items:
            with self.subTest(title=item.title):
                self.assertTrue(is_relevant(item, _classified(item)))

    def test_policy_commentary_is_not_a_funding_event(self) -> None:
        item = _item('美 톱VC도 찜한 K딥테크…"국적 아닌 韓 기여 고려해 지원해야"')

        self.assertFalse(is_relevant(item, _classified(item)))

    def test_weekly_funding_roundup_is_not_a_separate_event(self) -> None:
        item = _item("[주간투자동향] 홀리데이로보틱스, 1550억 원 규모 시리즈A 투자 유치 外")

        self.assertFalse(is_relevant(item, _classified(item)))

    def test_speculative_succession_profiles_are_hidden(self) -> None:
        titles = [
            "윤홍근 BBQ 회장, 경영 승계 언제?",
            '류진 풍산 회장 "방산 매각 안 한다" 선언…승계 셈법은 복잡',
            "(제약보국 후계자들)④ 자사주 꼼수·EB 철회 잇단 구설",
        ]

        for title in titles:
            item = _item(title)
            with self.subTest(title=title):
                self.assertFalse(is_relevant(item, _classified(item)))


class DartTransactionDetailTest(unittest.TestCase):
    class _Response:
        def __init__(self, payload: bytes) -> None:
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return self.payload

    def test_share_acquisition_extracts_target_and_value(self) -> None:
        document = """
        <TABLE><TR>
          <TD>1. 발행회사</TD><TD>회사명</TD><TD>PolyPeptide Group AG</TD>
        </TR><TR>
          <TD>2. 양수내역</TD><TD>양수금액(원)(A)</TD><TD>2,706,163,546,103</TD>
        </TR><TR>
          <TD>6. 거래상대방</TD><TD>회사명(성명)</TD><TD>Draupnir Holding B.V. 외 공개매수 응모주주</TD>
        </TR></TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="삼성바이오로직스",
            report_name="주요사항보고서(타법인주식및출자증권양수결정)",
        )

        self.assertEqual(detail["transaction_type"], "acquisition")
        self.assertEqual(detail["transaction_parties"][:2], ["삼성바이오로직스", "PolyPeptide Group AG"])
        self.assertEqual(detail["transaction_value"], "2,706,163,546,103")

    def test_merger_document_extracts_both_legal_parties(self) -> None:
        document = """
        <P>(1) 파라택시스 이더리움 주식회사 (합병회사)</P>
        <P>(2) 파라택시스 코리아 주식회사 (피합병회사)</P>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="파라택시스코리아",
            report_name="주요사항보고서(회사합병결정)",
        )

        self.assertEqual(detail["transaction_type"], "merger")
        self.assertEqual(
            {_company.replace(" ", "") for _company in detail["transaction_parties"]},
            {"파라택시스코리아", "파라택시스이더리움"},
        )

    def test_role_cells_are_not_mistaken_for_parties_and_legal_suffixes_match(self) -> None:
        document = """
        <TABLE>
          <TR><TD>양수인</TD><TD>대표이사 홍길동</TD><TD>파라택시스 이더리움(주)</TD></TR>
          <TR><TD>양도인</TD><TD>양수인</TD><TD>주식회사 파라택시스 코리아</TD></TR>
        </TABLE>
        """

        detail = extract_dart_transaction_detail(
            document,
            corp_name="파라택시스 코리아 주식회사",
            report_name="최대주주변경을수반하는주식양수도계약체결",
        )

        self.assertEqual(detail["transaction_parties"][0], "파라택시스 코리아")
        self.assertIn("파라택시스 이더리움", detail["transaction_parties"])
        self.assertNotIn("대표이사", detail["transaction_parties"])
        self.assertNotIn("양수인", detail["transaction_parties"])

    def test_dart_client_attaches_enriched_parties_to_item_metadata(self) -> None:
        list_payload = json.dumps(
            {
                "list": [
                    {
                        "corp_name": "삼성바이오로직스",
                        "report_nm": "주요사항보고서(타법인주식및출자증권양수결정)",
                        "rcept_dt": "20260720",
                        "rcept_no": "20260720000001",
                    }
                ]
            },
            ensure_ascii=False,
        ).encode("utf-8")
        main_html = b'viewDoc("20260720000001", "11482082", "0", "0", "0", "dart4.xsd", "")'
        viewer_html = """
        <TABLE><TR><TD>1. 발행회사</TD><TD>회사명</TD><TD>PolyPeptide Group AG</TD></TR></TABLE>
        """.encode("utf-8")
        responses = [
            self._Response(list_payload),
            self._Response(b"not-a-zip"),
            self._Response(main_html),
            self._Response(viewer_html),
        ]

        with patch("urllib.request.urlopen", side_effect=responses):
            items = DartClient("key").fetch(
                date(2026, 7, 20),
                date(2026, 7, 20),
                ["타법인주식"],
            )

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].metadata["dart_detail_status"], "ok")
        self.assertEqual(
            items[0].metadata["transaction_parties"][:2],
            ["삼성바이오로직스", "PolyPeptide Group AG"],
        )

    def test_specific_transfer_report_names_outrank_generic_substrings(self) -> None:
        document = "<P>거래 당사자 확인용 본문</P>"

        shareholder_change = extract_dart_transaction_detail(
            document,
            corp_name="한빛산업",
            report_name="최대주주변경을수반하는주식양수도계약체결",
        )
        asset_transfer = extract_dart_transaction_detail(
            document,
            corp_name="한빛산업",
            report_name="합병등종료보고서(자산양수도)",
        )

        self.assertEqual(shareholder_change["transaction_type"], "control-transfer")
        self.assertEqual(asset_transfer["transaction_type"], "control-transfer")


class StructuredEventIdentityTest(unittest.TestCase):
    def test_samsung_news_and_enriched_dart_form_one_cluster(self) -> None:
        news = _classified(
            _item(
                "삼성바이오로직스, 스위스 폴리펩타이드 2.7조원 인수",
                companies=["삼성바이오로직스", "폴리펩타이드"],
            )
        )
        dart = _classified(
            _item(
                "삼성바이오로직스 - 주요사항보고서(타법인주식및출자증권양수결정)",
                "주요사항보고서(타법인주식및출자증권양수결정)",
                origin="dart",
                companies=["삼성바이오로직스", "PolyPeptide Group AG"],
                metadata={
                    "transaction_type": "acquisition",
                    "transaction_parties": ["삼성바이오로직스", "PolyPeptide Group AG"],
                },
            )
        )

        clusters = cluster_items([news, dart])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(issue_key(news), issue_key(dart))
        self.assertEqual(len(clusters[0].items), 2)

    def test_actual_samsung_followup_prefers_curated_identity_over_weak_tender_text(self) -> None:
        item = _classified(
            _item(
                "삼성바이오, 비만약 펩타이드 시장 진출…2조7000억 폴리펩타이드 인수",
                "폴리펩타이드 인수와 함께 공개매수 절차를 병행한다.",
            )
        )

        event_id = history_event_id(cluster_items([item])[0])

        self.assertEqual(event_id, "event:alias:삼성바이오폴리펩타이드|acquisition")
        self.assertNotIn("인수와", event_id)

    def test_actual_gabia_followups_share_the_target_identity(self) -> None:
        titles = [
            "[김광현의 기업살롱] 가비아, 사모펀드 백기사 끌어들여 공개매수에 상한가",
            "가비아 상폐 공개매수 '동일가'의 착시…여전히 남아있는 이해상충",
            '가비아 2대주주 미리캐피털 "맥쿼리 공개매수가 저평가…6만6200원까지"',
            "가비아 상폐 흔드는 행동주의…2대주주 미리캐피탈도 '제동'",
        ]
        classified = [
            _classified(_item(title, "가비아 공개매수와 자진상장폐지 관련 후속 보도"))
            for title in titles
        ]

        clusters = cluster_items(classified)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(cluster_event_id(clusters[0]), "event:ownership-transfer:가비아")
        item_event_ids = {cluster_event_id([item]) for item in classified}
        for forbidden in ("끌어들여", "인수와", "상폐", "맥쿼리"):
            self.assertNotIn(f"event:ownership-transfer:{forbidden}", item_event_ids)

    def test_gs_seocho_tower_spacing_variants_form_one_event(self) -> None:
        items = [
            _classified(_item("GS건설 서초타워 매각 본격화…젠스타메이트·에스원 주관 [시그널]")),
            _classified(_item("GS건설서초타워 매물로…용적률 최대 800% 개발 가능성")),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:gs건설서초타워|acquisition",
        )

    def test_dl_cariflex_sale_keeps_legacy_sent_identity(self) -> None:
        item = _classified(
            _item("DL그룹, 21% 이익률 카리플렉스 매물로...이해욱, 여천NCC 방어할 현금")
        )

        event_id = history_event_id(cluster_items([item])[0])

        self.assertEqual(event_id, "event:alias:dl그룹카리플렉스|acquisition")
        self.assertIn(
            "event:deal:dl그룹|카리플렉스|acquisition",
            LEGACY_EVENT_IDS_BY_CURRENT_ID[event_id],
        )

    def test_actual_acquisition_headlines_use_verified_transaction_aliases(self) -> None:
        cases = [
            (
                "[GAM] 템퍼스 AI ① 15억달러에 퍼스날리스 전격 인수",
                "event:alias:템퍼스퍼스날리스|acquisition",
            ),
            (
                "넷플릭스, 벤 애플렉 AI 스타트업 인터포지티브 5억8700만 달러에 인수",
                "event:alias:넷플릭스인터포지티브|acquisition",
            ),
            (
                "인텔렉추얼데이터 프론테오 코리아 인수, 이디스커버리 전문 기업 부상",
                "event:alias:인텔렉추얼데이터프론테오코리아|acquisition",
            ),
            (
                "IBK캐피탈-팍스톤, 기업승계 전문펀드 첫 투자처로 ‘씨엠디기술단’ 낙점",
                "event:alias:팍스톤씨엠디기술단|acquisition",
            ),
        ]

        for title, expected in cases:
            with self.subTest(title=title):
                event_id = history_event_id(cluster_items([_classified(_item(title))])[0])
                self.assertEqual(event_id, expected)

    def test_funding_identity_prefers_investee_over_investor(self) -> None:
        cases = [
            (
                "전기이륜차 구독 '바드림', 액스벤처스서 5억 프리A 투자유치",
                "event:funding:바드림:round:pre-a",
            ),
            (
                "'바이오항공유 원료' 그린다, 49억 프리 A2 투자 유치",
                "event:funding:그린다:round:pre-a",
            ),
        ]

        for title, expected in cases:
            with self.subTest(title=title):
                cluster = cluster_items([_classified(_item(title))])[0]
                self.assertEqual(history_event_id(cluster), expected)

    def test_actual_dts_ipo_headlines_form_one_issuer_event(self) -> None:
        titles = [
            "[디티에스 IPO] 공모 속도 조절한다...상반기 실적 확인",
            "디티에스, 코스닥 상장 예비심사 통과",
            "다산그룹 계열 디티에스, 코스닥 상장 예비심사 통과",
            "다산그룹 계열사 디티에스, 코스닥 상장 예비심사 승인",
        ]
        classified = [_classified(_item(title)) for title in titles]

        clusters = cluster_items(classified)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), "event:capital-market:디티에스:ipo")

    def test_multi_issuer_ipo_roundup_does_not_bridge_distinct_issuers(self) -> None:
        dts = _classified(_item("디티에스, 코스닥 상장 예비심사 통과"))
        duksan = _classified(_item("덕산넵코어스, 코스닥 상장예비심사 통과"))
        roundup = _classified(
            _item("대신증권, 중복상장 덕산넵코어스·디티에스 승인에 IPO 병목 해소")
        )

        clusters = cluster_items([dts, duksan, roundup])

        self.assertFalse(
            any(dts in cluster.items and duksan in cluster.items for cluster in clusters)
        )

    def test_bilateral_merger_filings_form_one_stable_event(self) -> None:
        parties = ["파라택시스코리아", "파라택시스이더리움"]
        filings = [
            _classified(
                _item(
                    f"{issuer} - 주요사항보고서(회사합병결정)",
                    "주요사항보고서(회사합병결정)",
                    url=f"https://dart.fss.or.kr/{index}",
                    origin="dart",
                    companies=parties,
                    metadata={"transaction_type": "merger", "transaction_parties": parties},
                )
            )
            for index, issuer in enumerate(parties)
        ]

        cluster = cluster_items(filings)

        self.assertEqual(len(cluster), 1)
        self.assertEqual(
            history_event_id(cluster[0]),
            "event:deal:파라택시스이더리움|파라택시스코리아|merger",
        )

    def test_structured_party_legal_suffix_and_role_words_do_not_churn_identity(self) -> None:
        item = _classified(
            _item(
                "파라택시스코리아 - [기재정정]주요사항보고서(회사합병결정)",
                "주요사항보고서(회사합병결정)",
                origin="dart",
                metadata={
                    "transaction_type": "merger",
                    "transaction_parties": [
                        "파라택시스 코리아 주식회사",
                        "파라택시스 이더리움(주)",
                        "대표이사",
                    ],
                },
            )
        )

        event_id = history_event_id(cluster_items([item])[0])

        self.assertEqual(
            event_id,
            "event:deal:파라택시스이더리움|파라택시스코리아|merger",
        )
        self.assertNotIn("대표이사", event_id)

    def test_exchange_roundup_is_supporting_link_for_company_ipo(self) -> None:
        roundup = _classified(
            _item(
                "한국거래소, 코스닥 상장예비심사 3개사 승인…덕산 등",
                companies=["한국거래소", "덕산", "코스닥시장본부"],
            )
        )
        specific = _classified(
            _item(
                "[덕산넵코어스 IPO] 한국거래소, 중복상장 1호 예비심사 승인",
                companies=["덕산넵코어스"],
            )
        )

        clusters = cluster_items([roundup, specific])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].key, issue_key(specific))
        self.assertIs(clusters[0].representative, specific)

    def test_ledger_migration_prevents_structured_ids_from_resending(self) -> None:
        parties = ["파라택시스코리아", "파라택시스이더리움"]
        old_items = [
            _classified(
                _item(
                    f"{issuer} - 주요사항보고서(회사합병결정)",
                    "주요사항보고서(회사합병결정)",
                    url=f"https://dart.fss.or.kr/{index}",
                    origin="dart",
                    companies=[issuer],
                )
            )
            for index, issuer in enumerate(parties)
        ]
        new_items = [
            _classified(
                _item(
                    old.item.title,
                    old.item.raw_snippet,
                    url=old.item.url,
                    origin="dart",
                    companies=parties,
                    metadata={"transaction_type": "merger", "transaction_parties": parties},
                )
            )
            for old in old_items
        ]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            baseline_observed_events(old_items, path, observed_at=datetime(2026, 7, 21, tzinfo=timezone.utc))
            payload = json.loads(path.read_text(encoding="utf-8"))
            for entry in payload["events"].values():
                entry["last_sent"] = "2026-07-21T08:00:00+09:00"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            baseline_observed_events(new_items, path, observed_at=datetime(2026, 7, 22, tzinfo=timezone.utc))
            display, statuses, _facts = evaluate_event_history(
                new_items,
                path,
                as_of=datetime(2026, 7, 22, 1, tzinfo=timezone.utc),
            )

        self.assertEqual(display, [])
        self.assertEqual(set(statuses.values()), {"unchanged"})


if __name__ == "__main__":
    unittest.main()
