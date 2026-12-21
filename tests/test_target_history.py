import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets


NOW = datetime.fromisoformat("2026-12-09T08:12:00+09:00")
PAST = NOW - timedelta(days=31)


def report(title, snippet="", url="https://daily.example/today", when=NOW, origin="news_search", **meta):
    item = NewsItem(title, url, "fixture", when - timedelta(minutes=30), snippet, origin, meta)
    return ClassifiedItem(item, "진행 중", "기타", "medium", 60, "", event_type="mna", story_role="transaction")


def hq(host, place="대전"):
    return report("의료용 디스플레이 전문업체 새빛메디 인수",
                  f"1999년 설립된 새빛메디는 {place}에 본사를 둔 의료용 디스플레이 전문업체다.",
                  f"https://{host}/report", PAST)


def filing():
    source = ("<table><tr><td rowspan='2'>1. 발행회사</td><td>회사명</td><td>한빛패션</td></tr>"
              "<tr><td>국적</td><td>대한민국</td><td>대표자</td><td>김대표</td></tr></table>")
    kind = "타법인주식및출자증권취득결정"
    detail = extract_dart_transaction_detail(source, corp_name="가온펀드", report_name=kind)
    detail.update(transaction_value="59,200,000,000", dart_detail_status="ok")
    return report("가온펀드 - " + kind, url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261108000001",
                  when=PAST, origin="dart", **detail)


