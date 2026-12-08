"""Keep an existing disposal's economics out of later financial and parent-company coverage."""
from datetime import datetime
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import NewsItem
from newsclipper.reported_milestones import bind_prior_public_completions


DAY = datetime.fromisoformat("2026-12-07T08:10:00+09:00")
PUBLISHED = datetime.fromisoformat("2026-12-07T17:00:00+09:00")
HEAD = "KB국민은행, 인니 부코핀파이낸스 지분 85% 매각 완료…JB우리캐피탈 최대주주"
SOURCE = ("KB부코핀파이낸스의 경영권을 JB우리캐피탈에 넘겼다. KB국민은행은 매각 대금을 KB뱅크 정상화에 쓴다. "
          "본보 2026년 11월 6일 참고 JB금융, 인니 진출로 동남아 금융망 완성…KB국민銀 현지 자회사 지분 85% 인수 완료. "
          "앞서 JB우리캐피탈은 지난해 7월 KB뱅크와 KB부코핀파이낸스 지분 85%를 인수하는 주식매매계약을 체결했다.")
FINANCE = "세별약품, 관리종목 지정에 사업부 매각…재무 정상화는 '글쎄'"
ACCOUNTING = "대표가 주주서한을 발표했다. 180억 사업부 매각, 148억 손상차손 예상."
PRIOR = "event:deal:가람약품|세별약품|acquisition"
ENTRY = {"delivery_disposition": "delivered", "last_sent": "2026-12-02T08:12:00+09:00",
         "facts": ["control:business_transfer", "price:180억원", "status:observed"]}


def article(title, text):
    return NewsItem(title=title, raw_snippet=text, published_at=PUBLISHED,
                    url="https://example.com/economy/report-a", source="news", origin="naver_news")


class PriorTransactionTests(unittest.TestCase):
    def test_reported_parent_does_not_supersede_confirmed_buyer_seller_and_completion(self):
        item = article(HEAD, SOURCE)
        bind_prior_public_completions([item], DAY)
        self.assertEqual(item.metadata["_prior_public_completion"]["completed_on"], "2026-11-04")
        reasons = {}
        classified = classify_item(item, load_queries())
        self.assertFalse(is_relevant(item, classified, exclusion_reasons=reasons))
        self.assertEqual(reasons[id(classified)], "previously_reported_milestone")

    def test_similar_names_and_stakes_do_not_absorb_new_developments(self):
        for title, text in [
            (HEAD.replace("85%", "14.24%"), SOURCE),
            (HEAD.replace("부코핀파이낸스", "다른파이낸스"), SOURCE),
            (HEAD.replace("인니", "베트남"), SOURCE),
            (HEAD.replace("KB국민은행", "별개은행"), SOURCE),
            (HEAD, SOURCE.replace("KB뱅크와", "다른은행과")),
            (HEAD, SOURCE.replace("JB우리캐피탈에 넘겼다", "다른매수인에게 넘겼다")),
            (HEAD, SOURCE.replace("11월 6일 참고", "12월 7일 참고")),
            (HEAD, SOURCE.replace("2026년", "2025년")),
            (HEAD, SOURCE + " 오늘 잔여 지분을 재매각하기로 결정했다."),
            (HEAD, SOURCE + " 거래 조건을 변경하고 대금을 인상했다."),
            (HEAD, SOURCE + " KB부코핀파이낸스 지분 매각이 12월 7일 종결됐다."),
        ]:
            with self.subTest(title=title, text=text):
                row = article(title, text)
                bind_prior_public_completions([row], DAY)
                self.assertNotIn("_prior_public_completion", row.metadata)

    def test_undated_write_down_uses_the_previously_delivered_business_disposal_only(self):
        item = article(FINANCE, ACCOUNTING)
        bind_prior_public_completions([item], DAY, {PRIOR: ENTRY})
        self.assertTrue(item.metadata.get("_divestiture_financial_recap"))
        reasons = {}
        row = classify_item(item, load_queries())
        self.assertFalse(is_relevant(item, row, exclusion_reasons=reasons))
        self.assertEqual(reasons[id(row)], "divestiture_financial_recap")
        for ledger in ({}, {PRIOR: {**ENTRY, "facts": ["control:business_transfer", "price:148억원"]}},
                       {PRIOR: {**ENTRY, "last_sent": "2026-12-08T08:00:00+09:00"}},
                       {PRIOR: {**ENTRY, "last_sent": None}},
                       {PRIOR: {**ENTRY, "delivery_disposition": "ignored_by_policy"}},
                       {PRIOR: {**ENTRY, "facts": ["control:non_control", "price:180억원"]}},
                       {PRIOR: ENTRY, PRIOR.replace("가람약품", "다른약품"): ENTRY}):
            with self.subTest(ledger=ledger):
                bind_prior_public_completions([item], DAY, ledger)
                self.assertNotIn("_divestiture_financial_recap", item.metadata)

    def test_financial_analysis_with_a_dated_sale_or_a_fresh_milestone(self):
        title = "해동그룹, 자산 매각으로 부채 낮췄지만…본업 현금흐름 마이너스"
        text = "해동그룹은 10월 자회사 지분 전량을 450억원에 매각했다. 상반기 손실이 컸다."
        old = article(title, text)
        bind_prior_public_completions([old], DAY)
        self.assertTrue(old.metadata.get("_divestiture_financial_recap"))
        for fresh_title, snippet in (
            (title, text.replace("10월", "12월")),
            (title, text + " 오늘 잔여 지분 매각 계약을 체결했다."),
            (FINANCE, ACCOUNTING + " 양수인이 변경된 계약을 새로 체결했다."),
            (FINANCE, ACCOUNTING + " 양도 대금을 250억원으로 조정했다."),
            (FINANCE, ACCOUNTING.replace("180억", "250억")),
            (FINANCE.replace("사업부 매각", "사업부 매각 우선협상대상자 선정"), ACCOUNTING),
            (FINANCE.replace("사업부 매각", "별도 원료 사업부 매각"), ACCOUNTING),
        ):
            with self.subTest(title=fresh_title, text=snippet):
                current = article(fresh_title, snippet)
                bind_prior_public_completions([current], DAY, {PRIOR: ENTRY})
                self.assertNotIn("_divestiture_financial_recap", current.metadata)
