"""Location belongs to the sold asset, even if the report names its parent first."""
from datetime import datetime
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.geography_evidence import enrich_unknown_geographies
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section, render_telegram
from newsclipper.sale_objects import subsidiary_sale, whole_operator_bid
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets

CUTOFF = datetime.fromisoformat("2026-12-11T08:12:00+09:00")


def news(title, snippet="", index=0):
    item = NewsItem(title, f"https://press{index}.example/news/{index}", "news", CUTOFF,
                    raw_snippet=snippet, origin="naver_news")
    return classify_item(item, load_queries())


def assess(*rows, cutoff=CUTOFF):
    clusters = run_daily_preflight(list(rows)).clusters
    prepare_target_markets(clusters, cutoff.date())
    recheck_publication_target_markets(clusters, list(rows), as_of=cutoff)
    return clusters


class SaleSubjectTest(TestCase):
    def test_overseas_sale_is_distinct_from_the_parent_changing_hands(self):
        rows = [
            news("다올투자증권, 4년만에 태국법인 분리매각 추진", "다올투자증권은 다올 타일랜드 매각을 추진 중이다."),
            news("다올투자證, 태국법인 매각 추진…유동성 확보 나서", "유진투자증권은 다올투자증권 지분 52.26%를 인수한다.", 1),
            news("다올證 태국법인 매각 추진…알짜 자회사 팔아 유동성 확보", "다올투자증권이 해외 자회사인 태국법인 매각을 추진한다.", 2),
            news("유진투자증권, 다올투자증권 경영권 인수 계약", "유진투자증권과 다올투자증권이 계약했다.", 3),
        ]
        clusters = assess(*rows)
        self.assertEqual(len(clusters), 2)
        sale, = [cluster for cluster in clusters if len(cluster.items) == 3]
        self.assertEqual(history_event_id(sale), "event:ownership-transfer:다올투자증권태국법인")
        self.assertEqual(public_cluster_section(sale), "한국 연계 M&A")
        self.assertEqual(sale.representative.item.metadata["_publication_target_market"]["country"], "TH")
        for preliminary in (True, False):
            self.assertIn(sale, filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=preliminary))

    def test_domestic_brokerage_with_a_thai_subsidiary_is_not_the_subsidiary_sale(self):
        cutoff = datetime.fromisoformat("2026-12-02T08:12:00+09:00")
        title = "유진투자증권, 다올투자증권 품는다…2년 내 합병 완료"
        lead = "유진투자증권이 국내 30위권 증권사인 다올투자증권을 3000억 원에 인수한다. 태국 현지 법인을 운영하고 있다."
        for text, expected in ((lead, "KR"), (lead.replace("다올투자증권", "다른증권"), ""),
                               (lead.replace("국내", "해외"), ""), (lead.replace("유진투자증권", "가온증권"), "")):
            row = news(title, text)
            row.item.published_at = cutoff
            cluster, = assess(row, cutoff=cutoff)
            self.assertEqual(cluster.representative.item.metadata["_publication_target_market"]["country"], expected)
            if expected:
                self.assertEqual(public_cluster_section(cluster), "국내 M&A")

    def test_no_parent_or_publisher_shortcut(self):
        for title in ("해외 태국법인 매각 추진", "가람그룹, 태국법인 매각 자문", "한국제약, 태국법인 지분 2% 매각"):
            self.assertIsNone(subsidiary_sale(title))
        cluster, = assess(news("가람그룹, 태국법인 매각 추진", "다올투자증권은 고객사다."))
        self.assertFalse(cluster.representative.item.metadata["_publication_target_market"]["korea_link"])
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_target_alias_is_local_to_a_domestic_company_described_in_this_report(self):
        title = "새봄파트너스, 기업집단 자동차부품사 AMS 인수 추진"
        text = "국내 중견 자동차 조명부품 전문기업 에이엠에스(이하 AMS)가 경영권 매각을 추진 중이다."
        for snippet, expected in ((text, "KR"), (text.replace("AMS", "ABM"), ""),
                                  (text.replace("중견", "수출"), ""), (text.replace("국내", "해외"), "")):
            cluster, = assess(news(title, snippet))
            self.assertEqual(cluster.representative.item.metadata["_publication_target_market"]["country"], expected)

    def test_asset_country_evidence_stays_with_the_named_asset(self):
        for title, lead, expected in (
            ("가온, 인천소재 지분 50% 매각", "가온인천소재는 생산설비뿐 아니라 인천에 공장 부지를 보유하고 있다.", "KR"),
            ("가온, 인천소재 지분 50% 매각", "가온화학은 생산설비뿐 아니라 인천에 공장 부지를 보유하고 있다.", ""),
            ("가온, 별빛CC 매각 추진", "경기 여주 27홀 회원제 골프장의 매각 희망가를 공개했다.", "KR"),
            ("가온, 별빛CC 매각 추진", "경기 여주 27홀 회원제 골프장의 이용료가 올랐다.", ""),
            ("의료기기 기업의 위기…다온AI, 상장폐지 위기 속 매각 추진",
             "다온AI가 M&A 시장에 매물로 나왔다. 수원회생법원은 최근 다온AI의 M&A를 통한 회생을 검토했다.", "KR"),
            ("의료기기 기업의 위기…다온AI, 상장폐지 위기 속 매각 추진",
             "다온AI가 M&A 시장에 매물로 나왔다. 수원회생법원은 최근 누리AI의 M&A를 통한 회생을 검토했다.", ""),
        ):
            with self.subTest(lead=lead):
                cluster, = assess(news(title, lead))
                self.assertEqual(cluster.representative.item.metadata["_publication_target_market"]["country"], expected)

    def test_brand_sale_requires_the_same_buyers_bid_for_the_whole_operator(self):
        title = "[단독]LG생활건강, 비건 화장품 ‘퓨리토서울’ 인수 추진"
        text = "LG생활건강이 퓨리토서울을 보유한 기업 하이네이처의 지분 100% 인수를 추진 중이다."
        sale = news("코스톤아시아, 하이네이처 매각…투자 회수 눈앞", "코스톤아시아가 퓨리토서울 운영사 하이네이처 매각을 추진한다.", 1)
        cluster, = assess(news(title, text), sale)
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:하이네이처")
        self.assertEqual(len(cluster.items), 2)
        for other in (text.replace("100%", "10%"), text.replace("LG생활건강", "다른투자사"), text.replace("퓨리토서울", "다른브랜드")):
            self.assertFalse(whole_operator_bid(title, other))

    def test_public_brand_bid_section_depends_on_the_operator_not_the_price_or_seller(self):
        title = "[단독]LG생활건강, 비건 화장품 ‘퓨리토서울’ 인수 추진"
        lead = "LG생활건강이 퓨리토서울을 갖고 있는 기업 하이네이처 지분 100% 인수를 추진 중이다. 거래가는 4000억원대로 거론된다."
        for seller, extra, expected in (
            (False, "", "M&A · 지역 확인 중"),
            (True, "", "M&A · 지역 확인 중"),
            (True, " 하이네이처는 한국 기업이다.", "국내 M&A"),
            (True, " 하이네이처는 미국 기업이다.", "한국 연계 M&A"),
        ):
            with self.subTest(seller=seller, extra=extra):
                rows = [news(title, lead + extra)]
                if seller:
                    rows.append(news(
                        "코스톤아시아, 하이네이처 매각…투자 회수 눈앞",
                        "국내 사모펀드(PEF) 운용사 코스톤아시아가 비건 스킨케어 브랜드 ‘퓨리토서울’ 운영사 "
                        "하이네이처 매각을 통해 투자회수에 나선다.", 1,
                    ))
                enrich_unknown_geographies(rows, evidence_items=rows, as_of=CUTOFF, allow_network=False)
                rows = [classify_item(row.item, load_queries()) for row in rows]
                cluster, = assess(*rows)
                self.assertEqual(public_cluster_section(cluster), expected)
                message = render_telegram(Briefing(CUTOFF, rows, [], delivery_clusters=[cluster]))
                self.assertIn(f"<b>[{escape(expected)}]</b>", message)
                self.assertEqual(message.count("퓨리토서울"), 1)

    def test_whole_company_bid_uses_the_operator_profile_not_the_brand_profile(self):
        for brand, operator, expected in (("별빛물류", "한익스프레스", "KR"), ("한익스프레스", "별빛물류", "")):
            cluster, = assess(news(
                f"가람그룹, ‘{brand}’ 인수 추진",
                f"가람그룹이 {brand}를 보유한 기업 {operator}의 지분 100% 인수를 추진 중이다.",
            ))
            record = cluster.representative.item.metadata["_publication_target_market"]
            self.assertEqual(record["country"], expected)
            self.assertEqual({row["target"] for row in record["evidence"]}, {operator} if expected else set())

    def test_recap_requires_same_transferred_unit_price_and_prior_signing(self):
        title = "알멕, 오르비텍 항공사업부 330억에 인수…항공부품 진출"
        snippet = "알멕 자회사 에이엑스에어로스페이스(AX Aerospace)는 지난 2일 오르비텍과 항공사업부에 대한 영업양수도 계약을 체결했다고 공시했다."
        event_id = "event:ownership-transfer:오르비텍항공사업부"
        entry = {"last_sent": "2026-12-03T08:14:00+09:00", "facts": ["control:business_transfer", "price:330억원"]}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.json"
            path.write_text(json.dumps({"version": 1, "events": {event_id: entry}}))
            for headline, lead, repeated in ((title, snippet, True), (title, snippet.replace("2일", "8일"), False),
                                             (title.replace("330억", "355억"), snippet, False),
                                             (title, snippet.replace("오르비텍", "타회사"), False)):
                with self.subTest(headline=headline, lead=lead):
                    row = news(headline, lead)
                    ids, states, _ = evaluate_event_history([row], path, as_of=CUTOFF)
                    self.assertEqual(states.get(event_id) == "unchanged", repeated)
                    self.assertEqual(bool(ids), not repeated)
