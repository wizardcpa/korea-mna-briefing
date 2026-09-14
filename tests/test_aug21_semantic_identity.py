from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import (
    clean_company_candidate,
    explicit_ipo_roundup_title_issuers,
    extract_companies,
)
from newsclipper.config import load_queries
from newsclipper.dart_details import (
    extract_dart_transaction_detail,
    is_dart_schema_label_value,
)
from newsclipper.dart_reports import is_acquisition_withdrawal_report
from newsclipper.event_history import (
    _explicit_ipo_roundup_issuers,
    cluster_event_aliases,
    evaluate_event_history,
    history_event_id,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import (
    canonical_company_name,
    cluster_items,
    issue_debug,
    issue_key,
)
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.renderers import render_json, render_telegram
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_MNA,
    EVENT_NON_DEAL,
    EVENT_STARTUP_FUNDING,
    GEO_DOMESTIC,
    GEO_FOREIGN,
    ROLE_REGULATORY,
    STATUS_FAILED,
    STATUS_PROCESS,
    STATUS_RUMOR,
)


KST = timezone(timedelta(hours=9))


def _news(
    title: str,
    snippet: str = "",
    *,
    index: int = 0,
    metadata: dict | None = None,
) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/aug21-{index}",
        source="example.com",
        published_at=datetime(2026, 8, 21, 8, index, tzinfo=KST),
        raw_snippet=snippet,
        origin="naver_news",
        metadata=dict(metadata or {}),
    )


