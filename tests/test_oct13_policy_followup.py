"""Eligibility and presentation contracts recovered after the cloud-only draft."""
import copy
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import (
    _telegram_display_title,
    filter_telegram_delivery_clusters,
    public_cluster_section,
    select_telegram_delivery_event_ids,
)
from tests.test_oct08_editorial_policy import NOW, transaction


class October13PolicyFollowupTest(unittest.TestCase):
    def test_official_major_foreign_source_does_not_need_a_second_media_report(self):
        for origin in ("company_release", "press_release", "regulator", "government"):
            with self.subTest(origin=origin):
                cluster = transaction("공식", "foreign", publishers=1)
                cluster.items[0].item.origin = origin
                self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
                cluster.items[0].item.title = "공식홀딩스, 공식소재 500억원에 인수 계약 체결"
                self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_report_quoting_official_announcement_is_still_one_media_report(self):
        cluster = transaction("회사", "foreign", publishers=1)
        cluster.items[0].item.origin = "naver_news"
        cluster.items[0].item.raw_snippet = "회사 공식 발표와 보도자료에 따르면 2조원 인수 계약을 체결했다."
        cluster.items[0].item.metadata["official_source"] = True
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_portal_mirrors_do_not_satisfy_foreign_coverage(self):
        cluster = transaction("매체", "foreign", publishers=1)
        for host in ("n.news.naver.com", "v.daum.net"):
            mirror = copy.deepcopy(cluster.representative)
            mirror.item.url = f"https://{host}/a"
            cluster.items.append(mirror)
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_korean_news_publisher_does_not_make_foreign_parties_korean(self):
        cluster = transaction("외국", "foreign")
        for index, item in enumerate(cluster.items):
            item.item.url = f"https://korean-media{index}.co.kr/a"
            item.item.source = "한국 경제 뉴스"
            item.item.metadata.update(buyer_country="US", target_country="US")
        self.assertEqual(public_cluster_section(cluster), "해외 주요 M&A")

    def test_foreign_minority_official_release_does_not_bypass_exclusion(self):
        cluster = transaction("지분", "foreign", publishers=1)
        cluster.representative.item.origin = "company_release"
        cluster.representative.event_type = "minority_equity"
        cluster.representative.control_effect = "non_control"
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_foreign_self_tender_does_not_bypass_gate_as_governance(self):
        item = classify_item(NewsItem(
            "미국 스카이AI, 자기주식 10억달러 공개매수 추진",
            "https://company.example/self-tender", "company.example", NOW,
            "자사주 취득이며 다른 회사의 지분을 인수하는 거래가 아니다.",
            origin="company_release", metadata={"buyer_country": "US", "target_country": "US"},
        ), load_queries())
        item.geography = "foreign"
        cluster = IssueCluster("self-tender", item, [item])
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [])

    def test_named_owners_current_tender_remains_public_governance(self):
        item = classify_item(NewsItem(
            "김동선 한화M&S 사장, 개인 자금 1,285억원 투입해 지분 19% 공개매수",
            "https://www.webeconomy.co.kr/news/articleView.html?idxno=2331775", "웹이코노미", NOW,
        ), load_queries())
        cluster = IssueCluster("owner-tender", item, [item])
        self.assertEqual(public_cluster_section(cluster), "지배구조·상속·승계")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])

    def test_official_sources_share_three_foreign_slots_but_korea_linked_do_not(self):
        clusters = [transaction(f"공식{i}", "foreign", publishers=1) for i in range(5)]
        for cluster in clusters:
            cluster.representative.item.origin = "company_release"
        clusters += [transaction(f"한국{i}", "outbound", amount="10억원", publishers=1) for i in range(5)]
        diagnostics = {}
        self.assertEqual(len(select_telegram_delivery_event_ids(clusters, selection_diagnostics=diagnostics)), 8)
        self.assertEqual(diagnostics["selected_by_section"], {"한국 연계 M&A": 5, "해외 주요 M&A": 3})
        self.assertEqual(diagnostics["exclusion_reason_counts"], {"overseas_cap": 2})

    def test_known_brand_suffix_is_removed_without_removing_substantive_subtitle(self):
        for brand in ("투어코리아", "데일리환경", "ㅍㅍㅅㅅ PPSS"):
            self.assertEqual(_telegram_display_title(f"완미족발, 경영권 양수도 계약 체결 - {brand}"), "완미족발, 경영권 양수도 계약 체결")
        title = "완미족발, 경영권 양수도 계약 체결 - 이상화 대표 체제 전환"
        self.assertEqual(_telegram_display_title(title), title)

    def test_only_known_clipped_trailer_is_removed_and_ellipsis_is_preserved(self):
        complete = '"카카오엔터, 레이블과 갈등 수면 위…비상장 지분이 족쇄로"'
        self.assertEqual(_telegram_display_title(complete + ' [TD취재기...'), complete)
        for title in ('기사 본문이 여기서 잘...', '인수 계약 [조건 확인...', '매각 진행…후속 협상 주목'):
            self.assertEqual(_telegram_display_title(title), title)
        self.assertEqual(_telegram_display_title('기술 탈취 의혹…...'), '기술 탈취 의혹…')


if __name__ == "__main__":
    unittest.main()
