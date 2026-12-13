from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets


CUTOFF = datetime(2026, 11, 24, 8, 12, tzinfo=timezone(timedelta(hours=9)))


def article(title, snippet="", url="https://reader.example/deal/1", origin="news_search", **meta):
    item = NewsItem(title, url, "fixture", published_at=CUTOFF-timedelta(hours=1), raw_snippet=snippet,
                    origin=origin, metadata=meta)
    return ClassifiedItem(item, "진행 중", "기타", "medium", 60, "", event_type="mna", story_role="transaction")


def review(main, *sources, **kwargs):
    cluster = IssueCluster("unchanged-id", main, [main])
    prepare_target_markets([cluster], CUTOFF.date())
    stats = recheck_publication_target_markets([cluster], [main, *sources], as_of=CUTOFF, **kwargs)
    return main.item.metadata["_publication_target_market"], stats


class PublicationCountryReviewTest(unittest.TestCase):
    def test_same_parties_action_and_source_cutoff_are_required(self):
        title = "가온펀드, 누리소재 인수"
        main = article(title)
        other = article(title+" 추진", "누리소재는 일본 기업이다.", url="https://other.example/deal")
        record, _ = review(main, other)
        self.assertEqual((record["country"], record["evidence"][0]["source_url"]), ("JP", other.item.url))
        for bad_title in ("다른펀드, 누리소재 인수", "누리소재, 가온펀드 인수", "가온펀드, 누리소재 지분 매각",
                          "가온펀드, 누리소재 미국 자회사 인수", "가온펀드, 누리소재 인수 당시 회고"):
            with self.subTest(bad_title=bad_title):
                bad = deepcopy(other)
                bad.item.title = bad_title
                self.assertEqual(review(main, bad)[0]["market"], "unknown")
        other.item.published_at = CUTOFF + timedelta(seconds=1)
        self.assertEqual(review(main, other)[0]["market"], "unknown")

    def test_conflicting_target_or_buyer_only_evidence_does_not_place_deal(self):
        main = article("가온펀드, 누리소재 인수", buyer_country="KR")
        first = article(main.item.title, "가온펀드는 한국 기업이다.", "https://another.example/1")
        self.assertEqual(review(main, first)[0]["market"], "unknown")
        first.item.raw_snippet = "누리소재는 한국 기업이다."
        second = article(main.item.title, "누리소재는 일본 기업이다.", "https://another.example/2")
        self.assertEqual(review(main, first, second)[0]["reason"], "conflicting_target_countries")

    def test_disclosed_target_nationality_from_same_filing_row_only(self):
        source = "<table><tr><td>1. 발행회사</td><td>회사명</td><td>누리소재</td><td>국적</td><td>일본</td></tr></table>"
        meta = extract_dart_transaction_detail(source, corp_name="가온펀드", report_name="타법인주식및출자증권취득결정")
        self.assertEqual(meta["dart_target_nationality"], {"target": "누리소재", "country": "JP"})
        dart = article("가온펀드 - 타법인주식및출자증권취득결정", url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261123000001",
                       origin="dart", dart_detail_status="ok", **meta)
        main = article("가온펀드, 누리소재 인수")
        record, _ = review(main, dart)
        self.assertEqual((record["country"], record["evidence"][0]["basis"]), ("JP", "filing_target_nationality"))
        for malformed in (source.replace("1. 발행회사", "매도인"), source.replace("<td>국적", "</tr><tr><td>국적")):
            self.assertNotIn("dart_target_nationality", extract_dart_transaction_detail(
                malformed, corp_name="가온펀드", report_name="타법인주식및출자증권취득결정"))
        dart.item.title = "다른펀드 - 타법인주식및출자증권취득결정"
        self.assertEqual(review(main, dart)[0]["market"], "unknown")

    def test_target_role_rowspan_links_kind_nationality_to_its_named_company(self):
        # The relevant KIND rows for the 12/07 배럴 decision, 20261207000409.
        source = """<TABLE><TBODY>
          <TR><TD colspan='2' rowspan='4'>1. 발행회사</TD>
              <TD>회사명</TD><TD colspan='3'>주식회사 컴포트랩</TD></TR>
          <TR><TD>국적</TD><TD>대한민국</TD><TD>대표자</TD><TD>최선미</TD></TR>
          <TR><TD>자본금(원)</TD><TD>100,000,000</TD></TR>
          <TR><TD>발행주식총수(주)</TD><TD>20,000</TD></TR>
        </TBODY></TABLE>"""
        report = "주요사항보고서(타법인주식및출자증권양수결정)"
        meta = extract_dart_transaction_detail(source, corp_name="배럴", report_name=report)
        self.assertEqual(meta["dart_target_nationality"], {"target": "컴포트랩", "country": "KR"})
        abroad = source.replace("대한민국", "일본").replace("컴포트랩", "누리소재")
        meta = extract_dart_transaction_detail(abroad, corp_name="가온펀드", report_name=report)
        dart = article("가온펀드 - " + report, url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261123000001",
                       origin="dart", dart_detail_status="ok", **meta)
        record, _ = review(article("가온펀드, 누리소재 인수"), dart)
        self.assertEqual((record["country"], record["evidence"][0]["basis"]), ("JP", "filing_target_nationality"))

    def test_counterparty_or_ambiguous_country_does_not_supply_target_nationality(self):
        # KIND 20261207900675 has no country in the name field. Nationality
        # elsewhere in the document belongs to a separate shareholder table.
        source = """<table><tr><td rowspan="3">1. 발행회사</td>
            <td>회사명(국적)</td><td>(주)흥성엔지니어링</td><td>대표이사</td><td>최화순</td></tr>
            <tr><td>자본금(원)</td><td>300,000,000</td></tr>
            <tr><td>발행주식총수(주)</td><td>42,000</td></tr></table>
            <table><tr><td>성명(명칭)</td><td>국적</td><td>주소</td></tr>
            <tr><td>매도인</td><td>대한민국</td><td>서울</td></tr></table>"""
        header = '<tr><td rowspan="3">1. 발행회사</td><td>회사명</td><td>누리소재</td></tr>'
        country = "<tr><td>국적</td><td>대한민국</td></tr>"
        for document in (
            source, header + "</table><table>" + country, header + "</tbody><tbody>" + country,
            header + '<tr><td>거래상대방</td><td>가온</td></tr>' + country,
            header + '<tr><td>대표자</td><td>김하늘</td></tr>' + country,
            header.replace('rowspan="3"', 'data-rowspan="3"') + country,
            header.replace('rowspan="3"', 'rowspan="1"') + country,
            header.replace('rowspan="3"', 'rowspan="2"') + '<tr><td>자본금</td><td>10</td></tr>' + country,
            header + country.replace("대한민국", "미상"), header + country + country.replace("대한민국", "JP"),
            header + country + header.replace("누리소재", "다른소재") + country,
        ):
            with self.subTest(document=document):
                meta = extract_dart_transaction_detail(
                    document, corp_name="가온펀드", report_name="타법인주식및출자증권취득결정",
                )
                self.assertNotIn("dart_target_nationality", meta)

    def test_publisher_quote_replay_requires_same_url_title_date_and_roles(self):
        main = article("가온펀드, 누리소재 인수")
        with (patch("newsclipper.target_market.OfficialCountryLookup") as resolver,
              patch("newsclipper.target_market._fetch_article", return_value=("<article>누리소재는 일본 기업이다.</article>", main.item.url))):
            resolver.return_value.live = True
            resolver.return_value.resolve.return_value = None
            live, stats = review(main, allow_network=True)
        self.assertEqual(live["country"], "JP")
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected live request")):
            stored = stats["retrieved_evidence"]
            self.assertEqual(review(main, archived_evidence=stored)[0], live)
            for field, changed in (("article_url", "https://other.example/unrelated"), ("trade", ["buyer", "X", "Y"]),
                                   ("published_at", CUTOFF.isoformat()), ("source_title", "같은 URL의 옛 제목"),
                                   ("body_quote", "누리소재는 일본 시장에 진출했다.")):
                with self.subTest(field=field):
                    self.assertEqual(review(main, archived_evidence=[{**stored[0],field: changed}])[0]["market"], "unknown")

    def test_actual_targets_and_separate_direct_participant_country(self):
        for title, code in [("EY한영, 투이컨설팅 인수", "KR"), ("바로팜, 100억원에 정우신약 인수 추진", "KR"),
                            ("럭스코, IBKS제24호스팩과 합병 승인", "KR"),
                            ("현대엘리베이터, 현대무벡스 지분 1026억원에 매각 계약", "KR"),
                            ("아트라스콥코, 부산 노바센 인수 합의", "KR")]:
            with self.subTest(title=title):
                self.assertEqual(review(article(title))[0]["country"], code)
        canopius, _ = review(article("삼성화재, 캐노피우스 인수에 내부서 2.3조 조달할듯"))
        self.assertEqual((canopius["country"], canopius["korea_link"], canopius["foreign_only"]), ("JE", True, False))
        foreign, _ = review(article("매수법인, 캐노피우스 인수", buyer_country="US"))
        self.assertTrue(foreign["foreign_only"])
        for covered in ({}, {"transaction_party_roles":{"buyer":["매수법인","파트너"]}, "buyer_country":"US"}):
            candidate = article("매수법인, 캐노피우스 인수", "파트너도 인수전에 참여했다.", **covered)
            self.assertFalse(review(candidate)[0]["foreign_only"])
