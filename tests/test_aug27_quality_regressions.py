from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import _is_governance_analysis_recovery_item
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    _cluster_primary_item,
    _telegram_editorial_sort_key,
    _transaction_status_label,
    filter_telegram_delivery_clusters,
    render_telegram,
)
from newsclipper.taxonomy import (
    EVENT_GOVERNANCE,
    EVENT_MINORITY_EQUITY,
    EVENT_MNA,
    EVENT_NON_DEAL,
    GEO_DOMESTIC,
    GEO_FOREIGN,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 27, 8, 10, tzinfo=KST)


def _classified(
    title: str,
    *,
    index: int,
    snippet: str = "",
    source: str = "example.co.kr",
    url: str | None = None,
    metadata: dict[str, object] | None = None,
    origin: str = "naver_news",
    published_at: datetime | None = None,
) -> ClassifiedItem:
    item = NewsItem(
        title=title,
        url=url or f"https://example.co.kr/aug27-{index}",
        source=source if origin != "dart" else "OpenDART",
        published_at=published_at or AS_OF + timedelta(minutes=index),
        raw_snippet=snippet,
        origin=origin,
        metadata=dict(metadata or {}),
    )
    return classify_item(item, load_queries())


class August27QualityRegressionsTest(unittest.TestCase):
    def test_specialist_governance_analysis_is_recovered_and_rendered(self) -> None:
        title = (
            "[한화 김동선 독자노선] 사업 갈랐지만 지분 그대로, "
            "3세승계 '선분리 후정리'"
        )
        article = _classified(
            title,
            index=1,
            source="thebell.co.kr",
            url=(
                "https://www.thebell.co.kr/front/newsview.asp?"
                "code=00&key=202608251229408360101317"
            ),
            published_at=datetime(2026, 8, 25, 13, 32, tzinfo=KST),
            metadata={
                "query_provenance": ["site:thebell.co.kr 승계"],
                "companies": ["한화", "김동선"],
            },
        )

        self.assertEqual(article.event_type, EVENT_GOVERNANCE)
        self.assertEqual(article.story_role, "analysis")
        self.assertTrue(is_relevant(article.item, article))
        self.assertTrue(
            _is_governance_analysis_recovery_item(
                article.item,
                datetime(2026, 8, 24, 8, 10, tzinfo=KST),
            )
        )

        cluster = cluster_items([article])[0]
        self.assertIn(":2026-08-25", history_event_id(cluster))
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        rendered = render_telegram(
            Briefing(
                generated_at=AS_OF.astimezone(timezone.utc),
                items=[article],
                top_items=[],
            )
        )
        self.assertIn("[지배구조·승계·제도]", rendered)
        self.assertIn("독자노선", rendered)

        speculative = _classified(
            "[한화 승계구도] 김동선 독자노선 키우나? 지분 정리 가능성",
            index=2,
            source="thebell.co.kr",
        )
        self.assertFalse(is_relevant(speculative.item, speculative))

    def test_daegu_sale_failure_survives_one_governance_outlier(self) -> None:
        titles = [
            "대구백화점 매각 무산…새 주인 찾기 원점",
            "대구백화점 매각 불발…인수 협상 종료",
            "대구백화점 매각 계약 해제…거래 무산",
            "대구백화점 새 주인 찾기 실패…매각 원점",
            "대구백화점, 최대주주 변경 무산",
        ]
        items = [_classified(title, index=10 + index) for index, title in enumerate(titles)]
        for item in items[:-1]:
            item.event_type = EVENT_MNA
            item.story_role = "transaction"
        items[-1].event_type = EVENT_GOVERNANCE
        items[-1].story_role = "status_update"

        result = run_daily_preflight(items)

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 5)
        self.assertEqual(result.diagnostics["taxonomy_conflict_cards_withheld"], 0)

    def test_kb_techcombank_variants_form_one_control_event(self) -> None:
        domestic_view = _classified(
            "국민銀, 베트남 대형 민간은행 지분 인수 검토",
            index=20,
            snippet="KB국민은행이 베트남 테크콤뱅크 지분 인수를 검토한다.",
            metadata={"companies": ["국민은행", "테크콤뱅크"]},
        )
        crossborder_view = _classified(
            "KB국민은행, 베트남 테크콤뱅크 지분 인수 추진…20억 달러 규모",
            index=21,
            metadata={"companies": ["KB국민은행", "테크콤뱅크"]},
        )
        domestic_view.event_type = EVENT_MNA
        domestic_view.control_effect = "control_transfer"
        domestic_view.story_role = "transaction"
        crossborder_view.event_type = EVENT_MINORITY_EQUITY
        crossborder_view.control_effect = "unknown"
        crossborder_view.story_role = "transaction"

        result = run_daily_preflight([domestic_view, crossborder_view])

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)
        self.assertEqual(result.diagnostics["taxonomy_conflict_cards_withheld"], 0)

    def test_sk_gas_korean_and_english_style_names_share_one_event(self) -> None:
        news = _classified(
            "SK가스, SK어드밴스드 흡수합병…사업 경쟁력 강화",
            index=30,
            metadata={"companies": ["SK가스", "SK어드밴스드"]},
        )
        filing = _classified(
            "에스케이가스 - 주요사항보고서(회사합병결정)",
            index=31,
            snippet="에스케이어드밴스드를 흡수합병",
            origin="dart",
            metadata={
                "companies": ["에스케이가스", "에스케이어드밴스드"],
                "transaction_parties": ["에스케이가스", "에스케이어드밴스드"],
                "corp_code": "01234567",
                "receipt_no": "20260827000001",
                "dart_report_family": "merger-decision",
            },
        )

        clusters = cluster_items([news, filing])

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertFalse(history_event_id(clusters[0]).startswith("event:article:"))

    def test_public_sale_reset_replaces_stale_preferred_bidder(self) -> None:
        article = _classified(
            "롯데손보, 공개매각으로 판 바꾼다…새 주인 찾을까",
            index=40,
            snippet="과거 우선협상대상자 선정 뒤 협상이 결렬됐다.",
            metadata={"companies": ["롯데손보"]},
        )
        article.tags.append("우선협상대상자 선정")
        article.deal_status = "process"
        cluster = cluster_items([article])[0]

        facts = material_event_facts(cluster)

        self.assertIn("status:public-sale-preparation", facts)
        self.assertNotIn("status:preferred-bidder", facts)
        self.assertEqual(_transaction_status_label(article), "공개매각 전환")
        rendered = render_telegram(
            Briefing(
                generated_at=AS_OF.astimezone(timezone.utc),
                items=[article],
                top_items=[],
            )
        )
        self.assertIn("공개매각으로 판 바꾼다", rendered)
        self.assertNotIn("우선협상대상자 선정", rendered)

    def test_tender_offer_information_investigation_is_not_a_deal(self) -> None:
        article = _classified(
            "'공개매수 정보' 미리 알고 투자했나…금융당국, 한미회계법인 압수수색",
            index=50,
        )

        self.assertEqual(article.event_type, EVENT_NON_DEAL)
        self.assertFalse(is_relevant(article.item, article))

    def test_direct_merger_report_outranks_newer_aftermarket_reaction(self) -> None:
        direct = _classified(
            "SK이노베이션, SKIET 흡수합병 결정",
            index=60,
            metadata={"companies": ["SK이노베이션", "SKIET"]},
        )
        reaction = _classified(
            "[애프터마켓 리뷰] SK이노베이션, SKIET 흡수합병에 급락 마감",
            index=61,
            metadata={"companies": ["SK이노베이션", "SKIET"]},
        )
        direct.event_type = EVENT_MNA
        direct.deal_status = "announced"
        direct.stage = "확정 딜/공시"
        direct.story_role = "transaction"
        reaction.event_type = EVENT_MNA
        reaction.deal_status = "announced"
        reaction.stage = "확정 딜/공시"
        reaction.story_role = "transaction"
        cluster = cluster_items([direct, reaction])[0]

        self.assertIs(_cluster_primary_item(cluster), direct)

    def test_pims_sale_is_domestic_and_domestic_startup_outranks_foreign(self) -> None:
        pims = _classified(
            "케이스톤파트너스, 쇼핑몰 관리 1위 핌즈 매각 시동",
            index=70,
            metadata={"companies": ["케이스톤파트너스", "핌즈"]},
        )
        self.assertEqual(pims.geography, GEO_DOMESTIC)
        self.assertEqual(
            filter_telegram_delivery_clusters(cluster_items([pims])),
            cluster_items([pims]),
        )

        domestic = _classified(
            "새비로보틱스, 50억원 프리A 투자 유치",
            index=71,
            metadata={"companies": ["새비로보틱스"]},
        )
        foreign = _classified(
            "딥시크, 500억 위안 규모 Pre-IPO 투자 유치",
            index=72,
            metadata={"companies": ["딥시크"], "geography": "foreign"},
        )
        self.assertEqual(foreign.geography, GEO_FOREIGN)
        self.assertGreater(
            _telegram_editorial_sort_key(cluster_items([domestic])[0]),
            _telegram_editorial_sort_key(cluster_items([foreign])[0]),
        )

    def test_wrtn_name_and_background_seed_round_do_not_split_series_c(self) -> None:
        short_name = _classified(
            "뤼튼, 1000억원 규모 시리즈C 투자 유치",
            index=80,
            snippet="뤼튼은 창업 초기 시드 투자를 유치한 바 있다.",
            metadata={"companies": ["뤼튼"]},
        )
        legal_name = _classified(
            "뤼튼테크놀로지스, 1000억 규모 시리즈C 투자 유치",
            index=81,
            metadata={"companies": ["뤼튼테크놀로지스"]},
        )

        clusters = cluster_items([short_name, legal_name])

        self.assertEqual(len(clusters), 1)
        facts = material_event_facts(clusters[0])
        self.assertIn("round:series-c", facts)
        self.assertNotIn("round:seed", facts)


if __name__ == "__main__":
    unittest.main()