def run_review(rows, when=NOW, **kwargs):
    clusters = [IssueCluster(f"item-{i}", row, [row]) for i, row in enumerate(rows)]
    prepare_target_markets(clusters, when.date())
    stats = recheck_publication_target_markets(clusters, rows, as_of=when, **kwargs)
    return [r.item.metadata["_publication_target_market"] for r in rows], stats


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "geography-v1.json"

    def learn(self, *rows):
        # Prior evidence need not have been among yesterday's final cards.
        return recheck_publication_target_markets([], rows, as_of=PAST, cache_path=self.path)

    def check(self, title, snippet=""):
        return run_review([report(title, snippet)], cache_path=self.path)[0][0]

    def test_news_requires_two_publishers_and_matching_industry(self):
        title = "가온펀드, 의료용 디스플레이 제조사 새빛메디 인수"
        self.learn(hq("news.one.co.kr"), hq("m.one.co.kr"), hq("n.news.naver.com"))
        self.assertEqual(self.check(title)["unresolved_reason"], "ambiguous_identity")
        self.learn(hq("two.example"))
        record = self.check(title)
        self.assertEqual(record["country"], "KR")
        self.assertEqual({r["basis"] for r in record["evidence"]}, {"prior_headquarters"})
        self.assertEqual(self.check("가온펀드, 새빛메디 인수",
                                    "의료용 디스플레이 제조사 새빛메디가 아닌 다른 새빛메디다.")["country"], "")
        for changed in ("가온펀드, 새빛메디 인수", "가온펀드, 전기차 배터리 제조사 새빛메디 인수",
                        "가온펀드, 의료용 디스플레이 제조사 새빛메디홀딩스 인수"):
            with self.subTest(changed=changed):
                self.assertNotEqual(self.check(changed)["country"], "KR")

    def test_history_never_overrides_country_conflict(self):
        self.learn(hq("one.example"), hq("two.example", "일본"))
        r = self.check("가온펀드, 의료용 디스플레이 제조사 새빛메디 인수")
        self.assertEqual((r["country"], r["unresolved_reason"]), ("", "conflicting_evidence"))

    def test_filing_matches_actor_target_role_and_amount_and_replays_without_cache(self):
        self.assertEqual(self.learn(filing())["history_records"], 1)
        title = "가온펀드, 한빛패션 592억원에 인수"
        record, stats = run_review([report(title)], cache_path=self.path)
        self.assertEqual((record[0]["country"], stats["history_hits"]), ("KR", 1))
        proof = stats["retrieved_evidence"]
        self.assertEqual(run_review([report(title)], archived_evidence=proof)[0], record)
        proof[0]["source_title"] = "다른 기사"
        self.assertEqual(run_review([report(title)], archived_evidence=proof)[0][0]["country"], "")
        for other in ("다른펀드, 한빛패션 592억원에 인수", "가온펀드, 한빛패션 592억원에 매각",
                      "가온펀드, 한빛패션 59억원에 인수", "가온펀드, 한빛패션 자회사 인수",
                      "가온펀드, 한빛패션 인수…매출 592억원 돌파", "가온펀드, 한빛패션 인수…기업가치 592억원",
                      "가온펀드, 한빛패션 인수…다른 기업에 592억원 투자"):
            with self.subTest(other=other):
                self.assertNotEqual(self.check(other)["country"], "KR")

    def test_future_expired_malformed_and_withdrawn_are_never_accepted(self):
        source = filing()
        source.item.metadata["dart_is_correction"] = True
        self.assertEqual(self.learn(source)["history_records"], 0)
        source.item.metadata.update(dart_is_correction=False, transaction_value="²")
        self.assertEqual(self.learn(source)["history_records"], 0)
        self.learn(filing())
        cache = json.loads(self.path.read_text())
        title = "가온펀드, 한빛패션 592억원에 인수"
        for when in (NOW - timedelta(days=50), NOW + timedelta(days=61)):
            self.path.write_text(json.dumps(cache))
            self.assertEqual(run_review([report(title, when=when)], when, cache_path=self.path)[0][0]["country"], "")
        cache["publication"]["history"] = [None, {"kind": "filing"}, {"target": []}]
        self.path.write_text(json.dumps(cache))
        self.assertEqual(self.check(title)["country"], "")

    @patch("newsclipper.target_market.PUBLISHER_PAGE_LIMIT", 3)
    def test_a_skipped_publisher_is_first_next_time_without_changing_card_order(self):
        names = ["푸른정밀", "새빛화학", "다울산업", "가람부품"]
        def articles():
            return [report(f"가온펀드, {n} 인수", url=f"https://daily.example/{i}") for i, n in enumerate(names)]
        def fetch(url, **kwargs):
            return "<article>인수 논의 중</article>", url
        with (patch("newsclipper.official_geography.datetime") as clock,
              patch.dict("os.environ", {"DART_API_KEY": ""}),
              patch("newsclipper.target_market._fetch_article", side_effect=fetch) as pages):
            clock.now.return_value = NOW
            first, _ = run_review(articles(), allow_network=True, cache_path=self.path)
            self.assertEqual(first[3]["unresolved_reason"], "publisher_limit")
            self.assertEqual(first[3]["review_targets"], [names[-1]])
            pages.reset_mock()
            clock.now.return_value = NOW + timedelta(days=1)
            second, stats = run_review(articles(), NOW + timedelta(days=1), allow_network=True, cache_path=self.path)
            self.assertEqual(stats["priority_rechecks"], 1)
            self.assertEqual(pages.call_args_list[0].args[0], "https://daily.example/3")
            self.assertEqual([r["review_targets"][0] for r in second], names)

    def test_syndicated_deal_does_not_starve_later_targets(self):
        rows = [report("가온펀드, 푸른정밀 인수", url=f"https://daily.example/{i}") for i in range(7)]
        rows.extend(report(f"가온펀드, {name} 인수", url=f"https://other.example/{i}")
                    for i, name in enumerate(("새빛화학", "다울산업", "가람부품")))
        with (patch("newsclipper.official_geography.datetime") as clock,
              patch.dict("os.environ", {"DART_API_KEY": ""}),
              patch("newsclipper.target_market._fetch_article", side_effect=TimeoutError) as pages):
            clock.now.return_value = NOW
            _, stats = run_review(rows, allow_network=True, cache_path=self.path)
        self.assertEqual(stats["page_requests"], 6)
        self.assertEqual(stats["page_errors"], 6)
        self.assertEqual(pages.call_args_list[-1].args[0], "https://other.example/2")

    def test_brand_prefix_is_not_a_second_company_when_the_lead_confirms_the_issuer(self):
        from newsclipper.target_market import _article_trade
        title = "가온펀드, 언더웨어 브랜드한빛패션 592억에 인수…합산 매출 1000억 목표"
        text = "가온펀드는 한빛패션 지분 100%를 인수하는 주식매매계약(SPA)을 체결했다."
        self.learn(filing())
        rows = [report(title, text), report("가온펀드, 한빛패션 592억원에 인수", url="https://media.example/2")]
        cluster = IssueCluster("same-transaction", rows[0], rows)
        prepare_target_markets([cluster], NOW.date())
        stats = recheck_publication_target_markets([cluster], rows, as_of=NOW, cache_path=self.path)
        self.assertEqual(stats["history_hits"], 1)
        self.assertEqual(rows[0].item.metadata["_publication_target_market"]["country"], "KR")
        for wrong in ("", text.replace("가온펀드", "다른펀드"), text.replace("100%", "10%"),
                      text.replace("한빛패션", "한빛패션홀딩스")):
            self.assertEqual(_article_trade(report(title, wrong).item)[2], "브랜드한빛패션")

    def test_renewed_site_is_bound_to_its_registered_page_and_replay_clock(self):
        future = NOW + timedelta(days=110)
        title = "이음펀드, 의료용 디스플레이 업체 디앤티 인수"
        with (patch("newsclipper.official_geography.datetime") as clock,
              patch.dict("os.environ", {"DART_API_KEY": ""}),
              patch("newsclipper.official_sites.reverify_site", return_value=True) as verify,
              patch("newsclipper.target_market._fetch_article", side_effect=AssertionError)):
            clock.now.return_value = future
            result, stats = run_review([report(title, when=future)], future, allow_network=True, cache_path=self.path)
            self.assertEqual(result[0]["country"], "KR")
            self.assertEqual(result[0]["evidence"][0]["checked_on"], future.date().isoformat())
            verify.assert_called_once_with("디앤티", allow_network=True, timeout=3)
            for args in ({"cache_path": self.path}, {"archived_evidence": stats["retrieved_evidence"]}):
                self.assertEqual(run_review([report(title, when=future)], future, **args)[0], result)
            self.assertEqual(run_review([report(title, when=future)], future)[0][0]["country"], "")
            self.assertEqual(verify.call_count, 1)
