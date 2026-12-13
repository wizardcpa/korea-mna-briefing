"""Only a confirmed company's own headquarters establish its sale location."""
from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import public_cluster_section, render_telegram
from newsclipper.target_market import (
    _article_trade, _target_locations, prepare_target_markets, recheck_publication_target_markets,
)


# The two adjacent sentences in the Dec 9 direct collection, unchanged.
TITLE = "'반도체 소재·부품사' 티에스시, 경영권 매각 추진"
LEAD = "반도체·디스플레이 소재·부품 제조업체 티에스시가 경영권 매각을 추진한다."
LOCATION = "경기도 화성 동탄산업단지에 본사와 공장을 둔 연매출 200억원 안팎의 중소형 제조업체다."
TEXT = f"{LEAD} {LOCATION} 지난해 외형과 수익성이 동반 개선된..."
CUTOFF = datetime.fromisoformat("2026-12-09T08:12:00+09:00")


def article(title=TITLE, text=TEXT):
    return NewsItem(title, "https://www.thebell.co.kr/front/newsview.asp?code=0103&key=202612081021139360108962",
                    "thebell.co.kr", datetime.fromisoformat("2026-12-08T15:00:16+09:00"),
                    raw_snippet=text, origin="direct_source")


def assess(item):
    row = classify_item(item, load_queries())
    cluster = IssueCluster("test", row, [row])
    prepare_target_markets([cluster], CUTOFF.date())
    recheck_publication_target_markets([cluster], [row], as_of=CUTOFF, allow_network=False)
    return cluster, item.metadata["_publication_target_market"]


class SaleHeadquartersTest(TestCase):
    def test_industry_caption_and_adjacent_headquarters_in_the_delivered_section(self):
        item = article()
        self.assertEqual(_article_trade(item), ("open_sale", "", "티에스시"))
        cluster, record = assess(item)
        self.assertEqual(record["country"], "KR")
        self.assertEqual(record["evidence"], [dict(
            country="KR", target="티에스시", source_url=item.url, basis="same_deal_report",
            evidence_text=f"{LEAD} {LOCATION}",
        )])
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")
        message = render_telegram(Briefing(CUTOFF, cluster.items, [], delivery_clusters=[cluster]))
        self.assertIn("<b>[국내 M&amp;A]</b>", message)
        self.assertIn("티에스시", message)

    def test_subject_is_not_inferred_from_a_different_clause_or_story(self):
        for title, text in (
            (TITLE.replace("추진", "추진설"), TEXT),
            (TITLE.replace("반도체", "태국"), TEXT),
            (TITLE, TEXT.replace("티에스시", "가람전자")),
            (TITLE, TEXT.replace("티에스시가", "티에스시의 자회사가")),
            (TITLE, TEXT.replace("추진한다", "추진할 것으로 추정된다")),
            (TITLE, f"{LEAD} | {LOCATION}"),
            (TITLE, f"{LEAD}\n{LOCATION}"),
            (TITLE, f"{LEAD} 거래 주관사는 다온이다. {LOCATION}"),
            (TITLE, f"{LEAD} 인수 후보 가람전자는 {LOCATION}"),
            (TITLE, f"{LEAD} 해외 자회사는 {LOCATION}"),
            (TITLE, TEXT.replace("경기도 화성", "베트남")),
            (TITLE, TEXT.replace("본사와 ", "")),
            (TITLE, TEXT.replace("둔", "이전할 예정인")),
            (TITLE, f"{LEAD} 서울에 본사를 둔 별빛그룹과 협상한다."),
        ):
            with self.subTest(title=title, text=text):
                _, record = assess(article(title, text))
                self.assertFalse(record["country"])

    def test_explicit_headquarters_describes_the_subject_and_not_its_counterparty(self):
        for text in (
            "1999년 설립된 디앤티는 대전에 본사를 둔 의료용 디스플레이 전문업체다.",
            "디앤티는 대전에 본사를 둔 수술·진단·초음파용 의료 디스플레이 전문업체로, 올해 매각됐다.",
        ):
            self.assertEqual(list(_target_locations(text, "디앤티")), [("KR", text)])
        for text in (
            "디앤티는 대전에 본사를 둔 의료용 디스플레이 전문업체를 인수했다.",
            "디앤티는 대전에 본사를 둔 의료용 디스플레이 전문업체 가람의 주주다.",
            "디앤티는 대전에 본사를 둔 것으로 알려진 제조업체다.",
            "디앤티는 대전에 본사를 둔 다른회사의 납품 업체다.",
            "디앤티의 자회사는 대전에 본사를 둔 의료용 디스플레이 전문업체다.",
        ):
            self.assertEqual(list(_target_locations(text, "디앤티")), [], text)
