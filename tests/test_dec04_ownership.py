from datetime import datetime, timedelta, timezone
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import clean_company_candidate, ownership_headline_roles
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.geography_evidence import enrich_unknown_geographies
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section
from newsclipper.target_market import prepare_target_markets


DAY = datetime(2026, 12, 4, 8, tzinfo=timezone(timedelta(hours=9)))


class DecemberOwnershipTests(unittest.TestCase):
    def cluster(self, title, snippet=""):
        item = NewsItem(title, "https://publisher.example/story", "publisher", DAY, snippet, "naver_news", {})
        queries = load_queries()
        enrich_unknown_geographies([classify_item(item, queries)], as_of=DAY)
        cluster = run_daily_preflight([classify_item(item, queries)]).clusters[0]
        prepare_target_markets([cluster], DAY.date())
        return cluster

    def test_resale_keeps_numeric_brand_and_discards_historical_buyout(self):
        cluster = self.cluster("[단독] SK, 11번가 완전자회사 편입 1년 만에 재매각 추진",
                               "SK플래닛은 지난해 11번가 지분 100%를 인수했다.")
        self.assertEqual(history_event_id(cluster), "event:ownership-transfer:11번가")
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        self.assertIn("11번가", cluster.representative.item.metadata["companies"])
        self.assertEqual(public_cluster_section(self.cluster("라닉스, 경영권 매각 추진")), "국내 M&A")

    def test_denial_binds_only_the_responding_seller(self):
        cluster = self.cluster("LG전자, '60년 TV 사업 매각설' 정면 부인…사실무근",
                               "중국 업체에 TV 사업을 매각한다는 보도를 부인했다.")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        self.assertEqual(cluster.representative.item.metadata["_publication_target_market"]["country"], "")

    def test_family_stake_review_does_not_redirect_another_sale(self):
        cluster = self.cluster("구자은 등 LS 3·4세, '인베니' 지분 48%까지 확대…승계·배당 곳간 키운다")
        self.assertEqual(cluster.representative.event_type, "governance")
        self.assertEqual(cluster.representative.item.metadata["_publication_target_market"]["country"], "KR")
        self.assertFalse(ownership_headline_roles("한국산업, 미국법인 매각…'서울전자' 지분 20% 확대"))
        for word in ("누적", "공시상", "없었다"):
            self.assertFalse(clean_company_candidate(word))

    def test_old_completion_requires_a_dated_filing_by_this_issuer(self):
        title = "블루엠텍 최대주주 교체…713만1777주 인수 완료"
        old = "블루엠텍의 11월 27일 ‘최대주주변경’ 공시에 따르면 변경 사유는 주식양수도 계약의 거래 종결이다."
        for headline, snippet, held in [
            (title, old, True),
            (title, old.replace("11월 27일", "12월 3일"), False),
            (title, old.replace("블루엠텍", "다른회사"), False),
            (title, "다른 인수자가 713만1777주를 인수했다.", False),
            (title, old + " 이후 양수인이 변경됐다.", False),
            (title + " 못 해", old, False),
        ]:
            with self.subTest(headline=headline, snippet=snippet):
                cluster = self.cluster(headline, snippet)
                result = run_pre_send_quality_gate([cluster], selected_event_ids=[history_event_id(cluster)],
                                                  as_of=DAY, window_start=DAY - timedelta(days=1))
                reasons = {code for entry in result.review_entries for code in entry.reason_codes}
                self.assertEqual("completion_reported_before_window" in reasons, held)
