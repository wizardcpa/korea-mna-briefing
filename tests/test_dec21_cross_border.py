"""A foreign target must not screen out a Korean acquirer or vendor."""
from datetime import datetime, timedelta
import os
from unittest import TestCase
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.filing_summaries import corrected_share_schedule
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.sale_objects import regional_share_trade, reported_board_decision
from newsclipper.renderers import (
    MINORITY_EQUITY_SECTION, TELEGRAM_MA_CROSS_BORDER_SECTION, filter_telegram_delivery_clusters,
    public_cluster_section, select_telegram_delivery_event_ids, _telegram_cluster_lines, _telegram_delivered_facts,
)
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from tests.test_listed_issuer_target import FakeDart
from newsclipper import official_geography

NOW = datetime.fromisoformat("2026-12-21T08:13:00+09:00")


def story(title, lead="", i=1):
    return classify_item(NewsItem(title, f"https://reader.example/deal/{i}", "reader.example",
                                  NOW - timedelta(minutes=30), lead, "naver_news"), load_queries())


def check(clusters):
    prepare_target_markets(clusters, NOW.date())
    eligible = filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=True)
    result = run_pre_send_quality_gate(eligible, selected_event_ids=[history_event_id(c) for c in eligible], as_of=NOW)
    allowed = [c for c in eligible if history_event_id(c) in result.public_event_ids]
    recheck_publication_target_markets(allowed, [r for c in clusters for r in c.items], as_of=NOW)
    return filter_telegram_delivery_clusters(allowed)


