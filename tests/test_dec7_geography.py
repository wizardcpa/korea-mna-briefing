from datetime import datetime, timedelta
from unittest import TestCase

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import _cluster_transaction_parties, _telegram_cluster_lines, filter_telegram_delivery_clusters, public_cluster_section
from newsclipper.reported_milestones import bind_prior_public_completions, past_milestone_review, supporting_acquisition_filing
from newsclipper.target_market import prepare_target_markets, recheck_publication_target_markets
from newsclipper.tender_terms import reviewed_offer_parties


CUTOFF = datetime.fromisoformat("2026-12-07T08:12:00+09:00")
WINDOW = datetime.fromisoformat("2026-12-04T08:00:00+09:00")


def article(title, snippet=""):
    return NewsItem(title, "https://news.example.org/item/654", "test", CUTOFF,
                    raw_snippet=snippet, origin="naver_news")


def market(item):
    classified = classify_item(item, load_queries())
    cluster = IssueCluster("test", classified, [classified])
    prepare_target_markets([cluster], CUTOFF.date())
    recheck_publication_target_markets([cluster], [classified], as_of=CUTOFF)
    return public_cluster_section(cluster), item.metadata["_publication_target_market"]


class December7MarketsTest(TestCase):
    def test_foreign_target_and_currency_without_country(self):
        section, review = market(article("허쉬, 빌트 브랜즈 3.7조원에 인수"))
        self.assertEqual((section, review["country"], review["foreign_only"]), ("해외 주요 M&A", "US", True))
        self.assertTrue(any(r["target"] == "Built Brands, LLC" for r in review["evidence"]))
        section, review = market(article("앨파테크, 베타솔루션 3.7조원에 인수",
            "양측 이사회가 3.7조원 인수 계약에 동의했다고 발표했다. 구체적인 거래 일정과 조건은 향후 별도 공개할 계획이다."))
        self.assertEqual((section, review["country"]), ("M&A · 지역 확인 중", ""))

    def test_reviewed_sec_agreement_is_a_linked_transaction_source_for_selection(self):
        def selected(item):
            row = classify_item(item, load_queries())
            clusters = run_daily_preflight([row]).clusters
            prepare_target_markets(clusters, CUTOFF.date())
            recheck_publication_target_markets(clusters, [row], as_of=CUTOFF)
            eligible = filter_telegram_delivery_clusters(clusters)
            public = run_pre_send_quality_gate(
                eligible, selected_event_ids=[history_event_id(group) for group in eligible],
                as_of=CUTOFF, window_start=WINDOW,
            ).public_event_ids
            return [group for group in eligible if history_event_id(group) in public]

        item = article("허쉬, 빌트 브랜즈 3.7조원에 인수")
        item.url = "https://zdnet.co.kr/view/?no=20261204091122"
        item.published_at = datetime.fromisoformat("2026-12-04T09:47:00+09:00")
        group, = selected(item)
        self.assertEqual(public_cluster_section(group), "해외 주요 M&A")
        lines = "\n".join(_telegram_cluster_lines(group, 1, False))
        self.assertIn("www.sec.gov/Archives/edgar/data/47111/", lines)
        self.assertIn("SEC 인수계약 공시", lines)
        # Exact verification cannot certify an unrelated extra party in metadata.
        group.representative.item.metadata["transaction_parties"].append("해외 자회사")
        gate = run_pre_send_quality_gate(
            [group], selected_event_ids=[history_event_id(group)], as_of=CUTOFF, window_start=WINDOW,
        )
        rejected = [name for review in gate.field_reviews if review["field"] == "transaction_parties"
                    for name in review["evidence"]["rejected_values"]]
        self.assertIn("해외 자회사", rejected)
        self.assertNotIn("빌트 브랜즈", rejected)
        other = article("허쉬, 美 빌트 브랜즈 3.7조원에 인수 계약 체결")
        other.url = "https://another.example.org/merger-agreement"
        second, = selected(other)
        self.assertEqual(supporting_acquisition_filing(second)["accession"], "0001628280-26-076897")
        for headline in ("허쉬, 빌트 브랜즈 인수 완료", "허쉬, 빌트 브랜즈 공장 인수",
                         "허쉬, 빌트 브랜즈 인수 추진", "다른회사, 빌트 브랜즈 인수",
                         "허쉬, 빌트 브랜즈 인수…회사 측 부인"):
            other.title = headline
            row = classify_item(other, load_queries())
            self.assertIsNone(supporting_acquisition_filing(IssueCluster("other", row, [row])))
        other.title = "허쉬, 빌트 브랜즈 인수"
        other.published_at += timedelta(days=60)
        row = classify_item(other, load_queries())
        self.assertIsNone(supporting_acquisition_filing(IssueCluster("other", row, [row])))
        item.title = item.title.replace("인수", "인수 철회")
        self.assertFalse(selected(item))
        item.title = "허쉬, 빌트 브랜즈 3.7조원에 인수"
        item.published_at -= timedelta(days=2)
        self.assertFalse(selected(item))

    def test_confirmed_multiword_target_is_stable_on_a_new_closing_report(self):
        expected = "event:deal:빌트브랜즈|허쉬|acquisition"
        for title in ("허쉬, 빌트 브랜즈 3.7조원에 인수", "허쉬, 빌트 브랜즈 인수 완료…생산 확대"):
            item = article(title)
            cluster, = run_daily_preflight([classify_item(item, load_queries())]).clusters
            self.assertEqual(history_event_id(cluster), expected)
            self.assertEqual(_cluster_transaction_parties(cluster), ["허쉬", "빌트 브랜즈"])
            self.assertNotIn("브랜즈", cluster.representative.item.metadata["companies"])
        for title in ("허쉬, 다른 브랜즈 인수 완료", "허쉬, 빌트 브랜즈 공장 인수", "제삼자, 빌트 브랜즈 인수 완료"):
            item = article(title)
            cluster, = run_daily_preflight([classify_item(item, load_queries())]).clusters
            self.assertNotEqual(history_event_id(cluster), expected)

    def test_award_for_a_supplier_does_not_locate_the_deal(self):
        snippet = ("양측은 3.7조원에 인수하는 계약에 동의했다. "
                   "부품 공급사인 유정시스템은 산업통상자원부의 소재·부품·장비 으뜸기업에 선정됐다.")
        section, review = market(article("앨파테크, 베타솔루션 3.7조원에 인수", snippet))
        self.assertEqual((section, review["country"]), ("M&A · 지역 확인 중", ""))

    def test_country_qualifies_the_object_in_its_trade_clause(self):
        for title, code in (("SK온, 中 창저우 합작법인 지분 매각…옌청에 생산 집중", "CN"),
                            ("삼성전자, 美 데이터센터 냉각업체 모덱서스와 인수 협상", "US")):
            with self.subTest(title=title):
                section, review = market(article(title))
                self.assertEqual((section, review["country"]), ("한국 연계 M&A", code))
        _, review = market(article("매수사, 공급사 지분 매입…중국 창저우 법인과 경쟁"))
        self.assertEqual(review["country"], "")

    def test_tender_respondent_must_be_the_filed_target(self):
        item = article('메타바이오메드, 지투지바이오 공개매수 "단호히 반대"…주주서한 배포')
        self.assertEqual(reviewed_offer_parties(item), ("지투지바이오", "메타바이오메드"))
        self.assertEqual(market(item)[0], "국내 M&A")
        item.published_at -= timedelta(days=10)
        self.assertIsNone(reviewed_offer_parties(item))
        self.assertIsNone(reviewed_offer_parties(article("제삼주주, 지투지바이오 공개매수 반대")))

    def test_public_asset_completion_requires_location_and_same_party_across_outlets(self):
        lead = "디허스코리아는 충남 홍성군에 위치한 인공수정센터의 인수를 완료했다고 밝혔다."
        item = article("디허스코리아, 인공수정센터 인수…사업 경쟁력 강화", lead)
        self.assertEqual(past_milestone_review(item, WINDOW)["target"], "충남 홍성군 인공수정센터")
        item.url = "https://another.example.org/story"
        item.published_at += timedelta(days=2)
        self.assertEqual(market(item)[0], "국내 M&A")
        self.assertIsNone(past_milestone_review(item, WINDOW - timedelta(days=45)))
        for title, snippet in (
            (item.title, lead.replace("홍성군", "보령시")),
            (item.title, lead.replace("디허스코리아", "다른회사")),
            (item.title, lead.replace("디허스코리아", "디허스코리아개발")),
            (item.title.replace("인공수정센터", "청주 인공수정센터"), lead),
            (item.title, lead.replace("충남", "12월 5일 충남")),
            (item.title, lead + " 오늘 추가 지분을 인수하기로 했다."),
            (item.title.replace("인공수정센터", "제2 인공수정센터"), lead),
            (item.title.replace("디허스코리아", "다른매수인"), lead),
        ):
            self.assertIsNone(past_milestone_review(article(title, snippet), WINDOW))

    def test_previously_closed_stake_needs_buyer_named_target_and_same_percentage(self):
        head = "KB뱅크, 인니 여전사 지분 85% 매각 완료…피치 신용등급 하향"
        snippet = ("KB뱅크는 현지 KB부코핀파이낸스 지분을 처분했다. | "
                   "JB우리캐피탈은 지분과 함께 경영권을 가져갔다.")
        row = article(head, snippet)
        self.assertEqual(past_milestone_review(row, WINDOW)["previously_public_on"], "2026-11-06")
        self.assertEqual(market(row)[0], "한국 연계 M&A")
        for title, lead in ((head.replace("85%", "14.24%"), snippet),
                            (head.replace("인니", "베트남"), snippet),
                            (head.replace("피치 신용등급 하향", "당국이 합병 승인"), snippet),
                            (head, snippet + " 회사는 이날 후속 합병을 승인했다."),
                            (head.replace("인니 여전사", "별개법인"), snippet),
                            (head, snippet.replace("JB우리캐피탈", "제삼자")),
                            (head, snippet.replace("KB뱅크는", "별개 매도자가")),
                            (head, snippet + " KB부코핀파이낸스 지분 매각이 12월 6일 종결됐다."),
                            (head, snippet.replace("KB부코핀파이낸스", "다른회사")),
                            (head, snippet + " 오늘 잔여 지분 매각을 확정했다.")):
            self.assertIsNone(past_milestone_review(article(title, lead), WINDOW))

    def test_old_public_completion_vs_new_disclosure_or_different_sale(self):
        old = "11월 4일자 공시에서 가온은 미래소재 지분 85% 인수를 완료했다고 밝혔다."
        headline = "가온, 미래소재 지분 85% 인수 완료…통합 성과"
        item = article(headline, old)
        bind_prior_public_completions([item], WINDOW)
        row = classify_item(item, load_queries())
        reasons = {}
        self.assertFalse(is_relevant(item, row, exclusion_reasons=reasons))
        self.assertEqual(reasons[id(row)], "previously_reported_milestone")
        self.assertEqual(item.metadata["_prior_public_completion"]["previously_public_on"], "2026-11-04")
        for title, text in ((headline, old.replace("미래소재", "다른회사")),
                            (headline, old.replace("11월 4일자 공시에서 ", "오늘 처음 밝혔다. 지난 11월 4일 ")),
                            (headline, old.replace("11월 4일자", "12월 5일자")),
                            (headline, old.replace("가온은", "다른업체가")),
                            (headline, old.replace("인수를", "매각을")),
                            (headline, old + " 가온은 오늘 잔여 지분을 추가 인수하기로 했다."),
                            (headline.replace("통합 성과", "잔여 지분 매각 결정"), old)):
            with self.subTest(title=title, text=text):
                candidate = article(title, text)
                bind_prior_public_completions([candidate], WINDOW)
                self.assertNotIn("_prior_public_completion", candidate.metadata)