class Aug21SemanticIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classified(
        self,
        title: str,
        snippet: str = "",
        *,
        index: int = 0,
        metadata: dict | None = None,
    ):
        return classify_item(
            _news(
                title,
                snippet,
                index=index,
                metadata=metadata,
            ),
            self.queries,
        )

    def test_mandatory_tender_offer_bill_variants_are_one_policy_event(self) -> None:
        titles = (
            "민주당 '의무공개매수' 범위 100%로 넓히나, M&A 경영권 프리미엄의 소액주주 보호",
            "25% 이상 최대주주 되면 잔여주식 전부 공개매수…박홍배 의원, 법안 발의",
            '"일반주주-지배주주 동등한 조건"…의무공개매수 도입 대표발의',
            "25% 이상 최대주주 지분 취득 때 잔여주식 공개매수 의무화",
            "박홍배 의원, M&A 시 소액주주 보호 '의무공개매수법' 대표발의",
        )
        items = [
            self._classified(title, index=index)
            for index, title in enumerate(titles)
        ]

        for item in items:
            with self.subTest(title=item.item.title):
                self.assertEqual(item.event_type, EVENT_GOVERNANCE)
                self.assertEqual(item.story_role, ROLE_REGULATORY)
                self.assertTrue(is_relevant(item.item, item))
                self.assertEqual(
                    issue_key(item),
                    "alias:자본시장법개정:의무공개매수|legal-reform",
                )
                self.assertFalse(
                    set(issue_debug(item)["canonical_entities"]).intersection(
                        {"전부", "일반주주", "잔여주식"}
                    )
                )

        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), len(titles))

    def test_genuine_company_tender_offer_stays_ma(self) -> None:
        item = self._classified(
            "새움PE, 가비아 주식 공개매수 결정…자진상장폐지 추진",
            "새움PE가 가비아 주식 공개매수를 개시한다고 밝혔다.",
        )

        self.assertEqual(item.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(item.item, item))
        self.assertNotIn("법개정", issue_key(item))

    def test_hyundai_engineering_merger_name_variants_share_one_event(self) -> None:
        items = [
            self._classified(
                "현대ENG, 한국전기차충전서비스 흡수합병…업계 1위 도약",
                index=10,
            ),
            self._classified(
                "현대엔지니어링, 한충전 흡수합병 결의",
                index=11,
            ),
        ]

        self.assertEqual(canonical_company_name("현대ENG"), "현대엔지니어링")
        self.assertEqual(
            canonical_company_name("한충전"),
            "한국전기차충전서비스",
        )
        self.assertEqual(issue_key(items[0]), issue_key(items[1]))
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            issue_key(items[0]),
            "deal:한국전기차충전서비스|현대엔지니어링|merger",
        )
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:deal:한국전기차충전서비스|현대엔지니어링|merger",
        )

    def test_named_regulatory_transaction_asset_is_one_stable_event(self) -> None:
        titles = (
            "공정위, 롯데·HD현대 석유화학 대산 1호 합병 조건부 승인",
            "공정위, 롯데케미칼·HD현대오일뱅크 '대산 1호' 조건부 승인",
            "공정위, 롯데·HD현대 '대산 1호' 조건부 승인",
        )
        items = [
            self._classified(title, index=12 + index)
            for index, title in enumerate(titles)
        ]

        self.assertTrue(all(item.story_role == ROLE_REGULATORY for item in items))
        self.assertEqual(
            {issue_key(item) for item in items},
            {"regulatory-asset:롯데hd현대|대산1호:combination"},
        )
        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 3)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:regulatory-asset:롯데hd현대|대산1호:combination",
        )

    def test_financing_extension_and_property_assets_are_not_ma(self) -> None:
        noise = (
            self._classified(
                "11조 몸값 카카오엔터 IPO 지연...앵커PE, 3100억 인수금융 두달 연장",
                index=20,
            ),
            self._classified(
                "롯데백화점 미아점 새 주인 후보 이지스…2200억 매각 협상",
                index=21,
            ),
            self._classified(
                "문 닫은 은행 점포 쏟아지는데⋯수천억 매물 ‘새 주인 찾기’ 난항",
                index=22,
            ),
        )

        for item in noise:
            with self.subTest(title=item.item.title):
                self.assertEqual(item.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(item.item, item))

    def test_new_deal_financing_and_operating_business_transfer_survive(self) -> None:
        financing = self._classified(
            "센트로이드, 애큐온 인수를 위한 1000억원 인수금융 조달 추진",
            index=23,
        )
        business = self._classified(
            "한빛리테일, 베타유통에 편의점 사업부·영업권 포괄 양도",
            "운영권과 인력 및 가맹계약을 승계하는 영업양수도 거래다.",
            index=24,
        )

        self.assertEqual(financing.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(financing.item, financing))
        self.assertEqual(business.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(business.item, business))

        signed_with_refinancing = self._classified(
            "알파, 베타 인수 계약 체결…인수금융 만기 연장",
            index=25,
        )
        closed_with_refinancing = self._classified(
            "알파, 베타 인수 완료…인수금융 리파이낸싱",
            index=26,
        )
        for item in (signed_with_refinancing, closed_with_refinancing):
            with self.subTest(title=item.item.title):
                self.assertEqual(item.event_type, EVENT_MNA)
                self.assertTrue(is_relevant(item.item, item))

        for index, title in enumerate(
            (
                "홈플러스 인수 본계약 10년…MBK 인수금융 만기 연장",
                "카카오엔터 인수 본계약 이후 2년…앵커PE 인수금융 두달 연장",
            ),
            start=27,
        ):
            historical = self._classified(title, index=index)
            with self.subTest(title=title):
                self.assertEqual(historical.event_type, EVENT_NON_DEAL)
                self.assertFalse(is_relevant(historical.item, historical))

    def test_mandatory_tender_commentary_is_not_a_legal_milestone(self) -> None:
        titles = (
            "의무공개매수 제도, 기업 M&A 위축 우려",
            "의무공개매수 범위 두고 전문가 의견 엇갈려",
            "고려아연 의무공개매수 범위 놓고 MBK와 분쟁",
        )
        for index, title in enumerate(titles, start=50):
            item = self._classified(title, index=index)
            with self.subTest(title=title):
                self.assertFalse(is_relevant(item.item, item))

    def test_verified_aug21_named_deals_do_not_disappear_as_unknown_region(self) -> None:
        domestic_titles = (
            "호산인베스트먼트, 채운패키지 경영권 인수 완료",
            "대신PE·유니드, 넥스플러스 힌지사업부 인수 무산",
            "교보생명, 악사손보 인수 추진",
            "유틸렉스, 유일 매출원 IT사업 매각 추진",
        )
        for index, title in enumerate(domestic_titles, start=53):
            item = self._classified(title, index=index)
            with self.subTest(title=title):
                self.assertEqual(item.event_type, EVENT_MNA)
                self.assertEqual(item.geography, GEO_DOMESTIC)
                self.assertTrue(is_relevant(item.item, item))

        foreign = self._classified(
            "버투, 35억달러 이상 브로커리지 매각 검토 보도",
            index=57,
        )
        self.assertEqual(foreign.event_type, EVENT_MNA)
        self.assertEqual(foreign.geography, GEO_FOREIGN)
        self.assertTrue(is_relevant(foreign.item, foreign))

    def test_spacex_cognition_denial_is_foreign_and_one_event(self) -> None:
        titles = (
            "코그니션, 스페이스X 인수설 공개 부인…논의한 적 없다",
            "스페이스X, 코딩 스타트업 인수 타진...코그니션 '사실 아니다' 반박",
            "스페이스X, AI 코딩 스타트업 '코그니션' 인수 불발…협력 논의는 지속",
        )
        items = [
            self._classified(title, index=30 + index)
            for index, title in enumerate(titles)
        ]

        for item in items:
            with self.subTest(title=item.item.title):
                self.assertEqual(item.geography, GEO_FOREIGN)
                self.assertEqual(
                    issue_key(item),
                    "alias:스페이스x코그니션|acquisition",
                )
                self.assertTrue(is_relevant(item.item, item))

        self.assertEqual(len(cluster_items(items)), 1)

    def test_foreign_customer_in_quoted_descriptor_does_not_set_deal_region(self) -> None:
        domestic_sale = self._classified(
            "'넷플릭스가 찍은 K-셋톱박스' 매물로…이노피아테크 새 주인 찾는다",
            index=40,
        )
        actual_foreign_deal = self._classified(
            "넷플릭스, 미국 AI 스타트업 알파랩스 인수 계약 체결",
            index=41,
        )

        self.assertEqual(domestic_sale.geography, GEO_DOMESTIC)
        self.assertTrue(is_relevant(domestic_sale.item, domestic_sale))
        self.assertEqual(actual_foreign_deal.geography, GEO_FOREIGN)

        domestic_sale_with_customer_context = self._classified(
            "이노피아테크, 넷플릭스 협력 강화하며 경영권 매각 추진",
            index=42,
        )
        self.assertEqual(domestic_sale_with_customer_context.geography, GEO_DOMESTIC)
        self.assertTrue(
            is_relevant(
                domestic_sale_with_customer_context.item,
                domestic_sale_with_customer_context,
            )
        )

    def test_dart_schema_headers_are_not_transaction_parties(self) -> None:
        for value in ("직업", "대상기간"):
            with self.subTest(value=value):
                self.assertTrue(is_dart_schema_label_value(value))
                self.assertEqual(clean_company_candidate(value), "")
                self.assertEqual(canonical_company_name(value), "")

        document = """
        <table>
          <tr><td>합병상대회사</td><td>회사명</td><td>직업</td><td>한국전기차충전서비스</td></tr>
          <tr><td>합병상대회사</td><td>회사명</td><td>대상기간</td><td>한국전기차충전서비스</td></tr>
        </table>
        """
        detail = extract_dart_transaction_detail(
            document,
            corp_name="현대엔지니어링",
            report_name="주요사항보고서(회사합병결정)",
        )

        self.assertEqual(
            detail["transaction_parties"],
            ["현대엔지니어링", "한국전기차충전서비스"],
        )
        self.assertNotIn("직업", str(detail))
        self.assertNotIn("대상기간", str(detail))

    def test_alpha_ai_acquisition_withdrawal_filings_are_one_failed_event(self) -> None:
        self.assertFalse(
            is_acquisition_withdrawal_report(
                "타법인주식및출자증권취득결정"
            )
        )
        self.assertFalse(
            is_acquisition_withdrawal_report("전환사채 발행결정 철회의 건")
        )
        titles_and_receipts = (
            (
                "알파AI - 기타주요경영사항 "
                "(전환사채(18,19회차)및 타법인주식 취득결정 철회의 건)",
                "20260820900473",
            ),
            (
                "알파AI - [기재정정]타법인주식및출자증권취득결정 "
                "(철회)",
                "20260820900474",
            ),
        )
        items = []
        for index, (title, receipt) in enumerate(titles_and_receipts):
            news = NewsItem(
                title=title,
                url=(
                    "https://dart.fss.or.kr/dsaf001/main.do?"
                    f"rcpNo={receipt}"
                ),
                source="OpenDART",
                published_at=datetime(2026, 8, 20, 23, 59, 59, tzinfo=KST),
                raw_snippet=title.partition(" - ")[2],
                origin="dart",
                metadata={
                    "corp_code": "00220109",
                    "receipt_no": receipt,
                    "companies": ["알파AI"],
                },
            )
            classified = classify_item(news, self.queries)
            items.append(classified)
            with self.subTest(title=title):
                self.assertEqual(classified.stage, "딜 무산/후속")
                self.assertEqual(classified.event_type, EVENT_MNA)
                self.assertEqual(classified.deal_status, STATUS_FAILED)
                self.assertTrue(is_relevant(news, classified))
                self.assertEqual(
                    issue_key(classified),
                    f"dart-withdrawal:알파ai|receipt-{receipt}:acquisition",
                )

        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        event_id = history_event_id(clusters[0])
        self.assertEqual(
            event_id,
            "event:dart-withdrawal:알파ai|receipt-20260820900473:acquisition",
        )
        self.assertNotIn("event:article:", event_id)

        rendered = render_telegram(
            Briefing(
                generated_at=datetime(2026, 8, 21, 8, 10, tzinfo=KST),
                items=items,
                top_items=[],
                delivery_clusters=clusters,
                display_event_ids=[event_id],
                event_statuses={event_id: "new"},
                event_fact_deltas={event_id: ["status:failed"]},
            )
        )
        self.assertEqual(rendered.count("\n1. "), 1)
        self.assertIn("철회", rendered)
        self.assertIn("status:failed", material_event_facts(clusters[0]))

        # A later collection may contain only the correction receipt.  Its
        # conservative per-filing ID differs from the paired chain anchor, but
        # exact DART URL provenance must still absorb the replay.
        as_of = datetime(2026, 8, 21, 8, 10, tzinfo=KST)
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history(
                items,
                ledger_path,
                as_of=as_of,
            )
            record_sent_events(
                Briefing(
                    generated_at=as_of,
                    items=items,
                    top_items=[],
                    delivery_clusters=clusters,
                    display_event_ids=display,
                    event_statuses=statuses,
                    event_fact_deltas=facts,
                ),
                ledger_path,
                recorded_at=as_of,
            )
            correction_only = [items[1]]
            replay_display, replay_statuses, _ = evaluate_event_history(
                correction_only,
                ledger_path,
                as_of=as_of + timedelta(hours=1),
            )

        correction_event_id = history_event_id(
            cluster_items(correction_only)[0]
        )
        self.assertEqual(replay_display, [])
        self.assertEqual(replay_statuses[correction_event_id], "unchanged")

    def test_dart_acquisition_withdrawals_are_scoped_by_verified_target(self) -> None:
        items = []
        for target, receipt in (
            ("대상바이오", "20260821900101"),
            ("대상로보틱스", "20260821900102"),
        ):
            title = (
                "한빛홀딩스 - [기재정정]"
                "타법인주식및출자증권취득결정 (철회)"
            )
            news = NewsItem(
                title=title,
                url=(
                    "https://dart.fss.or.kr/dsaf001/main.do?"
                    f"rcpNo={receipt}"
                ),
                source="OpenDART",
                published_at=datetime(2026, 8, 21, 7, 0, tzinfo=KST),
                raw_snippet=title.partition(" - ")[2],
                origin="dart",
                metadata={
                    "corp_code": "00999999",
                    "receipt_no": receipt,
                    "companies": ["한빛홀딩스", target],
                    "transaction_parties": ["한빛홀딩스", target],
                },
            )
            classified = classify_item(news, self.queries)
            self.assertEqual(
                issue_key(classified),
                f"dart-withdrawal:한빛홀딩스|{target}:acquisition",
            )
            items.append(classified)

        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            {history_event_id(cluster) for cluster in clusters},
            {
                "event:dart-withdrawal:한빛홀딩스|대상바이오:acquisition",
                "event:dart-withdrawal:한빛홀딩스|대상로보틱스:acquisition",
            },
        )

    def test_dart_withdrawal_original_receipt_links_targetless_correction(self) -> None:
        items = []
        for title, receipt, original in (
            (
                "한빛홀딩스 - 기타주요경영사항 "
                "(타법인주식 취득결정 철회의 건)",
                "20260811900101",
                "",
            ),
            (
                "한빛홀딩스 - [기재정정]"
                "타법인주식및출자증권취득결정 (철회)",
                "20260821900999",
                "20260811900101",
            ),
        ):
            metadata = {
                "corp_code": "00999999",
                "receipt_no": receipt,
                "companies": ["한빛홀딩스"],
            }
            if original:
                metadata["dart_original_receipt_no"] = original
            news = NewsItem(
                title=title,
                url=(
                    "https://dart.fss.or.kr/dsaf001/main.do?"
                    f"rcpNo={receipt}"
                ),
                source="OpenDART",
                published_at=datetime(2026, 8, 21, 7, 0, tzinfo=KST),
                raw_snippet=title.partition(" - ")[2],
                origin="dart",
                metadata=metadata,
            )
            items.append(classify_item(news, self.queries))

        clusters = cluster_items(items)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:dart-withdrawal:한빛홀딩스|receipt-20260811900101:acquisition",
        )

    def test_sk_stoa_new_buyer_search_is_not_prior_lapo_failure(self) -> None:
        title = (
            "라포랩스의 인수 취소 한달…SK스토아 '새 주인' 찾기 "
            "연말까지 갈까"
        )
        classified = self._classified(title, index=59)

        self.assertEqual(classified.stage, "진행 중 딜/매각설")
        self.assertIn(classified.deal_status, {STATUS_PROCESS, STATUS_RUMOR})
        self.assertNotEqual(classified.deal_status, STATUS_FAILED)
        self.assertEqual(classified.event_type, EVENT_MNA)
        self.assertTrue(is_relevant(classified.item, classified))
        self.assertEqual(
            issue_key(classified),
            "alias:sk스토아매각|acquisition",
        )

        cluster = cluster_items([classified])[0]
        event_id = history_event_id(cluster)
        self.assertEqual(
            event_id,
            "event:alias:sk스토아매각|acquisition",
        )
        self.assertEqual(
            _select_top_items(
                [classified],
                3,
                clusters=[cluster],
            ),
            [],
        )
        rendered = render_telegram(
            Briefing(
                generated_at=datetime(2026, 8, 21, 8, 10, tzinfo=KST),
                items=[classified],
                top_items=[],
                delivery_clusters=[cluster],
                display_event_ids=[event_id],
                event_statuses={event_id: "new"},
            )
        )
        self.assertNotIn("\n- 무산·철회", rendered)
        self.assertIn("SK스토아", rendered)

    def test_multi_issuer_ipo_result_roundup_preserves_aliases_and_parties(self) -> None:
        title = "티앤이코리아·유캐스트·엘리스그룹, 코스닥 상장예비심사 승인"
        expected_issuers = {"티앤이코리아", "유캐스트", "엘리스그룹"}
        classified = self._classified(title, index=45)

        self.assertEqual(classified.event_type, "ipo")
        self.assertEqual(
            set(classified.item.metadata.get("companies", [])),
            expected_issuers,
        )

        clusters = cluster_items([classified])
        self.assertEqual(len(clusters), 1)
        event_id = history_event_id(clusters[0])
        self.assertEqual(
            cluster_event_aliases(clusters[0]),
            {
                "event:capital-market:티앤이코리아:ipo",
                "event:capital-market:유캐스트:ipo",
                "event:capital-market:엘리스그룹:ipo",
            },
        )

        payload = json.loads(
            render_json(
                Briefing(
                    generated_at=datetime(2026, 8, 21, 8, 10, tzinfo=KST),
                    items=[classified],
                    top_items=[],
                    delivery_clusters=clusters,
                    display_event_ids=[event_id],
                    event_statuses={event_id: "new"},
                )
            )
        )
        self.assertEqual(len(payload["delivery_cards"]), 1)
        self.assertEqual(
            set(payload["delivery_cards"][0]["transaction_parties"]),
            expected_issuers,
        )

    def test_ipo_roundup_title_recovery_is_limited_to_result_lists(self) -> None:
        title = "티앤이코리아·유캐스트·엘리스그룹, 코스닥 상장예비심사 승인"
        expected = {"티앤이코리아", "유캐스트", "엘리스그룹"}
        self.assertEqual(set(explicit_ipo_roundup_title_issuers(title)), expected)
        self.assertEqual(
            _explicit_ipo_roundup_issuers(title, ["티앤이코리아"]),
            expected,
        )

        single_title = "엘리스그룹, 코스닥 상장예비심사 승인"
        self.assertEqual(explicit_ipo_roundup_title_issuers(single_title), [])
        self.assertEqual(
            _explicit_ipo_roundup_issuers(single_title, ["엘리스그룹"]),
            set(),
        )
        single = self._classified(single_title, index=46)
        self.assertEqual(
            history_event_id(cluster_items([single])[0]),
            "event:capital-market:엘리스그룹:ipo",
        )

        application_title = (
            "티앤이코리아·유캐스트·엘리스그룹, 코스닥 상장예비심사 신청"
        )
        self.assertEqual(
            explicit_ipo_roundup_title_issuers(application_title),
            [],
        )
        self.assertEqual(
            _explicit_ipo_roundup_issuers(
                application_title,
                ["티앤이코리아"],
            ),
            set(),
        )

    def test_generic_party_fragments_are_blocked_but_investee_is_preserved(self) -> None:
        for value in (
            "M&A",
            "전부",
            "일반주주",
            "잔여주식",
            "참전에",
            "바이오",
            "직업",
            "대상기간",
        ):
            with self.subTest(value=value):
                self.assertEqual(clean_company_candidate(value), "")
                self.assertEqual(canonical_company_name(value), "")

        funding = self._classified(
            "'AI 의약 플랫폼' 미라보 바이오, 프리 A 40억원 투자 유치[마켓인]",
            "미라보 바이오는 스톤브릿지벤처스가 참여한 프리 A 투자를 유치했다.",
            index=50,
        )

        self.assertEqual(funding.event_type, EVENT_STARTUP_FUNDING)
        self.assertTrue(is_relevant(funding.item, funding))
        self.assertIn("미라보 바이오", extract_companies(funding.item))
        self.assertNotIn("바이오", extract_companies(funding.item))
        self.assertEqual(issue_key(funding), "funding:미라보바이오")


if __name__ == "__main__":
    unittest.main()