class CrossBorderAccessTest(TestCase):
    def test_regional_subsidiaries_are_not_the_parent_or_each_other(self):
        snippet = "세아특수강은 지난 6월 이사회를 열고 보유 지분 전량을 매각하기로 결정했다."
        rows = [story(f"세아특수강, 中 {city} 법인 13년 만에 매각…해외 사업 조정", snippet, i)
                for i, city in enumerate(("톈진", "베이징"))]
        self.assertTrue(all(is_relevant(row.item, row) for row in rows))
        shown = check(run_daily_preflight(rows).clusters)
        self.assertEqual({history_event_id(c) for c in shown},
                         {"event:ownership-transfer:세아특수강중국톈진법인",
                          "event:ownership-transfer:세아특수강중국베이징법인"})
        for cluster in shown:
            self.assertEqual(public_cluster_section(cluster), TELEGRAM_MA_CROSS_BORDER_SECTION)
            self.assertIn("지난 6월 이사회", "\n".join(_telegram_cluster_lines(cluster, 1, True)))
        self.assertFalse(reported_board_decision(rows[0].item.title, "지난 6월 이사회를 소집했다."))
        self.assertEqual(regional_share_trade("한빛기업, 日 도쿄 법인 인수"), ("buyer", "한빛기업", "일본", "일본 도쿄법인"))
        for title in ("한빛기업, 美 보스턴 법인 매각 자문", "한빛기업, 中 톈진 법인 매각설 부인",
                      "한빛기업, 중동 플랜트 본계약 체결", "한빛기업, 中 상하이 법인 인수 무산"):
            self.assertIsNone(regional_share_trade(title))

    def test_filed_change_of_schedule_survives_a_generic_news_lead(self):
        for action, role, label in (("양도", "seller", "처분"), ("취득", "buyer", "취득")):
            with self.subTest(action=action):
                news = story(f"한빛기업, 해외 자회사 주식 {label} 추진")
                news.deal_status = "process"
                change = {"item": action + "예정일자", "before": "2026년 12월 17일", "after": "2026년 12월 21일"}
                meta = {
                    "dart_is_correction": True, "dart_correction_changes": [change],
                    "transaction_party_roles": {role: ["한빛기업"], "target": ["Sun Tech"]},
                    "transaction_material_fields": {"target": "Sun Tech", "closing_date": "2026-12-21"},
                }
                filing = classify_item(NewsItem(
                    f"한빛기업 - [기재정정]주요사항보고서(타법인주식및출자증권{action}결정)",
                    "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261218000001", "OpenDART",
                    NOW - timedelta(days=2), "", "dart", metadata=meta), load_queries())
                cluster = IssueCluster("test", news, [news, filing])
                delta = {f for f in material_event_facts([filing]) if f.startswith("deal-field:closing-date:")}
                self.assertTrue(delta)
                text = "\n".join(_telegram_cluster_lines(cluster, 1, True))
                self.assertIn(f"Sun Tech 주식 {label} 예정일 2026.12.17→2026.12.21로 변경", text)
                self.assertEqual(text.count("2026.12.21"), 1)
                self.assertNotIn("완료", text)
                self.assertTrue(delta <= _telegram_delivered_facts(cluster, delta))
                for value in ("2026.12.25", "2026.02.31", "미정", "2026.12.17"):
                    change["after"] = value
                    self.assertEqual(corrected_share_schedule(filing.item), ("", {}))
                change["after"] = "2026-12-21"
                meta["transaction_party_roles"][role] = ["다른회사"]
                self.assertEqual(corrected_share_schedule(filing.item), ("", {}))

    def test_listed_filer_must_itself_be_the_named_buyer_or_seller(self):
        for action, role, kind in (("양도", "seller", "sale"), ("취득", "buyer", "acquisition")):
            for actor, stock, country, expected in (
                ("(주)한빛기업", "123456", "", True),
                ("한빛기업미국법인", "123456", "", False),
                ("한빛기업", "900123", "", False),
                ("한빛기업", "123456", "SG", False),
                ("한빛기업", "", "", False),
            ):
                with self.subTest(action=action, actor=actor, stock=stock, country=country):
                    notice = "20261218000364"
                    news = story("한빛기업, 미국 사업 재편 나섰나…자회사 지분 거래")
                    filing = classify_item(NewsItem(
                        f"한빛기업 - [기재정정]주요사항보고서(타법인주식및출자증권{action}결정)",
                        f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={notice}", "OpenDART",
                        NOW - timedelta(days=2), "", "dart", metadata={
                            "receipt_no": notice, "stock_code": stock, "dart_detail_status": "ok",
                            "transaction_type": kind, role + "_country": country,
                            "transaction_party_roles": {role: [actor], "target": ["Sun Tech"]},
                            "dart_target_nationality": {"target": "Sun Tech", "country": "US"},
                        }), load_queries())
                    group = IssueCluster("sale", news, [news, filing])
                    prepare_target_markets([group], NOW.date())
                    self.assertEqual(news.item.metadata["_publication_target_market"]["korea_link"], expected)
                    recheck_publication_target_markets([group], group.items, as_of=NOW)
                    market = news.item.metadata["_publication_target_market"]
                    self.assertEqual((market["country"], market["korea_link"]), ("US", expected))

    def test_korean_buyer_or_seller_no_size_or_publisher_minimum(self):
        for tail in ("지분 100% 인수 계약", "지분 전량 매각", "지분 4% 인수", "지분 3%를 매각", "5억원에 인수"):
            with self.subTest(tail=tail):
                row = story(f"효성티앤에스, 영국 노트머신 {tail}")
                row.geography = "foreign"
                row.event_type = "minority_equity" if tail.startswith(("지분 4", "지분 3")) else "mna"
                group = IssueCluster("new", row, [row])
                self.assertEqual(check([group]), [group])
                self.assertTrue(row.item.metadata["_publication_target_market"]["korea_link"])
                self.assertEqual(public_cluster_section(group), MINORITY_EQUITY_SECTION
                                 if row.event_type == "minority_equity" else TELEGRAM_MA_CROSS_BORDER_SECTION)
                with patch("newsclipper.renderers.TELEGRAM_TOTAL_CARD_LIMIT", 0), patch(
                        "newsclipper.renderers.TELEGRAM_OVERSEAS_CARD_LIMIT", 0):
                    self.assertEqual(select_telegram_delivery_event_ids([group]), [history_event_id(group)])

    def test_check_named_actor_before_dropping_foreign_transaction(self):
        when = datetime.now(official_geography.KST).replace(microsecond=0)
        for action in ("인수", "매각"):
            row = story("한빛정밀, 미국 다이렉트미드스트림 지분 " + action)
            row.item.published_at = when - timedelta(minutes=10)
            row.geography = "foreign"
            group = IssueCluster("fresh", row, [row])
            prepare_target_markets([group], when.date())
            self.assertEqual(filter_telegram_delivery_clusters([group], retain_unresolved_for_review=True), [group])
            self.assertFalse(filter_telegram_delivery_clusters([group]))
            with patch.dict(os.environ, {"DART_API_KEY": "test-key"}), patch.object(
                    official_geography, "_read", side_effect=FakeDart()):
                recheck_publication_target_markets([group], [row], as_of=when, allow_network=True)
            self.assertEqual(filter_telegram_delivery_clusters([group]), [group])

    def test_incidental_customer_cannot_bypass_foreign_only_threshold(self):
        row = story("비바코, 미국 푸른에너지 인수 계약 체결…효성티앤에스에 납품", "효성티앤에스는 기존 고객사다.")
        self.assertEqual(row.event_type, "mna")
        row.geography = "foreign"
        group = IssueCluster("other", row, [row])
        self.assertEqual(check([group]), [])
        self.assertFalse(row.item.metadata["_publication_target_market"]["korea_link"])

    def test_quoted_target_and_price_survive_full_identity_check(self):
        row = story("엔씨, 이탈리아 리워드 플랫폼 ‘스크램블리’ 1683억원에 인수",
                    "자회사를 통해 지분 70%를 확보한다. 스크램블리는 이탈리아 밀라노에서 설립됐다.")
        group, = check(run_daily_preflight([row]).clusters)
        self.assertIn("스크램블리", history_event_id(group))
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_CROSS_BORDER_SECTION)

    def test_sale_of_a_holders_entire_stake_is_not_a_full_buyout(self):
        sale = story("中 텐센트, YG엔터테인먼트 지분 전량 매각")
        purchase = story("[엔터 마켓] 텐센트, YG 안 떠났다…지분 4.3% TME 인수",
                         "텐센트가 보유하던 와이지엔터테인먼트(122870, 이하 YG) 지분이 TME로 넘어갔다.", 2)
        group, = check(run_daily_preflight([purchase, sale]).clusters)
        self.assertEqual(len(group.items), 2)
        self.assertEqual(public_cluster_section(group), MINORITY_EQUITY_SECTION)
        self.assertIn("와이지엔터테인먼트", history_event_id(group))
        self.assertIn("4.3% TME", _telegram_cluster_lines(group, 1, True)[0])
